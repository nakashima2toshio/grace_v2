import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import {
  clearAllJobs,
  forgetJob,
  type KeyValueStorage,
  recallJob,
  recallJobContext,
  rememberJob,
  setJobStorage,
} from './activeJobs';

/** sessionStorage の代わり（node 環境には無い）。 */
function fakeStorage(): KeyValueStorage & { data: Map<string, string> } {
  const data = new Map<string, string>();
  return {
    data,
    getItem: (key) => data.get(key) ?? null,
    setItem: (key, value) => {
      data.set(key, value);
    },
    removeItem: (key) => {
      data.delete(key);
    },
  };
}

describe('activeJobs', () => {
  beforeEach(() => {
    setJobStorage(null);
    clearAllJobs();
  });

  it('覚えた job_id を引ける', () => {
    rememberJob('chunking', 'job1');
    expect(recallJob('chunking')).toBe('job1');
  });

  it('覚えていない種別は undefined', () => {
    expect(recallJob('register')).toBeUndefined();
  });

  it('**種別ごとに独立している**（チャンク化と登録を同時に走らせられる）', () => {
    rememberJob('chunking', 'job1');
    rememberJob('register', 'job2');
    rememberJob('delete', 'job3');

    expect(recallJob('chunking')).toBe('job1');
    expect(recallJob('register')).toBe('job2');
    expect(recallJob('delete')).toBe('job3');
  });

  it('同じ種別を再実行したら上書きされる', () => {
    rememberJob('chunking', 'job1');
    rememberJob('chunking', 'job2');
    expect(recallJob('chunking')).toBe('job2');
  });

  it('forget すると引けなくなる（GC 済みジョブの後始末）', () => {
    rememberJob('delete', 'job1');
    forgetJob('delete');
    expect(recallJob('delete')).toBeUndefined();
  });

  it('覚えていない種別を forget しても落ちない', () => {
    expect(() => forgetJob('register')).not.toThrow();
  });

  it('forget は他の種別に影響しない', () => {
    rememberJob('chunking', 'job1');
    rememberJob('delete', 'job2');
    forgetJob('delete');

    expect(recallJob('chunking')).toBe('job1');
    expect(recallJob('delete')).toBeUndefined();
  });

  it('**モジュールスコープなので呼び出しをまたいで残る**', () => {
    // これが目的そのもの。React の state だとアンマウントで消えてしまう
    rememberJob('chunking', 'survives');
    const readInAnotherScope = () => recallJob('chunking');
    expect(readInAnotherScope()).toBe('survives');
  });
});

describe('activeJobs（sessionStorage に覚える・2026-12-21〜）', () => {
  let storage: ReturnType<typeof fakeStorage>;

  beforeEach(() => {
    storage = fakeStorage();
    setJobStorage(storage);
  });

  afterEach(() => {
    setJobStorage(null);
  });

  it('**ページを再読み込みしても残る**（保存先から読み直す）', () => {
    rememberJob('support-vertical', 'job1');
    setJobStorage(storage); // 再読み込みの代わり: メモリを捨てて、同じ保存先から読む
    expect(recallJob('support-vertical')).toBe('job1');
    expect(storage.data.get('grace.activeJob.support-vertical')).toBe('{"jobId":"job1"}');
  });

  it('**7 つを別々に覚える**（基本版・業界版・Review・データ管理の 4 つ）', () => {
    const kinds = [
      'support-basic', 'support-vertical', 'review', 'chunking', 'qa', 'register', 'delete',
    ] as const;
    kinds.forEach((kind, i) => rememberJob(kind, `job${i}`));
    kinds.forEach((kind, i) => expect(recallJob(kind)).toBe(`job${i}`));
    forgetJob('support-basic');
    expect(recallJob('support-basic')).toBeUndefined();
    expect(recallJob('support-vertical')).toBe('job1');
  });

  it('Review の文書と題名も一緒に覚えて戻せる', () => {
    rememberJob('review', 'job1', { document: '今だけ半額！', documentTitle: '例文 A' });
    setJobStorage(storage);
    expect(recallJobContext('review')).toEqual({ document: '今だけ半額！', documentTitle: '例文 A' });
  });

  it('付帯情報を渡さなければ undefined', () => {
    rememberJob('support-basic', 'job1');
    expect(recallJobContext('support-basic')).toBeUndefined();
  });

  it('forget すると保存先からも消える', () => {
    rememberJob('review', 'job1', { document: 'x', documentTitle: '' });
    forgetJob('review');
    expect(storage.data.size).toBe(0);
    expect(recallJob('review')).toBeUndefined();
  });

  it('壊れた値は無かったことにする', () => {
    storage.data.set('grace.activeJob.review', '{not json');
    storage.data.set('grace.activeJob.qa', '{"jobId":""}');
    expect(recallJob('review')).toBeUndefined();
    expect(recallJob('qa')).toBeUndefined();
  });

  it('**書けないとき（容量超過）はメモリだけで覚える**（タブ切替では戻る）', () => {
    const full: KeyValueStorage = {
      getItem: () => null,
      setItem: () => {
        throw new Error('QuotaExceededError');
      },
      removeItem: () => {},
    };
    setJobStorage(full);
    expect(() => rememberJob('review', 'job1', { document: 'とても長い文書' })).not.toThrow();
    expect(recallJob('review')).toBe('job1');
    expect(recallJobContext('review')).toEqual({ document: 'とても長い文書' });
  });

  it('同じ種別を再実行したら上書きされる（メモリに残った古い値より新しい値）', () => {
    const full: KeyValueStorage = {
      getItem: (key) => storage.getItem(key),
      setItem: () => {
        throw new Error('QuotaExceededError');
      },
      removeItem: (key) => storage.removeItem(key),
    };
    setJobStorage(full);
    rememberJob('review', 'old'); // メモリに入る
    setJobStorage(storage);       // 書けるようになった（メモリは捨てる）
    rememberJob('review', 'new');
    expect(recallJob('review')).toBe('new');
  });
});
