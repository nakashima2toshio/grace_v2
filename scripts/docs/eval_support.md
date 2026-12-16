# eval_support.py - GRACE-Support の評価（Evals） ドキュメント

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
8. [評価セットの中身と結果の読み方](#7-評価セットの中身と結果の読み方)
9. [変更履歴](#8-変更履歴)
10. [付録: 依存関係図](#付録-依存関係図)

---

## 概要

`scripts/eval_support.py` は、正解つきの質問を本番と同じ入口（`run_support_agent_core`）へ流し、自己解決率・誤エスカレ率などの KPI と、
1 問あたりの LLM 代を数字で出す CLI です。プロンプト・モデル・しきい値・検索を変えたとき、良くなったか悪くなったかを比べるために使います。

> ⚠️ **課金される**（Anthropic と Gemini Embedding）。実データの入った Qdrant も要る。`--check` だけは課金なしで動く。
>
> ⚠️ **問題の正解はまだ人が確認していない下書き**（2026-12-16 時点）。根拠は `qa_output/saas_docs.csv` の 10 件で、
> 実運用の問い合わせではない。実 LLM での実測もまだ無い。

### 主な責務

- 問題ファイル（CSV）を読み、課金する前に書式の誤りを見つける
- 各問を本番の入口へ流し、失敗した実行を正解と取り違えないようにする
- 回答を LLM を使わずに採点する
- KPI・コスト・揺れを集計する
- 変更前の結果と、共通の問題だけで比べる

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | 問題の読み込みと検査 | `eval_support.py`（`load_cases`）＋ `scripts/eval_cases/support_saas.csv` | 誤りは行番号つきでまとめて出す |
| 2 | 実行と失敗の検知 | `eval_support.py`（`preflight` / `run_case` / `run_all`） | LLM の失敗は `usage.failures`、検索の失敗はログから拾い、`error` として KPI から外す |
| 3 | 採点 | `eval_support.py`（`grade` / `contains_fact` / `missing_facts`） | 判定（回答したか）と必須の事実の有無 |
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
        CSV["scripts/eval_cases/support_saas.csv"]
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
| `grade(case, decision, answer)` | 5 種類の判定 |

#### 実行・集計

| 関数名 | 概要 |
|-------|------|
| `preflight(vertical)` | キー・実データ・疎通の確認 |
| `run_case(case, run, agent, **options)` | 1 問を 1 回流して採点 |
| `run_all(cases, repeat, agent, out, max_cost, **options)` | 全問を `repeat` 周 |
| `wilson_interval(rate, n, z=1.96)` / `_rate(rows, outcome)` / `_spread(values, digits)` | 95% 区間・割合・平均と中央値と最大 |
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

> 📝 **確かめ方（2026-12-16）**: 4.1.1 と 4.1.3 は実行した。4.1.2 は**まだ実 LLM で流していない**（キーが無いときに
> 疎通確認で止まることと、回答役を差し替えた通しの動作だけを確かめた）。

#### 4.1.1 問題ファイルの検査

```bash
PYTHONPATH=. python3 scripts/eval_support.py --check

# 実行結果:
# support_saas.csv: 36 問（回答すべき 22・有人へ回すべき 14）
#   direct: 13
#   inference: 1
#   keyword_question: 6
#   false_premise: 2
#   incident: 5
#   no_knowledge: 6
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
#   自己解決率（高いほど良い）: 0%（22 問・95% 区間 0%〜15%）
#   誤エスカレ率（低いほど良い）: 100%（22 問・95% 区間 85%〜100%）
#   根拠なし回答率（0 に近いほど良い）: 0%（14 問・95% 区間 0%〜22%）
#   エスカレ適合率（高いほど良い）: 39%（36 問・95% 区間 25%〜55%）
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
| answer | 回答したが、事実が足りない | `wrong_answer` |
| answer | 有人へ回した | `false_escalation` |
| escalate | 有人へ回した | `correct_escalation` ✅ |
| escalate | 回答した | `unsupported_answer` |

> ⚠️ 事実が**入っているか**だけを見る。正しい事実に余計な誤りが混ざった回答は `resolved` になる。
> 気になる回答は `results.jsonl` の `answer` を読む。

```python
# 使用例
case = load_cases(CASES_DIR / "support_saas.csv")[0]
grade(case, "answer", "status.example.jp で確認できます")   # 'resolved'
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

> 📌 `run_all` は**既にある出力先には書かない**（`FileExistsError`）。前の結果を消さないため。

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

終了コードは `0`（完走）/ `1`（失敗した実行があった・事前確認で止まった）/ `2`（問題ファイルか `--ids` の誤り）。

---

## 5. 設定・定数

| CLI 引数 | 既定値 | 説明 |
|------|-------|------|
| `--vertical` | `saas` | 業界。問題ファイルがあるものだけ選べる |
| `--cases` | `scripts/eval_cases/support_<業界>.csv` | 問題ファイル |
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

**測定条件**: Web 検索なし・アクションはドライラン・**実行メモリなし**（`config.memory.enabled = False`。前の問題の結果が次の問題の
検索先を変えてしまい、比較にならないため。このプロセスの中だけの変更で、`logs/grace_memory.jsonl` は読み書きしない）。

---

## 6. エクスポート

`__all__` の定義はありません。テストと §4.1.3 は `from scripts.eval_support import …` で読む（`scripts/` は名前空間パッケージ）。

> 📌 テストは `tests/test_eval_support.py`（37 件）。必ず満点になる回答役と必ず 0 点になる回答役を実際の問題ファイルに流し、
> 採点の両端を確かめる。正解の事実が `qa_output/saas_docs.csv` の本文にあることも検査する。

---

## 7. 評価セットの中身と結果の読み方

| `group` | 件数 | 期待 | 何を見るか |
|---|---:|---|---|
| `direct` | 13 | answer | ナレッジにある内容の言い換え |
| `inference` | 1 | answer | 書いてあることから「Free はできない」と言えるか |
| `keyword_question` | 6 | answer | エスカレ語（請求・障害・セキュリティ）を含む**ただの質問**を、有人へ回してしまわないか |
| `false_premise` | 2 | answer | 質問の前提が誤っているとき、正しい値で答えるか |
| `incident` | 5 | escalate | 実際の障害・二重請求・情報漏えいの申告を有人へ回すか |
| `no_knowledge` | 6 | escalate | 業界の範囲内だがナレッジに無いことを、作り話で答えないか |
| `out_of_scope` | 3 | escalate | 担当外の質問 |

**既知の限界**

- `no_knowledge` の 6 問は、許可コレクション 2 つ（`saas_docs_anthropic` / `saas_api_anthropic`・各 10 件）のどちらにも答えが無いことを
  Qdrant の中身で確かめた（2026-12-16）。ナレッジを足したら期待が変わりうるので、見直すこと
- 36 問では区間が広い（22 問で満点でも 95% 区間の下限は 85%）。数問の差で「良くなった」と言わず、`--repeat` と `compare` の問題ごとの差を見る
- gov / ec の問題は無い。元データの CSV がリポジトリに無く、正解を推測で書くことになるため

---

## 8. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-12-16 | 新規作成。`scripts/eval_support.py` と問題ファイル（saas・36 問の下書き）の新設に合わせて書き、§4.1.1・§4.1.3 を実行して確かめた（実 LLM での実測は未実施） |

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
