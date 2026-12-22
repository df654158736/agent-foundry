"""Optional evaluation-side user responses, never visible as evaluation code to the agent."""
import json

from .project import extension


def valid_step(step):
    return (isinstance(step, str) and bool(step.strip())) or (
        isinstance(step, dict) and set(step) == {"respond"}
        and isinstance(step["respond"], str) and bool(step["respond"].strip()))


def cases(root):
    items = json.loads((root / "evals/cases.json").read_text())
    if not isinstance(items, list) or not items:
        raise ValueError("场景集为空，请先补充 evals/cases.json")
    seen = set()
    for case in items:
        if not isinstance(case, dict) or not isinstance(case.get("id"), str) or not case["id"].strip():
            raise ValueError("用例缺少 id")
        if case["id"] in seen:
            raise ValueError("用例 id 重复")
        seen.add(case["id"])
        if not isinstance(case.get("turns"), list) or not case["turns"] or not all(valid_step(turn) for turn in case["turns"]) or not isinstance(case["turns"][0], str):
            raise ValueError("每个用例需要非空 turns")
    return items


def user_prompt(root, step, transcript):
    if isinstance(step, str):
        return step
    if not transcript or not transcript[-1].get("answer"):
        raise ValueError("动态回应需要此前实际用户可见答复")
    # Only the already delivered user-facing exchange; no model trace, oracle or case expectations.
    driver = extension(root / "evals/driver.py")
    reply = driver.respond(step["respond"], tuple(dict(turn) for turn in transcript))
    if not isinstance(reply, str) or not reply.strip():
        raise ValueError("动态回应未提供合法非空用户消息")
    return reply
