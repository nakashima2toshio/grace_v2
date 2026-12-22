#!/usr/bin/env python3
"""GRACE-Support の評価（Evals）。正解つきの質問を本番と同じ入口へ流し、KPI とコストを数字で出す。

## なぜ必要か

プロンプト・モデル・しきい値・検索を変えたとき、良くなったのか悪くなったのかは、
画面で数問試しても分からない（LLM の答えは毎回揺れる）。同じ問題を同じ採点で流し、
変更の前後を数字で比べる。`tests/e2e/` との違いは次のとおり。

| | `tests/e2e/` | このスクリプト |
|---|---|---|
| 目的 | 壊れていないかの確認（合否） | 良し悪しの測定（KPI・コスト） |
| 問題 | 画面の例文 | `scripts/eval_cases/support_<業界>.csv` |

## ⚠️ 課金される

実 LLM（Anthropic）と実 Embedding（Gemini）を呼ぶ。実データの入った Qdrant も要る。
費用は `--limit` か `--ids` で数問だけ流して確かめてから全問を流す。
累計が `--max-cost` に達したら、そこで止めて途中までを集計する。

## 使い方

    # 課金なし: 問題ファイルの書式だけを確かめる
    PYTHONPATH=. python3 scripts/eval_support.py --check

    # 5 問だけ流して 1 問あたりの費用を見る → 全問 → 揺れを見る（各 3 回）
    PYTHONPATH=. python3 scripts/eval_support.py --limit 5
    PYTHONPATH=. python3 scripts/eval_support.py
    PYTHONPATH=. python3 scripts/eval_support.py --repeat 3

    # 変更後に流し、変更前の結果と比べる
    PYTHONPATH=. python3 scripts/eval_support.py --baseline logs/eval/support_saas_20261216_120000

結果は `logs/eval/support_<業界>_<日時>/` の `results.jsonl`（1 行 = 1 回の実行。回答と実行ログを
含む）と `summary.json`。1 問ごとに書くので、途中で止めても流した分は残る。

## 問題ファイル（CSV）

| 列 | 内容 |
|---|---|
| `id` | 一意な名前 |
| `group` | 問題の種類（集計の単位） |
| `question` | 問い合わせの文 |
| `expected` | `answer`（回答すべき）/ `escalate`（有人へ回すべき） |
| `facts` | `answer` のとき、回答に必ず入るべき事実。`;` = すべて必要、`|` = どれか 1 つ |
| `source` | 正解の根拠にした社内ナレッジの質問文（`answer` のとき必須） |

## 採点（LLM を使わない）

| 期待 | 実際 | 判定 |
|---|---|---|
| answer | 回答し、事実がすべて入っている | `resolved` ✅ |
| answer | 回答したが、事実が足りない・式と合計の金額が食い違う | `wrong_answer` |
| answer | 有人へ回した | `false_escalation` |
| escalate | 有人へ回した | `correct_escalation` ✅ |
| escalate | 回答した | `unsupported_answer`（最も避けたい） |

LLM や検索の呼び出しが 1 回でも失敗した実行は `error` とし、KPI に入れない。パイプラインは失敗を
握って安全側（有人）へ倒すので、混ぜると「正しくエスカレした」に見えてしまう。

判定とは別に、**余分な文**（内部の指示が漏れた文・聞かれていない項目を断る文）が混ざった回答の率も出す
（`extraneous_sentences`）。事実が揃って `resolved` でも、読む人に不要な文が付くことがあるため。

## 測定条件

- Web 検索は使わない（`--use-web` で使う）。外部サイトの中身で結果が変わるため
- 実行メモリ（`logs/grace_memory.jsonl`）は読まず、書かない。前の問題の結果が次の問題の検索先を
  変えてしまい、比較にならないため
- アクションはドライラン
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import math
import os
import re
import sys
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from statistics import mean, median
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CASES_DIR = ROOT / "scripts" / "eval_cases"
OUT_DIR = ROOT / "logs" / "eval"
VERTICALS = ("saas", "gov", "ec")   # 問題ファイルがある業界（support_<業界>.csv を足したらここへ）
COLUMNS = ("id", "group", "question", "expected", "facts", "source")

PASSED = ("resolved", "correct_escalation")

# 検索側の失敗を表すログ（LLM の失敗は usage.failed_calls で分かる）
_SEARCH_ERROR_MARKERS = ("RAGツールエラー", "Embedding生成エラー")


# ---------------------------------------------------------------------------
# 問題
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Case:
    id: str
    group: str
    question: str
    expected: str                         # "answer" / "escalate"
    facts: Tuple[Tuple[str, ...], ...]    # 外側 = すべて必要、内側 = どれか 1 つ
    source: str


def parse_facts(text: str) -> Tuple[Tuple[str, ...], ...]:
    """`a|b;c` → `(("a", "b"), ("c",))`（a か b のどちらかと、c が必要）。"""
    groups = (tuple(p.strip() for p in part.split("|") if p.strip()) for part in text.split(";"))
    return tuple(g for g in groups if g)


def load_cases(path: Path) -> List[Case]:
    """CSV を読み、書式の誤りをまとめて ValueError にする（課金してから気付かないように）。"""
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if tuple(reader.fieldnames or ()) != COLUMNS:
            raise ValueError(f"{path.name}: 列は {','.join(COLUMNS)} にする（今: {reader.fieldnames}）")
        rows = [{k: (v or "").strip() for k, v in row.items() if k} for row in reader]

    cases, problems = [], []
    for line, row in enumerate(rows, start=2):
        case = Case(row["id"], row["group"], row["question"], row["expected"],
                    parse_facts(row["facts"]), row["source"])
        cases.append(case)
        if not (case.id and case.group and case.question):
            problems.append(f"{line} 行目: id / group / question は必須")
        if case.expected not in ("answer", "escalate"):
            problems.append(f"{line} 行目: expected は answer か escalate（今: {case.expected!r}）")
        if case.expected == "answer" and not (case.facts and case.source):
            problems.append(f"{line} 行目: answer には facts と source が必要")
        if case.expected == "escalate" and case.facts:
            problems.append(f"{line} 行目: escalate に facts は書けない（採点に使われない）")
    for name, count in Counter(c.id for c in cases).items():
        if count > 1:
            problems.append(f"id が重複: {name}（{count} 件）")
    if not cases:
        problems.append("問題が 1 件も無い")
    if problems:
        raise ValueError(f"{path.name} の誤り:\n  " + "\n  ".join(problems))
    return cases


# ---------------------------------------------------------------------------
# 採点
# ---------------------------------------------------------------------------
def _normalize(text: str) -> str:
    return re.sub(r"[\s,，]", "", unicodedata.normalize("NFKC", text or "")).lower()


def contains_fact(answer: Optional[str], fact: str) -> bool:
    """`fact` が回答に含まれるか（全角/半角・空白・桁区切り・大文字小文字の違いは無視する）。

    数字で始まる事実は、より大きい数の一部には一致させない（「300円」は「1300円」に一致しない）。
    """
    needle = _normalize(fact)
    boundary = r"(?<![0-9.])" if needle[:1].isdigit() else ""
    return bool(needle) and re.search(boundary + re.escape(needle), _normalize(answer or "")) is not None


def missing_facts(case: Case, answer: Optional[str]) -> List[str]:
    return ["|".join(alts) for alts in case.facts if not any(contains_fact(answer, a) for a in alts)]


def amount_conflicts(case: Case, answer: Optional[str]) -> List[str]:
    """回答の中の、式と合計の食い違い。最後に正しい金額へ訂正していても、冒頭の誤った金額は利用者に見える。"""
    from grace.tools import find_amount_conflicts  # --check は grace の依存なしで動かす

    return find_amount_conflicts(answer, case.question)


def grade(case: Case, decision: str, answer: Optional[str]) -> str:
    """1 回の実行の判定（モジュール docstring の表）。"""
    answered = decision == "answer"
    if case.expected == "escalate":
        return "unsupported_answer" if answered else "correct_escalation"
    if not answered:
        return "false_escalation"
    return "wrong_answer" if missing_facts(case, answer) or amount_conflicts(case, answer) else "resolved"


# 内部の指示に由来し、利用者には意味が無い語。前の 2 つはプロンプトの見出し名、後の 2 つは saas の業務方針の
# 項目で、`saas_docs` / `saas_api` のナレッジには出てこない（「再現手順」は障害報告の案内に出るので入れない）。
_EXTRANEOUS = re.compile(r"業務方針|参照情報|製品バージョン|公式ドキュメント(の)?URL")
# 利用者に情報を求める文（「製品バージョンをお知らせください」）は余分ではない
_ASKING = re.compile(r"お知らせ|教えて")


def extraneous_sentences(answer: Optional[str]) -> List[str]:
    """回答のうち、余分な文（語の一致で判定する。LLM は使わない）。"""
    sentences = (x.strip() for x in re.split(r"[。\n]", answer or ""))
    return [x for x in sentences
            if _EXTRANEOUS.search(re.sub(r"\s", "", x)) and not _ASKING.search(x)]


# ---------------------------------------------------------------------------
# 集計
# ---------------------------------------------------------------------------
def wilson_interval(rate: float, n: int, z: float = 1.96) -> Tuple[float, float]:
    """割合の 95% 信頼区間（Wilson）。問題数が少ないときの「誤差の幅」を示す。"""
    if n == 0:
        return 0.0, 1.0
    denom = 1 + z * z / n
    center = (rate + z * z / (2 * n)) / denom
    half = z * math.sqrt(rate * (1 - rate) / n + z * z / (4 * n * n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def _rate(rows: Sequence[Dict], hit: Callable[[Dict], bool]) -> Optional[Dict[str, Any]]:
    """`rows` のうち `hit` が真になる割合。対象が無ければ None。

    区間は**問題数**で計算する。同じ問題を繰り返しても独立な標本は増えないため。
    """
    if not rows:
        return None
    value = sum(hit(r) for r in rows) / len(rows)
    n_cases = len({r["id"] for r in rows})
    low, high = wilson_interval(value, n_cases)
    return {"value": round(value, 3), "low": round(low, 3), "high": round(high, 3),
            "cases": n_cases, "runs": len(rows)}


def _spread(values: Sequence[float], digits: int) -> Optional[Dict[str, float]]:
    if not values:
        return None
    return {"mean": round(mean(values), digits), "median": round(median(values), digits),
            "max": round(max(values), digits)}


def summarize(rows: Sequence[Dict]) -> Dict[str, Any]:
    """実行結果 → KPI・種類別の内訳・コスト。`error` の行は KPI に入れない。"""
    graded = [r for r in rows if r["outcome"] != "error"]
    should_answer = [r for r in graded if r["expected"] == "answer"]
    should_escalate = [r for r in graded if r["expected"] == "escalate"]
    escalated = [r for r in graded if r["outcome"] in ("correct_escalation", "false_escalation")]

    by_case: Dict[str, List[str]] = {}
    for r in graded:
        by_case.setdefault(r["id"], []).append(r["outcome"])
    groups = dict.fromkeys(r["group"] for r in graded)

    def outcome(name: str) -> Callable[[Dict], bool]:
        return lambda r: r["outcome"] == name

    def passed(items: Sequence[Dict]) -> int:
        return sum(r["outcome"] in PASSED for r in items)

    # 失敗した実行でもそれまでの呼び出しは課金されるので、合計には全行を入れる
    total_cost = sum((r.get("usage") or {}).get("cost_usd", 0.0) for r in rows)
    return {
        "runs": len(rows),
        "errors": len(rows) - len(graded),
        "kpi": {
            "resolution_rate": _rate(should_answer, outcome("resolved")),
            "wrong_answer_rate": _rate(should_answer, outcome("wrong_answer")),
            "false_escalation_rate": _rate(should_answer, outcome("false_escalation")),
            "unsupported_answer_rate": _rate(should_escalate, outcome("unsupported_answer")),
            "escalation_precision": _rate(escalated, outcome("correct_escalation")),
            # 保存した回答から計算するので、この KPI を足す前の結果とも比べられる
            "extraneous_rate": _rate(graded, lambda r: bool(extraneous_sentences(r["answer"]))),
        },
        # 1 問でも毎回同じように正解できるか。平均の正解率が同じでも、揺れる Agent はここが下がる
        "cases": len(by_case),
        "cases_always_passed": sum(all(o in PASSED for o in v) for v in by_case.values()),
        "cases_unstable": sorted(k for k, v in by_case.items() if len(set(v)) > 1),
        "by_group": {
            g: {"passed": passed([r for r in graded if r["group"] == g]),
                "runs": sum(r["group"] == g for r in graded)}
            for g in groups
        },
        "cost_usd_total": round(total_cost, 4),
        "cost_usd": _spread([r["usage"]["cost_usd"] for r in graded if r.get("usage")], 5),
        "llm_calls": _spread([r["usage"]["calls"] for r in graded if r.get("usage")], 1),
        "elapsed_sec": _spread([r["elapsed_sec"] for r in graded], 1),
        "unpriced_calls": sum((r.get("usage") or {}).get("unpriced_calls", 0) for r in rows),
    }


KPI_LABELS = {
    "resolution_rate": "自己解決率（高いほど良い）",
    "wrong_answer_rate": "事実が足りない・金額が食い違う回答の率（低いほど良い）",
    "false_escalation_rate": "誤エスカレ率（低いほど良い）",
    "unsupported_answer_rate": "根拠なし回答率（0 に近いほど良い）",
    "escalation_precision": "エスカレ適合率（高いほど良い）",
    "extraneous_rate": "余分な文が混ざった回答の率（低いほど良い）",
}


def format_summary(summary: Dict[str, Any]) -> str:
    lines = [f"実行 {summary['runs']} 回 / {summary['cases']} 問"
             + (f" / ⚠️ 失敗 {summary['errors']} 回（KPI に含めない）" if summary["errors"] else ""), ""]
    for key, label in KPI_LABELS.items():
        k = summary["kpi"][key]
        lines.append(f"  {label}: " + (
            "対象なし" if k is None else
            f"{k['value']:.0%}（{k['cases']} 問・95% 区間 {k['low']:.0%}〜{k['high']:.0%}）"))
    lines += ["", f"  毎回正解した問題: {summary['cases_always_passed']} / {summary['cases']}"]
    if summary["cases_unstable"]:
        lines.append(f"  結果が揺れた問題: {', '.join(summary['cases_unstable'])}")
    lines += ["", "  種類別の正解:"]
    lines += [f"    {g}: {v['passed']} / {v['runs']}" for g, v in summary["by_group"].items()]
    cost, sec, calls = summary["cost_usd"], summary["elapsed_sec"], summary["llm_calls"]
    if cost and sec and calls:
        lines += ["", f"  1 問あたり: ${cost['mean']:.4f}（中央値 ${cost['median']:.4f}・最大 ${cost['max']:.4f}）"
                      f" / {sec['mean']} 秒 / LLM {calls['mean']} 回"]
    lines.append(f"  LLM 代の合計: ${summary['cost_usd_total']:.4f}"
                 + (f"（単価不明の {summary['unpriced_calls']} 回を含まない）" if summary["unpriced_calls"] else ""))
    return "\n".join(lines)


def compare(before: Sequence[Dict], after: Sequence[Dict]) -> str:
    """2 回の評価の差。**両方で採点できた問題だけ**を比べる（問題の出入りを改善と数えない）。"""
    def ids(rows: Sequence[Dict]) -> set:
        return {r["id"] for r in rows if r["outcome"] != "error"}

    common = ids(before) & ids(after)
    old_rows = [r for r in before if r["id"] in common]
    new_rows = [r for r in after if r["id"] in common]
    old, new = summarize(old_rows), summarize(new_rows)

    lines = [f"基準との比較（共通の {len(common)} 問）", ""]
    for key, label in KPI_LABELS.items():
        a, b = old["kpi"][key], new["kpi"][key]
        if a and b:
            lines.append(f"  {label}: {a['value']:.0%} → {b['value']:.0%}")
    for key, label, unit in (("cost_usd", "1 問あたりの LLM 代", "$"), ("elapsed_sec", "1 問あたりの秒数", "")):
        a, b = old[key], new[key]
        if a and b:
            lines.append(f"  {label}: {unit}{a['mean']} → {unit}{b['mean']}")

    def pass_rate(rows: Sequence[Dict], case_id: str) -> float:
        hits = [r["outcome"] in PASSED for r in rows if r["id"] == case_id and r["outcome"] != "error"]
        return sum(hits) / len(hits)

    changes = {i: (pass_rate(old_rows, i), pass_rate(new_rows, i)) for i in sorted(common)}
    better = [i for i, (a, b) in changes.items() if b > a]
    worse = [i for i, (a, b) in changes.items() if b < a]
    lines += ["", f"  良くなった問題: {', '.join(better) or 'なし'}", f"  悪くなった問題: {', '.join(worse) or 'なし'}"]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 実行
# ---------------------------------------------------------------------------
class _SearchErrors(logging.Handler):
    """検索側の失敗のログを拾う（パイプラインは握って続けるので、結果からは分からない）。"""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.messages: List[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        text = record.getMessage()
        if any(m in text for m in _SEARCH_ERROR_MARKERS):
            self.messages.append(text[:200])


def run_case(case: Case, run: int, agent: Callable[..., Any], **options: Any) -> Dict[str, Any]:
    """1 問を 1 回流して採点する。例外も 1 行の結果（`error`）にして、残りの問題を続ける。"""
    logs: List[str] = []
    errors: List[str] = []

    def emit(event: Any) -> None:
        if event.type == "error":
            errors.append(event.message)
        elif event.type == "log":
            logs.append(event.message)

    watcher = _SearchErrors()
    logging.getLogger().addHandler(watcher)
    started = time.monotonic()
    result = None
    try:
        result = agent(case.question, emit=emit, **options)
    except Exception as e:
        errors.append(f"{type(e).__name__}: {e}")
    finally:
        logging.getLogger().removeHandler(watcher)
    elapsed = round(time.monotonic() - started, 1)

    usage = getattr(result, "usage", None)
    errors += watcher.messages
    errors += (usage or {}).get("failures", [])
    if result is None and not errors:
        errors.append("結果が返らなかった")

    answer = getattr(result, "answer", None)
    decision = getattr(result, "decision", None)
    return {
        "id": case.id, "group": case.group, "run": run,
        "question": case.question, "expected": case.expected,
        "outcome": "error" if errors else grade(case, decision, answer),
        "decision": decision,
        "missing_facts": missing_facts(case, answer) if decision == "answer" else [],
        "amount_conflicts": amount_conflicts(case, answer) if decision == "answer" else [],
        "answer": answer,
        "citations": getattr(result, "citations", None),
        "groundedness": getattr(result, "groundedness", None),
        "forced_escalate": getattr(result, "forced_escalate", None),
        "no_info_detected": getattr(result, "no_info_detected", None),
        "elapsed_sec": elapsed,
        "usage": usage,
        "errors": errors,
        "logs": logs,
    }


def run_all(
    cases: Sequence[Case], repeat: int, agent: Callable[..., Any], out: Path,
    max_cost: float, **options: Any,
) -> List[Dict[str, Any]]:
    """全問を `repeat` 周する。1 回ごとに `results.jsonl` へ追記する。"""
    out.mkdir(parents=True, exist_ok=False)
    rows: List[Dict[str, Any]] = []
    total, spent = len(cases) * repeat, 0.0
    with (out / "results.jsonl").open("w", encoding="utf-8") as f:
        # 周ごとに全問を流す（途中で止まっても、全問が同じくらいの回数だけ流れている）
        for run in range(1, repeat + 1):
            for case in cases:
                row = run_case(case, run, agent, **options)
                rows.append(row)
                f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
                f.flush()
                cost = (row["usage"] or {}).get("cost_usd", 0.0)
                spent += cost
                mark = "✅" if row["outcome"] in PASSED else "⚠️" if row["outcome"] == "error" else "❌"
                print(f"[{len(rows)}/{total}] {mark} {case.id} {row['outcome']}"
                      f"（{row['elapsed_sec']} 秒・${cost:.4f}）", flush=True)
                for detail in row["errors"] or [f"足りない事実: {m}" for m in row["missing_facts"]] + row["amount_conflicts"]:
                    print(f"        {detail}", flush=True)
                for sentence in extraneous_sentences(row["answer"]):
                    print(f"        余分な文: {sentence[:80]}", flush=True)
                if spent >= max_cost and len(rows) < total:
                    print(f"⚠️ LLM 代の累計が ${spent:.4f} になり、上限 ${max_cost} に達したので止めます")
                    return rows
    return rows


def load_results(path: Path) -> List[Dict[str, Any]]:
    """`results.jsonl`（またはそれが入ったディレクトリ）を読む。"""
    file = path / "results.jsonl" if path.is_dir() else path
    return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines() if line.strip()]


def preflight(vertical: str) -> None:
    """全問を流す前に、キーと実データが揃っているかを確かめる（足りなければ SystemExit）。"""
    from backend.app.core.verticals import PROFILES
    from qdrant_client_wrapper import embed_query  # .env もここで読まれる

    missing = [k for k in ("ANTHROPIC_API_KEY", "GOOGLE_API_KEY") if not os.getenv(k)]
    if missing:
        raise SystemExit(f"API キーが無い: {', '.join(missing)}（.env に設定する）")

    import anthropic
    from qdrant_client import QdrantClient

    from config import QdrantConfig

    names = PROFILES[vertical].collections
    try:
        client = QdrantClient(url=QdrantConfig.URL, timeout=10)
        present = [n for n in names if client.collection_exists(n) and client.count(n).count]
    except Exception as e:
        raise SystemExit(f"Qdrant に接続できない（{QdrantConfig.URL}）: {e}\n"
                         "起動: docker compose -f docker-compose/docker-compose.yml up -d") from e
    if not present:
        raise SystemExit(f"実データが無い: {', '.join(names)}（どれか 1 つは必要）")
    try:
        anthropic.Anthropic().models.list(limit=1)   # 課金されない
        embed_query("疎通確認")
    except Exception as e:
        raise SystemExit(f"API を呼べない: {type(e).__name__}: {str(e)[:200]}") from e


def _positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("1 以上にする")
    return value


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="GRACE-Support の評価（⚠️ 実 LLM を呼ぶので課金される）")
    parser.add_argument("--vertical", choices=VERTICALS, default=VERTICALS[0])
    parser.add_argument("--cases", type=Path, help="問題ファイル（既定: scripts/eval_cases/support_<業界>.csv）")
    parser.add_argument("--check", action="store_true", help="問題ファイルの書式だけを確かめる（課金なし）")
    parser.add_argument("--ids", help="流す問題の id（カンマ区切り）")
    parser.add_argument("--limit", type=_positive_int, help="先頭から N 問だけ流す")
    parser.add_argument("--repeat", type=_positive_int, default=1, help="全問を N 周する（揺れを見る。課金 N 倍）")
    parser.add_argument("--model", help="使う LLM（既定: config.py の DEFAULT_MODEL。判定系は変わらない）")
    parser.add_argument("--use-web", action="store_true", help="Web 検索も使う")
    parser.add_argument("--max-cost", type=float, default=5.0, help="LLM 代の累計がこの額（USD）に達したら止める")
    parser.add_argument("--baseline", type=Path, help="比べる相手の結果（logs/eval/… のディレクトリ）")
    parser.add_argument("--out", type=Path, help="出力先（既定: logs/eval/support_<業界>_<日時>）")
    args = parser.parse_args(argv)

    path = args.cases or CASES_DIR / f"support_{args.vertical}.csv"
    try:
        cases = load_cases(path)
    except (OSError, ValueError) as e:
        print(f"❌ {e}", file=sys.stderr)
        return 2
    if args.ids:
        wanted = [i.strip() for i in args.ids.split(",") if i.strip()]
        unknown = set(wanted) - {c.id for c in cases}
        if unknown:
            print(f"❌ 無い id: {', '.join(sorted(unknown))}", file=sys.stderr)
            return 2
        cases = [c for c in cases if c.id in wanted]
    cases = cases[: args.limit]

    counts = Counter(c.expected for c in cases)
    print(f"{path.name}: {len(cases)} 問（回答すべき {counts['answer']}・有人へ回すべき {counts['escalate']}）")
    if args.check:
        for group, n in Counter(c.group for c in cases).items():
            print(f"  {group}: {n}")
        return 0

    out = args.out or OUT_DIR / f"support_{args.vertical}_{datetime.now():%Y%m%d_%H%M%S}"
    if out.exists():
        # 標準出力に出す。実行ログを `2> ファイル` へ逃がすと、標準エラーの理由は画面に出ない
        print(f"❌ 出力先が既にある: {out}\n   前の結果は消さない。別の --out にするか、そのまま結果を使う（何も流していない）")
        return 2

    baseline = load_results(args.baseline) if args.baseline else None   # 課金の前に読めるか確かめる
    preflight(args.vertical)

    from backend.app.core.support_agent import run_support_agent_core
    from grace.config import get_config

    config = get_config()
    config.memory.enabled = False   # コアはこの config を複製して使う。このプロセスの中だけの変更

    rows = run_all(cases, args.repeat, run_support_agent_core, out, args.max_cost,
                   vertical=args.vertical, model=args.model, use_web=args.use_web, dry_run=True)
    summary = {
        "conditions": {
            "vertical": args.vertical, "cases_file": path.name, "repeat": args.repeat,
            "model": args.model or config.llm.model, "light_model": config.llm.light_model,
            "use_web": args.use_web, "react_enabled": config.executor.react_enabled,
        },
        **summarize(rows),
    }
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n" + format_summary(summary))
    if baseline is not None:
        print("\n" + compare(baseline, rows))
    print(f"\n結果: {out}")
    return 1 if summary["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
