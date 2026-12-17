#!/usr/bin/env bash
# 評価をまとめて 1 回で流す（⚠️ 課金される）。結果は 1 つのフォルダに出る。
#
#   bash scripts/eval_batch.sh                    # 全部（Review 22 本 + Support の確認 1 問）
#   bash scripts/eval_batch.sh retry ID,ID,...    # 2 回目: Review の落ちた文書だけ
#
# 出力: logs/eval/batch_<日時>/（review/・support_api06/・各ログ・summary.txt）
# 上限: Review $2.5・Support $0.5（どちらも --max-cost。達したら止まる）
set -u
cd "$(dirname "$0")/.."
export PYTHONPATH=.
OUT="logs/eval/batch_$(date +%Y%m%d_%H%M%S)"
mkdir -p "$OUT"

if [ "${1:-}" = "retry" ]; then
  python3 scripts/eval_review.py --ids "${2:?落ちた文書の id をカンマ区切りで渡す}" --max-cost 1.5 \
    --out "$OUT/review" 2> "$OUT/review.log" | tee "$OUT/summary.txt"
else
  {
    echo "### GRACE-Review（22 本・1 回）"
    python3 scripts/eval_review.py --max-cost 2.5 --out "$OUT/review" 2> "$OUT/review.log"
    echo
    echo "### GRACE-Support: 検索の修正（#338）の確認（saas api-06・1 回）"
    python3 scripts/eval_support.py --vertical saas --ids api-06 --max-cost 0.5 \
      --out "$OUT/support_api06" 2> "$OUT/support_api06.log"
  } | tee "$OUT/summary.txt"
fi
echo
echo "終わりました。結果: $OUT"
