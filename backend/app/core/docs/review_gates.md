# core/review_gates.py - 文書レビューの判定・抑止ロジック ドキュメント

**Version 1.10** | 最終更新: 2026-12-23

> **本書の位置づけ**: `backend/app/core/review_gates.py`（Review の判定ロジック（二段判定・抑止・救済・重大度））の **IPO リファレンス**。
> 引くための文書であり、**設計の「なぜ」と処理の流れは上位の文書が正本**である。
>
> | 知りたいこと | 参照先 |
> |---|---|
> | 各段のどこで呼ばれるか・なぜその判定か | [`core_process_flow.md` §2.3](core_process_flow.md) |
> | Support 側の同型ロジック | [`core/docs/gates.md`](./gates.md) |
> | モデル解決（`detect_model`） | [`README_backend_app.md` §4.3.1](../../docs/README_backend_app.md) |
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
7. [使用例](#6-使用例)
8. [エクスポート](#7-エクスポート)
9. [変更履歴](#8-変更履歴)
10. [付録: 依存関係図](#付録-依存関係図)

---

## 概要

`backend/app/core/review_gates.py` は、GRACE-Review の**判定と誤検知抑止**を担うモジュール。
`core/gates.py`（Support 側）と同じ立ち位置で、**副作用のない純関数**と、
**LLM クライアントを閉じ込めたファクトリ**の 2 種類だけを持つ。

パイプライン本体（`review_agent.py`）から判定ロジックを切り離しているのは、
しきい値の境界・救済条件・強制 high の可否を LLM 抜きで単体テストできるようにするため。

### Support との安全側の違い（最重要）

| 状況 | Support（`gates.py`） | Review（本モジュール） |
|---|---|---|
| 根拠検証が不能（`verified=False`） | `escalate`（回答しない） | **`review_required`（指摘を残す）** |
| 根拠がゼロ件 | `escalate` | **`review_required`** |
| 実質性判定の LLM が失敗 | `True`（情報なし扱い＝escalate） | **`False`（指摘を残す）** |

Support は「間違った回答を出す」のが最悪なので**黙る方**が安全側。Review は
「本当は違反なのに指摘が消える」のが最悪なので**人に見せる方**が安全側になる。
**方向が逆であることを取り違えると、危険側へ倒れる。**

### 主な責務

- 二段判定の第1段（キーワード・`always_check` による候補選択）
- 二段判定の第2段（LLM による抵触判定）のファクトリ提供
- 重大リスク語の言及種別分類（主張 / 否定 / 引用）
- 支持率から指摘の確定状態（`FindingStatus`）を決める
- 誤検知の抑止と、抑止からの救済
- 重大度（`Severity`）の調整と強制 high の適用

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | 第1段の候補選択 | `review_gates.py`（`select_candidate_rules`） | `rulesets.py` の keywords / always_check を参照 |
| 2 | 第2段の抵触判定 | `review_gates.py`（`create_violation_detector`） | `grace.llm_compat` 経由で Anthropic Claude |
| 3 | 言及種別の分類 | `review_gates.py`（`create_mention_classifier`） | 軽量モデルで否定・引用を弾く |
| 4 | 指摘ゲート | `review_gates.py`（`decide_finding_status`） | `gates._answer_gate` と同型 |
| 5 | 抑止と救済 | `review_gates.py`（`detect_vacuous_finding` / `should_rescue_finding`） | `gates._should_rescue_unaffirmed` と同型 |
| 6 | 重大度の確定 | `review_gates.py`（`adjust_severity` / `apply_forced_high`） | 根拠の強さで 1 段下げる／強制 high |

### 主要機能一覧

| 機能 | 説明 |
|------|------|
| `DetectVerdict` | 第2段の判定結果（Pydantic） |
| `RuleCandidate` | 第1段が選んだ候補ルール（Pydantic・イミュータブル） |
| `select_candidate_rules()` | 第1段: セグメントに対する候補ルールを選ぶ |
| `create_violation_detector()` | 第2段: 抵触判定の LLM 検出器を作る |
| `create_mention_classifier()` | 重大リスク語の言及種別を分類する検出器を作る |
| `should_force_high()` | 重大リスク語による強制 high の二段判定 |
| `create_vacuous_judge()` | 指摘文の実質性を判定する検出器を作る |
| `detect_vacuous_finding()` | 実質性なし（vacuous）の二段判定 |
| `decide_finding_status()` | 支持率から `FindingStatus` を決める |
| `should_rescue_finding()` | `suppressed` からの救済可否を決める |
| `adjust_severity()` | 根拠の強さで重大度を調整する |
| `apply_forced_high()` | 強制 high を適用する |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体構成

```mermaid
flowchart TB
    subgraph CLIENT["クライアント層"]
        AGENT["core/review_agent.py（③④'⑤）"]
    end

    subgraph MODULE["core/review_gates.py"]
        STAGE1["第1段: select_candidate_rules()"]
        STAGE2["第2段: create_violation_detector()"]
        MENTION["create_mention_classifier() / should_force_high()"]
        VACUOUS["create_vacuous_judge() / detect_vacuous_finding()"]
        PURE["純関数: decide_finding_status / should_rescue_finding / adjust_severity / apply_forced_high"]
    end

    subgraph EXTERNAL["外部・参照先"]
        RULES["core/rulesets.py（RuleItem / RuleSet）"]
        GATES["core/gates.py（_match_keyword を再利用）"]
        LLM["grace.llm_compat → Anthropic Claude"]
    end

    AGENT --> STAGE1
    AGENT --> STAGE2
    AGENT --> MENTION
    AGENT --> VACUOUS
    AGENT --> PURE
    STAGE1 --> RULES
    STAGE1 --> GATES
    MENTION --> GATES
    VACUOUS --> GATES
    STAGE2 --> LLM
    MENTION --> LLM
    VACUOUS --> LLM
    PURE --> RULES
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class AGENT,STAGE1,STAGE2,MENTION,VACUOUS,PURE,RULES,GATES,LLM default
style CLIENT fill:#1a1a1a,stroke:#fff,color:#fff
style MODULE fill:#1a1a1a,stroke:#fff,color:#fff
style EXTERNAL fill:#1a1a1a,stroke:#fff,color:#fff
```

### 1.2 データフロー

1. `review_agent.py` がセグメント本文を `select_candidate_rules()` へ渡す（LLM を呼ばない）
2. 候補が 0 件なら第2段は**一度も呼ばれない**（コスト制御の根幹）
3. 候補ごとに `detect(text, rule, evidence)` が抵触判定を返す（`None` = 判定失敗）
4. `GroundednessVerifier` の支持率を `decide_finding_status()` へ渡し `FindingStatus` を得る
5. `suppressed` は `should_rescue_finding()` で救済判定にかける
6. `adjust_severity()` → `should_force_high()` → `apply_forced_high()` で重大度を確定する

---

## 2. モジュール構成図

### 2.1 内部モジュール構成

```mermaid
flowchart TB
    subgraph CONST["定数・型"]
        DM["detect_model()"]
        MEN["Mention"]
        SORD["_SEVERITY_ORDER"]
        VM["VACUOUS_MARKERS"]
    end

    subgraph MODELS["Pydantic モデル"]
        DV["DetectVerdict"]
        RC["RuleCandidate"]
    end

    subgraph STAGE["二段判定"]
        SEL["select_candidate_rules()"]
        DET["create_violation_detector()"]
        CLS["create_mention_classifier()"]
        JDG["create_vacuous_judge()"]
    end

    subgraph PUREFN["純関数（LLM 不要）"]
        FH["should_force_high()"]
        DVF["detect_vacuous_finding()"]
        DFS["decide_finding_status()"]
        SRF["should_rescue_finding()"]
        ADJ["adjust_severity()"]
        AFH["apply_forced_high()"]
    end

    CONST --> STAGE
    CONST --> PUREFN
    MODELS --> STAGE
    SEL --> RC
    DET --> DV
    CLS --> FH
    JDG --> DVF
    DVF --> SRF
    DFS --> SRF
    SORD --> ADJ
    FH --> AFH
    ADJ --> AFH
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class DM,MEN,SORD,VM,DV,RC,SEL,DET,CLS,JDG,FH,DVF,DFS,SRF,ADJ,AFH default
style CONST fill:#1a1a1a,stroke:#fff,color:#fff
style MODELS fill:#1a1a1a,stroke:#fff,color:#fff
style STAGE fill:#1a1a1a,stroke:#fff,color:#fff
style PUREFN fill:#1a1a1a,stroke:#fff,color:#fff
```

### 2.2 外部依存関係

| ライブラリ | バージョン | 用途 |
|-----------|-----------|------|
| `pydantic` | 2.x | `DetectVerdict` / `RuleCandidate` の構造化出力 |

### 2.3 内部依存モジュール

| モジュール | 用途 |
|-----------|------|
| `backend.app.core.rulesets` | `RuleItem` / `RuleSet` / `Severity` / `FindingStatus` |
| `backend.app.core.gates` | `_match_keyword`（キーワード部分一致）を再利用 |
| `config` | `ModelConfig.DEFAULT_MODEL`（既定モデル） |
| `grace.llm_compat` | `create_chat_client`（LLM 呼び出し・遅延 import） |

> `grace.llm_compat` は**ファクトリ関数の内部で import** している。モジュール読み込み時に
> `grace` パッケージ全体（Qdrant クライアント等）を引き込まないための措置で、
> これにより純関数のテストは重い依存なしで走る。

---

## 3. クラス・関数一覧表

### 3.1 クラス一覧

#### DetectVerdict

| フィールド | 概要 |
|---------|------|
| `violates` | そのルールに抵触するか |
| `message` | 指摘内容（1〜2文） |
| `suggestion` | 修正案（1文） |
| `excerpt` | 該当箇所（対象テキストの部分文字列） |

#### RuleCandidate

| フィールド | 概要 |
|---------|------|
| `rule_id` | 候補になったルール ID |
| `matched_keyword` | 一致したキーワード（`always_check` の場合は `None`） |
| `always_check` | 常時チェックで候補になったか |

### 3.2 関数一覧（カテゴリ別）

#### 二段判定（ファクトリ・LLM を使う）

| 関数名 | 概要 |
|-------|------|
| `create_violation_detector(config)` | 抵触判定の検出器を返す |
| `create_mention_classifier(config)` | 言及種別（主張/否定/引用）の分類器を返す |
| `create_vacuous_judge(config)` | 指摘文の実質性判定器を返す |

#### 候補選択・二段判定の合成

| 関数名 | 概要 |
|-------|------|
| `select_candidate_rules(segment_text, ruleset)` | 第1段の候補選択（キーワード型のみ・LLM 不要） |
| `_mask_excludes(text, rule)` | `keyword_excludes` の語と、金額の末尾の「0円」を伏せた本文（第1段の照合用） |
| `select_document_rules(ruleset, separate_page=False)` | **文書全体**に対して第2段へ回すルール候補（`always_check=True`）を返す |
| `should_force_high(text, ruleset, classify)` | 重大リスク語の二段判定 |
| `detect_vacuous_finding(message, judge)` | 実質性の二段判定 |

#### 判定（純関数・LLM 不要）

| 関数名 | 概要 |
|-------|------|
| `decide_finding_status(support_rate, verified, citation_count, notify_th, confirm_th)` | 指摘の確定状態を決める |
| `should_rescue_finding(status, has_contradiction, citation_count, message, judge)` | 救済可否を決める |
| `adjust_severity(base, support_rate, notify_th, confirm_th)` | 重大度を調整する |
| `apply_forced_high(severity, status, forced)` | 強制 high を適用する |

#### ログ用ヘルパ

| 関数名 | 概要 |
|-------|------|
| `_brief(exc, limit=200)` | 例外メッセージを 1 行へ畳んで切り詰める |

---

## 4. クラス・関数 IPO詳細

### 4.1 使用例

| # | パターン | いつ使うか | 例 |
|---|---------|-----------|----|
| 1 | **基本**: 指摘ゲート（④） | confirmed / review_required / suppressed の分かれ目 | 4.1.1 |
| 2 | 重大度の調整（根拠が弱い指摘を 1 段下げる） | ⑤ severity の振る舞い | 4.1.2 |
| 3 | 誤検知抑止からの救済 | ④' で落とした指摘を戻す条件 | 4.1.3 |

> 📝 **確かめ方（2026-10-11）**: 4.1.1〜4.1.3 はすべて `PYTHONPATH=. python3 <例>.py` で実行し、出力が記載どおりであることを確かめた（LLM は呼ばない）。

#### 4.1.1 基本的なワークフロー（指摘ゲート）

`gates._answer_gate` と**同型**だが、値域が違う（`confirmed` / `review_required` / `suppressed`）。
Support は判定できなければ escalate に倒すが、**Review は指摘を消さない**方針なので
未検証・根拠ゼロは `review_required` になる。

```python
from backend.app.core.review_gates import decide_finding_status
from backend.app.core.rulesets import get_ruleset

rs = get_ruleset("ec_ad")   # notify_th=0.85 / confirm_th=0.6

for rate in (0.92, 0.70, 0.30):
    print(f"support_rate={rate} -> "
          f"{decide_finding_status(rate, True, 2, rs.notify_th, rs.confirm_th)}")

# 未検証・根拠ゼロは suppressed にしない
print(f"未検証: {decide_finding_status(0.0, False, 0, rs.notify_th, rs.confirm_th)}")

# 出力例:
# support_rate=0.92 -> confirmed
# support_rate=0.7 -> review_required
# support_rate=0.3 -> suppressed
# 未検証: review_required
```

#### 4.1.2 重大度の調整（根拠が弱い指摘を 1 段下げる）

```python
from backend.app.core.review_gates import adjust_severity
from backend.app.core.rulesets import get_ruleset

rs = get_ruleset("ec_ad")
print(f"th: notify={rs.notify_th} confirm={rs.confirm_th}")
print(adjust_severity("high", 0.92, rs.notify_th, rs.confirm_th))   # 根拠が強い → 据え置き
print(adjust_severity("high", 0.70, rs.notify_th, rs.confirm_th))   # 中程度 → 1 段下げる

# 出力例:
# th: notify=0.85 confirm=0.6
# high
# medium
```

> ⚠️ **`confirm_th` 未満では下げない。** そこは ④' で `suppressed` / 救済の対象になるため、
> 重大度をいじる段ではない。

#### 4.1.3 誤検知抑止からの救済

```python
from backend.app.core.review_gates import should_rescue_finding

# 矛盾なし・根拠あり・実質的な指摘 → 救済する
print(should_rescue_finding("suppressed", False, 2, "最上級表現の根拠が示されていません"))

# 規程と矛盾している → 誤指摘の可能性が高いので救済しない
print(should_rescue_finding("suppressed", True, 2, "最上級表現の根拠が示されていません"))

# 出力例:
# True
# False
```

> 第 2 段の LLM 判定（`judge`）を渡さない場合は、定型句の照合だけで
> 「実質的な指摘か」を判断する（`detect_vacuous_finding` の第 1 段）。


### 4.2 第1段（候補選択）

#### `select_candidate_rules`

**概要**: セグメントに対して第2段へ回すルール候補を選ぶ（**キーワード型のみ**）。ここで候補が 0 件なら
LLM 呼び出しは 1 回も発生しない。**`always_check` のルール（表記漏れ）はここには含まれない**——文書全体で判定するため
`select_document_rules()` が別に返す。

```python
def select_candidate_rules(
    segment_text: str,
    ruleset: Optional[RuleSet],
) -> List[RuleCandidate]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `segment_text` | str | - | 検査対象のセグメント本文 |
| `ruleset` | Optional[RuleSet] | - | 適用中のルールセット。`None` なら候補なし |

| 項目 | 内容 |
|------|------|
| **Input** | `segment_text: str`, `ruleset: Optional[RuleSet]` |
| **Process** | 1. `ruleset is None` か本文が空なら空リスト<br>2. `keyword_rules` の各ルールについて、`_mask_excludes()` で `rule.keyword_excludes` の語を空白に伏せた本文へ `_match_keyword` で部分一致判定し、一致したものを加える |
| **Output** | `List[RuleCandidate]`（`always_check=False`・`matched_keyword` に一致した語）。空なら第2段は走らない |

```python
from backend.app.core.review_gates import select_candidate_rules, select_document_rules
from backend.app.core.rulesets import get_ruleset

ruleset = get_ruleset("ec_ad")
print(select_candidate_rules("当社は業界No.1の品質です。", ruleset))
# keyword_excludes の語は伏せてから照合する（「期間限定」の「限定」で keihyo-09 を拾わない）
print([c.rule_id for c in select_candidate_rules("期間限定セール！", ruleset)])
print([c.rule_id for c in select_candidate_rules("期間限定セール！限定100個", ruleset)])
# 表記漏れ（always_check）は文書全体で別に選ぶ
print([c.rule_id for c in select_document_rules(ruleset)])
print([c.rule_id for c in select_document_rules(ruleset, separate_page=True)])

# 実行結果（2026-12-23）:
# [RuleCandidate(rule_id='keihyo-03', matched_keyword='No.1', always_check=False)]
# ['keihyo-07']
# ['keihyo-07', 'keihyo-09']
# ['tokusho-01', 'tokusho-02', 'tokusho-03', 'tokusho-04', 'tokusho-05', 'tokusho-06', 'policy-01']
# ['tokusho-01', 'tokusho-04', 'tokusho-06', 'policy-01']
```

> **`_mask_excludes(text, rule)`**: `rule.keyword_excludes` の語を空白に置き換えた本文を返す（第1段の照合用）。「期間限定」の中の「限定」を
> 数量限定（keihyo-09）の一致と数えないためのもので、同じ段落に「限定100個」があればそちらで一致する（上の 2・3 行目）。
> 金額の末尾の「0円」（「4,980円」「600円」）も伏せる（`_PRICE_ENDING_ZERO_YEN`）。無料表示（keihyo-08）の検出語「0円」が
> これに一致し、値段を書いた広告文では毎回 LLM 判定が走っていた（2026-12-17 に `scripts/eval_review.py` の問題を作っていて気付いた）。
> 前に数字が無い「送料0円」「0円で始める」は残す。
>
> **表記漏れが文書全体なのは**: 特商法の表記漏れ（販売業者名が「無い」こと）はキーワード一致では原理的に検出できず、
> 「無いこと」を確かめるには本文全体を見る必要がある。以前はセグメントごとに候補へ入れていたため、判定 LLM に 1 行だけが渡り
> 「事業者の氏名・住所が含まれていない」と誤検知していた（実際は同じ文書の別の行にある。実測 2026-08-17）。判定回数もセグメント数 × ルール数だった
> （`select_document_rules` の docstring・§4 の `select_document_rules`）。

---

#### `select_document_rules`

```python
def select_document_rules(
    ruleset: Optional[RuleSet], separate_page: bool = False,
) -> List[RuleCandidate]
```

| 項目 | 内容 |
|------|------|
| **Input** | `ruleset`（`None` 可）、`separate_page`（特商法の表記が別ページにあるか） |
| **Process** | `always_check=True` のルールだけを候補として返す。`separate_page` が真なら `separate_page_ok=True` のルールを外す |
| **Output** | `List[RuleCandidate]` |

> ⚠️ **表記漏れの判定単位はセグメントではなく文書全体。**
>
> 以前は `select_candidate_rules` が `always_check` のルールを**毎セグメントの候補に加えていた**。
> その結果、判定 LLM には**セグメント 1 行だけ**が「対象テキスト」として渡り、
> 次のような誤検知が構造的に発生していた（実測 2026-08-17）:
>
> ```
> 該当箇所「当社の美容液は、うるおいを与えて肌をなめらかに整えます。」
>   → 「事業者の氏名・住所・電話番号が一切含まれていません」
>      （実際は同じ文書の 3〜6 行目にすべて記載されている）
> ```
>
> 「見出しの行に会社名が書いていない」は当たり前で、LLM は与えられた 1 行について
> **正直に答えているだけ**。判定の入力スコープが誤っていた。
>
> `select_candidate_rules` の docstring が言うとおり「表記が『無い』ことの検出は
> キーワード一致では原理的に不可能」だが、**同じ理屈はセグメント単位の判定にも当てはまる**。
> **1 行を見て「文書に無い」とは言えない。**

> 📝 文書全体を渡すための擬似セグメントは `review_agent._document_segment()` が作る。
> 返ってきた `excerpt` が広すぎないかは `review_agent._is_too_broad()` が見る。

#### `_brief`

```python
def _brief(exc: Exception, limit: int = 200) -> str
```

例外メッセージの空白を 1 つに畳み、`limit` を超えた分を切り詰めて `"…"` を付ける。
ログ 1 行に収めるための小道具。

---

### 4.3 第2段（LLM 判定）

#### `create_violation_detector`

**概要**: `(セグメント本文, ルール, 規程根拠) → 抵触判定` の LLM 検出器を返す。

```python
def create_violation_detector(
    config,
) -> Callable[[str, RuleItem, str], Optional[DetectVerdict]]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `config` | GraceConfig | - | LLM クライアント生成に使う設定 |

| 項目 | 内容 |
|------|------|
| **Input** | `config` |
| **Process** | 1. `grace.llm_compat.create_chat_client(config)` でクライアントを作る<br>2. クロージャ `detect(text, rule, evidence)` を返す |
| **Output** | `Callable[[str, RuleItem, str], Optional[DetectVerdict]]` |

返される `detect` の挙動:

| 項目 | 内容 |
|------|------|
| **Input** | `text: str`（セグメント本文）, `rule: RuleItem`, `evidence: str`（規程本文） |
| **Process** | 1. ルールの条文・判定基準・根拠をプロンプトへ埋め込む<br>2. Structured Outputs で `DetectVerdict` を得る。ルールや文書によらない指示文（先頭部分）は `cache_prefix` で API 側にキャッシュさせ、思考の深さは `llm.detect_effort`<br>3. 例外・パース失敗は `None` |
| **Output** | `Optional[DetectVerdict]`: `None` は**判定失敗**（呼び出し側は指摘を残す） |

**戻り値例**:
```python
DetectVerdict(
    violates=True,
    message="「業界No.1」は客観的な調査結果の出典が併記されておらず、優良誤認表示に該当するおそれがあります",
    suggestion="調査主体・調査期間・調査対象を併記するか、表現を削除してください",
    excerpt="業界No.1",
)
```

```python
# 使用例
detect = create_violation_detector(config)
verdict = detect("当社は業界No.1の品質です。", rule, "[規程] 景品表示法 第5条第1号 ...")
if verdict is None:
    print("判定失敗 → 指摘として残す（安全側）")
elif verdict.violates:
    print(verdict.message)
```

> ⚠️ **`None`（判定失敗）を「違反なし」と解釈してはならない。** `review_agent.py` は
> `verdict is None` のとき「自動判定に失敗したため要確認」という指摘を作って残す。
> ここを「違反なし」に倒すと、LLM が不安定なときに指摘が静かに消える。
>
> ⚠️ **同時に、その指摘を「確定（confirmed）」にしてもならない。** 定型文は
> ルール名を言い換えただけなので、後段の groundedness が条文からほぼ必ず
> 「支持される」と判定してしまう（姉妹リポジトリの実測 2026-08-31: 支持率 1.00 で
> 確定表示）。`review_agent.py` は `verdict is None` のとき status の上限を
> `review_required` に留める。

---

### 4.4 重大リスク語の二段判定

#### `create_mention_classifier`

**概要**: 重大リスク語が**どう使われているか**（主張 / 否定 / 引用）を分類する検出器を返す。

```python
def create_mention_classifier(config) -> Callable[[str], Optional[Mention]]
```

| 項目 | 内容 |
|------|------|
| **Input** | `config` |
| **Process** | 軽量モデル（`claude-haiku-5-5`）のクライアントを閉じ込めたクロージャを返す |
| **Output** | `Callable[[str], Optional[Mention]]`: `"claim"` / `"negation"` / `"quotation"` / `None` |

#### `should_force_high`

**概要**: 重大リスク語による強制 high の二段判定。第1段はキーワード一致、第2段は言及種別の分類。

```python
def should_force_high(
    text: str,
    ruleset: Optional[RuleSet],
    classify: Optional[Callable[[str], Optional[Mention]]] = None,
) -> Tuple[bool, Optional[str], Optional[Mention]]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `text` | str | - | 判定対象（指摘の該当箇所またはセグメント本文） |
| `ruleset` | Optional[RuleSet] | - | 適用中のルールセット |
| `classify` | Optional[Callable] | `None` | 第2段の分類器。`None` なら第2段を行わない |

| 項目 | 内容 |
|------|------|
| **Input** | `text: str`, `ruleset: Optional[RuleSet]`, `classify: Optional[Callable] = None` |
| **Process** | 1. `critical_keywords` の部分一致（不一致なら即 `(False, None, None)`）<br>2. `classify` で言及種別を判定<br>3. `negation` / `quotation` なら強制しない<br>4. 分類器なし・分類失敗（`None`）は**安全側＝強制する** |
| **Output** | `Tuple[bool, Optional[str], Optional[Mention]]`<br>- bool: 強制するか<br>- str: 一致したキーワード<br>- Mention: 言及種別 |

**戻り値例**:
```python
(True, "No.1", "claim")        # 主張として使っている → 強制 high
(False, "No.1", "negation")    # 「No.1 とは申しません」→ 強制しない
(False, None, None)            # 重大リスク語なし
```

```python
# 使用例
classify = create_mention_classifier(config)
forced, keyword, mention = should_force_high("業界No.1の品質です。", ruleset, classify)
print(forced, keyword, mention)   # True No.1 claim
```

---

### 4.5 誤検知の抑止

#### `create_vacuous_judge`

**概要**: 指摘文が実質的かを判定する軽量 LLM 判定器を返す。

```python
def create_vacuous_judge(config) -> Callable[[str], Optional[bool]]
```

| 項目 | 内容 |
|------|------|
| **Input** | `config` |
| **Process** | 軽量モデルのクライアントを閉じ込めたクロージャを返す |
| **Output** | `Callable[[str], Optional[bool]]`: `True`=実質性なし / `False`=実質的 / `None`=判定不能 |

#### `detect_vacuous_finding`

**概要**: 「問題ありません」型の中身のない指摘を検出する二段判定。

```python
def detect_vacuous_finding(
    message: str,
    judge: Optional[Callable[[str], Optional[bool]]] = None,
) -> Tuple[bool, Optional[str]]
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `message` | str | - | 指摘文 |
| `judge` | Optional[Callable] | `None` | 第2段の判定器 |

| 項目 | 内容 |
|------|------|
| **Input** | `message: str`, `judge: Optional[Callable] = None` |
| **Process** | 1. `VACUOUS_MARKERS` の部分一致（不一致なら `(False, None)`・LLM は呼ばない）<br>2. `judge` が `True` を返したときだけ `(True, marker)`<br>3. 判定器なし・判定失敗は**安全側＝残す**（`False`） |
| **Output** | `Tuple[bool, Optional[str]]`: (実質性なしか, 一致したマーカー) |

**戻り値例**:
```python
(True, "問題ありません")    # 中身のない指摘 → 抑止
(False, "特に問題")         # マーカーは一致したが LLM が「実質的」と判定
(False, None)               # マーカー不一致（LLM 未呼び出し）
```

> **Support と安全側が逆**: `gates._detect_no_info_answer` は判定失敗を `True`（escalate）に
> 倒すが、こちらは `False`（指摘を残す）が安全側。**落とす方向の判断だけを LLM に委ねる**
> 形にして、判定できないときに指摘が消えることを防いでいる。

---

### 4.6 指摘ゲートと救済（純関数）

#### `decide_finding_status`

**概要**: 根拠の支持率から指摘の確定状態を決める。`gates._answer_gate` と同型。

```python
def decide_finding_status(
    support_rate: float,
    verified: bool,
    citation_count: int,
    notify_th: float,
    confirm_th: float,
) -> FindingStatus
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `support_rate` | float | - | `GroundednessResult.support_rate`（0〜1） |
| `verified` | bool | - | 検証を実施できたか |
| `citation_count` | int | - | 根拠条文の件数 |
| `notify_th` | float | - | 自動確定のしきい値 |
| `confirm_th` | float | - | 保留のしきい値 |

| 項目 | 内容 |
|------|------|
| **Input** | 上記 5 パラメータ |
| **Process** | 1. 未検証・根拠ゼロ → `review_required`<br>2. `support_rate >= notify_th` → `confirmed`<br>3. `support_rate >= confirm_th` → `review_required`<br>4. それ未満 → `suppressed` |
| **Output** | `FindingStatus` |

**戻り値例**:
```python
"confirmed"        # support_rate=0.95, verified=True, citations=2
"review_required"  # support_rate=0.70
"suppressed"       # support_rate=0.30
"review_required"  # verified=False（Support なら escalate に倒すところ）
```

```python
# 使用例
status = decide_finding_status(0.95, True, 2, notify_th=0.85, confirm_th=0.60)
print(status)   # confirmed
```

> ⚠️ **未検証・根拠ゼロを `suppressed` にしない**のが Support との最大の違い。
> Support は「根拠が取れないなら答えない」が安全側だが、Review は
> 「根拠が取れないなら人に見せる」が安全側になる。

#### `should_rescue_finding`

**概要**: `suppressed` に落ちた指摘を `review_required` へ救済するか。
`gates._should_rescue_unaffirmed` と同型。

```python
def should_rescue_finding(
    status: FindingStatus,
    has_contradiction: bool,
    citation_count: int,
    message: str,
    judge: Optional[Callable[[str], Optional[bool]]] = None,
) -> bool
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `status` | FindingStatus | - | `decide_finding_status` の結果 |
| `has_contradiction` | bool | - | 規程と矛盾しているか |
| `citation_count` | int | - | 根拠条文の件数 |
| `message` | str | - | 指摘文 |
| `judge` | Optional[Callable] | `None` | 実質性判定器 |

| 項目 | 内容 |
|------|------|
| **Input** | 上記 5 パラメータ |
| **Process** | 1. `status != "suppressed"` なら `False`（救済不要）<br>2. 矛盾あり・根拠ゼロ・指摘文が空なら `False`<br>3. 実質性なし（vacuous）なら `False`<br>4. すべて通れば `True` |
| **Output** | `bool`: `True` なら `review_required` へ引き上げる |

**戻り値例**:
```python
True    # suppressed / 矛盾なし / 根拠 2 件 / 実質的な指摘文
False   # 矛盾あり（誤指摘の可能性が高い）
```

> **救済する理由**: 根拠検証器の出力はぶれる。支持率が下がっただけで指摘を捨てると、
> 本物の違反が消える。「規程と**矛盾していない**」なら残す、という条件で拾い直している。

---

### 4.7 重大度の確定（純関数）

#### `adjust_severity`

**概要**: ルール既定の重大度を、根拠の強さで調整する。

```python
def adjust_severity(
    base: Severity,
    support_rate: float,
    notify_th: float,
    confirm_th: float,
) -> Severity
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `base` | Severity | - | `RuleItem.severity_default` |
| `support_rate` | float | - | 支持率 |
| `notify_th` / `confirm_th` | float | - | しきい値 |

| 項目 | 内容 |
|------|------|
| **Input** | 上記 4 パラメータ |
| **Process** | 支持率が中程度（`confirm_th` 以上 `notify_th` 未満）なら 1 段下げる。それ以外は `base` のまま |
| **Output** | `Severity` |

**戻り値例**:
```python
"high"     # base="high", support_rate=0.95（>= notify_th）
"medium"   # base="high", support_rate=0.70（中程度 → 1 段下げ）
"high"     # base="high", support_rate=0.30（confirm_th 未満は ④' の管轄なので下げない）
```

> **中程度だけ下げる理由**: 根拠が弱い指摘を high のまま出すと、指摘リストの優先度が
> 信用されなくなる。`confirm_th` 未満は ④' で `suppressed` / 救済の対象なので、
> ここでは触らない。

#### `apply_forced_high`

**概要**: 重大リスク語による強制 high を適用する。

```python
def apply_forced_high(
    severity: Severity,
    status: FindingStatus,
    forced: bool,
) -> Tuple[Severity, FindingStatus]
```

| 項目 | 内容 |
|------|------|
| **Input** | `severity: Severity`, `status: FindingStatus`, `forced: bool` |
| **Process** | `forced=True` なら `("high", "review_required")` へ引き上げる。`False` ならそのまま |
| **Output** | `Tuple[Severity, FindingStatus]` |

**戻り値例**:
```python
("high", "review_required")   # forced=True（confirmed であっても人が見る）
("medium", "confirmed")       # forced=False
```

> **`confirmed` にしない理由**: 重大リスク語は「**必ず人が見る**」ための仕組みであり、
> 自動確定させてしまうと目的を達しない。

---

## 5. 設定・定数

| 定数 | 値 | 説明 |
|------|-----|------|
| `detect_model(config)` | `config.llm.model` →（無ければ）`ModelConfig.DEFAULT_MODEL` | 第2段の抵触判定に使うモデル。**yml を正とする**（定数を直接使うと、クライアント本体が読む `llm.model` と食い違って Detect だけ失敗する — 姉妹リポジトリの実測 2026-08-31 では 404 が全件） |
| `Mention` | `Literal["claim", "negation", "quotation"]` | 重大リスク語の言及種別 |
| `_SEVERITY_ORDER` | `("low", "medium", "high")` | 重大度の順序（調整時の 1 段下げに使う） |
| `VACUOUS_MARKERS` | 8 語 | 実質性なし判定の第1段候補句 |

`VACUOUS_MARKERS` の内容:

```python
("問題ありません", "問題はありません", "問題なし", "該当しません",
 "抵触しません", "違反しません", "指摘事項はありません", "特に問題")
```

---

## 6. 使用例

### 6.1 基本ワークフロー（③〜⑤ の一連）

```python
from backend.app.core.review_gates import (
    adjust_severity, apply_forced_high, create_mention_classifier,
    create_vacuous_judge, create_violation_detector, decide_finding_status,
    select_candidate_rules, should_force_high, should_rescue_finding,
)
from backend.app.core.rulesets import get_ruleset

ruleset = get_ruleset("ec_ad")
detect = create_violation_detector(config)
classify = create_mention_classifier(config)
judge = create_vacuous_judge(config)

segment = "当社の化粧品は業界No.1の実力です。"

# ③ 二段判定
for candidate in select_candidate_rules(segment, ruleset):
    rule = ruleset.rule_by_id(candidate.rule_id)
    verdict = detect(segment, rule, rule.description)
    if verdict is not None and not verdict.violates:
        continue

    # ④ Ground（GroundednessVerifier は review_agent.py 側）
    gres = verifier.verify(f"...{rule.title}...", verdict.message, [rule.description])

    # ④' Suppress + 救済
    status = decide_finding_status(
        gres.support_rate, gres.verified, 1, ruleset.notify_th, ruleset.confirm_th
    )
    if status == "suppressed" and should_rescue_finding(
        status, gres.has_contradiction, 1, verdict.message, judge
    ):
        status = "review_required"
    if status == "suppressed":
        continue

    # ⑤ Severity
    severity = adjust_severity(
        rule.severity_default, gres.support_rate, ruleset.notify_th, ruleset.confirm_th
    )
    forced, keyword, mention = should_force_high(verdict.excerpt, ruleset, classify)
    severity, status = apply_forced_high(severity, status, forced)
```

### 6.2 応用ワークフロー（純関数だけのテスト）

純関数は LLM も Qdrant も要らないため、境界値をそのまま検証できる。

```python
import pytest
from backend.app.core.review_gates import decide_finding_status

@pytest.mark.parametrize("rate,expected", [
    (0.85, "confirmed"),        # notify_th ちょうど → 確定
    (0.84, "review_required"),  # わずかに下 → 保留
    (0.60, "review_required"),  # confirm_th ちょうど → 保留
    (0.59, "suppressed"),       # わずかに下 → 抑止
])
def test_threshold_boundaries(rate, expected):
    assert decide_finding_status(rate, True, 1, 0.85, 0.60) == expected
```

---

## 7. エクスポート

`__all__` は定義していない。`review_agent.py` が import する公開要素は以下の 10 個。

```python
from backend.app.core.review_gates import (
    adjust_severity,
    apply_forced_high,
    create_mention_classifier,
    create_vacuous_judge,
    create_violation_detector,
    decide_finding_status,
    detect_vacuous_finding,
    select_candidate_rules,
    should_force_high,
    should_rescue_finding,
)
```

`DetectVerdict` / `RuleCandidate` はテストとスタブから参照する。

---

## 8. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-07-29 | 初版作成（GRACE-Review STEP2・PR #38 に対応） |
| 1.2 | 2026-09-15 | **§4.1「使用例」を新設**（2026-09-15）。ドキュメント規約 `a_class_method_md_format.md` §6.1 が IPO 詳細セクションの冒頭に必須としている代表ワークフローが欠落していた。指摘ゲート・重大度の調整・誤検知抑止からの救済の 3 本を追加し、**実行して出力を確認した**（外部依存が要る例はその旨を明記）。旧 §4.1〜§4.6 は §4.2〜§4.7 へ繰り下げ |
| 1.3 | 2026-09-16 | 3 階建て再編（`reference/` へ移設）に伴い、冒頭へ**位置づけと上位文書への導線**を追加した |
| 1.4 | 2026-10-08 | 軽量モデルを Haiku 4.5（`claude-haiku-4-5` / `claude-haiku-4-5-20251001`）から Claude Haiku 5.5（`claude-haiku-5-5`）へ変更したのに追随 |
| 1.5 | 2026-10-11 | `backend/docs/reference/core_review_gates.md` から移した（`a_cross_doc_md_format.md` §1.1.2。リンクを付け替えた）。§4.1 の 3 例を実行して記載どおりであることを確かめ、パターンの表を追加。§4 の `select_candidate_rules` が「`always_check` を全件候補に加える」と実装と逆のことを書いていたのを是正し（表記漏れは `select_document_rules` が文書全体で返す）、未記載だった `_mask_excludes` を追加した。例は実行で確かめた |
| 1.6 | 2026-10-12 | backend/docs/ の横断文書の廃止（2026-10-12）に追随し、参照先を backend/app/docs/README_app.md・backend/app/api/docs/README_api.md・backend/app/core/docs/core_process_flow.md などへ付け替えた |
| 1.7 | 2026-10-14 | 索引の改名（backend/app/docs/README_app.md → README_backend_app.md）に合わせて参照を付け替えた |
| 1.8 | 2026-12-17 | `_mask_excludes` が金額の末尾の「0円」も伏せるようにしたのに追随（keihyo-08 が「4,980円」に誤って当たっていた） |
| 1.9 | 2026-12-18 | ③ Detect の共通の指示文をプロンプトキャッシュの対象にし、`detect_effort` を渡すようにした（送る文面は変えていない） |
| 1.10 | 2026-12-23 | `select_document_rules` に `separate_page` を追加（表記が別ページにあるとき 3 ルールを外す）。§4 の例を実行し直した |

---

## 付録: 依存関係図

```mermaid
flowchart LR
    RG["core/review_gates.py"]
    RS["core/rulesets.py"]
    GT["core/gates.py"]
    CFG["config.py"]
    LLM["grace.llm_compat"]
    RA["core/review_agent.py"]
    TEST["tests/test_review_gates.py"]

    RG --> RS
    RG --> GT
    RG --> CFG
    RG -.遅延 import.-> LLM
    RA --> RG
    TEST --> RG
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class RG,RS,GT,CFG,LLM,RA,TEST default
```

`grace.llm_compat` への依存は**ファクトリ関数の内部での遅延 import**（点線）。
これにより、純関数だけを使うテストは `grace` パッケージを読み込まずに済む。
