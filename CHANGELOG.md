# Changelog

## v0.3.0

- Harden GitHub Actions CI with top-level `permissions: { contents: read }`, `actions/checkout@v7` (`persist-credentials: false`), `windows-latest` + `ubuntu-latest` matrix, Python 3.13 coverage, and `ruff check` static analysis.
- Add `[project.urls]` metadata, a Format Support Issue Form, and a manual (`workflow_dispatch`) PyPI OIDC Trusted Publishing workflow gated by `ruff`, `pytest`, and version/changelog checks.

## v0.2.0

Released from v0.2.0-rc.1 without code changes.

- Each export is isolated by run ID. Reusing an output directory after a report-only run makes `current.json` point only to the new report.
- Print absolute paths with `faultreplay current report` and `faultreplay current regression`. Update integrations that assume `<output>/test_regression.py` is the latest export.
- Set `--replay-repeats` to require more matching replays per decision. Reports show the observed reproduction rate and the offline benchmark compares the reducer with ddmin on seeded synthetic cases.
- A separate CI job installs the candidate wheel in a clean environment. It runs the offline demo and the regression discovered through the manifest, then attaches the wheel and example bundle to that workflow run.

Build and try the candidate from this checkout.

```sh
python -m pip wheel --no-deps --wheel-dir dist .
python -m pip install "./dist/faultreplay_agent-0.2.0-py3-none-any.whl[test]"
faultreplay demo
faultreplay current report
```

The CI artifact name includes the source commit. The bundled example uses the [corridor light simulator](docs/corridor-demo.md).
