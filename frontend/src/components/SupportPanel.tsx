// 問い合わせ → 回答 のタブ本体。**基本版タブと GRACE-Support タブで共用**する。
//
// 両者はまったく同じパイプライン（run_support_agent_core）を通り、違いは
// **業界特化（VerticalProfile）を使うかどうか**だけ。そのため画面を 2 つに
// 複製せず、`variant` で振り分ける。
//
//   variant="basic"    — 業界特化なし。vertical は常に null（素のパイプライン）
//   variant="vertical" — 業界プロファイル（gov / saas / ec）を選べる
//
// ⚠️ ここを 2 コンポーネントへ複製しないこと。同一パイプラインの画面が 2 つに
//    なると、README の操作対応表もテストも二重管理になる。
import { useCallback, useEffect, useReducer, useRef, useState } from 'react';
import {
  confirmIntervention,
  fetchJobStatus,
  fetchVerticals,
  startQuery,
  subscribeStream,
  type StreamSubscription,
} from '../api/client';
import { forgetJob, recallJob, rememberJob } from '../state/activeJobs';
import { interventionKind } from '../state/interventionKind';
import { initialJobState, jobReducer } from '../state/jobReducer';
import { metaErrorMessage } from '../state/metaFetch';
import { useJobTiming } from '../state/useJobTiming';
import type { QueryParams, VerticalInfo } from '../types';
import { AnswerCard } from './AnswerCard';
import { ConfirmModal } from './ConfirmModal';
import { JobFinishLine, JobStartLine } from './JobClock';
import { MetaErrorBanner } from './MetaErrorBanner';
import { QueryForm } from './QueryForm';
import { QuestionSelectModal } from './QuestionSelectModal';
import { StepTimeline } from './StepTimeline';

export type SupportVariant = 'basic' | 'vertical';

const LEAD: Record<SupportVariant, string> = {
  basic:
    '業界特化なしの素のパイプライン: 内部RAG＋出典 / Web裏取り・相互検証 / アクション＋HITL 承認',
  vertical:
    '内部RAG＋出典 / Web裏取り・相互検証 / アクション＋HITL 承認（業界プロファイル適用）',
};

export function SupportPanel({
  variant = 'vertical',
  model = '',
}: {
  variant?: SupportVariant;
  /** ヘッダー（App）で選んだモデル。空文字 = サーバーの既定値。 */
  model?: string;
}) {
  const [state, dispatch] = useReducer(jobReducer, initialJobState);
  // 開始・完了時刻。完了の記録は phase の決着を見て自動で入る（useJobTiming）。
  const [timing, beginTiming, observeTiming] = useJobTiming(state.phase);
  const [verticals, setVerticals] = useState<VerticalInfo[]>([]);
  // 取得に失敗した理由。null なら成功（または未取得）。
  // ⚠️ **握りつぶさない**。以前は空配列に倒すだけで、バックエンドが落ちていても
  //    「選択肢が（なし）しか無い」としか見えず、原因がユーザーに伝わらなかった。
  const [verticalsError, setVerticalsError] = useState<string | null>(null);
  const [loadingVerticals, setLoadingVerticals] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const unsubscribeRef = useRef<StreamSubscription | null>(null);
  const showVertical = variant === 'vertical';
  // 実行中のジョブを覚えておく単位（基本版と業界版は別々に覚える。`state/activeJobs.ts`）
  const jobKind = variant === 'basic' ? 'support-basic' : 'support-vertical';

  const loadVerticals = useCallback(() => {
    setLoadingVerticals(true);
    setVerticalsError(null);
    return fetchVerticals()
      .then((list) => {
        setVerticals(list);
        setVerticalsError(null);
      })
      .catch((error: unknown) => {
        // 空配列に倒すのは正しい（古い選択肢を残すより安全）。
        // 足りていなかったのは「なぜ空なのか」を伝えること。
        setVerticals([]);
        setVerticalsError(metaErrorMessage(error, '業界プロファイル'));
      })
      .finally(() => setLoadingVerticals(false));
  }, []);

  useEffect(() => {
    // 基本版は業界プロファイルを使わないので取得しない。
    if (!showVertical) return () => unsubscribeRef.current?.();
    void loadVerticals();
    return () => unsubscribeRef.current?.();
  }, [showVertical, loadVerticals]);

  const subscribe = useCallback((jobId: string) => {
    unsubscribeRef.current?.();
    unsubscribeRef.current = subscribeStream(
      jobId,
      (event) => {
        observeTiming(event);
        dispatch({ type: 'event', event });
      },
      (message) => dispatch({ type: 'failed', message }),
      'support',
    );
  }, []);

  // 再マウント時（タブ切替・ページの再読み込み）、前回のジョブが残っていれば購読し直す。
  // イベントは先頭からリプレイされるので、タイムライン・承認ダイアログ・結果が戻る。
  // **SSE へつなぐ前に存在を確かめる**（消えた job_id に直接つなぐと「切断されました」の
  // 誤ったエラーになる。DataJobPanel と同じ形）。
  useEffect(() => {
    const remembered = recallJob(jobKind);
    if (!remembered) return () => unsubscribeRef.current?.();

    let cancelled = false;
    void fetchJobStatus(remembered, 'support')
      .then(() => {
        if (cancelled) return;
        dispatch({ type: 'started', jobId: remembered });
        subscribe(remembered);
      })
      .catch(() => {
        // 404（50 件を超えて消えた・保存ファイルを消した）。黙って忘れて空の画面から始める
        if (!cancelled) forgetJob(jobKind);
      });

    return () => {
      cancelled = true;
      unsubscribeRef.current?.();
    };
  }, [jobKind, subscribe]);

  const submit = useCallback(async (params: QueryParams) => {
    unsubscribeRef.current?.();
    // 起動 API を待たずにここで開始時刻を打つ。ユーザーが押した瞬間が「開始」。
    beginTiming();
    try {
      const { job_id } = await startQuery(params);
      rememberJob(jobKind, job_id);
      dispatch({ type: 'started', jobId: job_id });
      subscribe(job_id);
    } catch (error) {
      dispatch({
        type: 'failed',
        message: error instanceof Error ? error.message : String(error),
      });
    }
  }, [beginTiming, jobKind, subscribe]);

  const respond = useCallback(
    async (approve: boolean, selectedOption: string | null = null) => {
      if (!state.jobId || !state.intervention) return;
      setConfirming(true);
      try {
        await confirmIntervention(
          state.jobId, state.intervention.intervention_id, approve, selectedOption,
        );
        dispatch({ type: 'confirm_sent' });
        unsubscribeRef.current?.refresh();   // 切断に気づいていなくても、結果をすぐ受け取る
      } catch (error) {
        dispatch({
          type: 'failed',
          message: error instanceof Error ? error.message : String(error),
        });
      } finally {
        setConfirming(false);
      }
    },
    [state.jobId, state.intervention],
  );

  return (
    <>
      <p className="panel-lead">{LEAD[variant]}</p>

      <QueryForm
        verticals={verticals}
        model={model}
        running={state.phase === 'running'}
        onSubmit={submit}
        showVertical={showVertical}
        multiline={variant === 'basic'}
      />

      {verticalsError && (
        <MetaErrorBanner
          message={verticalsError}
          onRetry={() => void loadVerticals()}
          retrying={loadingVerticals}
        />
      )}
      {state.error && (
        <div className="error-banner" role="alert">
          {state.error}
        </div>
      )}
      <JobStartLine timing={timing} />

      {state.phase === 'running' && !state.intervention && (
        <div className="running-banner">
          実行中… ステップ進捗は下のタイムラインに逐次表示されます
        </div>
      )}

      <StepTimeline state={state} />
      {/* 完了行は回答カードの末尾に出す。**失敗時はカード自体が無い**ので、
          そのときだけパネル直下へ出す（決着したのに時刻が消える、を防ぐ）。 */}
      {state.result ? (
        <AnswerCard result={state.result} timing={timing} />
      ) : (
        <JobFinishLine timing={timing} />
      )}

      {/* 承認待ちは 2 種類ある。どちらかは reason/options から純関数で判定する
          （state/interventionKind.ts）。既定は従来のアクション承認。 */}
      {state.intervention && interventionKind(state.intervention) === 'question' && (
        <QuestionSelectModal
          intervention={state.intervention}
          submitting={confirming}
          onRespond={respond}
        />
      )}
      {state.intervention && interventionKind(state.intervention) === 'action' && (
        <ConfirmModal
          intervention={state.intervention}
          actionStep={state.steps.action}
          submitting={confirming}
          onRespond={respond}
        />
      )}
    </>
  );
}
