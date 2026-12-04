"""Optional evaluation-side user responses, never visible as evaluation code to the agent."""
from .project import extension


def valid_step(step):
    return (isinstance(step, str) and bool(step.strip())) or (
        isinstance(step, dict) and set(step) == {"respond"}
        and isinstance(step["respond"], str) and bool(step["respond"].strip()))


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
