# core/gates.py - 回答ゲート・判定ロジック ドキュメント

**Version 1.15** | 最終更新: 2026-12-16

> **本書の位置づけ**: `backend/app/core/gates.py`（Support の判定ロジック（質問分析・回答ゲート・救済・情報なし検知））の **IPO リファレンス**。
> 引くための文書であり、**設計の「なぜ」と処理の流れは上位の文書が正本**である。
>
> | 知りたいこと | 参照先 |
> |---|---|
> | 各段のどこで呼ばれるか | [`core_process_flow.md` §1.2](core_process_flow.md) |
> | なぜこの判定・しきい値なのか | [`core_process_flow.md` §1.3・§1.6](core_process_flow.md) |
> | モデル解決（`judge_model`） | [`README_backend_app.md` §4.3.1](../../docs/README_backend_app.md) |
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
   - [NO_INFO_MARKERS](#51-no_info_markers)
   - [判定できなかったときの種別](#52-判定できなかったときの種別)
   - [複数質問の検知（0-(A) 第 1 段）](#53-複数質問の検知0-a-第-1-段)
   - [担当範囲外の判定](#54-担当範囲外の判定)
   - [INTENT_MODEL](#55-intent_modelverticalspy-から-import)
7. [使用例](#6-使用例)
8. [エクスポート](#7-エクスポート)
9. [変更履歴](#8-変更履歴)
10. [付録: 依存関係図](#付録-依存関係図)

---

## 概要

`backend/app/core/gates.py` は、GRACE-Support の**回答ゲート・強制エスカレ・情報なし検知・
救済・出典整形などの純ロジック関数群**を集めたモジュール。かつての CLI
（`agent_support_example.py`・2026-09-19 削除）から移設したもので、移設時に判定結果が
変わらないようロジックは一切変更していない。

多くが副作用のない純関数で、`core/support_agent.py` のパイプラインから呼ばれる。二段判定
（第 1 段=キーワード候補検出、第 2 段=軽量 LLM 判定）が中核で、LLM は Anthropic Claude の
軽量モデル `claude-haiku-5-5`（`INTENT_MODEL`）を使う。LLM 判定に失敗した場合は
常に安全側（従来のキーワード判定 / escalate）へ倒す。

### 主な責務

- 支持率・出典数からの回答可否判定（`_answer_gate`）
- 強制エスカレの二段判定（`_should_force_escalate` ＋ 意図分類器）
- 「情報なし回答」の二段判定（`_detect_no_info_answer` ＋ 実質回答判定器）
- 出典付き・矛盾なし内部回答の救済判定（`_should_rescue_unaffirmed`）
- アクション種別の決定（`_decide_action`）
- 出典（`[社内]`/`[Web]`）の収集・整形・マージ（`_collect_citations` 他）
- groundedness 検証へ渡す出典**本文**の集約（`_collect_source_texts` / `_web_source_texts`）

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | 回答可否判定 | `gates.py` | `_answer_gate`（純関数） |
| 2 | 強制エスカレ判定 | `gates.py` | `_should_force_escalate` ＋ `create_intent_classifier` |
| 3 | 情報なし検知 | `gates.py` | `_detect_no_info_answer` ＋ `create_no_info_judge` |
| 4 | 救済判定 | `gates.py` | `_should_rescue_unaffirmed` |
| 5 | アクション決定 | `gates.py` | `_decide_action` |
| 6 | 出典整形（表示用） | `gates.py` | `_collect_citations`/`_merge_citations`/`_web_citations` 他 |
| 7 | 出典本文の集約（検証用） | `gates.py` | `_collect_source_texts`/`_web_source_texts` |

### 主要機能一覧

| 機能 | 説明 |
|------|------|
| `create_intent_classifier()` | 意図分類器（question/request/incident）を返すファクトリ |
| `create_no_info_judge()` | 情報なし回答判定器（answered/no_info）を返すファクトリ |
| `_answer_gate()` | 支持率・出典数から (decision, warning) を判定 |
| `_should_force_escalate()` | 強制エスカレの二段判定 |
| `_detect_no_info_answer()` | 情報なし回答の二段判定 |
| `_should_rescue_unaffirmed()` | 内部回答の救済可否 |
| `_pick_groundedness()` | 複数検証から (支持率, 判定数) を選ぶ |
| `_decide_action()` | アクション種別を決定 |
| `_match_keyword()` | キーワード部分一致（第 1 段） |
| `_collect_citations()` / `_merge_citations()` / `_web_citations()` / `_citation_text()` | 出典（識別子）の収集・整形 — **表示用** |
| `_collect_source_texts()` / `_web_source_texts()` | 出典**本文**の集約 — **groundedness 検証用**（P-01） |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体構成

```mermaid
flowchart TB
    subgraph CLIENT["クライアント層"]
        CORE["core/support_agent.py（パイプライン）"]
    end

    subgraph MODULE["core/gates.py"]
        GATE["回答ゲート/救済（純関数）"]
        TWO["二段判定（強制エスカレ/情報なし）"]
        CITE["出典整形"]
        FACT["分類器/判定器ファクトリ"]
    end

    subgraph EXTERNAL["外部サービス層"]
        LLM["Anthropic Claude Haiku（INTENT_MODEL）"]
    end

    CORE --> GATE
    CORE --> TWO
    CORE --> CITE
    CORE --> FACT
    FACT --> LLM
    TWO --> LLM
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class CORE,GATE,TWO,CITE,FACT,LLM default
style CLIENT fill:#1a1a1a,stroke:#fff,color:#fff
style MODULE fill:#1a1a1a,stroke:#fff,color:#fff
style EXTERNAL fill:#1a1a1a,stroke:#fff,color:#fff
```

### 1.2 データフロー

1. パイプラインが `_answer_gate()` で内部回答の可否を判定
2. `_should_force_escalate()` がエスカレ語 → 意図分類（第 2 段）で誤検知抑止
3. `_should_rescue_unaffirmed()` が出典付き・矛盾なし回答を救済
4. `_detect_no_info_answer()` が「情報なし回答」を二段判定で検知
5. `_decide_action()` がアクション種別を決定、出典整形関数群が citations を組み立て

---

## 2. モジュール構成図

### 2.1 内部モジュール構成

```mermaid
flowchart TB
    subgraph CONST["定数"]
        NIM["NO_INFO_MARKERS"]
        IM["INTENT_MODEL（verticals より）"]
    end

    subgraph FACTORY["ファクトリ"]
        CIC["create_intent_classifier()"]
        CNJ["create_no_info_judge()"]
    end

    subgraph PURE["純関数（判定）"]
        AG["_answer_gate()"]
        SFE["_should_force_escalate()"]
        DNA["_detect_no_info_answer()"]
        SRU["_should_rescue_unaffirmed()"]
        PG["_pick_groundedness()"]
        DA["_decide_action()"]
        MK["_match_keyword()"]
    end

    subgraph CITE["出典整形"]
        CC["_collect_citations()"]
        CT["_citation_text()"]
        MC["_merge_citations()"]
        WC["_web_citations()"]
        CST["_collect_source_texts()"]
        WST["_web_source_texts()"]
    end

    CONST --> FACTORY
    MK --> SFE
    MK --> DNA
    MK --> DA
    CNJ --> DNA
    CIC --> SFE
    DNA --> SRU
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class NIM,IM,CIC,CNJ,AG,SFE,DNA,SRU,PG,DA,MK,CC,CT,MC,WC,CST,WST default
style CONST fill:#1a1a1a,stroke:#fff,color:#fff
style FACTORY fill:#1a1a1a,stroke:#fff,color:#fff
style PURE fill:#1a1a1a,stroke:#fff,color:#fff
style CITE fill:#1a1a1a,stroke:#fff,color:#fff
```

### 2.2 外部依存関係

| ライブラリ | バージョン | 用途 |
|-----------|-----------|------|
| `sys` | 標準 | 警告メッセージの stderr 出力 |
| `grace.llm_compat` | - | `create_chat_client`（分類器/判定器の LLM クライアント） |

### 2.3 内部依存モジュール

| モジュール | 用途 |
|-----------|------|
| `backend.app.core.verticals` | `INTENT_MODEL` / `ActionRequest` / `Decision` / `Intent` / `VerticalProfile` |

---

## 3. クラス・関数一覧表

### 3.1 クラス一覧

本モジュールにクラス定義はない（純関数とファクトリのみ）。

### 3.2 関数一覧（カテゴリ別）

#### モデル解決

| 関数名 | 概要 |
|-------|------|
| `judge_model(config)` | 判定系（意図分類・情報なし判定）が使うモデル名を解決する。**`INTENT_MODEL` を直接使ってはいけない** |

#### ファクトリ（LLM 判定器）

| 関数名 | 概要 |
|-------|------|
| `create_intent_classifier(config)` | 意図分類器を返す |
| `create_no_info_judge(config)` | 情報なし回答判定器を返す |

#### 判定（純関数）

| 関数名 | 概要 |
|-------|------|
| `_match_keyword(query, keywords)` | キーワード部分一致（第 1 段） |
| `_answer_gate(support_rate, verified, citation_count, notify_th, confirm_th, has_contradiction=False)` | 回答可否判定 |
| `_should_force_escalate(query, profile, classify)` | 強制エスカレの二段判定 |
| `_detect_no_info_answer(query, answer, judge, force_judge)` | 情報なし回答の二段判定 |
| `_should_rescue_unaffirmed(decision, forced_escalate, has_contradiction, citation_count, answer, query, no_info_judge)` | 救済可否 |
| `_pick_groundedness(*results)` | (支持率, 判定数) を選ぶ |
| `_contradicted_claims(gres, limit, max_chars)` | groundedness 結果から「矛盾」と判定された主張の**本文**を取り出す |
| `_abbreviate_reason(text, limit)` | 判定失敗の理由をログ 1 行に収まる長さへ縮める |
| `_decide_action(query, decision, profile, classify)` | アクション種別を決定 |

#### 0-(A) 質問の整理の補助

0-(A) の整理そのもの（話題・観点・担当範囲）は `question_refiner.refine_question` が 1 回の LLM 呼び出しで行う
（[`question_refiner.md`](question_refiner.md)）。ここに残すのは、その出力の検査と、話題を選んだあとの後始末だけ。

> ⚠️ 2026-10-29 に、接続語・「？」の数で LLM を呼ぶか決めていた検知（`looks_like_multi_question` / `_count_question_marks`）、
> 分解（`create_question_analyzer` / `create_cluster_analyzer` / `analyze_questions` / `detect_question_clusters` / `_parse_cluster_output` /
> `_is_explicit_single` / `QuestionAnalysis`）、再構成（`reconstruct_query` / `fallback_reconstruct`）、担当範囲の分類器
> （`create_scope_classifier` / `scope_classifier_for` / `_parse_scope_output` / `_split_scope_prefix`）を削除した。

| 関数名 | 概要 |
|-------|------|
| `_char_bigrams(text)` | 空白を除いた文字 2-gram の集合。**語彙・形態素解析に依存しない**（`_derives_from_query` の一致率計算に使う） |
| `_derives_from_query(line, query)` | 文が問い合わせの書き写しとみなせるか（文字 2-gram の一致率 ≥ `MIN_QUERY_OVERLAP`）。`question_refiner.parse_refine_output` が `sentences[].text` を確かめるのに使う |
| `deferred_main_questions(clusters, adopted_index)` | 🔴 採用しなかった話題の質問文。**必ず利用者へ提示すること** |
| `split_by_scope(clusters, classify)` | 範囲内・範囲外の添字へ分ける。判定不能・全件 OUT なら**全件範囲内**へ倒す（`support_agent` は `Topic.in_scope` を `classify` として渡す） |
| `answer_cites_sources(answer, citations)` | 回答本文が出典に触れているか。**ゲートではなく観測**（落ちても回答は止めない）。⑤ の形式「[Web] タイトル（URL）」は URL だけでも触れているとみなす |
| `ensure_out_of_scope_notice(answer, questions, guidance, links)` | 回答本文が担当範囲外に触れていなければ断り＋窓口案内を追記する。**モデルが指示に従わない場合の担保**（実測: Anthropic は断ったが、姉妹リポジトリのローカル LLM は落とした）。ゲートの後で適用するので判定は動かさない。`links`（表示名 → URL）があれば案内先も列挙する — 「窓口へどうぞ」で終わらせない。**モデルが自分で断っている場合も、書かれていない URL だけは補う**（`_append_missing_links`）— 断りの指示を `prompt_closing` へ移して以降、この分岐が主経路になったため |

#### 出典整形

| 関数名 | 概要 |
|-------|------|
| `_collect_citations(step_results)` | 出典を収集・ラベル付け（**表示用**） |
| `_collect_source_texts(step_results)` | 出典**本文**を収集（**groundedness 検証用**） |
| `_citation_text(citation)` | ラベルを外して中身を返す |
| `_merge_citations(internal, web)` | 内部と Web の出典を重複なく結合 |
| `_web_citations(web_output)` | Web 検索結果から出典表示を作る |
| `_web_source_texts(web_output)` | Web 検索結果の本文を抽出 |
| `drop_uncited_web_citations(citations, answer)` | 回答本文で引用していない Web 出典を、引用していないと言えるときだけ表示から外す（`_citation_url()` で URL を取り出す） |

---

## 4. クラス・関数 IPO詳細

### 4.1 使用例

| # | パターン | いつ使うか | 例 |
|---|---------|-----------|----|
| 1 | **基本**: 回答ゲート（④） | decision / warning がどう決まるか | 4.1.1 |
| 2 | 二段判定の第 1 段だけを使う（LLM を呼ばない） | キーワード・疑問符による判定を確かめる | 4.1.2 |
| 3 | 出典の整形 | 画面の出典ラベルの形 | 4.1.3 |

> 📝 **確かめ方（2026-10-11）**: 4.1.1〜4.1.3 はすべて `PYTHONPATH=. python3 <例>.py` で実行し、出力が記載どおりであることを確かめた（LLM は呼ばない）。

#### 4.1.1 基本的なワークフロー（回答ゲート）

```python
from backend.app.core.gates import _answer_gate
from backend.app.core.verticals import PROFILES

# 1. 業界プロファイルからしきい値を取る（gov は既定より厳しい 0.8 / 0.5）
profile = PROFILES["gov"]

# 2. ③ Groundedness の結果（支持率・検証成立・出典数）をゲートへ通す
decision, warning = _answer_gate(
    support_rate=0.72, verified=True, citation_count=2,
    notify_th=profile.notify_th, confirm_th=profile.confirm_th,
)
print(f"decision={decision} warning={warning}")

# 3. 同じ入力でも、しきい値が既定（0.7 / 0.4）なら「高信頼」になる
decision, warning = _answer_gate(0.72, True, 2, 0.7, 0.4)
print(f"decision={decision} warning={warning}")

# 出力例:
# decision=answer warning=True     ← gov: 0.5 <= 0.72 < 0.8 なので未確認の注意つき
# decision=answer warning=False    ← 既定: 0.72 >= 0.7 なので高信頼
```

#### 4.1.2 エスカレ語の第 1 段だけを使う（LLM を呼ばない）

エスカレ語の候補検出（④）は**第 1 段が純関数**で LLM を呼ばない。判定の当たり方を確かめるだけならこれだけで足りる。

```python
from backend.app.core.gates import _match_keyword
from backend.app.core.verticals import PROFILES

# エスカレ語の候補検出（最初に一致した語を返す）
print(_match_keyword("固定資産税の減免を個別に判断してほしい", PROFILES["gov"].escalate_keywords))
print(_match_keyword("住民票の取り方を教えてください", PROFILES["gov"].escalate_keywords))

# 出力例:
# 減免
# None
```

> ⚠️ 第 1 段が一致しても**確定ではない**。`_should_force_escalate()` は第 2 段の
> 意図分類（`question` なら誤検知とみなす）まで通して判断する（§4.3）。

#### 4.1.3 出典の整形

```python
from types import SimpleNamespace
from backend.app.core.gates import _collect_citations

# executor が返す step_results（.sources を持つオブジェクト）を想定
step_results = [
    SimpleNamespace(sources=["gov_faq_anthropic: 住民票の交付",
                             "gov_faq_anthropic: 住民票の交付"]),  # 重複
    SimpleNamespace(sources=["https://www.example.go.jp/juminhyo"]),
]

for c in _collect_citations(step_results):
    print(c)

# 出力例:
# [社内] gov_faq_anthropic: 住民票の交付
# [Web] https://www.example.go.jp/juminhyo
```


### 4.2 ファクトリ関数

#### `create_intent_classifier`

**概要**: 問い合わせ意図の LLM 分類器（軽量モデル・二段判定の第 2 段）を返す。返す関数は
query を question / request / incident へ分類し、失敗時は None（呼び出し側が安全側へ）。

```python
def create_intent_classifier(config) -> Callable[[str], Optional[Intent]]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `config` | Config | - | grace の設定（LLM クライアント生成に使用） |

| 項目 | 内容 |
|------|------|
| **Input** | `config` |
| **Process** | 1. `create_chat_client(config)` を生成<br>2. クロージャ `classify(query)` を返す<br>3. `classify` は `INTENT_MODEL` に分類プロンプトを投げ、出力に含まれるラベルを検出 |
| **Output** | `Callable[[str], Optional[Intent]]`: 分類関数（失敗時 None） |

**戻り値例**:
```python
classify = create_intent_classifier(config)
classify("課金プランの違いを教えて")  # -> "question"
classify("返品したい")                # -> "request"
classify("サービスが落ちています")      # -> "incident"
```

```python
# 使用例
classify = create_intent_classifier(config)
intent = classify(query)  # None なら従来のキーワード判定を優先
```

#### `create_no_info_judge`

**概要**: 「情報なし回答」の LLM 判定器（軽量モデル・第 2 段）を返す。返す関数は
`(query, answer)` を受け、実質回答なら False（answered）、情報なしなら True（no_info）、
失敗時 None（安全側 escalate）。

```python
def create_no_info_judge(
    config,
    on_failure: Optional[Callable[[str, str], None]] = None,
    prompt: str = NO_INFO_PROMPT,
    on_output: Optional[Callable[[str], None]] = None,
) -> Callable[[str, str], Optional[bool]]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `config` | Config | - | grace の設定 |
| `on_failure` | Optional[Callable[[str, str], None]] | None | 判定できなかったときに `(種別, 理由)` を受け取る（§5.2） |
| `prompt` | str | `NO_INFO_PROMPT` | 判定プロンプトのひな型。評価スクリプトが別の案を試すときだけ渡す |
| `on_output` | Optional[Callable[[str], None]] | None | モデルの出力をそのまま受け取る（評価で判定の理由を読むため） |

| 項目 | 内容 |
|------|------|
| **Input** | `config`, `on_failure`, `prompt`, `on_output` |
| **Process** | 1. `create_chat_client(config)` を生成<br>2. クロージャ `judge(query, answer)` を返す<br>3. `judge_model(config)` に `prompt`（既定 `NO_INFO_PROMPT`。§5.6）を投げ、**最後の行**の answered / no_info を読む（上限 `JUDGE_MAX_TOKENS` = 400。途中で切れたら判定できなかった扱い） |
| **Output** | `Callable[[str, str], Optional[bool]]`: 判定関数（True=no_info / False=answered / None=失敗） |

**戻り値例**:
```python
judge = create_no_info_judge(config)
judge("返品規定を教えて", "30日以内であれば…（末尾に弊社固有の規定は見当たりません）")  # -> False
judge("入荷予定日は？", "商品ページで確認できる場合があります…")                       # -> True
```

```python
# 使用例
judge = create_no_info_judge(config)
verdict = judge(query, answer)  # None は escalate に倒す
```

### 4.3 判定（純関数）

#### `_answer_gate`

**概要**: 支持率・出典数から回答可否を判定する純関数。

```python
def _answer_gate(
    support_rate: float, verified: bool, citation_count: int,
    notify_th: float, confirm_th: float,
    has_contradiction: bool = False,
) -> tuple[Decision, bool]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `support_rate` | float | - | groundedness 支持率 |
| `verified` | bool | - | 検証が成立したか |
| `citation_count` | int | - | 出典数 |
| `notify_th` | float | - | 高信頼しきい値 |
| `confirm_th` | float | - | 中信頼しきい値 |
| `has_contradiction` | bool | `False` | 根拠検証（③）で矛盾と判定された主張があるか |

| 項目 | 内容 |
|------|------|
| **Input** | `support_rate`, `verified`, `citation_count`, `notify_th`, `confirm_th`, `has_contradiction` |
| **Process** | 未検証/出典0→escalate。支持率>=notify→answer（矛盾ありなら warning）。>=confirm→answer(warning)。それ未満→escalate。矛盾ありでも escalate へは倒さない（支持率は supported/decided なので、11 主張中 1 件が矛盾でも 0.91 になり注記なしで出ていた。実測 2026-11-07） |
| **Output** | `tuple[Decision, bool]`: (decision, warning) |

**戻り値例**:
```python
("answer", False)  # 高信頼
("answer", True)   # 中信頼、または高信頼でも矛盾あり（未確認注記）
("escalate", False)  # 低信頼／未検証／出典0
```

```python
# 使用例
decision, warning = _answer_gate(0.83, True, 2, 0.8, 0.5)  # -> ("answer", False)
decision, warning = _answer_gate(0.91, True, 4, 0.7, 0.4, has_contradiction=True)  # -> ("answer", True)
```

#### `_should_force_escalate`

**概要**: 強制エスカレの二段判定。エスカレ語一致 → 意図分類で question なら誤検知抑止、
request/incident は有人へ。分類器なし/失敗は安全側（強制エスカレ）。

```python
def _should_force_escalate(
    query: str, profile: Optional[VerticalProfile],
    classify: Optional[Callable[[str], Optional[Intent]]] = None,
) -> tuple[bool, Optional[str], Optional[Intent]]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `query` | str | - | 問い合わせ。`support_agent` は利用者が書いた**原文**を渡す（0-(A) の LLM が書き直した回答用の質問文ではない。言い換えでエスカレ語が消えるため） |
| `profile` | Optional[VerticalProfile] | - | 業界プロファイル（None なら常に False） |
| `classify` | Optional[Callable] | None | 意図分類器 |

| 項目 | 内容 |
|------|------|
| **Input** | `query`, `profile`, `classify` |
| **Process** | 1. profile なし→(False,None,None)<br>2. `escalate_keywords` 一致検出（第1段）<br>3. 一致時 `classify`（第2段）。question→誤検知抑止、それ以外→強制エスカレ |
| **Output** | `tuple[bool, Optional[str], Optional[Intent]]`: (forced, matched_keyword, intent) |

**戻り値例**:
```python
(True, "減免", "request")    # gov「減免を個別に判断してほしい」→ 有人へ
(False, "課金", "question")  # saas「課金プランの違いを教えて」→ 誤検知抑止
(False, None, None)          # エスカレ語なし
```

```python
# 使用例
forced, kw, intent = _should_force_escalate(query, profile, classify)
```

#### `_detect_no_info_answer`

**概要**: 「情報なし回答」の二段判定。第1段=`NO_INFO_MARKERS` 部分一致、第2段=LLM 判定。
`force_judge=True`（出典が Web のみ）なら候補句なしでも第2段を必ず実施。

```python
def _detect_no_info_answer(
    query: str, answer: str,
    judge: Optional[Callable[[str, str], Optional[bool]]] = None,
    force_judge: bool = False,
) -> tuple[bool, Optional[str]]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `query` | str | - | 問い合わせ |
| `answer` | str | - | 回答本文 |
| `judge` | Optional[Callable] | None | 情報なし判定器（None なら通す） |
| `force_judge` | bool | False | Web のみ出典時に第2段を強制 |

| 項目 | 内容 |
|------|------|
| **Input** | `query`, `answer`, `judge`, `force_judge` |
| **Process** | 1. `NO_INFO_MARKERS` 一致検出<br>2. 候補なし かつ force_judge でない→(False,None)<br>3. judge なし→(False,marker)<br>4. judge の verdict が False→(False,marker)、それ以外→(True,marker) |
| **Output** | `tuple[bool, Optional[str]]`: (no_info, matched_marker) |

**戻り値例**:
```python
(True, "見当たりません")   # 情報なし → escalate
(False, "見当たりません")  # 候補句はあるが実質回答 → 維持
(False, None)              # 候補句なし
```

```python
# 使用例
no_info, marker = _detect_no_info_answer(query, answer, judge, force_judge=web_only)
```

#### `_should_rescue_unaffirmed`

**概要**: 出典付き・非「情報なし」・矛盾なしの内部回答を escalate から救うか。支持数ではなく
「矛盾がないか」で判定する（Haiku の出力ぶれによる誤エスカレ・無駄な Web 二次生成を回避）。

```python
def _should_rescue_unaffirmed(
    decision: Decision, forced_escalate: bool, has_contradiction: bool,
    citation_count: int, answer: str, query: str,
    no_info_judge: Optional[Callable[[str, str], Optional[bool]]] = None,
) -> bool
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `decision` | Decision | - | ④ゲートの判定 |
| `forced_escalate` | bool | - | 強制エスカレか |
| `has_contradiction` | bool | - | 矛盾検出の有無 |
| `citation_count` | int | - | 出典数 |
| `answer` | str | - | 回答本文 |
| `query` | str | - | 問い合わせ |
| `no_info_judge` | Optional[Callable] | None | 情報なし判定器 |

| 項目 | 内容 |
|------|------|
| **Input** | `decision`, `forced_escalate`, `has_contradiction`, `citation_count`, `answer`, `query`, `no_info_judge` |
| **Process** | escalate かつ非強制、矛盾なし、出典>=1、本文あり、かつ実質回答（`_detect_no_info_answer` が False）なら True |
| **Output** | `bool`: 救済するなら True |

**戻り値例**:
```python
True   # ec「返金ポリシー」出典付き・矛盾なし・実質回答 → answer 維持
False  # 矛盾あり／出典0／範囲外の情報なし回答 → escalate 維持
```

```python
# 使用例
if _should_rescue_unaffirmed(decision, forced, gres.has_contradiction,
                             len(citations), answer, query, no_info_judge):
    decision, warning = "answer", True
```

#### `_pick_groundedness`

**概要**: 複数の GroundednessResult から (支持率, 判定できた主張数) を選ぶ純関数。支持率最大、
同率なら decided が多い方。

```python
def _pick_groundedness(*results) -> tuple[float, int]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `*results` | GroundednessResult | - | 1 つ以上の検証結果 |

| 項目 | 内容 |
|------|------|
| **Input** | `*results` |
| **Process** | 各結果の `(support_rate, supported+contradicted)` の最大を返す |
| **Output** | `tuple[float, int]`: (支持率, 判定数) |

**戻り値例**:
```python
(0.83, 3)
```

```python
# 使用例
g_rate, g_decided = _pick_groundedness(gres, gres_web)
```

#### `_decide_action`

**概要**: 問い合わせ内容と回答判定から必要なアクションを決める（二段判定）。escalate は常に
有人エスカレ。question（FAQ質問）は起票せず回答のみ。

```python
def _decide_action(
    query: str, decision: Decision,
    profile: Optional[VerticalProfile] = None,
    classify: Optional[Callable[[str], Optional[Intent]]] = None,
) -> Optional[ActionRequest]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `query` | str | - | 問い合わせ。`support_agent` は利用者が書いた**原文**を渡す（`_should_force_escalate` と同じ理由） |
| `decision` | Decision | - | 回答判定 |
| `profile` | Optional[VerticalProfile] | None | 業界プロファイル |
| `classify` | Optional[Callable] | None | 意図分類器 |

| 項目 | 内容 |
|------|------|
| **Input** | `query`, `decision`, `profile`, `classify` |
| **Process** | 1. escalate→`escalate_to_human`<br>2. profile ありは `action_map` 一致、無しはデモ既定マッピング<br>3. 候補あり かつ intent=question→None（回答のみ） |
| **Output** | `Optional[ActionRequest]`: アクション（不要なら None） |

**戻り値例**:
```python
ActionRequest("create_ticket", {"query": "返品したい", "matched": "返品"})
ActionRequest("escalate_to_human", {"query": "…"})
None  # FAQ 質問 → 回答のみ
```

```python
# 使用例
action = _decide_action(query, support.decision, profile, classify)
```

#### `_match_keyword`

**概要**: キーワード候補の部分一致（二段判定の第 1 段）。最初に一致した語を返す。

```python
def _match_keyword(query: str, keywords) -> Optional[str]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `query` | str | - | 対象文字列 |
| `keywords` | Iterable[str] | - | キーワード候補 |

| 項目 | 内容 |
|------|------|
| **Input** | `query`, `keywords` |
| **Process** | 候補を順に部分一致判定、最初の一致語を返す |
| **Output** | `Optional[str]`: 一致語（なければ None） |

**戻り値例**:
```python
"返品"  # query に「返品」を含む
None    # 一致なし
```

```python
# 使用例
matched = _match_keyword(query, profile.escalate_keywords)
```

#### `judge_model`

```python
def judge_model(config) -> str
```

| 項目 | 内容 |
|------|------|
| **Input** | `config` |
| **Process** | `config.llm.light_model` を優先して返す（未設定なら順に落とす） |
| **Output** | `str`: 判定系が使うモデル名 |

> ⚠️ **`INTENT_MODEL` を直接使ってはいけない。**
>
> 2026-10-14 までは `INTENT_MODEL` が `verticals.py` に**リテラルで書かれ**、yml の `llm.light_model` とは
> 別に管理されていた（解決経路が 2 本あり、yml だけを書き換えると判定系が取り残された）。
> 現在はどちらも `config.py::ModelConfig.LIGHT_MODEL` を参照する（`INTENT_MODEL = ModelConfig.LIGHT_MODEL`、
> `LLMConfig.light_model` は `default_factory` で同じ定数を引く）。それでも `GRACE_LLM_LIGHT_MODEL` や
> リクエストごとの config を反映するには `config.llm.light_model` を読む必要があるので、`judge_model()` を通す。

#### `_contradicted_claims`

```python
def _contradicted_claims(gres, limit: int = 5, max_chars: int = 160) -> List[str]
```

| 項目 | 内容 |
|------|------|
| **Input** | `gres`（groundedness 結果）、`limit`（最大件数・既定 5）、`max_chars`（1 件の最大文字数・既定 160） |
| **Process** | `gres.claims` のうち `verdict == "contradicted"` のものの本文を取り出し、切り詰めて返す。**`claims` を持たない結果（旧シリアライズ・テスト用スタブ）でも落ちない**ようにしてある |
| **Output** | `List[str]` |

> ⚠️ **件数だけでは誤検知を切り分けられない。**
> 矛盾が 1 件でもあると executor は `answer_conf` を **0.30 に cap** する。
> 誤検知ならば正しい回答の信頼度を不当に下げることになるので、
> **どの主張が矛盾と判定されたのか**をログ・イベントに残して後から検証できるようにする。

#### `_abbreviate_reason`

```python
def _abbreviate_reason(text: str, limit: int = 120) -> str
```

空白を 1 つに畳んでから `limit` を超えた分を切り詰め `"…"` を付ける。
判定失敗の理由をログ 1 行に収めるための小道具。

#### `_char_bigrams`

```python
def _char_bigrams(text: str) -> set
```

| 項目 | 内容 |
|------|------|
| **Input** | `text` |
| **Process** | 空白をすべて除いてから、隣接 2 文字の集合を作る |
| **Output** | `set`: 文字 2-gram の集合 |

> 📝 **語彙・形態素解析に依存しない**のがねらい。`_derives_from_query()` が
> 「LLM の出力した文が元の問い合わせの書き写しか」を一致率
> （`MIN_QUERY_OVERLAP` 以上）で判定するのに使う。
> 形態素解析を挟むと辞書の有無で挙動が変わるため、文字 n-gram で済ませている。

---

### 4.4 出典整形

#### `_collect_citations`

**概要**: 各ステップの sources を重複排除して出典リストにする。URL は `[Web]`、それ以外は
`[社内]` とラベル付け。

```python
def _collect_citations(step_results) -> List[str]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `step_results` | list | - | executor のステップ結果 |

| 項目 | 内容 |
|------|------|
| **Input** | `step_results` |
| **Process** | 各 `sr.sources` を走査、http(s) 始まりは `[Web]`、他は `[社内]` を付与し重複排除 |
| **Output** | `List[str]`: ラベル付き出典リスト |

**戻り値例**:
```python
["[社内] ec_policy_anthropic/return.md", "[Web] https://example.com/faq"]
```

```python
# 使用例
citations = _collect_citations(result.step_results)
```

#### `_collect_source_texts`

**概要**: 各ステップの `source_texts`（出典**本文**）を重複排除して集約する（P-01）。
表示用の `_collect_citations`（出典**識別子**）とは用途が異なる。

```python
def _collect_source_texts(step_results) -> List[str]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `step_results` | list | - | executor のステップ結果（None 可） |

| 項目 | 内容 |
|------|------|
| **Input** | `step_results`（各要素の `source_texts` 属性を参照。無ければ空扱い） |
| **Process** | `getattr(sr, "source_texts", None) or []` を走査し、空文字を除いて重複排除 |
| **Output** | `List[str]`: 出典本文のリスト（該当なしなら `[]`） |

> ⚠️ **なぜ本文が要るか**: 識別子（ファイル名）だけを `GroundednessVerifier` へ渡すと、
> どの主張も裏付けられず**すべて neutral** になる。`support_rate` は
> `supported / (supported + contradicted)` なので**分母が 0** になり、支持率が
> 算出できずに誤エスカレへ倒れる。これを防ぐため本文を集めて検証器へ渡す。

> 📝 `source_texts` を持たない経路（legacy agent 等）では空を返し、
> 呼び出し側が従来の出典ラベルへフォールバックできるようにしている。
> Web 側の同等処理は `_web_source_texts`。

**戻り値例**:
```python
["返品は商品到着後14日以内に限り受け付けます。…", "交換は同一商品のみ対象です。…"]
```

```python
# 使用例（groundedness 検証へ本文を渡す）
source_texts = _collect_source_texts(result.step_results) or citations
verifier.verify(answer, source_texts)
```

#### `_citation_text` / `_merge_citations` / `_web_citations` / `_web_source_texts`

**概要**: 出典文字列のラベル除去・内部×Web のマージ・Web 結果からの出典表示生成・本文抽出。

```python
def _citation_text(citation: str) -> str
def _merge_citations(internal: List[str], web: List[str]) -> List[str]
def _web_citations(web_output: list) -> List[str]
def _web_source_texts(web_output: list) -> List[str]
```

| 関数 | Input | Process | Output |
|------|-------|---------|--------|
| `_citation_text` | `citation: str` | `"] "` で分割し中身を返す | `str`: ラベルなし本文 |
| `_merge_citations` | `internal`, `web` | 内部本文を含む Web 出典を除外して結合 | `List[str]` |
| `_web_citations` | `web_output: list` | payload の title/source から `[Web] title（url）` を生成 | `List[str]` |
| `_web_source_texts` | `web_output: list` | payload.answer を抽出（groundedness 検証用） | `List[str]` |

**戻り値例**:
```python
_citation_text("[社内] return.md")          # -> "return.md"
_web_citations([{"payload": {"title": "FAQ", "source": "https://x"}}])
# -> ["[Web] FAQ（https://x）"]
```

```python
# 使用例
merged = _merge_citations(internal_citations, _web_citations(web_output))
texts = _web_source_texts(web_output)  # verifier.verify() へ渡す
```

#### `drop_uncited_web_citations`

**概要**: 回答本文で引用していない Web 出典を、**引用していないと言えるときだけ**表示から外す。executor は回答に使ったかに関係なく
検索した URL を出典へ積むため、無関係な Web ページが出典欄に並んでいた（実測 2026-10-04）。ゲートの**後**で表示用の出典にだけ当て、
groundedness・救済・④' の判定は全出典で行う（呼び出しは `support_agent.py` の最後）。

```python
def drop_uncited_web_citations(citations: List[str], answer: Optional[str]) -> List[str]
```

| 本文 | 扱い |
|---|---|
| Web の URL を 1 つ以上引用している | 引用した Web 出典だけを残す |
| 社内の出典だけを引用している | Web 出典をすべて外す |
| どちらも引用していない | **何も外さない**（判断できない） |

| 項目 | 内容 |
|------|------|
| **Input** | `citations`（`[社内] …` / `[Web] URL` / `[Web] タイトル（URL）`）、`answer`（回答本文） |
| **Process** | 1. Web 出典から `_citation_url()` で URL を取り出す（`_CITATION_URL_RE` = `https?://[^\s（）()]+` の**最後の**一致。タイトルが途中で切れた URL でも括弧内の本物を使う。末尾の `/` を除き、URL エンコードの有無も吸収） 2. 本文に出てくる Web 出典・社内出典を調べる 3. 上の表で決める |
| **Output** | `List[str]`（順序は保つ。URL を取り出せない Web 出典は残す） |

```python
from backend.app.core.gates import drop_uncited_web_citations

cits = ["[社内] saas_docs.csv", "[Web] https://status.example.com/", "[Web] マス（https://ja.wikipedia.org/wiki/マス）"]
print(drop_uncited_web_citations(cits, "障害情報は https://status.example.com を確認してください。出典: saas_docs.csv"))
print(drop_uncited_web_citations(cits, "再起動で直ります。出典: saas_docs.csv"))   # 社内だけを引用 → Web をすべて外す
print(drop_uncited_web_citations(cits, "再起動で直ります。"))                       # どちらも引用していない → 外さない

# 実行結果:
# ['[社内] saas_docs.csv', '[Web] https://status.example.com/']
# ['[社内] saas_docs.csv']
# ['[社内] saas_docs.csv', '[Web] https://status.example.com/', '[Web] マス（https://ja.wikipedia.org/wiki/マス）']
```

> ⚠️ 3 行目（どちらも引用していない）を「全部外す」にしないこと。⑤ Web フォールバックの回答を採用したのにモデルが URL を書かなかった場合、
> Web 出典が消えて使っていない社内の出典だけが残る（`tests/test_uncited_web_citations.py`）。

---

## 5. 設定・定数

### 5.1 NO_INFO_MARKERS

「情報なし回答」の候補検出パターン（第 1 段）。活用差を吸収するため語幹で照合する。

```python
NO_INFO_MARKERS = (
    "見当たりません", "見つかりません", "確認できません",
    "確認ができません", "情報がありません", "情報はありません",
)
```

| 用途 | 説明 |
|------|------|
| 候補検出 | 一致しても即 no_info とはせず、第 2 段の LLM 判定（実質回答か）で最終決定する |

### 5.2 判定できなかったときの種別

`create_no_info_judge` が判定に失敗したときに返す種別。**呼び出し側はこれを見てログの文言を変える。**

| 定数 | 値 | 意味 |
|------|-----|------|
| `JUDGE_UNEXPECTED_OUTPUT` | `"unexpected_output"` | 応答はしたが `answered` / `no_info` のどちらも含まない |
| `JUDGE_EXCEPTION` | `"exception"` | 例外（タイムアウト・接続断など） |

### 5.3 複数質問の検知（0-(A) 第 1 段）

2026-10-29 に削除した（`MULTI_QUESTION_MARKERS` / `MULTI_QUESTION_MIN_MARKS` / `MAX_QUESTION_CLUSTERS`）。
0-(A) は文字列で LLM を呼ぶかを決めず、毎回 `question_refiner.refine_question` を呼ぶ（話題の上限は `question_refiner.MAX_TOPICS` = 4）。
残る定数は `MIN_QUERY_OVERLAP`（`0.5`。`_derives_from_query` の一致率の下限）。

### 5.4 担当範囲外の判定

| 定数 | 値 | 説明 |
|------|-----|------|
| `OUT_OF_SCOPE_ANSWER_MARKERS` | 8 語（`担当範囲外` / `対応範囲外` / `範囲外です` / `範囲外となります` / `お答えできません` / `お答えいたしかね` / `扱っておりません` / `取り扱っておりません`） | 回答本文が**既に**担当範囲外に触れているかを見る語 |

> ⚠️ **`OUT_OF_SCOPE_ANSWER_MARKERS` は緩く拾ってよい。** 断りの言い回し
> （「担当範囲外です」「お答えできません」「対応しておりません」）は生成のたびに変わるので、
> 網羅は狙わない。拾えなければ `ensure_out_of_scope_notice()` が追記するだけで、
> **二重に書かれることはあっても情報が欠けることはない**（安全側に倒れる）。

### 5.5 INTENT_MODEL（`verticals.py` から import）

意図分類・情報なし判定に使う軽量モデル。

```python
INTENT_MODEL = ModelConfig.LIGHT_MODEL  # verticals.py で定義（= "claude-haiku-5-5"。config.py が正）
```

> ⚠️ **`INTENT_MODEL` を直接使うコードを新たに書かないこと。** 解決は `judge_model()` を通し、
> config から解決できないときのフォールバックとしてのみ参照する（CLAUDE.md §3.1 のモデル解決経路）。

### 5.6 NO_INFO_PROMPT

`create_no_info_judge` の判定プロンプトのひな型。`{query}` と `{answer}` に質問と回答が入る（ほかの波かっこは書けない）。

判定の前に「知りたいこと」「分かること」の 2 行を書かせる。1 語だけで答えさせると、回答の「見当たりませんでした」という自己申告を
信じて、その下に書かれた事実を見落としたため（2026-12-16 の実測は [`eval_no_info_judge.md`](../../../../scripts/docs/eval_no_info_judge.md) §7）。

断り書きと内容が両方ある回答は、**質問した人が知りたかったことが分かるか**で分ける（2026-12-16 に追加）。

| 回答が示しているもの | 判定 |
|---|---|
| 一律の値が無く、個別の事情や条件で決まること | answered（決まり方が答え） |
| 可否を問う質問に対する、対象の条件（誰が・何が対象か） | answered（条件に照らせば可否が分かる） |
| 同じ資料にある別の項目だけ | no_info（周辺の情報がいくつあっても答えではない） |

> ⚠️ **変えたら [`scripts/eval_no_info_judge.py`](../../../../scripts/docs/eval_no_info_judge.md) で前後を測る。** 判定例に評価問題と同じ話題を書かない。

---

## 6. 使用例

### 6.1 基本的なワークフロー（パイプラインでの利用）

```python
from backend.app.core.gates import (
    _answer_gate, _should_force_escalate, _should_rescue_unaffirmed,
    _detect_no_info_answer, _decide_action,
    create_intent_classifier, create_no_info_judge,
)

classify = create_intent_classifier(config)
no_info_judge = create_no_info_judge(config)

# ④ 回答ゲート
decision, warning = _answer_gate(gres.support_rate, gres.verified,
                                 len(citations), notify_th, confirm_th,
                                 has_contradiction=gres.has_contradiction)
# 強制エスカレ
forced, kw, intent = _should_force_escalate(query, profile, classify)
# ④救済
if _should_rescue_unaffirmed(decision, forced, gres.has_contradiction,
                             len(citations), answer, query, no_info_judge):
    decision, warning = "answer", True
# ⑥ アクション
action = _decide_action(query, decision, profile, classify)
```

---

## 7. エクスポート

`__all__` 定義はない。`core/support_agent.py` / `core/review_agent.py` が個別 import する。

```python
# 公開シンボル（明示的 __all__ はなし）
create_intent_classifier, create_no_info_judge,
_answer_gate, _should_force_escalate, _detect_no_info_answer,
_should_rescue_unaffirmed, _pick_groundedness, _decide_action, _match_keyword,
_collect_citations, _collect_source_texts, _citation_text, _merge_citations,
_web_citations, _web_source_texts, drop_uncited_web_citations,
NO_INFO_MARKERS
```

---

## 8. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | — | 初版作成（回答ゲート・二段判定・救済・出典整形の純関数群と 2 ファクトリの IPO ドキュメント） |
| 1.1 | — | 実コード再読による最新化: 未記載だった `_collect_source_texts()`（P-01・groundedness 検証へ出典**本文**を渡す）の IPO を §4.3 に追加し、識別子のみを渡すと全主張が neutral 化して支持率の分母が 0 になる理由を明記。関数一覧・責務表・主要機能一覧・モジュール構成図・エクスポートに反映（純関数 14 → 15） |
| 1.2 | 2026-09-04 | AST 照合で未記載だった 5 件を追加（`judge_model` / `_contradicted_claims` / `_abbreviate_reason` / `_count_question_marks` / `_char_bigrams`）（2026-09-04・`4e4607d`） |
| 1.3 | 2026-09-15 | **未記載だったモジュール定数 7 件を追加**（2026-09-15）。`JUDGE_UNEXPECTED_OUTPUT` / `JUDGE_EXCEPTION`（§5.2）、`MULTI_QUESTION_MARKERS` / `MULTI_QUESTION_MIN_MARKS` / `MAX_QUESTION_CLUSTERS`（§5.3）、`_SCOPE_PREFIX_RE` / `OUT_OF_SCOPE_ANSWER_MARKERS`（§5.4）。**動作の説明（0-(A) 複数質問検知・担当範囲外の断り）は既にあったが、それを決める定数名と値が書かれていなかった**ため、閾値を調べるのに実装を読む必要があった。あわせて「過剰分解は単一とみなす側へ倒す」「ラベルが 1 行でも欠けたら判定を捨てる」「断りの語は緩く拾ってよい（拾えなくても `ensure_out_of_scope_notice` が追記するので情報は欠けない）」という**安全側の倒し方**を注記した。§5.5 に `INTENT_MODEL` を直接使わない旨（CLAUDE.md §3.1）も追記 |
| 1.4 | 2026-09-15 | **§4.1「使用例」を新設**（2026-09-15）。ドキュメント規約 `a_class_method_md_format.md` §6.1 が IPO 詳細セクション冒頭に必須としている代表ワークフローが欠落していた。回答ゲート（プロファイル別しきい値）・二段判定の第 1 段（LLM 不要）・出典整形の 3 本を追加し、**実行して出力を確認した**。旧 §4.1〜§4.3 は §4.2〜§4.4 へ繰り下げ |
| 1.5 | 2026-09-16 | 3 階建て再編（`reference/` へ移設）に伴い、冒頭へ**位置づけと上位文書への導線**を追加した |
| 1.6 | 2026-10-08 | 軽量モデルを Haiku 4.5（`claude-haiku-4-5` / `claude-haiku-4-5-20251001`）から Claude Haiku 5.5（`claude-haiku-5-5`）へ変更したのに追随（2026-10-08） |
| 1.7 | 2026-10-11 | `backend/docs/reference/core_gates.md` から移した（`a_cross_doc_md_format.md` §1.1.2。リンクを付け替えた）。§4.1 の 3 例を実行して記載どおりであることを確かめ、パターンの表を追加。未記載だった `drop_uncited_web_citations`（回答本文で引用していない Web 出典を表示から外す）と `_CITATION_URL_RE` を §3・§4.4 に追加した（例は実行で確かめた） |
| 1.8 | 2026-10-12 | backend/docs/ の横断文書の廃止（2026-10-12）に追随し、参照先を backend/app/docs/README_app.md・backend/app/api/docs/README_api.md・backend/app/core/docs/core_process_flow.md などへ付け替えた |
| 1.9 | 2026-10-14 | 索引の改名（backend/app/docs/README_app.md → README_backend_app.md）に合わせて参照を付け替えた |
| 1.10 | 2026-10-14 | 既定モデル名を config.py::ModelConfig（DEFAULT_MODEL / LIGHT_MODEL）の 1 か所にまとめたのに追随 |
| 1.11 | 2026-10-22 | 出典 URL の取り出しを `_citation_url()`（最後の URL）にまとめた。SerpAPI のタイトルが途中で切れた URL（`…/6a6705a...`）のとき先頭を拾い、本文に書き写した出典 3 件を「引用していない」として外していた。`answer_cites_sources` も ⑤ の形式を URL で照合する（全 URL を書き写した回答で「触れていません」と出ていた）。`tests/test_uncited_web_citations.py` / `tests/test_multi_question.py` |
| 1.12 | 2026-10-30 | 0-(A) を `question_refiner.refine_question` につないだのにあわせ、削除した検知・分解・再構成・担当範囲の分類器（`looks_like_multi_question` ほか）と定数（`MULTI_QUESTION_MARKERS` / `MULTI_QUESTION_MIN_MARKS` / `MAX_QUESTION_CLUSTERS` / `_SCOPE_PREFIX_RE`）の記述を外した。§3.2 は残る 6 関数だけにし、§4.1.2 はエスカレ語の第 1 段だけの例にした（実行して出力を確かめた）。テストは `tests/test_question_scope_and_deferred.py` |
| 1.13 | 2026-10-31 | `_should_force_escalate` / `_decide_action` の `query` に、`support_agent` が原文を渡すようにしたのに追随（`tests/test_keyword_gates_use_original_text.py`） |
| 1.14 | 2026-11-11 | `_answer_gate` に `has_contradiction` を足した。支持率が `notify_th` 以上でも、根拠検証で矛盾と判定された主張があれば `warning=True`（未確認の注記）にする（実測 2026-11-07: 「新GMとしてマイク・ボルゴンジ氏が就任した」が矛盾と判定されたのに、支持率 0.91 で注記なしの回答になった）。`tests/test_contradiction_marks_unconfirmed.py` |
| 1.15 | 2026-12-16 | 情報なし判定のプロンプトを定数 `NO_INFO_PROMPT` に出し、断り書きと内容が両方ある回答の分け方を足したうえで、分かることを書かせてから判定させる形にした（§5.6）。回答の「見当たりませんでした」に引きずられ、「個別見積もり」「対象は Pro 以上」と答えている回答を no_info と誤っていたため。`create_no_info_judge` に `prompt` / `on_output` を追加し、判定器だけの評価 `scripts/eval_no_info_judge.py` を新設。`tests/test_eval_no_info_judge.py` |

---

## 付録: 依存関係図

```mermaid
flowchart LR
    GATES["core/gates.py"]

    subgraph GRACEPKG["grace"]
        CHAT["llm_compat.create_chat_client"]
    end

    subgraph INTERNAL["backend.app.core"]
        VERT["verticals（INTENT_MODEL / ActionRequest / Decision / Intent / VerticalProfile）"]
    end

    subgraph STD["標準ライブラリ"]
        SYS["sys"]
    end

    GATES --> CHAT
    GATES --> VERT
    GATES --> SYS
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class GATES,CHAT,VERT,SYS default
style GRACEPKG fill:#1a1a1a,stroke:#fff,color:#fff
style INTERNAL fill:#1a1a1a,stroke:#fff,color:#fff
style STD fill:#1a1a1a,stroke:#fff,color:#fff
```
