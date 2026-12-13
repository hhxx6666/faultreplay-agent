"""Synthetic message-queue worker pool exhibiting a lease-expiry / stale-commit fencing bug."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class JobLease:
    state: str = "IDLE"
    active_worker: str | None = None
    active_attempt: int = 0
    holders: set[tuple[str, int]] = field(default_factory=set)
    committed: bool = False


class QueueWorkerPool:
    """Tracks job leases, expirations, retries, and commits with optional fencing-token enforcement."""

    def __init__(self, *, check_fencing_token: bool) -> None:
        self.check_fencing_token = check_fencing_token
        self.jobs: dict[str, JobLease] = {}

    def lease_acquire(self, job_id: str, worker: str, attempt: int) -> None:
        lease = self.jobs.setdefault(job_id, JobLease())
        if lease.state != "IDLE":
            return
        lease.state = "LEASED"
        lease.active_worker = worker
        lease.active_attempt = attempt
        lease.holders.add((worker, attempt))

    def lease_expire(self, job_id: str, worker: str) -> None:
        lease = self.jobs.get(job_id)
        if lease is None or lease.state != "LEASED" or lease.active_worker != worker:
            return
        lease.state = "REQUEUED"
        lease.active_worker = None

    def retry_dispatch(self, job_id: str, worker: str, attempt: int) -> dict | None:
        lease = self.jobs.get(job_id)
        if lease is None or lease.state != "REQUEUED" or attempt <= lease.active_attempt:
            return None
        lease.state = "COMMITTED"
        lease.active_worker = worker
        lease.active_attempt = attempt
        lease.holders.add((worker, attempt))
        lease.committed = True
        return {"job_id": job_id, "worker": worker, "attempt": attempt}

    def commit(self, job_id: str, worker: str, attempt: int) -> dict | None:
        lease = self.jobs.get(job_id)
        if lease is None:
            return None
        if self.check_fencing_token:
            if lease.committed or lease.state != "LEASED":
                return None
            if lease.active_worker != worker or lease.active_attempt != attempt:
                return None
            lease.state = "COMMITTED"
            lease.committed = True
            return {"job_id": job_id, "worker": worker, "attempt": attempt}

        # Buggy path: checks historical lease ownership without verifying the active fencing token.
        if (worker, attempt) not in lease.holders:
            return None
        lease.holders.discard((worker, attempt))
        lease.committed = True
        return {"job_id": job_id, "worker": worker, "attempt": attempt}
