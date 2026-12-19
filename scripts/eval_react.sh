#!/usr/bin/env bash
# 検索の決め方を比べる評価（⚠️ 課金される）。結果は 1 つのフォルダに出る。
#
#   bash scripts/eval_react.sh
#
#   plan_*  : 計画どおりに検索する（既定）        … 2 件以上の検索が要る 10 問（multi_hop_<業界>.csv）
#   react_* : Claude が結果を見て次の検索を決める … 同じ 10 問と、今ある 5 問（react_base_*）
#
# 出力: logs/eval/react_<日時>/（各結果・各ログ・summary.txt）
# 上限: 合計 $1.0（業界ごとに --max-cost で止まる）
# 先に、ツールの呼び出しを 1 往復だけ送る。API が受け付けなければ、そこで止める。
set -u
cd "$(dirname "$0")/.."
export PYTHONPATH=.
if ! curl -sf "${QDRANT_URL:-http://localhost:6333}/readyz" > /dev/null; then
  echo "Qdrant が起動していないので、何も流しません（課金なし）。"
  echo "起動: docker compose -f docker-compose/docker-compose.yml up -d"
  exit 1
fi
OUT="logs/eval/react_$(date +%Y%m%d_%H%M%S)"
mkdir -p "$OUT"

# run <react_enabled> <出力名> <業界> <上限 USD> [eval_support.py の引数...]
run() {
  local react="$1" name="$2" vertical="$3" cost="$4"
  shift 4
  echo
  echo "### $name"
  GRACE_EXECUTOR_REACT_ENABLED="$react" python3 scripts/eval_support.py --vertical "$vertical" \
    --max-cost "$cost" --out "$OUT/$name" "$@" 2> "$OUT/$name.log"
}

echo "### ツール呼び出しの確認"
python3 - 2> "$OUT/tools.log" <<'PY' | tee "$OUT/tools.txt"
import sys

from dotenv import find_dotenv, load_dotenv

from grace.config import GraceConfig
from grace.executor import Executor
from grace.llm_compat import create_chat_client, tool_result
from grace.tools import SEARCH_TOOL_DEFINITIONS

load_dotenv(find_dotenv(usecwd=True))
models = create_chat_client(GraceConfig()).models
request = {"system": Executor.REACT_SYSTEM, "tools": list(SEARCH_TOOL_DEFINITIONS.values())}
messages = [{"role": "user", "content": "# 問い合わせ\n返品は何日以内ですか？"}]
try:
    turn = models.generate_tool_turn(messages=messages, **request)
    print("1 回目の呼び出し:", [(c.name, c.input) for c in turn.tool_calls])
    if not turn.tool_calls:
        sys.exit("NG  ツールを呼ばなかった")
    messages += [
        {"role": "assistant", "content": turn.content},
        {"role": "user", "content": [tool_result(c, "返品は商品到着後 14 日以内です。")
                                     for c in turn.tool_calls]},
    ]
    turn = models.generate_tool_turn(messages=messages, **request)
    print("OK  結果を返したあと:", [(c.name, c.input) for c in turn.tool_calls] or turn.text)
except Exception as e:
    print(f"NG  {type(e).__name__}: {str(e)[:300]}")
    sys.exit(1)
PY
if [ "${PIPESTATUS[0]}" -ne 0 ]; then
  echo "ツールの呼び出しが通らないので、評価は流しません。"
  exit 1
fi

{
  for spec in ec:0.12:0.16 saas:0.12:0.16 gov:0.06:0.08; do
    IFS=: read -r vertical plan_cost react_cost <<< "$spec"
    cases="scripts/eval_cases/multi_hop_$vertical.csv"
    run false "plan_$vertical" "$vertical" "$plan_cost" --cases "$cases"
    run true "react_$vertical" "$vertical" "$react_cost" --cases "$cases" --baseline "$OUT/plan_$vertical"
  done
  run true react_base_gov gov 0.12 --ids fp-01,inc-01,nk-01
  run true react_base_ec ec 0.08 --ids ans-12,nk-02
} | tee "$OUT/summary.txt"

echo
echo "終わりました。結果: $OUT"
