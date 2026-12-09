import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from faultreplay import corridor
from faultreplay.cli import main

EXAMPLE = Path(corridor.__file__).parent / "examples" / "corridor"


def reduce_args(output, simulator, events=None):
    return [
        "reduce", "--events", str(events or EXAMPLE / "original.jsonl"),
        "--initial-state", str(EXAMPLE / "initial_state.json"),
        "--assertions", str(EXAMPLE / "assertions.json"),
        "--simulator", simulator, "--output", str(output),
    ]


def published_files(output):
    manifest = json.loads((output / "current.json").read_text(encoding="utf-8"))
    assert manifest["format"] == "faultreplay-artifacts"
    assert manifest["schema_version"] == 1
    paths = {key: output / path for key, path in manifest["artifacts"].items()}
    run = output / ".runs" / manifest["run_id"]
    assert all(path.parent == run for path in paths.values())
    return paths


def test_exported_pytest_reproduces_same_assertion_on_both_logs(tmp_path, capsys):
    output = tmp_path / "demo output"
    assert main(["demo", "--output", str(output)]) == 0
    assert "Single-deletion verified: yes" in capsys.readouterr().out
    artifacts = published_files(output)
    run = artifacts["report"].parent
    assert {file.name for file in run.iterdir()} == {
        "original.jsonl", "reduced.jsonl", "initial_state.json", "assertions.json", "test_regression.py", "report.md",
    }
    reduced = [json.loads(line) for line in artifacts["reduced"].read_text(encoding="utf-8").splitlines()]
    assert [(r["offset_ms"], r["payload"]["active"]) for r in reduced] == [(50, True), (150, False), (250, True)]
    report = artifacts["report"].read_text(encoding="utf-8")
    assert "15 records, 13 inputs, 2 historical outputs" in report
    assert "Final verification" in report
    assert "[50, 250]" in report

    pytest_args = [sys.executable, "-m", "pytest", "-q", "test_regression.py"]
    fixed = subprocess.run(pytest_args, cwd=run, capture_output=True, text=True, timeout=30, check=False)
    assert fixed.returncode == 0, fixed.stdout + fixed.stderr
    assert "2 passed" in fixed.stdout
    buggy = subprocess.run(
        pytest_args + ["-p", "faultreplay.pytest_plugin", "--faultreplay-simulator", "faultreplay.corridor:BUGGY"],
        cwd=run, capture_output=True, text=True, timeout=30, check=False,
    )
    assert buggy.returncode == 1, buggy.stdout + buggy.stderr
    assert "2 failed" in buggy.stdout
    assert "test_target_assertion[original]" in buggy.stdout
    assert "test_target_assertion[reduced]" in buggy.stdout
    expected = "AssertionError: corridor.turn_on_once | light.turn_on [0, 500) ms <= 1. Observed 2 at [50, 250] ms."
    # 只数断言详情行：pytest 会按终端宽度截断 `FAILED ...` 摘要行，摘要里的次数随平台变化。
    details = [line for line in buggy.stdout.splitlines() if line.startswith("E ") and expected in line]
    assert len(details) == 2, buggy.stdout


def test_invalid_last_input_is_reported_before_any_replay(tmp_path, capsys):
    events = tmp_path / "bad.jsonl"
    events.write_text(
        (EXAMPLE / "original.jsonl").read_text(encoding="utf-8")
        + '{"id":"bad","offset_ms":500,"type":"sensor.motion","payload":{"active":"yes"}}\n',
        encoding="utf-8",
    )
    output = tmp_path / "results"
    assert main(reduce_args(output, "faultreplay.corridor:BUGGY", events)) == 2
    assert "Undetermined" in capsys.readouterr().err
    artifacts = published_files(output)
    assert artifacts.keys() == {"report"}
    report = artifacts["report"].read_text(encoding="utf-8")
    assert "sensor.motion requires a boolean active field" in report
    assert "Replays — 0 / 100" in report


def test_stable_non_reproduction_exports_report_only(tmp_path):
    assert main(reduce_args(tmp_path, "faultreplay.corridor:FIXED")) == 1
    artifacts = published_files(tmp_path)
    assert artifacts.keys() == {"report"}
    report = artifacts["report"].read_text(encoding="utf-8")
    assert "baseline not reproduced" in report
    assert report.count("1 matching output(s) at `[50]` ms") == 2


def test_missing_cli_model_falls_back_and_reports_budget(tmp_path):
    args = reduce_args(tmp_path, "faultreplay.corridor:BUGGY")
    assert main(args + ["--model", "faultreplay.corridor:missing", "--max-replays", "8"]) == 0
    report = published_files(tmp_path)["report"].read_text(encoding="utf-8")
    assert "budget exhausted" in report
    assert "Replays — 8 / 8" in report
    assert 'single `["motion-01"]`' in report
    assert "Single-deletion verified — no" in report
    assert "could not load" in report


def test_reused_output_points_only_to_the_current_run(tmp_path, capsys, monkeypatch):
    output = tmp_path / "shared output"
    monkeypatch.chdir(tmp_path)
    args = ["demo", "--output", output.name]
    assert main(args) == 0
    first = published_files(output)
    capsys.readouterr()
    assert main(["current", "regression", "--output", output.name]) == 0
    assert capsys.readouterr().out.strip() == first["regression"].as_posix()

    assert main([*args, "--max-replays", "0"]) == 1
    middle = published_files(output)
    assert middle.keys() == {"report"}
    assert list(middle["report"].parent.iterdir()) == [middle["report"]]
    assert "report only" in middle["report"].read_text(encoding="utf-8")
    assert first["regression"].is_file()
    assert not (output / "test_regression.py").exists()
    capsys.readouterr()
    assert main(["current", "regression", "--output", output.name]) == 1
    unsupported = capsys.readouterr()
    assert unsupported.out == "" and "only a report" in unsupported.err
    assert main(["current", "report", "--output", output.name]) == 0
    assert capsys.readouterr().out.strip() == middle["report"].as_posix()

    assert main(args) == 0
    last = published_files(output)
    assert len({paths["report"].parent for paths in (first, middle, last)}) == 3
    capsys.readouterr()
    assert main(["current", "regression", "--output", output.name]) == 0
    test_path = Path(capsys.readouterr().out.strip())
    assert test_path == last["regression"]
    monkeypatch.chdir(output)
    assert test_path.is_absolute() and test_path.is_file()
    fixed = subprocess.run([sys.executable, "-m", "pytest", "-q", test_path.name],
                           cwd=test_path.parent, capture_output=True, text=True, timeout=30, check=False)
    assert fixed.returncode == 0, fixed.stdout + fixed.stderr
    assert "2 passed" in fixed.stdout


@pytest.mark.parametrize("fail_at", ["file", "manifest"])
def test_failed_export_preserves_last_complete_run(tmp_path, monkeypatch, fail_at):
    args = ["demo", "--output", str(tmp_path)]
    assert main(args) == 0
    current = (tmp_path / "current.json").read_bytes()
    paths = published_files(tmp_path)
    previous_report = paths["report"].read_bytes()
    write = Path.write_text
    replace = Path.replace

    def interrupt_write(path, *args, **kwargs):
        if path.name == "reduced.jsonl" and fail_at == "file":
            raise OSError("simulated artifact write failure")
        return write(path, *args, **kwargs)

    def interrupt_publish(path, target):
        if path.name == "current.json" and fail_at == "manifest":
            raise OSError("simulated manifest publish failure")
        return replace(path, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_text", interrupt_write)
        patch.setattr(Path, "replace", interrupt_publish)
        assert main(args) == 2

    assert (tmp_path / "current.json").read_bytes() == current
    assert paths["report"].read_bytes() == previous_report
    assert not list((tmp_path / ".runs").glob(".staging-*"))
    assert main(args) == 0


def test_unrelated_manifest_and_legacy_files_are_preserved(tmp_path):
    manifest = tmp_path / "current.json"
    regression = tmp_path / "test_regression.py"
    manifest.write_text('{"owner":"external"}', encoding="utf-8")
    regression.write_text("# A user-owned file", encoding="utf-8")
    args = ["demo", "--output", str(tmp_path)]
    assert main(args) == 2
    assert manifest.read_text(encoding="utf-8") == '{"owner":"external"}'
    manifest.rename(tmp_path / "saved.json")
    assert main([*args, "--max-replays", "0"]) == 1
    assert published_files(tmp_path).keys() == {"report"}
    assert regression.read_text(encoding="utf-8") == "# A user-owned file"


def test_version_flag_matches_pyproject(capsys):
    with (Path(__file__).resolve().parents[1] / "pyproject.toml").open("rb") as handle:
        expected = tomllib.load(handle)["project"]["version"]
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"faultreplay {expected}"
