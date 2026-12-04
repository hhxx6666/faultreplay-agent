from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import uuid4

from .reduce import Check, Proposal, Reduction, observation_data
from .replay import Case, CountAssertion, Event, InputError, json_text


CURRENT_MANIFEST = "current.json"
RUNS_DIRECTORY = ".runs"
ARTIFACT_NAMES = {
    "report": "report.md",
    "regression": "test_regression.py",
    "original": "original.jsonl",
    "reduced": "reduced.jsonl",
    "initial_state": "initial_state.json",
    "assertions": "assertions.json",
}


REGRESSION = '''from pathlib import Path

import pytest

from faultreplay.references import load_adapter
from faultreplay.replay import Case, Replay


HERE = Path(__file__).resolve().parent
DEFAULT_SIMULATOR = {adapter!r}


@pytest.mark.parametrize("log", ["original", "reduced"])
def test_target_assertion(log, request):
    reference = request.config.getoption("--faultreplay-simulator", default=None) or DEFAULT_SIMULATOR
    case = Case.load(HERE / f"{{log}}.jsonl", HERE / "initial_state.json", HERE / "assertions.json")
    observation = Replay(case, load_adapter(reference)).run()
    assert observation.error is None, f"{{log}} replay could not finish: {{observation.error}}"
    offsets = list(case.target.offsets(observation.outputs))
    assert case.target.id not in observation.failures, (
        f"{{case.target.describe()}}. Observed {{len(offsets)}} at {{offsets}} ms."
    )
'''


def events_jsonl(events: tuple[Event, ...]) -> str:
    lines = []
    for event in events:
        record = asdict(event)
        if event.direction == "input":
            del record["direction"]
        lines.append(json.dumps(record, allow_nan=False) + "\n")
    return "".join(lines)


def check_lines(label: str, check: Check, target: CountAssertion) -> list[str]:
    lines = [f"- {label} — **{check.verdict}**"]
    reproduced = sum(run.error is None and target.id in run.failures for run in check.observations)
    if check.observations:
        total = len(check.observations)
        lines.append(f"  - Target reproduced in {reproduced}/{total} replays ({reproduced / total:.0%}).")
    if check.reason:
        lines.append(f"  - {check.reason}")
    for index, run in enumerate(check.observations, start=1):
        data = observation_data(run, target)
        lines.append(f"  - Replay {index} — {data['target_count']} matching output(s) at "
                     f"`{data['target_offsets_ms']}` ms. Failed assertions `{json_text(data['failed_assertion_ids'])}`.")
        if run.error is not None:
            lines.append(f"    - Replay error `{json_text(run.error)}`. Output before interruption is partial.")
        if check.reason == "repeat observations differ":
            trace = [{"offset_ms": output.offset_ms, "type": output.type,
                      "payload": json.loads(output.payload_json)} for output in run.outputs]
            lines.append(f"    - Output trace `{json_text(trace)}`")
    return lines


def proposal_lines(proposals: tuple[Proposal, ...]) -> list[str]:
    return [f"- {p.source} `{json_text(p.remove_ids)}`" for p in proposals] or ["- None"]


def report(case: Case, result: Reduction, simulator: str) -> str:
    history = [event for event in case.events if event.direction == "output"]
    lines = [
        "# FaultReplay report", "",
        f"- Status — **{result.status}**",
        f"- Export — {'regression bundle' if result.exportable else 'report only'}",
        f"- Simulator — `{simulator}`",
        f"- Original log — {len(case.events)} records, {len(case.inputs)} inputs, {len(history)} historical outputs",
        f"- Shortest accepted input sequence — {len(result.best_events)} events" if result.exportable
        else f"- Input sequence under review — {len(result.best_events)} events",
        f"- Kept IDs — `{json_text([event.id for event in result.best_events])}`",
        f"- Target — `{case.target.describe()}`",
        f"- Replays — {result.runs} / {result.max_replays}",
        f"- Required matching replays per check — {result.replay_repeats}",
        f"- Single-deletion verified — {'yes' if result.single_deletion_verified else 'no'}",
        "", "## Observations", "",
    ]
    lines.extend(check_lines("Original inputs", result.original, case.target))
    if result.best_events != case.inputs:
        lines.extend(check_lines("Shortest candidate when accepted", result.best_check, case.target))
    if result.final is not None:
        lines.extend(check_lines("Final verification", result.final, case.target))
    if history:
        lines.extend(["", "## Historical outputs from the log", ""])
        lines.extend(f"- `{json_text(event.id)}` `{json_text(event.type)}` at {event.offset_ms} ms" for event in history)
    lines.extend(["", "## Deletion attempts", ""])
    for attempt in result.attempts:
        proposal = attempt.proposal
        label = f"{proposal.source} `{json_text(proposal.remove_ids)}` from {attempt.remaining_before} inputs"
        lines.extend(check_lines(label, attempt.check, case.target))
    if not result.attempts:
        lines.append("- None")
    lines.extend(["", "## Unchecked deletions of the selected sequence", "", *proposal_lines(result.unchecked)])
    lines.extend(["", "## Inconclusive deletions of the selected sequence", "", *proposal_lines(result.inconclusive)])
    if result.model_fallbacks:
        lines.extend(["", "## Offline fallback", ""])
        lines.extend(f"- `{json_text(message)}`" for message in result.model_fallbacks)
    return "\n".join(lines) + "\n"


def _read_manifest_paths(output: Path) -> dict[str, Path]:
    try:
        manifest = json.loads((output / CURRENT_MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise InputError(f"Could not read {output / CURRENT_MANIFEST}: {exc}") from exc
    if (not isinstance(manifest, dict) or manifest.get("format") != "faultreplay-artifacts"
            or manifest.get("schema_version") != 1):
        raise InputError("Invalid current artifact manifest version")
    run_id = manifest.get("run_id")
    if not isinstance(run_id, str) or not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise InputError("Invalid run ID in current artifact manifest")
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict) or artifacts.keys() not in ({"report"}, ARTIFACT_NAMES.keys()):
        raise InputError("Unexpected artifacts in current artifact manifest")
    run_dir = Path(RUNS_DIRECTORY) / run_id
    paths = {name: run_dir / ARTIFACT_NAMES[name] for name in artifacts}
    if any(path.as_posix() != artifacts[name] for name, path in paths.items()):
        raise InputError("Invalid artifact path in current artifact manifest")
    return {name: output / path for name, path in paths.items()}


def current_artifacts(output: Path) -> dict[str, Path]:
    paths = _read_manifest_paths(output)
    if not all(path.is_file() for path in paths.values()):
        raise InputError("Current artifact manifest refers to missing files")
    return paths


def write_report(output: Path, text: str, artifacts: dict[str, str] | None = None) -> dict[str, Path]:
    """Write a complete run, then atomically point readers at it."""
    runs = output / RUNS_DIRECTORY
    runs.mkdir(parents=True, exist_ok=True)
    run_id = uuid4().hex
    run_dir = Path(RUNS_DIRECTORY) / run_id
    texts = {"report": text, **(artifacts or {})}
    paths = {name: run_dir / ARTIFACT_NAMES[name] for name in texts}
    manifest = {
        "format": "faultreplay-artifacts",
        "schema_version": 1,
        "run_id": run_id,
        "artifacts": {name: path.as_posix() for name, path in paths.items()},
    }
    links = [f"- [{ARTIFACT_NAMES[name]}]({path.name})" for name, path in paths.items() if name != "report"]
    texts["report"] += (
        "\n## Run artifacts\n\n"
        f"Run ID `{run_id}`. [Current artifact manifest](../../{CURRENT_MANIFEST}).\n"
        + ("\n" + "\n".join(links) + "\n" if links else "")
    )
    with TemporaryDirectory(prefix=".staging-", dir=runs) as staging_path:
        staging = Path(staging_path)
        contents = staging / "run"
        contents.mkdir()
        for name, content in texts.items():
            (contents / paths[name].name).write_text(content, encoding="utf-8", newline="\n")
        pointer = staging / CURRENT_MANIFEST
        pointer.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
        target = output / CURRENT_MANIFEST
        if target.exists() or target.is_symlink():
            try:
                _read_manifest_paths(output)
            except InputError as exc:
                raise FileExistsError(f"{target} is not a FaultReplay manifest. Choose another output directory.") from exc
        contents.rename(output / run_dir)
        pointer.replace(target)
    return {name: output / path for name, path in paths.items()}


def write_result(output: Path, case: Case, result: Reduction, simulator: str,
                 regression_simulator: str) -> dict[str, Path]:
    artifacts = None
    if result.exportable:
        assertions = {
            "target_assertion_id": case.target.id,
            "assertions": [{"id": a.id, "output_type": a.output_type,
                            "window_ms": [a.start_ms, a.end_ms], "max_count": a.max_count} for a in case.assertions],
        }
        artifacts = {
            "original": events_jsonl(case.events),
            "reduced": events_jsonl(result.best_events),
            "initial_state": json.dumps(case.initial_state, indent=2, allow_nan=False) + "\n",
            "assertions": json.dumps(assertions, indent=2) + "\n",
            "regression": REGRESSION.format(adapter=regression_simulator),
        }
    return write_report(output, report(case, result, simulator), artifacts)
