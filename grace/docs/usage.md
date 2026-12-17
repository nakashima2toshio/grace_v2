# usage.py - LLM 使用量の計測（トークン・コスト・所要時間） ドキュメント

**Version 1.1** | 最終更新: 2026-12-17

---

## 目次

1. [概要](#概要)
2. [アーキテクチャ構成図](#1-アーキテクチャ構成図)
3. [モジュール構成図](#2-モジュール構成図)
4. [クラス・関数一覧表](#3-クラス関数一覧表)
5. [クラス・関数 IPO詳細](#4-クラス関数-ipo詳細)
6. [設定・定数](#5-設定定数)
7. [エクスポート](#6-エクスポート)
8. [変更履歴](#7-変更履歴)
9. [付録: 依存関係図](#付録-依存関係図)

---

## 概要

`grace/usage.py` は、1 リクエスト（GRACE-Support の 1 問・GRACE-Review の 1 文書）で LLM を何回呼び、何トークン使い、
いくらかかったかを記録するモジュールです。記録するのは `grace/llm_compat.py` の 1 か所だけなので、planner / executor / confidence /
tools / gates のどこから呼んでも漏れません。集計は `SupportResult.usage` / `ReviewResult.usage` と実行ログの `[usage]` 行に出ます。

2026-12-17 からは、**1 リクエストの LLM 代の上限**もここで止めます。使った額が上限に達したら、次の呼び出しを送る前に
`LLMCostLimitError` を投げます（既定は Support $0.50・Review $3.00）。

> ⚠️ **分かるのはエージェント実行の LLM 代だけ。** Gemini Embedding・Web 検索 API の料金と、データ準備
> （`helper/helper_llm.py` を使うチャンク化・Q/A 生成）は含まない。長いプロンプトの割増（軽量モデルの 100K トークン超）も考慮しない。

### 主な責務

- リクエスト単位の設定に記録係を付け、ほかのジョブと混ざらないようにする
- LLM 呼び出しごとにモデル・トークン・所要時間・実行中のステップを記録する
- トークン数を料金（USD）に換算し、単価が分からないものは分からないと示す
- 合計とモデル別・ステップ別の内訳を、画面・評価で使える形にまとめる
- 使った額が上限に達したら、次の呼び出しを送る前に止める

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | リクエスト単位の受け渡し | `usage.py`（`attach_usage_tracker` / `get_usage_tracker`） | コアが `copy.deepcopy(get_config())` の複製に付け、`create_chat_client(config)` が受け取る |
| 2 | 呼び出しの記録 | `usage.py`（`UsageTracker.record` / `record_failure`）＋ `llm_compat.py`（`_AnthropicModels._create`） | 再試行も 1 回ずつ数える。例外で終わった呼び出しは `failures` に残す |
| 3 | 料金への換算 | `usage.py`（`estimate_llm_cost`）＋ 直下 `config.py`（`ModelConfig.MODEL_PRICING` / `CACHE_READ_RATES`） | 単価表に無いモデルは `None`（`unpriced_calls` に数える） |
| 4 | 集計 | `usage.py`（`UsageTracker.summary` / `format_usage`） | JSON 化できる dict と、ログ用の 1 行 |
| 5 | 費用の上限 | `usage.py`（`UsageTracker.limit_reached` / `check_limit`・`cost_limit`）＋ `llm_compat.py`（`_AnthropicModels._create`） | 上限は `config.cost` の `per_query_limit_usd` / `per_review_limit_usd`。止めた後の扱いはコアが決める |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体構成

```mermaid
flowchart TB
    subgraph CALLER["呼び出し側"]
        SUP["support_agent.py / review_agent.py"]
        EVAL["scripts/eval_support.py"]
    end
    subgraph MODULE["usage.py"]
        ATT["attach_usage_tracker / get_usage_tracker"]
        TRK["UsageTracker"]
        COST["estimate_llm_cost"]
    end
    subgraph EXT["外部・下位モジュール"]
        LLM["llm_compat.py（messages.create の前後）"]
        PRICE["config.py ModelConfig（単価表）"]
        API["Anthropic Claude"]
    end
    SUP -->|"複製した config に付ける"| ATT
    ATT --> LLM
    LLM --> API
    LLM -->|"応答の usage"| TRK
    TRK --> COST
    COST --> PRICE
    TRK -->|"summary()"| SUP
    SUP -->|"result.usage"| EVAL
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class SUP,EVAL,ATT,TRK,COST,LLM,PRICE,API default
style CALLER fill:#1a1a1a,stroke:#fff,color:#fff
style MODULE fill:#1a1a1a,stroke:#fff,color:#fff
style EXT fill:#1a1a1a,stroke:#fff,color:#fff
```

### 1.2 データフロー

1. コアが `UsageTracker()` を作り、`copy.deepcopy(get_config())` の複製へ `attach_usage_tracker()` で付ける
2. planner / executor / verifier / gates が、その config で `create_chat_client(config)` を呼ぶ。クライアントが記録係を受け取る
3. コアの `step_started` / `step_finished` が `tracker.step` を書き、`messages.create` のたびに 1 回分が記録される
4. 最後にコアが `tracker.summary()` を結果の `usage` に入れ、`format_usage()` の 1 行をログに出す

**なぜ config に持たせるか**: 複製はリクエスト単位なのでほかのジョブと混ざらず、オブジェクトの参照なので別スレッド
（executor の先読み・Review の並列判定）からも同じ記録係に届く。`contextvars` は `ThreadPoolExecutor` へ自動では引き継がれない。

---

## 2. モジュール構成図

### 2.1 内部モジュール構成

```mermaid
flowchart TB
    subgraph PASS["受け渡し"]
        ATT["attach_usage_tracker()"]
        GET["get_usage_tracker()"]
    end
    subgraph REC["記録と集計"]
        TRK["UsageTracker"]
        CALL["LLMCall"]
        TOK["_tokens()"]
        TOT["_totals()"]
    end
    subgraph OUT["換算・表示"]
        COST["estimate_llm_cost()"]
        FMT["format_usage()"]
    end
    ATT --> TRK
    GET --> TRK
    TRK --> TOK
    TRK --> CALL
    TRK --> COST
    TRK --> TOT
    TOT --> FMT
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class ATT,GET,TRK,CALL,TOK,TOT,COST,FMT default
style PASS fill:#1a1a1a,stroke:#fff,color:#fff
style REC fill:#1a1a1a,stroke:#fff,color:#fff
style OUT fill:#1a1a1a,stroke:#fff,color:#fff
```

### 2.2 外部依存関係

| ライブラリ | 用途 |
|-----------|------|
| `threading` / `dataclasses` / `typing`（標準） | 排他・1 回分の記録の型 |

### 2.3 内部依存モジュール

| モジュール | 用途 |
|-----------|------|
| 直下 `config.ModelConfig` | `MODEL_PRICING` / `CACHE_READ_RATES` / `CACHE_READ_RATE_DEFAULT` / `CACHE_WRITE_RATE` |

`grace` の中には依存しない。使う側は `grace.llm_compat` と両コア。

---

## 3. クラス・関数一覧表

### 3.1 クラス一覧

#### UsageTracker

| メソッド | 概要 |
|---------|------|
| `__init__()` | 空の記録係を作る（`step` は `None`） |
| `__deepcopy__(memo)` | 複製しても同じ記録係を返す |
| `record(model, usage, elapsed_sec, step=None)` | 応答が返った 1 回を記録する |
| `record_failure(error)` | 例外で終わった 1 回を記録する |
| `summary()` | 合計と内訳の dict |

#### LLMCall（frozen dataclass）

1 回分の記録。`step` / `model` / `input_tokens` / `output_tokens` / `cache_read_tokens` / `cache_write_tokens` / `elapsed_sec` / `cost_usd`（単価不明は `None`）。

### 3.2 関数一覧

| 関数名 | 概要 |
|-------|------|
| `estimate_llm_cost(model, input_tokens, output_tokens, cache_read_tokens=0, cache_write_tokens=0)` | 1 回の料金（USD）。単価不明は `None` |
| `attach_usage_tracker(config, tracker)` | 複製した config に記録係を付ける |
| `get_usage_tracker(config)` | 付いている記録係（無ければ `None`） |
| `format_usage(summary)` | ログ用の 1 行 |
| `cost_limit(config, name)` | `config.cost.<name>` の上限。0 以下・未設定は `None`（上限なし） |
| `_tokens(usage, name)` | `usage` から整数を取り出す（無ければ 0） |
| `_totals(calls)` | 記録の列を合計する |

---

## 4. クラス・関数 IPO詳細

### 4.1 使用例

| # | パターン | いつ使うか | 例 |
|---|---------|-----------|----|
| 1 | **基本**: 本番の入口と同じ組み立て方 | エージェント 1 回分の使用量を取る | 4.1.1 |
| 2 | 料金だけを計算する | キャッシュの効果などを見積もる | 4.1.2 |

> 📝 **確かめ方（2026-12-16）**: どちらも実行した（4.1.1 は `messages.create` だけをスタブにした）。

#### 4.1.1 基本: 本番の入口と同じ組み立て方

```python
import copy

from grace.config import get_config
from grace.llm_compat import create_chat_client
from grace.usage import UsageTracker, attach_usage_tracker, format_usage

config = copy.deepcopy(get_config())      # 共有の設定には付けない
tracker = UsageTracker()
attach_usage_tracker(config, tracker)

client = create_chat_client(config)       # config に付いた記録係を、ここで受け取る
tracker.step = "execute"
client.models.generate_content(model=config.llm.model, contents="質問")
tracker.step = "confidence"
client.models.generate_content(model=config.llm.light_model, contents="質問")

summary = tracker.summary()
print(format_usage(summary))
print({step: v["cost_usd"] for step, v in summary["by_step"].items()})

# 実行結果（どちらの応答も入力 1,200・出力 300 トークンのスタブ）:
# LLM 2 回 / 入力 2,400・出力 600 トークン / $0.0057
# {'execute': 0.0054, 'confidence': 0.00027}
```

> ⚠️ **クライアントより先に付ける。** 記録係は `create_chat_client(config)` の時点で受け取る。あとから付けても、
> 作成済みのクライアントの呼び出しは記録されない。

#### 4.1.2 料金だけを計算する

```python
from grace.usage import estimate_llm_cost

estimate_llm_cost("claude-sonnet-5-5", 10_000, 500)                           # 0.025
estimate_llm_cost("claude-sonnet-5-5", 1_000, 500, cache_read_tokens=9_000)   # 0.0079
estimate_llm_cost("no-such-model", 10_000, 500)                               # None
```

### 4.2 UsageTracker クラス

1 リクエスト分の呼び出しを貯める。`threading.Lock` で守るので、複数のスレッドから同時に記録してよい。

#### コンストラクタ: `__init__`

```python
UsageTracker(limit_usd: Optional[float] = None)
```

| 項目 | 内容 |
|------|------|
| **Input** | `limit_usd`: LLM 代の上限（USD）。`None` は上限なし。作った後に `tracker.limit_usd` へ書いてもよい（コアはこちら） |
| **Process** | 空の記録と `step = None`・`limited = False` を用意する |
| **Output** | `UsageTracker` |

```python
# 使用例
tracker = UsageTracker()
tracker.step = "plan"     # いま実行中のステップ（コアの step_started が書く）
```

#### メソッド: `__deepcopy__`

**概要**: config をさらに複製しても**同じ**記録係を指す。同じリクエストの続きなので、分けると使用量が漏れる。

#### メソッド: `record`

```python
def record(self, model: str, usage: Any, elapsed_sec: float, step: Optional[str] = None) -> None
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `model` | str | - | 呼び出したモデル名 |
| `usage` | Any | - | 応答の `message.usage`（`None` なら 0 トークン） |
| `elapsed_sec` | float | - | 応答までの秒数 |
| `step` | Optional[str] | None | 呼び出しを始めた時点のステップ（`None` は `other`） |

| 項目 | 内容 |
|------|------|
| **Input** | 上記 |
| **Process** | トークン 4 種を取り出し、`estimate_llm_cost()` で料金を付けて追加する |
| **Output** | `None` |

```python
# 使用例
tracker.record("claude-haiku-5-5", message.usage, 0.8, step="gate")
```

#### メソッド: `record_failure`

```python
def record_failure(self, error: BaseException) -> None
```

**概要**: 例外で終わった呼び出しを `failures` に残す。パイプラインは LLM の失敗を握って安全側（エスカレ・要確認）へ倒すので、
結果だけ見ても失敗に気付けない。

| 項目 | 内容 |
|------|------|
| **Input** | `error`: `messages.create` が投げた例外 |
| **Process** | `"<型名>: <先頭 200 文字>"` を追加する |
| **Output** | `None` |

```python
# 使用例
tracker.record_failure(RuntimeError("boom"))
tracker.summary()["failures"]   # ['RuntimeError: boom']
```

#### メソッド: `limit_reached` / `check_limit`

```python
def limit_reached(self) -> bool
def check_limit(self) -> None
```

**概要**: 使った額が上限に達しているか。`check_limit` は達していれば `limited = True` にして `failures` にも残し、`LLMCostLimitError` を投げる。
`llm_compat.py::_AnthropicModels._create` が送信の直前に呼ぶ。`limit_reached` は、判定を始める前に確かめたい呼び出し側（Review の並列判定）が使う。

| 項目 | 内容 |
|------|------|
| **Input** | なし |
| **Process** | 記録済みの料金の合計 ≧ `limit_usd` かを見る（`None` なら常に「達していない」） |
| **Output** | `bool` ／ `None`（達していれば `LLMCostLimitError`） |

> ⚠️ 送る前に見るので、**最後の 1 回の分だけ上限を超えうる**（並列に呼ぶ区間では、同時に走っている数回分）。単価不明のモデルは 0 円と数えるので効かない。

**止めた後の扱い**

| コア | 扱い | 理由 |
|---|---|---|
| Support | 必ず有人へ回す（`decision = "escalate"`） | 生成か検証のどこかが欠けているのに、途中までの材料で「回答してよい」と判定されうる |
| Review | 残りを判定せず `truncated = True` にし、件数をログに出す | 「判定に失敗した指摘」として残すと、中身の無い「要確認」が並んで本物の指摘が埋もれる |

```python
# 使用例
from types import SimpleNamespace
from grace.usage import LLMCostLimitError, UsageTracker

tracker = UsageTracker(limit_usd=0.01)
usage = SimpleNamespace(input_tokens=6000, output_tokens=0)     # claude-sonnet-5-5 で $0.012
tracker.check_limit()                                          # まだ 0 円なので何も起きない
tracker.record("claude-sonnet-5-5", usage, 0.5)
try:
    tracker.check_limit()
except LLMCostLimitError as e:
    print(e)                                                   # LLM 代が上限 $0.01 に達したため、呼び出しを止めました
tracker.summary()["limited"]                                   # True
```

#### メソッド: `summary`

```python
def summary(self) -> dict[str, Any]
```

| 項目 | 内容 |
|------|------|
| **Input** | なし |
| **Process** | 記録を合計し、モデル別・ステップ別（出現順）に分ける |
| **Output** | 下の dict（API の型は `backend/app/schemas.py::LLMUsageModel`） |

| キー | 説明 |
|---|---|
| `calls` / `input_tokens` / `output_tokens` / `cache_read_tokens` / `cache_write_tokens` | 回数とトークン数。`input_tokens` はキャッシュ分を含まない |
| `cost_usd` | 料金の合計（単価不明の分は 0 として足す） |
| `llm_sec` | 所要時間の**合計**。並列の区間があるので、待ち時間より長くなりうる |
| `unpriced_calls` | 単価不明の回数。1 以上なら `cost_usd` は実際より少ない |
| `failed_calls` / `failures` | 例外で終わった回数と内容（上限で止めた分を含む） |
| `limit_usd` / `limited` | 上限（`None` = 上限なし）と、上限のために止めた呼び出しがあったか |
| `by_model` / `by_step` | 上の `llm_sec` までと同じ項目の内訳 |

> 📌 `by_step` は「呼び出しを始めた時点で実行中だったステップ」。executor は最終回答の根拠検証を ② のうちに始めるので、
> ③ の分の多くは `execute` に入る。

```python
# 使用例
summary = tracker.summary()
summary["by_step"]["execute"]["cost_usd"]
```

### 4.3 受け渡し・換算・表示の関数

#### `estimate_llm_cost`

```python
def estimate_llm_cost(model: str, input_tokens: int, output_tokens: int,
                      cache_read_tokens: int = 0, cache_write_tokens: int = 0) -> Optional[float]
```

| 項目 | 内容 |
|------|------|
| **Input** | モデル名とトークン数 |
| **Process** | `(入力 + キャッシュ読み出し × 倍率 + キャッシュ書き込み × 1.25) × 入力単価 + 出力 × 出力単価` |
| **Output** | USD。`MODEL_PRICING` に無いモデルは `None` |

> ⚠️ `ModelConfig.get_model_pricing()` は使わない。未知のモデルに別モデルの単価を返すため、誤った金額が混ざる。

使用例は 4.1.2。

#### `attach_usage_tracker` / `get_usage_tracker`

```python
def attach_usage_tracker(config: Any, tracker: UsageTracker) -> None
def get_usage_tracker(config: Any) -> Optional[UsageTracker]
```

| 項目 | 内容 |
|------|------|
| **Input** | リクエスト単位の config（と記録係） |
| **Process** | `_usage_tracker` 属性へ書く／読む。`GraceConfig` では `PrivateAttr` なので設定値（`model_dump()`）には出ない |
| **Output** | `None` ／ 記録係（付いていない・別の型なら `None`） |

> ⚠️ `get_config()` の戻り（共有の設定）に付けないこと。すべてのジョブの使用量が混ざる。

使用例は 4.1.1。

#### `cost_limit`

```python
def cost_limit(config: Any, name: str) -> Optional[float]
```

| 項目 | 内容 |
|------|------|
| **Input** | config と、`CostConfig` の項目名（`"per_query_limit_usd"` / `"per_review_limit_usd"`） |
| **Process** | 数値で 0 より大きければ返す。0 以下・未設定・数値以外は上限なし |
| **Output** | USD または `None` |

```python
# 使用例
cost_limit(GraceConfig(), "per_query_limit_usd")    # 0.5
cost_limit(GraceConfig(), "per_review_limit_usd")   # 3.0
```

#### `format_usage`

```python
def format_usage(summary: dict[str, Any]) -> str
```

| 項目 | 内容 |
|------|------|
| **Input** | `summary()` の戻り値 |
| **Process** | 回数・トークン・金額を 1 行にする。単価不明・失敗・上限で止めたことがあれば書き足す |
| **Output** | `str`（例: `LLM 2 回 / 入力 2,400・出力 600 トークン / $0.0057`） |

使用例は 4.1.1。

---

## 5. 設定・定数

| 名前 | 値 | 説明 |
|------|----|------|
| `_ATTR` | `"_usage_tracker"` | config に付けるときの属性名 |
| `_NO_STEP` | `"other"` | ステップの外で呼ばれた分の名前 |
| `ModelConfig.CACHE_READ_RATES` / `CACHE_READ_RATE_DEFAULT` | モデル別 / `0.1` | キャッシュ読み出しの倍率（直下 `config.py`） |
| `ModelConfig.CACHE_WRITE_RATE` | `1.25` | キャッシュ書き込み（TTL 5 分）の倍率 |

> 📌 2026-12-16 時点で本リポジトリはプロンプトキャッシュを使っていないので、キャッシュの項目はすべて 0 になる。

---

## 6. エクスポート

`__all__` の定義はありません。外から使う要素は次のとおりです。

```python
from grace.usage import (
    LLMCostLimitError, UsageTracker, attach_usage_tracker, cost_limit, estimate_llm_cost,
    format_usage, get_usage_tracker,
)
```

> 📌 テストは `tests/test_usage_tracker.py`（38 件。単価・再試行・失敗・スレッド・並行ジョブの分離・両コアの結果への反映・費用の上限）。

---

## 7. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-12-16 | 新規作成。`grace/usage.py` の新設（LLM のトークン・コスト計測）に合わせて書き、§4.1 の使用例を実行して確かめた |
| 1.1 | 2026-12-17 | LLM 代の上限（`LLMCostLimitError` / `cost_limit` / `UsageTracker.limit_reached`・`check_limit`、`summary()` の `limit_usd`・`limited`）を追加。使用例を実行して確かめた |

---

## 付録: 依存関係図

```mermaid
flowchart LR
    MODULE["usage.py"]
    CFG["config.py ModelConfig"]
    LLM["grace/llm_compat.py"]
    CORE["support_agent.py / review_agent.py"]
    MODULE --> CFG
    LLM --> MODULE
    CORE --> MODULE
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class MODULE,CFG,LLM,CORE default
```
