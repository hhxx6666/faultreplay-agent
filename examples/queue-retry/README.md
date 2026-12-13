# Replay a 128-record message-queue retry & stale-commit fault

This standalone example models a message-queue worker pool (`worker.py`) where a stalled worker `w-1` wakes up after its lease expired and another worker `w-2` already committed retry attempt 2 for `ord-4092`. Because the buggy pool checks historical lease membership instead of the active fencing token, `order.commit:ord-4092` fires twice (`4820 ms` and `6310 ms`).

The captured log (`events.jsonl`) has **128 records (126 replay inputs + 2 historical outputs)**:
- 118 background events across 6 operational categories (`worker.heartbeat`, `metrics.scrape`, `queue.poll_empty`, `cache.evict`, `health.probe`, `config.poll`)
- 4 unrelated-job events (`ord-4081`, `ord-4095`) sharing the exact same `queue.lease_acquire` and `worker.commit` event types as the failing job
- 4 causal input events for `ord-4092` (`lease-acquire-ord4092`, `lease-expire-ord4092`, `retry-dispatch-ord4092`, `stale-commit-ord4092`)

## Run the reduction and verify the exported pytest regression

Copy this directory into a standalone folder (or run directly inside `examples/queue-retry/` with `faultreplay-agent[test]` installed):

```sh
python -m faultreplay reduce \
  --events events.jsonl \
  --initial-state state.json \
  --assertions assertions.json \
  --simulator queue_adapter:BUGGY \
  --regression-simulator queue_adapter:FIXED \
  --max-replays 100 \
  --output replay-result

regression="$(python -m faultreplay current regression --output replay-result)" && python -m pytest -q "$regression"
regression="$(python -m faultreplay current regression --output replay-result)" && python -m pytest -q "$regression" -p faultreplay.pytest_plugin --faultreplay-simulator queue_adapter:BUGGY
```

Under the default `--max-replays 100` budget (`--replay-repeats 2`):
- **FaultReplay** completes in **56 / 100 replays**, reducing **126 inputs → 4 causal events** with `Single-deletion verified: yes`.
- The exported `test_regression.py` passes (`2 passed`) on `queue_adapter:FIXED` (fencing-token check enabled, single commit at `4820 ms`) and fails (`2 failed`) on `queue_adapter:BUGGY` (duplicate commit at `4820 ms` and `6310 ms`).

## Compare against `ddmin` on the same log

```sh
python compare_ddmin.py --budgets 30 50 70 100 180 300 500
```

| Replay budget (`repeats=2`) | FaultReplay retained (replays used) | `ddmin` retained (replays used) |
| --- | --- | --- |
| 30 | 6 events (`30/30`, budget exhausted) | 94 events (`30/30`, budget exhausted) |
| 50 | 4 events (`50/50`, budget exhausted) | 79 events (`50/50`, budget exhausted) |
| 100 (default) | **4 events (`56/100`, complete & verified)** | 55 events (`100/100`, budget exhausted) |
| 300 | **4 events (`56/300`, complete & verified)** | 13 events (`300/300`, budget exhausted) |
| 500 | **4 events (`56/500`, complete & verified)** | 4 events (`426/500`, complete) |

On this 126-input workload, FaultReplay reaches the verified 4-event minimal reproducer in **56 replays** vs **426 replays** for `ddmin` (**86.9% fewer replays**).
