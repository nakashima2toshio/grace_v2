# 性能改善レバー — 回答品質とレイテンシ・コストを決めている箇所

**Version 2.21** | 最終更新: 2026-12-24

---

## 目次

0. [概要](#概要)
1. [性能を決める層](#1-性能を決める層)
2. [レバーの現況一覧](#2-レバーの現況一覧)
3. [実装済みレバーの要点](#3-実装済みレバーの要点)
4. [未実装で残るレバー](#4-未実装で残るレバー)
5. [クラウド LLM 特有のコスト・レイテンシ・レバー](#5-クラウド-llm-特有のコストレイテンシレバー)
6. [GRACE-Review 側のレバー](#6-grace-review-側のレバー)
7. [実施順序と注意](#7-実施順序と注意)
8. [検証方法](#8-検証方法)
9. [関連ドキュメント](#9-関連ドキュメント)
10. [変更履歴](#10-変更履歴)

---

## 概要

本書は「**性能（回答品質・レイテンシ・コスト）を決めているコード上の箇所**」と、**まだ手を付けていない改善候補**の TODO である（種別 C）。
2026-10-13 に、実装済みレバーの経緯・検証手順の詳細を要約して縮めた（全文は git 履歴の v2.11）。
モードの全体像と判定（ガードレール）の詳細は [`core_process_flow.md` §4](../backend/app/core/docs/core_process_flow.md)。

技術スタック: LLM = Anthropic Claude（既定 `claude-sonnet-5-5`・軽量
`claude-haiku-5-5`）／Embedding = Gemini（`gemini-embedding-001`・3072次元）。

> ⚠️ **行番号は書かない。** 実装への参照はすべて「ファイル名 + シンボル名」で示す（v1.7 の行番号参照は全滅していた）。

### 主な責務

- 検索で回答に使うチャンクを選ぶ（二段閾値・上位 N 件・許可コレクション順）
- 回答が出典で支持される割合（support_rate）を測る
- 閾値と照合して answer / escalate を決める
- プロンプトを組み立てて回答を生成する
- 用途ごとにモデル階層を割り当て、レイテンシとコストを決める
- リクエストごとに設定を隔離し、並行実行で閾値やモデルが混ざらないようにする

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | 検索（層 [1]） | `agent_tools.py` / `grace/tools.py` / `qdrant_client_wrapper.py` | `select_by_similarity`（P-04）・`_apply_allowed_collections`（P-03）・`AgentConfig.RAG_SEARCH_LIMIT`（P-06） |
| 2 | 根拠検証（層 [2]） | `grace/confidence.py` / `grace/executor.py` | `GroundednessVerifier`・`_extract_source_texts`（P-01） |
| 3 | 判定（層 [3]） | `backend/app/core/gates.py` / `backend/app/core/verticals.py` | `_answer_gate` と業界プロファイルの閾値（P-07） |
| 4 | 生成（層 [4]） | `grace/tools.py` | `ReasoningTool._build_prompt`（W-2 / W-2b / P-10） |
| 5 | モデル階層（層 [6]） | `grace/config.py` / `config/grace_config.yml` | `llm.light_model` / `llm.model` / `llm.heavy_model` の割り当て（M-1 / M-3） |
| 6 | 設定の隔離（層 [5]） | `backend/app/core/support_agent.py` / `backend/app/core/review_agent.py` | `copy.deepcopy(get_config())`（P-08）。ジョブ実行は `backend/app/core/jobs.py` |

### アーキテクチャ構成図

性能を決める 6 層の依存は [§1](#1-性能を決める層) にある。ここでは各層がシステムのどこに置かれているかを 3 層で示す。

```mermaid
flowchart TB
    subgraph CALLER["呼び出し側"]
        JOBS["backend/app/core/jobs.py<br>ジョブ実行（[5] 基盤）"]
        CORE["support_agent.py / review_agent.py<br>deepcopy(get_config())"]
    end
    subgraph MECH["本書が扱う機構（性能レバー）"]
        RET["[1] 検索<br>agent_tools.py / grace/tools.py"]
        GRD["[2] 根拠検証<br>grace/confidence.py"]
        GATE["[3] 判定<br>backend/app/core/gates.py"]
        GEN["[4] 生成<br>grace/tools.py ReasoningTool"]
        MOD["[6] モデル階層<br>grace/config.py"]
    end
    subgraph EXTERNAL["外部・下位"]
        QD["Qdrant<br>Gemini Embedding 3072 次元"]
        LLM["LLM API（Anthropic Claude）"]
        CFG["config/grace_config.yml"]
    end
    JOBS --> CORE
    CORE --> RET
    CORE --> GEN
    CORE --> GRD
    CORE --> GATE
    RET --> QD
    GEN --> LLM
    GRD --> LLM
    MOD --> CFG
    MOD -.-> GEN
    MOD -.-> GRD
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class JOBS,CORE,RET,GRD,GATE,GEN,MOD,QD,LLM,CFG default
style CALLER fill:#1a1a1a,stroke:#fff,color:#fff
style MECH fill:#1a1a1a,stroke:#fff,color:#fff
style EXTERNAL fill:#1a1a1a,stroke:#fff,color:#fff
```

**データフロー**:

1. ジョブごとにコアが設定を複製し（P-08）、検索 → 生成 → 根拠検証 → 判定の順に進める
2. 検索は Qdrant から候補を取り、二段閾値で採用件数を決める（回答品質への影響が最大）
3. 生成と根拠検証は LLM を呼ぶ。どのモデルを使うかは [6] の割り当てで決まり、秒数と単価を支配する
4. 判定は閾値との照合だけで LLM を呼ばない（判定系の補助 LLM を除く）

---

## 1. 性能を決める層

```mermaid
flowchart TB
    L1["[1] 検索 Retrieval : Qdrant → 二段閾値 → 上位 N 件 / agent_tools.py, qdrant_client_wrapper.py"]
    L2["[2] 根拠検証 Groundedness : GroundednessVerifier → support_rate / grace/confidence.py"]
    L3["[3] 判定 Gates : _answer_gate ほか / backend/app/core/gates.py"]
    L4["[4] 生成 Reasoning : _build_prompt → Anthropic / grace/tools.py"]
    L5["[5] 基盤 Runtime : jobs / config のリクエスト隔離 / backend/app/core/jobs.py"]
    L6["[6] モデル階層 Models : light_model / model / heavy_model の割り当て / grace/config.py"]

    L1 --> L2 --> L3
    L1 --> L4
    L4 --> L2
    L5 -.-> L1
    L5 -.-> L4
    L6 -.-> L2
    L6 -.-> L4
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class L1,L2,L3,L4,L5,L6 default
```

**回答品質へのレバーの大きさは [1] > [2] >> [3] > [4] の順。**
しきい値（[3]）は最も手軽に触れるが、[1][2] が壊れている状態で調整すると
**誤った最適化**になる（§7）。

**レイテンシとコストへのレバーは [6] が支配的。** どの用途にどのモデルを割り当てるかで
1 問あたりの秒数と単価が決まる（§5）。

### 有効スコアの定義

**有効スコア** = 回答品質（自己解決率・根拠なし回答率・誤エスカレ率）への寄与度を 0〜10。
併せて **確度**（コード上の確実性）を示す。

| 確度 | 意味 |
|:--:|---|
| ★★★ | コードを追って確認済み。実行環境に依存しない |
| ★★☆ | コード上は明白だが、発火条件がデータ／環境に依存する |
| ★☆☆ | 推定を含む |

---

## 2. レバーの現況一覧

2026-09-02 に全項目を実コードへ当てて確認した。

| # | レバー | 層 | 実装 | 状態 | スコア |
|---|---|:--:|---|:--:|:--:|
| P-01 | groundedness に本文を渡す | [2] | `executor.py` `_extract_source_texts` | ✅ 実装済み | 10 |
| P-01b | executor 内部（自己評価・ブレンド）にも本文 | [2] | `ExecutionState.get_completed_source_texts` | ✅ 実装済み | 9 |
| P-04 | 二段構え閾値（0.7 → 不足時 0.5） | [1] | `agent_tools.select_by_similarity` | ✅ 実装済み | 9 |
| P-03 | 検索順序の是正（許可リスト順を優先） | [1] | `grace/tools.py` `_apply_allowed_collections` | ✅ 実装済み | 8 |
| P-03b | コレクション横断ランキング（`break` の廃止） | [1] | `grace/tools.py` `RAGSearchTool.execute` | ✅ 実装済み（2026-12-17。並列化はしていない） | 6 |
| P-06 | `RAG_SEARCH_LIMIT` 3 → 5 | [1] | `config.AgentConfig.RAG_SEARCH_LIMIT` | ✅ **実装済み**（v1.7 の記載は誤り） | 7 |
| P-08 | config のリクエスト隔離 | [5] | `support_agent.py` / `review_agent.py` の `copy.deepcopy(get_config())` | ✅ 実装済み | 6 |
| W-2 | 担当範囲の明示（生成側で担保） | [4] | `verticals.SCOPE_POLICY` → `build_prompt_addendum` | ✅ 実装済み | 7 |
| W-2b | 範囲外の断りを構成ルールの**後ろ**へ | [4] | `llm.prompt_closing` / `build_closing_instruction` | ✅ 実装済み | 7 |
| M-3 | 適合性チェックの軽量化 | [6] | `executor.relevance_check_model`（既定 = `llm.light_model`） | ✅ 実装済み | 5 |
| M-4 | groundedness の結果キャッシュ | [2] | `GroundednessVerifier._cache`（`_CACHE_SIZE = 4`） | ✅ 実装済み | 4 |
| M-5 | 0-(A) の解析を 1 回の LLM 呼び出しへ統合 | [6] | `question_refiner.refine_question`（話題・観点・担当範囲を 1 回で） | ✅ 実装済み | 4 |
| M-6 | クエリベクトルの再利用（N コレクション） | [1] | `grace/tools.py` の RAG 検索 | ✅ 実装済み | 3 |
| M-8 | 使われない sparse ベクトルの計算を省く | [1] | `grace/tools.py` `_embed_query_once`・`agent_tools.py` | ✅ 実装済み（2026-12-24。§5） | 2 |
| M-1 | 論理層を上位モデルへ寄せる（`heavy_model`） | [6] | `grace/config.py` `resolve_heavy_model` | △ 機構のみ（既定 `""` = 無効） | 5 |
| P-02 | RRF / コサインの閾値体系を分離 | [1] | `agent_tools.select_by_similarity` | ⏸ 見送り（2026-12-24。hybrid 検索が一度も動いていない。§4） | 3 |
| P-05 | リランカー復活 | [1] | `agent_tools.rerank_results`（**呼び出し元なし**） | ⏸ 見送り（2026-12-21。測ったら余地が無かった。§4） | 7 |
| P-07 | しきい値の再チューニング | [3] | `verticals.py` gov の `notify_th=0.8` | ⏸ 見送り（2026-12-23。値を変えても判定が 1 件も変わらなかった。§4） | 6 |
| P-09 | 業界スコープ失効の可視化 | [1] | `grace/tools.py` `_apply_allowed_collections`・`support_agent._scope_warning` | ✅ 実装済み（2026-12-21） | 5 |
| P-10 | reasoning の本文 1000 字切り詰め | [4] | `grace/tools.py` `_build_prompt` | ⏸ 見送り（2026-12-24。今の資料では一度も働かない。§4） | 5 |
| P-11 | Dynamic Thresholding（top≥0.98 で 1 件化）の削除 | [1] | `grace/tools.py` | ✅ 削除済み（2026-12-21） | 4 |

---

## 3. 実装済みレバーの要点

経緯と実測の詳細は git 履歴（本書 v2.11 §3）。ここには「何をしたか」と「守っているテスト」だけを残す。

| # | 何をしたか | 教訓・注意 | テスト |
|---|---|---|---|
| P-01 / P-01b | 根拠検証に出典の**本文**を渡す（`Executor._extract_source_texts` / `ExecutionState.get_completed_source_texts`）。以前は出典ファイル名だけを渡しており全主張が neutral になっていた。支持率は判定不能（0/7）→ 1.00（7/7） | ④-救済と ⑤ はこの欠陥への対症療法として作られていた | `test_groundedness_sources.py` |
| P-04 | 二段構え閾値。一次 0.7 で `MIN_RESULTS_BEFORE_RELAX`（2）件未満のときだけ 0.5 で再選抜。緩和で足すのは首位から `RELAXED_SCORE_MARGIN`（0.10）以内だけ（`agent_tools.select_by_similarity`） | **P-03 より先に入れて回帰した。** 緩和だけの結果はフォールバックとして保留し、探索を続ける。依存関係のあるレバーは順序を守る | `test_similarity_selection.py` |
| P-03 | 検索順序を業界プロファイルの許可リスト順に（`grace/tools.py::_apply_allowed_collections`）。gov は `gov_faq → gov_laws → wikipedia` | 一次ヒットで検索をやめる構造は P-03b で廃止した | `test_collection_selection.py` |
| P-06 | `AgentConfig.RAG_SEARCH_LIMIT` = 5 | 増やすと入力トークン＝単価が増える（`cost.per_query_limit_usd`） | — |
| P-08 | 設定のリクエスト隔離（`copy.deepcopy(get_config())`。Support / Review とも） | 同時リクエストで検索スコープが混ざっていた | `test_config_isolation.py` |
| W-2 / W-2b | 担当範囲を生成側で担保（`SCOPE_POLICY` を `build_prompt_addendum` で注入、断りは `llm.prompt_closing` で構成ルールの**後ろ**へ） | 検索スコープは内部 RAG にしか効かず、Web にはドメイン制限が無い | `test_reasoning_prompt_order.py` |

**P-03b（2026-12-17 実装）**: 一次閾値に届いても検索をやめず、全コレクションを検索してから、一次ヒットのあるコレクションの結果を混ぜて
スコア順に上位 `RAG_SEARCH_LIMIT` 件を残す（`grace/tools.py::RAGSearchTool.execute`）。きっかけは評価（`scripts/eval_support.py`）で、
落ちた 2 問（ec `ans-10`・saas `api-06`）がどちらも、先のコレクションが 0.70 をわずかに超えて止まり、答えのあるコレクションを検索していなかった。
検索は順番に行う（並列化はしていない）。クエリベクトルは 1 回だけ作るので（M-6）、増えるのは Qdrant への問い合わせだけである。
テストは `test_collection_selection.py`。修正後の実測は ec `ans-10` を 5 回だけ（5 / 5 正解。修正前は有人へ回っていた）で、
`api-06` と全問での悪化の有無はまだ測っていない（`scripts/docs/eval_support.md` §7）。

---

## 4. 未実装で残るレバー

### P-05 — リランカー（スコア 7 / **2026-12-21 に測って見送り**）

`rerank_results` は `agent_tools.py` に**関数として残っているが、呼び出し元が
モジュール docstring だけ**（実行経路からは呼ばれない）。現在は生のベクトルスコア順で
候補 → 上位 N 件を選抜している。

**測った結果（2026-12-21・検索だけの評価 [`eval_retrieval.md`](../scripts/docs/eval_retrieval.md)・費用は Embedding だけで $0.0002）**:
評価 68 問のうち、正しい出典が 1 位だったのは 66 問、5 位以内は 68 問すべてだった。1 位でなかった 2 問（saas `api-02`・ec `ans-11`）も 2 位だった。
業界のナレッジが 20 件ずつと小さく、近さの順で十分に並んでいる。並べ直しで変えられるのは 2 問の並びだけで、推論に渡る 5 件は変わらないので、作らなかった。

**測り直す時期**: 業界のナレッジが増えたとき、または評価で「5 位以内に入らない」問題が出たとき。`eval_retrieval.py` を流し直し、
`5 位以内` が減っていたら作る。作るなら、近さの点数 `score` は書き換えず順位を別の項目に入れる（残っている Cohere 版は `score` を上書きしていて、しきい値の意味が変わる）。
方式の比較（軽量モデルに並べ替えさせる・手元の cross-encoder・Cohere）は git 履歴の `docs/retrieval_rerank_spec.md` §4.3。
手元で動く日本語対応の `jina-reranker-v2-base-multilingual` は非商用のライセンス（CC BY-NC 4.0）なので使えない。

### P-10 — reasoning の本文 1000 字切り詰め（スコア 5 / **2026-12-24 に調べて見送り**）

`_build_prompt` は参照情報の `content` を 1000 字で切る。ただし切るのは、`question` も `answer` も空で `content` だけがある情報源に限る。
`answer` があれば、長さに関係なく全文を渡す。

**調べた結果（2026-12-24・費用なし）**: 当てはまる情報源が無く、一度も働かないので、直さなかった。

- **Qdrant**: 8 コレクション 3,618 件のすべてに `question` か `answer` があり、`content` を持つものは 0 件。登録処理（`services/qdrant_service.py::build_points_for_qdrant`）は `content` を書かない。
- **Web 検索**: 抜粋を `answer` に入れ、`content` は常に空（`WebSearchTool`）。
- **1000 字を超える資料**: `ec_ad_rules_anthropic` の薬機法第 66 条（1,877 字）の 1 件だけで、`answer` に入っているので切られない。

**見直す時期**: `content` だけを持つ資料を登録する仕組みを作るとき（今の登録は `question` / `answer` の列が無い CSV を止める）。

### P-11 — Dynamic Thresholding（スコア 4 / ✅ 2026-12-21 に削除）

`grace/tools.py` の「Top 1 が 0.98 以上なら他を切り捨てる」処理を消した。
コサインで 0.98 は稀で、**実質デッドコード**だった。発火した場合は根拠を 1 件に削るため
逆効果（P-04 と方向が逆）。テストは `test_retrieval_scope.py`。

### P-09 — 業界スコープの静かな失効（スコア 5 / 確度 ★★★ / ✅ 2026-12-21）

（以下は直す前の状態）登録済みコレクションが 1 つも無いと**制限なしで全件横断**にフォールバックする。
gov の質問が wikipedia で回答され、**失敗に気づけない**。

現状は 0-(B) のログに「未登録コレクションは自動的に無視」と出るだけ。

**✅ 2026-12-21 に実装**: 業界のコレクションが Qdrant に 1 つも無ければ、業界の外は探さない（`_apply_allowed_collections` が空を返し、
`RAGSearchTool.execute` は Embedding も作らずに `scope_missing` で失敗する）。0-(B) で `support_agent._scope_warning()` が警告を作り、
画面（`AnswerCard` の `scope_warning`）と MCP の `warnings` に出す。判定は変えない（社内ナレッジ 0 件のまま Web 検索・有人へ進む）。
業界を選ばない基本版は、もともと制限が無いので変わらない。テストは `test_retrieval_scope.py`。
**改善案**: 許可コレクションが 0 件になったら警告を出す、または escalate に倒す。

### P-02 — RRF / コサインの閾値体系（スコア 3 / **2026-12-24 に調べて見送り**）

検索には 2 つの方式があり、返る `score` の意味が違う（`qdrant_client_wrapper.py::search_collection`）。

- **dense だけ**: コサイン類似度（質問と資料の近さ）
- **hybrid（dense ＋ sparse）**: RRF の値（それぞれの検索で何番目だったかから計算する。近さではない）

足切り（`agent_tools.select_by_similarity`・`reasoning_min_rag_score` など）はどちらもコサイン用の値で比べるので、hybrid を使うと判定が狂う。

**調べた結果（2026-12-24・費用なし）**: 今は hybrid が動かないので、コードは変えなかった。

- **コレクション**: 登録済みの 8 個のどれにも sparse ベクトル（`text-sparse`）が無い。無いコレクションは必ず dense だけで検索する。
- **登録処理**: CLI にもデータ管理タブにも、sparse を作る経路が無い（`use_sparse=True` を渡すのは結合テストだけ）。
- **過去のログ**（`logs/*.log`。Git 対象外）: `Hybrid Search成功` の行は 0 件。
- **hybrid を動かした場合**（実 Qdrant 1.15.1・乱数ベクトル 20 件の仮コレクション）: コサインの最高が 0.335 で全件が足切りされる候補に、RRF では 0.70 が付き、1 件が通過した。**使い始めれば実際に起きる。**

> 📝 v2.19 までここに「ハイブリッド検索でも観測スコアは 0.80 台だった」と書いていたのは誤り。hybrid は動いておらず、見ていたのは dense だけのコサインだった。

**見直す時期**: sparse ベクトル付きのコレクションを作るとき。**登録する前に**、RRF の値にはコサインの足切りを当てない形へ変える
（`score` の種類を結果に持たせる、または足切りだけ dense のスコアで行う）。前後の比較は [`eval_retrieval.md`](../scripts/docs/eval_retrieval.md)。

### P-07 — しきい値の再チューニング（スコア 6 / ⏸ 2026-12-23 に調べて見送り）

**対象**は、できあがった回答を「そのまま出す／注意書きを付けて出す／有人へ回す」に分ける 2 つの値
（`_answer_gate` の `notify_th` / `confirm_th`）。支持率（`support_rate`）と比べる。**検索の足切り（0.64）とは別の値**で、
そちらは [`measure_rag_threshold.md`](../scripts/docs/measure_rag_threshold.md) で決める。

| 業界 | そのまま出す（`notify_th`） | 注意書きを付けて出す（`confirm_th`） | 有人へ回す |
|---|---|---|---|
| gov | 0.8 以上 | 0.5 以上 0.8 未満 | 0.5 未満 |
| saas / ec（config 既定） | 0.7 以上 | 0.4 以上 0.7 未満 | 0.4 未満 |

gov が最も厳しいので下げる余地があるかを見る項目だったが、**値を変えずに見送った**。

**調べ方**: 2026-12-16〜22 の評価の記録（`logs/eval/**/results.jsonl`。Git 対象外）に残る支持率を使い、`notify_th` を 0.6〜0.95、
`confirm_th` を 0.3〜0.55 で動かして判定を計算し直した。LLM は呼んでいない。エラーのあった 15 回は除いた。

| 業界 | 回数 | 質問の種類 | 支持率 1.0 | 支持率 0 | その間 | 判定が変わった回数 |
|---|---:|---:|---:|---:|---:|---:|
| gov | 51 | 32 | 47 | 4 | 0 | 0 |
| saas | 188 | 50 | 168 | 20 | 0 | 0 |
| ec | 69 | 32 | 67 | 2 | 0 | 0 |
| 計 | 308 | 114 | 282 | 26 | 0 | **0** |

- 支持率 0 の 26 回は、すべて有人へ回すのが正解の質問だった。
- 答えるべきなのに有人へ回した 18 回は、すべて支持率 1.0 で、④' の情報なし判定で有人へ回っていた。**効くのはしきい値ではなく ④'** である。
- 上の記録の外では、合計金額を書き間違えた回答（2026-12-19・ec）が 0.889、矛盾が 1 件混じった回答（2026-11-07）が 0.91 だった。
  どちらも矛盾ありとして注意書きが付くので、しきい値を上げる理由にもならない。

⚠️ 記録には同じ質問の繰り返しが含まれ、質問も評価用に作ったものである。実際の問い合わせでは中間の値が出るかもしれない。

**見直す条件**（どれかに当たったら測り直す）:

- 根拠の検証（`GroundednessVerifier`）のモデル・effort・プロンプト、または支持率の数え方を変えたとき
- 実際の問い合わせで、支持率が 0 と 1 の間になる回答が目立つようになったとき

---

## 5. クラウド LLM 特有のコスト・レイテンシ・レバー

Anthropic 版では、レイテンシよりも**単価 × 呼び出し回数**が先に効く。

| # | レバー | 状態 | 要点 |
|---|---|:--:|---|
| M-1 | 論理層を上位モデルへ（`llm.heavy_model`） | △ 機構のみ | 既定 `""` = `llm.model` と同じ。上げると計画・推論・根拠検証・ReAct だけが切り替わり、判定系（`light_model`）は変わらない。単価が上がる |
| M-3 | RAG 適合性チェックを軽量モデルへ | ✅ | `executor.relevance_check_model`（既定 = `llm.light_model`）。呼び出し箇所の巻き戻しは `test_scope_and_models.py` が捕まえる |
| M-4 | 根拠検証の結果キャッシュ | ✅ | `GroundednessVerifier`（`_CACHE_SIZE = 4`）。失敗はキャッシュしない。検証器は executor と共有する（`test_groundedness_cache.py`） |
| M-5 | 0-(A) の解析を 1 回の LLM 呼び出しへ | ✅ | `question_refiner.refine_question` が話題・観点・担当範囲（`in_scope`）を 1 回で返す（2026-10-30〜。以前は `gates.create_question_analyzer` が `IN:` / `OUT:` 付きで返していた）。ただし以前は文字列一致で単一質問と見なせば呼ばなかったが、いまは**毎回 1 回呼ぶ** |
| M-6 | クエリベクトルの再利用 | ✅ | 複数コレクションでも Embedding は 1 回 |
| M-7 | 検索を Claude に決めさせる（`executor.react_enabled`） | △ 既定は偽 | 2 つの事柄を調べる 10 問で、正解は 9 → 10、費用は 31% 増・時間は 16% 増（2026-12-19。[`eval_support.md`](../scripts/docs/eval_support.md) §7）。ナレッジが増えて 1 回の検索で拾いきれなくなったら測り直す |
| M-8 | 使われない sparse ベクトルの計算を省く | ✅ | 検索先に sparse を持つコレクションがあるときだけ作る（`qdrant_client_wrapper.collection_has_sparse`。設定を読めないときは従来どおり作る）。以前は質問ごとに作って捨てていた（ログに 1,347 回）。省けた時間は 2 回目以降が約 0.01 秒、プロセス起動後の 1 回目が 3.9 秒（モデルの取得を含む。2026-12-24・Mac）。検索結果は変わらない（実 Qdrant の 8 コレクション・40 件の検索で前後が一致。`test_query_vector_reuse.py`） |

- **補助 LLM 判定はすべて有効**（yml に `judges` ブロックが無い）。G3 / G6 / G7 の第 2 段がキーワード一致のたびに 1 回増える。
- **コスト上限**は `cost.per_query_limit_usd`（0.50）ほか。P-05・P-06 の拡大・M-1 はいずれも 1 問あたりの単価を上げる方向なので、ここに当てて見積もる。
- **タイムアウト**は `llm.timeout`（30）=`planner.step_timeout_seconds`（30）。逆転させない（[`core_process_flow.md` §4.4](../backend/app/core/docs/core_process_flow.md)）。

---

## 6. GRACE-Review 側のレバー

- **detect の回数がそのままコストになる。** セグメント × 候補ルールごとに 1 回呼ばれ、文書の長さにほぼ比例する。
  `MAX_LLM_CALLS`（300）が 1 件あたりの実効的な上限（[`core_process_flow.md` §2.5](../backend/app/core/docs/core_process_flow.md)）。
- `detect_model(config)` は yml を正とする（定数を直接使うと 404。同 §4.3）。

---

## 7. 実施順序と注意

残っているレバーの推奨順序。

```
第1波（検索品質・依存の少ないもの）
  P-11  Dynamic Thresholding の削除     ← デッドコードの除去。副作用が小さい（✅ 2026-12-21）
  P-09  スコープ失効の可視化            ← 失敗に気づけるようにする（✅ 2026-12-21）
  ↓ KPI 再測定

第2波（検索品質の本丸）
  P-03b コレクション横断ランキング       ← break の廃止。P-05 の前提（✅ 2026-12-17）
  P-10  切り詰めの見直し                 ← 調べて見送り（2026-12-24。§4。今の資料では働かない）
  ↓ KPI 再測定

第3波（仕上げ）
  P-05  リランカー復活                  ← 測って見送り（2026-12-21。§4。ナレッジが増えたら測り直す）
  P-02  score_type の明示（防御的）     ← 調べて見送り（2026-12-24。§4。sparse 付きコレクションを作る前に必須）
  P-07  しきい値の再チューニング         ← 調べて見送り（2026-12-23。§4。見直す条件に当たったら測り直す）
```

> ⚠️ **P-07（しきい値調整）を先にやってはならない。**
> 最も手軽に見えるが、検索・検証が整っていない状態で `notify_th` を下げると、
> 「**根拠を検証できていないのに回答する**」方向へ倒れる。これは KPI の
> 「根拠なし回答率（0 に近いほど良い）」を直接悪化させる、最も避けるべき変更である。

> ⚠️ **P-05（リランカー）は P-03b の後。** 先頭コレクションで打ち切っている状態では、
> 並べ替える候補がそもそも揃っていない（P-03b は 2026-12-17 に実装したので、P-05 に進める）。

### KPI との対応

| KPI | 主に効くレバー |
|---|---|
| 自己解決率（deflection） | P-01 ✅, P-03 ✅, P-03b ✅, P-04 ✅ |
| 出典付与率 | P-01 ✅, P-04 ✅, P-06 ✅ |
| **根拠なし回答率**（0 に近いほど良い） | P-01 ✅（改善）／P-07 を先行すると**悪化** |
| エスカレーション適合率 | P-01 ✅, P-07 |
| 平均応答時間 | M-3 ✅, M-4 ✅, M-5 ✅, M-6 ✅, P-03b（並列化） |
| 1 問あたり単価 | M-1（上げる方向）, M-3 ✅, M-4 ✅, M-5 ✅, P-06（上げる方向） |

---

## 8. 検証方法

`./run_dev.sh` で動かし、backend のログで次を見る（手順の詳細は git 履歴の v2.11 §8）。

| 確かめること | 見る行 | 異常のサイン |
|---|---|---|
| 支持率が出ているか（P-01） | `[groundedness] supported=… / total=…` | `supported=0 / total=N`（本文が渡っていない） |
| 足切り（P-04 / P-06） | `コサイン類似度フィルタ: …` | 緩和が毎回発火する（一次閾値が高い → [`measure_rag_threshold.md`](../scripts/docs/measure_rag_threshold.md) で測り直す）／`-> 1件` で終わる |
| 探索順（P-03） | `allowed_collections で検索範囲を限定: [...]` / `…保留し探索を継続` | 許可リストの順になっていない |
| スコープの失効（P-09） | `⚠️ 業界「…」のナレッジ（…）が Qdrant にありません` | この行が出る（業界のコレクションが 1 つも無い。業界の外は探さない） |
| モデルの割り当て（§5） | LLM 呼び出しのログ | 判定系まで `llm.model` になっている（M-3 の巻き戻し） |

---

## 9. 関連ドキュメント

| ドキュメント | 内容 |
|---|---|
| [`backend/app/core/docs/core_process_flow.md`](../backend/app/core/docs/core_process_flow.md) | Support / Review の流れ・3 モードの対照・ガードレール（§4） |
| [`backend/app/core/docs/gates.md`](../backend/app/core/docs/gates.md) | `_answer_gate` 等の判定純関数（P-07 の対象） |
| [`grace/docs/tools.md`](../grace/docs/tools.md) | 検索と回答生成（P-03・P-10・P-11 の対象） |

---

## 10. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | — | 初版。性能を決める 5 層、S 級 3 件・A 級 3 件・B 級 5 件を有効スコア付きで列挙 |
| 1.1 | — | P-01 を実装（`StepResult.source_texts`） |
| 1.2 | — | 実測ログに基づく評価の見直し（P-02 格下げ／P-04 格上げ）＋ P-01b を実装 |
| 1.3 | — | P-04 を二段構えで実装（`select_by_similarity`） |
| 1.4 | — | P-04 の回帰を修正。緩和のみの結果はフォールバックとして保留。**教訓: 依存関係のあるレバーは順序を守る** |
| 1.5 | — | P-03 案①（検索順序）を実装。`allowed` の並びを優先 |
| 1.6 | — | P-08（config の並行汚染）を実装。`copy.deepcopy(get_config())` によるリクエスト単位のコピー |
| 1.7 | — | W-2（担当範囲の明示）と M-3（適合性チェックの軽量化）を実装 |
| 2.0 | — | **全レバーを実コードへ当てて再確認**。①**P-06 を「未実装」から「実装済み」へ訂正**（`RAG_SEARCH_LIMIT = 5`。v1.7 の記載が誤りだった）。②**行番号参照を全廃**（突き合わせで全滅を確認）。③クラウド LLM 特有のコスト・レイテンシ・レバー（モデル階層 M-1 / M-3・`judges` ブロック不在・コスト上限・M-4〜M-6・タイムアウト）を §5 として新設。④GRACE-Review 側のレバー（組合せ爆発ガード・detect の回数・`detect_model`）を §6 として新設。⑤P-03 を「順序の是正（実装済み）」と「横断ランキング（P-03b・未実装）」に分離。⑥層の図に [6] モデル階層を追加。⑦実施順序を「残っているもの」基準へ書き直した |
| 2.1 | 2026-09-24 | `a_cross_doc_md_format.md`（横断文書・種別 A）に準拠（2026-09-24）。概要（主な責務／各責務対応のモジュール／3 層のアーキテクチャ構成図）を追加し、冒頭の説明文を概要へ移した。本文の章番号（テスト docstring から `§3 P-04` 等で参照）は変えていない |
| 2.2 | 2026-09-26 | 現在の Embedding の記述を `gemini-embedding-001` から `gemini-embedding-2` へ是正（2026-09-26 に変更。定義は `config.py::ModelConfig.EMBEDDING_MODEL` の 1 箇所） |
| 2.3 | 2026-09-26 | Embedding を `gemini-embedding-001` に戻したのに追随（2026-09-26。同日に一度 `gemini-embedding-2` へ変えたが、既存の Qdrant コレクションと grace_v2_local（同じ Qdrant を共用）をそのまま使うため戻した。定義は `config.py::ModelConfig.EMBEDDING_MODEL`） |
| 2.4 | 2026-09-29 | P-04 の緩和で足す候補を、首位スコアから 0.10 以内に限った（2026-09-29）。首位が強いときに低関連の文書が混ざるのを防ぐ。あわせて、回答生成後の最終評価・Groundedness 検証の先行実行（ステップ確信度の評価と重ねる）を追記 |
| 2.5 | 2026-10-08 | 軽量モデルを Haiku 4.5（`claude-haiku-4-5` / `claude-haiku-4-5-20251001`）から Claude Haiku 5.5（`claude-haiku-5-5`）へ変更したのに追随（2026-10-08） |
| 2.6 | 2026-10-08 | 現在の既定 LLM の記述を `claude-sonnet-5` から実装（`config.py::ModelConfig.DEFAULT_MODEL` / `config/grace_config.yml` の `llm.model`）どおり `claude-sonnet-5-5` へ是正（技術スタック・モデル階層の yml 例・§8.5）（2026-10-08） |
| 2.7 | 2026-10-10 | Legacy ReAct 経路（`services/agent_service.py`・`agent_parallel_search.py`・`agent_cache.py`・`executor._execute_legacy_agent_step`・`run_legacy_agent` アクション）を 2026-10-10 に削除したのに追随 |
| 2.8 | 2026-10-10 | テストの所在を `backend/tests/` からリポジトリ直下の `tests/` へ移したのに追随（パス・コマンド・import の表記） |
| 2.9 | 2026-10-11 | backend のモジュール文書を移したのに追随（パスの付け替え） |
| 2.10 | 2026-10-12 | backend/docs/ の横断文書の廃止（2026-10-12）に追随し、参照先を backend/app/docs/README_app.md・backend/app/api/docs/README_api.md・backend/app/core/docs/core_process_flow.md などへ付け替えた |
| 2.11 | 2026-10-13 | 削除した文書（celery_quick_start・doc_modernization_todo）への参照を付け替え |
| 2.12 | 2026-10-13 | 種別 C（改善候補 TODO）へ縮小。実装済みレバー（§3）・クラウド LLM のレバー（§5）・Review（§6）・検証方法（§8）を表に要約（全文は git 履歴の v2.11）。削除した横断文書への参照を付け替え |
| 2.13 | 2026-10-30 | M-5 の実装を `question_refiner.refine_question` に付け替えた（`gates.create_question_analyzer` は削除済み）。0-(A) の LLM は毎回 1 回呼ぶことを注記 |
| 2.14 | 2026-12-17 | P-03b（コレクション横断ランキング）を実装済みにした |
| 2.15 | 2026-12-19 | §5 に M-7（検索を Claude に決めさせる）を追加 |
| 2.16 | 2026-12-21 | P-05（リランカー）を測ったうえで見送りにした（検索だけの評価で 68 問中 66 問が 1 位・68 問が 5 位以内）。P-09（業界のナレッジが無いとき業界の外を探さず警告）と P-11（動的閾値の削除）を実装済みにした |
| 2.17 | 2026-12-23 | P-07（回答ゲートのしきい値）を、評価の記録 308 回で調べて見送りにした（値を変えても判定が 1 件も変わらない）。見直す条件を追記。§8 の「足切り」の行が、検索の足切りを P-07 と書いていたのを直した |
| 2.18 | 2026-12-24 | P-10（本文 1000 字切り詰め）を調べて見送りにした（全 3,618 件と Web 検索の結果に、切り詰めの対象が無い）。見直す条件を追記 |
| 2.19 | 2026-12-24 | P-10 の「見直す時期」から TODO 2.19 への参照を外した（登録を止める形で対応したため） |
| 2.20 | 2026-12-24 | P-02（RRF / コサインの閾値体系）を調べて見送りにした（hybrid 検索は一度も動いていない）。「ハイブリッド検索でも 0.80 台」という誤りを訂正し、見直す時期を追記。M-8（使われない sparse ベクトルの計算を省く）を追加 |
| 2.21 | 2026-12-24 | M-8（使われない sparse ベクトルの計算を省く）を実装済みにした |
