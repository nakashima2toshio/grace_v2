import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const TABS = ['basic', 'support', 'review', 'data'] as const;

describe('tabMemory（開いていたタブを覚える）', () => {
  const data = new Map<string, string>();
  const fake = {
    getItem: (key: string) => data.get(key) ?? null,
    setItem: (key: string, value: string) => {
      data.set(key, value);
    },
    removeItem: (key: string) => {
      data.delete(key);
    },
  };
  // ページの再読み込み = モジュールを読み込み直す（メモリは空・sessionStorage は残る）
  const loadPage = async () => {
    vi.resetModules();
    return import('./tabMemory');
  };

  beforeEach(() => {
    data.clear();
    vi.stubGlobal('sessionStorage', fake);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('未記録なら既定のタブ（新しいブラウザのタブは今までどおり始まる）', async () => {
    expect((await loadPage()).recallTab('main', TABS, 'basic')).toBe('basic');
  });

  it('**再読み込みしても同じタブが開く**', async () => {
    (await loadPage()).rememberTab('main', 'support');
    expect((await loadPage()).recallTab('main', TABS, 'basic')).toBe('support');
  });

  it('上のタブとデータ管理のサブタブは別々に覚える', async () => {
    const page = await loadPage();
    page.rememberTab('main', 'data');
    page.rememberTab('data', 'collections');
    expect(page.recallTab('main', TABS, 'basic')).toBe('data');
    expect(page.recallTab('data', ['chunking', 'collections'] as const, 'chunking')).toBe('collections');
  });

  it('無くなったタブの名前なら既定のタブに戻す（何も表示されない画面にしない）', async () => {
    data.set('grace.tab.main', 'removed-tab');
    expect((await loadPage()).recallTab('main', TABS, 'basic')).toBe('basic');
  });

  it('sessionStorage が使えなくても例外にしない', async () => {
    const broken = () => {
      throw new Error('denied');
    };
    vi.stubGlobal('sessionStorage', { getItem: broken, setItem: broken, removeItem: broken });
    const page = await loadPage();
    expect(() => page.rememberTab('main', 'support')).not.toThrow();
    expect(page.recallTab('main', TABS, 'basic')).toBe('basic');
  });
});
