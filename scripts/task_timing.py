"""Read a Sec Agent task once and print only aggregate timing metadata, in ms."""
import argparse
import http.client
import json
import math
import re
from datetime import datetime
from statistics import median
from urllib.parse import urlsplit
from uuid import UUID


def ms(value):
    return value if type(value) is int and value >= 0 else None


def summary(values):
    numbers = sorted(n for n in values if ms(n) is not None)
    if not numbers:
        return None
    return dict(samples=len(numbers), total=sum(numbers), median=median(numbers),
                p95=numbers[math.ceil(len(numbers)*.95)-1], maximum=numbers[-1])


def merge_spans(spans):
    merged = []
    for left, right in sorted(spans):
        if not merged or left > merged[-1][1]:
            merged.append([left, right])
        else:
            merged[-1][1] = max(merged[-1][1], right)
    return merged


def intervals(activity, start, elapsed):
    """A span may contain waits. Outside a span, the parent may still be working."""
    if start is None or elapsed is None or activity.get("source") != "bridge":
        return None
    spans, pending = [], []
    agents = activity.get("agents") or []
    for agent in agents:
        first, last = ms(agent.get("first")), ms(agent.get("last"))
        if first is not None and last is not None and start <= first <= last <= start + elapsed:
            spans.append((first - start, last - start))
            # Reused children have no unique per-call first reply in this schema.
            at = ms(agent.get("at"))
            if at is not None and start <= at <= first and agent.get("calls", 1) == 1:
                pending.append((at - start, first - start))
    if not spans:
        return None
    # Merge all overlaps before computing time on the task's wall clock.
    merged = merge_spans(spans)
    gaps = [(nxt[0]-prev[1], prev[1]) for prev, nxt in zip(merged, merged[1:])]
    longest, offset = max(gaps, default=(0, None))
    result = dict(usable=len(spans), excluded=len(agents)-len(spans),
                  before_first_ms=merged[0][0], after_last_ms=elapsed-merged[-1][1],
                  union_ms=sum(b-a for a, b in merged), between_ms=sum(g[0] for g in gaps),
                  longest_between_ms=longest, longest_between_offset_ms=offset)
    if pending:
        # Extending spans back to dispatch and taking the difference of the
        # two unions excludes both concurrent dispatches and other active spans.
        extended = merge_spans(spans + pending)
        outside = sum(b-a for a, b in extended) - result["union_ms"]
        before = merged[0][0] - extended[0][0]
        between = outside - before
        in_longest = sum(max(0, min(b, offset+longest) - max(a, offset))
                         for a, b in extended) if longest else None
        # These are comparison windows for other clocks, not evidence of idle time.
        boundaries = [[0, 0], *extended, [elapsed, elapsed]]
        remaining = [(right[0]-left[1], left[1]) for left, right in zip(boundaries, boundaries[1:])
                     if right[0] > left[1]]
        result["dispatch"] = dict(
            usable=len(pending), excluded=len(agents)-len(pending),
            first_reply_ms=summary(right-left for left, right in pending),
            before_first_pending_ms=before, between_pending_ms=between,
            between_unattributed_ms=result["between_ms"]-between,
            longest_between_pending_ms=in_longest, pending_outside_spans_ms=outside,
            unattributed_ms=sum(length for length, _ in remaining),
            longest_unattributed=[
                dict(start_offset_ms=at, end_offset_ms=at+length, duration_ms=length)
                for length, at in sorted(remaining, reverse=True)[:4]
            ])
    return result


def analyze(job):
    start, elapsed = ms(job.get("run_started_ms")), ms(job.get("run_elapsed_ms"))
    before = None
    if start is not None and job.get("created_at"):
        try:
            created = datetime.fromisoformat(job["created_at"].replace("Z", "+00:00"))
            if created.tzinfo is not None:
                before = ms(start - round(created.timestamp()*1000))
        except (ValueError, TypeError, OverflowError, OSError):
            pass
    activity = job.get("agent_activity") or {}
    report = job.get("report") or {}
    timing = report.get("timings_ms") or {}
    units = [u for u in report.get("units") or [] if isinstance(u, dict)]
    calls = [c for u in units for c in u.get("calls") or [] if isinstance(c, dict)]
    return {
        "running": job.get("status") == "running",
        "created_to_start_ms": before,
        "run_elapsed_ms": elapsed,
        "reported_ms": {key: ms(timing.get(key)) for key in
                        ("setup", "queue", "upload", "extract", "wait", "backoff", "report", "total")
                        if ms(timing.get(key)) is not None},
        "activity": {key: ms(activity.get(key)) for key in
                     ("parents", "delegations", "mapped", "missing", "skipped", "events", "peak", "window_ms")},
        "child_spans": intervals(activity, start, elapsed),
        "observed_units": len(units),
        "observed_calls": len(calls),
        "call_times": {key: summary(c.get(key) for c in calls)
                       for key in ("duration_ms", "first_event_ms", "first_text_ms")},
    }


def fetch(link):
    # Accept a browser URL, or a UUID when run inside the web container.
    if "://" not in link:
        link = "http://127.0.0.1:8765/#/audits/" + str(UUID(link))
    url = urlsplit(link)
    if url.scheme not in ("http", "https") or not url.hostname or url.username is not None:
        raise ValueError
    if url.path not in ("", "/") or url.query:
        raise ValueError
    match = re.fullmatch(r"/audits/([A-Fa-f0-9-]+)(?:/[^?]*)?(?:\?.*)?", url.fragment)
    if not match:
        raise ValueError
    task = str(UUID(match[1]))
    client = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    conn = client(url.hostname, url.port, timeout=30)
    try:
        conn.request("GET", "/api/audits/" + task)
        response = conn.getresponse()
        if response.status != 200:
            raise SystemExit(f"HTTP {response.status}，请检查任务是否存在、服务地址及访问权限。")
        return json.load(response)
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="只读汇总单个任务的时间数据，单位为毫秒。")
    parser.add_argument("task", help="任务详情完整网址，或在 Web 容器内传任务 UUID")
    try:
        print(json.dumps(analyze(fetch(parser.parse_args().task)), indent=2))
    except (ValueError, OSError, http.client.HTTPException, AttributeError, TypeError):
        raise SystemExit("无法读取任务计时，请检查任务链接、网络和接口返回格式。") from None
