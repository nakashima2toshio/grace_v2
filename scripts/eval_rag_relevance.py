#!/usr/bin/env python3
"""検索結果の判定（RAG 適合性の判定・`grace/relevance.py`）だけの評価。

## なぜ必要か

社内検索のあと、軽量モデルが「この検索結果で質問に答えられるか」を決める。足りるのに「足りない」と言えば
余計な Web 検索が走り、足りないのに「足りる」と言えば必要な Web 検索をしない。
回答まで流すと検索語も回答も毎回変わるので、質問と検索結果の文を固定して、判定だけを繰り返す。

## ⚠️ 課金される

既定（40 問 × 5 回 × 3 種類 = 600 回）で約 $0.15 の見積もり。Qdrant と Gemini の API キーは要らない。

## 使い方

    # 課金なし: 問題ファイルの書式だけを確かめる
    PYTHONPATH=. python3 scripts/eval_rag_relevance.py --check

    # 前の判定・案 1・案 2 を各 5 回流して比べ、合格の基準に照らす
    PYTHONPATH=. python3 scripts/eval_rag_relevance.py

    # 本番の指示文だけを測る（モデルを変えたときなど）
    PYTHONPATH=. python3 scripts/eval_rag_relevance.py --variants plan1

| 種類 | 内容 |
|---|---|
| `before` | 2026-12-29 まで使っていた判定（YES / NO を答えさせ、返事に YES の文字があるかを見る）。比べる相手として残す |
| `plan1` | `grace.relevance.RELEVANCE_PROMPT`（事項ごとに根拠 → 可否） |
| `plan2` | `plan1` に、計算で出せる場合と「A 以上」の場合の 2 行を足したもの |
| `plan3` | 1 回目の測定の間違いを見て直したもの。聞かれていない事項を足さない・答えられるとみなす場合を 4 つ挙げる（既定では流さない） |

結果は `logs/eval/rag_relevance_<日時>/` の `results.jsonl`・`summary.json`。

## 問題ファイル（`scripts/eval_cases/rag_relevance.csv`）

| 列 | 内容 |
|---|---|
| `id` / `split` | 一意な名前 / `tune`（間違いを読んで指示文を直すため）・`check`（直し終えてから確かめるため） |
| `vertical` | 業界。担当範囲の文を指示文へ入れるのに使う |
| `question` / `snippet` | 判定へ渡す質問と、整形済みの検索結果 |
| `expected` | `sufficient`（足りる）/ `insufficient`（足りない） |
| `note` | 正解の理由 |

⚠️ `check` の問題は、どれを間違えたかを画面に出さない（数だけ出す）。読んで直すと、確かめる役に立たなくなる。
⚠️ 問題の文を指示文に書かない（`tests/test_eval_rag_relevance.py` が検査する）。

説明書: `scripts/docs/eval_rag_relevance.md`
"""
from __future__ import annotations

import argparse
import copy
import csv
import json
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from statistics import mean
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from grace.relevance import RELEVANCE_PROMPT, judge_relevance  # noqa: E402
from scripts.eval_no_info_judge import preflight  # noqa: E402
from scripts.eval_support import OUT_DIR, _positive_int  # noqa: E402

CASES_PATH = ROOT / "scripts" / "eval_cases" / "rag_relevance.csv"
COLUMNS = ("id", "split", "vertical", "question", "snippet", "expected", "note")
SPLITS = ("tune", "check")
VERTICALS = ("gov", "saas", "ec")
LABELS = {True: "sufficient", False: "insufficient", None: "error"}

# 合格の基準（測る前に決めた値。説明書 §2）
MIN_ACCURACY = 0.95
MAX_MEAN_SECONDS = 2.5
MUST_PASS = "ec-hop-04"   # 保存ログで繰り返し誤っていた問題

_STEP3 = "3. evidence からその事項に答えられるなら satisfied を true、主題が異なる・根拠にならないなら false にする\n"
PLAN2_PROMPT = RELEVANCE_PROMPT.replace(_STEP3, _STEP3 + (
    "   - 検索結果の数字から計算で出せるなら、答えられるとみなす\n"
    "   - 対象が「A 以上」のように限られているなら、それより下は対象外と答えられるとみなす\n"
))

# 1 回目の測定（2026-12-29）の間違いを見て直した案。聞かれていない事項を足して「満たさない」と付けていた
_STEP1 = "1. 質問が尋ねている事項を items に分けて並べる（1 つなら 1 件）\n"
PLAN3_PROMPT = RELEVANCE_PROMPT.replace(_STEP1, _STEP1 + (
    "   質問が答えを求めている事項だけを並べる。検索結果に書いてあるだけの事項、質問が前提として述べているだけの事項、\n"
    "   尋ねられていない細部（手順・条件・背景など）は足さない\n"
)).replace(_STEP3, (
    "3. evidence からその事項に答えられるなら satisfied を true にする。次の場合も答えられるとみなす\n"
    "   - 検索結果の数字や日付の決まりから、計算や当てはめで出せる\n"
    "   - 対象が「A 以上」のように限られていて、それより下は対象外と分かる\n"
    "   - 質問の思い込みと違う内容が書いてあり、正しい内容を答えられる\n"
    "   - 一律の値は無いが、どう決まるかが書いてある\n"
    "   主題が異なる・尋ねている事柄そのものが書かれていないなら satisfied を false にする\n"
))

# 2026-12-29 まで `Executor._evaluate_rag_relevance()` が使っていた指示文（比べる相手。直さない）
BEFORE_PROMPT = """以下の【検索結果】が、【ユーザーの質問】に答えるための根拠として使えるかを判定してください。

【担当範囲】
{scope}

【判定基準】
- 質問が複数の事項を尋ねている場合は、事項ごとに判定する
- 質問に担当範囲外の事項が含まれる場合、その事項は判定に含めない
- 判定対象の事項について、回答の根拠になる情報が検索結果に含まれていれば使える
- 判定対象の事項に対して、主題が異なる・根拠にならない場合は使えない

【ユーザーの質問】
{query}

【検索結果】
{snippet}

判定対象の事項をすべて満たせる場合は YES、満たせない事項が残る場合は NO とだけ回答してください。"""


@dataclass(frozen=True)
class Case:
    id: str
    split: str
    vertical: str
    question: str
    snippet: str
    expected: str
    note: str


# 判定 1 回: 問題 → （足りるか。判定できなければ None, モデルの出力）
Judge = Callable[[Case], Tuple[Optional[bool], Any]]


def load_cases(path: Path) -> List[Case]:
    """CSV を読み、書式の誤りをまとめて ValueError にする。"""
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if tuple(reader.fieldnames or ()) != COLUMNS:
            raise ValueError(f"{path.name}: 列は {','.join(COLUMNS)} にする（今: {reader.fieldnames}）")
        cases = [Case(*((row[c] or "").strip() for c in COLUMNS)) for row in reader]

    problems = []
    for c in cases:
        if not (c.id and c.question and c.snippet and c.note):
            problems.append(f"{c.id or '（id なし）'}: 空の列がある")
        for name, value, allowed in (("split", c.split, SPLITS), ("vertical", c.vertical, VERTICALS),
                                     ("expected", c.expected, ("sufficient", "insufficient"))):
            if value not in allowed:
                problems.append(f"{c.id}: {name} は {' / '.join(allowed)}（今: {value!r}）")
    problems += [f"id が重複: {i}" for i, n in Counter(c.id for c in cases).items() if n > 1]
    if not cases:
        problems.append("問題が 1 件も無い")
    if problems:
        raise ValueError(f"{path.name} の誤り:\n  " + "\n  ".join(problems))
    return cases


# ---------------------------------------------------------------------------
# 判定（3 種類）
# ---------------------------------------------------------------------------
def _scope(vertical: str) -> str:
    from backend.app.core.verticals import PROFILES

    return PROFILES[vertical].build_prompt_addendum()


def make_judge(variant: str, config: Any, model: str) -> Judge:
    """種類の名前から、判定 1 回を行う関数を作る。"""
    if variant == "before":
        def before(case: Case) -> Tuple[Optional[bool], Any]:
            from grace.llm_compat import create_chat_client

            try:
                response = create_chat_client(config).models.generate_content(
                    model=model,
                    contents=BEFORE_PROMPT.format(
                        scope=_scope(case.vertical), query=case.question, snippet=case.snippet),
                    config={"temperature": 0.0, "max_output_tokens": 256},
                )
            except Exception as e:
                return None, f"{type(e).__name__}: {e}"
            answer = (response.text or "").strip()
            return ("YES" in answer.upper()) if answer else None, answer
        return before

    prompt = {"plan1": RELEVANCE_PROMPT, "plan2": PLAN2_PROMPT, "plan3": PLAN3_PROMPT}[variant]

    def plan(case: Case) -> Tuple[Optional[bool], Any]:
        result = judge_relevance(
            config, model, case.question, case.snippet, _scope(case.vertical), prompt)
        if result is None:
            return None, ""
        return result.relevant, [i.model_dump() for i in result.items]
    return plan


def run_all(
    cases: Sequence[Case], repeat: int, judges: Dict[str, Judge], out: Path, workers: int = 8,
) -> List[Dict[str, Any]]:
    """全問 × `repeat` 回 × 種類を、`workers` 本ずつ並べて流す。結果は問題の順に書く。"""
    def one(job: Tuple[int, str, Case]) -> Dict[str, Any]:
        run, variant, case = job
        t0 = time.monotonic()
        verdict, output = judges[variant](case)
        return {"variant": variant, "id": case.id, "split": case.split, "run": run,
                "expected": case.expected, "verdict": LABELS[verdict],
                "seconds": round(time.monotonic() - t0, 2), "output": output}

    # 種類を交互に並べ、API の混み具合が 1 つの種類だけに偏らないようにする
    jobs = [(run, v, c) for run in range(1, repeat + 1) for c in cases for v in judges]
    rows: List[Dict[str, Any]] = []
    with (out / "results.jsonl").open("w", encoding="utf-8") as f, ThreadPoolExecutor(workers) as pool:
        for row in pool.map(one, jobs):
            rows.append(row)
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            if len(rows) % 100 == 0:
                print(f"  {len(rows)} / {len(jobs)} 回", flush=True)
    return rows


# ---------------------------------------------------------------------------
# 集計
# ---------------------------------------------------------------------------
def _accuracy(rows: Sequence[Dict]) -> Optional[float]:
    """正解の割合。判定できなかった回は**不正解**に数える（基準で甘くならないように）。"""
    return round(mean(r["verdict"] == r["expected"] for r in rows), 3) if rows else None


def summarize(rows: Sequence[Dict]) -> Dict[str, Any]:
    """1 種類ぶんの結果をまとめる。"""
    def by(split: Optional[str], expected: str) -> Optional[float]:
        return _accuracy([r for r in rows if r["expected"] == expected and split in (None, r["split"])])

    wrong = Counter(r["id"] for r in rows if r["split"] == "tune" and r["verdict"] != r["expected"])
    return {
        "runs": len(rows),
        "errors": sum(r["verdict"] == "error" for r in rows),
        "sufficient": by(None, "sufficient"),
        "insufficient": by(None, "insufficient"),
        "by_split": {s: {e: by(s, e) for e in ("sufficient", "insufficient")} for s in SPLITS},
        "must_pass": _accuracy([r for r in rows if r["id"] == MUST_PASS]),
        "mean_seconds": round(mean(r["seconds"] for r in rows), 2) if rows else None,
        "wrong_tune": dict(wrong.most_common()),
    }


def judge_criteria(summary: Dict[str, Any], before: Optional[Dict[str, Any]]) -> List[Tuple[str, bool]]:
    """合格の基準ごとの可否。`before`（前の判定）が無ければ、比べる項目は出さない。"""
    def at_least(value: Optional[float], floor: float) -> bool:
        return value is not None and value >= floor

    checks = [
        (f"「足りる」の正解が {MIN_ACCURACY:.0%} 以上", at_least(summary["sufficient"], MIN_ACCURACY)),
        (f"{MUST_PASS} が毎回正解", at_least(summary["must_pass"], 1.0)),
        (f"「足りない」の正解が {MIN_ACCURACY:.0%} 以上", at_least(summary["insufficient"], MIN_ACCURACY)),
        ("判定できなかった回が 0", summary["errors"] == 0),
        (f"平均 {MAX_MEAN_SECONDS} 秒以下",
         summary["mean_seconds"] is not None and summary["mean_seconds"] <= MAX_MEAN_SECONDS),
    ]
    if before is not None:
        checks.append(("「足りない」の正解が前の判定より下がらない",
                       at_least(summary["insufficient"], before["insufficient"] or 0.0)))
    return checks


def format_report(summaries: Dict[str, Dict[str, Any]]) -> str:
    def pct(x: Optional[float]) -> str:
        return "—" if x is None else f"{x:.1%}"

    lines = ["種類     足りる  足りない  | 直す用 足りる/足りない | 確認用 足りる/足りない | 平均秒 判定不能"]
    for name, s in summaries.items():
        t, c = s["by_split"]["tune"], s["by_split"]["check"]
        lines.append(
            f"{name:8} {pct(s['sufficient']):>6} {pct(s['insufficient']):>6}   | "
            f"{pct(t['sufficient']):>6} / {pct(t['insufficient']):>6}       | "
            f"{pct(c['sufficient']):>6} / {pct(c['insufficient']):>6}       | "
            f"{s['mean_seconds']:>5} {s['errors']:>5}")
    for name, s in summaries.items():
        wrong = ", ".join(f"{i}×{n}" for i, n in s["wrong_tune"].items()) or "なし"
        lines.append(f"\n[{name}] 直す用の問題で間違えた回数: {wrong}")
        if name == "before":
            continue
        checks = judge_criteria(s, summaries.get("before"))
        lines += [f"  {'✅' if ok else '❌'} {label}" for label, ok in checks]
        lines.append(f"  → {'合格' if all(ok for _, ok in checks) else '不合格'}")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="検索結果の判定だけの評価（⚠️ 実 LLM を呼ぶので課金される）")
    parser.add_argument("--cases", type=Path, default=CASES_PATH, help="問題ファイル")
    parser.add_argument("--check", action="store_true", help="問題ファイルの書式だけを確かめる（課金なし）")
    parser.add_argument("--variants", nargs="+", choices=("before", "plan1", "plan2", "plan3"),
                        default=["before", "plan1", "plan2"], help="測る種類（既定は before plan1 plan2）")
    parser.add_argument("--repeat", type=_positive_int, default=5, help="全問を N 周する（既定 5）")
    parser.add_argument("--workers", type=_positive_int, default=8, help="同時に呼ぶ数（既定 8）")
    parser.add_argument("--out", type=Path, help="出力先（既定: logs/eval/rag_relevance_<日時>）")
    args = parser.parse_args(argv)

    out = args.out or OUT_DIR / f"rag_relevance_{datetime.now():%Y%m%d_%H%M%S}"
    try:
        cases = load_cases(args.cases)
    except (OSError, ValueError) as e:
        print(f"❌ {e}")
        return 2
    counts = Counter((c.split, c.expected) for c in cases)
    print(f"{args.cases.name}: {len(cases)} 問（" + "・".join(
        f"{s} 足りる {counts[s, 'sufficient']} / 足りない {counts[s, 'insufficient']}" for s in SPLITS) + "）")
    if args.check:
        return 0
    if out.exists():
        print(f"❌ 出力先が既にある: {out}\n   前の結果は消さない。別の --out にする（何も流していない）")
        return 2
    preflight()

    from grace.config import get_config
    from grace.usage import UsageTracker, attach_usage_tracker, format_usage

    config, tracker = copy.deepcopy(get_config()), UsageTracker()
    attach_usage_tracker(config, tracker)
    model = config.executor.relevance_check_model or config.llm.light_model

    out.mkdir(parents=True)
    variants = list(dict.fromkeys(args.variants))
    rows = run_all(cases, args.repeat, {v: make_judge(v, config, model) for v in variants}, out, args.workers)
    summaries = {v: summarize([r for r in rows if r["variant"] == v]) for v in variants}
    (out / "summary.json").write_text(json.dumps(
        {"model": model, "cases_file": args.cases.name, "repeat": args.repeat, "workers": args.workers,
         "variants": summaries, "usage": tracker.summary()}, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n" + format_report(summaries))
    print(f"\n{format_usage(tracker.summary())}\n結果: {out}")
    return 1 if any(s["errors"] for s in summaries.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
