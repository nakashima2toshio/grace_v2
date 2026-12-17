"""LLM 使用量の計測（トークン・コスト・所要時間）。

1 リクエスト（Support の 1 問・Review の 1 文書）で LLM を何回呼び、何トークン使い、
いくらかかったかを記録する。記録するのは `grace/llm_compat.py` の 1 か所だけで、
planner / executor / confidence / tools / gates のどこから呼んでも漏れない。

## なぜ config に持たせるか

コア（`run_support_agent_core` / `run_review_agent_core`）は、リクエストごとに
`copy.deepcopy(get_config())` を作り、以降の部品すべてへ渡す。LLM クライアントも
`create_chat_client(config)` で作る。だから記録係をこの複製に付ければ、

- **他のジョブと混ざらない**（複製はリクエスト単位）
- **スレッドをまたいでも届く**（executor の先読みや Review の並列判定は別スレッドで動く。
  `contextvars` は `ThreadPoolExecutor` へ自動では引き継がれない）

共有シングルトン（`get_config()` の戻り）には付けない。付けていない config から作った
クライアントは記録しないだけで、動作は変わらない。

## 費用の上限

記録係は、リクエスト 1 回の LLM 代の上限（`limit_usd`）も持つ。使った額が上限に達したら、
次の呼び出しを**送る前に** `LLMCostLimitError` で止める（`check_limit`）。値は `config.cost` の
`per_query_limit_usd`（Support）/ `per_review_limit_usd`（Review）で、コアが `cost_limit()` で渡す。

- 送る前に見るので、最後の 1 回（並列に呼ぶ区間では同時に走っている数回）の分だけ上限を超えうる
- 止めた後の扱いはコアが決める（Support は有人へ回す・Review は残りを判定せず打ち切る）

## 含まないもの

Gemini Embedding・Web 検索 API（SerpAPI 等）の料金と、データ準備（`helper/helper_llm.py` を使う
チャンク化・Q/A 生成）は対象外。ここで分かるのは**エージェント実行の LLM 代**だけである。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Callable, Optional

from config import ModelConfig

# config に記録係を付けるときの属性名（GraceConfig では PrivateAttr として宣言している）
_ATTR = "_usage_tracker"

# ステップの外で呼ばれた分（通常は出ない）
_NO_STEP = "other"


class LLMCostLimitError(RuntimeError):
    """1 リクエストの LLM 代が上限に達したため、呼び出しを送らずに止めた。"""


def cost_limit(config: Any, name: str) -> Optional[float]:
    """`config.cost.<name>` の上限（USD）。0 以下・未設定は「上限なし」で None。"""
    value = getattr(getattr(config, "cost", None), name, None)
    # テストの MagicMock は何を聞いても属性を返すので、数値であることを確かめる
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value > 0 else None


def estimate_llm_cost(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> Optional[float]:
    """1 回の呼び出しの料金（USD）。単価表に無いモデルは None。

    ⚠️ `ModelConfig.get_model_pricing()` は使わない。未知のモデルに別モデルの単価を
    返すため、誤った金額が正しい顔をして集計に混ざる。分からないものは None にして、
    `UsageTracker.summary()` の `unpriced_calls` で見えるようにする。

    `input_tokens` は API の `usage.input_tokens`（キャッシュ分を**含まない**）。
    長いプロンプトの割増（軽量モデルの 100K トークン超）は考慮しない。
    """
    pricing = ModelConfig.MODEL_PRICING.get(model)
    if pricing is None:
        return None
    read_rate = ModelConfig.CACHE_READ_RATES.get(model, ModelConfig.CACHE_READ_RATE_DEFAULT)
    billed_input = (
        input_tokens
        + cache_read_tokens * read_rate
        + cache_write_tokens * ModelConfig.CACHE_WRITE_RATE
    )
    return (billed_input * pricing["input"] + output_tokens * pricing["output"]) / 1000


@dataclass(frozen=True)
class LLMCall:
    """LLM 呼び出し 1 回の記録。"""

    step: str
    model: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    elapsed_sec: float
    cost_usd: Optional[float]


def _tokens(usage: Any, name: str) -> int:
    value = getattr(usage, name, 0)
    return value if isinstance(value, int) else 0


def _totals(calls: list[LLMCall]) -> dict[str, Any]:
    return {
        "calls": len(calls),
        "input_tokens": sum(c.input_tokens for c in calls),
        "output_tokens": sum(c.output_tokens for c in calls),
        "cache_read_tokens": sum(c.cache_read_tokens for c in calls),
        "cache_write_tokens": sum(c.cache_write_tokens for c in calls),
        "cost_usd": round(sum(c.cost_usd or 0.0 for c in calls), 6),
        "llm_sec": round(sum(c.elapsed_sec for c in calls), 2),
    }


class UsageTracker:
    """1 リクエスト分の LLM 呼び出しを貯める（スレッドセーフ）。"""

    def __init__(self, limit_usd: Optional[float] = None) -> None:
        self._lock = threading.Lock()
        self._calls: list[LLMCall] = []
        self._failures: list[str] = []
        self._spent = 0.0
        # このリクエストの LLM 代の上限（None = 上限なし）
        self.limit_usd = limit_usd
        # 上限のために止めた呼び出しが 1 回でもあるか
        self.limited = False
        # いま実行中のパイプラインのステップ（コアの step_started / step_finished が書く）
        self.step: Optional[str] = None

    def __deepcopy__(self, _memo: dict) -> "UsageTracker":
        """config をさらに複製しても**同じ**記録係を指す（同じリクエストの続きなので）。"""
        return self

    def record(
        self,
        model: str,
        usage: Any,
        elapsed_sec: float,
        step: Optional[str] = None,
    ) -> None:
        """応答が返った呼び出しを 1 回記録する（拒否・打ち切りも課金されるので含める）。"""
        tokens = (
            _tokens(usage, "input_tokens"),
            _tokens(usage, "output_tokens"),
            _tokens(usage, "cache_read_input_tokens"),
            _tokens(usage, "cache_creation_input_tokens"),
        )
        call = LLMCall(
            step or _NO_STEP, model, *tokens,
            elapsed_sec=elapsed_sec,
            cost_usd=estimate_llm_cost(model, *tokens),
        )
        with self._lock:
            self._calls.append(call)
            self._spent += call.cost_usd or 0.0

    def limit_reached(self) -> bool:
        """使った額が上限に達しているか（止めるかどうかを先に知りたい呼び出し側用）。"""
        with self._lock:
            return self.limit_usd is not None and self._spent >= self.limit_usd

    def check_limit(self) -> None:
        """上限に達していれば `LLMCostLimitError`。LLM へ送る直前に呼ぶ。"""
        if not self.limit_reached():
            return
        self.limited = True
        error = LLMCostLimitError(f"LLM 代が上限 ${self.limit_usd:.2f} に達したため、呼び出しを止めました")
        self.record_failure(error)
        raise error

    def record_failure(self, error: BaseException) -> None:
        """例外で終わった呼び出しを記録する。

        パイプラインは LLM の失敗を握って安全側（エスカレ・要確認）へ倒すので、
        結果だけ見ても失敗したことが分からない。
        """
        with self._lock:
            self._failures.append(f"{type(error).__name__}: {str(error)[:200]}")

    def summary(self) -> dict[str, Any]:
        """合計と、モデル別・ステップ別の内訳（JSON 化できる dict）。

        - `llm_sec` は各呼び出しの所要時間の**合計**。並列に呼ぶ区間があるので、
          実際の待ち時間より長くなりうる
        - `unpriced_calls` が 1 以上なら `cost_usd` は実際より少ない（上限もその分だけ効きが遅れる）
        - `limited` は上限のために止めた呼び出しがあったか。止めた分は `failed_calls` にも入る
        - ステップは「呼び出した時点で実行中だったステップ」。executor が先に始める
          最終回答の根拠検証（③ の分）は `execute` に入る
        """
        with self._lock:
            calls = list(self._calls)
            failures = list(self._failures)

        def group(key: Callable[[LLMCall], str]) -> dict[str, dict[str, Any]]:
            names = dict.fromkeys(key(c) for c in calls)   # 出現順
            return {name: _totals([c for c in calls if key(c) == name]) for name in names}

        return {
            **_totals(calls),
            "unpriced_calls": sum(c.cost_usd is None for c in calls),
            "failed_calls": len(failures),
            "failures": failures,
            "limit_usd": self.limit_usd,
            "limited": self.limited,
            "by_model": group(lambda c: c.model),
            "by_step": group(lambda c: c.step),
        }


def attach_usage_tracker(config: Any, tracker: UsageTracker) -> None:
    """リクエスト単位の config に記録係を付ける。

    ⚠️ `get_config()` の戻り（共有シングルトン）に付けないこと。必ず複製に付ける。
    """
    setattr(config, _ATTR, tracker)


def get_usage_tracker(config: Any) -> Optional[UsageTracker]:
    """config に付いている記録係（無ければ None）。"""
    tracker = getattr(config, _ATTR, None)
    # テストの MagicMock は何を聞いても属性を返すので、型で確かめる
    return tracker if isinstance(tracker, UsageTracker) else None


def format_usage(summary: dict[str, Any]) -> str:
    """実行ログに出す 1 行。"""
    text = (
        f"LLM {summary['calls']} 回 / 入力 {summary['input_tokens']:,}・"
        f"出力 {summary['output_tokens']:,} トークン / ${summary['cost_usd']:.4f}"
    )
    if summary["unpriced_calls"]:
        text += f"（単価不明の {summary['unpriced_calls']} 回を含まない）"
    if summary["failed_calls"]:
        text += f" / ⚠️ 失敗 {summary['failed_calls']} 回"
    if summary.get("limited"):
        text += f"（上限 ${summary['limit_usd']:.2f} に達して止めた分を含む）"
    return text
