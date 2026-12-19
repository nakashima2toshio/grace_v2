# llm_compat.py - GRACE LLM 互換クライアント ドキュメント

**Version 1.16** | 最終更新: 2026-12-19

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

`llm_compat.py`は、GRACE 本体（planner / executor / confidence / tools）が当初 google-genai の `client.models.generate_content(...)` 形式で実装されていたインターフェースを保ったまま、LLM プロバイダーとして **Anthropic Claude** を呼び出すためのアダプター層です。

各呼び出しサイトのコードは以下の形を維持できます（クライアント生成のみ `create_chat_client(config)` に置き換える）。

```python
response = client.models.generate_content(
    model=...,
    contents="...",
    config=types.GenerateContentConfig(...),
)
text = response.text
```

Embedding（`client.models.embed_content`）は Gemini（`gemini-embedding-001`・3072次元）を継続利用するため、本アダプターは LLM の呼び出し（`generate_content` と、ツールを渡す `generate_tool_turn`）だけを対象とします。

### 主な責務

- genai 互換インターフェース（`.models.generate_content`）を保ったまま Anthropic Claude へ橋渡しする
- `types.GenerateContentConfig` から temperature / max_output_tokens / response_mime_type / response_schema を抽出し Anthropic API パラメータへ変換する
- JSON 出力を Structured Outputs（スキーマあり）かシステム指示（スキーマなし）で求める
- 共通の指示文のプロンプトキャッシュと、思考の深さ（effort）を送る
- ツールを渡して呼び、Claude が求めたツール呼び出しを受け取る（Tool Use）
- genai 互換のレスポンスオブジェクト（`.text` / `.parsed` / `.usage_metadata`）を構築する
- config のプロバイダー設定に応じて Gemini クライアントと Anthropic 互換クライアントを切り替えるファクトリを提供する

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | genai 互換インターフェースの提供 | `llm_compat.py` | `AnthropicGenaiClient` / `_AnthropicModels` が `.models.generate_content` を実装 |
| 2 | 設定変換（config → Anthropic パラメータ） | `llm_compat.py` | `_extract_config()` が必要キーを抽出 |
| 3 | JSON 出力 | `llm_compat.py` | `_output_schema()`（Structured Outputs）/ `_strip_to_json()`（スキーマ無しのときの抽出） |
| 4 | キャッシュと effort | `llm_compat.py` | `_user_content()` / `config` の `cache_prefix`・`effort`（§5.6・§5.7） |
| 5 | Tool Use | `llm_compat.py` | `generate_tool_turn()` / `ToolTurn` / `ToolCall` / `tool_result()` |
| 6 | genai 互換レスポンスの構築 | `llm_compat.py` | `_GenaiCompatResponse` / `_UsageMetadata` |
| 7 | プロバイダー切り替えファクトリ | `llm_compat.py` | `create_chat_client()` が Gemini / Anthropic を分岐 |

### 主要機能一覧

| 機能 | 説明 |
|------|------|
| `AnthropicGenaiClient` | genai.Client 互換の Anthropic クライアント |
| `AnthropicGenaiClient.__init__()` | コンストラクタ（既定モデル・APIキー指定、クライアントは遅延生成） |
| `AnthropicGenaiClient._ensure_client()` | anthropic SDK を遅延 import し Anthropic クライアントを生成 |
| `_AnthropicModels` | `client.models` 互換ラッパー（`generate_content` と `generate_tool_turn`） |
| `_AnthropicModels.generate_content()` | genai 互換シグネチャで Anthropic `messages.create` を呼ぶ |
| `_AnthropicModels.generate_tool_turn()` | ツールを渡して 1 回呼び、求められたツール呼び出しを返す（実行はしない） |
| `_AnthropicModels._send()` | 拒否と打ち切りを確かめながら送る（JSON とツール呼び出しは 1 回だけ再試行） |
| `_AnthropicModels._create()` | API を 1 回呼び、使用量を記録する |
| `ToolCall` / `ToolTurn` | 求められたツール呼び出し 1 件／1 回の応答 |
| `tool_result()` | ツールの実行結果を、Claude に返すブロックにする |
| `_GenaiCompatResponse` | genai レスポンス互換オブジェクト（`.text` / `.parsed` / `.usage_metadata`） |
| `_UsageMetadata` | genai usage_metadata 互換オブジェクト |
| `LLMRefusalError` / `LLMTruncatedError` | 拒否（`stop_reason=="refusal"`）／JSON 応答の `max_tokens` 打ち切りを表す例外 |
| `create_chat_client()` | config に応じて Gemini / Anthropic 互換クライアントを返すファクトリ |
| `_extract_config()` | GenerateContentConfig から設定を抽出 |
| `_strict_schema()` / `_output_schema()` | Pydantic モデルを Structured Outputs のスキーマへ変換（全項目を必須にする） |
| `_user_content()` | 共通の先頭部分をキャッシュ対象のブロックに分ける |
| `_strip_to_json()` | Markdown フェンス等を除去し JSON 本体を抽出 |
| `_stop_category()` | 拒否応答の `stop_details.category` を取り出す（`LLMRefusalError` に載せる） |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体構成

```mermaid
flowchart TB
    subgraph CLIENT["クライアント層（GRACE 本体）"]
        PLANNER["planner.py"]
        EXECUTOR["executor.py"]
        CONFIDENCE["confidence.py"]
        TOOLS["tools.py"]
    end

    subgraph MODULE["llm_compat.py"]
        FACTORY["create_chat_client()"]
        ACLIENT["AnthropicGenaiClient"]
        AMODELS["_AnthropicModels.generate_content()"]
        RESP["_GenaiCompatResponse"]
    end

    subgraph EXTERNAL["外部サービス層"]
        ANTHROPIC["Anthropic Claude API"]
        GENAI["google-genai（Gemini）"]
    end

    PLANNER --> FACTORY
    EXECUTOR --> FACTORY
    CONFIDENCE --> FACTORY
    TOOLS --> FACTORY
    FACTORY --> ACLIENT
    FACTORY --> GENAI
    ACLIENT --> AMODELS
    AMODELS --> ANTHROPIC
    AMODELS --> RESP
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class PLANNER,EXECUTOR,CONFIDENCE,TOOLS,FACTORY,ACLIENT,AMODELS,RESP,ANTHROPIC,GENAI default
style CLIENT fill:#1a1a1a,stroke:#fff,color:#fff
style MODULE fill:#1a1a1a,stroke:#fff,color:#fff
style EXTERNAL fill:#1a1a1a,stroke:#fff,color:#fff
```

### 1.2 データフロー

1. GRACE 本体が `create_chat_client(config)` でクライアントを取得する
2. config.llm.provider に応じて Gemini クライアントまたは `AnthropicGenaiClient` が返る
3. 呼び出しサイトが `client.models.generate_content(model, contents, config)` を実行する
4. `_AnthropicModels` が `config` を抽出し、JSON 要求時はシステム指示を付与して Anthropic `messages.create` を呼ぶ
5. Anthropic 応答の text ブロックを連結し、JSON モード時は JSON 本体を抽出する
6. `.text` / `.usage_metadata` を持つ genai 互換レスポンスを返却する

---

## 2. モジュール構成図

### 2.1 内部モジュール構成

```mermaid
flowchart TB
    subgraph CONST["定数"]
        GEMP["_GEMINI_PROVIDERS"]
        DEFM["DEFAULT_ANTHROPIC_MODEL"]
    end

    subgraph FACTORY["ファクトリ"]
        CCC["create_chat_client()"]
    end

    subgraph CLIENTCLS["クライアントクラス"]
        ACLIENT["AnthropicGenaiClient"]
        ENSURE["_ensure_client()"]
        AMODELS["_AnthropicModels"]
        GEN["generate_content()"]
    end

    subgraph HELPER["内部ヘルパー"]
        EXC["_extract_config()"]
        SH["_output_schema() / _strict_schema()"]
        UC["_user_content()"]
        STJ["_strip_to_json()"]
    end

    subgraph RESPONSE["レスポンス互換"]
        RESP["_GenaiCompatResponse"]
        USAGE["_UsageMetadata"]
    end

    CONST --> CCC
    CCC --> ACLIENT
    ACLIENT --> ENSURE
    ACLIENT --> AMODELS
    AMODELS --> GEN
    GEN --> EXC
    GEN --> SH
    GEN --> UC
    GEN --> STJ
    GEN --> RESP
    RESP --> USAGE
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class GEMP,DEFM,CCC,ACLIENT,ENSURE,AMODELS,GEN,EXC,SH,UC,STJ,RESP,USAGE default
style CONST fill:#1a1a1a,stroke:#fff,color:#fff
style FACTORY fill:#1a1a1a,stroke:#fff,color:#fff
style CLIENTCLS fill:#1a1a1a,stroke:#fff,color:#fff
style HELPER fill:#1a1a1a,stroke:#fff,color:#fff
style RESPONSE fill:#1a1a1a,stroke:#fff,color:#fff
```

### 2.2 外部依存関係

| ライブラリ | バージョン | 用途 |
|-----------|-----------|------|
| `anthropic` | 0.96 以上 | Anthropic Claude API クライアントと `transform_schema`（遅延 import） |
| `google-genai` | - | Gemini プロバイダー利用時のクライアント（遅延 import） |
| `functools`（標準） | - | 変換したスキーマの使い回し（`lru_cache`） |
| `logging`（標準） | - | ロガー取得 |

### 2.3 内部依存モジュール

| モジュール | 用途 |
|-----------|------|
| `grace.executor` | `create_chat_client` を利用（呼び出し元） |
| `grace.planner` | `create_chat_client` を利用（呼び出し元） |
| `grace.confidence` | `create_chat_client` を利用（呼び出し元） |
| `grace.tools` | `create_chat_client` を利用（呼び出し元） |

---

## 3. クラス・関数一覧表

### 3.1 クラス一覧

#### AnthropicGenaiClient

| メソッド | 概要 |
|---------|------|
| `__init__(default_model, api_key=None)` | コンストラクタ（既定モデル・APIキー指定、SDK は遅延生成） |
| `_ensure_client()` | anthropic SDK を遅延 import し Anthropic クライアントを生成 |

#### _AnthropicModels

| メソッド | 概要 |
|---------|------|
| `__init__(client_getter, default_model)` | クライアント遅延取得 callable と既定モデルを保持 |
| `generate_content(model=None, contents=None, config=None, **_kwargs)` | genai 互換シグネチャで Anthropic を呼ぶ |
| `generate_tool_turn(*, messages, tools, system, model=None, config=None)` | ツールを渡して 1 回呼ぶ |
| `_send(kwargs, must_complete=None)` | 拒否・打ち切りの確認と再試行 |

#### ToolCall / ToolTurn（データクラス）

| クラス | 項目 |
|---------|------|
| `ToolCall` | `id` / `name` / `input`（dict） |
| `ToolTurn` | `content`（応答のブロックそのまま。次の呼び出しで変えずに戻す）/ `tool_calls`（空なら終わり）/ `text` |

#### _GenaiCompatResponse

| メソッド | 概要 |
|---------|------|
| `__init__(text, usage=None)` | `.text` / `.parsed` / `.usage_metadata` を保持 |

#### _UsageMetadata

| メソッド | 概要 |
|---------|------|
| `__init__(prompt_token_count=0, candidates_token_count=0)` | トークン使用量を保持 |

#### LLMRefusalError / LLMTruncatedError（例外）

| クラス | 概要 |
|---------|------|
| `LLMRefusalError(category=None)` | `RuntimeError` の派生。安全性分類器による拒否（`stop_reason == "refusal"`）。`category` 属性に `_stop_category()` の値を持つ。握りつぶすと「本文が空の成功」に見えるため例外にする |
| `LLMTruncatedError` | `RuntimeError` の派生。JSON 応答が `max_tokens` で打ち切られ、1 回の再試行でもなお打ち切られた |

### 3.2 関数一覧（カテゴリ別）

#### ファクトリ関数

| 関数名 | 概要 |
|-------|------|
| `create_chat_client(config=None)` | config に応じて Gemini / Anthropic 互換クライアントを返す |

#### 内部ヘルパー関数

| 関数名 | 概要 |
|-------|------|
| `_extract_config(config)` | GenerateContentConfig から設定キーを抽出 |
| `_thinking_budget(requested, max_tokens)` | **拡張思考の budget を正規化**（0 / None / 不正値は無効。有効時は API 下限まで引き上げ） |
| `_strict_schema(node)` | 全項目を必須にし、`default` / `title` を落とす |
| `_output_schema(model_class)` | Pydantic モデルを Structured Outputs のスキーマへ変換 |
| `_user_content(prompt, cache_prefix)` | 共通の先頭部分をキャッシュ対象のブロックに分ける |
| `_strip_to_json(text)` | Markdown フェンス・散文を除去し JSON 本体を抽出 |
| `_apply_thinking(kwargs, cfg)` | 思考・effort・temperature を、モデルの世代に合わせて付ける |
| `_text_of(message)` | 応答の text ブロックを連結する |
| `_raise_if_refused(message)` | 拒否なら `LLMRefusalError` |
| `tool_result(call, content, *, is_error=False)` | ツールの実行結果のブロックを作る（公開。`generate_tool_turn` と組で使う） |
| `_stop_category(message)` | 応答の `stop_details.category` を返す（無い・文字列でなければ `None`） |

---

## 4. クラス・関数 IPO詳細

### 4.1 使用例

grace の LLM 呼び出しは、すべて genai 形式の `client.models.generate_content(model=..., contents=..., config=...)` で書く。
`create_chat_client()` が返すクライアントが、それを Anthropic の `messages.create(...)` に変換する。ツールを渡すときだけ `generate_tool_turn(...)` を使う。使い方は次の 5 通り。

| 処理パターン | 呼び方 | 向いている場面 | 例 |
|---|---|---|---|
| テキストを生成する | `create_chat_client(config).models.generate_content(model=..., contents=...)` | 回答・要約などの自由文 | 4.1.1 |
| JSON で受け取る | `config={"response_schema": Model}` | 計画・評価・根拠検証などの構造化出力 | 4.1.2 |
| 拒否・打ち切りを扱う | `LLMRefusalError` / `LLMTruncatedError` を捕まえる | 「本文が空の成功」「途中で切れた JSON」を見逃さない | 4.1.3 |
| プロバイダを切り替える | `config.llm.provider` を `anthropic` / `gemini` にする | 既定は Anthropic。未知の名前は `ValueError` | 4.1.4 |
| ツールを使わせる | `client.models.generate_tool_turn(messages=..., tools=..., system=...)` を、`tool_calls` が空になるまで繰り返す | ReAct（Claude が検索を決める） | 4.1.5 |

> 📝 5 本とも、Anthropic の SDK クライアントをスタブ（受け取った引数を記録し、固定の応答を返す）に差し替えて**そのまま実行し**、
> 出力を確かめてある（2026-10-10。4.1.5 は 2026-12-19）。4.1.3 は、スタブに `stop_reason="refusal"` / `"max_tokens"` を返させて例外になることも確かめた。
> 応答の文面とトークン数は例示。

#### 4.1.1 基本的なワークフロー（テキストを生成する）

```python
from grace.config import get_config
from grace.llm_compat import create_chat_client

config = get_config()
client = create_chat_client(config)   # provider=anthropic → AnthropicGenaiClient（SDK は最初の呼び出しまで作らない）

response = client.models.generate_content(
    model=config.llm.model,           # 省略すると config.llm.model
    contents="『金色夜叉』の作者を 1 文で答えてください。",
    config={"max_output_tokens": 256, "temperature": 0.0},   # plain dict で渡す
)
print(response.text)
print(response.usage_metadata.prompt_token_count, response.usage_metadata.candidates_token_count)
```

```
# 出力例:
# 『金色夜叉』の作者は尾崎紅葉です。
# 10 5
```

> ⚠️ **思考を無効にできないモデル（既定の `claude-sonnet-5-5`）には `temperature` を送らない**。代わりに `output_config={"effort": "low"}`（既定。§5.7）を付け、
> `max_tokens` を 4096 以上に広げる（思考が本文の取り分を食わないように）。どのモデルがどの送り方かは `config.py::ModelConfig` の 3 つの表で決まる（§5.3）。

#### 4.1.2 JSON で受け取る（構造化出力）

```python
from pydantic import BaseModel, Field

from grace.config import get_config
from grace.llm_compat import create_chat_client


class Score(BaseModel):
    score: float = Field(ge=0.0, le=1.0)
    reason: str = ""


client = create_chat_client(get_config())
response = client.models.generate_content(
    contents="次の回答が質問に答えているかを 0〜1 で採点してください。質問: … 回答: …",
    config={
        "response_schema": Score,   # → Structured Outputs。形式は API が守らせる
        "max_output_tokens": 512,
    },
)
parsed = Score.model_validate_json(response.text)   # 0〜1 の範囲はここで検証する
print(parsed.score, parsed.reason)
```

```
# 出力例（採点は LLM による）:
# 0.8 根拠が質問に合っている
```

> 📝 旧来の `google.genai.types.GenerateContentConfig` も属性で読むので動くが、新しいコードは plain dict で書く。
> JSON を求めた呼び出しが `max_tokens` で切れたら、上限を倍にして 1 回だけ自動で再試行する。

#### 4.1.3 拒否・打ち切りを扱う

```python
from grace.config import get_config
from grace.llm_compat import LLMRefusalError, LLMTruncatedError, create_chat_client

client = create_chat_client(get_config())
try:
    response = client.models.generate_content(
        contents="計画を JSON で出力してください。",
        config={"response_mime_type": "application/json", "max_output_tokens": 512},
    )
    print(response.text)
except LLMRefusalError as e:
    print(f"拒否された（category={e.category}）。安全側の既定値で続ける")
except LLMTruncatedError as e:
    print(f"JSON が打ち切られた: {e}")
```

```
# 出力例（通常の応答のとき）:
# {"score": 0.8, "reason": "根拠が質問に合っている"}
# 出力例（stop_reason="refusal" のとき）:
# 拒否された（category=None）。安全側の既定値で続ける
```

> 📝 拒否は通常の応答として届くので、例外にしないと「本文が空の成功」に見える。grace の呼び出し側はどこも `except Exception` で
> 安全側の既定値へ落とすので、この 2 つの例外もそこで止まる（パイプラインは止まらない）。自由文の打ち切りは例外にせず、警告ログを出して返す。

#### 4.1.4 プロバイダを切り替える

```python
import copy

from grace.config import get_config
from grace.llm_compat import AnthropicGenaiClient, create_chat_client

config = copy.deepcopy(get_config())
print(type(create_chat_client(config)).__name__)            # 既定（anthropic / claude）

config.llm.provider = "anthropc"                            # 打ち間違い
try:
    create_chat_client(config)
except ValueError as e:
    print(e)

client = AnthropicGenaiClient(default_model="claude-haiku-5-5")   # モデルを固定したクライアントを直接作る
print(client.models._default_model)
```

```
# 出力例:
# AnthropicGenaiClient
# 未知の LLM プロバイダです: config.llm.provider='anthropc'（anthropic / gemini のいずれか）
# claude-haiku-5-5
```

> ⚠️ **未知のプロバイダ名は `ValueError`**（2026-09-26 まで黙って Anthropic にしていたので、`grace_config.yml` の打ち間違いに気付けなかった）。
> `gemini` / `google` を指定すると `google.genai.Client()` を返すが、**本リポジトリの LLM 用途は Anthropic だけ**で、Gemini は Embedding にだけ使う（CLAUDE.md §3）。

#### 4.1.5 ツールを使わせる（Tool Use）

```python
from grace.llm_compat import create_chat_client, tool_result
from grace.tools import SEARCH_TOOL_DEFINITIONS

client = create_chat_client()
messages = [{"role": "user", "content": "返品は何日以内ですか？"}]
while True:   # 実際の呼び出し側（executor）は回数に上限を付ける
    turn = client.models.generate_tool_turn(
        messages=messages,
        tools=[SEARCH_TOOL_DEFINITIONS["rag_search"]],
        system="検索で根拠を集めてください。",
    )
    if not turn.tool_calls:
        break
    results = []
    for call in turn.tool_calls:
        print(call.name, call.input)
        results.append(tool_result(call, "返品は商品到着後 14 日以内です。"))   # 本当はここで検索する
    messages.append({"role": "assistant", "content": turn.content})   # 変えずに戻す
    messages.append({"role": "user", "content": results})
print(turn.text, len(messages))
```

```
# 出力例（検索文は LLM による）:
# rag_search {'query': '返品できる期間は何日ですか'}
# 調査終了 3
```

---

### 4.2 AnthropicGenaiClient クラス

`genai.Client` 互換の Anthropic クライアント。`.models.generate_content(...)` のみをサポートする。

#### コンストラクタ: `__init__`

**概要**: 既定モデルと API キーを保持し、`.models` に `_AnthropicModels` を割り当てる。SDK import や API キー検証は行わず、最初の generate_content 呼び出し時に遅延生成する。

```python
AnthropicGenaiClient(default_model: str, api_key: Optional[str] = None,
                     usage_tracker: Optional[UsageTracker] = None)
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `default_model` | str | - | 既定モデル名（model 未指定時に使用） |
| `api_key` | Optional[str] | None | API キー。None の場合は環境変数から解決 |
| `usage_tracker` | Optional[UsageTracker] | None | 使用量の記録係（[`usage.md`](./usage.md)）。None なら記録しない |

| 項目 | 内容 |
|------|------|
| **Input** | `default_model: str`, `api_key: Optional[str] = None`, `usage_tracker: Optional[UsageTracker] = None` |
| **Process** | 1. 既定モデル・APIキーを保持<br>2. `_client` を None に初期化（遅延生成）<br>3. `self.models = _AnthropicModels(self._ensure_client, default_model, usage_tracker)` |
| **Output** | `AnthropicGenaiClient` インスタンス |

**戻り値例**:
```python
# AnthropicGenaiClient インスタンス（.models 属性を持つ）
client.models  # -> _AnthropicModels
```

```python
# 使用例
from grace.llm_compat import AnthropicGenaiClient

client = AnthropicGenaiClient(default_model="claude-sonnet-5-5")
# 構築時点では anthropic SDK は import されない
```

#### メソッド: `_ensure_client`

**概要**: anthropic パッケージを遅延 import し、Anthropic クライアントを 1 度だけ生成して返す。

```python
def _ensure_client(self) -> Any
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| なし | - | - | self のみ |

| 項目 | 内容 |
|------|------|
| **Input** | なし（selfのみ） |
| **Process** | 1. `_client` が None なら `import anthropic`（失敗時 ImportError）<br>2. `api_key` 指定時は `anthropic.Anthropic(api_key=...)`、未指定時は `anthropic.Anthropic()`<br>3. 生成済みクライアントを返す |
| **Output** | `anthropic.Anthropic`: Anthropic クライアント |

**戻り値例**:
```python
# anthropic.Anthropic インスタンス
# APIキー・ベースURLは ANTHROPIC_API_KEY / ANTHROPIC_BASE_URL から解決
```

```python
# 使用例（内部呼び出し）
anthropic_client = client._ensure_client()
message = anthropic_client.messages.create(model="claude-sonnet-5-5", max_tokens=1024, messages=[...])
```

### 4.3 _AnthropicModels クラス

genai の `client.models` 互換ラッパー（generate_content のみ）。

#### コンストラクタ: `__init__`

**概要**: クライアントを遅延生成する callable と既定モデル名を保持する。

```python
_AnthropicModels(client_getter: Any, default_model: str,
                 usage_tracker: Optional[UsageTracker] = None)
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `client_getter` | Any | - | 呼び出し時に Anthropic クライアントを返す callable |
| `default_model` | str | - | model 未指定時に使う既定モデル名 |
| `usage_tracker` | Optional[UsageTracker] | None | 使用量の記録係 |

| 項目 | 内容 |
|------|------|
| **Input** | `client_getter: Any`, `default_model: str` |
| **Process** | client_getter と default_model を内部に保持 |
| **Output** | `_AnthropicModels` インスタンス |

**戻り値例**:
```python
# _AnthropicModels インスタンス（generate_content を提供）
```

```python
# 使用例（AnthropicGenaiClient 内部で生成される）
models = _AnthropicModels(client._ensure_client, "claude-sonnet-5-5")
```

#### メソッド: `_create`

**概要**: LLM 代の上限に達していないことを確かめてから（達していれば送らずに `LLMCostLimitError`。[`usage.md`](./usage.md) §4.2）、`messages.create` を 1 回呼び、使用量を記録する。`generate_content` の API 呼び出し（JSON 打ち切り時の再試行を含む）は必ずここを通る。

```python
def _create(self, kwargs: dict[str, Any]) -> Any
```

| 項目 | 内容 |
|------|------|
| **Input** | `messages.create` の引数 |
| **Process** | 記録係が無ければそのまま呼ぶ。あれば、呼ぶ前にステップを控え、応答の `usage` と所要時間を `record()` する。例外は `record_failure()` してから投げ直す |
| **Output** | Anthropic の `Message` |

```python
# 使用例（generate_content の内部）
message = self._create(kwargs)
```

#### メソッド: `generate_tool_turn`

**概要**: ツールの定義を渡して 1 回呼び、Claude が求めたツール呼び出しを返す。**ツールの実行とループは呼び出し側が行う**（使用例は 4.1.5）。

```python
def generate_tool_turn(
    self, *,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    system: str,
    model: Optional[str] = None,
    config: Any = None,
) -> ToolTurn
```

| 項目 | 内容 |
|------|------|
| **Input** | 会話の全体・ツールの定義（`grace/tools.py::SEARCH_TOOL_DEFINITIONS`）・システム指示・設定（`max_output_tokens` / `effort` など） |
| **Process** | 最上位に `cache_control` を付けて会話の末尾までをキャッシュの対象にし、`_send` で送る。途中で切れた応答は上限を倍にして 1 回だけ再試行する |
| **Output** | `ToolTurn`。`tool_calls` が空なら、Claude はもうツールを求めていない |

| 守ること | 理由 |
|---|---|
| `messages` は末尾に足すだけ。`turn.content` は変えずに戻す | 思考ブロックは、それを生んだ会話の中でだけ有効。変えるとキャッシュも効かない |
| 求められた全件に `tool_result` を返し、1 つの user メッセージにまとめる | 1 件でも欠けると API が 400 を返す。実行しなかった分は `is_error=True` で理由を返す |
| `tool_choice` は送らない（auto） | 思考を無効化できないモデルは、強制（any / tool）を 400 で断る |

#### メソッド: `generate_content`

**概要**: genai 互換シグネチャで呼び出され、config を Anthropic パラメータに変換して `messages.create` を実行し、genai 互換レスポンスを返す。

```python
def generate_content(
    self,
    model: Optional[str] = None,
    contents: Any = None,
    config: Any = None,
    **_kwargs: Any,
) -> _GenaiCompatResponse
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `model` | Optional[str] | None | モデル名。None なら既定モデル |
| `contents` | Any | None | プロンプト本文（GRACE 本体では常に str） |
| `config` | Any | None | `types.GenerateContentConfig` 相当の設定オブジェクト |
| `**_kwargs` | Any | - | 互換のため受け取るが未使用 |

| 項目 | 内容 |
|------|------|
| **Input** | `model: Optional[str] = None`, `contents: Any = None`, `config: Any = None`, `**_kwargs` |
| **Process** | 1. `_extract_config(config)` で設定抽出、model 未指定なら既定モデル<br>2. contents を文字列化<br>3. `response_schema` が Pydantic モデルなら `output_config.format`、`response_mime_type` だけなら system 指示を付ける（§5.5）<br>4. `cache_prefix` があれば `_user_content` で本文を分け、max_tokens（未指定時 2048）・temperature・effort を組み立て `messages.create` を呼ぶ<br>5. content の text ブロックを連結<br>6. スキーマ無しの JSON 要求だけ `_strip_to_json` で JSON 本体を抽出<br>7. usage から `_UsageMetadata` を構築<br>**停止理由（v1.7）**: `stop_reason=="refusal"` → `LLMRefusalError`（カテゴリ付き）。`"max_tokens"` かつ JSON 要求 → `max_tokens` を倍（モデル上限まで）にして 1 回だけ再試行し、なお打ち切られたら `LLMTruncatedError`（本文が有効な JSON に見えても失敗扱い）。自由文の `max_tokens` は警告ログのみで本文を返す |
| **Output** | `_GenaiCompatResponse`: `.text` / `.parsed`(None) / `.usage_metadata` |

**戻り値例**:
```python
# _GenaiCompatResponse
response.text             # "生成されたテキスト"
response.parsed           # None
response.usage_metadata.prompt_token_count      # 120
response.usage_metadata.candidates_token_count  # 340
```

```python
# 使用例
response = client.models.generate_content(
    model="claude-sonnet-5-5",
    contents="日本の首都はどこですか？",
    config=None,
)
print(response.text)
# 東京です。
```

### 4.4 _GenaiCompatResponse クラス

genai の generate_content レスポンス互換オブジェクト。呼び出しサイトが参照する属性のみを提供する。

#### コンストラクタ: `__init__`

**概要**: 生成テキスト・parsed（常に None）・usage_metadata を保持する。

```python
_GenaiCompatResponse(text: str, usage: Optional[_UsageMetadata] = None)
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `text` | str | - | 生成テキスト |
| `usage` | Optional[_UsageMetadata] | None | トークン使用量。None なら空の `_UsageMetadata` |

| 項目 | 内容 |
|------|------|
| **Input** | `text: str`, `usage: Optional[_UsageMetadata] = None` |
| **Process** | 1. `self.text = text`<br>2. `self.parsed = None`<br>3. `self.usage_metadata = usage or _UsageMetadata()` |
| **Output** | `_GenaiCompatResponse` インスタンス |

**戻り値例**:
```python
{
    "text": "生成テキスト",
    "parsed": None,
    "usage_metadata": "_UsageMetadata インスタンス"
}
```

```python
# 使用例
resp = _GenaiCompatResponse(text="hello")
print(resp.text)    # hello
print(resp.parsed)  # None
```

### 4.5 _UsageMetadata クラス

genai の usage_metadata 互換オブジェクト。

#### コンストラクタ: `__init__`

**概要**: 入力・出力トークン数を保持する。

```python
_UsageMetadata(prompt_token_count: int = 0, candidates_token_count: int = 0)
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `prompt_token_count` | int | 0 | 入力トークン数 |
| `candidates_token_count` | int | 0 | 出力トークン数 |

| 項目 | 内容 |
|------|------|
| **Input** | `prompt_token_count: int = 0`, `candidates_token_count: int = 0` |
| **Process** | 両トークン数を属性として保持 |
| **Output** | `_UsageMetadata` インスタンス |

**戻り値例**:
```python
{
    "prompt_token_count": 120,
    "candidates_token_count": 340
}
```

```python
# 使用例
usage = _UsageMetadata(prompt_token_count=120, candidates_token_count=340)
print(usage.prompt_token_count)  # 120
```

### 4.6 ファクトリ関数

#### `create_chat_client`

**概要**: config.llm.provider に応じて Gemini クライアント（google-genai）または Anthropic 互換クライアント（`AnthropicGenaiClient`）を返す。いずれも `client.models.generate_content(...)` を提供する。

```python
def create_chat_client(config: Any = None) -> Any
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `config` | Any | None | `config.llm`（provider / model）を参照する設定オブジェクト |

| 項目 | 内容 |
|------|------|
| **Input** | `config: Any = None` |
| **Process** | 1. provider="anthropic"・model=DEFAULT_ANTHROPIC_MODEL を初期値とする<br>2. `config.llm` があれば provider（小文字化。**文字列のときだけ**。テストの MagicMock 等は既定のまま）・model を上書き<br>3. provider が `_GEMINI_PROVIDERS` に含まれれば `genai.Client()` を返す<br>4. provider が `_ANTHROPIC_PROVIDERS`（`anthropic` / `claude`）に含まれなければ **`ValueError`**（例 `"anthropc"` の打ち間違い。2026-09-26 まで黙って Anthropic にしていた）<br>5. `AnthropicGenaiClient(default_model=model, usage_tracker=get_usage_tracker(config))` を返す（config に記録係が付いていれば使用量を記録する） |
| **Output** | `Any`: genai.Client または AnthropicGenaiClient |

**戻り値例**:
```python
# provider="anthropic"（既定）の場合
# -> AnthropicGenaiClient(default_model="claude-sonnet-5-5")

# provider="gemini" の場合
# -> genai.Client()
```

```python
# 使用例
from grace.llm_compat import create_chat_client

client = create_chat_client(config)  # config.llm.provider に従う
response = client.models.generate_content(
    model="claude-sonnet-5-5",
    contents="要約してください: ...",
)
print(response.text)
```

### 4.7 内部ヘルパー関数

#### `_extract_config`

**概要**: `types.GenerateContentConfig` から temperature / max_output_tokens / response_mime_type / response_schema / thinking_budget_tokens / effort / cache_prefix を辞書に取り出す。

```python
def _extract_config(config: Any) -> dict[str, Any]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `config` | Any | - | GenerateContentConfig 相当のオブジェクト（None 可） |

| 項目 | 内容 |
|------|------|
| **Input** | `config: Any` |
| **Process** | 1. config が None なら空辞書を返す<br>2. 7 つのキーを、dict なら `get`、それ以外は `getattr(config, key, None)` で抽出 |
| **Output** | `dict[str, Any]`: 抽出した設定 |

**戻り値例**:
```python
{
    "temperature": 0.0,
    "max_output_tokens": 1024,
    "response_mime_type": "application/json",
    "response_schema": None,
    "thinking_budget_tokens": None,
    "effort": "low",
    "cache_prefix": None
}
```

```python
# 使用例
cfg = _extract_config(config)
max_tokens = cfg.get("max_output_tokens") or 2048
```

#### `_strict_schema`

**概要**: JSON Schema の全項目を必須にし、既定値（`default`）と `title` を落とす。

```python
def _strict_schema(node: Any) -> Any
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `node` | Any | - | `model_json_schema()` の戻り（再帰で各部分にも適用） |

| 項目 | 内容 |
|------|------|
| **Input** | `node: Any` |
| **Process** | 1. list / dict を再帰でたどる<br>2. `default` と `title` を落とす（`properties` / `$defs` の直下は項目名・型名なので落とさない）<br>3. `properties` があれば `required` に全項目を入れる |
| **Output** | `Any`: 変換後のスキーマ（元は変えない） |

> ⚠️ **省略可のまま渡さない理由。** `DetectVerdict.violates` の既定は False なので、モデルが項目を省くと**違反が「違反なし」になる**。
> 全項目が必須なら、出力の順番もスキーマどおりに固定される（API は必須の項目を先に出す）。

```python
# 使用例
from backend.app.core.review_gates import DetectVerdict
from grace.llm_compat import _strict_schema

print(_strict_schema(DetectVerdict.model_json_schema())["required"])
# ['violates', 'message', 'suggestion', 'excerpt']
```

#### `_output_schema`

**概要**: Pydantic モデルを Structured Outputs（`output_config.format`）のスキーマへ変換する。結果は型ごとに使い回す（`lru_cache`）。

```python
@lru_cache(maxsize=None)
def _output_schema(model_class: Any) -> dict[str, Any]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `model_class` | Any | - | Pydantic モデルクラス |

| 項目 | 内容 |
|------|------|
| **Input** | `model_class: Any` |
| **Process** | 1. `model_json_schema()` を `_strict_schema` に通す<br>2. anthropic SDK の `transform_schema` で API が受け付ける形にする（`minimum` / `maxLength` 等は説明文へ移る） |
| **Output** | `dict[str, Any]`: `additionalProperties: false` のスキーマ |

> 📝 範囲や長さの制約は**強制されない**（説明文になるだけ）。検証は従来どおり呼び出し側の `model_validate_json` が行う。

```python
# 使用例
from backend.app.core.review_gates import DetectVerdict
from grace.llm_compat import _output_schema

schema = _output_schema(DetectVerdict)
print(schema["additionalProperties"], list(schema["properties"]))
# False ['violates', 'message', 'suggestion', 'excerpt']
```

#### `_user_content`

**概要**: user メッセージの `content` を作る。`cache_prefix` があれば、そこまでをプロンプトキャッシュの対象にする。

```python
def _user_content(prompt: str, cache_prefix: Any) -> Any
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `prompt` | str | - | 送る本文の全体 |
| `cache_prefix` | Any | - | 呼び出しをまたいで変わらない先頭部分（無ければ None） |

| 項目 | 内容 |
|------|------|
| **Input** | `prompt: str`, `cache_prefix: Any` |
| **Process** | 1. `cache_prefix` が空なら `prompt` をそのまま返す<br>2. `prompt` の先頭と一致しない・残りが空なら、警告を出してそのまま返す<br>3. 先頭（`cache_control` つき）と残りの 2 ブロックに分ける。**本文は 1 文字も変わらない** |
| **Output** | `str` または `list[dict]` |

```python
# 使用例
from grace.llm_compat import _user_content

print(_user_content("共通の指示。質問A", "共通の指示。"))
# [{'type': 'text', 'text': '共通の指示。', 'cache_control': {'type': 'ephemeral'}}, {'type': 'text', 'text': '質問A'}]
```

#### `_strip_to_json`

**概要**: Markdown コードフェンスや前後の散文を除去し、JSON 本体（`{...}` または `[...]`）を抽出する。

```python
def _strip_to_json(text: str) -> str
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `text` | str | - | LLM の生応答テキスト |

| 項目 | 内容 |
|------|------|
| **Input** | `text: str` |
| **Process** | 1. trim 後、先頭が `` ``` `` ならフェンスを剥がす<br>2. `{` と `[` のうち先に出現する位置を開始点に<br>3. 最後の `}` または `]` の次を終端に<br>4. JSON 本体を切り出して返す（候補無しなら入力をそのまま返す） |
| **Output** | `str`: 抽出した JSON 本体 |

**戻り値例**:
```python
'{"answer": "東京", "confidence": 0.9}'
```

```python
# 使用例
raw = "```json\n{\"answer\": \"東京\"}\n```"
body = _strip_to_json(raw)
# '{"answer": "東京"}'
```

---

#### `_stop_category`

**概要**: 拒否応答（`stop_reason == "refusal"`）から、拒否の分類（`stop_details.category`）を取り出します。
`generate_content` が `LLMRefusalError(_stop_category(message))` として例外に載せ、ログで拒否の理由を追えるようにします。

```python
def _stop_category(message: Any) -> Optional[str]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `message` | Any | - | `messages.create` の戻り値（Anthropic SDK の `Message`） |

| 項目 | 内容 |
|------|------|
| **Input** | `message` |
| **Process** | `message.stop_details.category` を `getattr` で辿る（途中が無くても例外にしない）。値が `str` のときだけ返す |
| **Output** | `Optional[str]`: 分類名。`stop_details` が無い・`category` が無い・文字列でないときは `None` |

**戻り値例**:
```python
_stop_category(message)   # "cyber" など（stop_details.category が文字列のとき）
_stop_category(object())  # None（stop_details が無い）
```

---

## 5. 設定・定数

### 5.1 _GEMINI_PROVIDERS

Gemini（google-genai）をそのまま使う場合のプロバイダー名集合。`create_chat_client` の分岐に使用する。

```python
_GEMINI_PROVIDERS = {"gemini", "google", "google-genai", "genai"}
```

| 値 | 説明 |
|-----|------|
| `"gemini"` | Gemini を指定 |
| `"google"` | Gemini を指定（別名） |
| `"google-genai"` | Gemini を指定（別名） |
| `"genai"` | Gemini を指定（別名） |

### 5.2 DEFAULT_ANTHROPIC_MODEL

config 未指定時にフォールバックする Anthropic デフォルトモデル名。

```python
DEFAULT_ANTHROPIC_MODEL = ModelConfig.DEFAULT_MODEL   # = "claude-sonnet-5-5"（config.py が正）
```

| 定数名 | 値 | 説明 |
|-------|-----|------|
| `DEFAULT_ANTHROPIC_MODEL` | `"claude-sonnet-5-5"` | provider=anthropic かつ model 未指定時の既定モデル |

### 5.3 拡張思考の下限（M-1）

拡張思考（thinking）を有効にしたとき、Anthropic API が要求する下限を満たすための定数。

```python
_MIN_TEXT_TOKENS = 1024      # 本文用に確保する最小トークン
_MIN_THINKING_BUDGET = 1024  # Anthropic が要求する thinking budget の下限
```

| 定数名 | 値 | 説明 |
|-------|-----|------|
| `_MIN_TEXT_TOKENS` | `1024` | 思考とは別に本文出力へ確保する最小トークン |
| `_MIN_THINKING_BUDGET` | `1024` | thinking budget の下限（API 要件） |

**`_thinking_budget(requested, max_tokens)` の挙動**:

| 入力 | 戻り値 |
|---|---|
| `None` / `0` / 負値 / 型変換不能 | `0`（**無効**） |
| `1` 〜 `1023` | `1024`（下限まで引き上げ） |
| `1024` 以上 | そのままの値 |

> 📝 **呼び出し側を壊さないための正規化。** 呼び出し元が `max_output_tokens` しか
> 意識していないケースがあるため、budget を要求されたときはここで API 要件
> （下限）を満たすまで引き上げます。`max_tokens` 側は呼び出し元で
> `budget + _MIN_TEXT_TOKENS` まで広げます。

> ⚠️ **思考予算をいくつにしても、`llm.heavy_model` が未設定なら拡張思考は走りません。**
> `config.heavy_thinking_budget()` が 0 を返すためです
> （[`config.md`](./config.md) §4.6）。

### 5.3.1 思考を無効化できないモデルの下限（`_ALWAYS_THINKING_MIN_TOKENS`）

```python
_ALWAYS_THINKING_MIN_TOKENS = 4096
```

| 定数名 | 値 | 説明 |
|-------|-----|------|
| `_ALWAYS_THINKING_MIN_TOKENS` | `4096` | 思考を無効化できないモデル（`config.py::ModelConfig.ALWAYS_THINKING_MODELS`）で確保する `max_tokens` の下限 |

これらのモデルは `{"type": "disabled"}` を送ると 400 になるため、`generate_content` は「思考なし」の代わりに
`output_config.effort`（既定 `low`。§5.7）を送り、`max_tokens = max(要求値, _ALWAYS_THINKING_MIN_TOKENS)` に広げます（`low` 以外は下限を 2 倍）。

> ⚠️ **なぜ下限が要るか。** これらのモデルでは `max_tokens` が「思考 + 本文」の**合計**上限になる。
> `max_output_tokens: 10` のような短い呼び出し（YES / NO 判定など）をそのまま渡すと、
> **思考だけで使い切って本文が空になる**。

### 5.4 関連環境変数

| 環境変数 | 用途 |
|----------|------|
| `ANTHROPIC_API_KEY` | Anthropic API キー（`_ensure_client` で解決） |
| `ANTHROPIC_BASE_URL` | Anthropic ベース URL（任意） |


### 5.5 JSON を求めるときの送り方

| `config` | 送り方 | 返答 |
|---|---|---|
| `response_schema` に Pydantic モデル | Structured Outputs（`output_config.format`）。形式は API が守らせる。文章での指示は付けない | JSON そのものなので、そのまま返す |
| `response_mime_type="application/json"` だけ（`evaluate_with_factors`） | 下のシステム指示を付ける | `_strip_to_json` でコードフェンスや前後の文を落とす |

```text
あなたは厳密な JSON ジェネレーターです。出力は有効な JSON オブジェクト 1 個のみとし、Markdown のコードブロックや説明文を一切含めないでください。
```

- 対象は 5 つの型: `ExecutionPlan` / `GroundednessResponse` / `FinalEvaluationResult` / `RefinedQuestion` / `DetectVerdict`。
  2026-12-18 に実 API が 5 つとも受け付けることを確かめた（`scripts/eval_batch.sh` が評価の前に毎回確かめる）。
- スキーマを文章で渡していたときより、入力が 1 回あたり約 240 トークン増える（Review 189 回の実測の平均）。
- 拒否（`refusal`）と `max_tokens` の打ち切りでは、Structured Outputs でも形式は保証されない。どちらも例外にする（§4.1.3）。

### 5.6 プロンプトキャッシュ（`cache_prefix`）

`config["cache_prefix"]` に「呼び出しをまたいで変わらない先頭部分」を渡すと、そこまでを API 側に保存して使い回す。

| 項目 | 値 |
|---|---|
| 使っている所 | Review ③ Detect の指示文（[`review_gates.md`](../../backend/app/core/docs/review_gates.md)） |
| 保存される時間 | 5 分（使うたびに延びる） |
| 最小の長さ | 512 トークン（Sonnet 5.5 / Haiku 5.5）。短いとエラーにならずに効かない |
| 料金 | 書き込み 1.25 倍、読み取り 0.05 倍（Sonnet 5.5。`config.py::ModelConfig` の `CACHE_*`） |
| 効いたかの確認 | 結果の `usage.cache_read_tokens`（0 なら効いていない） |

> ⚠️ 1 文字でも違えば効かず、エラーにもならない。`cache_prefix` に日付・ルール・文書ごとの値を入れないこと。
> 保存は 1 件目の応答が始まってから使えるので、並列に送る側は先頭の 1 件だけ先に送る（Review は `_detect_after_warmup`）。

### 5.7 思考の深さ（`effort`）

思考を無効化できないモデルにだけ送る。`config["effort"]` が無ければ `_DEFAULT_EFFORT`（`"low"`）。用途ごとの値は
`grace/config.py::LLMConfig` の `reasoning_effort` / `groundedness_effort` / `detect_effort` / `react_effort` で決める（[`config.md`](./config.md) §5）。
`low` 以外のときは思考が増えるので、`max_tokens` の下限を 2 倍（8192）にする。

---

## 6. エクスポート

`llm_compat.py` には `__all__` 定義はありません。GRACE 本体は各サブモジュールから直接 import します。

```python
# 各呼び出しサイトでの import 例
from .llm_compat import create_chat_client

# 公開的に利用される主な要素
# - create_chat_client      （ファクトリ関数）
# - AnthropicGenaiClient    （genai 互換 Anthropic クライアント）
# - DEFAULT_ANTHROPIC_MODEL （既定モデル定数）
```

> 📝 **注意**: `_AnthropicModels` / `_GenaiCompatResponse` / `_UsageMetadata` および `_`接頭辞のヘルパー関数は内部実装であり、外部からの直接利用は想定していません。

---

## 7. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | — | 初版作成（llm_compat.py のソースに基づくドキュメント化） |
| 1.1 | 2026-08-01 | 実装（07-27）へ追随（2026-08-01）。`_thinking_budget()` と `_MIN_TEXT_TOKENS` / `_MIN_THINKING_BUDGET`（M-1 拡張思考）を §3.2 と §5.3 に追加。0 / None / 不正値は無効、有効時は API 下限 1024 まで引き上げるという正規化の表を付け、`heavy_model` 未設定ならそもそも走らない点を明記。旧 §5.3（関連環境変数）を §5.4 へ繰り下げ |
| 1.2 | 2026-09-24 | 使用例を IPO 詳細の冒頭（`### 4.1 使用例`）へ移し、末尾の「## 6. 使用例」章を削除（基本フォーマット `a_class_method_md_format.md` v1.6〜 §6.1 に準拠。2026-09-24）。IPO の小節を 4.2 以降へ繰り下げ、後続の章番号を 1 つ繰り上げた。文書内の `§4.x` 参照も追随。現在の既定モデルの記載 `claude-sonnet-4-6` を実装（`grace/config.py` の `LLMConfig.model` = `claude-sonnet-5`）に合わせて是正した（CLAUDE.md §9.3。旧既定は履歴の記述にだけ残す） |
| 1.3 | 2026-09-24 | `extract_json_block` の IPO 表で、表セル内で閉じていなかったバッククォート 3 連をインラインコード表記へ修正（2026-09-24） |
| 1.4 | 2026-09-26 | `create_chat_client()` が未知の `config.llm.provider` を `ValueError` にするようになったのに追随（2026-09-26）。IPO の Process を更新（`backend/tests/test_llm_provider_validation.py`） |
| 1.5 | 2026-09-26 | 現在の Embedding の記述を `gemini-embedding-001` から `gemini-embedding-2` へ是正（2026-09-26 に変更。定義は `config.py::ModelConfig.EMBEDDING_MODEL` の 1 箇所） |
| 1.6 | 2026-09-26 | Embedding を `gemini-embedding-001` に戻したのに追随（2026-09-26。同日に一度 `gemini-embedding-2` へ変えたが、既存の Qdrant コレクションと grace_v2_local（同じ Qdrant を共用）をそのまま使うため戻した。定義は `config.py::ModelConfig.EMBEDDING_MODEL`） |
| 1.7 | 2026-09-29 | `stop_reason` の扱いを追加（2026-09-29）。拒否（`refusal`）は `LLMRefusalError`、JSON 応答の `max_tokens` 打ち切りは 1 回再試行のうち `LLMTruncatedError`。従来は `stop_reason` を見ず、拒否は「本文が空の成功」、打ち切りは「途中で切れた JSON」として下流へ流れていた（Sonnet 5.5 のプロンプトガイドの推奨に対応） |
| 1.8 | 2026-10-06 | 現在の既定モデルの記載 `claude-sonnet-5` を実装（`grace/config.py` の `LLMConfig.model` / `grace/llm_compat.py` の `DEFAULT_ANTHROPIC_MODEL` = `claude-sonnet-5-5`）に合わせて是正（2026-10-06。CLAUDE.md §9.3。旧既定は履歴の記述にだけ残す） |
| 1.9 | 2026-10-06 | 未記載だった 2 シンボルを実装から書き起こして追加（2026-10-06）。§4.7 に `_stop_category`（拒否の分類を取り出す）、§5.3.1 に `_ALWAYS_THINKING_MIN_TOKENS`（思考を無効化できないモデルで本文が空にならないための `max_tokens` 下限）。あわせて v1.7 で追加された例外 `LLMRefusalError` / `LLMTruncatedError` を §3.1・主要機能一覧に載せた（それまで Process の文中にしか無かった） |
| 1.10 | 2026-10-10 | 旧 `grace_runtime.md`（現 `grace_data_flow.md`）にあったプロンプトの全文を、実装から書き出して §5 へ移した（`grace/docs/` の構成整理。所在の一覧は `grace_data_flow.md` §3.4） |
| 1.11 | 2026-10-10 | §4.1 使用例を処理パターン 4 通り（テキスト生成・JSON で受け取る・拒否と打ち切りを扱う・プロバイダの切り替え）に書き直し、SDK クライアントをスタブにして実行して出力を確かめた（拒否・打ち切りの例外もスタブで発生させて確認）。旧版は未定義の `config` / `grace_config` を使い、`google.genai.types` で設定を渡していた |
| 1.12 | 2026-10-14 | 既定モデル名を config.py::ModelConfig（DEFAULT_MODEL / LIGHT_MODEL）の 1 か所にまとめたのに追随 |
| 1.13 | 2026-12-16 | LLM の使用量の記録（`grace/usage.py`）に追随。`_AnthropicModels._create` を追加し、`AnthropicGenaiClient` / `_AnthropicModels` に `usage_tracker` を足した |
| 1.14 | 2026-12-17 | `_create` が送信の直前に LLM 代の上限を確かめるようになったのに追随 |
| 1.15 | 2026-12-18 | Structured Outputs（`_output_schema` / `_strict_schema`。`_schema_hint` は削除）・プロンプトキャッシュ（`_user_content`・`cache_prefix`）・用途別の effort に追随。§5.5 を書き直し、§5.6・§5.7 を追加 |
| 1.16 | 2026-12-19 | ツールを渡す呼び出し `generate_tool_turn()`（`ToolTurn` / `ToolCall` / `tool_result()`）と、送信の共通処理 `_send` / `_apply_thinking` を追加（§4.1.5・§4.3）。構造化出力の対象から `AgentThought` を外した |

---

## 付録: 依存関係図

```mermaid
flowchart LR
    MODULE["llm_compat.py"]

    subgraph ANTH["anthropic"]
        ACL["anthropic.Anthropic"]
        MSG["messages.create"]
    end

    subgraph GOOGLE["google-genai"]
        GCL["genai.Client"]
    end

    subgraph STDLIB["標準ライブラリ"]
        JSONLIB["functools"]
        LOGLIB["logging"]
    end

    subgraph INTERNAL["内部呼び出し元"]
        EXE["grace.executor"]
        PLN["grace.planner"]
        CONF["grace.confidence"]
        TLS["grace.tools"]
    end

    MODULE --> ACL
    ACL --> MSG
    MODULE --> GCL
    MODULE --> JSONLIB
    MODULE --> LOGLIB
    EXE --> MODULE
    PLN --> MODULE
    CONF --> MODULE
    TLS --> MODULE
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class MODULE,ACL,MSG,GCL,JSONLIB,LOGLIB,EXE,PLN,CONF,TLS default
style ANTH fill:#1a1a1a,stroke:#fff,color:#fff
style GOOGLE fill:#1a1a1a,stroke:#fff,color:#fff
style STDLIB fill:#1a1a1a,stroke:#fff,color:#fff
style INTERNAL fill:#1a1a1a,stroke:#fff,color:#fff
```
