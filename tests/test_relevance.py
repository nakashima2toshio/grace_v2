# tests/test_relevance.py
"""`grace/relevance.py`（検索結果の判定）の型・結論の決め方・失敗時の扱いを固定するテスト。

## なぜ必要か（2026-12-29・保存ログ 80 回）

以前は YES / NO だけを答えさせ、返事に `YES` の文字があるかで決めていた。モデルは考える前に結論を書くので、
「NO」のあとの説明で「根拠はそろっている」と述べ、逆に説明に「YES」の文字が出ただけで「足りる」になった。
今は事項ごとに根拠 → 可否を書かせ、結論はコードが決める。LLM には接続しない。
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from grace.relevance import (
    RELEVANCE_MAX_TOKENS,
    RelevanceItem,
    RelevanceResponse,
    build_relevance_prompt,
    judge_relevance,
)


def _item(satisfied: bool, evidence: str = "一律330円") -> dict:
    return {"item": "代引手数料", "evidence": evidence, "satisfied": satisfied}


@pytest.fixture
def llm(monkeypatch):
    """返事を差し替えられる偽のクライアント。`calls` に渡された引数が残る。"""
    state = SimpleNamespace(text="", error=None, calls=[])

    def generate_content(**kwargs):
        state.calls.append(kwargs)
        if state.error:
            raise state.error
        return SimpleNamespace(text=state.text)

    client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    monkeypatch.setattr("grace.relevance.create_chat_client", lambda _c: client)
    return state


def test_evidence_is_written_before_the_verdict():
    """項目の順番がモデルの書く順番になる。可否が先だと「考える前に結論」へ戻る。"""
    assert list(RelevanceItem.model_fields) == ["item", "evidence", "satisfied"]


def test_overall_verdict_is_not_asked_from_the_model():
    assert list(RelevanceResponse.model_json_schema()["properties"]) == ["items"]


@pytest.mark.parametrize("flags,relevant", [
    ([True], True), ([True, True], True), ([True, False], False), ([False], False),
    ([], True),   # 担当範囲外の事項しか無い質問。調べ足すものが無い
])
def test_relevant_only_when_every_item_is_satisfied(flags, relevant):
    assert RelevanceResponse(items=[_item(f) for f in flags]).relevant is relevant


def test_words_in_the_evidence_do_not_change_the_verdict(llm):
    """根拠の文に YES / NO が出ても、結論は `satisfied` だけで決まる。"""
    llm.text = json.dumps({"items": [_item(False, "YES とは言えない")]}, ensure_ascii=False)
    assert judge_relevance(None, "m", "質問", "結果").relevant is False
    llm.text = json.dumps({"items": [_item(True, "NO. 1 の記述")]}, ensure_ascii=False)
    assert judge_relevance(None, "m", "質問", "結果").relevant is True


def test_request_asks_for_the_schema(llm):
    llm.text = '{"items": []}'
    judge_relevance(None, "judge-model", "質問", "結果")

    call = llm.calls[0]
    assert call["model"] == "judge-model"
    assert call["config"]["response_schema"] is RelevanceResponse
    assert call["config"]["max_output_tokens"] == RELEVANCE_MAX_TOKENS


@pytest.mark.parametrize("text", ["", None, "NO", '{"items": [', "{}", '{"items": [{"item": "a"}]}'])
def test_unreadable_answer_is_none(llm, text):
    """読めない返事は「足りない」にも「足りる」にもせず、判定できなかったと返す。"""
    llm.text = text
    assert judge_relevance(None, "m", "質問", "結果") is None


def test_api_error_is_none(llm):
    llm.error = RuntimeError("接続断")
    assert judge_relevance(None, "m", "質問", "結果") is None


@pytest.mark.parametrize("phrase", [
    "尋ねられていない細部（手順・条件・背景など）は足さない", "計算や当てはめで出せる", "「A 以上」のように限られていて",
    "質問の思い込みと違う内容", "どう決まるかが書いてある", "尋ねている事柄そのものが書かれていないなら satisfied を false",
])
def test_criteria_found_by_the_evaluation_are_stated(phrase):
    """評価で要ると分かった基準。消すときは `scripts/eval_rag_relevance.py` で測り直す。"""
    assert phrase in build_relevance_prompt("質問", "結果")


def test_prompt_with_scope():
    text = build_relevance_prompt("住民票は？ 天気は？", "1. 住民票", " 自治体の窓口業務\n")
    assert "【担当範囲】\n自治体の窓口業務\n\n【手順】" in text
    assert "担当範囲外の事項は items に入れない" in text


@pytest.mark.parametrize("scope", ["", "  \n"])
def test_prompt_without_scope(scope):
    assert "担当範囲" not in build_relevance_prompt("質問", "結果", scope)


def test_braces_in_the_inputs_are_passed_through():
    """質問や検索結果に JSON などの波かっこがあっても、ひな型の差し込みと混ざらない。"""
    text = build_relevance_prompt("{snippet} とは？", '{"a": "{query}"}', "{scope}")
    assert "{snippet} とは？" in text and '{"a": "{query}"}' in text and "\n{scope}\n" in text


def test_custom_prompt_is_used(llm):
    llm.text = '{"items": []}'
    judge_relevance(None, "m", "質問", "結果", prompt="案{scope_block}{scope_rule} {query} / {snippet}")
    assert llm.calls[0]["contents"] == "案 質問 / 結果"
