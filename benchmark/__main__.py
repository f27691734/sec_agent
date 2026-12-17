"""Evaluate synthetic owner-policy examples through the production workflow."""

import argparse
import hashlib
import json
import statistics
import tempfile
import time
from pathlib import Path
from zipfile import ZipFile

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from backend import review
from backend.contracts import Status
from backend.skill import ROOT, ReviewError, Text, load_controls

DEFAULT_CASES = Path(__file__).with_name("cases.json")


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case: Text
    control_id: Text
    expected: Status
    filename: str = Field(pattern=r"^[A-Za-z0-9_-]{1,120}\.[a-zA-Z0-9]{1,12}$")
    source: str = Field(min_length=1, max_length=review.MAX_UNIT_BYTES)


def load_cases(path: Path) -> list[Case]:
    try:
        cases = TypeAdapter(list[Case]).validate_json(path.read_bytes())
    except (OSError, ValidationError) as exc:
        raise ReviewError("请检查评测样本 JSON 和字段。") from exc
    if not cases or len({item.case for item in cases}) != len(cases):
        raise ReviewError("评测样本不能为空，且 case 必须唯一。")
    controls = load_controls()
    for item in cases:
        if item.control_id not in controls:
            raise ReviewError(f"样本 {item.case} 引用了未配置的规范。")
        if len(item.source.encode()) > review.MAX_UNIT_BYTES:
            raise ReviewError(f"样本 {item.case} 超过单元输入上限。")
    return cases


def run_case(filename: str, source: str) -> dict:
    # Keep case IDs and expected labels outside the model's workspace.
    with tempfile.TemporaryDirectory(dir=ROOT / "work") as directory:
        root = Path(directory).resolve()
        with ZipFile(root / "upload", "w") as archive:
            archive.writestr(filename, source)
        return review.review(root, "fixture.zip", lambda _: None)


def verdict(unit: dict, control_id: str) -> str:
    if control_id not in unit["control_ids"]:
        return "NOT_SELECTED"
    if unit["state"] != "completed":
        return "INVALID"
    return next((c["status"] for c in unit["checks"] if c["control_id"] == control_id), "INVALID")


def summarize(rows: list[dict]) -> dict:
    negatives = {"COMPLIANT", "NOT_APPLICABLE"}
    pairs = [(row["expected"], row["actual"]) for row in rows]
    return {
        "total": len(rows),
        "matched": sum(expected == actual for expected, actual in pairs),
        "false_positives": sum(e in negatives and a == "VIOLATION" for e, a in pairs),
        "false_negatives": sum(e == "VIOLATION" and a in negatives for e, a in pairs),
        "insufficient_evidence": sum(a == "INSUFFICIENT_EVIDENCE" for _, a in pairs),
        "not_selected": sum(a == "NOT_SELECTED" for _, a in pairs),
        "invalid": sum(a == "INVALID" for _, a in pairs),
        "median_ms": statistics.median(item["duration_ms"] for item in rows),
    }


def evaluate(cases: list[Case]) -> dict:
    rows = []
    identity = None
    for item in cases:
        start = time.monotonic()
        report = run_case(item.filename, item.source)
        current = (report["model"], report["revision"], report["controls_sha256"])
        if identity and current != identity:
            raise ReviewError("评测期间模型、技能或规范集发生变化，请重新评测。")
        identity = current
        actual = verdict(report["units"][0], item.control_id)
        rows.append({
            "case": item.case, "control_id": item.control_id, "expected": item.expected,
            "actual": actual, "match": actual == item.expected,
            "duration_ms": round((time.monotonic() - start) * 1000),
        })
    dataset = json.dumps([item.model_dump() for item in cases], sort_keys=True).encode()
    return {
        "model": identity[0], "skill_revision": identity[1], "controls_sha256": identity[2],
        "cases_sha256": hashlib.sha256(dataset).hexdigest(),
        "cases": rows, **summarize(rows),
        "by_control": {
            key: summarize([row for row in rows if row["control_id"] == key])
            for key in sorted({row["control_id"] for row in rows})
        },
    }


def main():
    parser = argparse.ArgumentParser(description="按规范评测合成样本")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES, help="内网样本 JSON 路径")
    args = parser.parse_args()
    try:
        result = evaluate(load_cases(args.cases))
    except ReviewError as error:
        raise SystemExit(f"评测未完成 · {error}") from error
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(result["matched"] != result["total"])


if __name__ == "__main__":
    raise SystemExit(main())
