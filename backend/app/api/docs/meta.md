# api/meta.py - メタ情報 API ドキュメント

**Version 1.15** | 最終更新: 2026-12-23

> **本書の位置づけ**: `backend/app/api/meta.py`（モデル一覧 / 業界プロファイル / ルールセット一覧・ヘルスチェック）の **IPO リファレンス**。
> 引くための文書であり、**設計の「なぜ」と処理の流れは上位の文書が正本**である。
>
> | 知りたいこと | 参照先 |
> |---|---|
> | エンドポイント一覧 | [`README_backend_api.md` §4.0](README_backend_api.md) |
> | プロファイル・ルールセットの中身 | [`verticals.md`](../../core/docs/verticals.md)・[`rulesets.md`](../../core/docs/rulesets.md) |
> | モデル選択の方針・上書き範囲 | [`README_backend_app.md` §4.3.2](../../docs/README_backend_app.md) |
> | API キーの扱い | [`README_backend_app.md` §4.3.4](../../docs/README_backend_app.md) |
> | 文書全体の地図 | [`README_backend_app.md`](../../docs/README_backend_app.md) |

---

## 目次

1. [概要](#概要)
2. [アーキテクチャ構成図](#1-アーキテクチャ構成図)
3. [モジュール構成図](#2-モジュール構成図)
4. [クラス・関数一覧表](#3-クラス関数一覧表)
5. [クラス・関数 IPO詳細](#4-クラス関数-ipo詳細)
   - [使用例](#41-使用例)
6. [使用例](#5-使用例)
7. [エクスポート](#6-エクスポート)
8. [変更履歴](#7-変更履歴)
9. [付録: 依存関係図](#付録-依存関係図)

---

## 概要

`backend/app/api/meta.py` は、GRACE-Support の**メタ情報 API**（業界プロファイル一覧・
ヘルスチェック）を提供する FastAPI ルーターモジュール。UI のプロファイルセレクタ用に
組み込み業界プロファイル（`PROFILES`）を返す `GET /api/verticals`、組み込みルールセット
（`RULESETS`）を返す `GET /api/rulesets`、稼働確認・実行前提（APIキー設定有無）を返す
`GET /api/health`、モデルセレクタの選択肢を返す `GET /api/models`、既定モデルの
**解決後**の値を返す `GET /api/model` の 5 エンドポイントを定義する。

LLM は Anthropic Claude（`ANTHROPIC_API_KEY`）、Embedding は Gemini（`GOOGLE_API_KEY`）を
使うため、health は両キーの設定有無を返す。

### 主な責務

- 組み込み業界プロファイル一覧の提供（`GET /api/verticals`）
- 組み込みルールセット一覧の提供（`GET /api/rulesets`）
- 稼働確認と API キー設定有無の可視化（`GET /api/health`）
- モデルセレクタの選択肢の提供（`GET /api/models`）
- 既定モデルの解決結果の提供（`GET /api/model`）

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | 組み込み業界プロファイル一覧の提供 | `api/meta.py::list_verticals` → `core/verticals.py` | `PROFILES` を `VerticalInfo`（`schemas.py`）へ整形 |
| 2 | 組み込みルールセット一覧の提供 | `api/meta.py::list_rulesets` → `core/rulesets.py` | `RULESETS` を `RuleSetInfo`（`schemas.py`）へ整形。ルール本文は返さず件数と対象法令だけを出す |
| 3 | 稼働確認と API キー設定有無の可視化 | `api/meta.py::health` | `os.getenv` で `ANTHROPIC_API_KEY` / `GOOGLE_API_KEY` の有無を返す（スキーマなしの dict） |
| 4 | モデルセレクタの選択肢の提供 | `api/meta.py::list_models` → `config.py` | `get_selectable_models()` に単価・上限を添えて `ModelChoice`（`schemas.py`）で返す |
| 5 | 既定モデルの解決結果の提供 | `api/meta.py::current_model` → `grace/config.py` | 解決後の `llm.*` と、チャンキング・Q/A 生成のスキーマ既定値を `ModelInfo`（`schemas.py`）で返す |

### 主要機能一覧

| 機能 | 説明 |
|------|------|
| `router` | `APIRouter(prefix="/api")` |
| `list_models()` | GET /models（モデルセレクタの選択肢） |
| `current_model()` | GET /model（既定モデルの解決結果） |
| `list_verticals()` | GET /verticals（業界プロファイル一覧） |
| `list_rulesets()` | GET /rulesets（ルールセット一覧） |
| `health()` | GET /health（稼働確認＋APIキー有無） |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体構成

```mermaid
flowchart TB
    subgraph CLIENT["クライアント層"]
        FE["React フロント（セレクタ／起動時チェック）"]
    end

    subgraph MODULE["api/meta.py"]
        M["GET /models"]
        MD["GET /model"]
        V["GET /verticals"]
        R["GET /rulesets"]
        H["GET /health"]
    end

    subgraph SOURCE["データ源"]
        PROF["core/verticals.PROFILES"]
        RULES["core/rulesets.RULESETS"]
        ENV["環境変数（ANTHROPIC/GOOGLE キー）"]
        SCH["schemas.VerticalInfo / RuleSetInfo"]
        MCFG["config.get_selectable_models / ModelConfig"]
        GCFG["grace.config.get_config().llm"]
    end

    FE --> M
    FE --> MD
    M --> MCFG
    MD --> GCFG
    MD --> MCFG
    FE --> V
    FE --> R
    FE --> H
    V --> PROF
    V --> SCH
    R --> RULES
    R --> SCH
    H --> ENV
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class FE,M,MD,V,R,H,PROF,RULES,ENV,SCH,MCFG,GCFG default
style CLIENT fill:#1a1a1a,stroke:#fff,color:#fff
style MODULE fill:#1a1a1a,stroke:#fff,color:#fff
style SOURCE fill:#1a1a1a,stroke:#fff,color:#fff
```

### 1.2 データフロー

0. フロント（全タブ）が起動時に `GET /api/models` / `GET /api/model` を取得し、
   モデルセレクタと「（既定値: …）」表示を構築
1. フロント（Support タブ）が起動時に `GET /api/verticals` でプロファイル一覧を取得しセレクタを構築
1b. フロント（Review タブ）が起動時に `GET /api/rulesets` でルールセット一覧を取得しセレクタを構築
2. `GET /api/health` で稼働確認と APIキー設定有無を確認（未設定なら注意表示）

---

## 2. モジュール構成図

### 2.1 内部モジュール構成

```mermaid
flowchart TB
    subgraph ROUTER["APIRouter (/api)"]
        LM["list_models()"]
        CM["current_model()"]
        LV["list_verticals()"]
        LR["list_rulesets()"]
        HE["health()"]
    end

    subgraph DEPS["依存"]
        PROF["PROFILES"]
        RSET["RULESETS"]
        VI["VerticalInfo"]
        RSI["RuleSetInfo"]
        OS["os.getenv"]
        SEL["get_selectable_models()"]
        MC["ModelConfig（単価・上限）"]
        GC["get_config().llm"]
    end

    LM --> SEL
    LM --> MC
    CM --> GC
    CM --> MC
    LV --> PROF
    LV --> VI
    LR --> RSET
    LR --> RSI
    HE --> OS
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class LM,CM,LV,LR,HE,PROF,RSET,VI,RSI,OS,SEL,MC,GC default
style ROUTER fill:#1a1a1a,stroke:#fff,color:#fff
style DEPS fill:#1a1a1a,stroke:#fff,color:#fff
```

### 2.2 外部依存関係

| ライブラリ | バージョン | 用途 |
|-----------|-----------|------|
| `fastapi` | >=0.115.6 | `APIRouter` |
| `os` | 標準 | 環境変数（APIキー）の参照 |
| `typing` | 標準 | `Dict` / `List` |

### 2.3 内部依存モジュール

| モジュール | 用途 |
|-----------|------|
| `backend.app.core.verticals` | `PROFILES`（業界プロファイル辞書） |
| `backend.app.core.rulesets` | `RULESETS`（ルールセット辞書） |
| `backend.app.schemas` | `VerticalInfo` / `RuleSetInfo` / `ModelChoice` / `ModelInfo`（出力スキーマ）、`ChunkingRequest` / `QaGenerationRequest`（データ準備側の既定値の引き元） |
| `config`（トップレベル） | `get_selectable_models()` / `ModelConfig`（選択肢・単価・上限） |
| `grace.config` | `get_config().llm`（既定モデルの解決結果） |

---

## 3. クラス・関数一覧表

### 3.1 クラス一覧

本モジュールにクラス定義はない（`router` はモジュールレベルの `APIRouter`）。

### 3.2 関数一覧（エンドポイント）

| 関数名 | メソッド/パス | 概要 |
|-------|--------------|------|
| `list_models()` | GET /models | 選択可能なモデルを単価・上限つきで返す |
| `current_model()` | GET /model | サーバーの既定モデル（解決後）を返す |
| `list_verticals()` | GET /verticals | 組み込み業界プロファイルを返す |
| `list_rulesets()` | GET /rulesets | 組み込みルールセットを返す |
| `health()` | GET /health | 稼働確認とAPIキー設定有無を返す |

---

## 4. クラス・関数 IPO詳細

### 4.1 使用例

| # | パターン | いつ使うか | 例 |
|---|---------|-----------|----|
| 1 | **基本**: 起動確認と、Support / Review のセレクタの選択肢を取る | 画面の初期表示と同じ順で確かめる | 4.1.1 |
| 2 | プロファイル 1 件の中身を見る | 業界プロファイルの公開範囲を確かめる | 4.1.2 |
| 3 | モデルの選択肢と既定値を取る（`/api/models` / `/api/model`） | ヘッダーのモデルセレクタ・データ管理タブの既定値 | 4.1.3 |

> 📝 **確かめ方（2026-10-11）**: 4.1.1〜4.1.3 はすべて `PYTHONPATH=. python3 <例>.py` で実行した（API キーを入れていない環境。Qdrant・LLM は使わない）。

#### 4.1.1 基本的なワークフロー（起動確認とメタ取得）

> 📌 **`TestClient` を使うとサーバを起動せずに試せる**（実 API キー・Qdrant 不要の範囲）。
> 実サーバへ投げるなら `./run_dev.sh` の後に `curl http://localhost:8000/...`。

```python
from fastapi.testclient import TestClient
from backend.app.main import app

c = TestClient(app)

# 1. ヘルスチェック（API キー設定の有無が分かる。キーの値は返さない）
print(c.get("/api/health").json())

# 2. 業界プロファイル一覧（基本版タブ以外のセレクタが読む）
print([v["id"] for v in c.get("/api/verticals").json()])

# 3. ルールセット一覧（GRACE-Review のセレクタが読む）
print([r["id"] for r in c.get("/api/rulesets").json()])

# 出力例（.env 未設定の環境で実測）:
# {'status': 'ok', 'anthropic_api_key': False, 'google_api_key': False}
# ['gov', 'saas', 'ec']
# ['ec_ad']
```

> ⚠️ **`status` は API キーが無くても `ok`** である。キーの有無は `anthropic_api_key` /
> `google_api_key` の真偽値で示す（起動の可否とキーの有無は別問題なので分けている）。

#### 4.1.2 プロファイル 1 件に含まれるフィールド

```python
from fastapi.testclient import TestClient
from backend.app.main import app

v = TestClient(app).get("/api/verticals").json()[0]
print(sorted(v))

# 出力例:
# ['action_map', 'collections', 'confirm_th', 'escalate_keywords', 'id', 'name',
#  'notify_th', 'prompt_addendum', 'require_identity']
```

> `prompt_addendum` は**業界固有の方針だけ**を返す（共通の `SCOPE_POLICY` は含まない）。
> 実際に注入されるのは `build_prompt_addendum()` が合成した文字列
> （[`core/docs/verticals.md` §4.1.3](../../core/docs/verticals.md#41-使用例)）。

#### 4.1.3 モデルの選択肢と既定値

```python
from fastapi.testclient import TestClient
from backend.app.main import app

c = TestClient(app)
print([m["id"] for m in c.get("/api/models").json()])
info = c.get("/api/model").json()
print({k: info[k] for k in ("model", "light_model", "chunking_model", "qa_model")})
print(c.get("/api/models").json()[2])
print({r["id"]: r["rule_count"] for r in c.get("/api/rulesets").json()})

# 実行結果:
# ['claude-fable-5-1', 'claude-opus-5-5', 'claude-sonnet-5-5', 'claude-haiku-5-5']
# {'model': 'claude-sonnet-5-5', 'light_model': 'claude-haiku-5-5', 'chunking_model': 'claude-haiku-5-5', 'qa_model': 'claude-sonnet-5-5'}
# {'id': 'claude-sonnet-5-5', 'input_price': 0.002, 'output_price': 0.01, 'context_window': 1000000, 'max_output': 128000}
# {'ec_ad': 23}
```

> 📌 `/api/models` は `config.py::get_selectable_models()` の 4 つだけ（旧既定・日付指定のエイリアスは出さない）。単価は 1K トークンあたりの USD。
> `/api/model` は**解決後**の値で、`model` / `light_model` は `config/grace_config.yml`、`chunking_model` / `qa_model` は
> `schemas.ChunkingRequest` / `QaGenerationRequest` の既定値から引く（フロントに既定値を焼き付けない）。Embedding はここに選択肢として出ない。


### 4.2 エンドポイント関数

#### `list_models`

**概要**: ヘッダーのモデルセレクタ用に、選択可能なモデルを単価・上限つきで返す。

```python
@router.get("/models", response_model=List[ModelChoice])
def list_models() -> List[ModelChoice]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| （なし） | - | - | 引数なし |

| 項目 | 内容 |
|------|------|
| **Input** | なし |
| **Process** | `get_selectable_models()` の各モデルに `ModelConfig.get_model_pricing()` / `get_model_limits()` を引いて `ModelChoice` へ整形 |
| **Output** | `List[ModelChoice]`: `{id, input_price, output_price, context_window, max_output}` |

**戻り値例**:
```python
[
    {"id": "claude-fable-5-1", "input_price": 0.01, "output_price": 0.05,
     "context_window": 1000000, "max_output": 128000},
    {"id": "claude-opus-5-5", "input_price": 0.004, "output_price": 0.02,
     "context_window": 1000000, "max_output": 128000},
    {"id": "claude-sonnet-5-5", "input_price": 0.002, "output_price": 0.01,
     "context_window": 1000000, "max_output": 128000},
    {"id": "claude-haiku-5-5", "input_price": 0.0001, "output_price": 0.0005,
     "context_window": 1000000, "max_output": 128000},
]
```

> ⚠️ **旧既定（`claude-sonnet-5` / `claude-sonnet-4-6`）と旧軽量 Haiku 4.5（`claude-haiku-4-5` /
> 日付指定 `claude-haiku-4-5-20251001`）は出てこない。** どちらも実在する有効な
> モデル名で `AVAILABLE_MODELS` には残っている（`CLAUDE.md` R1）。同じモデルが
> 2 行並ぶのを避けるため、**選択肢からだけ外している**。
>
> ⚠️ **Embedding も出てこない。** Gemini `gemini-embedding-001`（3072 次元）固定（定義は `config.py::ModelConfig.EMBEDDING_MODEL`）。

#### `current_model`

**概要**: サーバーが既定として使うモデルの**解決後**の値を返す。UI のヘッダー表示と、
セレクタの「（既定値: …）」に実名を出すために使う。

```python
@router.get("/model", response_model=ModelInfo)
def current_model() -> ModelInfo
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| （なし） | - | - | 引数なし |

| 項目 | 内容 |
|------|------|
| **Input** | なし |
| **Process** | `get_config().llm` から `model` / `light_model` / `heavy_model` を取り、データ準備側の既定は `ChunkingRequest` / `QaGenerationRequest` の**スキーマ既定値**から、Embedding は `ModelConfig.EMBEDDING_MODEL` / `EMBEDDING_DIMS` から引く |
| **Output** | `ModelInfo` |

**戻り値例**:
```python
{"model": "claude-sonnet-5-5", "light_model": "claude-haiku-5-5",
 "heavy_model": "", "chunking_model": "claude-haiku-5-5", "qa_model": "claude-sonnet-5-5",
 "embedding_model": "gemini-embedding-001", "embedding_dims": 3072}
```

> ⚠️ **`chunking_model` / `qa_model` は `model` と別物。** チャンク化は軽量モデルを
> 使うので、データ管理タブの「（既定値: …）」に `model` を出すと実際に走る
> モデルと違う名前を表示してしまう。

#### `list_verticals`

**概要**: UI のプロファイルセレクタ用に、組み込み業界プロファイル（`PROFILES`）を `VerticalInfo`
のリストで返す。

```python
@router.get("/verticals", response_model=List[VerticalInfo])
def list_verticals() -> List[VerticalInfo]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| （なし） | - | - | 引数なし |

| 項目 | 内容 |
|------|------|
| **Input** | なし |
| **Process** | `PROFILES.items()` を走査し、各 `VerticalProfile` を `VerticalInfo`（id/name/collections/escalate_keywords/action_map/require_identity/notify_th/confirm_th/prompt_addendum）へ整形 |
| **Output** | `List[VerticalInfo]`: 業界プロファイル一覧 |

**戻り値例**:
```python
[
    {"id": "gov", "name": "自治体",
     "collections": ["gov_faq_anthropic", "gov_laws_anthropic", "wikipedia_ja"],
     "escalate_keywords": ["法的", "訴訟", "減免", "個別", "例外", "不服"],
     "action_map": {"申請": "send_reply"}, "require_identity": false,
     "notify_th": 0.8, "confirm_th": 0.5, "prompt_addendum": "条例・公式案内に基づき…"},
    {"id": "saas", "name": "SaaS", ...},
    {"id": "ec", "name": "EC", "require_identity": true, ...}
]
```

```python
# 使用例
GET /api/verticals
# → [{"id": "gov", ...}, {"id": "saas", ...}, {"id": "ec", ...}]
```

#### `list_rulesets`

**概要**: UI のルールセットセレクタ用に、組み込みルールセットを返す。

```python
@router.get("/rulesets", response_model=List[RuleSetInfo])
def list_rulesets() -> List[RuleSetInfo]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| （なし） | - | - | 引数なし |

| 項目 | 内容 |
|------|------|
| **Input** | なし |
| **Process** | 1. `RULESETS` を走査<br>2. ルール件数・`always_check` 件数・対象法令（重複排除してソート）を集計<br>3. `RuleSetInfo` へ整形 |
| **Output** | `List[RuleSetInfo]` |

**戻り値例**:
```python
[
    {
        "id": "ec_ad",
        "name": "EC広告表示",
        "collections": ["ec_ad_rules_anthropic", "ec_policy_anthropic"],
        "rule_count": 23,
        "always_check_count": 7,
        "laws": ["医薬品医療機器等法", "景品表示法", "特定商取引法", "社内規程"],
        "critical_keywords": ["No.1", "NO.1", "ナンバーワン", "日本一", "世界一", "..."],
        "action_map": {"修正": "create_ticket", "差し戻し": "send_reply"},
        "notify_th": 0.85,
        "confirm_th": 0.6,
        "prompt_addendum": "景品表示法・特定商取引法・医薬品医療機器等法の条文に基づいて判定し、…",
        "separate_page_rules": ["代金の支払時期・方法", "商品の引渡時期", "事業者名・住所・連絡先"]
    }
]
```

```python
# 使用例
GET /api/rulesets
# → [{"id": "ec_ad", "rule_count": 23, ...}]
```

> **`RuleItem.description`（判定基準の本文）は返さない。** LLM プロンプト用で UI では
> 使わないため、件数と対象法令だけを出して選択の判断に足りる情報にとどめている。
> `rules` キー自体がレスポンスに存在しないことは `test_review_api.py` が固定している。

#### `health`

**概要**: 稼働確認と実行前提（APIキー設定有無）を可視化する。

```python
@router.get("/health")
def health() -> Dict[str, object]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| （なし） | - | - | 引数なし |

| 項目 | 内容 |
|------|------|
| **Input** | なし |
| **Process** | `os.getenv("ANTHROPIC_API_KEY")` / `os.getenv("GOOGLE_API_KEY")` の有無を bool 化して返す |
| **Output** | `Dict[str, object]`: `{status, anthropic_api_key, google_api_key}` |

**戻り値例**:
```python
{"status": "ok", "anthropic_api_key": true, "google_api_key": false}
```

```python
# 使用例
GET /api/health
# → {"status": "ok", "anthropic_api_key": true, "google_api_key": true}
```

---

## 5. 使用例

### 5.1 基本的なワークフロー（フロント起動時）

```text
0. GET /api/models  /  GET /api/model
   → [{"id": "claude-fable-5-1", ...}, {"id": "claude-opus-5-5", ...}, {"id": "claude-sonnet-5-5", ...}, {"id": "claude-haiku-5-5", ...}]
   → {"model": "claude-sonnet-5-5", "light_model": "claude-haiku-5-5", ...}
   （モデルセレクタの選択肢と「（既定値: …）」表示に反映）

1. GET /api/health
   → {"status": "ok", "anthropic_api_key": true, "google_api_key": true}
   （いずれか false なら「.env にキー未設定」を UI で警告）

2. GET /api/verticals（Support タブ）
   → [{"id": "gov", ...}, {"id": "saas", ...}, {"id": "ec", ...}]
   （プロファイルセレクタの選択肢に反映）

3. GET /api/rulesets（Review タブ）
   → [{"id": "ec_ad", "name": "EC広告表示", "rule_count": 23, ...}]
   （ルールセットセレクタの選択肢に反映）
```

---

## 6. エクスポート

`__all__` 定義はない。`main.py` が `meta.router` を `include_router()` する。

```python
router  # APIRouter(prefix="/api", tags=["meta"])
```

---

## 7. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-07-15 | 初版作成（GET /verticals・GET /health の IPO ドキュメント） |
| 1.1 | 2026-07-29 | `GET /api/rulesets` を追加（PR #41）。既存 2 エンドポイントは無変更 |
| 1.2 | 2026-09-15 | **§4.1「使用例」を新設**（2026-09-15）。ドキュメント規約 `a_class_method_md_format.md` §6.1 が IPO 詳細セクションの冒頭に必須としている代表ワークフローが欠落していた。起動確認（health / verticals / rulesets）とプロファイル 1 件のフィールド確認の 2 本を追加し、**実行して出力を確認した**（外部依存が要る例はその旨を明記）。旧 §4.1 は §4.2 へ繰り下げ |
| 1.3 | 2026-09-16 | 3 階建て再編（`reference/` へ移設）に伴い、冒頭へ**位置づけと上位文書への導線**を追加した |
| 1.4 | 2026-09-16 | `GET /api/models` / `GET /api/model` を追加（モデルセレクタ）。構成図・一覧表・IPO 詳細・使用例を追随させた |
| 1.5 | 2026-09-23 | `GET /api/models` の戻り値例を 4 件へ更新（`claude-fable-5-1` / `claude-opus-5-5` を追加、`claude-opus-5` を外した） |
| 1.6 | 2026-09-26 | Embedding を `gemini-embedding-2` へ変更し、モデル名の定義を `config.py::ModelConfig.EMBEDDING_MODEL` の 1 箇所へ集約（2026-09-26）。`GET /api/model` の戻り値に `embedding_model` / `embedding_dims` を追加（データ管理タブ「③ Qdrant 登録」の注記に実名を出すため。選択肢ではない） |
| 1.7 | 2026-09-26 | Embedding を `gemini-embedding-001` に戻したのに追随（2026-09-26。同日に一度 `gemini-embedding-2` へ変えたが、既存の Qdrant コレクションと grace_v2_local（同じ Qdrant を共用）をそのまま使うため戻した。定義は `config.py::ModelConfig.EMBEDDING_MODEL`） |
| 1.8 | 2026-10-08 | 軽量モデルを Haiku 4.5（`claude-haiku-4-5` / `claude-haiku-4-5-20251001`）から Claude Haiku 5.5（`claude-haiku-5-5`）へ変更したのに追随 |
| 1.9 | 2026-10-08 | `GET /api/models` / `GET /api/model` の戻り値例とワークフロー例の既定・選択肢を実装どおり `claude-sonnet-5` → `claude-sonnet-5-5` へ是正。選択肢に出ない旧既定に `claude-sonnet-5` を追記 |
| 1.10 | 2026-10-10 | 概要の「各責務対応のモジュール」を「主な責務」と 1:1 に揃えた（枝番 `1b` と、責務でない「出力スキーマ」行をやめ、スキーマは各行の説明へ移した）。変更履歴を 3 列へ移した |
| 1.11 | 2026-10-11 | `backend/docs/reference/api_meta.md` から移した（`a_cross_doc_md_format.md` §1.1.2。リンクを付け替えた）。§4.1.3（`/api/models` / `/api/model`）を追加して実行で確かめた。§5.1 の `rule_count` を 21 → 23 に是正。§4.2 の戻り値例も `rule_count` 23・`always_check_count` 7・`laws` に社内規程を実装どおりに是正 |
| 1.12 | 2026-10-12 | backend/docs/ の横断文書の廃止（2026-10-12）に追随し、参照先を backend/app/docs/README_app.md・backend/app/api/docs/README_api.md・backend/app/core/docs/core_process_flow.md などへ付け替えた |
| 1.13 | 2026-10-14 | 索引の改名（frontend/docs/README.md → README_frontend.md、README_api.md → README_backend_api.md、README_core.md → README_backend_core.md）に合わせて参照を付け替えた |
| 1.14 | 2026-10-14 | 索引の改名（backend/app/docs/README_app.md → README_backend_app.md）に合わせて参照を付け替えた |
| 1.15 | 2026-12-23 | `/api/rulesets` に `separate_page_rules`（表記が別ページにあるときに判定しない項目の名前）を追加 |

---

## 付録: 依存関係図

```mermaid
flowchart LR
    META["api/meta.py"]

    subgraph FASTAPI["fastapi"]
        AR["APIRouter"]
    end

    subgraph STD["標準ライブラリ"]
        OS["os"]
        TY["typing"]
    end

    subgraph INTERNAL["backend.app ほか"]
        PROF["core.verticals（PROFILES）"]
        VI["schemas（VerticalInfo / ModelChoice / ModelInfo）"]
        CFG["config（get_selectable_models / ModelConfig）"]
        GCFG["grace.config（get_config）"]
    end

    META --> AR
    META --> OS
    META --> TY
    META --> PROF
    META --> VI
    META --> CFG
    META --> GCFG
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class META,AR,OS,TY,PROF,VI,CFG,GCFG default
style FASTAPI fill:#1a1a1a,stroke:#fff,color:#fff
style STD fill:#1a1a1a,stroke:#fff,color:#fff
style INTERNAL fill:#1a1a1a,stroke:#fff,color:#fff
```
