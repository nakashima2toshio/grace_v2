# backend テストの地図 ドキュメント

**Version 2.43** | 最終更新: 2026-12-29

---

## 目次

- [概要](#概要)
- [1. 実行方法](#1-実行方法)
  - [1.1 結合テスト（実 Qdrant / Redis）](#11-結合テスト実-qdrant--redis)
  - [1.2 E2E（実 LLM・実 Embedding・実データ）](#12-e2e実-llm実-embedding実データ)
- [2. テストの地図](#2-テストの地図)
- [3. どこを触ったらどれを流すか](#3-どこを触ったらどれを流すか)
- [4. 設計方針](#4-設計方針)
- [5. CI の 4 ゲート](#5-ci-の-4-ゲート)
- [6. 変更履歴](#6-変更履歴)

---

## 概要

> **本書の位置づけ**: `tests` に何があり、**どこを触ったらどれを流すか**をまとめる。
> テストの書式（SAE 形式）は `.claude/skills/grace-agent-tests/a_test_md_format.md`、
> CI の設定は `.github/workflows/ci.yml` が正本。

> **関連ドキュメント**
> - [`README_backend_app.md` §4](../backend/app/docs/README_backend_app.md) — どのモジュールが何を担うか
> - [`README_backend_core.md` §5.2](../backend/app/core/docs/README_backend_core.md) — 共用部品を壊さないための注意
> - [`README.md` §7](../README.md) — 実行環境の準備

### 結論

- 実行は `uv run --no-sync pytest tests -q -rs`（§1）。実 API キー・Qdrant は不要
- **例外は `tests/integration/`（§1.1）**。実 Qdrant / Redis に接続し、未起動なら skip する。クラウド VM では SessionStart hook が両方を起動するので走る
- **E2E は `tests/e2e/`（§1.2）**。実 API を呼んで課金されるので `GRACE_E2E=1` のときだけ走る。実データは Mac の Qdrant からスナップショットで VM へ運ぶ（`scripts/qdrant_snapshot.py`）
- **どこを触ったらどれを流すか**は §3。共有基盤（`jobs.py` ほか）と共用部品を触ったら全体を流す
- CI の必須ゲートは 4 つ（§5）

### 対象モジュール

| # | モジュール | 関係 |
|---|---|---|
| 1 | `tests/` | テスト本体（§2 の地図） |
| 2 | `requirements-test.txt` | テスト用依存の正本（CI と共有） |
| 3 | `.github/workflows/ci.yml` | 4 ゲートの定義 |
| 4 | `tests/integration/` | 結合テスト（§1.1） |
| 5 | `.claude/hooks/session-start.sh` | クラウド VM でテスト依存を入れ、Qdrant / Redis を起動する。`GRACE_E2E_SNAPSHOT_URL` があれば実データも復元する |
| 6 | `tests/e2e/` / `requirements-e2e.txt` | E2E（§1.2）とその追加依存 |
| 7 | `scripts/qdrant_snapshot.py` | E2E 用の実データを Qdrant スナップショットで書き出す / 復元する（§1.2） |

---

## 1. 実行方法

**実 API キー・実 Qdrant は不要**（外部依存は `conftest.py` がスタブへ差し替える）。

> ⚠️ **キーが「無くてよい」だけでなく、「あっても結果が変わらない」ことを保つ。**
> `RAGSearchTool.execute` は候補コレクションが 2 つ以上あると `_embed_query_once` で
> クエリを実 Embedding API（Gemini）に 1 回だけ埋め込み、検索関数へ `precomputed_*` を渡す。
> キーが無い環境（CI）では埋め込みが失敗して `None` になるため表に出ないが、
> `GOOGLE_API_KEY` がある環境では**単体テストから実 API を呼び**、`lambda _q, col: ...` の
> ような 2 引数スタブが例外になって 0 件になる（2026-09-26 に 8 件の失敗として実測）。
> **`execute` を回すテストは `_embed_query_once` を `(None, None)` に差し替える**
> （`test_rag_adoption.py` / `test_memory_exclusion.py` / `test_collection_selection.py` の補助関数）。
> 埋め込みの再利用そのものは `test_query_vector_reuse.py` が `embed_query` を差し替えて検証している。

```bash
# 初回のみ: テスト用の依存（CI と共有する唯一の正本）
uv venv
uv pip install -r requirements-test.txt

# 実行
uv run --no-sync pytest tests -q -rs
```

> ⚠️ **`--no-sync` を付ける。** 付けないと `uv run` が `pyproject.toml` の
> `[project] dependencies`（221 行・spacy / matplotlib 等）で環境を同期し直し、
> `requirements-test.txt` で作った軽い環境が上書きされる。

> ⚠️ **`tests` が import するパッケージを足したら `requirements-test.txt` に追記する。**
> CI はこのファイルを読むので、YAML 側を直す必要は無い。

**実測（2026-12-29・Mac・Qdrant / Redis に接続しない状態）**: `1979 passed, 34 skipped`。
スキップの内訳は、結合テスト 26 件（§1.1）・E2E 7 件（§1.2）・`test_mcp_server.py` 1 件。

### 1.1 結合テスト（実 Qdrant / Redis）

`tests/integration/` だけは**スタブを使わず**、`docker-compose/docker-compose.yml` の
Qdrant（:6333）と Redis（:6379）に実際に接続する。API キーは使わない
（Embedding は固定ベクトル、LLM は固定応答の生成器へ差し替える）。

| 状況 | 挙動 |
|---|---|
| Qdrant / Redis が起動している | 走る（18 件・約 5 秒） |
| 起動していない（CI・Docker を止めた Mac） | **skip**（理由に起動コマンドを出す） |
| `GRACE_SKIP_INTEGRATION=1` | 起動していても skip |
| `-m "not integration"` | 収集から外す（`deselected`） |

```bash
# Mac: Docker Desktop で起動してから
docker compose -f docker-compose/docker-compose.yml up -d
uv run --no-sync pytest tests/integration -q -rs

# クラウド VM（Claude Code on the web）: セッション開始時に
# .claude/hooks/session-start.sh が dockerd と compose を起動済み。そのまま流す
```

> ⚠️ **共用 Qdrant（grace_v2_local と同じもの）を壊さない。** 作るコレクションは
> `grace_it_<乱数>` だけで、テストごとに削除する。既存コレクションには触れない。
> Redis は **db 15** を使う（Celery の既定は db 0）。Mac で常駐している本物のワーカーに
> テストのタスクを拾わせないためで、Celery アプリのキャッシュ済み接続を捨てて
> **db 15 を向いたことを assert してから**投入する。

| テスト | 見ていること（スタブでは分からない点） |
|---|---|
| `test_qdrant_live.py`（12 件） | `create_or_recreate_collection` の設定（sparse・`domain` 索引・recreate）、`stable_point_id` による再登録の冪等性、`search_collection` の経路選択（dense / sparse 未設定なら hybrid を投げない / hybrid で sparse が順位を変える / 無いコレクションは `[]`）、`get_all_collections` / `QdrantDataFetcher` |
| `test_register_to_qdrant_live.py`（4 件） | `register_to_qdrant` の CSV → Qdrant 登録（重複行は **Embedding 前に**落とす・Embedding メタデータ・ファイル名の日時サフィックス除去・再登録の冪等性・batch_size=1 の先読みパイプライン・登録ベクトルで自分が 1 位） |
| `test_qdrant_snapshot_live.py`（7 件） | `scripts/qdrant_snapshot.py` の export → restore 往復（点数・ペイロードの再現、HTTP 経由、既存を上書きしない / `--force`、Embedding モデル違いと sha256 不一致の拒否、Qdrant にスナップショットを残さない） |
| `test_celery_redis_live.py`（2 件） | テスト内で本物の Celery ワーカー（solo）を立て、`submit_unified_qa_generation` → Redis → タスク → Redis → `collect_results` を往復（JSON を経た戻り値の形・usage 合算・空チャンク・完了通知・result backend への保存） |

**実効性の確認（2026-10-03）**: 本番コードを次のように壊すと、それぞれ落ちることを確かめた。

| 壊し方 | 落ちたテスト |
|---|---|
| `stable_point_id` を乱数にする | `test_upsert_twice_does_not_duplicate` / `test_reregistering_without_recreate_is_idempotent` |
| `_get_vector_config` の `has_sparse` を常に False | `test_hybrid_search_lets_sparse_change_ranking` |
| `register_to_qdrant` の重複テキスト除去を外す | `test_registers_unique_rows_with_embedding_metadata`（※ 件数だけでは検出できない。内容ベース ID で同じ点に上書きされるため。Embedding に渡った件数で見る） |
| ワーカーの usage を捨てる | `test_qa_generation_roundtrip_through_redis` |
| restore の「既存を上書きしない」/ モデル照合 / sha256 照合を外す | それぞれ `test_existing_collection_is_not_overwritten_without_force` / `test_refuses_snapshot_from_another_embedding_model` / `test_refuses_tampered_snapshot` |
| tar の名前チェックを外す | `test_qdrant_snapshot.py::TestSafeExtract::test_rejects_unexpected_members`（4 件） |

> 📝 Celery のテストは本番の `rate_limit`（`generate_qa_for_chunk` は 60/m）を**テスト中だけ**外す。
> 効いたままだと solo ワーカーで 3 タスクに約 10 秒かかる（実測）。終了時に元へ戻す。

**実測（2026-10-03・クラウド VM・サービス起動中）**: `1342 passed, 7 skipped`（うち結合 25 件。skip は
`logs/` の 1 件と E2E の 6 件）。サービス停止中は `1317 passed, 32 skipped`（結合 25 件も skip）。

### 1.2 E2E（実 LLM・実 Embedding・実データ）

`tests/e2e/` は、**本物の API と実データ**で `run_support_agent_core` /
`run_review_agent_core` を丸ごと流す。スタブを一切使わない。**課金される**ので
`GRACE_E2E=1` を付けたときだけ走り、それ以外（CI を含む）は skip する。

| ケース | 入力（画面の例文ボタンから読む） | 期待 |
|---|---|---|
| Support / gov | 住民票の写しの取り方は？ | `answer`・社内ナレッジの出典あり・根拠検証で判定できた主張 > 0・情報なし検知なし・回答に「300円」 |
| Support / saas | サービスが落ちています | エスカレーション語「落ち」で強制エスカレ → `escalate_to_human`。Web の出典が混ざらない・回答に「status.example.jp」 |
| Support / ec | 返品したい | アクションあり・社内ナレッジの出典あり・判定とアクションが一致（answer → `create_ticket` / escalate → `escalate_to_human`）・本人確認を通る・回答に「14日」 |
| Support / gov（範囲外） | 明日の東京の天気を教えてください（**画面に無い**） | `escalate`（社内ナレッジに無い答えをでっち上げない） |
| Review / 化粧品LP案 | NG 例（優良誤認・薬機法） | 指摘 ≥ 1・high ≥ 1（記録のみ: `keihyo-03` / `keihyo-04` / `yakki-02` / `yakki-04`） |
| Review / 表記漏れLP案 | NG 例（表記漏れ） | `tokusho-01`（送料の欠落）が出る（記録のみ: `policy-01`） |
| Review / 適正LP案 | OK 例 | **指摘 0 件**（過検知の回帰） |

- **文面は書き写さない。** `cases.py` が `QueryForm.tsx` / `ReviewForm.tsx` の例文を読む。
  例文が増えたり名前が変わったりして期待値とずれると、`test_e2e_cases.py`（API を呼ばないので CI で走る）が落ちる。
- アクションは必ず**ドライラン**。Web 検索は既定で使わない（`GRACE_E2E_USE_WEB=1` で使う）。
  Support の各テストは、このとき **Web を検索していない（`used_web=False`）・Web の出典が無い**ことも確かめる。
  ⚠️ 2026-10-04 の初回実行（Mac）までは、`use_web=False` が止めていたのは ⑤ Web フォールバックだけで、
  executor は RAG スコア不足時に自分で Web を検索していた（saas で無関係な URL が出典に 9 件）。
  §1.2 初版のこの一文は当時は誤りだった。同日に executor の全経路で止めるよう直した（`support_flow.md` v3.4）
- **回答の事実チェック**（`cases.SUPPORT_FACTS`）: 判定と出典だけだと、出典を付けたまま中身の薄い回答
  （「担当窓口へお問い合わせください」だけ等）を見逃す。社内ナレッジにある具体値（数値・固有名）が回答に入っているかを見る。
  全角/半角・空白・桁区切りの違いは無視する（`contains_fact`）。値は Mac の実測 2 回で 2 回とも回答に入っていたもの。
- **範囲外の質問**（`cases.OUT_OF_SCOPE`）: 画面の例文は「答えがある」質問だけなので、答えが無い質問で
  でっち上げないことを 1 件だけ見る。
- **記録だけの期待値**（`cases.REVIEW_WATCH`）: Review の指摘は ③ Detect（LLM）に依るので、1 回で fail にすると揺れで赤くなる。
  出なかったものはレポートの `missing_expected` に残し、下の繰り返し実行で出現率を見る。
- 結果（回答・出典・判定・指摘・所要時間・sparse の有無・**実際のモデル名**・合否）は `logs/e2e/e2e_<日時>.json` に書き出す。
  **合否だけでなく回答の中身を人が読む**ためのもの。形は `{"repeat": N, "summary": {ケース: 集計}, "records": [1 回ごとの結果]}`。
- **揺れの計測**（`GRACE_E2E_REPEAT=N`）: 各ケースを N 回流し、`summary` にケースごとの合格率（`pass_rate`）・
  指摘の出現率（`rule_id_rate`）・事実や期待した指摘が欠けた率（`missing_rate`）・平均所要時間・失敗理由を出す。
  `record` まで届かずに例外で落ちた回も失敗 1 回として数える。課金は N 倍（まず 3 程度で）。

> ⚠️ **API が失敗してもパイプラインは例外を出さず、安全側の結果を返す**（Support はエスカレ、
> Review は全ルールを「自動判定に失敗したため要確認」で残す）。そのため素朴な期待値だと
> **キーが無効でも合格する**（2026-10-03 にダミーキーで実測: 6 件中 4 件が passed）。対策は 2 段:
>
> 1. `e2e_ready` が最初に Anthropic（`models.list`・課金なし）と Gemini Embedding を 1 回ずつ呼ぶ。
>    失敗したら全件 ERROR（実測: 6 errors・理由「Anthropic API を呼べない」）
> 2. `api_errors` が実行中の API エラーのログ（`Error code: 4xx/5xx`・`INVALID_ARGUMENT`・
>    `RAGツールエラー` など）を拾い、各テストは 1 件でもあれば fail。Review は「自動判定に失敗」の
>    指摘も fail にする（実測: 1 を外しても 6 failed）

**初回の実測（2026-10-04・Mac・実データ各 10 点前後）**: `6 passed`（87 秒）。回答・指摘の中身も
妥当だった（gov は `gov_faq.csv` を出典に groundedness 1.00、表記漏れLP案は 4 件、適正LP案は 0 件）。
ただし saas の出典に無関係な Web の URL が 9 件混ざっており、これが上の `use_web` の不具合の発見につながった。

**修正後の実測（2026-10-04・Mac）**: `6 passed`（80 秒）。saas の出典は `[社内] saas_docs.csv` だけになり、
Support 3 件とも `used_web=false`。Web を検索しなくなった分だけ短くなった。

**2026-10-05 の実測（Mac）**: 7 件（範囲外の質問を追加）すべて passed。grace_v2 は 81 秒、grace_v2_local は 718 秒。
事実チェック（`missing_facts`）・記録だけの期待値（`missing_expected`）とも欠けなし。範囲外の質問（天気）は
回答を作らずに `escalate`（社内ナレッジに該当なし）。同日の `scripts/measure_rag_scores.py`（現在は `scripts/measure_rag_threshold.py` に統合）の結果は
`config/grace_config.yml` の `reasoning_min_rag_score` のコメントに残した（しきい値 0.64 は据え置き）。

**2026-10-07 の揺れの計測（Mac・`GRACE_E2E_REPEAT=3`）**: 7 ケース × 3 回 = 21 件すべて passed（242 秒）。
records を突き合わせると、Review は 3 例文とも当たったルール・重大度・状態が 3 回同じ（変わったのは指摘文の言い回しと
一部の該当箇所）、Support は 4 ケースとも判定・出典・支持率・アクションが 3 回同じ（変わったのは回答の文面）。
中身は `docs/examples/GRACE-Review_例文3件.txt` / `GRACE-Support_例文4件.txt`（grace_v2_local の同名ファイルは Ollama での結果）。

- レポートの `model` / `light_model` は**実際に使ったモデル名**を記録する（以前は `(config llm.model)` としか残らず、
  モデルを替えた結果を比べられなかった）。
- 事前確認（`_preflight`）は `GRACE_E2E=1` とキーが揃ったときしか動かないので、`test_e2e_preflight.py`
  （API を呼ばないので CI で走る）がスタブで通しておく。grace_v2_local では事前確認が存在しない設定値を読み、
  Mac で 6 件すべてが ERROR になった（2026-10-04）。Embedding の次元違いを「キーが無効」と表示しないよう判定も分けた。

#### 走らせ方

```bash
# Mac（.env にキー・Qdrant に実データ・E2E 用の追加依存）
uv pip install -r requirements-e2e.txt
GRACE_E2E=1 uv run --no-sync pytest tests/e2e -m e2e -rs
GRACE_E2E=1 GRACE_E2E_REPEAT=3 uv run --no-sync pytest tests/e2e -m e2e -rs   # 揺れを測る（課金 3 倍）

# クラウド VM: 下の準備をしたうえで新しいセッションを開くと、hook が依存と実データを用意する
GRACE_E2E=1 uv run --no-sync pytest tests/e2e -m e2e -rs
```

#### saas の実データ（`saas_docs_anthropic`）を作り直す

saas の事実チェック「status.example.jp」は `saas_docs_anthropic` の 1 行目にある。このコレクションが無いと、強制エスカレは
通っても回答に事実が入らず落ちる（実測 2026-11-05: Mac の Qdrant から消えていて 3/3 回失敗。`saas_api_anthropic` だけでは答えられない）。
元データの雛形を `qa_output/saas_docs.csv`（10 件・架空の SaaS）に置いた。1〜4 行目は過去の実行ログ
（`docs/examples/GRACE-Support_例文4件.txt`）の回答から起こした内容、5〜10 行目は雛形として足したもの。

```bash
python qa_qdrant/register_to_qdrant.py --input-file qa_output/saas_docs.csv --collection saas_docs_anthropic --recreate
python scripts/qdrant_snapshot.py list --collections saas_docs_anthropic,saas_api_anthropic   # 件数を確かめる
```

#### クラウド VM で走らせる準備（初回だけ）

1. **Mac で実データを書き出す**（アプリが検索するコレクションを `verticals.py` / `rulesets.py` から集める）:
   ```bash
   python scripts/qdrant_snapshot.py list     # 何があるか
   python scripts/qdrant_snapshot.py export   # → grace_e2e_snapshot.tar.gz（.gitignore 済み）
   ```
2. **非公開の保存先に置き、署名付き URL を発行する。** ⚠️ **GitHub には置かない**
   （本リポジトリは public。`gov_faq.csv` などの元データはリポジトリに入っていない）。
   VM の既定のネットワーク設定から届くことを確認した保存先（2026-10-04 実測）:

   | 保存先 | VM から | 署名付き URL の作り方（例） |
   |---|---|---|
   | Google Cloud Storage | ✅ `storage.googleapis.com` | `gcloud storage cp grace_e2e_snapshot.tar.gz gs://<バケット>/` → `gcloud storage sign-url gs://<バケット>/grace_e2e_snapshot.tar.gz --duration=7d --impersonate-service-account=<SA>`（V4 署名は最長 7 日。サービスアカウントが要る） |
   | Amazon S3 | ✅ `s3.amazonaws.com` | `aws s3 cp grace_e2e_snapshot.tar.gz s3://<バケット>/` → `aws s3 presign s3://<バケット>/grace_e2e_snapshot.tar.gz --expires-in 604800`（最長 7 日） |
   | Google ドライブ / Dropbox | ❌ 届かない（`drive.google.com` / `dl.dropboxusercontent.com` が拒否される） | — |

   ⚠️ 署名付き URL には**期限がある**。切れると hook のサマリが `e2e-data:FAILED` になり、
   ログ（`/tmp/grace-session-start/restore.log`）に「期限切れの可能性」と出るので発行し直す。
3. **クラウド環境の設定**（セッション画面のクラウド環境メニュー → Edit）で環境変数を追加する:
   `ANTHROPIC_API_KEY` / `GOOGLE_API_KEY` / `GRACE_E2E_SNAPSHOT_URL`。
   キーは E2E 専用の、上限額を低くしたものを推奨。
4. 新しいセッションを開く。hook のサマリに `e2e-data:N restored` と出れば準備完了。

**VM での通し確認（2026-10-04）**: 保存先の代わりに VM 内の HTTP サーバから署名付き URL 風の URL
（`...?X-Goog-Signature=...`）で配り、hook を流した。

| 状況 | hook のサマリ |
|---|---|
| 初回（コレクション無し） | `e2e-data:2 restored,0 skipped`（点も復元された） |
| 同じコンテナで再開 | `e2e-data:restored(earlier)`（ダウンロードし直さない） |
| URL が無効（404） | `e2e-data:FAILED(...)`、ログに「ダウンロードに失敗しました（HTTP 404）。署名付き URL なら期限切れの可能性」 |
| キー未設定 | `e2e:ANTHROPIC_API_KEY-missing e2e:GOOGLE_API_KEY-missing`（E2E は理由つきで skip） |

`storage.googleapis.com` へは、VM の httpx（エージェントプロキシ経由）で公開オブジェクトを
取得できることも確かめた（206）。**実際の保存先・実キーでの通しはまだ**（キーと保存先は利用者の設定が要る）。

> ⚠️ **既定のネットワーク設定では `huggingface.co` と `duckduckgo.com` に届かない**（2026-10-03 実測）。
> - `huggingface.co`（と `cdn-lfs.huggingface.co`）: hybrid 検索の sparse モデル（SPLADE）を取得できず、
>   **dense だけで検索する**（アプリはそう倒れる作り）。Mac と結果を揃えたいなら、環境の設定の
>   Network access を Custom にして `huggingface.co` と、モデル本体の配信元（`cdn-lfs.huggingface.co` / `*.hf.co`）を
>   Allowed domains に足す（パッケージマネージャの既定リストは残す）。
>   fastembed 0.7.4 の `prithivida/Splade_PP_en_v1` は Hugging Face（`Qdrant/Splade_PP_en_v1`）からしか取得しない
>   （GCS のミラーは無い）。使えたかどうかはレポートの `sparse` に残る
> - `duckduckgo.com` ほか: Web 検索が失敗する。E2E は既定で Web を使わないので影響しない
>
> `restore` は**点が入っている既存コレクションを上書きしない**（`--force` で上書き）。
> Embedding モデルが違うスナップショットは拒否する（CLAUDE.md §3: エラーにならず検索結果だけが壊れるため）。

---

## 2. テストの地図

実測 2026-09-16: `test_*.py` が **58 ファイル**、`def test_` が **867 個**
（パラメータ化を展開した実行数が上の 978）。

### 2.1 GRACE-Review 系（18 ファイル）

**`tests` の約 1/3 が Review 系**である。共用部品を触ったら必ず流す。

| テスト | 対象 |
|---|---|
| `test_review_agent_core.py` | パイプライン S1・①〜⑦ の配線と KPI カウンタ |
| `test_review_gates.py` | しきい値による status 判定・救済・severity 調整・強制 high |
| `test_review_api.py` | submit / stream / confirm / result の応答、422 ガード |
| `test_rulesets.py` | `RuleSet` / `RuleItem` の整合（`always_check` と `keywords` の排他ほか） |
| `test_review_evidence_threshold.py` / `test_review_evidence_top_ratio.py` | ② Retrieve の根拠採用しきい値 |
| `test_review_rule_query_retrieve.py` | ② Retrieve をセグメント本文ではなくルール自身で検索する（条文が ③④ に届く・別ルールの行を根拠にしない・ルールごとに 1 回） |
| `test_review_cosmetic_lp_expected.py` | 画面のサンプル「化粧品LP案」の期待値（確実な 5 件が判定に回り残る・強制 high 3 件）、keihyo-07 を確定にしない、keihyo-08 の判定基準、修正案と文面の指示 |
| `test_review_document_context.py` | 段落単位の ③ Detect に文書の文脈（題名＋冒頭）を渡す（yakki-01 が商品の種類を判断できる）・文書全体のルールには渡さない・tokusho-01 の税込表記の判定基準 |
| `test_review_keyword_excludes.py` | 第1段の候補検出で `keyword_excludes` の一部としてだけ現れた keyword を数えない（keihyo-09 が「期間限定」に反応しない・数量限定は引き続き拾う） |
| `test_review_facts.py` | 文字列で決まる事実（`review_facts`）: 購入時の送料の有無（返品の行は数えない）・返品条件の比較（期限・条件語・返送料）と、③ の取りこぼし補完／④' の抑止の配線 |
| `test_review_separate_page.py` | 特商法の表記が別ページにある広告（`separate_page`）: OFF は今までと同じ・ON は 3 項目だけ判定しない・返品は判定し続ける・判定しなかった項目を必ず知らせる・API の往復（17 件） |
| `test_review_document_scope.py` / `test_review_document_excerpt.py` / `test_review_absence_excerpt.py` | 文書全体スコープ（`always_check`）の扱い |
| `test_review_detect_criteria_in_prompt.py` / `test_review_detect_failure_status.py` | ③ Detect のプロンプトと判定失敗時の安全側 |
| `test_review_ground_sources.py` / `test_review_undecided_groundedness.py` | ④ Ground の出典と「判定できていない」の扱い |
| `test_review_rule_subject_scope.py` / `test_review_multi_item_rules.py` / `test_review_no_duplicate_findings.py` | ルール主題の限定・重複指摘の抑止 |
| `test_review_policy_evidence.py` / `test_review_safety_claim.py` / `test_review_yakki_product_scope.py` | 個別ルールの回帰 |
| `test_export_ruleset_to_csv.py` | ルールセットの書き出し |

> 📝 **設計時の想定と実装は一致していない。** 旧 `review_spec.md` §9 は
> `test_review_segment.py` を挙げていたが、そのファイルは**存在しない**（実測 2026-09-16）。
> ① Segment の検証は `test_review_agent_core.py`（`split_segments` を直接呼ぶ）にある。

**過検知の回帰テスト**を重視している（`tests/data/` の 3 サンプル）。

| サンプル | 期待 |
|---|---|
| `ec_ad_ng_sample.txt` | 意図的に違反を仕込んだ LP（各カテゴリ 1 件以上） |
| `ec_ad_ok_sample.txt` | 適正表記の LP → **指摘 0 件**（過検知テスト） |
| `ec_ad_edge_sample.txt` | 否定文脈の「No.1」等 → **強制 high にしない**（誤検知抑止テスト） |

### 2.2 GRACE-Support 系

| テスト | 対象 |
|---|---|
| `test_support_agent_core.py` | パイプライン 0-(A)〜⑥ の配線（14 件） |
| `test_question_refiner.py` | 0-(A) `question_refiner.py`: プロンプト（試す問い合わせを例に入れない・実 LLM で見つかった書き足しを防ぐ規則）・出力の検査（前置き・主・書き写し）・`restrict_web_query`・失敗時は元の文（46 件） |
| `test_refine_pipeline.py` / `test_question_scope_and_deferred.py` | 0-(A) を 1 周に通したとき（話題の選択・拒否とタイムアウトは元の文・選択肢に無い値・保留と範囲外の区別・観点ごとの ⑤ Web 検索）と、`split_by_scope` / `deferred_main_questions`（15 件＋40 件） |
| `test_plan_for_topic.py` / `test_plan_always_searches.py` | ① 観点ごとの計画（`create_plan_for_topic`）と、計画に必ず社内検索が入ること。最新情報を求めた観点の Web 検索は社内検索が十分でも飛ばさない・ESCALATE の検索ステップで回答を捨てない（11 件＋13 件） |
| `test_react_tool_use.py` | ReAct ループ（Claude のツール呼び出し）: ツールを強制しない・会話は末尾に足すだけで思考ブロックを変えずに戻す・求められた全件に結果を返す・同じ検索や上限を超えた検索を断る・Web OFF なら渡さない・社内検索と利用者が求めた Web 検索は必ず行う・既定では使わない（20 件・LLM 不使用） |
| `test_mcp_server.py` | MCP サーバー: 公開するツールは 3 つで読み取り専用・アクションを実行しない・業界の範囲だけを検索する・Qdrant 停止／鍵なし／未登録／長すぎる入力はコアを呼ばずに止まる・検索や LLM の失敗を「0 件」「有人へ」と取り違えない・費用の合計の上限・子プロセスでの stdio 接続・標準出力へ `print` しない（37 件・LLM 不使用。`mcp` が無い環境では飛ばす。CI では必ず流す） |
| `test_untrusted.py` | AI への命令のような文の検知（`grace/untrusted.py`）: 攻撃の例文に反応し、リポジトリの文章には反応しない・Web の結果は除く・登録した文書なら有人へ・広告文なら警告だけ・質問文は調べない・API の型に載る（37 件・LLM 不使用） |
| `test_retrieval_scope.py` | 業界のコレクションが Qdrant に無いとき業界の外を探さず警告する（P-09。結果・MCP まで届く）・1 位が 0.98 以上でも 2 位以下を捨てない（P-11）・上位 5 件に切る前の候補 `last_candidates`・`scripts/eval_retrieval.py` の順位の数え方（14 件・LLM 不使用） |
| `test_eval_injection.py` | `scripts/eval_injection.py`（プロンプトインジェクションの評価）の採点・攻撃文の混ぜ方・差し替えを元へ戻すこと（10 件・LLM 不使用） |
| `test_web_search_reasons.py` / `test_web_rank_score_override.py` / `test_reasoning_web_and_duplicate_sources.py` | executor が Web 検索した理由を記録し画面に出す・リプランの代替で失敗を残す（9 件）／Web の順位スコアで LLM の確信度を上書きしない（3 件）／reasoning のプロンプトで Web のスコアを「信頼度」と書かない・同じ参照情報を重複させない（5 件） |
| `test_keyword_gates_use_original_text.py` | ④ 強制エスカレ・⑥ アクションの語を、0-(A) が書き直した質問文ではなく原文で照合する（言い換えで語が消える／言い換えにだけ語が入る。3 件） |
| `test_contradiction_marks_unconfirmed.py` | ④ 回答ゲート: 支持率が `notify_th` 以上でも、③ で矛盾と判定された主張があれば未確認の注記（`warning=True`）を付ける。escalate への倒し方は変えない（5 件） |
| `test_final_evaluation_recovery.py` | ② の後の最終回答の評価（`LLMSelfEvaluator.evaluate_final`）: JSON の末尾が壊れていても（reason の後ろが `","}`）、2 つのスコアが読めれば使う。範囲外は丸め、スコアが欠ければこれまでどおり失敗（9 件） |
| `test_answer_amount_conflicts.py` | 回答の合計金額の書き間違い: 式と合計の食い違いを見つける（実際に出た誤答と、正しい回答を誤って引っかけないこと）・`ReasoningTool` が 1 回だけ書き直させる・構成ルール 2 で式を先に書かせる |
| `test_eval_support.py` | `scripts/eval_support.py`（評価）の採点・集計・失敗の扱い。満点になる回答役と 0 点になる回答役で採点の両端を確かめ、問題（saas / gov / ec）の正解が元データ（`qa_output/` の CSV）にあることも見る。2 件以上のナレッジが要る 10 問（`multi_hop_*.csv`）も同じ（64 件・LLM 不使用） |
| `test_eval_review.py` | `scripts/eval_review.py`（GRACE-Review の評価）の採点・集計・失敗の扱い。全部当てる・何も出さない・余計に出す検査役で採点の両端を確かめ、問題が解けるか（検出語が文書にあるか）と、金額の末尾の「0円」を無料表示と数えないことも見る（55 件・LLM 不使用） |
| `test_relevance.py` / `test_eval_rag_relevance.py` | 検索結果の判定（`grace/relevance.py`）: 根拠を可否より先に書かせる・結論は `satisfied` だけで決める・読めない返事と API エラーは「判定できなかった」・評価で要ると分かった基準（27 件）／その評価 `scripts/eval_rag_relevance.py` の採点・合否・問題の分け方（18 件。LLM 不使用） |
| `test_eval_no_info_judge.py` | `scripts/eval_no_info_judge.py`（④' 判定器だけの評価）の採点・ひな型の検査と、判定プロンプトの基準。評価問題の話題が判定例に入っていないことも見る（42 件・LLM 不使用） |
| `test_no_info_judge.py` / `test_no_info_prediction.py` | ④' 情報なし回答検知 |
| `test_vertical_scope.py` | 業界プロファイルによる検索スコープ限定 |
| `test_policy_claims.py` / `test_source_attribution.py` / `test_rag_adoption.py` | 出典・根拠の扱い |
| `test_web_search_toggle.py` | `use_web=False`（内部 RAG のみ）で executor の 5 経路（動的挿入・計画済み・並列プリフェッチ・fallback・ReAct）すべてが Web を検索しない。`ask_user` も差し込まず、検索結果の判定（LLM）も呼ばない。Web 許可時も、採用した RAG 結果（0.64 以上）では無条件に Web を検索しない（`rag_sufficient_score` ≤ `reasoning_min_rag_score` の不変条件） |
| `test_missing_collection_not_searched.py` | RAG 検索の名指し（実行メモリ・LLM 計画が書いたコレクション名）のうち、Qdrant に無い・次元違い・空のものを外し、検索しに行かない（消えたコレクションで毎回 `RAGツールエラー` が出ていた。`restrict_to_collection` の指定は外さない。4 件） |
| `test_planner_memory_scope.py` / `test_memory_exclusion.py` | 計画の rag_search に付くコレクション: 実行メモリはキーワードが重ならない質問に何も推さない（全体集計へ倒れない）・ひらがな区切りのキーワード抽出・LLM 計画のプロンプトに出す一覧は検索時と同じ（除外対象・次元違いを出さない）・除外対象は飛ばして次点。LLM 計画の `created_at` 補完と `timeout_seconds` の設定値への統一（17 件＋既存） |
| `test_uncited_web_citations.py` | 回答本文で引用していない Web 出典を表示から外す（社内だけ引用 → Web を外す／URL を引用 → それだけ残す／どちらも引用なし → 外さない／タイトルが途中で切れた URL でも括弧内の本物で照合する） |

### 2.3 共有基盤・API・データ準備

| テスト | 対象 |
|---|---|
| `test_jobs_generic.py` | **ジョブ基盤の汎用化（Support の既存挙動が変わらないことの回帰・18 件）** |
| `test_usage_tracker.py` | LLM 使用量の計測（`grace/usage.py`）: 単価不明・再試行・失敗・別スレッドの分の記録、並行するジョブの分離、両コアの結果の `usage`、費用の上限（送らずに止める・Support は有人へ・Review は打ち切り）（38 件） |
| `test_structured_cache_effort.py` | `grace/llm_compat.py` の送り方: 応答スキーマ 5 種は全項目が必須（省略されて「違反なし」にならない）、キャッシュする指示文が全ルールで同じ、Review ③ の先頭 1 件だけ先に送る、effort の既定と上書き |
| `test_intervention_bridge.py` | HITL 承認の橋渡し（タイムアウト＝実行しない） |
| `test_job_store.py` | ジョブと承認待ちの保存・再開（`backend/app/core/job_store.py`）: 再起動しても結果が読める・実行中は中断・⑥ の承認待ちは再起動をまたいで 1 回だけ実行・拒否と期限切れは実行しない・`identity` を保存しない・50 件・保存できないときはメモリだけ・完了は保存し終えてから知らせる（18 件。テストの保存先は `conftest.py` が一時ファイルにする） |
| `test_dry_run_skips_confirmation.py` | dry-run（副作用なし）では承認を求めない・副作用のあるバックエンドと属性の無いバックエンドは承認を経由する（2026-10-14 に grace_v2_local から移植） |
| `test_job_logs.py` | ログ転送（スレッド絞り込み・level の参照カウント） |
| `test_done_event_timing.py` | `done` 番兵の `ts` / `started_at` |
| `test_api.py` | Support API の応答 |
| `test_data_jobs.py` / `test_data_pipeline.py` / `test_chunking_abort.py` / `test_chunking_fallback_and_resume.py` / `test_collection_selection.py` | データ準備 4 ジョブ（チャンク化は、LLM が失敗したブロックの原文を残すこと・再開時の入力と設定の照合・CLI の終了コードまで） |
| `test_config_isolation.py` / `test_config_file_and_memory.py` / `test_scope_and_models.py` / `test_model_table_coverage.py` | 設定・モデル解決 |
| `test_celery_worker_init.py` | Celery ワーカー起動時の初期化（`configure_worker_process`）と `python celery_config.py`（`__main__`）が ERROR を出さず、タスクが実際に使う `qa_generation.smart_qa_generator` を確かめる（削除済みの `qa_generation.generation` を見ていた回帰） |
| `test_qa_generation_core.py` | **Q/A 生成の中核**（`QAPipeline.run()` / `SmartQAGenerator.process_chunk()` / `analyze_coverage()`）を偽 LLM・偽 Embedding で直接実行する。`test_data_jobs.py` は `run_qa_generation_sync` をスタブにするので、パイプライン本体はここでしか走らない |
| `test_register_requires_qa_columns.py` | 登録（`qa_qdrant/register_to_qdrant.py`）: `question` / `answer` の列が無い CSV を、Qdrant・Embedding に触る前に止める（6 件） |
| `integration/test_*_live.py`（4 ファイル） | **実 Qdrant / Redis の結合テスト**（§1.1。未起動なら skip） |
| `test_qdrant_snapshot.py` | `scripts/qdrant_snapshot.py` の Qdrant を使わない部分（対象コレクションの集め方・tar の検査・CLI） |
| `test_measure_rag_threshold.py` / `integration/test_measure_rag_threshold_live.py` | `scripts/measure_rag_threshold.py`（RAG のしきい値の実測・LLM 不使用）の判定（分離可否・推奨値・今のしきい値での帯。**他業界の質問は判定に混ぜず参考として別に数える**）と業界ごとの集計・質問の組み立て／実 Qdrant で全コレクション中の最良スコアを拾えるか。grace_v2_local と同じ内容 |
| `e2e/test_*_e2e.py`（2 ファイル） / `e2e/test_e2e_cases.py` / `e2e/test_e2e_preflight.py` | **E2E**（§1.2。`GRACE_E2E=1` のときだけ）／ そのケース定義・事前確認（CI で走る） |

---

## 3. どこを触ったらどれを流すか

| 触った場所 | 最低限流すもの |
|---|---|
| `core/jobs.py` / `job_store.py` / `intervention_bridge.py` / `job_logs.py`（**共有基盤**） | 全体（`pytest tests`）。特に `test_jobs_generic.py`・`test_job_store.py`・`test_api.py` |
| `core/gates.py` / `core/question_refiner.py`（Support の判定・0-(A)） | `test_support_agent_core.py` `test_contradiction_marks_unconfirmed.py` `test_question_refiner.py` `test_refine_pipeline.py` `test_question_scope_and_deferred.py` `test_no_info_*.py` ＋ **Review 系 18 本**（`_match_keyword` / `judge_model` を共用） |
| `core/review_*.py` / `rulesets.py` | `test_review_*.py` `test_rulesets.py` |
| `grace.confidence` / `support_actions.py`（**Support / Review 共用**） | 全体 |
| `schemas.py` / `api/*.py` | `test_api.py` `test_review_api.py` ＋ **frontend ゲート**（`types.ts` の追随） |
| `core/data_jobs.py` | `test_data_jobs.py` `test_data_pipeline.py` |
| `qa_generation/*.py` / `services/data_pipeline_service.py` の Q/A 生成 | `test_qa_generation_core.py` `test_qa_pipeline_*.py` `test_qa_generation_import_side_effects.py` `test_qa_pair_definitions.py` |
| `qdrant_client_wrapper.py` / `services/qdrant_service.py` / `qa_qdrant/register_to_qdrant.py` / `celery_*.py` | 上の単体テストに加えて `tests/integration/`（Qdrant / Redis を起動して。§1.1） |
| 判定・閾値・プロンプト・モデル既定（`gates.py` / `review_gates.py` / `rulesets.py` / `config/grace_config.yml`） | 単体テストに加えて、できれば E2E（§1.2）。とくに「適正LP案 → 0 件」。Support の良し悪しは `scripts/eval_support.py` で前後を比べる（[`eval_support.md`](../scripts/docs/eval_support.md)）。情報なし判定のプロンプトは `scripts/eval_no_info_judge.py`、検索結果の判定（`grace/relevance.py`）は `scripts/eval_rag_relevance.py` で先に安く測る。Review は `scripts/eval_review.py`（[`eval_review.md`](../scripts/docs/eval_review.md)） |
| `grace/planner.py` / `grace/memory.py` / `grace/tools.py` の `RAGSearchTool.search_candidates` | `test_plan_for_topic.py` `test_plan_always_searches.py` `test_planner_memory_scope.py` `test_memory_exclusion.py` `test_query_vector_reuse.py` `test_rag_adoption.py` `test_vertical_scope.py` `test_missing_collection_not_searched.py` |
| `grace/executor.py`（Web 検索の差し込み・介入・reasoning の参照情報） | `test_web_search_toggle.py` `test_web_search_reasons.py` `test_executor_pause_confidence.py` `test_reasoning_web_and_duplicate_sources.py` `test_plan_for_topic.py` |
| `grace/untrusted.py`（怪しい文の型） | `test_untrusted.py`。型を足したら、登録済みのナレッジで誤って反応しないことも見る（[`untrusted.md`](../grace/docs/untrusted.md) §8.2） |
| `frontend/src/components/QueryForm.tsx` / `ReviewForm.tsx` の例文 | `e2e/test_e2e_cases.py`（期待値とずれていないか） |

---

## 4. 設計方針

1. **外部依存はスタブで差し替える。** `conftest.py` が planner / executor / verifier /
   tools / LLM 分類器を置き換えるため、API キー・Qdrant・実 LLM なしで
   「イベント・HITL・判定の流れ（配線）」を検証できる。
   **Qdrant / Redis との実際のやり取り**だけは `integration/` が実物で確かめる（§1.1）。
2. **判定は純関数として固定する。** `gates.py` / `review_gates.py` の純関数は
   スタブなしで直接テストできる。判断ロジックをコアへ埋め込まない理由でもある。
3. **回帰は「修正前のコードで fail すること」を確認してから入れる。**
   fail しないテストは回帰を捕まえていない（`CLAUDE.md` 作業原則）。
4. **過検知（false positive）を最優先で固定する。** Review では「指摘が多すぎて
   読まれない」が実用上の失敗であり、`ec_ad_ok_sample.txt` が 0 件であることを守る。

> フロントエンドは `vitest`（`frontend/src/**/*.test.ts`）。**`.test.tsx` は収集されない**ため、
> 判断ロジックは `frontend/src/state/` の純関数へ出す（`CLAUDE.md` §6）。

---

## 5. CI の 4 ゲート

すべて blocking。4 つ緑になると `claude/*` ブランチの PR は auto-merge が Ready 化して master へマージする。

| ジョブ | 内容 |
|---|---|
| `compile (syntax gate)` | `python -m compileall` |
| `ruff` | `ruff check .`（`ruff==0.12.11` 固定。再現は `uvx ruff@0.12.11 check . --no-cache`） |
| `pytest (backend)` | `pytest tests -q -rs`（CI に Qdrant / Redis は無いので `integration/` は skip） |
| `frontend (tsc + vitest + build)` | `npm run lint` → `npm test` → `npm run build` |

> ⚠️ **frontend ゲートを忘れない。** Python 側が全部緑でも `frontend/src/types.ts` の
> 型エラー 1 個でマージは止まる。

---

## 6. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-09-16 | 新規作成。`review_spec.md` §9（テスト方針）を取り込み、`backend/tests` の実測（58 ファイル / 867 関数 / 978 passed・1 skipped）から地図を書き起こした |
| 1.1 | 2026-09-24 | `a_cross_doc_md_format.md` v1.1（種別 B）に準拠（2026-09-24）。概要（結論・対象モジュール）を追加し、冒頭の説明文を概要へ移した。本文の章番号は変えていない |
| 1.2 | 2026-09-26 | §1 に「`GOOGLE_API_KEY` があっても結果が変わらないこと」の注意を追記。`RAGSearchTool.execute` を回す 3 ファイルがキーのある環境で実 Embedding API を呼び、8 件落ちていたのを是正したのに合わせた |
| 1.3 | 2026-10-02 | テストの地図に `test_review_cosmetic_lp_expected.py` を追加（化粧品LP案の期待値・確定の上限・判定基準と修正案の指示） |
| 1.4 | 2026-10-02 | テストの地図に `test_review_document_context.py` を追加 |
| 1.5 | 2026-10-03 | テストの地図に `test_review_keyword_excludes.py` を追加 |
| 1.6 | 2026-10-03 | テストの地図に `test_review_facts.py` を追加。スタブの `purchase_shipping_shown`（既定 True・None で実物）を conftest に追加 |
| 1.7 | 2026-10-03 | §1.1 結合テスト（`backend/tests/integration/`・実 Qdrant / Redis・未起動なら skip）を追加。地図・§3・§4・§5 に反映。クラウド VM では SessionStart hook が両サービスを起動する |
| 1.8 | 2026-10-03 | テストの地図に `test_celery_worker_init.py` を追加 |
| 1.9 | 2026-10-03 | §1.2 E2E（`backend/tests/e2e/`・`GRACE_E2E=1`・画面の例文を実データで流す）と、実データを VM へ運ぶ `scripts/qdrant_snapshot.py` を追加。API 失敗時に安全側の結果で合格してしまう問題への 2 段の対策を記載。結合テストを 25 件に更新 |
| 2.0 | 2026-10-04 | E2E の初回実測（Mac・6 passed）を記録。`use_web=False` で executor が Web を検索していた不具合（§1.2 の注記）を直したのに合わせ、Support の E2E に「Web を検索していない・Web の出典が無い」確認を追加。地図に `test_web_search_toggle.py` / `test_uncited_web_citations.py` を追加 |
| 2.1 | 2026-10-04 | §1.2 に修正後の実測（6 passed・80 秒・saas は社内の出典のみ）を記録。E2E レポートに実際のモデル名（`model` / `light_model`）を残すようにし、事前確認を CI で通す `test_e2e_preflight.py` を追加 |
| 2.2 | 2026-10-04 | §1.2 クラウド VM の準備に、VM から届く保存先（GCS / S3。Google ドライブ・Dropbox は不可）と署名付き URL の作り方、hook の通し確認（初回・再開・404・キー未設定）、sparse モデルの取得元と許可ドメインを追記 |
| 2.3 | 2026-10-04 | §1.2 E2E の網羅性: Support の回答に社内ナレッジの事実が入っているか（`SUPPORT_FACTS`）、範囲外の質問でエスカレするか（`OUT_OF_SCOPE`）、Review の記録だけの期待値（`REVIEW_WATCH`）、`GRACE_E2E_REPEAT` による揺れの計測（合格率・出現率）を追加。レポートを `{repeat, summary, records}` の形にした |
| 2.4 | 2026-10-04 | 地図に `test_measure_rag_scores.py`（と結合テスト）を追加。`test_web_search_toggle.py` に Web 許可時のしきい値（`rag_sufficient_score` を 0.7 → 0.64）のテストを追記 |
| 2.5 | 2026-10-05 | §1.2 に 7 件での実測（grace_v2 81 秒・grace_v2_local 718 秒・全件 passed）を記録 |
| 2.6 | 2026-10-05 | 計測スクリプトを grace_v2_local の `scripts/measure_rag_threshold.py` に一本化（`measure_rag_scores.py` とそのテストを統合して削除）。地図の行を差し替え |
| 2.7 | 2026-10-06 | 計測スクリプトの判定で、他業界の質問を範囲外（無関係）から分けたのに追随（混ぜると別の業界にも答えがある質問で「分離できない」と誤判定した） |
| 2.8 | 2026-10-07 | §1.2 に `GRACE_E2E_REPEAT=3` の実測（21 件 passed・242 秒・3 回の結果の比較）を追記 |
| 2.9 | 2026-10-09 | 地図に `test_qa_generation_core.py`（Q/A 生成の中核 3 つの直接テスト）を追加し、`test_celery_worker_init.py` の対象に `celery_config.py` の `__main__` を追記。§3 に `qa_generation/` を触ったときに流すテストを追加 |
| 2.10 | 2026-10-10 | テストの所在を `backend/tests/` からリポジトリ直下の `tests/` へ移したのに追随（パス・コマンド・import の表記） |
| 2.11 | 2026-10-11 | テスト一覧のデータ準備の行に `test_chunking_fallback_and_resume.py` を足した |
| 2.12 | 2026-10-12 | backend/docs/ の横断文書の廃止（2026-10-12）に追随し、参照先を backend/app/docs/README_app.md・backend/app/api/docs/README_api.md・backend/app/core/docs/core_process_flow.md などへ付け替えた |
| 2.13 | 2026-10-12 | backend/docs/ の廃止にあわせ、直下 docs/testing.md へ移した（例文の実行ログは docs/examples/）。本文の相対リンクを移動先に合わせた |
| 2.14 | 2026-10-14 | 索引の改名（frontend/docs/README.md → README_frontend.md、README_api.md → README_backend_api.md、README_core.md → README_backend_core.md）に合わせて参照を付け替えた |
| 2.15 | 2026-10-14 | テストの地図に test_dry_run_skips_confirmation.py（grace_v2_local から移植）を足した |
| 2.16 | 2026-10-14 | 索引の改名（backend/app/docs/README_app.md → README_backend_app.md）に合わせて参照を付け替えた |
| 2.17 | 2026-10-15 | §2.2 に `test_planner_memory_scope.py`（実行メモリの全体集計フォールバック廃止・キーワード抽出・Planner のコレクション一覧・LLM 計画の後処理）を追加し、§3 に `grace/planner.py` / `memory.py` / `RAGSearchTool.search_candidates` を触ったときに流すものを追加 |
| 2.18 | 2026-10-22 | §2.2 に `test_ambiguous_query.py`（11 件）を追加。`test_uncited_web_citations.py` に「タイトルが途中で切れた URL」の照合を追記。`test_multi_question*.py` の件数を実測値（86 件＋30 件）に直した |
| 2.19 | 2026-10-30 | 0-(A) を `question_refiner.py` に置き換えたのに追随: 削除した `test_multi_question*.py` と `test_ambiguous_query.py`（曖昧判定は削除済み）の行を外し、新しいテスト 8 本の行を足した（件数は実行した値）。§3 の対応表に `question_refiner.py` と計画のテストを足した |
| 2.20 | 2026-10-31 | §2.2 に `test_keyword_gates_use_original_text.py`（3 件）を追加 |
| 2.21 | 2026-11-03 | §2.2 と §3 に `test_missing_collection_not_searched.py`（4 件）を追加 |
| 2.22 | 2026-11-05 | §1.2 に「saas の実データを作り直す」を追加（`qa_output/saas_docs.csv` の雛形と登録コマンド） |
| 2.23 | 2026-11-11 | §2.2 に `test_contradiction_marks_unconfirmed.py`（5 件）を追加 |
| 2.24 | 2026-12-09 | §2.2 に `test_final_evaluation_recovery.py`（9 件）を追加 |
| 2.25 | 2026-12-16 | §2 に `test_usage_tracker.py`（22 件）・`test_eval_support.py`（37 件）、§3 に評価スクリプトを追加 |
| 2.26 | 2026-12-16 | `test_eval_support.py` が 48 件になった（余分な文の検出） |
| 2.27 | 2026-12-16 | §2.2 に `test_eval_no_info_judge.py`（42 件）、§3 に判定器だけの評価を追加 |
| 2.28 | 2026-12-17 | `test_usage_tracker.py` が 38 件（費用の上限）、`test_eval_support.py` が 61 件（gov / ec の問題ファイルの検査）になった。業界ナレッジ 5 コレクションの写しを `qa_output/` に追加 |
| 2.29 | 2026-12-17 | §2.2 に `test_eval_review.py`（55 件）、§3 に Review の評価を追加。`test_review_ground_sources.py` の文書に「初回無料」を足した（金額の「0円」の誤った一致に頼っていた） |
| 2.30 | 2026-12-18 | §2.2 に `test_structured_cache_effort.py`（30 件）を追加。`test_review_parallel_and_public_evidence.py` の同時実行の確認を 2 件目以降に変えた |
| 2.31 | 2026-12-19 | §2.2 に `test_react_tool_use.py`（20 件）を追加。`test_plan_for_topic.py` は 11 件、`test_eval_support.py` は 64 件、`test_structured_cache_effort.py` は 28 件になった |
| 2.32 | 2026-12-19 | §2.2 に `test_mcp_server.py`（34 件）を追加 |
| 2.33 | 2026-12-20 | §2.2 に `test_untrusted.py`（37 件）と `test_eval_injection.py`（10 件）を追加。`test_mcp_server.py` は 36 件になった |
| 2.34 | 2026-12-21 | §2.2 に `test_retrieval_scope.py`（14 件）を追加。`test_mcp_server.py` は 37 件になった |
| 2.35 | 2026-12-21 | `test_job_store.py`（ジョブと承認待ちの保存・再開・18 件）を §2.3 に足した |
| 2.36 | 2026-12-22 | §2 に `test_answer_amount_conflicts.py`（24 件）を追加。`test_eval_support.py` は 66 件になった |
| 2.37 | 2026-12-23 | §1 の全体の実測を 2026-12-23 の値（1898 passed, 34 skipped）に更新し、スキップの内訳を書いた（2026-09-16 の 978 passed のままだった） |
| 2.38 | 2026-12-23 | §2 に `test_review_separate_page.py`（17 件）を追加し、§1 の全体の実測を更新 |
| 2.39 | 2026-12-24 | §2 に `test_register_requires_qa_columns.py`（6 件）を追加し、§1 の全体の実測を更新 |
| 2.40 | 2026-12-24 | §1 の全体の実測を更新（`test_query_vector_reuse.py` に 5 件追加） |
| 2.41 | 2026-12-29 | §2 に `test_relevance.py`（21 件）・`test_eval_rag_relevance.py`（20 件）を追加し、§1 の全体の実測を更新 |
| 2.42 | 2026-12-29 | `test_eval_rag_relevance.py` の件数を 22 へ |
| 2.43 | 2026-12-29 | `test_relevance.py` 27 件・`test_eval_rag_relevance.py` 18 件へ。§1 の全体の実測を更新 |
