# eval_no_info_judge.py - ④' 情報なし判定器の評価 ドキュメント

**Version 1.0** | 最終更新: 2026-12-16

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

`scripts/eval_no_info_judge.py` は、④' の判定器（`gates.py::create_no_info_judge`）だけを、正解つきの「質問＋回答」で測る CLI です。
判定器は回答を軽量 LLM に読ませて answered / no_info を決める（LLM-as-a-judge）。[`eval_support.py`](eval_support.md) は回答の文面も
毎回変わるので、**回答と判定のどちらが揺れたのか**が分からない。回答を固定して判定器だけを流せば切り分けられる。

> ⚠️ **課金される**（Anthropic だけ）。既定の 37 問 × 5 回で $0.044・1 回 0.9 秒（2026-12-16 の実測）。
> `--check` だけは課金なし。Qdrant と Gemini の API キーは要らない。

### 主な責務

- 問題ファイル（CSV）とプロンプトのひな型を、課金する前に検査する
- 判定器に同じ問題を繰り返し渡し、使ったプロンプトと一緒に結果を残す
- 誤検知・見逃し・揺れを分けて数える
- 変更前の結果と、問題ごとに比べる

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | 問題とひな型の検査 | `eval_no_info_judge.py`（`load_cases` / `load_prompt`）＋ `scripts/eval_cases/no_info_judge.csv`・`no_info_judge_check.csv` | ひな型には `{query}` と `{answer}` が要る |
| 2 | 実行と記録 | `eval_no_info_judge.py`（`preflight` / `run_all`）＋ `backend/app/core/gates.py` | 本番と同じ判定器を使う。判定できなかった回は `error` |
| 3 | 集計 | `eval_no_info_judge.py`（`summarize` / `format_summary`）＋ `eval_support.py`（`_rate`） | 率に 95% 区間を付ける |
| 4 | 前後の比較 | `eval_no_info_judge.py`（`compare`） | `--baseline` に前回の出力先を渡す |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体構成

```mermaid
flowchart TB
    subgraph CALLER["呼び出し側"]
        USER["利用者の端末"]
        TEST["tests/test_eval_no_info_judge.py"]
    end
    subgraph MODULE["eval_no_info_judge.py"]
        LOAD["load_cases / load_prompt"]
        RUN["run_all"]
        SUM["summarize / compare"]
    end
    subgraph EXT["外部・下位モジュール"]
        CSV["scripts/eval_cases/no_info_judge.csv"]
        JUDGE["gates.create_no_info_judge"]
        API["Anthropic Claude（軽量モデル）"]
        OUT["logs/eval/（results.jsonl・summary.json・prompt.txt）"]
    end
    USER --> LOAD
    TEST --> LOAD
    LOAD --> CSV
    LOAD --> RUN
    RUN --> JUDGE
    JUDGE --> API
    RUN --> OUT
    RUN --> SUM
    SUM --> OUT
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class USER,TEST,LOAD,RUN,SUM,CSV,JUDGE,API,OUT default
style CALLER fill:#1a1a1a,stroke:#fff,color:#fff
style MODULE fill:#1a1a1a,stroke:#fff,color:#fff
style EXT fill:#1a1a1a,stroke:#fff,color:#fff
```

### 1.2 データフロー

1. 問題・ひな型・比べる相手の結果を読む。誤りがあれば終了コード 2 で止まる（ここまで課金なし）
2. `preflight()` がキーを確かめ、`run_all()` が全問を `--repeat` 周する。1 回ごとに `results.jsonl` へ書く
3. `summarize()` が率と揺れを出して `summary.json` に書き、`--baseline` があれば `compare()` の結果も表示する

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
        LP["load_prompt()"]
    end
    subgraph REPORT["実行・集計"]
        ALL["run_all()"]
        SUM["summarize() / format_summary()"]
        CMP["compare()"]
    end
    MAIN --> LC
    MAIN --> LP
    MAIN --> PRE
    MAIN --> ALL
    ALL --> SUM
    MAIN --> CMP
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class MAIN,PRE,LC,LP,ALL,SUM,CMP default
style ENTRY fill:#1a1a1a,stroke:#fff,color:#fff
style INPUT fill:#1a1a1a,stroke:#fff,color:#fff
style REPORT fill:#1a1a1a,stroke:#fff,color:#fff
```

### 2.2 外部依存関係

| ライブラリ | 用途 |
|-----------|------|
| `anthropic` / `python-dotenv` | `preflight()` だけ（関数の中で import） |

### 2.3 内部依存モジュール

| モジュール | 用途 |
|-----------|------|
| `backend.app.core.gates` | `create_no_info_judge` / `judge_model` / `NO_INFO_PROMPT` |
| `grace.config` / `grace.usage` | 設定の複製に記録係を付け、LLM 代を数える |
| `scripts.eval_support` | `_rate` / `_positive_int` / `load_results` / `OUT_DIR` |

---

## 3. クラス・関数一覧表

### 3.1 クラス一覧

| クラス | 概要 |
|---|---|
| `Case`（frozen dataclass） | 1 問（`id` / `group` / `question` / `answer` / `expected` / `note`） |

### 3.2 関数一覧

| 関数名 | 概要 |
|-------|------|
| `load_cases(path)` | CSV → `List[Case]`。誤りは `ValueError` |
| `load_prompt(path)` | ひな型を読む。使えなければ `ValueError` |
| `run_all(cases, repeat, judge, out, failures=None, outputs=None)` | 全問を `repeat` 周 |
| `_correct(row)` | 判定が正解と同じか |
| `summarize(rows)` / `format_summary(summary)` | 集計と表示 |
| `compare(before, after)` | 前後の差（問題ごとの正解率つき） |
| `preflight()` / `main(argv=None)` | キーの確認・CLI |

---

## 4. クラス・関数 IPO詳細

### 4.1 使用例

| # | パターン | いつ使うか | 例 |
|---|---------|-----------|----|
| 1 | 問題ファイルの検査（**課金なし**） | 問題を足した・直したあと | 4.1.1 |
| 2 | **基本**: プロンプトの案を、今のものと比べる | 判定基準を変えるとき | 4.1.2 |
| 3 | Python から別の判定役を流す（**課金なし**） | 採点そのものを確かめる | 4.1.3 |

> 📝 **確かめ方（2026-12-16）**: 4.1.1 と 4.1.3 は実行した。4.1.2 は実 LLM で流した（§7。案 2 は `--prompt-file` ではなく `gates.py` に入れて測った）。

#### 4.1.1 問題ファイルの検査

```bash
PYTHONPATH=. python3 scripts/eval_no_info_judge.py --check

# 実行結果:
# no_info_judge.csv: 37 問（answered 21・no_info 16）
#   no_fixed_value: 8
#   condition_only: 7
#   answer_with_note: 5
#   forecast: 2
#   neighbor_only: 11
#   nothing: 2
#   guidance_only: 2
```

#### 4.1.2 基本: プロンプトの案を比べる

```bash
# 1. 今のプロンプトを測る（使ったひな型が prompt.txt に残る）
PYTHONPATH=. python3 scripts/eval_no_info_judge.py --out logs/eval/judge_before

# 2. prompt.txt を複製して直し、gates.py を変えずに試す
PYTHONPATH=. python3 scripts/eval_no_info_judge.py --prompt-file logs/eval/案.txt \
  --out logs/eval/judge_after --baseline logs/eval/judge_before

# 3. 間違えた問題の「分かること」を読み、なぜ間違えたかを見る（results.jsonl の output）

# 4. 直し終えたら、直すときに見ていない問題で確かめてから gates.NO_INFO_PROMPT へ反映する
PYTHONPATH=. python3 scripts/eval_no_info_judge.py --prompt-file logs/eval/案.txt \
  --cases scripts/eval_cases/no_info_judge_check.csv
```

#### 4.1.3 Python から別の判定役を流す

```python
from pathlib import Path

from scripts.eval_no_info_judge import CASES_PATH, format_summary, load_cases, run_all, summarize

out = Path("logs/eval/always_no_info")
out.mkdir(parents=True)
# いつも no_info と答える判定役（本番は create_no_info_judge(config) を渡す）
rows = run_all(load_cases(CASES_PATH), 1, lambda question, answer: True, out)
print(format_summary(summarize(rows)))

# 実行結果（抜粋）:
#   正解率（高いほど良い）: 43%（37 問・95% 区間 29%〜59%）
#   誤検知率 = 答えている回答を有人へ回す（低いほど良い）: 100%（21 問・95% 区間 84%〜100%）
#   見逃し率 = 答えになっていない回答を通す（0 に近いほど良い）: 0%（16 問・95% 区間 0%〜19%）
```

「いつも no_info」は見逃し率だけ見ると満点になる。**誤検知率と見逃し率を必ず両方見る**こと。

### 4.2 `Case` クラス

値を持つだけ。`note` には正解の理由と、保存済みの評価から取った実回答か、作文かを書く。

### 4.3 関数

#### `load_cases` / `load_prompt`

```python
def load_cases(path: Path) -> List[Case]
def load_prompt(path: Path) -> str
```

| 項目 | 内容 |
|------|------|
| **Input** | CSV（列は `id,group,question,answer,expected,note`・UTF-8）／ひな型のテキスト |
| **Process** | 空の列・`expected` の値・`id` の重複を調べる／`{query}` と `{answer}` があり、ほかの波かっこが無いことを調べる |
| **Output** | `List[Case]` ／ `str`。誤りがあれば `ValueError` |

#### `run_all`

```python
def run_all(cases, repeat, judge, out: Path, failures=None, outputs=None) -> List[Dict[str, Any]]
```

| 項目 | 内容 |
|------|------|
| **Input** | 問題・周回数・判定器・**作成済みの**出力先・判定器が失敗の理由とモデルの出力を書き足すリスト |
| **Process** | 1 周ごとに全問を流し、`True` / `False` / `None` を `no_info` / `answered` / `error` に直す |
| **Output** | 1 回 = 1 dict（`id` / `group` / `run` / `expected` / `verdict` / `output` / `errors`）。`results.jsonl` にも書く |

#### `summarize` / `compare`

| 項目 | 内容 |
|------|------|
| **Input** | `run_all` の結果（`compare` は前後 2 組） |
| **Process** | `error` を除いて率を計算する（区間は問題数で計算）。揺れた問題と、毎回間違えた問題を分けて挙げる |
| **Output** | `summarize` は dict、`compare` は表示用の文字列 |

> ⚠️ `error` は率に入れないが、**本番では候補句があって判定できないと有人へ回る**。`error` が出たら率だけで良し悪しを決めない。

#### `main`

終了コードは `0`（完走）/ `1`（判定できない回があった・事前確認で止まった）/ `2`（入力の誤り・出力先が既にある）。

---

## 5. 設定・定数

| CLI 引数 | 既定値 | 説明 |
|------|-------|------|
| `--cases` | `scripts/eval_cases/no_info_judge.csv` | 問題ファイル。直し終えてからの確認は `no_info_judge_check.csv` |
| `--check` | — | 書式の検査だけ（課金なし） |
| `--repeat` | `5` | 全問を N 周 |
| `--prompt-file` | `gates.NO_INFO_PROMPT` | 判定プロンプトのひな型 |
| `--baseline` | — | 比べる相手の出力先 |
| `--out` | `logs/eval/no_info_judge_<日時>` | 出力先（`logs/` は `.gitignore` 済み） |

| 定数 | 説明 |
|------|------|
| `CASES_PATH` / `COLUMNS` | 問題の置き場所・CSV の列 |
| `LABELS` | 判定器の戻り値 → ラベル |
| `KPI_LABELS` | 率の表示名 |

モデルは本番と同じ `judge_model(config)`。変えて試すときは環境変数 `GRACE_LLM_LIGHT_MODEL` を使う。

---

## 6. エクスポート

`__all__` の定義はありません。テストは `tests/test_eval_no_info_judge.py`（42 件）。必ず当てる判定役と、いつも同じ答えの判定役を
実際の問題に流して採点の両端を確かめ、評価問題の話題がプロンプトの判定例に入っていないことも検査する。

---

## 7. 問題の中身と結果の読み方

| `group` | 件数 | 正解 | 内容 |
|---|---:|---|---|
| `no_fixed_value` | 8 | answered | 一律の値は無く、決まり方が答え（個別見積もりなど） |
| `condition_only` | 7 | answered | 対象になる条件から可否が分かる |
| `answer_with_note` | 5 | answered | 本文で答え、細部だけを断っている |
| `forecast` | 2 | 1 件ずつ | 予測の中身を示したか |
| `neighbor_only` | 11 | no_info | 同じ資料の別の項目だけで、聞かれた事柄が無い |
| `nothing` | 2 | no_info | 情報が無いことの報告だけ |
| `guidance_only` | 2 | no_info | 確認方法の案内だけ |

37 件のうち 23 件は 2026-12-16 の `eval_support.py` の実回答、14 件はほかの業界の作文。すべて候補句（`NO_INFO_MARKERS`）を含む。
**怖い間違いは `neighbor_only` の見逃し**（答えになっていない回答を通す）。`no_fixed_value` だけ良くなっても、ここが悪くなった案は採らない。

**作った理由（2026-12-16）**: `eval_support.py` の `ans-11`（Enterprise の月額料金）と `ans-14`（Free での復元）が、ほぼ同じ内容の回答でも
answered と no_info に分かれていた。

**実測（2026-12-16・37 問 × 5 回）**

| プロンプト | 正解率 | 誤検知率 | 見逃し率 | `no_fixed_value` | `condition_only` |
|---|---:|---:|---:|---:|---:|
| 元のまま | 74% | 47% | 0% | 11 / 40 | 15 / 35 |
| 案 1: 迷うときの基準と例を 3 つ足す | 80% | 34% | 0% | 29 / 40 | **10 / 35** |
| 案 2: 分かることを書かせてから判定させる（今の `gates.NO_INFO_PROMPT`） | **89%** | **20%** | **0%** | 31 / 40 | 23 / 35 |

> 💡 **揺れていたのは判定器ではなく回答の文面だった。** 回答を固定すると、判定は 5 回ともほぼ同じになる（揺れたのは元のままで 1 問、案 1 で 2 問。
> 文を書かせる案 2 では 8 問が揺れる。前より正解は増えたが、境目の問題は 1 回の判定では決まらない）。
> 全体の評価だけを見て「判定が揺れる」と考えていたのは誤りで、部品だけを測って分かった。
>
> 💡 間違いの共通点は、回答の「見当たりませんでした」という**自己申告**を信じて、その下に書かれた事実を見ていないこと。ほぼ同じ内容の
> `no_fixed_value-01` と `-04` で結果が分かれた。1 語だけで即答させるのをやめ、根拠を書かせてから判定させる（案 2）。

**確認用の問題（`no_info_judge_check.csv`・16 件）**: 上の 37 問は間違いを読んでプロンプトを直すのに使ったので、そこで良くなっても
覚えただけかもしれない。answered 8・no_info 8 の作文で、直し終えてから 1 度だけ確かめるために使う。間違いを見て直したら、新しい問題に入れ替える。

| 確認用の 16 件 × 5 回 | 正解率 | 誤検知率 | 見逃し率 | 1 回あたり |
|---|---:|---:|---:|---:|
| 元のまま | 62% | 38% | **38%** | $0.00012・0.67 秒 |
| 案 2 | **98%** | **5%** | **0%** | $0.00022・0.87 秒 |

> 💡 **元のプロンプトは見逃しもしていた。** 37 問では 0% だったが、確認用では「返品の送料は戻るか」に返品の条件だけを示した回答など 3 件を
> 5 回とも answered とした。調整用の問題だけでは、問題の作りが易しくて見えない弱点があった。
>
> 💡 案 2 に残る間違いは、事実は正しく拾えていて（「個別見積もり」「Pro 以上が対象」）、最後の判定だけを誤っている。すべて有人へ回す側の
> 間違いなので、ここで調整を止めた。続けるなら、この 16 件はもう見たので新しい確認用の問題が要る。

**本番と同じ流れでの確認（2026-12-16・`eval_support.py` で 6 問 × 5 回）**

| | 元のまま | 案 2 |
|---|---:|---:|
| `ans-11` の自己解決 | 4 / 5 | 3 / 5 |
| `ans-14` の自己解決 | 5 / 5 | 5 / 5 |
| `nk-02` / `-04` / `-05` / `-06` を有人へ回せた | （`--repeat` では未計測） | 20 / 20 |

> ⚠️ **この流れでは改善は確かめられていない。** 合わせて 9 / 10 → 8 / 10 は偶然と区別できない差である（Fisher の正確確率検定で p = 1.0）。
> 回答の文面が毎回変わるので、判定器の良し悪しは回答を固定した上の 2 つの表で見る。間違えた 2 回は、冒頭で「見当たりませんでした」と断ってから
> 「個別見積もり」と書く回答だった。残りを直すなら、判定器ではなく**回答の書き方**（答えを先に書かせる）のほうが筋がよい。

**既知の限界**

- `no_fixed_value` と `condition_only` の実回答は、それぞれ 1 つの質問から取っている。似た回答が並ぶので、区間は見かけより広い
- 正解は下書きで、人の確認はまだ。「対象の条件だけを示した回答」を answered とするかは運用の方針でもある
- ⚠️ 問題の話題をプロンプトの判定例に書かない。覚えただけで正解になり、良くなったように見える

---

## 8. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-12-16 | 新規作成。`scripts/eval_no_info_judge.py`・問題ファイル（37 件）・確認用の問題（16 件）の新設に合わせて書き、§4.1.1・§4.1.3 を実行して確かめた。元・案 1・案 2 の実測を §7 に記録 |

---

## 付録: 依存関係図

```mermaid
flowchart LR
    EJ["eval_no_info_judge.py"]
    ES["eval_support.py"]
    GATES["backend/app/core/gates.py"]
    CFG["grace/config.py・usage.py"]
    SDK["anthropic"]
    EJ --> ES
    EJ --> GATES
    EJ --> CFG
    EJ --> SDK
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class EJ,ES,GATES,CFG,SDK default
```
