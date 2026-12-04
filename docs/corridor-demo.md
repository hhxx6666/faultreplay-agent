# Corridor light demo

The bundled log contains 15 records, with 13 replay inputs and 2 historical outputs. The target assertion allows at most one `light.turn_on` in `[0, 500)` ms.

| Evidence | Expected result |
| --- | --- |
| Reduction status and budget | Complete with 18 of 100 replays |
| Retained inputs | `motion-01`, `motion-02` and `motion-03` |
| Failing runs on original and reduced inputs | Both produce `light.turn_on` at 50 and 250 ms |
| Final verification | Target reproduced in 2 of 2 replays |
| Single-deletion verification | Yes |
| Regression using the fixed simulator | 2 passed |
| Regression using the buggy simulator | 2 expected failures on `corridor.turn_on_once` |

Run from an environment where the candidate wheel with its `test` extra is installed. In Bash, use the following commands to find the full Markdown report and verify the generated regression.

```sh
faultreplay demo --output corridor-demo
faultreplay current report --output corridor-demo
regression="$(faultreplay current regression --output corridor-demo)" && python -m pytest -q "$regression"
```

The demo uses deterministic fixtures and logs its own run ID. The candidate CI artifact includes the full report, the current manifest and the data alongside the wheel.
