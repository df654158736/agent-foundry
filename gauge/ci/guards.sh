#!/usr/bin/env bash
# SPEC-EVAL-001 §14.3 三条硬守卫。zhice CI 调用本脚本；抽仓后原样带走。
set -euo pipefail
cd "$(dirname "$0")/.."
pin=ac0f283b6da4d35c6116516f5df99a8b289846246e09b21a3fd2f37e3a071b40
baseline=ci/baseline.json
store=.runs/pytest
export PYTHONPATH="..${PYTHONPATH:+:${PYTHONPATH}}"
if [[ $# == 1 && $1 == --resume ]]; then
  exec .venv/bin/python3 -m foundry quality status --suite packages --python .venv/bin/python3 \
    --baseline "$baseline" --baseline-sha256 "$pin" --store "$store"
elif [[ $# != 0 ]]; then
  echo "Usage: bash ci/guards.sh [--resume]" >&2
  exit 2
fi

# 守卫 1：核心目录禁止出现接入方名词（出现即红）
if grep -rnE "reasoning_decision_plane|onto_intelligence|zhice" packages --include="*.py" --include="*.toml"; then
  echo "GUARD-1 FAILED: 核心目录出现接入方名词" >&2; exit 1
fi
echo "GUARD-1 OK: 无接入方名词"

# 守卫 3：recorder 运行时依赖白名单（pydantic；extras 才允许 langchain-core / fastapi）
deps=$(python3 - <<'PY'
import tomllib
with open("packages/agentgauge-recorder/pyproject.toml","rb") as f:
    t = tomllib.load(f)
print("\n".join(t["project"]["dependencies"]))
PY
)
if echo "$deps" | grep -vE '^(pydantic)([><=~!].*)?$' | grep -q .; then
  echo "GUARD-3 FAILED: recorder 运行时依赖超出白名单: $deps" >&2; exit 1
fi
echo "GUARD-3 OK: recorder 依赖白名单"

# 守卫 2：两个包的测试不起任何外部服务即通过（由测试自身保证：禁网由 conftest 拦截）
uv run --locked --all-packages .venv/bin/python3 -m pytest packages -q \
  -p foundry.pytest_plugin --foundry-suite packages --foundry-baseline "$baseline" \
  --foundry-sha256 "$pin" --foundry-store "$store"
echo "GUARD-2 OK: 测试离线通过"
