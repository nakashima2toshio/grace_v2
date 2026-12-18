"""Structured Outputs・プロンプトキャッシュ・effort の送り方を守るテスト（API は呼ばない）。

## なぜ必要か

- 応答スキーマの項目を省略可のまま渡すと、モデルが `DetectVerdict.violates` を省いたときに
  既定値 False で埋まり、**違反が「違反なし」になる**。全項目を必須にして渡す。
- キャッシュは先頭が 1 文字でも違うと効かず、エラーにもならない。共通の指示文に
  ルールや文書ごとの値が混ざると、静かに割高（書き込み料金だけ）になる。
- キャッシュは 1 件目の応答が始まるまで使えないので、並列の先頭だけ先に送る。
"""

import threading
import time
from types import SimpleNamespace

import pytest
from pydantic import BaseModel, Field, ValidationError

from backend.app.core import review_agent
from backend.app.core.question_refiner import RefinedQuestion
from backend.app.core.review_gates import DetectVerdict, create_violation_detector
from backend.app.core.rulesets import RULESETS
from config import ModelConfig
from grace.confidence import FinalEvaluationResult, GroundednessResponse
from grace.config import GraceConfig, LLMConfig, llm_effort
from grace.llm_compat import AnthropicGenaiClient, _output_schema
from grace.schemas import AgentThought, ExecutionPlan

MAIN = ModelConfig.DEFAULT_MODEL
LIGHT = ModelConfig.LIGHT_MODEL
SCHEMAS = [ExecutionPlan, AgentThought, GroundednessResponse, FinalEvaluationResult,
           RefinedQuestion, DetectVerdict]


class _Spy:
    def __init__(self, text='{"violates": false, "message": "", "suggestion": "", "excerpt": ""}'):
        self.text = text
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(content=[SimpleNamespace(text=self.text)], usage=None)


def _send(config, contents="q", model=MAIN, text="{}"):
    client = AnthropicGenaiClient(default_model=model)
    spy = _Spy(text)
    client._client = SimpleNamespace(messages=spy)
    response = client.models.generate_content(contents=contents, config=config)
    return spy.calls[0], response


def _objects(node):
    """スキーマの中の object をすべて返す。"""
    if isinstance(node, list):
        return [o for v in node for o in _objects(v)]
    if not isinstance(node, dict):
        return []
    own = [node] if node.get("type") == "object" else []
    return own + [o for v in node.values() for o in _objects(v)]


# --- Structured Outputs ------------------------------------------------------


@pytest.mark.parametrize("model_class", SCHEMAS, ids=lambda c: c.__name__)
def test_every_property_is_required_and_closed(model_class):
    objects = _objects(_output_schema(model_class))

    assert objects
    for obj in objects:
        assert obj["required"] == list(obj["properties"])
        assert obj["additionalProperties"] is False


@pytest.mark.parametrize("model_class", SCHEMAS, ids=lambda c: c.__name__)
def test_schema_has_no_unsupported_keyword_or_default(model_class):
    unsupported = {"minimum", "maximum", "minLength", "maxLength", "oneOf", "not", "default"}

    def keywords(node):
        if isinstance(node, list):
            return set().union(*map(keywords, node)) if node else set()
        if not isinstance(node, dict):
            return set()
        found = set(node)
        for key, value in node.items():
            # properties / $defs の直下は項目名・型名であってキーワードではない
            children = list(value.values()) if key in ("properties", "$defs") else value
            found |= keywords(children)
        return found

    assert not keywords(_output_schema(model_class)) & unsupported


def test_a_property_named_title_survives():
    class Doc(BaseModel):
        title: str = Field("", description="題名")

    assert list(_output_schema(Doc)["properties"]) == ["title"]


def test_schema_is_sent_as_output_format_with_effort():
    kwargs, _ = _send({"response_schema": DetectVerdict})

    assert kwargs["output_config"]["format"] == {
        "type": "json_schema", "schema": _output_schema(DetectVerdict),
    }
    assert kwargs["output_config"]["effort"] == "low"
    assert "system" not in kwargs   # 「JSON で返して」と文章で頼む必要はもう無い


def test_light_model_gets_the_format_without_effort():
    kwargs, _ = _send({"response_schema": RefinedQuestion}, model=LIGHT)

    assert set(kwargs["output_config"]) == {"format"}
    assert kwargs["thinking"] == {"type": "disabled"}


def test_structured_text_is_returned_untouched():
    text = '{"message": "``` と { を含む文"}'
    _, response = _send({"response_schema": DetectVerdict}, text=text)

    assert response.text == text


def test_json_without_schema_still_asks_in_words_and_extracts():
    """`evaluate_with_factors` のようにスキーマを渡さない呼び出しは従来どおり。"""
    kwargs, response = _send(
        {"response_mime_type": "application/json"}, text='```json\n{"score": 1}\n```'
    )

    assert "JSON" in kwargs["system"]
    assert "format" not in kwargs["output_config"]
    assert response.text == '{"score": 1}'


# --- プロンプトキャッシュ ----------------------------------------------------


def test_cache_prefix_splits_without_changing_the_text():
    kwargs, _ = _send({"cache_prefix": "共通"}, contents="共通と個別")
    first, rest = kwargs["messages"][0]["content"]

    assert first["text"] + rest["text"] == "共通と個別"
    assert first["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in rest


@pytest.mark.parametrize("prefix", [None, "", "別の文", "共通と個別"])
def test_unusable_cache_prefix_sends_the_plain_prompt(prefix):
    kwargs, _ = _send({"cache_prefix": prefix}, contents="共通と個別")

    assert kwargs["messages"][0]["content"] == "共通と個別"


def _detect_calls(monkeypatch, config=None):
    """全ルール × 文脈あり／なしで ③ Detect を呼び、API へ送った引数を集める。"""
    client = AnthropicGenaiClient(default_model=MAIN)
    spy = _Spy()
    client._client = SimpleNamespace(messages=spy)
    monkeypatch.setattr("grace.llm_compat.create_chat_client", lambda _config: client)
    detect = create_violation_detector(config or GraceConfig())
    for i, rule in enumerate(RULESETS["ec_ad"].rules):
        detect(f"広告文{i}", rule, f"規程{i}", context="文脈" if i % 2 else "")
    return spy.calls


def test_detect_shares_one_cached_prefix_across_rules(monkeypatch):
    calls = _detect_calls(monkeypatch)
    blocks = [call["messages"][0]["content"] for call in calls]

    assert len(blocks) == len(RULESETS["ec_ad"].rules)
    assert len({b[0]["text"] for b in blocks}) == 1
    assert len({b[1]["text"] for b in blocks}) == len(blocks)
    assert all("cache_control" in b[0] for b in blocks)


# --- 1 件目だけ先に送る -------------------------------------------------------


DOCUMENT = "業界No.1の美容液です。販売価格は4,980円（税込）です。"


def test_other_detects_wait_for_the_first_response(review_stub, monkeypatch):
    """先頭の ③ Detect が終わるまで、残りは送られない。"""
    monkeypatch.setenv("GRACE_REVIEW_WORKERS", "4")
    lock = threading.Lock()
    started, first_done = [], []

    def detect(_text, _rule, _evidence):
        with lock:
            started.append(bool(first_done))
            first = len(started) == 1
        if first:
            time.sleep(0.2)
            first_done.append(True)
        return DetectVerdict(violates=False)

    review_stub.detect = detect
    review_agent.run_review_agent_core(DOCUMENT)

    assert len(started) > 4
    assert started[0] is False
    assert all(started[1:])


def test_a_failed_first_detect_releases_the_rest(review_stub, monkeypatch):
    """1 件目が判定できなくても、残りは待ち時間の上限まで待たされない。"""
    monkeypatch.setenv("GRACE_REVIEW_WORKERS", "4")
    monkeypatch.setattr(review_agent, "CACHE_WARMUP_TIMEOUT", 30.0)
    calls = []

    def detect(_text, rule, _evidence):
        calls.append(rule.rule_id)
        return None

    review_stub.detect = detect
    started = time.monotonic()
    review_agent.run_review_agent_core(DOCUMENT)

    assert len(calls) > 4
    assert time.monotonic() - started < 10


# --- effort ------------------------------------------------------------------


def test_effort_defaults_to_low_everywhere():
    config = GraceConfig()

    for name in ("reasoning_effort", "groundedness_effort", "detect_effort"):
        assert llm_effort(config, name) == "low"


def test_effort_is_none_when_the_config_has_no_value():
    assert llm_effort(SimpleNamespace(llm=SimpleNamespace()), "detect_effort") is None
    assert llm_effort(None, "detect_effort") is None


def test_unknown_effort_is_rejected():
    with pytest.raises(ValidationError):
        LLMConfig(detect_effort="midium")


def test_raised_effort_is_sent_and_widens_max_tokens():
    low, _ = _send({"max_output_tokens": 512, "effort": "low"})
    medium, _ = _send({"max_output_tokens": 512, "effort": "medium"})

    assert medium["output_config"] == {"effort": "medium"}
    assert medium["max_tokens"] == low["max_tokens"] * 2


def test_detect_effort_reaches_the_api(monkeypatch):
    config = GraceConfig(llm=LLMConfig(detect_effort="medium"))

    assert {c["output_config"]["effort"] for c in _detect_calls(monkeypatch, config)} == {"medium"}
