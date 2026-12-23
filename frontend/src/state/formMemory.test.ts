import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  DEFAULT_QUERY_FORM,
  DEFAULT_REVIEW_FORM,
  clearFormMemory,
  recallQueryForm,
  recallReviewForm,
  rememberQueryForm,
  rememberReviewForm,
} from './formMemory';

describe('QueryForm の記憶', () => {
  beforeEach(() => {
    clearFormMemory();
  });

  it('未記録なら既定値（初回マウントは素の状態から始まる）', () => {
    expect(recallQueryForm('basic')).toEqual(DEFAULT_QUERY_FORM);
    expect(recallQueryForm('vertical')).toEqual(DEFAULT_QUERY_FORM);
  });

  it('**チェックを変えた状態が残る**（タブを戻しても既定へ復帰しない）', () => {
    rememberQueryForm('vertical', {
      ...DEFAULT_QUERY_FORM,
      dryRun: true,
      useWeb: false,
      doAction: false,
      verbose: false,
    });

    const restored = recallQueryForm('vertical');
    expect(restored.dryRun).toBe(true);
    expect(restored.useWeb).toBe(false);
    expect(restored.doAction).toBe(false);
    // 詳細ログの既定は ON なので、外した状態が残ることを確かめる
    expect(restored.verbose).toBe(false);
  });

  it('**入力したテキストも残る**（問い合わせ文・識別子）', () => {
    rememberQueryForm('vertical', {
      ...DEFAULT_QUERY_FORM,
      query: '返品したい',
      vertical: 'ec',
      orderId: '1001',
      email: 'a@example.com',
    });

    expect(recallQueryForm('vertical')).toMatchObject({
      query: '返品したい',
      vertical: 'ec',
      orderId: '1001',
      email: 'a@example.com',
    });
  });

  it('**基本版と GRACE-Support は独立している**（片方の設定が漏れない）', () => {
    rememberQueryForm('basic', { ...DEFAULT_QUERY_FORM, dryRun: true });

    // 基本版で dry-run を入れても、GRACE-Support 側は既定（OFF）のまま
    expect(recallQueryForm('basic').dryRun).toBe(true);
    expect(recallQueryForm('vertical').dryRun).toBe(false);
  });

  it('同じキーへの再保存は上書き（最後の入力が勝つ）', () => {
    rememberQueryForm('basic', { ...DEFAULT_QUERY_FORM, query: '古い' });
    rememberQueryForm('basic', { ...DEFAULT_QUERY_FORM, query: '新しい' });
    expect(recallQueryForm('basic').query).toBe('新しい');
  });

  it('既定値オブジェクトは書き換わらない（recall の結果を直接変更しても汚染しない）', () => {
    // recall は未記録時に共有の DEFAULT を返す。呼び出し側は state 初期値としてしか
    // 使わない前提だが、万一 remember 経由で戻ってきても DEFAULT が壊れないこと
    rememberQueryForm('basic', { ...recallQueryForm('basic'), dryRun: true });
    expect(DEFAULT_QUERY_FORM.dryRun).toBe(false);
  });
});

describe('ReviewForm の記憶', () => {
  beforeEach(() => {
    clearFormMemory();
  });

  it('未記録なら既定値（ruleset は ec_ad・Web 裏取りは OFF）', () => {
    expect(recallReviewForm()).toEqual(DEFAULT_REVIEW_FORM);
    expect(DEFAULT_REVIEW_FORM.ruleset).toBe('ec_ad');
    // API（ReviewRequest.use_web の既定 False）と揃える。2026-10-01 に ON から変更
    expect(DEFAULT_REVIEW_FORM.useWeb).toBe(false);
  });

  it('**チェックの変更が残る**（dry-run を入れたまま戻ってこられる）', () => {
    rememberReviewForm({
      ...DEFAULT_REVIEW_FORM,
      useWeb: false,
      dryRun: true,
      verbose: false,
    });

    expect(recallReviewForm()).toMatchObject({
      useWeb: false,
      dryRun: true,
      verbose: false,
    });
  });

  it('**貼り付けた文書が消えない**（これが失われるのが一番痛い）', () => {
    const document = '当社の美容液は業界No.1の実力です。';
    rememberReviewForm({ ...DEFAULT_REVIEW_FORM, document, title: '化粧品LP案' });

    expect(recallReviewForm().document).toBe(document);
    expect(recallReviewForm().title).toBe('化粧品LP案');
  });

  it('選んだ ruleset が残る', () => {
    rememberReviewForm({ ...DEFAULT_REVIEW_FORM, ruleset: 'other' });
    expect(recallReviewForm().ruleset).toBe('other');
  });
});

describe('clearFormMemory', () => {
  it('両方まとめて消える（テストの独立性のため）', () => {
    rememberQueryForm('basic', { ...DEFAULT_QUERY_FORM, query: 'x' });
    rememberQueryForm('vertical', { ...DEFAULT_QUERY_FORM, query: 'y' });
    rememberReviewForm({ ...DEFAULT_REVIEW_FORM, document: 'z' });

    clearFormMemory();

    expect(recallQueryForm('basic')).toEqual(DEFAULT_QUERY_FORM);
    expect(recallQueryForm('vertical')).toEqual(DEFAULT_QUERY_FORM);
    expect(recallReviewForm()).toEqual(DEFAULT_REVIEW_FORM);
  });
});

describe('既定値がコンポーネントの初期値と一致していること', () => {
  // ここがずれると「初回だけ違う値で始まる」という分かりにくいバグになる。
  // QueryForm.tsx / ReviewForm.tsx の useState 初期値と 1:1 で対応させる。
  it('QueryForm: dry-run OFF・Web ON・アクション ON・詳細ログ ON', () => {
    expect(DEFAULT_QUERY_FORM).toEqual({
      query: '',
      vertical: '',
      dryRun: false,
      verbose: true,
      useWeb: true,
      doAction: true,
      orderId: '',
      email: '',
    });
  });

  it('ReviewForm: ruleset=ec_ad・Web OFF・dry-run OFF・詳細ログ ON・別ページ OFF', () => {
    expect(DEFAULT_REVIEW_FORM).toEqual({
      document: '',
      title: '',
      ruleset: 'ec_ad',
      useWeb: false,
      dryRun: false,
      verbose: true,
      separatePage: false,
    });
  });
});

describe('ページの再読み込みをまたぐ（sessionStorage・2026-12-23〜）', () => {
  // 再読み込み = モジュールが読み込み直されてメモリが空になり、sessionStorage だけが残る。
  // vi.resetModules() で読み込み直して、それと同じ状態を作る。
  const data = new Map<string, string>();
  let failWrites = false;
  const fake = {
    getItem: (key: string) => data.get(key) ?? null,
    setItem: (key: string, value: string) => {
      if (failWrites) throw new Error('QuotaExceededError');
      data.set(key, value);
    },
    removeItem: (key: string) => {
      data.delete(key);
    },
  };
  const loadPage = async () => {
    vi.resetModules();
    return import('./formMemory');
  };

  beforeEach(() => {
    data.clear();
    failWrites = false;
    vi.stubGlobal('sessionStorage', fake);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('**質問文・業界・dry-run などのチェックが戻る**', async () => {
    const before = await loadPage();
    before.rememberQueryForm('vertical', {
      ...DEFAULT_QUERY_FORM,
      query: 'ログインできません', vertical: 'saas',
      dryRun: true, useWeb: false, doAction: false, verbose: false,
    });

    const after = await loadPage();
    expect(after.recallQueryForm('vertical')).toEqual({
      ...DEFAULT_QUERY_FORM,
      query: 'ログインできません', vertical: 'saas',
      dryRun: true, useWeb: false, doAction: false, verbose: false,
    });
    // 基本版には漏れない
    expect(after.recallQueryForm('basic')).toEqual(DEFAULT_QUERY_FORM);
  });

  it('**注文番号とメールアドレスはブラウザに保存しない**（タブ切替でだけ戻る）', async () => {
    const before = await loadPage();
    before.rememberQueryForm('vertical', {
      ...DEFAULT_QUERY_FORM, query: '返品したい', orderId: '1001', email: 'a@example.com',
    });
    expect(before.recallQueryForm('vertical')).toMatchObject({ orderId: '1001', email: 'a@example.com' });
    const written = [...data.values()].join();
    expect(written).toContain('返品したい'); // 保存そのものはされている
    expect(written).not.toContain('1001');
    expect(written).not.toContain('a@example.com');

    const after = await loadPage();
    expect(after.recallQueryForm('vertical')).toMatchObject({ query: '返品したい', orderId: '', email: '' });
  });

  it('**GRACE-Review の文書・題名・設定が戻る**', async () => {
    const form = {
      document: '今だけ半額！', title: '例文 A', ruleset: 'other',
      useWeb: true, dryRun: true, verbose: false, separatePage: true,
    };
    (await loadPage()).rememberReviewForm(form);
    expect((await loadPage()).recallReviewForm()).toEqual(form);
  });

  it('壊れた値は無かったことにし、足りない・型の違う項目だけ既定値にする', async () => {
    data.set('grace.form.basic', '{not json');
    data.set('grace.form.vertical', '{"query":"残る","dryRun":"yes","orderId":"1001","unknown":1}');
    data.set('grace.form.review', 'null');
    const page = await loadPage();
    expect(page.recallQueryForm('basic')).toEqual(DEFAULT_QUERY_FORM);
    expect(page.recallQueryForm('vertical')).toEqual({ ...DEFAULT_QUERY_FORM, query: '残る' });
    expect(page.recallReviewForm()).toEqual(DEFAULT_REVIEW_FORM);
  });

  it('書けないときはメモリだけで覚え、前に書いた古い入力を戻さない', async () => {
    const before = await loadPage();
    before.rememberReviewForm({ ...DEFAULT_REVIEW_FORM, document: '古い文書' });
    failWrites = true;
    before.rememberReviewForm({ ...DEFAULT_REVIEW_FORM, document: '新しい文書' });
    expect(before.recallReviewForm().document).toBe('新しい文書');
    expect((await loadPage()).recallReviewForm()).toEqual(DEFAULT_REVIEW_FORM);
  });

  it('clearFormMemory は保存先からも消す', async () => {
    const page = await loadPage();
    page.rememberQueryForm('basic', { ...DEFAULT_QUERY_FORM, query: 'x' });
    page.rememberReviewForm({ ...DEFAULT_REVIEW_FORM, document: 'z' });
    expect(data.size).toBe(2);
    page.clearFormMemory();
    expect(data.size).toBe(0);
  });
});
