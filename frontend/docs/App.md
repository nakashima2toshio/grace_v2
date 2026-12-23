# App.tsx - 4 タブのルートコンテナ ドキュメント

**Version 1.9** | 最終更新: 2026-12-23

---

## 目次

1. [概要](#概要)
2. [コンポーネントツリー図](#12-コンポーネントツリー図)
3. [Props インターフェース](#2-props-インターフェース)
4. [状態管理](#3-状態管理)
5. [データフロー・副作用](#4-データフロー副作用)
6. [ユーザー操作フロー](#5-ユーザー操作フロー)
7. [型定義とバックエンド対応](#6-型定義とバックエンド対応)
8. [スタイル・アクセシビリティ](#7-スタイルアクセシビリティ)
9. [テスト](#8-テスト)
10. [変更履歴](#9-変更履歴)

---

## 概要

| 項目 | 内容 |
|---|---|
| ファイル | `frontend/src/App.tsx` |
| 種別 | **コンテナコンポーネント**（タブ選択・タブごとのモデル選択の `useState` ＋ モデル情報取得の `useEffect`） |
| 親 | `main.tsx`（`createRoot`） |
| 子 | `SupportPanel`（基本版 / Support の 2 用途）・`ReviewPanel`・`DataPanel` |
| 主な依存 | `./components/SupportPanel` / `./components/ReviewPanel` / `./components/DataPanel` / `./state/headerModel` / `./state/tabMemory` / `./api/client`（`fetchModelInfo` / `fetchModels`） |
| 対応バックエンド | `GET /api/model` / `GET /api/models`（ヘッダーのモデルセレクタ。ジョブ系 API は子パネルが呼ぶ） |

`App.tsx` は**タブの選択だけ**を持つ薄いルート。ジョブ状態・SSE 購読・承認状態は
**各パネルが自分で持つ**ため、`App` は reducer も `useEffect` も持たない。

タブは 4 つ。前 3 つは**「エージェントを使う」**側で、並びは
「**業界特化を足していく順**」である。最後の 1 つだけが**「データを準備する」**側で、
モードが異なる。

| タブ | 区分 | 業界特化 | 描画されるもの |
|---|---|---|---|
| **基本版** | 使う | なし | `<SupportPanel variant="basic" />` |
| **GRACE-Support** | 使う | `VerticalProfile`（gov / saas / ec） | `<SupportPanel variant="vertical" />` |
| **GRACE-Review** | 使う | `RuleSet`（ec_ad） | `<ReviewPanel />` |
| **データ管理** | 準備 | — | `<DataPanel />`（内部に 3 サブタブ） |

### 主な責務

- 4 つのタブを提示し、選択されたパネルだけを描画する
- 非アクティブなパネルを**アンマウント**して、離れた側の `EventSource` を確実に閉じる
- 基本版 / Support で `SupportPanel` を**複製せず** `variant` で振り分ける
- `key={tab}` を与えて、基本版 ⇄ Support の切替時にパネルを作り直させる
- `h1` にアクティブなタブ名を出す
- 開いていたタブを覚え、ページの再読み込みのあとに同じタブから始める
- **ヘッダー（タイトル横）でモデルを選ばせる**（基本版 / Support / Review）。選択は
  タブごとに持ち、`SupportPanel` / `ReviewPanel` へ `model` prop で渡す

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|---|---|---|
| 1 | 4 タブの提示と描画 | `App.tsx` | `TABS` と `tab` の `useState` |
| 2 | 非アクティブパネルのアンマウント | `App.tsx` | 条件レンダリングでアンマウントし、各パネルの `EventSource` を閉じさせる |
| 3 | `SupportPanel` の共用 | `App.tsx` / `SupportPanel.tsx` | `variant="basic"` / `"vertical"` で振り分け |
| 4 | `key={tab}` による作り直し | `App.tsx` | 基本版 ⇄ Support の切替で state を持ち越さない |
| 5 | `h1` のタブ名 | `App.tsx` | アクティブなタブのラベルを見出しへ |
| 6 | タブの記憶 | `App.tsx` / `state/tabMemory.ts` | `recallTab` / `rememberTab`（`sessionStorage`） |
| 7 | ヘッダーのモデル選択 | `App.tsx` / `state/headerModel.ts` / `api/client.ts` | 選択肢は `fetchModels`、既定値は `fetchModelInfo`。並べ方・表示値は `headerModel.ts` |

### 主要機能一覧

| 機能 | 実装 | 説明 |
|---|---|---|
| タブ定義 | `TABS` 定数 | `id` / `label` / `description` の 3 つ組 |
| タブ選択 | `useState<Tab>(() => recallTab('main', TAB_IDS, 'basic'))` | 再読み込みのあとは開いていたタブ。未記録なら**基本版** |
| パネル振り分け | 条件レンダリング | `data` なら `DataPanel`、`review` なら `ReviewPanel`、他は `SupportPanel` |
| 業界特化の有無 | `variant` prop | `tab === 'basic' ? 'basic' : 'vertical'` |
| 再マウント強制 | `key={tab}` | 基本版 ⇄ Support の状態持ち越しを防ぐ |
| モデル選択 | ヘッダーの `<select className="model-badge-select">` | エージェントの 3 タブは 1 つ、データ管理タブは工程ごとに 2 つ（「① チャンキング」「② Q/A 作成」）。並べる内容は `headerSlots(tab, modelInfo)` が決める |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体での位置づけ

```mermaid
flowchart TB
    subgraph CALLER["呼び出し側"]
        MAIN["main.tsx<br>createRoot"]
    end
    subgraph TARGET["対象コンポーネント"]
        APP["App.tsx<br>useState(tab, models)"]
        HM["state/headerModel.ts"]
        TK["state/tabKeys.ts"]
    end
    subgraph EXTERNAL["外部（API・バックエンド）"]
        PANELS["SupportPanel / ReviewPanel / DataPanel"]
        CL["api/client.ts<br>fetchModels / fetchModelInfo"]
        BE["GET /api/models<br>GET /api/model"]
    end
    MAIN --> APP
    APP --> HM
    APP --> TK
    APP -->|"variant / model"| PANELS
    APP --> CL
    CL --> BE
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class MAIN,APP,HM,TK,PANELS,CL,BE default
style CALLER fill:#1a1a1a,stroke:#fff,color:#fff
style TARGET fill:#1a1a1a,stroke:#fff,color:#fff
style EXTERNAL fill:#1a1a1a,stroke:#fff,color:#fff
```

**データフロー**:

1. マウント時に `fetchModels` / `fetchModelInfo` でモデルの選択肢と既定値を取得する
2. タブ選択とタブごとのモデル選択を `useState` で保持し、ヘッダーに表示する
3. 選択中のタブのパネルだけを描画し、`model` を prop で渡す（ジョブ系 API はパネル側が呼ぶ）

### 1.2 コンポーネントツリー図

```mermaid
flowchart TB
    subgraph Entry["エントリ"]
        direction TB
        Main["main.tsx<br>createRoot"]
    end
    subgraph Root["ルート（タブ選択 + ヘッダーのモデル選択）"]
        direction TB
        App["App.tsx<br>useState(tab, modelInfo, models, headerModels)"]
    end
    subgraph Panels["パネル（状態の所有者）"]
        direction TB
        SP["SupportPanel.tsx<br>useReducer(jobReducer)<br>useState(verticals, confirming)"]
        RP["ReviewPanel.tsx<br>useReducer(reviewReducer)<br>useState(rulesets, confirming)"]
        DP["DataPanel.tsx<br>useState(sub)<br>※内部に 3 サブタブ"]
    end

    Main --> App
    App -->|"variant + key + model"| SP
    App -->|"model"| RP
    App -->|"chunkingModel + qaModel"| DP
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class Main,App,SP,RP,DP default
style Entry fill:#1a1a1a,stroke:#fff,color:#fff
style Root fill:#1a1a1a,stroke:#fff,color:#fff
style Panels fill:#1a1a1a,stroke:#fff,color:#fff
```

> 📝 **状態は `App` に無い。** ジョブ・SSE・承認の状態はすべてパネル側にある。
> `App` が持つのは `tab`（どれを描くか）だけである。

---

## 2. Props インターフェース

**Props なし**（`export default function App()`）。ルートコンポーネントのため
外部から渡される値はない。

### 子へ渡す props

| 子 | 渡す props | 内容 |
|---|---|---|
| `SupportPanel` | `variant` / `key` | `variant` は `'basic'` or `'vertical'`。`key` は `tab` の値 |
| `ReviewPanel` | なし | — |
| `DataPanel` | なし | サブタブの選択は `DataPanel` 自身が持つ |

---

## 3. 状態管理

### 3.1 ローカル state（`useState`）

| 変数 | 型 | 初期値 | 更新契機 | 説明 |
|---|---|---|---|---|
| `tab` | `'basic' \| 'support' \| 'review' \| 'data'` | `recallTab('main', TAB_IDS, 'basic')` | タブボタンの `click`・矢印キー | 表示するパネル。再読み込みのあとは開いていたタブ、未記録なら**基本版** |
| `modelInfo` | `ModelInfo \| null` | `null` | 初回の `fetchModelInfo()` | サーバーの既定モデル名（未選択時にセレクタへ出す値）。取得失敗なら `null` のまま |
| `models` | `ModelChoice[]` | `[]` | 初回の `fetchModels()` | セレクタの選択肢。取得失敗なら空（既定モデルだけの選択肢に縮退） |
| `headerModels` | `HeaderModels` | `INITIAL_HEADER_MODELS`（全スロット `''`） | ヘッダーのセレクタ変更 | スロット（`basic` / `support` / `review` / `chunking` / `qa`）ごとの選択。**空文字は「サーバーの既定値」**。`App` はアンマウントされないのでタブを切り替えても残る |

### 3.2 reducer state（`useReducer`）

**なし。** ジョブ状態は各パネルが自分の reducer（`jobReducer` / `reviewReducer`）で持つ。

### 3.3 親から渡る状態（props 由来）

**なし。** ルートコンポーネントのため親が存在しない。

### 3.4 派生値

| 値 | 導出 | 用途 |
|---|---|---|
| `active` | `TABS.find((t) => t.id === tab) ?? TABS[0]` | `h1` に出すタブ名。見つからない場合は先頭（基本版）へフォールバック |
| `variant` | `tab === 'basic' ? 'basic' : 'vertical'` | `SupportPanel` へ渡す業界特化の有無 |
| `slots` | `headerSlots(tab, modelInfo)` | ヘッダーに並べるセレクタ（見出し・スロット・既定モデル）。データ管理タブの既定は `chunking_model` / `qa_model`（純関数・`state/headerModel.ts`） |
| セレクタの表示値 | `headerSelectValue(headerModels[slot], defaultModel)` | 未選択なら既定モデル名を出す（空欄にしない） |
| セレクタの選択肢 | `headerModelOptions(models, defaultModel)` | 単価つきラベル。既定モデルが一覧外なら先頭に足す |

---

## 4. データフロー・副作用

### 4.1 副作用一覧（`useEffect`）

| # | 目的 | 依存配列 | クリーンアップ | 備考 |
|---|---|---|---|---|
| 1 | 開いたタブの記憶（`rememberTab('main', tab)`） | `[tab]` | なし（購読を張らない） | 書けなくても例外にしない |
| 2 | 既定モデル名の取得（`GET /api/model`） | `[]` | `alive = false`（`setState` の取りこぼし防止） | **失敗しても画面を壊さない** |
| 3 | モデルの選択肢の取得（`GET /api/models`） | `[]` | `alive = false` | 失敗しても出さない。既定モデルだけの選択肢に縮退し、サーバーは設定どおりのモデルで走る |

SSE 購読とジョブ系 API は引き続き各パネルの責務である。`App` が持つ副作用は
**タブの記憶とヘッダーのモデルセレクタのためのこの 3 本だけ**。

> 📝 **モデルの選択はヘッダーで行う**（2026-09-23 以降・全タブ）。
> 以前は各フォームに `ModelSelect` があり、ヘッダーは既定値の表示だけだった。
> 選んだ値は `SupportPanel` / `ReviewPanel` → `QueryForm` / `ReviewForm`、
> `DataPanel` → `DataJobPanel` へ prop で渡り、送信時に使われる。
> データ管理タブは工程ごとに既定モデルが違う（チャンキングは軽量モデル）ため、
> **セレクタを 2 つ並べる**。1 つにまとめると既定値の表示が実際に走るモデルと食い違う。
>
> 📝 **Embedding は選択肢ではない**が、`GET /api/model` の `embedding_model` /
> `embedding_dims` を `state/modelLabel.ts::embeddingLabel()` で表示文字列にして
> `DataPanel` → `DataJobPanel` へ渡し、③ Qdrant 登録の注記に実名を出す（2026-09-26〜）。

### 4.2 アンマウントによる SSE 解放

```tsx
{tab === 'data' ? (
  <DataPanel
    chunkingModel={headerModels.chunking}
    qaModel={headerModels.qa}
    embeddingLabel={embeddingLabel(modelInfo)}
  />
) : tab === 'review' ? (
  <ReviewPanel model={headerModels.review} />
) : (
  // 基本版と Support は同一パイプライン。variant で業界特化の有無だけを切り替える。
  <SupportPanel
    key={tab}
    variant={tab === 'basic' ? 'basic' : 'vertical'}
    model={headerModels[tab === 'basic' ? 'basic' : 'support']}
  />
)}
```

> `DataPanel` と `ReviewPanel` に `key` が無いのは、**それぞれ 1 つのタブにしか
> 対応しないため**。同じコンポーネント型が複数タブで使い回される
> `SupportPanel`（基本版 / Support）だけが `key` を必要とする。
> なお `DataPanel` は内部のサブタブ切替で同じ理由の `key={sub}` を持つ
> （[`DataPanel.md`](./DataPanel.md) §4.2）。

| 仕組み | 効果 |
|---|---|
| **条件レンダリング**（CSS の hide ではない） | 非アクティブなパネルが**アンマウント**され、`useEffect` のクリーンアップで `EventSource` が閉じる |
| **`key={tab}`** | 基本版 ⇄ Support は同じ `SupportPanel` 型なので、`key` が無いと React がインスタンスを**再利用**する。`key` を変えることで別コンポーネント扱いになり確実に作り直される |

> ⚠️ **`key={tab}` は必須。** これが無いと基本版 → Support と切り替えたときに、
> 前のタブの reducer 状態（実行中のジョブ・タイムライン・結果）と SSE 購読が
> **そのまま残る**。`variant` だけが変わって中身が引き継がれるため、
> 「基本版で実行した結果が Support タブに出ている」という状態になる。

> 📝 **サーバ側のジョブは走り続ける。** タブを離れるとブラウザは購読をやめるが、
> バックエンドのワーカースレッドは最後まで実行される。戻っても購読は復元されない。

### 4.3 データフロー図

```mermaid
flowchart TB
    Click["タブボタン click"] --> Set["setTab(id)"]
    Set --> Render{"tab の値"}
    Render -->|"review"| RP["ReviewPanel をマウント"]
    Render -->|"basic / support"| SP["SupportPanel をマウント<br>key=tab / variant"]
    Set --> Unmount["直前のパネルをアンマウント"]
    Unmount --> Cleanup["useEffect クリーンアップ<br>EventSource を close"]
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class Click,Set,Render,RP,SP,Unmount,Cleanup default
```

---

## 5. ユーザー操作フロー

### 5.1 イベントハンドラ一覧

| 要素 | イベント | ハンドラ | 効果 | 無効化条件 |
|---|---|---|---|---|
| タブボタン ×4 | `click` | `() => setTab(t.id)` | パネルを切り替える | **なし**（実行中でも切替可能） |
| タブボタン ×4 | `keydown` | `onKeyDown(event, index)` | 左右/上下矢印で移動、Home/End で端へ。フォーカスも運ぶ | **なし** |

> 📝 **実行中でもタブを切り替えられる。** `disabled` は付けていない。切り替えると
> 購読は切れるがサーバ側の処理は継続するため、UI が固まることはない。

### 5.2 操作フロー図

```mermaid
flowchart TB
    Start(["起動（前に開いていたタブ。<br>未記録なら基本版）"]) --> Show["選択中のパネルを描画"]
    Show --> Tab{"タブを押した？"}
    Tab -->|"いいえ"| Show
    Tab -->|"はい"| Same{"同じタブ？"}
    Same -->|"はい"| Show
    Same -->|"いいえ"| Swap["旧パネルをアンマウント<br>→ SSE 解放"]
    Swap --> New["新パネルをマウント<br>（状態は初期化される）"]
    New --> Show
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class Start,Show,Tab,Same,Swap,New default
```

---

## 6. 型定義とバックエンド対応

| TS 型 | 定義場所 | 対応する Python | 備考 |
|---|---|---|---|
| `Tab` | 本ファイル（ローカル） | — | UI 内部のみ。バックエンドに対応物なし |
| `SupportVariant` | `components/SupportPanel.tsx` | — | 同上 |
| `ModelInfo` | `types.ts` | `backend/app/schemas.py::ModelInfo` | `GET /api/model` の戻り値 |
| `ModelChoice` | `types.ts` | `backend/app/schemas.py::ModelChoice` | `GET /api/models` の要素 |
| `HeaderModels` | `state/headerModel.ts` | — | タブごとのモデル選択（UI 内部のみ） |

ジョブ系 API は各パネルが呼ぶ。`App.tsx` が直接呼ぶのは `GET /api/model` / `GET /api/models` だけである。

---

## 7. スタイル・アクセシビリティ

| 項目 | 内容 |
|---|---|
| スタイル方式 | プレーン CSS（`src/styles.css`）。CSS-in-JS・Tailwind は不使用 |
| 主要クラス | `.app`, `.tabs`, `.tab`, `.tab.active`, `.tab-sub`, `.model-badge`, `.model-badge-select` |
| ダークモード | 未対応 |

### アクセシビリティ・チェック

| 観点 | 状態 | 補足 |
|---|:--:|---|
| タブに `role="tablist"` / `role="tab"` があるか | ✅ | `nav.tabs` に `role="tablist"`、各ボタンに `role="tab"` |
| 選択状態が支援技術へ伝わるか | ✅ | `aria-selected={t.id === tab}` |
| キーボードで切り替えられるか | ✅ | `<button>` 要素なので Enter / Space で操作可能。加えて左右/上下矢印で移動、Home/End で端へ（WAI-ARIA の tablist パターン）。移動先計算は `state/tabKeys.ts` の純関数 |
| 選択中タブだけが Tab キーの到達点か | ✅ | roving tabindex（選択中 `0` / それ以外 `-1`）。タブ群を素通りして本文へ行ける |
| `tabpanel` が関連付けられているか | ✅ | `aria-controls` / `role="tabpanel"` / `aria-labelledby` |
| 矢印キーでのタブ移動（WAI-ARIA 準拠） | ❌ | 未実装。左右キーでの移動には対応していない |
| `role="tabpanel"` と `aria-controls` の対応付け | ❌ | パネル側に `tabpanel` を付けていない |
| 状態表示が色のみに依存していないか | ✅ | アクティブタブは `.active` の枠線＋説明文で区別 |

---

## 8. テスト

| テストファイル | 対象 | 実行 |
|---|---|---|
| `src/state/tabKeys.test.ts` | タブの矢印キー移動（`handleTabKeyDown`） | `npm test`（12 件） |
| `src/state/tabMemory.test.ts` | 開いていたタブの記憶（再読み込み・無くなったタブ名） | `npm test`（5 件） |
| `src/state/modelLabel.test.ts` | 見出し文字列と単価つきラベル（`modelOptionLabel`。ヘッダーの選択肢が使う） | `npm test`（5 件） |
| `src/state/headerModel.test.ts` | ヘッダーのモデルセレクタ（タブごとのスロット・表示値・選択肢・論理層の注記） | `npm test`（16 件） |

**`App.tsx` 自体のレンダリングテストは未整備。** `@testing-library/react` を導入していないため、
JSX のレンダリングテストは持たない。ガードは以下 2 つ。

| 手段 | 何を守るか |
|---|---|
| `tsc --noEmit`（`npm run lint`） | `variant` / `Tab` の型不整合 |
| 目視確認 | タブ切替時の SSE 解放・状態の作り直し |

> ⚠️ **`key={tab}` の欠落は型検査で捕まらない。** 消しても `tsc` は通り、
> vitest も落ちない。変更する場合は実際にタブを往復して、前のタブの
> タイムラインが残らないことを確認すること。

---

## 9. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-08-01 | 初版作成。3 タブ化（基本版 / GRACE-Support / GRACE-Review）後の実装に基づく。`key={tab}` が必要な理由と、それが型検査では守られない点を明記 |
| 1.1 | 2026-08-05 | 4 タブ目「データ管理」（`DataPanel`）を追加。前 3 つ（使う）と最後（準備する）の区分を明記 |
| 1.2 | 2026-08-05 | タブの矢印キー移動・roving tabindex・`role="tabpanel"` を追加 |
| 1.3 | 2026-09-16 | **ヘッダーに既定の利用モデル名を表示**（`GET /api/model` → `state/modelLabel.ts::formatModelLabel`）。論理層（`heavy_model`）だけ別モデルのときは併記する。取得失敗時は何も出さない（画面は壊さない） |
| 1.4 | 2026-09-23 | **モデルの選択をヘッダーへ移した**（基本版 / Support / Review）。「利用モデル名：」の表示をセレクタに置き換え、選択をタブごとに `headerModels` で持って `SupportPanel` / `ReviewPanel` へ `model` prop で渡す。判断は `state/headerModel.ts`（純関数・vitest 13 件）。データ管理タブは従来どおり既定値の表示のみ |
| 1.5 | 2026-09-23 | **データ管理タブもヘッダーでモデルを選ぶ**ようにした。工程ごとに「① チャンキング」「② Q/A 作成」の 2 つを並べ（既定は `chunking_model` / `qa_model`）、`DataPanel` へ `chunkingModel` / `qaModel` prop で渡す。並べる内容は `headerSlots()` が決める（vitest 16 件） |
| 1.6 | 2026-09-24 | `a_react_page_md_format.md` v1.1 に追随（2026-09-24）。概要に「各責務対応のモジュール」（主な責務と 1:1）を追加し、`## 1.` を「アーキテクチャ構成図」として **1.1 システム全体での位置づけ（3 層）** と 1.2 コンポーネントツリー図の 2 枚構成にした。Mermaid の `classDef subgraphStyle` の欠落を補った |
| 1.7 | 2026-09-26 | Embedding を `gemini-embedding-2` へ変更し、モデル名の定義を `config.py::ModelConfig.EMBEDDING_MODEL` の 1 箇所へ集約（2026-09-26）。`DataPanel` に `embeddingLabel` を渡すようにした。§4.2 のコード例が実装（モデル prop 追加後）より古かったので実装に合わせた |
| 1.8 | 2026-10-12 | テスト件数を 2026-10-12 の `npx vitest run` の実測へ更新（`modelLabel` 2 → 5） |
| 1.9 | 2026-12-23 | 開いていたタブを覚え、ページの再読み込みのあとに同じタブから始めるようにした（`state/tabMemory.ts`） |
