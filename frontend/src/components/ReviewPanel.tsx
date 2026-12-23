// GRACE-Review（文書 → 指摘）のタブ本体。
//
// 通信の形は Support と同じ（POST でジョブ起動 → SSE で進捗 → HITL 応答）。
// 違うのは結果の見せ方で、原文ハイライト（DocumentView）と指摘カード
// （FindingList）を左右に並べ、選択状態で相互にジャンプできるようにしている。
import { useCallback, useEffect, useReducer, useRef, useState } from 'react';
import {
  confirmReviewIntervention,
  fetchJobStatus,
  fetchRuleSets,
  startReview,
  subscribeStream,
  type StreamSubscription,
} from '../api/client';
import { forgetJob, recallJob, recallJobContext, rememberJob } from '../state/activeJobs';
import { metaErrorMessage } from '../state/metaFetch';
import { initialReviewState, reviewReducer } from '../state/reviewReducer';
import { isResultStale, STALE_RESULT_NOTICE } from '../state/staleResult';
import { useJobTiming } from '../state/useJobTiming';
import type { ReviewParams, RuleSetInfo } from '../types';
import { ConfirmModal } from './ConfirmModal';
import { JobFinishLine, JobStartLine } from './JobClock';
import { MetaErrorBanner } from './MetaErrorBanner';
import { DocumentView } from './DocumentView';
import { FindingList, FindingSummaryBar } from './FindingList';
import { ReviewForm } from './ReviewForm';
import { ReviewTimeline } from './ReviewTimeline';

export function ReviewPanel({
  model = '',
}: {
  /** ヘッダー（App）で選んだモデル。空文字 = サーバーの既定値。 */
  model?: string;
} = {}) {
  const [state, dispatch] = useReducer(reviewReducer, initialReviewState);
  // 開始・完了時刻。完了の記録は phase の決着を見て自動で入る（useJobTiming）。
  const [timing, beginTiming, observeTiming] = useJobTiming(state.phase);
  const [rulesets, setRulesets] = useState<RuleSetInfo[]>([]);
  // 取得に失敗した理由。null なら成功（または未取得）
  const [rulesetsError, setRulesetsError] = useState<string | null>(null);
  const [loadingRulesets, setLoadingRulesets] = useState(false);
  const [confirming, setConfirming] = useState(false);
  // 入力欄にいまある文書（結果が古いかの判定に使う。`state/staleResult.ts`）
  const [draftDocument, setDraftDocument] = useState<string | null>(null);
  const unsubscribeRef = useRef<StreamSubscription | null>(null);

  const loadRulesets = useCallback(() => {
    setLoadingRulesets(true);
    setRulesetsError(null);
    return fetchRuleSets()
      .then((list) => {
        setRulesets(list);
        setRulesetsError(null);
      })
      .catch((error: unknown) => {
        // 空配列に倒すのは正しいが、**理由を伝えないと「選べない」だけに見える**。
        setRulesets([]);
        setRulesetsError(metaErrorMessage(error, 'ルールセット'));
      })
      .finally(() => setLoadingRulesets(false));
  }, []);

  useEffect(() => {
    void loadRulesets();
    return () => unsubscribeRef.current?.();
  }, [loadRulesets]);

  const subscribe = useCallback((jobId: string) => {
    unsubscribeRef.current?.();
    unsubscribeRef.current = subscribeStream(
      jobId,
      (event) => {
        observeTiming(event);
        dispatch({ type: 'event', event });
      },
      (message) => dispatch({ type: 'failed', message }),
      'review',
    );
  }, []);

  // 再マウント時（タブ切替・ページの再読み込み）、前回のジョブが残っていれば購読し直す。
  // 指摘のハイライトには元の文書が要るが、API の結果には入らないので、
  // 起動のときに job_id と一緒に覚えた文書を使う（`state/activeJobs.ts`）。
  useEffect(() => {
    const remembered = recallJob('review');
    if (!remembered) return () => unsubscribeRef.current?.();

    let cancelled = false;
    void fetchJobStatus(remembered, 'review')
      .then(() => {
        if (cancelled) return;
        const context = recallJobContext('review');
        dispatch({
          type: 'started',
          jobId: remembered,
          document: context?.document ?? '',
          documentTitle: context?.documentTitle ?? '',
        });
        subscribe(remembered);
      })
      .catch(() => {
        // 404（50 件を超えて消えた・保存ファイルを消した）。黙って忘れて空の画面から始める
        if (!cancelled) forgetJob('review');
      });

    return () => {
      cancelled = true;
      unsubscribeRef.current?.();
    };
  }, [subscribe]);

  const submit = useCallback(async (params: ReviewParams) => {
    unsubscribeRef.current?.();
    // 起動 API を待たずにここで開始時刻を打つ。ユーザーが押した瞬間が「開始」。
    beginTiming();
    try {
      const { job_id } = await startReview(params);
      rememberJob('review', job_id, {
        document: params.document,
        documentTitle: params.document_title,
      });
      dispatch({
        type: 'started',
        jobId: job_id,
        document: params.document,
        documentTitle: params.document_title,
      });
      subscribe(job_id);
    } catch (error) {
      dispatch({
        type: 'failed',
        message: error instanceof Error ? error.message : String(error),
      });
    }
  }, [beginTiming, subscribe]);

  const respond = useCallback(
    async (approve: boolean) => {
      if (!state.jobId || !state.intervention) return;
      setConfirming(true);
      try {
        await confirmReviewIntervention(
          state.jobId,
          state.intervention.intervention_id,
          approve,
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

  const select = useCallback(
    (findingId: string | null) => dispatch({ type: 'select_finding', findingId }),
    [],
  );

  const result = state.result;
  const stale = isResultStale(state.document, draftDocument, state.phase === 'running');

  return (
    <>
      <p className="panel-lead">
        規程 RAG＋根拠検証（groundedness）で広告表示を点検し、条文つきの指摘を出します
      </p>

      <ReviewForm
        rulesets={rulesets}
        model={model}
        running={state.phase === 'running'}
        onSubmit={submit}
        onDocumentChange={setDraftDocument}
      />

      {rulesetsError && (
        <MetaErrorBanner
          message={rulesetsError}
          onRetry={() => void loadRulesets()}
          retrying={loadingRulesets}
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
          点検中… ステップ進捗は下のタイムラインに逐次表示されます
        </div>
      )}

      <ReviewTimeline state={state} />

      {result && stale && (
        <div className="warn-banner" role="status">
          ⚠️ {STALE_RESULT_NOTICE}
        </div>
      )}

      {result && (
        <div className={stale ? 'review-result review-result-stale' : 'review-result'}>
          <FindingSummaryBar summary={result.summary} />
          {/* 判定しなかった項目。指摘 0 件を「すべて確かめた」と読まれないよう必ず出す。 */}
          {result.review_notes?.map((note) => (
            <div key={note} className="warn-banner" role="status">
              ℹ️ {note}
            </div>
          ))}
          {result.security_notes?.map((note) => (
            <div key={note} className="warn-banner" role="alert">
              ⚠️ {note}
            </div>
          ))}
          {/* 打ち切りは「結果が不完全である」という重要な事実なので、
              出現を支援技術へ通知する（MetaErrorBanner と同じ扱い）。 */}
          {result.truncated && (
            <div className="warn-banner" role="alert">
              ⚠️ 文書が大きいため途中で打ち切りました（セグメント・判定回数・費用のどれかの上限）。
              分割して再実行してください。
            </div>
          )}
          <div className="review-panes">
            <DocumentView
              document={state.document}
              findings={result.findings}
              selectedFindingId={state.selectedFindingId}
              onSelect={select}
            />
            <FindingList
              findings={result.findings}
              selectedFindingId={state.selectedFindingId}
              onSelect={select}
            />
          </div>
          {result.action_result && (
            <p className="review-action-result">
              <strong>アクション:</strong> {result.action_result}
            </p>
          )}
          <p className="review-kpi">
            {result.segments_total} セグメント / 判定 {result.rules_evaluated} 回 / 検出{' '}
            {result.detected_raw} 件 → 採用 {result.findings.length} 件（抑止{' '}
            {result.summary.suppressed} / 救済 {result.rescued} / 強制 high{' '}
            {result.forced_high}）
          </p>
          <JobFinishLine timing={timing} />
        </div>
      )}

      {/* 失敗して結果が無いときも、決着した事実と所要時間は残す。 */}
      {!result && <JobFinishLine timing={timing} />}

      {state.intervention && (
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
