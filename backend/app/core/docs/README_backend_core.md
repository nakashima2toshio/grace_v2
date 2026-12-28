# README_backend_core.md - backend/app/core/ ディレクトリ概要

**Version 1.17** | 最終更新: 2026-12-29

`backend/app/core/` の入口となる文書。2 つのエージェント（GRACE-Support / GRACE-Review）のパイプライン本体と、
データ準備を含む 3 系統が共有するジョブ基盤を置く。各モジュールの引数・戻り値は各モジュールの文書（IPO）に置き、ここには書かない。
HTTP の受け口は [`../../api/docs/README_backend_api.md`](../../api/docs/README_backend_api.md)、アプリの組み立ては [`../../docs/README_backend_app.md`](../../docs/README_backend_app.md)。

> ⚠️ **本リポジトリは Anthropic 版。** 判定系は軽量モデル（`llm.light_model`。既定は `config.py::ModelConfig.LIGHT_MODEL`）、生成・推論は `llm.model`（既定は `ModelConfig.DEFAULT_MODEL`）。
> 姉妹リポジトリ `grace_v2_local`（Ollama 版）の同名ファイルとは中身が違うので、文書をコピーで持ち込まない（CLAUDE.md §5）。

---

## 目次

- [概要](#概要)
  - [主な責務](#主な責務)
  - [各責務対応のモジュール](#各責務対応のモジュール)
  - [アーキテクチャ構成図](#アーキテクチャ構成図)
- [1. モジュール一覧（索引）](#1-モジュール一覧索引)
- [2. 使い方（代表的なワークフロー）](#2-使い方代表的なワークフロー)
- [3. 公開 API（__init__.py）](#3-公開-api__init__py)
- [4. 処理フロー・データフロー](#4-処理フローデータフロー)
- [5. 既知の制約・残課題](#5-既知の制約残課題)
- [6. 変更履歴](#6-変更履歴)

---

## 概要

`backend/app/core/` は、`grace/`（planner / executor / confidence / intervention）・`agent_tools.py`・`support_actions.py`・
データ準備のパッケージといった**外側の部品を業務手順として組み立てる**層である。Support は 0-(A)〜⑥、Review は S1・①〜⑦ の 1 周を
1 関数で回し、進捗を `emit`、承認を `confirm` のコールバックで外へ出す。ジョブ基盤（`jobs.py`）は 3 系統の runner をパラメータ型で
引き分け、別スレッドで走らせてイベントを蓄積する。

### 主な責務

- GRACE-Support の 1 周（質問の整理 → 業界プロファイル → Plan → Execute → Confidence → 回答ゲート → Web → 情報なし検知 → Action）
- Support の判定（0-(A) 質問の整理・回答ゲート・強制エスカレ・救済・担当範囲・情報なし・出典の整形）
- 業界プロファイル（gov / saas / ec）の定義と、プロンプトへ注入する文字列
- GRACE-Review の 1 周（RuleSet → 分割 → 検索 → 検出 → 根拠検証 → 誤検知抑止 → Web → 重大度 → Action）
- Review の判定（二段判定・指摘ゲート・救済・重大度の調整）
- Review のルールセット（EC 広告 23 ルール）の定義
- 文字列だけで決まる事実（購入時の送料・返品条件）で Review の LLM 判定を補う
- ジョブの管理（runner の登録と解決・別スレッド実行・イベントの蓄積とリプレイ・SSE の keepalive と終端）
- HITL の承認待ち（ワーカーの同期待ち ⇔ API からの注入・タイムアウトは安全側）
- 既存パッケージの `logging` をジョブの進捗イベントへ転送する
- データ準備の 4 種の runner（チャンク化 / Q/A 生成 / 登録 / 削除）とステップ定義・承認の要否
- ジョブと承認待ちの保存（SQLite）・再起動の後始末・GRACE-Support ⑥ の承認からの再開

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | Support の 1 周 | `support_agent.py` | `run_support_agent_core()`（唯一の入口）・`STEP_IDS`・`SupportEvent` / `SupportResult` |
| 2 | Support の判定 | `gates.py` / `question_refiner.py` | `_answer_gate` / `_should_force_escalate` / `_detect_no_info_answer` / `split_by_scope` / `drop_uncited_web_citations` ほか。二段判定の第 1 段は LLM を呼ばない。0-(A) は `refine_question()`（毎回 LLM 1 回で話題・観点に整理） |
| 3 | 業界プロファイル | `verticals.py` | `PROFILES`（gov / saas / ec）・`get_profile()`・`build_prompt_addendum()`・`INTENT_MODEL`（直接使わない。CLAUDE.md §3.1） |
| 4 | Review の 1 周 | `review_agent.py` | `run_review_agent_core()`・`split_segments()`・`REVIEW_STEP_IDS`。③・④ は並列（`GRACE_REVIEW_WORKERS`） |
| 5 | Review の判定 | `review_gates.py` | `select_candidate_rules()`（キーワード）/ `select_document_rules()`（表記漏れ・文書全体）/ `review_gate()` / `should_rescue_finding()` ほか |
| 6 | ルールセット | `rulesets.py` | `RULESETS`・`get_ruleset()`・`RuleSet` / `RuleItem`（`public_description()` / `retrieval_query()` / `citation()`） |
| 7 | 文字列の事実 | `review_facts.py` | `purchase_shipping_shown()`（tokusho-01）/ `return_terms_not_worse()`（policy-01）。読めなければ何も言わない |
| 8 | ジョブの管理 | `jobs.py` | `JobManager`・`register_runner()`・`JobParams`・`SSE_KEEPALIVE`・`done_event()`・`MAX_FINISHED_JOBS` |
| 9 | HITL の承認待ち | `intervention_bridge.py` | `InterventionBridge.resolver()`（ワーカー側でブロック）/ `resolve()`（API 側）。タイムアウトは CANCEL |
| 10 | ログの転送 | `job_logs.py` | `capture_logs()`（with の間だけ・作ったスレッドのログだけ）・`JobLogHandler.set_step()` |
| 11 | データ準備の runner | `data_jobs.py` | `ChunkingParams` / `QaGenerationParams` / `RegisterParams` / `DeleteParams` と各 runner。削除は常に、登録は `recreate=True` のときだけ承認待ち |
| 12 | 保存と再開 | `job_store.py` ＋ `jobs.py` | `JobStore`（`logs/jobs.sqlite3`・`GRACE_JOB_DB`）・`JobManager.recover()`・⑥ の承認待ち（`DeferredAction` → 保存 → 1 回だけ閉じる） |

### アーキテクチャ構成図

```mermaid
flowchart TB
    subgraph CALLER["呼び出し側"]
        API["backend/app/api/<br>support・review・data"]
        TESTS["tests/（conftest のスタブ）・tests/e2e/（実 API）"]
    end
    subgraph CORE["backend/app/core/"]
        JOBS["jobs.py<br>JobManager・register_runner"]
        JST["job_store.py<br>JobStore"]
        BR["intervention_bridge.py"]
        JL["job_logs.py"]
        SA["support_agent.py"]
        GT["gates.py"]
        QR["question_refiner.py"]
        VT["verticals.py"]
        RA["review_agent.py"]
        RG["review_gates.py"]
        RS["rulesets.py"]
        RF["review_facts.py"]
        DJ["data_jobs.py"]
    end
    subgraph EXT["外部・下位モジュール"]
        GR["grace/<br>planner・executor・confidence・intervention・tools"]
        ACT["support_actions.py<br>ActionBackend（Support / Review 共用）"]
        DP["chunking/・qa_generation/・qa_qdrant/・services/"]
        LLM["Anthropic Claude"]
        EMB["Gemini Embedding"]
        QD["Qdrant"]
        SQL["logs/jobs.sqlite3"]
    end
    API --> JOBS
    TESTS --> SA
    TESTS --> RA
    JOBS --> BR
    JOBS --> SA
    JOBS --> JST
    JST --> SQL
    JOBS --> RA
    JOBS --> DJ
    SA --> GT
    SA --> QR
    SA --> VT
    RA --> RG
    RA --> RS
    RA --> RF
    DJ --> JL
    SA --> GR
    RA --> GR
    SA --> ACT
    RA --> ACT
    DJ --> DP
    GR --> LLM
    GR --> EMB
    GR --> QD
    DP --> QD
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class API,TESTS,JOBS,JST,BR,JL,SA,GT,QR,VT,RA,RG,RS,RF,DJ,GR,ACT,DP,LLM,EMB,QD,SQL default
style CALLER fill:#1a1a1a,stroke:#fff,color:#fff
style CORE fill:#1a1a1a,stroke:#fff,color:#fff
style EXT fill:#1a1a1a,stroke:#fff,color:#fff
```

**データフロー（要点）**: `api/` の `JobManager.start(params)` → パラメータ型から runner を引く → 別スレッドで
`run_support_agent_core` / `run_review_agent_core` / データ準備の runner を呼ぶ → `emit` のイベントを `Job` に蓄積（SSE がリプレイ）→
承認が要れば `InterventionBridge.resolver` で待つ → 結果の dict を `Job.result` に入れる。詳細は §4。

---

## 1. モジュール一覧（索引）

| モジュール | 文書 | 種別 | 行数 | Ver | 概要 |
|---|---|---|---:|---|---|
| `support_agent.py`（1,198 行） | [`support_agent.md`](support_agent.md) | E | 859 | 1.19 | GRACE-Support の 1 周（`run_support_agent_core`） |
| `gates.py`（874 行） | [`gates.md`](gates.md) | E | 1055 | 1.15 | Support の判定（回答ゲート・救済・担当範囲・保留した質問・情報なし・出典） |
| `question_refiner.py`（391 行） | [`question_refiner.md`](question_refiner.md) | E | 461 | 1.0 | 0-(A) 質問の整理（LLM で話題 → 観点。社内検索の文・Web 検索の語） |
| `verticals.py`（269 行） | [`verticals.md`](verticals.md) | E | 630 | 1.10 | 業界プロファイル（gov / saas / ec） |
| `review_agent.py`（1,498 行） | [`review_agent.md`](review_agent.md) | E | 1004 | 1.16 | GRACE-Review の 1 周（`run_review_agent_core`） |
| `review_gates.py`（567 行） | [`review_gates.md`](review_gates.md) | E | 942 | 1.10 | Review の判定（二段判定・指摘ゲート・救済・重大度） |
| `rulesets.py`（730 行） | [`rulesets.md`](rulesets.md) | E | 918 | 1.12 | ルールセット（EC 広告 23 ルール） |
| `review_facts.py`（166 行） | [`review_facts.md`](review_facts.md) | E | 458 | 1.1 | 文字列だけで決まる事実（送料・返品条件） |
| `jobs.py`（555 行） | [`jobs.md`](jobs.md) | E | 839 | 1.13 | ジョブの管理・runner の登録・SSE の keepalive と終端・保存と再開の配線 |
| `job_store.py`（369 行） | [`job_store.md`](job_store.md) | E | 741 | 1.4 | ジョブと承認待ちの保存（SQLite）・再起動の後始末・⑥ の承認からの再開（2026-12-21 新設） |
| `intervention_bridge.py`（139 行） | [`intervention_bridge.md`](intervention_bridge.md) | E | 520 | 1.7 | HITL の承認待ち（同期 ⇔ 非同期） |
| `job_logs.py`（193 行） | [`job_logs.md`](job_logs.md) | E | 390 | 1.6 | `logging` → 進捗イベント |
| `data_jobs.py`（781 行） | [`data_jobs.md`](data_jobs.md) | E | 568 | 1.16 | データ準備の 4 種の runner |
| —（ディレクトリ全体） | [`core_process_flow.md`](core_process_flow.md) | A | 646 | 1.14 | Support / Review の 1 周・設計判断とジョブ基盤の流れ（2026-10-12 新設。旧 `backend/docs/support_flow.md` / `review_flow.md` / `job_runtime.md`） |

> 行数は文書の行数（実測）。`__init__.py` は空（§3）。1 周の処理フローは [`core_process_flow.md`](core_process_flow.md)（本書 §4 に案内）。

---

## 2. 使い方（代表的なワークフロー）

> 📝 **確かめ方（2026-10-11）**: §2.1 は `PYTHONPATH=. python3 <例>.py` で実行した。本物の LLM・Embedding・Qdrant は API キーが要るので、
> `tests/conftest.py` のスタブに差し替えている（ジョブ基盤・HITL の橋渡し・ゲートの判定は本物）。実データで流すときは E2E
> （`GRACE_E2E=1`。[`docs/testing.md`](../../../../docs/testing.md) §1.2）を使う。

| やりたいこと | 入口 | 使用例 |
|---|---|---|
| Support を 1 周流す（API を通さずに） | `run_support_agent_core()` | [`support_agent.md`](support_agent.md) §4.1.1〜4.1.2 |
| Review を 1 周流す | `run_review_agent_core()` | [`review_agent.md`](review_agent.md) §4.1.1 |
| ジョブとして流し、承認を注入する（API と同じ組み立て） | `JobManager.start()` → `confirm()` | §2.1・[`jobs.md`](jobs.md) §4.1 |
| 新しいジョブ種別を足す | `register_runner()` | [`jobs.md`](jobs.md) §4.1.1 |
| 判定だけを確かめる（LLM を呼ばない第 1 段） | `gates.py` / `review_gates.py` / `review_facts.py` | [`gates.md`](gates.md) §4.1.2・[`review_gates.md`](review_gates.md) §4.1・[`review_facts.md`](review_facts.md) §4.1 |
| 業界プロファイル・ルールセットを引く | `get_profile()` / `get_ruleset()` | [`verticals.md`](verticals.md) §4.1・[`rulesets.md`](rulesets.md) §4.1 |

### 2.1 ジョブとして流し、承認を注入する

`api/support.py` と同じ組み立て（`JobManager.start(JobParams(...))`）で Support を 1 周流し、⑥ Action の承認待ちに `confirm()` で答える。

```python
import pytest

from backend.app.core.jobs import JobManager, JobParams
from tests.conftest import PipelineStub, install_pipeline_stub

# 本物の planner / executor / 根拠検証 / ツールは API キーと Qdrant が要るので、テストと同じスタブへ差し替える
mp = pytest.MonkeyPatch()
install_pipeline_stub(mp, PipelineStub())

mgr = JobManager()
job = mgr.start(JobParams(query="パスワードを忘れました"))   # api/support.py と同じ呼び方
for ev in job.stream_events():                              # GET /api/support/stream と同じ列
    if ev is None:
        continue
    if ev["type"] == "intervention" and ev["status"] == "waiting":
        print("承認待ち:", ev["message"].splitlines()[0])
        print("confirm:", mgr.confirm(job.job_id, ev["data"]["intervention_id"], approve=True))
    elif ev["type"] == "step" and ev["status"] != "started":
        print(ev["step"], ev["status"], end=" / ")
print()
print(job.status, job.result["decision"], job.result["action_result"][:10])
mp.undo()

# 実行結果:
# analyze skipped / profile skipped / plan finished / execute finished / confidence finished / gate finished / web skipped / no_info finished / 承認待ち: 信頼度が低いため確認が必要です。
# confirm: resolved
# action finished /
# completed answer [DRY-RUN]
```

> 📌 `stream_events()` は承認待ちの間 `None`（keepalive）を流し続けるので、同じスレッドで `confirm()` を呼べる（API では別のリクエスト）。
> 承認しない・`timeout_seconds` を過ぎると CANCEL（実行しない）で進む（[`intervention_bridge.md`](intervention_bridge.md) §4.1.2）。

---

## 3. 公開 API（__init__.py）

公開 API なし（`backend/app/core/__init__.py` は空）。`from backend.app.core.support_agent import run_support_agent_core` のように直接 import する。

> ⚠️ `review_agent.py` / `data_jobs.py` の import には副作用がある（`register_runner()` で runner を登録する）。`jobs.py` は Support の runner を
> 自分で登録し、Review・データ準備のモジュールを知らない（循環 import を避けるため）。

---

## 4. 処理フロー・データフロー

1 周の流れと設計判断は [`core_process_flow.md`](core_process_flow.md) にある（2026-10-12 に `backend/docs/` の
`support_flow.md` / `review_flow.md` / `job_runtime.md` の要点をまとめた）。

| 知りたいこと | 文書 |
|---|---|
| GRACE-Support の処理フロー（0-(A)〜⑥）・設計判断・複数質問クエリ・KPI | [`core_process_flow.md`](core_process_flow.md) §1 |
| GRACE-Review の処理フロー（S1・①〜⑦）・設計方針・データモデル・未決事項 | [`core_process_flow.md`](core_process_flow.md) §2 |
| ジョブ・SSE・HITL・runner 注入・失敗の扱い・制約（3 系統の共有基盤） | [`core_process_flow.md`](core_process_flow.md) §3 |
| データ準備（チャンク化 → Q/A 生成 → Qdrant 登録 → 削除） | [`data_jobs.md`](data_jobs.md)・[`api/docs/data.md`](../../api/docs/data.md) |
| 業界プロファイル・ルールセットの一覧と増やし方・規程コレクションの準備 | [`verticals.md`](verticals.md)・[`rulesets.md`](rulesets.md) |
| モデル名の解決（`judge_model()` / `detect_model()`）・UI からの上書き | [`README_backend_app.md`](../../docs/README_backend_app.md) §4.3 |

| データ | 形式 | 作る側 | 使う側 |
|---|---|---|---|
| 進捗イベント | `SupportEvent`（dataclass。`type` / `step` / `status` / `title` / `message` / `data`） | 各 runner の `emit` | `Job.emit()` が `seq` / `ts` を足して蓄積 → SSE |
| 承認の要求と応答 | `InterventionRequest` → `InterventionResponse`（`grace/intervention.py`） | パイプライン（⑥・⑦・0-(A)・削除） | `InterventionBridge` ⇔ `JobManager.confirm()` |
| Support の結果 | `SupportResult`（`result_to_dict()` で dict） | `run_support_agent_core` | `Job.result` → `schemas.SupportResultModel` |
| Review の結果 | `ReviewResult`（`review_result_to_dict()`） | `run_review_agent_core` | `Job.result` → `schemas.ReviewResultModel` |

---

## 5. 既知の制約・残課題

| # | 内容 | 詳細 |
|---|------|------|
| 1 | ジョブはシングルプロセス前提。SQLite に保存するが（2026-12-21〜）、再起動で続きから走らせるのは GRACE-Support ⑥ の承認待ちだけで、ほかの実行中・承認待ちは「中断」になる。完了ジョブは `MAX_FINISHED_JOBS`（50）を超えると古いものから消える | [`job_store.md`](job_store.md) §4.4・[`core_process_flow.md`](core_process_flow.md) §3.3 |
| 2 | `run_support_agent_core` / `run_review_agent_core` は API キーが無いと**例外を出さず `None` を返し**、`error` イベントを 1 つ流す。パイプラインの途中の API 失敗も安全側の結果になるので、E2E は `api_errors` を見る（CLAUDE.md §2） | [`support_agent.md`](support_agent.md) §4.1.1 |
| 3 | `review_agent._judge_workers()` の docstring は「不正値は直列（1）」と書くが、実装は数値でないとき既定の 4（0 以下のときだけ 1） | [`review_agent.md`](review_agent.md) §5.4 |
| 4 | `capture_logs()` を同時に走らせたジョブが違う `level` を要求すると、先に入った方が勝つ（全ジョブが既定の INFO を使う限り問題にならない） | [`job_logs.md`](job_logs.md) |
| 5 | `review_facts` は「返品」を含む文だけを返品条件として読む（別の文の「返送料はお客様負担」は数えない）。読めないときは判定しないので、誤検知の抑止が働かないだけで誤った抑止はしない | [`review_facts.md`](review_facts.md) §4.1.3 |
| 6 | 文書の点検は §4.1 の使用例の実行とシンボルの網羅（未記載 0）までで、本文の記述を 1 行ずつ実装と突き合わせてはいない。2026-10-11 の点検で見つかった記述の誤り（`review_gates.md` の `select_candidate_rules`・`rulesets.md` の `description` 全文・`data_jobs.md` の kind）は直した | 各文書の変更履歴 |

### 5.1 テスト件数

2026-10-11 に `pytest` で実行した値（API キー・Qdrant 不要。外部依存は `tests/conftest.py` のスタブ）:

| テストファイル | 件数 | 対象 |
|---|---:|---|
| `tests/test_support_agent_core.py` | 14 | `support_agent.py`（代表シナリオ・ステップイベント・HITL） |
| `tests/test_question_refiner.py` / `test_refine_pipeline.py` / `test_question_scope_and_deferred.py` | 46 / 15 / 40 | 0-(A) `question_refiner.py`・その 1 周・担当範囲と保留（2026-10-30 実測） |
| `tests/test_vertical_scope.py` / `test_no_info_judge.py` | 11 / 18 | 担当範囲・④' 情報なし判定 |
| `tests/test_jobs_generic.py` / `test_done_event_timing.py` | 18 / 4 | `jobs.py`（runner の登録・終端イベントの時刻） |
| `tests/test_intervention_bridge.py` | 5 | `intervention_bridge.py` |
| `tests/test_job_store.py` | 18 | `job_store.py`・保存と再開（2026-12-21 実測） |
| `tests/test_job_logs.py` | 10 | `job_logs.py` |
| `tests/test_review_*.py`（26 本） | 409 | Review 系（`review_agent.py` 65・`review_facts.py` 15・`api/review.py` 21 ほか） |

```bash
PYTHONPATH=. .venv/bin/python -m pytest tests/test_support_agent_core.py tests/test_question_refiner.py \
  tests/test_refine_pipeline.py tests/test_question_scope_and_deferred.py tests/test_vertical_scope.py tests/test_no_info_judge.py \
  tests/test_jobs_generic.py tests/test_intervention_bridge.py tests/test_job_logs.py \
  tests/test_done_event_timing.py tests/test_review_*.py -q
# 2026-10-30 実測: 590 passed
```

> データ準備の runner（`data_jobs.py`）は `tests/test_data_jobs.py`（46 件・[`README_backend_api.md`](../../api/docs/README_backend_api.md) §5.1）が通す。


### 5.2 触るときの注意（落とし穴とチェックリスト）

| 注意 | 理由 |
|---|---|
| **Support と Review は部品を共用している**（`GroundednessVerifier` / `InterventionBridge` / `support_actions.py` / `jobs.py` / `gates.py::_match_keyword` / `judge_model`） | Support のつもりで入れた変更が Review を壊す。共用部品を触ったら `tests/test_review_*.py` も流す |
| `review_agent.py` / `data_jobs.py` は **import 時に** `register_runner()` を実行する | 「使われていない import」に見えても消すと `_resolve_runner` が `TypeError: 未登録の params 型です` を出す。逆に `jobs.py` から Review / データ準備を import すると循環 import になる |
| `capture_logs()` は**プロセス全体のロガー**に付くので、スレッド ID で絞り（別ジョブのログが混ざらない）、ロガー level を参照カウントで戻している（`job_logs.py`） | どちらの守りも消すと実測で壊れる。必ず `with` で使う（外し忘れるとハンドラが積み上がり 1 行が N 回転送される） |
| HITL のタイムアウトは `CANCEL`（**実行しない**）で、ジョブは失敗させずに続行する | 「返事が無い＝承認」にすると破壊的操作が無人で走る。`AUTO_PROCEED`（自動承認）を Web 経路へ持ち込まない |
| モデル名は `judge_model(config)` / `detect_model(config)` を通す | `INTENT_MODEL` / `ModelConfig.DEFAULT_MODEL` を直接使うと設定と食い違う（[`README_backend_app.md`](../../docs/README_backend_app.md) §4.3.1） |
| ステップ番号（①〜⑦）は実行順と一致しない | Support は `web`（⑤）の後に `no_info`（④'）、Review は `web`（⑥）の後に `severity`（⑤）。表示順は `STEP_IDS` / `REVIEW_STEP_IDS` の定義順 |

ジョブ種別を足す・ジョブ基盤を触るときのチェックリスト:

- [ ] `register_runner()` を**そのモジュールの import 時**に呼んでいるか
- [ ] runner は `(params, emit, confirm) -> Optional[dict]` のシグネチャか。失敗時に `None` を返すなら、**その前に `error` イベントを emit** しているか
- [ ] 破壊的操作なら CONFIRM を出しているか（タイムアウト＝実行しない、で正しいか）
- [ ] 外部パッケージの進捗を出したいなら `capture_logs()` を `with` で使ったか
- [ ] `done_event` の `ts` / `started_at` を落としていないか（画面の所要時間が消える）
- [ ] 3 系統すべてに効く変更なら、`tests/test_jobs_generic.py` と Review 系のテストを流したか

---

## 6. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-10-11 | 新規作成（`a_cross_doc_md_format.md` §1.1.2・§1.2）。`backend/docs/reference/core_*.md` の 10 本を本ディレクトリへ移し（接頭辞を外した）、文書の無かった `review_facts.py` の文書を足した。§2.1 はテストと同じスタブで実行して確かめた |
| 1.1 | 2026-10-12 | `backend/docs/` の廃止にあわせ、§4 の参照先を新設の `core_process_flow.md` などへ付け替え、§5.2（`pitfalls.md` の落とし穴と `job_runtime.md` §8 のチェックリスト）を追加した。§4 冒頭の「`core_process_flow.md` には分けない」という方針は、`backend/docs/` を置かないことにしたので改めた |
| 1.2 | 2026-10-12 | backend/docs/testing.md を直下 docs/testing.md へ、例文の実行ログを docs/examples/ へ移したのに追随（参照の付け替え）。§5.2 を §5.1 の後ろへ移した（見出しの番号順） |
| 1.3 | 2026-10-14 | 索引の改名（frontend/docs/README.md → README_frontend.md、README_api.md → README_backend_api.md、README_core.md → README_backend_core.md）に合わせて参照を付け替えた |
| 1.4 | 2026-10-14 | 索引の改名（backend/app/docs/README_app.md → README_backend_app.md）に合わせて参照を付け替えた |
| 1.5 | 2026-10-14 | 既定モデル名を config.py::ModelConfig（DEFAULT_MODEL / LIGHT_MODEL）の 1 か所にまとめたのに追随 |
| 1.6 | 2026-10-30 | 0-(A) を `question_refiner.py`（新設）へ置き換えたのに追随。索引に `question_refiner.md` を足し、`gates.py` の行の概要と行数を直した。§5.1 の複数質問のテスト（削除）を新しいテストに差し替え、実行して件数を書き直した |
| 1.7 | 2026-12-18 | Review ③ Detect のプロンプトキャッシュに追随（索引の行数・Ver） |
| 1.8 | 2026-12-19 | ② の `execute(plan)` の変更に追随（索引の行数・Ver） |
| 1.9 | 2026-12-20 | 怪しい文の警告（`security_notes`）に追随（索引の行数・Ver） |
| 1.10 | 2026-12-21 | 業界のナレッジが無いときの警告（`scope_warning`）に追随（索引の行数・Ver） |
| 1.11 | 2026-12-21 | `job_store.py`（ジョブと承認待ちの保存・再開。2026-12-21）を索引・責務・構成図・制約・テスト件数に足し、`jobs.py`・`support_agent.py`・`core_process_flow.md` の行数と版を更新した |
| 1.12 | 2026-12-22 | `job_store.md`（1.3）・`jobs.py` の行数を更新した |
| 1.13 | 2026-12-23 | `job_store.md`（1.4）の行数・Ver を更新した |
| 1.14 | 2026-12-23 | `jobs.md` v1.13・`intervention_bridge.md` v1.7・`core_process_flow.md` v1.13 に追随（行数・Ver） |
| 1.15 | 2026-12-23 | 特商法の表記が別ページにある広告（`separate_page`）の実装に追随（索引の行数・Ver） |
| 1.16 | 2026-12-28 | `rulesets.md` v1.11 に追随（行数・Ver） |
| 1.17 | 2026-12-29 | `rulesets.py`（730 行）と `rulesets.md` v1.12 に追随 |
