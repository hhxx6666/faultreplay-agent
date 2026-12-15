# FaultReplay Agent

FaultReplay Agent replays an event log against a target assertion, reduces it within a replay budget while preserving the same failure, and exports a pytest regression test.

[简体中文](README.zh-CN.md) · [Changelog](CHANGELOG.md) · [MIT](LICENSE)

![15 captured records reduced to the 3 motion events that still reproduce the corridor light fault](docs/reduction.png)

```sh
python -m pip install -e ".[test]"
faultreplay demo
```

Python 3.11 or newer. Once installed, both the demo and the tests run offline — no API key needed.

[Changes in v0.3.0](CHANGELOG.md) · [Corridor demo evidence](docs/corridor-demo.md)

```text
Original log: 15 records (13 replay inputs)
Target: corridor.turn_on_once | light.turn_on [0, 500) ms <= 1
Status: complete; replays: 18/100
Manifest: faultreplay-output/current.json
Report: faultreplay-output/.runs/<run-id>/report.md
Reduced inputs: 3 (motion-01, motion-02, motion-03)
Observed light.turn_on at [50, 250] ms (original) and [50, 250] ms (reduced)
Single-deletion verified: yes
Verify exported regression: python -m pytest -q "faultreplay-output/.runs/<run-id>/test_regression.py"
```

## Verify the corridor light regression

The exported `test_regression.py` runs the same assertion against `original.jsonl` and `reduced.jsonl`: at most one `light.turn_on` within `[0, 500)` ms.

Copy the pytest commands the demo prints, or resolve the test from the current manifest. In Bash, run each command separately to see the expected result.

```sh
regression="$(faultreplay current regression)" && python -m pytest -q "$regression"
regression="$(faultreplay current regression)" && python -m pytest -q "$regression" -p faultreplay.pytest_plugin --faultreplay-simulator faultreplay.corridor:BUGGY
```

| Simulator | Light-on times, original and reduced logs | pytest result |
| --- | --- | --- |
| Fixed (the exported test's default) | 50 ms in both | `2 passed` |
| Buggy | 50 and 250 ms in both | `2 failed`, both violating `corridor.turn_on_once` |

To move the generated test into your own project, copy `original.jsonl`, `reduced.jsonl`, `initial_state.json` and `assertions.json` next to the test file, and install FaultReplay Agent plus the matching simulator adapter. The source example lives in `src/faultreplay/examples/corridor/`.

## Realistic 128-record scale example: message-queue retry & stale commit

For a larger workload closer to production logs, [examples/queue-retry](examples/queue-retry/README.md) models a worker pool with 128 captured records (126 replay inputs across 6 background categories + unrelated jobs sharing `queue.lease_acquire` / `worker.commit` + 4 causal events for a lease-expiry / stale-commit fencing bug).

![FaultReplay vs ddmin on the 128-record queue-retry workload: 126 inputs reduced to 4 causal events in 56 replays vs 426 replays for ddmin](docs/queue-retry-comparison.png)

| Replay budget (`repeats=2`) | FaultReplay offline | `ddmin` baseline |
| --- | --- | --- |
| 30 | 6 events left (`30/30`) | 94 events left (`30/30`) |
| 100 (default) | **4 events (`56/100`, complete & verified)** | 55 events left (`100/100`, budget exhausted) |
| 500 | **4 events (`56/500`, complete & verified)** | 4 events (`426/500`, complete) |

Reproduce the comparison locally with `python examples/queue-retry/compare_ddmin.py`.

## Bring your own event log

[Try the standalone webhook example](examples/webhook-service/README.md) or the [128-record queue-retry example](examples/queue-retry/README.md) to start with an application module outside the installed package and run the generated regression against its buggy and fixed versions.

Each JSONL line carries a unique `id`, a non-negative integer `offset_ms`, an event `type` and an object `payload`. Write the log in ascending `offset_ms`; events sharing a timestamp run in file order. `direction` defaults to `input`. Mark past outputs with `"direction":"output"` so the report can show them. Every replay starts from a copy of the initial state at 0 ms, advances a virtual clock to each event's original offset and injects the input.

```jsonl
{"id":"motion-01","offset_ms":50,"type":"sensor.motion","payload":{"active":true}}
{"id":"history-on-01","offset_ms":50,"type":"light.turn_on","payload":{"light":"corridor"},"direction":"output"}
```

The initial state is a JSON object such as `{"motion": false}`. The assertion file holds one or more count assertions and names the failure to reproduce with `target_assertion_id`. `window_ms` includes its start and excludes its end.

```json
{
  "target_assertion_id": "corridor.turn_on_once",
  "assertions": [
    {"id": "corridor.turn_on_once", "output_type": "light.turn_on", "window_ms": [0, 500], "max_count": 1}
  ]
}
```

Define an instance of `faultreplay.replay.Adapter` in an importable Python module. Its `create(initial_state)` builds one simulator per replay. The simulator implements `handle(event, clock)`, reads the virtual time from `clock.now_ms` and emits output for that instant with `clock.emit(output_type, payload)`. The optional `validate_initial` and `validate_event` check your input before the first replay.

```sh
faultreplay reduce --events events.jsonl --initial-state initial_state.json --assertions assertions.json --simulator my_app.replay:BUGGY --regression-simulator my_app.replay:FIXED --max-replays 100 --output replay-result
```

`--regression-simulator` selects the adapter the exported test uses by default; without it, `--simulator` is reused. The CLI exits `0` when it exported a regression test, `1` when this run only produced a diagnostic report, and `2` on bad arguments, bad input or a write error.

## Reuse an output directory

Each run writes its report and optional pytest bundle under `.runs/<run-id>/` inside `--output`. FaultReplay updates `current.json` after every file in that run is ready. The manifest lists paths relative to the output directory. Older runs remain available by their run IDs. A report-only run publishes just the new report in the manifest. If publication fails, the previous manifest still points to its complete run.

Use `faultreplay current report --output replay-result` to print the absolute path to the current report. Use `faultreplay current regression --output replay-result` to print the absolute path to the test for CI. Both commands accept a relative output directory. The latter exits `1` with no path on standard output when the manifest contains only a report. If you reuse a directory created by v0.1, select files through the manifest. Legacy flat files stay where they were originally written.

## Models and replay budget

FaultReplay ships with a zero-dependency OpenAI-compatible Responses API adapter (`faultreplay.openai:suggest`), so you can try LLM-assisted reduction out of the box without installing any extra SDK:

```sh
OPENAI_API_KEY="sk-..." faultreplay demo --model faultreplay.openai:suggest
```

Environment variables supported by `faultreplay.openai:suggest`:
- `OPENAI_API_KEY` (required)
- `OPENAI_BASE_URL` (optional, default `https://api.openai.com/v1`; a trailing `/responses` path is normalized automatically)
- `OPENAI_MODEL` (optional, default `gpt-5.4-mini`)
- `OPENAI_TIMEOUT` (optional positive seconds, default `45`)

You can also pass your own `--model my_app.model:suggest` callback. `suggest(system_prompt, message_json)` receives the runtime prompt along with the target assertion, the current event ids and summaries, the current observation and the latest replay results. It returns JSON text shaped like `{"remove_ids":["temp-01","temp-02"]}`. The program validates the suggestion and runs the replays itself. If the model cannot be loaded, raises, or suggests something invalid, a deterministic strategy takes over and tries event categories, contiguous spans and single-event deletions in turn.

`--max-replays` defaults to 100 and counts every actual replay, including baseline, candidate and final checks. Each check runs twice by default, comparing the timing, type and content of emitted events. Use `--replay-repeats` to require more matching runs. A candidate must finish cleanly and violate the target assertion consistently. Errors or differences make the check undetermined. If the baseline fails to reproduce reliably, the report records its observations and stops. The reducer reserves a full repeat check before attempting any deletion.

When the budget runs out, `report.md` lists the shortest sequence found and verified in that run and the deletion batches still unchecked, and flags any batch whose replays were undetermined. The report only says `Single-deletion verified: yes` when every single-event deletion of the current sequence produced a stable result without the target assertion failing.

## Development

```sh
python -m pytest -q
faultreplay demo --max-replays 8 --output faultreplay-output/budget-8
python -m faultreplay.benchmark --seeds 0 1 2 --max-replays 150 --replay-repeats 5
```

The benchmark compares the offline reducer and ddmin on the same synthetic event order, replay budget and seeded failure pattern. JSON records original and retained event counts, actual replays and reproduction rates at baseline and final verification. Intermittent trials separate an observed failure rate from permission to reduce. The fixture groups irrelevant events by type, so it illustrates that workload and does not rank strategies across applications.

The command above reduced all three deterministic cases from 27 inputs to 3 in 40 replays each. Under the same 150-replay budget, ddmin retained 17, 6 and 9 inputs. With intermittent outcomes, the three original logs reproduced the target 3/5, 4/5 and 3/5 times. Neither strategy accepted those baselines for reduction.

GitHub Actions runs `ruff` static checks, the test suite, the offline demo and the generated regression test on Ubuntu and Windows across Python 3.11, 3.12 and 3.13. The suite uses a stub model to exercise suggestions, replay feedback and the offline fallback, and it verifies that the exported test fails on the buggy simulator and passes on the fixed one.

## Running without cloning

The wheel attached to the GitHub release runs the demo directly, and that is the path CI verifies:

```sh
uvx --from https://github.com/hhxx6666/faultreplay-agent/releases/download/v0.4.0/faultreplay_agent-0.4.0-py3-none-any.whl faultreplay demo
```

If the package is published to PyPI later, the shorter form `uvx --from faultreplay-agent faultreplay demo` works too. Until a PyPI project exists that form fails with *no matching distribution*, so use the release URL above.

## Publishing to PyPI

`.github/workflows/publish.yml` is triggered manually (`workflow_dispatch`) so publishing to PyPI always requires explicit confirmation. Before running it for the first time:

1. Verify that the package name `faultreplay-agent` is available or owned by your PyPI account.
2. Create a GitHub Actions Environment named `pypi` in repository settings.
3. Register `.github/workflows/publish.yml` as a PyPI Trusted Publisher bound to this repository and the `pypi` environment.

## License
[MIT](LICENSE)
