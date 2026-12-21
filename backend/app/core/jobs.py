# backend/app/core/jobs.py
"""エージェント実行のジョブ管理（インメモリ）。

1 リクエスト = 1 ジョブ。ジョブはワーカースレッドで**実行関数（runner）**を呼び、
進捗イベントを蓄積する。SSE 購読者はイベント列を先頭から追いかける
（再接続・途中購読でも全イベントをリプレイできる）。ローカル開発用の
シングルプロセス前提。

## 保存（2026-12-21〜・設計: `backend/app/core/docs/job_store.md`）

`JobManager(store=JobStore(...))` にすると、ジョブの記録・進捗・結果を SQLite に書く。
再起動のあとも `get()` が保存から読み出し、`recover()`（アプリの起動時に 1 回）が
実行中のまま止まったジョブを「中断」（`failed`）として閉じる。`store=None` なら保存しない。

GRACE-Support ⑥ の承認だけは、スレッドを止めて待たない（段階 B）。runner が
`DeferredAction` を返したら、承認待ちを置いて（保存先があれば保存もして）スレッドを終える。
承認・拒否・期限切れのどれか 1 つが来たときに、承認待ちを**取り出せた 1 回だけ**
`resume_support_action()` で ⑥ を閉じる（アクションの実行は最多 1 回）。

## runner 注入方式（設計: `backend/app/core/docs/core_process_flow.md` §3.2）

当初は `run_support_agent_core` を直接呼んでいたが、GRACE-Review（文書レビュー）を
同じジョブ基盤へ乗せるため、実行関数を差し替え可能にした。

    runner(params, emit, confirm) -> Optional[Dict[str, Any]]

`start()` は runner 省略時、`params` の型から `_RUNNERS` を引いて既定 runner を
解決する。**`api/support.py` の `job_manager.start(JobParams(...))` は無変更で動く。**

runner の登録は `register_runner()` で行う。Support の runner は本モジュールが
自分で登録し、Review の runner は `review_agent.py` が import 時に登録する
（`ReviewParams` を構築するには `review_agent` の import が必要なため、
登録漏れは構造的に起きない）。この形にすることで `jobs.py` は Review 側の
モジュールを一切知らずに済み、循環 import も発生しない。
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from backend.app.core.intervention_bridge import (
    DEFAULT_CONFIRM_TIMEOUT,
    InterventionBridge,
)
from backend.app.core.job_store import JobStore, StoredCheckpoint, StoredJob
from backend.app.core.support_agent import (
    ConfirmFn,
    DeferredAction,
    EmitFn,
    SupportEvent,
    result_to_dict,
    resume_support_action,
    run_support_agent_core,
)

logger = logging.getLogger(__name__)

# 完了済みジョブをメモリに保持する上限（超えたら古い完了ジョブから破棄）。保存の上限も同じ。
MAX_FINISHED_JOBS = 50

# 再起動の時点で実行中だったジョブに足すイベントの文（`recover()`）
INTERRUPTED_MESSAGE = "❌ サーバーが再起動したため、この実行は中断しました。もう一度実行してください。"

# ジョブの実行関数。戻り dict がそのまま `Job.result` になる（None = 失敗）。
JobRunner = Callable[[Any, EmitFn, ConfirmFn], Optional[Dict[str, Any]]]

# params の型 → (runner, kind) の登録テーブル。register_runner() で登録する。
_RUNNERS: Dict[type, Tuple[JobRunner, str]] = {}


def register_runner(params_type: type, runner: JobRunner, kind: str) -> None:
    """params の型に対する既定 runner を登録する。

    Args:
        params_type: `start()` へ渡されるパラメータの型（`JobParams` 等）
        runner: `(params, emit, confirm) -> Optional[dict]`
        kind: ジョブ種別のラベル（ログ・スレッド名・`Job.kind` に使う）
    """
    _RUNNERS[params_type] = (runner, kind)


def _resolve_runner(params: Any) -> Tuple[JobRunner, str]:
    """params の型から既定 runner を解決する。未登録なら TypeError。"""
    for params_type, entry in _RUNNERS.items():
        if isinstance(params, params_type):
            return entry
    raise TypeError(
        f"未登録の params 型です: {type(params).__name__}。"
        "register_runner() で登録するか、start(params, runner=...) を使ってください。"
    )


@dataclass
class JobParams:
    """POST /api/support/query のパラメータ（CLI 引数と 1:1 対応）。"""

    query: str
    vertical: Optional[str] = None
    # 使用する LLM。None は「設定の既定値（config/grace_config.yml の llm.model）」。
    # 値が入るのは UI のモデルセレクタで明示的に選んだときだけ。
    model: Optional[str] = None
    dry_run: bool = True
    use_web: bool = True
    do_action: bool = True
    verbose: bool = False
    # 本人確認の識別子（CLI の --identity KEY=VALUE 相当）。
    # None は「提示なし」。照合されるのは require_identity のプロファイルのときだけで、
    # さらに dry_run=True ではデモ照合が値を見ないため、実照合は
    # 「ec ＋ dry_run=False ＋ SUPPORT_IDENTITY_FILE 設定」の経路に限られる。
    identity: Optional[Dict[str, str]] = None


# SSE の keepalive（新イベントが `poll_timeout` 秒来ないときに送る）。3 つのストリームで共用する。
#
# ⚠️ **コメント行（`: keepalive`）にしないこと。** コメントは EventSource が捨てるので
# JS から見えず、フロントの見張り（`frontend/src/state/streamWatch.ts`）が
# 「生きているが静かな接続」と「黙って止まった接続」を区別できない。
# 名前付きイベントにすれば `addEventListener('keepalive')` だけが受け取り、
# `onmessage`（進捗イベント）には混ざらない。
#
# 経緯（2026-10-08・姉妹リポジトリ grace_v2_local で発生）: チャンク化の Step 2 が 38 分ログを
# 出さない間に画面への配信が黙って止まり、処理は終わっているのに画面だけ途中で固まった。
SSE_KEEPALIVE = "event: keepalive\ndata: {}\n\n"


def done_event(job: "Job") -> Dict[str, Any]:
    """SSE の終端イベント（番兵）を組み立てる。3 つのストリームで共用する。

    ⚠️ **`ts` と `started_at` を必ず載せる。** フロントは実行の開始・完了時刻を
    サーバ時計から取る（`frontend/src/state/elapsed.ts`）。この 2 つが無いと
    完了時刻が永久に埋まらず、「完了 … ／ 所要 …」の行がまるごと消える。

    - `started_at` は **POST を受け付けた時刻**（`Job.created_at`）。
      「最初のイベントが出た時刻」ではないのが重要で、受付から最初のイベントまでに
      planner / executor の生成で待ちが入る。そこを所要時間から落とすと、
      利用者が実際に待った時間より短く見える。
    - `ts` は完了時刻。`finish()` が入れた `finished_at` をそのまま返す。
    """
    return {
        "type": "done",
        "status": job.status,
        "ts": job.finished_at,
        "started_at": job.created_at,
    }


@dataclass
class Job:
    """実行中/完了のジョブ。イベント列と最終結果を保持する。

    `params` の型はジョブ種別によって異なる（`JobParams` / `ReviewParams` 等）ため
    `Any`。どの runner で実行するかは `runner` / `kind` が保持する。
    """

    job_id: str
    params: Any
    kind: str = "support"              # "support" / "review" / …
    runner: Optional[JobRunner] = None
    status: str = "running"            # running / completed / failed
    events: List[Dict[str, Any]] = field(default_factory=list)
    result: Optional[Dict[str, Any]] = None
    created_at: float = field(default_factory=time.time)
    finished_at: Optional[float] = None
    cond: threading.Condition = field(default_factory=threading.Condition)
    bridge: Optional[InterventionBridge] = None
    store: Optional[JobStore] = None   # 保存先（None なら保存しない）

    def emit(self, event: SupportEvent) -> None:
        """コアからの進捗イベントを蓄積し、SSE 購読者を起こす（保存先があれば書く）。"""
        with self.cond:
            record = {"seq": len(self.events), "ts": time.time(), **asdict(event)}
            self.events.append(record)
            if self.store is not None:
                self.store.append_event(self.job_id, record)
            self.cond.notify_all()

    def finish(self, status: str, result: Optional[Dict[str, Any]] = None) -> None:
        with self.cond:
            finished_at = time.time()
            # 先に保存し、あとでメモリを書き換える。`done`（= status が running 以外）は
            # 錠を取らずに読まれるので、逆順だと「終わったのに保存はまだ実行中」の隙ができる。
            if self.store is not None:
                self.store.finish(
                    self.job_id, status, result, finished_at, keep=MAX_FINISHED_JOBS
                )
            self.result = result
            self.finished_at = finished_at
            self.status = status
            self.cond.notify_all()

    @classmethod
    def from_stored(cls, stored: StoredJob, store: Optional[JobStore]) -> "Job":
        """保存から読み出した 1 件を `Job` に組み立てる（runner は無い）。

        `params` は保存した dict のまま（型は戻さない。読み出したジョブを実行し直すことはない）。
        """
        return cls(
            job_id=stored.job_id, params=stored.params, kind=stored.kind,
            status=stored.status, events=list(stored.events), result=stored.result,
            created_at=stored.created_at, finished_at=stored.finished_at, store=store,
        )

    @property
    def done(self) -> bool:
        return self.status != "running"

    def stream_events(self, poll_timeout: float = 15.0) -> Iterator[Optional[Dict[str, Any]]]:
        """イベントを先頭から順に返すブロッキングイテレータ。

        新イベントが `poll_timeout` 秒来ない場合は None を返す
        （SSE 側は keepalive コメントを送って接続維持する）。
        ジョブ完了かつ全イベント配信済みで終了する。
        """
        index = 0
        while True:
            with self.cond:
                if index >= len(self.events) and not self.done:
                    self.cond.wait(timeout=poll_timeout)
                if index < len(self.events):
                    event = self.events[index]
                    index += 1
                else:
                    if self.done:
                        return
                    event = None  # タイムアウト → keepalive
            yield event


@dataclass
class _Parked:
    """GRACE-Support ⑥ の承認待ち（段階 B）。メモリ上の写し。保存先にも同じものを置く。"""

    intervention_id: str
    deadline: float
    payload: Dict[str, Any]
    timer: Optional[threading.Timer] = None


class JobManager:
    """ジョブの生成・参照・HITL 応答の注入を担う（スレッドセーフ）。

    Args:
        store: 保存先。None なら保存しない（メモリだけ。再起動で消える）。
    """

    def __init__(self, store: Optional[JobStore] = None):
        self._jobs: Dict[str, Job] = {}
        self._lock = threading.Lock()
        self.store = store
        # ⑥ の承認待ち（job_id → _Parked）。取り出しは _lock の中で 1 回だけ
        self._parked: Dict[str, _Parked] = {}

    def start(
        self,
        params: Any,
        runner: Optional[JobRunner] = None,
        kind: Optional[str] = None,
    ) -> Job:
        """ジョブを起動する。

        Args:
            params: 実行パラメータ。runner 省略時はこの型で runner を解決する。
            runner: 実行関数。省略時は `_RUNNERS` から解決（未登録なら TypeError）。
            kind: ジョブ種別のラベル。省略時は登録時の kind、runner 明示時は "custom"。

        既存の `start(JobParams(...))`（引数 1 個）はそのまま動く。
        """
        if runner is None:
            runner, resolved_kind = _resolve_runner(params)
            kind = kind or resolved_kind
        else:
            kind = kind or "custom"

        job = Job(
            job_id=uuid.uuid4().hex[:12], params=params, kind=kind, runner=runner,
            store=self.store,
        )
        job.bridge = InterventionBridge(emit=job.emit)
        if self.store is not None:
            self.store.save_job(job.job_id, kind, params, job.created_at)
        with self._lock:
            self._gc_finished_locked()
            self._jobs[job.job_id] = job
        thread = threading.Thread(
            target=self._run, args=(job,), name=f"{kind}-job-{job.job_id}", daemon=True
        )
        thread.start()
        return job

    def get(self, job_id: str) -> Optional[Job]:
        """ジョブを返す。メモリに無ければ保存から読み出し、以後は同じものを返す。"""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None or self.store is None:
                return job
            stored = self.store.load(job_id)
            if stored is None:
                return None
            job = Job.from_stored(stored, self.store)
            self._jobs[job_id] = job
            return job

    def recover(self) -> "RecoverSummary":
        """アプリの起動時に 1 回呼ぶ。実行中のまま止まったジョブを中断として閉じる。

        何も実行しない（runner の続きも、アクションも呼ばない）。
        """
        summary = RecoverSummary()
        if self.store is None:
            return summary
        error = asdict(SupportEvent(type="error", message=INTERRUPTED_MESSAGE))
        report = self.store.recover(error)
        summary.interrupted = list(report.interrupted)
        for cp in report.waiting:
            if self._restore_parked(cp) is not None:
                summary.rearmed.append(cp.job_id)
        for cp in report.expired:
            job = self._restore_parked(cp, arm=False)
            if job is None:
                continue
            parked = self._take_parked(cp.job_id, cp.intervention_id)
            if parked is not None:
                self._resume(job, parked, "timeout")
                summary.expired.append(cp.job_id)
        return summary

    def _restore_parked(self, cp: StoredCheckpoint, arm: bool = True) -> Optional[Job]:
        """保存していた ⑥ の承認待ちを、メモリの承認待ちとして戻す。"""
        job = self.get(cp.job_id)
        if job is None:
            return None
        parked = _Parked(cp.intervention_id, cp.deadline, cp.payload)
        with self._lock:
            self._parked[cp.job_id] = parked
        if arm:
            self._arm_timer(cp.job_id, parked)
        return job

    def confirm(
        self,
        job_id: str,
        intervention_id: str,
        approve: bool,
        selected_option: Optional[str] = None,
    ) -> str:
        """HITL 応答を注入する。戻り値: "resolved" / "not_found" / "not_waiting"。

        `selected_option` は選択肢つきの介入（0-(A) の主質問選択）でのみ使う。
        既定 None なので、既存の CONFIRM 承認の呼び出しは変更不要。
        """
        job = self.get(job_id)
        if job is None:
            return "not_found"
        if job.bridge is not None and job.bridge.resolve(
            intervention_id, approve, selected_option
        ):
            return "resolved"
        # GRACE-Support ⑥ の承認待ち（段階 B）。取り出せた 1 回だけが実行する
        parked = self._take_parked(job_id, intervention_id)
        if parked is None:
            return "not_waiting"
        self._start_resume(job, parked, "approve" if approve else "reject")
        return "resolved"

    def _run(self, job: Job) -> None:
        try:
            result = job.runner(job.params, job.emit, job.bridge.resolver)
            if isinstance(result, DeferredAction):
                # ⑥ の承認待ち: 置いてスレッドを終える（ジョブは running のまま）
                self._park(job, result.payload)
                return
        except Exception as e:  # Qdrant 未起動・LLM タイムアウト等をイベントで配信
            logger.exception(f"{job.kind} job {job.job_id} failed")
            job.emit(SupportEvent(
                type="error",
                message=f"❌ 実行に失敗しました: {type(e).__name__}: {e}",
                data={"hint": "Qdrant の起動と .env の API キーを確認してください。"},
            ))
            job.finish("failed")
            return
        if result is None:  # APIキー未設定等（error イベントは runner 側で emit 済み）
            job.finish("failed")
        else:
            job.finish("completed", result)

    def _gc_finished_locked(self) -> None:
        """完了ジョブが増えすぎたら古い順に破棄する（呼び出し側で lock 保持）。"""
        finished = sorted(
            (j for j in self._jobs.values() if j.done),
            key=lambda j: j.finished_at or 0,
        )
        for job in finished[: max(0, len(finished) - MAX_FINISHED_JOBS)]:
            self._jobs.pop(job.job_id, None)

    # ------------------------------------------------------------------
    # GRACE-Support ⑥ の承認待ち（段階 B）
    # ------------------------------------------------------------------

    def _park(self, job: Job, payload: Dict[str, Any]) -> None:
        """承認待ちを置き（保存先にも書き）、承認ダイアログのイベントを出し、期限の見張りを付ける。

        期限は**ここ（承認待ちに入った時刻）から**数える。再起動しても延びない。
        保存してからイベントを出す（イベントを見てすぐ承認されても、承認待ちが見つかるように）。
        """
        dialog = payload["intervention"]
        timeout = float(dialog.get("timeout_seconds") or DEFAULT_CONFIRM_TIMEOUT)
        parked = _Parked(
            intervention_id=uuid.uuid4().hex[:12],
            deadline=time.time() + timeout,
            payload=payload,
        )
        with self._lock:
            self._parked[job.job_id] = parked
        if self.store is not None:
            self.store.save_checkpoint(
                job.job_id, parked.intervention_id, parked.deadline, payload
            )
        job.emit(SupportEvent(
            type="intervention",
            step="action",
            status="waiting",
            message=dialog.get("message", ""),
            data={
                "intervention_id": parked.intervention_id,
                "level": dialog.get("level"),
                "reason": dialog.get("reason"),
                "options": dialog.get("options"),
                "confidence_score": dialog.get("confidence_score"),
                "timeout_seconds": timeout,
                "deadline": parked.deadline,
            },
        ))
        self._arm_timer(job.job_id, parked)

    def _arm_timer(self, job_id: str, parked: _Parked) -> None:
        """期限が来たらタイムアウトとして閉じる見張りを付ける（取り出せたときだけ閉じる）。"""
        delay = max(0.0, parked.deadline - time.time())
        timer = threading.Timer(delay, self._expire, args=(job_id, parked.intervention_id))
        timer.daemon = True
        parked.timer = timer
        timer.start()

    def _expire(self, job_id: str, intervention_id: str) -> None:
        parked = self._take_parked(job_id, intervention_id)
        job = self.get(job_id)
        if parked is None or job is None:
            return  # 先に承認・拒否が来ていた
        self._resume(job, parked, "timeout")

    def _take_parked(self, job_id: str, intervention_id: str) -> Optional[_Parked]:
        """承認待ちを取り出して消す（メモリと保存先の両方）。取り出せた 1 回だけが受け取る。"""
        with self._lock:
            parked = self._parked.get(job_id)
            if parked is None or parked.intervention_id != intervention_id:
                return None
            del self._parked[job_id]
        if parked.timer is not None and parked.timer is not threading.current_thread():
            parked.timer.cancel()
        if self.store is not None:
            self.store.take_checkpoint(job_id, intervention_id)
        return parked

    def _start_resume(self, job: Job, parked: _Parked, decision: str) -> None:
        thread = threading.Thread(
            target=self._resume, args=(job, parked, decision),
            name=f"{job.kind}-resume-{job.job_id}", daemon=True,
        )
        thread.start()

    def _resume(self, job: Job, parked: _Parked, decision: str) -> None:
        """⑥ だけを閉じてジョブを終える（AI は呼ばない）。

        実行の途中で落ちたら `failed`。承認待ちは取り出し済みなので、もう一度は実行しない
        （外へ 2 回送るより、有人で確かめるほうが安全）。
        """
        try:
            result = resume_support_action(
                parked.payload, decision, job.emit, intervention_id=parked.intervention_id
            )
        except Exception as e:
            logger.exception(f"{job.kind} job {job.job_id} action failed")
            job.emit(SupportEvent(
                type="error",
                message=f"❌ アクションの実行に失敗しました: {type(e).__name__}: {e}",
                data={"hint": "実行されたか分からないため、もう一度は実行しません。有人で確認してください。"},
            ))
            job.finish("failed")
            return
        job.finish("completed", result)


@dataclass
class RecoverSummary:
    """`JobManager.recover()` の結果（起動ログ用）。

    - `interrupted`: 中断（`failed`）にした `job_id`
    - `rearmed`: 期限内の承認待ちとして、期限の見張りを付け直した `job_id`
    - `expired`: 期限切れの承認待ちとして、タイムアウトで閉じた `job_id`
    """

    interrupted: List[str] = field(default_factory=list)
    rearmed: List[str] = field(default_factory=list)
    expired: List[str] = field(default_factory=list)


# =============================================================================
# Support の runner（既定登録）
# =============================================================================

def _support_runner(
    params: JobParams, emit: EmitFn, confirm: ConfirmFn
) -> Optional[Dict[str, Any]]:
    """`JobParams` → `run_support_agent_core` の呼び出し。

    従来 `JobManager._run` に直書きされていた処理を切り出したもの。
    `identity` は当初 `None` 固定だったが、画面から本人確認の識別子を
    渡せるようにしたため `params.identity` を素通しする（未指定なら None）。

    ⑥ で承認が要るときは待たずに `DeferredAction` を返す（段階 B。`JobManager._park` が受け取る）。
    0-(A) の話題の選択は今どおり `confirm`（`InterventionBridge`）で待つ。
    """
    deferred: List[Dict[str, Any]] = []
    result = run_support_agent_core(
        params.query,
        verbose=params.verbose,
        use_web=params.use_web,
        do_action=params.do_action,
        dry_run=params.dry_run,
        vertical=params.vertical,
        model=params.model,
        identity=params.identity,
        emit=emit,
        confirm=confirm,
        defer_action=deferred.append,
    )
    if result is None:
        return None
    if deferred:
        return DeferredAction(deferred[0])
    return result_to_dict(result)


register_runner(JobParams, _support_runner, "support")


# 後方互換エイリアス。既存 import（`from ... import SupportJob`）を壊さない。
SupportJob = Job

# アプリ全体で共有するシングルトン（ローカル・シングルプロセス前提）。
# 保存先は環境変数 GRACE_JOB_DB（既定 logs/jobs.sqlite3・空なら保存しない）。
job_manager = JobManager(store=JobStore.from_env())
