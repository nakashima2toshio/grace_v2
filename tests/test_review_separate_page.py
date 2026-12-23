# tests/test_review_separate_page.py
"""「特商法の表記は別ページにある」（`separate_page`）の配線テスト。

- OFF: 今までと同じ（7 つの常時チェックをすべて判定し、知らせは出さない）
- ON : 別ページに置ける 3 項目だけを判定せず、**そのことを必ず知らせる**
- 返品（tokusho-04）は ON でも判定する

外部依存は conftest の `review_stub`。LLM・Qdrant は使わない。
"""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from backend.app.core.review_agent import run_review_agent_core
from backend.app.core.review_facts import separate_page_link_shown
from backend.app.core.review_gates import DetectVerdict, select_document_rules
from backend.app.core.rulesets import EC_AD
from backend.app.main import app

SKIPPED = ["tokusho-02", "tokusho-03", "tokusho-05"]
KEPT = ["tokusho-01", "tokusho-04", "tokusho-06", "policy-01"]
NO_LINK = "うるおいを与える美容液です。\n\n価格 4,980円（税込）・送料無料"
LINKED = NO_LINK + "\n\n特定商取引法に基づく表記はこちら"


def _violates(*rule_ids):
    def detect(_text, rule, _evidence):
        if rule.rule_id in rule_ids:
            return DetectVerdict(violates=True, message=f"{rule.title}の記載がありません",
                                 suggestion="記載してください", excerpt="")
        return DetectVerdict(violates=False)
    return detect


def _judged(stub):
    """判定した常時チェックのルール（並列なので順序は見ない）。"""
    return sorted(rule_id for _t, rule_id, _e in stub.detect_calls
                  if EC_AD.rule_by_id(rule_id).always_check)


def test_only_three_rules_can_be_on_a_separate_page():
    assert [r.rule_id for r in EC_AD.separate_page_rules] == SKIPPED


def test_select_document_rules():
    assert len(select_document_rules(EC_AD)) == 7
    assert [c.rule_id for c in select_document_rules(EC_AD, separate_page=True)] == KEPT
    assert select_document_rules(None, separate_page=True) == []


def test_off_judges_everything_and_says_nothing(review_stub):
    review_stub.detect = _violates(*SKIPPED, "tokusho-04")
    result = run_review_agent_core(LINKED)
    assert _judged(review_stub) == sorted(SKIPPED + KEPT)
    assert sorted(f.rule_id for f in result.findings) == sorted([*SKIPPED, "tokusho-04"])
    assert result.review_notes == []


def test_on_skips_search_and_judgement_of_the_three_rules(review_stub):
    review_stub.detect = _violates(*SKIPPED)
    run_review_agent_core(LINKED)
    searches_off = len(review_stub.tool_calls)
    review_stub.detect_calls.clear()
    review_stub.tool_calls.clear()

    result = run_review_agent_core(LINKED, separate_page=True)
    assert _judged(review_stub) == sorted(KEPT)
    assert len(review_stub.tool_calls) == searches_off - 3
    assert result.rules_evaluated == len(review_stub.detect_calls)


def test_zero_findings_still_name_what_was_not_judged(review_stub):
    """「指摘 0 件」が「すべて確かめて問題なし」と読まれないようにする。"""
    review_stub.detect = _violates(*SKIPPED)
    result = run_review_agent_core(LINKED, separate_page=True)
    assert result.findings == [] and result.action is None
    [note] = result.review_notes
    for rule_id in SKIPPED:
        assert EC_AD.rule_by_id(rule_id).title in note
    assert "判定していません" in note


def test_missing_link_is_reported(review_stub):
    review_stub.detect = _violates()
    result = run_review_agent_core(NO_LINK, separate_page=True)
    assert len(result.review_notes) == 2
    assert "見当たりません" in result.review_notes[1]


def test_missing_return_terms_are_still_found(review_stub):
    review_stub.detect = _violates(*SKIPPED, "tokusho-04")
    result = run_review_agent_core(LINKED, separate_page=True)
    assert [f.rule_id for f in result.findings] == ["tokusho-04"]
    # 引き継ぐ人が見るレポートにも、判定していない項目が載る
    assert result.review_notes[0] in result.action.args["report"]


@pytest.mark.parametrize("text, expected", [
    ("特定商取引法に基づく表記はこちら", True),
    ("特定商取引法に基づく表示", True),
    ("特定商取引に関する法律に基づく表記", True),
    ("特商法に基づく表記", True),
    ("会社概要", True),
    ("詳しくはこちら", False),   # リンク先に何があるか分からない
    ("", False),
])
def test_separate_page_link_shown(text, expected):
    assert separate_page_link_shown(text) is expected


@pytest.mark.parametrize("body, notes", [({}, 0), ({"separate_page": True}, 1)])
def test_api_round_trip(review_stub, body, notes):
    review_stub.detect = _violates()
    client = TestClient(app)
    accepted = client.post("/api/review/submit", json={"document": LINKED, **body})
    assert accepted.status_code == 202
    url = f"/api/review/result/{accepted.json()['job_id']}"
    deadline = time.monotonic() + 10
    while (state := client.get(url).json())["status"] == "running" and time.monotonic() < deadline:
        time.sleep(0.02)
    assert state["status"] == "completed"
    assert len(state["result"]["review_notes"]) == notes


def test_rulesets_api_lists_the_names_for_the_checkbox():
    [info] = TestClient(app).get("/api/rulesets").json()
    assert info["separate_page_rules"] == [EC_AD.rule_by_id(r).title for r in SKIPPED]
