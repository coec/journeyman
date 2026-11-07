"""Regression coverage for terminal slices with non-terminal parents (job 581)."""
from datetime import datetime, timedelta, timezone

from app import db
from app.models import JobStepExecutionSlice
from app.services.runner_recovery import reconcile_terminal_slice_parents
from test_execution_slices import _job_with_step


def _slice(step, *, position=1, status="failed", finished_at=None):
    item = JobStepExecutionSlice(
        step=step,
        position=position,
        dispatch_target="remote",
        status=status,
        exit_code=1 if status == "failed" else 0 if status == "successful" else None,
        finished_at=finished_at,
    )
    item.set_hosts(["host{}".format(position)])
    db.session.add(item)
    return item


def test_failed_terminal_slice_repairs_stuck_step_and_job(app):
    with app.app_context():
        now = datetime.now(timezone.utc)
        job, step = _job_with_step("Terminal recovery failed")
        job.status = step.status = "running"
        item = _slice(step, finished_at=now - timedelta(minutes=10))
        db.session.commit()

        result = reconcile_terminal_slice_parents(now=now)
        assert result == {"jobs": [job.id], "steps": [step.id]}
        db.session.expire_all()
        assert job.status == "failed"
        assert job.exit_code == 1
        assert step.status == "failed"
        assert step.exit_code == 1
        assert item.status == "failed"
        assert reconcile_terminal_slice_parents(now=now) == {"jobs": [], "steps": []}


def test_recovery_waits_for_grace_and_other_running_slices(app):
    with app.app_context():
        now = datetime.now(timezone.utc)
        job, step = _job_with_step("Terminal recovery partial")
        job.status = step.status = "running"
        _slice(step, position=1, finished_at=now - timedelta(minutes=10))
        active = _slice(step, position=2, status="running")
        db.session.commit()
        assert reconcile_terminal_slice_parents(now=now) == {"jobs": [], "steps": []}
        assert job.status == step.status == "running"
        active.status = "successful"
        active.finished_at = now - timedelta(seconds=10)
        db.session.commit()
        assert reconcile_terminal_slice_parents(now=now) == {"jobs": [], "steps": []}
        assert job.status == step.status == "running"
        assert reconcile_terminal_slice_parents(now=now + timedelta(minutes=6)) == {
            "jobs": [job.id], "steps": [step.id]
        }
        assert job.status == "failed"


def test_recovery_skips_post_success_inventory_refresh(app):
    with app.app_context():
        now = datetime.now(timezone.utc)
        job, step = _job_with_step("Terminal recovery refreshing")
        job.status = step.status = "running"
        step.refresh_inventory_after = True
        _slice(step, status="successful", finished_at=now - timedelta(minutes=30))
        db.session.commit()
        assert reconcile_terminal_slice_parents(now=now) == {"jobs": [], "steps": []}
        assert step.status == job.status == "running"


def test_recovery_finalizes_terminal_step_without_reaggregating(app):
    with app.app_context():
        now = datetime.now(timezone.utc)
        job, step = _job_with_step("Terminal recovery job only")
        job.status = "running"
        step.status = "failed"
        step.exit_code = 1
        step.finished_at = now - timedelta(minutes=10)
        _slice(step, finished_at=now - timedelta(minutes=10))
        db.session.commit()
        assert reconcile_terminal_slice_parents(now=now) == {
            "jobs": [job.id], "steps": []
        }
        assert job.status == "failed"


def test_recovery_does_not_change_cancelled_job(app):
    with app.app_context():
        now = datetime.now(timezone.utc)
        job, step = _job_with_step("Terminal recovery already complete")
        job.status = "cancelled"
        step.status = "running"
        _slice(step, finished_at=now - timedelta(minutes=10))
        db.session.commit()
        assert reconcile_terminal_slice_parents(now=now) == {"jobs": [], "steps": []}
        assert job.status == "cancelled"
        assert step.status == "running"
