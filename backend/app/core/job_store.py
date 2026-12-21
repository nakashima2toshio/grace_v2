# backend/app/core/job_store.py
"""ジョブと承認待ちの保存（SQLite）。

`jobs.JobManager` が持ち、ジョブの記録・進捗（イベント）・結果と、GRACE-Support ⑥ の
承認待ち（checkpoint）を 1 つのファイルへ書く。再起動のあとに読み出して、
結果を返したり、承認待ちの続きを実行したりするために使う。

- 標準ライブラリの `sqlite3` だけを使う（新しいパッケージは入れない）。
- 書き込みは 1 つの接続とロックで順番に行う（ジョブはスレッドごとに走るため）。
- **保存に失敗しても例外を外へ出さない。** 警告ログを 1 回出し、それ以降は何もしない
  （メモリだけで今どおり動く）。保存はおまけであり、アプリを止める理由にしない。
- 本人確認の識別子（`identity`）は保存しない。

設計: `backend/app/core/docs/job_store.md`
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from dataclasses import asdict, dataclass, field, is_dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# 保存ファイルの既定の場所（リポジトリ直下の logs/。git の対象外）
_REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DB_PATH = _REPO_ROOT / "logs" / "jobs.sqlite3"

# 保存しない引数（本人確認の識別子。⑥ の本人確認は承認の前に済むので、再開に要らない）
_SECRET_PARAM_KEYS = ("identity",)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    job_id      TEXT PRIMARY KEY,
    kind        TEXT NOT NULL,
    params      TEXT NOT NULL,
    status      TEXT NOT NULL,
    result      TEXT,
    created_at  REAL NOT NULL,
    finished_at REAL
);
CREATE TABLE IF NOT EXISTS events (
    job_id TEXT NOT NULL,
    seq    INTEGER NOT NULL,
    record TEXT NOT NULL,
    PRIMARY KEY (job_id, seq)
);
CREATE TABLE IF NOT EXISTS checkpoints (
    job_id          TEXT PRIMARY KEY,
    intervention_id TEXT NOT NULL,
    deadline        REAL NOT NULL,
    payload         TEXT NOT NULL
);
"""


def default_store_path() -> Optional[str]:
    """保存ファイルの場所を返す。保存しないなら None。

    環境変数 `GRACE_JOB_DB` があればそれを使い、空文字なら保存しない。
    無ければ `logs/jobs.sqlite3`（リポジトリ直下からの絶対パス。作業ディレクトリに関係しない）。
    """
    value = os.environ.get("GRACE_JOB_DB")
    if value is None:
        return str(DEFAULT_DB_PATH)
    value = value.strip()
    return value or None


def params_to_dict(params: Any) -> Dict[str, Any]:
    """引数を保存できる dict にする（`identity` は外す）。"""
    if is_dataclass(params) and not isinstance(params, type):
        data = asdict(params)
    elif hasattr(params, "model_dump"):
        data = params.model_dump()
    elif isinstance(params, dict):
        data = dict(params)
    else:
        data = {"value": repr(params)}
    for key in _SECRET_PARAM_KEYS:
        data.pop(key, None)
    return data


@dataclass
class StoredJob:
    """保存から読み出した 1 件。"""

    job_id: str
    kind: str
    params: Dict[str, Any]
    status: str
    result: Optional[Dict[str, Any]]
    created_at: float
    finished_at: Optional[float]
    events: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class StoredCheckpoint:
    """保存した承認待ち（GRACE-Support ⑥）。"""

    job_id: str
    intervention_id: str
    deadline: float
    payload: Dict[str, Any]


@dataclass
class RecoverReport:
    """`recover()` の結果。

    - `interrupted`: 実行中のまま止まっていたので中断（`failed`）にした `job_id`
    - `waiting`: 期限内の承認待ち（呼び出し側が期限の見張りを付け直す）
    - `expired`: 期限が切れていた承認待ち（呼び出し側がタイムアウトとして閉じる）
    """

    interrupted: List[str] = field(default_factory=list)
    waiting: List[StoredCheckpoint] = field(default_factory=list)
    expired: List[StoredCheckpoint] = field(default_factory=list)


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


class JobStore:
    """ジョブを SQLite の 1 ファイルに保存する。

    Args:
        path: 保存ファイル。`":memory:"` も可（テスト用）。親ディレクトリが無ければ作る。
    """

    def __init__(self, path: str) -> None:
        self.path = str(path)
        self._lock = threading.Lock()
        self._conn: Optional[sqlite3.Connection] = None
        self._warned = False
        try:
            if self.path != ":memory:":
                Path(self.path).parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self.path, check_same_thread=False, timeout=5.0)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA)
            conn.commit()
            self._conn = conn
        except (sqlite3.Error, OSError) as e:
            self._disable(e)

    @classmethod
    def from_env(cls) -> Optional["JobStore"]:
        """`GRACE_JOB_DB` から作る。保存しない設定なら None。"""
        path = default_store_path()
        return cls(path) if path else None

    # ------------------------------------------------------------------
    # 共通
    # ------------------------------------------------------------------

    @property
    def enabled(self) -> bool:
        """保存できる状態か（開けなかった・途中で壊れたら False）。"""
        return self._conn is not None

    def _disable(self, error: BaseException) -> None:
        if not self._warned:
            logger.warning(
                f"[jobs] ジョブの保存ができません（{type(error).__name__}: {error}）。"
                f"保存せずにメモリだけで続けます: {self.path}"
            )
            self._warned = True
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass

    def _write(self, statements: List[tuple]) -> bool:
        """複数の書き込みを 1 回のトランザクションで行う。失敗したら保存を止めて False。"""
        with self._lock:
            if self._conn is None:
                return False
            try:
                with self._conn:
                    for sql, args in statements:
                        self._conn.execute(sql, args)
                return True
            except sqlite3.Error as e:
                self._disable(e)
                return False

    def _read(self, sql: str, args: tuple = ()) -> List[tuple]:
        with self._lock:
            if self._conn is None:
                return []
            try:
                return self._conn.execute(sql, args).fetchall()
            except sqlite3.Error as e:
                self._disable(e)
                return []

    # ------------------------------------------------------------------
    # ジョブ（段階 A）
    # ------------------------------------------------------------------

    def save_job(self, job_id: str, kind: str, params: Any, created_at: float) -> None:
        """起動したジョブを書く（`identity` は外す）。"""
        self._write([(
            "INSERT OR REPLACE INTO jobs (job_id, kind, params, status, created_at)"
            " VALUES (?, ?, ?, 'running', ?)",
            (job_id, kind, _dumps(params_to_dict(params)), created_at),
        )])

    def append_event(self, job_id: str, record: Dict[str, Any]) -> None:
        """進捗のイベント 1 件を書く（`Job.emit()` が作ったもの）。"""
        self._write([(
            "INSERT OR REPLACE INTO events (job_id, seq, record) VALUES (?, ?, ?)",
            (job_id, int(record["seq"]), _dumps(record)),
        )])

    def finish(
        self,
        job_id: str,
        status: str,
        result: Optional[Dict[str, Any]],
        finished_at: float,
        keep: int = 50,
    ) -> None:
        """完了を書き、古い完了ジョブを片付ける。"""
        self._write([(
            "UPDATE jobs SET status = ?, result = ?, finished_at = ? WHERE job_id = ?",
            (status, _dumps(result) if result is not None else None, finished_at, job_id),
        )])
        self.prune(keep)

    def load(self, job_id: str) -> Optional[StoredJob]:
        """1 件を読む。無ければ None。"""
        rows = self._read(
            "SELECT job_id, kind, params, status, result, created_at, finished_at"
            " FROM jobs WHERE job_id = ?",
            (job_id,),
        )
        if not rows:
            return None
        jid, kind, params, status, result, created_at, finished_at = rows[0]
        events = [
            json.loads(r[0])
            for r in self._read(
                "SELECT record FROM events WHERE job_id = ? ORDER BY seq", (job_id,)
            )
        ]
        return StoredJob(
            job_id=jid, kind=kind, params=json.loads(params), status=status,
            result=json.loads(result) if result else None,
            created_at=created_at, finished_at=finished_at, events=events,
        )

    def prune(self, keep: int = 50) -> int:
        """完了ジョブを新しい順に `keep` 件だけ残し、ほかを消す（イベントも）。消した件数を返す。"""
        old = [
            r[0]
            for r in self._read(
                "SELECT job_id FROM jobs WHERE status != 'running'"
                " ORDER BY finished_at DESC LIMIT -1 OFFSET ?",
                (max(0, keep),),
            )
        ]
        if not old:
            return 0
        marks = ",".join("?" * len(old))
        ok = self._write([
            (f"DELETE FROM events WHERE job_id IN ({marks})", tuple(old)),
            (f"DELETE FROM checkpoints WHERE job_id IN ({marks})", tuple(old)),
            (f"DELETE FROM jobs WHERE job_id IN ({marks})", tuple(old)),
        ])
        return len(old) if ok else 0

    # ------------------------------------------------------------------
    # 承認待ち（段階 B）
    # ------------------------------------------------------------------

    def save_checkpoint(
        self, job_id: str, intervention_id: str, deadline: float, payload: Dict[str, Any]
    ) -> None:
        """⑥ の承認待ちを置く（同じジョブの前のものは置き換える）。"""
        self._write([(
            "INSERT OR REPLACE INTO checkpoints (job_id, intervention_id, deadline, payload)"
            " VALUES (?, ?, ?, ?)",
            (job_id, intervention_id, deadline, _dumps(payload)),
        )])

    def take_checkpoint(self, job_id: str, intervention_id: str) -> Optional[Dict[str, Any]]:
        """承認待ちを取り出して消す（読むと消すを 1 回の書き込みで行う）。

        取り出せた 1 回だけが payload を受け取る。もう無ければ None
        （2 回目の承認・期限の見張り・`recover()` が重なっても、実行は 1 回だけになる）。
        """
        with self._lock:
            if self._conn is None:
                return None
            try:
                with self._conn:
                    row = self._conn.execute(
                        "SELECT payload FROM checkpoints WHERE job_id = ? AND intervention_id = ?",
                        (job_id, intervention_id),
                    ).fetchone()
                    if row is None:
                        return None
                    self._conn.execute(
                        "DELETE FROM checkpoints WHERE job_id = ? AND intervention_id = ?",
                        (job_id, intervention_id),
                    )
                return json.loads(row[0])
            except sqlite3.Error as e:
                self._disable(e)
                return None

    # ------------------------------------------------------------------
    # 再起動
    # ------------------------------------------------------------------

    def recover(
        self, error_event: Dict[str, Any], now: Optional[float] = None
    ) -> RecoverReport:
        """再起動のあとに 1 回呼ぶ。

        - 承認待ちの無い `running` のジョブは `failed` にし、`error_event` を最後のイベントとして足す。
        - 承認待ちは期限で分けて返す（閉じるのは呼び出し側。閉じ方は `jobs.py` が決める）。
        """
        now = time.time() if now is None else now
        report = RecoverReport()
        for jid, iv, deadline, payload in self._read(
            "SELECT job_id, intervention_id, deadline, payload FROM checkpoints"
        ):
            cp = StoredCheckpoint(jid, iv, deadline, json.loads(payload))
            (report.waiting if deadline > now else report.expired).append(cp)

        parked = {cp.job_id for cp in report.waiting + report.expired}
        for (jid,) in self._read("SELECT job_id FROM jobs WHERE status = 'running'"):
            if jid in parked:
                continue
            rows = self._read("SELECT COALESCE(MAX(seq) + 1, 0) FROM events WHERE job_id = ?", (jid,))
            seq = rows[0][0] if rows else 0
            record = {"seq": seq, "ts": now, **error_event}
            if self._write([
                ("INSERT OR REPLACE INTO events (job_id, seq, record) VALUES (?, ?, ?)",
                 (jid, seq, _dumps(record))),
                ("UPDATE jobs SET status = 'failed', finished_at = ? WHERE job_id = ?",
                 (now, jid)),
            ]):
                report.interrupted.append(jid)
        return report


__all__ = [
    "DEFAULT_DB_PATH",
    "JobStore",
    "RecoverReport",
    "StoredCheckpoint",
    "StoredJob",
    "default_store_path",
    "params_to_dict",
]
