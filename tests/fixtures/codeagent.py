#!/usr/bin/env python3
"""Synthetic CodeAgent process. Only used by tests."""
import json
import os
import sys
import time
from pathlib import Path
from uuid import uuid4

if "--version" in sys.argv:
    print("CodeAgent 1.2615.02.05")
    raise SystemExit
if "--help" in sys.argv:
    print("-p --tools --output-format --verbose --strict-mcp-config --mcp-config "
          "--setting-sources --disable-slash-commands --resume --include-partial-messages")
    raise SystemExit
args = sys.argv[1:]
assert args[args.index("--tools") + 1] == ""
assert args[args.index("--output-format") + 1] == "stream-json"
assert args[args.index("--setting-sources") + 1] == "user"
assert json.loads(args[args.index("--mcp-config") + 1]) == {"mcpServers": {}}
assert {"--strict-mcp-config", "--disable-slash-commands", "--verbose", "-p"} <= set(args)
assert "--model" not in args and "AUDIT_CODEAGENT_KEY" not in os.environ
assert os.environ["DISABLE_AUTOUPDATER"] == "1"
prompt = sys.stdin.read()
resume = "--resume" in args
identity = args[args.index("--resume") + 1] if resume else str(uuid4())
if resume:
    assert Path("session").read_text() == identity
else:
    Path("session").write_text(identity)


def emit(**event):
    print(json.dumps(event), flush=True)


emit(type="system", subtype="init", session_id=identity, tools=[], model="fixture/policy")
if "WAIT_FOR_IDLE" in prompt:
    while True:
        print("synthetic", file=sys.stderr, flush=True)
        emit(type="rate_limit_event")
        time.sleep(0.05)
emit(type="stream_event", event={"delta": {"type": "text_delta", "text": "private-text"}})
emit(type="assistant", message={"content": [{"type": "text", "text": "not-a-final-answer"}]})
answer = {"checks": [{"control_id": "LOG-MIN", "status": "NOT_APPLICABLE", "observation": "无日志。"}]}
if "POLICY_SAMPLE" in prompt:
    answer = {"checks": [{"control_id": "LOG-MIN", "status": "VIOLATION", "observation": "模拟偏差。",
                          "references": [{"path": "sample.py", "line": 1, "quote": "NOTICE"}]}]}
if "CORRECTION_SAMPLE" in prompt:
    answer = {}
if '"ready":true' in prompt:
    answer = {"ready": True}
emit(type="result", sessionId=identity, subtype="success", is_error=False, result=json.dumps(answer),
     usage={"input_tokens": 8, "output_tokens": 3, "other": "private-text"})
if "EXIT_NONZERO" in prompt:
    sys.exit(2)
