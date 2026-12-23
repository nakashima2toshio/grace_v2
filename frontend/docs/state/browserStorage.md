# browserStorage.ts - sessionStorage への入口 ドキュメント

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
| ファイル | `frontend/src/state/browserStorage.ts`（52 行） |
| 種別 | 純ロジック（ブラウザ API の薄い包み） |
| 利用元 | `state/activeJobs.ts` / `state/formMemory.ts` / `state/tabMemory.ts` |
| 対応バックエンド | なし |

`sessionStorage` はブラウザのタブごとで、ページを再読み込みしても残り、タブを閉じると消える。無い環境（vitest の node）や、
参照・読み書きが例外になる環境（ブラウザの設定・容量超過）があるので、例外をここで受け止めて画面を壊さない。

### 主な責務

- 使える `sessionStorage` を返す（無ければ `null`）
- 例外を出さずに読み・書き・削除する

### 各責務対応のモジュール

| # | 責務 | 対応モジュール | 説明 |
|---|---|---|---|
| 1 | 置き場所を得る | `browserStorage` / `KeyValueStorage` | 型はテストで代わりを渡すための最小の形 |
| 2 | 読み・書き・削除 | `readItem` / `writeItem` / `removeItem` | 書けなければ `false` を返し、前に書いた値も消す |

---

## 1. アーキテクチャ構成図

### 1.1 位置づけ

```mermaid
flowchart TB
    subgraph Users["利用元モジュール"]
        AJ["activeJobs.ts"]
        FM["formMemory.ts"]
        TM["tabMemory.ts"]
    end
    subgraph Mod["state/browserStorage.ts"]
        Fn["browserStorage / readItem / writeItem / removeItem"]
    end
    subgraph Ext["外部"]
        SS["ブラウザの sessionStorage"]
    end
    AJ --> Fn
    FM --> Fn
    TM --> Fn
    Fn --> SS
classDef default fill:#000,stroke:#fff,color:#fff
classDef subgraphStyle fill:#1a1a1a,stroke:#fff,color:#fff
class AJ,FM,TM,Fn,SS default
style Users fill:#1a1a1a,stroke:#fff,color:#fff
style Mod fill:#1a1a1a,stroke:#fff,color:#fff
style Ext fill:#1a1a1a,stroke:#fff,color:#fff
```

---

## 2. エクスポート一覧

```ts
export interface KeyValueStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}
export function browserStorage(): KeyValueStorage | null
export function readItem(storage: KeyValueStorage | null, key: string): string | null
export function removeItem(storage: KeyValueStorage | null, key: string): void
export function writeItem(storage: KeyValueStorage | null, key: string, value: string): boolean
```

---

## 3. 判断の規則

### 3.1 使用例

書けるとき、途中で書けなくなったとき、置き場所が無いときの 3 通り。

```ts
import { browserStorage, readItem, writeItem, type KeyValueStorage } from '../../src/state/browserStorage';

const data = new Map<string, string>();
let full = false;
const storage: KeyValueStorage = {
  getItem: (k) => data.get(k) ?? null,
  setItem: (k, v) => {
    if (full) throw new Error('QuotaExceededError');
    data.set(k, v);
  },
  removeItem: (k) => void data.delete(k),
};

console.log(writeItem(storage, 'k', '1'), readItem(storage, 'k'));
full = true;                                                          // 容量超過
console.log(writeItem(storage, 'k', '2'), readItem(storage, 'k'));    // 古い 1 も残さない
console.log(writeItem(null, 'k', '3'), readItem(null, 'k'), typeof browserStorage());
```

```text
true 1
false null
false null object
```

> 📝 **確かめ方（2026-12-23）**: 上の例を esbuild で束ねて node で実行し、出力が一致することを確かめた。

### 3.2 規則

| 入力 | 結果 |
|---|---|
| `sessionStorage` が無い・参照で例外 | `browserStorage()` は `null` |
| `storage` が `null` | `readItem` は `null`、`writeItem` は `false`、`removeItem` は何もしない |
| 読み・削除で例外 | `readItem` は `null`、`removeItem` は何もしない |
| 書き込みで例外（容量超過など） | `false`。**同じキーの古い値も消す**（再読み込みで古い値が戻るのを防ぐ） |

---

## 4. テスト

専用のテストは無い。`activeJobs.test.ts`（書けないとき・壊れた値）・`formMemory.test.ts`（書けないとき）・`tabMemory.test.ts`（すべて例外）が、
使う側から §3.2 の規則を確かめている。

---

## 5. 変更履歴

| バージョン | 日付 | 変更内容 |
|---|---|---|
| 1.0 | 2026-12-23 | 新規作成。`activeJobs.ts` の中にあった処理を切り出した。使用例は esbuild + node で実行して確かめた |
