# DataJobPanel.tsx - チャンキング / Qdrant 登録の実行パネル ドキュメント

**Version 1.14** | 最終更新: 2026-12-22

---

## 目次

- [概要](#概要)
- [1. アーキテクチャ構成図](#1-アーキテクチャ構成図)
- [2. Props インターフェース](#2-props-インターフェース)
- [3. 状態管理](#3-状態管理)
- [4. データフロー・副作用](#4-データフロー副作用)
- [5. API 通信・SSE イベント](#5-api-通信sse-イベント)
- [6. ユーザー操作フロー](#6-ユーザー操作フロー)
- [7. 型定義とバックエンド対応](#7-型定義とバックエンド対応)
- [8. スタイル・アクセシビリティ](#8-スタイルアクセシビリティ)
- [9. テスト](#9-テスト)
- [10. 変更履歴](#10-変更履歴)

---

## 概要

| 項目 | 内容 |
|---|---|
| ファイル | `frontend/src/components/DataJobPanel.tsx` |
| 種別 | コンテナコンポーネント（`useReducer` + `useState` × 20 + `useEffect` × 2 + `useRef`） |
| 親 | `DataPanel.tsx`（`variant` を渡して 3 用途で共用） |
| 子 | `Timeline.tsx`、`ConfirmModal.tsx`（モデルの選択はヘッダー＝`App` に移した） |
| 主な依存 | `../api/client`, `../state/dataParams`, `../state/dataReducer` |
| 対応バックエンド | `backend/app/api/data.py`（`/api/chunking/run`, `/api/qa/generate`, `/api/qdrant/register`） |

### 主な責務

- 入力ファイルを**許可ディレクトリから選ばせる**（自由入力させない）。
- チャンク化 / Q/A 生成 / 登録のパラメータをフォームで受け、API パラメータへ組み立てる。
- ジョブを起動し、SSE で進捗を購読して `Timeline` に流す。
- `recreate=True` の承認要求（intervention）を `ConfirmModal` で処理する。
- 結果（チャンク数 / Q/A ペア数・カバレージ率 / 登録件数）を提示する。

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|---|---|---|
| 1 | 入力ファイルの選択 | `DataJobPanel.tsx` / `api/client.ts` | `fetchInputFiles` で許可ディレクトリだけを列挙 |
| 2 | パラメータの組み立て | `DataJobPanel.tsx` / `state/dataParams.ts` | 空欄・トリム・null 化は純関数 |
| 3 | ジョブ起動と SSE 購読 | `DataJobPanel.tsx` / `api/client.ts` / `state/dataReducer.ts` | `startChunking` / `startQaGeneration` / `startRegister` → `subscribeStream` |
| 4 | `recreate` の承認 | `DataJobPanel.tsx` / `ConfirmModal.tsx` | バックエンドの `intervention` を承認 / 拒否 |
| 5 | 結果の提示 | `DataJobPanel.tsx` / `JobClock.tsx` | チャンク数・Q/A 数・カバレージ・登録件数と実行時刻 |

### なぜ 1 コンポーネントで 3 用途を兼ねるのか

チャンキング・Q/A 生成・登録は**器が同じ**（フォーム → ジョブ起動 → SSE 購読 → Timeline → 結果）で、
違うのはフォームの中身と呼ぶ API だけ。`SupportPanel` が基本版 / Support を
`variant` で兼ねているのと同じ構造にしてある。

| 要素 | チャンキング | Q/A 生成 | 登録 | 扱い |
|---|---|---|---|---|
| ジョブ起動・SSE・承認 | 同じ | 同じ | 同じ | ✅ 共通 |
| フォーム項目 | ワーカー数・ブロックサイズ等 | チャンク数・Celery 等 | コレクション名・バッチサイズ等 | ❌ `variant` で分岐 |
| 既定の入力ディレクトリ | `OUTPUT` | `output_chunked` | `qa_output` | ❌ `DEFAULT_DIR` |
| 承認 | 不要 | 不要 | `recreate` 時のみ | ❌ バックエンド側で判断 |

### 主要機能一覧

| 機能 | 実装 | 説明 |
|---|---|---|
| ディレクトリ選択 | `INPUT_DIRS` | 許可 4 ディレクトリ（backend と 1:1） |
| ファイル選択 | `fetchInputFiles(dir)` | サイズ・更新日時つきで列挙 |
| コレクション名の補完 | `suggestCollectionName()` | 登録時、未入力ならファイル名から |
| パラメータ組み立て | `buildChunkingParams` / `buildQaParams` / `buildRegisterParams` | 純関数（テスト済み） |
| 送信可否 | `canSubmitChunking` / `canSubmitQa` / `canSubmitRegister` | 純関数（テスト済み） |
| 進捗表示 | `Timeline` | ステップ ID はジョブ種別で変わる |
| 承認 | `ConfirmModal` | Support / Review と共用 |

---

## 1. アーキテクチャ構成図

### 1.1 システム全体での位置づけ

```mermaid
flowchart TB
    subgraph CALLER["呼び出し側"]
        DP["DataPanel.tsx<br>variant"]
        APP["App.tsx<br>chunkingModel / qaModel"]
    end
    subgraph TARGET["対象コンポーネント"]
        DJ["DataJobPanel.tsx<br>useReducer(dataReducer)"]
        PRM["state/dataParams.ts"]
        DR["state/dataReducer.ts"]
        SUB["Timeline / ConfirmModal / JobClock"]
    end
    subgraph EXTERNAL["外部（API・バックエンド）"]
        CL["api/client.ts"]
        BE["backend api/data.py<br>chunking / qa / register"]
        CORE["core/data_jobs.py"]
    end
    DP -->|"variant"| DJ
    APP -->|"model"| DP
    DJ --> PRM
    DJ --> DR
    DJ --> SUB
    DJ --> CL
    CL -->|"POST / SSE"| BE
    BE --> CORE
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class DP,APP,DJ,PRM,DR,SUB,CL,BE,CORE default
style CALLER fill:#1a1a1a,stroke:#fff,color:#fff
style TARGET fill:#1a1a1a,stroke:#fff,color:#fff
style EXTERNAL fill:#1a1a1a,stroke:#fff,color:#fff
```

**データフロー**:

1. フォーム入力を `dataParams.ts` で API パラメータへ組み立て、`POST /api/{chunking,qa,qdrant}/...` でジョブを起動する
2. `subscribeStream` で SSE を購読し、イベントを `dataReducer` で状態へ畳んで `Timeline` に出す
3. `recreate` 登録時はバックエンドの承認要求を `ConfirmModal` で処理し、完了後に結果を提示する

### 1.2 コンポーネントツリー図

```mermaid
flowchart TB
    subgraph Container["コンテナ（本ドキュメント対象）"]
        direction TB
        DP["DataPanel.tsx<br>useState(sub)"]
        DJ["DataJobPanel.tsx<br>useReducer(dataReducer)<br>useState × 20"]
    end
    subgraph Logic["純ロジック"]
        direction TB
        PARAMS["state/dataParams.ts<br>buildChunkingParams ほか"]
        RED["state/dataReducer.ts"]
    end
    subgraph Presentational["表示（共用）"]
        direction TB
        TL["Timeline.tsx"]
        CM["ConfirmModal.tsx"]
    end
    DP -->|"variant / key=sub"| DJ
    DJ --> PARAMS
    DJ --> RED
    DJ -->|"stepIds, labels, steps, logs / badges"| TL
    DJ -->|"intervention, steps.confirm, submitting / onRespond"| CM
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class DP,DJ,PARAMS,RED,TL,CM default
style Container fill:#1a1a1a,stroke:#fff,color:#fff
style Logic fill:#1a1a1a,stroke:#fff,color:#fff
style Presentational fill:#1a1a1a,stroke:#fff,color:#fff
```

---

## 2. Props インターフェース

```typescript
export type DataJobVariant = 'chunking' | 'qa' | 'register';

export function DataJobPanel({
  variant,
  chunkingModel = '',
  qaModel = '',
  embeddingLabel = '',
}: {
  variant: DataJobVariant;
  /**
   * ヘッダー（App）の「① チャンキング」で選んだモデル。
   * 空文字 = 未選択 =「サーバーの既定値を使う」（`ChunkingRequest.model` の既定）。
   */
  chunkingModel?: string;
  /**
   * ヘッダー（App）の「② Q/A 作成」で選んだモデル。
   * 空文字 = 未選択 =「サーバーの既定値を使う」（`QaGenerationRequest.model` の既定）。
   */
  qaModel?: string;
  /**
   * ③ Qdrant 登録の注記に出す Embedding の表示（`state/modelLabel.ts::embeddingLabel`）。
   * 空文字 = 未取得 = モデル名なしで注記する。
   */
  embeddingLabel?: string;
})
```

| Prop | 型 | 必須 | 既定値 | 説明 |
|---|---|:---:|---|---|
| `variant` | `DataJobVariant` | ✅ | — | フォームの中身と呼ぶ API を決める |
| `chunkingModel` | `string` | | `''` | ヘッダーの「① チャンキング」で選んだモデル。`ChunkingFormState.model` に入る |
| `qaModel` | `string` | | `''` | ヘッダーの「② Q/A 作成」で選んだモデル。`QaFormState.model` に入る |
| `embeddingLabel` | `string` | | `''` | ③ Qdrant 登録の注記に出す Embedding の表示（例: `gemini-embedding-001・3072 次元`）。値は `GET /api/model` の `embedding_model` / `embedding_dims` から `App` が組み立てる。空なら注記はモデル名なし |

### コールバックの契約

コールバック props は**なし**。親へ通知しない。

> `variant` は `DataJobKind` の部分集合（`'delete'` を除く）。削除は
> `CollectionPanel` が担当するため、このパネルは扱わない。

---

## 3. 状態管理

### 3.1 ローカル state（`useState`）

| 変数 | 型 | 初期値 | 更新契機 | 説明 |
|---|---|---|---|---|
| `dir` | `string` | `DEFAULT_DIR[variant]`（`'OUTPUT'` / `'output_chunked'` / `'qa_output'`） | セレクタ変更 | 入力ディレクトリ |
| `files` | `InputFileInfo[]` | `[]` | `useEffect`（dir 変更時） | ファイル候補 |
| `inputFile` | `string` | `''` | セレクタ変更 | `dir/name` 形式 |
| `outputDir` | `string` | `'output_chunked'` | 入力 | チャンク化の出力先 |
| `workers` | `number` | `8` | 入力 | 並列ワーカー数 |
| `blockSize` | `number` | `1000` | 入力 | ブロックサイズ（文字） |
| `textColumn` | `string` | `''` | 入力 | CSV のテキストカラム（空 = 自動検出） |
| `maxRows` | `string` | `''` | 入力 | 最大行数（空 = 全件）。**文字列で保持** |
| `combineRows` | `boolean` | `false` | チェックボックス | CSV 全行を結合 |
| `qaOutputDir` | `string` | `'qa_output'` | 入力 | Q/A CSV・JSON の出力先。**入れ子にしない**（§7） |
| `useCelery` | `boolean` | `false` | チェックボックス | Celery で並列生成（**ワーカーが要る**） |
| `concurrency` | `number` | `8` | 入力 | Celery の並列タスク数（**表示用**。起動コマンド `./start_celery.sh restart -c {concurrency}` に入る。実際の並列数はワーカー起動時の `-c`） |
| `analyzeCoverage` | `boolean` | `true` | チェックボックス | カバレージ分析を実行 |
| `collection` | `string` | `''` | 入力 / ファイル選択で補完 | 登録先コレクション名 |
| `recreate` | `boolean` | `false` | チェックボックス | **既存を作り直す（要承認）** |
| `batchSize` | `number` | `100` | 入力 | Embedding バッチサイズ |
| `embedWorkers` | `number` | `2` | 入力 | Embedding 並列数 |
| `maxDocs` | `string` | `''` | 入力 | 最大件数。**文字列で保持** |
| `verbose` | `boolean` | `true` | チェックボックス | 詳細ログ |
| `confirming` | `boolean` | `false` | 承認送信時 | 二重送信の防止 |

> ⚠️ **`maxRows` / `maxDocs` は `number` ではなく `string` で保持する。**
> `<input type="number">` は空欄のとき `''` を返し、`Number('')` は **`0`** になる。
> `number` で持つと空欄が「最大 0 件」という意図しない指定になるため、
> 文字列のまま持ち `toOptionalNumber()` で `null` に変換する。

### 3.2 reducer state（`useReducer`）

`state/dataReducer.ts` が SSE イベント列を畳み込む。**純関数・副作用ゼロ。**

| フィールド | 型 | 初期値 | 説明 |
|---|---|---|---|
| `jobId` | `string \| null` | `null` | 起動中ジョブの ID |
| `kind` | `DataJobKind` | `variant` | ステップ ID 集合の決定に使う |
| `phase` | `'idle' \| 'running' \| 'completed' \| 'failed'` | `'idle'` | 進行状態 |
| `steps` | `Record<string, DataStepState>` | 全 `pending` | ジョブ種別ごとのステップ |
| `intervention` | `InterventionInfo \| null` | `null` | HITL CONFIRM の承認待ち |
| `result` | `DataJobResult \| null` | `null` | 最終結果 |
| `error` | `string \| null` | `null` | エラーメッセージ |
| `logs` | `string[]` | `[]` | ステップに紐づかないログ |

#### アクション一覧

| アクション | ペイロード | 効果 |
|---|---|---|
| `started` | `jobId`, `kind` | 状態を初期化し `phase='running'` |
| `event` | `SupportEvent` | 種別に応じて steps / intervention / result を更新 |
| `confirm_sent` | — | `intervention` をクリア |
| `failed` | `message` | `phase='failed'` |
| `reset` | — | **種別を保ったまま**初期状態へ |

#### 状態遷移図

```mermaid
stateDiagram-v2
    [*] --> idle
    idle --> running: started
    running --> running: event(step/log)
    running --> completed: event(done)
    running --> failed: failed / event(error)
    completed --> running: started（再実行）
    failed --> running: started（再実行）
```

#### Support / Review の reducer との違い

| 観点 | `jobReducer` / `reviewReducer` | `dataReducer` |
|---|---|---|
| ステップ ID 集合 | 定数 1 種 | **`kind` から引く**（3 種） |
| 結果の型 | `SupportResult` / `ReviewResult` | `DataJobResult`（種別で形が違う） |
| `data` の扱い | 置換 | 置換（同じ） |
| 未知ステップ ID | 無視 | 無視（同じ） |

### 3.3 親から渡る状態（props 由来）

| 値 | 供給元 | 本コンポーネントでの扱い |
|---|---|---|
| `variant` | `DataPanel` の `sub` | 読み取りのみ。`kind` と既定ディレクトリを決める |

---

## 4. データフロー・副作用

### 4.1 副作用一覧（`useEffect`）

| # | 目的 | 依存配列 | クリーンアップ | 備考 |
|---|---|---|---|---|
| 1 | ファイル一覧の取得 | `[dir]` | `cancelled = true` を返す | 取得中に dir が変わったら結果を捨てる（古い応答で上書きしない） |
| 2 | **前回ジョブの再購読** ＋ SSE 購読の解除 | `[kind, subscribe]` | `cancelled = true` と `unsubscribeRef.current?.()` を返す | 再購読の前に存在確認する（下記） |

```tsx
// #1 — 競合状態の回避
useEffect(() => {
  let cancelled = false;
  void fetchInputFiles(dir)
    .then((response) => { if (!cancelled) setFiles(response.files); })
    .catch(() => { if (!cancelled) setFiles([]); });
  return () => { cancelled = true; };
}, [dir]);

// #2 — アンマウント時の購読解除
useEffect(() => () => unsubscribeRef.current?.(), []);
```

> ⚠️ **#1 の `cancelled` フラグは必須。** ディレクトリを素早く切り替えると、
> 遅い方の応答が後に届いて**古いディレクトリのファイル一覧で上書き**される。

### 4.1.1 タブを離れても進捗を失わない仕組み

タブ（サブタブ）はアンマウントで切り替わるため、離れると reducer 状態と
SSE 購読が破棄される。**ジョブはバックエンドで走り続けるのに `job_id` を失う**ので、
戻っても進捗を追えなかった。

これを `state/activeJobs.ts`（モジュールスコープの小さなストア）で解決している。

```tsx
// 起動時
rememberJob(kind, job_id);

// 再マウント時
const remembered = recallJob(kind);
if (!remembered) return () => unsubscribeRef.current?.();
void fetchDataJobStatus(remembered)
  .then(() => { dispatch({ type: 'started', jobId: remembered, kind }); subscribe(remembered); })
  .catch(() => forgetJob(kind));   // 404 = もう無い。黙って忘れる
```

| 論点 | 説明 |
|---|---|
| なぜ再購読だけで復元できるのか | `Job.stream_events()` は**常に index 0 からリプレイする**（`backend/app/core/jobs.py`）。購読し直せばステップもログも承認待ちも戻る |
| なぜ React の state ではないのか | 覚えたいのは「アンマウントされても消えない」情報なので、state では目的を果たせない |
| **なぜ SSE の前に存在確認するのか** | 完了ジョブは 50 件で GC される（`MAX_FINISHED_JOBS`）。消えた `job_id` に `EventSource` でつなぐと `onerror` が発火し、**「切断されました」という誤ったエラー**になる。先に `GET /api/data/result/{job_id}` を叩き、404 なら黙って忘れる |
| なぜ `sessionStorage` に置くのか（2026-12-21〜） | ページを再読み込みしても戻れるようにするため。以前はサーバー再起動でジョブが消え、かえって不整合を招くのでメモリだけにしていた。いまはジョブをサーバー側で保存するので（`backend/app/core/job_store.py`）、再起動のあとも同じ `job_id` で引ける。再起動の時点で実行中だったジョブは「中断」として終わっている（データ準備は続きから走らせない） |

> 完了後も記憶を残すのは意図的。タブを離れて戻ったときに**結果カードが見える**。

### 4.2 ジョブ起動から結果まで

```mermaid
flowchart LR
    F["フォーム送信"] --> B["buildChunkingParams<br>/ buildRegisterParams"]
    B --> P["POST /api/chunking/run<br>/ /api/qdrant/register"]
    P --> J["job_id"]
    J --> S["subscribeStream(job_id, ..., 'data')"]
    S --> E["SupportEvent"]
    E --> R["dataReducer"]
    R --> TL["Timeline"]
    R --> CM["ConfirmModal（recreate 時）"]
    R --> RES["結果カード"]
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class F,B,P,J,S,E,R,TL,CM,RES default
```

### 4.3 コレクション名の自動補完

```tsx
const selectFile = (path: string) => {
  setInputFile(path);
  if (variant === 'register' && collection.trim() === '') {
    setCollection(suggestCollectionName(path));
  }
};
```

| 条件 | 挙動 |
|---|---|
| 登録タブ かつ コレクション名が空 | ファイル名（拡張子なし）で補完 |
| 既に入力済み | **上書きしない**（ユーザーの入力を尊重） |
| チャンキングタブ | 何もしない |

`suggestCollectionName` は**サフィックス（`_anthropic` 等）を付けない**。
命名規約はプロジェクトによって違うため、ユーザーに決めさせる。

---

## 5. API 通信・SSE イベント

### 5.1 呼び出す API

| 関数 | メソッド | パス | 用途 |
|---|---|---|---|
| `fetchInputFiles` | GET | `/api/files?dir=` | 入力ファイル候補 |
| `fetchDataJobStatus` | GET | `/api/data/result/{job_id}` | 再購読前の存在確認 |
| `startChunking` | POST | `/api/chunking/run` | チャンク化ジョブの起動 |
| `startQaGeneration` | POST | `/api/qa/generate` | Q/A 生成ジョブの起動 |
| `startRegister` | POST | `/api/qdrant/register` | 登録ジョブの起動 |
| `subscribeStream` | GET(SSE) | `/api/data/stream/{job_id}` | 進捗の購読（`kind='data'`） |
| `confirmDataIntervention` | POST | `/api/data/confirm/{job_id}` | HITL 応答。送ったら `unsubscribeRef.current?.refresh()` でつなぎ直す |

### 5.2 SSE イベント種別

Support / Review と**完全に同一**（`SupportEvent` を共用）。

| type | 意味 | reducer の扱い |
|---|---|---|
| `step` | ステップの開始・終了・スキップ | `steps[id].status` / `data` を更新（**置換**） |
| `log` | 進捗ログ 1 行 | 該当ステップの `logs` へ。step 無しは `state.logs` へ |
| `intervention` | HITL CONFIRM 要求 | `intervention` を設定（モーダル表示） |
| `result` | 最終結果 | `result` を設定 |
| `error` | エラー | `phase='failed'` |
| `done` | 配信終了 | `phase='completed'`、`EventSource` を close |

#### 接続の見張りと張り直し（`state/streamWatch.ts`）

切断（`onerror`）や 60 秒の無音では `subscribeStream` が張り直し、リプレイ分は `seq` で読み飛ばす（2026-10-08〜）。
`dataReducer` に同じイベントは二度届かない。何も受け取れないまま 5 回失敗したときだけ `onError` が呼ばれ、
`dispatch({type:'failed'})` になる。きっかけは grace_v2_local のチャンク化で、38 分ログが出ない間に配信がエラーなしで止まったこと。
詳細は [`api/client.md`](api/client.md) §3.2・[`state/streamWatch.md`](state/streamWatch.md)。

### 5.3 ステップ ID（バックエンドと 1:1）

| variant | ステップ | バックエンド定義 |
|---|---|---|
| `chunking` | `load` / `chunk` / `save` | `CHUNKING_STEP_IDS` |
| `qa` | `load` / `generate` / `coverage` / `save` | `QA_STEP_IDS` |
| `register` | `prepare` / `confirm` / `embed` / `upsert` | `REGISTER_STEP_IDS` |

---

## 6. ユーザー操作フロー

### 6.1 イベントハンドラ一覧

| 要素 | イベント | ハンドラ | 効果 | 無効化条件 |
|---|---|---|---|---|
| ディレクトリセレクタ | `change` | `setDir` | ファイル一覧を取り直す | `running` |
| ファイルセレクタ | `change` | `selectFile` | 入力ファイル設定＋コレクション名補完 | `running` |
| 各入力欄 | `change` | 各 setter | ローカル state 更新 | `running` |
| `recreate` チェック | `change` | `setRecreate` | 承認が要る状態にする | `running` |
| 送信ボタン | `submit` | `submit(e)` | ジョブ起動 → SSE 購読 | `!canSubmit` |
| 承認ボタン | `click` | `respond(true)` | `confirmDataIntervention(.., true)` | `confirming` |
| 拒否ボタン | `click` | `respond(false)` | 同上（`false`） | `confirming` |

**送信ボタンの無効化条件**（`dataParams.ts` の純関数・テスト済み）:

| variant | 条件 |
|---|---|
| `chunking` | `running` または `inputFile` が空白のみ |
| `qa` | `running` または `inputFile` が空白のみ |
| `register` | `running` または `inputFile` が空白のみ または `collection` が空白のみ |

### 6.2 操作フロー図

```mermaid
flowchart TB
    S["ディレクトリを選ぶ"] --> F["ファイルを選ぶ"]
    F --> P["パラメータを調整"]
    P --> V{"送信可能?"}
    V -->|"いいえ"| P
    V -->|"はい"| Go["ジョブ起動 → SSE 購読"]
    Go --> RC{"recreate かつ既存あり?"}
    RC -->|"はい"| M["ConfirmModal で承認 / 拒否"]
    RC -->|"いいえ"| Run["そのまま実行"]
    M -->|"承認"| Run
    M -->|"拒否 / タイムアウト"| Cancel["実行されず中止<br>既存データは維持"]
    Run --> D["done → 結果カード"]
    Cancel --> D
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class S,F,P,V,Go,RC,M,Run,Cancel,D default
```

---

## 7. 型定義とバックエンド対応

| TS 型（`src/types.ts`） | 対応する Python | 定義元 |
|---|---|---|
| `ChunkingParams` | `ChunkingRequest` / `ChunkingParams` | `backend/app/schemas.py` / `core/data_jobs.py` |
| `QaParams` | `QaGenerationRequest` / `QaGenerationParams` | 同上 |
| `RegisterParams` | `RegisterRequest` / `RegisterParams` | 同上 |
| `InputFileInfo` | `InputFileInfo` | `backend/app/schemas.py` |
| `DataJobResult` | runner の戻り dict | `backend/app/core/data_jobs.py` |
| `DataJobKind` | `Job.kind` | `backend/app/core/jobs.py` |
| `SupportEvent` | SSE ペイロード | `backend/app/core/jobs.py` |
| `InterventionInfo` | intervention イベントの `data` | `backend/app/core/intervention_bridge.py` |

> ⚠️ **バックエンドのスキーマを変えたら、この表の TS 型も必ず追随させる。**
> `frontend` は blocking な CI ゲート（`tsc --noEmit`）なので、型がズレると
> **PR がマージできなくなる**。ただし `DataJobResult` はすべて optional なので、
> フィールド名の変更は型検査に引っかからない（画面に `-` が出るだけ）。

### Q/A の出力先を入れ子にしない

`GET /api/files`（`list_input_files()`）は `iterdir()` で**サブディレクトリを見ない**。
`qaOutputDir` の既定を `qa_output/pipeline` のような入れ子にすると、生成した
Q/A CSV が**「③ Qdrant 登録」のファイルセレクタに出てこない**。入力は `<select>` で
自由入力できないため、画面だけではパイプラインが繋がらなくなる。

### Q/A 生成のモデル既定がチャンク化と違う理由

| variant | 既定 | 理由 |
|---|---|---|
| `chunking` | `claude-haiku-5-5` | 文字列処理が主。軽量モデルで足りる |
| `qa` | `claude-sonnet-5-5` | 文章生成の比重が大きい。アプリ全体の既定（`config.py::ModelConfig.DEFAULT_MODEL`）に合わせる |

> ⚠️ **この既定値をフロントに持たない。** 実体は `backend/app/schemas.py` の
> `ChunkingRequest.model` / `QaGenerationRequest.model` にあり、画面は
> `GET /api/model` の `chunking_model` / `qa_model` を**ヘッダーの 2 つのセレクタ**
> （「① チャンキング」「② Q/A 作成」）の未選択時の値として表示するだけである
> （`state/headerModel.ts::headerSlots`）。未選択なら `buildChunkingParams` / `buildQaParams` が
> **`model` キーごと落として**送り、サーバー側の既定が効く
> （空文字を送ると 422。`state/dataParams.ts::modelOverride`）。
>
> ⚠️ **エージェントの既定（`ModelInfo.model`）を流用しないこと。** チャンク化で
> 実際に走るモデルとは違う。ヘッダーを工程ごとの 2 つに分けたのはこのため。

### Embedding プロバイダの固定

```typescript
provider: 'gemini',   // buildRegisterParams 内でハードコード
```

CLAUDE.md のプロバイダ方針により、**Embedding は Gemini**
（`GOOGLE_API_KEY`）で固定。モデル名は画面に持たず、サーバーの
`config.py::ModelConfig.EMBEDDING_MODEL`（`GET /api/model` の `embedding_model`）を
`embeddingLabel` prop で受け取って注記に出す。以前は `gemini-embedding-001` を直書きしていたため、
サーバー側を変えると表示だけが古いまま残る状態だった。
LLM 用途（Anthropic Claude）とは別系統なので、画面から切り替えさせない。

---

## 8. スタイル・アクセシビリティ

| 項目 | 内容 |
|---|---|
| スタイル方式 | プレーン CSS（`src/styles.css`） |
| 主要クラス | `.query-form`, `.query-row`, `.query-toggles`, `.grow`, `.file-meta`, `.danger-toggle`, `.notice`, `.error-banner`, `.running-banner`, `.answer-card`, `.metrics` |
| 破壊的トグル | `.danger-toggle`（`recreate` が ON のとき赤字＋太字） |
| ダークモード | 未対応 |

### アクセシビリティ・チェック

| 観点 | 状態 |
|---|---|
| フォーム要素に `label` が対応しているか | ✅ すべて `<label>` で包んでいる（暗黙の関連付け） |
| モーダルにフォーカストラップがあるか | ❌ `ConfirmModal` 側の未対応項目 |
| 状態表示が色のみに依存していないか（記号併用） | ✅ `recreate` は色に加えて「⚠️ 既存の同名コレクションを削除して作り直します」と文言で警告 |
| キーボードのみで送信・承認できるか | ✅ ネイティブ `<form>` / `<button>` / `<select>` / `<input>` のみ |
| 実行中であることが伝わるか | ✅ ボタン文言が「実行中…」に変わり、バナーも出る |
| 進捗が支援技術に伝わるか | ✅ `Timeline` が `aria-live="polite"` のライブ領域で**実行中のステップ名だけ**を読み上げる（ログ 1 行ごとに読み上げると実用にならないため） |
| エラーが支援技術に伝わるか | ✅ `.error-banner` に `role="alert"` |
| 必須項目が示されているか | ❌ `required` / `aria-required` を付けていない（送信ボタンの `disabled` のみ） |

> 上記 ❌ は既知の未対応。消さずに残す。

---

## 9. テスト

| テストファイル | 対象 | ケース数 | 実行 |
|---|---|:---:|---|
| `src/state/dataParams.test.ts` | パラメータ組み立て・送信可否・整形 | 35 | `npm test` |
| `src/state/dataReducer.test.ts` | SSE イベントの畳み込み | 24 | `npm test` |
| （本コンポーネントの専用テストなし） | — | — | — |

### テスト方針

- **ロジックを JSX の外へ出してテストする。** `buildChunkingParams` /
  `buildQaParams` / `buildRegisterParams` / `canSubmit*` / `toOptionalNumber` はすべて
  `state/dataParams.ts` の純関数で、`queryParams.ts` と同じ方式。
- 特に検証しているのは **空欄の数値が `0` にならないこと**
  （`toOptionalNumber('')` → `null`）。ここを間違えると「最大 0 件」で
  何も処理されないジョブが走る。
- `@testing-library/react` 未導入のため JSX のレンダリングテストは無く、
  `tsc --noEmit` でガードしている。
- CI では `npm run lint` → `npm test` → `npm run build` の順に実行され、
  **いずれも blocking**。

### 型検査で守れないこと

| 項目 | 状態 |
|---|:---:|
| `useEffect` #1 の `cancelled` フラグ漏れ | ❌ |
| `useEffect` #2 のクリーンアップ漏れ | ❌ |
| `rememberJob` の呼び忘れ（進捗が復元されない） | ❌ |
| `step.data` のキー名（バッジの表示） | ❌ `Record<string, unknown>` のため |

---

## 10. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-08-05 | 初版作成 |
| 1.1 | 2026-08-05 | タブ離脱時に進捗を失う不具合を修正（`activeJobs` による再購読）。`role="alert"` と `Timeline` のライブ領域を追加 |
| 1.2 | 2026-09-12 | **`variant='qa'`（Q/A 生成）を追加**。`useState` は 17 → 23（旧版の「× 13」は実装より古かった）、呼ぶ API は 2 → 3。出力先を入れ子にしない理由とモデル既定が違う理由を §7 に追記。テスト件数を実測値へ更新 |
| 1.3 | 2026-09-16 | **モデル欄を自由入力から `ModelSelect`（選択式）へ変更**。選択肢は `GET /api/models`、既定値は `GET /api/model` の `chunking_model` / `qa_model`。未選択は `model` キーごと省略して送るため、`canSubmitQa` の「モデル欄が空なら送信できない」条件を撤去した。`useState` は 23 → 25、`useEffect` は 2 → 3 |
| 1.4 | 2026-09-23 | **モデルの選択をヘッダー（`App`）へ移した。** フォーム内の `ModelSelect` 2 つと `model` / `qaModel` / `models` / `modelInfo` の state、モデル取得の `useEffect` を削除し、`chunkingModel` / `qaModel` prop（`App` → `DataPanel` 経由）を受け取るようにした。`useState` は 25 → 21、`useEffect` は 3 → 2 |
| 1.5 | 2026-09-23 | **詳細ログの既定を ON へ変更**（基本版 / GRACE-Support / GRACE-Review は `DEFAULT_QUERY_FORM` / `DEFAULT_REVIEW_FORM` の `verbose`、データ管理は `DataJobPanel` の `useState`） |
| 1.6 | 2026-09-24 | `a_react_page_md_format.md` v1.1 に追随（2026-09-24）。概要に「各責務対応のモジュール」（主な責務と 1:1）を追加し、`## 1.` を「アーキテクチャ構成図」として **1.1 システム全体での位置づけ（3 層）** と 1.2 コンポーネントツリー図の 2 枚構成にした。Mermaid の `classDef subgraphStyle` の欠落を補った |
| 1.7 | 2026-09-26 | Embedding を `gemini-embedding-2` へ変更し、モデル名の定義を `config.py::ModelConfig.EMBEDDING_MODEL` の 1 箇所へ集約（2026-09-26）。`embeddingLabel` prop を追加し、③ Qdrant 登録の注記のモデル名を API 由来にした（直書きをやめた） |
| 1.8 | 2026-09-26 | Embedding を `gemini-embedding-001` に戻したのに追随（2026-09-26。同日に一度 `gemini-embedding-2` へ変えたが、既存の Qdrant コレクションと grace_v2_local（同じ Qdrant を共用）をそのまま使うため戻した。定義は `config.py::ModelConfig.EMBEDDING_MODEL`） |
| 1.9 | 2026-10-08 | 軽量モデルを Haiku 4.5（`claude-haiku-4-5` / `claude-haiku-4-5-20251001`）から Claude Haiku 5.5（`claude-haiku-5-5`）へ変更したのに追随 |
| 1.10 | 2026-10-08 | 「Q/A 生成のモデル既定」の表の `qa` を実装（`QaGenerationRequest.model`）どおり `claude-sonnet-5` → `claude-sonnet-5-5` へ是正 |
| 1.11 | 2026-10-09 | Q/A 生成フォームから「1 回の生成で渡すチャンク数」（`batchChunks`）を削除。`QAPipeline` は同期でも Celery でもチャンク 1 件 = LLM 呼び出し 1 回で、この値を一度も使っていなかった（API の `batch_chunks` も同時に削除）。`useState` は 21 → 20。「並列タスク数」のラベルを「並列タスク数（ワーカーの -c）」とし、実際の並列数はワーカー起動時の `-c` で決まる旨の注記を足した |
| 1.12 | 2026-10-12 | テスト件数を 2026-10-12 の `npx vitest run` の実測へ更新（`dataParams` 34 → 35）。§5.2 に SSE の張り直し（2026-10-08 に移植した `subscribeStream` の挙動）の注記を追加 |
| 1.13 | 2026-12-21 | `activeJobs` の置き場所が `sessionStorage` になったのに追随し、§ の論点「なぜ `sessionStorage` にしないのか」を書き直した（ジョブをサーバー側で保存するようになったため。[`job_store.md`](../../backend/app/core/docs/job_store.md)） |
| 1.14 | 2026-12-22 | 承認・拒否を送った直後に、購読をつなぎ直すようにした（`StreamSubscription.refresh()`。承認待ちのあいだに backend が再起動すると切断が画面へ伝わらず、結果が出るまで約 40 秒「実行中…」のままだった。[`api/client.md`](api/client.md) §3.2） |
