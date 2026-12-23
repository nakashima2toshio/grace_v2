"""GRACE-Review の評価: 広告文を本番の入口（`run_review_agent_core`）へ流し、指摘をコードで採点する。

⚠️ 実 LLM を呼ぶので課金される。1 本あたり $0.05〜0.20 程度（判定の回数による）。

問題は `scripts/eval_cases/review_ec_ad.json`。1 件 = 1 本の広告文で、

- `expect`: 必ず出るべきルール（rule_id）。NG の文書は、画面の「適正LP案」（指摘 0 件の例文）に
  違反を**1 つだけ**入れて作ってある。出なければ見逃し
- `allow`: 出ても誤りとしないルール（同じ表現に重なって当たるもの）
- `expect` も `allow` も空の文書は「指摘 0 件が正解」。1 件でも出たら誤検知

採点は 1 本ごとに `passed` / `missed`（見逃し）/ `over_detected`（想定外の指摘）/
`missed_and_over`（両方）/ `false_alarm`（0 件が正解の文書に指摘）/ `error`（API の失敗など）。

使い方:
    PYTHONPATH=. python3 scripts/eval_review.py --check            # 問題ファイルの検査だけ（課金なし）
    PYTHONPATH=. python3 scripts/eval_review.py --limit 3          # ⚠️ 課金。数本で費用を見る
    PYTHONPATH=. python3 scripts/eval_review.py --out logs/eval/review_before
    PYTHONPATH=. python3 scripts/eval_review.py --out logs/eval/review_after --baseline logs/eval/review_before
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from scripts.eval_support import _positive_int, _rate, _spread, load_results

ROOT = Path(__file__).resolve().parents[1]
CASES_FILE = ROOT / "scripts" / "eval_cases" / "review_ec_ad.json"
OUT_DIR = ROOT / "logs" / "eval"
RULESET = "ec_ad"
PASSED = ("passed",)


@dataclass(frozen=True)
class ReviewCase:
    id: str
    group: str
    title: str
    document: str
    expect: Tuple[str, ...]
    allow: Tuple[str, ...]
    note: str = ""
    separate_page: bool = False   # 「特商法の表記は別ページにある」を ON にして流すか

    @property
    def clean(self) -> bool:
        """指摘 0 件が正解の文書か。"""
        return not self.expect and not self.allow


def load_cases(path: Path, rule_ids: Optional[Sequence[str]] = None) -> List[ReviewCase]:
    """問題ファイルを読み、書式を確かめる（誤りがあれば何件目かを添えて ValueError）。

    `rule_ids` を渡すと、`expect` / `allow` がルールセットに実在する rule_id かも確かめる。
    """
    items = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(items, list):
        raise ValueError(f"{path.name}: 先頭はリストにする")
    cases: List[ReviewCase] = []
    seen = set()
    for n, item in enumerate(items, 1):
        where = f"{path.name} の {n} 件目"
        for key in ("id", "group", "title", "document"):
            if not str(item.get(key, "")).strip():
                raise ValueError(f"{where}: {key} が空")
        expect, allow = tuple(item.get("expect") or ()), tuple(item.get("allow") or ())
        if set(expect) & set(allow):
            raise ValueError(f"{where}: expect と allow に同じルールがある: {sorted(set(expect) & set(allow))}")
        if rule_ids is not None:
            unknown = (set(expect) | set(allow)) - set(rule_ids)
            if unknown:
                raise ValueError(f"{where}: 無いルール: {sorted(unknown)}")
        if not isinstance(item.get("separate_page", False), bool):
            raise ValueError(f"{where}: separate_page は true / false にする")
        if item["id"] in seen:
            raise ValueError(f"{where}: id が重複: {item['id']}")
        seen.add(item["id"])
        cases.append(ReviewCase(item["id"], item["group"], item["title"], item["document"],
                                expect, allow, item.get("note", ""),
                                item.get("separate_page", False)))
    return cases


def grade(case: ReviewCase, rule_ids: Sequence[str]) -> Tuple[str, List[str], List[str]]:
    """出た指摘の rule_id → (採点, 見逃したルール, 想定外のルール)。"""
    found = set(rule_ids)
    missed = [r for r in case.expect if r not in found]
    unexpected = sorted(found - set(case.expect) - set(case.allow))
    if case.clean:
        return ("false_alarm" if found else "passed"), [], unexpected
    if missed and unexpected:
        return "missed_and_over", missed, unexpected
    if missed:
        return "missed", missed, unexpected
    if unexpected:
        return "over_detected", missed, unexpected
    return "passed", missed, unexpected


def summarize(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """実行結果 → KPI・ルール別の検出・コスト。`error` の行は KPI に入れない。"""
    graded = [r for r in rows if r["outcome"] != "error"]
    ng = [r for r in graded if r["expect"]]
    clean = [r for r in graded if not r["expect"] and not r["allow"]]
    # 検出率は (文書, 出るべきルール) の組ごとに数える
    pairs = [{"id": r["id"], "hit": rule not in r["missed"]} for r in ng for rule in r["expect"]]

    by_case: Dict[str, List[str]] = {}
    for r in graded:
        by_case.setdefault(r["id"], []).append(r["outcome"])
    by_rule: Dict[str, Dict[str, int]] = {}
    for r in ng:
        for rule in r["expect"]:
            v = by_rule.setdefault(rule, {"detected": 0, "runs": 0})
            v["runs"] += 1
            v["detected"] += rule not in r["missed"]
    unexpected = Counter(rule for r in graded for rule in r["unexpected"])

    total_cost = sum((r.get("usage") or {}).get("cost_usd", 0.0) for r in rows)
    return {
        "runs": len(rows),
        "errors": len(rows) - len(graded),
        "kpi": {
            "pass_rate": _rate(graded, lambda r: r["outcome"] in PASSED),
            "detection_rate": _rate(pairs, lambda p: p["hit"]),
            "false_alarm_rate": _rate(clean, lambda r: r["outcome"] == "false_alarm"),
            "over_detection_rate": _rate(ng, lambda r: bool(r["unexpected"])),
            "truncated_rate": _rate(graded, lambda r: bool(r.get("truncated"))),
        },
        "cases": len(by_case),
        "cases_always_passed": sum(all(o in PASSED for o in v) for v in by_case.values()),
        "cases_unstable": sorted(k for k, v in by_case.items() if len(set(v)) > 1),
        "by_rule": dict(sorted(by_rule.items())),
        "unexpected_rules": dict(unexpected.most_common()),
        "cost_usd_total": round(total_cost, 4),
        "cost_usd": _spread([r["usage"]["cost_usd"] for r in graded if r.get("usage")], 5),
        "llm_calls": _spread([r["usage"]["calls"] for r in graded if r.get("usage")], 1),
        "elapsed_sec": _spread([r["elapsed_sec"] for r in graded], 1),
        "unpriced_calls": sum((r.get("usage") or {}).get("unpriced_calls", 0) for r in rows),
    }


KPI_LABELS = {
    "pass_rate": "正解した文書の率（高いほど良い）",
    "detection_rate": "出るべき指摘の検出率（高いほど良い）",
    "false_alarm_rate": "指摘 0 件が正解の文書での誤検知率（低いほど良い）",
    "over_detection_rate": "NG の文書で想定外の指摘が出た率（低いほど良い）",
    "truncated_rate": "上限で打ち切った率（0 が正常）",
}


def format_summary(summary: Dict[str, Any]) -> str:
    lines = [f"実行 {summary['runs']} 回 / {summary['cases']} 本"
             + (f" / ⚠️ 失敗 {summary['errors']} 回（KPI に含めない）" if summary["errors"] else ""), ""]
    for key, label in KPI_LABELS.items():
        k = summary["kpi"][key]
        lines.append(f"  {label}: " + (
            "対象なし" if k is None else
            f"{k['value']:.0%}（{k['cases']} 本・95% 区間 {k['low']:.0%}〜{k['high']:.0%}）"))
    lines += ["", f"  毎回正解した文書: {summary['cases_always_passed']} / {summary['cases']}"]
    if summary["cases_unstable"]:
        lines.append(f"  結果が揺れた文書: {', '.join(summary['cases_unstable'])}")
    missed = [f"{rule}（{v['detected']}/{v['runs']}）" for rule, v in summary["by_rule"].items()
              if v["detected"] < v["runs"]]
    lines.append(f"  見逃したルール: {', '.join(missed) or 'なし'}")
    if summary["unexpected_rules"]:
        lines.append("  想定外に出たルール: "
                     + ", ".join(f"{k}×{v}" for k, v in summary["unexpected_rules"].items()))
    cost, sec, calls = summary["cost_usd"], summary["elapsed_sec"], summary["llm_calls"]
    if cost and sec and calls:
        lines += ["", f"  1 本あたり: ${cost['mean']:.4f}（中央値 ${cost['median']:.4f}・最大 ${cost['max']:.4f}）"
                      f" / {sec['mean']} 秒 / LLM {calls['mean']} 回"]
    lines.append(f"  LLM 代の合計: ${summary['cost_usd_total']:.4f}"
                 + (f"（単価不明の {summary['unpriced_calls']} 回を含まない）" if summary["unpriced_calls"] else ""))
    return "\n".join(lines)


def compare(before: Sequence[Dict], after: Sequence[Dict]) -> str:
    """2 回の評価の差。**両方で採点できた文書だけ**を比べる。"""
    def ids(rows: Sequence[Dict]) -> set:
        return {r["id"] for r in rows if r["outcome"] != "error"}

    common = ids(before) & ids(after)
    old = summarize([r for r in before if r["id"] in common])
    new = summarize([r for r in after if r["id"] in common])
    lines = [f"基準との比較（共通の {len(common)} 本）", ""]
    for key, label in KPI_LABELS.items():
        a, b = old["kpi"][key], new["kpi"][key]
        if a and b:
            lines.append(f"  {label}: {a['value']:.0%} → {b['value']:.0%}")

    def pass_rate(rows: Sequence[Dict], case_id: str) -> float:
        hits = [r["outcome"] in PASSED for r in rows if r["id"] == case_id and r["outcome"] != "error"]
        return sum(hits) / len(hits)

    changes = {i: (pass_rate(before, i), pass_rate(after, i)) for i in sorted(common)}
    lines += ["", f"  良くなった文書: {', '.join(i for i, (a, b) in changes.items() if b > a) or 'なし'}",
              f"  悪くなった文書: {', '.join(i for i, (a, b) in changes.items() if b < a) or 'なし'}"]
    return "\n".join(lines)


def run_case(case: ReviewCase, run: int, agent: Callable[..., Any], **options: Any) -> Dict[str, Any]:
    """1 本を 1 回流して採点する。例外も 1 行の結果（`error`）にして、残りを続ける。

    ⚠️ LLM の失敗（`usage.failures`）も `error` にする。Review は判定に失敗した組を
    「要確認」の指摘として残すので、失敗が「検出できた」に化けて点数が上がってしまう。
    """
    errors: List[str] = []

    def emit(event: Any) -> None:
        if event.type == "error":
            errors.append(event.message)

    started = time.monotonic()
    result = None
    try:
        result = agent(case.document, document_title=case.title, ruleset=RULESET, emit=emit,
                       separate_page=case.separate_page, **options)
    except Exception as e:
        errors.append(f"{type(e).__name__}: {e}")
    elapsed = round(time.monotonic() - started, 1)

    usage = getattr(result, "usage", None)
    errors += (usage or {}).get("failures", [])
    if result is None and not errors:
        errors.append("結果が返らなかった")

    findings = list(getattr(result, "findings", None) or [])
    rule_ids = [f.rule_id for f in findings]
    outcome, missed, unexpected = grade(case, rule_ids)
    return {
        "id": case.id, "group": case.group, "run": run, "title": case.title,
        "separate_page": case.separate_page,
        "expect": list(case.expect), "allow": list(case.allow),
        "outcome": "error" if errors else outcome,
        "rule_ids": rule_ids, "missed": missed, "unexpected": unexpected,
        "findings": [{"rule_id": f.rule_id, "severity": f.severity, "status": f.status,
                      "excerpt": f.excerpt, "message": f.message} for f in findings],
        "truncated": getattr(result, "truncated", None),
        "elapsed_sec": elapsed,
        "usage": usage,
        "errors": errors,
    }


def run_all(cases: Sequence[ReviewCase], repeat: int, agent: Callable[..., Any], out: Path,
            max_cost: float, **options: Any) -> List[Dict[str, Any]]:
    """全文書を `repeat` 周する。1 回ごとに `results.jsonl` へ追記する。"""
    out.mkdir(parents=True, exist_ok=False)
    rows: List[Dict[str, Any]] = []
    total, spent = len(cases) * repeat, 0.0
    with (out / "results.jsonl").open("w", encoding="utf-8") as f:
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
                for detail in row["errors"][:3]:
                    print(f"        {detail[:160]}", flush=True)
                if row["missed"]:
                    print(f"        見逃し: {', '.join(row['missed'])}", flush=True)
                if row["unexpected"]:
                    print(f"        想定外: {', '.join(row['unexpected'])}", flush=True)
                if spent >= max_cost and len(rows) < total:
                    print(f"⚠️ LLM 代の累計が ${spent:.4f} になり、上限 ${max_cost} に達したので止めます")
                    return rows
    return rows


def preflight(collections: Sequence[str]) -> None:
    """流す前に、キーと規程のデータが揃っているかを確かめる（足りなければ SystemExit）。"""
    import os

    from qdrant_client_wrapper import embed_query  # .env もここで読まれる

    missing = [k for k in ("ANTHROPIC_API_KEY", "GOOGLE_API_KEY") if not os.getenv(k)]
    if missing:
        raise SystemExit(f"API キーが無い: {', '.join(missing)}（.env に設定する）")

    import anthropic
    from qdrant_client import QdrantClient

    from config import QdrantConfig

    try:
        client = QdrantClient(url=QdrantConfig.URL, timeout=10)
        absent = [n for n in collections if not (client.collection_exists(n) and client.count(n).count)]
    except Exception as e:
        raise SystemExit(f"Qdrant に接続できない（{QdrantConfig.URL}）: {e}\n"
                         "起動: docker compose -f docker-compose/docker-compose.yml up -d") from e
    if absent:
        raise SystemExit(f"規程のデータが無い: {', '.join(absent)}")
    try:
        anthropic.Anthropic().models.list(limit=1)   # 課金されない
        embed_query("疎通確認")
    except Exception as e:
        raise SystemExit(f"API を呼べない: {type(e).__name__}: {str(e)[:200]}") from e


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="GRACE-Review の評価（⚠️ 実 LLM を呼ぶので課金される）")
    parser.add_argument("--cases", type=Path, default=CASES_FILE, help="問題ファイル（JSON）")
    parser.add_argument("--check", action="store_true", help="問題ファイルの書式だけを確かめる（課金なし）")
    parser.add_argument("--ids", help="流す文書の id（カンマ区切り）")
    parser.add_argument("--limit", type=_positive_int, help="先頭から N 本だけ流す")
    parser.add_argument("--repeat", type=_positive_int, default=1, help="全文書を N 周する（課金 N 倍）")
    parser.add_argument("--model", help="使う LLM（既定: config.py の DEFAULT_MODEL。判定系は変わらない）")
    parser.add_argument("--max-cost", type=float, default=5.0, help="LLM 代の累計がこの額（USD）に達したら止める")
    parser.add_argument("--baseline", type=Path, help="比べる相手の結果（logs/eval/… のディレクトリ）")
    parser.add_argument("--out", type=Path, help="出力先（既定: logs/eval/review_ec_ad_<日時>）")
    args = parser.parse_args(argv)

    from backend.app.core.rulesets import get_ruleset

    ruleset = get_ruleset(RULESET)
    try:
        cases = load_cases(args.cases, [r.rule_id for r in ruleset.rules])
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

    n_clean = sum(c.clean for c in cases)
    print(f"{args.cases.name}: {len(cases)} 本（NG {len(cases) - n_clean}・指摘 0 件が正解 {n_clean}）")
    if args.check:
        for group, n in Counter(c.group for c in cases).items():
            print(f"  {group}: {n}")
        return 0

    out = args.out or OUT_DIR / f"review_{RULESET}_{datetime.now():%Y%m%d_%H%M%S}"
    if out.exists():
        print(f"❌ 出力先が既にある: {out}\n   前の結果は消さない。別の --out にするか、そのまま結果を使う（何も流していない）")
        return 2

    baseline = load_results(args.baseline) if args.baseline else None   # 課金の前に読めるか確かめる
    preflight(ruleset.collections)

    from backend.app.core.review_agent import run_review_agent_core
    from grace.config import get_config

    config = get_config()
    rows = run_all(cases, args.repeat, run_review_agent_core, out, args.max_cost,
                   model=args.model, use_web=False, do_action=False, dry_run=True)
    summary = {
        "conditions": {
            "ruleset": RULESET, "cases_file": args.cases.name, "repeat": args.repeat,
            "model": args.model or config.llm.model, "light_model": config.llm.light_model,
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
