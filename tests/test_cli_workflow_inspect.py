from __future__ import annotations

import json
import subprocess
from pathlib import Path

import h5py
import numpy as np
import pytest

from fda_mimo_gprmax.cli import main
from fda_mimo_gprmax.config import load_scenario
from fda_mimo_gprmax.parsing import parse_tx_outputs
from fda_mimo_gprmax.processing import make_snapshot
from fda_mimo_gprmax.serialization import write_snapshot_h5


def test_cli_workflow_dry_run_uses_variant_subdir(scenario_yaml, tmp_path, capsys):
    code = main(["workflow", str(scenario_yaml), "--variant", "target", "--run-dir", str(tmp_path / "scene"), "--dry-run"])
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["ok"] is True
    assert payload["render_plan"]["run_dir"].endswith("target")


@pytest.mark.parametrize("geometry_only", [False, True])
def test_cli_workflow_and_process(
    monkeypatch, scenario_yaml, synthetic_out_factory, tmp_path, capsys,
    geometry_only,
):
    source = synthetic_out_factory("source.out")

    def fake_run(command, **kwargs):
        if not geometry_only:
            Path(command[3]).with_suffix(".out").write_bytes(source.read_bytes())
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    scene = tmp_path / "scene"
    args = ["workflow", str(scenario_yaml), "--run-dir", str(scene)]
    if geometry_only:
        args.append("--geometry-only")
    assert main(args) == 0
    payload = json.loads(capsys.readouterr().out)
    run = scene / "target"
    assert payload["run_dir"] == str(run)
    manifest = json.loads((run / "logs/run_manifest.json").read_text())
    assert manifest["stage"] == "complete"
    if geometry_only:
        assert payload["geometry_only"] is True
        assert not (run / "processed/snapshot.h5").exists()
        return

    assert payload["diagnostics"] == {}
    processed = tmp_path / "processed"
    args = [
        "process", str(scenario_yaml), "--raw-dir", str(run / "raw"),
        "--processed-dir", str(processed), "--no-diagnostics",
    ]
    assert main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["diagnostics"] == {}
    with (
        h5py.File(run / "processed/snapshot.h5") as workflow,
        h5py.File(processed / "snapshot.h5") as standalone,
    ):
        for name in ["time_traces", "frequency_tensor_raw", "frequency_tensor_cal"]:
            np.testing.assert_array_equal(
                workflow[f"snapshot/{name}"][...],
                standalone[f"snapshot/{name}"][...],
            )
    assert main([*args, "--no-normalize"]) == 0
    capsys.readouterr()
    with h5py.File(processed / "snapshot.h5") as standalone:
        assert "snapshot/frequency_tensor_cal" not in standalone


@pytest.mark.parametrize("command", ["render", "run"])
def test_cli_explicit_run_dir_is_variant_directory(
    command, scenario_yaml, tmp_path, capsys,
):
    run = tmp_path / "variant"
    args = [command, str(scenario_yaml), "--variant", "target", "--run-dir", str(run)]
    if command == "run":
        args.append("--dry-run")
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    assert (run / "config/generated_tx_000.in").is_file()
    assert not (run / "target").exists()


def _mock_real_scene(scenario_yaml, synthetic_out_factory, tmp_path):
    scenario = load_scenario(scenario_yaml)
    scene = tmp_path / "scene"
    raw = scene / "target" / "raw"
    raw.mkdir(parents=True)
    paths = []
    for i in range(scenario.nt):
        src = synthetic_out_factory(f"cli_tx_{i:03d}.out", iterations=16)
        dst = raw / f"tx_{i:03d}.out"
        dst.write_bytes(src.read_bytes())
        paths.append(dst)
    snapshot = make_snapshot(parse_tx_outputs(paths, "Ez", expected_nrx=scenario.nr), scenario)
    write_snapshot_h5(snapshot, scene / "target" / "processed" / "snapshot.h5")
    return scene


def test_cli_inspect_run(scenario_yaml, synthetic_out_factory, tmp_path, capsys):
    scene = _mock_real_scene(scenario_yaml, synthetic_out_factory, tmp_path)
    code = main(["inspect-run", str(scene)])
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["decision"] == "ACCEPTED_FOR_REAL_FULLWAVE_TARGET_SNAPSHOT"
    assert (scene / "diagnostics" / "run_analysis_report.md").exists()


def test_cli_protocol_real_labels_real_run_and_limits_v5_v8(scenario_yaml, synthetic_out_factory, tmp_path, capsys):
    scene = _mock_real_scene(scenario_yaml, synthetic_out_factory, tmp_path)
    code = main(["protocol-real", str(scene), "--allow-not-accepted"])
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["type"] == "real-run"
    assert payload["checks"]["V5"].startswith("NOT_EVALUATED")


def test_render_requires_variant_for_shared_directory(scenario_yaml, tmp_path):
    run = tmp_path / "variant"
    assert main(["render", str(scenario_yaml), "--run-dir", str(run)]) == 1
    assert not run.exists()


def test_process_rejects_changed_raw(scenario_yaml, synthetic_out_factory, tmp_path, monkeypatch):
    source = synthetic_out_factory("source.out")
    def solve(command, **kwargs):
        Path(command[3]).with_suffix(".out").write_bytes(source.read_bytes())
        return subprocess.CompletedProcess(command, 0)
    monkeypatch.setattr(subprocess, "run", solve)
    run = tmp_path / "run"
    assert main(["run", str(scenario_yaml), "--run-dir", str(run)]) == 0
    with h5py.File(run / "raw/tx_001.out", "a") as h5:
        h5["rxs/rx1/Ez"][0] = 123.0
    assert main(["process", str(scenario_yaml), "--raw-dir", str(run / "raw")]) == 1
    assert not (run / "processed/snapshot.h5").exists()
