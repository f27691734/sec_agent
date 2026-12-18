"""Read only the current CLI session's event metadata. Never send raw IDs or text."""
import json
import time
from datetime import datetime
from pathlib import Path
from threading import Lock
from uuid import UUID


def _object(value):
    return value if isinstance(value, dict) else {}


def _time_ms(value):
    if isinstance(value, (float, int)):
        return int(value if value > 1e11 else value * 1000)
    return round(datetime.fromisoformat(value).timestamp() * 1000)


def _role(data):
    name = data.get("subagent_type") or data.get("subagentType") or data.get("agentType")
    return name if name in ("research", "general", "general-purpose", "Explore", "Plan") else (
        "other" if name else "?")


class SessionActivity:
    """One instance per attempt, also used across a same-session format retry."""

    def __init__(self, home=None):
        self.root = (home or Path.home()) / ".cac"
        self.session = None
        self.lock = Lock()
        self.offsets = {}
        self.calls = {}
        self.links = {}
        self.events = {}
        self.side_events = {}
        self.child_files = {}
        self.skipped = 0
        self.last = 0
        self.cache = None

    def bind(self, sid):
        if sid and not self.session:
            self.session = str(UUID(sid))

    def _paths(self):
        # No time-window joins, no reading other sessions' messages, no symlinks.
        if self.root.is_symlink():
            return
        for name in ("projects", "sessions"):
            base = self.root / name
            if not base.is_dir() or base.is_symlink():
                continue
            for folder in (base, *base.glob("*/")):
                if folder.is_symlink():
                    continue
                parent = folder / (self.session + ".jsonl")
                if parent.is_file() and not parent.is_symlink():
                    yield parent, None
                group = folder / self.session
                children = group / "subagents"
                if group.is_symlink() or children.is_symlink():
                    continue
                for child in children.glob("agent-*.jsonl"):
                    if not child.is_symlink() and child.is_file():
                        yield child, child.stem[6:]

    def _link(self, key, agent):
        if isinstance(key, str) and isinstance(agent, str) and key and agent:
            if key in self.links and self.links[key] != agent:
                self.links[key] = None
            else:
                self.links[key] = agent

    def _read_event(self, event, child):
        msg = _object(event.get("message")) or event
        who = msg.get("role") or event.get("type")
        parent = (event.get("parent_tool_use_id") or event.get("parentToolUseId")
                  or event.get("parentToolUseID") or msg.get("parent_tool_use_id"))
        agent = event.get("agentId") or event.get("agent_id") or child
        if child is None and (event.get("sessionId") or event.get("session_id") or self.session) != self.session:
            return
        if who == "assistant" and agent and (child or event.get("isSidechain") or parent):
            self._link(parent, agent)
            stamp = _time_ms(event.get("timestamp"))
            # A parent transcript can mirror a child's messages. Prefer the
            # dedicated child transcript when both sources exist.
            source = self.events if child else self.side_events
            row = source.setdefault(agent, dict(first=stamp, last=stamp, events=0))
            row.update(first=min(stamp, row["first"]), last=max(stamp, row["last"]), events=row["events"]+1)
        data = _object(event.get("data"))
        if data.get("type") == "agent_progress":
            self._link(parent, data.get("agentId") or data.get("agent_id"))
        blocks = msg.get("content")
        if not isinstance(blocks, list):
            return
        if who == "user":
            results = [b for b in blocks if _object(b).get("type") == "tool_result"]
            result = _object(event.get("toolUseResult")) or _object(event.get("tool_use_result"))
            if len(results) == 1 and not results[0].get("is_error"):
                self._link(results[0].get("tool_use_id"), result.get("agentId") or result.get("agent_id"))
        elif who == "assistant":
            for block in map(_object, blocks):
                if block.get("type") == "tool_use" and block.get("name") in ("Task", "Agent") and block.get("id"):
                    self.calls.setdefault(block["id"], dict(at=_time_ms(event.get("timestamp")),
                                                            role=_role(_object(block.get("input")))))

    def _read(self, path, child, final):
        with path.open("rb") as stream:
            if child:
                self.child_files[path] = path.stat().st_size
            stream.seek(self.offsets.get(path, 0))
            while raw := stream.readline(1024 * 1024):
                if not raw.endswith(b"\n") and not final and not stream.peek(1):
                    break  # A writer can still be appending this line.
                if len(raw) >= 1024 * 1024:
                    while raw and not raw.endswith(b"\n"):
                        raw = stream.readline(1024 * 1024)
                    self.skipped += 1
                else:
                    try:
                        self._read_event(_object(json.loads(raw)), child)
                    except (ValueError, TypeError, RecursionError, OverflowError, OSError):
                        self.skipped += 1
                self.offsets[path] = stream.tell()

    def snapshot(self, final=False):
        if not self.session:
            return None
        with self.lock:
            if not final and time.monotonic() - self.last < 3:
                return self.cache
            self.last = time.monotonic()
            try:
                for path, child in self._paths():
                    self._read(path, child, final)
            except OSError:
                self.skipped += 1
            if not self.offsets:
                return None
            # IDs are local aliases scoped to this one session. Unlinked children
            # never contribute to counts, even if their timestamps overlap.
            agents, calls = {}, []
            for key, call in sorted(self.calls.items(), key=lambda pair: pair[1]["at"]):
                agent = self.links.get(key)
                alias = agents.setdefault(agent, len(agents)+1) if agent else None
                calls.append({**call, "agent": alias})
            events = {**self.side_events, **self.events}
            rows = [{"agent": alias, **events[a]} for a, alias in agents.items() if a in events]
            self.cache = {"calls": calls, "agents": rows, "skipped": self.skipped,
                          "files": len(self.child_files), "bytes": sum(self.child_files.values()),
                          "unlinked": len(events.keys() - agents.keys())}
            return self.cache
