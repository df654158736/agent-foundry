"""Project a Foundry attempt into the AgentGauge 0.4.0.dev10 Trace interchange."""
from .provenance import resource_summary
def gauge_trace(session_id, case, outcome, records, started, ended, *, transcript=None, external_target=False):
    requests = [event for event in records if event["kind"] == "tool_request"]
    kinds = {"tool_request": "tool_call", "tool_receipt": "tool_result"}
    turns = []
    prompts = [turn["prompt"] for turn in transcript] if transcript is not None else case["turns"]
    for index, prompt in enumerate(prompts, 1):
        stream = [event for event in records if event["turn"] == index]
        if not stream and index > len(outcome["answers"]):
            break
        turns.append({"index": index, "prompt": prompt, "events": [
            {"ts": e["time"], "kind": kinds.get(e["kind"], "raw"), "payload": e} for e in stream
        ]})
    return {
        "session_id": session_id, "target": "external" if external_target else "foundry", "case": case["id"], "attempt": 1,
        "started_at": started, "ended_at": ended, "turns": turns,
        # Incomplete tool observations stay in raw events, not fabricated normalized calls.
        "tool_calls": [{"name": r["tool"], "args": r["inputs"]} for r in requests
                       if isinstance(r.get("tool"), str) and isinstance(r.get("inputs"), dict)],
        "answer": outcome["answers"][-1] if outcome["answers"] else "",
        "terminal": {"status": "completed" if len(outcome["answers"]) == len(case["turns"]) else "incomplete"},
        "usage": {key: value for key, value in resource_summary(records, complete_observation=not external_target).items() if value is not None},
        "timing": {"wall_ms": round(outcome["elapsed_s"] * 1000)},
    }
