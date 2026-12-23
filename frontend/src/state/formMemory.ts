// フォームの入力内容を、コンポーネントの寿命より長く覚えておくストア。
//
// ## 何のためにあるか
//
// タブは**アンマウントで切り替える**（`App.tsx` の条件レンダリング）。
// これは離れた側の `EventSource` を `useEffect` のクリーンアップで確実に閉じるための
// 意図的な設計だが、副作用として `QueryForm` / `ReviewForm` の `useState` が
// すべて初期値へ戻ってしまう。
//
//   GRACE-Support でチェックを外す → GRACE-Review へ切替 → 戻る
//     → チェックが既定値に復帰し、入力した問い合わせ文まで消える
//
// 「設定したはずの値が勝手に戻る」のは、実行結果を左右する dry-run や
// Web フォールバックでは特に危険である（意図せず実行モードに戻る）。
//
// アンマウントは維持したまま、**入力内容だけをここに退避**して再マウント時に復元する。
// `activeJobs.ts`（実行中ジョブの job_id 保持）と同じ方針。
//
// ## なぜ React の状態でないのか
//
// 覚えておきたいのは「アンマウントされても消えない」情報なので、state では目的を果たせない。
// `App` まで持ち上げる案もあるが、フォームの項目をすべて `App` が知ることになり
// 「パネルが自分の状態を持つ」という設計を崩す。
//
// ## どこに覚えるか（2026-12-23〜）
//
// メモリに加えて、ブラウザの `sessionStorage`（ブラウザのタブごと。閉じると消える）にも置き、
// ページの再読み込みのあとに戻す。以前はメモリだけだったが、ジョブが再読み込みを
// またぐようになり（`activeJobs.ts`）、結果と承認ダイアログだけが戻って入力欄が空になる
// 食い違いが生まれた（GRACE-Review では「前にチェックした文書のもの」という誤った案内が出る。
// dry-run も OFF に戻る）。
//
// ⚠️ **注文番号とメールアドレスは `sessionStorage` に書かない**（個人情報）。メモリだけで覚える。

// ⚠️ モデルの選択はここに入れない。ヘッダー（App）のセレクタが持ち、App は
//    アンマウントされないので退避が要らない（state/headerModel.ts）。

import { browserStorage, readItem, removeItem, writeItem } from './browserStorage';

const PREFIX = 'grace.form.';

/** `sessionStorage` から戻す。値が無い・壊れているなら既定値、型の違う項目はその項目だけ既定値。 */
function load<T extends object>(name: string, defaults: T, skip: ReadonlyArray<keyof T> = []): T {
  let saved: Partial<Record<keyof T, unknown>> | null;
  try {
    saved = JSON.parse(readItem(browserStorage(), PREFIX + name) ?? 'null');
  } catch {
    saved = null;
  }
  if (typeof saved !== 'object' || saved === null) return defaults;
  const restored = { ...defaults };
  for (const key of Object.keys(defaults) as Array<keyof T>) {
    const value = saved[key];
    if (!skip.includes(key) && typeof value === typeof defaults[key]) {
      restored[key] = value as T[keyof T];
    }
  }
  return restored;
}

/** `skip` の項目を除いて `sessionStorage` に書く。 */
function save<T extends object>(name: string, state: T, skip: ReadonlyArray<keyof T> = []): void {
  const kept = { ...state };
  for (const key of skip) delete kept[key];
  writeItem(browserStorage(), PREFIX + name, JSON.stringify(kept));
}

// ---------------------------------------------------------------------------
// QueryForm（基本版 / GRACE-Support）
// ---------------------------------------------------------------------------

export interface QueryFormMemory {
  query: string;
  vertical: string;
  dryRun: boolean;
  verbose: boolean;
  useWeb: boolean;
  doAction: boolean;
  orderId: string;
  email: string;
}

/** `QueryForm` の `useState` 初期値と 1:1。ここを変えたら実装側も揃える。 */
export const DEFAULT_QUERY_FORM: QueryFormMemory = {
  query: '',
  vertical: '',
  // dry-run の既定は OFF（アクションは ⑥ の HITL CONFIRM で承認してから実行する）
  dryRun: false,
  // 詳細ログの既定は ON（ステップトレースで各段の判断根拠を追えるように）
  verbose: true,
  useWeb: true,
  doAction: true,
  orderId: '',
  email: '',
};

/**
 * 基本版と GRACE-Support は**別のタブ**なので、記憶も分ける。
 * 片方で dry-run を外したらもう片方も外れる、という挙動は意図に反する。
 */
export type QueryFormKey = 'basic' | 'vertical';

/** 個人情報なので `sessionStorage` に書かない項目（`job_store.py` が `identity` を保存しないのと同じ）。 */
const PERSONAL_FIELDS = ['orderId', 'email'] as const;

const queryForms = new Map<QueryFormKey, QueryFormMemory>();

/** 再マウント時に引く。未記録なら既定値。 */
export function recallQueryForm(key: QueryFormKey): QueryFormMemory {
  return queryForms.get(key) ?? load(key, DEFAULT_QUERY_FORM, PERSONAL_FIELDS);
}

/** 入力が変わるたびに退避する。 */
export function rememberQueryForm(key: QueryFormKey, state: QueryFormMemory): void {
  queryForms.set(key, state);
  save(key, state, PERSONAL_FIELDS);
}

// ---------------------------------------------------------------------------
// ReviewForm（GRACE-Review）
// ---------------------------------------------------------------------------

export interface ReviewFormMemory {
  document: string;
  title: string;
  ruleset: string;
  useWeb: boolean;
  dryRun: boolean;
  verbose: boolean;
  separatePage: boolean;
}

/** `ReviewForm` の `useState` 初期値と 1:1。 */
export const DEFAULT_REVIEW_FORM: ReviewFormMemory = {
  document: '',
  title: '',
  ruleset: 'ec_ad',
  // Web 裏取りの既定は OFF（2026-10-01 に ON から変更。API の `ReviewRequest.use_web` と同じ）。
  // 検索結果は一般的な解説記事や無関係な PDF が多く裏取りの価値が小さい一方、SerpAPI が
  // 15 秒以上かかることがあり、全体を最大 5 秒待たせる（docs/review_rag_rules_todo.md §3.1）。
  // 必要なときだけチェックを入れる。
  useWeb: false,
  // dry-run の既定は OFF（起票は ⑦ の HITL CONFIRM で承認してから実行する）
  dryRun: false,
  // 詳細ログの既定は ON（ステップトレースで各段の判断根拠を追えるように）
  verbose: true,
  // 「特商法の表記は別ページにある」の既定は OFF（判定を減らす設定なので、必要なときだけ入れる）
  separatePage: false,
};

let reviewForm: ReviewFormMemory | null = null;

export function recallReviewForm(): ReviewFormMemory {
  return reviewForm ?? load('review', DEFAULT_REVIEW_FORM);
}

export function rememberReviewForm(state: ReviewFormMemory): void {
  reviewForm = state;
  save('review', state);
}

// ---------------------------------------------------------------------------

/** テスト用。全消去。 */
export function clearFormMemory(): void {
  queryForms.clear();
  reviewForm = null;
  for (const name of ['basic', 'vertical', 'review']) removeItem(browserStorage(), PREFIX + name);
}
