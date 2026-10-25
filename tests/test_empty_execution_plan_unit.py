"""Run the production reconciliation functions without Flask/database dependencies.

Also runnable directly with Python's unittest when application dependencies
are unavailable. Database-backed coverage is in test_execution_slices.py.
"""
import ast
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace as NS
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def extract(path, names, namespace):
    tree = ast.parse((ROOT / path).read_text())
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    assert len(nodes) == len(names)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), 'exec'), namespace)


class EmptyExecutionPlanTests(unittest.TestCase):
    def setUp(self):
        self.ns = {
            'utcnow': lambda: datetime.now(timezone.utc),
            'db': NS(session=NS(flush=lambda: None)),
            'TERMINAL_STEP_STATUSES': {'successful', 'failed', 'cancelled', 'blocked', 'skipped'},
        }
        extract('app/services/project_oversight.py', {'dependency_state'}, self.ns)
        self.ns['_dependency_state'] = self.ns['dependency_state']
        extract('app/services/runner_slice_lifecycle.py',
                {'_has_failure_branch', '_finalize_job_if_complete'}, self.ns)
        self.lifecycle = ModuleType('app.services.runner_slice_lifecycle')
        self.lifecycle._finalize_job_if_complete = self.ns['_finalize_job_if_complete']
        extract('app/services/runner_slice_dispatch.py', {'reconcile_non_runnable_steps'}, self.ns)
        self.reconcile = self.ns['reconcile_non_runnable_steps']

    def step(self, position, dependencies=(), slices=None, status='pending', failure_only=False):
        return NS(position=position, name='Step ' + str(position), status=status,
                  get_dependency_positions=lambda: list(dependencies), failure_only=failure_only,
                  execution_slices=slices or [], inventory_snapshot=NS(inventory_name='Empty inventory'),
                  limit='trn02', stderr='', exit_code=None, finished_at=None)

    def job(self, steps, dispatch='sliced'):
        return NS(steps=steps, dispatch_target=dispatch, status='queued', message='Queued',
                  exit_code=None, finished_at=None)

    def run_reconcile(self, job):
        with patch.dict(sys.modules, {'app.services.runner_slice_lifecycle': self.lifecycle}):
            return self.reconcile(job)

    def test_zero_slice_root_fails_job_and_blocks_descendant(self):
        a, b = self.step(1), self.step(2, [1])
        job = self.job([a, b])
        self.assertTrue(self.run_reconcile(job))
        self.assertEqual((a.status, b.status, job.status), ('failed', 'blocked', 'failed'))
        self.assertIn('Empty inventory', a.stderr)
        self.assertIn('trn02', a.stderr)
        self.assertIn('No executable hosts', job.message)
        self.assertIsNotNone(job.finished_at)
        self.assertFalse(self.run_reconcile(job))

    def test_empty_descendant_waits_for_running_refresh_parent(self):
        a = self.step(1, status='running')
        b = self.step(2, [1])
        job = self.job([a, b])
        self.assertFalse(self.run_reconcile(job))
        self.assertEqual(b.status, 'pending')

    def test_empty_descendant_fails_after_refresh_parent_completes(self):
        a = self.step(1, status='successful')
        b = self.step(2, [1])
        job = self.job([a, b])
        self.run_reconcile(job)
        self.assertEqual((b.status, job.status), ('failed', 'failed'))

    def test_replanned_nonempty_descendant_is_retained(self):
        a = self.step(1, status='successful')
        b = self.step(2, [1], slices=[NS(status='pending', host_count=9)])
        job = self.job([a, b])
        self.assertFalse(self.run_reconcile(job))
        self.assertEqual(b.status, 'pending')

    def test_explicit_failed_only_rerun_noop_still_succeeds(self):
        a = self.step(1, slices=[NS(status='successful', host_count=0)])
        job = self.job([a])
        self.run_reconcile(job)
        self.assertEqual((a.status, job.status), ('successful', 'successful'))

    def test_non_sliced_legacy_job_is_unchanged(self):
        a = self.step(1)
        job = self.job([a], dispatch='remote')
        self.assertFalse(self.run_reconcile(job))
        self.assertEqual(a.status, 'pending')

    def test_failure_handler_remains_runnable(self):
        a = self.step(1)
        b = self.step(2, [1], failure_only=True, slices=[NS(status='pending', host_count=1)])
        job = self.job([a, b])
        self.run_reconcile(job)
        self.assertEqual((a.status, b.status, job.status), ('failed', 'pending', 'queued'))

    def test_initial_preflight_rejects_all_empty_but_allows_downstream_empty(self):
        # Execute the exact production guard, not a reimplementation.
        tree = ast.parse((ROOT / 'app/services/project_execution.py').read_text())
        guards = [n for n in ast.walk(tree) if isinstance(n, ast.If)
                  and ast.unparse(n.test) == 'not any(step_slice_plans.values())']
        self.assertEqual(len(guards), 1)
        code = compile(ast.Module(body=guards, type_ignores=[]), '<preflight>', 'exec')
        class QueueError(Exception):
            pass
        for plans in [{1: [], 2: []}, {}]:
            with self.assertRaisesRegex(QueueError, 'No executable hosts'):
                exec(code, {'step_slice_plans': plans, 'ProjectExecutionQueueError': QueueError})
        exec(code, {'step_slice_plans': {1: [object()], 2: []},
                    'ProjectExecutionQueueError': QueueError})


if __name__ == '__main__':
    unittest.main()
