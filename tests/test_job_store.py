# tests/test_job_store.py
"""ジョブと承認待ちの保存・再開（`backend/app/core/job_store.py`・`jobs.py`）。

設計: `backend/app/core/docs/job_store.md` §5.2 の 11 項目。

再起動は「同じ保存ファイルで `JobManager` を作り直す」ことで代わりにする。
前の `JobManager` は `_stop()` で止める（保存先へ書かない・期限の見張りを外す）。
本物の再起動では前のプロセスが消えるので、それに合わせるためである。

AI・Qdrant は呼ばない（`pipeline_stub` で GRACE-Support をスタブにする）。
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time

import pytest

from backend.app.core.job_store import JobStore
from backend.app.core.jobs import (
    INTERRUPTED_MESSAGE,
    MAX_FINISHED_JOBS,
    JobManager,
    JobParams,
)
from grace import InterventionAction, InterventionLevel, InterventionRequest
from support_actions import PseudoActionBackend


def _wait(predicate, timeout=10.0, message="条件が満たされなかった"):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError(message)


def _waiting(job):
    for ev in list(job.events):
        if ev["type"] == "intervention" and ev.get("status") == "waiting":
            return ev
    return None


def _stop(manager: JobManager) -> None:
    """前のプロセスが消えたことの代わり: 保存先へ書かせず、期限の見張りも外す。"""
    for job in list(manager._jobs.values()):
        job.store = None
    for parked in list(manager._parked.values()):
        if parked.timer is not None:
            parked.timer.cancel()
    manager._parked.clear()
    manager.store = None


class CountingBackend(PseudoActionBackend):
    """副作用ありの擬似実行先。実行した回数を数える。"""

    calls = 0

    def execute(self, action_type, args):
        type(self).calls += 1
        return super().execute(action_type, args)


@pytest.fixture
def counting_backend(monkeypatch):
    CountingBackend.calls = 0
    monkeypatch.setattr(
        "backend.app.core.support_agent.create_action_backend",
        lambda dry_run: CountingBackend(),
    )
    return CountingBackend


@pytest.fixture
def db(tmp_path):
    return str(tmp_path / "jobs.sqlite3")


def _start_action_job(manager):
    """⑥ で承認待ちになる問い合わせ（ec「返品したい」→ create_ticket）を流し、承認待ちを返す。"""
    job = manager.start(JobParams(query="返品したい", vertical="ec"))
    event = _wait(lambda: _waiting(job), message="承認待ちにならなかった")
    return job, event["data"]["intervention_id"]


# ---------------------------------------------------------------------------
# 段階 A
# ---------------------------------------------------------------------------

class TestStageA:
    def test_1_finished_job_survives_restart(self, db):
        m1 = JobManager(store=JobStore(db))
        job = m1.start({}, runner=lambda p, emit, confirm: {"answer": "330 円です"}, kind="support")
        _wait(lambda: job.done)

        m2 = JobManager(store=JobStore(db))
        m2.recover()
        again = m2.get(job.job_id)
        assert again is not None
        assert again.status == "completed"
        assert again.result == {"answer": "330 円です"}
        assert again.events == job.events
        assert again.created_at == job.created_at
        assert again.finished_at == job.finished_at
        # 同じ job_id は同じものを返す（SSE と承認が同じジョブを見るため）
        assert m2.get(job.job_id) is again

    def test_1b_done_only_after_saved(self, db):
        """`job.done` が真になった時点で、終わったことが保存に書き終わっている。

        逆順（メモリを先に書き換え、あとで保存）だと、その隙に別の読み手が「実行中」を読み、
        `recover()` が完了したジョブを「中断」で閉じてしまう（2026-12-21 に CI で起きた）。
        保存を遅らせて、その隙を必ず作る。
        """
        class SlowFinishStore(JobStore):
            def finish(self, *args, **kwargs):
                time.sleep(0.3)
                return super().finish(*args, **kwargs)

        m1 = JobManager(store=SlowFinishStore(db))
        job = m1.start({}, runner=lambda p, emit, confirm: {"answer": "ok"}, kind="support")
        _wait(lambda: job.done)
        stored = JobStore(db).load(job.job_id)
        assert stored is not None
        assert stored.status == "completed"

    def test_2_running_job_becomes_interrupted(self, db):
        release = threading.Event()

        def runner(params, emit, confirm):
            release.wait(5)
            return {"answer": "x"}

        m1 = JobManager(store=JobStore(db))
        job = m1.start({}, runner=runner, kind="review")
        _stop(m1)

        m2 = JobManager(store=JobStore(db))
        summary = m2.recover()
        release.set()
        again = m2.get(job.job_id)
        assert summary.interrupted == [job.job_id]
        assert again.status == "failed"
        assert again.events[-1]["type"] == "error"
        assert again.events[-1]["message"] == INTERRUPTED_MESSAGE
        assert again.finished_at is not None

    @pytest.mark.parametrize("kind", ["support", "review", "delete"])
    def test_3_other_approvals_are_interrupted_and_not_run(self, db, kind):
        """InterventionBridge で待つ承認（0-(A)・Review ⑦・データ管理と同じ仕組み）。"""
        side_effects = []

        def runner(params, emit, confirm):
            response = confirm(InterventionRequest(
                level=InterventionLevel.CONFIRM, message="削除してよいですか？",
                timeout_seconds=1,
            ))
            if response.action == InterventionAction.PROCEED:
                side_effects.append("deleted")
            return {"ok": True}

        m1 = JobManager(store=JobStore(db))
        job = m1.start({}, runner=runner, kind=kind)
        event = _wait(lambda: _waiting(job))
        _stop(m1)

        m2 = JobManager(store=JobStore(db))
        m2.recover()
        again = m2.get(job.job_id)
        assert again.status == "failed"
        assert again.events[-1]["message"] == INTERRUPTED_MESSAGE
        # 再起動のあとに承認しても、続きは実行しない
        assert m2.confirm(job.job_id, event["data"]["intervention_id"], True) == "not_waiting"
        _wait(lambda: job.done, timeout=5)   # 前のスレッドは期限切れ（実行しない）で終わる
        assert side_effects == []

    def test_9_identity_is_not_saved(self, db):
        m = JobManager(store=JobStore(db))
        params = JobParams(query="返品したい", vertical="ec", identity={"order_id": "A-123"})
        job = m.start(params, runner=lambda p, emit, confirm: {"ok": True}, kind="support")
        _wait(lambda: job.done)
        with sqlite3.connect(db) as conn:
            (saved,) = conn.execute("SELECT params FROM jobs WHERE job_id = ?", (job.job_id,)).fetchone()
        saved = json.loads(saved)
        assert saved["query"] == "返品したい"
        assert "identity" not in saved
        assert "A-123" not in json.dumps(saved, ensure_ascii=False)

    def test_10_keeps_newest_50_finished_jobs(self, db):
        store = JobStore(db)
        for i in range(MAX_FINISHED_JOBS + 1):
            store.save_job(f"j{i:02d}", "support", {}, created_at=float(i))
            store.append_event(f"j{i:02d}", {"seq": 0, "type": "log"})
            store.finish(f"j{i:02d}", "completed", {"i": i}, finished_at=float(i))
        assert store.load("j00") is None                     # いちばん古いものが消える
        assert store.load("j01") is not None
        assert store.load(f"j{MAX_FINISHED_JOBS:02d}") is not None
        with sqlite3.connect(db) as conn:
            assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == MAX_FINISHED_JOBS
            assert conn.execute("SELECT COUNT(*) FROM events WHERE job_id='j00'").fetchone()[0] == 0

    @pytest.mark.parametrize("broken", ["garbage", "directory"])
    def test_11_broken_store_falls_back_to_memory(self, tmp_path, caplog, broken):
        path = tmp_path / "jobs.sqlite3"
        if broken == "garbage":
            path.write_bytes(b"this is not a sqlite database" * 100)
        else:
            path.mkdir()   # ファイルの場所がディレクトリ = 開けない
        with caplog.at_level(logging.WARNING, logger="backend.app.core.job_store"):
            store = JobStore(str(path))
            m = JobManager(store=store)
            job = m.start({}, runner=lambda p, emit, confirm: {"answer": "ok"}, kind="support")
            _wait(lambda: job.done)
        assert store.enabled is False
        assert job.status == "completed" and job.result == {"answer": "ok"}
        warnings = [r for r in caplog.records if "ジョブの保存ができません" in r.getMessage()]
        assert len(warnings) == 1


# ---------------------------------------------------------------------------
# 段階 B（GRACE-Support ⑥ の承認待ち）
# ---------------------------------------------------------------------------

class TestStageB:
    def test_4_approve_after_restart_runs_once(self, db, pipeline_stub, counting_backend):
        m1 = JobManager(store=JobStore(db))
        job, iv = _start_action_job(m1)
        assert counting_backend.calls == 0
        _stop(m1)

        m2 = JobManager(store=JobStore(db))
        summary = m2.recover()
        assert summary.rearmed == [job.job_id]
        again = m2.get(job.job_id)
        assert again.status == "running"

        assert m2.confirm(job.job_id, iv, True) == "resolved"
        _wait(lambda: again.done)
        assert counting_backend.calls == 1
        assert again.status == "completed"
        assert "擬似実行" in again.result["action_result"]
        assert again.result["action"]["action_type"] == "create_ticket"
        types = [(e["type"], e.get("status")) for e in again.events]
        assert ("intervention", "resolved") in types
        assert types[-2:] == [("step", "finished"), ("result", None)]
        # 保存にも結果が残る（3 回目の再起動でも読める）
        m3 = JobManager(store=JobStore(db))
        assert m3.get(job.job_id).result["action_result"] == again.result["action_result"]

    def test_5_reject_does_not_run(self, db, pipeline_stub, counting_backend):
        m = JobManager(store=JobStore(db))
        job, iv = _start_action_job(m)
        assert m.confirm(job.job_id, iv, False) == "resolved"
        _wait(lambda: job.done)
        assert counting_backend.calls == 0
        assert job.result["action_result"] == "アクション 'create_ticket' はキャンセルされました"

    def test_6a_timeout_while_running(self, db, pipeline_stub, counting_backend):
        """期限（スタブの設定では 2 秒）まで誰も押さない。"""
        m = JobManager(store=JobStore(db))
        job, iv = _start_action_job(m)
        _wait(lambda: job.done, timeout=6)
        assert counting_backend.calls == 0
        assert job.status == "completed"
        assert job.result["action_result"] == (
            "承認待ちがタイムアウトしたため 'create_ticket' は実行せず、有人対応へエスカレーションします"
        )
        assert any(e["type"] == "intervention" and e.get("status") == "timeout" for e in job.events)
        assert m.confirm(job.job_id, iv, True) == "not_waiting"

    def test_6b_timeout_found_at_restart(self, db, pipeline_stub, counting_backend):
        m1 = JobManager(store=JobStore(db))
        job, iv = _start_action_job(m1)
        _stop(m1)
        with sqlite3.connect(db) as conn:   # 止まっているあいだに期限が過ぎた
            conn.execute("UPDATE checkpoints SET deadline = deadline - 1000")

        m2 = JobManager(store=JobStore(db))
        summary = m2.recover()
        again = m2.get(job.job_id)
        assert summary.expired == [job.job_id]
        assert again.status == "completed"
        assert "タイムアウト" in again.result["action_result"]
        assert counting_backend.calls == 0
        assert m2.confirm(job.job_id, iv, True) == "not_waiting"

    def test_7a_double_approve_runs_once(self, db, pipeline_stub, counting_backend):
        m = JobManager(store=JobStore(db))
        job, iv = _start_action_job(m)
        barrier = threading.Barrier(5)
        answers = []

        def press():
            barrier.wait()
            answers.append(m.confirm(job.job_id, iv, True))

        threads = [threading.Thread(target=press) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        _wait(lambda: job.done)
        assert sorted(answers) == ["not_waiting"] * 4 + ["resolved"]
        assert counting_backend.calls == 1

    def test_7b_approve_and_timeout_at_once(self, db, pipeline_stub, counting_backend):
        m = JobManager(store=JobStore(db))
        job, iv = _start_action_job(m)
        barrier = threading.Barrier(2)
        answers = []

        def press():
            barrier.wait()
            answers.append(m.confirm(job.job_id, iv, True))

        def expire():
            barrier.wait()
            m._expire(job.job_id, iv)

        threads = [threading.Thread(target=press), threading.Thread(target=expire)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        _wait(lambda: job.done)
        # どちらか片方だけが閉じる。承認が勝てば 1 回実行、期限切れが勝てば実行しない
        assert counting_backend.calls == (1 if answers == ["resolved"] else 0)
        closes = [e for e in job.events if e["type"] == "intervention" and e.get("status") != "waiting"]
        assert len(closes) == 1

    def test_8_no_worker_thread_while_waiting(self, db, pipeline_stub, counting_backend):
        m = JobManager(store=JobStore(db))
        job, iv = _start_action_job(m)
        name = f"support-job-{job.job_id}"
        _wait(lambda: all(t.name != name for t in threading.enumerate()),
              message="承認待ちのあいだもワーカースレッドが残っている")
        assert job.status == "running"
        m.confirm(job.job_id, iv, False)
        _wait(lambda: job.done)

    def test_without_store_still_waits_in_memory(self, pipeline_stub, counting_backend):
        """保存先が無くても、⑥ の承認は同じ流れで動く（再起動はまたげない）。"""
        m = JobManager()
        job, iv = _start_action_job(m)
        assert m.confirm(job.job_id, iv, True) == "resolved"
        _wait(lambda: job.done)
        assert counting_backend.calls == 1
        assert m.confirm(job.job_id, iv, True) == "not_waiting"
