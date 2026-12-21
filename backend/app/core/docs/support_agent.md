# core/support_agent.py - GRACE-Support コアサービス ドキュメント

**Version 1.19** | 最終更新: 2026-12-21

> **本書の位置づけ**: `backend/app/core/support_agent.py`（GRACE-Support のコアパイプライン（`run_support_agent_core`））の **IPO リファレンス**。
> 引くための文書であり、**設計の「なぜ」と処理の流れは上位の文書が正本**である。
>
> | 知りたいこと | 参照先 |
> |---|---|
> | 各段の IPO と設計判断 | [`core_process_flow.md` §1](core_process_flow.md) |
> | ジョブ・SSE・HITL の機構 | [`core_process_flow.md` §3](core_process_flow.md) |
> | 判定ロジックの詳細 | [`core/docs/gates.md`](./gates.md) |
> | 0-(A) 質問の整理（LLM） | [`core/docs/question_refiner.md`](./question_refiner.md) |
> | 文書全体の地図 | [`README_backend_app.md`](../../docs/README_backend_app.md) |

---

## 目次

1. [概要](#概要)
2. [アーキテクチャ構成図](#1-アーキテクチャ構成図)
3. [モジュール構成図](#2-モジュール構成図)
4. [クラス・関数一覧表](#3-クラス関数一覧表)
5. [クラス・関数 IPO詳細](#4-クラス関数-ipo詳細)
   - [使用例](#41-使用例)
6. [設定・定数](#5-設定定数)
7. [使用例](#6-使用例)
8. [エクスポート](#7-エクスポート)
9. [変更履歴](#8-変更履歴)
10. [付録: 依存関係図](#付録-依存関係図)

---

## 概要

`backend/app/core/support_agent.py` は、GRACE-Support（業界特化・自律型サポートエージェント）の
**UI 非依存・イベント発行型コアサービス**である。かつての CLI
（`agent_support_example.py::run_support_agent()`・2026-09-19 削除）から標準出力
（print / `_banner`）への密結合を分離した版で、処理パイプライン
（①Plan〜⑥Action、④'・④救済・二段判定）は当時と完全に同一。
変えたのは「入出力の経路」だけで、途中経過は `emit(SupportEvent)` コールバック、
HITL CONFIRM は `confirm` コールバックで解決する。

Web は `jobs.py`／`InterventionBridge` を介して SSE ストリームと HTTP 承認へ配線する。
LLM は Anthropic Claude、Embedding は Gemini（検索）。挙動は
`tests/test_support_agent_core.py` で固定している。

### 主な責務

- パイプライン進捗を `SupportEvent` として発行（step/log/intervention/result/error）
- 0-(A) 質問の整理（`refine_question`・毎回 LLM）→ 話題の選択 → ①Plan → ②Execute（内部RAG）→ ③Groundedness → ④回答ゲート → ⑤Web裏取り → ④'情報なし検知 → ⑥Action の統括
- 業界プロファイル（`vertical`）によるしきい値・検索スコープ・方針・Web優先ドメインの切り替え
- **リクエスト単位の設定分離**（`copy.deepcopy(get_config())`・並行実行時の相互汚染防止／P-08）
- HITL CONFIRM の解決（Web=InterventionBridge 承認待ち。`AUTO_PROCEED` はテスト用）
- 副作用アクションの本人確認 → CONFIRM → バックエンド実行の統括
- KPI 計測用メタデータ（強制エスカレ・本人確認・情報なし検知・Web再利用）の付与
- ⑥ の承認待ちを保存して終わり、あとで ⑥ だけを閉じる（ジョブの runner が `defer_action` を渡したときだけ）

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | 進捗イベント発行 | `support_agent.py` | `SupportEvent` を `emit` で通知 |
| 2 | パイプライン統括 | `support_agent.py` | `run_support_agent_core()` が①〜⑥を実行 |
| 3 | 業界プロファイル適用 | `core/verticals.py` | `PROFILES` からしきい値・スコープ・`build_prompt_addendum()` を取得 |
| 4 | 回答ゲート等の判定 | `core/gates.py` / `core/question_refiner.py` | 純関数群（`_answer_gate` 他）へ委譲。0-(A) は `refine_question()` |
| 7 | 検証用の出典本文集約 | `core/gates.py` | `_collect_source_texts` / `_web_source_texts`（P-01） |
| 5 | HITL 承認の解決 | `core/intervention_bridge.py` | Web の `resolver` を `confirm` に渡す |
| 6 | Plan/Execute/検証/アクション | `grace` / `support_actions.py` | planner/executor/verifier/backend |
| 8 | ⑥ の承認待ちの保存と再開 | `support_agent.py`（`DeferredAction` / `resume_support_action`）＋ `jobs.py` | [`job_store.md`](job_store.md) §4.5 |

### 主要機能一覧

| 機能 | 説明 |
|------|------|
| `SupportEvent` | パイプライン進捗イベント（dataclass） |
| `QuestionCluster` | 1 つの主質問と、それに従属する関連質問のまとまり（0-(A) の採用単位） |
| `SupportResult` | サポート回答の結果（dataclass） |
| `result_to_dict()` | `SupportResult` を JSON 化可能な dict へ変換 |
| `run_support_agent_core()` | コアパイプライン本体（イベント発行型） |
| `_perform_action()` | 本人確認 → HITL CONFIRM → バックエンド実行 |
| `DeferredAction` | ⑥ の承認を待たずに保存して終わるときの runner の戻り値 |
| `resume_support_action()` | 保存した ⑥ の承認待ちを、承認・拒否・期限切れに応じて閉じる（AI は呼ばない） |
| `AUTO_PROCEED` | 無条件承認レスポンス（テスト用。Web では使用禁止） |
| `STEP_IDS` | パイプラインのステップ ID 一覧（UI タイムライン対応） |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体構成

```mermaid
flowchart TB
    subgraph CLIENT["クライアント層"]
        JOBS["core/jobs.py (Web ワーカー)"]
    end

    subgraph MODULE["core/support_agent.py"]
        CORE["run_support_agent_core()"]
        EVT["SupportEvent / SupportResult"]
        ACT["_perform_action()"]
    end

    subgraph HELPERS["判定・プロファイル"]
        GATES["core/gates.py（純関数群）"]
        VERT["core/verticals.py（PROFILES）"]
        BRIDGE["core/intervention_bridge.py"]
    end

    subgraph EXTERNAL["外部サービス層"]
        GRACE["grace（planner/executor/verifier/handler）"]
        ACTIONS["support_actions（backend/identity）"]
        LLM["Anthropic Claude / Gemini Embedding"]
    end

    JOBS --> CORE
    CORE --> EVT
    CORE --> ACT
    CORE --> GATES
    CORE --> VERT
    JOBS --> BRIDGE
    BRIDGE --> CORE
    CORE --> GRACE
    ACT --> ACTIONS
    GRACE --> LLM
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class JOBS,CORE,EVT,ACT,GATES,VERT,BRIDGE,GRACE,ACTIONS,LLM default
style CLIENT fill:#1a1a1a,stroke:#fff,color:#fff
style MODULE fill:#1a1a1a,stroke:#fff,color:#fff
style HELPERS fill:#1a1a1a,stroke:#fff,color:#fff
style EXTERNAL fill:#1a1a1a,stroke:#fff,color:#fff
```

### 1.2 データフロー

1. 呼び出し側（Web ワーカー）が `run_support_agent_core(query, emit=..., confirm=...)` を実行
2. 0-(A) で `refine_question(query, config, profile)` が話題・観点に整理し（範囲内の話題が 2 つ以上なら利用者に選ばせる）、
   ①Plan で `planner.create_plan_for_topic(adopted_topic)`（観点ごとに社内検索）、②Execute で `executor.execute(plan)`（内部RAG＋動的Web。`executor.react_enabled` が真なら検索は Claude が決め、行った検索を `[react]` で実行ログに出す。Web 検索の理由は `result.web_searches`）
3. ③Groundedness で内部回答を検証、④回答ゲートで answer/escalate を判定（＋強制エスカレ＋救済）
4. escalate かつ Web 有効時は⑤で観点ごとの `web_query` で裏取り（重複時は再検証のみ）、④'で「情報なし回答」を検知
5. ⑥で本人確認 → HITL CONFIRM → アクション実行、最後に `result` イベントと `SupportResult` を返す

---

## 2. モジュール構成図

### 2.1 内部モジュール構成

```mermaid
flowchart TB
    subgraph CONST["定数・型"]
        AP["AUTO_PROCEED"]
        SID["STEP_IDS"]
        TYP["EmitFn / ConfirmFn"]
    end

    subgraph MODELS["データモデル"]
        SE["SupportEvent"]
        SR["SupportResult"]
        R2D["result_to_dict()"]
    end

    subgraph PIPELINE["パイプライン"]
        CORE["run_support_agent_core()"]
        PA["_perform_action()"]
    end

    CONST --> CORE
    MODELS --> CORE
    CORE --> PA
    CORE --> R2D
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class AP,SID,TYP,SE,SR,R2D,CORE,PA default
style CONST fill:#1a1a1a,stroke:#fff,color:#fff
style MODELS fill:#1a1a1a,stroke:#fff,color:#fff
style PIPELINE fill:#1a1a1a,stroke:#fff,color:#fff
```

### 2.2 外部依存関係

| ライブラリ | バージョン | 用途 |
|-----------|-----------|------|
| `dataclasses` | 標準 | `SupportEvent` / `SupportResult` の定義・`asdict` |
| `os` | 標準 | `ANTHROPIC_API_KEY` の存在チェック |

### 2.3 内部依存モジュール

| モジュール | 用途 |
|-----------|------|
| `backend.app.core.gates` | 回答ゲート・強制エスカレ・情報なし検知・救済・出典整形の純関数群 |
| `backend.app.core.question_refiner` | `refine_question` / `original_as_topic`（0-(A)） |
| `backend.app.core.verticals` | `PROFILES` / `ActionRequest` / `Decision` / `Intent` / `DEFAULT_QUERY` / `INTENT_MODEL` |
| `grace` | planner/executor/verifier/intervention handler/tool registry/config |
| `grace.confidence` | `create_groundedness_verifier` |
| `support_actions` | `create_action_backend` / `create_identity_verifier` |

---

## 3. クラス・関数一覧表

### 3.1 クラス一覧

#### SupportEvent

| メソッド | 概要 |
|---------|------|
| （dataclass） | `type` / `step` / `status` / `title` / `message` / `data` を保持する進捗イベント |

#### QuestionCluster

```python
@dataclass
class QuestionCluster:
    main: str                        # 主質問（独立したトピック）
    related: List[str] = []          # 主質問に従属する関連質問
```

複数質問クエリの**採用単位**。

> 📝 **2026-10-30〜**: 0-(A) は `refine_question()` の話題（`Topic`）1 つを 1 クラスタにして返す（`main` = `answer_question`、
> `related` は空）。指示語でつながる文（「その件の手数料」）は LLM が同じ話題の文としてまとめ、`answer_question` に書き込むので、
> 関連質問を別に持つ必要が無くなった。型は API の互換のために残している。

#### SupportResult

| メソッド | 概要 |
|---------|------|
| （dataclass） | 回答・出典・groundedness・decision・アクション結果・KPI メタ等を保持する結果 |

### 3.2 関数一覧（カテゴリ別）

#### 変換

| 関数名 | 概要 |
|-------|------|
| `result_to_dict(result)` | `SupportResult` を JSON 化可能な dict にする |

#### アクション

| 関数名 | 概要 |
|-------|------|
| `_perform_action(action, handler, backend, identity_verifier, identity, emit_log, defer)` | 本人確認 → HITL CONFIRM → バックエンド実行（`defer` があれば承認を待たずに返す） |
| `resume_support_action(payload, decision, emit, intervention_id)` | 保存した ⑥ の承認待ちを閉じる（§4.5） |

#### パイプライン

| 関数名 | 概要 |
|-------|------|
| `run_support_agent_core(query, verbose, use_web, do_action, dry_run, vertical, identity, emit, confirm)` | コアパイプライン本体 |

---

## 4. クラス・関数 IPO詳細

### 4.1 使用例

| # | パターン | いつ使うか | 例 |
|---|---------|-----------|----|
| 1 | **基本**: 本物の呼び出し（`run_support_agent_core`） | Web API の runner と同じ呼び方 | 4.1.1 |
| 2 | テストと同じスタブで 1 周流す（イベントと承認） | API キー・Qdrant なしで流れを確かめる | 4.1.2 |
| 3 | ステップ ID と実行順 | 画面のタイムラインとの対応を見る | 4.1.3 |
| 4 | 結果の JSON 化 | API レスポンス・`result` イベントの形を見る | 4.1.4 |

> 📝 **確かめ方（2026-10-11）**: 4.1.2〜4.1.4 は `PYTHONPATH=. python3 <例>.py` で実行した。4.1.1 は API キーと Qdrant（実データ）が要るので
> **この VM では出力を確かめていない**（キーが無いと `None` が返り、`error` イベントに「ANTHROPIC_API_KEY が未設定です」が出ることだけ確かめた）。
> 実データで流すときは E2E（`GRACE_E2E=1`。[`docs/testing.md`](../../../../docs/testing.md) §1.2）を使う。

#### 4.1.1 基本的なワークフロー（パイプラインの実行）

`run_support_agent_core()` は **Web API から呼ばれる唯一の入口**。
`emit` / `confirm` を渡さなければ通知なし・自動承認で動く（既定 `dry_run=True` では副作用が無いので、承認自体を求めない）。

```python
from backend.app.core.support_agent import run_support_agent_core

# 1. 最小の呼び出し（emit / confirm 省略 = 通知なし・自動承認）
result = run_support_agent_core("住民票の写しの取り方は？", vertical="gov")

# 2. 結果は SupportResult 1 個に集約される
print(result.decision, result.groundedness, result.vertical)
print(result.citations)

# 出力例（実行には ANTHROPIC_API_KEY / GOOGLE_API_KEY と Qdrant が要る）:
# answer 0.83 gov
# ['[社内] gov_faq_anthropic: 住民票の交付']
```

> ⚠️ **上のコードだけは実行して出力を確認していない**（実 API キーと Qdrant を要するため）。出力例は形を示すためのもの。
> キーが無いときは例外を出さず `None` を返し、`emit` に `error` イベントを 1 つ流す（2026-10-11 実測）。

#### 4.1.2 テストと同じスタブで 1 周流す

`tests/conftest.py` の `install_pipeline_stub()` は、planner / executor / 根拠検証 / ツール / 判定器を固定応答に差し替える
（テストの `pipeline_stub` フィクスチャの中身）。`pytest.MonkeyPatch()` を使えば、テストの外でも同じスタブで流せる。

```python
import pytest

from backend.app.core.support_agent import AUTO_PROCEED, run_support_agent_core
from tests.conftest import PipelineStub, install_pipeline_stub

# テストと同じスタブ（planner / executor / 根拠検証 / ツール / 判定器）を差し込む
mp = pytest.MonkeyPatch()
install_pipeline_stub(mp, PipelineStub())

events = []
result = run_support_agent_core("パスワードを忘れました", emit=events.append,
                                confirm=lambda _req: AUTO_PROCEED)
print(result.decision, result.citations, result.action.action_type, result.action_result[:10])
print([f"{e.step}:{e.status}" for e in events if e.type == "step" and e.status != "started"])
mp.undo()

# 実行結果:
# answer ['[社内] faq.md'] send_reply [DRY-RUN]
# ['analyze:finished', 'profile:skipped', 'plan:finished', 'execute:finished', 'confidence:finished', 'gate:finished', 'web:skipped', 'no_info:finished', 'action:finished']
```

> 📌 `confirm` に `AUTO_PROCEED` を返す関数を渡すと、⑥ Action の承認を自動で通す。`dry_run=True`（既定）では承認を求めずに実行し、結果は `[DRY-RUN]`。
> 0-(A) は毎回 LLM で整理するので `finished`（スタブは問い合わせをそのまま 1 話題・1 観点で返す）、`vertical` を省いたので 0-(B) は `skipped`、`use_web=False`（既定）なので ⑤ も `skipped` になる。
> Web API から呼ぶときの `confirm` は `InterventionBridge.resolver`（[`intervention_bridge.md`](intervention_bridge.md)）。

#### 4.1.3 ステップ ID と実行順

```python
from backend.app.core.support_agent import STEP_IDS

print(STEP_IDS)

# 出力例:
# ('analyze', 'profile', 'plan', 'execute', 'confidence', 'gate', 'web', 'no_info', 'action')
```

> ⚠️ **このタプルが実行順である。** 呼称（0-(A) / ①〜⑥ / ④'）とは並びが違い、
> **④' `no_info` は ⑤ `web` の後**に来る（[`core_process_flow.md` §1.2](core_process_flow.md) の対応表）。

#### 4.1.4 結果の JSON 化（API レスポンス・`result` イベント）

```python
from backend.app.core.support_agent import SupportResult, result_to_dict

r = SupportResult(
    answer="住民票の写しは窓口かコンビニ交付で取得できます。",
    citations=["[社内] gov_faq_anthropic: 住民票の交付"],
    groundedness=0.83, groundedness_decided=6,
    decision="answer", vertical="gov",
)
d = result_to_dict(r)

print(f"decision={d['decision']} groundedness={d['groundedness']} vertical={d['vertical']}")
print(f"multi-question 既定: is_multi_question={d['is_multi_question']} "
      f"deferred={d['deferred_questions']}")

# 出力例:
# decision=answer groundedness=0.83 vertical=gov
# multi-question 既定: is_multi_question=False deferred=[]
```

> 0-(A) 由来の 7 フィールドは**すべて optional**で、単一質問では既定値のまま返る。
> 既存のフロント・API クライアントの挙動は変わらない（[`core_process_flow.md` §1.6](core_process_flow.md)）。


### 4.2 SupportEvent クラス

パイプラインの進捗イベント。`emit` 経由で呼び出し側（Web=SSE）へ渡る。

#### コンストラクタ: `__init__`

**概要**: 進捗イベントを構築する dataclass。

```python
SupportEvent(
    type: str,
    step: Optional[str] = None,
    status: Optional[str] = None,
    title: str = "",
    message: str = "",
    data: Dict[str, Any] = {},
)
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `type` | str | - | `step` / `log` / `intervention` / `result` / `error` |
| `step` | Optional[str] | None | ステップ ID（`STEP_IDS` のいずれか） |
| `status` | Optional[str] | None | `started` / `finished` / `skipped`（type=step 時） |
| `title` | str | "" | ステップ開始時の見出し |
| `message` | str | "" | ログメッセージ |
| `data` | Dict[str, Any] | `{}` | 付随データ（result 時は SupportResult の dict） |

| 項目 | 内容 |
|------|------|
| **Input** | `type: str`, `step`, `status`, `title`, `message`, `data` |
| **Process** | フィールドを保持する（振る舞いなし） |
| **Output** | `SupportEvent` インスタンス |

**戻り値例**:
```python
SupportEvent(type="step", step="plan", status="started", title="① Plan（planner）")
```

```python
# 使用例
emit(SupportEvent(type="log", step="gate", message="[gate] answer（未確認注記）"))
```

### 4.3 SupportResult クラス

サポート回答の結果。API レスポンス（`SupportResultModel`）へ JSON 化される。

#### コンストラクタ: `__init__`

**概要**: 回答本文・出典・groundedness・decision・アクション結果・KPI メタを保持する dataclass。

```python
SupportResult(
    answer: Optional[str],
    citations: List[str] = [],
    groundedness: float = 0.0,
    groundedness_decided: int = 0,
    decision: Decision = "escalate",
    warning: bool = False,
    used_web: bool = False,
    source_agreement: Optional[float] = None,
    contradiction: bool = False,
    action: Optional[ActionRequest] = None,
    action_result: Optional[str] = None,
    vertical: Optional[str] = None,
    overall_confidence: float = 0.0,
    intent: Optional[Intent] = None,
    forced_escalate: bool = False,
    identity_checked: bool = False,
    no_info_detected: bool = False,
    web_reused: bool = False,
    is_multi_question: bool = False,
    question_clusters: List[QuestionCluster] = [],
    adopted_cluster_index: Optional[int] = None,
    reconstructed_query: Optional[str] = None,
    deferred_questions: List[str] = [],
    out_of_scope_questions: List[str] = [],
    out_of_scope_guidance: str = "",
    scope_warning: str = "",
    security_notes: List[str] = [],
    injection_detected: bool = False,
    usage: Optional[Dict[str, Any]] = None,
)
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `answer` | Optional[str] | - | 回答本文（escalate 時も内部回答が入りうる） |
| `citations` | List[str] | `[]` | 出典表示（`[社内]` / `[Web]` プレフィックス付き） |
| `groundedness` | float | 0.0 | 支持率（採用した検証結果の support_rate） |
| `groundedness_decided` | int | 0 | 判定できた主張数（supported+contradicted。0=判定不能） |
| `decision` | Decision | "escalate" | `answer` / `escalate` |
| `warning` | bool | False | 未確認の注意書きを付けるか（中信頼、または ③ で矛盾と判定された主張があるとき） |
| `used_web` | bool | False | Web を使ったか（動的 or ⑤ フォールバック） |
| `source_agreement` | Optional[float] | None | 内部×Web の意味的一致度 |
| `contradiction` | bool | False | 矛盾の可能性 |
| `action` | Optional[ActionRequest] | None | 実施（予定）のアクション |
| `action_result` | Optional[str] | None | アクション結果メッセージ |
| `vertical` | Optional[str] | None | 適用した業界プロファイル |
| `overall_confidence` | float | 0.0 | executor の総合信頼度 |
| `intent` | Optional[Intent] | None | 意図分類の結果 |
| `forced_escalate` | bool | False | エスカレ語による強制エスカレか（KPI） |
| `identity_checked` | bool | False | 本人確認ステップが起動したか（KPI） |
| `no_info_detected` | bool | False | 情報なし検知で escalate に倒したか |
| `web_reused` | bool | False | ⑤で executor の Web 結果を再利用したか |
| `is_multi_question` / `question_clusters` / `adopted_cluster_index` | bool / List / Optional[int] | False / `[]` / None | 0-(A) の話題の分割と、採用した話題 |
| `reconstructed_query` | Optional[str] | None | 0-(A) が整理した後の質問文 |
| `deferred_questions` | List[str] | `[]` | 今回は答えず保留した質問 |
| `out_of_scope_questions` / `out_of_scope_guidance` | List[str] / str | `[]` / `""` | 担当範囲外の質問と窓口の案内 |
| `scope_warning` | str | `""` | 業界のコレクションが Qdrant に 1 つも無いときの警告（P-09）。無ければ空 |
| `security_notes` | List[str] | `[]` | AI への命令のような文が見つかったときの警告。Web の結果を除いた知らせと、登録した文書にある知らせ（[`grace/docs/untrusted.md`](../../../../grace/docs/untrusted.md)） |
| `injection_detected` | bool | False | 登録した文書に見つかったため、有人へ回したか |
| `usage` | Optional[Dict[str, Any]] | None | LLM の呼び出し回数・トークン・料金。合計とモデル別・ステップ別（[`grace/docs/usage.md`](../../../../grace/docs/usage.md) §4.2 `summary`） |

| 項目 | 内容 |
|------|------|
| **Input** | 上記フィールド（`answer` は必須） |
| **Process** | フィールドを保持する（振る舞いなし） |
| **Output** | `SupportResult` インスタンス |

**戻り値例**:
```python
SupportResult(
    answer="30日以内であれば返品可能です。…",
    citations=["[社内] ec_policy_anthropic/return.md"],
    groundedness=0.83, groundedness_decided=3,
    decision="answer", warning=False, vertical="ec",
)
```

```python
# 使用例
result = run_support_agent_core("返品したい", vertical="ec")
print(result.decision, result.groundedness)
# answer 0.83
```

### 4.4 パイプライン関数

#### `run_support_agent_core`

**概要**: GRACE-Support パイプラインを実行する。進捗は
`emit`、HITL は `confirm` で解決する。

```python
def run_support_agent_core(
    query: str = DEFAULT_QUERY,
    verbose: bool = False,
    use_web: bool = True,
    do_action: bool = True,
    dry_run: bool = True,
    vertical: Optional[str] = None,
    identity: Optional[Dict[str, str]] = None,
    emit: Optional[EmitFn] = None,
    confirm: Optional[ConfirmFn] = None,
    defer_action: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Optional[SupportResult]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `query` | str | `DEFAULT_QUERY` | 問い合わせ内容 |
| `verbose` | bool | False | 詳細ログ（groundedness 内訳等） |
| `use_web` | bool | True | ⑤ Web フォールバックの有効化 |
| `do_action` | bool | True | ⑥ アクション実行の有効化 |
| `dry_run` | bool | True | アクションをドライラン（安全） |
| `vertical` | Optional[str] | None | 業界プロファイル（gov/saas/ec） |
| `identity` | Optional[Dict[str, str]] | None | 本人確認用の識別子 |
| `emit` | Optional[EmitFn] | None | 進捗イベントのコールバック（None=通知なし） |
| `confirm` | Optional[ConfirmFn] | None | HITL 解決コールバック（None=無条件承認。テスト・スクリプト用） |
| `defer_action` | Optional[Callable[[Dict], None]] | None | ⑥ の承認待ちを保存して終わるときの受け取り先。渡すのはジョブの runner（`jobs._support_runner`）だけ。渡すと ⑥ で承認が要るとき待たずに残りを終え、`result` イベントの代わりに `defer_action(payload)` を呼ぶ（⑥ の finished も出さない。§4.5） |

| 項目 | 内容 |
|------|------|
| **Input** | `query`, `verbose`, `use_web`, `do_action`, `dry_run`, `vertical`, `identity`, `emit`, `confirm` |
| **Process** | 1. `ANTHROPIC_API_KEY` チェック（未設定なら error イベント→None）<br>2. **`config = copy.deepcopy(get_config())`（P-08・リクエスト単位の設定分離）**、planner/executor/verifier/handler を生成、意図分類・情報なし判定をメモ化配線<br>3. 0-(A) `refine_question()` で話題・観点に整理（失敗したら元の文のまま）→ 担当範囲で分ける → 範囲内の話題が 2 つ以上なら HITL で選択（拒否・タイムアウトは元の文のまま 1 問）<br>4. S1 業界プロファイル適用（検索スコープ・方針・Web優先ドメインを config へ注入。§4.4.1）<br>5. ①Plan（`create_plan_for_topic(adopted_topic)`）→ ②Execute（Web 検索とその理由を `web_searches` で受け取る）<br>6. ③Groundedness（**出典本文を渡す**・P-01） → ④回答ゲート＋強制エスカレ（エスカレ語は**原文**で照合）＋④救済<br>7. ⑤Web フォールバック（escalate かつ非強制時。採用した話題の観点ごとの `web_query` で検索。重複時は再検証のみ）<br>8. ④'情報なし回答検知（Webのみ出典は強制判定）<br>9. ⑥アクションの決定（アクション語は**原文**で照合）→本人確認→HITL CONFIRM→アクション実行（`defer_action` があれば承認を待たずに承認待ちの文を入れる）<br>10. KPI メタ付与→`result` イベント発行（`defer_action` で承認待ちにしたときは発行せず `defer_action(payload)`） |
| **Output** | `Optional[SupportResult]`: 成功時は結果、APIキー未設定時は `None` |

**戻り値例**:
```python
SupportResult(
    answer="…", citations=["[社内] …", "[Web] …（https://…）"],
    groundedness=0.75, decision="answer", warning=True,
    used_web=True, web_reused=True, vertical="ec",
)
```

```python
# 使用例（Web ワーカーからの配線）
events = []
result = run_support_agent_core(
    "返品したい", vertical="ec",
    emit=events.append,             # SSE ストリームへ配線
    confirm=bridge.resolver,        # InterventionBridge の承認待ち
)
```

#### 4.4.1 リクエスト単位の設定分離とプロファイル配線（S1 の内部）

`run_support_agent_core` が**冒頭で必ず行う**設定の扱い。ここを誤ると並行実行時に
リクエスト同士が干渉するため、パイプライン本体より先に押さえる必要がある。

```python
# P-08: シングルトン config をそのまま書き換えない
config = copy.deepcopy(get_config())
...
# S1: 業界プロファイルを config へ配線（tools は config 参照を保持＝実行時に効く）
config.qdrant.allowed_collections   = list(profile.collections) if profile else []
config.llm.prompt_addendum          = profile.build_prompt_addendum() if profile else ""
config.web_search.preferred_domains = list(profile.preferred_domains) if profile else []
```

| 配線先 | 値 | 効果範囲 | 対応 |
|---|---|---|---|
| `config.qdrant.allowed_collections` | `profile.collections` | **内部 RAG 検索のみ** | S1 |
| `config.llm.prompt_addendum` | `profile.build_prompt_addendum()`（業界方針＋`SCOPE_POLICY`） | reasoning（生成側） | W-2 |
| `config.web_search.preferred_domains` | `profile.preferred_domains` | Web 検索の**並べ替え（加点）** | W-1 |

> ⚠️ **P-08（設定分離）**: 業界プロファイルに合わせて config を書き換えるため、
> シングルトンをそのまま使うと `jobs.py` がジョブごとに立てるワーカースレッド同士で
> 値を奪い合う（**gov のリクエストが ec の検索スコープで走る**等）。リクエスト単位の
> ディープコピーを作り、以降の生成物（planner / executor / tools / verifier …）は
> すべてこのコピーを参照させる。

> 📝 **なぜ生成側でスコープを担保するか（W-2）**: 検索スコープが効くのは内部 RAG だけで、
> ⑤ Web フォールバックと executor の動的 `web_search` にはドメイン制限が無い。
> よって「担当範囲外の話題を回答しない」ことは `SCOPE_POLICY` の注入で担保する。
> 詳細は [`core/docs/verticals.md`](./verticals.md) §5.2。

> 📝 **W-1 は絞り込みではない**: `preferred_domains` は一致した結果を加点して上位へ
> 並べ替えるだけで、非一致も残す。絞り込むと 0 件化 → 情報なし回答 → ④' の誤エスカレへ連鎖する。

**③ Groundedness へ渡す出典（P-01）**: 識別子ではなく**本文**を渡す。本文が取れない
経路では出典ラベルへフォールバックする。

```python
internal_source_texts = _collect_source_texts(result.step_results)
verify_sources = internal_source_texts or [_citation_text(c) for c in internal_citations]
```

識別子（ファイル名）だけを渡すとどの主張も裏付けられず全 neutral になり、
`support_rate = supported / (supported + contradicted)` の**分母が 0** になる
（詳細は [`core/docs/gates.md`](./gates.md) §4.4 `_collect_source_texts`）。

**業界のナレッジが無いことの知らせ（`_scope_warning`）**: 0-(B) で、業界プロファイルのコレクションが Qdrant に 1 つも無ければ、
`「業界「EC」のナレッジ（…）が Qdrant にありません。社内ナレッジを使わずに答えています。」` を作り、`scope_warning` に入れる（P-09・2026-12-21）。
検索ツールは業界の外を探さないので、社内ナレッジは 0 件のまま Web 検索や有人へ進む。判定は変えない。
Qdrant につながらない（`search_candidates` が None）・確かめるときに例外が出たときは知らせない（別の失敗として検索側が扱う）。

**怪しい文の知らせ（`_injection_notes`）**: ④' と費用の上限の判定のあと、⑥ の前に、`WebSearchTool.injection_hits` と
`StepResult.injection_notes` を集めて `security_notes` を作る。登録した文書に見つかったときだけ `decision="escalate"` にする。
根拠の検証は「資料に書いてあるか」しか見ないので、書き換えられた文書の偽の内容でも合格してしまうためである。

### 4.5 アクション関数

#### `_perform_action`

**概要**: 本人確認 → HITL（CONFIRM 承認）→ バックエンド実行 の順でアクションを行う。未確認・
タイムアウト時は安全側（実行せず有人対応）に倒す。

```python
def _perform_action(
    action: ActionRequest,
    handler,
    backend,
    identity_verifier=None,
    identity: Optional[Dict[str, str]] = None,
    emit_log: Optional[Callable[[str], None]] = None,
    defer: Optional[Callable[[ActionDecision], str]] = None,
) -> str
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `action` | ActionRequest | - | 実行するアクション（action_type / args） |
| `handler` | InterventionHandler | - | HITL 承認ハンドラ |
| `backend` | ActionBackend | - | 実行先（dry-run/webhook/pseudo） |
| `identity_verifier` | 任意 | None | 本人確認器（None なら本人確認スキップ） |
| `identity` | Optional[Dict[str, str]] | None | 提示された識別子 |
| `emit_log` | Optional[Callable[[str], None]] | None | ログ出力先（None なら print） |
| `defer` | Optional[Callable[[ActionDecision], str]] | None | 承認が要るとき、待たずに `defer(decision)` を呼んでその戻り値（承認待ちの文）を返す。実行もしない（段階 B） |

| 項目 | 内容 |
|------|------|
| **Input** | `action`, `handler`, `backend`, `identity_verifier`, `identity`, `emit_log`, `defer` |
| **Process** | 1. 本人確認（未確認なら有人へ引き継ぎメッセージを返す）<br>2. `action.requires_confirmation` かつ `backend.has_side_effects`（属性が無ければ True＝安全側）のときだけ `ActionDecision(CONFIRM)` を `handler.handle()`（`defer` があれば `handler` を呼ばずに `defer(decision)` を返す）。dry-run（副作用なし）では承認を省いてログに残す<br>3. 非承認: timeout→エスカレ / それ以外→キャンセル<br>4. 承認（または承認不要）: `backend.execute(action_type, args)` |
| **Output** | `str`: 実行結果／引き継ぎ／タイムアウト／キャンセルのメッセージ |

**戻り値例**:
```python
"[DRY-RUN] 'create_ticket' を実行（ログのみ・args={'summary': '...'}）"   # dry-run バックエンド（承認なし）
```

```python
# 使用例
msg = _perform_action(action, handler, backend,
                      identity_verifier=verifier, identity={"order_id": "A1"})
print(msg)
```

#### `DeferredAction` / `resume_support_action`（2026-12-21〜）

⑥ の承認を、スレッドを止めて待たずに**保存して終わる**ための 2 つ。ジョブの runner（`jobs._support_runner`）が `run_support_agent_core(defer_action=...)` を呼び、
承認が要ると `DeferredAction(payload)` を返す。`JobManager` がそれを保存し、承認・拒否・期限切れのどれかが来たときに 1 回だけ `resume_support_action()` を呼ぶ。
`payload` のキー・IPO・使用例は [`job_store.md`](job_store.md) §8.1（例 2）と §8.5。

```python
@dataclass
class DeferredAction:
    payload: Dict[str, Any]

def resume_support_action(
    payload: Dict[str, Any],
    decision: str,                      # "approve" / "reject" / "timeout"
    emit: Optional[EmitFn] = None,
    intervention_id: str = "",
) -> Dict[str, Any]
```

| decision | 出すイベント | `action_result` |
|---|---|---|
| `approve` | `intervention`（resolved・proceed）→ log → ⑥ finished → result | `create_action_backend(dry_run=保存した値).execute(...)` の文 |
| `reject` | `intervention`（resolved・cancel）→ log → ⑥ finished → result | 「アクション '…' はキャンセルされました」 |
| `timeout` | `intervention`（timeout）→ log → ⑥ finished → result | 「承認待ちがタイムアウトしたため '…' は実行せず、有人対応へエスカレーションします」 |

文は `_perform_action` と同じにしてある（画面・評価が同じ文を前提にしている）。

---

## 5. 設定・定数

### 5.1 STEP_IDS

パイプラインのステップ ID（UI タイムライン表示と対応）。

```python
STEP_IDS = (
    "analyze", "profile", "plan", "execute", "confidence",
    "gate", "web", "no_info", "action",
)
```

| 値 | 説明 |
|----|------|
| `analyze` | 0-(A) 質問の整理（`refine_question`・毎回 LLM 1 回）→ 担当範囲で分ける → 範囲内の話題が複数なら選択 |
| `profile` | 0-(B) 業界プロファイル適用（`--vertical` 指定時のみ） |
| `plan` | ① Plan |
| `execute` | ② Execute（観点ごとの内部RAG → reasoning。`finished` の data に `used_web` / `web_searches`〔検索語と理由〕） |
| `confidence` | ③ Groundedness |
| `gate` | ④ 回答ゲート＋強制エスカレ＋④救済 |
| `web` | ⑤ Web フォールバック |
| `no_info` | ④' 情報なし回答検知 |
| `action` | ⑥ Action（本人確認 → HITL CONFIRM → 実行） |

### 5.2 AUTO_PROCEED

```python
AUTO_PROCEED = InterventionResponse(action=InterventionAction.PROCEED)
```

| 定数名 | 用途 | 注意 |
|-------|------|------|
| `AUTO_PROCEED` | 非対話用の無条件承認（実行はドライランで安全） | ⚠️ Web（`backend.app.api`）では使用禁止。承認は必ず `InterventionBridge` を経由する（受け入れ条件 §5-2） |

---

## 6. 使用例

### 6.1 基本的なワークフロー（スクリプトから直接・自動承認）

```python
from backend.app.core.support_agent import run_support_agent_core

result = run_support_agent_core(
    query="パスワードを忘れました",
    vertical=None,
    emit=lambda e: print(f"[{e.type}] {e.step} {e.message}"),
    # confirm 省略 → AUTO_PROCEED（ドライランで安全）
)
print(result.decision, result.answer)
```

### 6.2 応用ワークフロー（Web・SSE ＋ HITL 承認待ち）

```python
from backend.app.core.intervention_bridge import InterventionBridge

events = []
bridge = InterventionBridge(emit=events.append)

result = run_support_agent_core(
    query="返品したい", vertical="ec", dry_run=True,
    emit=events.append,        # → SSE で逐次配信
    confirm=bridge.resolver,   # → CONFIRM でフロント承認待ち
)
# events には step/log/intervention/result が seq 順に蓄積される
```

---

## 7. エクスポート

本モジュールに `__all__` 定義はない。他モジュール（`jobs.py` / `intervention_bridge.py`）
から参照される主なシンボル:

```python
# 公開シンボル（明示的 __all__ はなし）
SupportEvent
SupportResult
result_to_dict
run_support_agent_core
DeferredAction
resume_support_action
PENDING_ACTION_MESSAGE
AUTO_PROCEED
STEP_IDS
EmitFn        # type alias: Callable[[SupportEvent], None]
ConfirmFn     # type alias: Callable[[InterventionRequest], InterventionResponse]
```

---

## 8. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | — | 初版作成（イベント発行型コアパイプライン・SupportEvent/SupportResult・_perform_action の IPO ドキュメント） |
| 1.1 | — | 実コード再読による最新化: §4.3.1「リクエスト単位の設定分離とプロファイル配線」を新設し、P-08（`copy.deepcopy(get_config())` による並行実行時の相互汚染防止）・W-2（`build_prompt_addendum()` で `SCOPE_POLICY` を reasoning へ注入）・W-1（`preferred_domains` は除外ではなく加点）・P-01（groundedness へ出典**本文**を渡す／識別子のみだと全 neutral 化して支持率の分母が 0 になる）を追記。`run_support_agent_core` の Process 欄と責務表・主な責務に反映 |
| 1.3 | 2026-09-15 | **§4.1「使用例」を新設**（2026-09-15）。ドキュメント規約 `a_class_method_md_format.md` §6.1 が IPO 詳細セクションの冒頭に必須としている代表ワークフローが欠落していた。パイプラインの実行、ステップ ID と実行順、結果の JSON 化の 3 本を追加し、**実行して出力を確認した**（外部依存が要る例はその旨を明記）。旧 §4.1〜§4.4 は §4.2〜§4.5 へ繰り下げ |
| 1.4 | 2026-09-16 | 3 階建て再編（`reference/` へ移設）に伴い、冒頭へ**位置づけと上位文書への導線**を追加した |
| 1.5 | 2026-10-10 | テストの所在を `backend/tests/` からリポジトリ直下の `tests/` へ移したのに追随（パス・コマンド・import の表記） |
| 1.6 | 2026-10-11 | `backend/docs/reference/core_support_agent.md` から移した（`a_cross_doc_md_format.md` §1.1.2。リンクを付け替えた）。§4.1.2 にテストと同じスタブで 1 周流す例を追加し（既存を 4.1.3・4.1.4 へ繰り下げ）、実行して確かめた。4.1.1（本物）はキーが無い環境では `None` と `error` イベントになることを確かめて注記した |
| 1.7 | 2026-10-12 | backend/docs/ の横断文書の廃止（2026-10-12）に追随し、参照先を backend/app/docs/README_app.md・backend/app/api/docs/README_api.md・backend/app/core/docs/core_process_flow.md などへ付け替えた |
| 1.8 | 2026-10-12 | backend/docs/testing.md を直下 docs/testing.md へ、例文の実行ログを docs/examples/ へ移したのに追随（参照の付け替え） |
| 1.9 | 2026-10-14 | dry-run（副作用なし）では HITL CONFIRM を求めないようにした（grace_v2_local から移植・ActionBackend.has_side_effects）のに追随 |
| 1.10 | 2026-10-14 | 索引の改名（backend/app/docs/README_app.md → README_backend_app.md）に合わせて参照を付け替えた |
| 1.11 | 2026-10-30 | 0-(A) を `question_refiner.refine_question()`（毎回 LLM で話題・観点に整理）へ置き換え、①を `create_plan_for_topic`、②を `allow_react=False`・`web_searches`（Web 検索の理由）、⑤を観点ごとの `web_query` にしたのに追随。§4.1.2 を実行し直して出力を直した（`analyze:finished`）。`QuestionCluster` の注記を改めた |
| 1.12 | 2026-10-31 | ④ の強制エスカレ・⑥ のアクションの語を、0-(A) が書き直した回答用の質問文（`query`）ではなく原文（`original_query`）で照合するようにした |
| 1.13 | 2026-11-11 | ④ と ⑤ の `_answer_gate` に ③ の `has_contradiction` を渡し、矛盾と判定された主張がある回答は `warning=True` にした（`tests/test_contradiction_marks_unconfirmed.py`） |
| 1.14 | 2026-12-16 | `SupportResult.usage`（LLM のトークン・料金）と、実行ログの `[usage]` 行の追加に追随。§4.3 の一覧に抜けていた 0-(A) の 7 項目も実装に合わせて足した |
| 1.15 | 2026-12-17 | LLM 代が上限（`config.cost.per_query_limit_usd`・$0.50）に達して途中で止めた実行は、④' の後で必ず有人へ回すようになった（`grace/docs/usage.md` §4.2） |
| 1.16 | 2026-12-19 | ② の `execute(plan)` から引数 `allow_react` を外し、`executor.react_enabled` が真のとき、行った検索を実行ログに出すようにしたのに追随 |
| 1.17 | 2026-12-20 | `SupportResult` に `security_notes` / `injection_detected` を追加。登録した文書に AI への命令のような文があれば有人へ回す（`grace/docs/untrusted.md`） |
| 1.18 | 2026-12-21 | 業界のコレクションが Qdrant に無いときの警告 `scope_warning`（`_scope_warning()`。P-09）を追加 |
| 1.19 | 2026-12-21 | ⑥ の承認を待たずに保存して終わる経路を追記した（`run_support_agent_core(defer_action=...)`・`_perform_action(defer=...)`・`DeferredAction`・`resume_support_action()`・`PENDING_ACTION_MESSAGE`）。ジョブの runner だけが使う。詳細は [`job_store.md`](job_store.md) §4.5 |

---

## 付録: 依存関係図

```mermaid
flowchart LR
    CORE["core/support_agent.py"]

    subgraph GRACEPKG["grace"]
        PLAN["create_planner"]
        EXEC["create_executor"]
        VERIF["create_groundedness_verifier"]
        HANDLER["create_intervention_handler"]
        AGREE["create_source_agreement_calculator"]
        REG["create_tool_registry"]
        CFG["get_config"]
    end

    subgraph ACTIONS["support_actions"]
        BE["create_action_backend"]
        IDV["create_identity_verifier"]
    end

    subgraph INTERNAL["backend.app.core"]
        GATES["gates"]
        VERT["verticals"]
        QR["question_refiner"]
    end

    CORE --> PLAN
    CORE --> EXEC
    CORE --> VERIF
    CORE --> HANDLER
    CORE --> AGREE
    CORE --> REG
    CORE --> CFG
    CORE --> BE
    CORE --> IDV
    CORE --> GATES
    CORE --> VERT
    CORE --> QR
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class CORE,PLAN,EXEC,VERIF,HANDLER,AGREE,REG,CFG,BE,IDV,GATES,VERT,QR default
style GRACEPKG fill:#1a1a1a,stroke:#fff,color:#fff
style ACTIONS fill:#1a1a1a,stroke:#fff,color:#fff
style INTERNAL fill:#1a1a1a,stroke:#fff,color:#fff
```
