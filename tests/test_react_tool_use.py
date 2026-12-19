"""ReAct ループ（`Executor.execute_react_generator`）と、ツールを渡す呼び出し（`generate_tool_turn`）。

`executor.react_enabled=True` のとき、Claude に検索をツールとして渡し、結果を見ながら次の検索を決めさせる。
ここで守るのは次のこと:

- 会話は末尾に足すだけで、応答の content（思考ブロックを含む）を変えずに戻す。求められたツールの結果は
  全件分を 1 つの user メッセージで返す（どちらも守らないと API が 400 を返すか、キャッシュが効かない）
- 計画どおりに実行する経路にある安全策が効く: Web 検索 OFF・検索の上限・利用者が求めた Web 検索・
  社内検索を 1 度もしないまま回答しない・LLM の失敗で止まらない

実 API は呼ばない。`messages.create` だけを差し替え、送る内容と受け取り方は本物のコードを通す。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.app.core.support_agent import run_support_agent_core
from config import ModelConfig
from grace.config import GraceConfig
from grace.llm_compat import AnthropicGenaiClient, LLMRefusalError, LLMTruncatedError
from grace.tools import SEARCH_TOOL_DEFINITIONS, ToolResult
from tests.test_plan_for_topic import (
    S1,
    S2,
    W1,
    W2,
    _executor,
    _factors,
    _plan,
    _rag,
    _reasoning,
    _web,
)

THINKING = SimpleNamespace(type="thinking", thinking="", signature="sig")


def _call(call_id, query, name="rag_search"):
    return SimpleNamespace(type="tool_use", id=call_id, name=name, input={"query": query})


def _message(*blocks, stop=None):
    has_call = any(b.type == "tool_use" for b in blocks)
    return SimpleNamespace(content=list(blocks), usage=None,
                           stop_reason=stop or ("tool_use" if has_call else "end_turn"))


DONE = _message(SimpleNamespace(type="text", text="調査終了"))


class _Claude:
    """`messages.create` の代わり。決めた応答を順に返し、送られた内容を（その時点の形で）控える。"""

    def __init__(self, *script):
        self.script = list(script)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append({**kwargs, "messages": [dict(m) for m in kwargs["messages"]]})
        reply = self.script.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def _client(claude, model=ModelConfig.DEFAULT_MODEL):
    client = AnthropicGenaiClient(default_model=model)
    client._client = SimpleNamespace(messages=claude)
    return client


def _run(monkeypatch, claude, plan=None, **options):
    executor, tools = _executor(monkeypatch, **options)
    executor.config.executor.react_enabled = True
    executor._react_client = _client(claude)
    result = executor.execute(plan or _plan(_rag(1, S1, W1), _reasoning(2)))
    return result, tools, executor


def _results(call, index=-1):
    """その呼び出しで Claude に返した tool_result を {id: ブロック} にする。"""
    return {b["tool_use_id"]: b for b in call["messages"][index]["content"]}


# --- 送り方 -----------------------------------------------------------------


def _turn(claude, **kwargs):
    return _client(claude, **kwargs).models.generate_tool_turn(
        messages=[{"role": "user", "content": "q"}], system="s",
        tools=list(SEARCH_TOOL_DEFINITIONS.values()))


def test_ツールを渡す呼び出しは強制せずキャッシュと思考の深さを指定する():
    claude = _Claude(_message(THINKING, _call("a", "返品")))

    turn = _turn(claude)

    sent = claude.calls[0]
    assert sent["tools"] == list(SEARCH_TOOL_DEFINITIONS.values())
    assert sent["cache_control"] == {"type": "ephemeral"}
    assert sent["output_config"] == {"effort": "low"}
    assert "tool_choice" not in sent and "temperature" not in sent   # どちらも既定モデルでは 400
    assert [(c.id, c.name, c.input) for c in turn.tool_calls] == [("a", "rag_search", {"query": "返品"})]


@pytest.mark.parametrize("definition", SEARCH_TOOL_DEFINITIONS.values(), ids=lambda d: d["name"])
def test_ツールの定義は入力の形を強制する(definition):
    schema = definition["input_schema"]

    assert definition["strict"] is True
    assert schema["additionalProperties"] is False
    assert schema["required"] == list(schema["properties"])


def test_拒否と打ち切りは例外にする():
    with pytest.raises(LLMRefusalError):
        _turn(_Claude(_message(stop="refusal")))

    cut = _Claude(_message(stop="max_tokens"), _message(stop="max_tokens"))
    with pytest.raises(LLMTruncatedError, match="ツール呼び出し"):
        _turn(cut)
    assert cut.calls[1]["max_tokens"] == cut.calls[0]["max_tokens"] * 2


def test_打ち切られても広げた再試行で取れれば使う():
    turn = _turn(_Claude(_message(stop="max_tokens"), _message(_call("a", "返品"))))

    assert [c.input["query"] for c in turn.tool_calls] == ["返品"]


# --- ループ -----------------------------------------------------------------


def test_結果を見て検索を続け_最後に回答を作る(monkeypatch):
    first, second = _message(THINKING, _call("a", "返品の期限")), _message(_call("b", "返品の送料"))
    claude = _Claude(first, second, DONE)

    result, tools, _ = _run(monkeypatch, claude)

    assert tools["rag_search"].queries == ["返品の期限", "返品の送料"]
    assert len(tools["reasoning"].queries) == 1
    assert result.final_answer == "回答本文"
    assert result.rag_search_count == 2
    # 2 回目の判断には、1 回目の結果の本文が渡っている
    assert "社内" in _results(claude.calls[1])["a"]["content"]


def test_会話は末尾に足すだけで_応答は変えずに戻す(monkeypatch):
    first = _message(THINKING, _call("a", "返品の期限"))
    claude = _Claude(first, _message(_call("b", "返品の送料")), DONE)

    _run(monkeypatch, claude)

    for before, after in zip(claude.calls, claude.calls[1:]):
        assert after["messages"][:len(before["messages"])] == before["messages"]
        assert after["system"] == before["system"] and after["tools"] == before["tools"]
    assert claude.calls[1]["messages"][1] == {"role": "assistant", "content": first.content}


def test_まとめて求められた検索は全件の結果を1つの発言で返す(monkeypatch):
    claude = _Claude(_message(_call("a", "期限"), _call("b", "送料"), _call("c", "期限")), DONE)

    _, tools, _ = _run(monkeypatch, claude)

    results = _results(claude.calls[1])
    assert list(results) == ["a", "b", "c"]
    assert sorted(tools["rag_search"].queries) == ["期限", "送料"]   # 同じ検索は 2 度しない
    assert results["c"]["is_error"] is True and "実行済み" in results["c"]["content"]
    assert "is_error" not in results["a"]


def test_まとめて求められた検索は並列に行っても取り違えない(monkeypatch):
    executor, tools = _executor(monkeypatch)
    executor.config.executor.react_enabled = True
    executor.config.executor.parallel_search = True
    tools["rag_search"].execute = lambda query, **_kw: ToolResult(
        success=True, confidence_factors=_factors(0.8),
        output=[{"score": 0.8, "payload": {"answer": f"{query}の答え", "source": "a.csv"}}])
    claude = _Claude(_message(_call("a", "期限"), _call("b", "送料")), DONE)
    executor._react_client = _client(claude)

    executor.execute(_plan(_rag(1, S1, W1), _reasoning(2)))

    results = _results(claude.calls[1])
    assert "期限の答え" in results["a"]["content"] and "送料の答え" in results["b"]["content"]


def test_質問と検索の案を最初に渡す(monkeypatch):
    claude = _Claude(DONE)

    _run(monkeypatch, claude, _plan(_rag(1, S1, W1), _web(2, W2, required=True), _reasoning(3)))

    question = claude.calls[0]["messages"][0]["content"]
    assert S1 in question and W2 in question and "最新情報" in question


# --- 安全策 -----------------------------------------------------------------


def test_社内検索をしないまま終わったら計画の検索を行う(monkeypatch):
    _, tools, _ = _run(monkeypatch, _Claude(DONE),
                       _plan(_rag(1, S1, W1), _rag(2, S2, W2), _reasoning(3)))

    assert tools["rag_search"].queries == [S1, S2]
    assert len(tools["reasoning"].queries) == 1


def test_LLMが失敗しても計画の検索で回答する(monkeypatch):
    result, tools, _ = _run(monkeypatch, _Claude(RuntimeError("API down")))

    assert tools["rag_search"].queries == [S1]
    assert result.final_answer == "回答本文"


def test_途中でLLMが失敗したら_それまでの結果で回答する(monkeypatch):
    claude = _Claude(_message(_call("a", "期限")), RuntimeError("API down"))

    result, tools, _ = _run(monkeypatch, claude)

    assert tools["rag_search"].queries == ["期限"]
    assert result.final_answer == "回答本文"


def test_利用者が求めたWeb検索は_Claudeが選ばなくても行う(monkeypatch):
    plan = _plan(_rag(1, S1, W1), _web(2, W2, required=True), _reasoning(3))

    _, tools, _ = _run(monkeypatch, _Claude(_message(_call("a", "期限")), DONE), plan)

    assert tools["web_search"].queries == [W2]


def test_Web検索がOFFなら渡さず_求められても計画にあっても行わない(monkeypatch):
    claude = _Claude(_message(_call("a", "期限"), _call("b", "障害", "web_search")), DONE)
    plan = _plan(_rag(1, S1, W1), _web(2, W2, required=True), _reasoning(3))

    _, tools, _ = _run(monkeypatch, claude, plan, web_disabled=True)

    assert [t["name"] for t in claude.calls[0]["tools"]] == ["rag_search"]
    assert tools["web_search"].queries == []
    assert _results(claude.calls[1])["b"]["is_error"] is True


def test_検索の合計は上限で止まる(monkeypatch):
    many = _message(*[_call(str(i), f"検索{i}") for i in range(12)])
    claude = _Claude(many, DONE)

    _, tools, executor = _run(monkeypatch, claude)

    limit = executor.config.executor.react_max_iterations
    assert len(tools["rag_search"].queries) == limit
    assert [i for i, b in _results(claude.calls[1]).items() if b.get("is_error")] == [
        str(i) for i in range(limit, 12)]


def test_求め続けてもやり取りは上限で止まる(monkeypatch):
    limit = GraceConfig().executor.react_max_iterations
    claude = _Claude(*[_message(_call(str(i), f"検索{i}")) for i in range(limit + 5)])

    result, tools, _ = _run(monkeypatch, claude)

    assert len(claude.calls) == limit
    assert result.final_answer == "回答本文"


def test_検索の失敗と0件はClaudeに伝わる(monkeypatch):
    claude = _Claude(_message(_call("a", "期限")), DONE)
    _run(monkeypatch, claude, rag_raises=RuntimeError("Qdrant down"))
    failed = _results(claude.calls[1])["a"]
    assert failed["is_error"] is True and "Qdrant down" in failed["content"]

    executor, tools = _executor(monkeypatch)
    tools["rag_search"]._result = ToolResult(success=True, output=[], confidence_factors={})
    executor.config.executor.react_enabled = True
    claude = _Claude(_message(_call("a", "期限")), DONE)
    executor._react_client = _client(claude)
    executor.execute(_plan(_rag(1, S1, W1), _reasoning(2)))
    assert "0 件" in _results(claude.calls[1])["a"]["content"]


# --- 切り替え ---------------------------------------------------------------


def test_既定は計画どおりの実行(monkeypatch):
    assert GraceConfig().executor.react_enabled is False
    executor, tools = _executor(monkeypatch)
    claude = _Claude()
    executor._react_client = _client(claude)

    executor.execute(_plan(_rag(1, S1, W1), _reasoning(2)))

    assert claude.calls == []
    assert tools["rag_search"].queries == [S1]


def test_有効なら画面のログに検索の様子が出る(pipeline_stub):
    pipeline_stub.config.executor.react_enabled = True
    events = []

    run_support_agent_core("返品できますか？", emit=events.append, do_action=False)

    assert any("Claude が結果を見ながら" in e.message for e in events if e.type == "log")
