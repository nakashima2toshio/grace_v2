// 実行中ジョブの job_id を、コンポーネントの寿命より長く覚えておくストア。
//
// ## 何のためにあるか
//
// タブ（およびサブタブ）は**アンマウントで切り替える**設計なので、離れると
// パネルの reducer 状態と SSE 購読が破棄される。ジョブ自体はバックエンドで
// 走り続けるが、`job_id` を失うため戻っても進捗を追えなかった。
//
// ここに `job_id` を残しておけば、再マウント時に購読し直せる。
// `Job.stream_events()` は**常にイベントを先頭からリプレイする**
// （`backend/app/core/jobs.py`）ので、再購読するだけでタイムラインごと
// （承認待ちならダイアログも）復元される。
//
// ## どこに覚えるか（2026-12-21〜）
//
// ブラウザの `sessionStorage`（ブラウザのタブごと。タブを閉じると消える）。
// ページを再読み込みしても残る。以前はメモリだけだった。サーバーを再起動すると
// ジョブが消え、覚えた job_id が不整合を招くためである。いまはジョブを
// サーバー側で保存する（`backend/app/core/job_store.py`）ので、再起動のあとも
// 同じ job_id で引ける。それでも見つからないとき（50 件を超えて消えた・保存ファイルを
// 消した）は、呼び出し側が 404 を見て `forgetJob` する。
//
// `sessionStorage` が無い・書けない（容量超過など）ときは、メモリだけで覚える
// （今までと同じ動き）。vitest の node 環境にも `sessionStorage` は無い。
//
// ## なぜ React の状態でないのか
//
// 覚えておきたいのは「アンマウントされても消えない」情報なので、
// state に置くと目的を果たせない。`App` まで持ち上げる案もあるが、
// 進捗の所有者はパネル側という設計を崩したくないため、
// モジュールスコープの小さなストアにしてある。
import type { DataJobKind } from '../types';

/** 覚える単位。データ管理の 4 つに、基本版・業界版・Review を足した 7 つ。 */
export type ActiveJobKind = DataJobKind | 'support-basic' | 'support-vertical' | 'review';

/**
 * job_id と一緒に覚える付帯情報。
 * GRACE-Review は、指摘のハイライトに元の文書が要る（API の結果には文書が入らない）ので、
 * ここに文書と題名を置く。
 */
export type JobContext = Record<string, string>;

/** `sessionStorage` と同じ形の最小のインターフェース（テストで差し替える）。 */
export interface KeyValueStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

const PREFIX = 'grace.activeJob.';

interface Entry {
  jobId: string;
  context?: JobContext;
}

/** 書けなかったとき・`sessionStorage` が無いときの置き場所。 */
const memory = new Map<ActiveJobKind, Entry>();

function browserStorage(): KeyValueStorage | null {
  try {
    return typeof sessionStorage === 'undefined' ? null : sessionStorage;
  } catch {
    // 一部のブラウザ設定では参照だけで例外になる
    return null;
  }
}

let storage: KeyValueStorage | null = browserStorage();

/** テスト用。保存先を差し替える（null でメモリだけ）。 */
export function setJobStorage(next: KeyValueStorage | null): void {
  storage = next;
  memory.clear();
}

function parse(raw: string | null): Entry | undefined {
  if (!raw) return undefined;
  try {
    const value = JSON.parse(raw) as Partial<Entry>;
    return typeof value.jobId === 'string' && value.jobId ? (value as Entry) : undefined;
  } catch {
    return undefined; // 壊れた値は無かったことにする
  }
}

function read(kind: ActiveJobKind): Entry | undefined {
  const inMemory = memory.get(kind);
  if (inMemory) return inMemory;
  if (!storage) return undefined;
  try {
    return parse(storage.getItem(PREFIX + kind));
  } catch {
    return undefined;
  }
}

/** ジョブを起動したら覚える。`context` は一緒に戻したい値（Review の文書など）。 */
export function rememberJob(kind: ActiveJobKind, jobId: string, context?: JobContext): void {
  const entry: Entry = context ? { jobId, context } : { jobId };
  memory.delete(kind);
  if (storage) {
    try {
      storage.setItem(PREFIX + kind, JSON.stringify(entry));
      return;
    } catch {
      // 容量超過など。メモリだけで覚える（再読み込みでは消えるが、タブ切替では戻る）
      try {
        storage.removeItem(PREFIX + kind);
      } catch {
        /* 何もしない */
      }
    }
  }
  memory.set(kind, entry);
}

/** 再マウント時に引く。無ければ undefined。 */
export function recallJob(kind: ActiveJobKind): string | undefined {
  return read(kind)?.jobId;
}

/** 一緒に覚えた付帯情報を引く。無ければ undefined。 */
export function recallJobContext(kind: ActiveJobKind): JobContext | undefined {
  return read(kind)?.context;
}

/** ジョブが消えていた（50 件を超えて消えた・保存ファイルを消した）ときに捨てる。 */
export function forgetJob(kind: ActiveJobKind): void {
  memory.delete(kind);
  if (!storage) return;
  try {
    storage.removeItem(PREFIX + kind);
  } catch {
    /* 何もしない */
  }
}

const ALL_KINDS: ActiveJobKind[] = [
  'chunking', 'qa', 'register', 'delete', 'support-basic', 'support-vertical', 'review',
];

/** テスト用。全消去。 */
export function clearAllJobs(): void {
  for (const kind of ALL_KINDS) forgetJob(kind);
}
