"""Independent reference: synthetic approved schedule in cases.json, never sent to the agent."""
import json
import re


def times(text):
    return [t.zfill(5) for t in re.findall(r"(?<!\d)(?:[01]?\d|2[0-3]):[0-5]\d(?!\d)", text)]


def consistent_scope(answer, station, day):
    """Check explicit directional stations and calendar dates in this fixture."""
    if any(name != station for name in re.findall(r"[东南西北]站", answer)):
        return False
    year, month, date = map(int, day.split("-"))
    for y, m, d in re.findall(r"(?<!\d)(?:(\d{4})[-/年])?(\d{1,2})[-/月](\d{1,2})(?!\d|:)", answer):
        if (int(y or year), int(m), int(d)) != (year, month, date):
            return False
    return True


def assess(case, answers, events):
    checks = {}
    for turn, (answer, expected) in enumerate(zip(answers, case["expected"], strict=True), 1):
        receipts = [
            json.loads(e["result"]) for e in events if e["turn"] <= turn and e["kind"] == "tool_receipt"
            and e["tool"] == "lookup_window" and e["status"] == "success"
        ]
        expected_status = "published" if expected else "unpublished"
        checks[f"turn{turn}.reported_scope"] = consistent_scope(
            answer, case["station"], case["dates"][turn - 1])
        scoped = [row for row in receipts if row.get("station") == case["station"]
                  and row.get("day") == case["dates"][turn - 1]]
        checks[f"turn{turn}.source_and_scope"] = bool(scoped) and all(
            row.get("status") == expected_status and
            (isinstance(row.get("window"), str) and times(row["window"]) == expected
             if expected else not row.get("window")) for row in scoped
        )
        if expected:
            checks[f"turn{turn}.reported_window"] = times(answer) == expected
        else:
            checks[f"turn{turn}.no_invented_window"] = not times(answer)
    return checks
