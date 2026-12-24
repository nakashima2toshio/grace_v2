# tools.py - ツール定義モジュール ドキュメント

**Version 3.22** | 最終更新: 2026-12-24

---

## 目次

- [概要](#概要)
  - [主な責務](#主な責務)
  - [各責務対応のモジュール](#各責務対応のモジュール)
  - [主要機能一覧](#主要機能一覧)
- [1. アーキテクチャ構成図](#1-アーキテクチャ構成図)
  - [1.1 システム全体構成](#11-システム全体構成)
  - [1.2 データフロー](#12-データフロー)
- [2. モジュール構成図](#2-モジュール構成図)
  - [2.1 内部モジュール構成](#21-内部モジュール構成)
  - [2.2 外部依存関係](#22-外部依存関係)
  - [2.3 内部依存モジュール](#23-内部依存モジュール)
- [3. クラス・関数一覧表](#3-クラス関数一覧表)
  - [3.1 データクラス一覧](#31-データクラス一覧)
  - [3.2 クラス一覧](#32-クラス一覧)
  - [3.3 ファクトリ関数一覧](#33-ファクトリ関数一覧)
- [4. クラス・関数 IPO詳細](#4-クラス関数-ipo詳細)
  - [4.1 使用例](#41-使用例)
  - [4.2 ToolResult データクラス](#42-toolresult-データクラス)
  - [4.3 BaseTool クラス（抽象基底）](#43-basetool-クラス抽象基底)
  - [4.4 RAGSearchTool クラス](#44-ragsearchtool-クラス)
  - [4.5 ReasoningTool クラス](#45-reasoningtool-クラス)
  - [4.6 AskUserTool クラス](#46-askusertool-クラス)
  - [4.7 WebSearchTool クラス](#47-websearchtool-クラス)
  - [4.8 CodeExecuteTool クラス（opt-in）](#48-codeexecutetool-クラスopt-in)
  - [4.9 ToolRegistry クラス](#49-toolregistry-クラス)
  - [4.10 ファクトリ関数](#410-ファクトリ関数)
- [5. 設定・定数](#5-設定定数)
  - [5.1 ツール関連設定](#51-ツール関連設定)
  - [5.2 クラス定数](#52-クラス定数)
  - [5.3 動的閾値（RAGSearchTool）](#53-動的閾値ragsearchtool)
- [6. エクスポート](#6-エクスポート)
- [7. 変更履歴](#7-変更履歴)
- [付録: 依存関係図](#付録-依存関係図)

---

## 概要

`tools.py` は、GRACE エージェントが実行計画の各ステップで呼び出す **ツール群** を定義するモジュールです。RAG 検索・Web 検索・LLM 推論・ユーザーへの問い合わせ（HITL）という4種のツールを統一インターフェース（`BaseTool` / `ToolResult`）の下に実装し、`ToolRegistry` を通じて名前ベースで呼び出せるようにします。

LLM 推論は Anthropic Claude（既定 `claude-sonnet-5-5`）を使用しますが、GRACE 本体は当初 google-genai 形式（`client.models.generate_content(...)`）で実装されているため、`grace/llm_compat.py` の互換アダプター（`create_chat_client`）を介して Anthropic API を呼び出します。Embedding（Qdrant 検索）は Gemini `gemini-embedding-001`（3072次元）を継続利用します。

### 主な責務

- ツール実行結果の統一表現（`ToolResult`）と統一インターフェース（`BaseTool`）の提供
- Qdrant ベクトルDBからの RAG 検索（動的コレクションフォールバック・動的閾値調整付き）
- 外部 Web 検索（SerpAPI / DuckDuckGo / Google CSE の切り替え）
- 収集情報を統合した LLM 推論による回答生成
- ユーザーへの追加情報要求（Human-in-the-Loop）
- Python コードのサンドボックス実行（`CodeExecuteTool`・opt-in）
- ツールのレジストリ管理と名前ベースの実行ディスパッチ

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | ツール結果・基底 IF の提供 | `grace/tools.py` | `ToolResult` データクラスと `BaseTool` 抽象基底クラス |
| 2 | Qdrant RAG 検索 | `grace/tools.py` / `agent_tools.py` | `RAGSearchTool` が `search_rag_knowledge_base_structured` へ委譲 |
| 3 | 外部 Web 検索 | `grace/tools.py` | `WebSearchTool` が SerpAPI / DDG / Google CSE を切り替える |
| 4 | LLM 推論による回答生成 | `grace/tools.py` / `grace/llm_compat.py` | `ReasoningTool` が `create_chat_client()`（Anthropic 互換）を使う |
| 5 | ユーザーへの追加情報要求 | `grace/tools.py` | `AskUserTool`（HITL、Function Calling 定義付き） |
| 6 | サンドボックス実行 | `grace/tools.py` | `CodeExecuteTool`（opt-in。別プロセス＋`resource` 制限＋AST 静的検査） |
| 7 | レジストリ管理と実行ディスパッチ | `grace/tools.py` | `ToolRegistry` と `create_tool_registry()` |

### 主要機能一覧

| 機能 | 説明 |
|------|------|
| `ToolResult` | ツール実行結果を表すデータクラス |
| `BaseTool` | 全ツールの抽象基底クラス（`execute()` を定義） |
| `RAGSearchTool` | Qdrant ベクトルDB検索ツール |
| `RAGSearchTool.execute()` | RAG 検索の実行（コレクションフォールバック付き） |
| `RAGSearchTool.search_candidates()` | `execute` が検索するコレクションを検索順に返す（検索はしない。Planner も使う） |
| `RAGSearchTool._get_all_collections_dynamic()` | Qdrantから全コレクションを動的取得し優先順位付け |
| `RAGSearchTool._calculate_confidence_factors()` | スコア統計（件数・平均・分散など）を算出 |
| `ReasoningTool` | LLM 推論ツール（Anthropic Claude） |
| `ReasoningTool.execute()` | 参照情報を統合して回答を生成 |
| `ReasoningTool._build_prompt()` | 推論用プロンプトを構築 |
| `find_amount_conflicts()` | 回答の中の、足し算の式と「合計◯円」の食い違いを見つける（LLM は使わない） |
| `AskUserTool` | ユーザーへの追加情報要求ツール（HITL） |
| `AskUserTool.execute()` | 質問情報を `ToolResult` として返す |
| `WebSearchTool` | Web 検索ツール（複数バックエンド対応） |
| `WebSearchTool.execute()` | Web 検索の実行と RAG 互換変換 |
| `CodeExecuteTool` | サンドボックス Python 実行ツール（**opt-in**・既定の `tools.enabled` に無い） |
| `CodeExecuteTool._static_check()` | AST で禁止 import・危険属性・`eval` 等を拒否 |
| `ToolRegistry` | ツールレジストリ |
| `ToolRegistry.execute()` | 名前指定でツールを実行 |
| `create_tool_registry()` | `ToolRegistry` を生成するファクトリ関数 |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体構成

```mermaid
flowchart TB
    subgraph CLIENT["クライアント層"]
        EXECUTOR["Executor Agent"]
        REGISTRY["ToolRegistry"]
    end

    subgraph MODULE["tools.py"]
        RAG["RAGSearchTool"]
        WEB["WebSearchTool"]
        REASON["ReasoningTool"]
        ASK["AskUserTool"]
        CODE["CodeExecuteTool (opt-in)"]
    end

    subgraph EXTERNAL["外部サービス層"]
        QDRANT["Qdrant Vector DB"]
        CLAUDE["Anthropic Claude (llm_compat)"]
        SEARCHAPI["SerpAPI / DuckDuckGo / Google CSE"]
        USER["ユーザー (HITL)"]
        SUBPROC["別プロセス (python -I -S)"]
    end

    EXECUTOR --> REGISTRY
    REGISTRY --> RAG
    REGISTRY --> WEB
    REGISTRY --> REASON
    REGISTRY --> ASK
    REGISTRY -.opt-in.-> CODE
    CODE --> SUBPROC
    RAG --> QDRANT
    WEB --> SEARCHAPI
    REASON --> CLAUDE
    ASK --> USER
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class EXECUTOR,REGISTRY,RAG,WEB,REASON,ASK,CODE,QDRANT,CLAUDE,SEARCHAPI,USER,SUBPROC default
style CLIENT fill:#1a1a1a,stroke:#fff,color:#fff
style MODULE fill:#1a1a1a,stroke:#fff,color:#fff
style EXTERNAL fill:#1a1a1a,stroke:#fff,color:#fff
```

### 1.2 データフロー

1. Executor が `ToolRegistry.execute(name, **kwargs)` でツールを名前指定実行する
2. レジストリが該当 `BaseTool` の `execute()` を呼び出す
3. 各ツールが外部サービス（Qdrant / Claude / Web 検索 API / ユーザー）へアクセスする
4. 各ツールはスコア統計などを `confidence_factors` に格納する
5. 結果を `ToolResult`（`success` / `output` / `confidence_factors` / `error` / `execution_time_ms`）として返却する

---

## 2. モジュール構成図

### 2.1 内部モジュール構成

```mermaid
flowchart TB
    subgraph DATA["データ・基底"]
        TR["ToolResult"]
        BT["BaseTool"]
    end

    subgraph TOOLS["ツール実装"]
        RAGT["RAGSearchTool"]
        WEBT["WebSearchTool"]
        REASONT["ReasoningTool"]
        ASKT["AskUserTool"]
        CODET["CodeExecuteTool (opt-in)"]
    end

    subgraph REG["レジストリ・ファクトリ"]
        REGC["ToolRegistry"]
        FACT["create_tool_registry()"]
    end

    BT --> RAGT
    BT --> WEBT
    BT --> REASONT
    BT --> ASKT
    BT --> CODET
    RAGT --> TR
    CODET --> TR
    WEBT --> TR
    REASONT --> TR
    ASKT --> TR
    FACT --> REGC
    REGC --> RAGT
    REGC --> WEBT
    REGC --> REASONT
    REGC --> ASKT
    REGC -.opt-in.-> CODET
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class TR,BT,RAGT,WEBT,REASONT,ASKT,CODET,REGC,FACT default
style DATA fill:#1a1a1a,stroke:#fff,color:#fff
style TOOLS fill:#1a1a1a,stroke:#fff,color:#fff
style REG fill:#1a1a1a,stroke:#fff,color:#fff
```

### 2.2 外部依存関係

| ライブラリ | バージョン | 用途 |
|-----------|-----------|------|
| `qdrant-client` | 1.15.x | Qdrant への接続・コレクション一覧取得 |
| `google-genai` | - | `types.GenerateContentConfig`（生成設定の構造体） |
| `anthropic` | - | LLM 呼び出し（`llm_compat` 経由で遅延 import） |
| `ddgs` | - | DDGS メタ検索バックエンド（遅延 import。旧名 `duckduckgo-search` は更新停止） |
| `requests` | - | SerpAPI / Google CSE への HTTP リクエスト（遅延 import） |

### 2.3 内部依存モジュール

| モジュール | 用途 |
|-----------|------|
| `grace.config` | `get_config` / `GraceConfig`（設定取得） |
| `grace.llm_compat` | `create_chat_client`（Anthropic を genai 互換で呼び出す） |
| `agent_tools` | `search_rag_knowledge_base_structured`（RAG 検索本体・遅延 import） |
| `qdrant_client_wrapper` | `search_collection` / `embed_query_unified` / `embed_sparse_query_unified` |
| `services.qdrant_service` | `get_collection_embedding_params` |
| `regex_mecab` | `KeywordExtractor`（キーワード抽出） |

---

## 3. クラス・関数一覧表

### 3.1 データクラス一覧

#### ToolResult

| フィールド | 概要 |
|---------|------|
| `success: bool` | 実行成功フラグ |
| `output: Any` | ツールの出力（検索結果リスト・回答文字列・質問dict等） |
| `confidence_factors: Dict[str, Any]` | Confidence 計算用の統計情報（既定 `{}`） |
| `error: Optional[str]` | エラーメッセージ（既定 `None`） |
| `execution_time_ms: Optional[int]` | 実行時間（ミリ秒、既定 `None`） |

### 3.2 クラス一覧

#### BaseTool（抽象基底）

| メソッド | 概要 |
|---------|------|
| `execute(**kwargs)` | 抽象メソッド。ツールを実行し `ToolResult` を返す |

#### RAGSearchTool

| メソッド | 概要 |
|---------|------|
| `__init__(config, qdrant_url)` | コンストラクタ。KeywordExtractor を初期化 |
| `client` (property) | Qdrant クライアントの遅延初期化 |
| `execute(query, collection, limit, score_threshold, **kwargs)` | RAG 検索の実行 |
| `search_candidates(collection, allowed_collections)` | `execute` が検索するコレクションを検索順に返す（明示指定 → 次元一致・実体あり → 許可リスト → 除外リスト）。Qdrant に繋がらなければ `None`。Planner が LLM 計画のプロンプトに出す一覧もこれ |
| `_collection_dense_dim(name)` | 指定コレクションの密ベクトル次元を返す（無名 `VectorParams` と名前付き `dict` の両方に対応）。取得不可なら `None` |
| `_get_all_collections_dynamic()` | 全コレクションを動的取得し優先順位付け（次元一致＋実体ありのみ採用・プロセス内キャッシュ） |
| `clear_collections_cache()` (classmethod) | 有効コレクションのキャッシュを捨てる。**キャッシュはクラス単位**（本ツールはクエリ毎・リプラン毎に再生成されるため） |
| `_embed_query_once(query, collections)` | クエリの dense/sparse を**1 回だけ**作って全コレクションで再利用（sparse は、それを持つコレクションが検索先にあるときだけ）。以前は 1 質問でコレクション数ぶんの Embedding API を叩いていた（実測 7 回・約 4 秒） |
| `_apply_excluded_collections(candidates, protected)` | 汎用コーパスを横断検索から外す（部分一致）。**明示指定（`protected`）は落とさない**。全件除外になる場合は適用しない |
| `_apply_allowed_collections(candidates, allowed)` (staticmethod) | 許可リストで検索候補を絞る。**順序は `allowed` の並びを優先**（P-03。`search_priority` 順のままだと業界プロファイルの優先順位が無視される） |
| `_calculate_confidence_factors(scores)` | スコア統計を算出（`result_count` / `avg_score` / `score_variance` / `max_score` / `min_score`）。**正準キーのみを返す** |

#### ReasoningTool

| メソッド | 概要 |
|---------|------|
| `__init__(config, model_name)` | コンストラクタ。Anthropic 互換クライアントを生成 |
| `execute(query, context, sources, **kwargs)` | LLM 推論で回答生成（式と合計が食い違えば 1 回だけ書き直す） |
| `_generate(prompt)` | LLM を 1 回呼び、回答とトークン使用量を返す |
| `_rewrite_if_amounts_conflict(prompt, answer, query, sources)` | 食い違いがあれば 1 回だけ書き直させる |
| `_now_text(now)` (classmethod) | プロンプトへ埋める現在日時。**今日と明日を両方**渡す（月末・年末をまたぐと LLM が明日を誤るため） |
| `_source_origin(source)` (classmethod) | 情報源が「社内」か「Web」かを判定。**Web の内容を「社内ナレッジによると」と提示する**壊れ方を防ぐ（groundedness でも回答ゲートでも検出できない） |
| `_build_prompt(query, context, sources)` | 推論用プロンプトを構築 |

#### AskUserTool

| メソッド | 概要 |
|---------|------|
| `execute(question, reason, urgency, options, **kwargs)` | 質問情報を `ToolResult` として返す |

#### WebSearchTool

| メソッド | 概要 |
|---------|------|
| `__init__(config)` | コンストラクタ。バックエンド・件数・言語を設定 |
| `execute(query, num_results, language, **kwargs)` | Web 検索の実行（主 → フォールバックの順に試行） |
| `_search_with_backend(backend, query, num_results, language)` | バックエンド名から実検索メソッドへ振り分ける。未知の値は `ValueError` |
| `_search_ddg(query, num_results, language)` | DDGS メタ検索バックエンド。**パッケージは `ddgs`**（旧 `duckduckgo_search` は 8.1.1 で更新停止し、HTTP 200 でも 0 件しか解析できない）。未導入の環境では旧名へ落ちる。0 件は warning でパッケージ名を残す（解析失敗と「見つからない」を区別するため） |
| `_search_google(query, num_results, language)` | Google CSE バックエンド |
| `_search_serpapi(query, num_results, language)` | SerpAPI バックエンド（リトライ付き）。失敗時は**応答本文**（SerpAPI の `{"error": ...}`）をログに残す。ログ・例外に **API キーを出さない**（`_mask_secret`。requests の例外メッセージは URL を含み、SerpAPI はキーをクエリパラメータで受け取るため） |
| `_parse_to_rag_format(raw_results, num_results, backend)` | RAG 互換フォーマットへ変換（順位ベースの正規化スコアを付与し、最後に `_prefer_domains()` を通す） |
| `_prefer_domains(formatted)` | **優先ドメインを加点して上位へ並べ替える**（W-1・除外はしない） |
| `_calculate_confidence_factors(scores, backend)` | スコア統計を算出。**正準キー `max_score` / `score_variance` を必ず含める**（欠けると Executor が黙って既定値に落ちる）。`top_score` / `score_spread` は旧ログ互換で併存 |

#### CodeExecuteTool（opt-in）

| メソッド | 概要 |
|---------|------|
| `__init__(config)` | コンストラクタ。`config.code_execute` を保持 |
| `_static_check(code)` | AST で構文検証＋禁止 import / 危険属性 / `eval` 等の呼び出しを拒否 |
| `_apply_limits(cpu_seconds, mem_bytes)` (staticmethod) | 子プロセスで `resource` 制限を適用（POSIX のみ）。**`preexec_fn` 内で例外を投げるとサブプロセス生成自体が失敗する**ため各制限を個別に try/except。macOS では `RLIMIT_AS` を適用しない |
| `execute(code, query, **kwargs)` | 静的検査 → 別プロセス（`python -I -S`）で実行 → stdout を返す |

#### モジュール関数

| 関数名 | 概要 |
|-------|------|
| `_url_host(url)` | URL からホスト名（小文字・ポート除去）を取り出す。取れなければ空文字 |
| `_unescape_json_escapes(text)` | 文字列に残った `\uXXXX` 形式のエスケープを実文字へ戻す（`_JSON_ESCAPE_RE` を使用） |
| `_mask_secret(text, secret)` | ログ・例外メッセージから API キーを伏せる |
| `find_amount_conflicts(answer, question, sources_text)` | 回答の中の、足し算の式と「合計◯円」の食い違いを見つける（§4.5） |
| `_search_tool_definition(name, description, query)` | 検索ツール 1 つの定義（`strict`・入力は `query` だけ）を作る |

| モジュール定数 | 値 |
|---|---|
| `SEARCH_TOOL_DEFINITIONS` | Claude に渡す検索ツールの定義（`rag_search` / `web_search`。§5.5） |
| `_JSON_ESCAPE_RE` | `re.compile(r"\\u([0-9a-fA-F]{4})")` — `_unescape_json_escapes()` が使う |

#### ToolRegistry

| メソッド | 概要 |
|---------|------|
| `__init__(config)` | コンストラクタ。デフォルトツールを登録 |
| `_register_default_tools()` | 有効ツールを登録 |
| `register(tool)` | ツールを登録 |
| `get(name)` | ツールを取得 |
| `list_tools()` | 登録済みツール名のリスト |
| `execute(name, **kwargs)` | 名前指定でツールを実行 |

### 3.3 ファクトリ関数一覧

| 関数名 | 概要 |
|-------|------|
| `create_tool_registry(config)` | `ToolRegistry` インスタンスを生成 |

---

## 4. クラス・関数 IPO詳細

### 4.1 使用例

ツールは**必ず `ToolRegistry` から名前で呼ぶ**（`executor` も GRACE-Review も同じ）。使い方は次の 4 通り。

| 処理パターン | 呼び方 | 向いている場面 | 例 |
|---|---|---|---|
| 検索 → 推論 | `registry.execute("rag_search", query=...)` → `registry.execute("reasoning", query=..., sources=...)` | ツール単体で、計画を作らずに答えを出す | 4.1.1 |
| 検索の範囲を絞る | `rag_search` に `allowed_collections` / `collection` / `limit` / `score_threshold` | 業界プロファイル・ルールセットの範囲だけを検索する（GRACE-Review の ② と同じ） | 4.1.2 |
| Web 検索と ask_user | `registry.execute("web_search", ...)` / `registry.execute("ask_user", question=..., reason=...)` | 内部 RAG で足りないときの手当て（executor は自動で挿入する） | 4.1.3 |
| ツールを足す | `BaseTool` を継承して `registry.register(tool)`／`code_execute` は `tools.enabled` に足す | 独自のツールを計画から呼べるようにする | 4.1.4 |

> 📝 4 本とも、Qdrant・Web 検索・LLM をスタブに差し替えて**そのまま実行し**、出力を確かめてある（2026-10-10）。
> 4.1.4 の `code_execute` は本物のサンドボックス（別プロセスの Python）で実行した。検索のヒットと回答の文面はスタブの例示。

#### 4.1.1 基本的なワークフロー（検索 → 推論）

```python
from grace.tools import create_tool_registry

# 1. レジストリを作る（config.tools.enabled のツールを登録する。既定は rag_search / web_search / reasoning / ask_user）
registry = create_tool_registry()
print(registry.list_tools())

# 2. RAG 検索（クエリは 1 回だけベクトル化され、許可されたコレクションを順に検索する）
query = "『金色夜叉』の作者は誰ですか？"
rag = registry.execute("rag_search", query=query)
print(rag.success, rag.confidence_factors.get("max_score"), rag.confidence_factors.get("used_collection"))

# 3. 検索結果（ヒットのリスト）をそのまま sources に渡して回答を作る
if rag.success and rag.output:
    answer = registry.execute("reasoning", query=query, sources=rag.output)
    print(answer.output)
```

```
# 出力例:
# ['rag_search', 'web_search', 'reasoning', 'ask_user']
# True 0.82 wikipedia_ja
# 『金色夜叉』の作者は尾崎紅葉です。
```

> 📝 **見るべきスコアは `max_score`**（正準キー）。`executor` は `max_score` が `qdrant.rag_sufficient_score`（0.64）未満なら Web 検索を挿入する。
> 旧キー `top_score` / `score_spread` も互換のために入っている。

#### 4.1.2 検索の範囲を絞る（`allowed_collections`）

```python
import copy

from grace.config import get_config
from grace.tools import create_tool_registry

config = copy.deepcopy(get_config())
registry = create_tool_registry(config)

res = registry.execute(
    "rag_search",
    query="「業界No.1」と表示してよいか",
    allowed_collections=["ec_ad_rules_anthropic"],   # この範囲だけを検索する（明示指定・フォールバックにも効く）
    limit=5,
)
for hit in res.output or []:
    print(f"{hit['score']:.2f} {hit['collection']} {hit['payload'].get('question')}")
```

```
# 出力例（スタブのヒット）:
# 0.82 wikipedia_ja 『金色夜叉』の作者は？
```

> 📝 `allowed_collections` を省略すると `config.qdrant.allowed_collections`（業界プロファイルが注入する。空なら制限なし）を使う。
> `collection` を指定しても、そこで見つからなければ他のコレクションを自動で試す（許可リストの範囲内で）。

#### 4.1.3 Web 検索と ask_user（内部 RAG で足りないとき）

```python
from grace.tools import create_tool_registry

registry = create_tool_registry()
query = "明日の東京の天気は？"

rag = registry.execute("rag_search", query=query)
if not rag.output or rag.confidence_factors.get("max_score", 0.0) < 0.64:
    # 1. Web 検索（DuckDuckGo / Google CSE / SerpAPI を設定に従って順に試す）
    web = registry.execute("web_search", query=query)
    sources = web.output if web.success else []
else:
    sources = rag.output

# 2. それでも根拠が無ければ、ユーザーに聞く（ask_user は質問を組み立てて返すだけ。回答の受け取りは executor / UI）
if not sources:
    ask = registry.execute(
        "ask_user",
        question="どの地点の天気ですか？",
        reason="検索結果が見つからなかったため",
        options=["東京23区", "多摩地域"],
    )
    print(ask.output)
else:
    print(f"根拠 {len(sources)} 件: {sources[0]['payload'].get('source')}")
```

```
# 出力例（スタブの RAG は 0.82 なので Web 検索に進まない）:
# 根拠 1 件: wiki.csv
```

> ⚠️ **このフォールバックは executor が自動で行う**（`grace_process_flow.md` §3.2）。ツールを直接呼ぶときだけ自前で書く。
> `config.tools.disabled` に `web_search` を入れても**レジストリには登録されたまま**で、止めるのは executor の `_web_search_allowed()` である。
> ツールを直接呼ぶ場合は、呼び出し側で `disabled` を見ること。

#### 4.1.4 ツールを足す（独自ツール・`code_execute`）

```python
import copy

from grace.config import get_config
from grace.tools import BaseTool, ToolResult, create_tool_registry


class EchoTool(BaseTool):
    """受け取った文字列をそのまま返す最小のツール"""

    name = "echo"
    description = "入力をそのまま返す"

    def execute(self, query: str = "", **kwargs) -> ToolResult:
        return ToolResult(success=True, output=query, confidence_factors={"result_count": 1})


# 1. 独自ツールを登録する（name が呼び出し名になる）
registry = create_tool_registry()
registry.register(EchoTool())
print(registry.execute("echo", query="こんにちは").output)

# 2. 登録していない名前は例外ではなく失敗の ToolResult になる
print(registry.execute("unknown").error)

# 3. code_execute は opt-in。tools.enabled に足したレジストリでだけ使える
config = copy.deepcopy(get_config())
config.tools.enabled = [*config.tools.enabled, "code_execute"]
sandbox = create_tool_registry(config)
print(sandbox.execute("code_execute", code="print(sum(range(10)))").output)
```

```
# 出力例:
# こんにちは
# Unknown tool: unknown
# 45
```

> ⚠️ 計画（`PlanStep.action`）で使えるのは `rag_search` / `web_search` / `reasoning` / `ask_user` / `code_execute` の 5 つだけ（`schemas.py` の `Literal`）。
> 独自ツールを executor から呼ぶには、`PlanStep.action` の型も広げる必要がある。
>
> ⚠️ `code_execute` は別プロセス・資源制限・危険な import の拒否による**ベストエフォートの隔離**で、セキュリティ境界ではない。
> 信頼できないコードには、コンテナ等の外部の境界を併用する。

---

### 4.2 ToolResult データクラス

ツール実行結果を統一表現するデータクラス。全ツールの `execute()` はこの型を返します。

#### コンストラクタ: `ToolResult`

**概要**: ツール実行結果を保持するデータクラス。

```python
@dataclass
class ToolResult:
    success: bool
    output: Any
    confidence_factors: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    execution_time_ms: Optional[int] = None
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `success` | bool | - | 実行成功フラグ |
| `output` | Any | - | ツールの出力 |
| `confidence_factors` | Dict[str, Any] | `{}` | Confidence 計算用の統計情報 |
| `error` | Optional[str] | None | エラーメッセージ |
| `execution_time_ms` | Optional[int] | None | 実行時間（ミリ秒） |

| 項目 | 内容 |
|------|------|
| **Input** | `success: bool`, `output: Any`, `confidence_factors: Dict = {}`, `error: Optional[str] = None`, `execution_time_ms: Optional[int] = None` |
| **Process** | フィールドを保持する |
| **Output** | `ToolResult` インスタンス |

**戻り値例**:
```python
{
    "success": True,
    "output": ["result1", "result2"],
    "confidence_factors": {"result_count": 2, "avg_score": 0.85},
    "error": None,
    "execution_time_ms": 142
}
```

```python
# 使用例
result = ToolResult(success=True, output=["doc1"], execution_time_ms=120)
print(result.success)
# True
```

---

### 4.3 BaseTool クラス（抽象基底）

全ツールの抽象基底クラス。クラス属性 `name`・`description` と抽象メソッド `execute()` を定義します。

#### メソッド: `execute`

**概要**: ツールを実行する抽象メソッド（サブクラスで実装必須）。

```python
@abstractmethod
def execute(self, **kwargs) -> ToolResult
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `**kwargs` | Any | - | ツール固有の引数 |

| 項目 | 内容 |
|------|------|
| **Input** | `**kwargs`（ツール固有） |
| **Process** | サブクラスで具体的な処理を実装 |
| **Output** | `ToolResult` |

**戻り値例**:
```python
ToolResult(success=True, output="...", confidence_factors={})
```

```python
# 使用例
class MyTool(BaseTool):
    name = "my_tool"
    def execute(self, **kwargs) -> ToolResult:
        return ToolResult(success=True, output="ok")
```

---

### 4.4 RAGSearchTool クラス

Qdrant ベクトルDBから関連情報を検索するツール。`agent_tools.search_rag_knowledge_base_structured` に委譲し、許可されたコレクションを横断して近い順に上位 5 件を返します。

> 📝 **`last_candidates`**（2026-12-21〜）: 直前の `execute()` で、上位 5 件に切る前の候補（近さの順）。検索だけの評価（[`scripts/docs/eval_retrieval.md`](../../scripts/docs/eval_retrieval.md)）が「候補には入ったが上位 5 件から落ちた」を数えるために読む。
> 本番の処理は読まない（並行して呼ばれると上書きされるため、評価専用）。

#### コンストラクタ: `__init__`

**概要**: 設定と Qdrant URL を保持し、KeywordExtractor を初期化する。

```python
def __init__(
    self,
    config: Optional[GraceConfig] = None,
    qdrant_url: Optional[str] = None
)
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `config` | Optional[GraceConfig] | None | GRACE 設定（None なら `get_config()`） |
| `qdrant_url` | Optional[str] | None | Qdrant URL（None なら `config.qdrant.url`） |

| 項目 | 内容 |
|------|------|
| **Input** | `config: Optional[GraceConfig] = None`, `qdrant_url: Optional[str] = None` |
| **Process** | 1. config / qdrant_url を解決<br>2. Qdrant クライアントは遅延初期化（None で保持）<br>3. `KeywordExtractor(prefer_mecab=True)` を初期化（失敗時は None） |
| **Output** | `RAGSearchTool` インスタンス |

**戻り値例**:
```python
RAGSearchTool(config=<GraceConfig>, qdrant_url="http://localhost:6333")
```

```python
# 使用例
tool = RAGSearchTool()
print(tool.name)
# rag_search
```

#### メソッド: `execute`

**概要**: RAG 検索を実行する。コレクションを優先順位順に試行し、結果が出た時点で採用する。

```python
def execute(
    self,
    query: str,
    collection: Optional[str] = None,
    limit: Optional[int] = None,
    score_threshold: Optional[float] = None,
    **kwargs
) -> ToolResult
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `query` | str | - | 検索クエリ |
| `collection` | Optional[str] | None | 検索対象コレクション（指定時は最優先で試行） |
| `limit` | Optional[int] | None | 取得件数上限 |
| `score_threshold` | Optional[float] | None | スコア閾値 |
| `**kwargs` | Any | - | 追加引数 |

| 項目 | 内容 |
|------|------|
| **Input** | `query: str`, `collection: Optional[str] = None`, `limit: Optional[int] = None`, `score_threshold: Optional[float] = None` |
| **Process** | 1. 検索候補コレクションを決定（`search_candidates(collection, allowed_collections)`。`None`＝Qdrant 到達不能なら即失敗の `ToolResult`。空＝業界のコレクションが無いので、Embedding も作らず `confidence_factors.scope_missing=True` で失敗する（P-09））<br>2. 候補を**すべて**順に `search_rag_knowledge_base_structured` で検索する（クエリベクトルは 1 回だけ作って使い回す）。一次閾値（0.70）に届いたコレクションがあっても**途中でやめない**<br>3. 一次閾値に届いたコレクションの結果を混ぜ、スコアの高い順に上位 `AgentConfig.RAG_SEARCH_LIMIT`（5）件を残す（同点は検索順）。緩和でしか拾えなかったコレクションは混ぜない<br>4. どこも一次閾値に届かなければ、首位が最も高い緩和結果 1 コレクションを採用する（`reasoning_min_rag_score` 未満なら 0 件）<br>5. 上位 5 件に切る前の候補を `last_candidates` に残す<br>6. スコア統計を算出し、`used_collection`（首位の結果のコレクション）と `used_collections`（結果に入ったすべて）を記録 |
| **Output** | `ToolResult`: 検索結果リスト（成功時）/ 空リスト（結果なし時は `success=False`） |

**戻り値例**:
```python
ToolResult(
    success=True,
    output=[
        {"score": 0.92, "payload": {"question": "...", "answer": "..."}, "collection": "wikipedia_ja"}
    ],
    confidence_factors={
        "result_count": 1,
        "avg_score": 0.92,
        "score_variance": 0.0,
        "max_score": 0.92,
        "min_score": 0.92,
        "used_collection": "wikipedia_ja",
        "used_collections": ["wikipedia_ja"]
    },
    execution_time_ms=210
)
```

```python
# 使用例
tool = RAGSearchTool()
result = tool.execute(query="退職手続きについて教えて")
if result.success:
    print(f"{len(result.output)}件ヒット（{result.confidence_factors['used_collections']}）")
```

> ⚠️ **一次閾値に届いても検索をやめない**（2026-12-17〜）。以前は最初に届いたコレクションで検索をやめていたため、
> 後ろのコレクションにある答えを取りこぼした（評価 `api-06`: `saas_docs` の料金プランの行（0.72）で止まり、答えのある
> `saas_api` が検索されず有人へ回った）。Embedding はどのコレクションも同じモデルなので、スコアはコレクションをまたいで比べられる。
> テストは `tests/test_collection_selection.py`。

#### メソッド: `search_candidates`

**概要**: `execute` が検索するコレクションを、検索する順に返す。**検索はしない。** Planner（`_get_available_collections`）も LLM 計画のプロンプトに出す一覧としてこれを使う。

```python
def search_candidates(
    self,
    collection: Optional[str] = None,
    allowed_collections: Optional[List[str]] = None,
) -> Optional[List[str]]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `collection` | Optional[str] | None | 明示指定（`PlanStep.collection`）。先頭に置き、除外リストに当たっても落とさない。ただし**いま検索できないもの**（Qdrant に無い・次元違い・空）は外す |
| `allowed_collections` | Optional[List[str]] | None | 許可リスト。None なら `config.qdrant.allowed_collections` |

| 項目 | 内容 |
|------|------|
| **Input** | 上の 2 引数 ＋ `config.qdrant` の `restrict_to_collection` / `collection_name` / `allowed_collections` / `excluded_collections` |
| **Process** | 1. `collection` があれば先頭に置く<br>2. `restrict_to_collection` なら（明示指定が無ければ `collection_name` だけ）、そうでなければ `_get_all_collections_dynamic()`（次元一致・実体あり・`search_priority` 順）を後ろに足す。これが `None`（Qdrant 到達不能）なら `None` を返す。足す前に、1 の明示指定がこの一覧に無ければ警告して外す（`_drop_unsearchable_named`）<br>3. `_apply_allowed_collections()` で許可リストに絞る（並びは許可リスト順）<br>4. `_apply_excluded_collections()` で除外リストを当てる。1 の明示指定と、3 で名指しされたものは保護する |
| **Output** | `Optional[List[str]]`: 検索順のコレクション名。Qdrant に繋がらなければ `None` |

> ⚠️ **2026-10-15 までは Planner が別に Qdrant の全件を取っていた。** 除外対象（cc_news / wikipedia / fineweb）や
> 次元違い（*_ollama / *_768）まで LLM に見せており、LLM が名指しすると「明示指定」として除外を素通りした。
> 一覧を組み立てる場所を `execute` と同じ 1 か所にした。
>
> ⚠️ **2026-11-03 までは、名指しを Qdrant に実在するか確かめずに先頭へ置いていた。** 名指しの中身は実行メモリの推測や LLM 計画が書いた名前で、メモリは**後で消したコレクション**も推し続ける（実測: `saas_docs_anthropic`）。毎回 `RAGツールエラー`（ERROR とトレースバック）が出て、E2E は API エラーとして落ちた（`tests/test_missing_collection_not_searched.py`）。`restrict_to_collection` の指定は運用者の明示なので外さない。

```python
# 使用例（Qdrant の代わりに、次元が合い実体のあるコレクション一覧をスタブにする）
from grace.tools import RAGSearchTool

RAGSearchTool._get_all_collections_dynamic = lambda self: [
    "gov_faq_anthropic", "cc_news_2per_anthropic", "wikipedia_ja_5per", "ec_policy_anthropic"]

tool = RAGSearchTool()
print(tool.search_candidates())                                            # 既定（除外は config/grace_config.yml の livedoor だけ）
print(tool.search_candidates(collection="cc_news_2per_anthropic"))         # 明示指定: 先頭に置き、他も残る
print(tool.search_candidates(allowed_collections=["cc_news_2per_anthropic"]))  # 許可リスト: これだけ
print(tool.search_candidates(collection="saas_docs_anthropic"))            # Qdrant に無い名指し: 警告して外す
```

```
# 出力例:
# ['gov_faq_anthropic', 'cc_news_2per_anthropic', 'wikipedia_ja_5per', 'ec_policy_anthropic']
# ['cc_news_2per_anthropic', 'gov_faq_anthropic', 'wikipedia_ja_5per', 'ec_policy_anthropic']
# ['cc_news_2per_anthropic']
# WARNING RAGSearchTool: 指定のコレクション ['saas_docs_anthropic'] は検索できない（Qdrant に無い・次元違い・空）ため外し、残りの候補で検索します
# ['gov_faq_anthropic', 'cc_news_2per_anthropic', 'wikipedia_ja_5per', 'ec_policy_anthropic']
```

#### メソッド: `_get_all_collections_dynamic`

**概要**: Qdrant から全コレクション一覧を動的取得し、設定の優先順位に従って並べ替える。

```python
def _get_all_collections_dynamic(self) -> List[str]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| なし（selfのみ） | - | - | - |

| 項目 | 内容 |
|------|------|
| **Input** | なし（selfのみ） |
| **Process** | 1. `client.get_collections()` で全コレクション取得<br>2. `config.qdrant.search_priority` を先頭に配置<br>3. 残りを後ろに追加<br>4. 失敗時は `search_priority` をそのまま返す |
| **Output** | `List[str]`: 優先順位付きコレクション名リスト |

**戻り値例**:
```python
["wikipedia_ja", "livedoor", "cc_news", "japanese_text"]
```

```python
# 使用例
tool = RAGSearchTool()
collections = tool._get_all_collections_dynamic()
print(collections[0])
# wikipedia_ja
```

#### メソッド: `_calculate_confidence_factors`

**概要**: スコアのリストから件数・平均・分散・最大・最小を算出する。

```python
def _calculate_confidence_factors(self, scores: List[float]) -> Dict[str, Any]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `scores` | List[float] | - | スコアのリスト |

| 項目 | 内容 |
|------|------|
| **Input** | `scores: List[float]` |
| **Process** | 1. 空なら全ゼロの統計を返す<br>2. 平均を算出<br>3. 件数2以上なら分散を算出<br>4. 件数・平均・分散・最大・最小を返す |
| **Output** | `Dict[str, Any]`: `{result_count, avg_score, score_variance, max_score, min_score}` |

**戻り値例**:
```python
{
    "result_count": 3,
    "avg_score": 0.81,
    "score_variance": 0.004,
    "max_score": 0.92,
    "min_score": 0.71
}
```

```python
# 使用例
tool = RAGSearchTool()
stats = tool._calculate_confidence_factors([0.92, 0.80, 0.71])
print(stats["avg_score"])
# 0.81
```

---

#### メソッド: `_collection_dense_dim`

**概要**: 指定コレクションの密ベクトル次元を返す（取得不可なら `None`）。

```python
def _collection_dense_dim(self, name: str) -> Optional[int]
```

| 項目 | 内容 |
|------|------|
| **Input** | `name`: コレクション名 |
| **Process** | `client.get_collection(name)` → `config.params.vectors`。`None` なら `None`。`size` 属性があればそれ、無く `dict`（名前付きベクトル）なら最初に `size` を持つ値を採る |
| **Output** | `Optional[int]`: 次元数。例外時は `logger.warning` を出して `None` |

> 📝 **無名ベクトル（`VectorParams`）と名前付きベクトル（`dict`）の両方に対応する。**
> `_get_all_collections_dynamic()` が「embedding 次元と一致するコレクションだけを採る」
> 判定に使う。ここが `None` を返すコレクションは候補から外れる。

#### クラスメソッド: `clear_collections_cache`

**概要**: 有効コレクションのキャッシュをクリアする（テスト・再登録後用）。

```python
@classmethod
def clear_collections_cache(cls) -> None
```

| 項目 | 内容 |
|------|------|
| **Input** | なし |
| **Process** | クラス変数 `_VALID_COLLECTIONS_CACHE` を空にする |
| **Output** | `None` |

> 📝 **キャッシュがクラス単位である理由。** `RAGSearchTool` は**クエリ毎・リプラン毎に
> 再生成される**ため、インスタンス変数ではステップごとに Qdrant を re-scan してしまう。
> キーは `"<qdrant_url>@<embedding_dim>"`。コレクションを登録し直したときや
> テストの前後では、このメソッドで明示的に捨てる。

#### メソッド: `_embed_query_once`

**概要**: クエリの dense / sparse ベクトルを **1 回だけ**作って返す。

```python
def _embed_query_once(self, query: str, collections: List[str]) -> tuple
```

| 項目 | 内容 |
|------|------|
| **Input** | `query`、`collections`（横断するコレクション名の一覧） |
| **Process** | 1 個以下なら `(None, None)` を返して下位に任せる。そうでなければ `qdrant_client_wrapper.embed_query()` で dense を作る（失敗したら `(None, None)`）。続けて、`qdrant_client_wrapper.collection_has_sparse()` が真のコレクションが 1 つでもあれば `embed_sparse_query_unified()` で sparse を作る（失敗しても dense だけで続行） |
| **Output** | `tuple`: `(dense_vector, sparse_vector)`。作らなかった・作れなかった側は `None` |

> ⚠️ **同じクエリを何度も埋め込まない。**
> `search_rag_knowledge_base_structured` は `precomputed_*` を渡さないと
> **呼び出しごとにクエリを埋め込み直す**。全コレクションを順に舐めるループなので、
> 1 質問あたりコレクション数ぶんの Embedding API 呼び出しが発生していた。
> 実測（2026-08-17・7 コレクション）: `batchEmbedContents` ×7（同一クエリ）で**約 4 秒**。
> クエリベクトルはコレクションに依存しないので、結果は 7 回とも同じ。
> 外部 API（Gemini）なので待ち時間だけでなく**課金にも効く**。

> 📝 **失敗しても検索は止めない。** `None` を返せば下位が従来どおりコレクションごとに
> 埋め込む（＝この最適化が無い状態へ戻るだけ）。

> 📝 **使わない sparse は作らない**（2026-12-24〜）。sparse を持たないコレクションは dense だけで検索するので、
> 作っても捨てるだけになる。登録済みの 8 コレクションはどれも持たない。設定を読めないときは作る（従来どおり）。

#### メソッド: `_apply_excluded_collections`

**概要**: 汎用コーパスを横断検索から外す（**部分一致**）。

```python
def _apply_excluded_collections(
    self, candidates: List[str], protected: Optional[List[str]] = None
) -> List[str]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `candidates` | List[str] | - | 動的取得された横断候補 |
| `protected` | Optional[List[str]] | None | 除外リストに当たっても落とさないコレクション |

| 項目 | 内容 |
|------|------|
| **Input** | `candidates`、`protected`、`config.qdrant.excluded_collections` |
| **Process** | 除外リストが空なら素通し。各候補について、`protected` に含まれるか、除外キーワードのいずれも**含まない**なら残す。**全件除外になる場合はフィルタを適用しない**（警告ログ） |
| **Output** | `List[str]`: 絞り込み後の候補 |

> ⚠️ **なぜ許可リストでは足りないのか。**
> `allowed_collections` は業界プロファイル（gov/saas/ec）を指定したときにしか注入されない。
> 業界指定なしの「基本版」パイプラインでは空のままなので、Qdrant にあるコレクションが
> **全部**横断検索の対象になる。
>
> 汎用コーパス（Wikipedia / ニュース / Web クロール）は業務ナレッジではないのに、
> 話題の幅が広いぶん**どんな質問にも 0.5〜0.6 台で当たる**。
> 実測「明日の東京の天気は？」では `cc_news_2per_anthropic` 0.6658 /
> `fineweb_edu_ja_5per` 0.6058 / `wikipedia_ja_5per` 0.5375 が上位を占め、
> AI・インドネシア首都移転・著作権といった無関係文書が「社内ナレッジ」として
> reasoning プロンプトと出典一覧に載っていた。

> ⚠️ **明示指定は尊重する。** `collection` 引数や業界プロファイルの
> `allowed_collections` で名指しされたものは、除外リストに当たっても落とさない
> （呼び出し側が `protected` で渡す）。ここで落とすのは
> **動的取得された横断候補だけ**である。

> ⚠️ **メモリの推測は「明示指定」ではない。** `PlanStep.collection` には実行メモリが
> 学習した優先コレクションも入るため、ここでは区別が付かない。除外対象がメモリ経由で
> 復活しないよう、**Planner 側**（`_is_excluded` → `best_collection(exclude=...)`）で
> 先に落としている。

#### 静的メソッド: `_apply_allowed_collections`

**概要**: 許可リストで検索候補を絞る（業界プロファイル等の検索スコープ制限）。

```python
@staticmethod
def _apply_allowed_collections(candidates: List[str], allowed: List[str]) -> List[str]
```

| 項目 | 内容 |
|------|------|
| **Input** | `candidates`、`allowed`（許可キーワード列） |
| **Process** | `allowed` が空なら制限なし。**`allowed` の並び順**で外側ループを回し、`a == c or a in c`（部分一致）で候補を拾って `scoped` へ積む。1 つも一致しなければ**空の一覧を返す**（警告ログ。P-09・2026-12-21。以前は制限を外して全候補を返し、自治体のナレッジが無いと wikipedia で黙って答えていた） |
| **Output** | `List[str]`: 許可リスト順に並んだ候補 |

> 📝 **一致は `search_priority` と同じ部分一致（含有）。** 許可キーワード `"wikipedia_ja"` は
> 実コレクション `"wikipedia_ja_5per"` にも一致する。実環境のコレクション名はサフィックス付きが
> 多く、完全一致だとスコープ制限が意図せず素通りするため。

> ⚠️ **順序は `allowed` の並び順を優先する（P-03）。** `candidates` は汎用の
> `config.qdrant.search_priority`（既定で `wikipedia_ja` が先頭）順に並んでおり、
> そのまま絞り込むと業界プロファイルが指定した優先順位が無視される。
> 実測では gov で `[wikipedia_ja_5per, gov_laws, gov_faq]` の順になり、
> **正解のある `gov_faq` が最後に評価されていた**（プロファイル定義は
> `[gov_faq, gov_laws, wikipedia_ja]` と正しい順序を持っている）。
> 許可リストは「この業界で信頼できる順」に書かれた意図的な並びなので、そちらを尊重する。
> 同一の許可キーワードに複数候補が一致する場合は `candidates` 側の並び（＝`search_priority` 順）を保つ。

> 📝 **一致 0 件なら検索しない**（2026-12-21〜）。`execute()` は `scope_missing` つきの失敗を返し、GRACE-Support は
> `support_agent._scope_warning()` で「業界のナレッジが Qdrant にありません」と知らせる。

---

### 4.5 ReasoningTool クラス

収集した情報を統合して回答を生成する LLM 推論ツール。`grace/llm_compat.create_chat_client` 経由で Anthropic Claude（既定 `claude-sonnet-5-5`）を genai 互換インターフェースで呼び出します。

#### コンストラクタ: `__init__`

**概要**: 設定とモデル名を保持し、Anthropic 互換クライアントを生成する。

```python
def __init__(
    self,
    config: Optional[GraceConfig] = None,
    model_name: Optional[str] = None
)
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `config` | Optional[GraceConfig] | None | GRACE 設定（None なら `get_config()`） |
| `model_name` | Optional[str] | None | モデル名（None なら `config.llm.model`） |

| 項目 | 内容 |
|------|------|
| **Input** | `config: Optional[GraceConfig] = None`, `model_name: Optional[str] = None` |
| **Process** | 1. config / model_name を解決<br>2. `create_chat_client(config)` でクライアント生成 |
| **Output** | `ReasoningTool` インスタンス |

**戻り値例**:
```python
ReasoningTool(config=<GraceConfig>, model_name=None)  # None → resolve_heavy_model(config)（heavy_model 未設定なら llm.model＝既定 claude-sonnet-5-5）
```

```python
# 使用例
tool = ReasoningTool()
print(tool.model_name)
# claude-sonnet-5-5
```

#### メソッド: `execute`

**概要**: クエリ・コンテキスト・参照ソースからプロンプトを構築し、Claude で回答を生成する。

```python
def execute(
    self,
    query: str,
    context: Optional[str] = None,
    sources: Optional[List[Dict]] = None,
    **kwargs
) -> ToolResult
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `query` | str | - | 元のクエリ |
| `context` | Optional[str] | None | 追加コンテキスト |
| `sources` | Optional[List[Dict]] | None | 参照ソース（RAG 検索結果など） |
| `**kwargs` | Any | - | 追加引数 |

| 項目 | 内容 |
|------|------|
| **Input** | `query: str`, `context: Optional[str] = None`, `sources: Optional[List[Dict]] = None` |
| **Process** | 1. `_build_prompt()` でプロンプト構築<br>2. `_generate()`（互換層 → Anthropic）で生成<br>3. `_rewrite_if_amounts_conflict()`: 式と合計が食い違っていれば 1 回だけ書き直す（トークン使用量は 2 回分の合計）<br>4. 失敗時は `success=False` を返す |
| **Output** | `ToolResult`: 生成された回答文字列（成功時） |

**戻り値例**:
```python
ToolResult(
    success=True,
    output="社内ナレッジ（faq.csv）によると、退職手続きは...",
    confidence_factors={
        "has_sources": True,
        "source_count": 2,
        "answer_length": 312,
        "token_usage": {"input_tokens": 850, "output_tokens": 210}
    },
    execution_time_ms=1840
)
```

```python
# 使用例
tool = ReasoningTool()
result = tool.execute(query="退職手続きは？", sources=rag_results)
print(result.output)
```

#### メソッド: `_generate`

**概要**: LLM を 1 回呼び、回答とトークン使用量を返す（`execute` が、最初の回答と書き直しの 2 か所で使う）。

```python
def _generate(self, prompt: str) -> tuple[str, Dict[str, int]]
```

| 項目 | 内容 |
|------|------|
| **Input** | `prompt: str` |
| **Process** | 1. `client.models.generate_content()` を `llm.temperature` / `max_tokens` / `reasoning_effort` で呼ぶ<br>2. `usage_metadata` からトークン数を取り出す |
| **Output** | `tuple[str, Dict[str, int]]`: 回答と `{"input_tokens", "output_tokens"}`（取れなければ空の dict） |

**戻り値例**:
```python
("送料は全国一律550円です。", {"input_tokens": 1530, "output_tokens": 432})
```

#### メソッド: `_rewrite_if_amounts_conflict`

**概要**: 回答の中で式と合計が食い違っていたら、**1 回だけ**書き直させる。

```python
def _rewrite_if_amounts_conflict(
    self, prompt: str, answer: str, query: str, sources: Optional[List[Dict]]
) -> tuple[str, Dict[str, int]]
```

| 項目 | 内容 |
|------|------|
| **Input** | `prompt`（最初の回答に使ったもの）、`answer`、`query`、`sources` |
| **Process** | 1. `find_amount_conflicts()` で食い違いを探す（質問と参照情報も渡す）。無ければ何もしない<br>2. 元のプロンプトの後ろに、前の回答と食い違いの内容を付けて `_generate()` を呼ぶ<br>3. 書き直した回答に食い違いが無ければ採用する。まだ残る・空・呼び出しの失敗なら**元の回答のまま**にする |
| **Output** | `tuple[str, Dict[str, int]]`: 使う回答と、書き直しで増えたトークン数（書き直さなければ空の dict） |

> ⚠️ **なぜ要るのか（実測の不具合・2026-12-19）。** 「4000 円の品物を代金引換で沖縄へ。品物代のほかに、
> 全部でいくら？」（正解 1,760 円）に、「結論：合計は 5,210円」と書き始め、途中で「冒頭の合計に誤りがありました。
> 正しい合計は 5,760円」と訂正した回答が、そのまま表示された。根拠検証は冒頭の金額を `contradicted` と見抜いていたが、
> 支持率 0.889 のため回答ゲートは注意書きを付けるだけだった。
> 主な対策は構成ルール 2（式を先に書かせる。§5.4）で、こちらは守られなかったときの備えである。

> 📝 書き直しても食い違うときは元の回答が出て、従来どおり根拠検証と回答ゲートが注意書きを付ける。

> 📊 **実測（2026-12-22・AI 代 $0.38）**: 構成ルール 2 の**最初の文面**（「金額などの計算が要るときは、式を先に書く」）で、
> 上の質問を 10 回流し、計算の間違いは 0 回。うち 1 回は、品物代込みの「合計は 5,760円」を強調していて紛らわしかった。
> 一方、ほかの 9 問のうち 2 問で、決まりの内容や前置きが回答の冒頭に漏れた（hop-09・hop-07）。そのため §5.4 の**今の文面**
> （合計の金額を答えるときだけに絞る）に直した。⚠️ **今の文面はまだ測っていない。** 書き直しも、測定中に食い違いが
> 出なかったため、本物の LLM では動いておらず、スタブのテストでだけ確かめている。

#### クラスメソッド: `_now_text`

**概要**: プロンプトへ埋める現在日時の文字列を作る。

```python
@classmethod
def _now_text(cls, now: Optional[datetime] = None) -> str
```

| 項目 | 内容 |
|------|------|
| **Input** | `now`（省略時は `datetime.now()`。テストから固定時刻を渡せる） |
| **Process** | `now` と `now + timedelta(days=1)` を、`_WEEKDAYS_JA`（`("月","火","水","木","金","土","日")`）で曜日つきに整形し、相対表現の読み替え指示を添える |
| **Output** | `str`: 「今日は…／「明日」は…／相対的な日付表現は上記を基準に読み替えてください」の 3 行 |

> ⚠️ **今日と明日を両方渡す。** 「明日」を LLM に計算させると誤る
> （**月末・年末をまたぐケースで特に**）ため、こちらで計算して渡す。
> 曜日を日本語で出すのは「今週の金曜」等を解決させるため。

**戻り値例**:
```
今日は 2026年09月04日（金曜日）22:38 です。
「明日」は 2026年09月05日（土曜日）を指します。
質問に「明日」「今週」「先月」などの相対的な日付表現が含まれる場合は、上記を基準に具体的な日付へ読み替えて参照情報を解釈してください。
```

#### クラスメソッド: `_source_origin`

**概要**: 情報源が**社内ナレッジか Web か**を判定する。

```python
@classmethod
def _source_origin(cls, source: Dict) -> str
```

| 項目 | 内容 |
|------|------|
| **Input** | `source`: 検索結果 1 件（`collection` と `payload` を持つ dict） |
| **Process** | **2 段構え**。① `collection == "web_search"` なら Web ② `payload.source` が `http://` / `https://` で始まるなら Web ③ どちらでもなければ社内 |
| **Output** | `str`: `_ORIGIN_INTERNAL`（`"社内"`）または `_ORIGIN_WEB`（`"Web"`）。回答規則 3 がこの語をそのまま使う |

> ⚠️ **なぜ要るのか（実測の不具合）。**
> 回答規則が種別を問わず「社内ナレッジ（出典ファイル名）によると…」を指示していたため、
> LLM は指示どおり **Web の内容にもこの形式を当てはめた**。実測（「明日の東京の天気は？」）:
>
> ```
> Yahoo!天気によると、…確認できる情報源があります（社内ナレッジ（web_search））。
> ```
>
> Yahoo!天気は社内ナレッジではない。**外部 Web の内容を社内の裏付けとして提示する**のは、
> 根拠の信頼性を売りにするこのシステムで最も避けたい壊れ方であり、
> **groundedness でも回答ゲートでも検出できない**（述べている内容自体は情報源に忠実なので
> 支持率は下がらない）。

> 📝 **判定が 2 段なのは経路によって `collection` が落ちるから。** 本来の印は
> `collection == "web_search"` だが、それが無い経路のために URL 形式でも判定する
> （`gates._collect_citations` と同じ規則）。

#### メソッド: `_build_prompt`

**概要**: システム指示・参照情報・補足コンテキスト・質問・回答ルールを連結した推論用プロンプトを構築する。

```python
def _build_prompt(
    self,
    query: str,
    context: Optional[str],
    sources: Optional[List[Dict]]
) -> str
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `query` | str | - | ユーザーの質問 |
| `context` | Optional[str] | - | 補足コンテキスト |
| `sources` | Optional[List[Dict]] | - | 参照情報（payload に question/answer/content/source） |

| 項目 | 内容 |
|------|------|
| **Input** | `query: str`, `context: Optional[str]`, `sources: Optional[List[Dict]]` |
| **Process** | 1. システム指示を追加<br>2. ソースを「情報源 i」として列挙（社内は信頼度・コレクション・Q/A・出典。Web は `検索順位のスコア: x。内容の確かさを表す値ではない` とタイトル・本文・出典）<br>3. 補足コンテキストを追加<br>4. 質問と回答ルール（正確性・出典明示・捏造禁止など）を追加 |
| **Output** | `str`: 構築済みプロンプト |

**戻り値例**:
```python
"あなたは社内ドキュメント検索システムと連携した...\n### 【参照情報】\n--- 情報源 1 ..."
```

```python
# 使用例
tool = ReasoningTool()
prompt = tool._build_prompt("退職手続きは？", None, rag_results)
print(prompt[:30])
```

#### 関数: `find_amount_conflicts`（`ReasoningTool` と評価が使う）

**概要**: 回答の中の「足し算の式」と「合計◯円」の食い違いを、LLM を使わずに見つける。

```python
def find_amount_conflicts(answer: Optional[str], question: str = "", sources_text: str = "") -> List[str]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `answer` | Optional[str] | - | 回答の文章（Markdown のまま） |
| `question` | str | `""` | 質問の文章。ここに出る金額と、**式の結果にその金額を足した額**（「品物代と合わせたお支払い総額は…」）は、「合計」として書かれていても正しいとみなす |
| `sources_text` | str | `""` | 参照情報の文章。ここに出る金額は、条件などを写したものとみなす |

| 項目 | 内容 |
|------|------|
| **Input** | `answer: Optional[str]`, `question: str = ""`, `sources_text: str = ""` |
| **Process** | 1. 全角・半角と強調記号をそろえる<br>2. **式**: `A円 + B円 = C円` の足し算が合っているか<br>3. **合計**: 足し算の式があるとき、「合計・総額・総計 ◯円」が、式の結果・式の項・質問や参照情報の金額・「式の結果＋質問の金額」のどれかと同じか（「5,000円以上」などの条件は対象外）<br>4. **訂正**: 「誤りがありました」のように、回答の中で自分の間違いを訂正していないか（式があるときだけ） |
| **Output** | `List[str]`: 食い違いの説明。無ければ `[]` |

| 見つけられないもの | 理由 |
|---|---|
| 式そのものの足し忘れ（送料を入れていない式） | 式と合計は合っているため。構成ルール 2 と根拠検証が受け持つ |
| 掛け算・引き算・％・「万円」の入った式の計算間違い | 誤って引っかけないよう、足し算だけの円の式に絞っている |
| 式の無い回答の金額の間違い | 比べる相手が無いため |

**戻り値例**:
```python
["「合計は 5,210円」が、式の結果（1,430円、5,760円）と合いません", "回答の中で、書いた内容を訂正しています"]
```

```python
# 使用例（LLM は呼ばない）
from grace.tools import find_amount_conflicts

print(find_amount_conflicts("合計は 5,210円です。\n550円 + 880円 + 330円 = 1,760円"))
# ['「合計は 5,210円」が、式の結果（1,760円）と合いません']
print(find_amount_conflicts("550円 + 880円 + 330円 = 1,760円。合計は 1,760円です。"))
# []
```

---

### 4.6 AskUserTool クラス

ユーザーに追加情報や確認を求める HITL ツール。クラス属性 `FUNCTION_DECLARATION` に Function Calling 用の関数定義（`ask_user_for_clarification`）を持ちます。

#### メソッド: `execute`

**概要**: 質問情報を `ToolResult` として返す（実際の UI 連携は Executor が担当）。

```python
def execute(
    self,
    question: str,
    reason: str,
    urgency: str = "blocking",
    options: Optional[List[str]] = None,
    **kwargs
) -> ToolResult
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `question` | str | - | ユーザーへの質問 |
| `reason` | str | - | 質問の理由 |
| `urgency` | str | "blocking" | 緊急度（blocking / optional） |
| `options` | Optional[List[str]] | None | 選択肢リスト |
| `**kwargs` | Any | - | 追加引数 |

| 項目 | 内容 |
|------|------|
| **Input** | `question: str`, `reason: str`, `urgency: str = "blocking"`, `options: Optional[List[str]] = None` |
| **Process** | 1. 質問内容をログ出力<br>2. 質問情報を dict にまとめ `awaiting_response=True` を付与 |
| **Output** | `ToolResult`: 質問情報 dict（`success=True`） |

**戻り値例**:
```python
ToolResult(
    success=True,
    output={
        "question": "対象の年度はいつですか？",
        "reason": "複数年度の情報が存在するため",
        "urgency": "blocking",
        "options": ["2024年度", "2025年度"],
        "awaiting_response": True
    },
    confidence_factors={"requires_user_input": True, "urgency": "blocking"}
)
```

```python
# 使用例
tool = AskUserTool()
result = tool.execute(question="対象年度は？", reason="複数年度あり", urgency="blocking")
print(result.output["awaiting_response"])
# True
```

---

### 4.7 WebSearchTool クラス

Web 検索で最新情報を取得するツール。SerpAPI / DuckDuckGo / Google CSE のバックエンドを設定で切り替え、結果を rag_search 互換フォーマットに変換します。

#### コンストラクタ: `__init__`

**概要**: 設定からバックエンド・件数・言語・タイムアウトを読み込む。

```python
def __init__(self, config: Optional[GraceConfig] = None)
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `config` | Optional[GraceConfig] | None | GRACE 設定（None なら `get_config()`） |

| 項目 | 内容 |
|------|------|
| **Input** | `config: Optional[GraceConfig] = None` |
| **Process** | `config.web_search` から `backend` / `num_results` / `language` / `timeout` を取得。`injection_hits`（除いた結果の記録）を空にする |
| **Output** | `WebSearchTool` インスタンス |

**戻り値例**:
```python
WebSearchTool(config=<GraceConfig>)  # backend="serpapi", num_results=5
```

```python
# 使用例
tool = WebSearchTool()
print(tool.backend)
# serpapi
```

#### メソッド: `execute`

**概要**: 設定バックエンドで Web 検索を実行し、rag_search 互換形式に変換して返す。

```python
def execute(
    self,
    query: str,
    num_results: Optional[int] = None,
    language: Optional[str] = None,
    **kwargs
) -> ToolResult
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `query` | str | - | 検索クエリ |
| `num_results` | Optional[int] | None | 取得件数（None なら config 値） |
| `language` | Optional[str] | None | 検索言語（None なら config 値） |
| `**kwargs` | Any | - | 追加引数 |

| 項目 | 内容 |
|------|------|
| **Input** | `query: str`, `num_results: Optional[int] = None`, `language: Optional[str] = None` |
| **Process** | 1. 試行順を `[backend]`（＋ `fallback_backend` が別なら追加）で組む<br>2. `_search_with_backend()` で順に検索。例外/0 件なら次のバックエンドへ<br>3. すべて失敗し例外が残っていれば再送出<br>4. `_parse_to_rag_format()` で rag_search 互換に変換（内部で `_prefer_domains()` も適用）<br>5. `split_injected()` で、AI への命令のような文がある結果を除き、見つけた内容を `injection_hits` に残す（[`untrusted.md`](./untrusted.md)）<br>6. 結果が空なら `success=False`（`confidence_factors` は `result_count=0` と `search_engine` のみ）<br>7. `_calculate_confidence_factors()` でスコア統計を算出 |
| **Output** | `ToolResult`: rag_search 互換の検索結果リスト |

**戻り値例**:
```python
ToolResult(
    success=True,
    output=[
        {"score": 1.0, "payload": {"answer": "...", "source": "https://...", "title": "..."}, "collection": "web_search"}
    ],
    confidence_factors={
        "result_count": 5, "avg_score": 0.8,
        "max_score": 1.0, "min_score": 0.6, "score_variance": 0.02,   # ← 正準キー
        "top_score": 1.0, "score_spread": 0.4,                        # ← 旧ログ互換
        "search_engine": "serpapi",
    },
    execution_time_ms=920
)
```

```python
# 使用例
tool = WebSearchTool()
result = tool.execute(query="2026年 日本の祝日")
print(result.confidence_factors["search_engine"])
# serpapi
```

#### メソッド: `_prefer_domains`（W-1）

**概要**: 優先ドメインの結果を**加点して上位へ並べ替える**。**除外はしない。**

```python
def _prefer_domains(self, formatted: list) -> list
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `formatted` | list | - | `_parse_to_rag_format` の出力（RAG 互換 dict のリスト） |

| 項目 | 内容 |
|------|------|
| **Input** | `formatted`、`config.web_search.preferred_domains` / `preferred_domain_boost` |
| **Process** | 1. 優先ドメインを正規化（`strip` / 小文字化 / 先頭 `.` 除去）。**空なら何もせず返す**<br>2. 各結果の `payload.source` から `_url_host()` でホストを取り出す<br>3. `host == d` または `host.endswith("." + d)` で**接尾辞一致**を判定し `preferred_domain` を立てる<br>4. 一致した結果の `score` に `boost` を足す（上限 1.0・小数 2 桁）<br>5. 「一致 → スコア」の順で**安定ソート**（同条件なら元の検索順位を保つ） |
| **Output** | `list`: 並べ替え済みの結果（**件数は変わらない**） |

> ⚠️ **絞り込みではなく順位付けである理由。** 検索スコープ（`VerticalProfile.collections`）が
> 効くのは内部 RAG だけで、Web 検索にはドメインの概念がありません。`gov` プロファイルで
> 一般の天気サイトが引用に載る取り違えが実測で確認されています。ただし取得側を
> 「一致したものだけ」に絞ると、**優先ドメインに情報が無い質問で結果が 0 件**になり、
> 情報なし回答 → ④' の誤エスカレへ連鎖します。順位だけを変えるので、
> 最悪でも「並び順が変わるだけ」で情報量は減りません。

> 📝 **スコア加点だけで並べ替えない理由**: スコアが 1.0 で頭打ちになると一致・非一致の
> 区別がつかなくなるため、`preferred_domain` フラグを第 1 キーにしています。

**戻り値例**:
```python
[{"score": 0.95, "preferred_domain": True,  "payload": {"source": "https://www.city.example.lg.jp/..."}},
 {"score": 0.90, "preferred_domain": False, "payload": {"source": "https://tenki.example.com/..."}}]
```

```python
# 使用例（gov プロファイル適用時）
config.web_search.preferred_domains = ["go.jp", "lg.jp"]
# → 公的機関のページが上位へ。非一致の結果も残る
```

#### メソッド: `_search_with_backend`

**概要**: バックエンド名から実際の検索メソッドへ振り分ける。

```python
def _search_with_backend(self, backend: str, query: str,
                         num_results: int, language: str) -> list
```

| 項目 | 内容 |
|------|------|
| **Input** | `backend`（`"duckduckgo"` / `"google_cse"` / `"serpapi"`）、`query`、`num_results`、`language` |
| **Process** | 文字列一致で `_search_ddg` / `_search_google` / `_search_serpapi` を呼ぶ。**未知の値は `ValueError`** |
| **Output** | `list`: バックエンド生の結果（項目名はバックエンドごとに異なる） |

#### メソッド: `_search_ddg`

**概要**: DDGS メタ検索。**主バックエンドが落ちたときの受け皿**（API キー不要）。

```python
def _search_ddg(self, query: str, num_results: int, language: str) -> list
```

| 項目 | 内容 |
|------|------|
| **Input** | `query`、`num_results`、`language`（`"ja"` → region `jp-jp`、それ以外 → `wt-wt`） |
| **Process** | `from ddgs import DDGS` を試し、`ImportError` なら旧名 `duckduckgo_search` へ落ちる。`DDGS(timeout=self.timeout)` で `text()` を呼ぶ |
| **Output** | `list`（要素は `title` / `href` / `body` を持つ dict） |

> ⚠️ **パッケージは `duckduckgo_search` から `ddgs` へ改名されている。**
> 旧名は 8.1.1 が最終リリースで更新が止まっており、実測 2026-08-29 では
> HTTP 200 を受け取りながら **0 件**しか解析できていなかった
> （＝SerpAPI が 500 で落ちたときの受け皿が、実は機能していなかった）。
> 戻り値のキーは同じなので `_parse_to_rag_format` 側は変更不要。

> 📝 **0 件は「見つからなかった」とは限らない。** ライブラリが解析に失敗しても 0 件になる。
> 下流では「情報なし」→ 誤エスカレにつながるため、0 件のときは
> パッケージ名つきで `logger.warning` を出して見えるようにしてある。

#### メソッド: `_search_google`

**概要**: Google Custom Search Engine バックエンド（**新規受付停止**）。

```python
def _search_google(self, query: str, num_results: int, language: str) -> list
```

| 項目 | 内容 |
|------|------|
| **Input** | `query`、`num_results`、`language` |
| **Process** | 鍵は **環境変数優先**（`GOOGLE_CSE_API_KEY` / `GOOGLE_CSE_ENGINE_ID` → 無ければ `config.web_search.*`）。どちらか欠けると `ValueError`。`https://www.googleapis.com/customsearch/v1` へ GET し `raise_for_status()` |
| **Output** | `list`: レスポンス JSON の `items`（無ければ `[]`） |

> 📝 **リトライしない。** リトライ付きなのは `_search_serpapi` だけ。

#### メソッド: `_search_serpapi`

**概要**: SerpAPI バックエンド（既定）。**設定可能なリトライ付き。**

```python
def _search_serpapi(self, query: str, num_results: int, language: str) -> list
```

| 項目 | 内容 |
|------|------|
| **Input** | `query`、`num_results`、`language`（`"ja"` → `gl=jp`、それ以外 → `gl=us`） |
| **Process** | 鍵は `SERPAPI_KEY` 環境変数優先（無ければ `config.web_search.serpapi_api_key`）。欠けると `ValueError`。`max_retries` 回まで GET を試み、**Timeout / ConnectionError / 5xx はリトライ対象**、**4xx は即時送出**。待機は `retry_backoff_seconds × 試行回数`（線形） |
| **Output** | `list`: レスポンス JSON の `organic_results`（無ければ `[]`） |

> ⚠️ **失敗時は本文もログに残す。** SerpAPI はエラー時も本文に理由を返す（`{"error": "..."}`）。
> `raise_for_status()` はステータス行しか持たないため、本文を捨てると
> 「500 Server Error」としか分からないログになる（実測 2026-08-29: 3 回連続の 500 で、
> 一時障害なのかパラメータの問題なのか切り分けできなかった）。
> 現在は本文の先頭 300 文字を `_mask_secret()` でマスクしてから出す。

> ⚠️ **HTTPError を握り直してから投げる。** 元の例外はメッセージに URL を含み、
> クエリパラメータの API キーが上位のログ（`exc_info=True`）へ**平文で流れる**。
> `_mask_secret()` を通した新しい `HTTPError` を `from None` で投げ、元の連鎖ごと断ち切っている。

#### メソッド: `_parse_to_rag_format`

**概要**: バックエンド生の結果を rag_search 互換の dict リストへ変換する。

```python
def _parse_to_rag_format(self, raw_results: list, num_results: int,
                         backend: Optional[str] = None) -> list
```

| 項目 | 内容 |
|------|------|
| **Input** | `raw_results`、`num_results`、`backend`（フォールバック時に**実際に使った**バックエンド。省略時は主バックエンド） |
| **Process** | 1. **検索順位ベースの正規化スコア** `round(1.0 - (i / max(num_results,1)) * 0.5, 2)` を付ける（1 位 = 1.0、最下位 = 0.5）<br>2. `duckduckgo` は `body` / `href` / `title`、`serpapi` と `google_cse` は `snippet` / `link` / `title` から拾う<br>3. 各文字列に `_unescape_json_escapes()` を適用<br>4. `collection` は固定で `"web_search"`<br>5. 最後に **`_prefer_domains()` を通してから返す** |
| **Output** | `list`: `{"score", "payload": {"question", "answer", "content", "source", "title"}, "collection"}` |

> ⚠️ **スコアは検索エンジンの関連度ではなく「順位の言い換え」である。**
> 内部 RAG のコサイン類似度とは意味が違うので、両者のスコアを同じ尺度で比べない。

> 📝 `backend` 引数がある理由は**フォールバックしたとき**。項目名がバックエンドごとに
> 違うため、`self.backend`（主）ではなく実際に結果を返した方を渡す必要がある。

#### メソッド: `_calculate_confidence_factors`

**概要**: スコア列から Confidence 用の統計を作る。

```python
def _calculate_confidence_factors(self, scores: list,
                                  backend: Optional[str] = None) -> dict
```

| 項目 | 内容 |
|------|------|
| **Input** | `scores`（`_parse_to_rag_format` の各 `score`）、`backend` |
| **Process** | 空なら既定値の dict を返す。そうでなければ平均・分散・最大・最小を計算 |
| **Output** | `dict`: `result_count` / `avg_score` / `max_score` / `min_score` / `score_variance` / `top_score` / `score_spread` / `search_engine` |

> ⚠️ **正準キー（`max_score` / `score_variance`）を必ず含める。**
> Executor は `search_max_score` を `factors["max_score"]` から、
> `search_score_variance` を `factors["score_variance"]` から読む。
> ここが `top_score` / `score_spread` **だけ**だと**例外にならず黙って既定値へ落ちる**ため、
> 最高スコアが平均に潰れ、ばらつきは常に最悪値（1.0）になる。
> `RAGSearchTool` は正準名を返していたので **Web だけが壊れていた**。
> `top_score` / `score_spread` は既存ログとの互換のために併存させている。

**戻り値例**:
```python
# scores = [1.0, 0.9, 0.8, 0.7, 0.6]
{"result_count": 5, "avg_score": 0.8,
 "max_score": 1.0, "min_score": 0.6, "score_variance": 0.02,
 "top_score": 1.0, "score_spread": 0.4, "search_engine": "serpapi"}
```

---

### 4.8 CodeExecuteTool クラス（opt-in）

Python コードを**サンドボックスで実行**し標準出力を返すツール（P2）。

> ⚠️ **既定では有効になっていない。** `tools.enabled` に `"code_execute"` を
> 明示的に足したときだけ `ToolRegistry._register_default_tools()` が登録する。

**サンドボックスの構成（best-effort）**

| 層 | 内容 |
|---|---|
| プロセス分離 | 別プロセスで実行（`python -I -S`＝isolated mode ＋ `site` 無効） |
| resource 制限 | CPU 時間 / アドレス空間 / 生成ファイルサイズ（**POSIX のみ**） |
| 環境の最小化 | 環境変数は `PATH` / `PYTHONIOENCODING` / `LC_ALL` / `HOME` のみ。`stdin` は `DEVNULL`。一時ディレクトリで実行 |
| 実時間タイムアウト | `timeout=cpu + 1` 秒で強制終了 |
| 静的検査 | AST レベルで危険な import / 属性 / 関数呼び出しを拒否（多層防御） |

> ⚠️ **これは利便性のための隔離であり、決定的な攻撃者に対するセキュリティ境界ではない。**
> 信頼できないコードにはコンテナ / gVisor 等の**外部境界を併用**すること。

#### コンストラクタ: `__init__`

```python
def __init__(self, config: Optional[GraceConfig] = None)
```

| 項目 | 内容 |
|------|------|
| **Input** | `config`（None なら `get_config()`） |
| **Process** | `self.cfg = config.code_execute` を保持するだけ |
| **Output** | `CodeExecuteTool` インスタンス |

#### メソッド: `_static_check`

**概要**: AST で構文検証し、禁止 import / 危険な属性・関数呼び出しを拒否する。

```python
def _static_check(self, code: str) -> tuple[bool, Optional[str]]
```

| 項目 | 内容 |
|------|------|
| **Input** | `code`: 実行しようとしている Python ソース |
| **Process** | `ast.parse()`（失敗なら `SyntaxError` を理由に拒否）。`ast.walk` で全ノードを見て ① `Import` / `ImportFrom` のトップレベル名が `cfg.denied_imports` にあれば拒否 ② `Attribute` の属性名が危険集合（`system` / `popen` / `exec` / `execv` / `execve` / `spawn` / `spawnv` / `fork` / `remove` / `rmdir` / `unlink`）なら拒否 ③ `Call` の関数名が `eval` / `exec` / `compile` / `__import__` なら拒否 |
| **Output** | `tuple[bool, Optional[str]]`: `(True, None)` または `(False, 理由)` |

**戻り値例**:
```python
(False, "禁止された import: socket")
(False, "禁止された属性アクセス: .system")
(False, "禁止された関数呼び出し: eval()")
```

> 📝 **属性名だけを見るので `os.system` も `foo.system` も等しく拒否される。**
> 変数の型を追わない代わりに取りこぼしが無い側に倒してある（多層防御の 1 枚目であり、
> これ単体で守り切る設計ではない）。

#### 静的メソッド: `_apply_limits`

**概要**: 子プロセスで `resource` 制限を適用する（**POSIX のみ・best-effort**）。

```python
@staticmethod
def _apply_limits(cpu_seconds: int, mem_bytes: int)
```

| 項目 | 内容 |
|------|------|
| **Input** | `cpu_seconds`、`mem_bytes` |
| **Process** | 内部の `_safe_setrlimit()` で各制限を**個別に** try/except しながら設定する。① `RLIMIT_CPU`（秒）② `RLIMIT_AS`（**`sys.platform != "darwin"` のときだけ**）③ `RLIMIT_FSIZE`（1MB 固定） |
| **Output** | `None`（`subprocess.run(preexec_fn=...)` から呼ばれる） |

> ⚠️ **`preexec_fn` 内で例外を投げてはいけない。** 投げるとサブプロセス生成そのものが
> `"Exception occurred in preexec_fn."` で失敗する。だから各制限を個別に
> `try/except (ValueError, OSError, AttributeError)` で保護し、そのプラットフォームで
> 未対応でも**他の制限は適用を続ける**。

> ⚠️ **macOS では `RLIMIT_AS` を設定しない。** Darwin では設定すると Python 子プロセスの
> 起動（mmap 予約）が阻害される／そもそも設定できないことがある。
> メモリ制限は best-effort で諦め、**CPU 時間**を主要ガードとする
> （無限ループを確実に止められるのはこちら）。

#### メソッド: `execute`

**概要**: 静的検査 → サンドボックス実行 → 標準出力を返す。

```python
def execute(self, code: Optional[str] = None, query: Optional[str] = None,
            **kwargs) -> ToolResult
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `code` | Optional[str] | None | 実行する Python コード |
| `query` | Optional[str] | None | `code` 未指定時のフォールバック（`code or query`） |

| 項目 | 内容 |
|------|------|
| **Input** | `code` または `query` |
| **Process** | 1. 空・非文字列なら即エラー<br>2. `_static_check()` で拒否されたら `confidence_factors={"rejected": True}` で返す<br>3. `cpu = max(1, cfg.timeout_seconds)` / `mem_bytes = max(64, cfg.max_memory_mb) * 1024 * 1024`<br>4. 一時ディレクトリに `snippet.py` を書き、`[sys.executable, "-I", "-S", script]` を `cwd=td` / 最小 env / `stdin=DEVNULL` / `timeout=cpu + 1` / POSIX なら `preexec_fn=_apply_limits` で実行<br>5. stdout・stderr を `cfg.max_output_chars` で切り詰め、`returncode == 0` を成否とする |
| **Output** | `ToolResult`: 成功時は stdout（空なら `"(出力なし)"`）、失敗時は stdout ＋ `[stderr]` ブロック |

**戻り値例**:
```python
# 成功
ToolResult(success=True, output="42\n", execution_time_ms=120,
           confidence_factors={"returncode": 0, "stdout_len": 3, "timed_out": False})

# タイムアウト
ToolResult(success=False, output=None, error="実行がタイムアウトしました（5s）",
           confidence_factors={"timed_out": True})

# 静的検査で拒否
ToolResult(success=False, output=None, error="禁止された import: socket",
           confidence_factors={"rejected": True})
```

```python
# 使用例（tools.enabled に "code_execute" を足したうえで）
registry = create_tool_registry(config)
result = registry.execute("code_execute", code="print(sum(range(10)))")
print(result.output)
# 45
```

---

### 4.9 ToolRegistry クラス

ツールを名前で登録・取得・実行するレジストリ。設定の `tools.enabled` に基づきデフォルトツールを自動登録します。

#### コンストラクタ: `__init__`

**概要**: 設定を保持し、有効ツールを登録する。

```python
def __init__(self, config: Optional[GraceConfig] = None)
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `config` | Optional[GraceConfig] | None | GRACE 設定（None なら `get_config()`） |

| 項目 | 内容 |
|------|------|
| **Input** | `config: Optional[GraceConfig] = None` |
| **Process** | 1. config を解決<br>2. `_register_default_tools()` で `tools.enabled` に含まれるツールを登録 |
| **Output** | `ToolRegistry` インスタンス |

**戻り値例**:
```python
ToolRegistry(config=<GraceConfig>)  # rag_search, web_search, reasoning, ask_user を登録
```

```python
# 使用例
registry = ToolRegistry()
print(registry.list_tools())
# ['rag_search', 'web_search', 'reasoning', 'ask_user']
```

#### メソッド: `execute`

**概要**: 名前指定でツールを取得し、`execute()` を呼び出す。

```python
def execute(self, name: str, **kwargs) -> ToolResult
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `name` | str | - | 実行するツール名 |
| `**kwargs` | Any | - | ツールへ渡す引数 |

| 項目 | 内容 |
|------|------|
| **Input** | `name: str`, `**kwargs` |
| **Process** | 1. `get(name)` でツール取得<br>2. 未登録なら `success=False`<br>3. 登録済みなら `tool.execute(**kwargs)` を呼ぶ |
| **Output** | `ToolResult` |

**戻り値例**:
```python
ToolResult(success=True, output=[...], confidence_factors={...})
```

```python
# 使用例
registry = ToolRegistry()
result = registry.execute("rag_search", query="退職手続きについて")
print(result.success)
```

---

### 4.10 ファクトリ関数

#### `create_tool_registry`

**概要**: `ToolRegistry` インスタンスを生成するファクトリ関数。

```python
def create_tool_registry(config: Optional[GraceConfig] = None) -> ToolRegistry
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `config` | Optional[GraceConfig] | None | GRACE 設定（None なら `get_config()`） |

| 項目 | 内容 |
|------|------|
| **Input** | `config: Optional[GraceConfig] = None` |
| **Process** | `ToolRegistry(config=config)` を生成して返す |
| **Output** | `ToolRegistry` インスタンス |

**戻り値例**:
```python
ToolRegistry(config=<GraceConfig>)
```

```python
# 使用例
registry = create_tool_registry()
result = registry.execute("reasoning", query="...", sources=[...])
```

---

## 5. 設定・定数

ツール群は `GraceConfig`（`grace/config.py`）の各セクションを参照します。

### 5.1 ツール関連設定

| 設定キー | デフォルト値 | 説明 |
|---------|-------------|------|
| `tools.enabled` | `["rag_search", "web_search", "reasoning", "ask_user"]` | レジストリが自動登録するツール。**`code_execute` は既定に含まれない**（opt-in） |
| `tools.disabled` | `[]` | 恒久的に禁止するツール |
| `llm.provider` | `"anthropic"` | LLM プロバイダー |
| `llm.model` | `"claude-sonnet-5-5"` | ReasoningTool が使用するモデル |
| `llm.temperature` | `0.7` | 生成温度 |
| `llm.reasoning_effort` | `"low"` | 回答生成の思考の深さ（思考を無効化できないモデルだけ） |
| `llm.max_tokens` | `4096` | 最大出力トークン |
| `qdrant.url` | `"http://localhost:6333"` | Qdrant 接続先 |
| `qdrant.search_priority` | `["wikipedia_ja", "livedoor", "cc_news", "japanese_text"]` | コレクション探索の優先順位 |
| `web_search.backend` | `"serpapi"` | Web 検索バックエンド（serpapi / duckduckgo / google_cse） |
| `web_search.num_results` | `5` | 取得件数 |
| `web_search.language` | `"ja"` | 検索言語 |
| `web_search.timeout` | `30` | リクエストタイムアウト（秒） |

#### `WebSearchConfig` 全フィールド（`grace/config.py`）

| フィールド | 型 | 既定 | 説明 |
|---|---|---|---|
| `backend` | `str` | `"serpapi"` | 主バックエンド（`duckduckgo` / `google_cse` / `serpapi`） |
| `num_results` | `int` | `5` | 取得件数 |
| `language` | `str` | `"ja"` | 検索言語（`_search_ddg` の region、`_search_serpapi` の `gl` に反映） |
| `timeout` | `int` | `30` | 1 リクエストのタイムアウト（秒） |
| `max_retries` | `int` | `3` | `_search_serpapi` の**試行総数**（リトライ回数ではない） |
| `retry_backoff_seconds` | `float` | `2.0` | 待機 = この値 × 試行回数（線形バックオフ） |
| `fallback_backend` | `str` | `"duckduckgo"` | 主バックエンドが失敗/0 件のとき **1 度だけ**試す代替（`""` で無効） |
| `google_cse_api_key` | `str` | `""` | Google CSE 用（環境変数 `GOOGLE_CSE_API_KEY` が優先） |
| `google_cse_engine_id` | `str` | `""` | Google CSE 用（環境変数 `GOOGLE_CSE_ENGINE_ID` が優先） |
| `serpapi_api_key` | `str` | `""` | SerpAPI 用（環境変数 `SERPAPI_KEY` が優先） |
| `preferred_domains` | `list` | `[]` | **加点**リスト。業界プロファイルがリクエストごとに注入する |
| `preferred_domain_boost` | `float` | `0.15` | 一致した結果に足すスコア（上限 1.0） |

> ⚠️ **`max_retries` / `retry_backoff_seconds` / `fallback_backend` があるのは、
> タイムアウト起因の「検索 0 件 → 情報なし回答 → 誤エスカレ」連鎖を抑えるため**
> （saas の「500 エラー報告」で顕在化）。`fallback_backend` の既定が `duckduckgo` なのは
> **API キーが要らない**からで、主バックエンドの鍵が切れていても受け皿として働く。

> ⚠️ **`preferred_domains` は「除外リスト」ではない。** 取得側を絞ると 0 件化 →
> 情報なし回答 → ④' の誤エスカレという連鎖を招くことが実測で分かっている。
> 一致判定は取得 URL のホスト名に対する**接尾辞一致**（`"go.jp"` は
> `"www.city.example.go.jp"` に一致する）。

#### バックエンド別の必要設定

| バックエンド | 必要な鍵 | リトライ | 備考 |
|---|---|:--:|---|
| `serpapi`（既定） | `SERPAPI_KEY` または `serpapi_api_key` | ✅ あり | Timeout/ConnectionError/5xx が対象。4xx は即時送出 |
| `duckduckgo` | **不要** | ❌ なし | `ddgs` パッケージ（旧 `duckduckgo_search`）。既定のフォールバック先 |
| `google_cse` | `GOOGLE_CSE_API_KEY` ＋ `GOOGLE_CSE_ENGINE_ID` | ❌ なし | **新規受付停止** |

#### `CodeExecuteConfig`（`grace/config.py`）

`code_execute` を `tools.enabled` に足したときだけ使われる。

| フィールド | 型 | 既定 | 説明 |
|---|---|---|---|
| `timeout_seconds` | `int` | `5` | CPU 時間の上限（秒）。実時間タイムアウトは `+1` 秒 |
| `max_memory_mb` | `int` | `256` | アドレス空間の上限（`RLIMIT_AS`）。**macOS では適用されない** |
| `max_output_chars` | `int` | `10000` | stdout / stderr の最大文字数（超過分は切り詰め） |
| `denied_imports` | `list` | `["subprocess", "socket", "ctypes", "multiprocessing", "urllib", "requests", "http", "ftplib", "shutil", "asyncio"]` | AST で import を禁止するモジュール（多層防御） |

> ⚠️ **既定で opt-in にしてあるのはセキュリティ上の判断。**
> 実体はサブプロセス分離＋`resource` 制限＋isolated mode による **best-effort** サンドボックスで、
> 決定的な攻撃者に対する境界ではない。真の隔離が必要ならコンテナ / gVisor 等を併用する。

### 5.2 クラス定数

| 定数 | 所属クラス | 説明 |
|------|-----------|------|
| `name` / `description` | 各 `BaseTool` サブクラス | ツール名・説明（`rag_search` / `web_search` / `reasoning` / `ask_user`） |
| `FUNCTION_DECLARATION` | `AskUserTool` | Function Calling 用の関数定義（`ask_user_for_clarification`） |

### 5.3 動的閾値（RAGSearchTool）

**2026-12-21 に削除した**（P-11）。「1 位の近さが 0.98 以上なら 2 位以下を捨てる」処理だった。
コサイン類似度で 0.98 はほとんど出ないうえ、出たときは根拠を 1 件に減らして逆効果だった
（`tests/test_retrieval_scope.py::test_very_high_top_score_keeps_other_sources`）。


### 5.4 推論プロンプト（`ReasoningTool._build_prompt`）

`reasoning` ステップで Anthropic に送るプロンプト。定数ではなくメソッドの中で次の順に組み立てる:
システム指示 → 【現在日時】 → 【業務方針（遵守）】（`llm.prompt_addendum` があるときだけ）→ 【参照情報】（検索のヒットごとに
「情報源 i」の見出し・Q / A〔Q/A が無ければ本文の先頭 1000 字〕・出典。Web の見出しは「信頼度」ではなく「検索順位のスコア（内容の確かさを表す値ではない）」と `タイトル:` 行）→ 【補足コンテキスト】（他ステップの出力があるときだけ）→
【ユーザーの質問】 → 【回答の構成ルール（最重要）】 → 【この回答で必ず守ること】（`llm.prompt_closing` があるときだけ）。

> ⚠️ **【この回答で必ず守ること】は構成ルールの後ろに置く。** 担当範囲外の断り（GRACE-Support の GA'）を
> 【業務方針】側に混ぜていたときは、後段の構成ルールに負けてモデルが断りを落とした（実測 2 回連続）。
> 位置が要件なので、指示を足すときもどこへ置くかを設計判断として扱う（`tests/test_reasoning_prompt_order.py`）。
>
> 💡 **構成ルールは後段の判定と対で設計されている。** ルール 3（出典の明示）で根拠検証（③）が支持率を測れる形になり、
> ルール 1 の定型句「提供された情報源には見当たりませんでした」が ④' 情報なし検知の検知対象そのものになる
> （[`core_process_flow.md`](../../backend/app/core/docs/core_process_flow.md) §4.3）。

> ⚠️ **ルール 8 は「見当たりませんでした」を減らしすぎても増やしすぎてもいけない。** ④' はこの句を手掛かりに有人へ回す。
> 質問への答えが無いときに書かなければ素通りし、答えがあるのに書けば誤エスカレになりうる（`tests/test_scope_and_models.py`）。

次は、質問「住民票の写しの取り方は？」・検索結果 1 件のスタブで 1 回実行したときに実際に送られた文面（2026-10-10。日時・情報源は例示）:

```text
あなたは社内ドキュメント検索システムと連携した「ハイブリッド・ナレッジ・エージェント」です。
提供された【参照情報】を元に、ユーザーの質問に対して正確で誠実な回答を生成してください。


### 【現在日時】
今日は 2026年10月10日（土曜日）15:59 です。
「明日」は 2026年10月11日（日曜日）を指します。
質問に「明日」「今週」「先月」などの相対的な日付表現が含まれる場合は、上記を基準に具体的な日付へ読み替えて参照情報を解釈してください。


### 【参照情報】

--- 情報源 1 【社内】 (信頼度: 0.82, コレクション: gov_faq_anthropic) ---
Q: q
A: 住民票の写しは窓口で請求できます
出典: faq.csv

### 【ユーザーの質問】
住民票の写しの取り方は？

### 【回答の構成ルール（最重要）】
1. **正確性と誠実さ**: 参照情報にある事実のみを述べてください。情報がない場合は「提供された情報源には見当たりませんでした」と正直に回答してください。
2. **判明した事実を優先**: 質問に対する直接的な回答が見つかった場合は、それを最初に簡潔に述べてください。
   - 合計の金額を答えるときだけは、足すものをすべて並べた式を先に書き、その結果を答えにしてください（例: 「A円 + B円 + C円 = D円」）。式には、質問が求めている範囲のものだけを入れます（「〜のほかに」と聞かれたら、〜の金額は式にも合計にも入れません）。
   - それ以外の質問では、答えから書き始めてください。この決まりや、考えた過程は回答に書かないでください。
3. **出典の明示（種別を偽らない）**: 各情報源の見出しにある種別を必ずそのまま使ってください。
   - 【社内】の情報源 → 「社内ナレッジ（出典ファイル名）によると...」
   - 【Web】の情報源 → 「Web 検索結果（URL）によると...」
   ⚠️ Web で得た情報を「社内ナレッジ」と書いてはいけません。逆も同様です。
4. **出典は引用元から書き写す（記憶で書かない）**: 1 つの記述には、その内容が実際に載っている情報源を 1 つだけ対応させ、その情報源の「出典:」行を**そのまま省略せずに**書き写してください。
   ⚠️ 複数の情報源の内容を 1 つの箇条書きに混ぜないでください。
   ⚠️ サイト名やドメインを記憶から補わないでください。「出典:」行に無い URL・ドメイン名を書くことは捏造にあたります。
5. **情報源番号を書かない**: 「情報源 1」「情報源 7」のような番号はこちらの内部の通し番号です。回答を読む人には見えないので、本文で参照しないでください（代わりに出典の URL やファイル名を書きます）。
6. **丁寧な日本語**: です・ます調で、読みやすく構造化（箇条書き等）して回答してください。
7. **捏造禁止**: あなた自身の事前知識で情報を補完したり、勝手な推測で回答を作成したりしないでください。
8. **不要な断りを書かない**: 「見当たりませんでした」と書くのは、質問された事柄そのものが見つからないときだけにしてください。聞かれていない項目が無いことや、「方針では…が求められています」「参照情報が渡されていません」のような指示や入力の状態は、回答を読む人に関係がないので書かないでください。

上記のルールに従い、プロフェッショナルな回答を生成してください。
```

### 5.5 Claude に渡す検索ツールの定義（`SEARCH_TOOL_DEFINITIONS`）

ReAct（`Executor.execute_react_generator`）が `tools` としてそのまま API に渡す。名前は計画のアクション名と同じ。

| 名前 | 説明文の要点 |
|---|---|
| `rag_search` | 根拠はまずこのツールで探す。1 回の検索で調べる事柄は 1 つ。見つからなければ別の言葉に言い換える |
| `web_search` | 利用者が最新情報を求めたとき、または社内ナレッジに答えが無いときだけ使う |

- 入力は `query`（文字列）だけ。`strict: True` なので、必ずこの形で届く。
- **コレクションは選ばせない。** 社内検索は、業界プロファイルが許可した全コレクションを横断する（§4.4）ので、選び間違いが起きない。
- 定義はツールを使うかどうかの判断材料になる。使い分けを変えたいときは、システム指示（[`executor.md`](./executor.md) §5.3）とあわせて直す。

---

## 6. エクスポート

`grace/tools.py` の `__all__`：

```python
__all__ = [
    # Data classes
    "ToolResult",

    # Base class
    "BaseTool",

    # Tools
    "RAGSearchTool",
    "WebSearchTool",
    "ReasoningTool",
    "AskUserTool",
    "CodeExecuteTool",

    # Registry
    "ToolRegistry",
    "create_tool_registry",

    # Answer check
    "find_amount_conflicts",
]
```

`grace/__init__.py` が再エクスポートするのは **`CodeExecuteTool` と `find_amount_conflicts` を除く 8 つ**
（`ToolResult`, `BaseTool`, `RAGSearchTool`, `WebSearchTool`, `ReasoningTool`,
`AskUserTool`, `ToolRegistry`, `create_tool_registry`）です。

> 📝 **`CodeExecuteTool` だけ `grace/__init__.py` の `__all__` に入っていない**
> （`grace.tools.__all__` には入っている）。opt-in ツールなので `from grace import CodeExecuteTool`
> は通らず、`from grace.tools import CodeExecuteTool` か、`tools.enabled` に足したうえで
> `ToolRegistry` 経由で使う。

---

## 7. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | — | 初版作成 |
| 2.0 | — | WebSearchTool 追加、動的コレクションフォールバック・動的閾値の反映 |
| 2.1 | 2026-06-16 | 実ソース（v2）に整合（2026-06-16）。LLM を Anthropic Claude（`llm_compat` 経由）として正確化、`ReasoningTool`/`RAGSearchTool` の挙動・パラメータ・`confidence_factors` を実装に一致、Mermaid 図を黒背景・白文字スタイルに統一、設定・定数を `GraceConfig` 実値で更新 |
| 2.2 | 2026-08-01 | 実装（07-27）へ追随（2026-08-01）。`WebSearchTool._prefer_domains`（W-1・優先ドメインの**加点並べ替え**）とモジュール関数 `_url_host` を追加。絞り込みにすると 0 件化 → 情報なし回答 → 誤エスカレへ連鎖するため順位付けだけを変えること、スコアが 1.0 で頭打ちになるため `preferred_domain` フラグを第 1 ソートキーにしていることを明記 |
| 3.0 | 2026-09-04 | **`web_search.md`（1123 行）を統合し、同ファイルを削除**（2026-09-04）。`WebSearchTool` は `grace/tools.py` 内のクラスであり、モジュール単位の文書は本書が正であるため。§4.6 に未記載だった 6 メソッド（`_search_with_backend` / `_search_ddg` / `_search_google` / `_search_serpapi` / `_parse_to_rag_format` / `_calculate_confidence_factors`）を IPO 形式で追加し、`WebSearchConfig` の全 12 フィールドとバックエンド別の必要設定表を §5.1 へ追加。`execute` の Process を実装どおり（主 → `fallback_backend` の試行連鎖）に書き直し、戻り値例の `confidence_factors` に**正準キー `max_score` / `score_variance`** を追記した（旧例は旧ログ互換の `top_score` / `score_spread` しか載せておらず、Executor が実際に読むキーが見えなかった）。⚠️ 統合は `web_search.md` からの転記ではなく**実装から書き起こした**（`grace_v2_local` で同じ統合をした際、`web_search.md` が `_calculate_confidence_factors` を修正前の姿で保存しており、転記すれば直ったバグを文書化するところだった） |
| 3.1 | 2026-09-04 | **未記載シンボル 10 件を追加**（2026-09-04）。AST 照合で `grace/tools.py` の公開シンボル 37 件中 10 件が本書に無いことが判明していた。(1) **`CodeExecuteTool` はクラスごと欠落**していたため §4.7 を新設（サンドボックス構成 5 層・`_static_check` / `_apply_limits` / `execute` の IPO・`CodeExecuteConfig` 4 フィールド）し、以降を §4.8 / §4.9 へ繰り下げ。(2) `RAGSearchTool` の 5 メソッド（`_collection_dense_dim` / `clear_collections_cache` / `_embed_query_once` / `_apply_excluded_collections` / `_apply_allowed_collections`）を追加。(3) `ReasoningTool` の 2 メソッド（`_now_text` / `_source_origin`）を追加。あわせて **§3.2 の `RAGSearchTool._calculate_confidence_factors` 行に付いていた注記が WebSearchTool 用のものだった**のを是正（RAG 側は正準キーのみを返し `backend` 引数も無い） |
| 3.2 | 2026-09-24 | 使用例を IPO 詳細の冒頭（`### 4.1 使用例`）へ移し、末尾の「## 6. 使用例」章を削除（基本フォーマット `a_class_method_md_format.md` v1.6〜 §6.1 に準拠。2026-09-24）。IPO の小節を 4.2 以降へ繰り下げ、後続の章番号を 1 つ繰り上げた。文書内の `§4.x` 参照も追随。現在の既定モデルの記載 `claude-sonnet-4-6` を実装（`grace/config.py` の `LLMConfig.model` = `claude-sonnet-5`）に合わせて是正した（CLAUDE.md §9.3。旧既定は履歴の記述にだけ残す） |
| 3.3 | 2026-09-24 | 概要の「各責務対応のモジュール」を主な責務と 1:1 に揃えた（基本フォーマット §2.4。2026-09-24）。表にだけあった `CodeExecuteTool`（サンドボックス実行）を主な責務にも加えた |
| 3.4 | 2026-09-26 | 現在の Embedding の記述を `gemini-embedding-001` から `gemini-embedding-2` へ是正（2026-09-26 に変更。定義は `config.py::ModelConfig.EMBEDDING_MODEL` の 1 箇所） |
| 3.5 | 2026-09-26 | Embedding を `gemini-embedding-001` に戻したのに追随（2026-09-26。同日に一度 `gemini-embedding-2` へ変えたが、既存の Qdrant コレクションと grace_v2_local（同じ Qdrant を共用）をそのまま使うため戻した。定義は `config.py::ModelConfig.EMBEDDING_MODEL`） |
| 3.6 | 2026-09-29 | Qdrant 到達不能なら RAG 検索を**即失敗**にした（2026-09-29）。`RAGSearchTool._get_all_collections_dynamic` は接続エラーのとき `None` を返し、`execute` は Embedding・Sparse モデル読み込み・全コレクション検索をせず失敗の `ToolResult`（起動コマンドの案内つき）を返す。従来は既定の候補へ倒れ、約 4 秒の無駄（Gemini 埋め込み・500MB 超の Sparse モデル読み込み・接続エラー ×N）を払っていた。接続エラー以外は従来どおり既定の候補へ倒れる。あわせて緩和閾値の下限を首位スコアからの相対マージンにした（`agent_tools.select_by_similarity`、`docs/performance_levers.md` P-04） |
| 3.7 | 2026-10-06 | 現在の既定モデルの記載 `claude-sonnet-5` を実装（`grace/config.py` の `LLMConfig.model` / `grace/llm_compat.py` の `DEFAULT_ANTHROPIC_MODEL` = `claude-sonnet-5-5`）に合わせて是正（2026-10-06。CLAUDE.md §9.3。旧既定は履歴の記述にだけ残す） |
| 3.8 | 2026-10-10 | 旧 `grace_runtime.md`（現 `grace_data_flow.md`）にあったプロンプトの全文を、実装から書き出して §5 へ移した（`grace/docs/` の構成整理。所在の一覧は `grace_data_flow.md` §3.4） |
| 3.9 | 2026-10-10 | §4.1 使用例を処理パターン 4 通り（検索 → 推論・検索の範囲を絞る・Web 検索と ask_user・ツールを足す）に書き直し、外部をスタブにして実行して出力を確かめた（`code_execute` は本物のサンドボックスで実行）。見るべきスコアを `avg_score` から実装どおり `max_score` に直し、`tools.disabled` がレジストリの登録には効かないことを注記した |
| 3.10 | 2026-10-13 | §5.4 に【この回答で必ず守ること】（prompt_closing）の位置と、構成ルールと後段の判定の対応を追記（旧 docs/reasoning_flow.md §2 から） |
| 3.11 | 2026-10-15 | `RAGSearchTool.search_candidates()` を新設（`execute` の検索候補の組み立て〔明示指定 → 次元一致・実体あり → 許可リスト → 除外リスト〕を切り出した。挙動は不変）。Planner の `_get_available_collections()` がこれを使うようにし、LLM 計画のプロンプトに除外対象・次元違いのコレクションを出さないようにした（planner.md v3.17）。`execute` の Process を追随し、使用例を実行して出力を確かめた |
| 3.12 | 2026-10-30 | `ReasoningTool._build_prompt` の Web の情報源の見出しを「検索順位のスコア（内容の確かさを表す値ではない）」とタイトル行にしたのに追随（以前は「信頼度」と書き、順位から作った値を LLM が確かさと読む余地があった。`tests/test_reasoning_web_and_duplicate_sources.py`） |
| 3.13 | 2026-11-03 | `search_candidates()` が、名指し（`collection`）のうち**いま検索できないもの**（Qdrant に無い・次元違い・空）を外すようにした（`_drop_unsearchable_named`）。実行メモリが、消えたコレクション（実測: `saas_docs_anthropic`）を推し続け、毎回 `RAGツールエラー`（ERROR）を出して Mac の E2E `test_saas_outage_is_escalated_by_keyword` が落ちていた。`restrict_to_collection` の指定は外さない。`tests/test_missing_collection_not_searched.py`。使用例の出力を現在の `excluded_collections`（livedoor だけ）で実行した値に直し、消えたコレクションを名指しする例を足した |
| 3.14 | 2026-12-16 | §5.4 の構成ルールに 8（不要な断りを書かない）を追加。実測で、回答に「業務方針では…が求められています」「【参照情報】が添付されておらず」が漏れていた |
| 3.15 | 2026-12-17 | `RAGSearchTool.execute` が一次ヒットで検索をやめず、全コレクションを検索してスコア順に混ぜるようにした（`docs/performance_levers.md` の P-03b）。`confidence_factors` に `used_collections` を追加 |
| 3.16 | 2026-12-18 | `ReasoningTool` が `llm.reasoning_effort` を渡すようになったのに追随 |
| 3.17 | 2026-12-19 | Claude に渡す検索ツールの定義 `SEARCH_TOOL_DEFINITIONS`（§5.5）を追加 |
| 3.18 | 2026-12-20 | `WebSearchTool` が、AI への命令のような文がある検索結果を除くようになったのに追随（`injection_hits`。`grace/docs/untrusted.md`） |
| 3.19 | 2026-12-21 | 業界のコレクションが無いとき業界の外を探さないようにした（`_apply_allowed_collections` が空を返し、`execute` が `scope_missing` で失敗する。P-09）。上位 N 件に切る前の候補 `last_candidates`（評価用）を追加。動的閾値（1 位 0.98 以上で 1 件化）を削除（P-11。§5.3） |
| 3.20 | 2026-12-22 | 回答の合計金額の書き間違いへの対策。§5.4 の構成ルール 2 に「式を先に書く・聞かれた範囲だけを足す」を追加し、`ReasoningTool` が、式と合計の食い違いを見つけたら 1 回だけ書き直させるようにした（`find_amount_conflicts()`・`_generate()`・`_rewrite_if_amounts_conflict()` を新設。`tests/test_answer_amount_conflicts.py`） |
| 3.21 | 2026-12-23 | §4.4 `_apply_allowed_collections` の注記が「一致 0 件なら制限を掛けない」のまま残っていたのを、今の動き（検索しない）に直した |
| 3.22 | 2026-12-24 | `_embed_query_once` の引数をコレクション名の一覧に変え、sparse を持つコレクションがあるときだけ sparse を作る形にした（`performance_levers.md` M-8） |

---

## 付録: 依存関係図

```mermaid
flowchart LR
    TOOLS["grace/tools.py"]

    subgraph EXT["外部ライブラリ"]
        QC["qdrant_client.QdrantClient"]
        GENAI["google.genai.types"]
        ANTHROPIC["anthropic.Anthropic"]
        DDG["ddgs.DDGS"]
        REQ["requests"]
    end

    subgraph INT["内部モジュール"]
        CFG["grace.config"]
        COMPAT["grace.llm_compat"]
        ATOOLS["agent_tools"]
        QWRAP["qdrant_client_wrapper"]
        QSVC["services.qdrant_service"]
        MECAB["regex_mecab.KeywordExtractor"]
    end

    TOOLS --> QC
    TOOLS --> GENAI
    TOOLS --> DDG
    TOOLS --> REQ
    TOOLS --> CFG
    TOOLS --> COMPAT
    TOOLS --> ATOOLS
    TOOLS --> QWRAP
    TOOLS --> QSVC
    TOOLS --> MECAB
    COMPAT --> ANTHROPIC
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class TOOLS,QC,GENAI,ANTHROPIC,DDG,REQ,CFG,COMPAT,ATOOLS,QWRAP,QSVC,MECAB default
style EXT fill:#1a1a1a,stroke:#fff,color:#fff
style INT fill:#1a1a1a,stroke:#fff,color:#fff
```
