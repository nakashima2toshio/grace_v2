// ブラウザの `sessionStorage` への入口。`activeJobs` / `formMemory` / `tabMemory` が使う。
//
// `sessionStorage` はブラウザのタブごとで、ページを再読み込みしても残り、タブを閉じると消える。
// 無い環境（vitest の node）や、参照・読み書きが例外になる環境（ブラウザの設定・容量超過）でも
// 画面を壊さないよう、ここで例外を受け止める。

/** `sessionStorage` と同じ形の最小のインターフェース（テストで差し替える）。 */
export interface KeyValueStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

/** 使える `sessionStorage`。無ければ null。 */
export function browserStorage(): KeyValueStorage | null {
  try {
    return typeof sessionStorage === 'undefined' ? null : sessionStorage;
  } catch {
    // 一部のブラウザ設定では参照だけで例外になる
    return null;
  }
}

/** 読む。無い・読めないときは null。 */
export function readItem(storage: KeyValueStorage | null, key: string): string | null {
  try {
    return storage?.getItem(key) ?? null;
  } catch {
    return null;
  }
}

/** 消す。失敗しても何もしない。 */
export function removeItem(storage: KeyValueStorage | null, key: string): void {
  try {
    storage?.removeItem(key);
  } catch {
    /* 何もしない */
  }
}

/** 書く。書けなければ、前に書いた古い値を消して false（古い値が戻るのを防ぐ）。 */
export function writeItem(storage: KeyValueStorage | null, key: string, value: string): boolean {
  if (!storage) return false;
  try {
    storage.setItem(key, value);
    return true;
  } catch {
    removeItem(storage, key);
    return false;
  }
}
