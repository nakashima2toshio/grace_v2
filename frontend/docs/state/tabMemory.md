# tabMemory.ts - 開いていたタブの記憶 ドキュメント

**Version 1.0** | 最終更新: 2026-12-23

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
| ファイル | `frontend/src/state/tabMemory.ts`（28 行） |
| 種別 | 純ロジック（`sessionStorage` への読み書き） |
| 利用元 | `App.tsx`（上の 4 タブ）/ `components/DataPanel.tsx`（データ管理のサブタブ） |
| 対応バックエンド | なし |

ジョブは 2026-12-21 からページの再読み込みをまたぐようになったが、画面は必ず「基本版」から始まっていたため、
GRACE-Support の承認待ちが元のタブを開くまで見えなかった。開いていたタブを覚えて、再読み込みのあとに同じタブから始める。

### 主な責務

- 開いたタブを、上の 4 タブとデータ管理のサブタブで別々に覚える
- 覚えたタブを引く（未記録・無くなった名前なら既定のタブ）

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|---|---|---|
| 1 | 覚える | `rememberTab` | `tab` / `sub` が変わるたびに `useEffect` から呼ぶ。書けなくても例外にしない |
| 2 | 引く | `recallTab` | `useState` の遅延初期化で 1 回だけ呼ぶ |

---

## 1. アーキテクチャ構成図

### 1.1 位置づけ

```mermaid
flowchart TB
    subgraph Users["利用元コンポーネント"]
        App["App.tsx<br>main"]
        DP["DataPanel.tsx<br>data"]
    end
    subgraph Mod["state/tabMemory.ts"]
        Fn["recallTab / rememberTab"]
    end
    subgraph Ext["外部"]
        SS["sessionStorage<br>grace.tab.main / grace.tab.data"]
    end
    App --> Fn
    DP --> Fn
    Fn -->|"state/browserStorage.ts 経由"| SS
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class App,DP,Fn,SS default
style Users fill:#1a1a1a,stroke:#fff,color:#fff
style Mod fill:#1a1a1a,stroke:#fff,color:#fff
style Ext fill:#1a1a1a,stroke:#fff,color:#fff
```

---

## 2. エクスポート一覧

```ts
export type TabGroup = 'main' | 'data';
export function recallTab<T extends string>(group: TabGroup, ids: readonly T[], fallback: T): T
export function rememberTab(group: TabGroup, id: string): void
```

---

## 3. 判断の規則

### 3.1 使用例

`App` と同じ順（起動 → タブを開く → 再読み込み）で呼ぶ。node には `sessionStorage` が無いので、同じ形の代わりを置く。

```ts
import { recallTab, rememberTab } from '../../src/state/tabMemory';

const data = new Map<string, string>();
Object.assign(globalThis, {
  sessionStorage: {
    getItem: (k: string) => data.get(k) ?? null,
    setItem: (k: string, v: string) => void data.set(k, v),
    removeItem: (k: string) => void data.delete(k),
  },
});
const TABS = ['basic', 'support', 'review', 'data'] as const;

console.log(recallTab('main', TABS, 'basic'));       // 未記録 → 既定
rememberTab('main', 'support');                      // GRACE-Support を開いた
console.log(recallTab('main', TABS, 'basic'));       // 再読み込みのあと
console.log(recallTab('data', ['chunking', 'qa'] as const, 'chunking'));   // サブタブは別に覚える
rememberTab('main', 'removed-tab');
console.log(recallTab('main', TABS, 'basic'));       // 無い名前 → 既定
```

```text
basic
support
chunking
basic
```

> 📝 **確かめ方（2026-12-23）**: 上の例を esbuild で束ねて node で実行し、出力が一致することを確かめた。

### 3.2 規則

| 入力（呼び出し） | 結果 |
|---|---|
| 未記録（新しいブラウザのタブ） | `fallback`（`App` は `basic`、`DataPanel` は `chunking`） |
| `rememberTab(g, id)` のあと `recallTab(g, …)` | `id` |
| `'main'` と `'data'` | 独立 |
| 覚えた名前が `ids` に無い（タブを廃止した） | `fallback`（何も表示されない画面にしない） |
| `sessionStorage` が無い・例外になる | 覚えず `fallback`。例外にしない |

---

## 4. テスト

| テストファイル | 対象 | 件数 | 実行 |
|---|---|---:|---|
| `src/state/tabMemory.test.ts` | §3.2 の規則 | 5 | `npm test` |

件数は 2026-12-23 に `npx vitest run` で実測した。

---

## 5. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-12-23 | 新規作成。使用例は esbuild + node で実行して確かめた |
