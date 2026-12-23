"""`scripts/eval_review.py`（GRACE-Review の評価）の採点・集計・問題ファイルの検査。

LLM・Qdrant は使わない。回答役（`run_review_agent_core` の代わり）をスタブにして、
採点の両端（全部当てる・何も出さない）と、問題ファイルが「解ける問題」になっているかを確かめる。
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from backend.app.core.review_agent import split_segments
from backend.app.core.review_gates import select_candidate_rules
from backend.app.core.rulesets import EC_AD
from scripts import eval_review as ev

RULE_IDS = [r.rule_id for r in EC_AD.rules]
CASES = ev.load_cases(ev.CASES_FILE, RULE_IDS)
BY_ID = {c.id: c for c in CASES}


def _finding(rule_id):
    return SimpleNamespace(rule_id=rule_id, severity="high", status="review_required",
                           excerpt="", message="")


def _agent(rule_ids_for):
    """文書 → 出す rule_id の関数から、run_review_agent_core の代役を作る。"""
    def agent(document, **_):
        case = next(c for c in CASES if c.document == document)
        return SimpleNamespace(findings=[_finding(r) for r in rule_ids_for(case)], truncated=False,
                               usage={"calls": 3, "cost_usd": 0.01, "unpriced_calls": 0, "failures": []})
    return agent


# ---------------------------------------------------------------------------
# 問題ファイル
# ---------------------------------------------------------------------------
class TestCaseFile:
    def test_both_kinds_exist(self):
        assert sum(c.clean for c in CASES) >= 5
        assert sum(not c.clean for c in CASES) >= 15

    def test_each_ng_document_targets_one_rule(self):
        """違反を 1 つだけ入れて作る（どのルールが当たったかで採点できるように）。"""
        assert all(len(c.expect) == 1 for c in CASES if not c.clean)

    @pytest.mark.parametrize("case", [c for c in CASES if not c.clean], ids=lambda c: c.id)
    def test_expected_rule_can_be_reached(self, case):
        """キーワード型のルールは、検出語が文書に無いと LLM の判定にすら回らない（解けない問題になる）。"""
        rule = EC_AD.rule_by_id(case.expect[0])
        if rule.always_check:
            return
        segments, _ = split_segments(case.document)
        reached = {c.rule_id for s in segments for c in select_candidate_rules(s.text, EC_AD)}
        assert rule.rule_id in reached

    @pytest.mark.parametrize("case", [c for c in CASES if c.group not in ("tokusho", "separate_page")], ids=lambda c: c.id)
    def test_documents_keep_the_required_seller_info(self, case):
        """特商法の表記（事業者・価格・送料・支払・発送・返品）は、狙った文書以外では欠かさない。"""
        for label in ("販売業者:", "所在地:", "電話番号:", "販売価格:", "送料:", "お支払い方法:", "発送時期:", "返品:"):
            assert label in case.document

    def test_separate_page_cases_turn_the_option_on(self):
        """別ページ型の問題だけが、チェックを ON にして流れる。"""
        seen = {}

        def agent(document, separate_page, **_):
            seen[document] = separate_page
            return SimpleNamespace(findings=[], truncated=False, usage={"calls": 1, "failures": []})

        for case in CASES:
            ev.run_case(case, 1, agent)
            assert seen[case.document] is (case.group == "separate_page"), case.id

    def test_separate_page_must_be_a_boolean(self, tmp_path):
        path = tmp_path / "cases.json"
        path.write_text(json.dumps([{"id": "a", "group": "g", "title": "t", "document": "d",
                                     "separate_page": "false"}]), encoding="utf-8")
        with pytest.raises(ValueError, match="separate_page"):
            ev.load_cases(path)

    def test_unknown_rule_is_rejected(self, tmp_path):
        path = tmp_path / "cases.json"
        path.write_text(json.dumps([{"id": "a", "group": "g", "title": "t", "document": "d",
                                     "expect": ["no-such-rule"]}]), encoding="utf-8")
        with pytest.raises(ValueError, match="無いルール"):
            ev.load_cases(path, RULE_IDS)

    def test_duplicate_id_and_overlap_are_rejected(self, tmp_path):
        path = tmp_path / "cases.json"
        item = {"id": "a", "group": "g", "title": "t", "document": "d", "expect": ["keihyo-01"]}
        path.write_text(json.dumps([item, item]), encoding="utf-8")
        with pytest.raises(ValueError, match="重複"):
            ev.load_cases(path)
        path.write_text(json.dumps([{**item, "allow": ["keihyo-01"]}]), encoding="utf-8")
        with pytest.raises(ValueError, match="同じルール"):
            ev.load_cases(path)


# ---------------------------------------------------------------------------
# 採点
# ---------------------------------------------------------------------------
class TestGrade:
    def test_ng_document(self):
        case = BY_ID["keihyo-02"]   # expect keihyo-02 / allow keihyo-01
        assert ev.grade(case, ["keihyo-02"])[0] == "passed"
        assert ev.grade(case, ["keihyo-02", "keihyo-01"])[0] == "passed"
        assert ev.grade(case, ["keihyo-01"]) == ("missed", ["keihyo-02"], [])
        assert ev.grade(case, ["keihyo-02", "yakki-04"]) == ("over_detected", [], ["yakki-04"])
        assert ev.grade(case, ["yakki-04"])[0] == "missed_and_over"

    def test_clean_document(self):
        case = BY_ID["ok-01"]
        assert ev.grade(case, [])[0] == "passed"
        assert ev.grade(case, ["keihyo-08"]) == ("false_alarm", [], ["keihyo-08"])


# ---------------------------------------------------------------------------
# 実行と集計（両端）
# ---------------------------------------------------------------------------
class TestRunAndSummarize:
    def test_perfect_reviewer_scores_full_marks(self, tmp_path):
        rows = ev.run_all(CASES, 1, _agent(lambda c: list(c.expect)), tmp_path / "out", max_cost=10)
        s = ev.summarize(rows)
        assert s["kpi"]["pass_rate"]["value"] == 1.0
        assert s["kpi"]["detection_rate"]["value"] == 1.0
        assert s["kpi"]["false_alarm_rate"]["value"] == 0.0
        assert (tmp_path / "out" / "results.jsonl").exists()

    def test_silent_reviewer_misses_everything(self, tmp_path):
        s = ev.summarize(ev.run_all(CASES, 1, _agent(lambda c: []), tmp_path / "out", max_cost=10))
        assert s["kpi"]["detection_rate"]["value"] == 0.0
        assert s["kpi"]["false_alarm_rate"]["value"] == 0.0
        assert all(v["detected"] == 0 for v in s["by_rule"].values())
        assert "見逃したルール" in ev.format_summary(s)

    def test_noisy_reviewer_raises_false_alarms(self, tmp_path):
        s = ev.summarize(ev.run_all(CASES, 1, _agent(lambda c: list(c.expect) + ["keihyo-08"]),
                                    tmp_path / "out", max_cost=10))
        assert s["kpi"]["false_alarm_rate"]["value"] == 1.0
        # keihyo-08 を狙った文書では想定どおりなので数えない
        assert s["unexpected_rules"]["keihyo-08"] == len(CASES) - 1

    def test_llm_failure_is_an_error_not_a_detection(self, tmp_path):
        """判定の失敗は「要確認」の指摘として残るので、そのまま数えると検出に化ける。"""
        def agent(document, **_):
            return SimpleNamespace(findings=[_finding("keihyo-01")], truncated=False,
                                   usage={"calls": 1, "cost_usd": 0.0, "failures": ["APIError: boom"]})
        row = ev.run_case(BY_ID["keihyo-01"], 1, agent)
        assert row["outcome"] == "error"
        assert ev.summarize([row])["errors"] == 1

    def test_stops_at_the_cost_limit(self, tmp_path):
        rows = ev.run_all(CASES, 1, _agent(lambda c: []), tmp_path / "out", max_cost=0.025)
        assert len(rows) == 3

    def test_compare_lists_the_changed_documents(self, tmp_path):
        before = ev.run_all(CASES, 1, _agent(lambda c: []), tmp_path / "a", max_cost=10)
        after = ev.run_all(CASES, 1, _agent(lambda c: list(c.expect)), tmp_path / "b", max_cost=10)
        text = ev.compare(before, after)
        assert "良くなった文書: keihyo-01" in text and "悪くなった文書: なし" in text


class TestCli:
    def test_check_does_not_call_anything(self, capsys):
        assert ev.main(["--check"]) == 0
        assert "25 本" in capsys.readouterr().out

    def test_existing_output_is_not_overwritten(self, tmp_path, capsys):
        assert ev.main(["--out", str(tmp_path)]) == 2
        assert "出力先が既にある" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# 製品側: 金額の末尾の「0円」を無料表示（keihyo-08）の検出語と数えない
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("text, hit", [
    ("販売価格: 4,980円（税込）", False),
    ("送料: 全国一律600円（税込）", False),
    ("通常価格 12,000円", False),
    ("送料0円でお届けします", True),
    ("0円で始められます", True),
    ("初回無料", True),
])
def test_free_offer_rule_ignores_prices_ending_in_zero(text, hit):
    found = {c.rule_id for c in select_candidate_rules(text, EC_AD)}
    assert ("keihyo-08" in found) is hit
