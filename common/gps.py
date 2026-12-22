#!/usr/bin/env python3
"""General-purpose GPS navigation for PKUXKX bots.

The module keeps a directed graph of rooms (WorldMap) loaded from JSON map
files in common/maps/ and drives a base.bot.Bot (Navigator) to walk between
rooms, verifying every step and re-planning when the character drifts.

Offline CLI (never connects to the game):

    python3 -m common.gps path <from> <to> [--avoid-special] [--map FILE ...]
    python3 -m common.gps locate <room name> [--exits "north south"] [--prev ID] [--desc TEXT]
    python3 -m common.gps rooms [--area NAME]
    python3 -m common.gps info <room id | room name>
    python3 -m common.gps check

Map JSON format (openxkx-map version 1):

    {
      "format": "openxkx-map", "version": 1, "area": "...",
      "rooms": [
        {"id": "wd.shifangtang", "name": "SHIFANG", "area": "...",
         "exits": ["n", "sd"],                 # exits printed by look (optional)
         "desc_keywords": ["..."],             # substrings of the description (optional)
         "aliases": ["..."],                   # alternative names (optional)
         "links": [{"to": "wd.zixiaodian", "cmd": "n", "cost": 1,
                    "special": false, "note": ""}]}
      ]
    }

Rooms may also be given as a dict keyed by id, and links may live in a separate
top-level "edges" list ({"from": ..., "to": ..., "cmd": ...}), which makes it
easy to import other PKUXKX map databases after converting them.
Only the Python standard library is used.
"""
import argparse
import glob
import heapq
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
MAPS_DIR = os.path.join(HERE, "maps")

# ---------------------------------------------------------------- directions
DIR_SHORT = {
    "north": "n", "south": "s", "east": "e", "west": "w",
    "northeast": "ne", "northwest": "nw", "southeast": "se", "southwest": "sw",
    "northup": "nu", "northdown": "nd", "southup": "su", "southdown": "sd",
    "eastup": "eu", "eastdown": "ed", "westup": "wu", "westdown": "wd",
    "northeastup": "neu", "northeastdown": "ned",
    "northwestup": "nwu", "northwestdown": "nwd",
    "southeastup": "seu", "southeastdown": "sed",
    "southwestup": "swu", "southwestdown": "swd",
    "up": "up", "down": "down", "u": "up", "d": "down",
    "enter": "enter", "out": "out",
}
for _v in list(DIR_SHORT.values()):
    DIR_SHORT.setdefault(_v, _v)


def norm_dir(d):
    """Normalise a direction word ('northup', 'NU', 'u') to its short form."""
    d = (d or "").strip().lower()
    return DIR_SHORT.get(d, d)


def norm_exits(exits):
    """Accept a list or the text printed after the exit line; return a set of short dirs."""
    if exits is None:
        return None
    if isinstance(exits, str):
        exits = re.findall(r"[a-zA-Z]+", exits)
    return {norm_dir(x) for x in exits if x}


ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
ROOM_RE = re.compile(r"^\s*(\S+)\s+-\s*(.*)$")
EXIT_RE = re.compile(r"这里(?:明显的|唯一的)?(?:出口|方向)有([^。]*)。")

BUSY_MARKERS = ("你现在正忙", "你正忙着", "动作还没有完成", "你说话太快")
BLOCKED_MARKERS = ("没有出路", "不能移动", "没有掌门的同意", "演习完", "被挡住", "无法通过")


def parse_look(text):
    """Parse a room description from server output.

    Returns (room_name, exits, description) for the LAST room block found, or
    (None, None, "") when the text contains no room block.
    """
    text = ANSI_RE.sub("", text or "")
    lines = [l for l in text.splitlines()
             if not l.strip().startswith(">>> ") and not l.strip().startswith("===== ")]
    found = None
    for i, l in enumerate(lines):
        m = ROOM_RE.match(l)
        if not m:
            continue
        block = "\n".join(lines[i:i + 30])
        flat = re.sub(r"\s+", "", block)
        mm = EXIT_RE.search(flat)
        if not mm:
            continue
        desc = []
        for x in lines[i + 1:i + 16]:
            if "这里" in x and ("出口" in x or "方向" in x):
                break
            desc.append(x.strip())
        found = (m.group(1), sorted(norm_exits(mm.group(1))), "".join(desc))
    if not found:
        return None, None, ""
    return found


# ---------------------------------------------------------------- data model
@dataclass
class Edge:
    to: str
    cmd: str
    cost: float = 1.0
    special: bool = False
    note: str = ""

    def to_dict(self):
        d = {"to": self.to, "cmd": self.cmd, "cost": self.cost}
        if self.special:
            d["special"] = True
        if self.note:
            d["note"] = self.note
        return d


@dataclass
class Room:
    id: str
    name: str
    area: str = ""
    exits: list = field(default_factory=list)       # exits shown by look (short dirs)
    links: list = field(default_factory=list)       # list[Edge]: verified outgoing moves
    desc_keywords: list = field(default_factory=list)
    aliases: list = field(default_factory=list)
    note: str = ""

    def to_dict(self):
        d = {"id": self.id, "name": self.name, "area": self.area, "exits": list(self.exits)}
        if self.desc_keywords:
            d["desc_keywords"] = list(self.desc_keywords)
        if self.aliases:
            d["aliases"] = list(self.aliases)
        if self.note:
            d["note"] = self.note
        d["links"] = [e.to_dict() for e in self.links]
        return d


class MapError(Exception):
    pass


class AmbiguousGoal(MapError):
    def __init__(self, goal, candidates):
        super().__init__("goal %r is ambiguous: %s" % (goal, ", ".join(candidates)))
        self.goal = goal
        self.candidates = list(candidates)


# ---------------------------------------------------------------- world map
class WorldMap:
    def __init__(self):
        self.rooms = {}
        self.sources = []
        self._und = None

    # ----- loading / saving -----
    @classmethod
    def load(cls, paths=None):
        """Load one or more map files. Default: every *.json in common/maps/."""
        wm = cls()
        if paths is None:
            paths = sorted(glob.glob(os.path.join(MAPS_DIR, "*.json")))
        elif isinstance(paths, str):
            paths = [paths]
        for p in paths:
            wm.load_json(p)
        return wm

    def load_json(self, path, on_conflict="error"):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        self.sources.append(os.path.basename(path))
        return self.merge(data, on_conflict=on_conflict)

    def merge(self, data, on_conflict="error", id_prefix=""):
        """Merge a map dict (or another WorldMap) into this one.

        on_conflict: "error" raises when a room id exists with a different name;
        "keep" keeps the existing room and only adds new links; "replace"
        overwrites the existing room data. Links are always unioned (same cmd+to).
        Returns (added_rooms, added_edges).
        """
        if isinstance(data, WorldMap):
            data = data.to_dict()
        rooms = data.get("rooms", data)
        if isinstance(rooms, dict):
            rooms = [dict(v, id=v.get("id", k)) for k, v in rooms.items()]
        default_area = data.get("area", "")
        added_rooms = added_edges = 0
        pending = []
        for r in rooms:
            rid = id_prefix + str(r["id"])
            links = list(r.get("links", r.get("edges", [])))
            room = Room(
                id=rid, name=r.get("name", ""), area=r.get("area", default_area),
                exits=sorted(norm_exits(r.get("exits", [])) or []),
                desc_keywords=list(r.get("desc_keywords", [])),
                aliases=list(r.get("aliases", [])), note=r.get("note", ""),
            )
            if rid in self.rooms:
                old = self.rooms[rid]
                if old.name != room.name and on_conflict == "error":
                    raise MapError("room id conflict: %s (%s vs %s)" % (rid, old.name, room.name))
                if on_conflict == "replace":
                    room.links = list(old.links)
                    self.rooms[rid] = room
            else:
                self.rooms[rid] = room
                added_rooms += 1
            for l in links:
                pending.append((rid, l))
        for l in data.get("edges", []):
            pending.append((id_prefix + str(l.get("from", l.get("src"))), l))
        for src, l in pending:
            if isinstance(l, Edge):
                e = Edge(id_prefix + l.to, l.cmd, l.cost, l.special, l.note)
            else:
                e = Edge(to=id_prefix + str(l["to"]), cmd=l["cmd"], cost=l.get("cost", 1),
                         special=bool(l.get("special", False)), note=l.get("note", ""))
            if src not in self.rooms:
                raise MapError("edge from unknown room %s" % src)
            if self.add_edge(src, e):
                added_edges += 1
        self._und = None
        return added_rooms, added_edges

    def add_room(self, room):
        self.rooms[room.id] = room
        self._und = None
        return room

    def add_edge(self, src, edge):
        room = self.rooms[src]
        for e in room.links:
            if e.cmd == edge.cmd and e.to == edge.to:
                return False
        room.links.append(edge)
        self._und = None
        return True

    def to_dict(self):
        return {"format": "openxkx-map", "version": 1,
                "rooms": [self.rooms[k].to_dict() for k in sorted(self.rooms)]}

    def save_json(self, path):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=1)
            f.write("\n")

    # ----- integrity -----
    def check(self):
        """Return a list of problems (edges to unknown rooms, duplicate commands...)."""
        problems = []
        for r in self.rooms.values():
            seen = set()
            for e in r.links:
                if e.to not in self.rooms:
                    problems.append("%s: edge %s -> unknown room %s" % (r.id, e.cmd, e.to))
                if e.cmd in seen:
                    problems.append("%s: more than one edge for command %s" % (r.id, e.cmd))
                seen.add(e.cmd)
                if (r.exits and " " not in e.cmd and not e.special
                        and norm_dir(e.cmd) not in r.exits):
                    problems.append("%s: edge command %s not among listed exits" % (r.id, e.cmd))
        return problems

    def edge_count(self):
        return sum(len(r.links) for r in self.rooms.values())

    # ----- lookup -----
    def resolve(self, goal, area=None):
        """Resolve a room id, unique room name or alias to a room id."""
        if goal in self.rooms:
            return goal
        cands = sorted(r.id for r in self.rooms.values()
                       if (r.name == goal or goal in r.aliases) and (area is None or r.area == area))
        if not cands:
            raise MapError("unknown room: %s" % goal)
        if len(cands) > 1:
            raise AmbiguousGoal(goal, cands)
        return cands[0]

    def _neighbours_undirected(self):
        if self._und is None:
            und = {k: set() for k in self.rooms}
            for r in self.rooms.values():
                for e in r.links:
                    if e.to in und:
                        und[r.id].add(e.to)
                        und[e.to].add(r.id)
            self._und = und
        return self._und

    def distance(self, a, b, limit=6):
        """Undirected hop distance between two rooms (capped at limit+1)."""
        if a == b:
            return 0
        und = self._neighbours_undirected()
        seen = {a}
        frontier = [a]
        for d in range(1, limit + 1):
            nxt = []
            for x in frontier:
                for y in und.get(x, ()):
                    if y not in seen:
                        if y == b:
                            return d
                        seen.add(y)
                        nxt.append(y)
            frontier = nxt
        return limit + 1

    # ----- localisation -----
    def locate(self, room_name, exits=None, area=None, prev_room_id=None, desc=None,
               last_cmd=None):
        """Return candidate room ids matching an observation, best first.

        room_name: name printed by look. exits: list or text of exits (optional).
        desc: room description text, matched against desc_keywords (optional).
        prev_room_id: last known room; candidates near it rank higher.
        last_cmd: move command that led here from prev_room_id (optional).
        """
        if not room_name:
            return []
        obs_exits = norm_exits(exits)
        pool = [r for r in self.rooms.values() if r.name == room_name or room_name in r.aliases]
        if area:
            pool = [r for r in pool if r.area == area] or pool
        scored = []
        for r in pool:
            score = 0.0
            if r.name != room_name:
                score -= 0.5  # alias match
            if obs_exits is not None and r.exits:
                rex = set(r.exits)
                if rex == obs_exits:
                    score += 10
                else:
                    score -= 4 * len(rex ^ obs_exits)
            if desc and r.desc_keywords:
                hits = sum(1 for k in r.desc_keywords if k and k in desc)
                score += 6 * hits if hits else -3
            if prev_room_id and prev_room_id in self.rooms:
                if last_cmd:
                    prev = self.rooms[prev_room_id]
                    if any(e.to == r.id and e.cmd == last_cmd for e in prev.links):
                        score += 8
                d = self.distance(prev_room_id, r.id)
                score += max(0.0, 3.0 - 0.5 * d)
            scored.append((score, r.id))
        if not scored:
            return []
        scored.sort(key=lambda x: (-x[0], x[1]))
        best = scored[0][0]
        # keep candidates close to the best score; far worse ones are mismatches
        return [rid for s, rid in scored if s >= best - 2.5]

    # ----- path finding -----
    def find_path(self, start_id, goal, avoid_special=False, area=None):
        """Dijkstra shortest path.

        Returns a list of (cmd, expected_room_id, expected_room_name) steps, []
        when start == goal, or None when the goal is unreachable.
        goal may be a room id, a unique room name/alias, or a collection of ids.
        An ambiguous room name is accepted as a goal: the nearest match wins.
        """
        if start_id not in self.rooms:
            start_id = self.resolve(start_id, area)
        if isinstance(goal, (list, tuple, set)):
            goals = set(goal)
        else:
            try:
                goals = {self.resolve(goal, area)}
            except AmbiguousGoal as e:
                goals = set(e.candidates)
        if start_id in goals:
            return []
        dist = {start_id: 0.0}
        prev = {}
        pq = [(0.0, start_id)]
        found = None
        while pq:
            d, u = heapq.heappop(pq)
            if d > dist.get(u, float("inf")):
                continue
            if u in goals:
                found = u
                break
            for e in self.rooms[u].links:
                if avoid_special and e.special:
                    continue
                if e.to not in self.rooms:
                    continue
                nd = d + (e.cost if e.cost and e.cost > 0 else 1)
                if nd < dist.get(e.to, float("inf")):
                    dist[e.to] = nd
                    prev[e.to] = (u, e.cmd)
                    heapq.heappush(pq, (nd, e.to))
        if found is None:
            return None
        steps = []
        cur = found
        while cur != start_id:
            u, cmd = prev[cur]
            steps.append((cmd, cur, self.rooms[cur].name))
            cur = u
        steps.reverse()
        return steps


# ---------------------------------------------------------------- navigator
class Navigator:
    """Walk a character across a WorldMap using a base.bot.Bot-like object.

    The bot only needs send(cmd, wait=...) -> str.
    """

    def __init__(self, bot, world=None, logger=None, step_wait=3.0, busy_wait=1.5):
        self.bot = bot
        self.world = world or WorldMap.load()
        self.log = logger or (lambda msg: None)
        self.step_wait = step_wait
        self.busy_wait = busy_wait
        self.current_id = None
        self.last_look = None

    def look(self):
        """Send look and return (room_name, exits, desc)."""
        for _ in range(3):
            out = self.bot.send("look", wait=self.step_wait)
            name, exits, desc = parse_look(out)
            if name:
                self.last_look = (name, exits, desc)
                return name, exits, desc
        return None, None, ""

    def where(self, prev_room_id=None, last_cmd=None):
        """Look around and return candidate room ids, best first."""
        name, exits, desc = self.look()
        prev = prev_room_id if prev_room_id is not None else self.current_id
        cands = self.world.locate(name, exits, prev_room_id=prev, desc=desc, last_cmd=last_cmd)
        if len(cands) == 1 or (cands and prev and cands[0] == prev):
            self.current_id = cands[0]
        elif cands and self.current_id not in cands:
            self.current_id = None if len(cands) > 1 else cands[0]
        return cands

    def _candidates_for(self, name, exits, desc, prev, last_cmd=None):
        return self.world.locate(name, exits, prev_room_id=prev, desc=desc, last_cmd=last_cmd)

    def go_to(self, goal, max_retries=3, avoid_special=False, start_id=None):
        """Walk to goal (room id, unique name/alias, or ambiguous name = nearest).

        Returns True on arrival. Each step is verified against the expected room;
        busy replies are retried, blocked moves and drift trigger re-localisation
        and re-planning.
        """
        goals = self._goal_ids(goal)
        cur = start_id or self.current_id
        if cur is None:
            name, exits, desc = self.look()
            cands = self.world.locate(name, exits, desc=desc)
            if not cands:
                self.log("go_to: cannot locate current room (%s)" % name)
                return False
            if set(cands) & goals:
                self.current_id = sorted(set(cands) & goals)[0]
                return True
            if len(cands) > 1:
                self.log("go_to: ambiguous start %s; assuming %s" % (cands, cands[0]))
            cur = cands[0]
        retries = 0          # busy / blocked retries for the current step
        replans = 0
        max_replans = max(4, max_retries * 4)
        while True:
            if cur in goals:
                self.current_id = cur
                return True
            path = self.world.find_path(cur, sorted(goals), avoid_special=avoid_special)
            if not path:
                self.log("go_to: no path from %s to %s" % (cur, goal))
                return False
            cmd, expect_id, expect_name = path[0]
            out = self.bot.send(cmd, wait=self.step_wait) or ""
            name, exits, desc = parse_look(out)
            busy = any(m in out for m in BUSY_MARKERS)
            blocked = any(m in out for m in BLOCKED_MARKERS)
            if not name and not busy and not blocked:
                name, exits, desc = self.look()
            if name:
                cands = self._candidates_for(name, exits, desc, cur, cmd)
                if cands and cands[0] == expect_id:
                    cur = expect_id
                    self.current_id = cur
                    retries = 0
                    continue
            if busy:
                retries += 1
                if retries > max_retries:
                    self.log("go_to: still busy after %d retries" % max_retries)
                    return False
                time.sleep(self.busy_wait)
                continue
            # Blocked or drifted: find out where we really are and re-plan.
            replans += 1
            if replans > max_replans:
                self.log("go_to: too many replans on the way to %s" % goal)
                return False
            if not name:
                name, exits, desc = self.look()
            here = self._candidates_for(name, exits, desc, cur) if name else []
            if blocked or (here and here[0] == cur):
                retries += 1
                self.log("go_to: move %r blocked in %s" % (cmd, cur))
                if retries > max_retries:
                    return False
                time.sleep(self.busy_wait)
                continue
            cands = self._candidates_for(name, exits, desc, cur, cmd) if name else []
            if not cands:
                retries += 1
                self.log("go_to: unknown room %r after %r" % (name, cmd))
                if retries > max_retries:
                    return False
                continue
            self.log("go_to: drift after %r: expected %s, now %s" % (cmd, expect_id, cands[0]))
            cur = cands[0]
            self.current_id = cur
            retries = 0

    def _is_room(self, room_id, name, exits, desc):
        r = self.world.rooms.get(room_id)
        if not r or not name:
            return False
        if r.name != name and name not in r.aliases:
            return False
        if exits is not None and r.exits and set(r.exits) != set(exits):
            return False
        return True

    def _goal_ids(self, goal):
        if isinstance(goal, (list, tuple, set)):
            return set(goal)
        try:
            return {self.world.resolve(goal)}
        except AmbiguousGoal as e:
            return set(e.candidates)


# ---------------------------------------------------------------- CLI
def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m common.gps", description="offline GPS queries")
    ap.add_argument("--map", action="append", help="map JSON file (default: common/maps/*.json)")
    sub = ap.add_subparsers(dest="op")
    p = sub.add_parser("path", help="shortest path between two rooms")
    p.add_argument("start")
    p.add_argument("goal")
    p.add_argument("--avoid-special", action="store_true")
    p = sub.add_parser("locate", help="locate a room from look output")
    p.add_argument("name")
    p.add_argument("--exits")
    p.add_argument("--prev")
    p.add_argument("--desc")
    p.add_argument("--area")
    p = sub.add_parser("rooms", help="list rooms")
    p.add_argument("--area")
    p = sub.add_parser("info", help="show one room")
    p.add_argument("room")
    sub.add_parser("check", help="check map integrity")
    a = ap.parse_args(argv)
    if not a.op:
        ap.print_help()
        return 1
    wm = WorldMap.load(a.map)
    try:
        if a.op == "path":
            start = wm.resolve(a.start)
            steps = wm.find_path(start, a.goal, avoid_special=a.avoid_special)
            if steps is None:
                print("no path from %s to %s" % (start, a.goal))
                return 2
            print("%s (%s) -> %s: %d steps" % (start, wm.rooms[start].name, a.goal, len(steps)))
            for i, (cmd, rid, name) in enumerate(steps, 1):
                print("%3d. %-6s -> %s [%s]" % (i, cmd, name, rid))
            if steps:
                print("commands: " + ";".join(s[0] for s in steps))
            return 0
        if a.op == "locate":
            c = wm.locate(a.name, a.exits, area=a.area, prev_room_id=a.prev, desc=a.desc)
            print(json.dumps(c, ensure_ascii=False))
            return 0 if c else 2
        if a.op == "rooms":
            for rid in sorted(wm.rooms):
                r = wm.rooms[rid]
                if a.area and r.area != a.area:
                    continue
                print("%s\t%s\t%s\t%s" % (rid, r.name, r.area, " ".join(r.exits)))
            return 0
        if a.op == "info":
            rid = wm.resolve(a.room)
            print(json.dumps(wm.rooms[rid].to_dict(), ensure_ascii=False, indent=1))
            return 0
        if a.op == "check":
            probs = wm.check()
            print("%d rooms, %d edges, %d problems" % (len(wm.rooms), wm.edge_count(), len(probs)))
            for x in probs:
                print(" -", x)
            return 1 if probs else 0
    except MapError as e:
        print("error: %s" % e)
        return 2
    return 1


if __name__ == "__main__":
    sys.exit(main())
