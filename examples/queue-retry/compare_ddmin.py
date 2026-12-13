"""Compare FaultReplay's offline reducer with ddmin on the 128-record queue-retry workload."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from queue_adapter import BUGGY

from faultreplay.benchmark import ddmin
from faultreplay.reduce import STABILITY_RUNS, reduce_events
from faultreplay.replay import Case, Replay


def compare_budgets(budgets: list[int], repeats: int = STABILITY_RUNS) -> dict:
    case = Case.load(HERE / "events.jsonl", HERE / "state.json", HERE / "assertions.json")
    rows = []
    for budget in budgets:
        fr_replay = Replay(case, BUGGY)
        fr = reduce_events(fr_replay, max_replays=budget, replay_repeats=repeats)
        dd_replay = Replay(case, BUGGY)
        dd_kept, _dd_orig, _dd_final, dd_status = ddmin(dd_replay, budget=budget, repeats=repeats)
        rows.append({
            "budget": budget,
            "faultreplay": {
                "status": fr.status,
                "retained_events": len(fr.best_events),
                "retained_ids": [event.id for event in fr.best_events],
                "replays": fr.runs,
                "single_deletion_verified": fr.single_deletion_verified,
            },
            "ddmin": {
                "status": dd_status,
                "retained_events": len(dd_kept),
                "replays": dd_replay.runs,
            },
        })
    return {
        "example": "queue-retry",
        "total_records": len(case.events),
        "replay_inputs": len(case.inputs),
        "repeats": repeats,
        "results": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--budgets", type=int, nargs="+", default=[40, 60, 80, 100, 160, 260])
    parser.add_argument("--replay-repeats", type=int, default=STABILITY_RUNS)
    args = parser.parse_args(argv)
    print(json.dumps(compare_budgets(args.budgets, repeats=args.replay_repeats), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
