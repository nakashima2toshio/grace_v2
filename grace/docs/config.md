# config.py - GRACE 設定管理 ドキュメント

**Version 1.25** | 最終更新: 2026-12-29

> 📌 **`config.GeminiConfig` の LLM モデル一覧は後方互換である。**
> `config.py::GeminiConfig` の docstring にあるとおり、`GeminiConfig` は
> **Embedding 用途（`EMBEDDING_MODEL` / `EMBEDDING_DIMS`）に限って参照してよい**。
> 同クラスが持つ `DEFAULT_MODEL = "gemini-2.5-flash"` などの **LLM** 既定は
> 後方互換のために残っているだけで、**現行の LLM 既定は
> `config.ModelConfig.DEFAULT_MODEL`（`claude-sonnet-5-5`）**である（CLAUDE.md §3）。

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

`config.py`は、GRACE Agent の全設定を Pydantic モデルとして定義し、YAMLファイルと環境変数から階層的に読み込む設定管理モジュールです。LLM（Anthropic Claude）・Embedding（Gemini）・信頼度計算・介入・リプラン・コスト・エラー・Qdrant・Web検索・ツール・Planner・Executor の各設定を一元管理します。

### 主な責務

- GRACEパッケージ用ロギングの初期化
- LLM・Embedding 等のドメイン別設定モデルの定義（Pydantic）
- YAMLファイルからの設定読み込み
- 環境変数（`GRACE_` プレフィックス）による設定の上書き
- 設定インスタンスのシングルトン管理（取得・再読み込み・リセット）

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | GRACEパッケージ用ロギングの初期化 | `config.py` | `init_grace_logging()` がファイル/標準出力ハンドラを設定 |
| 2 | ドメイン別設定モデルの定義 | `config.py` | `LLMConfig` 等の Pydantic `BaseModel` 群 |
| 3 | YAMLファイルからの設定読み込み | `config.py` | `ConfigLoader.load()` が `config/grace_config.yml` を読込 |
| 4 | 環境変数による設定の上書き | `config.py` | `ConfigLoader._apply_env_overrides()` が `GRACE_` 変数を反映 |
| 5 | 設定インスタンスのシングルトン管理 | `config.py` | `get_config()` / `reload_config()` / `reset_config()` |

### 主要機能一覧

| 機能 | 説明 |
|------|------|
| `GraceConfig` | 全設定を統合するトップレベル設定モデル |
| `LLMConfig` | LLM（Anthropic Claude）設定モデル |
| `EmbeddingConfig` | Embedding（Gemini）設定モデル |
| `ConfidenceConfig` | 信頼度計算設定（重み・閾値・根拠妥当性） |
| `ConfidenceWeights` | 信頼度要素別の重み設定 |
| `ConfidenceThresholds` | 信頼度の介入閾値設定 |
| `InterventionConfig` | 介入（Human-in-the-loop）設定 |
| `ReplanConfig` | リプラン設定 |
| `CostConfig` | コスト管理設定 |
| `ErrorConfig` | エラーハンドリング設定 |
| `LoggingConfig` | ログ設定 |
| `QdrantConfig` | Qdrant接続・検索設定 |
| `WebSearchConfig` | Web検索設定 |
| `ToolsConfig` | ツール有効/無効設定 |
| `PlannerConfig` | Planner（二層計画生成）設定 |
| `ExecutorConfig` | Executor（並列実行・フォールバック）設定 |
| `ConfigLoader` | YAML・環境変数からの設定ローダー |
| `init_grace_logging()` | GRACEロギングの初期化 |
| `get_config()` | 設定取得（シングルトン） |
| `reload_config()` | 設定の再読み込み |
| `reset_config()` | 設定のリセット（テスト用） |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体構成

```mermaid
flowchart TB
    subgraph CLIENT["クライアント層"]
        PLANNER["Planner"]
        EXECUTOR["Executor"]
        CONFIDENCE["Confidence/Intervention/Replan"]
    end

    subgraph MODULE["config.py"]
        GET["get_config()"]
        LOADER["ConfigLoader"]
        MODELS["GraceConfig 設定モデル群"]
    end

    subgraph EXTERNAL["外部リソース層"]
        YAML["config/grace_config.yml"]
        ENV["環境変数 GRACE_*"]
        LOGDIR["logs/grace_run.log"]
    end

    PLANNER --> GET
    EXECUTOR --> GET
    CONFIDENCE --> GET
    GET --> LOADER
    LOADER --> MODELS
    LOADER --> YAML
    LOADER --> ENV
    MODULE --> LOGDIR
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class PLANNER,EXECUTOR,CONFIDENCE,GET,LOADER,MODELS,YAML,ENV,LOGDIR default
style CLIENT fill:#1a1a1a,stroke:#fff,color:#fff
style MODULE fill:#1a1a1a,stroke:#fff,color:#fff
style EXTERNAL fill:#1a1a1a,stroke:#fff,color:#fff
```

### 1.2 データフロー

1. クライアント（Planner/Executor等）が `get_config()` を呼び出す
2. シングルトンの `ConfigLoader` が初期化され `load()` を実行
3. `config/grace_config.yml`（リポジトリ直下からの絶対パス。作業ディレクトリに依存しない）が存在すれば YAML を読み込み（なければデフォルト）
4. `GRACE_` プレフィックスの環境変数で該当セクションを上書き
5. `GraceConfig(**config_dict)` で Pydantic 検証し、確定した設定を返却

---

## 2. モジュール構成図

### 2.1 内部モジュール構成

```mermaid
flowchart TB
    subgraph SETTINGS["設定モデル群"]
        LLM["LLMConfig"]
        EMB["EmbeddingConfig"]
        CONF["ConfidenceConfig"]
        QD["QdrantConfig"]
        OTHERS["Intervention/Replan/Cost/Error/Logging/WebSearch/Tools/Planner/Executor"]
        ROOT["GraceConfig"]
    end

    subgraph LOADER_GRP["ローダー"]
        LOAD["ConfigLoader.load()"]
        ENVOV["_apply_env_overrides()"]
        CONV["_convert_value()"]
        RELOAD["ConfigLoader.reload()"]
    end

    subgraph SINGLETON["シングルトン関数"]
        GETC["get_config()"]
        RELOADC["reload_config()"]
        RESETC["reset_config()"]
    end

    subgraph LOGGING["ロギング"]
        INITLOG["init_grace_logging()"]
    end

    ROOT --> LLM
    ROOT --> EMB
    ROOT --> CONF
    ROOT --> QD
    ROOT --> OTHERS
    GETC --> LOAD
    LOAD --> ENVOV
    ENVOV --> CONV
    LOAD --> ROOT
    RELOADC --> RELOAD
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class LLM,EMB,CONF,QD,OTHERS,ROOT,LOAD,ENVOV,CONV,RELOAD,GETC,RELOADC,RESETC,INITLOG default
style SETTINGS fill:#1a1a1a,stroke:#fff,color:#fff
style LOADER_GRP fill:#1a1a1a,stroke:#fff,color:#fff
style SINGLETON fill:#1a1a1a,stroke:#fff,color:#fff
style LOGGING fill:#1a1a1a,stroke:#fff,color:#fff
```

### 2.2 外部依存関係

| ライブラリ | バージョン | 用途 |
|-----------|-----------|------|
| `pydantic` | 2.x | 設定モデルの定義・検証 |
| `pyyaml` | 6.x | YAML設定ファイルの読み込み |

### 2.3 内部依存モジュール

| モジュール | 用途 |
|-----------|------|
| `os` | 環境変数の取得 |
| `logging` | ロギング初期化 |
| `pathlib.Path` | 設定ファイル・ログディレクトリのパス操作 |

---

## 3. クラス・関数一覧表

### 3.1 クラス一覧

#### GraceConfig

| メソッド/フィールド | 概要 |
|---------|------|
| `version`, `llm`, `embedding`, ... | 各ドメイン設定をネストしたトップレベルモデル |

#### ネストされたドメイン設定モデル

| モデル | 概要 |
|---|---|
| `LLMConfig` / `EmbeddingConfig` | LLM（Anthropic）と Embedding（Gemini）の接続・モデル設定 |
| `ConfidenceConfig` / `InterventionConfig` / `ReplanConfig` | 信頼度・介入・リプランのしきい値 |
| `CostConfig` / `ErrorConfig` / `LoggingConfig` | コスト管理・エラーハンドリング・ログ |
| `QdrantConfig` / `WebSearchConfig` / `ToolsConfig` | 検索まわり |
| **`CodeExecuteConfig`** | `code_execute` のサンドボックス設定（`timeout_seconds` / `max_memory_mb` / `max_output_chars` / `denied_imports`）。**`tools.enabled` に入れたときだけ使われる** |
| **`MemoryConfig`** | 実行メモリ層（P4）の `enabled` / `path` / `min_count` / `min_score` |
| `PlannerConfig` / `ExecutorConfig` | 計画・実行のパラメータ |

#### ConfigLoader

| メソッド | 概要 |
|---------|------|
| `__init__(config_path)` | 設定ファイルパスを保持して初期化 |
| `load()` | YAML+環境変数から `GraceConfig` を構築 |
| `_apply_env_overrides(config_dict)` | 環境変数による上書きを適用 |
| `_convert_value(value)` | 文字列を適切な型へ変換 |
| `reload()` | キャッシュを破棄して再読み込み |

### 3.2 関数一覧（カテゴリ別）

#### ロギング

| 関数名 | 概要 |
|-------|------|
| `init_grace_logging()` | GRACEパッケージ用ロギングを初期化 |

#### シングルトン管理

| 関数名 | 概要 |
|-------|------|
| `get_config(config_path)` | 設定を取得（シングルトン） |
| `reload_config()` | 設定を再読み込み |
| `reset_config()` | 設定をリセット（テスト用） |

#### 論理層モデルの解決（M-1）

| 関数名 | 概要 |
|-------|------|
| `resolve_heavy_model(config)` | 論理層に使うモデル名を返す（未設定なら `llm.model`） |
| `heavy_thinking_budget(config)` | 論理層の拡張思考トークン予算を返す（`heavy_model` 未設定なら 0） |
| `llm_effort(config, name)` | `config.llm.<name>` の effort を返す（無ければ None） |

---

## 4. クラス・関数 IPO詳細

### 4.1 使用例

設定は「yml → 環境変数（`GRACE_`）→ pydantic で検証」の 3 段で作られ、`get_config()` が**プロセス全体で 1 つ**の
`GraceConfig` を返す。使い方は次の 4 通り。

| 処理パターン | 呼び方 | 向いている場面 | 例 |
|---|---|---|---|
| 読む | `get_config()` | 設定値を参照する（全モジュールの既定） | 4.1.1 |
| リクエスト単位で書き換える | `copy.deepcopy(get_config())` を書き換えて各部品へ渡す | Web API と同じ使い方。業界プロファイル・モデルの選択・Web 検索の ON/OFF | 4.1.2 |
| 環境変数で上書きする | `GRACE_<SECTION>_<KEY>` → `reset_config()` → `get_config()` | 1 回だけ別のモデル・値で動かす | 4.1.3 |
| モデルの層を解決する | `resolve_heavy_model(config)` / `heavy_thinking_budget(config)` | 計画・推論・根拠検証が使うモデルと思考の予算を知る | 4.1.4 |

> 📝 4 本とも**そのまま実行し**、出力を確かめてある（2026-10-10。リポジトリの `config/grace_config.yml` を読んだ値。外部は使わない）。

#### 4.1.1 基本的なワークフロー（読む）

```python
from grace.config import get_config

config = get_config()   # 初回だけ config/grace_config.yml を読み、以後は同じオブジェクトを返す

print(config.llm.provider, config.llm.model, config.llm.light_model)   # 既定は config.py::ModelConfig の DEFAULT_MODEL / LIGHT_MODEL（yml には書かない）
print(config.embedding.model, config.embedding.dimensions)   # 定義は config.py::ModelConfig の 1 箇所
print(config.qdrant.url, config.qdrant.rag_sufficient_score)
print(config.confidence.thresholds)
print(get_config() is config)
```

```
# 出力例:
# anthropic claude-sonnet-5-5 claude-haiku-5-5
# gemini-embedding-001 3072
# http://localhost:6333 0.64
# silent=0.9 notify=0.7 confirm=0.4
# True
```

#### 4.1.2 リクエスト単位で書き換える（Web API と同じ使い方）

```python
import copy

from grace.config import get_config

# 1. 共有の設定をコピーしてから書き換える（get_config() の戻り値を直接書き換えると、他のジョブへ漏れる）
config = copy.deepcopy(get_config())
config.llm.model = "claude-opus-5-5"                                   # 画面のモデル選択（このリクエストだけ）
config.qdrant.allowed_collections = ["gov_faq_anthropic", "gov_laws_anthropic"]   # 業界プロファイルの検索範囲
config.llm.prompt_addendum = "自治体の手続きに限って答える"               # 業界プロファイルの方針
config.tools.disabled = [*(config.tools.disabled or []), "web_search"]  # 「Web フォールバック OFF」

# 2. 共有の設定は変わっていない
print(get_config().llm.model, "/", config.llm.model)
print(get_config().tools.disabled, "/", config.tools.disabled)

# 3. この config を planner / executor / tool_registry に渡す（executor.md §4.1.2）
```

```
# 出力例:
# claude-sonnet-5-5 / claude-opus-5-5
# [] / ['web_search']
```

> ⚠️ **`llm.light_model` はリクエスト単位でも上書きしない**（判定系は軽量モデルのまま。理由は
> `backend/app/docs/README_backend_app.md` §4.3.2）。画面で選べるモデルは `config.py::ModelConfig.SELECTABLE_MODELS` の 1 箇所で決まる。

#### 4.1.3 環境変数で上書きする（`GRACE_`）

```python
import os

from grace.config import get_config, reset_config

# 1. GRACE_<セクション>_<キー>。セクション名の後の部分がキーになる（LIGHT_MODEL → light_model）
os.environ["GRACE_LLM_MODEL"] = "claude-haiku-5-5"
os.environ["GRACE_QDRANT_SEARCH_LIMIT"] = "10"          # 数値・true/false・カンマ区切りのリストは型を変換する

# 2. シングルトンを作り直す（環境変数は読み込むときにだけ効く）
reset_config()
config = get_config()
print(config.llm.model, config.qdrant.search_limit)

# 3. 片付け（環境変数を消して作り直す）
for key in ("GRACE_LLM_MODEL", "GRACE_QDRANT_SEARCH_LIMIT"):
    del os.environ[key]
reset_config()
print(get_config().llm.model)
```

```
# 出力例:
# claude-haiku-5-5 10
# claude-sonnet-5-5
```

> ⚠️ **セクション名に `_` を含む設定（`code_execute` / `web_search`）は環境変数で上書きできない**（最初の `_` で区切るので
> `GRACE_CODE_EXECUTE_TIMEOUT_SECONDS` は `code.execute_timeout_seconds` になる）。
>
> 📝 `reload_config()` は同じ設定ファイルを読み直す。`get_config(config_path)` のパスが効くのは**最初の 1 回だけ**
> （2 回目以降は作成済みのシングルトンを返す）。別のファイルを読ませたいときは `reset_config()` してから渡す。

#### 4.1.4 モデルの層を解決する

```python
import copy

from grace.config import get_config, heavy_thinking_budget, resolve_heavy_model

config = copy.deepcopy(get_config())
print(resolve_heavy_model(config), heavy_thinking_budget(config))   # heavy_model が空 → llm.model・思考なし

# 論理層（計画・推論・根拠検証・ReAct）だけを上位モデルにして、思考を許す
config.llm.heavy_model = "claude-opus-5-5"
config.llm.heavy_thinking_budget_tokens = 4096
print(resolve_heavy_model(config), heavy_thinking_budget(config))
```

```
# 出力例:
# claude-sonnet-5-5 0
# claude-opus-5-5 4096
```

> 📝 モデルは 3 層で使い分ける: 論理層（`heavy_model`。空なら `llm.model`）＝計画・推論・根拠検証・ReAct、
> 標準層（`llm.model`）＝自己評価・網羅度など、軽量層（`llm.light_model`）＝ステップ信頼度・RAG の適合性・判定系。
> `heavy_model` を設定していない間は思考の予算は 0（モデルを上げていないのに思考のコストだけ増えるのを防ぐ）。

---

### 4.2 GraceConfig クラス

GRACE Agent の全設定を統合するトップレベルの Pydantic モデル。各ドメイン設定を `Field(default_factory=...)` でネストして保持する。

**概要**: 全ドメイン設定を1つに束ねる統合設定モデル。

| フィールド | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `version` | str | `"1.0"` | 設定スキーマのバージョン |
| `llm` | LLMConfig | `LLMConfig()` | LLM（Anthropic Claude）設定 |
| `embedding` | EmbeddingConfig | `EmbeddingConfig()` | Embedding（Gemini）設定 |
| `confidence` | ConfidenceConfig | `ConfidenceConfig()` | 信頼度計算設定 |
| `intervention` | InterventionConfig | `InterventionConfig()` | 介入設定 |
| `replan` | ReplanConfig | `ReplanConfig()` | リプラン設定 |
| `cost` | CostConfig | `CostConfig()` | コスト管理設定 |
| `error` | ErrorConfig | `ErrorConfig()` | エラーハンドリング設定 |
| `logging` | LoggingConfig | `LoggingConfig()` | ログ設定 |
| `qdrant` | QdrantConfig | `QdrantConfig()` | Qdrant設定 |
| `web_search` | WebSearchConfig | `WebSearchConfig()` | Web検索設定 |
| `tools` | ToolsConfig | `ToolsConfig()` | ツール設定 |
| `code_execute` | CodeExecuteConfig | `CodeExecuteConfig()` | `code_execute` ツール設定（**opt-in**） |
| `memory` | MemoryConfig | `MemoryConfig()` | 実行メモリ層（P4）設定 |
| `planner` | PlannerConfig | `PlannerConfig()` | Planner設定 |
| `executor` | ExecutorConfig | `ExecutorConfig()` | Executor設定 |

| 項目 | 内容 |
|------|------|
| **Input** | 各ドメイン設定の dict（省略時はデフォルト生成） |
| **Process** | 1. ネストされた各設定モデルを検証<br>2. 未指定フィールドは `default_factory` で生成 |
| **Output** | `GraceConfig` インスタンス |

**戻り値例**:
```python
{
    "version": "1.0",
    "llm": {"provider": "anthropic", "model": "claude-sonnet-5-5", "temperature": 0.7, "max_tokens": 4096, "timeout": 30},
    "embedding": {"provider": "gemini", "model": "gemini-embedding-001", "dimensions": 3072},
    "qdrant": {"url": "http://localhost:6333", "collection_name": "customer_support_faq"}
}
```

```python
# 使用例
from grace.config import GraceConfig

config = GraceConfig()
print(config.llm.model)
# claude-sonnet-5-5
```

#### `CodeExecuteConfig`

**概要**: `code_execute`（サンドボックス Python 実行）の設定。

| フィールド | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `timeout_seconds` | int | `5` | CPU 時間の上限（秒）。実時間タイムアウトは `+1` 秒 |
| `max_memory_mb` | int | `256` | アドレス空間の上限（`RLIMIT_AS`）。**macOS では適用されない**（Python 子プロセスの起動を妨げるため） |
| `max_output_chars` | int | `10000` | stdout / stderr の最大文字数（超過分は切り詰め） |
| `denied_imports` | list | `["subprocess", "socket", "ctypes", "multiprocessing", "urllib", "requests", "http", "ftplib", "shutil", "asyncio"]` | AST で import を禁止するモジュール |

> ⚠️ **セキュリティ上、既定では `tools.enabled` に含めず opt-in。**
> 実体はサブプロセス分離＋`resource` 制限＋isolated mode による **best-effort** サンドボックスで、
> 決定的な攻撃者に対する境界ではない。真の隔離が必要ならコンテナ / gVisor 等を併用する。
> 詳細は [`tools.md` §4.8](./tools.md)。

#### `MemoryConfig`

**概要**: 実行メモリ層（P4）の設定。実行ログから (質問キーワード, コレクション, 成否, confidence) を蓄積し、Planner のコレクション優先順位に反映する。

| フィールド | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `enabled` | bool | `True` | `False` なら Planner / Executor がメモリを持たない（＝機構ごと無効） |
| `path` | str | `"logs/grace_memory.jsonl"` | JSONL の保存先 |
| `min_count` | int | `3` | `best_collection()` の採用に必要な実績件数 |
| `min_score` | float | `0.6` | `best_collection()` の採用に必要なスコア（平滑化成功率 × 平均確信度） |

> 📝 **`min_count=3` は「最初の数回は手探り、貯まってきたら絞る」ための下限。**
> 実績が薄いコレクションへ早まって固定しないためにある。詳細は [`memory.md`](./memory.md)。

### 4.3 ConfigLoader クラス

YAMLファイルと環境変数から `GraceConfig` を構築する設定ローダー。読み込んだ設定をインスタンス内にキャッシュする。

#### コンストラクタ: `__init__`

**概要**: 設定ファイルパスを保持してローダーを初期化する。

```python
ConfigLoader(config_path: Optional[str] = None)
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `config_path` | Optional[str] | None | 設定ファイルパス（None時は `DEFAULT_CONFIG_PATH` ＝ リポジトリ直下の `config/grace_config.yml` の絶対パス） |

| 項目 | 内容 |
|------|------|
| **Input** | `config_path: Optional[str] = None` |
| **Process** | 1. `config_path` または `DEFAULT_CONFIG_PATH` を保持<br>2. キャッシュ `_config` を None で初期化 |
| **Output** | `ConfigLoader` インスタンス |

#### メソッド: `load`

**概要**: YAML設定と環境変数を統合して `GraceConfig` を構築・キャッシュする。

```python
def load(self) -> GraceConfig
```

| 項目 | 内容 |
|------|------|
| **Input** | なし（selfのみ） |
| **Process** | 1. キャッシュ済みなら即返却<br>2. YAMLファイルを読み込み（存在時）<br>3. `_apply_env_overrides()` で環境変数を上書き<br>4. `GraceConfig(**config_dict)` で検証 |
| **Output** | `GraceConfig`: 確定した設定インスタンス |

**戻り値例**:
```python
GraceConfig(version="1.0", llm=LLMConfig(model="claude-sonnet-5-5"), ...)
```

```python
# 使用例
from grace.config import ConfigLoader

loader = ConfigLoader("config/grace_config.yml")
config = loader.load()
print(config.qdrant.collection_name)
# customer_support_faq
```

#### メソッド: `_apply_env_overrides`

**概要**: `GRACE_` プレフィックスの環境変数を該当セクションに反映する。

```python
def _apply_env_overrides(self, config_dict: Dict[str, Any]) -> Dict[str, Any]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `config_dict` | Dict[str, Any] | - | YAML由来の設定辞書 |

| 項目 | 内容 |
|------|------|
| **Input** | `config_dict: Dict[str, Any]` |
| **Process** | 1. `GRACE_` 始まりの環境変数を走査<br>2. `GRACE_LLM_MODEL` → `llm.model` のようにセクション/サブキーに分解<br>3. `_convert_value()` で型変換して上書き |
| **Output** | `Dict[str, Any]`: 上書き後の設定辞書 |

**戻り値例**:
```python
{"llm": {"model": "claude-haiku-5-5"}, "qdrant": {"search_limit": 10}}
```

```python
# 使用例
import os
os.environ["GRACE_LLM_MODEL"] = "claude-haiku-5-5"
# loader.load() 内で llm.model が上書きされる
```

#### メソッド: `_convert_value`

**概要**: 環境変数の文字列値を bool/int/float/list/str へ変換する。

```python
def _convert_value(self, value: str) -> Any
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `value` | str | - | 環境変数の文字列値 |

| 項目 | 内容 |
|------|------|
| **Input** | `value: str` |
| **Process** | 1. `"true"/"false"` を bool に<br>2. int → float の順で数値変換を試行<br>3. カンマ含みは list に分割<br>4. いずれも不可なら str のまま |
| **Output** | `Any`: 変換後の値 |

**戻り値例**:
```python
True  # "true" -> bool
5     # "5" -> int
["a", "b"]  # "a,b" -> list
```

```python
# 使用例
loader = ConfigLoader()
print(loader._convert_value("3.14"))
# 3.14
```

#### メソッド: `reload`

**概要**: キャッシュを破棄し設定を再読み込みする。

```python
def reload(self) -> GraceConfig
```

| 項目 | 内容 |
|------|------|
| **Input** | なし（selfのみ） |
| **Process** | 1. `_config` を None にリセット<br>2. `load()` を再実行 |
| **Output** | `GraceConfig`: 再読み込みした設定 |

**戻り値例**:
```python
GraceConfig(version="1.0", ...)
```

```python
# 使用例
loader = ConfigLoader()
loader.load()
config = loader.reload()
```

### 4.4 ロギング関数

#### `init_grace_logging`

**概要**: `logs/grace_run.log` への出力を含む GRACEパッケージ用ロギングを初期化する。モジュール読み込み時に自動実行される。

```python
def init_grace_logging()
```

| 項目 | 内容 |
|------|------|
| **Input** | なし |
| **Process** | 1. `logs/` ディレクトリを作成<br>2. ルートロガー未設定なら `basicConfig` でファイル+標準出力ハンドラを設定<br>3. 設定済みなら `grace` ロガーにファイルハンドラを追加 |
| **Output** | `None` |

**戻り値例**:
```python
None
```

```python
# 使用例
from grace.config import init_grace_logging
init_grace_logging()
```

### 4.5 シングルトン管理関数

#### `get_config`

**概要**: シングルトンの `ConfigLoader` 経由で `GraceConfig` を取得する。

```python
def get_config(config_path: Optional[str] = None) -> GraceConfig
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `config_path` | Optional[str] | None | 初回呼び出し時の設定ファイルパス |

| 項目 | 内容 |
|------|------|
| **Input** | `config_path: Optional[str] = None` |
| **Process** | 1. グローバルローダー未生成なら `ConfigLoader` を生成<br>2. `load()` を実行して返却 |
| **Output** | `GraceConfig`: 設定インスタンス |

**戻り値例**:
```python
GraceConfig(version="1.0", llm=LLMConfig(model="claude-sonnet-5-5"), ...)
```

```python
# 使用例
from grace.config import get_config

config = get_config()
print(config.replan.max_replans)
# 3
```

#### `reload_config`

**概要**: 既存ローダーがあればキャッシュを破棄して再読み込みする。

```python
def reload_config() -> GraceConfig
```

| 項目 | 内容 |
|------|------|
| **Input** | なし |
| **Process** | 1. グローバルローダーがあれば `reload()`<br>2. なければ `get_config()` |
| **Output** | `GraceConfig`: 設定インスタンス |

**戻り値例**:
```python
GraceConfig(version="1.0", ...)
```

```python
# 使用例
from grace.config import reload_config
config = reload_config()
```

#### `reset_config`

**概要**: グローバルローダーを None にリセットする（主にテスト用）。

```python
def reset_config()
```

| 項目 | 内容 |
|------|------|
| **Input** | なし |
| **Process** | グローバル `_config_loader` を None に設定 |
| **Output** | `None` |

**戻り値例**:
```python
None
```

```python
# 使用例
from grace.config import reset_config
reset_config()
```

### 4.6 論理層モデルの解決関数（M-1）

計画生成（planner）・claim 分解・支持判定（confidence）は**論理層**として、
標準層より強いモデルを割り当てられる。両モジュールがこの 2 関数を通してモデルと
思考予算を解決するため、設定の解釈が 1 箇所に集まる。

#### `resolve_heavy_model`

**概要**: 論理層に使うモデル名を解決する（未設定なら `llm.model` にフォールバック）。

```python
def resolve_heavy_model(config: Any) -> str
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `config` | Any | - | `GraceConfig`（`llm` 属性を持てばよい） |

| 項目 | 内容 |
|------|------|
| **Input** | `config.llm.heavy_model` / `config.llm.model` |
| **Process** | `heavy_model` を `strip()` して非空ならそれを返し、空なら `model` を返す。`llm` が無ければ空文字 |
| **Output** | `str`: 使用するモデル名 |

**戻り値例**:
```python
"claude-sonnet-5-5"   # heavy_model 未設定 → llm.model と同じ
```

```python
# 使用例（planner / confidence の __init__）
self.model_name = model_name or resolve_heavy_model(self.config)
```

#### `heavy_thinking_budget`

**概要**: 論理層の拡張思考トークン予算を返す（0 = 無効）。

```python
def heavy_thinking_budget(config: Any) -> int
```

| 項目 | 内容 |
|------|------|
| **Input** | `config.llm.heavy_model` / `config.llm.heavy_thinking_budget_tokens` |
| **Process** | 1. `llm` が無い、または `heavy_model` が空なら **0 を返す**<br>2. `heavy_thinking_budget_tokens` を `int` 化し、負値は 0 に丸める<br>3. 型変換に失敗したら 0 |
| **Output** | `int`: 思考トークン予算（0=無効） |

> ⚠️ **`heavy_model` を設定していない間は必ず 0 を返します。** 標準層と同じモデルを
> 使っているのに思考コストだけ増えるのを防ぐための意図的な仕様です。
> 拡張思考を効かせるには `heavy_model` と `heavy_thinking_budget_tokens` を**両方**設定します。

**戻り値例**:
```python
0        # heavy_model 未設定
2048     # heavy_model 設定済み＋heavy_thinking_budget_tokens=2048
```

```python
# 使用例（confidence の LLM 呼び出し）
"thinking_budget_tokens": heavy_thinking_budget(self.config),
```

#### `llm_effort`

**概要**: 用途ごとの effort を返す。設定が無い・文字列でないときは None（`llm_compat` の既定 `low` になる）。

```python
def llm_effort(config: Any, name: str) -> Optional[str]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `config` | Any | - | 設定（`llm` を持たなくてもよい） |
| `name` | str | - | `LLMConfig` の項目名（例: `"detect_effort"`） |

| 項目 | 内容 |
|------|------|
| **Input** | `config.llm.<name>` |
| **Process** | 値が空でない文字列ならそのまま、そうでなければ None |
| **Output** | `Optional[str]` |

```python
# 使用例
from grace.config import GraceConfig, llm_effort

print(llm_effort(GraceConfig(), "detect_effort"), llm_effort(None, "detect_effort"))
# low None
```

---

## 5. 設定・定数

各設定は Pydantic `BaseModel` のフィールドとして定義され、デフォルト値を持ちます。以下に各設定モデルのフィールドを示します。

### 5.1 LLMConfig

LLM（本プロジェクトは Anthropic Claude を使用）の設定。

| キー | 型 | デフォルト値 | 説明 |
|-----|------|-------------|------|
| `provider` | str | `"anthropic"` | LLMプロバイダー |
| `model` | str | `"claude-sonnet-5-5"` | 既定の LLM モデル |
| `temperature` | float | `0.7` | 生成温度 |
| `max_tokens` | int | `4096` | 最大出力トークン数 |
| `timeout` | int | `30` | タイムアウト秒数 |
| `light_model` | str | `"claude-haiku-5-5"` | **軽量モデル**。二値判定（RAG 適合性・意図分類等）に使う |
| `heavy_model` | str | `""` | **論理層モデル**（M-1）。計画生成・claim 分解・支持判定に使う。空なら `model` と同じ |
| `heavy_thinking_budget_tokens` | int | `0` | 論理層の**拡張思考**トークン予算。0=無効 |
| `reasoning_effort` | Effort | `"low"` | 回答生成（`ReasoningTool`）の思考の深さ |
| `groundedness_effort` | Effort | `"low"` | 根拠検証（`GroundednessVerifier`。Support / Review 共用）の思考の深さ |
| `detect_effort` | Effort | `"low"` | Review ③ Detect の思考の深さ |
| `react_effort` | Effort | `"low"` | ReAct で次の検索を決める呼び出しの思考の深さ（`executor.react_enabled` のとき） |
| `prompt_addendum` | str | `""` | 回答生成のプロンプトへ足す業務方針。業界プロファイルがリクエストごとに入れる |
| `prompt_closing` | str | `""` | 【回答の構成ルール】の**後ろ**に置く最後の指示。担当範囲外の断りに使う（前に置くと構成ルールに負けて落ちた） |

> 💡 **effort**（`Effort` = `low` / `medium` / `high` / `xhigh` / `max`）は、思考を無効化できないモデル（既定モデルを含む）でだけ効く。
> 上げると費用と待ち時間が増える。2026-12-18 に回答生成と根拠検証を `medium` にして 5 問を比べたところ、どちらも 5 / 5 正解で
> 費用だけ約 7% 増えたので `low` のままにした。試すときは `GRACE_LLM_REASONING_EFFORT=medium` のように環境変数で渡す。

> 📝 **注意**: 既定 LLM は `claude-sonnet-5-5`。軽量用途では `claude-haiku-5-5` を環境変数 `GRACE_LLM_MODEL` で指定できます。APIキーは `ANTHROPIC_API_KEY`。

> ⚠️ **`heavy_thinking_budget_tokens` は `heavy_model` を設定していない間は効きません。**
> `heavy_thinking_budget()` が `heavy_model` 未設定時に 0 を返すためです
> （モデルを上げていないのに思考コストだけ増えるのを防ぐ）。§4 の同関数を参照。

### 5.2 EmbeddingConfig

Embedding（Gemini）の設定。

| キー | 型 | デフォルト値 | 説明 |
|-----|------|-------------|------|
| `provider` | str | `"gemini"` | Embeddingプロバイダー |
| `model` | str | `ModelConfig.EMBEDDING_MODEL`（= `"gemini-embedding-001"`） | Embeddingモデル |
| `dimensions` | int | `ModelConfig.EMBEDDING_DIMS`（= `3072`） | 埋め込み次元数 |

> ⚠️ **既定値は `config.py::ModelConfig`（Embedding の唯一の定義）から取る。**
> `config/grace_config.yml` の `embedding:` に `model` / `dimensions` を書かないこと。
> 書くとこの既定を素通りして二重定義になる（`tests/test_embedding_model_single_source.py` が検査）。

### 5.3 ConfidenceWeights

信頼度要素別の重み。

| キー | 型 | デフォルト値 | 説明 |
|-----|------|-------------|------|
| `search_quality` | float | `0.25` | 検索品質の重み |
| `source_agreement` | float | `0.20` | ソース一致度の重み |
| `llm_self_eval` | float | `0.25` | LLM自己評価の重み |
| `tool_success` | float | `0.15` | ツール成功度の重み |
| `query_coverage` | float | `0.15` | クエリ網羅度の重み |

### 5.4 ConfidenceThresholds

信頼度に応じた介入閾値。

| キー | 型 | デフォルト値 | 説明 |
|-----|------|-------------|------|
| `silent` | float | `0.9` | サイレント実行の閾値 |
| `notify` | float | `0.7` | 通知の閾値 |
| `confirm` | float | `0.4` | 確認要求の閾値 |

### 5.5 ConfidenceConfig

信頼度計算全体の設定。

| キー | 型 | デフォルト値 | 説明 |
|-----|------|-------------|------|
| `weights` | ConfidenceWeights | `ConfidenceWeights()` | 要素別重み |
| `thresholds` | ConfidenceThresholds | `ConfidenceThresholds()` | 介入閾値 |
| `groundedness_enabled` | bool | `True` | 根拠妥当性を主成分にするか |
| `groundedness_weight` | float | `0.6` | 支持率（主成分）の重み |
| `self_eval_weight` | float | `0.25` | 自己評価（従）の重み |
| `coverage_weight` | float | `0.15` | 網羅度（従）の重み |
| `search_aux_weight` | float | `0.2` | 検索ベース集約値（補助）の重み |
| `calibration_path` | str | `"config/calibration.json"` | 較正パラメータの保存先 |
| `clarification_confidence` | float | `0.3` | 最終回答が無く `ask_user` で終わる計画の全体信頼度。0.4 未満なので ESCALATE になる |
| `groundedness_coverage_strength` | float | `0.3` | **支持率の網羅度減衰**の強さ（0=減衰なし） |
| `groundedness_coverage_target` | float | `0.8` | 減衰をかけ始める網羅度の目標値 |
| `groundedness_exclude_absence_claims` | bool | `True` | 「〜は情報源に記載がない」型の主張（答えられない部分を断る文）を、支持率・判定率の母数から外す（`confidence.py::is_absence_claim`） |

> 📝 **支持率の網羅度減衰**: `support_rate` は
> `supported / (supported + contradicted)` で neutral を分母から外すため、
> **判定できた主張が少ないほど値が楽観的に振れます**（1 主張だけ supported なら 1.00）。
> 網羅度が `groundedness_coverage_target` に届かない場合に支持率を減衰させて
> この偏りを補正します。実装は `confidence.py::damp_support_rate`（Support の `executor.py::_damp_support_rate` と
> Review の ④ Ground の両方がこれを呼ぶ）。

### 5.6 InterventionConfig

| キー | 型 | デフォルト値 | 説明 |
|-----|------|-------------|------|
| `default_timeout` | int | `300` | 介入のデフォルトタイムアウト秒（5分） |
| `auto_proceed_on_timeout` | bool | `False` | タイムアウト時に自動続行するか |
| `max_clarification_rounds` | int | `3` | 確認ラウンドの最大数 |
| `interactive` | bool | `True` | 真なら CONFIRM で一時停止して確認を求める（逐次実行のとき）。ブロッキング実行（`execute_plan`）は CONFIRM では止まらない（ESCALATE は止まる） |

### 5.7 ReplanConfig

| キー | 型 | デフォルト値 | 説明 |
|-----|------|-------------|------|
| `max_replans` | int | `3` | 最大リプラン回数 |
| `confidence_threshold` | float | `0.4` | リプラン発動の信頼度閾値 |
| `partial_replan_threshold` | float | `0.6` | 部分リプランの閾値 |
| `cooldown_seconds` | int | `5` | リプラン間のクールダウン秒 |

### 5.8 CostConfig

| キー | 型 | デフォルト値 | 説明 |
|-----|------|-------------|------|
| `daily_limit_usd` | float | `10.0` | 1日あたりのコスト上限（⚠️ 未使用。どこからも読まれない） |
| `hourly_limit_usd` | float | `2.0` | 1時間あたりのコスト上限（⚠️ 未使用） |
| `per_query_limit_usd` | float | `0.50` | Support の 1 問の LLM 代の上限（0 = 上限なし）。[`usage.md`](./usage.md) が実行中に止める |
| `per_review_limit_usd` | float | `3.0` | Review の 1 文書の LLM 代の上限（0 = 上限なし） |
| `warning_threshold` | float | `0.8` | 警告を出す上限到達率（⚠️ 未使用） |

### 5.9 ErrorConfig

| キー | 型 | デフォルト値 | 説明 |
|-----|------|-------------|------|
| `max_retries` | int | `3` | 最大リトライ回数 |
| `retry_delay_base` | float | `1.0` | リトライ待機の基準秒 |
| `retry_delay_max` | float | `30.0` | リトライ待機の最大秒 |
| `exponential_backoff` | bool | `True` | 指数バックオフを使うか |

### 5.10 LoggingConfig

| キー | 型 | デフォルト値 | 説明 |
|-----|------|-------------|------|
| `level` | str | `"INFO"` | ログレベル |
| `format` | str | `"%(asctime)s - %(name)s - %(levelname)s - %(message)s"` | ログフォーマット |
| `file` | str | `"logs/grace.log"` | ログ出力ファイル |
| `max_size_mb` | int | `100` | ログファイルの最大サイズ（MB） |
| `backup_count` | int | `5` | ローテーション保持数 |

### 5.11 QdrantConfig

| キー | 型 | デフォルト値 | 説明 |
|-----|------|-------------|------|
| `url` | str | `"http://localhost:6333"` | Qdrant接続URL |
| `collection_name` | str | `"customer_support_faq"` | デフォルトコレクション名 |
| `search_limit` | int | `5` | 検索結果の取得件数 |
| `score_threshold` | float | `0.35` | 検索スコア下限 |
| `rag_sufficient_score` | float | `0.64` | RAG結果が十分と判断するスコア（未満ならweb_search動的実行・以上は LLM の適合性チェック）。**`executor.reasoning_min_rag_score` 以下にする**（2026-10-04 まで 0.7 で、採用した社内ナレッジがあるのに 0.64〜0.7 で無条件に Web も検索していた。`tests/test_web_search_toggle.py`）。実データでの分布は `scripts/measure_rag_threshold.py` で測る |
| `restrict_to_collection` | bool | `False` | 真なら 1 つのコレクションだけを検索し、横断しない（計測用） |
| `search_priority` | list | `["wikipedia_ja", "livedoor", "cc_news", "japanese_text"]` | 検索優先コレクション順 |
| `allowed_collections` | list | `[]` | 検索してよいコレクション（部分一致。空は制限なし）。業界プロファイルがリクエストごとに入れる。**1 つも一致しなければ検索しない**（2026-12-21〜） |
| `excluded_collections` | list | `["cc_news", "fineweb", "wikipedia", "livedoor", "japanese_text"]` | 横断検索から常に外すコレクション（部分一致）。汎用コーパスはどんな質問にも 0.5〜0.6 台で当たるため。運用で yml を書き換える値（CLAUDE.md §3.1） |

### 5.12 WebSearchConfig

| キー | 型 | デフォルト値 | 説明 |
|-----|------|-------------|------|
| `backend` | str | `"serpapi"` | 検索バックエンド（duckduckgo/google_cse/serpapi） |
| `num_results` | int | `5` | 取得件数 |
| `language` | str | `"ja"` | 検索言語 |
| `timeout` | int | `30` | タイムアウト秒 |
| `max_retries` | int | `3` | タイムアウト・一時エラーのときに試す回数の合計 |
| `retry_backoff_seconds` | float | `2.0` | 再試行までの待ち時間の基準（待機 = この値 × 試行回数） |
| `fallback_backend` | str | `"duckduckgo"` | 主バックエンドが失敗・0 件のとき 1 度だけ試す代わり（`""` で無効） |
| `google_cse_api_key` | str | `""` | Google CSE APIキー（新規受付停止） |
| `google_cse_engine_id` | str | `""` | Google CSE エンジンID |
| `serpapi_api_key` | str | `""` | SerpAPI APIキー |
| `preferred_domains` | list | `[]` | **優先ドメイン**（接尾辞一致・W-1）。業界プロファイルから注入される |
| `preferred_domain_boost` | float | `0.15` | 一致した結果に足すスコア |

> ⚠️ **`preferred_domains` は絞り込みではなく加点です。** 一致した結果のスコアを
> `preferred_domain_boost` だけ底上げして上位へ並べ替えるだけで、**非一致の結果も残します**。
> 絞り込むと 0 件化 → 情報なし回答 → 誤エスカレの連鎖を招くためです。
> 実装は `tools.py::WebSearchTool._prefer_domains`。

### 5.13 ToolsConfig

| キー | 型 | デフォルト値 | 説明 |
|-----|------|-------------|------|
| `enabled` | list | `["rag_search", "web_search", "reasoning", "ask_user"]` | 有効ツール一覧 |
| `disabled` | list | `[]` | 恒久的に禁止するツール一覧 |

### 5.14 PlannerConfig

| キー | 型 | デフォルト値 | 説明 |
|-----|------|-------------|------|
| `force_llm_plan` | bool | `False` | 真なら、リプランの補足が無くても `Planner.create_plan` が LLM 計画生成を使う（GRACE-Support の最初の計画 `create_plan_for_topic` には効かない） |
| `step_timeout_seconds` | int | `30` | 生成する PlanStep のタイムアウト（秒） |
| `llm_plan_max_attempts` | int | `2` | LLM 計画生成のリトライ回数 |
| `plan_max_output_tokens` | int | `8192` | LLM 計画生成の最大出力トークン数 |

> 📝 `llm_plan_complexity_threshold` / `complexity_temperature` / `complexity_max_output_tokens` は 2026-10-29 に削除した。
> 複雑度の推定（文字列の加点と LLM 採点）をやめ、ルールベースの計画は複雑度 0.5 固定、LLM 計画はリプランか `force_llm_plan` のときだけにした。

### 5.15 ExecutorConfig

| キー | 型 | デフォルト値 | 説明 |
|-----|------|-------------|------|
| `fallback_chain` | Dict[str, str] | `{"rag_search": "web_search", "web_search": "ask_user"}` | フォールバック連鎖 |
| `parallel_search` | bool | `True` | 依存なし検索ステップを並列実行するか |
| `max_parallel_steps` | int | `4` | 並列実行ステップ数の上限 |
| `prefetch_final_evaluation` | bool | `True` | 回答生成（reasoning）の直後に、最終評価（自己評価・網羅度）と Groundedness 検証を**バックグラウンドで先行実行**する。`False` で従来どおり順番に実行（問題の切り分け用）。判定は `executor.py::_prefetch_enabled` |
| `react_enabled` | bool | `False` | 真なら Claude が検索結果を見て次の検索を決める（ReAct。[`executor.md`](./executor.md) §4.1.5）。偽は計画どおり |
| `reasoning_min_rag_score` | float | `0.64` | 社内検索の結果を根拠に採る下限。Embedding を変えたら測り直す |
| `react_max_iterations` | int | `8` | ReAct のやり取りの回数と、検索の合計の両方の上限 |
| `relevance_check_model` | str | `""` | **RAG 適合性チェックのモデルを明示指定**（M-3・A/B や巻き戻し用）。空なら `llm.light_model` → `llm.model` の順にフォールバック |

> 📝 **RAG 適合性チェックを軽量モデルへ（M-3）**: 検索結果が問いに答えているかの判定は
> 事項ごとの短い判定だけなので、論理層モデルを使っていません（[`relevance.md`](./relevance.md)）。
> 主モデルを使っていた頃はこの判定 1 回に数秒かかり、**十分だった RAG 経路を捨てて
> Web 検索へ落とす原因**になっていました（実測）。
>
> 解決順は次の 3 段です（`executor.py::_relevance_check_model`）。
> 1. `executor.relevance_check_model`（明示指定）
> 2. `llm.light_model`（**既定**。`claude-haiku-5-5`）
> 3. `llm.model`（軽量モデルが未設定の環境向けの最終フォールバック）
>
> つまり**既定でも軽量モデルが使われる**ため、通常はこのフィールドを設定する必要はありません。

### 5.16 ConfigLoader クラス定数

| 定数名 | デフォルト値 | 説明 |
|-------|-------------|------|
| `DEFAULT_CONFIG_PATH` | `<リポジトリ直下>/config/grace_config.yml`（`Path(__file__).resolve().parents[1]` から組み立てた絶対パス） | デフォルト設定ファイルパス。⚠️ 2026-10-15 までは相対パス `"config/grace_config.yml"` で、作業ディレクトリがリポジトリ直下でないと（PyCharm の既定・`tests/usage/` から実行など）見つからず、クラス既定値で黙って動いた |
| `ENV_PREFIX` | `"GRACE_"` | 環境変数上書きのプレフィックス |


---

## 6. エクスポート

`config.py` の `__all__`：

```python
__all__ = [
    # Config models
    "LLMConfig",
    "EmbeddingConfig",
    "ConfidenceWeights",
    "ConfidenceThresholds",
    "ConfidenceConfig",
    "InterventionConfig",
    "ReplanConfig",
    "CostConfig",
    "ErrorConfig",
    "LoggingConfig",
    "QdrantConfig",
    "WebSearchConfig",
    "ToolsConfig",
    "GraceConfig",

    # Loader
    "ConfigLoader",

    # Functions
    "get_config",
    "reload_config",
    "reset_config",
]
```

> 📝 **注意**: `grace/__init__.py` からは `GraceConfig`・`get_config`・`reload_config` がパッケージレベルで再エクスポートされます。

---

## 7. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-06-16 | 初版作成（`config.py` の実装に基づく全設定モデル・ローダー・シングルトン関数を文書化） |
| 1.1 | 2026-08-01 | 実装（07-26〜27）へ追随。`LLMConfig` に `heavy_model` / `heavy_thinking_budget_tokens`（M-1 論理層）、`ConfidenceConfig` に `groundedness_coverage_strength` / `groundedness_coverage_target`（支持率の網羅度減衰）、`WebSearchConfig` に `preferred_domains` / `preferred_domain_boost`（W-1・**加点であって絞り込みではない**）、`ExecutorConfig` に `relevance_check_model`（M-3 軽量モデル）を追加。§3.2 と §4.5 に `resolve_heavy_model` / `heavy_thinking_budget` を追記し、`heavy_model` 未設定時に思考予算が 0 になる意図的な仕様を明記 |
| 1.2 | 2026-09-04 | **`CodeExecuteConfig` と `MemoryConfig` が未記載**だった（AST 照合）ので追加。`GraceConfig` のフィールド表にも 2 行が欠けており、実装は 15 フィールドなのに文書は 13 しか載せていなかった。§3.1 に「ネストされたドメイン設定モデル」の一覧を新設し、§4.1 の直後に両モデルのフィールド表を追加した |
| 1.4 | 2026-09-24 | 使用例を IPO 詳細の冒頭（`### 4.1 使用例`）へ移し、末尾の「## 6. 使用例」章を削除（基本フォーマット `a_class_method_md_format.md` v1.6〜 §6.1 に準拠。2026-09-24）。IPO の小節を 4.2 以降へ繰り下げ、後続の章番号を 1 つ繰り上げた。文書内の `§4.x` 参照も追随。現在の既定モデルの記載 `claude-sonnet-4-6` を実装（`grace/config.py` の `LLMConfig.model` = `claude-sonnet-5`）に合わせて是正した（CLAUDE.md §9.3。旧既定は履歴の記述にだけ残す） |
| 1.5 | 2026-09-26 | Embedding を `gemini-embedding-2` へ変更し、モデル名の定義を `config.py::ModelConfig.EMBEDDING_MODEL` の 1 箇所へ集約（2026-09-26）。`EmbeddingConfig` の既定値を `ModelConfig` 参照にし、`grace_config.yml` から `model` / `dimensions` を外した |
| 1.6 | 2026-09-26 | Embedding を `gemini-embedding-001` に戻したのに追随（2026-09-26。同日に一度 `gemini-embedding-2` へ変えたが、既存の Qdrant コレクションと grace_v2_local（同じ Qdrant を共用）をそのまま使うため戻した。定義は `config.py::ModelConfig.EMBEDDING_MODEL`） |
| 1.7 | 2026-09-29 | 設定を 2 つ追加。`executor.prefetch_final_evaluation`（既定 true。回答生成の直後に最終評価と Groundedness 検証を先行実行する）、`confidence.groundedness_exclude_absence_claims`（既定 true。「記載がない」型の主張を Groundedness の母数から外す） |
| 1.8 | 2026-10-04 | `qdrant.rag_sufficient_score` の既定を 0.7 → 0.64（`executor.reasoning_min_rag_score` と同じ）にした |
| 1.9 | 2026-10-05 | 計測スクリプトを `scripts/measure_rag_threshold.py` に一本化したのに追随 |
| 1.10 | 2026-10-06 | 現在の既定モデルの記載 `claude-sonnet-5` を実装（`grace/config.py` の `LLMConfig.model` / `grace/llm_compat.py` の `DEFAULT_ANTHROPIC_MODEL` = `claude-sonnet-5-5`）に合わせて是正（2026-10-06。CLAUDE.md §9.3。旧既定は履歴の記述にだけ残す） |
| 1.11 | 2026-10-06 | 設定一覧の表に、v1.7 で追加した 2 設定（`executor.prefetch_final_evaluation` / `confidence.groundedness_exclude_absence_claims`）が載っていなかったのを補った（変更履歴にだけ書かれていた）。§5.5 の網羅度減衰の実装の所在を `executor.py::_damp_support_rate` から `confidence.py::damp_support_rate`（Support / Review 共通。executor 側は委譲するだけ）へ是正。v1.10 の行に日付列が抜けて表が崩れていたのを直した |
| 1.12 | 2026-10-06 | 冒頭の注記にあった行番号参照 `config.py:411` を、シンボル参照 `config.py::GeminiConfig` の docstring へ改めた。行 411 は現在 `get_dataset_dict` の位置で、参照先とずれていた（行番号は書かない規則。grace_v2_local の `backend/docs/docs_audit.md` §5.2 の再測定で発見） |
| 1.13 | 2026-10-08 | 軽量モデルを Haiku 4.5（`claude-haiku-4-5` / `claude-haiku-4-5-20251001`）から Claude Haiku 5.5（`claude-haiku-5-5`）へ変更したのに追随 |
| 1.14 | 2026-10-10 | テストの所在を `backend/tests/` からリポジトリ直下の `tests/` へ移したのに追随（パス・コマンド・import の表記） |
| 1.15 | 2026-10-10 | §4.1 使用例を処理パターン 4 通り（読む・リクエスト単位で書き換える・環境変数で上書き・モデルの層の解決）に書き直し、実行して出力を確かめた。セクション名に `_` を含む設定は環境変数で上書きできないこと、`get_config(config_path)` のパスは最初の 1 回だけ効くことを注記した |
| 1.16 | 2026-10-12 | backend/docs/ の横断文書の廃止（2026-10-12）に追随し、参照先を backend/app/docs/README_app.md・backend/app/api/docs/README_api.md・backend/app/core/docs/core_process_flow.md などへ付け替えた |
| 1.17 | 2026-10-14 | 索引の改名（backend/app/docs/README_app.md → README_backend_app.md）に合わせて参照を付け替えた |
| 1.18 | 2026-10-14 | 既定モデル名を config.py::ModelConfig（DEFAULT_MODEL / LIGHT_MODEL）の 1 か所にまとめたのに追随 |
| 1.19 | 2026-10-15 | `ConfigLoader.DEFAULT_CONFIG_PATH` をリポジトリ直下からの絶対パスにした（作業ディレクトリに関係なく yml を読む）。`qdrant.excluded_collections` は運用で yml を書き換える値として、`tests/test_config_file_and_memory.py` のクラス既定値との一致検査から外した（`OPERATIONAL_KEYS`）。§1.2・§4（`ConfigLoader`）・§5 を追随 |
| 1.20 | 2026-10-30 | `PlannerConfig` の `llm_plan_complexity_threshold`（と未記載の `complexity_temperature` / `complexity_max_output_tokens`）を削除したのに追随。§5.14 に抜けていた 3 キーを足した |
| 1.21 | 2026-12-17 | §5.8 `CostConfig` に `per_review_limit_usd` を追加し、`per_query_limit_usd` が実際に効くようになったこと・残りの 3 項目は未使用であることを書いた |
| 1.22 | 2026-12-18 | `LLMConfig` に用途別の effort（`reasoning_effort` / `groundedness_effort` / `detect_effort`）と `llm_effort()` を追加 |
| 1.23 | 2026-12-19 | `executor.react_enabled` の既定を偽にし、`llm.react_effort` を追加、`executor.react_complexity_threshold` を削除したのに追随（§5.15 に抜けていた ReAct の 2 項目も足した） |
| 1.24 | 2026-12-23 | 設定の表に抜けていた 11 項目を足した（`prompt_addendum`・`prompt_closing`・`clarification_confidence`・`interactive`・`restrict_to_collection`・`allowed_collections`・`excluded_collections`・`max_retries`・`retry_backoff_seconds`・`fallback_backend`・`reasoning_min_rag_score`） |
| 1.25 | 2026-12-29 | RAG 適合性チェックの答え方が変わったのに追随（YES / NO の 2 値 → 事項ごとの根拠と可否） |

---

## 付録: 依存関係図

```mermaid
flowchart LR
    CONFIG["config.py"]

    subgraph EXT["外部ライブラリ"]
        PYDANTIC["pydantic"]
        PYYAML["yaml"]
    end

    subgraph STD["標準ライブラリ"]
        OS["os"]
        LOGGING["logging"]
        PATHLIB["pathlib.Path"]
    end

    subgraph RES["外部リソース"]
        YAMLFILE["config/grace_config.yml"]
        ENVVARS["環境変数 GRACE_*"]
    end

    CONFIG --> PYDANTIC
    CONFIG --> PYYAML
    CONFIG --> OS
    CONFIG --> LOGGING
    CONFIG --> PATHLIB
    CONFIG --> YAMLFILE
    CONFIG --> ENVVARS
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class CONFIG,PYDANTIC,PYYAML,OS,LOGGING,PATHLIB,YAMLFILE,ENVVARS default
style EXT fill:#1a1a1a,stroke:#fff,color:#fff
style STD fill:#1a1a1a,stroke:#fff,color:#fff
style RES fill:#1a1a1a,stroke:#fff,color:#fff
```
