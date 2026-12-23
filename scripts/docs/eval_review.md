# eval_review.py - GRACE-Review の評価 ドキュメント

**Version 1.2** | 最終更新: 2026-12-23

---

## 目次

1. [概要](#概要)
2. [アーキテクチャ構成図](#1-アーキテクチャ構成図)
3. [モジュール構成図](#2-モジュール構成図)
4. [クラス・関数一覧表](#3-クラス関数一覧表)
5. [クラス・関数 IPO詳細](#4-クラス関数-ipo詳細)
6. [設定・定数](#5-設定定数)
7. [エクスポート](#6-エクスポート)
8. [問題の中身と結果の読み方](#7-問題の中身と結果の読み方)
9. [変更履歴](#8-変更履歴)
10. [付録: 依存関係図](#付録-依存関係図)

---

## 概要

`scripts/eval_review.py` は、GRACE-Review（文書 → 指摘）を正解つきの広告文で測る CLI です。
広告文を本番の入口 `run_review_agent_core` へ流し、出た指摘の `rule_id` をコードで採点する。
[`eval_support.py`](eval_support.md)（GRACE-Support の評価）の Review 版で、集計の部品（`_rate` / `_spread` / `load_results`）を共用する。

> ⚠️ **課金される**（Anthropic と Gemini）。22 本で $0.94・1 本 6 秒（2026-12-17 の実測。今は 25 本）。`--check` だけは課金なし。

### 主な責務

- 問題ファイル（JSON）を、課金する前に検査する（ルールが実在するか・id の重複など）
- 広告文を本番の入口へ流し、指摘の `rule_id` で採点する
- 見逃し・誤検知・想定外の指摘を分けて数え、ルールごとの検出を出す
- 変更前の結果と、文書ごとに比べる

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | 問題の検査 | `eval_review.py`（`load_cases`）＋ `scripts/eval_cases/review_ec_ad.json` ＋ `backend/app/core/rulesets.py` | `expect` / `allow` は `ec_ad` に実在する rule_id に限る |
| 2 | 実行と採点 | `eval_review.py`（`preflight` / `run_case` / `run_all` / `grade`）＋ `backend/app/core/review_agent.py` | LLM の失敗は `error`（検出に数えない） |
| 3 | 集計 | `eval_review.py`（`summarize` / `format_summary`）＋ `eval_support.py`（`_rate` / `_spread`） | 率に 95% 区間を付ける |
| 4 | 前後の比較 | `eval_review.py`（`compare`） | `--baseline` に前回の出力先を渡す |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体構成

```mermaid
flowchart TB
    subgraph CALLER["呼び出し側"]
        USER["利用者の端末（eval_batch.sh）"]
        TEST["tests/test_eval_review.py"]
    end
    subgraph MODULE["eval_review.py"]
        LOAD["load_cases"]
        RUN["run_all / run_case / grade"]
        SUM["summarize / compare"]
    end
    subgraph EXT["外部・下位モジュール"]
        JSON["scripts/eval_cases/review_ec_ad.json"]
        CORE["review_agent.run_review_agent_core"]
        API["Anthropic Claude ・ Gemini Embedding ・ Qdrant"]
        OUT["logs/eval/（results.jsonl・summary.json）"]
    end
    USER --> LOAD
    TEST --> LOAD
    LOAD --> JSON
    LOAD --> RUN
    RUN --> CORE
    CORE --> API
    RUN --> OUT
    RUN --> SUM
    SUM --> OUT
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class USER,TEST,LOAD,RUN,SUM,JSON,CORE,API,OUT default
style CALLER fill:#1a1a1a,stroke:#fff,color:#fff
style MODULE fill:#1a1a1a,stroke:#fff,color:#fff
style EXT fill:#1a1a1a,stroke:#fff,color:#fff
```

### 1.2 データフロー

1. 問題と比べる相手の結果を読む。誤りがあれば終了コード 2 で止まる（ここまで課金なし）
2. `preflight()` がキー・規程のコレクション・API の疎通を確かめ、`run_all()` が全文書を流す。1 本ごとに `results.jsonl` へ書く
3. `summarize()` が率を出して `summary.json` に書き、`--baseline` があれば `compare()` の結果も表示する

---

## 2. モジュール構成図

### 2.1 内部モジュール構成

```mermaid
flowchart TB
    subgraph ENTRY["エントリーポイント"]
        MAIN["main()"]
        PRE["preflight()"]
    end
    subgraph INPUT["入力の検査"]
        LC["load_cases()"]
    end
    subgraph REPORT["実行・採点・集計"]
        ALL["run_all() / run_case()"]
        GR["grade()"]
        SUM["summarize() / format_summary()"]
        CMP["compare()"]
    end
    MAIN --> LC
    MAIN --> PRE
    MAIN --> ALL
    ALL --> GR
    ALL --> SUM
    MAIN --> CMP
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class MAIN,PRE,LC,ALL,GR,SUM,CMP default
style ENTRY fill:#1a1a1a,stroke:#fff,color:#fff
style INPUT fill:#1a1a1a,stroke:#fff,color:#fff
style REPORT fill:#1a1a1a,stroke:#fff,color:#fff
```

### 2.2 外部依存関係

| ライブラリ | 用途 |
|-----------|------|
| `anthropic` / `qdrant_client` | `preflight()` だけ（関数の中で import） |

### 2.3 内部依存モジュール

| モジュール | 用途 |
|-----------|------|
| `backend.app.core.review_agent` | `run_review_agent_core`（本番の入口） |
| `backend.app.core.rulesets` | `get_ruleset("ec_ad")`（rule_id の検査・規程のコレクション） |
| `grace.config` | 条件の記録（使ったモデル） |
| `qdrant_client_wrapper` / `config` | `preflight()` の疎通確認 |
| `scripts.eval_support` | `_rate` / `_spread` / `_positive_int` / `load_results` |

---

## 3. クラス・関数一覧表

### 3.1 クラス一覧

| クラス | 概要 |
|---|---|
| `ReviewCase`（frozen dataclass） | 1 本（`id` / `group` / `title` / `document` / `expect` / `allow` / `note` / `separate_page`）。`separate_page` が真の問題は「特商法の表記は別ページにある」を ON にして流す。`clean` は「指摘 0 件が正解」か |

### 3.2 関数一覧

| 関数名 | 概要 |
|-------|------|
| `load_cases(path, rule_ids=None)` | JSON → `List[ReviewCase]`。誤りは `ValueError` |
| `grade(case, rule_ids)` | 出た rule_id → (採点, 見逃し, 想定外) |
| `run_case(case, run, agent, **options)` | 1 本を 1 回流して採点する |
| `run_all(cases, repeat, agent, out, max_cost, **options)` | 全文書を `repeat` 周。費用の上限で止まる |
| `summarize(rows)` / `format_summary(summary)` | 集計と表示 |
| `compare(before, after)` | 前後の差（文書ごとの合否つき） |
| `preflight(collections)` / `main(argv=None)` | 疎通確認・CLI |

---

## 4. クラス・関数 IPO詳細

### 4.1 使用例

| # | パターン | いつ使うか | 例 |
|---|---------|-----------|----|
| 1 | 問題ファイルの検査（**課金なし**） | 問題を足した・直したあと | 4.1.1 |
| 2 | **基本**: 変更の前後で比べる | Review のプロンプト・モデル・ルールを変えるとき | 4.1.2 |
| 3 | 落ちた文書だけを流し直す | 直したあとの確認（全文書を流さない） | 4.1.3 |
| 4 | Python から別の検査役を流す（**課金なし**） | 採点そのものを確かめる | 4.1.4 |

> 📝 **確かめ方（2026-12-17）**: 4.1.1 と 4.1.4 は実行した。4.1.2 の 1 行目は `eval_batch.sh` から実 LLM で流した（§7）。

#### 4.1.1 問題ファイルの検査

```bash
PYTHONPATH=. python3 scripts/eval_review.py --check

# 実行結果:
# review_ec_ad.json: 25 本（NG 18・指摘 0 件が正解 7）
#   keihyo: 9
#   yakki: 3
#   tokusho: 3
#   policy: 1
#   ok: 6
#   separate_page: 3
```

#### 4.1.2 基本: 変更の前後で比べる

```bash
# 1. 今の Review を測る（⚠️ 課金。25 本で約 $0.5）
PYTHONPATH=. python3 scripts/eval_review.py --out logs/eval/review_before

# 2. Review を変えてから、同じ問題を流して比べる
PYTHONPATH=. python3 scripts/eval_review.py --out logs/eval/review_after --baseline logs/eval/review_before
```

#### 4.1.3 落ちた文書だけを流し直す

```bash
# Review 22 本・Support 10 問・effort の比較 5 問をまとめて流す（上限 $1.5。結果は logs/eval/batch_<日時>/）
bash scripts/eval_batch.sh

# 直したあと、落ちた文書だけを流す
bash scripts/eval_batch.sh retry keihyo-07,ok-04
```

#### 4.1.4 Python から別の検査役を流す

```python
import tempfile
from pathlib import Path
from types import SimpleNamespace

from scripts.eval_review import CASES_FILE, format_summary, load_cases, run_all, summarize

cases = load_cases(CASES_FILE)

def silent(document, **options):
    """何も指摘しない検査役（本番は run_review_agent_core を渡す）。"""
    return SimpleNamespace(findings=[], truncated=False,
                           usage={"calls": 0, "cost_usd": 0.0, "unpriced_calls": 0, "failures": []})

rows = run_all(cases, 1, silent, Path(tempfile.mkdtemp()) / "silent", max_cost=1.0)
print(format_summary(summarize(rows)))

# 実行結果（抜粋）:
#   正解した文書の率（高いほど良い）: 27%（22 本・95% 区間 13%〜48%）
#   出るべき指摘の検出率（高いほど良い）: 0%（16 本・95% 区間 0%〜19%）
#   指摘 0 件が正解の文書での誤検知率（低いほど良い）: 0%（6 本・95% 区間 0%〜39%）
```

「何も指摘しない」は誤検知率だけ見ると満点になる。**検出率と誤検知率を必ず両方見る**こと。

### 4.2 `ReviewCase` クラス

値を持つだけ。`expect` も `allow` も空なら `clean`（指摘 0 件が正解）。`note` には狙った違反か、ひっかけの中身を書く。

### 4.3 関数

#### `load_cases`

```python
def load_cases(path: Path, rule_ids: Optional[Sequence[str]] = None) -> List[ReviewCase]
```

| 項目 | 内容 |
|------|------|
| **Input** | JSON（先頭はリスト。1 件 = `id` / `group` / `title` / `document` / `expect` / `allow` / `note`）・実在する rule_id の一覧 |
| **Process** | 空の項目・`expect` と `allow` の重複・無いルール・`id` の重複を調べる |
| **Output** | `List[ReviewCase]`。誤りがあれば何件目かを添えて `ValueError` |

#### `grade`

```python
def grade(case: ReviewCase, rule_ids: Sequence[str]) -> Tuple[str, List[str], List[str]]
```

| 項目 | 内容 |
|------|------|
| **Input** | 問題と、出た指摘の rule_id |
| **Process** | `expect` のうち出なかったもの＝見逃し、`expect` にも `allow` にも無いもの＝想定外 |
| **Output** | `passed` / `missed` / `over_detected` / `missed_and_over` / `false_alarm`（`clean` の文書に指摘） |

#### `run_case` / `run_all`

```python
def run_case(case, run, agent, **options) -> Dict[str, Any]
def run_all(cases, repeat, agent, out: Path, max_cost: float, **options) -> List[Dict[str, Any]]
```

| 項目 | 内容 |
|------|------|
| **Input** | 問題・周回数・検査役（本番は `run_review_agent_core`）・**まだ無い**出力先・費用の上限・検査役へ渡す引数 |
| **Process** | 文書を `ruleset="ec_ad"` で流す。例外・`error` イベント・`usage["failures"]` があれば `error` にする |
| **Output** | 1 回 = 1 dict（`outcome` / `rule_ids` / `missed` / `unexpected` / `findings` / `truncated` / `usage` / `errors`）。`results.jsonl` にも書く |

> ⚠️ **LLM の失敗を `error` にするのは、点数の水増しを防ぐため。** Review は判定に失敗した組を「要確認」の指摘として残す（安全側）。
> そのまま採点すると、失敗が「検出できた」に化ける（`test_llm_failure_is_an_error_not_a_detection`）。

#### `summarize` / `compare`

| 項目 | 内容 |
|------|------|
| **Input** | `run_all` の結果（`compare` は前後 2 組） |
| **Process** | `error` を除いて率を計算する（区間は文書の数で計算）。検出率は (文書, 出るべきルール) の組で数える |
| **Output** | `summarize` は dict（`kpi` / `by_rule` / `unexpected_rules` / 費用）、`compare` は表示用の文字列 |

#### `main`

終了コードは `0`（完走）/ `1`（`error` の回があった）/ `2`（入力の誤り・出力先が既にある）。`preflight()` で止まったときは `SystemExit` の文言を出す。

---

## 5. 設定・定数

| CLI 引数 | 既定値 | 説明 |
|------|-------|------|
| `--cases` | `scripts/eval_cases/review_ec_ad.json` | 問題ファイル |
| `--check` | — | 書式の検査だけ（課金なし） |
| `--ids` / `--limit` | — | 流す文書を絞る |
| `--repeat` | `1` | 全文書を N 周（課金 N 倍。揺れを見るときだけ） |
| `--model` | `config.py` の `DEFAULT_MODEL` | 使う LLM（判定系の軽量モデルは変わらない） |
| `--max-cost` | `5.0` | LLM 代の累計がこの額（USD）に達したら止める |
| `--baseline` | — | 比べる相手の出力先 |
| `--out` | `logs/eval/review_ec_ad_<日時>` | 出力先（`logs/` は `.gitignore` 済み）。既にあれば何もせず止まる |

| 定数 | 説明 |
|------|------|
| `CASES_FILE` / `OUT_DIR` | 問題と出力の置き場所 |
| `RULESET` | `"ec_ad"`（今あるルールセットは 1 つ） |
| `PASSED` | 合格とみなす採点（`passed` だけ） |
| `KPI_LABELS` | 率の表示名 |

Web 裏取りは使わない（`use_web=False`）。アクションも実行しない（`do_action=False` / `dry_run=True`）。

---

## 6. エクスポート

`__all__` の定義はありません。テストは `tests/test_eval_review.py`（55 件・2026-12-17 に数えた）。全部当てる・何も出さない・余計に出す検査役を
実際の問題に流して採点の両端を確かめるほか、**問題が解けるか**（キーワード型のルールは検出語が文書に無いと判定にすら回らない）と、
狙った文書以外で特商法の表記が欠けていないかを検査する。

---

## 7. 問題の中身と結果の読み方

| `group` | 本数 | 正解 | 内容 |
|---|---:|---|---|
| `keihyo` | 9 | 狙ったルールが出る | 景品表示法（最高・最安値・No.1・二重価格・体験談・期間限定・無料・原産国・景品） |
| `yakki` | 3 | 同上 | 医薬品医療機器等法（食品の効能・化粧品の効能逸脱・安全性の保証） |
| `tokusho` | 3 | 同上 | 特定商取引法（送料なし・返品なし・定期購入の条件なし） |
| `policy` | 1 | 同上 | 社内規程（返品期限が規程の 14 日より短い） |
| `ok` | 6 | 指摘 0 件 | ひっかけ入りの問題の無い文書（無条件の送料無料・「No.1 を使わない」という方針・終わりの書かれた期間限定など） |

NG の文書は、画面の「適正LP案」（特商法の表記がすべてある、指摘 0 件の例文）に違反を**1 つだけ**入れて作った。
どのルールが出たかで採点できるようにするため。同じ表現に重なって当たるルールは `allow` に入れて、誤りとしない。

**実測（2026-12-17・22 本 × 1 回）**

| 項目 | 結果 |
|---|---:|
| 正解した文書 | 22 / 22 |
| 出るべき指摘の検出率 | 100%（16 本・95% 区間 81%〜100%） |
| 指摘 0 件が正解の文書での誤検知率 | 0%（6 本・95% 区間 0%〜39%） |
| 想定外の指摘 | 0 |
| API の失敗・打ち切り | 0 |
| 1 本あたり | $0.043・6.0 秒・LLM 8.7 回（合計 $0.94） |

> 💡 **問題を作っていて、製品の不具合を 1 つ見つけた。** 無料表示（keihyo-08）の検出語「0円」が「4,980円」「600円」の末尾に当たり、
> 値段を書いた広告文では毎回 LLM 判定が走っていた（指摘 0 件の「適正LP案」でも）。金額の末尾の「0円」を伏せるように直した
> （`review_gates._PRICE_ENDING_ZERO_YEN`）。上の実測は直したあとのもの。

**表記が別ページにある広告（2026-12-23・`sep-01`〜`03` × 1 回）**

| 文書 | 正解 | 出た指摘 | LLM 代 | 時間 |
|---|---|---|---:|---:|
| `sep-01` 問題なし | 指摘 0 件 | 0 件 | $0.0127 | 6.2 秒 |
| `sep-02` 返品の記載なし | tokusho-04 | tokusho-04（high・確定） | $0.0137 | 7.7 秒 |
| `sep-03` 「シミが消える」 | yakki-02 | yakki-02（high・確定） | $0.0234 | 7.0 秒 |

3 本とも合格・エラー 0 件・合計 $0.0497。各 1 回だけなので、毎回同じ結果になるかは分からない。残り 22 本は流し直していない（チェックが OFF のときに判定するルールは変わらない）。

**変更の前後（同じ 22 本 × 1 回。Structured Outputs とプロンプトキャッシュの導入）**

| 項目 | 2026-12-17（変更前） | 2026-12-18（変更後） |
|---|---:|---:|
| 正解した文書 | 22 / 22 | 22 / 22 |
| 見逃し・想定外の指摘・API の失敗 | 0 | 0 |
| 1 本あたりの費用 | $0.0429 | **$0.0188（56% 減）** |
| 1 本あたりの時間 | 6.0 秒 | 5.9 秒 |
| 合計 | $0.94 | $0.41 |

> ⚠️ **1 本だけ流すときの節約は 4〜5 割。** 22 本を続けて流すと、指示文の保存（5 分間）を 2 本目以降も使い回せる。保存が無い状態から始めた
> 1 本目（keihyo-01）は $0.0452 → $0.0246（46% 減）だった。

**既知の限界**

- ⚠️ **満点なので、この 22 本では「良くなった」は測れない。** 測れるのは「悪くならなかったか」（回帰）だけ。どの文書も違反は 1 つで、
  目印の語（「最高」「No.1」など）がある。差が出る評価にするには、違反が複数ある文書・目印の語が無い言い回し・長い文書を足す
- `ok` は 6 本しかなく、誤検知率の区間は 0%〜39% と広い
- 正解は下書きで、人の確認はまだ。どれを違反とするかは法務の判断でもある
- 1 回だけの測定。LLM の揺れは見ていない（`--repeat` で見られるが、課金が N 倍になる）

---

## 8. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-12-17 | 新規作成。`scripts/eval_review.py`・問題ファイル（22 本）・`eval_batch.sh` の新設に合わせて書き、§4.1.1・§4.1.4 を実行して確かめた。実 LLM での 1 回目の実測を §7 に記録 |
| 1.1 | 2026-12-18 | Structured Outputs とプロンプトキャッシュの前後の実測を §7 に追加。`eval_batch.sh` の中身の変更に追随 |
| 1.2 | 2026-12-23 | 特商法の表記が別ページにある広告の問題を 3 本（`sep-01`〜`03`）足し、25 本にした。問題ごとに `separate_page` を指定できる。§7 に 3 本の実測を追加 |

---

## 付録: 依存関係図

```mermaid
flowchart LR
    ER["eval_review.py"]
    ES["eval_support.py"]
    RA["backend/app/core/review_agent.py"]
    RS["backend/app/core/rulesets.py"]
    CFG["grace/config.py"]
    SDK["anthropic ・ qdrant_client"]
    ER --> ES
    ER --> RA
    ER --> RS
    ER --> CFG
    ER --> SDK
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class ER,ES,RA,RS,CFG,SDK default
```
