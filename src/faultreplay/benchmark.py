"""Compare FaultReplay's offline reducer with ddmin on seeded, synthetic logs."""

import argparse
import json
from random import Random

from .cli import nonnegative_arg, repeats_arg
from .reduce import Check, Verdict, check_replays, reduce_events
from .replay import Adapter, Case, CountAssertion, Event, Replay


def fixture(seed, mode):
    order = ["begin", "reset", "finish"]
    layout = Random(seed)
    for index in range(24):
        order.insert(layout.randrange(len(order) + 1), f"heartbeat-{index}")
    events = tuple(Event(name, i * 10, name.split("-")[0], {}) for i, name in enumerate(order))
    target = CountAssertion("job.enqueued_once", "job.enqueue", 0, 1000, 1)
    outcomes = Random(7_919 * seed + 101)

    class Simulator:
        def __init__(self):
            self.started = self.reset = False
            self.duplicate = mode == "deterministic" or outcomes.random() < 0.7

        def handle(self, event, clock):
            if event.type == "begin":
                self.started = True
                clock.emit("job.enqueue", {})
            elif event.type == "reset" and self.started:
                self.reset = True
            elif event.type == "finish" and self.reset and self.duplicate:
                clock.emit("job.enqueue", {})

    return Replay(Case(events, {}, (target,), target), Adapter(lambda _state: Simulator()))


def ddmin(replay, budget, repeats):
    current = tuple(event.id for event in replay.inputs)
    original = check_replays(replay, frozenset(current), min(budget, repeats), required=repeats)
    if original.verdict != Verdict.TARGET_FAILURE:
        return current, original, None, "baseline not reproduced"
    partitions = 2
    selected = original
    seen = {frozenset(current): original}
    exhausted = False
    tried = set()
    while current:
        length = len(current)
        partitions = min(partitions, length)
        chunks = [current[i * length // partitions:(i + 1) * length // partitions] for i in range(partitions)]
        complements = [(current[:i * length // partitions] + current[(i + 1) * length // partitions:])
                       for i in range(partitions)]
        for candidate in dict.fromkeys((*chunks, *complements)):
            if candidate == current or candidate in tried:
                continue
            if budget - replay.runs < 2 * repeats:
                exhausted = True
                break
            keep = frozenset(candidate)
            tried.add(candidate)
            check = check_replays(replay, keep, repeats, seen.get(keep), required=repeats)
            seen.setdefault(keep, check)
            if check.verdict == Verdict.TARGET_FAILURE:
                current, selected = candidate, check
                partitions = max(2, partitions - 1)
                tried.clear()
                break
        else:
            if partitions >= length:
                break
            partitions = min(length, 2 * partitions)
            continue
        if exhausted:
            break

    final = None
    if budget - replay.runs >= repeats:
        final = check_replays(replay, frozenset(current), repeats, selected, required=repeats)
    status = "budget exhausted" if exhausted else "complete"
    if final is not None and final.verdict != Verdict.TARGET_FAILURE:
        status = "final replay not reproduced"
    return current, original, final, status


def reproduction(check: Check | None, assertion_id):
    if check is None:
        return None
    matches = sum(run.error is None and assertion_id in run.failures for run in check.observations)
    total = len(check.observations)
    return {"matches": matches, "replays": total, "rate": matches / total if total else None,
            "verdict": check.verdict}


def benchmark(seeds, budget, repeats):
    results = []
    for seed in seeds:
        for mode in ("deterministic", "intermittent"):
            for strategy in ("faultreplay", "ddmin"):
                replay = fixture(seed, mode)
                if strategy == "faultreplay":
                    result = reduce_events(replay, budget, replay_repeats=repeats)
                    kept = [event.id for event in result.best_events]
                    original, final, status = result.original, result.final, result.status
                else:
                    kept, original, final, status = ddmin(replay, budget, repeats)
                results.append({
                    "seed": seed, "mode": mode, "strategy": strategy, "status": status,
                    "original_events": len(replay.inputs), "retained_events": len(kept), "retained_ids": list(kept),
                    "replays": replay.runs, "baseline": reproduction(original, replay.case.target.id),
                    "final": reproduction(final, replay.case.target.id),
                })
    return {"fixture": "synthetic duplicate enqueue", "budget": budget, "repeats": repeats, "results": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2])
    parser.add_argument("--max-replays", type=nonnegative_arg, default=100)
    parser.add_argument("--replay-repeats", type=repeats_arg, default=5)
    args = parser.parse_args()
    print(json.dumps(benchmark(args.seeds, args.max_replays, args.replay_repeats), indent=2))


if __name__ == "__main__":
    main()
