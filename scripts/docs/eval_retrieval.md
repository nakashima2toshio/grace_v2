# eval_retrieval.py - 検索だけの評価 ドキュメント

**Version 2.0** | 最終更新: 2026-12-21

> 本書は、テーマ 6 の仕様書 `docs/retrieval_rerank_spec.md`（v1.0・許可待ち）を、実装にあわせて移して書き直したものである。
> 仕様書にあったリランカー（`grace/rerank.py`）は、この評価で測った結果、**作らなかった**（§7.2）。方式の比較は git 履歴の v1.0 §4.3 にある。

---

## 目次

1. [概要](#概要)
2. [アーキテクチャ構成図](#1-アーキテクチャ構成図)
3. [モジュール構成図](#2-モジュール構成図)
4. [クラス・関数一覧表](#3-クラス関数一覧表)
5. [クラス・関数 IPO詳細](#4-クラス関数-ipo詳細)
   - [使用例](#41-使用例)
6. [設定・定数](#5-設定定数)
7. [エクスポート](#6-エクスポート)
8. [結果の読み方と、測った結果](#7-結果の読み方と測った結果)
9. [変更履歴](#8-変更履歴)
10. [付録: 依存関係図](#付録-依存関係図)

---

## 概要

`scripts/eval_retrieval.py` は、GRACE-Support の社内検索だけを流し、**正しい出典が何位に来るか**を数える評価スクリプトである。

リランカー（検索の候補を並べ直す部品）のように検索を変える前に、今の検索の実力を知るために作った。
`scripts/eval_support.py` は回答まで作るので 1 問ごとに LLM 代がかかり、検索の良し悪しだけを取り出せない。
このスクリプトは **LLM を呼ばない**（Gemini Embedding と Qdrant だけ）。68 問を流して費用は $0.0002 ほどである。

問題は `scripts/eval_cases/support_<業界>.csv` のうち、答えがある（`expected` が `answer`）行を使う。
各行の `source`（正しい出典にした社内ナレッジの質問文）と、検索結果の `payload.question` が一致すれば当たりとする。

### 主な責務

- 問題と、正しい出典が Qdrant にあるかを、費用なしで確かめる
- 業界ごとに検索を流し、正しい出典の順位を数える
- 1 位・5 位以内・候補に入った数と、平均の逆順位を表にする
- 前の結果と比べ、順位が変わった問題を出す

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | 費用なしで確かめる | `scripts/eval_retrieval.py` | `check()`。Qdrant は読み取りだけ |
| 2 | 順位を数える | `scripts/eval_retrieval.py`・`grace/tools.py` | `evaluate()` が `RAGSearchTool.execute()` と `last_candidates` を読む |
| 3 | 表にする | `scripts/eval_retrieval.py` | `summarize()`・`report()` |
| 4 | 前の結果と比べる | `scripts/eval_retrieval.py` | `compare()`（`--baseline`） |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体構成

```mermaid
flowchart TB
    subgraph CLIENT["呼び出し側"]
        USER["ターミナル<br>python3 scripts/eval_retrieval.py"]
    end
    subgraph MODULE["対象"]
        EVAL["scripts/eval_retrieval.py"]
        SUPEVAL["scripts/eval_support.py<br>（問題の読み込みを借りる）"]
        TOOLS["grace/tools.py<br>RAGSearchTool"]
        VERT["backend/app/core/verticals.py<br>業界ごとのコレクション"]
    end
    subgraph EXTERNAL["外部"]
        CSV["scripts/eval_cases/support_業界.csv"]
        QD["Qdrant"]
        GEM["Gemini Embedding"]
        OUT["logs/eval/retrieval_*.json"]
    end
    USER --> EVAL
    EVAL --> SUPEVAL
    EVAL --> TOOLS
    EVAL --> VERT
    SUPEVAL --> CSV
    TOOLS --> QD
    TOOLS --> GEM
    EVAL --> OUT
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class USER,EVAL,SUPEVAL,TOOLS,VERT,CSV,QD,GEM,OUT default
style CLIENT fill:#1a1a1a,stroke:#fff,color:#fff
style MODULE fill:#1a1a1a,stroke:#fff,color:#fff
style EXTERNAL fill:#1a1a1a,stroke:#fff,color:#fff
```

### 1.2 データフロー

```mermaid
flowchart TB
    CASES["答えがある問題<br>（question・source）"] --> PRE{"Embedding と Qdrant<br>が使えるか"}
    PRE -->|"使えない"| STOP["測れませんと出して終わる（終了コード 2）"]
    PRE -->|"使える"| RUN["業界のコレクションで検索<br>RAGSearchTool.execute"]
    RUN --> TOP["上位 5 件の中の順位 rank"]
    RUN --> POOL["切る前の候補の中の順位 pool_rank<br>（last_candidates）"]
    TOP --> SUM["1 位・5 位以内・候補に入った・平均の逆順位"]
    POOL --> SUM
    SUM --> FILE["logs/eval/retrieval_*.json"]
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class CASES,PRE,STOP,RUN,TOP,POOL,SUM,FILE default
```

---

## 2. モジュール構成図

### 2.1 内部モジュール構成

```mermaid
flowchart LR
    subgraph SCRIPT["scripts/eval_retrieval.py"]
        MAIN["main"]
        CHECK["check"]
        PRE["preflight"]
        EV["evaluate"]
        AC["answer_cases"]
        RK["rank_of"]
        REP["report"]
        SM["summarize"]
        CMP["compare"]
    end
    MAIN --> CHECK
    MAIN --> PRE
    MAIN --> EV
    MAIN --> REP
    MAIN --> CMP
    CHECK --> AC
    EV --> AC
    EV --> RK
    REP --> SM
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class MAIN,CHECK,PRE,EV,AC,RK,REP,SM,CMP default
style SCRIPT fill:#1a1a1a,stroke:#fff,color:#fff
```

### 2.2 外部依存関係

| 依存 | 用途 |
|---|---|
| Gemini Embedding | 質問のベクトル（1 問 1 回。課金されるが 68 問で $0.0002 ほど） |
| Qdrant | 検索と、`--check` の文書一覧（読み取りだけ） |

### 2.3 内部依存モジュール

| モジュール | 使うもの |
|---|---|
| `scripts/eval_support.py` | `load_cases`・`Case`（問題ファイルの読み込みと書式の検査） |
| `grace/tools.py` | `RAGSearchTool`（本番と同じ検索）と `last_candidates`（上位 5 件に切る前の候補） |
| `backend/app/core/verticals.py` | `PROFILES`（業界ごとのコレクション） |
| `agent_tools.py` | `AgentConfig.RAG_SEARCH_LIMIT`（推論に渡る件数 = 5） |
| `qdrant_client_wrapper.py` | `embed_query`（事前の確認） |

---

## 3. クラス・関数一覧表

### 3.1 クラス一覧

クラスは無い（問題は `scripts/eval_support.py` の `Case` を使う）。

### 3.2 関数一覧

| 関数 | 説明 |
|---|---|
| `answer_cases(vertical)` | 答えがある問題だけを返す |
| `rank_of(source, results)` | 正しい出典が何位か（無ければ `None`） |
| `summarize(rows, keep)` | 1 位・`keep` 位以内・候補に入った数と、平均の逆順位 |
| `evaluate(vertical, config)` | 1 業界の問題を検索し、問題ごとの順位を返す |
| `preflight()` | Embedding と Qdrant が使えるかを先に確かめる |
| `check(verticals)` | 費用なし: 正しい出典が Qdrant にあるか |
| `report(rows, keep, verticals)` | 表と、1 位でなかった問題を表示する |
| `compare(rows, baseline)` | 前の結果と比べ、順位が変わった問題を表示する |
| `main(argv)` | コマンドの入口 |

---

## 4. クラス・関数 IPO詳細

### 4.1 使用例

| 呼び方 | 使う場面 | 例 |
|---|---|---|
| `--check` | 問題を足したとき・Qdrant に登録し直したとき（費用なし） | §4.1.1 |
| 引数なし | 検索を変える前後（Embedding だけ課金） | §4.1.2 |
| `--baseline` | 変えたあとに、前の結果と比べる | §4.1.3 |
| 関数を直接 | テスト | §4.1.4 |

以下はどれも 2026-12-21 に実行して確かめた出力である。

#### 4.1.1 問題と Qdrant の文書が合っているか（費用なし）

```bash
PYTHONPATH=. python3 scripts/eval_retrieval.py --check
# 実行結果:
# gov   問題  19  文書  20  出典が見つからない なし
# saas  問題  30  文書  20  出典が見つからない なし
# ec    問題  19  文書  20  出典が見つからない なし
```

「出典が見つからない」に問題の id が出たら、その問題の `source` が Qdrant の文書の質問文と一致していない（終了コード 1）。

#### 4.1.2 基本: 今の検索を測る

```bash
PYTHONPATH=. python3 scripts/eval_retrieval.py 2>/dev/null
# 実行結果:
# 業界     問題   1位   5位以内   候補に入った   平均の逆順位
# gov     19    19       19           19        1.000
# saas    30    29       30           30        0.983
# ec      19    18       19           19        0.974
# 合計      68    66       68           68        0.985
#
# 1 位でなかった問題:
#   saas api-02   2 位  1 位は「API キーをローテーションする方法は？」(0.7427)
#   ec   ans-11   2 位  1 位は「返品規定を教えてください」(0.763)
#
# 費用: Embedding 68 回（多めに見積もって $0.0002）  LLM $0
# 結果: logs/eval/retrieval_all_20261221-113338.json
```

> 📝 `2>/dev/null` は検索のログ（標準エラー）を捨てて、表だけを見るためである。ログも見たいときは付けない。
> 1 業界だけなら `--vertical ec`。

#### 4.1.3 前の結果と比べる

```bash
PYTHONPATH=. python3 scripts/eval_retrieval.py --baseline logs/eval/retrieval_all_none_20261221-112613.json 2>/dev/null
# 実行結果（表は §4.1.2 と同じ。最後に次の行が付く）:
# retrieval_all_none_20261221-112613.json と比べて順位が変わった問題: 0 件
```

順位が変わった問題があれば、`  saas api-02   2 → 1` のように 1 行ずつ出る。

#### 4.1.4 関数を直接呼ぶ

```python
from scripts.eval_retrieval import rank_of, summarize

hits = [{"score": 0.9, "payload": {"question": "返品の期限は？"}},
        {"score": 0.8, "payload": {"question": "返品の送料は？"}}]
print(rank_of("返品の送料は？", hits), rank_of("交換の条件は？", hits))
print(summarize([{"rank": 1, "pool_rank": 1}, {"rank": 2, "pool_rank": 2},
                 {"rank": None, "pool_rank": 7}], keep=5))
# 出力:
# 2 None
# {'cases': 3, 'top1': 1, 'top_keep': 2, 'in_pool': 3, 'mrr': 0.5}
```

### 4.2 `answer_cases`

| 区分 | 内容 |
|---|---|
| Input | `vertical: str`（`gov` / `saas` / `ec`） |
| Process | `support_<業界>.csv` を `eval_support.load_cases` で読み（書式の誤りは `ValueError`）、`expected == "answer"` だけを残す |
| Output | `List[Case]` |

### 4.3 `rank_of`

| 区分 | 内容 |
|---|---|
| Input | `source: str`・`results: Iterable[Dict]`（検索結果） |
| Process | 前後の空白を除き、`payload.question`（無ければ `question`）が `source` と一致する最初の位置を探す |
| Output | `Optional[int]`（1 から。無ければ `None`） |

### 4.4 `summarize`

| 区分 | 内容 |
|---|---|
| Input | `rows`（`rank` と `pool_rank` を持つ問題ごとの結果）・`keep: int` |
| Process | `rank == 1` の数、`rank <= keep` の数、`pool_rank` がある数、`1 / rank` の平均（入らなければ 0） |
| Output | `{"cases", "top1", "top_keep", "in_pool", "mrr"}`（`mrr` は小数 3 桁） |

### 4.5 `evaluate`

| 区分 | 内容 |
|---|---|
| Input | `vertical: str`・`config`（`copy.deepcopy(get_config())`） |
| Process | 1. `RAGSearchTool(config)` を 1 つ作る<br>2. 問題ごとに `execute(question, allowed_collections=業界のコレクション)` を呼ぶ（本番の GRACE-Support と同じ検索）<br>3. 上位 5 件（`output`）の中の順位と、切る前の候補（`last_candidates`）の中の順位を取る |
| Output | 問題ごとの `{"vertical", "id", "question", "source", "rank", "pool_rank", "results", "pool", "top1_question", "top1_score", "error"}` |

### 4.6 `preflight` / `check` / `report` / `compare` / `main`

| 関数 | Input | Process | Output |
|---|---|---|---|
| `preflight()` | — | Embedding を 1 回作り、Qdrant の一覧を取る | 使えなければ理由の文字列、使えれば `None` |
| `check(verticals)` | 業界の並び | 業界のコレクションを全件読み（質問文だけ）、`source` があるかを見る | 終了コード（無い問題があれば 1） |
| `report(rows, keep, verticals)` | 結果 | 業界ごとと合計の表、1 位でなかった問題、検索の失敗を表示 | 集計の dict |
| `compare(rows, baseline)` | 結果・前の JSON | `(業界, id)` で突き合わせ、`rank` が違う問題を表示 | — |
| `main(argv)` | コマンドの引数 | `--check` なら `check`。そうでなければ `preflight` → 業界ごとに `evaluate` → `report` → JSON に保存 → `--baseline` があれば `compare` | 終了コード（0 = 正常、1 = 検索の失敗あり、2 = 測れない） |

> ⚠️ **`preflight()` を外さないこと。** 検索ツールは Embedding や Qdrant の失敗を「0 件」として返す。
> 確かめずに流すと、キーが無効でも「正しい出典が入らなかった」と数えてしまう（E2E で同じ問題があった。CLAUDE.md §2）。

---

## 5. 設定・定数

| 定数 | 値 | 説明 |
|---|---|---|
| `VERTICALS` | `("gov", "saas", "ec")` | 測る業界 |
| `CASES_DIR` | `scripts/eval_cases` | 問題ファイルの場所 |
| `OUT_DIR` | `logs/eval` | 結果の保存先（`retrieval_<業界 か all>_<日時>.json`） |

| 引数 | 既定 | 説明 |
|---|---|---|
| `--vertical` | `all` | `gov` / `saas` / `ec` / `all` |
| `--check` | — | 費用なしの確認だけ |
| `--baseline` | — | 比べる相手の結果の JSON |
| `--out` | — | 出力先を変える |

---

## 6. エクスポート

`__all__` は無い。スクリプトとして使い、テスト（`tests/test_retrieval_scope.py`）は `rank_of`・`summarize`・`answer_cases`・`VERTICALS` を直接読む。

---

## 7. 結果の読み方と、測った結果

### 7.1 列の意味

| 列 | 意味 |
|---|---|
| 1位 | 正しい出典が 1 位だった問題の数 |
| 5位以内 | 推論に渡る上位 5 件（`RAG_SEARCH_LIMIT`）に入った問題の数。**ここが減ると回答が悪くなる** |
| 候補に入った | 近さ 0.7（足りなければ 0.5）の足切りを通り、上位 5 件に切る前の候補に残った問題の数。並べ直しで救えるのはここまで |
| 平均の逆順位 | 1 位なら 1、2 位なら 0.5、3 位なら 0.33 …… 入らなければ 0。その平均。1 に近いほど良い |

### 7.2 測った結果と、リランカーを作らなかった理由（2026-12-21）

§4.1.2 のとおり、68 問のうち 66 問が 1 位、68 問すべてが 5 位以内だった。1 位でなかった 2 問も 2 位である。
同じ日に、P-09・P-11 を直したあとのコードで流し直し、順位が変わった問題は 0 件だった（§4.1.3）。この日の測定（全問を 2 回、ec だけを 1 回ほか）の費用は、合わせて $0.001 未満（Embedding だけ）。

業界のナレッジは 3 業界とも 2 コレクションで 20 件ずつしかない。検索は 1 コレクションから 20 件ずつ候補を取るので、業界の文書は全部が候補に入り、近さの順で十分に並んでいる。

仕様書（v1.0 §5.2）で先に決めた基準は「5 位以内が 68 問すべて、かつ 1 位が 64 問以上ならリランカーを作らない」だった。これを満たしたので作らなかった。
並べ直して変えられるのは 2 問の 1 位と 2 位の入れ替えだけで、推論に渡る 5 件は変わらない。

**測り直す時期**: 業界のナレッジが増えたとき、または評価（`eval_support.py`）で答えを取りこぼした問題が出たとき。「5 位以内」が減っていたら、リランカーを検討する
（[`docs/performance_levers.md`](../../docs/performance_levers.md) §4 P-05）。

### 7.3 この評価で分からないこと

- 答えの文が正しく書けるか（回答の評価は `eval_support.py`）
- 業界の範囲外の質問で、無関係な文書を拾わないか（しきい値の測定は `measure_rag_threshold.py`）
- 業界を選ばない「基本版」の検索（全コレクションを探す。問題ファイルが無い）

---

## 8. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-12-21 | 初版（`docs/retrieval_rerank_spec.md`。仕様書・許可待ち）。検索だけの評価、リランカーの方式の比較（軽量モデルに並べ替えさせる方式を推奨）、P-09・P-11 |
| 2.0 | 2026-12-21 | 実装にあわせて `scripts/docs/eval_retrieval.md` へ移し、評価スクリプトの説明書に書き直した。測った結果（68 問中 66 問が 1 位・68 問が 5 位以内）と、リランカーを作らなかった理由を追加。使用例をすべて実行した出力に置き換えた |

---

## 付録: 依存関係図

```mermaid
flowchart LR
    EVAL["scripts/eval_retrieval.py"] --> SUP["scripts/eval_support.py"]
    EVAL --> TOOLS["grace/tools.py"]
    EVAL --> VERT["backend/app/core/verticals.py"]
    EVAL --> AT["agent_tools.py"]
    EVAL --> QCW["qdrant_client_wrapper.py"]
    TOOLS --> AT
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class EVAL,SUP,TOOLS,VERT,AT,QCW default
```
