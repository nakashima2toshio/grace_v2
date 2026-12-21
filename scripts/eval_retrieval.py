#!/usr/bin/env python3
"""検索だけの評価。正しい出典が、GRACE-Support の検索で何位に来るかを数える。

## なぜ必要か

リランカー（検索の候補を並べ直す部品）を入れる前に、今の検索の実力を知りたい。
正しい文書がすでに上位に来ているなら、並べ直しても回答は良くならない。
`scripts/eval_support.py` は回答まで作るので 1 問ごとに LLM 代がかかり、検索の良し悪しだけを取り出せない。
このスクリプトは検索だけを流すので、LLM を呼ばない（Embedding と Qdrant だけ）。

## 使い方

    # 費用なし: 問題ファイルと、正しい出典が Qdrant にあるかだけを確かめる（Qdrant は読み取りだけ）
    PYTHONPATH=. python3 scripts/eval_retrieval.py --check

    # 今の検索を測る（3 業界・答えがある問題すべて。Embedding だけ・1 セント未満）
    PYTHONPATH=. python3 scripts/eval_retrieval.py

    # 前の結果と、問題ごとの順位を比べる
    PYTHONPATH=. python3 scripts/eval_retrieval.py --baseline logs/eval/retrieval_all_20261221-153000.json

問題は `scripts/eval_cases/support_<業界>.csv` のうち `expected` が `answer` の行。
`source`（正しい出典にした社内ナレッジの質問文）と、検索結果の `payload.question` が一致すれば当たりとする。

## 数えるもの

| 項目 | 意味 |
|---|---|
| 1位 | 正しい出典が 1 位だった問題の数 |
| 5位以内 | 推論に渡る上位 `RAG_SEARCH_LIMIT` 件に入った問題の数。ここが減ると回答が悪くなる |
| 候補に入った | 足切りを通り、上位 N 件に切る前の候補に残った問題の数。並べ直しで救えるのはここまで |
| 平均の逆順位 | 1 位なら 1、2 位なら 0.5 …… 入らなければ 0。その平均（MRR） |

説明書: `scripts/docs/eval_retrieval.md`
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from scripts.eval_support import Case, load_cases

ROOT = Path(__file__).resolve().parents[1]
CASES_DIR = ROOT / "scripts" / "eval_cases"
OUT_DIR = ROOT / "logs" / "eval"
VERTICALS = ("gov", "saas", "ec")


# ---------------------------------------------------------------------------
# 問題と照合
# ---------------------------------------------------------------------------
def answer_cases(vertical: str) -> List[Case]:
    """`support_<業界>.csv` のうち、答えがある問題（`source` を持つ）だけを返す。"""
    cases = load_cases(CASES_DIR / f"support_{vertical}.csv")
    return [c for c in cases if c.expected == "answer"]


def _question_of(result: Dict[str, Any]) -> str:
    payload = result.get("payload") or {}
    return str(payload.get("question") or result.get("question") or "").strip()


def rank_of(source: str, results: Iterable[Dict[str, Any]]) -> Optional[int]:
    """正しい出典が何位か（1 から）。無ければ None。"""
    target = source.strip()
    for i, r in enumerate(results, start=1):
        if _question_of(r) == target:
            return i
    return None


def summarize(rows: List[Dict[str, Any]], keep: int) -> Dict[str, Any]:
    """問題ごとの順位から、1 位・上位 keep 件以内・候補に入った数と平均の逆順位を出す。"""
    n = len(rows)
    ranks = [r["rank"] for r in rows]
    return {
        "cases": n,
        "top1": sum(1 for x in ranks if x == 1),
        "top_keep": sum(1 for x in ranks if x is not None and x <= keep),
        "in_pool": sum(1 for r in rows if r["pool_rank"] is not None),
        "mrr": round(sum(1.0 / x for x in ranks if x) / n, 3) if n else 0.0,
    }


# ---------------------------------------------------------------------------
# 検索
# ---------------------------------------------------------------------------
def _collections(vertical: str) -> List[str]:
    from backend.app.core.verticals import PROFILES

    return list(PROFILES[vertical].collections)


def evaluate(vertical: str, config: Any) -> List[Dict[str, Any]]:
    """1 業界の問題を検索し、問題ごとの順位を返す。"""
    from grace.tools import RAGSearchTool

    tool = RAGSearchTool(config)
    collections = _collections(vertical)
    rows = []
    for case in answer_cases(vertical):
        res = tool.execute(case.question, allowed_collections=collections)
        results = list(res.output or []) if res.success else []
        pool = list(tool.last_candidates)
        top = results[0] if results else {}
        rows.append({
            "vertical": vertical,
            "id": case.id,
            "question": case.question,
            "source": case.source,
            "rank": rank_of(case.source, results),
            "pool_rank": rank_of(case.source, pool),
            "results": len(results),
            "pool": len(pool),
            "top1_question": _question_of(top) if top else "",
            "top1_score": round(float(top.get("score", 0.0)), 4) if top else None,
            "error": "" if res.success else (res.error or ""),
        })
    return rows


def preflight() -> Optional[str]:
    """Embedding と Qdrant が使えるかを先に確かめる。

    ⚠️ 検索ツールは Embedding や Qdrant の失敗を「0 件」として返す。確かめずに流すと、
    キーが無効でも「正しい出典が入らなかった」と数えてしまう。
    """
    try:
        from qdrant_client_wrapper import embed_query

        if not embed_query("テスト"):
            return "Embedding が空でした"
    except Exception as e:  # noqa: BLE001 - 理由をそのまま見せる
        return f"Embedding が使えません: {e}"
    try:
        from qdrant_client import QdrantClient

        from grace.config import get_config

        QdrantClient(url=get_config().qdrant.url).get_collections()
    except Exception as e:  # noqa: BLE001
        return f"Qdrant につながりません: {e}"
    return None


def check(verticals: Sequence[str]) -> int:
    """費用なし: 問題ファイルと、正しい出典が Qdrant にあるかを確かめる（読み取りだけ）。"""
    from qdrant_client import QdrantClient

    from grace.config import get_config

    client = QdrantClient(url=get_config().qdrant.url)
    problems = 0
    for v in verticals:
        questions = set()
        for name in _collections(v):
            offset = None
            while True:
                points, offset = client.scroll(
                    name, limit=500, offset=offset, with_payload=["question"], with_vectors=False
                )
                questions |= {str((p.payload or {}).get("question", "")).strip() for p in points}
                if offset is None:
                    break
        cases = answer_cases(v)
        missing = [c.id for c in cases if c.source.strip() not in questions]
        problems += len(missing)
        print(f"{v:5} 問題 {len(cases):3}  文書 {len(questions):3}  出典が見つからない {missing or 'なし'}")
    return 1 if problems else 0


# ---------------------------------------------------------------------------
# 表示
# ---------------------------------------------------------------------------
def report(rows: List[Dict[str, Any]], keep: int, verticals: Sequence[str]) -> Dict[str, Any]:
    print(f"{'業界':4} {'問題':>4} {'1位':>4} {f'{keep}位以内':>6} {'候補に入った':>8} {'平均の逆順位':>8}")
    summary: Dict[str, Any] = {}
    for v in list(verticals) + ["all"]:
        part = rows if v == "all" else [r for r in rows if r["vertical"] == v]
        if not part:
            continue
        s = summarize(part, keep)
        summary[v] = s
        label = "合計" if v == "all" else v
        print(f"{label:5} {s['cases']:4} {s['top1']:5} {s['top_keep']:8} {s['in_pool']:12} {s['mrr']:12.3f}")

    below = [r for r in rows if r["rank"] is None or r["rank"] > 1]
    if below:
        print("\n1 位でなかった問題:")
        for r in below:
            where = f"{r['rank']} 位" if r["rank"] else (
                f"上位 {keep} 件の外（候補の {r['pool_rank']} 位）" if r["pool_rank"] else "候補に無い"
            )
            print(f"  {r['vertical']:4} {r['id']:8} {where}  1 位は「{r['top1_question']}」({r['top1_score']})")
    errors = [r for r in rows if r["error"]]
    if errors:
        print(f"\n⚠️ 検索が失敗した問題: {len(errors)} 件（{', '.join(r['id'] for r in errors)}）")
    return summary


def compare(rows: List[Dict[str, Any]], baseline: Path) -> None:
    before = {(r["vertical"], r["id"]): r for r in json.loads(baseline.read_text(encoding="utf-8"))["rows"]}
    changed = [
        (r, before[(r["vertical"], r["id"])])
        for r in rows
        if (r["vertical"], r["id"]) in before and before[(r["vertical"], r["id"])]["rank"] != r["rank"]
    ]
    print(f"\n{baseline.name} と比べて順位が変わった問題: {len(changed)} 件")
    for now, old in changed:
        print(f"  {now['vertical']:4} {now['id']:8} {old['rank']} → {now['rank']}")


def _embedding_cost(rows: List[Dict[str, Any]]) -> float:
    """Embedding 代の多めの見積もり（1 文字 = 1 トークンとみなす）。"""
    from config import ModelConfig

    price = ModelConfig.EMBEDDING_PRICING.get(ModelConfig.EMBEDDING_MODEL, 0.0)  # 1K トークンあたり
    return sum(len(r["question"]) for r in rows) / 1000 * price


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="検索だけの評価（LLM は呼ばない。Embedding だけ課金される）")
    parser.add_argument("--vertical", choices=VERTICALS + ("all",), default="all")
    parser.add_argument("--check", action="store_true", help="問題と Qdrant の文書が合っているかだけ（費用なし）")
    parser.add_argument("--baseline", type=Path, help="比べる相手の結果（logs/eval/retrieval_*.json）")
    parser.add_argument("--out", type=Path, help="出力先（既定: logs/eval/retrieval_<業界>_<日時>.json）")
    args = parser.parse_args(argv)
    verticals = VERTICALS if args.vertical == "all" else (args.vertical,)

    if args.check:
        return check(verticals)

    problem = preflight()
    if problem:
        print(f"⚠️ 測れません: {problem}", file=sys.stderr)
        return 2

    from agent_tools import AgentConfig
    from grace.config import get_config

    config = copy.deepcopy(get_config())
    keep = AgentConfig.RAG_SEARCH_LIMIT
    rows: List[Dict[str, Any]] = []
    for v in verticals:
        rows += evaluate(v, config)

    summary = report(rows, keep, verticals)
    cost = _embedding_cost(rows)
    out = args.out or OUT_DIR / (
        f"retrieval_{args.vertical}_{datetime.now():%Y%m%d-%H%M%S}.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "vertical": args.vertical,
        "keep": keep,
        "summary": summary,
        "embedding_cost_usd_upper": round(cost, 6),
        "rows": rows,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n費用: Embedding {len(rows)} 回（多めに見積もって ${cost:.4f}）  LLM $0")
    print(f"結果: {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}")
    if args.baseline:
        compare(rows, args.baseline)
    return 1 if any(r["error"] for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
