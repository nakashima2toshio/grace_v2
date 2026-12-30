# eval_rag_relevance.py - 検索結果の判定だけの評価 ドキュメント

**Version 2.0** | 最終更新: 2026-12-29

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

`scripts/eval_rag_relevance.py` は、社内検索のあとの「この検索結果で質問に答えられるか」の判定（[`relevance.md`](../../grace/docs/relevance.md)）だけを、
正解つきの「質問＋検索結果」で測る CLI です。回答まで流すと検索語も回答も毎回変わるので、質問と検索結果の文を固定して判定だけを繰り返します。

> ⚠️ **課金される**（Anthropic だけ）。既定の 40 問 × 5 回 × 2 種類 = 400 回で約 $0.08・1 分ほど（2026-12-29 の実測 800 回・$0.161 から計算）。
> `--check` だけは課金なし。Qdrant と Gemini の API キーは要らない。

### 主な責務

- 問題ファイル（CSV）を、課金する前に検査する
- 前の判定と今の判定に同じ問題を繰り返し渡し、モデルの出力と時間を残す
- 「足りる」「足りない」の正解を分けて数え、先に決めた合格の基準に照らす

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | 問題の検査 | `eval_rag_relevance.py`（`load_cases`）＋ `scripts/eval_cases/rag_relevance.csv` | 空の列・値の誤り・`id` の重複をまとめて出す |
| 2 | 実行と記録 | `eval_rag_relevance.py`（`make_judge` / `run_all`）＋ `grace/relevance.py` | `current` は本番と同じ関数。前の判定は指示文と読み取りをこのファイルに残してある |
| 3 | 集計と合否 | `eval_rag_relevance.py`（`summarize` / `judge_criteria` / `format_report`） | 判定できなかった回は不正解に数える |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体構成

```mermaid
flowchart TB
    subgraph CALLER["呼び出し側"]
        USER["利用者の端末"]
        TEST["tests/test_eval_rag_relevance.py"]
    end
    subgraph MODULE["eval_rag_relevance.py"]
        LOAD["load_cases"]
        RUN["run_all（8 本ずつ並列）"]
        SUM["summarize / judge_criteria"]
    end
    subgraph EXT["外部・下位モジュール"]
        CSV["scripts/eval_cases/rag_relevance.csv"]
        REL["grace/relevance.py"]
        API["Anthropic Claude（軽量モデル）"]
        OUT["logs/eval/（results.jsonl・summary.json・prompt.txt）"]
    end
    USER --> LOAD
    TEST --> LOAD
    LOAD --> CSV
    LOAD --> RUN
    RUN --> REL
    REL --> API
    RUN --> OUT
    RUN --> SUM
    SUM --> OUT
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class USER,TEST,LOAD,RUN,SUM,CSV,REL,API,OUT default
style CALLER fill:#1a1a1a,stroke:#fff,color:#fff
style MODULE fill:#1a1a1a,stroke:#fff,color:#fff
style EXT fill:#1a1a1a,stroke:#fff,color:#fff
```

### 1.2 データフロー

1. 問題を読む。誤りがあるか、出力先が既にあれば終了コード 2 で止まる（ここまで課金なし）
2. `preflight()` がキーを確かめ、`run_all()` が「周 × 問題 × 種類」を並べて流す。1 回ごとに `results.jsonl` へ書く
3. `summarize()` が種類ごとに集計し、`judge_criteria()` が合否を出す。`summary.json` に費用も残す

---

## 2. モジュール構成図

### 2.1 内部モジュール構成

```mermaid
flowchart LR
    MAIN["main()"] --> LC["load_cases()"]
    MAIN --> MJ["make_judge()"]
    MJ --> ALL["run_all()"]
    ALL --> SUM["summarize()"]
    SUM --> JC["judge_criteria()"]
    JC --> FR["format_report()"]
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class MAIN,LC,MJ,ALL,SUM,JC,FR default
```

### 2.2 外部依存関係

標準ライブラリだけ（`concurrent.futures` で並列に呼ぶ）。

### 2.3 内部依存モジュール

| モジュール | 用途 |
|-----------|------|
| `grace.relevance` | `judge_relevance`（今の判定）/ `RELEVANCE_PROMPT`（`prompt.txt` に残す） |
| `grace.llm_compat` | `create_chat_client`（前の判定） |
| `grace.config` / `grace.usage` | 設定の複製に記録係を付け、LLM 代を数える |
| `backend.app.core.verticals` | 業界の担当範囲の文 |
| `scripts.eval_support` / `scripts.eval_no_info_judge` | `OUT_DIR`・`_positive_int` / `preflight` |

---

## 3. クラス・関数一覧表

### 3.1 クラス一覧

| クラス | 概要 |
|---|---|
| `Case`（frozen dataclass） | 1 問（`id` / `split` / `vertical` / `question` / `snippet` / `expected` / `note`） |

### 3.2 関数一覧

| 関数名 | 概要 |
|-------|------|
| `load_cases(path)` | CSV → `List[Case]`。誤りは `ValueError` |
| `make_judge(variant, config, model)` | 種類の名前 → 判定 1 回の関数 |
| `run_all(cases, repeat, judges, out, workers=8)` | 全問 × `repeat` × 種類を流す |
| `summarize(rows)` | 1 種類ぶんの集計 |
| `judge_criteria(summary, before)` | 合格の基準ごとの可否 |
| `format_report(summaries)` / `main(argv=None)` | 表示・CLI |

---

## 4. クラス・関数 IPO詳細

### 4.1 使用例

| # | パターン | いつ使うか | 例 |
|---|---------|-----------|----|
| 1 | 問題ファイルの検査（**課金なし**） | 問題を足した・直したあと | 4.1.1 |
| 2 | **基本**: 前の判定と比べる | 指示文を決めるとき | 4.1.2 |
| 3 | Python から別の判定役を流す（**課金なし**） | 採点そのものを確かめる | 4.1.3 |

> 📝 **確かめ方（2026-12-29）**: 4.1.1 と 4.1.3 は実行した。4.1.2 は、案の比較を終えて種類を 2 つにする前の形で実 LLM に流した（§7）。

#### 4.1.1 問題ファイルの検査

```bash
PYTHONPATH=. python3 scripts/eval_rag_relevance.py --check

# 実行結果:
# rag_relevance.csv: 40 問（tune 足りる 12 / 足りない 12・check 足りる 8 / 足りない 8）
```

#### 4.1.2 基本: 前の判定と比べる

```bash
# ⚠️ 約 $0.08
PYTHONPATH=. python3 scripts/eval_rag_relevance.py

# 今の判定だけを測る（指示文やモデルを変えたとき。約 $0.05）
PYTHONPATH=. python3 scripts/eval_rag_relevance.py --variants current
```

#### 4.1.3 Python から別の判定役を流す

```python
import tempfile
from pathlib import Path

from scripts.eval_rag_relevance import CASES_PATH, judge_criteria, load_cases, run_all, summarize

# いつも「足りる」と答える判定役（本番は make_judge("current", config, model) を渡す）
judges = {"always": lambda case: (True, "")}
rows = run_all(load_cases(CASES_PATH), 1, judges, Path(tempfile.mkdtemp()))
summary = summarize(rows)
print(summary["sufficient"], summary["insufficient"])
print([label for label, ok in judge_criteria(summary, None) if not ok])

# 実行結果:
# 1 0
# ['「足りない」の正解が 95% 以上']
```

### 4.2 `Case` クラス

値を持つだけ。`snippet` は `Executor._format_rag_snippet()` で整形した文で、改行を含む。

### 4.3 関数

#### `make_judge`

```python
def make_judge(variant: str, config: Any, model: str) -> Judge
```

| 項目 | 内容 |
|------|------|
| **Input** | `before` / `current`・設定・モデル名 |
| **Process** | `before` は YES / NO を答えさせ、返事に `YES` があるかを見る。`current` は `judge_relevance()` を呼ぶ |
| **Output** | `Case` を受けて `(足りるか。判定できなければ None, モデルの出力)` を返す関数 |

> 📝 前の判定は、空の返事と例外を「足りる」とみなしていた。評価では `error` に分けて数える。

#### `run_all`

```python
def run_all(cases, repeat, judges, out: Path, workers=8) -> List[Dict[str, Any]]
```

| 項目 | 内容 |
|------|------|
| **Input** | 問題・周回数・種類ごとの判定・**作成済みの**出力先・同時に呼ぶ数 |
| **Process** | 種類を交互に並べて流す（API の混み具合が 1 種類に偏らないように） |
| **Output** | 1 回 = 1 dict（`variant` / `id` / `split` / `run` / `expected` / `verdict` / `seconds` / `output`）。並列でも順番は問題の順 |

#### `summarize` / `judge_criteria`

| 項目 | 内容 |
|------|------|
| **Input** | 1 種類ぶんの `run_all` の結果 ／ その集計と、前の判定の集計 |
| **Process** | 正解の割合を「足りる」「足りない」・`split` ごとに出す。**`error` は不正解に数える** ／ §5 の基準に照らす |
| **Output** | dict ／ `(基準の説明, 満たすか)` のリスト。前の判定が無ければ、比べる項目は出さない |

#### `main`

終了コードは `0`（完走。合否は画面に出す）/ `1`（判定できない回があった・事前確認で止まった）/ `2`（入力の誤り・出力先が既にある）。

---

## 5. 設定・定数

| CLI 引数 | 既定値 | 説明 |
|------|-------|------|
| `--cases` | `scripts/eval_cases/rag_relevance.csv` | 問題ファイル |
| `--check` | — | 書式の検査だけ（課金なし） |
| `--variants` | `before current` | 測る種類 |
| `--repeat` | `5` | 全問を N 周 |
| `--workers` | `8` | 同時に呼ぶ数 |
| `--out` | `logs/eval/rag_relevance_<日時>` | 出力先（`logs/` は `.gitignore` 済み） |

| 定数 | 値 | 説明 |
|------|---|------|
| `MIN_ACCURACY` | 0.95 | 「足りる」「足りない」それぞれの正解の下限 |
| `MAX_MEAN_SECONDS` | 2.5 | 1 回の平均時間の上限 |
| `MUST_PASS` | `ec-hop-04` | 毎回正解でなければ不合格にする問題 |
| `BEFORE_PROMPT` | — | 2026-12-29 まで使っていた指示文（直さない） |

基準は測る前に決めた（[`relevance.md`](../../grace/docs/relevance.md) §5.2）。結果を見てから変えない。
モデルは本番と同じ（`executor.relevance_check_model` → `llm.light_model`）。

---

## 6. エクスポート

`__all__` の定義はありません。テストは `tests/test_eval_rag_relevance.py`（18 件）。必ず当てる判定役と、いつも同じ答えの判定役で
採点の両端を確かめ、評価の題材が指示文に入っていないことも検査する。

---

## 7. 問題の中身と結果の読み方

| 種類 | 件数 | 正解 | 作り方 |
|---|---:|---|---|
| 2 つの資料が要る質問 | 10 | 足りる | `multi_hop_<業界>.csv`。必要な出典が 2 つとも検索結果にある |
| 条件や前提の読み替えが要る質問 | 10 | 足りる | `support_<業界>.csv` の `inference` / `false_premise` ほか |
| 社内資料に答えが無い質問 | 12 | 足りない | 同 `no_knowledge`。検索で 0.64 以上の結果が出るものだけ |
| 片方の資料を外した質問（`-half`） | 8 | 足りない | 1 行目の質問から、要る出典を 1 つ外した |

検索結果は 2026-12-29 に実際の社内検索で集めて固定した（最長 699 字）。

- `no_knowledge` は 17 問あるが、5 問（`ec` nk-04、`gov` nk-02・nk-04、`saas` nk-01・nk-03）は検索結果が 0 件で、本番でも判定まで進まないので入れていない
- `split` は `tune`（24 問・間違いを読んで指示文を直す）と `check`（16 問・確かめるだけ）。同じ質問は同じ組に置く
- `check` の間違いは、画面には数だけを出す。`results.jsonl` には残るので、**直すときに読まない**

**怖い間違いは「足りない」の見落とし**（必要な Web 検索をしなくなる）。「足りる」だけ良くなっても、ここが前より悪い案は採らない。

**既知の限界**: 質問は 32 種類で、似たものが並ぶ。正解は下書きで、人の確認はまだ。Web 検索をした先の回答が良くなるかは測れない。

**実測（2026-12-29・40 問 × 5 回）**: 案 1・案 2 は「足りる」の正解が 95% に届かず不合格。1 回だけ直した今の指示文が**合格**した。

| 種類 | 「足りる」の正解 | 「足りない」の正解 | 確認用だけ（足りる / 足りない） | `ec-hop-04` | 平均 |
|---|---:|---:|---:|---:|---:|
| 前の判定 | 44% | 93% | 50% / 95% | 3 / 5 | 0.85 秒 |
| 案 1 | 61% | **100%** | 55% / 100% | 5 / 5 | 1.37 秒 |
| 案 2 | 71% | **100%** | 70% / 100% | 5 / 5 | 1.36 秒 |
| **今の指示文** | **97%** | **100%** | **100% / 100%** | 5 / 5 | 1.31 秒 |
| 合格の基準 | 95% 以上 | 95% 以上 | — | 5 / 5 | 2.5 秒以下 |

案 1・案 2 の、直す用の問題の間違いを読むと、原因は 2 つだった。

1. **聞かれていない事項を足す。** 「7 月入園の締切」を正しく 6 月 10 日と出したあとで、「申請書の入手先」「4 月入園の期限」を自分で足し、それを満たさないとする（`gov-ans-14`・`saas-ans-14`・`saas-hop-07`・`ec-hop-01`）
2. **決まり方・対象外・訂正を答えと見ない。** 「個別見積もり」（`saas-ans-11`）、「Pro 以上」（`saas-hop-08`）、質問の金額が誤り（`ec-fp-01`）

この 2 つを直したのが今の指示文である。残った間違いは 200 回中 3 回（`saas-hop-08`・`ec-fp-01`・`saas-ans-11` が 1 回ずつ）で、上と同じ種類。
手直しは 1 回までと決めてあったので、ここで止めた。案 1・案 2 の指示文は採らなかったので消した（git のコミット `b75b78c` に残る）。

> ⚠️ 確認用の 16 問は 2 度流した（1 回目の案の比較と、手直し後）。間違いの中身は見ていないが、次に指示文を直すときは新しい問題を足すほうがよい。

---

## 8. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-12-29 | 新規作成。`scripts/eval_rag_relevance.py` と問題ファイル（40 問）の新設に合わせて書き、§4.1.1・§4.1.3 を実行して確かめた。実 LLM では未測定 |
| 1.1 | 2026-12-29 | 1 回目の実測（案 1・案 2 とも不合格）と原因を §7 に記録し、手直しの案 3 を足した |
| 2.0 | 2026-12-29 | 手直しした指示文が合格して採用した。種類を `before` / `current` の 2 つにし、使った指示文を `prompt.txt` に残すようにした |

---

## 付録: 依存関係図

```mermaid
flowchart LR
    ERR["eval_rag_relevance.py"]
    REL["grace/relevance.py"]
    LC["grace/llm_compat.py"]
    VT["backend/app/core/verticals.py"]
    EJ["eval_no_info_judge.py"]
    ES["eval_support.py"]
    ERR --> REL
    REL --> LC
    ERR --> LC
    ERR --> VT
    ERR --> EJ
    ERR --> ES
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class ERR,REL,LC,VT,EJ,ES default
```
