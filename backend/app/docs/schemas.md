# schemas.py - API スキーマ（Pydantic）ドキュメント

**Version 1.24** | 最終更新: 2026-12-23

> **本書の位置づけ**: `backend/app/schemas.py`（API のリクエスト / レスポンス / イベントの Pydantic スキーマ）の **IPO リファレンス**。
> 引くための文書であり、**設計の「なぜ」と処理の流れは上位の文書が正本**である。
>
> | 知りたいこと | 参照先 |
> |---|---|
> | エンドポイント一覧・SSE ワイヤ形式・`types.ts` 対応 | [`README_backend_api.md` §4](../api/docs/README_backend_api.md) |
> | SupportResult の各段での埋まり方 | [`core_process_flow.md` §1](../core/docs/core_process_flow.md) |
> | ReviewResult の各段での埋まり方 | [`core_process_flow.md` §2.6](../core/docs/core_process_flow.md) |
> | 文書全体の地図 | [`README_backend_app.md`](README_backend_app.md) |

---

## 目次

1. [概要](#概要)
2. [アーキテクチャ構成図](#1-アーキテクチャ構成図)
3. [モジュール構成図](#2-モジュール構成図)
4. [クラス・関数一覧表](#3-クラス関数一覧表)
5. [クラス・関数 IPO詳細](#4-クラス関数-ipo詳細)
6. [エクスポート](#5-エクスポート)
7. [変更履歴](#6-変更履歴)
8. [付録: 依存関係図](#付録-依存関係図)

---

## 概要

`backend/app/schemas.py` は、GRACE-Support Web API の**リクエスト / レスポンス / イベントの
Pydantic スキーマ**を定義するモジュール。FastAPI の `response_model` / リクエストボディ検証に
使われ、OpenAPI ドキュメントの型情報にもなる。

コア（`core/support_agent.py`）の `SupportResult`（dataclass）を JSON 化したものが
`SupportResultModel`、進捗イベント `SupportEvent` に通し番号・時刻を足した SSE 用の型が
`SupportEventModel`。API 層（`api/support.py` / `api/meta.py`）はこれらを介して入出力する。

### 主な責務

- GRACE-Support の問い合わせ起動リクエストと受付レスポンスを定義する
- HITL 承認リクエストと応答を定義する
- GRACE-Support の結果・ジョブ状態を定義する
- SSE イベントの形を定義する
- GRACE-Review の起動リクエストと結果・ジョブ状態を定義する
- メタ情報（業界プロファイル・ルールセット・モデル）の応答を定義する
- データ準備ジョブの起動リクエストとジョブ状態を定義する
- Qdrant 参照系（稼働確認・コレクション・入力ファイル）の応答を定義する
- 入力値の制約（`Field` の `min_length` / `ge` / `le`、`Literal` による列挙、`model` の検証）を付与する

### 各責務対応のモジュール

すべて `backend/app/schemas.py` に定義する。

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | Support の起動と受付 | `schemas.py::QueryRequest` / `QueryAccepted` | `POST /api/support/query` |
| 2 | HITL 承認 | `schemas.py::ConfirmRequest` / `ConfirmResponse` | Support / Review / データ準備の confirm で共用 |
| 3 | Support の結果・ジョブ状態 | `schemas.py::SupportResultModel` / `ActionRequestModel` / `QuestionClusterModel` / `JobStatusResponse` | `GET /api/support/result/{job_id}` |
| 4 | SSE イベント | `schemas.py::SupportEventModel` | `backend/app/core/support_agent.py::SupportEvent` 準拠。3 種のストリームで共用 |
| 5 | Review の起動と結果・ジョブ状態 | `schemas.py::ReviewRequest` / `SegmentModel` / `ReviewFindingModel` / `FindingSummaryModel` / `ReviewResultModel` / `ReviewJobStatusResponse` | `POST /api/review/submit`・`GET /api/review/result/{job_id}`。`Severity` / `FindingStatus` は `Literal` の型別名 |
| 6 | メタ情報 | `schemas.py::VerticalInfo` / `RuleSetInfo` / `ModelInfo` / `ModelChoice` | `GET /api/verticals` / `rulesets` / `model` / `models` |
| 7 | データ準備ジョブ | `schemas.py::ChunkingRequest` / `QaGenerationRequest` / `RegisterRequest` / `DeleteCollectionsRequest` / `DataJobStatusResponse` | `POST /api/chunking/run` ほか 4 本と `GET /api/data/result/{job_id}` |
| 8 | Qdrant 参照系 | `schemas.py::QdrantHealth` / `CollectionInfo` / `CollectionDetail` / `CollectionPoints` / `InputFileInfo` / `InputFileListResponse` | `GET /api/qdrant/*`・`GET /api/files` |
| 9 | 入力値の制約 | `schemas.py`（各モデルの `Field` / `Literal`）・`_validate_model_choice` | `vertical` / `ruleset` は `Literal` で列挙。Support / Review の `model` は `_validate_model_choice` で `get_selectable_models()` に無い値を 422（空文字は None へ正規化）。チャンキング / Q/A 生成の `model` は `_require_model_choice`（空文字も 422） |

### 主要機能一覧

| 機能 | 説明 |
|------|------|
| `QueryRequest` | POST /api/support/query のボディ（CLI 引数と 1:1） |
| `QueryAccepted` | ジョブ受付レスポンス（job_id / stream_url） |
| `ConfirmRequest` | HITL CONFIRM への応答（intervention_id / approve） |
| `ConfirmResponse` | 応答結果（resolved / not_found / not_waiting） |
| `ActionRequestModel` | アクション情報（action_type / args / requires_confirmation） |
| `SupportResultModel` | `SupportResult` の JSON 表現 |
| `JobStatusResponse` | GET /api/support/result/{job_id} |
| `SupportEventModel` | SSE で配信される進捗イベント |
| `VerticalInfo` | GET /api/verticals の 1 要素 |
| `ReviewRequest` | POST /api/review/submit のボディ |
| `SegmentModel` | 検査単位（原文オフセット付き） |
| `ReviewFindingModel` | 1 件の指摘 |
| `FindingSummaryModel` | 重大度・状態ごとの件数 |
| `ReviewResultModel` | `ReviewResult` の JSON 表現 |
| `ReviewJobStatusResponse` | GET /api/review/result/{job_id} |
| `RuleSetInfo` | GET /api/rulesets の 1 要素 |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体構成

```mermaid
flowchart TB
    subgraph CLIENT["クライアント層"]
        FE["React フロント / API クライアント"]
    end

    subgraph MODULE["schemas.py"]
        REQ["QueryRequest / ConfirmRequest"]
        RESP["QueryAccepted / ConfirmResponse / JobStatusResponse"]
        EVT["SupportEventModel / SupportResultModel / VerticalInfo"]
    end

    subgraph APILAYER["API 層"]
        SUP["api/support.py"]
        META["api/meta.py"]
    end

    subgraph CORE["コア"]
        SR["core.SupportResult / SupportEvent"]
    end

    FE --> REQ
    SUP --> REQ
    SUP --> RESP
    SUP --> EVT
    META --> EVT
    SR --> EVT
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class FE,REQ,RESP,EVT,SUP,META,SR default
style CLIENT fill:#1a1a1a,stroke:#fff,color:#fff
style MODULE fill:#1a1a1a,stroke:#fff,color:#fff
style APILAYER fill:#1a1a1a,stroke:#fff,color:#fff
style CORE fill:#1a1a1a,stroke:#fff,color:#fff
```

### 1.2 データフロー

1. フロントが `QueryRequest` を POST → API が検証し `QueryAccepted` を返す
2. SSE で `SupportEventModel`（seq/ts 付き）が逐次配信される
3. CONFIRM 到達時、フロントが `ConfirmRequest` を POST → `ConfirmResponse`
4. 完了後、`JobStatusResponse`（`SupportResultModel` 内包）で最終結果を取得

---

## 2. モジュール構成図

### 2.1 内部モジュール構成

```mermaid
flowchart TB
    subgraph REQ["リクエスト"]
        QR["QueryRequest"]
        CR["ConfirmRequest"]
    end

    subgraph RESP["レスポンス"]
        QA["QueryAccepted"]
        CRESP["ConfirmResponse"]
        JSR["JobStatusResponse"]
    end

    subgraph DATA["データモデル"]
        ARM["ActionRequestModel"]
        SRM["SupportResultModel"]
        SEM["SupportEventModel"]
        VI["VerticalInfo"]
    end

    ARM --> SRM
    SRM --> JSR
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class QR,CR,QA,CRESP,JSR,ARM,SRM,SEM,VI default
style REQ fill:#1a1a1a,stroke:#fff,color:#fff
style RESP fill:#1a1a1a,stroke:#fff,color:#fff
style DATA fill:#1a1a1a,stroke:#fff,color:#fff
```

### 2.2 外部依存関係

| ライブラリ | バージョン | 用途 |
|-----------|-----------|------|
| `pydantic` | >=2 | `BaseModel` / `Field` によるスキーマ定義・検証 |

### 2.3 内部依存モジュール

| モジュール | 用途 |
|-----------|------|
| （なし） | 純粋なスキーマ定義。コアの `SupportResult` / `SupportEvent` と構造を対応させる（import はしない） |

---

## 3. クラス・関数一覧表

### 3.1 クラス一覧

#### スキーマモデル（すべて `pydantic.BaseModel` 派生）

| モデル | 概要 |
|-------|------|
| `QueryRequest` | 問い合わせ起動リクエスト |
| `QueryAccepted` | ジョブ受付レスポンス |
| `ConfirmRequest` | HITL 応答リクエスト |
| `ConfirmResponse` | HITL 応答結果 |
| `ActionRequestModel` | アクション情報 |
| `SupportResultModel` | 結果（SupportResult の JSON 表現） |
| `JobStatusResponse` | ジョブ状態＋結果 |
| `SupportEventModel` | SSE 進捗イベント |
| `VerticalInfo` | 業界プロファイル情報 |
| `ModelChoice` | モデルセレクタの選択肢 1 件（単価・上限つき） |
| `ModelInfo` | 既定モデルの解決結果（ヘッダー表示・「（既定値: …）」用） |
| `QuestionClusterModel` | 0-(A) 質問分析のクラスタ（`main` ＋ `related`） |
| `LLMUsageTotals` / `LLMUsageModel` | LLM の使用量（集計 1 行 / 1 リクエスト分） |

#### GRACE-Review 用（v1.1 で追加）

| モデル | 概要 |
|-------|------|
| `ReviewRequest` | レビュー起動リクエスト |
| `SegmentModel` | 検査単位 |
| `ReviewFindingModel` | 指摘 1 件 |
| `FindingSummaryModel` | 件数サマリ |
| `ReviewResultModel` | 結果（ReviewResult の JSON 表現） |
| `ReviewJobStatusResponse` | ジョブ状態＋結果 |
| `RuleSetInfo` | ルールセット情報 |

> **Support と共用するモデル**: `QueryAccepted`（ジョブ受付）・`ConfirmRequest` /
> `ConfirmResponse`（HITL 応答）・`ActionRequestModel`（アクション情報）は
> Review でもそのまま使う。SSE イベントも形式が同一のため `SupportEventModel` を共用する。
> 新設したのは**結果まわりの型だけ**である。

#### データ準備用（チャンク化 / Q/A 生成 / Qdrant 登録・参照 / 削除）

リクエスト系（[`api/docs/data.md`](../api/docs/data.md) が使う）:

| モデル | 概要 |
|-------|------|
| `ChunkingRequest` | チャンク化の起動パラメータ（CLI 引数と 1:1） |
| `QaGenerationRequest` | チャンク済み CSV → Q/A 生成のパラメータ |
| `RegisterRequest` | Q/A CSV → Qdrant 登録のパラメータ |
| `DeleteCollectionsRequest` | コレクション削除のパラメータ |
| `DataJobStatusResponse` | データ準備ジョブの状態＋結果 |

参照系（[`api/docs/qdrant.md`](../api/docs/qdrant.md) が使う・読み取り専用）:

| モデル | 概要 |
|-------|------|
| `QdrantHealth` | Qdrant の稼働確認結果 |
| `CollectionInfo` | コレクション一覧の 1 件 |
| `CollectionDetail` | コレクション詳細（ベクトル設定＋データ元集計） |
| `CollectionPoints` | ポイントのプレビュー |
| `InputFileInfo` / `InputFileListResponse` | 入力ファイル候補 |

> 📝 **`QueryAccepted` / `ConfirmRequest` / `ConfirmResponse` はここでも共用する。**
> データ準備ジョブも Support / Review と同じジョブ基盤・SSE・HITL を通るため、
> 新設したのは**入力パラメータと参照系の型だけ**である。

### 3.2 関数一覧

| 関数 | 概要 |
|------|------|
| `_validate_model_choice(v)` | 省略可の `model` フィールド用。空文字・None は `None` へ正規化し、選択肢に無い値は 422 |
| `_require_model_choice(v)` | 必須の `model` フィールド用（チャンク化 / Q/A 生成）。**空文字も弾く** |

> ⚠️ **2 つある理由**: Support / Review の `model` は「未指定＝サーバーの既定値」で
> `None` を許すが、データ準備側は**スキーマ既定値を持つ必須フィールド**である。
> フロントは未選択なら `model` キーごと落として送る
> （`frontend/src/state/dataParams.ts::modelOverride`）ので、空文字が届くのは
> 送信側のバグ。既定値へ黙って倒さず 422 にする。

---

## 4. クラス・関数 IPO詳細

### 4.1 使用例

| # | パターン | いつ使うか | 例 |
|---|---------|-----------|----|
| 1 | **基本**: リクエストの検証（既定値・422 になる入力） | 画面やクライアントが送る JSON の形を確かめる | 4.1.1 |
| 2 | 応答モデルで結果を検証する（足りないキー・知らないキー） | runner が返す dict と API の応答の関係を確かめる | 4.1.2 |

> 📝 **確かめ方（2026-10-11）**: どちらも `PYTHONPATH=. python3 <例>.py` で実行した（Pydantic だけ。LLM・Qdrant は使わない）。
> API を通した 422 / 404 の例は [`api/docs/support.md` §4.1.2](../api/docs/support.md#41-使用例)。

#### 4.1.1 基本: リクエストの検証

FastAPI はリクエストの JSON をこのモデルで検証し、`ValidationError` を 422 にして返す。

```python
from pydantic import ValidationError

from backend.app.schemas import QueryRequest, ReviewRequest

# 1. 既定値（画面が送らなかった項目）
req = QueryRequest(query="返品したい", vertical="ec")
print(req.model_dump(exclude={"query", "identity"}))

# 2. 不正な入力は ValidationError（FastAPI はこれを 422 にする）
bads = ({"query": ""}, {"query": "x", "vertical": "bank"},
        {"query": "x", "model": "claude-sonnet-4-6"})   # 実在するが画面の選択肢に無いモデル
for bad in bads:
    try:
        QueryRequest(**bad)
    except ValidationError as e:
        err = e.errors()[0]
        print(err["loc"], err["type"], err["msg"][:45])

# 3. Review の文書は 1〜50,000 文字。ルールセットの既定は ec_ad
print(ReviewRequest(document="業界最高").ruleset, ReviewRequest.model_fields["document"].metadata)

# 実行結果:
# {'vertical': 'ec', 'model': None, 'dry_run': True, 'use_web': True, 'do_action': True, 'verbose': False}
# ('query',) string_too_short String should have at least 1 character
# ('vertical',) literal_error Input should be 'gov', 'saas' or 'ec'
# ('model',) value_error Value error, 未対応のモデルです: claude-sonnet-4-6（選択可
# ec_ad [MinLen(min_length=1), MaxLen(max_length=50000)]
```

> 📌 `model` は `config.py::get_selectable_models()`（画面の選択肢）に無い値を拒否する。`claude-sonnet-4-6` は実在するモデル名だが、
> 選択肢に出していないので API からは指定できない（設定ファイルからは指定できる。CLAUDE.md §3.2）。`None` は「`config/grace_config.yml` の既定」。

#### 4.1.2 応答モデルで結果を検証する

```python
from backend.app.schemas import JobStatusResponse, ReviewJobStatusResponse

# runner が返した dict は応答モデルで検証される: 足りないキーは既定値、知らないキーは落ちる
res = JobStatusResponse(job_id="a1b2c3", status="completed",
                        result={"answer": "…", "decision": "answer", "extra": 1})
print(res.result.decision, res.result.citations, hasattr(res.result, "extra"))

rev = ReviewJobStatusResponse(job_id="d4e5f6", status="completed",
                              result={"document_title": "LP案", "summary": {"high": 1}})
print(rev.result.summary.model_dump(), rev.result.findings)

# 実行結果:
# answer [] False
# {'high': 1, 'medium': 0, 'low': 0, 'confirmed': 0, 'review_required': 0, 'suppressed': 0} []
```

> ⚠️ **runner の戻り値に新しいキーを足しても、応答モデルに足さなければ画面へ届かない**（黙って落ちる）。
> 足したら `frontend/src/types.ts` も合わせる（CLAUDE.md §4）。

### 4.2 QueryRequest

**概要**: `POST /api/support/query` のリクエストボディ。CLI 引数と 1:1 対応。

```python
class QueryRequest(BaseModel):
    query: str = Field(min_length=1)
    vertical: Optional[Literal["gov", "saas", "ec"]] = None
    model: Optional[str] = None      # GET /api/models の選択肢から 1 つ
    dry_run: bool = True
    use_web: bool = True
    do_action: bool = True
    verbose: bool = False
    identity: Optional[Dict[str, str]] = None
```

| フィールド | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `query` | str | -（必須, min_length=1） | 問い合わせ内容 |
| `vertical` | Optional[Literal["gov","saas","ec"]] | None | 業界プロファイル |
| `model` | Optional[str] | None | 使用する LLM。**None / 空文字＝サーバーの既定値**。選択肢外は 422（`_validate_model_choice`） |
| `dry_run` | bool | True | アクションのドライラン |
| `use_web` | bool | True | Web フォールバック有効 |
| `do_action` | bool | True | アクション実行有効 |
| `verbose` | bool | False | 詳細ログ |
| `identity` | Optional[Dict[str, str]] | None | 本人確認の識別子（`--identity` 相当。`order_id` / `email`） |

| 項目 | 内容 |
|------|------|
| **Input** | `query`, `vertical`, `model`, `dry_run`, `use_web`, `do_action`, `verbose`, `identity` |
| **Process** | Pydantic が型・`min_length`・`Literal` を検証 |
| **Output** | 検証済み `QueryRequest`（不正時は 422 バリデーションエラー） |

> 📝 **`identity` が実際に照合される条件は狭い**: `require_identity` のプロファイル（`ec`）
> ＋ `dry_run=False` ＋ `SUPPORT_IDENTITY_FILE` 設定。`dry_run=True` ではデモ照合が
> 値を見ないため、入力しても挙動は変わらない。UI 側はこの状態を明示している
> （ルート `README.md` §3.4）。

**戻り値例**:
```python
{"query": "返品したい", "vertical": "ec", "dry_run": true,
 "use_web": true, "do_action": true, "verbose": false}
```

```python
# 使用例
req = QueryRequest(query="返品したい", vertical="ec")
```

### 4.3 QueryAccepted

**概要**: ジョブ受付レスポンス（202 Accepted）。

```python
class QueryAccepted(BaseModel):
    job_id: str
    stream_url: str
```

| フィールド | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `job_id` | str | - | 発行されたジョブ ID |
| `stream_url` | str | - | SSE 購読 URL（`/api/support/stream/{job_id}`） |

| 項目 | 内容 |
|------|------|
| **Input** | `job_id`, `stream_url` |
| **Process** | 値を保持 |
| **Output** | `QueryAccepted` |

**戻り値例**:
```python
{"job_id": "a1b2c3d4e5f6", "stream_url": "/api/support/stream/a1b2c3d4e5f6"}
```

```python
# 使用例
QueryAccepted(job_id=job.job_id, stream_url=f"/api/support/stream/{job.job_id}")
```

### 4.4 ConfirmRequest / ConfirmResponse

**概要**: HITL CONFIRM への応答リクエストと結果。

```python
class ConfirmRequest(BaseModel):
    intervention_id: str
    approve: bool

class ConfirmResponse(BaseModel):
    status: Literal["resolved", "not_found", "not_waiting"]
```

| フィールド | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `intervention_id` | str | - | 対象 intervention の ID |
| `approve` | bool | - | True=PROCEED / False=CANCEL |
| `status` | Literal[...] | - | resolved / not_found / not_waiting |

| 項目 | 内容 |
|------|------|
| **Input** | `intervention_id`, `approve`（req）／ `status`（resp） |
| **Process** | 値を保持・`Literal` を検証 |
| **Output** | `ConfirmRequest` / `ConfirmResponse` |

**戻り値例**:
```python
# request
{"intervention_id": "9f8e7d6c5b4a", "approve": true}
# response
{"status": "resolved"}
```

```python
# 使用例
ConfirmResponse(status="resolved")
```

### 4.5 ActionRequestModel

**概要**: アクション情報（`SupportResultModel.action`）。core の `ActionRequest` に対応。

```python
class ActionRequestModel(BaseModel):
    action_type: str
    args: Dict[str, Any] = Field(default_factory=dict)
    requires_confirmation: bool = True
```

| フィールド | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `action_type` | str | - | create_ticket / send_reply / escalate_to_human 等 |
| `args` | Dict[str, Any] | `{}` | アクション引数 |
| `requires_confirmation` | bool | True | 実行前に CONFIRM が必要か |

| 項目 | 内容 |
|------|------|
| **Input** | `action_type`, `args`, `requires_confirmation` |
| **Process** | 値を保持 |
| **Output** | `ActionRequestModel` |

**戻り値例**:
```python
{"action_type": "create_ticket", "args": {"query": "返品したい", "matched": "返品"},
 "requires_confirmation": true}
```

```python
# 使用例
ActionRequestModel(action_type="create_ticket", args={"query": "返品したい"})
```

### 4.6 SupportResultModel

**概要**: `core.SupportResult` の JSON 表現（`GET /api/support/result/{job_id}` の `result`）。

```python
class SupportResultModel(BaseModel):
    answer: Optional[str] = None
    citations: List[str] = Field(default_factory=list)
    groundedness: float = 0.0
    groundedness_decided: int = 0
    decision: Literal["answer", "escalate"] = "escalate"
    warning: bool = False
    used_web: bool = False
    source_agreement: Optional[float] = None
    contradiction: bool = False
    action: Optional[ActionRequestModel] = None
    action_result: Optional[str] = None
    vertical: Optional[str] = None
    overall_confidence: float = 0.0
    intent: Optional[str] = None
    forced_escalate: bool = False
    identity_checked: bool = False
    no_info_detected: bool = False
    web_reused: bool = False
    is_multi_question: bool = False
    question_clusters: List[QuestionClusterModel] = Field(default_factory=list)
    adopted_cluster_index: Optional[int] = None
    reconstructed_query: Optional[str] = None
    deferred_questions: List[str] = Field(default_factory=list)
    out_of_scope_questions: List[str] = Field(default_factory=list)
    out_of_scope_guidance: str = ""
    scope_warning: str = ""
    security_notes: List[str] = Field(default_factory=list)
    injection_detected: bool = False
    usage: Optional[LLMUsageModel] = None
```

| フィールド | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `answer` | Optional[str] | None | 回答本文 |
| `citations` | List[str] | `[]` | 出典（`[社内]`/`[Web]`） |
| `groundedness` | float | 0.0 | 支持率 |
| `groundedness_decided` | int | 0 | 判定できた主張数 |
| `decision` | Literal["answer","escalate"] | "escalate" | 回答可否 |
| `warning` | bool | False | 未確認注記 |
| `used_web` / `web_reused` | bool | False | Web 使用／再利用 |
| `source_agreement` | Optional[float] | None | 内部×Web 一致度 |
| `contradiction` | bool | False | 矛盾の可能性 |
| `action` | Optional[ActionRequestModel] | None | 実施アクション |
| `action_result` | Optional[str] | None | アクション結果 |
| `vertical` | Optional[str] | None | 業界プロファイル |
| `overall_confidence` | float | 0.0 | 総合信頼度 |
| `intent` | Optional[str] | None | 意図分類結果 |
| `forced_escalate` / `identity_checked` / `no_info_detected` | bool | False | KPI メタ |
| `is_multi_question` / `question_clusters` / `adopted_cluster_index` | bool / List / Optional[int] | False / `[]` / None | 0-(A) の話題の分割と、採用した話題 |
| `reconstructed_query` | Optional[str] | None | 0-(A) が整理した後の質問文 |
| `deferred_questions` | List[str] | `[]` | 今回は答えず保留した質問 |
| `out_of_scope_questions` / `out_of_scope_guidance` | List[str] / str | `[]` / `""` | 担当範囲外の質問と窓口の案内 |
| `scope_warning` | str | `""` | 業界のコレクションが Qdrant に無いときの警告（P-09）。無ければ空 |
| `security_notes` / `injection_detected` | List[str] / bool | `[]` / False | AI への命令のような文が見つかったときの警告と、そのために有人へ回したか |
| `usage` | Optional[LLMUsageModel] | None | LLM の使用量（§4.17） |

| 項目 | 内容 |
|------|------|
| **Input** | 上記フィールド（すべて任意・既定あり） |
| **Process** | `core.SupportResult` を `result_to_dict()` 化した dict から構築 |
| **Output** | `SupportResultModel` |

**戻り値例**:
```python
{
    "answer": "30日以内であれば返品可能です。…",
    "citations": ["[社内] ec_policy_anthropic/return.md"],
    "groundedness": 0.83, "decision": "answer",
    "warning": false, "vertical": "ec"
}
```

```python
# 使用例（JobStatusResponse 経由で返る）
SupportResultModel(**result_to_dict(support))
```

### 4.7 JobStatusResponse

**概要**: `GET /api/support/result/{job_id}`。ジョブ状態と最終結果。

```python
class JobStatusResponse(BaseModel):
    job_id: str
    status: Literal["running", "completed", "failed"]
    result: Optional[SupportResultModel] = None
    created_at: Optional[float] = None
    finished_at: Optional[float] = None
```

| フィールド | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `job_id` | str | - | ジョブ ID |
| `status` | Literal[...] | - | running / completed / failed |
| `result` | Optional[SupportResultModel] | None | 完了時の結果 |
| `created_at` | Optional[float] | None | 実行開始（POST 受付）時刻・サーバ時計のエポック秒 |
| `finished_at` | Optional[float] | None | 実行完了時刻。実行中は None |

> 📝 **`created_at` / `finished_at` は SSE を購読していない経路のためにある。**
> 通常はイベントの `ts` から所要時間を組み立てるが、結果だけを引く・リロード直後の
> 経路ではブラウザ側の開始時刻が無い。ジョブ側の実測値をそのまま返しておけば
> そこでも所要時間を出せる。

| 項目 | 内容 |
|------|------|
| **Input** | `job_id`, `status`, `result` |
| **Process** | 値を保持 |
| **Output** | `JobStatusResponse` |

**戻り値例**:
```python
{"job_id": "a1b2c3d4e5f6", "status": "completed", "result": { ... }}
```

```python
# 使用例
JobStatusResponse(job_id=job.job_id, status=job.status, result=job.result)
```

### 4.8 SupportEventModel

**概要**: SSE で配信される進捗イベント（`core.SupportEvent` に `seq` / `ts` を付与）。

```python
class SupportEventModel(BaseModel):
    seq: int
    ts: float
    type: Literal["step", "log", "intervention", "result", "error"]
    step: Optional[str] = None
    status: Optional[str] = None
    title: str = ""
    message: str = ""
    data: Dict[str, Any] = Field(default_factory=dict)
```

| フィールド | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `seq` | int | - | 通し番号（0 起点。リプレイ用） |
| `ts` | float | - | epoch 秒 |
| `type` | Literal[...] | - | step/log/intervention/result/error |
| `step` | Optional[str] | None | ステップ ID |
| `status` | Optional[str] | None | started/finished/skipped/waiting/resolved/timeout |
| `title` / `message` | str | "" | 見出し／メッセージ |
| `data` | Dict[str, Any] | `{}` | 付随データ |

| 項目 | 内容 |
|------|------|
| **Input** | `seq`, `ts`, `type`, `step`, `status`, `title`, `message`, `data` |
| **Process** | 値を保持（実際の SSE 送出は `api/support.py` が JSON 文字列化） |
| **Output** | `SupportEventModel` |

**戻り値例**:
```python
{"seq": 5, "ts": 1752543210.12, "type": "step", "step": "gate",
 "status": "finished", "data": {"decision": "answer", "warning": true}}
```

```python
# 使用例（型としての参照。実送出は jobs.SupportJob.emit の record）
SupportEventModel(seq=0, ts=..., type="log", step="plan", message="❓ 問い合わせ: …")
```

### 4.9 VerticalInfo

**概要**: `GET /api/verticals` の 1 要素（UI のプロファイルセレクタ用）。

```python
class VerticalInfo(BaseModel):
    id: str
    name: str
    collections: List[str]
    escalate_keywords: List[str]
    action_map: Dict[str, str]
    require_identity: bool
    notify_th: Optional[float] = None
    confirm_th: Optional[float] = None
    prompt_addendum: str = ""
```

| フィールド | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `id` | str | - | プロファイルキー（gov/saas/ec） |
| `name` | str | - | 表示名（自治体/SaaS/EC） |
| `collections` | List[str] | - | 検索スコープ |
| `escalate_keywords` | List[str] | - | 強制エスカレ語 |
| `action_map` | Dict[str, str] | - | 意図キーワード→action_type |
| `require_identity` | bool | - | 本人確認必須か |
| `notify_th` / `confirm_th` | Optional[float] | None | しきい値（None=config 既定） |
| `prompt_addendum` | str | "" | 業界方針 |

| 項目 | 内容 |
|------|------|
| **Input** | 上記フィールド |
| **Process** | `PROFILES` の `VerticalProfile` から `api/meta.py` が構築 |
| **Output** | `VerticalInfo` |

**戻り値例**:
```python
{"id": "ec", "name": "EC", "collections": ["ec_policy_anthropic", "ec_faq_anthropic"],
 "escalate_keywords": ["決済", "返金", "破損", "クレーム", "不良品"],
 "action_map": {"返品": "create_ticket"}, "require_identity": true,
 "notify_th": null, "confirm_th": null, "prompt_addendum": "注文情報の照会・変更は本人確認必須。…"}
```

```python
# 使用例（api/meta.py）
VerticalInfo(id=key, name=profile.name, collections=list(profile.collections), ...)
```

---

### 4.10 ReviewRequest

**概要**: `POST /api/review/submit` のボディ。CLI 引数と 1:1 対応する。

```python
class ReviewRequest(BaseModel):
    document: str = Field(min_length=1, max_length=MAX_DOCUMENT_CHARS)
    document_title: str = Field(default="無題")
    ruleset: Optional[Literal["ec_ad"]] = Field(default="ec_ad")
    model: Optional[str] = Field(default=None)   # GET /api/models の選択肢から 1 つ
    use_web: bool = Field(default=False)
    do_action: bool = Field(default=True)
    dry_run: bool = Field(default=True)
    verbose: bool = Field(default=False)
    separate_page: bool = Field(default=False)
```

| フィールド | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `document` | str | - | 点検対象の文書（1〜50,000 文字） |
| `document_title` | str | `"無題"` | 表示用タイトル |
| `ruleset` | Optional[Literal["ec_ad"]] | `"ec_ad"` | 適用するルールセット |
| `model` | Optional[str] | `None` | 使用する LLM（`QueryRequest.model` と同じ検証） |
| `use_web` | bool | `False` | Web で法改正を裏取り |
| `do_action` | bool | `True` | アクション実行 |
| `dry_run` | bool | `True` | ドライラン |
| `verbose` | bool | `False` | 詳細ログ |
| `separate_page` | bool | `False` | 特商法の表記が別ページにある（別ページに置ける 3 項目を判定しない） |

| 項目 | 内容 |
|------|------|
| **Input** | JSON ボディ |
| **Process** | Pydantic が長さ（1〜`MAX_DOCUMENT_CHARS`）と `ruleset` の値域を検証。違反は 422 |
| **Output** | `ReviewRequest` → `ReviewParams` へ詰め替えて `job_manager.start()` |

**戻り値例**:
```python
{"document": "当社の化粧品は業界No.1の実力です。", "document_title": "LP案",
 "ruleset": "ec_ad", "use_web": false, "do_action": true,
 "dry_run": true, "verbose": false}
```

> ⚠️ **`use_web` の既定は `False`** で、Support（`QueryRequest.use_web=True`）と**逆**である。
> 文書レビューは条文が一次情報であり、Web 検索は速度・コストに対して得るものが小さいため。

> **`max_length` は組合せ爆発の入力段ガード**。コア側の `MAX_SEGMENTS=200` /
> `MAX_LLM_CALLS=300` と二重に効かせている（設計書 §7.3）。

---

### 4.11 SegmentModel / ReviewFindingModel / FindingSummaryModel

**概要**: レビュー結果の構成要素。`core/review_agent.py` の同名 dataclass と 1:1 対応する。

```python
class SegmentModel(BaseModel):
    segment_id: str
    text: str
    start: int
    end: int
    kind: str = "paragraph"


class ReviewFindingModel(BaseModel):
    finding_id: str
    segment_id: str
    excerpt: str
    start: int
    end: int
    rule_id: str
    rule_title: str
    category: str
    law: str
    article: str
    message: str
    suggestion: str
    severity: Severity = "medium"
    confidence: float = 0.0
    citations: List[str] = Field(default_factory=list)
    status: FindingStatus = "review_required"
    forced: bool = False
    suppress_reason: Optional[str] = None
    web_checked: bool = False


class FindingSummaryModel(BaseModel):
    high: int = 0
    medium: int = 0
    low: int = 0
    confirmed: int = 0
    review_required: int = 0
    suppressed: int = 0
```

| 項目 | 内容 |
|------|------|
| **Input** | `review_result_to_dict()` が返す dict |
| **Process** | FastAPI が `response_model` で検証・整形する |
| **Output** | JSON |

> ⚠️ **`start` / `end` は原文の文字オフセット**。フロントの `DocumentView` が
> `document.slice(start, end)` でハイライトを切り出すため、
> `document[start:end] == excerpt` が成り立つことが契約である。

---

### 4.12 ReviewResultModel / ReviewJobStatusResponse

**概要**: レビュー結果と、そのジョブ状態レスポンス。

```python
class ReviewResultModel(BaseModel):
    document_title: str
    ruleset: Optional[str] = None
    segments: List[SegmentModel] = Field(default_factory=list)
    findings: List[ReviewFindingModel] = Field(default_factory=list)
    summary: FindingSummaryModel = Field(default_factory=FindingSummaryModel)
    used_web: bool = False
    action: Optional[ActionRequestModel] = None
    action_result: Optional[str] = None
    segments_total: int = 0
    rules_evaluated: int = 0
    detected_raw: int = 0
    rescued: int = 0
    forced_high: int = 0
    truncated: bool = False
    security_notes: List[str] = Field(default_factory=list)
    review_notes: List[str] = Field(default_factory=list)
    usage: Optional[LLMUsageModel] = None


class ReviewJobStatusResponse(BaseModel):
    job_id: str
    status: Literal["running", "completed", "failed"]
    result: Optional[ReviewResultModel] = None
    created_at: Optional[float] = None
    finished_at: Optional[float] = None
```

> 📝 **`created_at` / `finished_at` は SSE を購読していない経路のためにある。**
> 通常はイベントの `ts` から所要時間を組み立てるが、結果だけを引く・リロード直後の
> 経路ではブラウザ側の開始時刻が無い。ジョブ側の実測値をそのまま返しておけば
> そこでも所要時間を出せる。


| 項目 | 内容 |
|------|------|
| **Input** | `Job.result`（`review_result_to_dict` の戻り） |
| **Process** | FastAPI が検証・整形する |
| **Output** | `GET /api/review/result/{job_id}` のレスポンス |

**KPI 計測用フィールド**:

| フィールド | 意味 |
|---|---|
| `segments_total` | 分割したセグメント数 |
| `rules_evaluated` | 第2段 LLM を呼んだ (セグメント×ルール) 数 |
| `detected_raw` | 第2段が違反とした数（抑止前） |
| `rescued` | ④' で救済した数 |
| `forced_high` | 重大リスク語で強制 high にした数 |
| `truncated` | ガード上限に達して打ち切ったか |
| `security_notes` | 検査を操作しようとする文が見つかったときの警告（KPI ではない） |
| `review_notes` | 判定しなかった項目などの知らせ（KPI ではない） |
| `usage` | LLM の使用量（§4.17） |

> `findings` に `suppressed` の指摘は含まれない（件数だけ `summary.suppressed` に残る）。
> `detected_raw == len(findings) + summary.suppressed` が成り立つ。

---

### 4.13 RuleSetInfo

**概要**: `GET /api/rulesets` の 1 要素。`VerticalInfo` と同じ位置づけ。

```python
class RuleSetInfo(BaseModel):
    id: str
    name: str
    collections: List[str]
    rule_count: int
    always_check_count: int
    laws: List[str]
    critical_keywords: List[str]
    action_map: Dict[str, str]
    notify_th: float
    confirm_th: float
    prompt_addendum: str = ""
    separate_page_rules: List[str] = Field(default_factory=list)
```

| 項目 | 内容 |
|------|------|
| **Input** | `RULESETS` の `RuleSet` |
| **Process** | `api/meta.py` が件数・法令を集計して構築 |
| **Output** | `RuleSetInfo` |

**戻り値例**:
```python
{"id": "ec_ad", "name": "EC広告表示",
 "collections": ["ec_ad_rules_anthropic", "ec_policy_anthropic"],
 "rule_count": 23, "always_check_count": 7,
 "laws": ["医薬品医療機器等法", "景品表示法", "特定商取引法", "社内規程"],
 "critical_keywords": ["No.1", "NO.1", "ナンバーワン", ...],
 "action_map": {"修正": "create_ticket", "差し戻し": "send_reply"},
 "notify_th": 0.85, "confirm_th": 0.6,
 "prompt_addendum": "景品表示法・特定商取引法・医薬品医療機器等法の条文に基づいて判定し、…",
 "separate_page_rules": ["代金の支払時期・方法", "商品の引渡時期", "事業者名・住所・連絡先"]}
```

> **`RuleItem.description`（判定基準の本文）は返さない。** LLM プロンプト用であり
> UI では使わないため、件数・対象法令・しきい値だけを出して選択判断に足りる情報にとどめている。

---

### 4.13b ModelChoice / ModelInfo

**概要**: `GET /api/models` の 1 要素と、`GET /api/model` のレスポンス。
ヘッダーのモデルセレクタが読む。

```python
class ModelChoice(BaseModel):
    id: str
    input_price: float      # $/1K tokens
    output_price: float
    context_window: int     # = MODEL_LIMITS[...]["max_tokens"]
    max_output: int


class ModelInfo(BaseModel):
    model: str              # 既定（生成・推論・根拠検証）
    light_model: str        # 判定系（意図分類・情報なし判定・RAG 適合性）
    heavy_model: str = ""   # 論理層。""＝model と同じ
    chunking_model: str = ""  # データ準備の既定（ChunkingRequest.model）
    qa_model: str = ""        # 同上（QaGenerationRequest.model）
    embedding_model: str = "" # ModelConfig.EMBEDDING_MODEL（選択肢ではない。注記の表示用）
    embedding_dims: int = 0   # ModelConfig.EMBEDDING_DIMS
```

| 項目 | 内容 |
|------|------|
| **Input** | `config.get_selectable_models()` / `ModelConfig` / `get_config().llm` / 各 Request のスキーマ既定値 |
| **Process** | `api/meta.py` が単価・上限を引いて整形（`ModelInfo` はデータ準備側の既定も併せて返す） |
| **Output** | `List[ModelChoice]` / `ModelInfo` |

> ⚠️ **`chunking_model` / `qa_model` を `model` と混同しない。** チャンク化は軽量
> モデルが既定なので、データ管理タブの「（既定値: …）」に `model` を出すと
> 実際に走るモデルと違う名前を表示してしまう。
>
> ⚠️ **Embedding は選択肢（`ModelChoice`）に出ない。** Gemini `gemini-embedding-001`（3072 次元）固定。
> `ModelInfo.embedding_model` / `embedding_dims` は画面の注記に実名を出すためだけに返す
> （[`README_backend_app.md` §4.3.2](README_backend_app.md)）。

---

### 4.14 データ準備・リクエスト系

#### `ChunkingRequest`

```python
class ChunkingRequest(BaseModel):
    input_file: str          = Field(min_length=1)              # 'ディレクトリ名/ファイル名'
    output_dir: str          = Field(default="output_chunked")
    model: str               = Field(default="claude-haiku-5-5")   # 選択肢外は 422
    workers: int             = Field(default=8, ge=1, le=32)
    block_size: int          = Field(default=1000, ge=100, le=8000)
    text_column: Optional[str] = None
    max_rows: Optional[int]  = Field(default=None, ge=1)
    combine_rows: bool       = False
    resume: Optional[str]    = None      # 再開するジョブ ID
    verbose: bool            = False
```

> 📝 **CLI の引数と 1:1 で対応する。** `output_dir` は `--output`、`resume` は `--resume` 相当。
> 上限（`workers` ≤ 32・`block_size` ≤ 8000）は Pydantic の制約で弾く。

#### `QaGenerationRequest`

```python
class QaGenerationRequest(BaseModel):
    input_file: str            = Field(min_length=1)          # チャンク済み CSV
    output_dir: str            = Field(default="qa_output")
    model: str                 = Field(default="claude-sonnet-5-5")  # 選択肢外は 422
    max_docs: Optional[int]    = Field(default=None, ge=1)
    use_celery: bool           = False   # ⚠️ True なら Celery ワーカーが要る
    concurrency: int           = Field(default=8, ge=1, le=32)  # 表示用。実際の並列数はワーカーの -c
    analyze_coverage: bool     = True
    verbose: bool              = False
```

> 📝 入力は**チャンク済み CSV**（`/api/chunking/run` の出力）。`text` /
> `Combined_Text` / `content` / `chunk_text` のいずれかのカラムが要る。
> 承認（HITL CONFIRM）は発生しない（出力は新規ファイルなので非破壊）。

> ⚠️ **`output_dir` の既定を入れ子にしない。** `list_input_files()` は
> `iterdir()` でサブディレクトリを見ないため、`qa_output/pipeline` にすると
> 生成した Q/A CSV が `RegisterRequest.input_file` の選択肢に出てこない。

> 📝 **`model` の既定はチャンク化と違う。** Q/A 生成は文章生成の比重が大きいので、
> アプリ全体の既定（`config.py::ModelConfig.DEFAULT_MODEL`）と同じ `claude-sonnet-5-5` にしてある。

#### `RegisterRequest`

```python
class RegisterRequest(BaseModel):
    input_file: str        = Field(min_length=1)   # Q/A CSV
    collection: str        = Field(min_length=1)
    recreate: bool         = False                 # ⚠️ True は既存を削除して作り直す（要承認）
    batch_size: int        = Field(default=100, ge=1, le=1000)
    embed_workers: int     = Field(default=2, ge=1, le=16)
    text_col: Optional[str]   = None
    domain: Optional[str]     = None
    max_docs: Optional[int]   = Field(default=None, ge=1)
    provider: str          = "gemini"
    normalize_filename: bool  = True
    create_ui_csv: bool       = True
    ui_output_dir: str        = "qa_output"
    verbose: bool             = False
```

> ⚠️ **`recreate=True` のときだけ HITL CONFIRM が入る。** 既存コレクションが失われるため。

> 📝 **`provider="gemini"` は正しい。** Embedding は Gemini（`gemini-embedding-001`・3072 次元。定義は `config.py::ModelConfig`）で、
> LLM 用途（Anthropic）とは別系統（CLAUDE.md §3）。

> 📝 **入力は「既に作られた Q/A CSV」。** Q/A 生成そのものは UI に無く CLI のみ。

#### `DeleteCollectionsRequest`

```python
class DeleteCollectionsRequest(BaseModel):
    collections: List[str] = Field(min_length=1)
    verbose: bool = False
```

> ⚠️ **必ず HITL CONFIRM を通る。** `min_length=1` で空配列は 422 で弾く。

#### `DataJobStatusResponse`

```python
class DataJobStatusResponse(BaseModel):
    job_id: str
    kind: str                          # "chunking" / "qa" / "register" / "delete"
    status: Literal["running", "completed", "failed"]
    result: Optional[Dict[str, Any]] = None
    created_at: Optional[float] = None
    finished_at: Optional[float] = None
```

> 📝 **`result` を素の `dict` にしてある**のは、結果の形がジョブ種別で違うため。
> 受け手は `kind` で判別する。

> 📝 **`created_at` / `finished_at` は SSE を購読していない経路のためにある。**
> 通常はイベントの `ts` から所要時間を組み立てるが、結果だけを引く・リロード直後の
> 経路ではブラウザ側の開始時刻が無い。ジョブ側の実測値をそのまま返しておけば
> そこでも所要時間を出せる。


---

### 4.15 データ準備・参照系（読み取り専用）

#### `QdrantHealth`

```python
class QdrantHealth(BaseModel):
    available: bool
    message: str
    url: Optional[str] = None
    collections_count: Optional[int] = None
```

> ⚠️ **Qdrant が落ちていても HTTP 200 で返す型。** 稼働の有無は `available` で判定する
> （503 にすると画面でエラーバナーと起動案内を出し分けられない。[`api/docs/qdrant.md`](../api/docs/qdrant.md) §4）。

#### `CollectionInfo` / `CollectionDetail` / `CollectionPoints`

```python
class CollectionInfo(BaseModel):
    name: str
    points_count: int = 0
    status: str = "unknown"

class CollectionDetail(BaseModel):
    name: str
    points_count: int = 0
    vectors_count: Optional[int] = None
    indexed_vectors: Optional[int] = None
    status: str = "unknown"
    vector_size: Any = None
    distance: Any = None
    sources: Dict[str, Any] = {}       # データ元の集計
    sample_size: int = 0
    error: Optional[str] = None        # fetch_* が返した {"error": ...} をそのまま載せる

class CollectionPoints(BaseModel):
    name: str
    columns: List[str] = []            # payload のキーはコレクションごとに違う
    rows: List[Dict[str, Any]] = []
    limit: int = 50
```

> 📝 **`CollectionDetail.error` があるのは、`QdrantDataFetcher.fetch_*` が例外を投げず
> `{"error": ...}` を返す実装だから。** API 層はそれをそのまま載せる。

> 📝 **`CollectionPoints.columns` を別に持つ理由。** payload のキーはコレクションごとに違うため、
> 画面が列を並べる順を型として渡す必要がある。

#### `InputFileInfo` / `InputFileListResponse`

```python
class InputFileInfo(BaseModel):
    name: str
    path: str          # 'ディレクトリ名/ファイル名'（絶対パスは返さない）
    size: int
    modified: float
    suffix: str

class InputFileListResponse(BaseModel):
    dir: str
    allowed_dirs: List[str]
    files: List[InputFileInfo] = []
```

> ⚠️ **`path` に絶対パスは入らない。** 許可ディレクトリ名を接頭辞にした形に限定してあり、
> そのまま `ChunkingRequest.input_file` / `QaGenerationRequest.input_file` /
> `RegisterRequest.input_file` に渡せる。

---

### 4.16 `QuestionClusterModel`（0-(A) 質問分析）

```python
class QuestionClusterModel(BaseModel):
    main: str
    related: List[str] = []
```

話題が 2 つ以上あったときのクラスタ。`main` が話題の回答用の質問文（`question_refiner.Topic.answer_question`）。
2026-10-30 からは `related` は常に空（指示語でつながる文は 0-(A) の LLM が同じ話題にまとめ、`answer_question` に書き込む）。
型は API の互換のために残している（`core/support_agent.py::QuestionCluster`）。

### 4.17 `LLMUsageTotals` / `LLMUsageModel`（LLM の使用量）

**概要**: 1 リクエスト分の LLM 使用量。値を作るのは `grace/usage.py::UsageTracker.summary()` で、項目の意味は
[`grace/docs/usage.md`](../../../grace/docs/usage.md) §4.2 にある。

```python
class LLMUsageTotals(BaseModel):
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0
    llm_sec: float = 0.0


class LLMUsageModel(LLMUsageTotals):
    unpriced_calls: int = 0
    failed_calls: int = 0
    failures: List[str] = Field(default_factory=list)
    limit_usd: Optional[float] = None
    limited: bool = False
    by_model: Dict[str, LLMUsageTotals] = Field(default_factory=dict)
    by_step: Dict[str, LLMUsageTotals] = Field(default_factory=dict)
```

| 項目 | 内容 |
|------|------|
| **Input** | `SupportResult.usage` / `ReviewResult.usage` の dict |
| **Process** | FastAPI が検証・整形する |
| **Output** | 結果 API の `usage`。`summary()` に項目を足したら、ここと `frontend/src/types.ts` の `LlmUsage` にも足す（無いキーは黙って落ちる） |

---

## 5. エクスポート

本モジュールに `__all__` 定義はない。`api/support.py` / `api/meta.py` が個別に import する。

```python
# 公開シンボル（明示的 __all__ はなし）
# Support
QueryRequest, QueryAccepted, ConfirmRequest, ConfirmResponse,
ActionRequestModel, SupportResultModel, JobStatusResponse,
SupportEventModel, VerticalInfo
# Review
MAX_DOCUMENT_CHARS, Severity, FindingStatus,
ReviewRequest, SegmentModel, ReviewFindingModel, FindingSummaryModel,
ReviewResultModel, ReviewJobStatusResponse, RuleSetInfo
```

---

## 6. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-07-15 | 初版作成（9 スキーマモデルの IPO ドキュメント） |
| 1.1 | 2026-07-29 | GRACE-Review のスキーマ 7 モデル＋`MAX_DOCUMENT_CHARS` を追加（PR #41）。Support 側のモデルは無変更 |
| 1.2 | 2026-08-01 | `QueryRequest` に `identity`（本人確認の識別子・CLI の `--identity` 相当）を追加。実際に照合される条件（`ec` ＋ `dry_run=False` ＋ `SUPPORT_IDENTITY_FILE`）を注記 |
| 1.4 | 2026-09-12 | `QaGenerationRequest` を追加（`POST /api/qa/generate`）。`DataJobStatusResponse` の `kind` が 4 種になったことを反映 |
| 1.5 | 2026-09-12 | 3 つの状態レスポンス（`JobStatusResponse` / `ReviewJobStatusResponse` / `DataJobStatusResponse`）に `created_at` / `finished_at`（サーバ時計・エポック秒）を追加。SSE を購読していない経路でも所要時間を出せるようにするもの |
| 1.6 | 2026-09-16 | 3 階建て再編（`reference/` へ移設）に伴い、冒頭へ**位置づけと上位文書への導線**を追加した |
| 1.7 | 2026-09-16 | モデルセレクタ対応。`QueryRequest` / `ReviewRequest` に `model` を追加、`ModelChoice` / `ModelInfo` を新設、`model` 用バリデータ 2 本（§3.2）を追記。Q/A 生成の既定を `claude-sonnet-5` へ更新 |
| 1.8 | 2026-09-24 | 使用例を IPO 詳細の冒頭（`### 4.1 使用例`）へ移し、末尾の「## 5. 使用例」章を削除（基本フォーマット `a_class_method_md_format.md` v1.6〜 §6.1 に準拠。2026-09-24）。IPO の小節を 4.2 以降へ繰り下げ、後続の章番号を 1 つ繰り上げた。文書内の `§4.x` 参照も追随 |
| 1.9 | 2026-09-26 | Embedding を `gemini-embedding-2` へ変更し、モデル名の定義を `config.py::ModelConfig.EMBEDDING_MODEL` の 1 箇所へ集約（2026-09-26）。`ModelInfo` に `embedding_model` / `embedding_dims` を追加 |
| 1.10 | 2026-09-26 | Embedding を `gemini-embedding-001` に戻したのに追随（2026-09-26。同日に一度 `gemini-embedding-2` へ変えたが、既存の Qdrant コレクションと grace_v2_local（同じ Qdrant を共用）をそのまま使うため戻した。定義は `config.py::ModelConfig.EMBEDDING_MODEL`） |
| 1.11 | 2026-10-08 | 軽量モデルを Haiku 4.5（`claude-haiku-4-5` / `claude-haiku-4-5-20251001`）から Claude Haiku 5.5（`claude-haiku-5-5`）へ変更したのに追随 |
| 1.12 | 2026-10-08 | `QaGenerationRequest.model` の既定を実装どおり `claude-sonnet-5` → `claude-sonnet-5-5` へ是正し、注記の理由を「アプリ全体の既定に合わせる」へ直した |
| 1.13 | 2026-10-09 | `QaGenerationRequest.batch_chunks` を削除（処理に使われていなかった。古いクライアントが送っても無視される）。`concurrency` は表示用である旨を注記 |
| 1.14 | 2026-10-10 | 概要の「主な責務」と「各責務対応のモジュール」を実クラスに合わせて組み直した（9 項目・1:1）。Review・データ準備・Qdrant 参照系・ルールセット/モデルのメタ情報が欠けており、旧表は責務 5「入力値の制約」と行 5「メタ情報」が食い違っていた。変更履歴を 3 列へ移した |
| 1.15 | 2026-10-11 | `backend/docs/reference/schemas.md` から移した（`a_cross_doc_md_format.md` §1.1.2。リンクを付け替えた）。§4.1 を、実行しても何も出力しない例から、実行して確かめた 2 パターン（リクエストの検証と 422 になる入力 / 応答モデルが runner の dict を検証する）へ作り直した。§4.13 `RuleSetInfo` の戻り値例を実装どおり（`rule_count` 23・`always_check_count` 7・`laws` に社内規程）に是正 |
| 1.16 | 2026-10-12 | backend/docs/ の横断文書の廃止（2026-10-12）に追随し、参照先を backend/app/docs/README_app.md・backend/app/api/docs/README_api.md・backend/app/core/docs/core_process_flow.md などへ付け替えた |
| 1.17 | 2026-10-14 | 索引の改名（frontend/docs/README.md → README_frontend.md、README_api.md → README_backend_api.md、README_core.md → README_backend_core.md）に合わせて参照を付け替えた |
| 1.18 | 2026-10-14 | 索引の改名（backend/app/docs/README_app.md → README_backend_app.md）に合わせて参照を付け替えた |
| 1.19 | 2026-10-30 | §4.16 `QuestionClusterModel` を、0-(A) の `question_refiner.refine_question` への置き換え（`related` は常に空）に追随させた |
| 1.20 | 2026-12-16 | `LLMUsageTotals` / `LLMUsageModel`（§4.17）を追加し、Support / Review の結果の `usage` に追随。§4.6 の一覧に抜けていた 0-(A) の 7 項目も足した |
| 1.21 | 2026-12-17 | `LLMUsageModel` に `limit_usd` / `limited`（LLM 代の上限）を追加 |
| 1.22 | 2026-12-20 | Support / Review の結果に `security_notes`、Support に `injection_detected` を追加 |
| 1.23 | 2026-12-21 | Support の結果に `scope_warning`（業界のナレッジが無いときの警告。P-09）を追加 |
| 1.24 | 2026-12-23 | `ReviewRequest.separate_page`・`ReviewResultModel.review_notes`・`RuleSetInfo.separate_page_rules` を追加 |

---

## 付録: 依存関係図

```mermaid
flowchart LR
    SCHEMAS["schemas.py"]

    subgraph PYDANTIC["pydantic"]
        BM["BaseModel"]
        FLD["Field"]
    end

    subgraph CONSUMERS["利用側"]
        SUP["api/support.py"]
        META["api/meta.py"]
    end

    SCHEMAS --> BM
    SCHEMAS --> FLD
    SUP --> SCHEMAS
    META --> SCHEMAS
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class SCHEMAS,BM,FLD,SUP,META default
style PYDANTIC fill:#1a1a1a,stroke:#fff,color:#fff
style CONSUMERS fill:#1a1a1a,stroke:#fff,color:#fff
```
