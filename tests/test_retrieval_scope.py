# tests/test_retrieval_scope.py
"""業界の範囲が外れたときの検索（P-09）・使われない絞り込みの削除（P-11）・検索だけの評価の回帰テスト。

説明: scripts/docs/eval_retrieval.md・docs/performance_levers.md（P-09・P-11）。Qdrant・Embedding・LLM には触れない。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from agent_tools import AgentConfig


def _hit(score, question):
    return {"score": score, "payload": {"question": question, "answer": question, "source": "x.csv"}}


@pytest.fixture()
def rag_tool():
    """Qdrant に触れない RAGSearchTool。"""
    from grace.tools import RAGSearchTool

    tool = RAGSearchTool.__new__(RAGSearchTool)  # __init__ の Qdrant 初期化を回避
    tool.config = SimpleNamespace(qdrant=SimpleNamespace(
        url="http://localhost:6333",
        allowed_collections=[],
        search_priority=[],
        restrict_to_collection=False,
        collection_name="dummy",
        excluded_collections=[],
    ))
    tool._client = None
    tool.keyword_extractor = None
    return tool


def _stub(monkeypatch, tool, collections, responses):
    """Qdrant 上のコレクション一覧と、コレクションごとの検索結果を固定する。呼ばれた検索と Embedding を記録する。"""
    calls = {"search": [], "embed": 0}

    def fake_search(query, collection_name, *a, **kw):
        calls["search"].append(collection_name)
        return responses.get(collection_name, [])

    def fake_embed(self, q, n):
        calls["embed"] += 1
        return None, None

    monkeypatch.setattr("agent_tools.search_rag_knowledge_base_structured", fake_search)
    monkeypatch.setattr(type(tool), "_get_all_collections_dynamic", lambda self: list(collections))
    monkeypatch.setattr(type(tool), "_embed_query_once", fake_embed)
    return calls


# ---------------------------------------------------------------------------
# P-09: 業界のコレクションが無いとき、業界の外は探さない
# ---------------------------------------------------------------------------

def test_missing_vertical_collections_search_nothing(rag_tool, monkeypatch):
    """自治体のナレッジが無いとき、wikipedia を黙って探さず、失敗として知らせる。"""
    calls = _stub(monkeypatch, rag_tool, ["wikipedia_ja_5per"], {"wikipedia_ja_5per": [_hit(0.9, "無関係")]})

    result = rag_tool.execute("住民票の写しの取り方は？", allowed_collections=["gov_faq_anthropic"])

    assert result.success is False
    assert result.output == []
    assert result.confidence_factors["scope_missing"] is True
    assert calls == {"search": [], "embed": 0}   # Embedding も作らない


def test_without_vertical_everything_is_searched_as_before(rag_tool, monkeypatch):
    """業界を選ばない（許可リストが空の）基本版は、今までどおり全コレクションを探す。"""
    calls = _stub(monkeypatch, rag_tool, ["wikipedia_ja_5per"], {"wikipedia_ja_5per": [_hit(0.9, "百科事典")]})

    result = rag_tool.execute("首都はどこ？", allowed_collections=[])

    assert result.success is True
    assert calls["search"] == ["wikipedia_ja_5per"]


class _Registry:
    def __init__(self, found):
        self.rag = SimpleNamespace(search_candidates=lambda collection, allowed: found)

    def get(self, name):
        return self.rag if name == "rag_search" else None


_GOV = SimpleNamespace(name="自治体", collections=("gov_faq_anthropic", "gov_laws_anthropic"))


@pytest.mark.parametrize(
    ("found", "profile", "expected"),
    [
        ([], _GOV, "業界「自治体」のナレッジ（gov_faq_anthropic・gov_laws_anthropic）が Qdrant にありません。"
                   "社内ナレッジを使わずに答えています。"),
        (["gov_faq_anthropic"], _GOV, ""),   # 1 つでもあれば知らせない
        (None, _GOV, ""),                    # Qdrant につながらないのは別の失敗
        ([], None, ""),                      # 業界を選ばない基本版
    ],
)
def test_scope_warning(found, profile, expected):
    from backend.app.core.support_agent import _scope_warning

    assert _scope_warning(_Registry(found), profile) == expected


def test_scope_warning_is_empty_when_qdrant_cannot_be_asked():
    """確かめられないとき（例外）は知らせない。例外も外へ出さない。"""
    from backend.app.core.support_agent import _scope_warning

    def broken(collection, allowed):
        raise ConnectionError("Qdrant が止まっている")

    registry = SimpleNamespace(get=lambda name: SimpleNamespace(search_candidates=broken))
    assert _scope_warning(registry, _GOV) == ""


# ---------------------------------------------------------------------------
# P-11: 1 位が 0.98 以上でも、2 位以下を捨てない
# ---------------------------------------------------------------------------

def test_very_high_top_score_keeps_other_sources(rag_tool, monkeypatch):
    _stub(monkeypatch, rag_tool, ["ec_faq_anthropic"], {
        "ec_faq_anthropic": [_hit(0.99, "返品の送料は？"), _hit(0.80, "返品の期限は？")],
    })

    result = rag_tool.execute("返品の送料は？", allowed_collections=["ec_faq_anthropic"])

    assert [r["payload"]["question"] for r in result.output] == ["返品の送料は？", "返品の期限は？"]


# ---------------------------------------------------------------------------
# 評価用: 上位 N 件に切る前の候補
# ---------------------------------------------------------------------------

def test_last_candidates_keep_the_pool_before_the_cut(rag_tool, monkeypatch):
    """横断で混ぜた候補は、上位 RAG_SEARCH_LIMIT 件に切る前の全部が last_candidates に残る。"""
    keep = AgentConfig.RAG_SEARCH_LIMIT
    a = [_hit(0.90 - i * 0.01, f"a{i}") for i in range(keep)]
    b = [_hit(0.85 - i * 0.01, f"b{i}") for i in range(keep)]
    _stub(monkeypatch, rag_tool, ["c_a", "c_b"], {"c_a": a, "c_b": b})

    result = rag_tool.execute("質問", allowed_collections=["c_a", "c_b"])

    assert len(result.output) == keep
    assert len(rag_tool.last_candidates) == 2 * keep
    scores = [r["score"] for r in rag_tool.last_candidates]
    assert scores == sorted(scores, reverse=True)
    assert rag_tool.last_candidates[:keep] == result.output


def test_last_candidates_are_reset_on_each_call(rag_tool, monkeypatch):
    _stub(monkeypatch, rag_tool, ["c_a"], {"c_a": [_hit(0.9, "a")]})
    rag_tool.execute("質問", allowed_collections=["c_a"])
    assert rag_tool.last_candidates

    rag_tool.execute("質問", allowed_collections=["無いコレクション"])
    assert rag_tool.last_candidates == []


# ---------------------------------------------------------------------------
# 検索だけの評価（scripts/eval_retrieval.py）
# ---------------------------------------------------------------------------

def test_rank_of_matches_the_knowledge_question():
    from scripts.eval_retrieval import rank_of

    results = [_hit(0.9, "返品の期限は？"), _hit(0.8, " 返品の送料は？ ")]
    assert rank_of("返品の送料は？", results) == 2
    assert rank_of("交換の条件は？", results) is None


def test_summarize_counts_top1_top_keep_pool_and_mrr():
    from scripts.eval_retrieval import summarize

    rows = [
        {"rank": 1, "pool_rank": 1},
        {"rank": 2, "pool_rank": 2},
        {"rank": None, "pool_rank": 7},   # 上位 5 件から落ちたが候補にはあった
        {"rank": None, "pool_rank": None},
    ]
    assert summarize(rows, keep=5) == {"cases": 4, "top1": 1, "top_keep": 2, "in_pool": 3, "mrr": 0.375}


def test_answer_cases_have_sources():
    """評価に使うのは答えがある問題だけで、どれも正しい出典を持つ。"""
    from scripts.eval_retrieval import VERTICALS, answer_cases

    for v in VERTICALS:
        cases = answer_cases(v)
        assert cases
        assert all(c.expected == "answer" and c.source for c in cases)


def test_scope_warning_reaches_the_support_result(pipeline_stub, monkeypatch):
    """0-(B) で作った知らせが、Support の結果（画面・MCP へ渡る項目）まで届く。"""
    from backend.app.core import support_agent

    seen = []

    def fake(registry, profile):
        seen.append(profile.name if profile else None)
        return "業界のナレッジがありません"

    monkeypatch.setattr(support_agent, "_scope_warning", fake)
    result = support_agent.run_support_agent_core(
        "手数料は？", vertical="ec", confirm=lambda _r: support_agent.AUTO_PROCEED)

    assert seen == [support_agent.PROFILES["ec"].name]
    assert result.scope_warning == "業界のナレッジがありません"
