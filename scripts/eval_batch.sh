#!/usr/bin/env bash
# 評価をまとめて 1 回で流す（⚠️ 課金される）。結果は 1 つのフォルダに出る。
#
#   bash scripts/eval_batch.sh                    # 全部（Review 22 本 + Support 10 問 + effort の比較 5 問）
#   bash scripts/eval_batch.sh retry ID,ID,...    # 2 回目: Review の落ちた文書だけ
#
# 出力: logs/eval/batch_<日時>/（review/・support_*/・effort_*/・各ログ・summary.txt）
# 上限: 合計 $1.5（Review $1.0・Support と effort は業界ごとに $0.11 / $0.13。--max-cost で止まる）
# 先に、応答スキーマ 6 種を 1 回ずつ小さな文で送る。API が受け付けなければ、そこで止める。
set -u
cd "$(dirname "$0")/.."
export PYTHONPATH=.
if ! curl -sf "${QDRANT_URL:-http://localhost:6333}/readyz" > /dev/null; then
  echo "Qdrant が起動していないので、何も流しません（課金なし）。"
  echo "起動: docker compose -f docker-compose/docker-compose.yml up -d"
  exit 1
fi
OUT="logs/eval/batch_$(date +%Y%m%d_%H%M%S)"
mkdir -p "$OUT"

if [ "${1:-}" = "retry" ]; then
  python3 scripts/eval_review.py --ids "${2:?落ちた文書の id をカンマ区切りで渡す}" --max-cost 1.5 \
    --out "$OUT/review" 2> "$OUT/review.log" | tee "$OUT/summary.txt"
  echo "終わりました。結果: $OUT"
  exit 0
fi

# support <出力名> <業界> <id,id,...> <上限 USD>
support() {
  echo
  echo "### $1（$2: $3）"
  python3 scripts/eval_support.py --vertical "$2" --ids "$3" --max-cost "$4" \
    --out "$OUT/$1" 2> "$OUT/$1.log"
}

echo "### 応答スキーマの確認"
python3 - 2> "$OUT/schemas.log" <<'PY' | tee "$OUT/schemas.txt"
import sys

from backend.app.core.question_refiner import RefinedQuestion
from backend.app.core.review_gates import DetectVerdict
from config import ModelConfig
from grace.config import GraceConfig
from grace.confidence import FinalEvaluationResult, GroundednessResponse
from grace.llm_compat import create_chat_client
from grace.schemas import AgentThought, ExecutionPlan

client = create_chat_client(GraceConfig())
light = {RefinedQuestion, FinalEvaluationResult}
failed = 0
for schema in (ExecutionPlan, AgentThought, GroundednessResponse, FinalEvaluationResult,
               RefinedQuestion, DetectVerdict):
    model = ModelConfig.LIGHT_MODEL if schema in light else ModelConfig.DEFAULT_MODEL
    try:
        text = client.models.generate_content(
            model=model, contents="「返品は何日以内ですか？」を題材に、形式どおりの例を短く 1 つ作ってください。",
            config={"response_schema": schema, "max_output_tokens": 1500},
        ).text
        schema.model_validate_json(text)
        print(f"OK  {schema.__name__}")
    except Exception as e:
        failed += 1
        print(f"NG  {schema.__name__}: {type(e).__name__}: {str(e)[:300]}")
sys.exit(1 if failed else 0)
PY
if [ "${PIPESTATUS[0]}" -ne 0 ]; then
  echo "応答スキーマの確認に失敗したので、評価は流しません。結果: $OUT"
  exit 1
fi

{
  echo
  echo "### GRACE-Review（22 本・1 回）"
  python3 scripts/eval_review.py --max-cost 1.0 --out "$OUT/review" 2> "$OUT/review.log"

  support support_gov gov ans-13,ans-14,fp-01,inc-01,nk-01 0.11
  support support_ec ec ans-11,ans-12,kw-01,inc-04,nk-02 0.11

  # 回答生成と根拠検証の effort だけを上げて、上の 10 問のうち推論が要る 5 問を流す
  export GRACE_LLM_REASONING_EFFORT=medium GRACE_LLM_GROUNDEDNESS_EFFORT=medium
  support effort_gov gov ans-13,ans-14 0.13
  support effort_ec ec ans-11,ans-12,nk-02 0.13
} | tee "$OUT/summary.txt"
echo
echo "終わりました。結果: $OUT"
