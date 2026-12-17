# executor.py - GRACE計画実行エージェント ドキュメント

**Version 4.26** | 最終更新: 2026-12-17

---

## 目次

1. [概要](#概要)
   - [主な責務](#主な責務)
   - [各責務対応のモジュール](#各責務対応のモジュール)
   - [主要機能一覧](#主要機能一覧)
2. [アーキテクチャ構成図](#1-アーキテクチャ構成図)
   - [システム全体構成](#11-システム全体構成)
   - [データフロー](#12-データフロー)
3. [モジュール構成図](#2-モジュール構成図)
   - [内部モジュール構成](#21-内部モジュール構成)
   - [外部依存関係](#22-外部依存関係)
   - [内部依存モジュール](#23-内部依存モジュール)
4. [クラス・関数一覧表](#3-クラス関数一覧表)
   - [クラス一覧](#31-クラス一覧)
   - [関数一覧（カテゴリ別）](#32-関数一覧カテゴリ別)
5. [クラス・関数 IPO詳細](#4-クラス関数-ipo詳細)
   - [使用例](#41-使用例)
     - [基本的なワークフロー](#411-基本的なワークフロー)
     - [Web API と同じ組み立て方](#412-web-api-と同じ組み立て方)
     - [コールバック付きの使用](#413-コールバック付きの使用)
     - [ジェネレータ版の使用（進捗表示と一時停止からの再開）](#414-ジェネレータ版の使用進捗表示と一時停止からの再開)
     - [ReAct ループが選ばれる例](#415-react-ループが選ばれる例)
   - [ExecutionState データクラス](#42-executionstate-データクラス)
   - [Executor クラス](#43-executor-クラス)
   - [ファクトリ関数](#44-ファクトリ関数)
6. [設定・定数](#5-設定定数)
   - [モジュールレベル定数](#51-モジュールレベル定数)
   - [GraceConfigから使用される設定](#52-graceconfigから使用される設定)
7. [エクスポート](#6-エクスポート)
8. [変更履歴](#7-変更履歴)
9. [付録: 依存関係図](#付録-依存関係図)
10. [付録: 動的フォールバック連鎖](#付録-動的フォールバック連鎖)
11. [付録: ステータス遷移図](#付録-ステータス遷移図)

---

## 概要

`executor.py`は、GRACE（Guided Reasoning with Adaptive Confidence Execution）エージェントの計画実行コンポーネントです。Plannerが生成した`ExecutionPlan`を受け取り、各ステップを順次実行して結果を管理します。LLM呼び出しは`grace/llm_compat.py`の互換クライアント（`create_chat_client`）経由で Anthropic Claude（デフォルト `claude-sonnet-5-5`）に委譲され、Embedding は Gemini（`gemini-embedding-001`、3072次元）を継続利用します。

### 主な責務

- 計画の順次実行（ブロッキング版／ジェネレータ版）
- ステップ間の依存関係管理と検索ステップの並列プリフェッチ
- ツールの呼び出しと結果管理（ToolRegistry経由、timeout制御付き）
- RAG検索結果に基づく動的フォールバック連鎖（web_search／ask_user の動的挿入）
- 信頼度（Confidence）の計算と評価（LLM版／Heuristic版／groundedness較正）
- Human-in-the-Loop（HITL）介入処理（NOTIFY／CONFIRM／ESCALATE）
- 失敗時・低信頼度時のリプラン連携（ReplanOrchestrator）
- 実行状態の追跡とコールバック通知

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | 計画の順次実行 | `executor.py` | ブロッキング版（`execute_plan`）とジェネレータ版（`execute_plan_generator`）の2モード |
| 2 | ステップ間の依存関係管理と並列プリフェッチ | `executor.py` | `_check_dependencies`で依存確認、`_prefetch_parallel_searches`で同一ウェーブの検索を並列化 |
| 3 | ツールの呼び出しと結果管理 | `grace.tools` | ToolRegistryから取得したツールを`_execute_step`で実行（`_run_tool_with_timeout`でtimeout制御） |
| 4 | 動的フォールバック連鎖 | `executor.py` | `_evaluate_rag_relevance`／`_execute_dynamic_web_search`／`_execute_dynamic_ask_user` |
| 5 | 信頼度の計算と評価 | `grace.confidence` / `grace.calibration` | LLM版（`_llm_calculate_step_confidence`）・Heuristic版・groundedness ブレンド＋温度較正 |
| 6 | HITL介入処理 | `grace.intervention` | InterventionHandlerを通じてNOTIFY/CONFIRM/ESCALATEレベルの介入を処理 |
| 7 | 失敗時・低信頼度時のリプラン連携 | `grace.replan` | `_should_trigger_replan`の判定でReplanOrchestratorを起動 |
| 8 | 実行状態の追跡 | `executor.py` | ExecutionStateデータクラスで状態を管理、コールバックでUIに通知 |

### 主要機能一覧

| 機能 | 説明 |
|------|------|
| `ExecutionState` | 実行状態管理データクラス |
| `ExecutionState.__post_init__()` | 全ステップをPENDINGで初期化 |
| `ExecutionState.get_completed_outputs()` | 成功したステップの出力を取得 |
| `ExecutionState.get_completed_sources()` | 成功したステップのソースを取得 |
| `ExecutionState.get_completed_source_texts()` | 完了ステップの**出典本文**を取得（groundedness 検証用・P-01b） |
| `ExecutionState.can_replan()` | リプラン可能か判定 |
| `ExecutionState.get_execution_time_ms()` | 実行時間（ミリ秒）を取得 |
| `Executor` | 計画実行エージェントクラス |
| `Executor.__init__()` | コンストラクタ（各種コンポーネントの初期化） |
| `Executor.execute_plan_generator()` | 計画をジェネレータで実行（UI連携用） |
| `Executor.execute_plan()` | 計画を同期実行（ブロッキング版、ジェネレータをドレイン） |
| `Executor.execute()` | `execute_plan()` の統一エントリーポイント（Web API の入口が使う） |
| `Executor._handle_ask_user_response()` | ask_user 出力をUIへ渡しユーザー応答を反映 |
| `Executor._run_tool_with_timeout()` | ツールを timeout_seconds 制限付きで実行 |
| `Executor._prefetch_parallel_searches()` | 依存関係のない後続検索ステップを並列プリフェッチ |
| `Executor._should_trigger_replan()` | リプランを発火すべきか判定 |
| `Executor._check_dependencies()` | ステップの依存関係を確認 |
| `Executor._execute_step()` | 個別ステップの実行（ジェネレータ対応） |
| `Executor._prepare_tool_kwargs()` | ツール実行引数の準備 |
| `Executor._evaluate_rag_relevance()` | LLMでRAG結果の意味的適合性を判定 |
| `Executor._execute_dynamic_web_search()` | web_search を動的挿入実行 |
| `Executor._execute_dynamic_ask_user()` | ask_user を動的挿入実行 |
| `Executor._execute_fallback()` | フォールバックアクションの実行 |
| `Executor._build_confidence_factors()` | ConfidenceFactors を構築（共通部） |
| `Executor._llm_calculate_step_confidence()` | LLMを使用したステップ信頼度計算 |
| `Executor._calculate_step_confidence()` | Heuristicベースのステップ信頼度計算 |
| `Executor._extract_sources()` | ツール結果からソースを抽出 |
| `Executor._format_output()` | 出力を文字列にフォーマット |
| `Executor._calculate_overall_confidence()` | 全体信頼度の計算（groundedness ブレンド＋較正） |
| `Executor._blend_groundedness_confidence()` | groundedness を主成分に最終 confidence を合成 |
| `Executor._create_execution_result()` | ExecutionResultを生成 |
| `Executor.cancel()` | 実行をキャンセル |
| `Executor.resume()` | 実行を再開 |
| `Executor._handle_intervention_notify()` | NOTIFYレベルの介入処理 |
| `Executor._handle_intervention_confirm()` | CONFIRMレベルの介入処理 |
| `Executor._handle_intervention_escalate()` | ESCALATEレベルの介入処理 |
| `Executor._handle_intervention_if_needed()` | 介入が必要か判定して処理 |
| `create_executor()` | Executorインスタンスを作成するファクトリ関数 |
| `record_used_collections()` | rag_search の結果に入ったコレクションを実行メモリ用の一覧へ足す |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体構成

```mermaid
flowchart TB
    subgraph CLIENT["クライアント層"]
        PLAN["ExecutionPlan (from Planner)"]
        UI["backend/app/core/support_agent.py"]
    end

    subgraph MODULE["executor.py"]
        STATE["ExecutionState"]
        EXEC["Executor クラス"]
        FACTORY["create_executor()"]
    end

    subgraph EXTERNAL["外部サービス・コンポーネント層"]
        LLM["Anthropic Claude (llm_compat 経由)"]
        TOOLS["ToolRegistry (RAG/Web/Reasoning/AskUser)"]
        CONF["Confidence System"]
        INTV["Intervention System"]
        REPLAN["Replan System"]
    end

    PLAN --> EXEC
    UI --> FACTORY
    FACTORY --> EXEC
    EXEC --> STATE
    EXEC --> LLM
    EXEC --> TOOLS
    EXEC --> CONF
    EXEC --> INTV
    EXEC --> REPLAN
    EXEC --> RESULT["ExecutionResult"]
    RESULT --> UI
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class PLAN,UI,STATE,EXEC,FACTORY,LLM,TOOLS,CONF,INTV,REPLAN,RESULT default
style CLIENT fill:#1a1a1a,stroke:#fff,color:#fff
style MODULE fill:#1a1a1a,stroke:#fff,color:#fff
style EXTERNAL fill:#1a1a1a,stroke:#fff,color:#fff
```

### 1.2 データフロー

1. Plannerから`ExecutionPlan`を受信
2. `ExecutionState`を初期化し、全ステップをPENDINGに設定（プリフェッチキャッシュもクリア）
3. 未完了ステップを順次実行（キャンセル／SKIP／依存関係を確認）
4. 検索系ステップは依存関係のない後続検索を並列プリフェッチ
5. ツールを呼び出し（timeout制御）、中間結果をyieldでUI通知
6. `rag_search`成功時はスコアとLLMの意味的適合性判定に基づき、必要なら`web_search`→`ask_user`を動的挿入（`config.tools.disabled` に `web_search` があれば挿入しない。下の付録の注記。同じ検索語の `web_search` が計画のこの後にあれば挿入せずそちらを走らせる）。Web 検索は語と**理由**を `state.web_search_log` に記録し、`ExecutionResult.web_searches` で返す
7. LLM版信頼度を計算（低スコア検索ステップはHeuristicと比較して高い方を採用）、必要に応じて介入を処理
8. ステップ失敗または検索ステップの低信頼度でリプランを実行（最大`replan.max_replans`回）
9. 全体信頼度を計算（groundedness を主成分にブレンド→温度較正）
10. `ExecutionResult`を生成して返却

---

## 2. モジュール構成図

### 2.1 内部モジュール構成

```mermaid
flowchart TB
    subgraph CONST["定数"]
        SEARCH_ACT["Executor._SEARCH_ACTIONS"]
    end

    subgraph DATACLASS["ExecutionState データクラス"]
        ES["ExecutionState"]
        ES_POST["__post_init__()"]
        ES_OUT["get_completed_outputs()"]
        ES_SRC["get_completed_sources()"]
        ES_REP["can_replan()"]
        ES_TIME["get_execution_time_ms()"]
    end

    subgraph EXEC["Executor クラス"]
        INIT["__init__()"]
        EP["execute_plan()"]
        EPG["execute_plan_generator()"]
        EXE["execute()"]
        STEP["_execute_step()"]
        DYN["動的: _execute_dynamic_web_search / _execute_dynamic_ask_user / _evaluate_rag_relevance"]
        CONF["信頼度: _build_confidence_factors / _llm_calculate_step_confidence / _calculate_step_confidence / _calculate_overall_confidence / _blend_groundedness_confidence"]
        INTV["介入: _handle_intervention_notify / _confirm / _escalate / _if_needed"]
        UTIL["補助: _prepare_tool_kwargs / _extract_sources / _format_output / _create_execution_result / _run_tool_with_timeout / _prefetch_parallel_searches / _should_trigger_replan / _check_dependencies"]
        CTRL["制御: cancel / resume"]
    end

    subgraph FACTORY_GRP["ファクトリ関数"]
        CE["create_executor()"]
    end

    CONST --> EXEC
    ES --> ES_POST
    ES --> ES_OUT
    ES --> ES_SRC
    ES --> ES_REP
    ES --> ES_TIME
    CE --> INIT
    INIT --> EPG
    EP --> EPG
    EXE --> EP
    EPG --> STEP
    STEP --> DYN
    STEP --> CONF
    EPG --> INTV
    EPG --> UTIL
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class SEARCH_ACT,ES,ES_POST,ES_OUT,ES_SRC,ES_REP,ES_TIME,INIT,EP,EPG,EXE,STEP,DYN,CONF,INTV,UTIL,CTRL,CE default
style CONST fill:#1a1a1a,stroke:#fff,color:#fff
style DATACLASS fill:#1a1a1a,stroke:#fff,color:#fff
style EXEC fill:#1a1a1a,stroke:#fff,color:#fff
style FACTORY_GRP fill:#1a1a1a,stroke:#fff,color:#fff
```

### 2.2 外部依存関係

| ライブラリ | バージョン | 用途 |
|-----------|-----------|------|
| `ast` | 標準ライブラリ | ask_user／reasoning出力の安全なパース（`literal_eval`） |
| `logging` | 標準ライブラリ | ログ出力 |
| `time` | 標準ライブラリ | 実行時間計測 |
| `dataclasses` | 標準ライブラリ | データクラス定義 |
| `enum` | 標準ライブラリ | 列挙型（Enum） |
| `concurrent.futures` | 標準ライブラリ | ツールtimeout制御・検索の並列プリフェッチ |

### 2.3 内部依存モジュール

| モジュール | 用途 |
|-----------|------|
| `grace.schemas` | ExecutionPlan, PlanStep, StepResult, ExecutionResult, StepStatus, create_plan_id |
| `grace.tools` | ToolRegistry, ToolResult, create_tool_registry |
| `grace.config` | get_config, GraceConfig（設定管理） |
| `grace.llm_compat` | create_chat_client（genai互換 Anthropic クライアント生成） |
| `grace.confidence` | ConfidenceCalculator, ConfidenceFactors, ConfidenceScore, LLMSelfEvaluator, ConfidenceAggregator, ActionDecision, InterventionLevel, および各 create_* ファクトリ（create_groundedness_verifier 等） |
| `grace.calibration` | Calibrator（confidence 温度較正） |
| `grace.intervention` | InterventionHandler, InterventionRequest, InterventionResponse, InterventionAction, create_intervention_handler |
| `grace.replan` | ReplanOrchestrator, create_replan_orchestrator |

---

## 3. クラス・関数一覧表

### 3.1 クラス一覧

#### ExecutionState

| メソッド | 概要 |
|---------|------|
| `__post_init__()` | 全ステップをPENDINGで初期化 |
| `get_completed_outputs()` | 成功したステップの出力を取得 |
| `get_completed_sources()` | 成功したステップのソースを取得 |
| `get_completed_source_texts()` | 完了ステップの出典本文を取得（P-01b） |
| `can_replan()` | リプラン可能か判定 |
| `get_execution_time_ms()` | 実行時間（ミリ秒）を取得 |

#### Executor

| メソッド | 概要 |
|---------|------|
| `__init__(config, tool_registry, ...)` | コンストラクタ（各種コンポーネントの初期化） |
| `_dispatch_generator(plan, *, allow_react=True)` | **S3: 複雑度で ReAct ループ / 静的 Plan-Execute を振り分ける**（`allow_react=False` なら常に静的） |
| `execute_react_generator(plan, state)` | **S3: Reason→Act→Observe→Confidence→Controller の ReAct ループ** |
| `_decide_next_action(plan, scratchpad, fallback_queue)` | S3 Reason：次の 1 手を LLM が決定。**LLM 不在/失敗時は初期計画を順に辿るフォールバックへ degrade** |
| `execute_plan_generator(plan, state)` | 計画をジェネレータで実行（UI連携用） |
| `execute_plan(plan, *, allow_react=True)` | 計画を同期実行（ジェネレータをドレイン） |
| `execute(plan, *, allow_react=True)` | `execute_plan()` の統一エントリーポイント（Web API は `allow_react=False`） |
| `_handle_ask_user_response(step, result, state)` | ask_user 応答をUI経由で反映 |
| `_run_tool_with_timeout(tool, kwargs, step)` | timeout_seconds 制限付きツール実行 |
| `_prefetch_parallel_searches(current_step, steps_to_execute, state)` | 後続検索の並列プリフェッチ |
| `_should_trigger_replan(step, result, state)` | リプラン発火判定 |
| `_check_dependencies(step, state)` | ステップの依存関係を確認 |
| `_execute_step(step, state)` | 個別ステップの実行（ジェネレータ対応） |
| `_prepare_tool_kwargs(step, state)` | ツール実行引数の準備 |
| `_evaluate_rag_relevance(query, rag_output)` | LLMでRAG結果の意味的適合性を判定 |
| `_execute_dynamic_web_search(rag_step, state, reason)` | web_search を動的挿入実行（`reason` は説明と `web_searches` に残る） |
| `_execute_dynamic_ask_user(rag_step, state)` | ask_user を動的挿入実行 |
| `_execute_fallback(step, state, error="")` | フォールバックアクションの実行（説明に失敗と理由を書く） |
| `_build_confidence_factors(tool_result, step, state)` | ConfidenceFactors の共通構築 |
| `_llm_calculate_step_confidence(tool_result, step, state)` | ステップ信頼度の計算（LLM版） |
| `_calculate_step_confidence(tool_result, step, state)` | ステップ信頼度の計算（Heuristic版） |
| `_extract_sources(tool_result)` | ツール結果からソースを抽出 |
| `_warn_on_missing_score_keys(factors, step)` | 検索ステップの統計に**正準キーが無ければ警告**する番人（黙って既定値へ落ちるのを防ぐ） |
| `_format_output(output)` | 出力を文字列にフォーマット |
| `_calculate_overall_confidence(state)` | 全体信頼度の計算 |
| `_blend_groundedness_confidence(query, final_answer, self_eval, coverage, aggregated, sources)` | groundedness を主成分に最終 confidence を合成 |
| `_final_answer_of(state)` (staticmethod) | 最後に成功した reasoning の出力。「答えに辿り着けたか」の**唯一の定義** |
| `_record_memory(state)` | P4: 実行結果を実行メモリへ記録（best-effort） |
| `_create_execution_result(state)` | ExecutionResultを生成 |
| `cancel(state)` | 実行をキャンセル |
| `resume(state)` | 実行を再開 |
| `_handle_intervention_notify(message)` | NOTIFYレベルの介入処理 |
| `_handle_intervention_confirm(request)` | CONFIRMレベルの介入処理 |
| `_handle_intervention_escalate(request)` | ESCALATEレベルの介入処理 |
| `_should_pause_for_intervention(level, action=None)` | 介入で一時停止すべきか。**ESCALATE は停止（ただし非対話の検索ステップでは止まらない）／CONFIRM は対話モードかつ非ブロッキング時のみ** |
| `_prefetch_final_evaluation(state, answer)` | **回答生成（reasoning）の直後**に、最終評価（自己評価・網羅度）と Groundedness 検証をバックグラウンドで先に走らせる。ステップ確信度の評価（LLM）と重なり、待ち時間が最長の 1 つ分になる。`executor.prefetch_final_evaluation`（既定 true）で無効化できる |
| `_prefetch_enabled()` | 先行実行（`_prefetch_final_evaluation`）を行うか。`config.executor.prefetch_final_evaluation` が**`True` のときだけ** `True`（属性が無ければ既定 `True`。`"false"` のような文字列は `True` と見なさない） |
| `_evaluate_final_answer(query, answer, sources)` | 最終評価を返す。先行実行済みで**質問・回答・出典が完全一致**なら、その結果を待って使う。一致しなければ自分で呼ぶ |
| `_await_prefetched_verify(query, answer, sources)` | 先行実行中の Groundedness 検証があれば完了を待つ（結果は検証器のキャッシュに載る）。待たずに `verify()` を呼ぶと同じ検証を 2 回走らせる |
| `_spawn(fn, *args)` | `fn` を daemon スレッドで実行し `Future` を返す（例外は `result()` で従来どおり送出） |
| `_result_on_pause(state)` | 一時停止時の結果を返す。**最終回答があれば全体信頼度も計算してから返す**（以前は 0.0 のまま返り、回答済みでも画面の全体信頼度が 0.00 になっていた）。回答が無いときは 0.0（回答未生成） |
| `_handle_intervention_if_needed(action_decision, step, state)` | 介入が必要か判定して処理 |

### 3.2 関数一覧（カテゴリ別）

#### ファクトリ関数

| 関数名 | 概要 |
|-------|------|
| `create_executor(config, tool_registry, **kwargs)` | Executorインスタンスを作成 |
| `_source_identity(entry)`（モジュール関数） | 検索結果 1 件の同一性キー（`source\x00body`）。判定できなければ `None` |
| `_dedupe_sources(sources, limit)`（モジュール関数） | reasoning へ渡す参照情報を順序を保って重複除去し、`limit` 件で切る（0 は切らない） |

---

## 4. クラス・関数 IPO詳細

### 4.1 使用例

`Executor` には**呼び方が 4 通り**ある。用途に合うものを選ぶ（いずれも同じステップ処理・フォールバック連鎖・介入判定を通る）。

| 処理パターン | 呼び方 | 向いている場面 | 例 |
|---|---|---|---|
| ブロッキング | `execute_plan(plan)` / `execute(plan)` | 結果だけ欲しい（Web API）。CONFIRM では止まらず（コールバックがあれば確認だけ求める）、ESCALATE で止まる（検索ステップの ESCALATE では止まらない） | 4.1.1 / 4.1.2 |
| コールバック | `create_executor(on_step_start=..., ...)` ＋ `execute_plan` | 進捗・信頼度・介入を、実行しながらその場で受け取る | 4.1.3 |
| ジェネレータ | `execute_plan_generator(plan, state=None)` | 1 ステップごとに状態を見る・一時停止から再開する。**静的パス専用**（ReAct へは振り分けない） | 4.1.4 |
| ReAct への自動振り分け | `execute_plan(plan)`（内部の `_dispatch_generator`） | `plan.complexity >= executor.react_complexity_threshold`（既定 0.7）なら ReAct ループになる。`allow_react=False`（Web API）では振り分けない | 4.1.5 |

> 📝 ツール・信頼度計算をスタブに差し替えて（LLM・Qdrant なし）、4.1.2 は組み立てまで、4.1.1・4.1.3・4.1.4 は実行まで動かし、挙動と出力を確かめてある（2026-10-10）。4.1.5 は LLM（複雑度の採点と ReAct の次の 1 手）もスタブにして実行し、ReAct ループへ振り分けられることを確かめた（2026-10-10）。
> 出力例の値は例示で、実行ごとに変わる。

#### 4.1.1 基本的なワークフロー

```python
from grace.executor import create_executor
from grace.planner import create_planner

# 1. Plannerインスタンスを作成（config を省略すると get_config() の既定設定）
planner = create_planner()

# 2. 計画を生成（通常の質問はルールベースで即時、複雑な質問は LLM で計画する）
plan = planner.create_plan("『金色夜叉』の作者は誰ですか？")

# 3. Executorインスタンスを作成（LLM=Anthropic Claude、Embedding=Gemini）
executor = create_executor()

# 4. 計画を実行（ブロッキング版）
result = executor.execute_plan(plan)

# 5. 結果を確認（ExecutionResult）
print(f"ステータス: {result.overall_status}")   # success / partial / failed / cancelled
print(f"信頼度: {result.overall_confidence:.2f}")
print(f"回答: {result.final_answer}")
print(f"実行時間: {result.total_execution_time_ms}ms")

# 出力例:
# ステータス: success
# 信頼度: 0.85
# 回答: 『金色夜叉』の作者は尾崎紅葉です。
# 実行時間: 1234ms
```

> ⚠️ **ESCALATE で止まっても `overall_status` は `success` になりうる。** ステータスは実行済みステップの
> 成否だけで決まるため、検索ステップの後で止まると「全ステップ成功・回答なし」になる。
> 回答が出たかは `result.final_answer is not None` で判定する。

#### 4.1.2 Web API と同じ組み立て方

本番の入口 `backend/app/core/support_agent.py::run_support_agent_core` は、Planner・Executor・ToolRegistry を
**1 つの config から**作り、`execute()` で実行する。config はリクエストごとにコピーしてから書き換える。

```python
import copy

from grace.config import get_config
from grace.executor import create_executor
from grace.planner import create_planner
from grace.tools import create_tool_registry

# 1. 設定をコピーしてから書き換える（共有の設定を書き換えると、他のジョブへ漏れる）
config = copy.deepcopy(get_config())
config.tools.disabled = [*(config.tools.disabled or []), "web_search"]   # 画面の「Web フォールバック OFF」

# 2. 部品を同じ config で作る
tool_registry = create_tool_registry(config)
planner = create_planner(config)
executor = create_executor(config, tool_registry)

# 3. 0-(A) で質問を整理し、採用した話題から計画を作って実行する
#    （execute() は execute_plan() の別名。観点ごとの検索文を決めた計画なので ReAct へは回さない）
from backend.app.core.question_refiner import refine_question

topic = refine_question("『金色夜叉』の作者は誰ですか？", config).topics[0]   # 失敗しても元の文の 1 話題が返る
plan = planner.create_plan_for_topic(topic)
result = executor.execute(plan, allow_react=False)
for ws in result.web_searches:                 # executor が Web 検索した語と理由
    print(ws["query"], ws["reason"])

# 4. 後段の根拠検証は executor の検証器を使い回す（同じ判定を LLM へ 2 回投げない）
verifier = executor.groundedness_verifier
```

#### 4.1.3 コールバック付きの使用

`on_intervention_required(kind, data)` は **4 種類の `kind`** で呼ばれる。戻り値の意味は `kind` ごとに違う。

| `kind` | いつ | `data` のキー | 戻り値 |
|---|---|---|---|
| `"notify"` | 信頼度が NOTIFY 帯 | `message` | 使われない |
| `"confirm"` | 信頼度が CONFIRM 帯（ブロッキング版でも呼ばれる） | `message` / `reason` / `options` / `confidence` | `"proceed"` 続行・`"modify"` 計画修正・`"cancel"` 中止。それ以外の文字列は追加入力。`None` は続行 |
| `"escalate"` | 信頼度が ESCALATE 帯 | `message` / `question` / `reason` / `confidence` | 文字列は追加入力。`None` は時間切れ扱いで続行 |
| `"ask_user"` | `ask_user` ステップが成功した後 | ステップ出力（辞書でなければ `question`） | 文字列はユーザー応答として後続ステップへ渡る |

```python
from grace.executor import create_executor
from grace.planner import create_planner

def on_step_start(step):                     # PlanStep
    print(f"▶ ステップ {step.step_id} 開始: {step.description}")

def on_step_complete(result):                # StepResult
    mark = "✓" if result.status == "success" else "✗"
    print(f"{mark} ステップ {result.step_id} 完了: 信頼度={result.confidence:.2f}")

def on_intervention(kind, data):
    if kind == "notify":
        print(f"[通知] {data['message']}")
        return None
    if kind == "confirm":
        return input(f"確認: {data['message']} (proceed/modify/cancel): ")
    if kind == "escalate":
        return input(f"入力が必要: {data['message']}: ")
    if kind == "ask_user":
        return input(f"質問: {data.get('question', '')}: ")
    return None

def on_confidence_update(score, decision):   # ConfidenceScore, ActionDecision
    print(f"  信頼度更新: {score.score:.2f} -> {decision.level.value}")

executor = create_executor(
    on_step_start=on_step_start,
    on_step_complete=on_step_complete,
    on_intervention_required=on_intervention,
    on_confidence_update=on_confidence_update,
)
plan = create_planner().create_plan("『金色夜叉』の作者は誰ですか？")
result = executor.execute_plan(plan)

# 出力例（RAG のスコアが足りず Web 検索を動的に挿入した場合）:
# ▶ ステップ 1 開始: 関連情報を検索
#   信頼度更新: 0.65 -> confirm
# ▶ ステップ 101 開始: [動的挿入] 社内検索のスコア不足（0.52 < 0.64）
# ✓ ステップ 101 完了: 信頼度=1.00
# ✓ ステップ 1 完了: 信頼度=0.65
# 確認: 信頼度が低いため… (proceed/modify/cancel):
```

> 📝 `on_replan` も引数として受け取るが、**現在の実装は呼び出さない**（`Executor.__init__` で保持するだけ）。
> リプランの発生は `result.replan_count` で見る。

#### 4.1.4 ジェネレータ版の使用（進捗表示と一時停止からの再開）

ジェネレータは**ステップごとの `ExecutionState`** に加えて、**ログ用の辞書 `{"type": "log", "content": ...}`** も流す。
介入で一時停止すると、停止した状態を 1 回 yield して**そこで終わる**（同じジェネレータは再開できない）。
再開は `resume()` で `is_paused` を戻し、**同じ `state` を渡して作り直す**（成功済みのステップは飛ばされる）。

```python
from grace.executor import ExecutionState, create_executor
from grace.planner import create_planner

executor = create_executor()
plan = create_planner().create_plan("『金色夜叉』の作者は誰ですか？")

def run(gen):
    """ジェネレータを最後まで回し、(最後の state, ExecutionResult) を返す"""
    state = None
    try:
        while True:
            event = next(gen)
            if not isinstance(event, ExecutionState):   # ログ用の辞書は読み飛ばす
                continue
            state = event
            print(f"進捗: {len(state.step_results)} ステップ完了")
    except StopIteration as e:
        return state, e.value                            # 戻り値は StopIteration.value に入る

# 1. 実行する
state, result = run(executor.execute_plan_generator(plan))

# 2. 一時停止していたら、介入要求を見て再開する
if state is not None and state.is_paused:
    print(f"介入要求: {state.intervention_request.message}")
    executor.resume(state)                               # is_paused を False に戻す
    state, result = run(executor.execute_plan_generator(plan, state))

print(f"完了: {result.overall_status} / 回答: {result.final_answer}")

# 出力例（RAG の信頼度が ESCALATE 帯で止まり、再開して回答まで進んだ場合）:
# 進捗: 2 ステップ完了          ← ステップ 1 と、動的に挿入した Web 検索（101）
# 進捗: 2 ステップ完了          ← 一時停止した状態（この後ジェネレータは終わる）
# 介入要求: 信頼度が低いため確認が必要です (0.31)
# 理由: 非常に低い信頼度: 追加情報が必要
# 進捗: 3 ステップ完了          ← 再開。成功済みの 1 は飛ばし、回答生成（2）だけ実行
# 完了: success / 回答: …
```

> ⚠️ `len(state.step_results)` は `len(state.plan.steps)` を**超えることがある**。動的に挿入した
> web_search / ask_user（`step_id` が 101 以降）の結果も `step_results` に入るため。
> 本番（Web API）はこの再開経路を使わず、ブロッキング版（4.1.2）で実行する。

#### 4.1.5 ReAct ループが選ばれる例

```python
from grace.executor import create_executor
from grace.planner import create_planner

planner = create_planner()
# create_plan() はルールベースの計画（complexity 0.5）を返すので、そのままでは ReAct にならない。
# LLM で計画するのは planner.force_llm_plan が真のときとリプラン（context_hints あり）のときで、
# そのときの plan.complexity は LLM が 0.0〜1.0 で採点した値になる
planner.config.planner.force_llm_plan = True
plan = planner.create_plan("生成AIとRAGの違いを比較して、理由と手順を詳しく教えて")

executor = create_executor()

# plan.complexity >= config.executor.react_complexity_threshold（既定 0.7）なら、
# execute_plan() は内部で execute_react_generator() を選ぶ（呼び出し側は 4.1.1 と同じ）
print(f"complexity: {plan.complexity:.2f}")
result = executor.execute_plan(plan)
print(result.overall_status, [r.step_id for r in result.step_results])
print(result.final_answer)

# 出力例（複雑度・手の選び方・回答は LLM による）:
# complexity: 0.80
# success [3, 4]      ← ReAct が追加したステップ（計画の最大 ID の次から振る）
# 生成AIと RAG の違いは……（生成された回答）

# allow_react=False なら複雑度にかかわらず計画どおり（静的パス）に実行する
result = executor.execute_plan(plan, allow_react=False)
```

> 📝 振り分けるのは `execute_plan()` / `execute()` だけ。`execute_plan_generator()` を直接呼ぶと、
> complexity にかかわらず静的パスで実行する。ReAct を止めるには `executor.react_enabled: false`。
> **Web API（`support_agent.py`）は `allow_react=False` で呼ぶ**（0-(A) が観点ごとの検索文を決めた計画を、ReAct が
> 検索語を決め直して無視しないように。2026-10-30〜）。振り分けの 3 通り（complexity 0.8 と `allow_react=True` → ReAct、
> 0.8 と `False` → 静的、0.5 と `True` → 静的）は、両方のジェネレータをスタブにして `_dispatch_generator` を実行し確かめた（2026-10-30）。

---

### 4.2 ExecutionState データクラス

**概要**: 実行状態管理データクラス。計画の実行状態、ステップ結果、信頼度、制御フラグなどを保持します。

#### フィールド一覧

| フィールド | 型 | デフォルト | 説明 |
|-----------|------|-----------|------|
| `plan` | ExecutionPlan | - | 実行中の計画 |
| `current_step_id` | int | 0 | 現在実行中のステップID |
| `step_results` | Dict[int, StepResult] | {} | ステップID → 結果のマッピング |
| `step_statuses` | Dict[int, StepStatus] | {} | ステップID → ステータスのマッピング |
| `overall_confidence` | float | 0.0 | 全体の信頼度スコア (0.0-1.0) |
| `is_cancelled` | bool | False | キャンセルフラグ |
| `is_paused` | bool | False | 一時停止フラグ |
| `intervention_request` | Optional[Any] | None | 保留中の介入リクエスト（InterventionRequest） |
| `replan_count` | int | 0 | リプラン実行回数 |
| `max_replans` | int | 3 | 最大リプラン回数 |
| `start_time` | Optional[float] | None | 実行開始時刻 |
| `end_time` | Optional[float] | None | 実行終了時刻 |
| `web_search_log` | List[Dict[str, Any]] | [] | 実行した Web 検索（`step_id` / `query` / `reason`）。計画済み・動的挿入・代替のどれも `_execute_step` で記録し、`ExecutionResult.web_searches` になる |

---

#### メソッド: `__post_init__`

**概要**: データクラス初期化後の処理。全ステップのステータスをPENDINGで初期化します。

```python
def __post_init__(self) -> None
```

| 項目 | 内容 |
|------|------|
| **Input** | なし（selfのみ） |
| **Process** | 計画内の全ステップのステータスを`StepStatus.PENDING`で初期化 |
| **Output** | なし（`self.step_statuses`が初期化された状態） |

**戻り値例**:
```python
None  # 副作用として self.step_statuses = {1: StepStatus.PENDING, ...}
```

```python
# 使用例
from grace.executor import ExecutionState
state = ExecutionState(plan=plan)  # __post_init__ が自動実行される
print(state.step_statuses)
# {1: <StepStatus.PENDING>, 2: <StepStatus.PENDING>}
```

---

#### メソッド: `get_completed_outputs`

**概要**: 成功したステップの出力を取得します。

```python
def get_completed_outputs(self) -> Dict[int, str]
```

| 項目 | 内容 |
|------|------|
| **Input** | なし（selfのみ） |
| **Process** | statusが"success"のステップの出力を抽出 |
| **Output** | `Dict[int, str]`: ステップID → 出力のマッピング |

**戻り値例**:
```python
{
    1: "検索結果: 『金色夜叉』は尾崎紅葉の作品です...",
    2: "尾崎紅葉は明治時代の小説家で..."
}
```

```python
# 使用例
outputs = state.get_completed_outputs()
for step_id, text in outputs.items():
    print(f"Step {step_id}: {text[:30]}")
```

---

#### メソッド: `get_completed_sources`

**概要**: 成功したステップのソースを取得します。

```python
def get_completed_sources(self) -> List[str]
```

| 項目 | 内容 |
|------|------|
| **Input** | なし（selfのみ） |
| **Process** | statusが"success"でsourcesが存在するステップからソースを収集 |
| **Output** | `List[str]`: ソースURLや参照のリスト |

**戻り値例**:
```python
["wikipedia_ja:尾崎紅葉", "wikipedia_ja:金色夜叉"]
```

```python
# 使用例
sources = state.get_completed_sources()
print(f"参照ソース数: {len(sources)}")
```

---

#### メソッド: `get_completed_source_texts`（P-01b）

**概要**: 完了済みステップの**出典本文**を重複排除して取得します。
`get_completed_sources()` が返す**識別子**とは用途が異なります。

```python
def get_completed_source_texts(self) -> List[str]
```

| 項目 | 内容 |
|------|------|
| **Input** | なし（`self.step_results`） |
| **Process** | `status == "success"` のステップの `source_texts` を走査し、空文字を除いて重複排除 |
| **Output** | `List[str]`: 出典本文のリスト（本文を持たない経路では `[]`） |

> ⚠️ **なぜ本文が要るか。** groundedness 検証と LLM 自己評価は「回答が情報源に
> 裏付けられているか」を判定します。ここへ識別子（`gov_faq.csv` 等）を渡すと
> **どの主張も検証できず全て neutral** になり、
> `support_rate = supported / (supported + contradicted)` の**分母が 0** になります。

> 📝 本文を持たない経路（出典本文を返さないツール）では空を返し、呼び出し側が
> `get_completed_sources()` へフォールバックできるようにしています。

**戻り値例**:
```python
["Q: 住民票はどこで取れますか / A: 市民課の窓口およびコンビニ交付でお受け取りいただけます。"]
```

```python
# 使用例（groundedness 検証へ本文を渡す）
texts = state.get_completed_source_texts() or state.get_completed_sources()
verifier.verify(query, answer, texts)
```

---

#### メソッド: `can_replan`

**概要**: リプラン可能か判定します。

```python
def can_replan(self) -> bool
```

| 項目 | 内容 |
|------|------|
| **Input** | なし（selfのみ） |
| **Process** | リプラン回数が上限未満（`replan_count < max_replans`）かつキャンセルされていないか確認 |
| **Output** | `bool`: リプラン可能ならTrue |

**戻り値例**:
```python
True
```

```python
# 使用例
if state.can_replan():
    print("リプラン可能")
```

---

#### メソッド: `get_execution_time_ms`

**概要**: 実行時間をミリ秒で取得します。

```python
def get_execution_time_ms(self) -> Optional[int]
```

| 項目 | 内容 |
|------|------|
| **Input** | なし（selfのみ） |
| **Process** | start_timeからend_time（またはcurrent time）までの経過時間を計算 |
| **Output** | `Optional[int]`: 実行時間（ミリ秒）、start_timeがNoneの場合はNone |

**戻り値例**:
```python
1234  # 1.234秒
```

```python
# 使用例
ms = state.get_execution_time_ms()
print(f"実行時間: {ms}ms" if ms is not None else "未開始")
```

---

### 4.3 Executor クラス

**概要**: 計画実行エージェント（GRACEネイティブ実装）。ToolRegistry、Confidence／Calibration、Intervention、Replanの各システムを統合して計画を実行します。

#### コンストラクタ: `__init__`

**概要**: Executorインスタンスを初期化します。設定、ToolRegistry、各種Confidenceコンポーネント（groundedness検証器・Calibratorを含む）、コールバック、InterventionHandler、ReplanOrchestratorを設定します。

```python
def __init__(
    self,
    config: Optional[GraceConfig] = None,
    tool_registry: Optional[ToolRegistry] = None,
    on_step_start: Optional[Callable[[PlanStep], None]] = None,
    on_step_complete: Optional[Callable[[StepResult], None]] = None,
    on_intervention_required: Optional[Callable[[str, Dict], Any]] = None,
    on_confidence_update: Optional[Callable[[ConfidenceScore, ActionDecision], None]] = None,
    on_replan: Optional[Callable[[str, int], None]] = None,
    replan_orchestrator: Optional[ReplanOrchestrator] = None,
    enable_replan: bool = True,
)
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `config` | Optional[GraceConfig] | None | GRACE設定（Noneの場合は`get_config()`） |
| `tool_registry` | Optional[ToolRegistry] | None | ツールレジストリ（Noneの場合はデフォルト作成） |
| `on_step_start` | Optional[Callable[[PlanStep], None]] | None | ステップ開始時コールバック |
| `on_step_complete` | Optional[Callable[[StepResult], None]] | None | ステップ完了時コールバック |
| `on_intervention_required` | Optional[Callable[[str, Dict], Any]] | None | 介入要求時コールバック |
| `on_confidence_update` | Optional[Callable[[ConfidenceScore, ActionDecision], None]] | None | 信頼度更新時コールバック |
| `on_replan` | Optional[Callable[[str, int], None]] | None | リプラン発生時コールバック。**保持するだけで、現在の実装は呼び出さない**（リプランの発生は `ExecutionResult.replan_count` で見る） |
| `replan_orchestrator` | Optional[ReplanOrchestrator] | None | リプランオーケストレーター（明示指定） |
| `enable_replan` | bool | True | リプラン機能の有効/無効 |

| 項目 | 内容 |
|------|------|
| **Input** | 上記パラメータ |
| **Process** | 1. 設定の取得（`config or get_config()`）<br>2. ToolRegistryの初期化（`create_tool_registry`）<br>3. Confidenceコンポーネント初期化（calculator/llm_evaluator/query_coverage/aggregator/groundedness_verifier）<br>4. Calibratorをcalibration_pathからロード（無ければ恒等T=1.0）<br>5. コールバック5種を設定<br>6. InterventionHandler初期化（notify/confirm/escalateコールバック付き）<br>7. ReplanOrchestrator初期化（指定／enable_replan時に自動生成／無効の3パターン）<br>8. `step_confidence_scores`・`_prefetched_tool_results`辞書を初期化 |
| **Output** | Executorインスタンス |

**戻り値例**:
```python
<grace.executor.Executor object at 0x...>
```

```python
# 使用例
from grace.executor import Executor
from grace.config import get_config

executor = Executor()                       # デフォルト設定
config = get_config("config/custom.yml")
executor = Executor(config=config, enable_replan=False)  # リプラン無効
```

---

#### メソッド: `_dispatch_generator`（S3）

**概要**: 複雑度に応じて **ReAct ループ / 静的 Plan-Execute** を振り分ける。

```python
def _dispatch_generator(self, plan: ExecutionPlan, *, allow_react: bool = True) -> Generator[Any, None, ExecutionResult]
```

| 項目 | 内容 |
|------|------|
| **Input** | `plan`、`allow_react`、`config.executor.react_enabled` / `react_complexity_threshold`（既定 `0.7`） |
| **Process** | `allow_react` が真 **かつ** `react_enabled` が真 **かつ** `plan.complexity >= react_complexity_threshold` なら `execute_react_generator(plan)` へ、そうでなければ `execute_plan_generator(plan)` へ `yield from` で委譲する。どちらを選んだかを `logger.info` に残す |
| **Output** | `ExecutionResult`（ジェネレータの戻り値） |

> 📝 **単純な質問は静的パスのまま残してある（移行リスクの低減）。**
> ReAct は観測ごとに LLM へ「次の 1 手」を尋ねるぶん呼び出し回数が増えるので、
> 複雑度がしきい値を超えたときだけ使う。

#### メソッド: `execute_react_generator`（S3）

**概要**: Reason → Act → Observe → Confidence → Controller の ReAct ループ。

```python
def execute_react_generator(self, plan: ExecutionPlan,
                            state: Optional[ExecutionState] = None
                            ) -> Generator[Any, None, ExecutionResult]
```

| 項目 | 内容 |
|------|------|
| **Input** | `plan`（**初期計画は「仮説」**として扱う）、`state`（省略時は新規） |
| **Process** | `Scratchpad` を作り、`react_max_iterations`（既定 8）まで次を回す: ① **Reason** `_decide_next_action()` で次の 1 手を決める ② **Act** `_execute_step()` でツールを実行（タイムアウト・フォールバックは既存資産をそのまま使う） ③ **Observe** ツール出力を `Scratchpad` へ追記 ④ **Confidence** `_llm_calculate_step_confidence()` ＋ S1 groundedness / 較正 ⑤ **Controller** 較正済み confidence と `decide_action()` で継続 / 介入 / 終了を判定。実行した暫定ステップは `state.plan.steps` へ追記する |
| **Output** | `ExecutionResult` |

> 📝 **既存資産を最大限再利用する設計。** Act は `_execute_step`、Confidence は
> `_llm_calculate_step_confidence`、集計は `_calculate_overall_confidence` /
> `_create_execution_result` をそのまま使う。ReAct 固有なのは
> Reason（`_decide_next_action`）と Scratchpad だけ。

> 📝 **LLM 不在時は初期 Plan のステップ列をそのまま辿る**（＝静的パス相当へ degrade）。
> `fallback_queue` に初期計画を保持しておくのはこのため。

#### メソッド: `_decide_next_action`（S3 Reason）

**概要**: Scratchpad ＋ 初期計画から、次の 1 手を LLM が決める。

```python
def _decide_next_action(self, plan: ExecutionPlan, scratchpad: Scratchpad,
                        fallback_queue: List[PlanStep]) -> AgentThought
```

| 項目 | 内容 |
|------|------|
| **Input** | `plan`、`scratchpad`、`fallback_queue` |
| **Process** | `REACT_PROMPT` に質問・**初期計画の先頭 6 ステップ**（仮説）・`scratchpad.as_prompt()` を埋め、`resolve_heavy_model(config)` で構造化出力（`response_schema=AgentThought` / `temperature=0.0` / `max_output_tokens=512` / `thinking_budget_tokens=heavy_thinking_budget(config)`）を要求する。空応答なら例外 |
| **Output** | `AgentThought` |

> ⚠️ **LLM 不在／失敗時のフォールバックがループを止めない。**
> 例外を捕まえて `fallback_queue.pop(0)` で初期計画のステップを 1 つ取り出し、
> `AgentThought(reasoning="[fallback] …", next_action=..., is_final=(action が reasoning))`
> を組み立てて返す。キューが空なら `next_action="finish"`。
> **API キーの無い環境でもクラッシュしない**（静的パス相当へ degrade するだけ）。

> 📝 `next_action` は `{"rag_search", "web_search", "reasoning", "ask_user"}` に含まれない
> アクション（`code_execute` 等）を `"reasoning"` へ丸める。`AgentThought.next_action` が
> `Literal` で閉じているため。

#### メソッド: `execute_plan_generator`

**概要**: 計画をジェネレータで実行します（UI連携用）。各ステップ完了後に状態をyieldし、リアルタイム表示を可能にします。CONFIRM/ESCALATE介入時は一時停止状態をyieldして`ExecutionResult`をreturnします。

```python
def execute_plan_generator(
    self,
    plan: ExecutionPlan,
    state: Optional[ExecutionState] = None
) -> Generator[ExecutionState, None, ExecutionResult]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `plan` | ExecutionPlan | - | 実行する計画 |
| `state` | Optional[ExecutionState] | None | 既存の状態（再開時に指定） |

| 項目 | 内容 |
|------|------|
| **Input** | `plan: ExecutionPlan`, `state: Optional[ExecutionState] = None` |
| **Process** | 1. 計画内容をログ出力<br>2. ExecutionState初期化（未指定時、プリフェッチキャッシュもクリア）<br>3. 未完了ステップのリストを取得<br>4. 各ステップを順次実行（キャンセル／SKIP／依存関係チェック → 並列プリフェッチ → `_execute_step`）<br>5. Generatorの場合は`yield from`で中間イベントを中継<br>6. `rag_search`成功時はスコアと`_evaluate_rag_relevance`で動的にweb_search/ask_userを挿入、十分なら後続web_searchをSKIP<br>7. CONFIRM/ESCALATE介入時はInterventionRequestを作成し、一時停止状態をyield後に`_result_on_pause`でreturn（最終回答があれば全体信頼度も計算する）<br>8. `_should_trigger_replan`判定でReplanOrchestratorを起動し再帰的にyield from<br>9. 全体信頼度を計算しExecutionResultをreturn<br>10. 例外時はoverall_status="failed"の結果をreturn |
| **Output** | `Generator[ExecutionState, None, ExecutionResult]`<br>- Yields: 各ステップ完了後の`ExecutionState`（ほかに `_execute_step` が中継するログ用の辞書 `{\"type\": \"log\", \"content\": ...}`）。一時停止時は停止した状態を yield して終わる<br>- Returns: 最終`ExecutionResult` |

**戻り値例**:
```python
# yield される値
ExecutionState(current_step_id=2, step_results={1: StepResult(...)}, ...)
# StopIteration.value として返る最終値
ExecutionResult(plan_id="plan_...", overall_status="success", overall_confidence=0.85, ...)
```

```python
# 使用例（ログ用の辞書を読み飛ばし、一時停止なら作り直して再開する。詳細は 4.1.4）
from grace.executor import ExecutionState

gen = executor.execute_plan_generator(plan)
state = None
try:
    while True:
        event = next(gen)
        if isinstance(event, ExecutionState):
            state = event
except StopIteration as e:
    result = e.value
if state is not None and state.is_paused:
    executor.resume(state)
    gen = executor.execute_plan_generator(plan, state)   # 成功済みのステップは飛ばされる
```

---

#### メソッド: `execute_plan`

**概要**: 計画を同期実行します（ブロッキング版）。`execute_plan_generator()`をドレインする薄いラッパーで、動的web_search・フォールバック連鎖・介入・SKIP処理を含めジェネレータ版と完全に同一のロジックで実行されます。

```python
def execute_plan(self, plan: ExecutionPlan, *, allow_react: bool = True) -> ExecutionResult
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `plan` | ExecutionPlan | - | 実行する計画 |
| `allow_react` | bool | True | False なら複雑度にかかわらず計画どおりに実行する（ReAct へ振り分けない） |

| 項目 | 内容 |
|------|------|
| **Input** | `plan: ExecutionPlan`, `allow_react` |
| **Process** | 1. `_dispatch_generator(plan, allow_react=allow_react)`を取得<br>2. `next()`でドレイン（中間logイベントはログ出力のみ）<br>3. `StopIteration.value`から最終結果を取得 |
| **Output** | `ExecutionResult`: 実行結果 |

**戻り値例**:
```python
ExecutionResult(
    plan_id="plan_20260616_123456_abc123",
    original_query="『金色夜叉』の作者は誰ですか？",
    final_answer="『金色夜叉』の作者は尾崎紅葉です。",
    step_results=[...],
    overall_confidence=0.85,
    overall_status="success",
    replan_count=0,
    total_execution_time_ms=1234,
)
```

```python
# 使用例
from grace.executor import create_executor
executor = create_executor()
result = executor.execute_plan(plan)
print(f"{result.overall_status}: {result.final_answer}")
```

---

#### メソッド: `execute`

**概要**: `execute_plan()`の統一エントリーポイント（Web API の入口 `support_agent.py` が使う）。

```python
def execute(self, plan: ExecutionPlan, *, allow_react: bool = True) -> ExecutionResult
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `plan` | ExecutionPlan | - | 実行する計画 |
| `allow_react` | bool | True | `support_agent.py` は `False` で呼ぶ（0-(A) の観点ごとの計画を ReAct に決め直させない） |

| 項目 | 内容 |
|------|------|
| **Input** | `plan: ExecutionPlan`, `allow_react` |
| **Process** | `execute_plan(plan, allow_react=allow_react)`に委譲 |
| **Output** | `ExecutionResult`: 実行結果 |

**戻り値例**:
```python
ExecutionResult(plan_id="plan_...", overall_status="success", ...)
```

```python
# 使用例
result = executor.execute(plan)  # execute_plan と同義
```

---

#### メソッド: `_handle_ask_user_response`

**概要**: ask_userステップの出力をUIコールバックへ渡し、ユーザー応答を結果へ反映します。旧実装の`eval()`を排し`ast.literal_eval`で安全にパースします。

```python
def _handle_ask_user_response(
    self, step: PlanStep, result: StepResult, state: ExecutionState
) -> None
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `step` | PlanStep | - | ask_userステップ |
| `result` | StepResult | - | ステップ結果 |
| `state` | ExecutionState | - | 現在の実行状態 |

| 項目 | 内容 |
|------|------|
| **Input** | `step: PlanStep`, `result: StepResult`, `state: ExecutionState` |
| **Process** | 1. `on_intervention_required`が無ければ即return<br>2. 出力をdict/str/その他に応じて`ast.literal_eval`で安全にパース<br>3. `on_intervention_required("ask_user", data)`でユーザー応答取得<br>4. 応答があれば`result.output`を更新し`state.step_results`へ反映 |
| **Output** | なし（`state`を更新） |

**戻り値例**:
```python
None  # 副作用: result.output = "ユーザー応答: ..."
```

```python
# 使用例（内部呼び出し）
self._handle_ask_user_response(step, result, state)
```

---

#### メソッド: `_run_tool_with_timeout`

**概要**: ツールを`timeout_seconds`制限付きで実行します。タイムアウト時は`TimeoutError`を送出します（実行中スレッドは中断できずバックグラウンドで放置）。

```python
def _run_tool_with_timeout(
    self, tool: Any, kwargs: Dict[str, Any], step: PlanStep
) -> ToolResult
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `tool` | Any | - | 実行するツール |
| `kwargs` | Dict[str, Any] | - | ツール実行引数 |
| `step` | PlanStep | - | 実行ステップ（timeout_secondsを参照） |

| 項目 | 内容 |
|------|------|
| **Input** | `tool: Any`, `kwargs: Dict[str, Any]`, `step: PlanStep` |
| **Process** | 1. `step.timeout_seconds`が無ければ`tool.execute(**kwargs)`を直接実行<br>2. ある場合は`ThreadPoolExecutor`でsubmitし`future.result(timeout=...)`で待機<br>3. タイムアウト時は`TimeoutError`を送出 |
| **Output** | `ToolResult`: ツール実行結果 |

**戻り値例**:
```python
ToolResult(success=True, output=[...], confidence_factors={...})
```

```python
# 使用例（内部呼び出し）
tool_result = self._run_tool_with_timeout(tool, kwargs, step)
```

---

#### メソッド: `_prefetch_parallel_searches`

**概要**: 現在のステップと依存関係のない後続検索ステップ（同一ウェーブ）を並列に先行実行し、結果を`_prefetched_tool_results`にキャッシュします。例外もキャッシュされ消費時に再送出されます。

```python
def _prefetch_parallel_searches(
    self,
    current_step: PlanStep,
    steps_to_execute: List[PlanStep],
    state: ExecutionState
) -> None
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `current_step` | PlanStep | - | 現在のステップ |
| `steps_to_execute` | List[PlanStep] | - | 実行待ちステップのリスト |
| `state` | ExecutionState | - | 現在の実行状態 |

| 項目 | 内容 |
|------|------|
| **Input** | `current_step: PlanStep`, `steps_to_execute: List[PlanStep]`, `state: ExecutionState` |
| **Process** | 1. `config.executor.parallel_search`が無効、または検索系アクションでない、または既プリフェッチ済みなら何もしない<br>2. 同一ウェーブの検索ステップ（依存が未完了でない）を`max_parallel_steps`まで収集<br>3. バッチが2未満なら何もしない<br>4. `ThreadPoolExecutor`で各ツールを並列submit<br>5. 結果（または例外）を`_prefetched_tool_results[step_id]`へ格納 |
| **Output** | なし（`_prefetched_tool_results`を更新） |

**戻り値例**:
```python
None  # 副作用: self._prefetched_tool_results = {3: ToolResult(...), ...}
```

```python
# 使用例（内部呼び出し）
self._prefetch_parallel_searches(step, steps_to_execute, state)
```

---

#### メソッド: `_should_trigger_replan`

**概要**: リプランを発火すべきか判定します。ステップ失敗時は常に対象、低信頼度は検索系ステップのみ対象、上限超過時は発火しません。

```python
def _should_trigger_replan(
    self, step: PlanStep, result: StepResult, state: ExecutionState
) -> bool
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `step` | PlanStep | - | 実行ステップ |
| `result` | StepResult | - | ステップ結果 |
| `state` | ExecutionState | - | 現在の実行状態 |

| 項目 | 内容 |
|------|------|
| **Input** | `step: PlanStep`, `result: StepResult`, `state: ExecutionState` |
| **Process** | 1. `replan_orchestrator`が無い／`state.can_replan()`がFalseならFalse<br>2. `result.status == "failed"`ならTrue<br>3. 検索系ステップ（rag_search/web_search）かつ`result.confidence < config.replan.confidence_threshold`ならTrue |
| **Output** | `bool`: リプランを発火すべきならTrue |

**戻り値例**:
```python
True
```

```python
# 使用例（内部呼び出し）
if self._should_trigger_replan(step, result, state):
    ...
```

---

#### メソッド: `_check_dependencies`

**概要**: ステップの依存関係を確認します。依存するステップが全て完了し、失敗していないことを確認します。

```python
def _check_dependencies(self, step: PlanStep, state: ExecutionState) -> bool
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `step` | PlanStep | - | 確認するステップ |
| `state` | ExecutionState | - | 現在の実行状態 |

| 項目 | 内容 |
|------|------|
| **Input** | `step: PlanStep`, `state: ExecutionState` |
| **Process** | `depends_on`の各ステップIDが`step_results`に存在し、statusが"failed"でないことを確認 |
| **Output** | `bool`: 依存関係が満たされていればTrue |

**戻り値例**:
```python
True
```

```python
# 使用例（内部呼び出し）
if not self._check_dependencies(step, state):
    state.step_statuses[step.step_id] = StepStatus.SKIPPED
```

---

#### メソッド: `_execute_step`

**概要**: 個別ステップを実行します。ツールを取得し、引数を準備して（プリフェッチ結果があれば消費、無ければtimeout付き）実行、中間結果をyieldで通知した後、信頼度を計算してStepResultを返します。

```python
def _execute_step(self, step: PlanStep, state: ExecutionState) -> Any
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `step` | PlanStep | - | 実行するステップ |
| `state` | ExecutionState | - | 現在の実行状態 |

| 項目 | 内容 |
|------|------|
| **Input** | `step: PlanStep`, `state: ExecutionState` |
| **Process** | 1. ToolRegistryからツールを取得<br>2. ツール無しなら`ValueError`<br>3. `_prepare_tool_kwargs`で引数準備<br>5. プリフェッチ結果を消費（例外は再送出）、無ければ`_run_tool_with_timeout`で実行<br>6. 成功時は中間結果をyieldで通知（IPO風ラベル）<br>7. `_llm_calculate_step_confidence`で信頼度計算<br>8. `_extract_sources`でソース抽出<br>9. StepResultを構築してreturn<br>10. 例外時は`step.fallback`があれば`_execute_fallback`、失敗結果をreturn |
| **Output** | `Any`: `StepResult` または `Generator[Any, None, StepResult]` |

**戻り値例**:
```python
StepResult(step_id=1, status="success", output="...", confidence=0.82, sources=[...])
```

```python
# 使用例（内部呼び出し）
step_execution = self._execute_step(step, state)
result = (yield from step_execution) if isinstance(step_execution, Generator) else step_execution
```

---


#### メソッド: `_prepare_tool_kwargs`

**概要**: ツール実行引数を準備します。アクションタイプに応じてRAG検索のcollection、web_searchのnum_results/language、reasoningのcontext/sources、ask_userの質問構成を行います。

```python
def _prepare_tool_kwargs(self, step: PlanStep, state: ExecutionState) -> Dict[str, Any]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `step` | PlanStep | - | 実行するステップ |
| `state` | ExecutionState | - | 現在の実行状態 |

| 項目 | 内容 |
|------|------|
| **Input** | `step: PlanStep`, `state: ExecutionState` |
| **Process** | 1. 基本引数`query`を設定<br>2. `rag_search`: collection追加<br>3. `web_search`: num_results/language追加（config.web_searchから）<br>4. `reasoning`: 全成功ステップの結果をパースしcontext/sourcesとして追加<br>5. `ask_user`: question/reason/urgency追加 |
| **Output** | `Dict[str, Any]`: ツール実行引数 |

> 📝 **reasoning 分岐の 3 つの決まり**（回答の品質を左右する）:
> - **`query` は元の質問を復元する**（`step.query or state.plan.original_query`）。`step.description`（「取得した情報を元に回答を生成」等の内部指示）を
>   質問として渡すと、LLM が本来の質問を見失い、検索結果を羅列する汎用サマリーになる。
> - **`depends_on` ではなく全ステップを step_id 順に走査する。** 動的に挿入された `web_search` やリプラン後の結果も拾うため。
>   `[{` で始まる文字列出力は `ast.literal_eval` で `sources` へ戻し、戻せないものは `--- 参照情報 (Step N) ---` 付きで `context` へ入れる。
> - **`ask_user` の結果は除外する**（`plan.steps` と `state.dynamic_steps` の両方を見る）。空振り時に挿入される `ask_user` の
>   「十分な情報が見つかりませんでした…」を参照情報として読み、回答へ引き写していた（実測 2026-08-29。`tests/test_executor_reasoning_and_memory.py`）。

**戻り値例**:
```python
{"query": "金色夜叉の作者", "collection": "wikipedia_ja"}
```

```python
# 使用例（内部呼び出し）
kwargs = self._prepare_tool_kwargs(step, state)
```

---

#### メソッド: `_evaluate_rag_relevance`

**概要**: LLM（`llm_compat`経由の Anthropic Claude）を使用してRAG検索結果がユーザーの質問に意味的に適合しているかを判定します。コサイン類似度では捉えられない主題のズレを検出します。

```python
def _evaluate_rag_relevance(self, query: str, rag_output: str) -> bool
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `query` | str | - | ユーザーの元の質問文 |
| `rag_output` | Any | - | RAG 検索結果（**dict のリスト**、または文字列） |

| 項目 | 内容 |
|------|------|
| **Input** | `query: str`, `rag_output: Any`、`llm.prompt_addendum`（担当範囲） |
| **Process** | 1. `llm.prompt_addendum` があれば**担当範囲ブロック**をプロンプトへ入れる（M-5）<br>2. 検索結果を `_format_rag_snippet()` で整形（**要素数ではなく文字数**で切る）<br>3. `_relevance_check_model()` が解決した**軽量モデル**で判定（M-3）<br>4. 応答に "YES" が含まれれば True<br>5. 空応答・例外時は True（既存動作維持） |
| **Output** | `bool`: 適合していれば True |

> 📝 **False のコストは「回答を失う」ことではない。** False を返すと `web_search` が
> **追加**で実行されるだけで、RAG 結果は捨てられず**両方が reasoning へ渡ります**。
> したがって誤判定のコストは余分な検索時間・API コスト・無関係な引用の混入です。

> 📝 **担当範囲を考慮する 2 点（M-5）**:
> 1. 質問が複数の事項を含む場合は**事項ごと**に見る（結合クエリで 1 事項しか
>    扱わない検索結果が一律 NO になるのを防ぐ）
> 2. `llm.prompt_addendum`（業界プロファイル由来）がある場合は
>    **担当範囲内の事項だけ**を判定対象にする
>
> これにより `gov` で「住民票の取り方は？ ところで明日の天気は？」を投げたとき、
> 担当外の天気は判定から外れ、住民票を満たす検索結果が YES になります
> （＝不要な Web 検索が走らない）。

**戻り値例**:
```python
True
```

```python
# 使用例（内部呼び出し）
is_relevant = self._evaluate_rag_relevance(query=step.query, rag_output=result.output)
```

---

#### メソッド: `_relevance_check_model`（M-3）

**概要**: RAG 適合性チェックに使うモデル名を解決します。

```python
def _relevance_check_model(self) -> str
```

| 項目 | 内容 |
|------|------|
| **Input** | `executor.relevance_check_model` / `llm.light_model` / `llm.model` |
| **Process** | 1. `executor.relevance_check_model`（明示指定・A/B や巻き戻し用）<br>2. `llm.light_model`（**既定**）<br>3. `llm.model`（軽量モデル未設定の環境向け最終フォールバック） |
| **Output** | `str`: 使用するモデル名 |

> ⚠️ **主モデルを使っていた頃の実害**: この判定 1 回に数秒かかり、かつ
> **十分だった RAG 経路を捨てて Web 検索へ落とす原因**になっていました（実測）。
> 出力は YES / NO の 2 値だけなので、軽量モデルで足ります。

**戻り値例**:
```python
"claude-haiku-5-5"
```

---

#### 静的メソッド: `_format_rag_snippet`（M-5）

**概要**: 適合性チェック用に検索結果を読みやすい短文へ整形します。

```python
RELEVANCE_SNIPPET_LIMIT = 1200

@staticmethod
def _format_rag_snippet(rag_output: Any, limit: int = RELEVANCE_SNIPPET_LIMIT) -> str
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `rag_output` | Any | - | `ToolResult.output`（RAG では dict のリスト） |
| `limit` | int | `1200` | プロンプトへ載せる最大文字数 |

| 項目 | 内容 |
|------|------|
| **Input** | `rag_output`, `limit` |
| **Process** | 1. `str` ならそのまま `[:limit]`<br>2. `list` でなければ `str()` 化して `[:limit]`<br>3. `list` なら各要素の `payload` から `question` / `answer` / `content` を取り出し、`Q / A` 形式の行へ整形 |
| **Output** | `str`: 整形済みの短文 |

> ⚠️ **修正前は要素数でスライスしていた。** `ToolResult.output` は RAG では
> **リスト**で渡ってくるため、`rag_output[:500]` は「先頭 500 **文字**」ではなく
> 「先頭 500 **件**」でした。件数が増えるとプロンプトへ Python の `repr` が
> そのまま流れ込み、判定材料が読みにくくなるうえトークンも膨らみます。

> 📝 `RELEVANCE_SNIPPET_LIMIT = 1200` は「出力が YES / NO の 2 値なので、
> 判断に足りるだけの長さがあればよい」という基準で決めています。

---

#### メソッド: `_execute_dynamic_web_search`

**概要**: RAGスコア不足または意味的不適合時に`web_search`を動的に実行します（step_id+100で挿入、timeout短め）。

```python
def _execute_dynamic_web_search(self, rag_step: PlanStep, state: ExecutionState, reason: str = "") -> Generator
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `rag_step` | PlanStep | - | 直前のrag_searchステップ |
| `state` | ExecutionState | - | 現在の実行状態 |
| `reason` | str | "" | Web 検索する理由（「社内検索のスコア不足（0.52 < 0.64）」「社内検索の結果が質問に合わないと LLM が判定（スコア 0.80）」） |

| 項目 | 内容 |
|------|------|
| **Input** | `rag_step: PlanStep`, `state: ExecutionState`, `reason` |
| **Process** | 1. step_id+100の動的web_searchステップを生成（timeout_seconds=15・説明は `[動的挿入] {reason}`・検索語は `rag_step.web_query`、無ければ `rag_step.query`）<br>2. ステータスをRUNNINGにしコールバック通知<br>3. `_execute_step`で実行（Generatorはyield from中継）<br>4. 結果を保存しstateをyield<br>5. 例外時は失敗StepResultを保存 |
| **Output** | `Generator`（return値は `StepResult` または `None`） |

**戻り値例**:
```python
StepResult(step_id=103, status="success", output="Web検索結果...", confidence=0.7)
```

```python
# 使用例（内部呼び出し）
web_result = yield from self._execute_dynamic_web_search(step, state)
```

---

#### メソッド: `_execute_dynamic_ask_user`

**概要**: RAG・Web検索の両方が不十分な場合に`ask_user`を動的に実行します（step_id+200で挿入）。

```python
def _execute_dynamic_ask_user(self, rag_step: PlanStep, state: ExecutionState) -> Generator
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `rag_step` | PlanStep | - | 元のrag_searchステップ |
| `state` | ExecutionState | - | 現在の実行状態 |

| 項目 | 内容 |
|------|------|
| **Input** | `rag_step: PlanStep`, `state: ExecutionState` |
| **Process** | 1. step_id+200の動的ask_userステップを生成（確認文を構築）<br>2. ステータスをRUNNINGにしコールバック通知<br>3. `_execute_step`で実行（Generatorはyield from中継）<br>4. 結果を保存しstateをyield<br>5. 例外時もstateをyield |
| **Output** | `Generator`（return値なし） |

**戻り値例**:
```python
# yield される値
ExecutionState(current_step_id=203, ...)
```

```python
# 使用例（内部呼び出し）
yield from self._execute_dynamic_ask_user(step, state)
```

---

#### メソッド: `_execute_fallback`

**概要**: フォールバックアクションを実行します。元のステップの`fallback`で指定されたアクションで代替ステップを作成し実行します（二重フォールバックは無効）。

```python
def _execute_fallback(self, step: PlanStep, state: ExecutionState, error: str = "") -> StepResult
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `step` | PlanStep | - | 失敗した元のステップ |
| `state` | ExecutionState | - | 現在の実行状態 |
| `error` | str | "" | 元のステップが失敗した理由（説明に 80 字まで書く） |

| 項目 | 内容 |
|------|------|
| **Input** | `step: PlanStep`, `state: ExecutionState`, `error` |
| **Process** | 1. `step.fallback`をアクションとするPlanStepを作成（fallback=None・説明は `[代替] {action} が失敗したため（{error}）: …`・web_search へ落ちるときの検索語は `step.web_query`、無ければ `step.query`）<br>2. `_execute_step`で実行（Generatorは最後まで消費しreturn値を取得） |
| **Output** | `StepResult`: フォールバック実行結果 |

**戻り値例**:
```python
StepResult(step_id=2, status="success", output="...", confidence=0.6)
```

```python
# 使用例（内部呼び出し）
fallback_result = self._execute_fallback(step, state)
```

---

#### メソッド: `_warn_on_missing_score_keys`

**概要**: 検索ステップの統計に**正準キーが無ければ警告**する。

```python
def _warn_on_missing_score_keys(self, factors: dict, step: PlanStep) -> None
```

| 項目 | 内容 |
|------|------|
| **Input** | `factors`（ツールの `confidence_factors`）、`step` |
| **Process** | `step.action` が `rag_search` / `web_search` 以外なら何もしない。`factors` が空か `result_count` が偽なら何もしない。`_REQUIRED_SCORE_KEYS` のうち欠けているものがあれば、**受領キー一覧つきで** `logger.warning` を出す |
| **Output** | `None`（警告のみ。実行は止めない） |

> ⚠️ **黙って壊れるのを防ぐための番人。**
>
> `search_max_score` は `factors.get("max_score", factors.get("avg_score", 0.0))`、
> `search_score_variance` は `factors.get("score_variance", 1.0)` で読む。
> キー名が違うツールがあると**例外にならず**、最高スコアが平均に潰れ、
> ばらつきは常に最悪値（1.0）として扱われる。
>
> 実測では `WebSearchTool` が `top_score` / `score_spread` を返していたため、
> **Web ステップだけが** `search_max_score=0.6`（実際は 1.0）・
> `search_score_variance=1.0`（実際は 0.02）で評価されていた。
> ログには両方の値が出ていたのに、**食い違いを指摘するものが無かった。**

#### メソッド: `_build_confidence_factors`

**概要**: ツール結果とステップ情報から`ConfidenceFactors`を構築する共通ヘルパー。source_count／source_agreementの算出、非検索ステップでの依存元スコア継承を含みます。

```python
def _build_confidence_factors(
    self, tool_result: ToolResult, step: PlanStep, state: ExecutionState
) -> ConfidenceFactors
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `tool_result` | ToolResult | - | ツール実行結果 |
| `step` | PlanStep | - | 実行ステップ |
| `state` | ExecutionState | - | 現在の実行状態 |

| 項目 | 内容 |
|------|------|
| **Input** | `tool_result: ToolResult`, `step: PlanStep`, `state: ExecutionState` |
| **Process** | 1. source_count決定（ツール明示値優先）<br>2. 2ソース以上ならSourceAgreementCalculatorでsource_agreement算出（失敗時0.5）<br>3. 非検索ステップかつresult_count=0なら依存元の最大confidenceを継承<br>4. ConfidenceFactorsを構築して返却（`search_score_is_similarity` は `rag_search` のときだけ真。Web 検索のスコアは順位から作った値なので、LLM の確信度を上書きさせない） |
| **Output** | `ConfidenceFactors`: 構築された信頼度ファクター |

**戻り値例**:
```python
ConfidenceFactors(search_result_count=5, search_max_score=0.82, source_count=3,
                  source_agreement=0.9, tool_success_rate=1.0, is_search_step=True)
```

```python
# 使用例（内部呼び出し）
factors = self._build_confidence_factors(tool_result, step, state)
```

---

#### メソッド: `_llm_calculate_step_confidence`

**概要**: LLMを使用したステップ信頼度の計算。`_build_confidence_factors`でファクターを構築し`ConfidenceCalculator.llm_calculate`で評価、低スコア検索ステップはHeuristicと比較して高い方を採用します。

```python
def _llm_calculate_step_confidence(
    self, tool_result: ToolResult, step: PlanStep, state: ExecutionState
) -> float
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `tool_result` | ToolResult | - | ツール実行結果 |
| `step` | PlanStep | - | 実行したステップ |
| `state` | ExecutionState | - | 現在の実行状態 |

| 項目 | 内容 |
|------|------|
| **Input** | `tool_result: ToolResult`, `step: PlanStep`, `state: ExecutionState` |
| **Process** | 1. 失敗時は0.0<br>2. `_build_confidence_factors`でファクター構築<br>3. `confidence_calculator.llm_calculate`でLLM評価<br>4. スコア<0.6かつ検索ステップなら`calculate`（Heuristic）と比較し高い方を採用<br>5. 例外時はHeuristicにフォールバック<br>6. ConfidenceScoreを保存しActionDecisionをコールバック通知 |
| **Output** | `float`: 信頼度スコア (0.0-1.0) |

**戻り値例**:
```python
0.82
```

```python
# 使用例（内部呼び出し）
confidence = self._llm_calculate_step_confidence(tool_result, step, state)
```

---

#### メソッド: `_calculate_step_confidence`

**概要**: Heuristicベースのステップ信頼度計算。`_llm_calculate_step_confidence`のフォールバック相当版。ConfidenceFactorsを構築し`ConfidenceCalculator.calculate`で評価します。

```python
def _calculate_step_confidence(
    self, tool_result: ToolResult, step: PlanStep, state: ExecutionState
) -> float
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `tool_result` | ToolResult | - | ツール実行結果 |
| `step` | PlanStep | - | 実行したステップ |
| `state` | ExecutionState | - | 現在の実行状態 |

| 項目 | 内容 |
|------|------|
| **Input** | `tool_result: ToolResult`, `step: PlanStep`, `state: ExecutionState` |
| **Process** | source_count/source_agreement算出、依存元スコア継承を行いConfidenceFactorsを構築後、`confidence_calculator.calculate`（Heuristic版）で計算しConfidenceScoreを保存・通知 |
| **Output** | `float`: 信頼度スコア (0.0-1.0) |

**戻り値例**:
```python
0.75
```

```python
# 使用例（内部呼び出し）
confidence = self._calculate_step_confidence(tool_result, step, state)
```

---

#### メソッド: `_extract_sources`

**概要**: ツール結果からソースを抽出します。

```python
def _extract_sources(self, tool_result: ToolResult) -> List[str]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `tool_result` | ToolResult | - | ツール実行結果 |

| 項目 | 内容 |
|------|------|
| **Input** | `tool_result: ToolResult` |
| **Process** | outputがlistの場合、各itemの`payload.source`を抽出（重複排除） |
| **Output** | `List[str]`: ソース名のリスト |

**戻り値例**:
```python
["wikipedia_ja:尾崎紅葉", "wikipedia_ja:金色夜叉"]
```

```python
# 使用例（内部呼び出し）
sources = self._extract_sources(tool_result)
```

---

#### メソッド: `_extract_source_texts`（P-01b）

**概要**: ツール結果から groundedness 検証用の**出典本文**を抽出します。
`_extract_sources`（識別子）と**対になるメソッド**です。

```python
def _extract_source_texts(self, tool_result: ToolResult) -> List[str]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `tool_result` | ToolResult | - | ツール実行結果 |

| 項目 | 内容 |
|------|------|
| **Input** | `tool_result: ToolResult` |
| **Process** | 1. `output` が `list` でなければ `[]`<br>2. 各要素の `payload` から本文を取り出す<br>3. FAQ 形式（`question` / `answer`）は **`Q: …\nA: …`** へ整形<br>4. 重複排除 |
| **Output** | `List[str]`: 出典本文のリスト |

> ⚠️ **識別子を渡すと支持率が壊れる。** `_extract_sources` は出典識別子
> （ファイル名）しか返さないため、それを `GroundednessVerifier` に渡すと
> 「情報源: `gov_faq.csv`」のようになり、**どの主張も検証できず全て neutral**
> （支持率の分母 0）になります。

> 📝 **`Q: … / A: …` へ整形する理由**: `GroundednessVerifier` のプロンプトは
> Q&A 形式の **A 部分を根拠として扱う**よう指示されているため、この形が検証と噛み合います。
> Web 側の同等処理は `backend.app.core.gates._web_source_texts`。

**戻り値例**:
```python
["Q: 返品はできますか / A: 商品到着後14日以内、未開封に限り承ります。"]
```

---

#### 静的メソッド: `_damp_support_rate`（M-6）

**概要**: 判定できた claim の割合で支持率を割り引きます。
**実体は `confidence.py::damp_support_rate` で、本メソッドはそれへ委譲するだけ**です（GRACE-Review の ④ Ground も同じ関数を直接呼ぶため、計算式は 1 箇所にまとめてある。[`confidence.md`](./confidence.md) §4.15）。

```python
@staticmethod
def _damp_support_rate(gres: Any, cc: Any) -> float
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `gres` | Any | - | groundedness 検証結果（`total` / `supported` / `contradicted` / `support_rate`） |
| `cc` | Any | - | `ConfidenceConfig`（`groundedness_coverage_strength` / `_target`） |

```
damping   = min(1.0, (decided / total) / coverage_target)
effective = support_rate * (1 - strength + strength * damping)
```

| 項目 | 内容 |
|------|------|
| **Input** | `gres.total` / `gres.supported` / `gres.contradicted` / `gres.support_rate`、`cc` の 2 設定 |
| **Process** | 1. `decided = supported + contradicted`<br>2. `strength <= 0` / `target <= 0` / `total <= 0` / `decided <= 0` のいずれかなら**素の `support_rate` を返す**<br>3. 上式で減衰後の値を返す |
| **Output** | `float`: 減衰後の支持率 |

> ⚠️ **なぜ減衰が要るか。** `support_rate` は
> `supported / (supported + contradicted)` で **neutral（情報源に関連記述が無く
> 判断できない claim）を分母から外して**います。このため「11 claim 中 7 しか
> 判定できず、その 7 が全部 supported」でも支持率は **1.0** になり、
> **根拠が見つからなかった 4 件がスコアに出ません**。
> 実測でこの状態（decided 7/11）で overall 0.92 が出ていました。

> 📝 **strength を控えめにしている理由**: neutral には「詳しくはお問い合わせください」等、
> 原理的にどの情報源でも支持されない定型句も含まれます。全損させないよう
> `strength` は既定 0.3 で、**判定率が target 以上なら減衰しません**。
> `strength=0` で従来どおりの挙動に戻せます。

**戻り値例**:
```python
# support_rate=1.0, decided=7, total=11, strength=0.3, target=0.8
# damping = min(1.0, (7/11)/0.8) = 0.795
# effective = 1.0 * (1 - 0.3 + 0.3*0.795) = 0.939
0.939
```

---

#### メソッド: `_format_output`

**概要**: 出力を文字列にフォーマットします。

```python
def _format_output(self, output: Any) -> Optional[str]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `output` | Any | - | フォーマットする出力 |

| 項目 | 内容 |
|------|------|
| **Input** | `output: Any` |
| **Process** | None→None、str→そのまま、dict→str()、list→dict要素はstr()/それ以外はjoin |
| **Output** | `Optional[str]`: フォーマットされた文字列 |

**戻り値例**:
```python
"[{'payload': {...}}, {'payload': {...}}]"
```

```python
# 使用例（内部呼び出し）
text = self._format_output(tool_result.output)
```

---

#### メソッド: `_calculate_overall_confidence`

**概要**: 全体の信頼度を計算します。各ステップのConfidenceScoreと最終回答のLLM自己評価＋クエリ網羅度（`evaluate_final`で統合）を集約し、groundednessブレンドと温度較正を適用します。

```python
def _calculate_overall_confidence(self, state: ExecutionState) -> float
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `state` | ExecutionState | - | 最終実行状態 |

| 項目 | 内容 |
|------|------|
| **Input** | `state: ExecutionState` |
| **Process** | 1. 各ステップのConfidenceScoreを収集<br>2. 最終回答（最後のreasoning成功出力）を取得<br>3. `llm_evaluator.evaluate_final`で自己評価＋網羅度を1回で評価しbreakdownに反映<br>4. ConfidenceAggregatorで重み付き集約（補助スコア）<br>5. `_blend_groundedness_confidence`でgroundednessを主成分にブレンド<br>6. Calibratorで温度較正し0.0-1.0にクリップ・丸め |
| **Output** | `float`: 全体信頼度スコア (0.0-1.0) |

**戻り値例**:
```python
0.85
```

```python
# 使用例（内部呼び出し）
state.overall_confidence = self._calculate_overall_confidence(state)
```

---

#### メソッド: `_blend_groundedness_confidence`

**概要**: groundedness（支持率）を主成分に最終confidenceを合成します。未検証時は self_eval/coverage/aggregated の従来ブレンドにフォールバックし、矛盾検出時は強く減点します。

```python
def _blend_groundedness_confidence(
    self,
    query: str,
    final_answer: Optional[str],
    self_eval: Optional[float],
    coverage: Optional[float],
    aggregated: float,
    sources: List[str],
) -> float
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `query` | str | - | 元のユーザークエリ |
| `final_answer` | Optional[str] | - | 最終回答 |
| `self_eval` | Optional[float] | - | 自己評価スコア |
| `coverage` | Optional[float] | - | クエリ網羅度スコア |
| `aggregated` | float | - | 検索ベース集約スコア（補助項） |
| `sources` | List[str] | - | 完了ソースのリスト |

| 項目 | 内容 |
|------|------|
| **Input** | `query`, `final_answer`, `self_eval`, `coverage`, `aggregated`, `sources` |
| **Process** | 1. groundedness無効/回答無しなら`aggregated`を返却<br>2. `groundedness_verifier.verify`で検証<br>3. 未検証時は self_eval/coverage/aggregated の重み付きブレンド（ソース皆無は×0.85減点）<br>4. 検証成功時は support_rate を主成分に self_eval/coverage を従でブレンド<br>5. 矛盾検出時は0.3を上限に減点<br>6. 補助項(aggregated)を`search_aux_weight`で合成して返却 |
| **Output** | `float`: ブレンド後の信頼度 |

**戻り値例**:
```python
0.83
```

```python
# 使用例（内部呼び出し）
final_conf = self._blend_groundedness_confidence(
    query=q, final_answer=ans, self_eval=0.8, coverage=0.7, aggregated=0.75, sources=srcs
)
```

---

#### 静的メソッド: `_final_answer_of`

**概要**: 最後に成功した reasoning ステップの出力を返す。

```python
@staticmethod
def _final_answer_of(state: ExecutionState) -> Optional[str]
```

| 項目 | 内容 |
|------|------|
| **Input** | `state` |
| **Process** | `state.plan.steps` を**逆順に**走査し、`action` が `"reasoning"` で `step_results` にあり `status == "success"` の最初のものの `output` を返す |
| **Output** | `Optional[str]`（該当なしは `None`） |

> 📝 **「答えに辿り着けたか」の定義を 1 箇所に置くためのメソッド。**
> 信頼度計算と実行メモリの成否判定が**同じ定義**を使う必要があるため、
> それぞれで書かずにここへ集約している。

#### メソッド: `_record_memory`

**概要**: P4 — 実行結果を実行メモリへ記録する（best-effort）。

```python
def _record_memory(self, state: ExecutionState) -> None
```

| 項目 | 内容 |
|------|------|
| **Input** | `state` |
| **Process** | `_memory` が `None` なら何もしない。① `state.dynamic_steps` と `PlanStep.dynamic` の**両方**から動的挿入ステップの id を集める ② それ**以外**のステップの `status` を集め、全部 `success` かつ `_final_answer_of(state)` があるかで `success` を決める ③ `state.used_collections` が空なら記録しない ④ `memory.record_many(query, collections, success, confidence)` |
| **Output** | `None`（例外は握って `logger.warning`。実行は止めない） |

> ⚠️ **「全ステップ success」で判定してはいけない（回帰修正）。**
> RAG スコアが一次閾値に届かないと `web_search` / `ask_user` が**動的挿入**される。
> 以前は `state.step_results` を丸ごと集計していたため、**Web が落ちているだけで
> `success=False`** になり、実際には正しく答えられた RAG コレクションに「失敗」が刻まれて
> planner の優先順位を毒していた（実測 2026-08-29: 支持率 1.00・`decision=answer` なのに
> 対象コレクションが `success=False`）。

> ⚠️ **除外対象は 2 つの情報源を足して求める。** `state.dynamic_steps` は
> 「実際に動的挿入して実行した id」の記録、`PlanStep.dynamic` は step オブジェクト側の印。
> **片方だけでは漏れる。**

#### メソッド: `_should_pause_for_intervention`

**概要**: 介入で一時停止すべきかを判定する。

```python
def _should_pause_for_intervention(self, level: InterventionLevel, action: Optional[str] = None) -> bool
```

| 項目 | 内容 |
|------|------|
| **Input** | `level`、`action`（ステップのアクション） |
| **Process** | `ESCALATE` → `True`。ただし非対話（ブロッキング）で `action` が検索（`rag_search` / `web_search`）なら `False`。`CONFIRM` → `config.intervention.interactive`（既定 `True`）**かつ** `not self._noninteractive` のときだけ `True`。それ以外 → `False` |
| **Output** | `bool` |

> 📝 **ブロッキングの `execute_plan`（非対話）では CONFIRM でも止まらない。**
> 止めてしまうと後続の reasoning に到達せず `final_answer` が生成されないため、
> 自動進行して完走させる。ESCALATE は**ユーザー入力が必須**なので停止する。
>
> ⚠️ **非対話では検索ステップの ESCALATE でも止まらない**（2026-10-30〜）。0-(A) の観点ごとの計画では「経緯は社内で 0.85、
> 人事は 0 件」のように観点ごとに結果が違うのが普通で、1 観点の空振りで止めると、他の観点で見つかった社内の結果ごと
> 回答が捨てられる。信頼度の低い検索は Web 検索の差し込みが補い、回答の可否は後段（③・④・④'）が決める。

#### メソッド: `_create_execution_result`

**概要**: 実行結果を生成します。全体ステータスの判定と最終回答の取得を行います。

```python
def _create_execution_result(self, state: ExecutionState) -> ExecutionResult
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `state` | ExecutionState | - | 実行状態 |

| 項目 | 内容 |
|------|------|
| **Input** | `state: ExecutionState` |
| **Process** | 1. 全体ステータス判定（cancelled/success/partial/failed）<br>2. 最終回答取得（最後のreasoning成功出力）<br>3. ExecutionResultを構築（`web_searches` = `state.web_search_log`） |
| **Output** | `ExecutionResult`: 実行結果 |

**戻り値例**:
```python
ExecutionResult(plan_id="plan_...", overall_status="success", overall_confidence=0.85, ...)
```

```python
# 使用例（内部呼び出し）
return self._create_execution_result(state)
```

---

#### メソッド: `cancel`

**概要**: 実行をキャンセルします。

```python
def cancel(self, state: ExecutionState)
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `state` | ExecutionState | - | キャンセルする実行状態 |

| 項目 | 内容 |
|------|------|
| **Input** | `state: ExecutionState` |
| **Process** | `state.is_cancelled = True`を設定しログ出力 |
| **Output** | なし |

**戻り値例**:
```python
None  # 副作用: state.is_cancelled = True
```

```python
# 使用例
executor.cancel(state)
```

---

#### メソッド: `resume`

**概要**: 実行を再開します。

```python
def resume(self, state: ExecutionState)
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `state` | ExecutionState | - | 再開する実行状態 |

| 項目 | 内容 |
|------|------|
| **Input** | `state: ExecutionState` |
| **Process** | `state.is_paused = False`を設定しログ出力 |
| **Output** | なし |

**戻り値例**:
```python
None  # 副作用: state.is_paused = False
```

```python
# 使用例
executor.resume(state)
```

---

#### メソッド: `_handle_intervention_notify`

**概要**: NOTIFYレベルの介入処理。ログ出力と、オプションでUI通知を行います。

```python
def _handle_intervention_notify(self, message: str) -> None
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `message` | str | - | 通知メッセージ |

| 項目 | 内容 |
|------|------|
| **Input** | `message: str` |
| **Process** | 1. INFOログ出力<br>2. `on_intervention_required`で"notify"通知 |
| **Output** | なし |

**戻り値例**:
```python
None
```

```python
# 使用例（InterventionHandlerコールバックとして登録）
self._handle_intervention_notify("信頼度が低下しました")
```

---

#### メソッド: `_handle_intervention_confirm`

**概要**: CONFIRMレベルの介入処理。UIにユーザー確認を要求し、応答に基づいてInterventionResponseを返します。

```python
def _handle_intervention_confirm(self, request: InterventionRequest) -> InterventionResponse
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `request` | InterventionRequest | - | 介入リクエスト |

| 項目 | 内容 |
|------|------|
| **Input** | `request: InterventionRequest` |
| **Process** | 1. `on_intervention_required`で"confirm"確認を送信<br>2. 応答を解析（proceed/modify/cancel/input）<br>3. コールバック無しならデフォルトでPROCEED |
| **Output** | `InterventionResponse`: 介入応答 |

**戻り値例**:
```python
InterventionResponse(action=InterventionAction.PROCEED)
```

```python
# 使用例（InterventionHandlerコールバックとして登録）
response = self._handle_intervention_confirm(request)
```

---

#### メソッド: `_handle_intervention_escalate`

**概要**: ESCALATEレベルの介入処理。UIにユーザー入力を要求します。

```python
def _handle_intervention_escalate(self, request: InterventionRequest) -> InterventionResponse
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `request` | InterventionRequest | - | 介入リクエスト |

| 項目 | 内容 |
|------|------|
| **Input** | `request: InterventionRequest` |
| **Process** | 1. `on_intervention_required`で"escalate"入力要求を送信<br>2. 応答があればINPUTアクションで返却<br>3. コールバック無しならタイムアウト扱いでPROCEED |
| **Output** | `InterventionResponse`: 介入応答 |

**戻り値例**:
```python
InterventionResponse(action=InterventionAction.INPUT, user_input="追加情報...")
```

```python
# 使用例（InterventionHandlerコールバックとして登録）
response = self._handle_intervention_escalate(request)
```

---

#### メソッド: `_handle_intervention_if_needed`

**概要**: 必要に応じて介入を処理します。ActionDecisionのレベルに応じて適切な処理を実行します。

```python
def _handle_intervention_if_needed(
    self, action_decision: ActionDecision, step: PlanStep, state: ExecutionState
) -> Optional[InterventionResponse]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `action_decision` | ActionDecision | - | 信頼度に基づくアクション決定 |
| `step` | PlanStep | - | 現在のステップ |
| `state` | ExecutionState | - | 実行状態 |

| 項目 | 内容 |
|------|------|
| **Input** | `action_decision: ActionDecision`, `step: PlanStep`, `state: ExecutionState` |
| **Process** | 1. SILENT/NOTIFYは自動続行（NOTIFYはInterventionHandler経由通知）<br>2. CONFIRM/ESCALATEは`InterventionHandler.handle`で処理<br>3. CANCEL応答なら`state.is_cancelled = True` |
| **Output** | `Optional[InterventionResponse]`: 介入レスポンス（SILENT/NOTIFY時はNone） |

**戻り値例**:
```python
None  # SILENT/NOTIFY の場合
```

```python
# 使用例（内部呼び出し）
self._handle_intervention_if_needed(action_decision, step, state)
```

---

### 4.4 ファクトリ関数

#### `create_executor`

**概要**: Executorインスタンスを作成するファクトリ関数です。

```python
def create_executor(
    config: Optional[GraceConfig] = None,
    tool_registry: Optional[ToolRegistry] = None,
    **kwargs
) -> Executor
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `config` | Optional[GraceConfig] | None | GRACE設定 |
| `tool_registry` | Optional[ToolRegistry] | None | ツールレジストリ |
| `**kwargs` | Any | - | 各種コールバック等（on_step_start, on_step_complete, enable_replan等） |

| 項目 | 内容 |
|------|------|
| **Input** | `config: Optional[GraceConfig] = None`, `tool_registry: Optional[ToolRegistry] = None`, `**kwargs` |
| **Process** | Executorコンストラクタを呼び出してインスタンスを生成 |
| **Output** | `Executor`: Executorインスタンス |

**戻り値例**:
```python
<grace.executor.Executor object at 0x...>
```

```python
# 使用例
from grace.executor import create_executor

executor = create_executor()

def on_step_complete(result):
    print(f"ステップ {result.step_id} 完了")

executor = create_executor(on_step_complete=on_step_complete)
```

### 4.4.1 `record_used_collections`（モジュール関数）

```python
def record_used_collections(used: List[str], confidence_factors: Any) -> None
```

| 項目 | 内容 |
|------|------|
| **Input** | `used`: `ExecutionState.used_collections`、`confidence_factors`: rag_search の `ToolResult.confidence_factors` |
| **Process** | `used_collections`（無ければ `[used_collection]`）のうち、まだ無い名前を順に足す。dict でなければ何もしない |
| **Output** | `None`（`used` を書き換える） |

横断検索（`RAGSearchTool`。2026-12-17〜）は複数のコレクションの結果を混ぜて返すので、首位の 1 つだけでなくすべてを実行メモリに記録する。

```python
# 使用例
used = ["gov_faq_anthropic"]
record_used_collections(used, {"used_collection": "saas_api_anthropic",
                               "used_collections": ["saas_api_anthropic", "gov_faq_anthropic"]})
used   # ['gov_faq_anthropic', 'saas_api_anthropic']
```

### 4.5 参照情報の重複除去（モジュール関数）

**概要**: reasoning の参照情報は `state.step_results` **全体**から集める（動的挿入・リプラン後の結果も拾うため）。同じ検索が
何度も走ると同じ結果が積み上がるので、`_prepare_tool_kwargs` の reasoning 分岐で `_dedupe_sources(sources, limit=0)` を通す
（2026-10-30 に grace_v2_local から移植。local の実測では 3 回のリプランで同じ結果が 4 回ずつ、計 56 件並んでいた）。

```python
def _source_identity(entry: Any) -> Optional[str]
def _dedupe_sources(sources: List[Any], limit: int) -> List[Any]
```

| 項目 | 内容 |
|------|------|
| **Input** | `sources`（検索結果のリスト）、`limit`（0 以下なら切らない） |
| **Process** | 1. 各要素の同一性キーを `_source_identity()` で作る（`payload.source` と `payload.answer`（無ければ `content`）の組。URL だけだと同じページの別スニペットまで落とすため）<br>2. 既に見たキーなら飛ばす。キーが作れない要素（`payload` が無い等）は落とさず通す<br>3. 先に得た順のまま、`limit` 件に達したら打ち切る |
| **Output** | 重複を除いたリスト |

```python
from grace.executor import _dedupe_sources

a = {"payload": {"source": "https://example.com/a", "answer": "本文A"}}
b = {"payload": {"source": "https://example.com/a", "answer": "本文B"}}   # 同じ URL・別の本文は残す
print(len(_dedupe_sources([a, b, a, "形式違い"], limit=0)))

# 出力:
# 3
```

---

## 5. 設定・定数

### 5.1 モジュールレベル定数

| 定数 | 型 | 値 | 説明 |
|------|-----|-----|------|
| `Executor._SEARCH_ACTIONS` | tuple | `("rag_search", "web_search")` | 並列プリフェッチ対象とする検索系アクション |


### 5.2 GraceConfigから使用される設定

| 設定パス | 型 | デフォルト | 説明 |
|---------|-----|----------|------|
| `llm.provider` | str | `"anthropic"` | LLMプロバイダー（llm_compatのクライアント分岐に使用） |
| `llm.model` | str | `"claude-sonnet-5-5"` | LLMモデル名（各LLM呼び出しで使用） |
| `executor.parallel_search` | bool | True | 検索ステップの並列プリフェッチ有効化 |
| `executor.max_parallel_steps` | int | 4 | 並列プリフェッチの最大ステップ数 |
| `qdrant.search_priority` | list | `["wikipedia_ja", "livedoor", "cc_news", "japanese_text"]` | コレクション取得失敗時のフォールバック |
| `qdrant.rag_sufficient_score` | float | 0.64 | RAG結果が十分と判断するスコア閾値（未満でweb_search動的実行・以上は LLM の適合性チェック）。`executor.reasoning_min_rag_score` 以下にする（下図の注記） |
| `web_search.num_results` | int | 5 | Web検索の取得件数（`_prepare_tool_kwargs`で使用） |
| `web_search.language` | str | `"ja"` | Web検索の言語（`_prepare_tool_kwargs`で使用） |
| `replan.confidence_threshold` | float | 0.4 | 検索ステップのリプラン発火閾値（`_should_trigger_replan`） |
| `replan.max_replans` | int | 3 | 最大リプラン回数（`ExecutionState.can_replan`） |
| `confidence.groundedness_enabled` | bool | True | groundedness ブレンドの有効化 |
| `confidence.groundedness_weight` | float | 0.6 | 支持率（主成分）の重み |
| `confidence.self_eval_weight` | float | 0.25 | 自己評価（従）の重み |
| `confidence.coverage_weight` | float | 0.15 | 網羅度（従）の重み |
| `confidence.search_aux_weight` | float | 0.2 | 検索ベース集約値（補助）の重み |
| `confidence.calibration_path` | str | `"config/calibration.json"` | 温度較正パラメータの保存先 |

### 5.3 プロンプト

**`Executor.REACT_PROMPT`**（ReAct ループの「次の 1 手」。`_decide_next_action` が `AgentThought` を構造化出力で求める）。
`grace/executor.py` の定数をそのまま書き出した（2026-10-10）:

```text
あなたは観測駆動の調査エージェントです。
これまでの観測（Scratchpad）を踏まえ、ユーザーの質問に答えるための
「次の1手」を1つだけ決めてください。

# ユーザーの質問
{query}

# 初期計画（仮説。従う必要はない）
{plan_hint}

# これまでの観測（Scratchpad）
{scratchpad}

# 選べるアクション
- rag_search : 社内ナレッジ（Qdrant）を検索する。query を必ず指定。
- web_search : Web を検索する。query を必ず指定。
- reasoning  : これまでの観測を統合して最終回答を生成する。
- ask_user   : 情報不足でユーザーに確認が必要なとき。
- finish     : 既に十分な回答が得られ、これ以上の行動が不要なとき。

# 判断指針
- まだ根拠が不足していれば検索（rag_search / web_search）を選ぶ。
- 十分な根拠が揃ったら reasoning で回答を生成し is_final=true とする。
- reasoning 済みで回答が確定していれば finish を選ぶ。
- 無駄な繰り返しは避け、最短で回答に到達すること。
```

**RAG の適合性の判定**（`_evaluate_rag_relevance`。RAG のスコアが `qdrant.rag_sufficient_score` 以上のときだけ、軽量モデルで発行）。
定数ではなくメソッドの中で組み立てるので、1 回実行したときに実際に送られた文面を載せる（2026-10-10・検索結果 1 件のスタブ。値は例示）:

```text
以下の【検索結果】が、【ユーザーの質問】に答えるための根拠として使えるかを判定してください。

【判定基準】
- 質問が複数の事項を尋ねている場合は、事項ごとに判定する
- 判定対象の事項について、回答の根拠になる情報が検索結果に含まれていれば使える
- 判定対象の事項に対して、主題が異なる・根拠にならない場合は使えない

【ユーザーの質問】
住民票の写しの取り方は？

【検索結果】
[{'score': 0.82, 'collection': 'gov_faq_anthropic', 'payload': {'question': 'q', 'answer': '住民票の写しは窓口で請求できます', 'source': 'faq.csv'}}]

判定対象の事項をすべて満たせる場合は YES、満たせない事項が残る場合は NO とだけ回答してください。
```

---

## 6. エクスポート

`executor.py`でエクスポートされる要素：

```python
__all__ = [
    "ExecutionState",   # 実行状態管理データクラス
    "Executor",         # 計画実行エージェントクラス
    "create_executor",  # ファクトリ関数
]
```

---

## 7. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 0.1.0 | — | 初版作成 |
| 1.0 | — | ドキュメント改修: フォーマット v1.2準拠、主な責務・主要機能一覧・IPO詳細に「**概要**:」ラベルを追加 |
| 2.0 | — | フォーマット v1.4準拠: ASCII図をMermaid v9に全面変更、「各責務対応のモジュール」テーブル追加、補助メソッドのIPO詳細を追加 |
| 3.0 | — | web_search対応: アーキテクチャ図にWebSearch Tool追加、`_prepare_tool_kwargs`にweb_search引数追加、内部依存にcreate_source_agreement_calculator追加 |
| 4.0 | — | フォーマット v1.5準拠（黒背景Mermaid必須化）。技術スタック表記を Anthropic Claude（`claude-sonnet-4-6`、`llm_compat`経由）/ Gemini Embedding に統一。新規メソッドを実ソースから追記（`execute`／`_handle_ask_user_response`／`_run_tool_with_timeout`／`_prefetch_parallel_searches`／`_should_trigger_replan`／`_evaluate_rag_relevance`／`_execute_dynamic_web_search`／`_execute_dynamic_ask_user`／`_build_confidence_factors`／`_blend_groundedness_confidence`）。`_calculate_overall_confidence`を groundedness ブレンド＋温度較正に更新。`_SEARCH_ACTIONS`定数とexecutor/groundedness/replan関連の設定を5章に追加。各IPO項目に戻り値例・使用例を補完。 |
| 4.1 | 2026-08-01 | 実装（07-26〜27）へ追随（2026-08-01）。P-01b の `get_completed_source_texts()` / `_extract_source_texts()`（識別子ではなく**出典本文**を groundedness へ渡す。識別子だと全 neutral 化して支持率の分母が 0 になる）、M-3 の `_relevance_check_model()`（軽量モデル解決）、M-5 の `_format_rag_snippet()` / `RELEVANCE_SNIPPET_LIMIT`、M-6 の `_damp_support_rate()`（判定できた claim の割合で支持率を減衰）を追加。あわせて `_evaluate_rag_relevance` の記述を実装へ修正 — **「検索結果は先頭500文字」は誤りで、修正前は要素数でスライスしていた**（`ToolResult.output` がリストのため）。担当範囲（`llm.prompt_addendum`）を判定に反映する M-5 の 2 点も追記 |
| 4.2 | 2026-09-04 | 2026-09-04: **未記載メソッド 7 件を追加**（AST 照合）。(1) **S3 ハイブリッド ReAct の 3 つ**（`_dispatch_generator` / `execute_react_generator` / `_decide_next_action`）— 複雑度で ReAct と静的パスを振り分ける経路そのものが文書に無かった。LLM 不在時に初期計画を辿るフォールバックへ degrade する仕組みも記載。(2) `_warn_on_missing_score_keys` — 正準キーが欠けると例外にならず既定値へ落ちるのを検知する番人（実測で Web ステップだけが `search_max_score=0.6`／`score_variance=1.0` で評価されていた）。(3) `_final_answer_of`（「答えに辿り着けたか」の唯一の定義）/ `_record_memory`（動的挿入ステップを成否判定から除外する回帰修正）/ `_should_pause_for_intervention`（ESCALATE は常に停止・CONFIRM は対話かつ非ブロッキング時のみ）。§3.1 の一覧表にも 7 行を追記 |
| 4.3 | 2026-09-12 | **Streamlit 残骸の除去。** Mermaid の呼び出し元ノードを `support_agent.py / benchmark.py` へ是正。Streamlit は本リポジトリに無い（2026-09-12） |
| 4.4 | 2026-09-14 | 使用例を「## 6. 使用例」から IPO 詳細セクション冒頭の `4.1 使用例` へ移動（フォーマット仕様 v1.6 §6.1）。これに伴い既存の `### 4.N` を 1 つずつ繰り下げ、章番号を エクスポート → `## 6.` / 変更履歴 → `## 7.` へ繰り上げ（2026-09-14）。過去の変更履歴行に書かれた旧節番号（§4.x / §6.x）は当時の記録としてそのまま残している |
| 4.5 | 2026-09-14 | **目次のアンカー 6 件を実際の節番号へ是正**（2026-09-14）。v4.4 で `4.1 使用例` を挿入し `### 4.N` を 1 つずつ繰り下げた際、**目次だけが旧番号のまま取り残されていた**（`#41-executionstate-データクラス` → 実際は `4.2`、`#42-executor-クラス` → `4.3`、`#43-ファクトリ関数` → `4.4`）。あわせて、移動前の「## 6. 使用例」配下に置かれたままだった 使用例 3 件（`#61` / `#62` / `#63`）を **IPO 詳細（§4.1）の下へ移し、`#411` / `#412` / `#413` へ**是正し、欠けていた `4.1 使用例` 自体の項目を追加した |
| 4.6 | 2026-09-24 | 現在の既定モデルの記載 `claude-sonnet-4-6` を実装（`grace/config.py` の `LLMConfig.model` = `claude-sonnet-5`）に合わせて是正した（CLAUDE.md §9.3。旧既定は履歴の記述にだけ残す）（2026-09-24） |
| 4.7 | 2026-09-26 | 現在の Embedding の記述を `gemini-embedding-001` から `gemini-embedding-2` へ是正（2026-09-26 に変更。定義は `config.py::ModelConfig.EMBEDDING_MODEL` の 1 箇所） |
| 4.8 | 2026-09-26 | Embedding を `gemini-embedding-001` に戻したのに追随（2026-09-26。同日に一度 `gemini-embedding-2` へ変えたが、既存の Qdrant コレクションと grace_v2_local（同じ Qdrant を共用）をそのまま使うため戻した。定義は `config.py::ModelConfig.EMBEDDING_MODEL`） |
| 4.9 | 2026-09-29 | 一時停止（介入）時の結果を返す `_result_on_pause` を追加（2026-09-29）。一時停止の分岐が全体信頼度の計算より前に `return` していたため、回答が生成済み・支持率 1.00 でも全体信頼度が 0.00 で返っていた不具合の修正。ReAct 経路の一時停止も同じ関数を使う |
| 4.10 | 2026-09-29 | 最終評価と Groundedness 検証の先行実行を追加（2026-09-29）。回答生成の直後に両方を先に走らせ、ステップ確信度の評価（haiku）と重ねる。3 つとも回答本文と出典だけに依存し互いに独立なのに順番に待っており、実測（住民票）で全体 17 秒のうち約 10 秒を占めていた。消費側は入力が完全一致したときだけ先行結果を使う。`executor.prefetch_final_evaluation` で無効化可 |
| 4.11 | 2026-10-04 | Web 検索の無効化（`config.tools.disabled` に `web_search`）を 5 経路すべてで尊重するようにした（2026-10-04）。`_web_search_allowed()` / `_react_prompt_template()` を追加。無効時は `ask_user` も挿入しない（付録の注記） |
| 4.12 | 2026-10-04 | `qdrant.rag_sufficient_score` の既定を 0.7 → 0.64（`executor.reasoning_min_rag_score` と同じ）にした（2026-10-04）。採用した社内ナレッジがあるのに無条件で Web も検索していた帯（0.64〜0.7）をなくす |
| 4.13 | 2026-10-05 | 付録の注記を訂正（2026-10-05）。E2E の saas の件の原因が 0.64〜0.7 の帯だったとは確かめていない（素の質問の最高スコアは 0.7062）。再測定の結果（範囲内と範囲外が重なり、しきい値 1 本では分けられない）への参照を追加 |
| 4.14 | 2026-10-05 | 計測スクリプトを `scripts/measure_rag_threshold.py` に一本化したのに追随（2026-10-05） |
| 4.15 | 2026-10-06 | 現在の既定モデルの記載 `claude-sonnet-5` を実装（`grace/config.py` の `LLMConfig.model` / `grace/llm_compat.py` の `DEFAULT_ANTHROPIC_MODEL` = `claude-sonnet-5-5`）に合わせて是正（2026-10-06。CLAUDE.md §9.3。旧既定は履歴の記述にだけ残す） |
| 4.16 | 2026-10-06 | 未記載だった `_prefetch_enabled()`（最終評価の先行実行を行うかの判定）を §3.1 に追加（2026-10-06）。`_damp_support_rate` が `confidence.py::damp_support_rate` へ委譲するだけであること（Review と共用）を明記 |
| 4.17 | 2026-10-08 | 軽量モデルを Haiku 4.5（`claude-haiku-4-5` / `claude-haiku-4-5-20251001`）から Claude Haiku 5.5（`claude-haiku-5-5`）へ変更したのに追随（2026-10-08） |
| 4.18 | 2026-10-10 | §4.1 使用例を書き直した（2026-10-10）。冒頭に処理パターン 4 通り（ブロッキング / コールバック / ジェネレータ / ReAct への自動振り分け）の選び方の表を置き、「Web API と同じ組み立て方」（`run_support_agent_core` と同じく 1 つの config から部品を作り `execute()` で実行）と「ReAct ループが選ばれる例」を追加。**誤りを 3 点是正**: (1) ジェネレータ版は `ExecutionState` のほかにログ用の辞書 `{"type": "log"}` も流すため、旧例の `state.step_results` は辞書で落ちていた (2) 一時停止するとジェネレータはそこで終わるので、旧例の「`is_paused = False` にして同じジェネレータを回し続ける」は再開にならない。`resume()` のうえ同じ `state` を渡して作り直す形へ (3) `on_intervention_required` の `kind` は `notify` / `confirm` / `escalate` / `ask_user` の 4 種で、旧例は 2 種しか扱っていなかった（`kind` ごとの戻り値の意味を表にした）。あわせて、ESCALATE で止まっても `overall_status` が `success` になりうること、`on_replan` は保持されるだけで呼ばれないこと、§4.3 `execute_plan_generator` の使用例と Output 欄を是正。4.1.3・4.1.4 はスタブで実行して出力を確かめた |
| 4.19 | 2026-10-10 | `grace/step_trace/`（`benchmark.py` を含む）を 2026-10-10 にディレクトリごと削除したのに追随し、現状を述べる記述から外した（過去の経緯の記述は残す） |
| 4.20 | 2026-10-10 | Legacy ReAct 経路（`services/agent_service.py`・`agent_parallel_search.py`・`agent_cache.py`・`executor._execute_legacy_agent_step`・`run_legacy_agent` アクション）を 2026-10-10 に削除したのに追随 |
| 4.21 | 2026-10-10 | テストの所在を `backend/tests/` からリポジトリ直下の `tests/` へ移したのに追随（パス・コマンド・import の表記） |
| 4.22 | 2026-10-10 | 旧 `grace_runtime.md`（現 `grace_data_flow.md`）にあったプロンプトの全文を、実装から書き出して §5 へ移した（`grace/docs/` の構成整理。所在の一覧は `grace_data_flow.md` §3.4） |
| 4.23 | 2026-10-10 | §4.1.5 の例を、実際に ReAct ループへ振り分けられる質問に直し、スタブで実行して確かめた（旧例の質問は複雑度 0.50 で静的パスになり、ReAct の例になっていなかった） |
| 4.24 | 2026-10-13 | _prepare_tool_kwargs に reasoning 分岐の 3 つの決まり（元の質問の復元・全ステップの走査・ask_user の除外）を追記（旧 docs/reasoning_flow.md §1.2 から） |
| 4.25 | 2026-10-30 | 0-(A) の観点ごとの計画に合わせた変更に追随: `execute` / `execute_plan` / `_dispatch_generator` の `allow_react`、Web 検索の理由の記録（`ExecutionState.web_search_log` → `ExecutionResult.web_searches`。`_execute_dynamic_web_search` の `reason`・`_execute_fallback` の `error`・`web_query` の使用）、同じ検索語の Web 検索が計画にあれば差し込まない、非対話では検索ステップの ESCALATE で止まらない（`_should_pause_for_intervention` の `action`）、`search_score_is_similarity`、参照情報の重複除去（§4.5・grace_v2_local から移植）。§4.1.2 を `create_plan_for_topic` と `allow_react=False` の組み立てに、§4.1.5 を `force_llm_plan` の例に直した（ルールベースの複雑度の推定は削除済み）。§4.1.5 の振り分けと §4.5 の例は実行して確かめた |
| 4.26 | 2026-12-17 | `record_used_collections()` を追加（RAG 検索の横断で、結果に入ったコレクションをすべて実行メモリに記録する） |

---

## 付録: 依存関係図

```mermaid
flowchart LR
    EXECUTOR["executor.py"]

    subgraph SCHEMAS["grace.schemas"]
        S1["ExecutionPlan / PlanStep"]
        S2["StepResult / ExecutionResult"]
        S3["StepStatus / create_plan_id"]
    end

    subgraph TOOLS["grace.tools"]
        T1["ToolRegistry / ToolResult"]
        T2["create_tool_registry"]
    end

    subgraph CONFIG["grace.config / grace.llm_compat"]
        C1["get_config / GraceConfig"]
        C2["create_chat_client (Anthropic互換)"]
    end

    subgraph CONFIDENCE["grace.confidence / grace.calibration"]
        CF1["ConfidenceCalculator / Factors / Score"]
        CF2["LLMSelfEvaluator / Aggregator"]
        CF3["groundedness_verifier"]
        CF4["Calibrator"]
    end

    subgraph INTERVENTION["grace.intervention"]
        I1["InterventionHandler / Request / Response"]
    end

    subgraph REPLAN["grace.replan"]
        R1["ReplanOrchestrator"]
    end


    EXECUTOR --> SCHEMAS
    EXECUTOR --> TOOLS
    EXECUTOR --> CONFIG
    EXECUTOR --> CONFIDENCE
    EXECUTOR --> INTERVENTION
    EXECUTOR --> REPLAN
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class EXECUTOR,S1,S2,S3,T1,T2,C1,C2,CF1,CF2,CF3,CF4,I1,R1 default
style SCHEMAS fill:#1a1a1a,stroke:#fff,color:#fff
style TOOLS fill:#1a1a1a,stroke:#fff,color:#fff
style CONFIG fill:#1a1a1a,stroke:#fff,color:#fff
style CONFIDENCE fill:#1a1a1a,stroke:#fff,color:#fff
style INTERVENTION fill:#1a1a1a,stroke:#fff,color:#fff
style REPLAN fill:#1a1a1a,stroke:#fff,color:#fff
```

---

## 付録: 動的フォールバック連鎖

`rag_search`成功後の分岐ロジック（`execute_plan_generator`内）。

> ⚠️ **Web 検索が無効なとき（`config.tools.disabled` に `web_search`）は、下図の「web_search 動的実行」へ進まない。**
> `ask_user` も挿入せず、内部 RAG の結果のまま進む。判定は `Executor._web_search_allowed()` の 1 か所で、
> Web 検索へ入る **5 経路すべて**がこれを見る: ① 下図の動的挿入 ② 計画済みの `web_search` ステップ（SKIPPED）
> ③ 並列プリフェッチ（バッチに入れない）④ ステップ失敗時の `fallback="web_search"` ⑤ ReAct（実行せず
> 「無効」を観測に残す。プロンプトの選択肢からも外す＝`_react_prompt_template()`）。
> Support コアは `use_web=False`（画面の「Web フォールバック OFF＝内部RAGのみ」）のとき、リクエスト単位の
> 設定コピーにこれを入れる。2026-10-04 までは ⑤ Web フォールバックしか止まらず、OFF でも executor が Web を
> 検索して無関係な URL が出典に並んでいた。テストは `tests/test_web_search_toggle.py`（経路ごとに 1 件）。
>
> ⚠️ **`rag_sufficient_score` は `executor.reasoning_min_rag_score`（採用の下限・0.64）以下にする。** RAG ツールは
> 0.64 以上の結果を推論に使い出典にも載せるので、しきい値が上にあると、その間の結果は「社内ナレッジとして使うのに
> 無条件で Web も検索する」。2026-10-04 まで 0.7 で、範囲内の質問の実測最小 0.665（初回測定）は 0.7 を下回るので、
> そうした質問では Web 検索が走りえた。今は 0.64 にそろえ、採用した結果は LLM の適合性チェックが Web の要否を決める。
> 実データでのスコアの分布は `scripts/measure_rag_threshold.py`（LLM を呼ばない。業界ごとは `--vertical each`）で測れる。
> 再測定（2026-10-05・n=14 / 18）の結果と据え置きの理由は `config/grace_config.yml` の `reasoning_min_rag_score` のコメント。
> ⚠️ E2E の saas（Web OFF の修正前に無関係な URL が並んだ件）の原因がこの帯だったとは**確かめていない**。
> 素の質問「サービスが落ちています」の最高スコアは 0.7062 で 0.7 を上回っていた（executor が検索するのは planner が
> 書き換えた query なので、スコアはこれと異なりうる。適合性チェックが「合わない」と判定した可能性もある）。
> テストは `tests/test_web_search_toggle.py`。

```mermaid
flowchart TB
    RAG["rag_search 成功"] --> SCORE{"rag_max_score >= rag_sufficient_score?"}
    SCORE -->|No| WEB["web_search 動的実行 (id+100)"]
    SCORE -->|Yes| REL{"LLM意味的適合性 (_evaluate_rag_relevance)?"}
    REL -->|適合| SKIP["後続 web_search を SKIP"]
    REL -->|不適合| WEB
    WEB --> WEBOK{"web_search 成功?"}
    WEBOK -->|Yes| DONE["完了"]
    WEBOK -->|No| ASK["ask_user 動的実行 (id+200)"]
    SKIP --> DONE
    ASK --> DONE
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class RAG,SCORE,WEB,REL,SKIP,WEBOK,DONE,ASK default
```

---

## 付録: ステータス遷移図

```mermaid
flowchart TB
    INIT["初期化"] --> PENDING["PENDING"]

    PENDING --> SKIPPED["SKIPPED (依存関係NG/動的SKIP)"]
    PENDING --> RUNNING["RUNNING"]

    RUNNING --> SUCCESS["SUCCESS"]
    RUNNING --> FAILED["FAILED"]

    FAILED --> REPLAN_CHECK{"_should_trigger_replan?"}
    SUCCESS --> CONF_CHECK{"検索ステップ低信頼度?"}
    CONF_CHECK -->|Yes| REPLAN_CHECK
    CONF_CHECK -->|No| NEXT_STEP["次のステップへ"]

    REPLAN_CHECK -->|Yes| NEW_PLAN["新しい計画で再実行"]
    REPLAN_CHECK -->|No| RETURN_RESULT["結果を返却"]

    NEXT_STEP --> PENDING
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class INIT,PENDING,SKIPPED,RUNNING,SUCCESS,FAILED,REPLAN_CHECK,CONF_CHECK,NEXT_STEP,NEW_PLAN,RETURN_RESULT default
```
