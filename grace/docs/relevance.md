# relevance.py - 検索結果の判定（RAG 適合性の判定） ドキュメント

**Version 2.2** | 最終更新: 2026-12-29

> **状態: 採用済み（2026-12-29）。** 評価で合格の基準を満たした（§5.4）。B（Web 検索 OFF なら判定しない）も入っている。

> **確かめたことと、まだ確かめていないこと**
>
> | 項目 | 状態 | 該当箇所 |
> |---|---|---|
> | 前の判定が「NO」と先に答え、あとの説明と食い違う | 保存済みの実行ログ 80 回分を読んで確かめた（費用 $0） | §4.2 |
> | 前は Web 検索が OFF のときも判定の AI を呼び、結果を捨てていた | コードを読んで確かめた。上の 80 回はすべて Web OFF の評価 | §4.3 |
> | 型・結論の決め方・失敗時・Web OFF で呼ばないこと | 単体テストで確かめた（LLM はスタブ。費用 $0） | §5.1 |
> | 判定の正しさ・時間 | 測った（800 回・$0.161）。手直し 1 回で合格 | §5.4 |
> | Web ON のとき、不要な Web 検索がどれだけ走っていたか | **未測定**（保存ログに Web ON の記録が無い） | §5.3 |

---

## 目次

- [概要](#概要)
- [1. アーキテクチャ構成図](#1-アーキテクチャ構成図)
- [2. モジュール構成図](#2-モジュール構成図)
- [3. 利用者から見て変わったこと](#3-利用者から見て変わったこと)
- [4. 前の判定と、今の判定（重点解説）](#4-前の判定と今の判定重点解説)
- [5. 確かめ方と費用（重点解説）](#5-確かめ方と費用重点解説)
- [6. 範囲と決めたこと（重点解説）](#6-範囲と決めたこと重点解説)
- [7. クラス・関数一覧表](#7-クラス関数一覧表)
- [8. クラス・関数 IPO詳細](#8-クラス関数-ipo詳細)
- [9. 設定・定数](#9-設定定数)
- [10. エクスポート](#10-エクスポート)
- [11. 変更履歴](#11-変更履歴)
- [付録: 依存関係図](#付録-依存関係図)

---

## 概要

GRACE-Support は社内検索のあと、「この検索結果で質問に答えられるか」を軽量モデルに判定させる（`Executor._evaluate_rag_relevance`）。
足りないと判定すると、Web 検索を**追加**で行う。社内検索の結果は捨てない。

2026-12-29 までの判定は「YES か NO とだけ答える」形だったので、モデルは**考える前に結論を書いていた**。NO と書いたあとの説明で「根拠はそろっている」と述べる例が繰り返し出ていた。
結論の読み取りも、返事の中に `YES` の文字があるかを見るだけだった。

これを次の 2 点で直した。

- **A. 結論を最後に出す**: 事項ごとに「根拠 → 満たすか」を決まった形（Structured Outputs）で答えさせる。全体の結論はモデルに書かせず、コードが「全事項を満たすか」で決める。
- **B. 使わない判定を呼ばない**: Web 検索が OFF のときは、結果を使わないので判定そのものを省く。

### 主な責務

- 判定の指示文を、質問・検索結果・担当範囲から組み立てる
- 事項ごとの根拠と可否を、決まった形で受け取る
- 全事項の可否から、検索結果が足りるかを決める
- 判定できなかったこと（API エラー・壊れた返事）を、判定結果と区別して返す

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|---|---|---|
| 1 | 指示文の組み立て | `relevance.build_relevance_prompt()` | 担当範囲があれば、範囲外の事項を数えないよう 1 行足す |
| 2 | 決まった形で受け取る | `relevance.RelevanceItem` / `RelevanceResponse` | `llm_compat` の `response_schema` に渡す（根拠検証と同じ仕組み） |
| 3 | 足りるかを決める | `RelevanceResponse.relevant` | `satisfied` がすべて真なら真 |
| 4 | 判定できなかったことを区別する | `relevance.judge_relevance()` | 失敗は `None`。`Executor` が「足りる」とみなす |

### 主要機能一覧

| 機能 | 説明 |
|---|---|
| `build_relevance_prompt()` | 指示文を組み立てる |
| `judge_relevance()` | 軽量モデルを 1 回呼び、判定結果か `None` を返す |
| `RelevanceResponse.relevant` | 全体の結論 |
| `Executor._evaluate_rag_relevance()` | `judge_relevance()` を呼ぶだけの薄い入口（[`executor.md`](./executor.md)） |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体構成

```mermaid
flowchart TB
    subgraph Caller["呼び出し側"]
        EX["grace/executor.py<br>Executor（社内検索の直後）"]
        EV["scripts/eval_rag_relevance.py<br>判定だけの評価"]
    end
    subgraph Target["対象（本書）"]
        RL["grace/relevance.py<br>指示文・型・判定"]
    end
    subgraph External["外部"]
        LC["grace/llm_compat.py<br>create_chat_client"]
        API["Anthropic Claude<br>claude-haiku-5-5"]
    end
    EX --> RL
    EV --> RL
    RL --> LC
    LC --> API
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class EX,EV,RL,LC,API default
style Caller fill:#1a1a1a,stroke:#fff,color:#fff
style Target fill:#1a1a1a,stroke:#fff,color:#fff
style External fill:#1a1a1a,stroke:#fff,color:#fff
```

### 1.2 データフロー

```mermaid
flowchart TB
    R["社内検索が成功"] --> W{"Web 検索は ON か"}
    W -->|"OFF"| N["判定を呼ばずに進む<br>（B）"]
    W -->|"ON"| S{"スコアは 0.64 以上か"}
    S -->|"未満"| WEB["Web 検索を追加"]
    S -->|"以上"| J["judge_relevance<br>（A: 事項ごとに根拠 → 可否）"]
    J -->|"全事項を満たす"| K["Web 検索をしない"]
    J -->|"満たさない事項がある"| WEB
    J -->|"判定できない"| K
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class R,W,N,S,WEB,J,K default
```

---

## 2. モジュール構成図

### 2.1 内部モジュール構成

```mermaid
flowchart LR
    P["RELEVANCE_PROMPT"] --> B["build_relevance_prompt()"]
    B --> J["judge_relevance()"]
    T["RelevanceItem"] --> RR["RelevanceResponse"]
    RR --> J
    J --> D["RelevanceResponse.relevant"]
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class P,B,J,T,RR,D default
```

### 2.2 外部依存関係

| ライブラリ | 用途 |
|---|---|
| `pydantic` | 返事の型（すでに使っている。新しいパッケージは入れない） |

### 2.3 内部依存モジュール

| モジュール | 用途 |
|---|---|
| `grace.llm_compat` | `create_chat_client()` と、`response_schema` による Structured Outputs |

---

## 3. 利用者から見て変わったこと

| 場面 | 前 | 今 |
|---|---|---|
| Web 検索 ON・社内資料で足りる質問 | 誤って「足りない」と判定すると、Web を検索して待ち時間が延び、関係の薄い出典が混ざりえた | 誤りが減り、社内資料だけで答える（判定の正解は §5.4。回答まで通した確認はまだ） |
| Web 検索 ON・社内資料では足りない質問 | Web を検索する | 同じ |
| Web 検索 OFF | 判定を呼んで待ち、結果は捨てる（平均 1.1 秒） | 判定を呼ばない。その分早く終わる |

⚠️ **遅くなる面もある。** 毎回根拠を書くので、評価では 1 回の平均が 0.85 秒から 1.31 秒に延びた。Web 検索 ON の質問だけに効く（OFF なら判定そのものが無い）。

---

## 4. 前の判定と、今の判定（重点解説）

### 4.1 前の判定（2026-12-29 まで）

- 指示文の最後は「判定対象の事項をすべて満たせる場合は YES、満たせない事項が残る場合は NO とだけ回答してください。」
- 出力の上限は 256 トークン。
- 結論は `"YES" in answer`（返事を大文字にしたもの）で読んでいた。空の返事と例外は「足りる」とみなした。
- 全文は、比べる相手として `scripts/eval_rag_relevance.py::BEFORE_PROMPT` に残してある。

### 4.2 保存ログで見つかったこと（費用 $0）

評価の実行ログ（2026-12-16〜22）に残る判定 80 回を数えた。

| 返事の形 | 回数 | 判定 | 平均時間 |
|---|---:|---|---:|
| 「YES」だけ | 22 | 足りる | 0.75 秒（「NO」だけと合わせて） |
| 「NO」だけ | 21 | 足りない | 同上 |
| 「NO」で始まり、説明が続く | 34 | 足りない | 1.62 秒（下の行と合わせて） |
| 「NO」で始まり、説明の中に「YES」の文字がある | 3 | **足りる** | 同上 |

「YES だけ・NO だけ」という指示に反して、37 回は説明を書いている。

⚠️ **「NO」がすべて誤りなのではない。** 80 回には、社内資料に答えが無い質問（監査ログの保存期間など）を繰り返し流した評価が含まれ、そこでの NO は正しい。問題は次の 2 つである。

1. **説明と結論が食い違う。** 「4000 円の品物を代金引換で沖縄へ送る」（`hop-04`）を 10 回流した記録では、必要な 2 件（代引手数料と送料）が検索で見つかっているのに 9 回が NO で始まり、8 回が「足りない」になった。そのうち 7 回は、説明の中で両方とも根拠として使えると書いている（残り 1 回は、質問にある注文金額を「分からない」とした誤り）。
2. **結論の読み取りが偶然に左右される。** 説明に「YES」の文字が出ただけで「足りる」になる。上の 3 回のうち 1 回は、基準の文「すべて満たせる場合は YES」を引用しただけだった。

判定へ渡す検索結果の上限 1200 字は原因ではない。3 業界の文書は、長いほうから 5 件を合わせても 731 字である。

### 4.3 使わない判定を呼んでいた

判定の結果は「Web 検索を追加するか」だけに使う。Web 検索が OFF のとき、`Executor` は判定のあとで「追加しない」に書き換えていたので、呼ぶ意味が無かった。
今は `_web_search_allowed()` を先に見て、OFF なら判定を省く。スコア不足の場合も、OFF なら Web へ行かない（前と同じ）。

### 4.4 今の指示文（`RELEVANCE_PROMPT`）

```text
以下の【検索結果】が、【ユーザーの質問】に答えるための根拠として使えるかを判定してください。

{scope_block}【手順】
1. 質問が尋ねている事項を items に分けて並べる（1 つなら 1 件）
   質問が答えを求めている事項だけを並べる。検索結果に書いてあるだけの事項、質問が前提として述べているだけの事項、
   尋ねられていない細部（手順・条件・背景など）は足さない
{scope_rule}2. 事項ごとに、根拠になる検索結果の記述を evidence に短く書く（無ければ「なし」）
3. evidence からその事項に答えられるなら satisfied を true にする。次の場合も答えられるとみなす
   - 検索結果の数字や日付の決まりから、計算や当てはめで出せる
   - 対象が「A 以上」のように限られていて、それより下は対象外と分かる
   - 質問の思い込みと違う内容が書いてあり、正しい内容を答えられる
   - 一律の値は無いが、どう決まるかが書いてある
   主題が異なる・尋ねている事柄そのものが書かれていないなら satisfied を false にする

【ユーザーの質問】
{query}

【検索結果】
{snippet}
```

`{scope_block}`・`{scope_rule}` は、業界の担当範囲があるときだけ入る。前の判定から変えたのは次の 2 点。

- **答え方**: 根拠を先に、可否を後に書かせる。全体の結論は書かせない
- **基準の明文化**: 手順 1 の但し書き（聞かれていない事項を足さない）と、手順 3 の「答えられるとみなす」4 つの場合

### 4.5 基準を足した経緯

答え方だけを変えた案 1 と、手順 3 に 2 行だけ足した案 2 は、どちらも合格の基準に届かなかった（§5.4）。根拠は正しく拾えていて、
**聞かれていない事項を足して「満たさない」とする**・**決まり方や訂正を答えと見ない**のが原因だった。この 2 つを直したのが今の指示文である。

### 4.6 採らない案

| 案 | 採らない理由 |
|---|---|
| 真偽値 1 つだけを決まった形で返させる | 速いが、考える前に結論を書く点が前と同じ |
| 「理由を書いてから最後の行に YES / NO」と頼む | 文章の読み取りが残る。途中で切れると結論が無くなる |
| 判定を既定モデル（`claude-sonnet-5-5`）にする | 費用が約 20 倍。まず答え方を直す |
| 判定をやめ、スコアだけで決める | 主題の違う検索結果（スコアは高い）を拾えなくなる |

---

## 5. 確かめ方と費用（重点解説）

### 5.1 手順と費用

| # | 内容 | 状態 |
|---|---|---|
| 1 | 単体テスト（スタブ）: 型・結論の決め方・失敗時・Web OFF で呼ばないこと | ✅ `tests/test_relevance.py`・`tests/test_scope_and_models.py`・`tests/test_web_search_toggle.py`（$0） |
| 2 | 問題 40 問。質問と、そのとき判定へ渡る検索結果の文を固定して保存 | ✅ `scripts/eval_cases/rag_relevance.csv`（Embedding だけ・$0.001 未満） |
| 3 | 判定だけの評価: 40 問 × 5 回 × 3 種類（前・案 1・案 2）= 600 回 | ✅ 2026-12-29・$0.112。不合格（§5.4） |
| 4 | 手直しした案 3: 40 問 × 5 回 = 200 回 | ✅ 2026-12-29・$0.049。**合格**（§5.4） |

問題の作り方・分け方・使い方は [`eval_rag_relevance.md`](../../scripts/docs/eval_rag_relevance.md) にある。手順 3 は 1 コマンドで、合否まで出す。

```bash
PYTHONPATH=. python3 scripts/eval_rag_relevance.py
```

### 5.2 終わりの基準（先に決めておく）

| 見るもの | 合格 |
|---|---|
| 「足りる」問題の正解 | 95% 以上（100 回中 95 回）。`hop-04` は 5 回とも正解 |
| 「足りない」問題の正解 | 95% 以上、かつ前の判定より下がらない |
| 判定できなかった回数 | 0 |
| 1 回の平均時間 | 2.5 秒以下 |

「足りない」の見落としは、必要な Web 検索をしなくなる方向の誤りなので、前より悪くしない。
**指示文の手直しは 1 回まで。** それでも満たさなければ採用せず、A は見送りとして記録する（B は AI の判定に関係しないので、そのまま採る）。

### 5.3 回答まで通した確認（任意）

Web ON で `hop-04` と、社内資料に答えが無い 1 問を、直す前後で 3 回ずつ流し、Web 検索の回数・時間・出典を比べる。12 回で約 $0.25（1 回 約 $0.02）と、Web 検索（SerpAPI）の利用枠を使う。手順 3 に合格したあとで、要るかを相談する。

### 5.4 結果（2026-12-29）

| 種類 | 「足りる」の正解 | 「足りない」の正解 | 確認用だけ（足りる / 足りない） | `ec-hop-04` | 平均 |
|---|---:|---:|---:|---:|---:|
| 前の判定 | 44% | 93% | 50% / 95% | 3 / 5 | 0.85 秒 |
| 案 1（答え方だけ） | 61% | 100% | 55% / 100% | 5 / 5 | 1.37 秒 |
| 案 2（＋基準 2 行） | 71% | 100% | 70% / 100% | 5 / 5 | 1.36 秒 |
| **今の指示文**（手直し後） | **97%** | **100%** | **100% / 100%** | 5 / 5 | 1.31 秒 |

確認用の 16 問は、間違いの中身を見ずに指示文を直した。各問 5 回なので独立な標本は 40 問であり、迷いやすい質問を多めに選んである。
**普段の質問での割合ではない。** 残った間違いは 3 回（200 回中）で、詳細は [`eval_rag_relevance.md`](../../scripts/docs/eval_rag_relevance.md) §7。

---

## 6. 範囲と決めたこと（重点解説）

### 6.1 決めたこと（2026-12-29 に許可済み）

| # | 項目 | 内容 |
|---|---|---|
| 1 | A の答え方 | 事項ごとに根拠 → 可否を書かせ、全体の結論はコードが決める |
| 2 | B の省略 | Web 検索が OFF のとき、判定を呼ばない |
| 3 | 判定できなかったとき | 前と同じく「足りる」とみなす（Web 検索をしない） |
| 4 | 合格の基準と打ち切り | §5.2。手直しは 1 回まで。満たさなければ A は採用しない |

### 6.2 作らなかったもの

| 作らなかったもの | 理由 |
|---|---|
| 判定するモデルの変更 | 設定 `executor.relevance_check_model` で変えられる |
| 足りない事項だけを Web で検索する | 事項の一覧が取れるのでできるようにはなるが、検索語の作り方が変わる。判定が正しくなってから考える |
| 回答の指示文の変更（`hop-08` の「対象外と言い切れない」） | 回答を作る側の問題で、別の測定が要る。TODO に残す |
| 画面・API の変更 | 不要 |

### 6.3 GRACE-Review・grace_v2_local への影響

- GRACE-Review は `Executor` を使わないので影響しない。共用部品（根拠検証・承認・アクション）も変えていない。
- grace_v2_local には、前と同じ指示文と `"YES" in answer` の判定がある。モデルが違うので、こちらで効果を確かめてから、別に移すかを決める。

---

## 7. クラス・関数一覧表

### 7.1 クラス一覧

| クラス | 説明 |
|---|---|
| `RelevanceItem` | 事項 1 つの判定（事項・根拠・可否） |
| `RelevanceResponse` | 判定の全体。`relevant` が結論 |

### 7.2 関数一覧（カテゴリ別）

| カテゴリ | 関数 | 説明 |
|---|---|---|
| 指示文 | `build_relevance_prompt()` | 指示文を組み立てる |
| 判定 | `judge_relevance()` | 軽量モデルを 1 回呼ぶ |
| 入口（`executor.py`） | `Executor._evaluate_rag_relevance()` | 検索結果を整形して `judge_relevance()` を呼び、真偽値を返す |

---

## 8. クラス・関数 IPO詳細

### 8.1 使用例

| パターン | 使う場面 | 例 |
|---|---|---|
| 判定の中身まで読む | 評価・調査 | 例 1 |
| 真偽値だけを使う | `Executor`（本番） | 例 2 |

**例 1: 判定の中身まで読む**

```python
from grace.config import get_config
from grace.relevance import judge_relevance

config = get_config()
snippet = (
    "1. 代金引換の手数料はいくらですか？ / 一律330円（税込）です。\n"
    "2. 送料はいくらかかりますか？ / 全国一律550円、沖縄・離島は追加880円です。"
)
result = judge_relevance(
    config, config.llm.light_model,
    "4000円の品物を代金引換で沖縄へ送る場合にかかる料金の合計", snippet,
)
if result is None:
    print("判定できなかった")
else:
    print(result.relevant)
    for i in result.items:
        print(i.item, "|", i.evidence, "|", i.satisfied)
# 出力（2026-12-29 に LLM をスタブにして実行。items の中身はスタブが返した値）:
# True
# 代金引換の手数料 | 一律330円 | True
# 沖縄への送料 | 550円＋追加880円 | True
```

**例 2: 真偽値だけを使う（本番の入口）**

```python
# Executor._evaluate_rag_relevance の中
result = judge_relevance(
    self.config, self._relevance_check_model(),
    query, self._format_rag_snippet(rag_output),
    getattr(self.config.llm, "prompt_addendum", "") or "",
)
return True if result is None else result.relevant   # 判定できないときは「足りる」
```

### 8.2 `RelevanceItem` / `RelevanceResponse`

**概要**: 判定の返事の型。項目の順番が書かせる順番になるので、`evidence` を `satisfied` より前に置く。

```python
class RelevanceItem(BaseModel):
    item: str = Field(description="質問が尋ねている事項（短い名詞句）")
    evidence: str = Field(description="根拠になる記述の要点。無ければ「なし」（40 字以内）")
    satisfied: bool = Field(description="evidence からこの事項に答えられるなら true")

class RelevanceResponse(BaseModel):
    items: List[RelevanceItem]

    @property
    def relevant(self) -> bool: ...
```

| 項目 | 内容 |
|---|---|
| **Input** | モデルの返事（JSON） |
| **Process** | `relevant` は `items` の `satisfied` がすべて真かを見る |
| **Output** | `relevant: bool` |

> 📝 **`items` が空なら `relevant` は真。** 担当範囲外の事項しか無い質問で起きる。調べ足す事項が無いので、Web 検索をしない。
> `items` は必須なので、`{}` のように項目ごと欠けた返事は「判定できなかった」になる（空と区別する）。

**戻り値例**: `RelevanceResponse(items=[RelevanceItem(item="監査ログの保存期間", evidence="なし", satisfied=False)]).relevant` は `False`

**使用例**: §8.1 例 1

### 8.3 `build_relevance_prompt`

**概要**: 判定の指示文を組み立てる。

```python
def build_relevance_prompt(
    query: str, snippet: str, scope: str = "", prompt: str = RELEVANCE_PROMPT,
) -> str
```

| パラメータ | 型 | デフォルト | 説明 |
|---|---|---|---|
| `query` | str | - | 社内検索に使った質問文 |
| `snippet` | str | - | 整形済みの検索結果（`Executor._format_rag_snippet()` の出力） |
| `scope` | str | `""` | 業界の担当範囲（`llm.prompt_addendum`） |
| `prompt` | str | `RELEVANCE_PROMPT` | ひな型。評価で別の案を試すときだけ渡す |

| 項目 | 内容 |
|---|---|
| **Input** | 上の 4 つ |
| **Process** | 1. `scope` があれば【担当範囲】と「担当範囲外の事項は items に入れない」を入れる<br>2. ひな型に質問と検索結果を入れる |
| **Output** | `str`: 指示文 |

**戻り値例**: §4.4 のひな型に値が入った文

```python
text = build_relevance_prompt("住民票の取り方は？ 明日の天気は？", "1. …", "自治体の窓口業務")
print("担当範囲外の事項は items に入れない" in text)   # True
```

### 8.4 `judge_relevance`

**概要**: 軽量モデルを 1 回呼び、判定結果を返す。判定できなければ `None`。

```python
def judge_relevance(
    config: Any, model: str, query: str, snippet: str,
    scope: str = "", prompt: str = RELEVANCE_PROMPT,
) -> Optional[RelevanceResponse]
```

| パラメータ | 型 | デフォルト | 説明 |
|---|---|---|---|
| `config` | GraceConfig | - | クライアントの生成と、費用の記録に使う |
| `model` | str | - | 判定に使うモデル（`Executor._relevance_check_model()` の値） |
| `query` / `snippet` / `scope` / `prompt` | str | - / - / `""` / `RELEVANCE_PROMPT` | §8.3 と同じ |

| 項目 | 内容 |
|---|---|
| **Input** | 上の 6 つ |
| **Process** | 1. 指示文を組み立てる<br>2. `response_schema=RelevanceResponse`・上限 1024 トークンで呼ぶ<br>3. 返事を型に当てはめる<br>4. 事項と可否・時間をログに書く<br>5. API エラー・壊れた返事・空の返事は警告を書いて `None` |
| **Output** | `Optional[RelevanceResponse]` |

**戻り値例**: 途中で切れた返事 `{"items": [` を受け取ると `None`

**使用例**: §8.1 例 1・例 2

> 📝 ログには前と同じ `RAG relevance check` を残し、過去の記録と並べて探せるようにする。

---

## 9. 設定・定数

| 名前 | 値 | 場所 | 説明 |
|---|---|---|---|
| `RELEVANCE_PROMPT` | §4.4 | `relevance.py` | 指示文のひな型 |
| `RELEVANCE_MAX_TOKENS` | 1024 | `relevance.py` | 出力の上限。前の 256 では説明が途中で切れた |
| `executor.relevance_check_model` | `""`（= `llm.light_model`） | `config/grace_config.yml` | 判定のモデル |
| `qdrant.rag_sufficient_score` | 0.64 | 同上 | これ未満は判定せず Web 検索 |

---

## 10. エクスポート

```python
__all__ = [
    "RELEVANCE_MAX_TOKENS",
    "RELEVANCE_PROMPT",
    "RelevanceItem",
    "RelevanceResponse",
    "build_relevance_prompt",
    "judge_relevance",
]
```

---

## 11. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-12-29 | 初版（仕様書・許可待ち）。A（事項ごとに根拠 → 可否を書かせ、結論はコードが決める）と B（Web 検索 OFF のとき判定を省く） |
| 2.0 | 2026-12-29 | 許可を得て実装し、`docs/rag_relevance_spec.md` から移した。前・今の書き分け、`items` を必須にしたこと、評価の状態を反映。効果は未測定 |
| 2.1 | 2026-12-29 | §5.4 に 1 回目の測定（不合格）を記録した |
| 2.2 | 2026-12-29 | 手直しした指示文が合格し、採用した。§4.4・§4.5・§5.4 を更新 |

---

## 付録: 依存関係図

```mermaid
flowchart LR
    EX["grace/executor.py"] --> RL["grace/relevance.py"]
    EV["scripts/eval_rag_relevance.py"] --> RL
    EV --> CS["eval_cases/rag_relevance.csv"]
    RL --> LC["grace/llm_compat.py"]
    RL --> PY["pydantic"]
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class EX,RL,EV,CS,LC,PY default
```
