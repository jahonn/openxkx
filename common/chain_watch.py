#!/usr/bin/env python3
"""Persistent chain watcher for the Wudang bots.

Why: wdq.py loop exits when its time budget is used up ("loop end"), and
train_wudang.py exits when it finishes. Nothing restarted them, so on
2026-12-24 16:36:22 the quest loop ended, the character sat idle, and the server
closed the connection at 16:45:35 (about 24 minutes lost until the 17:00 check).
The earlier chain_watch scripts were one-shot: they waited for one fixed
train pid and only chained train -> wdq.

What it does, every few seconds:
- If any bot (wdq.py, train_wudang.py, moral_trip.py) is running, do nothing
  except remember which one ran last. It never sends game commands while a bot
  runs, so it cannot fight a loop for the connection.
- If no bot is running and none has been running for GRACE seconds, start the
  next segment: after wdq -> wdq loop again; after train/moral -> wdq loop
  (quests earn the potential that training spends). While nothing runs it sends
  a harmless "look" every KEEPALIVE seconds so the server does not drop an idle
  link, and reconnects/logs in if the link is already down.
- If a started segment dies within SHORT_RUN seconds several times in a row,
  back off (and keep the link alive meanwhile) instead of restarting in a tight
  loop.
- Pause file chain_watch.pause in the data dir: no automatic starts (keepalive continues).

Usage: python3 -m common.chain_watch [--interval 10] [--wdq-minutes 180]
"""
import argparse
import fcntl
import os
import subprocess
import sys
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

DATA_DIR = os.environ.get("OPENXKX_DIR") or REPO_ROOT
LOG_PATH = os.path.join(DATA_DIR, "chain_watch.log")
LOCK_PATH = os.path.join(DATA_DIR, "chain_watch.lock")
PAUSE_PATH = os.path.join(DATA_DIR, "chain_watch.pause")

BOTS = {
    "wdq": "menpai/wudang/wdq.py",
    "train": "menpai/wudang/train_wudang.py",
    "moral": "menpai/wudang/moral_trip.py",
    "practice": "menpai/wudang/practice_combat.py",
    "sustain": "menpai/wudang/sustain_practice.py",
    "caiqi": "menpai/wudang/free_caiqi.py",
}

GRACE = 45.0          # seconds with no bot before starting the next one
KEEPALIVE = 150.0     # server drops idle links after about 9 minutes
START_WAIT = 30.0     # allow a freshly started segment to appear in /proc
SHORT_RUN = 120.0     # a segment shorter than this counts as a failure
MAX_SHORT_RUNS = 3
BACKOFF = 600.0


def log(msg):
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))


def running_bots(proc_root="/proc", exclude_pid=None):
    """Return {kind: [pid, ...]} of running bot processes (reads /proc cmdlines)."""
    found = {}
    for name in os.listdir(proc_root):
        if not name.isdigit():
            continue
        pid = int(name)
        if pid == exclude_pid:
            continue
        try:
            with open(os.path.join(proc_root, name, "cmdline"), "rb") as f:
                args = [a.decode("utf-8", "replace") for a in f.read().split(b"\0") if a]
        except OSError:
            continue
        if not args or "python" not in os.path.basename(args[0]):
            continue
        for kind, script in BOTS.items():
            base = os.path.basename(script)
            mod = script[:-3].replace("/", ".") if script.endswith(".py") else script
            if any(a == script or a.endswith("/" + script) or os.path.basename(a) == base
                   or a == mod
                   for a in args[1:]):
                found.setdefault(kind, []).append(pid)
    return found


def next_segment(last_kind):
    """Which bot to start after last_kind ended."""
    return "wdq"


class Watcher:
    def __init__(self, wdq_minutes=180.0, bots_fn=None, start_fn=None, keepalive_fn=None,
                 clock=time.time, grace=GRACE, keepalive=KEEPALIVE, data_dir=None):
        self.wdq_minutes = wdq_minutes
        self.bots_fn = bots_fn or (lambda: running_bots(exclude_pid=os.getpid()))
        self.start_fn = start_fn or self._start
        self.keepalive_fn = keepalive_fn or self._keepalive
        self.clock = clock
        self.grace = grace
        self.keepalive = keepalive
        self.data_dir = data_dir or DATA_DIR
        self.last_kind = None
        self.idle_since = None
        self.last_keepalive = None
        self.started_at = None
        self.started_kind = None
        self.pending_since = None
        self.short_runs = 0
        self.backoff_until = 0.0

    # ---- real actions ----
    def _start(self, kind):
        if kind != "wdq":
            raise ValueError(kind)
        out = open(os.path.join(self.data_dir, "wdq.out"), "a")
        env = dict(os.environ, OPENXKX_DIR=self.data_dir, PYTHONPATH=REPO_ROOT)
        mins = ("%g" % self.wdq_minutes)
        p = subprocess.Popen([sys.executable, "-u", BOTS["wdq"], "loop", mins],
                             cwd=REPO_ROOT, env=env, stdout=out, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, start_new_session=True)
        return p.pid

    def _keepalive(self):
        from base.bot import Bot
        bot = Bot(auto_reconnect=True)
        if not bot.daemon_alive() or not bot.connected():
            ok = bot.reconnect()
            log("keepalive: link down, reconnect %s" % ("ok" if ok else "FAILED"))
            return ok
        bot.send("look", wait=3.0)
        return True

    def paused(self):
        return os.path.exists(os.path.join(self.data_dir, "chain_watch.pause"))

    def step(self):
        now = self.clock()
        bots = self.bots_fn()
        if bots:
            self.pending_since = None
            # Prefer the quest loop as "last" if several run (should not happen).
            for kind in ("wdq", "train", "moral"):
                if kind in bots:
                    self.last_kind = kind
                    break
            if self.started_at is not None and self.started_kind in bots:
                pass
            self.idle_since = None
            self.last_keepalive = now  # the bot itself keeps the link busy
            return "busy"
        if self.pending_since is not None:
            # Started a segment that has not shown up in /proc yet.
            if now - self.pending_since < START_WAIT:
                return "starting"
            self.pending_since = None
        if self.idle_since is None:
            self.idle_since = now
            if self.started_at is not None:
                ran = now - self.started_at
                self.started_at = None
                if ran < SHORT_RUN:
                    self.short_runs += 1
                    log("segment %s ended after %.0fs (short run %d)" % (self.started_kind, ran, self.short_runs))
                    if self.short_runs >= MAX_SHORT_RUNS:
                        self.backoff_until = now + BACKOFF
                        self.short_runs = 0
                        log("too many short runs; backing off %.0fs" % BACKOFF)
                else:
                    self.short_runs = 0
            log("no bot running (last=%s)" % self.last_kind)
            return "idle-start"
        # Keep the link alive while waiting (also while paused).
        if self.last_keepalive is None or now - self.last_keepalive >= self.keepalive:
            self.last_keepalive = now
            try:
                self.keepalive_fn()
                log("keepalive look sent (no bot running)")
            except Exception as e:  # never die on a keepalive failure
                log("keepalive failed: %r" % (e,))
        if self.paused():
            return "paused"
        if now - self.idle_since < self.grace:
            return "grace"
        if now < self.backoff_until:
            return "backoff"
        # Re-check right before starting so a manually started bot wins.
        if self.bots_fn():
            return "busy"
        kind = next_segment(self.last_kind)
        pid = self.start_fn(kind)
        self.started_at = now
        self.pending_since = now
        self.started_kind = kind
        self.idle_since = None
        log("started %s loop %g (pid %s) after %s ended" % (kind, self.wdq_minutes, pid, self.last_kind))
        return "started"


def acquire_lock():
    fh = open(LOCK_PATH, "a+")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("another chain_watch is running", flush=True)
        sys.exit(3)
    fh.seek(0); fh.truncate(); fh.write(str(os.getpid())); fh.flush()
    return fh


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--interval", type=float, default=10.0)
    ap.add_argument("--wdq-minutes", type=float, default=180.0)
    a = ap.parse_args()
    lock = acquire_lock()  # noqa: F841 - held for process lifetime
    w = Watcher(wdq_minutes=a.wdq_minutes)
    log("chain_watch start pid %d (interval %gs, wdq loop %g min)" % (os.getpid(), a.interval, a.wdq_minutes))
    while True:
        try:
            w.step()
        except Exception as e:
            log("step error: %r" % (e,))
        time.sleep(a.interval)


if __name__ == "__main__":
    main()
