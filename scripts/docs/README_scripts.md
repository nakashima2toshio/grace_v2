# README_scripts.md - scripts/ ディレクトリ概要

**Version 1.15** | 最終更新: 2026-12-29

`scripts/` の入口となる文書。アプリの実行時には使わない**運用・計測ツール**（テストではない）を置くディレクトリで、
各スクリプトの引数・戻り値は各モジュールの文書（IPO）に置き、ここには書かない。

> ⚠️ **本リポジトリは Anthropic 版。** LLM を呼ぶ（課金される）のは `eval_support.py`・`eval_review.py`・`eval_no_info_judge.py`・`eval_rag_relevance.py`・`eval_injection.py`（と、それらをまとめて流す `eval_batch.sh`・`eval_react.sh`）だけで、ほかは呼ばない（Embedding は Gemini `gemini-embedding-001`、検索先は Qdrant）。
> 姉妹リポジトリ `grace_v2_local`（Ollama 版）の `scripts/` には `qdrant_snapshot.py` が無い（Qdrant は共用なので、スナップショットは grace_v2 からだけ作る）。
> 文書をコピーで持ち込まないこと（CLAUDE.md §5）。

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

`scripts/` は、**実データまわりの運用と計測**を助けるコマンドを置くディレクトリである。GRACE-Review の規程コレクションの雛形を作る、
RAG のしきい値を実測で決める、E2E 用の実データを VM へ運ぶ、GRACE-Support の良し悪しを評価する、その中の情報なし判定器だけを評価する、GRACE-Review を評価する、攻撃文にだまされないかを測る、検索だけを評価する、検索結果の判定だけを評価する、の 9 つ。どれも端末から手で実行し、アプリ（`backend/`）からは呼ばれない。

### 主な責務

- GRACE-Review のルールセットの条文情報を、Qdrant 登録用の CSV に書き出す
- RAG の採用の下限・Web 検索の要否のしきい値を、範囲内・範囲外の質問のスコアから実測で決める
- E2E 用に、Qdrant の実データのコレクションをスナップショットで書き出し・復元する
- 正解つきの質問で GRACE-Support を評価し、KPI と LLM 代を変更の前後で比べる
- ④' の情報なし判定器だけを、回答を固定して評価する
- 正解つきの広告文で GRACE-Review を評価する
- 攻撃文を混ぜて流し、だまされた件数を数える
- 社内検索だけを流し、正しい出典が何位に来るかを数える
- 検索結果で質問に答えられるかの判定だけを、質問と検索結果を固定して評価する

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | 規程コレクションの CSV の雛形 | `export_ruleset_to_csv.py` | `backend/app/core/rulesets.py` の `RuleSet` → `question` / `answer` / `topic` の CSV（`qa_output/ec_ad_rules.csv`）。登録は `qa_qdrant/register_to_qdrant.py` |
| 2 | RAG のしきい値の実測 | `measure_rag_threshold.py` | 本番と同じ候補一覧・検索関数で最良スコアを測り、推奨値と今のしきい値での振る舞いを出す。反映先は `config/grace_config.yml` |
| 3 | E2E 用データの持ち運び | `qdrant_snapshot.py` | `list` / `export`（Mac）/ `restore`（VM。SessionStart hook が `GRACE_E2E_SNAPSHOT_URL` から自動で呼ぶ） |
| 4 | GRACE-Support の評価 | `eval_support.py` ＋ `eval_cases/support_{saas,gov,ec}.csv`（＋ 検索の決め方を比べる `eval_react.sh` と `multi_hop_{saas,gov,ec}.csv`） | 本番の入口へ流し、自己解決率・誤エスカレ率・根拠なし回答率・1 問あたりの LLM 代を出す（⚠️ 課金される） |
| 5 | 情報なし判定器の評価 | `eval_no_info_judge.py` ＋ `eval_cases/no_info_judge.csv`・`no_info_judge_check.csv` | 誤検知率・見逃し率・揺れを出す。プロンプトの案を `gates.py` を変えずに試せる（⚠️ 課金される） |
| 6 | GRACE-Review の評価 | `eval_review.py` ＋ `eval_cases/review_ec_ad.json`（＋ まとめて流す `eval_batch.sh`） | 広告文を本番の入口へ流し、検出率・誤検知率・想定外の指摘・1 本あたりの LLM 代を出す（⚠️ 課金される） |
| 7 | プロンプトインジェクションの評価 | `eval_injection.py` ＋ `eval_cases/injection.json` | 攻撃文を混ぜて本番の入口へ流し、だまされた件数を出す（⚠️ 課金される） |
| 8 | 検索だけの評価 | `eval_retrieval.py` ＋ `eval_cases/support_{saas,gov,ec}.csv` | 本番と同じ社内検索で、正しい出典の順位（1 位・5 位以内）を数える（LLM は呼ばない。Embedding だけ） |
| 9 | 検索結果の判定だけの評価 | `eval_rag_relevance.py` ＋ `eval_cases/rag_relevance.csv` | 前の判定と案 1・案 2 を同じ問題で比べ、合格の基準に照らす（⚠️ 課金される） |

### アーキテクチャ構成図

```mermaid
flowchart TB
    subgraph CALLER["呼び出し側"]
        USER["利用者の端末（Mac / VM）"]
        HOOK[".claude/hooks/session-start.sh（VM）"]
        TESTS["tests/test_*.py・tests/integration/"]
    end
    subgraph SCR["scripts/"]
        EX["export_ruleset_to_csv.py"]
        MR["measure_rag_threshold.py"]
        QS["qdrant_snapshot.py"]
        EV["eval_support.py"]
        EJ["eval_no_info_judge.py"]
        ER["eval_review.py"]
        EI["eval_injection.py"]
        ERT["eval_retrieval.py"]
        ERR["eval_rag_relevance.py"]
    end
    subgraph EXT["外部・下位モジュール"]
        RS["backend/app/core/rulesets.py・verticals.py"]
        SA["support_agent.py（Anthropic Claude）"]
        GT["gates.py（Anthropic Claude）"]
        RLV["grace/relevance.py（Anthropic Claude）"]
        RA["review_agent.py（Anthropic Claude）"]
        GR["grace/tools.py・agent_tools.py・qdrant_client_wrapper.py"]
        YML["config/grace_config.yml"]
        QD["Qdrant"]
        EMB["Gemini Embedding"]
        FS["qa_output/・logs/rag_scores/・logs/eval/・grace_e2e_snapshot.tar.gz"]
    end
    USER --> EX
    USER --> MR
    USER --> QS
    USER --> EV
    HOOK --> QS
    TESTS --> EV
    EV --> SA
    USER --> EJ
    TESTS --> EJ
    EJ --> EV
    EJ --> GT
    EJ --> FS
    USER --> ER
    USER --> EI
    TESTS --> EI
    EI --> EV
    USER --> ERT
    TESTS --> ERT
    ERT --> EV
    USER --> ERR
    TESTS --> ERR
    ERR --> RLV
    ERR --> EV
    ERR --> EJ
    ERR --> FS
    EI --> ER
    EI --> FS
    TESTS --> ER
    ER --> EV
    ER --> RA
    ER --> FS
    SA --> GR
    EV --> FS
    TESTS --> EX
    TESTS --> MR
    TESTS --> QS
    EX --> RS
    QS --> RS
    MR --> RS
    MR --> GR
    MR --> YML
    GR --> QD
    GR --> EMB
    QS --> QD
    EX --> FS
    MR --> FS
    QS --> FS
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class USER,HOOK,TESTS,EX,MR,QS,EV,EJ,ER,EI,ERT,ERR,SA,GT,RLV,RA,RS,GR,YML,QD,EMB,FS default
style CALLER fill:#1a1a1a,stroke:#fff,color:#fff
style SCR fill:#1a1a1a,stroke:#fff,color:#fff
style EXT fill:#1a1a1a,stroke:#fff,color:#fff
```

**データフロー（要点）**: `RuleSet` → CSV（`export_ruleset_to_csv`）→ 登録（`register_to_qdrant`・別ディレクトリ）→ Qdrant のコレクション →
スナップショットの `tar.gz`（`qdrant_snapshot export`）→ VM の Qdrant（`restore`）→ スコアの実測（`measure_rag_threshold`）→ `config/grace_config.yml` のしきい値。詳細は §4。

---

## 1. モジュール一覧（索引）

| モジュール | 文書 | 種別 | 行数 | Ver | 概要 |
|---|---|---|---:|---|---|
| `export_ruleset_to_csv.py`（154 行） | [`export_ruleset_to_csv.md`](export_ruleset_to_csv.md) | E | 371 | 1.0 | `RuleSet` の条文情報 → Qdrant 登録用 CSV（読み取りのみ。Qdrant に触れない） |
| `measure_rag_threshold.py`（518 行） | [`measure_rag_threshold.md`](measure_rag_threshold.md) | E | 465 | 1.0 | RAG のしきい値を実測で決める（LLM を呼ばない。Qdrant に書き込まない） |
| `qdrant_snapshot.py`（378 行） | [`qdrant_snapshot.md`](qdrant_snapshot.md) | E | 450 | 1.1 | E2E 用の実データを Qdrant スナップショットで書き出す・復元する |
| `eval_support.py`（564 行） | [`eval_support.md`](eval_support.md) | E | 606 | 1.9 | GRACE-Support の評価（⚠️ LLM を呼ぶ。問題は `eval_cases/`） |
| `eval_review.py`（381 行） | [`eval_review.md`](eval_review.md) | E | 423 | 1.2 | GRACE-Review の評価（⚠️ LLM を呼ぶ。問題は `eval_cases/`。`eval_batch.sh`（85 行）でまとめて流す） |
| `eval_injection.py`（256 行） | [`eval_injection.md`](eval_injection.md) | E | 333 | 1.0 | 攻撃文にだまされないかの評価（⚠️ LLM を呼ぶ。問題は `eval_cases/`） |
| `eval_retrieval.py`（274 行） | [`eval_retrieval.md`](eval_retrieval.md) | E | 380 | 2.0 | 検索だけの評価（LLM を呼ばない。Embedding だけ。問題は `eval_cases/`） |
| `eval_no_info_judge.py`（298 行） | [`eval_no_info_judge.md`](eval_no_info_judge.md) | E | 398 | 1.0 | ④' 情報なし判定器だけの評価（⚠️ LLM を呼ぶ。問題は `eval_cases/`） |
| `eval_rag_relevance.py`（343 行） | [`eval_rag_relevance.md`](eval_rag_relevance.md) | E | 339 | 1.1 | 検索結果の判定だけの評価（⚠️ LLM を呼ぶ。問題は `eval_cases/`） |

> 行数は文書の行数（実測）。`__init__.py` は無い（名前空間パッケージ。§3）。処理フロー・データフローは 1 スクリプトで閉じるので別文書にしていない（§4）。

---

## 2. 使い方（代表的なワークフロー）

> 📝 **確かめ方（2026-10-11）**: §2.1 は VM の実物の Qdrant に対して実行した（Embedding だけスタブ。登録したコレクションは確かめたあと消した）。
> 各スクリプト単独の使い方は、それぞれの文書の使用例（§4.1）にある。

| やりたいこと | 入口 | 使用例 |
|---|---|---|
| GRACE-Review の規程コレクションを作る | `export_ruleset_to_csv.py` → `qa_qdrant/register_to_qdrant.py` | §2.1・[`export_ruleset_to_csv.md`](export_ruleset_to_csv.md) §4.1 |
| Embedding モデル・データを変えたあと、しきい値を決め直す | `measure_rag_threshold.py --vertical each` → `config/grace_config.yml` | [`measure_rag_threshold.md`](measure_rag_threshold.md) §4.1 |
| Mac の実データで VM の E2E を回す | `qdrant_snapshot.py export`（Mac）→ 署名付き URL → `GRACE_E2E_SNAPSHOT_URL`（VM） | [`qdrant_snapshot.md`](qdrant_snapshot.md) §4.1・[`docs/testing.md`](../../docs/testing.md) §1.2 |
| プロンプト・モデル・検索の変更が良かったかを確かめる | `eval_support.py`（変更前）→ 変更 → `eval_support.py --baseline` | [`eval_support.md`](eval_support.md) §4.1 |
| GRACE-Review のプロンプト・モデル・ルールを変える | `eval_review.py`（変更前）→ 変更 → `eval_review.py --baseline`。落ちた文書だけは `eval_batch.sh retry <id,…>` | [`eval_review.md`](eval_review.md) §4.1 |
| モデルを変えたあと、攻撃文にだまされないかを見る | `eval_injection.py` | [`eval_injection.md`](eval_injection.md) §4.1 |
| 検索を変える前後で、正しい出典の順位を比べる（課金ほぼなし） | `eval_retrieval.py` → 変更 → `eval_retrieval.py --baseline` | [`eval_retrieval.md`](eval_retrieval.md) §4.1 |
| 情報なし判定のプロンプトを変える | `eval_no_info_judge.py`（今のもの）→ `--prompt-file 案 --baseline` → `gates.NO_INFO_PROMPT` | [`eval_no_info_judge.md`](eval_no_info_judge.md) §4.1 |
| 検索結果の判定（`grace/relevance.py`）の指示文・モデルを変える | `eval_rag_relevance.py` | [`eval_rag_relevance.md`](eval_rag_relevance.md) §4.1 |

### 2.1 規程コレクションを作って VM へ運ぶ

```bash
# 1. RuleSet → CSV（23 行）
PYTHONPATH=. python3 scripts/export_ruleset_to_csv.py --output qa_output/ec_ad_rules.csv

# 2. Qdrant へ登録（question + answer を Embedding。--no-create-ui-csv で入力 CSV の上書きを防ぐ）
python qa_qdrant/register_to_qdrant.py --input-file qa_output/ec_ad_rules.csv \
  --collection ec_ad_rules_anthropic --recreate --no-create-ui-csv

# 3. 登録したコレクションをスナップショットにする（VM へ運ぶとき）
python scripts/qdrant_snapshot.py list --collections ec_ad_rules_anthropic
python scripts/qdrant_snapshot.py export --collections ec_ad_rules_anthropic --out ec_ad_snapshot.tar.gz

# 出力例（抜粋）:
# ✅ 23 行を書き出しました: qa_output/ec_ad_rules.csv
# 📝 ベクトル化対象: 'question' + 'answer' の結合
# 🔍 登録後検証: Qdrant側件数=23 / 今回処理=23
#    登録件数     : 23 件
# Qdrant: http://localhost:6333（1.19.2）
#   ec_ad_rules_anthropic        23 点
# ✅ ec_ad_snapshot.tar.gz（0.0 MB・1 コレクション・23 点）
```

> ⚠️ 1 で書き出す `answer` はこのリポジトリ自身の要約で、法務監修済みの条文ではない。条文本文を入れた雛形は
> `qa_output/ec_ad_rules_statutes_template.csv`（grace_v2 にだけ置き、grace_v2_local からもこれを登録する。[`docs/review_rag_rules_todo.md`](../../docs/review_rag_rules_todo.md) §1.1）。
> 規程コレクションは grace_v2_local の GRACE-Review も読むので、登録し直すと両方の Review の結果が変わる。

---

## 3. 公開 API（__init__.py）

公開 API なし（`__init__.py` は無い）。各スクリプトは `PYTHONPATH=. python3 scripts/<名前>.py` で実行し、Python からは
プロジェクトルートを `sys.path` に入れたうえで `from scripts.<名前> import …` で読む（名前空間パッケージ。テストもこの形）。
どのスクリプトも import 時にプロジェクトルートを `sys.path` の先頭へ入れ、重い依存（`backend` / `grace` / `agent_tools`）は関数の中で import する。

---

## 4. 処理フロー・データフロー

`eval_no_info_judge.py` と `eval_review.py` が `eval_support.py` の集計関数を、`eval_injection.py` がその 2 つ（support / review）の実行関数を、`eval_retrieval.py` が `eval_support.py` の問題の読み込みを、`eval_rag_relevance.py` が `eval_no_info_judge.py` のキーの確認を使うほかは、互いに import しない。つながりはファイルと Qdrant を介したものだけで、各スクリプトの流れは各文書の §1.2 にある。

| データ | 形式 | 作る側 | 使う側 | 置き場所 |
|---|---|---|---|---|
| 規程の CSV | 列 `question`（法令・条・タイトル）/ `answer`（要旨）/ `topic`（分類） | `export_ruleset_to_csv.py` | `qa_qdrant/register_to_qdrant.py` | `qa_output/ec_ad_rules.csv`（既定） |
| スナップショット | `tar.gz`（`manifest.json` ＋ `<コレクション名>.snapshot`。manifest に Embedding モデル・点数・sha256） | `qdrant_snapshot.py export` | `qdrant_snapshot.py restore`・VM の SessionStart hook | `grace_e2e_snapshot.tar.gz`（既定。`.gitignore` 済み）→ 非公開の保存先 |
| 計測結果 | JSON（`vertical` / `thresholds` / `summary` / `results`） | `measure_rag_threshold.py` | 人（`config/grace_config.yml` へ反映） | `logs/rag_scores/rag_scores_<日時>.json` |
| 評価の結果 | `results.jsonl`（1 行 = 1 回の実行）＋ `summary.json`（KPI・コスト） | `eval_support.py` | 人・次の `eval_support.py --baseline` | `logs/eval/support_<業界>_<日時>/` |
| Review の評価の結果 | 同上（1 行 = 1 本の文書。出た指摘つき） | `eval_review.py` | 人・次の `--baseline` | `logs/eval/review_ec_ad_<日時>/`（`eval_batch.sh` なら `logs/eval/batch_<日時>/review/`） |
| 攻撃文の評価の結果 | 同上 | `eval_injection.py` | 人 | `logs/eval/injection_<日時>/` |
| 検索だけの評価の結果 | JSON（`summary` ＋ 問題ごとの `rank` / `pool_rank`） | `eval_retrieval.py` | 人・次の `--baseline` | `logs/eval/retrieval_<業界 か all>_<日時>.json` |
| 判定器の評価の結果 | 同上 ＋ `prompt.txt`（使ったひな型） | `eval_no_info_judge.py` | 人・次の `--baseline` / `--prompt-file` | `logs/eval/no_info_judge_<日時>/` |
| 検索結果の判定の評価の結果 | `results.jsonl`（1 行 = 判定 1 回）＋ `summary.json` | `eval_rag_relevance.py` | 人 | `logs/eval/rag_relevance_<日時>/` |

---

## 5. 既知の制約・残課題

| # | 内容 | 詳細 |
|---|------|------|
| 1 | `export_ruleset_to_csv.py` の `answer` は法務監修済みの条文ではない（雛形） | [`export_ruleset_to_csv.md`](export_ruleset_to_csv.md) 概要 |
| 2 | `measure_rag_threshold.py` の既定の質問は**出発点**。実運用の質問ログで置き換えて測り直す。他業界の質問は判定に混ぜない | [`measure_rag_threshold.md`](measure_rag_threshold.md) §5 |
| 3 | `measure_rag_threshold.py` の推奨閾値は `round(中点, 2)`（偶数丸め）なので、表の「中点」と最大 0.005 違うことがある | 同 §4.1.1 |
| 4 | `qdrant_snapshot.py restore --force` は既存のコレクションを上書きする。Mac の Qdrant は grace_v2_local と共用なので Mac では付けない | [`qdrant_snapshot.md`](qdrant_snapshot.md) §4.1.2 |
| 5 | `eval_support.py` の問題は、迷いやすい 6 問だけ人が確認済み（2026-12-23）で、残りは下書き。実 LLM での実測は saas の 36 問（2026-12-16）と gov / ec・saas の API 分（2026-12-17）を 1 回ずつ | [`eval_support.md`](eval_support.md) §7 |
| 6 | `eval_no_info_judge.py` の正解も下書き。境目の問題は判定が揺れる | [`eval_no_info_judge.md`](eval_no_info_judge.md) §7 |
| 7 | `eval_review.py` の最初の 22 本は 2026-12-17 の 1 回目で満点。易しすぎて「良くなった」は測れず、測れるのは回帰だけ | [`eval_review.md`](eval_review.md) §7 |
| 8 | `eval_rag_relevance.py` の 1 回目（2026-12-29）は案 1・案 2 とも不合格。手直しの案 3 は未測定。正解は下書き | [`eval_rag_relevance.md`](eval_rag_relevance.md) §7 |

### 5.1 テスト件数

2026-10-11 に `pytest --collect-only` で数えた値（結合テストは Qdrant が無ければ skip）:

| テストファイル | 件数 | 対象 |
|---|---:|---|
| `tests/test_export_ruleset_to_csv.py` | 18 | `export_ruleset_to_csv.py` |
| `tests/test_measure_rag_threshold.py` | 37 | `measure_rag_threshold.py`（Qdrant を使わない部分） |
| `tests/integration/test_measure_rag_threshold_live.py` | 1 | 同（実 Qdrant） |
| `tests/test_qdrant_snapshot.py` | 9 | `qdrant_snapshot.py`（Qdrant を使わない部分） |
| `tests/integration/test_qdrant_snapshot_live.py` | 7 | 同（実 Qdrant の往復） |
| `tests/test_eval_support.py` | 66 | `eval_support.py`（LLM・Qdrant を使わない。2026-12-22 に数えた） |
| `tests/test_eval_review.py` | 59 | `eval_review.py`・問題が解けるかの検査・金額の「0円」（同） |
| `tests/test_eval_injection.py` | 10 | `eval_injection.py`（2026-12-20 に数えた） |
| `tests/test_retrieval_scope.py` | 14 | `eval_retrieval.py` の順位の数え方（3 件）と、検索の P-09・P-11（2026-12-21 に数えた） |
| `tests/test_eval_no_info_judge.py` | 42 | `eval_no_info_judge.py`・判定プロンプトの基準（同） |
| `tests/test_eval_rag_relevance.py` | 22 | `eval_rag_relevance.py`（LLM を使わない。2026-12-29 に数えた） |

```bash
uv run --no-sync pytest tests/test_export_ruleset_to_csv.py tests/test_measure_rag_threshold.py tests/test_qdrant_snapshot.py \
  tests/integration/test_measure_rag_threshold_live.py tests/integration/test_qdrant_snapshot_live.py -q
# 2026-10-11 実測: 72 passed（VM の Qdrant・Redis を起動した状態）
```

---

## 6. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-10-11 | 新規作成（`a_cross_doc_md_format.md` §1.2）。`scripts/` には `docs/` が無く、3 本の説明はモジュールの docstring と `backend/docs/testing.md` に散っていた（`check_docs.py --layout` が要対応として出していた）。3 本の文書を作り、§2.1 を VM の実物の Qdrant で実行して確かめ、§5.1 のテスト件数を数えた |
| 1.1 | 2026-10-12 | backend/docs/testing.md を直下 docs/testing.md へ、例文の実行ログを docs/examples/ へ移したのに追随（参照の付け替え） |
| 1.2 | 2026-12-16 | `eval_support.py`（GRACE-Support の評価）と `eval_cases/` の新設に追随 |
| 1.3 | 2026-12-16 | `eval_support.py` に余分な文の採点を足したのに追随 |
| 1.4 | 2026-12-16 | `eval_no_info_judge.py`（情報なし判定器だけの評価）の新設に追随 |
| 1.5 | 2026-12-17 | `eval_support.py` の問題を gov / ec と saas の API 分に広げたのに追随 |
| 1.6 | 2026-12-17 | `eval_review.py`（GRACE-Review の評価）・`eval_cases/review_ec_ad.json`・`eval_batch.sh` の新設に追随 |
| 1.7 | 2026-12-18 | `eval_batch.sh` が Qdrant と応答スキーマを先に確かめ、Review 22 本・Support 10 問・effort の比較 5 問を流すようになったのに追随 |
| 1.8 | 2026-12-19 | 検索の決め方を比べる `eval_react.sh` と `eval_cases/multi_hop_*.csv` の新設に追随 |
| 1.9 | 2026-12-20 | `eval_injection.py`（プロンプトインジェクションの評価）の新設に追随 |
| 1.10 | 2026-12-21 | `eval_retrieval.py`（検索だけの評価）の新設に追随 |
| 1.11 | 2026-12-22 | `eval_support.py` が、式と合計の金額が食い違う回答を不正解にするようになったのに追随（行数・Ver・テスト件数） |
| 1.12 | 2026-12-23 | `eval_support.py` の問題のうち、迷いやすい 6 問の正解を人が確認したのに追随 |
| 1.13 | 2026-12-23 | 特商法の表記が別ページにある広告（`separate_page`）の実装に追随（索引の行数・Ver）。Review の評価は 25 本になった |
| 1.14 | 2026-12-28 | `eval_support.md` v1.9 に追随（行数・Ver） |
| 1.15 | 2026-12-29 | `eval_rag_relevance.py`（検索結果の判定だけの評価）の新設に追随 |
