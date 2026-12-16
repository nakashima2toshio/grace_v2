#!/usr/bin/env python3
"""④' 「情報なし」判定器だけの評価。正解つきの「質問＋回答」を判定器へ渡し、間違いと揺れを数える。

## なぜ必要か

判定器（`gates.py::create_no_info_judge`）は、回答を軽量 LLM に読ませて answered / no_info を決める
（LLM-as-a-judge）。間違えると、答えられている回答を有人へ回すか、答えになっていない回答をそのまま返す。
`eval_support.py` でも結果は見えるが、回答の文面も毎回変わるので、回答と判定のどちらが揺れたのか分からない。
回答を固定して判定器だけを流せば、切り分けられる。1 回の呼び出しで済むので、費用もずっと小さい。

## ⚠️ 課金される

既定の 37 問 × 5 回で $0.044・1 回 0.9 秒（2026-12-16 の実測）。Qdrant と Gemini の API キーは要らない。

## 使い方

    # 課金なし: 問題ファイルの書式だけを確かめる
    PYTHONPATH=. python3 scripts/eval_no_info_judge.py --check

    # 今の判定器を測る（各 5 回）
    PYTHONPATH=. python3 scripts/eval_no_info_judge.py

    # gates.py を変えずに別のプロンプトを試し、前の結果と比べる
    PYTHONPATH=. python3 scripts/eval_no_info_judge.py --prompt-file 案.txt --baseline logs/eval/no_info_judge_…

    # プロンプトを直し終えたら、直すときに見ていない問題で確かめる
    PYTHONPATH=. python3 scripts/eval_no_info_judge.py --cases scripts/eval_cases/no_info_judge_check.csv

結果は `logs/eval/no_info_judge_<日時>/` の `results.jsonl`（モデルの出力つき）・`summary.json` と、そのとき使った `prompt.txt`。
`prompt.txt` はそのまま `--prompt-file` に渡せる。

## 問題ファイル（`scripts/eval_cases/no_info_judge.csv`）

| 列 | 内容 |
|---|---|
| `id` / `group` | 一意な名前 / 問題の種類（集計の単位） |
| `question` / `answer` | 判定器に渡す質問と回答 |
| `expected` | `answered`（答えている）/ `no_info`（答えていない） |
| `note` | 正解の理由と、実回答か作文か |

`no_info_judge.csv` は間違いを読んでプロンプトを直すための問題、`no_info_judge_check.csv` は**直し終えてから
確かめるだけの問題**（列は同じ）。後者の間違いを見て直したら、もう確認にはならないので新しい問題に入れ替える。

⚠️ **問題の文をプロンプトの判定例に書かない。** 例を覚えただけで正解になり、良くなったように見えてしまう
（`tests/test_eval_no_info_judge.py` が検査する）。
"""
from __future__ import annotations

import argparse
import copy
import csv
import json
import os
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.eval_support import (  # noqa: E402
    OUT_DIR,
    _positive_int,
    _rate,
    load_results,
)

CASES_PATH = ROOT / "scripts" / "eval_cases" / "no_info_judge.csv"
COLUMNS = ("id", "group", "question", "answer", "expected", "note")
LABELS = {True: "no_info", False: "answered", None: "error"}   # 判定器の戻り値 → ラベル


@dataclass(frozen=True)
class Case:
    id: str
    group: str
    question: str
    answer: str
    expected: str
    note: str


def load_cases(path: Path) -> List[Case]:
    """CSV を読み、書式の誤りをまとめて ValueError にする。"""
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if tuple(reader.fieldnames or ()) != COLUMNS:
            raise ValueError(f"{path.name}: 列は {','.join(COLUMNS)} にする（今: {reader.fieldnames}）")
        cases = [Case(*((row[c] or "").strip() for c in COLUMNS)) for row in reader]

    problems = []
    for c in cases:
        if not (c.id and c.group and c.question and c.answer and c.note):
            problems.append(f"{c.id or '（id なし）'}: 空の列がある")
        if c.expected not in ("answered", "no_info"):
            problems.append(f"{c.id}: expected は answered か no_info（今: {c.expected!r}）")
    problems += [f"id が重複: {i}" for i, n in Counter(c.id for c in cases).items() if n > 1]
    if not cases:
        problems.append("問題が 1 件も無い")
    if problems:
        raise ValueError(f"{path.name} の誤り:\n  " + "\n  ".join(problems))
    return cases


def load_prompt(path: Path) -> str:
    """プロンプトのひな型を読む。`{query}` と `{answer}` が要る。"""
    text = path.read_text(encoding="utf-8")
    try:
        filled = text.format(query="<質問>", answer="<回答>")
    except (KeyError, IndexError, ValueError) as e:
        raise ValueError(f"{path.name}: 使えない波かっこがある（{type(e).__name__}: {e}）") from e
    if "<質問>" not in filled or "<回答>" not in filled:
        raise ValueError(f"{path.name}: {{query}} と {{answer}} の両方が要る")
    return text


def run_all(
    cases: Sequence[Case], repeat: int, judge: Callable[[str, str], Optional[bool]], out: Path,
    failures: Optional[List[str]] = None, outputs: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """全問を `repeat` 周する。`failures` / `outputs` は判定器が失敗の理由とモデルの出力を書き足すリスト。"""
    failures = failures if failures is not None else []
    outputs = outputs if outputs is not None else []
    rows: List[Dict[str, Any]] = []
    with (out / "results.jsonl").open("w", encoding="utf-8") as f:
        for run in range(1, repeat + 1):
            for case in cases:
                failures.clear()
                outputs.clear()
                verdict = LABELS[judge(case.question, case.answer)]
                row = {"id": case.id, "group": case.group, "run": run, "expected": case.expected,
                       "verdict": verdict, "output": "\n".join(outputs), "errors": list(failures)}
                rows.append(row)
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
                f.flush()
            done = [r for r in rows if r["run"] == run]
            wrong = [r["id"] for r in done if r["verdict"] != r["expected"]]
            print(f"[{run}/{repeat} 周] 正解 {len(done) - len(wrong)} / {len(done)}"
                  + (f"  間違い: {', '.join(wrong)}" if wrong else ""), flush=True)
    return rows


def _correct(row: Dict) -> bool:
    return row["verdict"] == row["expected"]


def summarize(rows: Sequence[Dict]) -> Dict[str, Any]:
    """誤検知・見逃し・揺れを数える。判定できなかった回（`error`）は率に入れない。"""
    graded = [r for r in rows if r["verdict"] != "error"]
    by_case: Dict[str, List[Dict]] = {}
    for r in graded:
        by_case.setdefault(r["id"], []).append(r)
    return {
        "runs": len(rows),
        "errors": len(rows) - len(graded),
        "kpi": {
            "accuracy": _rate(graded, _correct),
            "false_alarm_rate": _rate([r for r in graded if r["expected"] == "answered"],
                                      lambda r: not _correct(r)),
            "miss_rate": _rate([r for r in graded if r["expected"] == "no_info"],
                               lambda r: not _correct(r)),
        },
        "cases": len(by_case),
        "cases_always_correct": sum(all(map(_correct, v)) for v in by_case.values()),
        "cases_unstable": sorted(k for k, v in by_case.items() if len({r["verdict"] for r in v}) > 1),
        "cases_always_wrong": sorted(k for k, v in by_case.items() if not any(map(_correct, v))),
        "by_group": {
            g: {"correct": sum(_correct(r) for r in graded if r["group"] == g),
                "runs": sum(r["group"] == g for r in graded)}
            for g in dict.fromkeys(r["group"] for r in graded)
        },
    }


KPI_LABELS = {
    "accuracy": "正解率（高いほど良い）",
    "false_alarm_rate": "誤検知率 = 答えている回答を有人へ回す（低いほど良い）",
    "miss_rate": "見逃し率 = 答えになっていない回答を通す（0 に近いほど良い）",
}


def format_summary(summary: Dict[str, Any]) -> str:
    lines = [f"判定 {summary['runs']} 回 / {summary['cases']} 問"
             + (f" / ⚠️ 判定できず {summary['errors']} 回（率に含めない）" if summary["errors"] else ""), ""]
    for key, label in KPI_LABELS.items():
        k = summary["kpi"][key]
        lines.append(f"  {label}: " + (
            "対象なし" if k is None else
            f"{k['value']:.0%}（{k['cases']} 問・95% 区間 {k['low']:.0%}〜{k['high']:.0%}）"))
    lines += ["", f"  毎回正解した問題: {summary['cases_always_correct']} / {summary['cases']}",
              f"  判定が揺れた問題: {', '.join(summary['cases_unstable']) or 'なし'}",
              f"  毎回間違えた問題: {', '.join(summary['cases_always_wrong']) or 'なし'}",
              "", "  種類別の正解:"]
    lines += [f"    {g}: {v['correct']} / {v['runs']}" for g, v in summary["by_group"].items()]
    return "\n".join(lines)


def compare(before: Sequence[Dict], after: Sequence[Dict]) -> str:
    """2 回の評価の差。両方で判定できた問題だけを比べる。"""
    def rates(rows: Sequence[Dict]) -> Dict[str, float]:
        seen: Dict[str, List[bool]] = {}
        for r in rows:
            if r["verdict"] != "error":
                seen.setdefault(r["id"], []).append(_correct(r))
        return {i: sum(v) / len(v) for i, v in seen.items()}

    old, new = rates(before), rates(after)
    common = sorted(old.keys() & new.keys())
    a = summarize([r for r in before if r["id"] in common])["kpi"]
    b = summarize([r for r in after if r["id"] in common])["kpi"]
    lines = [f"基準との比較（共通の {len(common)} 問）", ""]
    lines += [f"  {label}: {a[key]['value']:.0%} → {b[key]['value']:.0%}"
              for key, label in KPI_LABELS.items() if a[key] and b[key]]
    for title, changed in (("良くなった問題", [i for i in common if new[i] > old[i]]),
                           ("悪くなった問題", [i for i in common if new[i] < old[i]])):
        lines.append(f"  {title}: "
                     + (", ".join(f"{i}（{old[i]:.0%} → {new[i]:.0%}）" for i in changed) or "なし"))
    return "\n".join(lines)


def preflight() -> None:
    """キーが使えるかを、課金されない呼び出しで確かめる（だめなら SystemExit）。"""
    from dotenv import load_dotenv

    load_dotenv()
    if not os.getenv("ANTHROPIC_API_KEY"):
        raise SystemExit("API キーが無い: ANTHROPIC_API_KEY（.env に設定する）")
    import anthropic

    try:
        anthropic.Anthropic().models.list(limit=1)
    except Exception as e:
        raise SystemExit(f"API を呼べない: {type(e).__name__}: {str(e)[:200]}") from e


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="④' 情報なし判定器の評価（⚠️ 実 LLM を呼ぶので課金される）")
    parser.add_argument("--cases", type=Path, default=CASES_PATH, help="問題ファイル")
    parser.add_argument("--check", action="store_true", help="問題ファイルの書式だけを確かめる（課金なし）")
    parser.add_argument("--repeat", type=_positive_int, default=5, help="全問を N 周する（既定 5。揺れを見る）")
    parser.add_argument("--prompt-file", type=Path, help="判定プロンプトのひな型（既定: gates.py の NO_INFO_PROMPT）")
    parser.add_argument("--baseline", type=Path, help="比べる相手の結果（logs/eval/… のディレクトリ）")
    parser.add_argument("--out", type=Path, help="出力先（既定: logs/eval/no_info_judge_<日時>）")
    args = parser.parse_args(argv)

    from backend.app.core.gates import NO_INFO_PROMPT, create_no_info_judge, judge_model

    out = args.out or OUT_DIR / f"no_info_judge_{datetime.now():%Y%m%d_%H%M%S}"
    try:   # 課金の前に、読むものをすべて読んでおく
        cases = load_cases(args.cases)
        prompt = load_prompt(args.prompt_file) if args.prompt_file else NO_INFO_PROMPT
        baseline = load_results(args.baseline) if args.baseline else None
    except (OSError, ValueError) as e:
        print(f"❌ {e}")
        return 2
    counts = Counter(c.expected for c in cases)
    print(f"{args.cases.name}: {len(cases)} 問（answered {counts['answered']}・no_info {counts['no_info']}）")
    if args.check:
        for group, n in Counter(c.group for c in cases).items():
            print(f"  {group}: {n}")
        return 0
    if out.exists():
        print(f"❌ 出力先が既にある: {out}\n   前の結果は消さない。別の --out にするか、そのまま結果を使う（何も流していない）")
        return 2
    preflight()

    from grace.config import get_config
    from grace.usage import UsageTracker, attach_usage_tracker, format_usage

    config, tracker = copy.deepcopy(get_config()), UsageTracker()
    attach_usage_tracker(config, tracker)
    failures: List[str] = []
    outputs: List[str] = []
    judge = create_no_info_judge(
        config, on_failure=lambda kind, detail: failures.append(f"{kind}: {detail}"), prompt=prompt,
        on_output=outputs.append)

    out.mkdir(parents=True)
    (out / "prompt.txt").write_text(prompt, encoding="utf-8")
    rows = run_all(cases, args.repeat, judge, out, failures, outputs)
    summary = {"model": judge_model(config), "cases_file": args.cases.name, "prompt": str(args.prompt_file or "gates.NO_INFO_PROMPT"),
               "repeat": args.repeat, **summarize(rows), "usage": tracker.summary()}
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n" + format_summary(summary))
    for reason, n in Counter(e for r in rows for e in r["errors"]).most_common(3):
        print(f"  ⚠️ {reason}（{n} 回）")
    if baseline is not None:
        print("\n" + compare(baseline, rows))
    print(f"\n{format_usage(summary['usage'])}\n結果: {out}")
    return 1 if summary["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
