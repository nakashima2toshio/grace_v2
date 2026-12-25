# README_frontend.md - frontend/ 責務・構成・モジュール構造

**Version 3.18** | 最終更新: 2026-12-26

`frontend/`（Vite + React 18 + TypeScript）の**入口文書**である。
前半（§1〜§7）で frontend の責務・構成・モジュール構造・データの流れを説明し、
後半（§8〜§13）で文書一覧・実装カバレッジ・テスト件数などの**棚卸し**を持つ。

> **新しいコンポーネント / `state/` モジュールを足したら、同じコミットで本書の表にも行を足すこと**
> （索引が無かった頃、コンポーネント 4 件の文書欠落が長期間検知されずに残っていた）。

> **関連**: 形式仕様は [`.claude/skills/grace-agent-docs/a_react_page_md_format.md`](../../.claude/skills/grace-agent-docs/a_react_page_md_format.md) ／
> 純関数規約は CLAUDE.md §6 ／ 姉妹リポジトリ（grace_v2_local）との乖離は CLAUDE.md §5 ／
> [`grace/docs/README_grace.md`](../../grace/docs/README_grace.md) ／ [`README_backend_app.md`](../../backend/app/docs/README_backend_app.md) ／
> 全体の改修計画は当時の `docs/doc_modernization_todo.md`（完了したので 2026-10-13 に削除。git 履歴に残る）

---

## 目次

- [概要](#概要)
  - [主な責務](#主な責務)
  - [各責務対応のモジュール](#各責務対応のモジュール)
  - [アーキテクチャ構成図](#アーキテクチャ構成図)
- [1. frontend の責務](#1-frontend-の責務)
- [2. 技術スタックとビルド構成](#2-技術スタックとビルド構成)
- [3. ディレクトリ構成](#3-ディレクトリ構成)
- [4. レイヤー構造と依存の向き](#4-レイヤー構造と依存の向き)
- [5. 画面構成（コンポーネントツリー）](#5-画面構成コンポーネントツリー)
- [6. バックエンドとの通信](#6-バックエンドとの通信)
- [7. 状態管理の設計方針](#7-状態管理の設計方針)
- [8. 文書一覧](#8-文書一覧)
- [9. 実装カバレッジ](#9-実装カバレッジ)
- [10. state/ 純関数の一覧](#10-state-純関数の一覧)
- [11. テスト件数（実測）](#11-テスト件数実測)
- [12. 検証手順](#12-検証手順)
- [13. 既知の問題・残タスク](#13-既知の問題残タスク)
- [14. 変更履歴](#14-変更履歴)

---

## 概要

`frontend/` は、利用者がエージェント（基本版 / GRACE-Support / GRACE-Review）とデータ準備を操作する Web 画面である。
**「見せて、選ばせて、返す」だけを受け持ち、判断や処理（LLM・RAG・判定）は backend に任せる**。
画面上で必要な判断は `state/` の純関数に出してテストし、backend との通信は `api/client.ts` に集める。

### 主な責務

- 問い合わせ・文書を送り、SSE で届くステップ進捗と最終結果（回答カード / 指摘一覧）を描画する
- backend の承認待ちに対し、承認 / 拒否や主質問の選択を利用者に求めて結果を返す（HITL の窓口）
- データ準備（チャンキング → Q/A 作成 → Qdrant 登録 → コレクション管理）を画面から実行する
- 実行条件（モデル・業界プロファイル / ルールセット・各トグル）を選ばせ、送信内容を組み立てる
- backend との通信（ジョブ投入・SSE の購読と張り直し・承認・メタ取得）を 1 か所に集める
- キーボード操作・読み上げ・IME 変換中の送信抑止など、アクセシビリティを担保する

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|------|--------------|------|
| 1 | 進捗と結果の描画 | `components/SupportPanel.tsx` / `ReviewPanel.tsx` | 進捗は `StepTimeline` / `ReviewTimeline`、結果は `AnswerCard` / `DocumentView`・`FindingList`。ジョブ状態の遷移は `state/jobReducer.ts` / `reviewReducer.ts` |
| 2 | HITL の窓口 | `components/ConfirmModal.tsx` / `QuestionSelectModal.tsx` | どちらを出すかは `state/interventionKind.ts`。モーダル内の Tab 移動は `state/focusTrap.ts` |
| 3 | データ準備の操作 | `components/DataPanel.tsx` / `DataJobPanel.tsx` / `CollectionPanel.tsx` | ジョブ状態は `state/dataReducer.ts`、送信内容は `state/dataParams.ts` |
| 4 | 実行条件の選択と送信内容 | `App.tsx`（ヘッダー・タブ）＋ `state/headerModel.ts` / `queryParams.ts` | モデルの選択肢のラベルは `state/modelLabel.ts`、タブ切替時の入力退避は `state/formMemory.ts` |
| 5 | backend との通信 | `api/client.ts` | SSE の無音検知と張り直し時の読み飛ばしは `state/streamWatch.ts`。型は `types.ts`（`backend/app/schemas.py` と対） |
| 6 | アクセシビリティ | `state/tabKeys.ts` / `submitKey.ts` / `selectionKeys.ts` / `timelineAnnounce.ts` | タブの矢印キー移動・Ctrl+Enter 送信（IME 変換中は送らない）・指摘の選択キー・進捗の読み上げ文 |

### アーキテクチャ構成図

```mermaid
flowchart TB
    subgraph CALLER["呼び出し側"]
        USER["利用者（ブラウザ :5173）"]
    end
    subgraph FE["frontend/"]
        APP["App.tsx<br>ヘッダー・4 タブ"]
        COMP["components/<br>パネル・フォーム・タイムライン・モーダル"]
        STATE["state/<br>判断の純関数・reducer"]
        CLIENT["api/client.ts<br>fetch・EventSource"]
    end
    subgraph EXT["外部"]
        PROXY["Vite proxy<br>/api → 127.0.0.1:8000"]
        BE["backend/app（FastAPI :8000）<br>ジョブ受付・SSE 配信・承認"]
    end
    USER --> APP
    APP --> COMP
    COMP --> STATE
    COMP --> CLIENT
    CLIENT --> PROXY
    PROXY --> BE
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class USER,APP,COMP,STATE,CLIENT,PROXY,BE default
style CALLER fill:#1a1a1a,stroke:#fff,color:#fff
style FE fill:#1a1a1a,stroke:#fff,color:#fff
style EXT fill:#1a1a1a,stroke:#fff,color:#fff
```

各層の詳しい説明は §1（責務とやらないこと）・§4（レイヤー構造と依存の向き）・§6（通信）にある。

---

## 1. frontend の責務

`frontend/` は**「画面と操作」だけを受け持ち、判断や処理は一切しない**。
`backend/` は**「ジョブの受付・実行・進捗の配信」**を受け持つ。ただし `backend/` 自体も薄い Web 層で、
エージェントの中身の多くはリポジトリ直下の `grace/` などにある（2026-09-27 時点のコードから整理）。

**全体像**

```
ブラウザ ─ frontend/（Vite + React 18 + TypeScript, :5173）
             │  /api/* は Vite の proxy で :8000 へ転送（vite.config.ts）
             ▼
          backend/app/（FastAPI, :8000）── Web の入口・ジョブ管理・SSE 配信
             │  関数呼び出し
             ▼
          grace/・agent_tools.py・support_actions.py・chunking/・qa_generation/ …
             │                     （エージェント基盤・RAG・アクション・データ準備）
             ▼
          Anthropic（LLM）/ Gemini（Embedding）/ Qdrant（ベクトル DB）
```

**frontend/ の役割（画面だけ）**

| 場所 | 役割 |
|---|---|
| `App.tsx` | 4 つのタブ（基本版 / GRACE-Support / GRACE-Review / データ管理）とヘッダーのモデル選択 |
| `components/` | 入力フォーム・ステップトレース・回答カード・指摘一覧・CONFIRM モーダルなどの表示 |
| `state/` | 画面上の判断を純関数に切り出した場所。送信内容の組み立て、送信キー、タブ切替時の入力退避など |
| `api/client.ts` | backend との通信はここに集約。起動と承認は `fetch` の POST、進捗は `EventSource`（SSE） |
| `types.ts` | backend の API スキーマに合わせた型 |

**持たないもの**: LLM の呼び出し、RAG、判定ロジック、API キー。キーはブラウザ側に一切置かない。

**1 回の問い合わせの流れ**（GRACE-Support の例。詳細は §6）

1. 画面で「送信」を押すと、`api/client.ts` が `POST /api/support/query` を送る。backend はすぐに `job_id` を返す（202）
2. 画面は `EventSource('/api/support/stream/{job_id}')` で購読を始める。backend は各ステップの開始・完了・ログを SSE で順に送り、ステップトレースが更新される
3. ⑥ Action で承認が必要になると、backend は承認待ちのイベントを送って止まる。画面は CONFIRM モーダルを出し、押されたボタンに応じて `POST /api/support/confirm/{job_id}` を送る
4. 完了のイベントで、回答カードが表示される

**分担のルール**（CLAUDE.md より）

- **判断を画面に書かない**: 画面側の判断ロジックは、テストできるように `frontend/src/state/` の純関数へ出す。コンポーネントに残すのは入力の保持と描画だけ（§7.1）
- **スキーマは両側で合わせる**: `backend/app/schemas.py` を変えたら `frontend/src/types.ts` も直す。直さないと frontend の CI ゲート（tsc）でマージが止まる
- **入口は Web API だけ**: エージェントを動かす入口は backend の Web API だけで、CLI は無い。データ準備の CLI（`chunking/`・`qa_qdrant/`）は現役

GRACE のローカル開発用 Web UI。**唯一のエージェント実行入口**である Web API
（`backend/app/`・FastAPI :8000）を画面から操作する（CLI 入口は 2026-09-19 に削除済み。CLAUDE.md §1）。

### 1.1 やること

| 責務 | 内容 |
|---|---|
| **エージェントの実行と可視化** | 問い合わせ / 文書を送り、SSE で届くステップ進捗をタイムラインとして逐次表示し、最終結果（回答カード / 指摘一覧）を描画する |
| **HITL（Human-In-The-Loop）の窓口** | バックエンドから届く承認待ち（`intervention`）に対し、承認 / 拒否（⑥ アクション・データ削除・`recreate`）や主質問の選択（0-(A)）を利用者に求め、結果を POST で返す |
| **データ準備の操作** | チャンキング → Q/A 作成 → Qdrant 登録 → コレクション管理を、CLI と同じ関数経由で画面から実行する |
| **実行条件の選択** | モデル（ヘッダー・**単価つき**）・業界プロファイル / ルールセット・Web フォールバック・アクション実行・dry-run・詳細ログを選ぶ |
| **アクセシビリティ** | tablist の矢印キー移動、モーダルのフォーカストラップ、指摘選択のキーボード操作、`aria-live` による進捗の読み上げ、banner 系への `role` 付与、IME 変換中は送信しない等 |

### 1.2 やらないこと（バックエンドの責務）

| やらないこと | 実際の持ち主 |
|---|---|
| LLM（Anthropic Claude）呼び出し・RAG 検索・根拠検証（groundedness）・ゲート判定 | `backend/app/core/support_agent.py` / `review_agent.py`、`grace/` |
| アクションの実行・安全側への倒し方（承認タイムアウト時は実行しない） | `support_actions.py`（`ActionBackend`）・`InterventionBridge` |
| 業界プロファイル / ルールセットの定義 | `backend/app/core/verticals.py` / `rulesets.py`（frontend は `GET` で取得して選ばせるだけ） |
| モデル名・単価・選択肢の決定 | `config.py::ModelConfig`（`SELECTABLE_MODELS` / `MODEL_PRICING` / Embedding は `EMBEDDING_MODEL`）。frontend は `GET /api/model` / `GET /api/models` が返した値をそのまま出す。**既定モデル名を frontend に書かない・モデル名を変換しない**（`state/modelLabel.ts` 冒頭・CLAUDE.md R1） |
| 永続化 | ジョブは backend が保存する（`backend/app/core/job_store.py`）。frontend は実行中ジョブの `job_id`・入力欄・開いていたタブを `sessionStorage` に置く（§7.4） |

> frontend は **「決める」のではなく「見せて、選ばせて、返す」** 層である。
> 判断が必要な箇所（送信ペイロードの組み立て・表示文言・キー操作）は
> すべて `state/` の純関数へ出してテスト可能にしている（§7.1）。

---

## 2. 技術スタックとビルド構成

| 項目 | 内容 |
|---|---|
| ランタイム依存 | **`react` / `react-dom` の 2 つだけ**（ルータ・状態管理ライブラリ・Markdown ライブラリ・CSS フレームワークは使わない） |
| 開発依存 | `typescript` 5.6 / `vite` 5.4 / `@vitejs/plugin-react` / `vitest` 2.1 / `@types/react*` |
| 型設定 | `tsconfig.json` — `strict` / `noUnusedLocals` / `noUnusedParameters` / `jsx: react-jsx` / `noEmit` |
| dev サーバ | `vite`（:5173）。**`/api` を `http://127.0.0.1:8000` へプロキシ**（SSE も同経路） |
| テスト | vitest。`environment: 'node'`・`include: ['src/**/*.test.ts']`（**`.test.tsx` は収集されない**・DOM なし） |
| スタイル | `src/styles.css`（1,348 行）1 枚のグローバル CSS |
| エントリ | `index.html`（`lang="ja"`）→ `src/main.tsx` → `<App />`（`React.StrictMode`） |

> ⚠️ **プロキシ先は `localhost` ではなく `127.0.0.1`。** Node 18+ は `localhost` を
> IPv6（`::1`）優先で解決し、IPv4 のみに bind する uvicorn へ繋がらず `/api/*` が全滅する
> （`vite.config.ts` のコメント参照）。

### npm scripts

| script | 実体 | 用途 |
|---|---|---|
| `dev` | `vite` | 開発サーバ（通常は `./run_dev.sh` から backend と同時起動） |
| `lint` | `tsc --noEmit` | 型検査（CI ゲート） |
| `test` | `vitest run` | 単体テスト（CI ゲート） |
| `build` | `tsc --noEmit && vite build` | 本番ビルド（CI ゲート） |
| `preview` | `vite preview` | ビルド結果の確認 |

---

## 3. ディレクトリ構成

```
frontend/
├── index.html                # <div id="root"> と main.tsx の読み込みだけ
├── package.json / tsconfig.json / vite.config.ts
├── docs/                     # 本書 + <Component>.md + state/・api/・markdown/ の純ロジック文書（§8）
└── src/
    ├── main.tsx              # ReactDOM.createRoot → <App/>（10 行）
    ├── App.tsx               # 4 タブの切替・ヘッダーのモデル選択（174 行）
    ├── types.ts              # API スキーマの型（backend/app/schemas.py と 1:1・437 行）
    ├── styles.css            # グローバル CSS（1,348 行）
    ├── api/
    │   └── client.ts         # fetch / EventSource を包む唯一の通信層（404 行）
    ├── components/           # 19 コンポーネント（.tsx）+ ReviewForm の例文テスト
    ├── state/                # 判断ロジックの純関数・reducer・ストア（23 モジュール）+ テスト
    └── markdown/
        └── parseMarkdown.ts  # 依存なしの Markdown → ブロック AST（250 行）+ テスト
```

| ディレクトリ | 置いてよいもの | 置いてはいけないもの |
|---|---|---|
| `api/` | HTTP / SSE の呼び出し、エラーの `Error` 化 | 画面の状態・判断 |
| `components/` | 入力の保持（`useState`）・副作用（`useEffect`）・描画 | **判断ロジック**（→ `state/`） |
| `state/` | 純関数・reducer・モジュールスコープのストア | JSX・React の型への直接依存（`useJobTiming.ts` のみ例外。§10） |
| `markdown/` | 回答本文の Markdown パーサ（純関数） | React 要素の生成（→ `components/Markdown.tsx`） |
| `types.ts` | バックエンドのスキーマ写し | frontend 独自の UI 状態型（→ 各 `state/*.ts`） |

---

## 4. レイヤー構造と依存の向き

依存は**上から下への一方向**である。`state/` と `markdown/` は React にも `api/` にも依存しないので、
node 環境の vitest からそのまま呼べる。

```mermaid
flowchart TB
    subgraph Entry["エントリ"]
        Main["main.tsx"]
        AppNode["App.tsx（タブ・ヘッダーのモデル選択）"]
    end
    subgraph Containers["コンテナ（状態・副作用・API を束ねる）"]
        Support["SupportPanel"]
        Review["ReviewPanel"]
        Data["DataPanel"]
        DataJob["DataJobPanel"]
        Collection["CollectionPanel"]
    end
    subgraph Presentational["入力・表示・モーダル"]
        Forms["QueryForm / ReviewForm"]
        Modals["ConfirmModal / QuestionSelectModal"]
        Views["AnswerCard / FindingList / DocumentView / Markdown"]
        Timelines["StepTimeline / ReviewTimeline / Timeline"]
        Misc["JobClock / MetaErrorBanner"]
    end
    subgraph Logic["判断ロジック（React 非依存）"]
        StateMod["state/ 純関数・reducer・ストア"]
        MdParse["markdown/parseMarkdown.ts"]
    end
    subgraph IO["通信・型"]
        Client["api/client.ts"]
        Types["types.ts"]
    end
    Backend["FastAPI :8000（/api/*）"]

    Main --> AppNode
    AppNode --> Support
    AppNode --> Review
    AppNode --> Data
    Data --> DataJob
    Data --> Collection
    Support --> Forms
    Review --> Forms
    Support --> Modals
    Review --> Modals
    DataJob --> Modals
    Collection --> Modals
    Support --> Views
    Review --> Views
    Support --> Timelines
    Review --> Timelines
    DataJob --> Timelines
    Collection --> Timelines
    Support --> Misc
    Review --> Misc
    Containers --> Client
    AppNode --> Client
    Containers --> StateMod
    Presentational --> StateMod
    Views --> MdParse
    Client --> Types
    StateMod --> Types
    Client -->|"fetch / EventSource（Vite プロキシ経由）"| Backend
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class Main,AppNode,Support,Review,Data,DataJob,Collection,Forms,Modals,Views,Timelines,Misc,StateMod,MdParse,Client,Types,Backend default
style Entry fill:#1a1a1a,stroke:#fff,color:#fff
style Containers fill:#1a1a1a,stroke:#fff,color:#fff
style Presentational fill:#1a1a1a,stroke:#fff,color:#fff
style Logic fill:#1a1a1a,stroke:#fff,color:#fff
style IO fill:#1a1a1a,stroke:#fff,color:#fff
```

| 層 | 実体 | `api/client.ts` を呼ぶか |
|---|---|:--:|
| エントリ | `main.tsx` / `App.tsx` | ✅（`fetchModelInfo` / `fetchModels` のみ） |
| コンテナ | `SupportPanel` / `ReviewPanel` / `DataJobPanel` / `CollectionPanel`（`DataPanel` はサブタブの枠のみ） | ✅ |
| 入力・表示・モーダル | 上記以外の 14 コンポーネント | ❌（props で受け取るだけ） |
| 判断ロジック | `state/*` / `markdown/parseMarkdown.ts` | ❌ |
| 通信・型 | `api/client.ts` / `types.ts` | — |

> **API を呼ぶのはコンテナと `App` だけ**である。表示コンポーネントに `fetch` を足さないこと
> （テストできない副作用が末端に散る）。

---

## 5. 画面構成（コンポーネントツリー）

### 5.1 タブ

`App.tsx` が 4 タブを**条件レンダリング（アンマウント方式）**で切り替える。

| タブ id | ラベル | 描画するコンテナ | 通信先 |
|---|---|---|---|
| `basic` | 基本版 | `SupportPanel variant="basic"`（業界プロファイルのセレクタを出さない・`vertical` は常に null） | `/api/support/*` |
| `support` | GRACE-Support | `SupportPanel variant="vertical"`（`gov` / `saas` / `ec` を選ぶ） | `/api/support/*` |
| `review` | GRACE-Review | `ReviewPanel` | `/api/review/*` |
| `data` | データ管理 | `DataPanel`（サブタブ ①〜④） | `/api/chunking` `/api/qa` `/api/qdrant` `/api/data` `/api/files` |

`basic` と `support` は**同じ `SupportPanel`** に `variant` と `key={tab}` を渡しているだけで、
別コンポーネントではない（`key` によりタブ切替で状態が混ざらない）。

### 5.2 ヘッダーのモデル選択

モデルは**ヘッダー（タイトル横）で選ぶ**（2026-09-23 にフォーム内セレクタ `ModelSelect` から移設・同日削除）。
選択は `App` の state にスロットごとに持つので、タブを切り替えても残る。

| タブ | スロット | 既定値の出どころ（`ModelInfo`） | パネルへの渡し方 |
|---|---|---|---|
| 基本版 / GRACE-Support / GRACE-Review | `basic` / `support` / `review`（1 つずつ） | `model` | `model` prop |
| データ管理 | `chunking` / `qa`（工程ごとに 2 つ） | `chunking_model` / `qa_model` | `chunkingModel` / `qaModel` prop |

- 空文字は「サーバーの既定値」を意味し、送信時に null 化される（`state/queryParams.ts` / `dataParams.ts`）。
- 選択肢は `GET /api/models`（= `config.py::ModelConfig.SELECTABLE_MODELS`）。ラベルは
  `state/modelLabel.ts::modelOptionLabel` が **入力 / 出力単価（$/1K tokens）つき**で組み立てる。
- エージェントのタブでは、論理層だけ別モデル（`llm.heavy_model`）へ寄せているとき
  `（論理層: …）` の注記を出す（`state/headerModel.ts::heavyModelNote`）。
- 並べ方・表示値・選択肢の組み立ては `state/headerModel.ts`。

> ⚠️ `modelLabel.ts` / `headerModel.ts` は **grace_v2_local の同名ファイルとは中身が別物**
> （あちらは Ollama の `supports_tool_calls` / `notes` を畳み込み、データ管理タブの既定値に
> `ModelInfo.model` を使う）。コピーで行き来させないこと（CLAUDE.md §5）。

### 5.3 ツリー

```
App
├── header: モデルセレクタ（スロット 1〜2 個・単価つき）＋ tablist
└── tabpanel
    ├── SupportPanel（basic / vertical）
    │   ├── MetaErrorBanner        業界プロファイル取得失敗
    │   ├── QueryForm              問い合わせ・オプション
    │   ├── JobClock（開始行）
    │   ├── StepTimeline → Timeline
    │   ├── AnswerCard → Markdown, JobClock（完了行）
    │   ├── ConfirmModal           ⑥ アクションの HITL 承認
    │   └── QuestionSelectModal    0-(A) 主質問の選択
    ├── ReviewPanel
    │   ├── MetaErrorBanner        ルールセット取得失敗
    │   ├── ReviewForm             文書 textarea・ルールセット・オプション
    │   ├── JobClock
    │   ├── ReviewTimeline → Timeline
    │   ├── DocumentView ⇄ FindingList   原文ハイライトと指摘カード（左右 2 ペイン・クリック / Enter / Space で相互ジャンプ）
    │   └── ConfirmModal           ⑦ アクションの HITL 承認
    └── DataPanel（サブタブ）
        ├── ① チャンキング   DataJobPanel variant=chunking
        ├── ② Q/A 作成      DataJobPanel variant=qa
        ├── ③ Qdrant 登録   DataJobPanel variant=register（recreate 時に ConfirmModal）
        │                     └── Timeline, JobClock, ConfirmModal
        └── ④ コレクション管理 CollectionPanel（削除は ConfirmModal を通すジョブ）
                              └── Timeline, JobClock, ConfirmModal
```

### 5.4 共用部品

| 部品 | 使う側 | 共用の理由 |
|---|---|---|
| `ConfirmModal` | Support / Review / DataJob / Collection の 4 か所 | HITL 承認の UI は 1 つに揃える（承認なしに不可逆操作をさせない）。フォーカストラップもここ 1 か所で全画面に効く |
| `Timeline` | `StepTimeline` / `ReviewTimeline` / `DataJobPanel` / `CollectionPanel` | マークアップと `aria-live` は共通、ステップ ID 集合とバッジは呼び出し側が渡す |
| `JobClock` | 4 つのコンテナ・`AnswerCard` | 開始 / 完了時刻と所要時間を同じ書式で出す |
| `MetaErrorBanner` | Support / Review | メタ取得失敗を無言で握りつぶさない |
| `state/formMemory.ts` | `QueryForm` / `ReviewForm` | アンマウント・再読み込みで入力が消えないよう退避 |
| `state/tabMemory.ts` | `App` / `DataPanel` | 再読み込みのあとに、開いていたタブから始める |
| `state/submitKey.ts` | `QueryForm` / `ReviewForm` | Ctrl+Enter / ⌘+Enter 送信・IME 変換中は送らない |
| `state/selectionKeys.ts` | `DocumentView` / `FindingList` | 指摘の選択を Enter / Space でも行い、トグル規則を 1 か所にそろえる |

---

## 6. バックエンドとの通信

### 6.1 通信方式

`api/client.ts` が**唯一の通信層**である。すべてのジョブは同じ 3 段で動く。

1. **POST でジョブ起動** → `job_id` を受け取る
2. **SSE（`EventSource`）で進捗を購読** — `subscribeStream(jobId, onEvent, onError, kind)` を 3 種（`support` / `review` / `data`）で共用
3. **承認待ちが来たら POST で応答**（`confirm*`）

SSE の 1 イベントは `types.ts::SupportEvent`（`type: 'step' | 'log' | 'intervention' | 'result' | 'error' | 'done'`）で、
**3 種のジョブで形式が同一**。`done` を受けると購読を閉じる。

**接続が切れても、黙って止まっても張り直す**（2026-10-08 から）。`onerror` が来たとき、または
keepalive（15 秒ごとの名前付きイベント `keepalive`）も含めて 60 秒何も届かないとき、
`EventSource` を閉じて張り直す。バックエンドは先頭からリプレイするので、渡し済みの `seq` 以下は
読み飛ばし、各パネルの reducer に同じイベントは二度届かない（判断は `state/streamWatch.ts`）。
何も受け取れないまま 5 回失敗したときだけ「バックエンドの起動を確認してください」というエラーを出す。
きっかけは姉妹リポジトリ grace_v2_local で、チャンク化の Step 2 が 38 分ログを出さない間に配信が
**エラーなしで**止まり、処理は終わっているのに画面だけ途中で固まったこと（同じ作りなのでこちらにも移植）。
HTTP エラーは `requireOk()` が `API エラー (status): body` の `Error` に変換する。

```mermaid
%%{ init: { "theme": "base", "themeVariables": {
  "background": "#000000", "mainBkg": "#000000",
  "textColor": "#ffffff", "lineColor": "#ffffff",
  "actorBkg": "#000000", "actorTextColor": "#ffffff",
  "actorLineColor": "#ffffff", "noteBkgColor": "#000000",
  "noteTextColor": "#ffffff", "noteBorderColor": "#ffffff" } } }%%
sequenceDiagram
    participant U as "利用者"
    participant P as "コンテナ（SupportPanel 等）"
    participant R as "reducer（state/）"
    participant C as "api/client.ts"
    participant B as "FastAPI :8000"
    U->>P: 送信
    P->>C: startQuery(params)
    C->>B: POST /api/support/query
    B-->>C: job_id
    P->>C: subscribeStream(job_id)
    C->>B: GET /api/support/stream/job_id（SSE）
    loop ステップごと
        B-->>C: step / log イベント
        C-->>P: onEvent
        P->>R: dispatch → タイムライン更新
    end
    B-->>C: intervention イベント
    P->>U: ConfirmModal / QuestionSelectModal
    U->>P: 承認 / 拒否 / 選択
    P->>C: confirmIntervention(job_id, …)
    C->>B: POST /api/support/confirm/job_id
    B-->>C: result → done
    C-->>P: onEvent（done で購読を閉じる）
    P->>R: dispatch → 結果カード描画
```

### 6.2 エンドポイント一覧（`api/client.ts` の関数）

| 分類 | 関数 | メソッド・パス |
|---|---|---|
| Support | `startQuery` / `confirmIntervention` | `POST /api/support/query` / `POST /api/support/confirm/{job_id}` |
| Review | `startReview` / `confirmReviewIntervention` | `POST /api/review/submit` / `POST /api/review/confirm/{job_id}` |
| SSE（共用） | `subscribeStream` | `GET /api/{support\|review\|data}/stream/{job_id}` |
| メタ情報 | `fetchVerticals` / `fetchRuleSets` | `GET /api/verticals` / `GET /api/rulesets` |
| モデル | `fetchModelInfo` / `fetchModels` | `GET /api/model` / `GET /api/models` |
| Qdrant 参照 | `fetchQdrantHealth` / `fetchCollections` / `fetchCollectionDetail` / `fetchCollectionPoints` | `GET /api/qdrant/health` / `…/collections` / `…/collections/{name}` / `…/collections/{name}/points?limit=` |
| 入力ファイル | `fetchInputFiles` | `GET /api/files?dir=` |
| データ準備ジョブ | `startChunking` / `startQaGeneration` / `startRegister` / `startDelete` | `POST /api/chunking/run` / `POST /api/qa/generate` / `POST /api/qdrant/register` / `POST /api/qdrant/delete` |
| データ準備（共通） | `confirmDataIntervention` / `fetchDataJobStatus` | `POST /api/data/confirm/{job_id}` / `GET /api/data/result/{job_id}` |
| つなぎ直しの存在確認（Support / Review） | `fetchJobStatus` | `GET /api/{support\|review}/result/{job_id}` |

> ⚠️ **バックエンドの API スキーマを変えたら `src/types.ts` も必ず追随させる。**
> Python 側が全部緑でも型エラー 1 個でマージは止まる（CLAUDE.md §4）。
> スキーマの正は [`backend/app/docs/schemas.md`](../../backend/app/docs/schemas.md)。

### 6.3 取得失敗時の方針

| 取得対象 | 失敗時 | 理由 |
|---|---|---|
| モデル情報・選択肢（`App`） | **握りつぶす**。既定モデルだけの選択肢に縮退 | サーバーは設定どおりのモデルで走るので機能は失われない |
| 業界プロファイル / ルールセット | **`MetaErrorBanner` で理由と再読み込みボタンを出す**（`state/metaFetch.ts`） | 空のセレクタだけでは「壊れている」としか見えないため |
| ジョブの起動 | パネルのエラーバナー（`role` 付き） | 利用者が再実行を判断できるように |
| SSE 切断・無音 | **自動で張り直す**（リプレイ分は `seq` で読み飛ばす）。5 回続けて失敗したらエラーバナー | ジョブはバックエンドで走り続けているので、表示だけを取り戻せばよい |

---

## 7. 状態管理の設計方針

### 7.1 判断は `state/` の純関数へ（CLAUDE.md §6）

vitest は node 環境で `.test.ts` しか収集せず、`@testing-library/react` も未導入なので
**コンポーネントのレンダリングテストは書けない**。そのため:

- コンポーネントに残すのは**入力の保持と描画だけ**
- 「どう判断するか」（ペイロード組み立て・表示文言・キー判定・状態遷移）は `state/` の純関数へ出す
- React の型（`KeyboardEvent` 等）に直接依存させず、必要なフィールドだけのインターフェースを受ける

### 7.2 ジョブ状態は reducer 1 本ずつ

| reducer | 使うコンテナ | ステップ ID |
|---|---|---|
| `jobReducer.ts` | `SupportPanel` | 固定 9 個（`analyze` / `profile` / `plan` / `execute` / `confidence` / `gate` / `web` / `no_info` / `action`） |
| `reviewReducer.ts` | `ReviewPanel` | 固定（`REVIEW_STEP_IDS`・backend の `review_agent.py` と 1:1） |
| `dataReducer.ts` | `DataJobPanel` / `CollectionPanel` | **ジョブ種別で変わる**（`stepIdsFor(kind)` — chunking / qa / register / delete） |

3 つとも「SSE イベント列 → ステップ状態・承認待ち・最終結果」を畳み込む**同じ形**だが、
result の型が違うため**無理にジェネリック化しない**方針である（`reviewReducer.ts` 冒頭）。

### 7.3 タブはアンマウント方式 — 失うものと、その補い方

離れたタブの `EventSource` を `useEffect` のクリーンアップで確実に閉じるため、タブ（とデータ管理のサブタブ）は
**アンマウントで切り替える**。副作用として失われる状態は、コンポーネントより長生きする
**モジュールスコープのストア**で補っている。

| 失われるもの | 補うモジュール | 保持するもの |
|---|---|---|
| 開いていたサブタブ（データ管理） | `state/tabMemory.ts` | `DataPanel` の `sub` |
| フォームの入力（`useState`） | `state/formMemory.ts` | `QueryForm` / `ReviewForm` の入力（**モデルは含まない** — ヘッダー側が持つ） |
| 実行中ジョブの `job_id` | `state/activeJobs.ts` | GRACE-Support（基本版・業界版）・GRACE-Review・データ準備ジョブの `job_id`（Review は文書も）。再マウント・再読み込みのときに SSE を購読し直し、承認待ちを見失わない |
| モデルの選択 | `App` の state（`headerModel.ts`） | スロットごとの選択。`App` はアンマウントされない |

### 7.4 ブラウザストレージ

`state/browserStorage.ts` を通して、**`sessionStorage`**（ブラウザのタブごと。再読み込みでは残り、タブを閉じると消える）に置く。
`localStorage` は使わない。新しいブラウザのタブは、いつも「基本版」と空の入力欄から始まる。

| モジュール | キー | 置くもの | 置かないもの |
|---|---|---|---|
| `activeJobs`（2026-12-21〜） | `grace.activeJob.<種別>` | `job_id`（Review は文書と題名も）。backend がジョブを保存するので（[`job_store.md`](../../backend/app/core/docs/job_store.md)）、再起動のあとも引ける | — |
| `formMemory`（2026-12-23〜） | `grace.form.<basic / vertical / review>` | 入力欄とチェックの内容 | **注文番号・メールアドレス**（個人情報。メモリだけ） |
| `tabMemory`（2026-12-23〜） | `grace.tab.<main / data>` | 開いていたタブ・サブタブ | — |

`activeJobs` と `formMemory` は、書けないときはメモリだけで覚える。ヘッダーのモデルの選択と、データ管理の入力欄は置かない（再読み込みで既定に戻る）。

### 7.5 所要時間

`state/useJobTiming.ts` は**例外的なフック**（`Date.now()` の取得と決着検知のみ）で、
整形・比較・サーバ権威タイムスタンプの採否は `state/elapsed.ts` の純関数が受け持つ。
開始時刻を知らない経路（タブを離れて戻った再購読）では所要時間を**推測で出さない**。

---

## 8. 文書一覧

**版は各文書冒頭の `Version`、実装行数は `wc -l` の実測値（2026-10-12）。**

### 8.1 コンテナコンポーネント（状態・副作用・API を束ねる）

| 文書 | 対象 | 実装行数 | 版 | 重要度 |
|---|---|---:|---|:--:|
| `App.md` | `App.tsx` — タブ切替・パネルの振り分け・ヘッダーのモデル選択 | 179 | 1.9 | ★★ |
| `SupportPanel.md` | `components/SupportPanel.tsx` — 基本版 / GRACE-Support 共用 | 230 | 1.11 | ★★★ |
| `ReviewPanel.md` | `components/ReviewPanel.tsx` — GRACE-Review 本体 | 274 | 1.14 | ★★★ |
| `DataPanel.md` | `components/DataPanel.tsx` — データ管理タブの枠（サブタブ） | 116 | 1.7 | ★★ |
| `DataJobPanel.md` | `components/DataJobPanel.tsx` — チャンキング / Q/A 作成 / 登録ジョブ | 741 | 1.14 | ★★★ |
| `CollectionPanel.md` | `components/CollectionPanel.tsx` — コレクション管理 | 415 | 1.7 | ★★ |

### 8.2 入力・モーダル

| 文書 | 対象 | 実装行数 | 版 | 重要度 |
|---|---|---:|---|:--:|
| `QueryForm.md` | `components/QueryForm.tsx` | 272 | 1.10 | ★★★ |
| `ReviewForm.md` | `components/ReviewForm.tsx` | 279 | 1.12 | ★★ |
| `ConfirmModal.md` | `components/ConfirmModal.tsx` — HITL アクション承認 | 142 | 1.4 | ★★ |
| `QuestionSelectModal.md` | `components/QuestionSelectModal.tsx` — 0-(A) 主質問の選択 | 76 | 1.4 | ★★ |

### 8.3 表示コンポーネント

| 文書 | 対象 | 実装行数 | 版 | 重要度 |
|---|---|---:|---|:--:|
| `AnswerCard.md` | `components/AnswerCard.tsx` | 241 | 1.6 | ★★★ |
| `FindingList.md` | `components/FindingList.tsx` | 141 | 1.5 | ★★ |
| `Markdown.md` | `components/Markdown.tsx`（`markdown/parseMarkdown.ts`） | 114 | 1.3 | ★★ |
| `Timeline.md` | `components/Timeline.tsx` | 77 | 1.2 | ★★ |
| `StepTimeline.md` | `components/StepTimeline.tsx` | 45 | 1.3 | ★★ |
| `ReviewTimeline.md` | `components/ReviewTimeline.tsx` | 64 | 1.3 | ★ |
| `DocumentView.md` | `components/DocumentView.tsx` | 62 | 1.6 | ★ |
| `JobClock.md` | `components/JobClock.tsx` — 開始行 / 完了行 | 47 | 1.1 | ★ |
| `MetaErrorBanner.md` | `components/MetaErrorBanner.tsx` — メタ取得失敗の表示 | 24 | 1.1 | ★ |

### 8.4 横断文書

| 文書 | 内容 | 版 | 備考 |
|---|---|---|---|
| `README_frontend.md` | 本書（責務・構成・モジュール構造・棚卸し） | 冒頭の Version | — |
| `review_ui.md` | GRACE-Review 画面全体の設計を俯瞰する**横断文書** | 1.13 | 対応する `.tsx` は無い。個別仕様は各 `<Component>.md` が正 |

### 8.5 純ロジック（`state/` ・ `api/` ・ `markdown/`）

`a_react_page_md_format.md` §2.4 の軽量構成（エクスポート一覧・判断の規則・テスト）で書く。**`src/` と同じ階層に置き、`.ts` と 1 対 1**。
2026-10-12 に新設した。各文書の §3.1 の使用例は esbuild で束ねて node で実行し、出力が文書と一致することを確かめてある
（`useJobTiming` だけはフックなので型検査のみ。§12）。一覧と行数は §10。

| 文書 | 対象 | 版 |
|---|---|---|
| [`state/*.md`](state/)（25 本） | `src/state/*.ts`（§10 の全モジュール） | 1.0〜1.2（各文書の冒頭） |
| [`api/client.md`](api/client.md) | `src/api/client.ts` — backend との通信の全関数・SSE の張り直し | 1.2 |
| [`markdown/parseMarkdown.md`](markdown/parseMarkdown.md) | `src/markdown/parseMarkdown.ts` — 回答本文の Markdown パーサ（描画は `Markdown.md`） | 1.0 |

---

## 9. 実装カバレッジ

`frontend/src/components/*.tsx` は **19 件**、`App.tsx` を加えて **20 件**。
対応する `<Component>.md` も **20 件**で、**欠落は無い**。

`state/*.ts`（25）・`api/client.ts`・`markdown/parseMarkdown.ts` も、それぞれ `docs/` の同じ階層に文書がある（§8.5。2026-10-12〜）。

> 📌 `main.tsx`（10 行）・`types.ts`（437 行）・`styles.css`（1,348 行）には個別文書が無い（**意図的に持たない**）。
> `main.tsx` は `<App />` を描画するだけ、`types.ts` はバックエンドのスキーマと 1:1 で `backend/app/docs/schemas.md` が正、
> `styles.css` は各コンポーネント文書の「スタイル」節が使うクラスを挙げている。

> ⚠️ コンポーネントを足した・消したら、同じコミットで `<Component>.md` と本書 §5・§8・§9 を更新すること。
> （実例: `ReviewPanel` / `ReviewForm` / `JobClock` / `MetaErrorBanner` の 4 件は 2026-09-12 まで文書が無かった。
> `ModelSelect.tsx` は 2026-09-23 に文書ごと削除した。）
>
> 📌 **「日付が古い ＝ 内容も古い」とは限らない**（2026-09-12 の突き合わせで、ヘッダー日付だけ遅れていた 6 件は
> 本文が実装と一致していた。逆に `SupportPanel.md` v1.2 は変更履歴だけ新しく本文が古かった）。
> **日付ではなく本文を実装と突き合わせて判断すること。**

---

## 10. state/ 純関数の一覧

`state/` は 25 モジュール（テストを除く）。役割で分類する。各モジュールの文書は `state/<モジュール名>.md`（§8.5）。

| 分類 | モジュール | 行数 | 切り出した判断 |
|---|---|---:|---|
| **reducer** | `jobReducer.ts` | 173 | Support ジョブの状態遷移 |
| | `reviewReducer.ts` | 191 | Review ジョブの状態遷移 |
| | `dataReducer.ts` | 225 | データ準備ジョブの状態遷移（ジョブ種別でステップ ID が変わる） |
| **送信ペイロード** | `queryParams.ts` | 128 | 送信ペイロードの組み立て・基本版の vertical 固定・モデル未選択の null 化 |
| | `dataParams.ts` | 200 | データ準備フォーム → API パラメータ（空欄・トリム・null 化・未選択モデルのキー省略） |
| **モデル選択** | `headerModel.ts` | 126 | ヘッダーのモデルセレクタ（タブごとのスロット・`chunking_model` / `qa_model` を既定に使う・論理層の注記） |
| | `modelLabel.ts` | 42 | 見出し文字列・**単価つき**選択肢のラベル・Embedding の表示（`embeddingLabel`） |
| **ストア** | `formMemory.ts` | 169 | タブ切替・再読み込み時の入力退避と復元（モデルは含まない。個人情報は `sessionStorage` に書かない） |
| | `tabMemory.ts` | 28 | 開いていたタブの記憶（無くなったタブ名なら既定へ） |
| | `browserStorage.ts` | 52 | `sessionStorage` への入口（例外を受け止める。上の 3 つが使う） |
| | `activeJobs.ts` | 118 | 実行中ジョブの `job_id` 保持（`sessionStorage`。再マウント・再読み込み時の再購読） |
| **表示用の派生値** | `citations.ts` | 76 | 出典文字列（`[社内]` / `[Web]`）の解析 |
| | `highlight.ts` | 133 | 原文を非該当テキストと指摘スパンへ分割（XSS 回避のためデータだけ作る）。重なりは選択中の指摘を優先。原文ペインの見出し（`documentViewHeading`） |
| | `staleResult.ts` | 28 | GRACE-Review の結果が入力欄の文書のものか（例文ボタンで差し替えて未実行なら古い） |
| | `elapsed.ts` | 179 | 所要時間の整形・サーバ権威タイムスタンプの採否 |
| | `documentLimit.ts` | 52 | 文字数上限の判定・表示文言・アナウンス文言 |
| | `metaFetch.ts` | 53 | メタ取得失敗 → 対処可能な文言 |
| | `timelineAnnounce.ts` | 43 | 支援技術へ読み上げる 1 行 |
| **通信の見張り** | `streamWatch.ts` | 59 | SSE が止まったか（60 秒無音）・リプレイ分の読み飛ばし（`seq`）・張り直しの待ち時間（`api/client.ts::subscribeStream` が使う） |
| | `interventionKind.ts` | 36 | 承認待ちが action（⑥）か question（0-(A)）か |
| **キー操作・a11y** | `submitKey.ts` | 49 | `QueryForm` / `ReviewForm` の送信キー（Ctrl+Enter / ⌘+Enter・IME 変換中は送信しない） |
| | `tabKeys.ts` | 49 | タブの矢印キー移動（roving tabindex） |
| | `selectionKeys.ts` | 63 | 指摘の選択キー（Enter / Space・IME 変換中は発火しない）と選択トグル |
| | `focusTrap.ts` | 62 | モーダル内の Tab 移動先（端で巻き戻す） |
| **フック（例外）** | `useJobTiming.ts` | 56 | **判断は持たず** `elapsed.ts` に委ねる。ここに分岐を足さない |

> `markdown/parseMarkdown.ts`（250 行）も同じ方針の純関数（`Markdown.md` が担当）。
>
> 📌 `focusTrap.ts` / `selectionKeys.ts` は 2026-09-24 に grace_v2_local から移植した。
> これで `frontend/src/` の**ファイル集合は両リポジトリで一致**したが、`modelLabel.ts` /
> `headerModel.ts` などは**中身が別物**なので、コピーで行き来させないこと（CLAUDE.md §5）。

---

## 11. テスト件数（実測）

**2026-12-26 に `cd frontend && npx vitest run` を実行した実測値（`highlight.test.ts` が 18 → 24 件）。記憶で書かないこと。**

```
Test Files  27 passed (27)
     Tests  374 passed (374)
```

| テストファイル | 件数 |
|---|---:|
| `state/dataParams.test.ts` | 35 |
| `state/queryParams.test.ts` | 27 |
| `state/dataReducer.test.ts` | 24 |
| `state/elapsed.test.ts` | 22 |
| `components/ReviewForm.examples.test.ts` | 17 |
| `state/serverTiming.test.ts` | 16 |
| `state/headerModel.test.ts` | 16 |
| `markdown/parseMarkdown.test.ts` | 16 |
| `state/reviewReducer.test.ts` | 13 |
| `state/formMemory.test.ts` | 19 |
| `state/highlight.test.ts` | 24 |
| `state/staleResult.test.ts` | 6 |
| `state/citations.test.ts` | 13 |
| `state/tabKeys.test.ts` | 12 |
| `state/focusTrap.test.ts` | 12 |
| `state/documentLimit.test.ts` | 10 |
| `state/metaFetch.test.ts` | 10 |
| `state/submitKey.test.ts` | 10 |
| `state/timelineAnnounce.test.ts` | 9 |
| `state/selectionKeys.test.ts` | 9 |
| `state/activeJobs.test.ts` | 16 |
| `state/streamWatch.test.ts` | 8 |
| `api/client.test.ts` | 9 |
| `state/jobReducer.test.ts` | 7 |
| `state/tabMemory.test.ts` | 5 |
| `state/interventionKind.test.ts` | 4 |
| `state/modelLabel.test.ts` | 5 |

> ⚠️ `serverTiming.test.ts` が検証するのは `elapsed.ts`（`state/serverTiming.ts` は**存在しない**）。
> ファイル名から実装を推測しないこと。
>
> 📌 テストの無い `state/` モジュールは `useJobTiming.ts`（フック・判断を持たない）と `browserStorage.ts`（使う側 3 つのテストが確かめる）のみ。

---

## 12. 検証手順

```bash
cd frontend
npm run lint     # tsc --noEmit
npm test         # vitest run
npm run build    # 本番ビルド
```

3 つとも CI の blocking ゲート（`frontend (tsc + vitest + build)`）に含まれる。

**純ロジック文書（§8.5）の使用例を確かめる**: 例の ` ```ts ` ブロックを文書と同じ階層に一時ファイルとして保存し
（`../../src/…` の import がそのまま解決する）、esbuild で束ねて node で実行する。出力が直後の ` ```text ` と一致すればよい。

```bash
cd frontend
# 例: docs/state/activeJobs.md §3.1 の ts ブロックを docs/state/_ex.ts に保存して
npx esbuild docs/state/_ex.ts --bundle --platform=node --format=esm --log-level=error | node --input-type=module
rm docs/state/_ex.ts
```
画面で確認するときは、リポジトリ直下で `./run_dev.sh`（backend :8000 + frontend :5173）を起動する。
`.env` の `ANTHROPIC_API_KEY`（LLM）/ `GOOGLE_API_KEY`（Embedding）と Qdrant の起動が前提（CLAUDE.md §2）。

---

## 13. 既知の問題・残タスク

| # | 内容 | 優先 |
|---|---|:--:|
| 1 | ~~ルート `README.md` のスクリーンショット残り 14 枚（`ANTHROPIC_API_KEY` と Qdrant のある環境が必要）~~ | ✅ **完了**（2026-09-26）。D-05〜D-08 を PR #210、残り 10 枚を PR #211 で撮影し、全 31 枚を掲載 |
| 2 | `ConfirmModal` の a11y ❌ 2 件（`Escape` で閉じない・閉じたあとのフォーカス復帰） | ⚠️ **判断のうえで未対応**（`ConfirmModal.md` §8）。実装漏れではない |
| 3 | **回答本文のリンクの `href` を検査していない。** `parseMarkdown` は `[x](javascript:…)` もそのまま `href` にし、`Markdown.tsx` も `<a href={node.href}>` にそのまま渡す。LLM の回答本文にこの形が出るとクリックで実行されうる（React 18.3.1 は警告を出すだけで描画する。2026-10-12 に `renderToString` で確認）。`Markdown.md` §4.4 は「回答本文は社内ナレッジと Web 検索結果に由来する」前提で許容としているが、Web 由来の文が本文に入る以上、`http:` / `https:` 以外を描画しない対策を検討したい | ⚠️ 許容として未対応（[`Markdown.md`](Markdown.md) §4.4・[`markdown/parseMarkdown.md`](markdown/parseMarkdown.md) §3.2） |
| 4 | ソースのコメントが古い: `state/dataReducer.ts` の「data は置換（Support / Review と同じ）」（Support / Review の reducer はマージ。[`state/dataReducer.md`](state/dataReducer.md) §3.4） | 低（文書側には正しい参照を書いた） |
| 5 | `CollectionPanel` は `useJobTiming` の `observe` を使っていない。削除ジョブを再購読したとき開始時刻が分からず所要時間が出ない（完了時刻だけ出る） | 低（[`state/useJobTiming.md`](state/useJobTiming.md) §1.1） |
| 6 | 3 つの reducer の `reset` アクションはどこからも dispatch されていない（`dataReducer` / `reviewReducer` はテストだけが使う） | 低（削除するかは判断待ち） |

>
> 📌 `.running-banner` に `role` を足さないのは**意図的**である。実行中であることは
> `Timeline` の `aria-live` が読み上げており、バナーにも付けると二重読み上げになる。

詳細と根拠は当時の `docs/doc_modernization_todo.md`（2026-10-13 に削除。git 履歴に残る）。

<details>
<summary>完了済み（2026-09-12〜24）</summary>

| 内容 | 完了 |
|---|---|
| `ReviewPanel` / `ReviewForm` / `JobClock` / `MetaErrorBanner` の文書欠落 | 2026-09-12 |
| `SupportPanel.md` §4.1 が修正前のコード（`.catch(() => setVerticals([]))`）を載せていた | 2026-09-12（v1.3） |
| `frontend/docs` に索引が無く欠落を検知できなかった（本書） | 2026-09-12 |
| `review_ui.md` の位置づけ（横断文書として明記） | 2026-09-12（v1.3） |
| ヘッダー日付が古い 6 件の Props 突き合わせ（差分なし） | 2026-09-12 |
| `ReviewForm` のアクセシビリティ（`.sr-only` ラベル・`aria-invalid`・ライブ領域） | 2026-09-12 |
| `ReviewPanel` の打ち切り警告・`CollectionPanel` の中止バナーに `role`（banner 系すべてに付与） | 2026-09-12 |
| 未使用になった `ModelSelect.tsx` / `ModelSelect.md` と `modelLabel.ts` の未使用関数を削除 | 2026-09-23 |
| `ConfirmModal` のフォーカストラップ（`state/focusTrap.ts`）・指摘選択のキーボード操作（`state/selectionKeys.ts`）・`ReviewForm` の Ctrl+Enter 送信（grace_v2_local から移植） | 2026-09-24 |
| 全コンポーネント文書を `a_react_page_md_format.md` v1.1 へ追随（概要の「各責務対応のモジュール」・`## 1.` の「1.1 システム全体での位置づけ（3 層）」） | 2026-09-24 |

</details>

---

## 14. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-09-12 | 初版作成。文書一覧・実装カバレッジ（欠落 4 件）・state 純関数 16 件・テスト件数（`npm test` の実測 18 ファイル / 266 件）を記載 |
| 1.1 | 2026-09-12 | 欠落 4 件（`ReviewPanel` / `ReviewForm` / `JobClock` / `MetaErrorBanner`）を新規作成して解消。ヘッダー日付が遅れていた 6 件を実装と突き合わせ、**差分が無いことを確認**。`review_ui.md` を横断文書として位置づけ直し。残タスクにアクセシビリティの 2 件を追加 |
| 1.2 | 2026-09-12 | **アクセシビリティ改善に追随。** `ReviewForm` v1.1（`.sr-only` ラベル・`aria-invalid`・ライブ領域）と `ReviewPanel` v1.1（`role="alert"`）を反映。`state/documentLimit.ts`（純関数・10 件）を一覧へ追加し、テスト件数を 19 ファイル / 276 件へ更新。残タスクに `CollectionPanel` の同種 1 件を追加 |
| 1.3 | 2026-09-12 | 残タスク 7（`CollectionPanel` の中止バナー）を完了し、**banner 系 9 箇所すべてに `role` が付いた**。あわせて `SupportPanel.md` / `ReviewPanel.md` の「実行中であることが伝わるか ❌」を訂正（`Timeline` の `aria-live` が読み上げており、バナーに足すと二重読み上げになる） |
| 1.4 | 2026-09-16 | **モデルセレクタの追加に追随。** `ModelSelect.md` を新規作成し §2.2 へ追加。`QueryForm.md` v1.3 / `ReviewForm.md` v1.2 の版と実装行数を更新。`state/modelLabel.ts` を §4 へ追加し、テスト件数を **20 ファイル / 288 件**（実測）へ更新 |
| 1.5 | 2026-09-23 | **モデル選択をヘッダー（`App`）へ移した変更に追随。** `App.md` v1.4 / `SupportPanel.md` v1.6 / `ReviewPanel.md` v1.4 / `QueryForm.md` v1.5 / `ReviewForm.md` v1.4 / `ModelSelect.md` v1.2 の版と実装行数を更新。`state/headerModel.ts` を §4 へ追加し、テスト件数を **21 ファイル / 301 件**（実測）へ更新 |
| 1.6 | 2026-09-23 | **データ管理タブもヘッダーでモデルを選ぶ変更に追随。** `App.md` v1.5 / `DataPanel.md` v1.3 / `DataJobPanel.md` v1.4 / `ModelSelect.md` v1.3（**未使用**になった）の版と実装行数を更新。テスト件数を **21 ファイル / 304 件**（実測）へ更新 |
| 1.7 | 2026-09-23 | **未使用になった `ModelSelect.tsx` と `ModelSelect.md` を削除**し、文書一覧・実装カバレッジから外した（残タスク 8 を完了） |
| 1.8 | 2026-09-23 | **`modelLabel.ts` の未使用関数を削除**（`formatModelLabel` / `defaultOptionLabel` / `DEFAULT_OPTION_FALLBACK`）。テスト件数を **21 ファイル / 297 件**（実測）へ更新 |
| 2.0 | 2026-09-24 | **棚卸し索引から frontend の入口文書へ再構成**（grace_v2_local 側 README v2.0 と同じ構成）。§1 責務（やること / やらないこと）・§2 技術スタックとビルド構成・§3 ディレクトリ構成・§4 レイヤー構造と依存の向き（Mermaid）・§5 画面構成（タブ・ヘッダーのモデル選択と単価つきラベル・コンポーネントツリー・共用部品）・§6 バックエンドとの通信（SSE シーケンス図・エンドポイント一覧・取得失敗時の方針）・§7 状態管理の設計方針を新設。§8 の版・行数を実測で更新（`ReviewForm` 1.5・`review_ui` 1.5・`DataJobPanel` 1.5 / 739 行・`dataParams.ts` 201 行・`queryParams.ts` 128 行・`formMemory.ts` 120 行・`citations.ts` 76 行・`types.ts` 431 行・`api/client.ts` 301 行）。§10 を役割別に分類。§11 のテスト件数を再実測（**21 ファイル / 297 件**・変化なし）。§13 に grace_v2_local との a11y 差分（低優先）を追記し、完了済みを折りたたみへ移動。旧 §3.1（日付遅れ 6 件の検証記録）は §9 の注記へ要約 |
| 2.1 | 2026-09-24 | **a11y 3 点を grace_v2_local から移植したのに追随**（残タスク #2 を完了）。`state/focusTrap.ts` / `selectionKeys.ts` を §3・§5.4・§10 へ追加（21 モジュール）、§8 の版・行数を更新（`ConfirmModal` 1.2 / 142・`DocumentView` 1.2 / 62・`FindingList` 1.2 / 141・`ReviewForm` 1.6 / 254・`review_ui` 1.6）、テスト件数を **23 ファイル / 318 件**（実測）へ更新。§13 には `ConfirmModal` の判断済み未対応 2 件を残した |
| 2.2 | 2026-09-24 | コンポーネント文書 20 件を `a_react_page_md_format.md` v1.1 へ追随させた（2026-09-24）。§8 の版列を実測へ更新し、§13 の完了済みに追記 |
| 2.3 | 2026-09-24 | `AnswerCard.md` の Props を実装に追随させたのにあわせ §8 の版を更新（1.4）。§8 の本書自身の版（2.1 のままだった）も更新。§11 のテスト件数は `npx vitest run` で再実測し、記載どおり（23 ファイル / 318 件）であることを確認 |
| 2.4 | 2026-09-26 | §13 残タスク 1（スクリーンショット残り 14 枚）を完了へ。PR #210（D-05〜D-08）と PR #211（残り 10 枚）で全 31 枚を撮影・掲載したのに、本表だけ未完のまま残っていた |
| 2.5 | 2026-09-26 | Embedding のモデル名を画面に直書きするのをやめ、`GET /api/model` の `embedding_model` / `embedding_dims` から出すようにしたのに追随。§8 の版・実装行数（`App` 1.7 / 174・`DataPanel` 1.5 / 111・`DataJobPanel` 1.7 / 751・`modelLabel.ts` 42）、§11 のテスト件数を **23 ファイル / 321 件**（実測）へ更新 |
| 2.6 | 2026-09-26 | Embedding を `gemini-embedding-001` に戻したのに追随して `DataJobPanel.md` の Ver を 1.8 へ更新（実装行数は変化なし）。テスト件数 321 件は変化なし |
| 2.7 | 2026-09-26 | §8.2 の `QueryForm.md` の版を 1.8 へ更新（dry-run の既定が OFF になった現状に合わせて、formMemory の説明の言い回しを直した） |
| 2.8 | 2026-09-27 | §1 の冒頭に frontend / backend の役割分担の要約（全体像の図・frontend の役割表・持たないもの・1 回の問い合わせの流れ・分担のルール）を追加した。§1.1 / §1.2 の詳細表と章番号は変えていない |
| 2.9 | 2026-10-02 | 原文ペインの見出しを `state/highlight.ts::documentViewHeading` へ切り出したのに追随。§8 の `DocumentView.md` を 1.4、§10 の `highlight.ts` を 117 行、§11 のテスト件数を **23 ファイル / 326 件**（実測・`highlight.test.ts` 13 → 18）へ更新 |
| 3.0 | 2026-10-03 | GRACE-Review の結果が古いことを表示する `state/staleResult.ts`（6 件）を追加したのに追随。§8 の `ReviewPanel.md` 1.6 / 219 行・`ReviewForm.md` 1.9 / 264 行、§10 に `staleResult.ts`、§11 のテスト件数を **24 ファイル / 332 件**（実測）へ更新 |
| 3.1 | 2026-10-08 | **SSE の張り直し**を grace_v2_local から移植したのに追随。`api/client.ts::subscribeStream` が切断・無音（60 秒）で張り直し、リプレイ分を `seq` で読み飛ばすようにした（local でチャンク化の長い無音中に画面だけ固まった件）。§3 の `client.ts` を 369 行、§6.1・§6.3 を更新、§10 に `streamWatch.ts`（22 モジュール）、§11 のテスト件数を **26 ファイル / 346 件**（実測・`streamWatch.test.ts` 8 件・`api/client.test.ts` 6 件を追加）へ更新 |
| 3.2 | 2026-10-10 | 索引の行数・版を実測値へ更新（テストを直下 `tests/` へ移した変更に追随） |
| 3.3 | 2026-10-10 | `grace/docs/` の構成整理（`README.md` → `README_grace.md`、`grace.md` / `grace_core.md` / `grace_runtime.md` / `confidence_calibration.md` を `README_grace.md` / `grace_process_flow.md` / `grace_data_flow.md` へ統合）に合わせてリンクを直した |
| 3.4 | 2026-10-11 | backend のモジュール文書を `backend/docs/reference/` から `backend/app/docs/`・`backend/app/api/docs/`・`backend/app/core/docs/` へ移したのに追随（リンクの付け替え） |
| 3.5 | 2026-10-12 | **純ロジックの文書 25 本を新設**（`state/*.md` 23 本・`api/client.md`・`markdown/parseMarkdown.md`。`a_react_page_md_format.md` §2.4 の軽量構成で `src/` と同じ階層・1 対 1）。§8.5 を追加し、§9 の「`api/client.ts` は意図的に持たない」を改めた。使用例はすべて esbuild + node で実行して確かめた（§12 に手順）。**コンポーネント文書 20 本を実装と突き合わせ**、`SupportPanel.md` / `ReviewPanel.md` の §4.1 に残っていた 2026-09-23 以前のモデル取得の副作用を削除、`ReviewPanel.md` に `draftDocument` 系、`ReviewForm.md` に 2 つ目の `useEffect` を反映、テスト件数の古い記載 9 か所を実測へ更新（各文書の変更履歴）。§3・§8・§10 の行数・版を実測へ更新（`DataJobPanel` 751 → 739 など）。§13 に未対応 4 件（リンクの `href` 未検査・古いソースコメント・`CollectionPanel` の所要時間・未使用の `reset`）を追加 |
| 3.6 | 2026-10-12 | backend/docs/ の横断文書の廃止（2026-10-12）に追随し、参照先を backend/app/docs/README_app.md・backend/app/api/docs/README_api.md・backend/app/core/docs/core_process_flow.md などへ付け替えた |
| 3.7 | 2026-10-13 | 削除した文書（app_tabs_overview・doc_modernization_todo）への参照を付け替え |
| 3.8 | 2026-10-14 | 索引の改名（frontend/docs/README.md → README_frontend.md、README_api.md → README_backend_api.md、README_core.md → README_backend_core.md）に合わせて参照を付け替えた |
| 3.9 | 2026-10-14 | 索引の改名（backend/app/docs/README_app.md → README_backend_app.md）に合わせて参照を付け替えた |
| 3.10 | 2026-10-14 | 番号なしの「概要」を新設し、主な責務（6）・各責務対応のモジュール（1 対 1）・3 層のアーキテクチャ構成図を置いた（a_cross_doc_md_format.md §1.2 の共通骨格。既存の §1〜§14 の番号は変えていない） |
| 3.11 | 2026-12-20 | 怪しい文の警告の表示に追随（`AnswerCard.md` 1.5・`ReviewPanel.md` 1.10） |
| 3.12 | 2026-12-21 | `AnswerCard` の業界のナレッジが無いときの警告（`scope_warning`）に追随（行数・Ver） |
| 3.13 | 2026-12-21 | ジョブの保存にあわせ、`activeJobs` の置き場所が `sessionStorage` になったこと（§7.4）、GRACE-Support / GRACE-Review もつなぎ直すこと、`fetchJobStatus` を足したこと、行数・Ver・テスト件数（354 件）を追随させた |
| 3.14 | 2026-12-22 | 承認・拒否の直後のつなぎ直し（`StreamSubscription.refresh()`）にあわせ、`api/client.ts` と 4 つのパネルの行数・Ver、テスト件数（357 件）を追随させた |
| 3.15 | 2026-12-23 | 再読み込みのあとに開いていたタブと入力欄が戻るようにしたのにあわせ、§7.4 のブラウザストレージを表にし、`tabMemory.ts`・`browserStorage.ts` を追加（state 23 → 25）。行数・Ver・テスト件数（368 件）を追随させた |
| 3.16 | 2026-12-23 | §8 の索引の版を各文書の実際の版へそろえた（`ConfirmModal`・`QuestionSelectModal`・`StepTimeline`・`ReviewTimeline`・`review_ui`・`state/*.md`）。本書の行のファイル名を `README_frontend.md` に直した |
| 3.17 | 2026-12-23 | 特商法の表記が別ページにある広告（`separate_page`）の実装に追随（索引の行数・Ver） |
| 3.18 | 2026-12-26 | 選んだ指摘を重なりより優先してハイライトするのに追随。§8 の版、§10 の `highlight.ts`（133 行）、§11 のテスト件数を **27 ファイル / 374 件**（実測・`highlight.test.ts` 18 → 24）へ更新 |
