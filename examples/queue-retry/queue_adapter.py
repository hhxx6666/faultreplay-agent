from worker import QueueWorkerPool

from faultreplay.replay import Adapter, Event, InputError, VirtualClock

BACKGROUND_TYPES = frozenset({
    "worker.heartbeat",
    "metrics.scrape",
    "queue.poll_empty",
    "cache.evict",
    "health.probe",
    "config.poll",
})
JOB_TYPES = frozenset({"queue.lease_acquire", "lease.expire", "queue.retry_dispatch", "worker.commit"})


def validate_initial(state: dict) -> None:
    if state.keys() != {"queue"} or not isinstance(state["queue"], str) or not state["queue"].strip():
        raise InputError("expected a nonempty string queue field in initial state")


def validate_event(event: Event) -> None:
    if event.type in BACKGROUND_TYPES:
        return
    if event.type not in JOB_TYPES:
        raise InputError(f"unknown queue-retry input type {event.type!r}")
    if not isinstance(event.payload.get("job_id"), str) or not isinstance(event.payload.get("worker"), str):
        raise InputError(f"{event.type} requires string job_id and worker fields")
    if event.type != "lease.expire" and type(event.payload.get("attempt")) is not int:
        raise InputError(f"{event.type} requires an integer attempt field")


class QueueRetryReplay:
    def __init__(self, *, check_fencing_token: bool) -> None:
        self.pool = QueueWorkerPool(check_fencing_token=check_fencing_token)

    def handle(self, event: Event, clock: VirtualClock) -> None:
        if event.type == "queue.lease_acquire":
            self.pool.lease_acquire(event.payload["job_id"], event.payload["worker"], event.payload["attempt"])
        elif event.type == "lease.expire":
            self.pool.lease_expire(event.payload["job_id"], event.payload["worker"])
        elif event.type == "queue.retry_dispatch":
            committed = self.pool.retry_dispatch(
                event.payload["job_id"], event.payload["worker"], event.payload["attempt"]
            )
            if committed is not None:
                clock.emit(f"order.commit:{committed['job_id']}", committed)
        elif event.type == "worker.commit":
            committed = self.pool.commit(
                event.payload["job_id"], event.payload["worker"], event.payload["attempt"]
            )
            if committed is not None:
                clock.emit(f"order.commit:{committed['job_id']}", committed)


BUGGY = Adapter(lambda _state: QueueRetryReplay(check_fencing_token=False), validate_initial, validate_event)
FIXED = Adapter(lambda _state: QueueRetryReplay(check_fencing_token=True), validate_initial, validate_event)
