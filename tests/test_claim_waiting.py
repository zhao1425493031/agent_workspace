"""Structural check: reclaim path includes waiting_approval."""

import inspect

from backend.repositories import task_repo


def test_claim_next_mentions_waiting_approval():
    src = inspect.getsource(task_repo.TaskRepository.claim_next)
    assert "waiting_approval" in src


def test_renew_lease_mentions_waiting_approval():
    src = inspect.getsource(task_repo.TaskRepository.renew_lease)
    assert "waiting_approval" in src
