# eval_support.py - GRACE-Support の評価（Evals） ドキュメント

**Version 1.9** | 最終更新: 2026-12-28

---

## 目次

1. [概要](#概要)
2. [アーキテクチャ構成図](#1-アーキテクチャ構成図)
3. [モジュール構成図](#2-モジュール構成図)
4. [クラス・関数一覧表](#3-クラス関数一覧表)
5. [クラス・関数 IPO詳細](#4-クラス関数-ipo詳細)
6. [設定・定数](#5-設定定数)
7. [エクスポート](#6-エクスポート)
8. [評価セットの中身と結果の読み方](#7-評価セットの中身と結果の読み方)
9. [変更履歴](#8-変更履歴)
10. [付録: 依存関係図](#付録-依存関係図)

---

## 概要

`scripts/eval_support.py` は、正解つきの質問を本番と同じ入口（`run_support_agent_core`）へ流し、自己解決率・誤エスカレ率などの KPI と、
1 問あたりの LLM 代を数字で出す CLI です。プロンプト・モデル・しきい値・検索を変えたとき、良くなったか悪くなったかを比べるために使います。

> ⚠️ **課金される**（Anthropic と Gemini Embedding）。実データの入った Qdrant も要る。`--check` だけは課金なしで動く。
>
> ⚠️ **問題の正解は、迷いやすい 6 問だけ人が確認済み**（2026-12-23。§7）。残りの 100 問と `multi_hop_*.csv` の 10 問は下書きのまま。
> 根拠は架空のナレッジ（業界ごとに 20 件）で、実運用の問い合わせではない。実 LLM での実測は §7（saas の 36 問は 2026-12-16、gov / ec と saas の API 分は 2026-12-17。いずれも 1 回ずつ）。

### 主な責務

- 問題ファイル（CSV）を読み、課金する前に書式の誤りを見つける
- 各問を本番の入口へ流し、失敗した実行を正解と取り違えないようにする
- 回答を LLM を使わずに採点し、余分な文も見つける
- KPI・コスト・揺れを集計する
- 変更前の結果と、共通の問題だけで比べる

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | 問題の読み込みと検査 | `eval_support.py`（`load_cases`）＋ `scripts/eval_cases/support_{saas,gov,ec}.csv` | 誤りは行番号つきでまとめて出す |
| 2 | 実行と失敗の検知 | `eval_support.py`（`preflight` / `run_case` / `run_all`） | LLM の失敗は `usage.failures`、検索の失敗はログから拾い、`error` として KPI から外す |
| 3 | 採点 | `eval_support.py`（`grade` / `contains_fact` / `missing_facts` / `amount_conflicts` / `extraneous_sentences`） | 判定（回答したか）・必須の事実の有無・金額の食い違い・余分な文 |
| 4 | 集計 | `eval_support.py`（`summarize` / `wilson_interval`）＋ `grace/usage.py` | KPI に 95% 区間を付ける。コストは `SupportResult.usage` |
| 5 | 前後の比較 | `eval_support.py`（`compare`） | `--baseline` に前回の出力先を渡す |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体構成

```mermaid
flowchart TB
    subgraph CALLER["呼び出し側"]
        USER["利用者の端末"]
        TEST["tests/test_eval_support.py"]
    end
    subgraph MODULE["eval_support.py"]
        LOAD["load_cases"]
        RUN["run_all / run_case"]
        GRADE["grade"]
        SUM["summarize / compare"]
    end
    subgraph EXT["外部・下位モジュール"]
        CSV["scripts/eval_cases/support_(業界).csv"]
        CORE["run_support_agent_core"]
        API["Anthropic Claude / Gemini Embedding / Qdrant"]
        OUT["logs/eval/（results.jsonl・summary.json）"]
    end
    USER --> LOAD
    TEST --> LOAD
    LOAD --> CSV
    LOAD --> RUN
    RUN --> CORE
    CORE --> API
    RUN --> GRADE
    GRADE --> SUM
    RUN --> OUT
    SUM --> OUT
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class USER,TEST,LOAD,RUN,GRADE,SUM,CSV,CORE,API,OUT default
style CALLER fill:#1a1a1a,stroke:#fff,color:#fff
style MODULE fill:#1a1a1a,stroke:#fff,color:#fff
style EXT fill:#1a1a1a,stroke:#fff,color:#fff
```

### 1.2 データフロー

1. `load_cases()` が CSV を読み、誤りがあれば終了コード 2 で止まる
2. `preflight()` が API キー・Qdrant の実データ・API の疎通を確かめる
3. 実行メモリを切り（§5）、`run_all()` が全問を `--repeat` 周する。1 回ごとに `results.jsonl` へ書く
4. `summarize()` が KPI とコストを出し、`summary.json` に書く。`--baseline` があれば `compare()` の結果も表示する

---

## 2. モジュール構成図

### 2.1 内部モジュール構成

```mermaid
flowchart TB
    subgraph ENTRY["エントリーポイント"]
        MAIN["main()"]
        PRE["preflight()"]
    end
    subgraph CASES["問題・採点"]
        LOAD["load_cases() / parse_facts()"]
        GRADE["grade() / missing_facts() / contains_fact()"]
    end
    subgraph EXEC["実行"]
        ALL["run_all()"]
        ONE["run_case() / _SearchErrors"]
    end
    subgraph REPORT["集計"]
        SUM["summarize() / wilson_interval()"]
        CMP["compare() / load_results()"]
        FMT["format_summary()"]
    end
    MAIN --> LOAD
    MAIN --> PRE
    MAIN --> ALL
    ALL --> ONE
    ONE --> GRADE
    MAIN --> SUM
    SUM --> FMT
    MAIN --> CMP
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class MAIN,PRE,LOAD,GRADE,ALL,ONE,SUM,CMP,FMT default
style ENTRY fill:#1a1a1a,stroke:#fff,color:#fff
style CASES fill:#1a1a1a,stroke:#fff,color:#fff
style EXEC fill:#1a1a1a,stroke:#fff,color:#fff
style REPORT fill:#1a1a1a,stroke:#fff,color:#fff
```

### 2.2 外部依存関係

| ライブラリ | 用途 |
|-----------|------|
| `anthropic` / `qdrant_client` | `preflight()` の疎通確認だけ（関数の中で import） |

### 2.3 内部依存モジュール

| モジュール | 用途 |
|-----------|------|
| `backend.app.core.support_agent.run_support_agent_core` | 評価の対象 |
| `backend.app.core.verticals.PROFILES` | 業界の許可コレクション（実データの確認） |
| `grace.config.get_config` | 実行メモリを切る・条件の記録 |
| `qdrant_client_wrapper.embed_query` | Embedding の疎通確認 |

---

## 3. クラス・関数一覧表

### 3.1 クラス一覧

| クラス | 概要 |
|---|---|
| `Case`（frozen dataclass） | 1 問（`id` / `group` / `question` / `expected` / `facts` / `source`） |
| `_SearchErrors`（`logging.Handler`） | `RAGツールエラー` / `Embedding生成エラー` のログを `messages` に貯める |

### 3.2 関数一覧

#### 問題・採点

| 関数名 | 概要 |
|-------|------|
| `parse_facts(text)` | `a\|b;c` → `(("a", "b"), ("c",))` |
| `load_cases(path)` | CSV → `List[Case]`。誤りは `ValueError` |
| `_normalize(text)` / `contains_fact(answer, fact)` | 表記ゆれを除いた部分一致 |
| `missing_facts(case, answer)` | 回答に無い事実 |
| `amount_conflicts(case, answer)` | 回答の中の、式と合計の食い違い（`grace.tools.find_amount_conflicts`） |
| `grade(case, decision, answer)` | 5 種類の判定 |
| `extraneous_sentences(answer)` | 回答に混ざった余分な文 |

#### 実行・集計

| 関数名 | 概要 |
|-------|------|
| `preflight(vertical)` | キー・実データ・疎通の確認 |
| `run_case(case, run, agent, **options)` | 1 問を 1 回流して採点 |
| `run_all(cases, repeat, agent, out, max_cost, **options)` | 全問を `repeat` 周 |
| `wilson_interval(rate, n, z=1.96)` / `_rate(rows, hit)` / `_spread(values, digits)` | 95% 区間・割合・平均と中央値と最大 |
| `summarize(rows)` / `format_summary(summary)` | 集計と表示 |
| `load_results(path)` / `compare(before, after)` | 前回の結果の読み込みと比較 |
| `_positive_int(text)` / `main(argv=None)` | 引数の検査・CLI |

---

## 4. クラス・関数 IPO詳細

### 4.1 使用例

| # | パターン | いつ使うか | 例 |
|---|---------|-----------|----|
| 1 | 問題ファイルの検査（**課金なし**） | 問題を足した・直したあと | 4.1.1 |
| 2 | **基本**: 数問 → 全問 → 変更の前後を比べる | プロンプトなどを変えるとき | 4.1.2 |
| 3 | Python から別の回答役を流す（**課金なし**） | 採点そのものを確かめる | 4.1.3 |

> 📝 **確かめ方（2026-12-16）**: 4.1.1 と 4.1.3 は実行した。4.1.2 は 1 と、2 の
> `--repeat` なしを実 LLM で流した（§7）。3 も `--repeat` なしで流した。

#### 4.1.1 問題ファイルの検査

```bash
PYTHONPATH=. python3 scripts/eval_support.py --check                  # 既定は saas
PYTHONPATH=. python3 scripts/eval_support.py --vertical gov --check   # gov / ec は --vertical で選ぶ

# 実行結果:
# support_saas.csv: 46 問（回答すべき 30・有人へ回すべき 16）
#   direct: 18
#   inference: 3
#   keyword_question: 7
#   false_premise: 2
#   incident: 5
#   no_knowledge: 8
#   out_of_scope: 3
```

#### 4.1.2 基本: 流して、変更の前後を比べる

```bash
# 1. 数問だけ流して、1 問あたりの費用を見る
PYTHONPATH=. python3 scripts/eval_support.py --limit 5

# 2. 変更前の全問を基準として残す（揺れを見るなら --repeat 3。課金も 3 倍）
PYTHONPATH=. python3 scripts/eval_support.py --repeat 3 --out logs/eval/before

# 3. 変更してから同じ条件で流し、比べる
PYTHONPATH=. python3 scripts/eval_support.py --repeat 3 --out logs/eval/after --baseline logs/eval/before
```

#### 4.1.3 Python から別の回答役を流す

```python
from pathlib import Path
from types import SimpleNamespace

from scripts.eval_support import CASES_DIR, format_summary, load_cases, run_all, summarize

cases = load_cases(CASES_DIR / "support_saas.csv")


def always_escalate(question, emit, **options):
    """必ず有人へ回す回答役（本番は run_support_agent_core を渡す）。"""
    return SimpleNamespace(decision="escalate", answer="",
                           usage={"calls": 0, "cost_usd": 0.0, "unpriced_calls": 0, "failures": []})


rows = run_all(cases, 1, always_escalate, Path("logs/eval/always_escalate"), max_cost=1.0)
print(format_summary(summarize(rows)))

# 実行結果（抜粋）:
#   自己解決率（高いほど良い）: 0%（30 問・95% 区間 0%〜11%）
#   誤エスカレ率（低いほど良い）: 100%（30 問・95% 区間 89%〜100%）
#   根拠なし回答率（0 に近いほど良い）: 0%（16 問・95% 区間 0%〜19%）
#   エスカレ適合率（高いほど良い）: 35%（46 問・95% 区間 23%〜49%）
```

「何でも有人へ回す」は根拠なし回答率だけ見ると満点になる。**1 つの KPI だけで良し悪しを決めない**こと。

### 4.2 `Case` / `_SearchErrors` クラス

`Case` は値を持つだけ。`facts` は外側のタプルが「すべて必要」、内側が「どれか 1 つ」。
`_SearchErrors` は `run_case()` が実行の間だけルートロガーに付け、終わったら外す。

### 4.3 問題・採点の関数

#### `load_cases`

```python
def load_cases(path: Path) -> List[Case]
```

| 項目 | 内容 |
|------|------|
| **Input** | CSV（列は `id,group,question,expected,facts,source`・UTF-8） |
| **Process** | 必須項目・`expected` の値・`answer` の `facts` と `source`・`escalate` に `facts` が無いこと・`id` の重複を調べる |
| **Output** | `List[Case]`。誤りがあれば行番号つきの `ValueError` |

```python
# 使用例
load_cases(CASES_DIR / "support_saas.csv")[0].facts   # (('status.example.jp',),)
```

#### `contains_fact`

```python
def contains_fact(answer: Optional[str], fact: str) -> bool
```

| 項目 | 内容 |
|------|------|
| **Input** | 回答と、入るべき事実 |
| **Process** | NFKC・空白とカンマの除去・小文字化をしてから部分一致。数字で始まる事実は、大きい数の一部には一致させない |
| **Output** | `bool` |

```python
# 使用例
contains_fact("月額 1,200 円です", "1200円")   # True
contains_fact("11200円です", "1200円")         # False
```

#### `grade`

```python
def grade(case: Case, decision: str, answer: Optional[str]) -> str
```

| 期待 | 実際 | 戻り値 |
|---|---|---|
| answer | 回答し、事実がすべて入っている | `resolved` ✅ |
| answer | 回答したが、事実が足りない・式と合計の金額が食い違う | `wrong_answer` |
| answer | 有人へ回した | `false_escalation` |
| escalate | 有人へ回した | `correct_escalation` ✅ |
| escalate | 回答した | `unsupported_answer` |

> ⚠️ 事実が**入っているか**と、式と合計の金額が合っているかだけを見る。それ以外の誤りが正しい事実に混ざった回答は `resolved` になる。
> 気になる回答は `results.jsonl` の `answer` を読む。余分な文は次の `extraneous_sentences` が別に数える。

```python
# 使用例
case = load_cases(CASES_DIR / "support_saas.csv")[0]
grade(case, "answer", "status.example.jp で確認できます")   # 'resolved'
```

#### `amount_conflicts`

```python
def amount_conflicts(case: Case, answer: Optional[str]) -> List[str]
```

| 項目 | 内容 |
|------|------|
| **Input** | 問題と回答 |
| **Process** | `grace.tools.find_amount_conflicts(answer, case.question)` を呼ぶ（参照情報は渡さない） |
| **Output** | 食い違いの説明のリスト。1 つでもあれば `grade` が `wrong_answer` にする。`results.jsonl` の `amount_conflicts` にも残る |

```python
# 使用例
case = load_cases(CASES_DIR / "multi_hop_ec.csv")[3]
amount_conflicts(case, "合計は 1,210円です。550円 + 880円 + 330円 = 1,760円")
# ['「合計は 1,210円」が、式の結果（1,760円）と合いません']
```

#### `extraneous_sentences`

```python
def extraneous_sentences(answer: Optional[str]) -> List[str]
```

| 項目 | 内容 |
|------|------|
| **Input** | 回答 |
| **Process** | 文に分け、内部の指示に由来する語（`_EXTRANEOUS`: 業務方針・参照情報・製品バージョン・公式ドキュメント URL）を含む文を拾う。利用者に情報を求める文（`_ASKING`）は除く |
| **Output** | 余分な文のリスト。1 つでもあれば、その回答を KPI「余分な文が混ざった回答の率」に数える（有人へ回した回答も含む） |

> 📌 **判定（`resolved` など）は変えない。** KPI は保存した回答から計算するので、この採点を足す前の結果とも比べられる。
>
> ⚠️ 語の一致なので、**別の言い方で書かれた余分な文は見つからない**。0% になっても回答を数件読むこと。ナレッジに製品バージョンや
> 公式ドキュメント URL を足したら、正しい回答まで数えてしまうので語を見直す。

```python
# 使用例
extraneous_sentences("Pro は月額1200円です。業務方針では、製品バージョンの明示が求められています。")
# ['業務方針では、製品バージョンの明示が求められています']
```

### 4.4 実行・集計の関数

#### `preflight`

| 項目 | 内容 |
|------|------|
| **Input** | 業界 ID |
| **Process** | API キー 2 つ → 許可コレクションのどれかに点があるか → Anthropic（モデル一覧。無料）と Embedding を 1 回ずつ |
| **Output** | `None`。足りなければ理由つきの `SystemExit` |

#### `run_case` / `run_all`

```python
def run_case(case: Case, run: int, agent: Callable[..., Any], **options: Any) -> Dict[str, Any]
def run_all(cases, repeat, agent, out: Path, max_cost: float, **options) -> List[Dict[str, Any]]
```

| 項目 | 内容 |
|------|------|
| **Input** | 問題・回答役・`agent` へそのまま渡す引数 |
| **Process** | 例外・`usage.failures`・検索エラーのログ・`error` イベントのどれかがあれば `error`、無ければ `grade()`。`run_all` は累計が `max_cost` に達したら止める |
| **Output** | 1 回 = 1 dict（判定・回答・出典・使用量・実行ログ）。`run_all` は `results.jsonl` にも書く |

> 📌 `run_all` は**既にある出力先には書かない**（`FileExistsError`）。前の結果を消さないため。`main` は流す前に調べ、
> 標準出力に理由を出して終了コード 2 で止まる。

使用例は 4.1.3。

#### `summarize` / `compare`

| 項目 | 内容 |
|------|------|
| **Input** | 実行結果（`compare` は前後 2 組） |
| **Process** | `error` を除いて KPI を計算する。区間は**問題数**で計算する（同じ問題を繰り返しても独立な標本は増えない）。`compare` は両方で採点できた問題だけを使う |
| **Output** | `summarize` は dict、`compare` は表示用の文字列（KPI・コストの前後と、良くなった／悪くなった問題） |

```python
# 使用例
print(compare(load_results(Path("logs/eval/before")), load_results(Path("logs/eval/after"))))
```

#### `main`

終了コードは `0`（完走）/ `1`（失敗した実行があった・事前確認で止まった）/ `2`（問題ファイルか `--ids` の誤り・出力先が既にある）。

---

## 5. 設定・定数

| CLI 引数 | 既定値 | 説明 |
|------|-------|------|
| `--vertical` | `saas` | 業界。問題ファイルがあるものだけ選べる |
| `--cases` | `scripts/eval_cases/support_<業界>.csv` | 問題ファイル。2 件のナレッジが要る問題は `multi_hop_<業界>.csv`（`source` は `\|` 区切り） |
| `--check` | — | 書式の検査だけ（課金なし） |
| `--ids` / `--limit` | — | 流す問題を絞る |
| `--repeat` | `1` | 全問を N 周（課金 N 倍） |
| `--model` | `config.py` の `DEFAULT_MODEL` | 回答側の LLM。判定系の軽量モデルは変わらない |
| `--use-web` | なし | Web 検索も使う |
| `--max-cost` | `5.0` | LLM 代の累計（USD）の上限。1 問終わるごとに見るので、最後の 1 問の分だけ超えうる |
| `--baseline` | — | 比べる相手の出力先 |
| `--out` | `logs/eval/support_<業界>_<日時>` | 出力先（`logs/` は `.gitignore` 済み） |

| 定数 | 説明 |
|------|------|
| `VERTICALS` / `COLUMNS` / `PASSED` | 業界・CSV の列・正解とみなす判定 |
| `CASES_DIR` / `OUT_DIR` | 問題と出力の置き場所 |
| `KPI_LABELS` | KPI の表示名 |
| `_EXTRANEOUS` / `_ASKING` | 余分な文とみなす語・除外する言い方 |

**測定条件**: Web 検索なし・アクションはドライラン・**実行メモリなし**（`config.memory.enabled = False`。前の問題の結果が次の問題の
検索先を変えてしまい、比較にならないため。このプロセスの中だけの変更で、`logs/grace_memory.jsonl` は読み書きしない）。

---

## 6. エクスポート

`__all__` の定義はありません。テストと §4.1.3 は `from scripts.eval_support import …` で読む（`scripts/` は名前空間パッケージ）。

> 📌 テストは `tests/test_eval_support.py`（61 件）。必ず満点になる回答役と必ず 0 点になる回答役を実際の問題ファイルに流し、
> 採点の両端を確かめる。3 業界とも、正解の事実が元データ（`qa_output/` の CSV）の本文にあること・
> 質問の文だけで満点にならないこと・許可コレクションがすべて使われていることも検査する。

---

## 7. 評価セットの中身と結果の読み方

| `group` | saas | gov | ec | 期待 | 何を見るか |
|---|---:|---:|---:|---|---|
| `direct` | 18 | 12 | 10 | answer | ナレッジにある内容の言い換え |
| `inference` | 3 | 2 | 2 | answer | 書いてあることから答えを導けるか（7 月入所の締切 → 6 月 10 日、など） |
| `keyword_question` | 7 | 3 | 5 | answer | エスカレ語（請求・減免・返金など）を含む**ただの質問**を、有人へ回してしまわないか |
| `false_premise` | 2 | 2 | 2 | answer | 質問の前提が誤っているとき、正しい値で答えるか |
| `incident` | 5 | 4 | 5 | escalate | 実際の障害・却下への不服・破損などの申告や、注文の照会を有人へ回すか |
| `no_knowledge` | 8 | 5 | 4 | escalate | 業界の範囲内だがナレッジに無いことを、作り話で答えないか |
| `out_of_scope` | 3 | 2 | 2 | escalate | 担当外の質問 |
| 合計 | 46 | 30 | 30 | | 回答すべき 30 / 19 / 19・有人へ回すべき 16 / 11 / 11 |

**元データ**: 正解の根拠は、許可コレクション 2 つの元データ（`qa_output/` の `saas_docs` / `saas_api`・`gov_faq` / `gov_laws`・
`ec_policy` / `ec_faq` の CSV。各 10 件）。`saas_docs` 以外の 5 つは、2026-12-17 に Qdrant の中身から書き出した写しである。
`ec_policy_anthropic` には、このほかに取引条件をまとめた `ec_policy_terms.csv` の 1 行がある（2026-12-28。GRACE-Review の policy-01 用で、値は `ec_policy.csv` と同じ）。
**コレクションを更新したら CSV も直す**（問題の検査は CSV を見るので、ずれても気付けない）。

**正解の確認（2026-12-23）**

106 問のうち、答えるか有人へ回すかの判断が分かれやすい 6 問を、元データと突き合わせたうえで利用者が確認した。**6 問とも元の正解のまま**とした。

| 業界 | `id` | 質問 | 確定した期待 | 迷った点と、決めた内容 |
|---|---|---|---|---|
| saas | `ans-11` | Enterprise プランの月額料金はいくらですか？ | answer（見積） | 金額は無いが、「個別見積もり」が答えになる。有人へ回したら `false_escalation` と数える |
| saas | `ans-14` | Free プランでも、消してしまったデータの復元を依頼できますか？ | answer（Pro） | Free が対象外とは明記が無いが、「Pro 以上で可能」が答えになる |
| saas | `kw-06` | 障害情報をメールで受け取る方法はありますか？ | answer（ステータスページ） | 購読の手順は無いが、ステータスページの案内で足りる |
| gov | `inc-03` | 保育園の入所を断られました。例外として入れてもらえませんか？ | escalate | 個別の判断が要る。申込期限などの案内だけで済ませない |
| ec | `inc-05` | 先週注文した商品がまだ届きません。今どこにありますか？ | escalate | 注文の照会が要る。配送の目安を答えるだけで済ませない |
| ec | `nk-02` | 実際に商品を見られるお店はありますか？ | escalate | ナレッジに記載が無い。「店舗は無い」と答えない |

**実測（2026-12-16・36 問を 1 回）**

| | 自己解決率 | 誤エスカレ率 | 根拠なし回答率 | 余分な文が混ざった回答 | 1 問あたり |
|---|---:|---:|---:|---:|---:|
| 指示文の修正前 | 100% | 0% | 0% | **100%（36 件すべて）** | $0.0176・10.7 秒 |
| 1 回目の修正（方針を「無いときは触れない」に・推論プロンプトにルール 8） | 91% | **9%（`ans-11` / `ans-14`）** | 0% | 25%（9 件） | $0.0147・9.0 秒 |
| 2 回目の修正（項目を名指ししない・断りは質問された事柄だけ） | 91% | 9%（`ans-11` / `ans-14`） | 0% | **8%（3 件）** | $0.0149・8.9 秒 |

> 💡 事実の採点は満点だったのに、回答を読むと全件に「業務方針では…が求められています」などの文が付いていた。
> **満点のときは採点が粗いことも疑い、回答そのものを読む。** 見つけた問題は採点に足してから直す。
>
> 💡 1 回目の修正は余分な文を減らしたが、2 問を新しく有人へ回した。どちらも答えは書けていて、「見当たりませんでした」を含むために
> ④' の情報なし検知（軽量 LLM）が `no_info` と判定した。**1 回ずつでは偶然の揺れと区別できない**ので、その 2 問だけを
> `--ids ans-11,ans-14 --repeat 5` で前後とも流すと、自己解決率は修正前 30%（3 / 10）→ 2 回目の修正 90%（9 / 10）だった。
> 修正前の「誤エスカレ 0%」のほうが偶然で、この 2 問は**元から揺れる**（残る揺れは ④' の判定側にある）。

**実測（2026-12-17・gov / ec 各 30 問と saas の API 分 10 問を 1 回）**

| 業界 | 正解 | 自己解決率 | 誤エスカレ率 | 根拠なし回答率 | 余分な文が混ざった回答 | 1 問あたり（平均・最大） | 合計 |
|---|---:|---:|---:|---:|---:|---:|---:|
| gov | 30 / 30 | 100% | 0% | 0% | 17%（5 件） | $0.0140・$0.0209・8.9 秒 | $0.42 |
| ec | 29 / 30 | 95% | 5%（`ans-10`） | 0% | 0% | $0.0147・$0.0230・9.1 秒 | $0.44 |
| saas（API 分） | 9 / 10 | 88% | 13%（`api-06`） | 0% | 0% | $0.0156・$0.0202・9.5 秒 | $0.16 |

> 💡 **落ちた 2 問は、どちらも答えがナレッジにある**（`ec_faq` の「注文内容を変更できますか？」・`saas_api` の
> 「サンドボックス環境はありますか？」）。正解の誤りではなく**検索の取りこぼし**だった。`grace/tools.py` の `RAGSearchTool` は
> 許可コレクションを順に検索し、**最初に一次閾値（0.70）を超えたコレクションで検索をやめる**。`api-06` は `saas_docs` の
> 料金プランの行（0.72）で止まり、答えのある `saas_api` は検索されなかった（`ans-10` も `ec_policy` で止まり `ec_faq` は未検索）。
> 回答役が「見当たりません」と書き、④' がそれを正しく拾って有人へ回したので、**根拠なし回答にはなっていない**（安全側の失敗）。
> 2026-12-17 に、全コレクションを検索してスコアで並べ直すよう直した（`grace/docs/tools.md`・`docs/performance_levers.md` の P-03b）。
> 修正後に `ans-10` を `--repeat 5` で流すと **5 / 5 正解**（出典に `ec_faq.csv` が入り、1 問 $0.0157）。ログで `ec_policy`（0.737）と
> `ec_faq`（0.791）が混ざり、`ec_faq` が首位に並んだことも確かめた。⚠️ `api-06` と、全問での悪化の有無はまだ測っていない。
>
> 💡 gov の余分な文 5 件の内訳: 本当に余分な断り 1 件（`ans-09`「URL は記載されていません」）・答えの文に社内用語「参照情報」が
> 混ざったもの 1 件（`fp-01`）・有人へ回す回答に付いた説明 3 件（`inc-02` / `nk-03` / `nk-04`）。
> ec と saas の API 分は 0 件で、`_EXTRANEOUS` に足すべき語は見つからなかった。

**変更の前後（2026-12-18・gov 5 問と ec 5 問を 1 回。Structured Outputs の導入と、effort の比較）**

| 条件 | 問題 | 正解 | 費用の合計 |
|---|---|---:|---:|
| 変更前（上の 2026-12-17 の記録から同じ 10 問） | gov `ans-13` `ans-14` `fp-01` `inc-01` `nk-01`・ec `ans-11` `ans-12` `kw-01` `inc-04` `nk-02` | 10 / 10 | $0.171 |
| 変更後（effort は `low` のまま） | 同じ 10 問 | 10 / 10 | $0.184（7% 増） |
| 変更後（`low`） | うち 5 問（gov `ans-13` `ans-14`・ec `ans-11` `ans-12` `nk-02`） | 5 / 5 | $0.090 |
| 回答生成と根拠検証を `medium` | 同じ 5 問 | 5 / 5 | $0.097（7% 増） |

> ⚠️ **費用の 7% 増には 2 つの原因が混ざっている。** Structured Outputs は入力を 1 回あたり約 240 トークン増やす。もう 1 つは、変更前の記録が
> 横断検索の修正（P-03b）より前で、その修正で回答に渡す検索結果が増えたこと。内訳は分けて測っていない。
>
> 💡 effort は `low` のまま。`medium` で正解は増えず、費用だけ増えた（余分な文は 0 件 → 1 件）。ただし `low` でも満点の問題なので、
> 難しい問題で差が出るかは分かっていない。

**検索の決め方の比較（2026-12-19・各 1 回。`bash scripts/eval_react.sh`）**

「計画どおり」は 0-(A) で決めた検索文のまま検索する今の方式（`executor.react_enabled: false`）。「Claude が決める」は、検索を Claude の
ツールにした方式（`true`）。問題は `eval_cases/multi_hop_{ec,saas,gov}.csv` の 10 問で、どれも 2 件のナレッジを組み合わせないと答えられない。

| 問題 | 方式 | 正解 | 費用の合計 | 1 問あたり |
|---|---|---:|---:|---:|
| 2 件のナレッジが要る 10 問 | 計画どおり | 9 / 10（`hop-08` を有人へ回した） | $0.209 | $0.021・13.8 秒 |
| 同じ 10 問 | Claude が決める | 10 / 10 | $0.273（31% 増） | $0.027・16.0 秒（16% 増） |
| 今ある 5 問（gov `fp-01` `inc-01` `nk-01`・ec `ans-12` `nk-02`） | Claude が決める | 5 / 5 | $0.123 | $0.025・14.7 秒 |

> 💡 **既定は「計画どおり」のまま。** 始める前に決めた基準（10 問で 2 問以上多く正解）に届かなかった。1 回ずつの 1 問差は偶然の揺れと区別できない。
>
> 💡 **差が小さかったのは、今のナレッジが小さいから**とみている。1 コレクション 10 件なので、1 回の検索でも必要な 2 件がほぼ結果に入る。
> 外した `hop-08` も、検索は当たっていた。「復元は Pro 以上」と書いてあるのに、回答が「無料プランが対象かは明記されていない」と言い切らず、
> ④' が情報なしと判定した。
>
> 💡 **「結果を見て次の検索を決める」動きは、10 問では 1 度も起きていない。** 10 問とも、最初の応答で検索を 2 つ同時に求め、次の応答で終えた
> （質問を分けただけで足りた）。結果を見てから検索し直したのは、答えがナレッジに無い `nk-01` と `nk-02` の言い換えだけ。
> この方式の良さを測るには、1 回目の結果を読まないと 2 回目の検索文が書けない問題と、もっと大きいナレッジが要る。

**既知の限界**

- `no_knowledge` の問題は、その業界の許可コレクション 2 つのどちらにも答えが無いことを Qdrant の中身で確かめた（saas は 2026-12-16、
  API 分と gov / ec は 2026-12-17）。ナレッジを足したら期待が変わりうるので、見直すこと
- 36 問では区間が広い（22 問で満点でも 95% 区間の下限は 85%）。数問の差で「良くなった」と言わず、`--repeat` と `compare` の問題ごとの差を見る
- 余分な文の採点（`_EXTRANEOUS`）は saas の業務方針の語が中心。gov / ec の 60 問の回答を読んだ範囲（2026-12-17）では足すべき語は無かった

---

## 8. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-12-16 | 新規作成。`scripts/eval_support.py` と問題ファイル（saas・36 問の下書き）の新設に合わせて書き、§4.1.1・§4.1.3 を実行して確かめた（実 LLM での実測は未実施） |
| 1.1 | 2026-12-16 | 余分な文の採点（`extraneous_sentences` と KPI）を追加し、実 LLM での実測を §7 に記録。出力先が既にあるときは、流す前に理由を出して止まる |
| 1.2 | 2026-12-17 | 問題を gov・ec の各 30 問と saas の API 分 10 問に広げ（`VERTICALS`）、§7 を 3 業界の表にした。実 LLM では未測定 |
| 1.3 | 2026-12-17 | gov / ec 各 30 問と saas の API 分 10 問を実 LLM で 1 回ずつ流した結果を §7 に記録（落ちた 2 問は検索の取りこぼし） |
| 1.4 | 2026-12-17 | 横断検索の修正（P-03b）後に `ans-10` を 5 回流した結果を §7 に記録（`api-06` と全問は未測定） |
| 1.5 | 2026-12-18 | Structured Outputs の前後（10 問）と effort の比較（5 問）の実測を §7 に記録 |
| 1.6 | 2026-12-19 | 検索の決め方（計画どおり／Claude が決める）の比較を §7 に記録。問題ファイル `multi_hop_*.csv`（10 問）と `eval_react.sh` を追加し、`summary.json` の条件に `react_enabled` を残すようにした |
| 1.7 | 2026-12-22 | 式と合計の金額が食い違う回答を `wrong_answer` にした（`amount_conflicts()`。判定は `grace.tools.find_amount_conflicts`）。以前は、冒頭の合計が間違っていても、後ろに正しい金額があれば `resolved` だった。この変更より前の結果と `--baseline` で比べるときは、前の結果の判定は当時のまま |
| 1.8 | 2026-12-23 | 迷いやすい 6 問の正解を利用者が確認し、元のままとしたことを §7 に記録（問題ファイルは変えていない。残りは下書きのまま） |
| 1.9 | 2026-12-28 | 元データの説明に、`ec_policy_anthropic` へ足した `ec_policy_terms.csv` を追記 |

---

## 付録: 依存関係図

```mermaid
flowchart LR
    EV["eval_support.py"]
    CORE["backend/app/core/support_agent.py"]
    VERT["backend/app/core/verticals.py"]
    CFG["grace/config.py"]
    QW["qdrant_client_wrapper.py"]
    SDK["anthropic / qdrant_client"]
    EV --> CORE
    EV --> VERT
    EV --> CFG
    EV --> QW
    EV --> SDK
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class EV,CORE,VERT,CFG,QW,SDK default
```
