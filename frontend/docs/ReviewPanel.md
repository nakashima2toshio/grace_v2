# ReviewPanel.tsx - 文書 → 指摘 パネル ドキュメント

**Version 1.14** | 最終更新: 2026-12-26

---

## 目次

1. [概要](#概要)
2. [コンポーネントツリー図](#12-コンポーネントツリー図)
3. [Props インターフェース](#2-props-インターフェース)
4. [状態管理](#3-状態管理)
5. [データフロー・副作用](#4-データフロー副作用)
6. [API 通信・SSE イベント](#5-api-通信sse-イベント)
7. [ユーザー操作フロー](#6-ユーザー操作フロー)
8. [型定義とバックエンド対応](#7-型定義とバックエンド対応)
9. [スタイル・アクセシビリティ](#8-スタイルアクセシビリティ)
10. [テスト](#9-テスト)
11. [変更履歴](#10-変更履歴)

---

## 概要

| 項目 | 内容 |
|---|---|
| ファイル | `frontend/src/components/ReviewPanel.tsx`（268 行） |
| 種別 | **コンテナコンポーネント**（reducer・副作用・API 呼び出しを束ねる） |
| 親 | `App.tsx`（`tab === 'review'` のとき） |
| 子 | `ReviewForm` / `ReviewTimeline` / `DocumentView` / `FindingList`（`FindingSummaryBar`）/ `ConfirmModal` / `MetaErrorBanner` / `JobClock` |
| 主な依存 | `../api/client` / `../state/reviewReducer` / `../state/metaFetch` / `../state/staleResult` / `../state/useJobTiming` / `../state/activeJobs` |
| 対応バックエンド | `backend/app/core/review_agent.py`（`REVIEW_STEP_IDS`）/ `api/review.py` |

GRACE-Review（**文書 → 指摘**）のタブ本体。

> **Support との関係**: **通信の形は同じ**（POST でジョブ起動 → SSE で進捗 →
> HITL 応答）。違うのは**結果の見せ方**で、原文ハイライト（`DocumentView`）と
> 指摘カード（`FindingList`）を左右に並べ、選択状態で相互にジャンプできる。
>
> ⚠️ **Support と Review は別コアである。** `SupportPanel` は
> `run_support_agent_core`、こちらは `review_agent.py` を通る。ステップ ID も
> 別系統（`REVIEW_STEP_IDS`）なので、`jobReducer` ではなく `reviewReducer` を使う。

### 主な責務

- フォームから受けたパラメータでレビュージョブを起動する（`POST /api/review/submit`）
- SSE を購読し、届いたイベントを `reviewReducer` へ流す
- HITL CONFIRM の承認 / 拒否をバックエンドへ送る
- ルールセット一覧を取得し、**失敗理由を `MetaErrorBanner` で伝える**
- 指摘の選択状態（`selectedFindingId`）を持ち、左右ペインで共有する
- 打ち切り（`truncated`）・判定しなかった項目の知らせ（`review_notes`）・怪しい文の警告（`security_notes`）と KPI を表示する
- 実行中・完了したジョブを（文書と題名ごと）覚えておき、タブ切替・ページの再読み込みのあとにつなぎ直す（2026-12-21〜）

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|---|---|---|
| 1 | レビュージョブの起動 | `ReviewPanel.tsx` / `api/client.ts` | `startReview` → `POST /api/review/submit` |
| 2 | SSE 購読と状態の畳み込み | `ReviewPanel.tsx` / `state/reviewReducer.ts` | `subscribeStream` の戻り値を `useEffect` のクリーンアップで返す |
| 3 | HITL の承認 / 拒否 | `ReviewPanel.tsx` / `ConfirmModal.tsx` | `confirmReviewIntervention` |
| 4 | ルールセット取得と失敗通知 | `ReviewPanel.tsx` / `state/metaFetch.ts` / `MetaErrorBanner.tsx` | `fetchRuleSets`。失敗理由は `metaErrorMessage` |
| 5 | 指摘の選択状態の共有 | `ReviewPanel.tsx` | `selectedFindingId` を `DocumentView` と `FindingList` へ渡す |
| 6 | 打ち切り・警告・KPI の表示 | `ReviewPanel.tsx` / `FindingList.tsx`（`FindingSummaryBar`） | `truncated`・`review_notes`・`security_notes` と件数サマリ |
| 7 | つなぎ直し | `ReviewPanel.tsx` / `state/activeJobs.ts` / `api/client.ts` | `'review'` で覚える。指摘のハイライトに要る文書は API の結果に入らないので、`recallJobContext('review')` から戻す |

### 主要機能一覧

| 機能 | 実装 | 説明 |
|---|---|---|
| ジョブ起動 | `submit(params)` | `startReview()` → `rememberJob('review', id, 文書)` → `dispatch('started')` → `subscribe()`（`subscribeStream(..., 'review')`） |
| つなぎ直し | マウント時の `useEffect` | `recallJob()` → `fetchJobStatus(id, 'review')` → `recallJobContext()` の文書で `dispatch('started')` → `subscribe()`。404 なら `forgetJob()` |
| 多重購読の防止 | `unsubscribeRef.current?.()` | **新しい送信の直前**に前回の購読を切る |
| HITL 応答 | `respond(approve)` | `confirmReviewIntervention()` → `dispatch('confirm_sent')` → `unsubscribeRef.current?.refresh()`（結果をすぐ受け取るため、つなぎ直す） |
| 指摘の選択 | `select(findingId)` | `dispatch('select_finding')`。左右ペインで共有 |
| メタ取得失敗の可視化 | `metaErrorMessage()` + `MetaErrorBanner` | **握りつぶさない**。`onRetry` で再取得 |
| 所要時間の表示 | `useJobTiming(state.phase)` | 開始は押下時、完了は phase の決着で自動記録 |
| 判定しなかった項目の知らせ | `result.review_notes` | 指摘が 0 件でも出す（すべて確かめたと読まれないように） |
| 怪しい文の警告 | `result.security_notes` | 「検査を操作しようとする文が含まれています…人が確認してください」 |
| 打ち切りの警告 | `result.truncated` | 「分割して再実行してください」 |
| 結果が古いことの警告 | `isResultStale(state.document, draftDocument, running)` | 入力欄の文書がチェックした文書と違えば警告し、結果を薄く表示する（[`state/staleResult.md`](state/staleResult.md)） |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体での位置づけ

```mermaid
flowchart TB
    subgraph CALLER["呼び出し側"]
        APP["App.tsx<br>tab = review, model"]
    end
    subgraph TARGET["対象コンポーネント"]
        RP["ReviewPanel.tsx<br>useReducer(reviewReducer)"]
        RR["state/reviewReducer.ts"]
        CH["ReviewForm / ReviewTimeline<br>DocumentView / FindingList<br>ConfirmModal / MetaErrorBanner / JobClock"]
    end
    subgraph EXTERNAL["外部（API・バックエンド）"]
        CL["api/client.ts"]
        API["backend api/review.py"]
        CORE["core/review_agent.py<br>run_review_agent_core"]
    end
    APP -->|"model"| RP
    RP --> RR
    RP --> CH
    RP --> CL
    CL -->|"POST / SSE"| API
    API --> CORE
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class APP,RP,RR,CH,CL,API,CORE default
style CALLER fill:#1a1a1a,stroke:#fff,color:#fff
style TARGET fill:#1a1a1a,stroke:#fff,color:#fff
style EXTERNAL fill:#1a1a1a,stroke:#fff,color:#fff
```

**データフロー**:

1. フォームの送信で `startReview` を呼び、`job_id` を受け取る
2. `subscribeStream` で SSE を購読し、イベントを `reviewReducer` へ流して各子コンポーネントへ配る
3. 承認待ちは `ConfirmModal` で処理し、結果は `DocumentView` と `FindingList` の 2 ペインで表示する

### 1.2 コンポーネントツリー図

```mermaid
flowchart TB
    subgraph Root["ルート"]
        App["App.tsx<br>useState(tab)"]
    end
    subgraph Container["コンテナ（状態の所有者）"]
        RP["ReviewPanel.tsx<br>useReducer(reviewReducer)<br>useState(rulesets, rulesetsError,<br>loadingRulesets, confirming, draftDocument)<br>useJobTiming(timing)<br>useRef(unsubscribe)"]
    end
    subgraph Presentational["表示・入力コンポーネント"]
        RF["ReviewForm.tsx<br>useState × 8"]
        RT["ReviewTimeline.tsx<br>ステートレス"]
        SB["FindingSummaryBar<br>ステートレス"]
        DV["DocumentView.tsx<br>ステートレス"]
        FL["FindingList.tsx<br>ステートレス"]
        CM["ConfirmModal.tsx<br>ステートレス"]
        MB["MetaErrorBanner.tsx<br>ステートレス"]
        JC["JobClock.tsx<br>ステートレス"]
    end
    App -->|"model"| RP
    RP -->|"rulesets, model, running / onSubmit, onDocumentChange"| RF
    RP -->|"state"| RT
    RP -->|"summary"| SB
    RP -->|"document, findings, selectedFindingId / onSelect"| DV
    RP -->|"findings, selectedFindingId / onSelect"| FL
    RP -->|"intervention, actionStep, submitting / onRespond"| CM
    RP -->|"message, retrying / onRetry"| MB
    RP -->|"timing"| JC
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class App,RP,RF,RT,SB,DV,FL,CM,MB,JC default
style Root fill:#1a1a1a,stroke:#fff,color:#fff
style Container fill:#1a1a1a,stroke:#fff,color:#fff
style Presentational fill:#1a1a1a,stroke:#fff,color:#fff
```

---

## 2. Props インターフェース

```typescript
export function ReviewPanel({
  model = '',
}: {
  /** ヘッダー（App）で選んだモデル。空文字 = サーバーの既定値。 */
  model?: string;
} = {})
```

| Prop | 型 | 必須 | 既定値 | 説明 |
|---|---|:---:|---|---|
| `model` | `string` | | `''` | ヘッダー（`App`）で選んだモデル。空文字はサーバーの既定値 |

`SupportPanel` と違い `variant` を取らない。Review タブは 1 つしかないため。

### 子へ渡す props

| 子 | 渡す props |
|---|---|
| `ReviewForm` | `rulesets` / `model`（素通し）/ `running`（`phase === 'running'`）/ `onSubmit` / `onDocumentChange`（`setDraftDocument`） |
| `ReviewTimeline` | `state`（`ReviewJobState` 全体） |
| `FindingSummaryBar` | `summary`（`result.summary`） |
| `DocumentView` | `document`（`state.document`）/ `findings` / `selectedFindingId` / `onSelect` |
| `FindingList` | `findings` / `selectedFindingId` / `onSelect` |
| `ConfirmModal` | `intervention` / `actionStep`（`state.steps.action`）/ `submitting` / `onRespond` |
| `MetaErrorBanner` | `message`（`rulesetsError`）/ `retrying`（`loadingRulesets`）/ `onRetry` |
| `JobStartLine` / `JobFinishLine` | `timing` |

### コールバックの契約

| コールバック | 呼ばれる条件 | 本コンポーネントの責務 |
|---|---|---|
| `onSubmit`（← `ReviewForm`） | form submit かつ `canSubmit` | 前回購読の解除 → ジョブ起動 → SSE 購読開始 |
| `onRespond`（← `ConfirmModal`） | 承認 / 拒否ボタンの `click` | `confirmReviewIntervention()` を送り、モーダルを閉じる |
| `onSelect`（← `DocumentView` / `FindingList`） | 指摘のクリック | `dispatch('select_finding')`。**左右ペインが同じ state を見る** |
| `onRetry`（← `MetaErrorBanner`） | 「再取得」の `click` | `loadRulesets()` を再実行 |
| `onDocumentChange`（← `ReviewForm`） | 入力欄の文書が変わるたび（初回マウント時も） | `draftDocument` に覚える（結果が古いかの判定に使う） |

> ⚠️ **`onRespond` の引数は `approve` の 1 つだけ。** Support 側は
> `(approve, selectedOption)` の 2 引数（0-(A) の主質問選択があるため）だが、
> **Review に主質問の選択は無い**ので `QuestionSelectModal` も使わない。

---

## 3. 状態管理

### 3.1 ローカル state（`useState` / `useRef`）

| 変数 | 型 | 初期値 | 更新契機 | 説明 |
|---|---|---|---|---|
| `rulesets` | `RuleSetInfo[]` | `[]` | `loadRulesets()` | セレクタの選択肢 |
| `rulesetsError` | `string \| null` | `null` | `loadRulesets()` の成否 | 取得失敗の理由。非 null で `MetaErrorBanner` |
| `loadingRulesets` | `boolean` | `false` | `loadRulesets()` の前後 | 再取得中。バナーのボタンを `disabled` |
| `confirming` | `boolean` | `false` | `respond()` の前後 | 承認送信中 |
| `draftDocument` | `string \| null` | `null` | `ReviewForm` の `onDocumentChange` | いま入力欄にある文書。`isResultStale` に渡す（`null` = まだ受け取っていない） |
| `timing` | `JobTiming` | `EMPTY_TIMING` | `beginTiming()` / `observeTiming()` | `useJobTiming(state.phase)` が返す |
| `unsubscribeRef` | `useRef<StreamSubscription \| null>` | `null` | 購読開始時 | SSE 解除関数（**再レンダリングで消えないよう ref**） |

### 3.2 reducer state（`useReducer(reviewReducer, initialReviewState)`）

`state/reviewReducer.ts` が SSE イベント列を畳み込む。**純関数・副作用ゼロ**（vitest 13 件）。

| フィールド | 型 | 初期値 | 説明 |
|---|---|---|---|
| `jobId` | `string \| null` | `null` | 起動中ジョブの ID |
| `phase` | `ReviewPhase` | `'idle'` | ジョブ全体の進行状態 |
| `document` | `string` | `''` | **送信した文書の控え**。`DocumentView` のハイライト元 |
| `documentTitle` | `string` | `''` | 文書タイトル |
| `steps` | `Record[ReviewStepId, ReviewStepState]` | 全 `pending` | 9 ステップの個別状態 |
| `intervention` | `InterventionInfo \| null` | `null` | HITL CONFIRM の承認待ち |
| `result` | `ReviewResult \| null` | `null` | 最終結果（指摘・KPI） |
| `error` | `string \| null` | `null` | エラーメッセージ |
| `logs` | `string[]` | `[]` | ステップに紐づかないログ |
| `selectedFindingId` | `string \| null` | `null` | 選択中の指摘。**左右ペインの連動に使う** |

> 📝 **`document` を reducer が持つ理由。** 結果が返ったときにハイライトする対象は
> **送信した本文**である。フォームの `useState` は入力中に変わりうるので、
> 送信時点の控えを `dispatch('started')` で reducer 側へ渡している。

#### ステップ一覧（`REVIEW_STEP_IDS` / `REVIEW_STEP_LABELS`）

| # | ID | ラベル |
|---|---|---|
| 1 | `ruleset` | S1 ルールセット適用 |
| 2 | `segment` | ① Segment（文書を検査単位へ分割） |
| 3 | `retrieve` | ② Retrieve（規程を RAG 検索） |
| 4 | `detect` | ③ Detect（二段判定で違反候補を検出） |
| 5 | `ground` | ④ Ground（指摘の根拠を検証） |
| 6 | `suppress` | ④' Suppress（誤検知抑止 + 救済） |
| 7 | `web` | ⑥ Web 裏取り（法改正・ガイドライン更新） |
| 8 | `severity` | ⑤ Severity（重大度の確定＋強制 high） |
| 9 | `action` | ⑦ Action（レポート → HITL CONFIRM → 実行） |

> ⚠️ **配列の順序と丸数字は一致しない。** `web`（⑥）が `severity`（⑤）より前に
> 並んでいる。**表示順は配列順**なので、ラベルの数字だけ見て並べ替えないこと。

#### アクション一覧

| アクション | ペイロード | 効果 |
|---|---|---|
| `started` | `jobId`, `document`, `documentTitle` | 状態を初期化し `phase='running'`、文書の控えを保存 |
| `event` | `SupportEvent` | 種別に応じて `steps` / `intervention` / `result` / `error` / `phase` を更新 |
| `confirm_sent` | — | `intervention` をクリア |
| `select_finding` | `findingId` | `selectedFindingId` を更新（`null` で選択解除） |
| `failed` | `message` | `phase='failed'`、`error` を設定 |
| `reset` | — | 初期状態へ戻す（**どこからも dispatch していない**。[`state/reviewReducer.md`](state/reviewReducer.md) §3.2） |

#### 状態遷移図

```mermaid
stateDiagram-v2
    [*] --> idle
    idle --> running: started
    running --> running: event(step/log/intervention)
    running --> completed: event(done, status=completed)
    running --> failed: failed / event(done, status=failed)
    completed --> running: started（再実行）
    failed --> running: started（再実行）
```

### 3.3 親から渡る状態（props 由来）

| 値 | 供給元 | 本コンポーネントでの扱い |
|---|---|---|
| `model` | `App.tsx` の `headerModels.review` | `ReviewForm` へ素通しするだけ（空文字 = サーバーの既定値） |

### 3.4 派生値

| 値 | 導出 | 用途 |
|---|---|---|
| `running` | `state.phase === 'running'` | `ReviewForm` の入力無効化 |
| `result` | `state.result` | 結果ブロック全体の描画可否 |
| `stale` | `isResultStale(state.document, draftDocument, state.phase === 'running')` | 結果が古いときの警告と `.review-result-stale` |

---

## 4. データフロー・副作用

### 4.1 副作用一覧（`useEffect`）

| # | 目的 | 依存配列 | クリーンアップ | 備考 |
|---|---|---|---|---|
| 1 | ルールセット一覧の取得 | `[loadRulesets]` | `() => unsubscribeRef.current?.()` | **Support と違い常に取得する**（Review にタブの変種が無いため） |
| 3 | 前回のジョブへのつなぎ直し（2026-12-21〜） | `[subscribe]` | `cancelled = true` ＋ `unsubscribeRef.current?.()` | 覚えていなければクリーンアップだけ返す。存在確認（`fetchJobStatus`）のあとで、覚えた文書と題名で `started` を出してから購読する。404 なら `forgetJob`。文書が覚えられていない（容量超過で書けず、再読み込みした）ときは空の文書で戻し、ハイライトは出ない |

> 📝 **モデルの選択肢・既定モデルはここでは取得しない**（2026-09-23 以降。ヘッダーの `App` が取得する）。

```tsx
const loadRulesets = useCallback(() => {
  setLoadingRulesets(true);
  setRulesetsError(null);
  return fetchRuleSets()
    .then((list) => {
      setRulesets(list);
      setRulesetsError(null);
    })
    .catch((error: unknown) => {
      // 空配列に倒すのは正しいが、**理由を伝えないと「選べない」だけに見える**。
      setRulesets([]);
      setRulesetsError(metaErrorMessage(error, 'ルールセット'));
    })
    .finally(() => setLoadingRulesets(false));
}, []);

useEffect(() => {
  void loadRulesets();
  return () => unsubscribeRef.current?.();
}, [loadRulesets]);
```

| # | 目的 | 依存配列 | 備考 |
|---|---|---|---|
| 2 | ジョブ決着の検知 | `useJobTiming` 内部（`[phase]`） | `phase` が決着した瞬間に完了時刻を確定する |

### 4.2 多重購読の防止（2 段構え）

| 段 | 場所 | 効果 |
|---|---|---|
| 1 | `submit()` 冒頭の `unsubscribeRef.current?.()` | **新しい送信の直前**に前回の購読を切る |
| 2 | `useEffect` のクリーンアップ | **アンマウント時**（タブ切替）に切る |

`App.tsx` はタブをアンマウントで切り替えるため、離れた瞬間に `EventSource` が閉じる。
**サーバ側のジョブは走り続ける**が、ブラウザは購読をやめる。戻ると §4.1 #3 が覚えていたジョブにつなぎ直し、
イベントの先頭からのリプレイでタイムライン・承認ダイアログ・指摘を組み立て直す（2026-12-21〜。以前は戻っても復元されなかった）。

### 4.3 データフロー図

```mermaid
flowchart TB
    User["文書を貼り付けて実行"] --> Form["ReviewForm<br>onSubmit(ReviewParams)"]
    Form --> Unsub["前回購読を解除"]
    Unsub --> Begin["beginTiming()"]
    Begin --> Start["startReview()<br>POST /api/review/submit"]
    Start --> JobId["job_id"]
    JobId --> Started["dispatch('started')<br>document の控えを保存"]
    JobId --> Sub["subscribeStream(job_id, ..., 'review')"]
    Sub --> Ev["SupportEvent"]
    Ev --> Obs["observeTiming(event)"]
    Ev --> Red["reviewReducer<br>dispatch('event')"]
    Red --> UI["ReviewTimeline / DocumentView / FindingList"]
    Start -.失敗.-> Fail["dispatch('failed')"]
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class User,Form,Unsub,Begin,Start,JobId,Started,Sub,Ev,Obs,Red,UI,Fail default
```

---

## 5. API 通信・SSE イベント

### 5.1 呼び出す API

| 関数 | メソッド | パス | 用途 | 呼ぶ条件 |
|---|---|---|---|---|
| `fetchRuleSets` | GET | `/api/rulesets` | ルールセット一覧 | マウント時・再取得時。失敗は `MetaErrorBanner` へ |
| `startReview` | POST | `/api/review/submit` | ジョブ起動（202） | フォーム送信時 |
| `subscribeStream` | GET(SSE) | `/api/review/stream/{job_id}` | ステップ進捗の購読 | 起動成功後・つなぎ直しのとき |
| `fetchJobStatus` | GET | `/api/review/result/{job_id}` | つなぐ前の存在確認（404 なら覚えた `job_id` を捨てる） | マウント時に覚えた `job_id` があるとき |
| `confirmReviewIntervention` | POST | `/api/review/confirm/{job_id}` | HITL CONFIRM への承認/拒否 | モーダルのボタン押下 |

`subscribeStream` の第 4 引数 `kind` に **`'review'`** を渡す（Support は `'support'`）。
**イベント形式は両者同一**なので購読関数自体は共用である。

### 5.2 SSE イベント種別（`SupportEvent.type`）

Support と同じ型を使う。`step` の値だけが `REVIEW_STEP_IDS` 系になる。

| type | 意味 | reducer の扱い |
|---|---|---|
| `step` | ステップの開始・終了・スキップ | 該当 `ReviewStepState.status` と `data` を更新（`isReviewStepId()` で弾く） |
| `log` | 進捗ログ 1 行 | ステップ付きならそこへ、無ければ `state.logs` へ |
| `intervention` | HITL CONFIRM 要求 | `waiting` で設定、それ以外で `null` |
| `result` | 最終結果 | `result`（`ReviewResult`）を設定 |
| `error` | エラー | `error` を設定 |
| `done` | 配信終了 | `phase` を `completed` / `failed` に |

> 📌 **切断・無音では `subscribeStream` が張り直し、リプレイ分を `seq` で読み飛ばす**（2026-10-08〜。[`state/streamWatch.md`](state/streamWatch.md)）。
> 本パネルの reducer に同じイベントは二度届かない。

> ⚠️ **未知の `step` は握りつぶす。** `isReviewStepId()` が偽なら state を変えずに
> 返す。バックエンドがステップを増やしてもフロントが壊れないための保険だが、
> **裏返すと「ID を変えると黙って表示されなくなる」**。`review_agent.py` の
> `REVIEW_STEP_IDS` を変えたら `reviewReducer.ts` も必ず追随させること。

### 5.3 シーケンス図

```mermaid
%%{ init: { "theme": "base", "themeVariables": {
  "background": "#000000", "mainBkg": "#000000",
  "textColor": "#ffffff", "lineColor": "#ffffff",
  "actorBkg": "#000000", "actorTextColor": "#ffffff",
  "actorLineColor": "#ffffff", "noteBkgColor": "#000000",
  "noteTextColor": "#ffffff", "noteBorderColor": "#ffffff" } } }%%
sequenceDiagram
    participant U as "ユーザー"
    participant P as "ReviewPanel"
    participant C as "api/client.ts"
    participant B as "FastAPI"

    U->>P: 文書を貼り付けて実行
    P->>P: unsubscribeRef.current?.()（前回購読を解除）
    P->>P: beginTiming()
    P->>C: startReview(params)
    C->>B: POST /api/review/submit
    B-->>C: 202 {job_id, stream_url}
    P->>P: dispatch('started')（document の控えを保存）
    P->>C: subscribeStream(job_id, ..., 'review')
    C->>B: GET /api/review/stream/{job_id}
    B-->>C: data: {type:"step", step:"segment", ...}
    C-->>P: onEvent → dispatch('event')
    B-->>C: data: {type:"intervention", status:"waiting"}
    P->>U: ConfirmModal を表示（起票の承認）
    U->>P: 承認
    P->>C: confirmReviewIntervention(jobId, interventionId, true)
    C->>B: POST /api/review/confirm/{job_id}
    P->>P: dispatch('confirm_sent')
    P->>C: refresh()（つなぎ直す。渡し済みの分は seq で読み飛ばす）
    B-->>C: data: {type:"result"} → data: {type:"done"}
    C->>C: source.close()
    C-->>P: dispatch('event') → phase='completed'
```

---

## 6. ユーザー操作フロー

### 6.1 イベントハンドラ一覧

| 要素 | イベント | ハンドラ | 効果 | 無効化条件 |
|---|---|---|---|---|
| 実行（`ReviewForm` 内） | `submit` | `submit(params)` | ジョブ起動 → SSE 購読 | `!canSubmit` |
| 承認 / 拒否（`ConfirmModal` 内） | `click` | `respond(approve)` | `confirmReviewIntervention()` | `confirming` |
| 指摘カード / 原文ハイライト | `click` | `select(findingId)` | `selectedFindingId` を更新 | なし |
| 「再取得」（`MetaErrorBanner` 内） | `click` | `loadRulesets()` | ルールセットの再取得 | `loadingRulesets` |

`respond()` は `state.jobId` か `state.intervention` が無ければ**何もせず return** する
（モーダルが閉じた後の遅延クリック対策）。

### 6.2 表示の出し分け

| 表示 | 条件 |
|---|---|
| `MetaErrorBanner` | `rulesetsError` が非 null |
| `div.error-banner` | `state.error` が非 null |
| `div.running-banner`「点検中…」 | `phase === 'running'` **かつ** `intervention` が無い |
| `JobStartLine` | 常時（`timing` に開始時刻が入ってから中身が出る） |
| `ReviewTimeline` | 常時 |
| 結果ブロック（`FindingSummaryBar` / `review-panes` / KPI / `JobFinishLine`） | `result` が非 null |
| `div.warn-banner`（判定しなかった項目・`role="status"`） | `result.review_notes` が 1 件以上 |
| `div.warn-banner`（怪しい文・`role="alert"`） | `result.security_notes` が 1 件以上 |
| `div.warn-banner`（打ち切り） | `result.truncated` |
| `div.warn-banner`（結果が古い・`role="status"`）＋結果ブロックを薄く（`.review-result-stale`） | `isResultStale(state.document, draftDocument, running)`。入力欄の文書がチェックした文書と違うとき（例文ボタンで差し替えて未実行など） |
| `p.review-action-result` | `result.action_result` が非 null |
| `JobFinishLine`（単独） | `result` が **null**（＝失敗時） |
| `ConfirmModal` | `state.intervention` が非 null |

> 📝 **承認待ちの間は「点検中…」を出さない。** モーダルが最前面に出ているため、
> 背後で実行中バナーが重なると「動いているのか待っているのか」が分からなくなる。

> 📝 **失敗時も完了行は出す。** 結果ブロックが無いので、そのときだけパネル直下へ
> `JobFinishLine` を置く（決着したのに時刻が消える、を防ぐ）。

### 6.3 KPI 行の読み方

```
{segments_total} セグメント / 判定 {rules_evaluated} 回 / 検出 {detected_raw} 件
→ 採用 {findings.length} 件（抑止 {summary.suppressed} / 救済 {rescued} / 強制 high {forced_high}）
```

| 項目 | 意味 |
|---|---|
| `detected_raw` | ③ Detect が出した**生の**違反候補 |
| `findings.length` | ④ Ground と ④' Suppress を通って**採用された**指摘 |
| `suppressed` | 誤検知として抑止された数 |
| `rescued` | いったん抑止されたが救済された数 |
| `forced_high` | 重大度を強制的に high へ上げた数 |

### 6.4 操作フロー図

```mermaid
flowchart TB
    S["文書を貼り付け"] --> V{"空白 or 50,000 字超?"}
    V -->|"はい"| S
    V -->|"いいえ"| R{"running?"}
    R -->|"はい"| S
    R -->|"いいえ"| Go["submit → ジョブ起動"]
    Go --> Err{"起動に失敗?"}
    Err -->|"はい"| Fail["error-banner を表示"]
    Err -->|"いいえ"| Stream["SSE 購読・タイムライン更新"]
    Stream --> I{"intervention?"}
    I -->|"あり"| M["ConfirmModal で起票を承認/拒否"]
    I -->|"なし"| D["done → 結果ブロックを表示"]
    M --> D
    D --> Sel["指摘をクリック → 左右ペインが連動"]
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class S,V,R,Go,Err,Fail,Stream,I,M,D,Sel default
```

---

## 7. 型定義とバックエンド対応

| TS 型（`src/types.ts` ほか） | 対応する Python | 定義元 |
|---|---|---|
| `ReviewParams` | `ReviewRequest` | `backend/app/schemas.py` |
| `ReviewResult` | `ReviewResult` | `backend/app/core/review_agent.py` |
| `RuleSetInfo` | `RuleSetInfo` | `backend/app/schemas.py` |
| `SupportEvent` | SSE ペイロード | `backend/app/core/jobs.py`（`Job.emit`） |
| `InterventionInfo` | intervention イベントの `data` | `backend/app/core/intervention_bridge.py` |
| `ReviewStepId` / `REVIEW_STEP_IDS` | `REVIEW_STEP_IDS` | `backend/app/core/review_agent.py` |
| `ReviewJobState` / `ReviewPhase` | — | `frontend/src/state/reviewReducer.ts`（UI 内部） |

> ⚠️ **バックエンドのスキーマを変えたら `src/types.ts` も必ず追随させる。**
> `frontend` は blocking な CI ゲート（`tsc --noEmit`）なので、型がズレると
> **PR がマージできなくなる**。

---

## 8. スタイル・アクセシビリティ

| 項目 | 内容 |
|---|---|
| スタイル方式 | プレーン CSS（`src/styles.css`） |
| 主要クラス | `.panel-lead`, `.error-banner`, `.warn-banner`, `.running-banner`, `.review-result` / `.review-result-stale`, `.review-panes`, `.review-action-result`, `.review-kpi` |
| ダークモード | 未対応 |

### アクセシビリティ・チェック

| 観点 | 状態 | 補足 |
|---|:--:|---|
| エラーが支援技術へ通知されるか | ✅ | `.error-banner` に `role="alert"` |
| 打ち切り警告が通知されるか | ✅ | `.warn-banner`（打ち切り）に `role="alert"` を付けた（v1.1）。**結果が不完全であるという重要な事実**なので出現を通知する |
| 点検中であることが伝わるか | ✅ | `.running-banner` 自体は視覚のみだが、**`Timeline` が `sr-only` の `aria-live="polite"` で「実行中: <ステップ名>」を読み上げている**（`state/timelineAnnounce.ts`）。バナーにもライブ領域を足すと**二重読み上げ**になるため、付けない |
| 二重送信が防げるか | ✅ | `running` で送信ボタンを `disabled` |
| 承認の二重送信が防げるか | ✅ | `confirming` でモーダルのボタンを `disabled` |
| 左右ペインの連動が伝わるか | ⚠️ | 選択は視覚的なハイライトのみ。`aria-selected` 等は `FindingList` 側の実装に依存 |

---

## 9. テスト

本パネルが依存する純関数のテスト（**2026-10-12 に `npx vitest run` を実行した実測値**）。各モジュールの規則は `state/*.md` にある。

| テストファイル | 対象 | 件数 |
|---|---|---:|
| `src/state/reviewReducer.test.ts` | reducer の畳み込み・指摘の選択 | 13 |
| `src/state/staleResult.test.ts` | 結果が入力欄の文書のものか（2026-10-03 追加） | 6 |
| `src/components/ReviewForm.examples.test.ts` | 例文チップの中身 | 17 |
| `src/state/metaFetch.test.ts` | メタ取得失敗の文言 | 10 |
| `src/state/highlight.test.ts` | 原文ハイライトの算出 | 24 |
| `src/state/citations.test.ts` | 出典の派生値 | 13 |
| `src/state/elapsed.test.ts` / `serverTiming.test.ts` | 所要時間・サーバ時刻 | 22 / 16 |
| `src/api/client.test.ts` | SSE の張り直し（[`api/client.md`](api/client.md)） | 9 |

`tests/test_review_api.py` ほか Review 系の pytest が呼び先の API を押さえる
（`uv run pytest tests`）。

### テスト方針

- **純ロジックを優先してテストする。** `@testing-library/react` は未導入のため、
  `ReviewPanel` 自体のレンダリングテストは持たない（CLAUDE.md §6）。
- reducer（`reviewReducer`）とハイライト（`highlight`）を切り出してテストすることで、
  コンポーネントに残るのは**配線だけ**にしている。

> ⚠️ **購読解除の漏れはテストで捕まらない。** `useEffect` のクリーンアップや
> `submit()` 冒頭の `unsubscribeRef.current?.()` を消しても、型検査も vitest も通る。
> 変更時は実際に連続実行・タブ往復をして、イベントが二重に流れないことを確認すること。

---

## 10. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-09-12 | 初版作成。実装は 2026-08 からあり `review_ui.md` が部分的に触れるだけで、props・reducer・SSE を記した単体の文書が無かった |
| 1.1 | 2026-09-12 | **打ち切り警告 `.warn-banner` に `role="alert"` を追加**（`MetaErrorBanner` / `CollectionPanel` と同じ扱い）。結果が不完全であることは利用者が気付くべき事実なので、視覚のみの表示では足りなかった |
| 1.2 | 2026-09-12 | **アクセシビリティ記述の訂正。** 「点検中であることが伝わるか」を ❌ としていたが誤りだった。`Timeline` が `sr-only` の `aria-live="polite"` で「実行中: <ステップ名>」を読み上げており（`state/timelineAnnounce.ts`）、実行中であることは支援技術へ伝わっている。`.running-banner` にライブ領域を足すと二重読み上げになるため、あえて付けない |
| 1.3 | 2026-09-16 | **モデルセレクタに追随。** `models` / `modelInfo` の取得を副作用へ追加し、`ReviewForm` へ `models` / `defaultModel` を渡すようにした |
| 1.4 | 2026-09-23 | **モデル選択をヘッダー（`App`）へ移した。** `models` / `modelInfo` の state と取得を削除し、`model` prop を受け取って `ReviewForm` へ渡すだけにした（Props なし → `model` 1 つ） |
| 1.5 | 2026-09-24 | `a_react_page_md_format.md` v1.1 に追随（2026-09-24）。概要に「各責務対応のモジュール」（主な責務と 1:1）を追加し、`## 1.` を「アーキテクチャ構成図」として **1.1 システム全体での位置づけ（3 層）** と 1.2 コンポーネントツリー図の 2 枚構成にした。Mermaid の `classDef subgraphStyle` の欠落を補った |
| 1.6 | 2026-10-03 | **結果が古いことを表示する。** `ReviewForm` の `onDocumentChange` で入力欄の文書を `draftDocument` に持ち、チェックした文書（`state.document`）と違えば警告（`role="status"`）を出して結果ブロックを薄くする（判定は `state/staleResult.ts`・vitest 6 件）。実測 2026-10-03: 例文ボタンで「OK 例」へ切り替えただけで実行せず、前回（表記漏れLP案）の結果を「OK 例が NG」と読み違えた |
| 1.7 | 2026-10-10 | テストの所在を `backend/tests/` からリポジトリ直下の `tests/` へ移したのに追随（パス・コマンド・import の表記） |
| 1.8 | 2026-10-12 | 実装と突き合わせ: §4.1 から 2026-09-23 に `App` へ移した「モデル選択肢・既定モデルの取得」の行を削除。v1.6 で足した `draftDocument`（`useState`）・`onDocumentChange`・`stale` を §3.1・子へ渡す props・コールバックの契約・§3.4・ツリー図へ反映（§6.2 にしか無かった）。§3.3 の「props を取らない」を `model` に訂正。行数 215 → 219。§5.2 に張り直しの注記。テスト件数を 2026-10-12 の `npx vitest run` の実測へ更新（`highlight` 13 → 18。`api/client.test.ts` を追加） |
| 1.9 | 2026-12-17 | 打ち切りの警告に「費用の上限」を足した（LLM 代の上限でも打ち切るようになったため） |
| 1.10 | 2026-12-20 | `security_notes` の警告の表示を追加 |
| 1.11 | 2026-12-21 | タブ切替・ページの再読み込みのあとに、実行中・完了したジョブへつなぎ直すようにした（起動したら `rememberJob('review', id, {document, documentTitle})`、マウント時に `recallJob` → `fetchJobStatus` → 覚えた文書で `dispatch('started')` → 再購読。404 なら `forgetJob`）。購読を `subscribe()` に切り出した。[`job_store.md`](../../backend/app/core/docs/job_store.md) |
| 1.12 | 2026-12-22 | 承認・拒否を送った直後に、購読をつなぎ直すようにした（`StreamSubscription.refresh()`。承認待ちのあいだに backend が再起動すると切断が画面へ伝わらず、結果が出るまで約 40 秒「実行中…」のままだった。[`api/client.md`](api/client.md) §3.2） |
| 1.13 | 2026-12-23 | `review_notes`（判定しなかった項目の知らせ）の表示を追加 |
| 1.14 | 2026-12-26 | テスト件数を更新（`highlight` 18 → 24。選んだ指摘を重なりより優先してハイライトする） |
