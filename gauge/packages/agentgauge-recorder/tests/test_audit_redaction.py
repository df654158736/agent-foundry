import json

from agentgauge_recorder import sanitize_for_audit


def test_requery_credentials_are_removed_from_structured_and_serialized_payloads():
    source = {
        "visuals": [{"spec": {"requeryToken": "fixture-requery-secret", "value": 12}}],
        "outputJson": json.dumps({
            "requery_token": "fixture-query-secret",
            "nested": json.dumps([{"resumeToken": "fixture-resume-secret", "rows": 3}]),
        }),
        "inputTokens": 42,
        "output_tokens": 7,
        "explanation": "plain text remains unchanged",
    }
    result = sanitize_for_audit(source)
    assert result["visuals"][0]["spec"] == {"requeryToken": "[REDACTED]", "value": 12}
    assert isinstance(result["outputJson"], str)
    payload = json.loads(result["outputJson"])
    assert payload["requery_token"] == "[REDACTED]"
    assert json.loads(payload["nested"]) == [{"resumeToken": "[REDACTED]", "rows": 3}]
    assert "fixture-" not in json.dumps(result)
    assert source["visuals"][0]["spec"]["requeryToken"] == "fixture-requery-secret"
    assert result["inputTokens"] == 42 and result["output_tokens"] == 7
    assert result["explanation"] == source["explanation"]


def test_json_carriers_preserve_nonsecret_semantics_and_legacy_config_shape():
    result = sanitize_for_audit({
        "outputJson": '{"rows":[],"value":0,"max_tokens":100}',
        "content": "[not structured JSON]",
        "agentConfigJson": '{"model":"fixture","api_key":"fixture-key"}',
    })
    assert json.loads(result["outputJson"]) == {"rows": [], "value": 0, "max_tokens": 100}
    assert result["content"] == "[not structured JSON]"
    assert result["agentConfigJson"] == {"model": "fixture", "api_key": "[REDACTED]"}
