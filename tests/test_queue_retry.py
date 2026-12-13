import sys
from pathlib import Path

from faultreplay.benchmark import ddmin
from faultreplay.reduce import reduce_events
from faultreplay.replay import Case, Replay

EXAMPLE_DIR = Path(__file__).resolve().parents[1] / "examples" / "queue-retry"
CAUSAL_IDS = (
    "lease-acquire-ord4092",
    "lease-expire-ord4092",
    "retry-dispatch-ord4092",
    "stale-commit-ord4092",
)


def _load_queue_adapter():
    if str(EXAMPLE_DIR) not in sys.path:
        sys.path.insert(0, str(EXAMPLE_DIR))
    import queue_adapter

    return queue_adapter


def test_queue_retry_reduces_126_inputs_to_4_within_default_budget():
    queue_adapter = _load_queue_adapter()
    case = Case.load(EXAMPLE_DIR / "events.jsonl", EXAMPLE_DIR / "state.json", EXAMPLE_DIR / "assertions.json")
    assert len(case.events) == 128
    assert len(case.inputs) == 126

    fr_replay = Replay(case, queue_adapter.BUGGY)
    result = reduce_events(fr_replay, max_replays=100, replay_repeats=2)
    assert result.status == "complete"
    assert result.single_deletion_verified
    assert result.runs <= 100
    assert tuple(event.id for event in result.best_events) == CAUSAL_IDS
    assert case.target.offsets(result.final.observations[0].outputs) == (4820, 6310)

    # Fixed simulator enforces fencing tokens and commits ord-4092 only once on both original and reduced logs.
    fixed_replay = Replay(case, queue_adapter.FIXED)
    for keep in (None, frozenset(CAUSAL_IDS)):
        obs = fixed_replay.run(keep)
        assert obs.error is None
        assert not obs.failures
        assert case.target.offsets(obs.outputs) == (4820,)

    # Under the same 100-replay budget, ddmin exhausts the budget with far more events still left.
    dd_replay = Replay(case, queue_adapter.BUGGY)
    dd_kept, _orig, _final, dd_status = ddmin(dd_replay, budget=100, repeats=2)
    assert dd_status == "budget exhausted"
    assert len(dd_kept) > len(CAUSAL_IDS) * 5
