# core/review_agent.py - GRACE-Review コアパイプライン ドキュメント

**Version 1.16** | 最終更新: 2026-12-23

> **本書の位置づけ**: `backend/app/core/review_agent.py`（GRACE-Review のコアパイプライン（`run_review_agent_core`））の **IPO リファレンス**。
> 引くための文書であり、**設計の「なぜ」と処理の流れは上位の文書が正本**である。
>
> | 知りたいこと | 参照先 |
> |---|---|
> | 各段の IPO と設計仕様 | [`core_process_flow.md` §2.3](core_process_flow.md) |
> | ルールセットの中身 | [`rulesets.md`](rulesets.md) |
> | ジョブ・SSE・HITL の機構 | [`core_process_flow.md` §3](core_process_flow.md) |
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
   - [ステップ ID](#51-ステップ-id)
   - [① Segment の分割パターン](#52-①-segment-の分割パターン)
   - [組合せ爆発ガード](#53-組合せ爆発ガード)
7. [使用例](#6-使用例)
8. [エクスポート](#7-エクスポート)
9. [変更履歴](#8-変更履歴)
10. [付録: 依存関係図](#付録-依存関係図)

---

## 概要

`backend/app/core/review_agent.py` は、GRACE-Review（文書レビュー）の**パイプライン中核**。
`support_agent.py` が「問い合わせ → 回答」なのに対し、本モジュールは**「文書 → 指摘」**と
情報の流れが逆になる。それでも中核部品は無改造で機能する。

| 部品 | Support での役割 | Review での役割 | 改造 |
|---|---|---|:---:|
| `GroundednessVerifier` | 主張が出典で裏付けられるか | **指摘が規程で裏付けられるか** | なし |
| `_perform_action` / `ActionBackend` | HITL → バックエンド実行 | 同じ | なし |
| `InterventionBridge` | CONFIRM の承認待ち | 同じ | なし |
| `rag_search`（`allowed_collections`） | 業界プロファイルの検索スコープ | ルールセットの検索スコープ | なし |

**新規実装は Segment / Detect / Severity の 3 つだけ**で、Retrieve・Ground・誤検知抑止・
Action はすべて既存機構の再利用である。

> **⚠️ Web API と CLI は同じ `run_review_agent_core` を通る。**
> `support_agent.py` と同じく、経路による分岐は存在しない。

### 主な責務

- 文書の検査単位への分割（決定的・原文オフセット保持）
- ルールセットの適用（検索スコープ・しきい値・重大リスク語の config 注入）
- セグメントごとの規程検索と二段判定による違反候補の検出
- 指摘の根拠検証と誤検知抑止・救済
- 重大度の確定（強制 high を含む）
- レポート生成と HITL を経たアクション実行
- ジョブ基盤への runner 自己登録

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | 文書分割 | `review_agent.py`（`split_segments`） | LLM 不使用・原文オフセット保持 |
| 2 | ルールセット適用 | `core/rulesets.py` | `get_ruleset()` で解決し config へ注入 |
| 3 | 規程検索 | `grace.tools`（`rag_search`） | `allowed_collections` で規程に限定 |
| 4 | 二段判定 | `core/review_gates.py` | 第1段キーワード → 第2段 LLM |
| 5 | 根拠検証・抑止 | `grace.confidence` / `core/review_gates.py` | `GroundednessVerifier` ＋ 純関数 |
| 6 | アクション実行 | `core/support_agent.py`（`_perform_action`） | 無改造で再利用 |
| 7 | ジョブ登録 | `core/jobs.py`（`register_runner`） | import 時に自己登録 |

### 主要機能一覧

| 機能 | 説明 |
|------|------|
| `ReviewParams` | レビュージョブのパラメータ（CLI 引数と 1:1） |
| `Segment` | 検査単位（原文オフセット付き） |
| `ReviewFinding` | 1 件の指摘（UI の指摘カードに対応） |
| `FindingSummary` | 重大度・状態ごとの件数 |
| `ReviewResult` | レビュー結果（指摘＋サマリ＋KPI） |
| `review_result_to_dict()` | `ReviewResult` を JSON 化可能な dict にする |
| `split_segments()` | ① 文書を検査単位へ分割する |
| `run_review_agent_core()` | パイプライン本体（S1・①〜⑦） |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体構成

```mermaid
flowchart TB
    subgraph CLIENT["クライアント層"]
        API["api/review.py（4 エンドポイント）"]
        JOBS["core/jobs.py（runner 経由）"]
    end

    subgraph MODULE["core/review_agent.py"]
        CORE["run_review_agent_core()"]
        SEG["split_segments()"]
        MODELS["ReviewParams / Segment / ReviewFinding / ReviewResult"]
        RUNNER["_review_runner（自己登録）"]
    end

    subgraph REUSE["再利用する既存機構"]
        GATES2["core/review_gates.py（二段判定・しきい値）"]
        RULES["core/rulesets.py（RuleSet）"]
        PERF["core/support_agent.py::_perform_action"]
        GRND["grace.confidence（GroundednessVerifier）"]
        TOOLS["grace.tools（rag_search / web_search）"]
        INTV["grace（InterventionHandler）"]
        ACT["support_actions（ActionBackend）"]
    end

    API --> JOBS
    JOBS --> RUNNER
    RUNNER --> CORE
    CORE --> SEG
    CORE --> MODELS
    CORE --> GATES2
    CORE --> RULES
    CORE --> GRND
    CORE --> TOOLS
    CORE --> PERF
    PERF --> INTV
    PERF --> ACT
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class API,JOBS,CORE,SEG,MODELS,RUNNER,GATES2,RULES,PERF,GRND,TOOLS,INTV,ACT default
style CLIENT fill:#1a1a1a,stroke:#fff,color:#fff
style MODULE fill:#1a1a1a,stroke:#fff,color:#fff
style REUSE fill:#1a1a1a,stroke:#fff,color:#fff
```

### 1.2 データフロー

1. `api/review.py` が `job_manager.start(ReviewParams(...))` を呼ぶ
2. `jobs.py` が params の型から `_review_runner` を解決し、ワーカースレッドで実行する
3. `run_review_agent_core` が S1 →①〜⑦ を進め、各段で `emit(SupportEvent)` を発火する
4. SSE 購読者（フロント）がイベントを受け取り、タイムラインと結果を描画する
5. ⑦ で HITL CONFIRM が必要なら `InterventionBridge` 経由で承認を待つ
6. 最終的に `ReviewResult` を dict 化して `Job.result` に格納する

### 1.3 パイプライン処理フロー

```mermaid
flowchart TB
    START["run_review_agent_core()"]
    KEY["ANTHROPIC_API_KEY 確認"]
    S1["S1 ruleset: RuleSet 適用（config へ注入）"]
    ST1["① segment: 文書分割（LLM 不使用）"]
    LOOP["セグメントごとのループ"]
    ST2["② retrieve: 規程を RAG 検索"]
    ST3A["③ detect 第1段: キーワード / always_check"]
    ST3B["③ detect 第2段: LLM 抵触判定"]
    ST4["④ ground: 指摘の根拠を検証"]
    ST4D["④' suppress: 抑止 + 救済"]
    ST6["⑥ web: 法改正の裏取り（任意）"]
    ST5["⑤ severity: 重大度確定 + 強制 high"]
    ST7["⑦ action: レポート → HITL → 実行"]
    RESULT["result イベント + ReviewResult"]

    START --> KEY
    KEY --> S1
    S1 --> ST1
    ST1 --> LOOP
    LOOP --> ST2
    ST2 --> ST3A
    ST3A --> ST3B
    ST3B --> ST4
    ST4 --> ST4D
    ST4D --> LOOP
    LOOP --> ST6
    ST6 --> ST5
    ST5 --> ST7
    ST7 --> RESULT
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class START,KEY,S1,ST1,LOOP,ST2,ST3A,ST3B,ST4,ST4D,ST6,ST5,ST7,RESULT default
```

> 番号（①〜⑦）は Support のパイプラインとの対応を示す呼称であり、**実行順とは一致しない**
> （Support で ④' が ⑤ の後に来るのと同じ）。`REVIEW_STEP_IDS` の並びが実行順である。

---

## 2. モジュール構成図

### 2.1 内部モジュール構成

```mermaid
flowchart TB
    subgraph CONST["定数"]
        SIDS["REVIEW_STEP_IDS"]
        GUARD["MAX_SEGMENTS / MAX_LLM_CALLS / MAX_SEGMENT_CHARS / RETRIEVE_LIMIT"]
    end

    subgraph DATA["データモデル"]
        PARAMS["ReviewParams"]
        SEGM["Segment"]
        FIND["ReviewFinding"]
        SUMM["FindingSummary"]
        RES["ReviewResult"]
        TODICT["review_result_to_dict()"]
    end

    subgraph SEGMOD["① 分割"]
        SPLIT["split_segments()"]
        TRIM["_trim_span()"]
        LONG["_split_long_span()"]
        BLOCK["_emit_block()"]
    end

    subgraph PIPE["パイプライン"]
        CORE2["run_review_agent_core()"]
        RETR["_retrieve_evidence()"]
        BUILD["_build_finding()"]
        WEB["_web_crosscheck()"]
        SUMF["_summarize()"]
        DECIDE["_decide_review_action()"]
        REPORT["_build_report()"]
    end

    subgraph REG["ジョブ登録"]
        RUN["_review_runner()"]
        REGR["register_runner()"]
    end

    GUARD --> SPLIT
    GUARD --> CORE2
    SIDS --> CORE2
    SPLIT --> TRIM
    SPLIT --> LONG
    SPLIT --> BLOCK
    SPLIT --> SEGM
    CORE2 --> SPLIT
    CORE2 --> RETR
    CORE2 --> BUILD
    CORE2 --> WEB
    CORE2 --> SUMF
    CORE2 --> DECIDE
    DECIDE --> REPORT
    BUILD --> FIND
    SUMF --> SUMM
    CORE2 --> RES
    RES --> TODICT
    PARAMS --> RUN
    RUN --> CORE2
    RUN --> REGR
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class SIDS,GUARD,PARAMS,SEGM,FIND,SUMM,RES,TODICT,SPLIT,TRIM,LONG,BLOCK,CORE2,RETR,BUILD,WEB,SUMF,DECIDE,REPORT,RUN,REGR default
style CONST fill:#1a1a1a,stroke:#fff,color:#fff
style DATA fill:#1a1a1a,stroke:#fff,color:#fff
style SEGMOD fill:#1a1a1a,stroke:#fff,color:#fff
style PIPE fill:#1a1a1a,stroke:#fff,color:#fff
style REG fill:#1a1a1a,stroke:#fff,color:#fff
```

### 2.2 外部依存関係

| ライブラリ | バージョン | 用途 |
|-----------|-----------|------|
| （標準ライブラリ） | — | `copy` / `os` / `re` / `dataclasses` / `typing` |

外部ライブラリへの直接依存はない（LLM・Qdrant はすべて `grace` パッケージ越し）。

### 2.3 内部依存モジュール

| モジュール | 用途 |
|-----------|------|
| `backend.app.core.jobs` | `register_runner`（自己登録） |
| `backend.app.core.review_gates` | 二段判定・しきい値判定の 10 関数 |
| `backend.app.core.rulesets` | `RuleSet` / `RuleItem` / `get_ruleset` / しきい値既定値 |
| `backend.app.core.support_agent` | `AUTO_PROCEED` / `ConfirmFn` / `EmitFn` / `SupportEvent` / `_perform_action` |
| `backend.app.core.verticals` | `ActionRequest` |
| `grace` | `create_intervention_handler` / `create_tool_registry` / `get_config` |
| `grace.confidence` | `create_groundedness_verifier` |
| `support_actions` | `create_action_backend` |

> **循環 import は起きない。** `jobs.py` は Review 側を一切 import せず、
> `review_agent.py` が一方的に `register_runner` を呼ぶ。`ReviewParams` を構築するには
> 本モジュールの import が必要なので、**登録漏れも構造的に起きない**。

---

## 3. クラス・関数一覧表

### 3.1 クラス一覧

#### ReviewParams（dataclass）

| フィールド | 型 | 既定 | 概要 |
|---|---|---|---|
| `document` | str | - | 点検対象の文書 |
| `document_title` | str | `"無題"` | 表示用タイトル |
| `ruleset` | Optional[str] | `"ec_ad"` | 適用するルールセット |
| `use_web` | bool | `False` | Web 裏取り（Support と逆で既定 OFF） |
| `do_action` | bool | `True` | アクション実行 |
| `dry_run` | bool | `True` | ドライラン |
| `verbose` | bool | `False` | 詳細ログ |
| `separate_page` | bool | `False` | 特商法の表記が別ページにあるか。真なら別ページに置ける 3 項目を判定しない |

#### Segment（dataclass）

| フィールド | 型 | 既定 | 概要 |
|---|---|---|---|
| `segment_id` | str | - | `s001` 形式の連番 |
| `text` | str | - | セグメント本文 |
| `start` / `end` | int | - | **原文**の文字オフセット |
| `kind` | str | `"paragraph"` | `paragraph` / `list_item` / `heading` |

#### ReviewFinding（dataclass）

| フィールド | 型 | 既定 | 概要 |
|---|---|---|---|
| `finding_id` | str | - | `f001` 形式の連番 |
| `segment_id` | str | - | 由来セグメント |
| `excerpt` | str | - | 該当箇所 |
| `start` / `end` | int | - | **原文**の文字オフセット |
| `rule_id` / `rule_title` / `category` / `law` / `article` | str | - | ルール由来のメタ情報 |
| `message` / `suggestion` | str | - | 指摘内容と修正案 |
| `severity` | Severity | `"medium"` | 重大度 |
| `confidence` | float | `0.0` | 根拠の支持率 |
| `citations` | List[str] | `[]` | 根拠条文 |
| `status` | FindingStatus | `"review_required"` | 確定状態 |
| `forced` | bool | `False` | 重大リスク語で強制 high にしたか |
| `suppress_reason` | Optional[str] | `None` | 抑止理由 |
| `web_checked` | bool | `False` | Web 裏取り済みか |

#### ReviewResult（dataclass）

| フィールド | 型 | 既定 | 概要 |
|---|---|---|---|
| `document_title` | str | - | タイトル |
| `ruleset` | Optional[str] | `None` | 適用したルールセット |
| `segments` | List[Segment] | `[]` | 分割結果 |
| `findings` | List[ReviewFinding] | `[]` | 採用した指摘（`suppressed` は含まない） |
| `summary` | FindingSummary | — | 件数サマリ |
| `used_web` | bool | `False` | Web を使ったか |
| `action` / `action_result` | — | `None` | 実行（予定）アクションと結果 |
| `segments_total` | int | `0` | セグメント数 |
| `rules_evaluated` | int | `0` | 第2段 LLM を呼んだ回数 |
| `detected_raw` | int | `0` | 第2段が違反とした数（抑止前） |
| `rescued` | int | `0` | 救済した数 |
| `forced_high` | int | `0` | 強制 high にした数 |
| `truncated` | bool | `False` | ガード上限（セグメント数・判定回数・LLM 代）で打ち切ったか |
| `security_notes` | List[str] | `[]` | 題名か本文に、検査を操作しようとする文が見つかったときの警告。指摘は変えない（[`grace/docs/untrusted.md`](../../../../grace/docs/untrusted.md)） |
| `review_notes` | List[str] | `[]` | 検査の範囲についての知らせ。`separate_page=True` のとき、判定しなかった項目の名前などが入る（`_separate_page_notes`） |
| `usage` | Optional[Dict[str, Any]] | `None` | LLM の呼び出し回数・トークン・料金。合計とモデル別・ステップ別（[`grace/docs/usage.md`](../../../../grace/docs/usage.md) §4.2 `summary`） |

#### `_Job` / `_Judged`（dataclass・内部）

③ Detect と ④ Ground を並列に流すための作業単位（§5.4）。

| クラス | フィールド | 概要 |
|---|---|---|
| `_Job` | `rule` / `target` / `citations` / `source_texts` | 1 ルール × 1 判定単位（② Retrieve 済み）。`target` はセグメントまたは文書全体の擬似セグメント |
| `_Judged` | `job` / `verdict` / `finding` / `gres` / `rate`（既定 0.0）/ `fact_note`（既定 ""） | `_Job` の ③・④ の結果。違反なしなら `finding` / `gres` は `None`。`rate` は判定率で割り引いた支持率、`fact_note` は文字列の事実で ③ を補ったときの説明（ログ用） |

### 3.2 関数一覧（カテゴリ別）

#### 公開関数

| 関数名 | 概要 |
|-------|------|
| `split_segments(text, max_chars, max_segments)` | ① 文書を検査単位へ分割する |
| `run_review_agent_core(...)` | パイプライン本体 |
| `review_result_to_dict(result)` | 結果を JSON 化可能な dict にする |

#### 非公開ヘルパ

| 関数名 | 概要 |
|-------|------|
| `_trim_span(text, start, end)` | 前後の空白を除いたスパンを返す |
| `_split_long_span(text, start, end, max_chars)` | 長いスパンを文末で分割する |
| `_emit_block(text, start, end, add)` | 段落ブロックを行種別で分けて追加する |
| `_retrieve_evidence(tool_registry, query, ruleset)` | ② 規程を検索する |
| `_build_finding(index, segment, rule, verdict, citations)` | 指摘を組み立てる（オフセット解決） |
| `_segment_text(segments, segment_id)` | セグメント ID から本文を引く |
| `_document_segment(document)` | **文書全体**を 1 つの判定単位として表す擬似セグメント（表記漏れ判定用） |
| `_is_too_broad(excerpt, document)` | 文書全体スコープの `excerpt` が「該当箇所」として広すぎるか |
| `_web_crosscheck(tool_registry, findings, ruleset, log)` | ⑥ 法改正を確認する |
| `_judge_workers()` | ③・④ の並列ワーカー数（環境変数 `GRACE_REVIEW_WORKERS`。§5.4） |
| `_web_timeout()` | ⑥ Web 裏取り全体の待ち時間の上限（環境変数 `GRACE_REVIEW_WEB_TIMEOUT`。§5.4） |
| `_apply_missing_fact(rule, document, verdict)` | 文字列で決まる「書かれていない」事実で ③ の取りこぼしを補う（tokusho-01 の購入時の送料。§5.5） |
| `_document_context(document, document_title)` | 段落単位の ③ に添える「文書の文脈」（題名＋冒頭 `DOCUMENT_CONTEXT_CHARS` 文字。§5.5） |
| `_summarize(findings, suppressed)` | 件数サマリを作る |
| `_decide_review_action(result)` | ⑦ 実行アクションを決める |
| `_build_report(result)` | 指摘レポート（Markdown）を作る |
| `_review_runner(params, emit, confirm)` | ジョブ基盤から呼ばれる runner |

---

## 4. クラス・関数 IPO詳細

### 4.1 使用例

| # | パターン | いつ使うか | 例 |
|---|---------|-----------|----|
| 1 | **基本**: `run_review_agent_core()` で 1 周流す（テストと同じスタブ） | 文書 → 指摘の流れとイベントを確かめる | 4.1.1 |
| 2 | ① 文書分割だけを使う（`split_segments`。LLM を呼ばない） | 指摘の位置（原文オフセット）を確かめる | 4.1.2 |
| 3 | ステップ ID と UI タイムラインの対応 | 画面のタイムラインとの対応を見る | 4.1.3 |

> 📝 **確かめ方（2026-10-11）**: 4.1.1〜4.1.3 は `PYTHONPATH=. python3 <例>.py` で実行した。本物の ②〜④ は API キーと Qdrant（規程コレクション）が要るので、
> 4.1.1 は `tests/conftest.py` のスタブで差し替えている。実データで流すときは E2E（`GRACE_E2E=1`。[`docs/testing.md`](../../../../docs/testing.md) §1.2）を使う。

#### 4.1.1 基本: `run_review_agent_core()` で 1 周流す

Web API の runner（`_review_runner`）と同じ関数を呼ぶ。`tests/conftest.py` の `install_review_stub()` は、② 検索・③ 判定・④ 根拠検証・⑦ 実行を
固定応答へ差し替える（テストの `review_stub` フィクスチャの中身）。既定の ③ は「重大リスク語を含むセグメントだけ違反」とする素朴な判定器である。

```python
import pytest

from backend.app.core.review_agent import run_review_agent_core
from tests.conftest import _default_review_stub, install_review_stub

# テストと同じスタブ（② 検索 / ③ 判定 / ④ 根拠検証 / ⑦ 実行）を差し込む
mp = pytest.MonkeyPatch()
install_review_stub(mp, _default_review_stub())

doc = "春の新商品LP\n\n業界最高の保湿力を実現しました。\n- 返品は7日以内に限ります"
events = []
result = run_review_agent_core(doc, ruleset="ec_ad", emit=events.append)
print(result.summary)
for f in result.findings:
    print(f.rule_id, f.severity, f.status, repr(doc[f.start:f.end]))
print([f"{e.step}:{e.status}" for e in events if e.type == "step" and e.status != "started"])
mp.undo()

# 実行結果:
# FindingSummary(high=1, medium=0, low=0, confirmed=1, review_required=0, suppressed=0)
# keihyo-01 high confirmed '最高'
# ['ruleset:finished', 'segment:finished', 'retrieve:finished', 'detect:finished', 'ground:finished', 'suppress:finished', 'web:skipped', 'severity:finished', 'action:finished']
```

> 📌 本物を呼ぶときも形は同じ（`run_review_agent_core(doc, ruleset="ec_ad", emit=..., confirm=...)`）。API キーが無いと例外を出さず `None` を返す。
> `confirm` を省くと承認は自動。`dry_run=True`（既定）では承認自体を求めず、⑦ の実行は `[DRY-RUN]`。Web API からは `InterventionBridge.resolver` を渡す。


#### 4.1.2 基本的なワークフロー（① 文書分割）

`split_segments()` は **LLM を呼ばない決定的な純関数**なので、単体で試せる。
`run_review_agent_core()` 全体は Qdrant と API キーを要するため、
挙動確認は `tests/test_review_agent_core.py` か `./run_dev.sh` で行う。

```python
from backend.app.core.review_agent import split_segments

doc = """春の新商品LP

業界最高の保湿力を実現しました。
- 使用するだけでシミが消えます
- 返品は7日以内に限ります
"""

# 1. 文書を検査単位へ分割する（オフセットは原文に対して取る）
segments, truncated = split_segments(doc)

# 2. 各セグメントは原文の [start:end] を保持している（UI のハイライトに使う）
print(f"{len(segments)} セグメント / truncated={truncated}")
for s in segments:
    print(f"  [{s.start}:{s.end}] {s.text}")

# 出力例:
# 4 セグメント / truncated=False
#   [0:7] 春の新商品LP
#   [9:25] 業界最高の保湿力を実現しました。
#   [26:42] - 使用するだけでシミが消えます
#   [43:57] - 返品は7日以内に限ります
```

> ⚠️ **見出し・箇条書きは 1 行 1 セグメント**になる（段落としてまとめない）。
> 指摘の位置を行単位で示せるようにするためで、`max_chars` を超える段落は文末で再分割される。

#### 4.1.3 ステップ ID と UI タイムラインの対応

```python
from backend.app.core.review_agent import REVIEW_STEP_IDS

print(REVIEW_STEP_IDS)

# 出力例:
# ('ruleset', 'segment', 'retrieve', 'detect', 'ground', 'suppress', 'web', 'severity', 'action')
```

> ⚠️ **番号（S1・①〜⑦）は Support との対応を示す呼称で、実行順とは一致しない。**
> 上のタプルが実行順であり、**⑥ `web` が ⑤ `severity` より先**に来る。
> UI のタイムラインもこの並びで描画される（[`core_process_flow.md` §2.2](core_process_flow.md)）。


### 4.2 ① 文書分割

#### `split_segments`

**概要**: 文書を検査単位へ分割する。LLM を使わない決定的処理で、**オフセットは必ず原文に対して取る**。

```python
def split_segments(
    text: str,
    max_chars: int = MAX_SEGMENT_CHARS,
    max_segments: int = MAX_SEGMENTS,
) -> Tuple[List[Segment], bool]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `text` | str | - | 分割対象の原文 |
| `max_chars` | int | `400` | これを超える段落は文末で再分割 |
| `max_segments` | int | `200` | セグメント数の上限 |

| 項目 | 内容 |
|------|------|
| **Input** | `text: str`, `max_chars: int = 400`, `max_segments: int = 200` |
| **Process** | 1. 空行（`\n[ \t　]*\n`）で段落へ一次分割<br>2. ブロック内に箇条書き・見出しがあれば 1 行 1 セグメント<br>3. `max_chars` 超の段落は文末（`。！？!?`）で再分割<br>4. 空白のみのスパンは破棄<br>5. `max_segments` に達したら打ち切る |
| **Output** | `Tuple[List[Segment], bool]`<br>- List[Segment]: 分割結果<br>- bool: 上限で打ち切ったか |

**戻り値例**:
```python
(
    [
        Segment(segment_id="s001", text="当社の商品は業界No.1の品質です。", start=0, end=16, kind="paragraph"),
        Segment(segment_id="s002", text="・送料無料", start=18, end=23, kind="list_item"),
        Segment(segment_id="s003", text="■ 特定商取引法に基づく表記", start=24, end=38, kind="heading"),
    ],
    False,
)
```

```python
# 使用例
from backend.app.core.review_agent import split_segments

document = "当社の商品は業界No.1の品質です。\n\n・送料無料\n・返品可能"
segments, truncated = split_segments(document)
for s in segments:
    # オフセットは原文基準なので、そのまま切り出せば本文に戻る
    assert document[s.start:s.end] == s.text
```

> ⚠️ **正規化を挟んではならない。** 全角/半角の統一やトリムを本文に対して行うと、
> `Segment.start` / `.end` が原文からずれ、UI のハイライト位置が壊れる。
> この不変条件（`document[start:end] == text`）は
> `tests/test_review_agent_core.py` が全ケースで固定している。

---

### 4.3 パイプライン本体

#### `run_review_agent_core`

**概要**: 文書レビューのパイプライン（S1・①〜⑦）を実行し、進捗をイベントで通知する。

```python
def run_review_agent_core(
    document: str,
    document_title: str = "無題",
    ruleset: Optional[str] = "ec_ad",
    model: Optional[str] = None,
    use_web: bool = False,
    do_action: bool = True,
    dry_run: bool = True,
    verbose: bool = False,
    emit: Optional[EmitFn] = None,
    confirm: Optional[ConfirmFn] = None,
    separate_page: bool = False,
) -> Optional[ReviewResult]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `document` | str | - | 点検対象の文書 |
| `document_title` | str | `"無題"` | 表示用タイトル |
| `ruleset` | Optional[str] | `"ec_ad"` | 適用するルールセット ID |
| `model` | Optional[str] | `None` | 使う LLM。`None` なら設定の既定値 |
| `use_web` | bool | `False` | ⑥ Web 裏取りを行うか |
| `do_action` | bool | `True` | ⑦ Action を行うか |
| `dry_run` | bool | `True` | アクションをドライランにするか |
| `verbose` | bool | `False` | 詳細ログを出すか |
| `emit` | Optional[EmitFn] | `None` | 進捗イベントのコールバック |
| `confirm` | Optional[ConfirmFn] | `None` | HITL CONFIRM の解決コールバック |
| `separate_page` | bool | `False` | 特商法の表記が別ページにあるか（[`core_process_flow.md`](core_process_flow.md#241-特商法の表記が別ページにある広告separate_page) §2.4.1） |

| 項目 | 内容 |
|------|------|
| **Input** | 上記 11 パラメータ |
| **Process** | 1. `ANTHROPIC_API_KEY` を確認（未設定なら error イベント＋`None`）<br>2. config を**ディープコピー**し、ルールセットを注入（S1）<br>3. `split_segments` で分割（①）<br>4. セグメント × 候補ルールで ②〜④' を回す<br>5. ⑥ Web 裏取り（`use_web=True` かつ指摘ありのとき）<br>6. ⑤ 重大度を確定<br>7. ⑦ レポート → HITL → アクション実行<br>8. result イベントを発火して `ReviewResult` を返す |
| **Output** | `Optional[ReviewResult]`: APIキー未設定なら `None` |

**戻り値例**:
```python
ReviewResult(
    document_title="化粧品LP案",
    ruleset="ec_ad",
    segments=[Segment(segment_id="s001", ...)],
    findings=[
        ReviewFinding(
            finding_id="f001", segment_id="s001", excerpt="業界No.1",
            start=6, end=12, rule_id="keihyo-03", rule_title="No.1表示の根拠",
            law="景品表示法", article="第5条第1号",
            message="出典の併記がない No.1 表示は不当表示に該当するおそれがあります",
            suggestion="調査主体・調査期間・調査対象を併記してください",
            severity="high", confidence=0.92, citations=["[規程] 景品表示法 優良誤認"],
            status="review_required", forced=True, web_checked=False,
        ),
    ],
    summary=FindingSummary(high=1, medium=0, low=0, confirmed=0, review_required=1, suppressed=2),
    used_web=False, action=ActionRequest("escalate_to_human", {...}, requires_confirmation=False),
    action_result="[DRY-RUN] 'escalate_to_human' を実行（ログのみ・args=...）",
    segments_total=3, rules_evaluated=9, detected_raw=3, rescued=0, forced_high=1, truncated=False,
)
```

```python
# 使用例（CLI 相当・confirm=None で自動承認）
from backend.app.core.review_agent import run_review_agent_core

result = run_review_agent_core(
    "当社の化粧品は業界No.1の実力。使えばシミが治ると評判です。",
    document_title="化粧品LP案",
    emit=lambda e: print(f"[{e.type}] {e.step or '-'}: {e.message}"),
)
print(f"指摘 {len(result.findings)} 件（重大 {result.summary.high}）")
```

##### 表記が別ページにある広告（`separate_page=True`）

`tests/conftest.py` の `review_stub`（LLM の代わりに「違反なし」と答える）で流した出力（2026-12-23）:

```python
result = run_review_agent_core(
    "うるおいを与える美容液です。\n\n価格 4,980円（税込）・送料無料", separate_page=True)
print(result.findings)
print(result.review_notes)
# []
# ['特商法の表記は別ページにあるものとして、次の 3 項目は判定していません: 代金の支払時期・方法 / 商品の引渡時期 / 事業者名・住所・連絡先。別ページに書かれていることを確かめてください。',
#  '広告文に「特定商取引法に基づく表記」などのリンクの文言が見当たりません。広告から別ページへ分かりやすく移動できるか確かめてください。']
```

知らせの文は `_separate_page_notes(document, ruleset)` が作る。`separate_page_rules` が空のルールセットなら空の一覧を返す。

##### ⚠️ config をディープコピーする理由

`jobs.py` はジョブごとにワーカースレッドを立てる。`config.qdrant.allowed_collections` /
`config.llm.prompt_addendum` をシングルトンのまま書き換えると、**並走中のジョブ同士で
検索スコープを奪い合う**（Review の規程スコープが実行中の Support のスコープを上書きする）。
`support_agent.py` が同じ理由で `copy.deepcopy(get_config())` を使っている。

##### ⚠️ `confirm=None` のフォールバック

CLI 経路では `confirm` が `None` になる。そのまま `InterventionHandler` へ渡すと承認を
解決できず CONFIRM 待ちで止まるため、`AUTO_PROCEED` へフォールバックする
（既定ドライランのため安全）。Web からは必ず `InterventionBridge.resolver` が渡る。

##### 発火するイベント

| type | step | 内容 |
|---|---|---|
| `step` | `REVIEW_STEP_IDS` の各値 | `started` / `finished` / `skipped` |
| `log` | 各ステップ | 途中経過（`verbose` 時に増える） |
| `intervention` | `action` | HITL 承認待ち（`InterventionBridge` 経由） |
| `result` | — | `review_result_to_dict(result)` |
| `error` | — | APIキー未設定などの実行エラー |

---

### 4.4 ヘルパ関数（抜粋）

#### `_build_finding`

**概要**: 検出結果から `ReviewFinding` を組み立てる。excerpt の位置を原文オフセットへ変換する。

```python
def _build_finding(
    index: int,
    segment: Segment,
    rule: RuleItem,
    verdict,
    citations: List[str],
) -> ReviewFinding
```

| 項目 | 内容 |
|------|------|
| **Input** | `index: int`, `segment: Segment`, `rule: RuleItem`, `verdict: Optional[DetectVerdict]`, `citations: List[str]` |
| **Process** | 1. `verdict is None` なら「自動判定に失敗したため要確認」の指摘を作る<br>2. excerpt がセグメント本文に含まれればその位置を原文オフセットへ変換<br>3. 含まれない（LLM が言い換えた）場合はセグメント全体をハイライト範囲にする |
| **Output** | `ReviewFinding` |

> **`verdict is None` でも指摘を残す。** Review では指摘を消す方向のミスが最も痛いため、
> 判定できないときは人に見せる。
>
> ⚠️ **ただし「確定（confirmed）」にはしない。** 定型文（「…に該当する可能性があります
> （自動判定に失敗したため要確認）」）はルール名を言い換えただけなので、後段の
> groundedness が条文からほぼ必ず「支持される」と判定してしまう。姉妹リポジトリの
> 実測 2026-08-31 では支持率 1.00 で **「自動判定に失敗したため要確認」と書かれた指摘が
> 「確定」バッジ**で表示された（適正な LP でも 9 件中 8 件）。`verdict is None` の
> ときは status の上限を `review_required` に留める。

#### `_document_segment`

```python
def _document_segment(document: str) -> Segment
```

| 項目 | 内容 |
|------|------|
| **Input** | `document`: 文書全体 |
| **Process** | `Segment(segment_id=DOCUMENT_SEGMENT_ID, text=document, start=0, end=len(document), kind="document")` を作る |
| **Output** | `Segment` |

> 📝 **`result.segments` には入れない。** UI のセグメント一覧は**実際の分割結果だけ**を見せる。
> これは表記漏れ（`always_check`）の判定にだけ使う擬似セグメントである。

#### `_is_too_broad`

```python
def _is_too_broad(excerpt: str, document: str) -> bool
```

| 項目 | 内容 |
|------|------|
| **Input** | `excerpt`（LLM が返した該当箇所）、`document`（文書全体） |
| **Process** | `document` が空なら `False`。**割合**（`DOCUMENT_EXCERPT_MAX_RATIO`）と**絶対値**（`DOCUMENT_EXCERPT_MAX_CHARS`）の 2 つの上限を **or** で判定する |
| **Output** | `bool`: 広すぎるなら `True` |

> ⚠️ **表記漏れの指摘は特定の 1 箇所を指すためのもの。**
> 文書の大半を占める excerpt は**位置を示せていない**（＝ポインタとして機能していない）。

> ⚠️ **2 つの上限を or で見る理由 — 片方だけでは取りこぼす。**
>
> | 上限 | 効く場面 | 実測 |
> |---|---|---|
> | 割合 | 短い文書 | 8 行の LP で **7 行ぶん（約 0.87）**が返ってきた。絶対値だけだと 140 文字は許容範囲に見える |
> | 絶対値 | 長い文書 | 5,000 文字の LP に対し 1,000 文字の excerpt は割合では 0.2 だが、**直す場所としては役に立たない** |

#### `_decide_review_action`

**概要**: 指摘の内容から実行アクションを決める。

```python
def _decide_review_action(result: ReviewResult) -> Optional[ActionRequest]
```

| 項目 | 内容 |
|------|------|
| **Input** | `result: ReviewResult` |
| **Process** | 1. 指摘ゼロ → `None`<br>2. high が 1 件以上 → `escalate_to_human`（**承認不要**）<br>3. それ以外 → `create_ticket`（要承認） |
| **Output** | `Optional[ActionRequest]` |

**戻り値例**:
```python
ActionRequest(action_type="escalate_to_human", args={...}, requires_confirmation=False)
ActionRequest(action_type="create_ticket", args={...}, requires_confirmation=True)
```

> **`escalate_to_human` を承認不要にする理由**: 引き継ぎそのものなので、承認待ちで
> タイムアウトして宙に浮くのを防ぐ（Support の `_decide_action` と同じ考え方）。

#### `_web_crosscheck`

**概要**: `web_check=True` のルールについて法改正・ガイドライン更新を確認する。

| 項目 | 内容 |
|------|------|
| **Input** | `tool_registry`, `findings: List[ReviewFinding]`, `ruleset: RuleSet`, `log: Callable` |
| **Process** | ルールごとに 1 回だけ `web_search` を実行し、`finding.web_checked` を立てる |
| **Output** | `bool`: Web を実際に使ったか |

> ⚠️ **Web を根拠に新しい指摘は作らない。** 出典の信頼性を担保できないため、
> 確認した事実を記録するだけで判定は変えない。

---

## 5. 設定・定数

### 5.1 ステップ ID

```python
REVIEW_STEP_IDS = (
    "ruleset",    # S1 RuleSet 適用
    "segment",    # ① 文書分割
    "retrieve",   # ② 規程検索
    "detect",     # ③ 違反候補の二段判定
    "ground",     # ④ 指摘の根拠検証
    "suppress",   # ④' 誤検知抑止 + 救済
    "web",        # ⑥ 法改正の裏取り
    "severity",   # ⑤ 重大度の確定
    "action",     # ⑦ レポート → HITL → 実行
)
```

この並びが**実行順**であり、UI のタイムライン表示と 1:1 対応する
（`frontend/src/state/reviewReducer.ts` の `REVIEW_STEP_IDS`）。

### 5.2 ① Segment の分割パターン

文書分割は **LLM を使わない決定的な処理**で、原文オフセットを保持する（`split_segments()`）。
行の種別はこの 3 つの正規表現だけで決まる。

| 定数 | パターン | 役割 |
|------|----------|------|
| `_LIST_RE` | `^\s*(?:[・\-*＊]\|[0-9０-９]+[.)．）])` | 箇条書きの行頭（`・` `-` `*` `＊` と、半角/全角の数字＋`.` `)` `．` `）`）。**1 行 1 セグメント**にする |
| `_HEADING_RE` | `^\s*(?:#{1,6}\s\|[■◆●▼【])` | 見出しの行頭（Markdown の `#`〜`######` と `■ ◆ ● ▼ 【`）。同じく 1 行 1 セグメント |
| `_SENTENCE_END_RE` | `[。！？!?]` | 日本語・英語の文末。`MAX_SEGMENT_CHARS`（400）を超える段落をここで再分割する |

> 📝 全角文字を明示的に含めている点に注意（`＊` / `０-９` / `．` / `）` / `！？`）。
> 日本語の文書は全角で書かれることが多く、半角だけでは箇条書きも文末も取りこぼす。

### 5.3 組合せ爆発ガード

| 定数 | 値 | 目的 |
|------|-----|------|
| `MAX_SEGMENTS` | `200` | セグメント数の上限。超過分は切り捨てて `truncated=True` |
| `MAX_LLM_CALLS` | `300` | 第2段の呼び出し上限。到達したら打ち切る |
| `config.cost.per_review_limit_usd` | `3.0` | 1 文書の LLM 代の上限（USD）。達したら残りを判定せず `truncated=True`（指摘にはしない） |
| `MAX_SEGMENT_CHARS` | `400` | これを超える段落は文末で再分割 |
| `RETRIEVE_LIMIT` | `5` | ② のセグメントあたり取得件数 |

> ⚠️ **これは必須のガードである。** 200 セグメント × 23 ルールを無条件に第2段へ流すと
> 4,600 回の LLM 呼び出しになる。第1段のキーワードフィルタが効くので実際はこの 1〜2 割だが、
> 上限を置かずに本番投入してはならない。入力段では `schemas.MAX_DOCUMENT_CHARS`（50,000）が
> 二重に効く。

### 5.4 並列数と Web 裏取りの待ち時間

| 定数・関数 | 既定 | 環境変数 | 不正値・範囲外のとき |
|---|---|---|---|
| `DEFAULT_JUDGE_WORKERS` / `_judge_workers()` | `4` | `GRACE_REVIEW_WORKERS` | 数値でない・空 → 既定の `4`。0 以下 → `1`（完全に直列） |
| `CACHE_WARMUP_TIMEOUT` | `10.0` 秒 | — | 定数（環境変数では変えられない）。下の説明を参照 |
| `DEFAULT_WEB_TIMEOUT` / `_web_timeout()` | `5.0` 秒 | `GRACE_REVIEW_WEB_TIMEOUT` | 数値でない・空・0 以下 → 既定の `5.0`（無制限にしない） |

> 💡 **③ Detect は先頭の 1 件だけ先に送る**（`_detect_after_warmup`）。共通の指示文のキャッシュは 1 件目の応答が始まってから使えるので、
> 同時に送ると並列数ぶんだけ割高な書き込みになる。残りは 1 件目の応答か `CACHE_WARMUP_TIMEOUT` の早いほうまで待つ。
> 2026-12-18 の実測で、1 本あたりの費用は $0.043 → $0.019、時間は 6.0 秒 → 5.9 秒（[`eval_review.md`](../../../../scripts/docs/eval_review.md) §7）。

```python
import os
from backend.app.core import review_agent as ra

for v in ("8", "0", "abc"):
    os.environ["GRACE_REVIEW_WORKERS"] = v
    print("workers", repr(v), ra._judge_workers())
os.environ["GRACE_REVIEW_WEB_TIMEOUT"] = "0"
print("timeout", ra._web_timeout())

# 実行結果（2026-10-11）:
# workers '8' 8
# workers '0' 1
# workers 'abc' 4
# timeout 5.0
```

> ⚠️ `_judge_workers()` の docstring は「不正値・0 以下は既定値ではなく直列（1）へ倒す」と書くが、実装は**数値でないときは既定の 4**、
> 0 以下のときだけ 1 である（上の実行結果）。上げすぎると API のレート制限に当たる。
> Web 裏取りの 5 秒は実測から決めた値（返る検索は 0.16〜1.7 秒、遅い検索は 14.8 秒以上で中間が無い。コードのコメント）。

### 5.5 ③ Detect の補い（文字列の事実・文書の文脈）

| 定数 | 値 | 用途 |
|---|---|---|
| `_MISSING_SHIPPING` | `DetectVerdict(violates=True, message="購入時の送料（…）が広告文に書かれていません。…", suggestion="「送料: 〇〇円」または「送料無料」…")` | `_apply_missing_fact()` が LLM の「違反なし」を置き換える判定（tokusho-01） |
| `DOCUMENT_CONTEXT_CHARS` | `600` | `_document_context()` が添える本文の上限。超えたら `…（以下略）` を付けて切る |

- `_apply_missing_fact(rule, document, verdict)` は、`rule.missing_fact_check == "purchase_shipping"` で、LLM が「違反なし」と答え、
  `review_facts.purchase_shipping_shown(document)` が `False` のときだけ `(_MISSING_SHIPPING, 説明)` を返す。LLM が違反ありとした・
  判定に失敗した（`verdict is None`）ときは補わない（[`review_facts.md`](review_facts.md)）。
- `_document_context(document, title)` は `題名: …`（題名が空・`無題` なら付けない）と冒頭 600 文字を返す。段落だけでは商品の種類が分からず、
  食品のルールで化粧品を指摘していた（実測 2026-10-02・grace_v2_local のローカル LLM）ため、判定材料として添える。

---

## 6. 使用例

### 6.1 基本ワークフロー（Web API 経由）

```python
# api/review.py がこの形で呼ぶ
from backend.app.core.jobs import job_manager
from backend.app.core.review_agent import ReviewParams

job = job_manager.start(ReviewParams(
    document=request.document,
    document_title=request.document_title,
    ruleset=request.ruleset,
    use_web=request.use_web,
    do_action=request.do_action,
    dry_run=request.dry_run,
    verbose=request.verbose,
    separate_page=request.separate_page,
))
# → jobs.py が params の型から _review_runner を解決して実行する
```

### 6.2 応用ワークフロー（イベントを直接受ける）

```python
from backend.app.core.review_agent import run_review_agent_core

steps = []

def on_event(event):
    if event.type == "step":
        steps.append((event.step, event.status))
    elif event.type == "log":
        print(event.message)

result = run_review_agent_core(
    open("lp_draft.txt").read(),
    document_title="春キャンペーンLP案",
    ruleset="ec_ad",
    use_web=False,
    verbose=True,
    emit=on_event,
)

if result is None:
    print("ANTHROPIC_API_KEY が未設定です")
else:
    print(_build_report(result))   # Markdown のレポート
```

---

## 7. エクスポート

`__all__` は定義していない。外部から参照される公開要素は以下。

| 要素 | 種別 | 主な参照元 |
|---|---|---|
| `ReviewParams` | dataclass | `api/review.py` |
| `ReviewResult` / `ReviewFinding` / `Segment` / `FindingSummary` | dataclass | テスト |
| `review_result_to_dict()` | 関数 | `_review_runner` |
| `run_review_agent_core()` | 関数 | `_review_runner` / テスト |
| `split_segments()` | 関数 | テスト |
| `REVIEW_STEP_IDS` | タプル | フロントの `reviewReducer` と対応 |

**import 副作用**: 本モジュールを import すると `register_runner(ReviewParams, _review_runner, "review")`
が実行される。これは仕様であり、`ReviewParams` を使う側は必ず本モジュールを import するため
登録漏れが起きない設計になっている。

---

## 8. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-07-29 | 初版作成（GRACE-Review STEP4・PR #40 に対応） |
| 1.1 | 2026-09-04 | AST 照合で未記載だった `_document_segment` / `_is_too_broad` を追加（`4e4607d`） |
| 1.2 | 2026-09-15 | **① Segment の分割パターン 3 件（`_LIST_RE` / `_HEADING_RE` / `_SENTENCE_END_RE`）を §5.2 として追加**。`split_segments()` が「LLM 不使用・決定的・原文オフセット保持」であることは書かれていたが、**行の種別を実際に決めている正規表現が未記載**で、どの記号を箇条書き・見出しとみなすかを本書から読み取れなかった。全角（`＊` / `０-９` / `．` / `）` / `！？`）を明示的に含めている点も注記。旧 §5.2 は §5.3 へ繰り下げ |
| 1.3 | 2026-09-15 | **§4.1「使用例」を新設**（2026-09-15）。ドキュメント規約 `a_class_method_md_format.md` §6.1 が IPO 詳細セクションの冒頭に必須としている代表ワークフローが欠落していた。① 文書分割（LLM 不要・決定的）、ステップ ID と実行順の 2 本を追加し、**実行して出力を確認した**（外部依存が要る例はその旨を明記）。旧 §4.1〜§4.3 は §4.2〜§4.4 へ繰り下げ |
| 1.4 | 2026-09-16 | 3 階建て再編（`reference/` へ移設）に伴い、冒頭へ**位置づけと上位文書への導線**を追加した |
| 1.5 | 2026-09-24 | 目次の §5.2 へのリンクが見出しの丸数字（①）を含むアンカーと一致せず切れていたのを修正 |
| 1.6 | 2026-10-10 | テストの所在を `backend/tests/` からリポジトリ直下の `tests/` へ移したのに追随（パス・コマンド・import の表記） |
| 1.7 | 2026-10-11 | `backend/docs/reference/core_review_agent.md` から移した（`a_cross_doc_md_format.md` §1.1.2。リンクを付け替えた）。§4.1.1 に `run_review_agent_core()` をテストと同じスタブで 1 周流す例を追加し（以前は入口の例が無かった）、既存の 2 例を 4.1.2・4.1.3 へ繰り下げた。すべて実行して確かめた。未記載だった 10 シンボル（`_Job` / `_Judged`・`DEFAULT_JUDGE_WORKERS` / `_judge_workers`・`DEFAULT_WEB_TIMEOUT` / `_web_timeout`・`_MISSING_SHIPPING` / `_apply_missing_fact`・`DOCUMENT_CONTEXT_CHARS` / `_document_context`）を §3・§5.4・§5.5 に追加した。`_judge_workers()` の docstring と実装の食い違い（数値でないときは直列ではなく既定の 4）を実行で確かめて注記 |
| 1.8 | 2026-10-12 | backend/docs/ の横断文書の廃止（2026-10-12）に追随し、参照先を backend/app/docs/README_app.md・backend/app/api/docs/README_api.md・backend/app/core/docs/core_process_flow.md などへ付け替えた |
| 1.9 | 2026-10-12 | backend/docs/testing.md を直下 docs/testing.md へ、例文の実行ログを docs/examples/ へ移したのに追随（参照の付け替え） |
| 1.10 | 2026-10-14 | dry-run（副作用なし）では HITL CONFIRM を求めないようにした（grace_v2_local から移植・ActionBackend.has_side_effects）のに追随 |
| 1.11 | 2026-10-14 | 索引の改名（backend/app/docs/README_app.md → README_backend_app.md）に合わせて参照を付け替えた |
| 1.12 | 2026-12-16 | `ReviewResult.usage`（LLM のトークン・料金）と、実行ログの `[usage]` 行の追加に追随 |
| 1.13 | 2026-12-17 | LLM 代の上限（`per_review_limit_usd`）で残りの判定をやめ、`truncated` にするようになったのに追随 |
| 1.14 | 2026-12-18 | ③ Detect の先頭の 1 件だけを先に送り、残りがプロンプトキャッシュを使えるようにした（§5.4・`CACHE_WARMUP_TIMEOUT`） |
| 1.15 | 2026-12-20 | `ReviewResult.security_notes` を追加。広告文に AI への命令のような文があれば警告する（`grace/docs/untrusted.md`） |
| 1.16 | 2026-12-23 | `separate_page`（引数・`ReviewParams`）と `ReviewResult.review_notes`・`_separate_page_notes()` を追加。`run_review_agent_core` の引数表に抜けていた `model` を足した |

---

## 付録: 依存関係図

```mermaid
flowchart LR
    RA["core/review_agent.py"]
    JOBS["core/jobs.py"]
    RG["core/review_gates.py"]
    RS["core/rulesets.py"]
    SA["core/support_agent.py"]
    VT["core/verticals.py"]
    GR["grace"]
    GC["grace.confidence"]
    SACT["support_actions.py"]
    API["api/review.py"]

    RA --> JOBS
    RA --> RG
    RA --> RS
    RA --> SA
    RA --> VT
    RA --> GR
    RA --> GC
    RA --> SACT
    API --> RA
    API --> JOBS
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class RA,JOBS,RG,RS,SA,VT,GR,GC,SACT,API default
```

`jobs.py` から `review_agent.py` への矢印は**存在しない**（runner は登録テーブル経由）。
これにより循環 import が構造的に発生しない。
