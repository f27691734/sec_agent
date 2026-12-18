"""Job-local, anonymous CodeAgent activity. No log text or native session IDs."""
import re
from collections import Counter
from threading import Lock
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

LIMIT = 256 * 1024
DAY = 86_400_000
Alias = Annotated[int, Field(ge=1, le=9999)]
Stamp = Annotated[int, Field(ge=0, le=4_102_444_800_000)]
Role = Literal["general-purpose", "general", "Explore", "Plan", "research", "other", "?"]


class Metadata(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Call(Metadata):
    at: Stamp
    role: Role
    agent: Alias | None
    number: Alias | None = None


class Agent(Metadata):
    agent: Alias
    first: Stamp
    last: Stamp
    events: int = Field(ge=1, le=10**9)
    span_ms: Stamp | None = None

    @model_validator(mode="after")
    def check_span(self):
        if self.last < self.first or (self.span_ms is not None and abs(self.last-self.first-self.span_ms) > 1000):
            raise ValueError("reversed timestamps")
        return self


class Session(Metadata):
    number: Alias | None = None
    calls: list[Call]
    agents: list[Agent]
    skipped: int = Field(default=0, ge=0, le=10**9)
    unlinked: int = Field(default=0, ge=0, le=10**9)
    files: int = Field(default=0, ge=0, le=10**6)
    bytes: int = Field(default=0, ge=0, le=10**15)


def summarize(sessions, source, missing=0):
    if not sessions:
        return None
    rows, calls, times, edges = [], [], [], []
    skipped = unlinked = 0
    for parent_index, session in enumerate(sessions, 1):
        parent = f"P{session.number if source == 'manual' else parent_index:02}"
        aliases = {}
        skipped += session.skipped
        unlinked += session.unlinked
        for call in session.calls:
            row = None
            if call.agent is not None:
                if call.agent not in aliases:
                    alias = call.agent if source == "manual" else len(rows) + 1
                    row = dict(id=f"A{alias:02}", parent=parent, role=call.role, at=call.at,
                               calls=0, first=None, last=None, span_ms=None, events=None)
                    aliases[call.agent] = row
                    rows.append(row)
                row = aliases[call.agent]
                row["calls"] += 1
                if row["role"] == "?":
                    row["role"] = call.role
            number = call.number if source == "manual" else len(calls) + 1
            calls.append(dict(id=f"D{number:02}", parent=parent, role=call.role,
                              at=call.at, agent=row["id"] if row else None))
            times.append(call.at)
        seen = set()
        for agent in session.agents:
            if agent.agent not in aliases or agent.agent in seen:
                unlinked += 1
                continue
            seen.add(agent.agent)
            row = aliases[agent.agent]
            row.update(first=agent.first, last=agent.last, events=agent.events,
                       span_ms=agent.span_ms if agent.span_ms is not None else agent.last-agent.first)
            times.extend((agent.first, agent.last))
            if agent.last > agent.first:
                edges.extend([(agent.first, 1, row["id"]), (agent.last, -1, row["id"])])

    calls.sort(key=lambda c: c["at"])
    rows.sort(key=lambda r: r["at"])
    # Half-open intervals. End events precede starts at the same timestamp.
    active, peak, peak_time = 0, 0, None
    for stamp, change, _ in sorted(edges):
        active += change
        if active > peak:
            peak, peak_time = active, stamp
    names = [r["id"] for r in rows if r["first"] is not None and peak_time is not None
             and r["first"] <= peak_time < r["last"]]
    start, end = (min(times), max(times)) if times else (None, None)
    return dict(source=source, parents=len(sessions), delegations=len(calls), distinct=len(rows),
                mapped=sum(r["calls"] for r in rows), events=sum(r["events"] or 0 for r in rows),
                roles=dict(Counter(r["role"] for r in rows)), skipped=skipped, unlinked=unlinked,
                missing=missing, peak=peak, peak_agents=names, start_ms=start, end_ms=end,
                files=sum(s.files for s in sessions), bytes=sum(s.bytes for s in sessions),
                window_ms=end-start if times else None, agents=rows, calls=calls)


CLOCK = r"((?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d)"
DELEGATION = re.compile(r"D(\d{1,4}) P(\d{1,4}) " + CLOCK + r" ([\w?-]{1,40}) (A\d{1,4}|\?|-)", re.ASCII)
SPAN = re.compile(r"A(\d{1,4}) [\w?-]{1,40} calls \d{1,5} events (\d{1,9}) start " + CLOCK
                  + " end " + CLOCK + r" span (\d{1,8}(?:\.\d{1,3})?) s", re.ASCII)


def clock(value):
    h, m, s = map(int, value.split(":"))
    return ((h*60+m)*60+s)*1000


def parse_summary(text):
    """Accept only the anonymized diagnostic rows. Clocks have no calendar date."""
    parents, owners, first_call, seen, spans = {}, {}, {}, set(), {}
    previous = 0
    skipped = 0
    files = size = 0
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if not line:
            continue
        if match := DELEGATION.fullmatch(line):
            number, parent, stamp, role, alias = match.groups()
            if int(number) in seen or not int(number) or not int(parent):
                raise ValueError
            seen.add(int(number))
            at = clock(stamp) + previous // DAY * DAY
            if at < previous:
                if previous - at < DAY // 2:
                    raise ValueError
                at += DAY
            previous = at
            session = parents.setdefault(int(parent), Session(number=int(parent), calls=[], agents=[]))
            agent = int(alias[1:]) if alias.startswith("A") else None
            if agent is not None and owners.setdefault(agent, session) is not session:
                raise ValueError
            first_call.setdefault(agent, at)
            session.calls.append(Call(number=int(number), at=at, role=role, agent=agent))
        elif match := SPAN.fullmatch(line):
            alias, count, start, end, seconds = match.groups()
            alias, duration = int(alias), round(float(seconds)*1000)
            if alias in spans:
                raise ValueError
            spans[alias] = (int(count), clock(start), clock(end), duration)
        elif match := re.fullmatch(r"Parse statistics *: *\{'bad_time_or_json': (\d{1,9})\}", line):
            skipped = int(match[1])
        elif match := re.fullmatch(r"Recent SubAgent Files (\d{1,6}) Storage (\d{1,8}(?:\.\d{1,8})?) MiB", line):
            files, size = int(match[1]), round(float(match[2]) * 1048576)
        else:
            raise ValueError
    if not parents:
        raise ValueError
    first_session = next(iter(parents.values()))
    first_session.skipped = skipped
    first_session.files, first_session.bytes = files, size
    for alias, (count, start, end, duration) in spans.items():
        if alias not in owners:
            first_session.unlinked += 1
            continue
        session = owners[alias]
        at = first_call[alias]
        start += at // DAY * DAY
        if start < at:
            if at - start < DAY // 2:
                raise ValueError
            start += DAY
        # Keep both clocks verbatim. The diagnostic span has sub-second precision.
        last = end + round((start + duration - end) / DAY) * DAY
        session.agents.append(Agent(agent=alias, first=start, last=last, span_ms=duration, events=count))
    return summarize(list(parents.values()), "manual")


def validate(raw):
    try:
        return Session.model_validate(raw)
    except ValidationError:
        return None


class Tracker:
    """One worker per job. Detail reads can arrive while the bridge is running."""
    def __init__(self):
        self.lock = Lock()
        self.completed = []
        self.current = None
        self.latest = None
        self.missing = 0

    def begin(self, attempt, request):
        with self.lock:
            self.current = (attempt, request)
            self.latest = None

    def finish(self, raw):
        session = validate(raw)
        with self.lock:
            if session is None:
                self.missing += 1
            if session or self.latest:
                self.completed.append(session or self.latest)
            self.current = self.latest = None

    def summary(self, live=False):
        with self.lock:
            current = self.current
        if live and current:
            attempt, request = current
            try:
                session = validate(request("GET", "/progress/" + attempt, timeout=1).get("activity"))
            except Exception:
                # An older or offline bridge cannot block access to the task.
                session = None
            with self.lock:
                if current is self.current and session:
                    self.latest = session
        with self.lock:
            snapshots = self.completed + ([self.latest] if self.latest else [])
            missing = self.missing
        return summarize(snapshots, "bridge", missing)
