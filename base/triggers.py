#!/usr/bin/env python3
"""Regex trigger engine for the PKUXKX client.

A Trigger matches incoming (ANSI-stripped) server lines. Actions are plain
callables receiving (bot, match, line). Triggers can be enabled/disabled and
are throttled (cooldown) so a repeating message cannot spam commands.
"""
import re, time


class Trigger:
    def __init__(self, name, pattern, action=None, cooldown=1.0, once=False,
                 enabled=True, group=None, priority=0):
        self.name = name
        self.pattern = re.compile(pattern)
        self.action = action
        self.cooldown = cooldown
        self.once = once
        self.enabled = enabled
        self.group = group
        self.priority = priority
        self.last_fired = 0.0
        self.hits = 0
        self.suppressed = 0

    def match(self, line):
        if not self.enabled:
            return None
        return self.pattern.search(line)


class TriggerEngine:
    def __init__(self, bot=None):
        self.bot = bot
        self.triggers = {}
        self.fired_log = []  # (time, trigger name, line)

    def add(self, name, pattern, action=None, **kw):
        t = Trigger(name, pattern, action, **kw)
        self.triggers[name] = t
        return t

    def remove(self, name):
        self.triggers.pop(name, None)

    def enable(self, name=None, group=None, on=True):
        for t in self.triggers.values():
            if (name and t.name == name) or (group and t.group == group) or (not name and not group):
                t.enabled = on

    def disable(self, name=None, group=None):
        self.enable(name, group, on=False)

    def feed_line(self, line):
        now = time.time()
        fired = []
        for t in sorted(self.triggers.values(), key=lambda x: -x.priority):
            m = t.match(line)
            if not m:
                continue
            t.hits += 1
            if now - t.last_fired < t.cooldown:
                t.suppressed += 1
                continue
            t.last_fired = now
            if t.once:
                t.enabled = False
            self.fired_log.append((now, t.name, line.strip()))
            fired.append(t.name)
            if t.action:
                try:
                    t.action(self.bot, m, line)
                except Exception as e:  # never let a trigger kill the loop
                    if self.bot:
                        self.bot.note(f"trigger {t.name} error: {e!r}")
        return fired

    def feed(self, text):
        fired = []
        for line in text.split("\n"):
            if line.strip():
                fired += self.feed_line(line)
        return fired
