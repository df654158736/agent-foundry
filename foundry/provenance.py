"""Explicit evidence references for comparability; no claim of actual environment equivalence."""
import json

CONTEXT_FIELDS = ("data", "identity_scope", "model_config", "dependencies", "budget")


def load_context(path):
    if path is None:
        return None
    data = json.loads(path.read_text())
    if not isinstance(data, dict) or set(data) != set(CONTEXT_FIELDS):
        raise ValueError("context 需要 data/identity_scope/model_config/dependencies/budget 五个证据引用")
    if any(not isinstance(value, str) or not value.strip() for value in data.values()):
        raise ValueError("context 需要非空字符串引用；未知写 unknown，不得填入密钥")
    return data


def resource_summary(events, *, complete_observation=False):
    inputs = sum(e["kind"] == "model_input" for e in events)
    outputs = [e for e in events if e["kind"] == "model_output"]
    tools = sum(e["kind"] == "tool_request" for e in events)
    fields = {}
    for name in ("input_tokens", "output_tokens"):
        values = [(e.get("usage") or {}).get(name) for e in outputs]
        fields[name] = (sum(values) if complete_observation and inputs > 0 and len(values) == inputs and
                        all(type(v) is int and v >= 0 for v in values) else None)
    return {"llm_calls": inputs if inputs else None,
            "tool_calls": tools if tools or (complete_observation and inputs) else None,
            **fields}
