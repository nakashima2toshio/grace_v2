"""LLM 使用量の計測（`grace/usage.py`）のテスト。

## なぜ必要か

計測は間違っていても例外にならず、**もっともらしい数字**が出続ける。とくに次の 4 つは
結果を見ても気付けないので、ここで固定する。

- 単価不明のモデルに別モデルの単価が当たる（`ModelConfig.get_model_pricing` の既定値）
- JSON 打ち切り後の再試行・例外で終わった呼び出しが数から漏れる
- 別スレッドからの呼び出しが漏れる
- 同時に走る別ジョブの使用量が混ざる
"""

import copy
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from pydantic import BaseModel

from backend.app.core import review_agent, support_agent
from backend.app.schemas import ReviewResultModel, SupportResultModel
from config import ModelConfig
from grace.config import GraceConfig, get_config
from grace.llm_compat import create_chat_client
from grace.usage import (
    UsageTracker,
    attach_usage_tracker,
    estimate_llm_cost,
    format_usage,
    get_usage_tracker,
)

MAIN, LIGHT = ModelConfig.DEFAULT_MODEL, ModelConfig.LIGHT_MODEL


class _Out(BaseModel):
    x: int


def _usage(inp=1000, out=100, read=0, write=0):
    return SimpleNamespace(input_tokens=inp, output_tokens=out,
                           cache_read_input_tokens=read, cache_creation_input_tokens=write)


def _message(text="ok", stop_reason="end_turn", usage=None):
    return SimpleNamespace(content=[SimpleNamespace(text=text)], usage=usage or _usage(),
                           stop_reason=stop_reason, stop_details=None)


def _client(config, *replies):
    """`messages.create` だけを差し替えたクライアント（例外を渡すとその場で投げる）。"""
    client = create_chat_client(config)
    client._client = SimpleNamespace(messages=MagicMock(create=MagicMock(side_effect=list(replies))))
    return client


def _tracked_config():
    config, tracker = GraceConfig(), UsageTracker()
    attach_usage_tracker(config, tracker)
    return config, tracker


class TestCost:
    def test_input_and_output(self):
        price = ModelConfig.MODEL_PRICING[MAIN]
        assert estimate_llm_cost(MAIN, 1000, 1000) == pytest.approx(price["input"] + price["output"])

    def test_cache_tokens_use_their_own_rates(self):
        price = ModelConfig.MODEL_PRICING[MAIN]["input"]
        read = estimate_llm_cost(MAIN, 0, 0, cache_read_tokens=1000)
        write = estimate_llm_cost(MAIN, 0, 0, cache_write_tokens=1000)
        assert read == pytest.approx(price * ModelConfig.CACHE_READ_RATES[MAIN])
        assert write == pytest.approx(price * 1.25)

    def test_unknown_model_is_none_not_another_models_price(self):
        assert estimate_llm_cost("no-such-model", 1000, 1000) is None

    def test_every_available_model_has_a_price(self):
        assert [m for m in ModelConfig.AVAILABLE_MODELS if estimate_llm_cost(m, 1, 1) is None] == []


class TestRecording:
    def test_call_is_recorded_with_step_and_model(self):
        config, tracker = _tracked_config()
        tracker.step = "execute"
        _client(config, _message()).models.generate_content(model=LIGHT, contents="q")
        summary = tracker.summary()
        assert (summary["calls"], summary["input_tokens"], summary["output_tokens"]) == (1, 1000, 100)
        assert summary["by_step"]["execute"]["calls"] == summary["by_model"][LIGHT]["calls"] == 1
        assert summary["cost_usd"] == pytest.approx(estimate_llm_cost(LIGHT, 1000, 100))

    def test_retry_after_truncation_counts_twice(self):
        config, tracker = _tracked_config()
        client = _client(config, _message('{"x":', "max_tokens"), _message('{"x": 1}'))
        client.models.generate_content(
            model=MAIN, contents="q",
            config={"response_mime_type": "application/json", "response_schema": _Out,
                    "max_output_tokens": 100},
        )
        assert tracker.summary()["calls"] == 2

    def test_failure_is_recorded_and_still_raised(self):
        config, tracker = _tracked_config()
        with pytest.raises(RuntimeError):
            _client(config, RuntimeError("boom")).models.generate_content(model=MAIN, contents="q")
        summary = tracker.summary()
        assert (summary["calls"], summary["failed_calls"]) == (0, 1)
        assert "boom" in summary["failures"][0]

    def test_reply_without_usage_does_not_break_the_call(self):
        config, tracker = _tracked_config()
        message = _message()
        message.usage = None
        assert _client(config, message).models.generate_content(model=MAIN, contents="q").text == "ok"
        assert tracker.summary()["input_tokens"] == 0

    def test_unpriced_calls_are_visible(self):
        tracker = UsageTracker()
        tracker.record("no-such-model", _usage(), 0.1)
        summary = tracker.summary()
        assert (summary["unpriced_calls"], summary["cost_usd"]) == (1, 0.0)
        assert "単価不明の 1 回" in format_usage(summary)

    def test_calls_from_other_threads_are_counted(self):
        config, tracker = _tracked_config()
        client = _client(config, *[_message() for _ in range(40)])
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda _: client.models.generate_content(model=MAIN, contents="q"), range(40)))
        assert tracker.summary()["calls"] == 40


class TestAttachment:
    def test_copied_config_keeps_the_same_tracker(self):
        config, tracker = _tracked_config()
        assert get_usage_tracker(copy.deepcopy(config)) is tracker

    def test_tracker_is_not_part_of_the_settings(self):
        config, _ = _tracked_config()
        assert config.model_dump() == GraceConfig().model_dump()

    @pytest.mark.parametrize("config", [MagicMock(), SimpleNamespace(), GraceConfig(), None])
    def test_config_without_tracker(self, config):
        assert get_usage_tracker(config) is None


# ---------------------------------------------------------------------------
# コアへの組み込み
# ---------------------------------------------------------------------------
def _spend_in(monkeypatch, module, factory_name, calls):
    """`module.<factory_name>(config, …)` が呼ばれた時点の記録係へ、`calls` 回分を記録させる。"""
    original = getattr(module, factory_name)

    def factory(config, *args, **kwargs):
        tracker = get_usage_tracker(config)
        for _ in range(calls):
            tracker.record(MAIN, _usage(), 0.1, step=tracker.step)
        return original(config, *args, **kwargs)

    monkeypatch.setattr(module, factory_name, factory)


class TestCores:
    def test_support_result_carries_usage(self, pipeline_stub, monkeypatch):
        _spend_in(monkeypatch, support_agent, "create_tool_registry", 3)
        events = []
        result = support_agent.run_support_agent_core("質問", vertical="saas", emit=events.append)
        assert result.usage["calls"] == 3
        assert any("[usage] LLM 3 回" in (e.message or "") for e in events if e.type == "log")
        # API のレスポンス型を通しても落ちない
        payload = [e for e in events if e.type == "result"][0].data
        assert SupportResultModel(**payload).usage.model_dump() == result.usage

    def test_review_result_carries_usage(self, review_stub, monkeypatch):
        _spend_in(monkeypatch, review_agent, "create_tool_registry", 2)
        result = review_agent.run_review_agent_core("当店の商品は業界No.1です。", ruleset="ec_ad")
        assert result.usage["calls"] == 2
        payload = review_agent.review_result_to_dict(result)
        assert ReviewResultModel(**payload).usage.model_dump() == result.usage

    def test_review_without_segments_still_has_usage(self, review_stub):
        result = review_agent.run_review_agent_core("   \n", ruleset="ec_ad")
        assert result.usage["calls"] == 0

    def test_step_is_set_while_running_and_cleared_after(self, pipeline_stub, monkeypatch):
        seen = {}
        original = support_agent.create_executor

        def factory(config, registry):
            tracker = get_usage_tracker(config)
            executor = original(config, registry)

            def execute(plan, **kwargs):
                seen["execute"] = tracker.step
                seen["tracker"] = tracker
                return executor.execute(plan, **kwargs)

            return SimpleNamespace(execute=execute)

        monkeypatch.setattr(support_agent, "create_executor", factory)
        support_agent.run_support_agent_core("質問", vertical="saas")
        assert seen["execute"] == "execute"
        assert seen["tracker"].step is None

    def test_parallel_requests_do_not_mix(self, pipeline_stub, monkeypatch):
        barrier = threading.Barrier(2)
        counts = {"a": 1, "b": 5}
        original = support_agent.create_tool_registry

        def factory(config):
            barrier.wait(timeout=5)     # 2 つの複製が同時に生きている状態で記録する
            tracker = get_usage_tracker(config)
            for _ in range(counts[threading.current_thread().name]):
                tracker.record(MAIN, _usage(), 0.1)
            return original(config)

        monkeypatch.setattr(support_agent, "create_tool_registry", factory)
        results = {}
        threads = [
            threading.Thread(name=n, target=lambda n=n: results.update(
                {n: support_agent.run_support_agent_core("質問", vertical="saas")}))
            for n in counts
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        assert {n: r.usage["calls"] for n, r in results.items()} == counts

    def test_shared_config_stays_untouched(self, pipeline_stub, monkeypatch):
        shared = get_config()
        monkeypatch.setattr(support_agent, "get_config", lambda: shared)
        support_agent.run_support_agent_core("質問", vertical="saas")
        assert get_usage_tracker(shared) is None
