# core/verticals.py - 業界プロファイル定義 ドキュメント

**Version 1.10** | 最終更新: 2026-12-16

> **本書の位置づけ**: `backend/app/core/verticals.py`（`VerticalProfile` / `PROFILES` / `ActionRequest`）の **IPO リファレンス**。
> 引くための文書であり、**設計の「なぜ」と処理の流れは上位の文書が正本**である。
>
> | 知りたいこと | 参照先 |
> |---|---|
> | プロファイルの中身と増やし方 | 本書 §6.3 |
> | プロファイルが効く段 | [`core_process_flow.md` §1.2](core_process_flow.md) |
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

`backend/app/core/verticals.py` は、GRACE-Support の**業界プロファイル（VerticalProfile）定義**を
提供するモジュール。かつての CLI（`agent_support_example.py`・2026-09-19 削除）から
移設（React マイグレーション）したもので、現在は `support_agent.py` / `gates.py` /
`api/meta.py` から参照される。

業界プロファイルは、検索スコープ（Qdrant コレクション）・強制エスカレ語・アクション対応・
本人確認要否・しきい値・業界方針を 1 つの枠にまとめ、`--vertical`（gov/saas/ec）で切り替える。
組み込みで自治体・SaaS・EC の 3 プロファイル（`PROFILES`）を持つ。意図分類には Anthropic の
軽量モデル `claude-haiku-5-5`（`INTENT_MODEL`）を使う。

さらに、検索スコープ（`collections`）が効くのは**内部 RAG だけ**で Web 検索には及ばないという
制約に対処するため、生成側（reasoning）で担当範囲を明示する共通方針 `SCOPE_POLICY`（W-2）と、
Web 検索結果を**加点で並べ替える** `preferred_domains`（W-1）を持つ。

### 主な責務

- 業界プロファイルのデータ構造（`VerticalProfile`）とアクション要求（`ActionRequest`）の定義
- 型エイリアス（`Decision` / `ActionType` / `Intent`）の定義
- 組み込みプロファイル（`PROFILES`: gov / saas / ec）の提供
- 既定クエリ（`DEFAULT_QUERY`）と意図分類モデル（`INTENT_MODEL`）の定義
- 担当範囲外の断り方を定める共通スコープ方針（`SCOPE_POLICY`）の定義と、
  業界固有方針との合成（`VerticalProfile.build_prompt_addendum()`）

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | プロファイル構造 | `verticals.py` | `VerticalProfile` dataclass |
| 2 | アクション要求 | `verticals.py` | `ActionRequest` dataclass |
| 3 | 型エイリアス | `verticals.py` | `Decision` / `ActionType` / `Intent` |
| 4 | 組み込みプロファイル | `verticals.py` | `PROFILES`（gov/saas/ec） |
| 5 | スコープ方針の合成 | `verticals.py` | `SCOPE_POLICY` + `build_prompt_addendum()` |

### 主要機能一覧

| 機能 | 説明 |
|------|------|
| `ActionRequest` | 副作用のある操作の要求（v3・擬似） |
| `VerticalProfile` | 業界プロファイル（差し替えの共通枠） |
| `VerticalProfile.build_prompt_addendum(out_of_scope_questions=None)` | 業界固有方針＋`SCOPE_POLICY` を合成して reasoning へ注入する文字列を作る。0-(A) が範囲外と判定した主質問を渡すと「**同じ回答の中で**断って窓口案内せよ」という指示を足す |
| `PROFILES` | 組み込みプロファイル辞書（gov/saas/ec） |
| `SCOPE_POLICY` | 全プロファイル共通の担当範囲方針（W-2・範囲外の断り方） |
| `DEFAULT_QUERY` | 既定クエリ |
| `INTENT_MODEL` | 意図分類の軽量モデル |
| `Decision` / `ActionType` / `Intent` | 型エイリアス（Literal） |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体構成

```mermaid
flowchart TB
    subgraph CLIENT["クライアント層"]
        CORE["core/support_agent.py"]
        GATES["core/gates.py"]
        META["api/meta.py"]
    end

    subgraph MODULE["core/verticals.py"]
        VP["VerticalProfile"]
        AR["ActionRequest"]
        PROF["PROFILES（gov/saas/ec）"]
        TYP["Decision / ActionType / Intent"]
    end

    subgraph EXTERNAL["外部サービス層"]
        QDRANT["Qdrant（collections でスコープ限定）"]
    end

    CORE --> PROF
    CORE --> VP
    GATES --> VP
    GATES --> AR
    META --> PROF
    PROF --> QDRANT
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class CORE,GATES,META,VP,AR,PROF,TYP,QDRANT default
style CLIENT fill:#1a1a1a,stroke:#fff,color:#fff
style MODULE fill:#1a1a1a,stroke:#fff,color:#fff
style EXTERNAL fill:#1a1a1a,stroke:#fff,color:#fff
```

### 1.2 データフロー

1. `run_support_agent_core(vertical=...)` が `PROFILES.get(vertical)` でプロファイルを取得
2. `profile.collections` を `config.qdrant.allowed_collections` に注入し検索スコープを限定
3. `profile.notify_th` / `confirm_th` でしきい値を上書き、`prompt_addendum` を reasoning へ注入
4. `profile.escalate_keywords` / `action_map` / `require_identity` がゲート・アクションで参照される

---

## 2. モジュール構成図

### 2.1 内部モジュール構成

```mermaid
flowchart TB
    subgraph CONST["定数・型"]
        DQ["DEFAULT_QUERY"]
        IM["INTENT_MODEL"]
        DEC["Decision / ActionType / Intent"]
    end

    subgraph DATA["データクラス"]
        AR["ActionRequest"]
        VP["VerticalProfile"]
    end

    subgraph PROFILES["組み込み"]
        GOV["gov（自治体）"]
        SAAS["saas（SaaS）"]
        EC["ec（EC）"]
    end

    DEC --> AR
    DEC --> VP
    VP --> GOV
    VP --> SAAS
    VP --> EC
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class DQ,IM,DEC,AR,VP,GOV,SAAS,EC default
style CONST fill:#1a1a1a,stroke:#fff,color:#fff
style DATA fill:#1a1a1a,stroke:#fff,color:#fff
style PROFILES fill:#1a1a1a,stroke:#fff,color:#fff
```

### 2.2 外部依存関係

| ライブラリ | バージョン | 用途 |
|-----------|-----------|------|
| `dataclasses` | 標準 | `ActionRequest` / `VerticalProfile` |
| `typing` | 標準 | `Literal` 型エイリアス |

### 2.3 内部依存モジュール

| モジュール | 用途 |
|-----------|------|
| （なし） | 純粋なデータ定義モジュール（他の backend モジュールへ依存しない） |

---

## 3. クラス・関数一覧表

### 3.1 クラス一覧

#### ActionRequest（dataclass）

| メソッド | 概要 |
|---------|------|
| （dataclass） | action_type / args / requires_confirmation |

#### VerticalProfile（dataclass）

| メソッド | 概要 |
|---------|------|
| （dataclass） | name / collections / escalate_keywords / action_map / require_identity / notify_th / confirm_th / prompt_addendum / preferred_domains |
| `build_prompt_addendum(out_of_scope_questions=None)` | 業界固有方針に共通 `SCOPE_POLICY` を足して reasoning 注入用の文字列を返す。範囲外の主質問を渡すと `_out_of_scope_instruction()` を追加する |
| `build_closing_instruction(out_of_scope_questions=None)` | 【回答の構成ルール】の**後ろ**に置く最後の指示。範囲外の質問が無ければ空文字 |
| `_links_instruction()` | 案内先 URL を「**この行をそのまま書き写せ**」という形で渡す |
| `_out_of_scope_instruction(questions)` | 範囲外の質問を**同じ回答の中で**断り、窓口案内を添えさせる指示文。検索は絞ったまま応答の完全さを保つための経路 |

### 3.2 関数一覧

モジュールレベルの関数定義はない（データクラス・メソッド・定数のみ）。
メソッドは `VerticalProfile.build_prompt_addendum()` と `_out_of_scope_instruction()`（§4.3）。

---

## 4. クラス・関数 IPO詳細

### 4.1 使用例

| # | パターン | いつ使うか | 例 |
|---|---------|-----------|----|
| 1 | **基本**: プロファイルの解決と参照 | `vertical` からコレクション・閾値を引く | 4.1.1 |
| 2 | 3 プロファイルの差を一覧する | 業界ごとの違いを比べる | 4.1.2 |
| 3 | プロンプトへ注入される 2 種類の文字列 | LLM へ渡る指示を確かめる | 4.1.3 |

> 📝 **確かめ方（2026-10-11）**: 4.1.1〜4.1.3 はすべて `PYTHONPATH=. python3 <例>.py` で実行し、出力が記載どおりであることを確かめた（LLM・Qdrant は使わない）。

#### 4.1.1 基本的なワークフロー（プロファイルの解決と参照）

```python
from backend.app.core.verticals import PROFILES

# 1. 業界 ID からプロファイルを引く（未指定・未知の ID なら None = 基本版）
profile = PROFILES.get("ec")

# 2. パイプラインが参照するのはこの 3 種
print(f"{profile.name} collections={profile.collections} identity={profile.require_identity}")
print(f"th: notify={profile.notify_th} confirm={profile.confirm_th}")

# 出力例:
# EC collections=['ec_policy_anthropic', 'ec_faq_anthropic'] identity=True
# th: notify=None confirm=None       ← None は「config 既定を使う」の意味
```

> ⚠️ **`notify_th` / `confirm_th` が `None` なのは未設定ではなく「既定を使う」**である
> （上書きするのは `gov` の 0.8 / 0.5 だけ）。`support_agent.py` 側が
> `profile.notify_th if profile.notify_th is not None else th.notify` で解決する。

#### 4.1.2 3 プロファイルの差を一覧する

```python
from backend.app.core.verticals import PROFILES

for key, p in PROFILES.items():
    print(f"{key}: {p.name} / escalate={len(p.escalate_keywords)}語 "
          f"/ action={len(p.action_map)}語 / identity={p.require_identity}")

# 出力例:
# gov: 自治体 / escalate=6語 / action=3語 / identity=False
# saas: SaaS / escalate=7語 / action=3語 / identity=False
# ec: EC / escalate=5語 / action=4語 / identity=True
```

#### 4.1.3 プロンプトへ注入される 2 種類の文字列

業務方針（参照情報の**手前**）と、担当範囲外の断り（【回答の構成ルール】の**後ろ**）は
**別のメソッドで、別の位置へ**注入される。位置が結果を変えるため混ぜない。

```python
from backend.app.core.verticals import PROFILES

gov = PROFILES["gov"]

# 1. 業務方針 — reasoning のシステム指示直後へ（config.llm.prompt_addendum）
print(gov.build_prompt_addendum().splitlines()[0])

# 2. 担当範囲外の断り — 構成ルールの後ろへ（config.llm.prompt_closing）
print(gov.build_closing_instruction(["明日の東京の天気は？"]).splitlines()[0])

# 出力例:
# 条例・公式案内に基づき、断定を避け、該当ページ・担当課を明示。個人情報は尋ねない。
# 【この問い合わせに含まれる担当範囲外の質問】
```

> 📎 なぜ位置を分けるのかは [`core_process_flow.md` §1.6](core_process_flow.md)
> を参照（業務方針側に混ぜると、後段の【回答の構成ルール】に負けてモデルが断りを落とす）。


### 4.2 ActionRequest クラス

**概要**: 副作用のある操作の要求（v3・擬似）。

```python
ActionRequest(
    action_type: ActionType,
    args: dict = {},
    requires_confirmation: bool = True,
)
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `action_type` | ActionType | - | create_ticket / send_reply / escalate_to_human |
| `args` | dict | `{}` | アクション引数 |
| `requires_confirmation` | bool | True | 実行前に CONFIRM が必要か |

| 項目 | 内容 |
|------|------|
| **Input** | `action_type`, `args`, `requires_confirmation` |
| **Process** | 値を保持 |
| **Output** | `ActionRequest` |

**戻り値例**:
```python
ActionRequest("create_ticket", {"query": "返品したい", "matched": "返品"})
```

```python
# 使用例（gates._decide_action）
request = ActionRequest(profile.action_map[matched], {"query": query, "matched": matched})
```

### 4.3 VerticalProfile クラス

**概要**: 業界プロファイル（差し替えの共通枠）。しきい値・エスカレ語・アクション対応・
本人確認をまとめる。設計: [`core_process_flow.md`](core_process_flow.md) §1.3・§1.5 / 本書 §6.3。

```python
VerticalProfile(
    name: str,
    collections: List[str] = [],
    escalate_keywords: List[str] = [],
    action_map: Dict[str, ActionType] = {},
    require_identity: bool = False,
    notify_th: Optional[float] = None,
    confirm_th: Optional[float] = None,
    prompt_addendum: str = "",
    preferred_domains: List[str] = [],
)
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| `name` | str | - | 表示名（自治体/SaaS/EC） |
| `collections` | List[str] | `[]` | 検索スコープ（実 Qdrant コレクション名） |
| `escalate_keywords` | List[str] | `[]` | 強制エスカレ語 |
| `action_map` | Dict[str, ActionType] | `{}` | 意図キーワード→action_type |
| `require_identity` | bool | False | アクション前に本人確認を必須化 |
| `notify_th` | Optional[float] | None | 高信頼しきい値（None なら config 既定） |
| `confirm_th` | Optional[float] | None | 中信頼しきい値 |
| `prompt_addendum` | str | "" | 業界固有の方針（表示・プロンプト注入用） |
| `preferred_domains` | List[str] | `[]` | Web 検索で優先するドメイン（接尾辞一致）。**除外ではなく加点**（W-1） |

> ⚠️ **`preferred_domains` は絞り込みではない。** 一致した結果のスコアを底上げして上位へ
> 並べ替えるだけで、非一致の結果も残す。絞り込むと 0 件化 → 情報なし回答 → 誤エスカレの
> 連鎖を招くため（`gov` は `go.jp` / `lg.jp` を優先、`saas` / `ec` は現状空）。

| 項目 | 内容 |
|------|------|
| **Input** | 上記フィールド |
| **Process** | 値を保持（パイプラインが検索スコープ・しきい値・方針として参照） |
| **Output** | `VerticalProfile` |

**戻り値例**:
```python
VerticalProfile(
    name="EC",
    collections=["ec_policy_anthropic", "ec_faq_anthropic"],
    escalate_keywords=["決済", "返金", "破損", "クレーム", "不良品"],
    action_map={"返品": "create_ticket", "交換": "create_ticket"},
    require_identity=True,
    prompt_addendum="注文情報の照会・変更は本人確認必須。…",
)
```

```python
# 使用例
profile = PROFILES.get("ec")
config.qdrant.allowed_collections = list(profile.collections)
```

#### 4.3.1 VerticalProfile.build_prompt_addendum()

**概要**: reasoning へ実際に注入する業務方針を組み立てる。業界固有の方針
（`prompt_addendum`）に共通の `SCOPE_POLICY` を足したもの。

```python
def build_prompt_addendum(self) -> str
```

| パラメータ | 型 | デフォルト | 説明 |
|------------|------|-----------|------|
| （なし） | - | - | インスタンスの `prompt_addendum` を参照する |

| 項目 | 内容 |
|------|------|
| **Input** | `self.prompt_addendum`（業界固有方針）、モジュール定数 `SCOPE_POLICY` |
| **Process** | 空文字を除外した `[prompt_addendum, SCOPE_POLICY]` を改行で連結する |
| **Output** | `str` — reasoning プロンプトへ注入する業務方針 |

> **なぜフィールドを直接使わないか**: `prompt_addendum` 単体は「この業界の方針」を表す値として
> `/api/verticals` がそのまま返す。スコープ方針をフィールドへ混ぜると API レスポンスまで
> 汚れるため、**注入時にだけ合成**してフィールドは汚さない。

**戻り値例**:
```python
"注文情報の照会・変更は本人確認必須。返品・交換は規定の版に基づいて回答。\n"
"担当範囲は上記の業務領域に限る。範囲外の話題（天気・ニュース・一般常識・"
"他業種の手続き等）は、参照情報に含まれていても内容を回答せず、…"
```

```python
# 使用例（support_agent が reasoning へ注入する）
profile = PROFILES.get("ec")
addendum = profile.build_prompt_addendum()   # 業界方針 + SCOPE_POLICY
```

---

#### `build_closing_instruction`

```python
def build_closing_instruction(self, out_of_scope_questions: Optional[List[str]] = None) -> str
```

| 項目 | 内容 |
|------|------|
| **Input** | `out_of_scope_questions`（`None` / 空なら**空文字を返す**） |
| **Process** | `_out_of_scope_instruction(questions)` に委譲する |
| **Output** | `str`: 【回答の構成ルール】の**後ろ**に置く最後の指示 |

> ⚠️ **位置が結果を変える。**
> 以前はこの内容を `build_prompt_addendum()` が返す業務方針（参照情報の手前）に混ぜていたが、
> 後段の【回答の構成ルール（最重要）】に負けて、**モデルが断りを落とす事象が実測 2 回連続で起きた**
> （2026-08-30 03:00 / 04:07。どちらも同じ注入で、回答は担当範囲内の説明だけで終わっていた）。
>
> **「必ず書く」類の指示は最後に読ませる。**

#### `_links_instruction`

```python
def _links_instruction(self) -> str
```

| 項目 | 内容 |
|------|------|
| **Input** | `self.out_of_scope_links`（`{表示名: URL}`。空なら**空文字を返す**） |
| **Process** | `- 表示名: URL` の行を並べ、「**この行をそのまま書き写すこと**」を添える |
| **Output** | `str` |

> ⚠️ **URL を記憶から書かせない。**
> 回答の構成ルール 4 は「出典行に無い URL・ドメイン名を書くことは**捏造にあたる**」としている。
> 案内先を出したいなら、**こちらが literal で渡すのが唯一の正しい方法**である
> （実測 2026-08-29 のクラウド版は、渡していない URL を記憶から補っていた）。

## 5. 設定・定数

### 5.1 PROFILES

組み込みプロファイル（自治体 / SaaS / EC）。`collections` は実 Qdrant コレクション名
（命名規約 `*_anthropic`）。RAG 検索は `config.qdrant.allowed_collections` 経由でスコープ限定。

```python
PROFILES: Dict[str, VerticalProfile] = {
    "gov":  VerticalProfile(name="自治体", ...),
    "saas": VerticalProfile(name="SaaS", ...),
    "ec":   VerticalProfile(name="EC", ...),
}
```

| キー | name | collections | require_identity | notify_th / confirm_th |
|-----|------|-------------|:----------------:|-----------------------|
| `gov` | 自治体 | `gov_faq_anthropic` / `gov_laws_anthropic` / `wikipedia_ja` | False | 0.8 / 0.5（正確性最優先） |
| `saas` | SaaS | `saas_docs_anthropic` / `saas_api_anthropic` | False | None / None（config 既定） |
| `ec` | EC | `ec_policy_anthropic` / `ec_faq_anthropic` | True（注文情報操作） | None / None（config 既定） |

> 📝 **注意**: 未登録のコレクションは自動的に無視され、1 つも登録が無い場合は制限なし
> （既定コレクション横断）で従来どおり動作する。

### 5.2 その他の定数・型

```python
DEFAULT_QUERY = "パスワードを忘れました"
INTENT_MODEL = ModelConfig.LIGHT_MODEL  # 意図分類の軽量モデル（= "claude-haiku-5-5"。config.py が正）

Decision   = Literal["answer", "escalate"]
ActionType = Literal["create_ticket", "send_reply", "escalate_to_human"]
Intent     = Literal["question", "request", "incident"]

SCOPE_POLICY = (
    "担当範囲は上記の業務領域に限る。範囲外の話題（天気・ニュース・一般常識・"
    "他業種の手続き等）は、参照情報に含まれていても内容を回答せず、"
    "担当範囲外である旨を明示したうえで適切な窓口を案内すること。"
    "ただし担当範囲内の質問が同時に含まれる場合は、そちらには通常どおり回答する。"
)
```

| 定数/型 | 説明 |
|--------|------|
| `DEFAULT_QUERY` | 引数省略時の既定クエリ |
| `INTENT_MODEL` | 二段判定の第 2 段で使う Anthropic 軽量モデル |
| `Decision` | 回答可否（answer / escalate） |
| `ActionType` | アクション種別 |
| `Intent` | 意図分類（question=FAQ質問 / request=実行依頼 / incident=障害報告） |
| `SCOPE_POLICY` | 全プロファイル共通のスコープ方針（W-2）。`build_prompt_addendum()` が業界方針へ合成する |

#### SCOPE_POLICY の背景（W-2）

検索スコープ（`collections`）が効くのは**内部 RAG だけ**で、⑤ Web フォールバックと
executor の動的 `web_search` にはドメイン制限が無い（`grace/config.py::WebSearchConfig` に
`allowed_domains` 相当のフィールドが無く、`WebSearchTool.execute` も query/num_results/language
しか受け取らない）。その結果、`gov` プロファイルで「明日の東京の天気は？」を投げると
天気サイトが引用に載る取り違えが実測で確認された。

取得側（retrieval）を絞るのは 0 件化 → 情報なし回答 → 誤エスカレの連鎖を招きやすいため、
まず**生成側（reasoning）で担当範囲を明示する**という方針を採る。

> ⚠️ **最終文（「ただし担当範囲内の質問が同時に含まれる場合は…」）は必須。**
> これが無いと「住民票の取り方は？ ところで明日の天気は？」のような複合質問で、
> 担当範囲内の質問まで丸ごと断られうる。
>
> ⚠️ **業界の方針（`prompt_addendum`）には領域名を書き、参照情報に無いかもしれない項目を名指ししない。**
> `SCOPE_POLICY` の「上記の業務領域」は `prompt_addendum` を指すので、領域名が無いと担当を誤って名乗る。項目を名指しすると、
> 料金や受付時間の質問でも「製品バージョンの記載が見当たりません」と断る。`saas` での実測（2026-12-16・評価 36 問）は、
> 「製品バージョンを明示し…添える」で 36 件、「無いときは触れない」と否定形にしても 9 件、今の文面で 3 件
> （`tests/test_scope_and_models.py::test_saas_policy_names_its_domain_but_not_missing_items`）。

---

## 6. 使用例

### 6.1 基本的なワークフロー

```python
from backend.app.core.verticals import PROFILES, DEFAULT_QUERY

# プロファイル取得
profile = PROFILES.get("ec")

# 検索スコープ・しきい値・方針を config へ注入（core が行う）
collections = list(profile.collections)          # ["ec_policy_anthropic", "ec_faq_anthropic"]
require_identity = profile.require_identity        # True
addendum = profile.build_prompt_addendum()         # 業界方針 + SCOPE_POLICY（reasoning 注入用）
preferred = list(profile.preferred_domains)        # [] （gov なら ["go.jp", "lg.jp"]）
```

> 📝 reasoning へ注入するのは `prompt_addendum`（生フィールド）ではなく
> **`build_prompt_addendum()`（合成済み）**。生フィールドは `/api/verticals` の
> レスポンス値としてそのまま返される。

### 6.2 応用: プロファイルの追加

```python
from backend.app.core.verticals import VerticalProfile, PROFILES

PROFILES["fin"] = VerticalProfile(
    name="金融",
    collections=["fin_faq_anthropic"],
    escalate_keywords=["不正利用", "凍結", "紛失"],
    action_map={"再発行": "create_ticket"},
    require_identity=True,
    notify_th=0.85, confirm_th=0.6,
    prompt_addendum="本人確認必須。断定を避け、公式窓口を案内。",
)
```

### 6.3 プロファイルを増やすときの手順

> 📝 旧 `backend/docs/verticals_and_rulesets.md` §3.1 をここへ移した（2026-10-12）。

1. `PROFILES` に `VerticalProfile` を追加する（`collections` / `escalate_keywords` / `action_map` /
   `require_identity` / `notify_th` / `confirm_th` / `prompt_addendum`。6.2 の例）
2. `collections` に挙げた Qdrant コレクションを登録する（`qa_qdrant/register_to_qdrant.py` か「データ管理」タブ）。
   **未登録だと検索の制限が効かず、警告ログが出るだけ**で動いてしまう
3. `GET /api/verticals` に出ることを確かめる（画面のセレクタはこの API を読む）
4. `tests/test_vertical_scope.py` にスコープを固定するテストを足す

> ⚠️ **許可リストに汎用コーパス（`wikipedia_ja` 等）を混ぜない。** 業界の外から根拠が入り込む。
> 上記のテストがこれを固定している。

---

## 7. エクスポート

`__all__` 定義はない。`support_agent.py` / `gates.py` / `api/meta.py` が個別 import する。

```python
# 公開シンボル（明示的 __all__ はなし）
DEFAULT_QUERY, INTENT_MODEL, SCOPE_POLICY,
Decision, ActionType, Intent,
ActionRequest, VerticalProfile, PROFILES
```

---

## 8. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | — | 初版作成（ActionRequest / VerticalProfile / PROFILES と型エイリアスの IPO ドキュメント） |
| 1.1 | — | 実コード再読による最新化: `SCOPE_POLICY`（W-2・担当範囲外の断り方）と背景・必須の最終文を §5.2 に追加。`VerticalProfile.preferred_domains`（W-1・**除外ではなく加点**）をパラメータ表へ追加。`build_prompt_addendum()` の IPO を §4.2.1 として新設し、生フィールドとの使い分け（`/api/verticals` は生値を返す）を明記。§6.1 の使用例を合成メソッド呼び出しへ修正 |
| 1.3 | 2026-09-15 | **§4.1「使用例」を新設**（2026-09-15）。ドキュメント規約 `a_class_method_md_format.md` §6.1 が IPO 詳細セクションの冒頭に必須としている代表ワークフローが欠落していた。プロファイルの解決と参照、3 プロファイルの差の一覧、注入される 2 種類の文字列の 3 本を追加し、**実行して出力を確認した**（外部依存が要る例はその旨を明記）。旧 §4.1〜§4.2 は §4.2〜§4.3 へ繰り下げ |
| 1.4 | 2026-09-16 | 3 階建て再編（`reference/` へ移設）に伴い、冒頭へ**位置づけと上位文書への導線**を追加した |
| 1.5 | 2026-10-08 | 軽量モデルを Haiku 4.5（`claude-haiku-4-5` / `claude-haiku-4-5-20251001`）から Claude Haiku 5.5（`claude-haiku-5-5`）へ変更したのに追随 |
| 1.6 | 2026-10-11 | `backend/docs/reference/core_verticals.md` から移した（`a_cross_doc_md_format.md` §1.1.2。リンクを付け替えた）。§4.1 の 3 例を実行して記載どおりであることを確かめ、パターンの表を追加 |
| 1.7 | 2026-10-12 | §6.3 プロファイルを増やすときの手順を追加（旧 backend/docs/verticals_and_rulesets.md §3.1 を移した。backend/docs/ の廃止に伴う） |
| 1.8 | 2026-10-14 | 索引の改名（backend/app/docs/README_app.md → README_backend_app.md）に合わせて参照を付け替えた |
| 1.9 | 2026-10-14 | 既定モデル名を config.py::ModelConfig（DEFAULT_MODEL / LIGHT_MODEL）の 1 か所にまとめたのに追随 |
| 1.10 | 2026-12-16 | `saas` の `prompt_addendum` を領域名つき・項目を名指ししない形に書き直したのに追随し、方針の書き方の注意を足した |

---

## 付録: 依存関係図

```mermaid
flowchart LR
    VERT["core/verticals.py"]

    subgraph STD["標準ライブラリ"]
        DC["dataclasses"]
        TY["typing（Literal）"]
    end

    subgraph CONSUMERS["利用側"]
        CORE["core/support_agent.py"]
        GATES["core/gates.py"]
        META["api/meta.py"]
    end

    VERT --> DC
    VERT --> TY
    CORE --> VERT
    GATES --> VERT
    META --> VERT
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class VERT,DC,TY,CORE,GATES,META default
style STD fill:#1a1a1a,stroke:#fff,color:#fff
style CONSUMERS fill:#1a1a1a,stroke:#fff,color:#fff
```
