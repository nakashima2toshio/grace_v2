// 開いていたタブを覚えて、ページの再読み込みのあとに同じタブを開くためのストア。
//
// 2026-12-21 からジョブが再読み込みをまたぐようになったが、画面は必ず「基本版」から
// 始まっていたため、GRACE-Support の承認待ちが元のタブを開くまで見えなかった。
//
// 置き場所は `sessionStorage`（ブラウザのタブごと）。新しいブラウザのタブでは
// 既定のタブから始まる。タブ切替のあいだは React の state が持つので、メモリには置かない。
import { browserStorage, readItem, writeItem } from './browserStorage';

/** `main` = 画面上部の 4 タブ（App）/ `data` = データ管理の中のサブタブ（DataPanel）。 */
export type TabGroup = 'main' | 'data';

const PREFIX = 'grace.tab.';

/** 覚えたタブを引く。未記録、または `ids` に無い名前なら `fallback`。 */
export function recallTab<T extends string>(
  group: TabGroup,
  ids: readonly T[],
  fallback: T,
): T {
  const saved = readItem(browserStorage(), PREFIX + group);
  return ids.find((id) => id === saved) ?? fallback;
}

/** 開いたタブを覚える。 */
export function rememberTab(group: TabGroup, id: string): void {
  writeItem(browserStorage(), PREFIX + group, id);
}
