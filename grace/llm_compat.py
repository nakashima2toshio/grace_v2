"""
GRACE LLM 互換クライアント

GRACE 本体（planner / executor / confidence / tools）は当初
google-genai の `client.models.generate_content(...)` 形式で実装されている。
本プロジェクトは Anthropic を LLM プロバイダーとするため、同一の呼び出し
インターフェースを保ったまま Anthropic API を呼び出すアダプターを提供する。

これにより、各呼び出しサイトのコードは

    response = client.models.generate_content(
        model=...,
        contents="...",
        config=types.GenerateContentConfig(...),
    )
    text = response.text

をそのまま維持できる（client の生成だけ `create_chat_client(config)` に置き換える）。

Embedding（`client.models.embed_content`）は Gemini を継続利用するため、
本アダプターは LLM テキスト生成（generate_content）のみを対象とする。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Optional

from config import ModelConfig
from grace.usage import UsageTracker, get_usage_tracker

logger = logging.getLogger(__name__)

# Gemini をそのまま使う場合のプロバイダー名
_GEMINI_PROVIDERS = {"gemini", "google", "google-genai", "genai"}
# 既定。"claude" は従来（未知の名前はすべて Anthropic だった）でも通っていた別名
_ANTHROPIC_PROVIDERS = {"anthropic", "claude"}

# Anthropic デフォルトモデル（config 未指定時のフォールバック）。実体は config.py::ModelConfig.DEFAULT_MODEL
DEFAULT_ANTHROPIC_MODEL = ModelConfig.DEFAULT_MODEL

# 拡張思考を有効にするときに本文用として最低限確保するトークン数。
# Anthropic は max_tokens > budget_tokens を要求し、差分が本文の取り分になる。
_MIN_TEXT_TOKENS = 1024

# Anthropic が要求する thinking budget の下限。
_MIN_THINKING_BUDGET = 1024

# 思考を無効化できないモデル（ModelConfig.ALWAYS_THINKING_MODELS）で確保する max_tokens の下限。
# これらのモデルでは max_tokens が「思考 + 本文」の合計上限になるため、
# `max_output_tokens: 10` のような短い呼び出しをそのまま渡すと思考だけで使い切り、
# 本文が空になる。
_ALWAYS_THINKING_MIN_TOKENS = 4096

# 思考を無効化できないモデルの既定の effort。呼び出し側が `config["effort"]` で上書きできる。
_DEFAULT_EFFORT = "low"


class LLMRefusalError(RuntimeError):
    """安全性分類器による拒否（`stop_reason == "refusal"`）。

    拒否は通常の応答として届くため、握りつぶすと「本文が空の成功」に見える。
    呼び出し側の既存の `except Exception` フォールバックへ載せるため例外にする。
    """

    def __init__(self, category: Optional[str] = None):
        self.category = category
        super().__init__(f"モデルが応答を拒否しました（category={category or '不明'}）")


class LLMTruncatedError(RuntimeError):
    """JSON 応答が `max_tokens` で打ち切られた（再試行しても同じ）。"""


def _stop_category(message: Any) -> Optional[str]:
    details = getattr(message, "stop_details", None)
    category = getattr(details, "category", None)
    return category if isinstance(category, str) else None


def _thinking_budget(requested: Any, max_tokens: int) -> int:
    """拡張思考の budget を正規化する。0 / None / 不正値は「無効」。

    呼び出し側が `max_output_tokens` しか意識していないケースを壊さないよう、
    budget を要求されたときはここで下限（API 要件）を満たすまで引き上げる。
    max_tokens 側は呼び出し元で `budget + _MIN_TEXT_TOKENS` まで広げる。
    """
    try:
        value = int(requested or 0)
    except (TypeError, ValueError):
        return 0
    if value <= 0:
        return 0
    return max(value, _MIN_THINKING_BUDGET)


class _UsageMetadata:
    """genai の usage_metadata 互換オブジェクト。"""

    def __init__(self, prompt_token_count: int = 0, candidates_token_count: int = 0):
        self.prompt_token_count = prompt_token_count
        self.candidates_token_count = candidates_token_count


class _GenaiCompatResponse:
    """genai の generate_content レスポンス互換オブジェクト。

    呼び出しサイトが参照する属性のみを提供する:
        - .text          : 生成テキスト
        - .parsed         : 構造化出力（Anthropic では None。呼び出し側が手動 JSON パースする）
        - .usage_metadata : トークン使用量
    """

    def __init__(self, text: str, usage: Optional[_UsageMetadata] = None):
        self.text = text
        self.parsed = None
        self.usage_metadata = usage or _UsageMetadata()


@dataclass(frozen=True)
class ToolCall:
    """Claude が求めたツールの呼び出し 1 件。"""

    id: str
    name: str
    input: dict[str, Any]


@dataclass(frozen=True)
class ToolTurn:
    """ツールを渡した呼び出し 1 回分の応答（`_AnthropicModels.generate_tool_turn`）。

    `content` は応答の content をそのまま持つ。次の呼び出しで会話へ戻すときは、思考ブロックも
    含めて**一切変えずに** `{"role": "assistant", "content": turn.content}` として足すこと。
    """

    content: Any
    tool_calls: list[ToolCall]
    text: str


def tool_result(call: ToolCall, content: str, *, is_error: bool = False) -> dict[str, Any]:
    """ツールの実行結果を、会話へ戻す `tool_result` ブロックにする。

    1 回の応答で複数のツールを求められたら、**全件分を 1 つの user メッセージに**まとめて返す。
    失敗・拒否した呼び出しも省かず、`is_error=True` と理由を返す（Claude が別の手を選べる）。
    """
    block: dict[str, Any] = {"type": "tool_result", "tool_use_id": call.id, "content": content}
    if is_error:
        block["is_error"] = True
    return block


def _text_of(message: Any) -> str:
    """応答の text ブロックを連結する（思考・ツール呼び出しのブロックは含めない）。"""
    texts = (getattr(block, "text", None) for block in getattr(message, "content", None) or [])
    return "".join(t for t in texts if t)


def _extract_config(config: Any) -> dict[str, Any]:
    """生成設定から必要なキーを取り出す。

    LLM テキスト生成は Anthropic 専用へ移行したため、呼び出し側は
    google-genai の `types.GenerateContentConfig` ではなく **plain dict** で
    設定を渡す。後方互換のため属性アクセス（旧 GenerateContentConfig 等）にも対応する。
    """
    if config is None:
        return {}
    out: dict[str, Any] = {}
    for key in ("temperature", "max_output_tokens", "response_mime_type",
                "response_schema", "thinking_budget_tokens", "effort", "cache_prefix"):
        if isinstance(config, dict):
            out[key] = config.get(key)
        else:
            out[key] = getattr(config, key, None)
    return out


def _strict_schema(node: Any) -> Any:
    """JSON Schema の全項目を必須にし、既定値（`default`）と `title` を落とす。

    ⚠️ **省略可のまま渡すと、省略された項目が既定値で埋まる。** `DetectVerdict.violates` の
    既定は False なので、モデルが省くと違反が「違反なし」になり、誰も気付けない。
    全項目が必須なら出力の順番もスキーマどおりに固定される（必須の項目が先に出る仕様のため）。
    """
    if isinstance(node, list):
        return [_strict_schema(v) for v in node]
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    for key, value in node.items():
        if key in ("default", "title"):
            continue
        if key in ("properties", "$defs"):
            # この下のキーは項目名・型名。`title` という名前の項目を落とさないよう分けて扱う
            out[key] = {name: _strict_schema(child) for name, child in value.items()}
        else:
            out[key] = _strict_schema(value)
    if "properties" in out:
        out["required"] = list(out["properties"])
    return out


@lru_cache(maxsize=None)
def _output_schema(model_class: Any) -> dict[str, Any]:
    """Pydantic モデルを Structured Outputs（`output_config.format`）のスキーマへ変換する。

    API が受け付けない制約（`minimum` / `maxLength` 等）は SDK の `transform_schema` が説明文へ移す。
    強制はされないので、範囲の検証は従来どおり呼び出し側の `model_validate_json` が行う。
    """
    from anthropic import transform_schema

    return transform_schema(_strict_schema(model_class.model_json_schema()))


def _user_content(prompt: str, cache_prefix: Any) -> Any:
    """user メッセージの content。`cache_prefix` があれば、そこまでをキャッシュ対象にする。

    本文は変えず、共通の先頭部分とそれ以降の 2 ブロックに分けるだけである。
    先頭が 1 文字でも違えば効かないので、一致しないときは分けずに送る。
    """
    if not isinstance(cache_prefix, str) or not cache_prefix:
        return prompt
    rest = prompt[len(cache_prefix):]
    if not prompt.startswith(cache_prefix) or not rest:
        logger.warning("cache_prefix がプロンプトの先頭と一致しないため、キャッシュを使いません")
        return prompt
    return [
        {"type": "text", "text": cache_prefix, "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": rest},
    ]


def _strip_to_json(text: str) -> str:
    """Markdown フェンスや前後の散文を除去し、JSON 本体（{...} or [...]）を抽出する。"""
    s = text.strip()
    if s.startswith("```"):
        # ```json ... ``` / ``` ... ``` を剥がす
        body = s.split("\n", 1)
        if len(body) == 2:
            s = body[1]
        s = s.rsplit("```", 1)[0].strip()
    # オブジェクト/配列のいずれか先に出現する方を抽出
    candidates = [i for i in (s.find("{"), s.find("[")) if i >= 0]
    if not candidates:
        return s
    start = min(candidates)
    end = max(s.rfind("}"), s.rfind("]")) + 1
    if end > start:
        return s[start:end]
    return s


def _apply_thinking(kwargs: dict[str, Any], cfg: dict[str, Any]) -> None:
    """思考・effort・temperature を、モデルの世代に合わせて `kwargs` に足す。

    一部のモデル（ADAPTIVE_THINKING_MODELS）は thinking が **既定で有効**で、
    その場合 max_tokens は「思考 + 本文」の合計上限になり、temperature は
    指定できない。GRACE の呼び出しサイトには
    `max_output_tokens: 10`（複雑度推定・意図分類・情報なし判定）や
    `temperature: 0.0`（groundedness / JSON 生成）が多数あるため、
    既定を暗黙に任せるとモデル差し替えの瞬間に「本文が空」「API エラー」で
    壊れる。ここで **常に明示** し、呼び出し側が budget を渡したときだけ有効化する。

    送り方はモデル世代で 3 通りに分かれる（config.py::ModelConfig）:
      - どの表にも無いモデル          : enabled + budget_tokens / disabled。temperature 可
      - ADAPTIVE_THINKING_MODELS      : adaptive / disabled。temperature は 400
      - ALWAYS_THINKING_MODELS        : 思考は無効化できない（disabled も 400）。
                                        thinking を省略し、effort（既定 low）で思考を抑える
    """
    model_name = kwargs["model"]
    max_tokens = kwargs["max_tokens"]
    budget = _thinking_budget(cfg.get("thinking_budget_tokens"), max_tokens)
    if budget:
        if ModelConfig.uses_adaptive_thinking(model_name):
            # budget_tokens を受け付けない世代。思考量は adaptive に任せる。
            kwargs["thinking"] = {"type": "adaptive"}
        else:
            kwargs["thinking"] = {"type": "enabled", "budget_tokens": budget}
        # 思考中は温度指定不可。呼び出し側の temperature は無視する。
        kwargs["max_tokens"] = max(max_tokens, budget + _MIN_TEXT_TOKENS)
    elif ModelConfig.thinking_always_on(model_name):
        # 「思考なし」の代わりに最小の effort で走らせ、本文の取り分を確保する。
        # effort を上げた呼び出しは思考が増えるので、下限も倍にする。
        effort = cfg.get("effort") or _DEFAULT_EFFORT
        kwargs["output_config"] = {**kwargs.get("output_config", {}), "effort": effort}
        floor = _ALWAYS_THINKING_MIN_TOKENS * (1 if effort == _DEFAULT_EFFORT else 2)
        kwargs["max_tokens"] = max(max_tokens, floor)
    else:
        kwargs["thinking"] = {"type": "disabled"}
        temperature = cfg.get("temperature")
        if temperature is not None and ModelConfig.supports_temperature(model_name):
            kwargs["temperature"] = float(temperature)


class _AnthropicModels:
    """genai の `client.models` 互換ラッパー（`generate_content`）と、ツール用の `generate_tool_turn`。"""

    def __init__(
        self, client_getter: Any, default_model: str, usage_tracker: Optional[UsageTracker] = None,
    ):
        # client_getter は呼び出し時に Anthropic クライアントを遅延生成する callable。
        # （genai.Client() と同様、構築時には SDK import / API キーを要求しない）
        self._get_client = client_getter
        self._default_model = default_model
        self._usage_tracker = usage_tracker

    def _create(self, kwargs: dict[str, Any]) -> Any:
        """`messages.create` を 1 回呼び、使用量を記録する（再試行も 1 回ずつ数える）。"""
        tracker = self._usage_tracker
        if tracker is None:
            return self._get_client().messages.create(**kwargs)
        tracker.check_limit()   # 上限に達していれば、送らずに LLMCostLimitError
        step = tracker.step     # 応答を待つ間に次のステップへ進みうるので、先に控える
        started = time.monotonic()
        try:
            message = self._get_client().messages.create(**kwargs)
        except Exception as e:
            tracker.record_failure(e)
            raise
        tracker.record(
            kwargs["model"],
            getattr(message, "usage", None),
            time.monotonic() - started,
            step=step,
        )
        return message

    def _send(self, kwargs: dict[str, Any], must_complete: Optional[str] = None) -> Any:
        """1 回送り、停止理由を確かめる。

        `stop_reason` を見ないと、拒否は「本文が空の成功」、上限到達は「途中で切れた JSON」
        として下流へ流れ、原因が分からないまま失敗する。

        `must_complete` は途中で切れると使えない応答の呼び名（JSON・ツール呼び出し）。
        指定があれば、打ち切られたとき上限を倍にして 1 回だけ再試行し、それでも切れたら
        例外にする（有効な JSON に見えても失敗扱い）。思考が `max_tokens` を食い切った
        可能性が高いため。
        """
        message = self._create(kwargs)
        self._raise_if_refused(message)
        if getattr(message, "stop_reason", None) != "max_tokens":
            return message
        if must_complete is None:
            # 自由文の回答は途中まででも使えるので返すが、切れたことは残す
            logger.warning(
                "応答が max_tokens=%s で打ち切られました（model=%s）",
                kwargs["max_tokens"], kwargs["model"],
            )
            return message
        limit = ModelConfig.get_model_limits(kwargs["model"])["max_output"]
        widened = min(int(kwargs["max_tokens"]) * 2, limit)
        if widened > int(kwargs["max_tokens"]):
            logger.warning(
                "%sが max_tokens=%s で打ち切られたため %s へ広げて再試行します（model=%s）",
                must_complete, kwargs["max_tokens"], widened, kwargs["model"],
            )
            kwargs["max_tokens"] = widened
            message = self._create(kwargs)
            self._raise_if_refused(message)
        if getattr(message, "stop_reason", None) == "max_tokens":
            raise LLMTruncatedError(
                f"{must_complete}が max_tokens={kwargs['max_tokens']} で打ち切られました"
                f"（model={kwargs['model']}）"
            )
        return message

    @staticmethod
    def _raise_if_refused(message: Any) -> None:
        if getattr(message, "stop_reason", None) == "refusal":
            raise LLMRefusalError(_stop_category(message))

    def generate_tool_turn(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system: str,
        model: Optional[str] = None,
        config: Any = None,
    ) -> ToolTurn:
        """ツールを渡して 1 回呼び、Claude が求めたツール呼び出しを返す（ツールは実行しない）。

        ループは呼び出し側が回す: 応答（`ToolTurn.content`）と実行結果（`tool_result`）を
        `messages` の**末尾に足して**もう一度呼び、`tool_calls` が空になったら終わり。

        - `messages` の過去の分は書き換えない。思考ブロックは、それを生んだ会話の中でだけ有効
        - ツールを使うかは Claude が決める（`tool_choice` は送らない＝ auto）。思考を無効化
          できないモデルは、強制（any / tool）を 400 で断る
        - 会話は毎回はじめから送るので、末尾までをプロンプトキャッシュの対象にする
        """
        cfg = _extract_config(config)
        kwargs: dict[str, Any] = {
            "model": model or self._default_model,
            "max_tokens": int(cfg.get("max_output_tokens") or 2048),
            "system": system,
            "tools": tools,
            "messages": messages,
            "cache_control": {"type": "ephemeral"},
        }
        _apply_thinking(kwargs, cfg)
        message = self._send(kwargs, must_complete="ツール呼び出しの応答")
        content = message.content
        return ToolTurn(
            content=content,
            tool_calls=[
                ToolCall(id=block.id, name=block.name, input=dict(block.input or {}))
                for block in content if getattr(block, "type", None) == "tool_use"
            ],
            text=_text_of(message),
        )

    def generate_content(
        self,
        model: Optional[str] = None,
        contents: Any = None,
        config: Any = None,
        **_kwargs: Any,
    ) -> _GenaiCompatResponse:
        cfg = _extract_config(config)
        model_name = model or self._default_model

        # contents は GRACE 本体では常に str。念のため文字列化する。
        prompt = contents if isinstance(contents, str) else str(contents)

        # JSON 出力の要求は 2 通り。
        #   - response_schema（Pydantic モデル）あり: Structured Outputs。形式は API が守らせる
        #   - response_mime_type だけ            : スキーマが無いので、文章で頼んで JSON を取り出す
        schema_class = cfg.get("response_schema")
        structured = callable(getattr(schema_class, "model_json_schema", None))
        want_json = structured or cfg.get("response_mime_type") == "application/json"

        system_prompt = None
        if want_json and not structured:
            system_prompt = (
                "あなたは厳密な JSON ジェネレーターです。"
                "出力は有効な JSON オブジェクト 1 個のみとし、"
                "Markdown のコードブロックや説明文を一切含めないでください。"
            )

        # Anthropic は max_tokens 必須。genai の max_output_tokens を流用し、
        # 未指定時は十分な既定値を確保する。
        max_tokens = int(cfg.get("max_output_tokens") or 2048)

        kwargs: dict[str, Any] = {
            "model": model_name,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "user", "content": _user_content(prompt, cfg.get("cache_prefix"))}
            ],
        }
        if system_prompt:
            kwargs["system"] = system_prompt
        if structured:
            kwargs["output_config"] = {
                "format": {"type": "json_schema", "schema": _output_schema(schema_class)},
            }

        _apply_thinking(kwargs, cfg)

        message = self._send(kwargs, must_complete="JSON 応答" if want_json else None)
        text = _text_of(message)

        # スキーマ無しの JSON は、呼び出し側が response.text を直接 json.loads するので、
        # Markdown コードフェンスや前後の散文を除去して JSON 本体だけを返す。
        # （Structured Outputs の応答は JSON そのものなので触らない）
        if want_json and not structured and text:
            text = _strip_to_json(text)

        usage = getattr(message, "usage", None)
        usage_meta = _UsageMetadata(
            prompt_token_count=getattr(usage, "input_tokens", 0) or 0,
            candidates_token_count=getattr(usage, "output_tokens", 0) or 0,
        )
        return _GenaiCompatResponse(text=text, usage=usage_meta)


class AnthropicGenaiClient:
    """genai.Client 互換の Anthropic クライアント。

    `.models.generate_content(...)` と、genai には無い `.models.generate_tool_turn(...)` を持つ。
    """

    def __init__(
        self, default_model: str, api_key: Optional[str] = None,
        usage_tracker: Optional[UsageTracker] = None,
    ):
        self._default_model = default_model
        self._api_key = api_key
        self._client: Any = None
        # genai.Client() と同様、構築時には SDK import / API キー検証を行わず、
        # 最初の generate_content 呼び出し時に遅延生成する（import 安全性のため）。
        self.models = _AnthropicModels(self._ensure_client, default_model, usage_tracker)

    def _ensure_client(self) -> Any:
        if self._client is None:
            try:
                import anthropic
            except ImportError as exc:  # pragma: no cover - 依存未導入
                raise ImportError(
                    "anthropic パッケージが必要です。`pip install anthropic` を実行してください。"
                ) from exc
            # API キー・ベース URL は環境変数（ANTHROPIC_API_KEY / ANTHROPIC_BASE_URL）から解決
            self._client = (
                anthropic.Anthropic(api_key=self._api_key)
                if self._api_key else anthropic.Anthropic()
            )
        return self._client


def create_chat_client(config: Any = None) -> Any:
    """GRACE 本体のテキスト生成用クライアントを生成する。

    config.llm.provider に応じて以下を返す:
        - "gemini"/"google" → google-genai の genai.Client()
        - "anthropic"       → AnthropicGenaiClient（genai 互換）

    いずれの戻り値も `client.models.generate_content(...)` を提供する。
    config に記録係（`grace.usage.attach_usage_tracker`）が付いていれば、Anthropic の
    呼び出しごとにトークン・コストを記録する。
    """
    provider = "anthropic"
    model = DEFAULT_ANTHROPIC_MODEL
    llm = getattr(config, "llm", None) if config is not None else None
    if llm is not None:
        # 検証するのは文字列で指定された名前だけ（テストの MagicMock 等、文字列でない値は既定のまま）
        configured = getattr(llm, "provider", None)
        if isinstance(configured, str) and configured:
            provider = configured.lower()
        model = getattr(llm, "model", None) or model

    if provider in _GEMINI_PROVIDERS:
        from google import genai
        return genai.Client()

    # ⚠️ 未知のプロバイダ名は ValueError。2026-09-26 まで黙って Anthropic にしていたため、
    #    grace_config.yml の llm.provider の打ち間違い（例 "anthropc"）に気付けなかった。
    if provider not in _ANTHROPIC_PROVIDERS:
        raise ValueError(
            f"未知の LLM プロバイダです: config.llm.provider={provider!r}"
            "（anthropic / gemini のいずれか）"
        )

    return AnthropicGenaiClient(default_model=model, usage_tracker=get_usage_tracker(config))
