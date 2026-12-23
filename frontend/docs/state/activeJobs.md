# activeJobs.ts - 実行中ジョブの job_id ストア ドキュメント

**Version 1.2** | 最終更新: 2026-12-23

---

## 目次

- [概要](#概要)
- [1. アーキテクチャ構成図](#1-アーキテクチャ構成図)
- [2. エクスポート一覧](#2-エクスポート一覧)
- [3. 判断の規則](#3-判断の規則)
- [4. テスト](#4-テスト)
- [5. 変更履歴](#5-変更履歴)

---

## 概要

| 項目 | 内容 |
|---|---|
| ファイル | `frontend/src/state/activeJobs.ts`（118 行） |
| 種別 | 純ロジック（モジュールスコープのストア ＋ `sessionStorage`） |
| 利用元 | `components/SupportPanel.tsx`（基本版・業界版） / `components/ReviewPanel.tsx` / `components/DataJobPanel.tsx` / `components/CollectionPanel.tsx` |
| 対応バックエンド | `backend/app/core/jobs.py`（`Job.stream_events()` が先頭からリプレイする）・`backend/app/core/job_store.py`（再起動しても同じ `job_id` で引ける） |

タブ（とデータ管理のサブタブ）は**アンマウントで切り替える**ので、離れるとパネルの reducer 状態と SSE 購読が消える。
ジョブはバックエンドで走り続けるが、`job_id` を失うと戻っても進捗を追えない。本モジュールが `job_id` をコンポーネントより長く覚えておき、
再マウント時に購読し直せるようにする（バックエンドはイベントを先頭からリプレイするので、タイムラインごと、承認待ちなら承認ダイアログも復元される）。

2026-12-21 から、覚える場所をブラウザの `sessionStorage`（ブラウザのタブごと。タブを閉じると消える）にした。ページを再読み込みしても戻る。
以前はメモリだけだった（サーバーを再起動するとジョブが消えたため）。いまはジョブをサーバー側で保存するので（[`job_store.md`](../../../backend/app/core/docs/job_store.md)）、再起動のあとも同じ `job_id` で引ける。

### 主な責務

- 起動したジョブの `job_id` を種別ごとに覚える（GRACE-Support の基本版・業界版、GRACE-Review、データ管理の 4 つ）
- 再マウント・再読み込みのときに、種別から `job_id`（と付帯情報）を引く
- ジョブが消えていた（50 件を超えて消えた・保存ファイルを消した）ときに捨てる
- `sessionStorage` が無い・書けないときは、メモリだけで覚える

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|---|---|---|
| 1 | `job_id` を覚える | `rememberJob` | 起動の直後に呼ぶ。同じ種別は上書き。Review は文書と題名も付帯情報として渡す |
| 2 | `job_id` を引く | `recallJob` / `recallJobContext` | マウント時の `useEffect` で呼び、あれば存在を確かめてから再購読する |
| 3 | 捨てる | `forgetJob` | `GET /api/{support,review,data}/result/{job_id}` が失敗した（ジョブが無い）とき・削除をやり直すとき |
| 4 | 置き場所を選ぶ | `setJobStorage`（テスト用）・内部の `memory` | 既定は `sessionStorage`。無ければ・書けなければメモリ |

> 📌 Review の文書は `sessionStorage` に残る（ブラウザのタブを閉じると消える）。指摘のハイライトに元の文書が要るが、API の結果には文書が入っていないため。

---

## 1. アーキテクチャ構成図

### 1.1 位置づけ

```mermaid
flowchart TB
    subgraph Users["利用元コンポーネント"]
        SP["SupportPanel.tsx<br>support-basic / support-vertical"]
        RP["ReviewPanel.tsx<br>review（文書も）"]
        DJ["DataJobPanel.tsx<br>chunking / qa / register"]
        CP["CollectionPanel.tsx<br>delete"]
    end
    subgraph Mod["state/activeJobs.ts"]
        Store["remember / recall / recallJobContext / forget"]
        Mem["memory（書けないとき）"]
    end
    subgraph Ext["外部"]
        SS["sessionStorage<br>grace.activeJob.（種別）"]
        Api["api/client.ts<br>fetchJobStatus / fetchDataJobStatus / subscribeStream"]
        Be["backend/app/core/jobs.py・job_store.py<br>保存・先頭からリプレイ"]
    end
    SP --> Store
    RP --> Store
    DJ --> Store
    CP --> Store
    Store --> SS
    Store --> Mem
    SP --> Api
    RP --> Api
    DJ --> Api
    CP --> Api
    Api --> Be
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class SP,RP,DJ,CP,Store,Mem,SS,Api,Be default
style Users fill:#1a1a1a,stroke:#fff,color:#fff
style Mod fill:#1a1a1a,stroke:#fff,color:#fff
style Ext fill:#1a1a1a,stroke:#fff,color:#fff
```

---

## 2. エクスポート一覧

```ts
export type ActiveJobKind = DataJobKind | 'support-basic' | 'support-vertical' | 'review';
export type JobContext = Record<string, string>;
export type { KeyValueStorage };   // state/browserStorage.ts

export function setJobStorage(next: KeyValueStorage | null): void   // テスト用
export function rememberJob(kind: ActiveJobKind, jobId: string, context?: JobContext): void
export function recallJob(kind: ActiveJobKind): string | undefined
export function recallJobContext(kind: ActiveJobKind): JobContext | undefined
export function forgetJob(kind: ActiveJobKind): void
export function clearAllJobs(): void   // テスト用
```

| 名前 | 種別 | 説明 |
|---|---|---|
| `ActiveJobKind` | 型 | 覚える単位。データ管理の 4 つ（`DataJobKind`）に `support-basic`・`support-vertical`・`review` を足した 7 つ |
| `JobContext` | 型 | `job_id` と一緒に覚える付帯情報（Review の `document` / `documentTitle`） |
| `KeyValueStorage` | 型 | `sessionStorage` と同じ形の最小のインターフェース（定義は [`browserStorage.md`](browserStorage.md)。再エクスポート） |
| `setJobStorage` | 関数 | 置き場所を差し替える（`null` でメモリだけ）。メモリの記録は捨てる（テストでは「再読み込み」の代わりになる） |
| `rememberJob` | 関数 | 種別 → `job_id`（と付帯情報）を記録する（上書き） |
| `recallJob` | 関数 | 記録が無ければ `undefined` |
| `recallJobContext` | 関数 | 付帯情報。渡していなければ `undefined` |
| `forgetJob` | 関数 | 記録を消す（メモリと置き場所の両方）。無い種別でも例外にしない |
| `clearAllJobs` | 関数 | 7 つすべてを消す（テストの `beforeEach` 用） |

置き場所のキーは `grace.activeJob.<種別>`、値は `{"jobId": "...", "context": {...}}` の JSON。

---

## 3. 判断の規則

### 3.1 使用例

`SupportPanel` / `ReviewPanel` と同じ順（起動 → 再読み込み → 戻って引く → 消えていたら捨てる）で呼ぶ。node には `sessionStorage` が無いので、同じ形の偽物を渡す。

```ts
import {
  forgetJob, recallJob, recallJobContext, rememberJob, setJobStorage, type KeyValueStorage,
} from './state/activeJobs';

// sessionStorage の代わり（node には無い）
const data = new Map<string, string>();
const fake: KeyValueStorage = {
  getItem: (k) => data.get(k) ?? null,
  setItem: (k, v) => { data.set(k, v); },
  removeItem: (k) => { data.delete(k); },
};
setJobStorage(fake);

rememberJob('support-vertical', 'job-1');                 // SupportPanel の submit 直後
rememberJob('review', 'job-2', { document: '今だけ半額！', documentTitle: '例文 A' });
setJobStorage(fake);                                     // ページの再読み込みの代わり（メモリを捨てる）
console.log(recallJob('support-vertical'));              // 再マウント時 → 存在確認のあと再購読
console.log(recallJobContext('review'));                 // Review は文書も戻す
console.log(recallJob('support-basic'));                 // 基本版は別に覚える
forgetJob('support-vertical');                           // GET /api/support/result が 404
console.log(recallJob('support-vertical'), recallJob('review'));
console.log([...data.keys()]);
```

```text
job-1
{ document: '今だけ半額！', documentTitle: '例文 A' }
undefined
undefined job-2
[ 'grace.activeJob.review' ]
```

> 📝 **確かめ方（2026-12-21）**: 上の例を esbuild で束ねて node で実行し、出力が一致することを確かめた。

### 3.2 規則

| 入力（呼び出し） | 結果 |
|---|---|
| `rememberJob(k, id)` のあと `recallJob(k)` | `id` |
| 一度も覚えていない種別を `recallJob` | `undefined` |
| 種別 A を覚えても種別 B は変わらない | 種別ごとに独立（7 つ。基本版と業界版も別） |
| 同じ種別をもう一度 `rememberJob` | 新しい `job_id` で上書き |
| `forgetJob(k)` のあと `recallJob(k)` | `undefined`（置き場所からも消える） |
| 覚えていない種別を `forgetJob` | 何もしない（例外にしない） |
| `forgetJob(A)` | B の記録は残る |
| 呼び出しをまたぐ | モジュールスコープなので残る（コンポーネントの寿命と無関係） |
| ページを再読み込みする（置き場所が `sessionStorage`） | 残る（置き場所から読み直す） |
| `rememberJob(k, id, ctx)` のあと `recallJobContext(k)` | `ctx`。渡していなければ `undefined` |
| 置き場所の値が壊れている（JSON でない・`jobId` が空） | 無かったことにする（`undefined`） |
| 置き場所に書けない（容量超過・`sessionStorage` が無い） | メモリだけで覚える（タブ切替では戻るが、再読み込みでは戻らない）。例外にしない |

---

## 4. テスト

| テストファイル | 対象 | 件数 | 実行 |
|---|---|---:|---|
| `src/state/activeJobs.test.ts` | §3.2 の規則（メモリだけの 8 件 ＋ `sessionStorage` の 8 件） | 16 | `npm test` |

件数は 2026-12-21 に `npx vitest run src/state/activeJobs.test.ts` で実測した。

---

## 5. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-10-12 | 新規作成（`a_react_page_md_format.md` §2.4 の軽量構成）。使用例は esbuild + node で実行して確かめた |
| 1.1 | 2026-12-21 | 覚える場所を `sessionStorage` にし（書けなければメモリ）、GRACE-Support（基本版・業界版）と GRACE-Review の種別、付帯情報（`recallJobContext`）、`setJobStorage` を足した（ジョブの保存にあわせて。[`job_store.md`](../../../backend/app/core/docs/job_store.md)）。使用例を書き直して実行した。テスト 8 → 16 件 |
| 1.2 | 2026-12-23 | `sessionStorage` の読み書きを `browserStorage.ts` へ切り出した（`formMemory` / `tabMemory` と共用。動きは同じ） |
