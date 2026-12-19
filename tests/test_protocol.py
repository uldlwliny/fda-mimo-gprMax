from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from fda_mimo_gprmax.cli import main
from fda_mimo_gprmax.config import load_scenario
from fda_mimo_gprmax.protocol import (
    CHECK_BY_ID,
    ProtocolStatus,
    ThresholdPolicy,
    analyze_protocol,
    first_stage_decision,
    load_protocol_results,
    normalize_check_ids,
    plan_protocol,
    protocol_cache_status,
    protocol_paths,
    report_protocol,
    run_v1,
    run_v2,
    run_v3,
    run_v4,
    run_v5,
    run_v6,
    run_v7,
    run_v8,
)


def test_protocol_status_threshold_and_check_ids():
    assert ThresholdPolicy(1.0, 0.5, greater_is_better=True).classify(1.2) == ProtocolStatus.PASS
    assert ThresholdPolicy(1.0, 0.5, greater_is_better=True).classify(0.7) == ProtocolStatus.WARNING
    assert ThresholdPolicy(1.0, 2.0, greater_is_better=False).classify(0.5) == ProtocolStatus.PASS
    assert normalize_check_ids("V1,V3") == ["V1", "V3"]
    with pytest.raises(ValueError, match="unknown protocol"):
        normalize_check_ids("V9")
    assert CHECK_BY_ID["V1"].directory_name == "V1_source_fda_law"


def test_protocol_paths(tmp_path):
    paths = protocol_paths(tmp_path, "V2")
    assert paths.configs.exists()
    assert paths.raw.exists()
    assert paths.processed.exists()
    assert paths.figures.exists()
    assert paths.reports.exists()


def test_protocol_acceptance_gate(scenario_yaml, tmp_path):
    scenario = load_scenario(scenario_yaml)
    results = [run_v1(scenario, tmp_path), run_v2(scenario, tmp_path), run_v3(scenario, tmp_path), run_v4(scenario, tmp_path), run_v5(scenario, tmp_path)]
    decision = first_stage_decision(results)
    assert decision.accepted
    paper_decision = first_stage_decision(results, paper_mode=True)
    assert not paper_decision.accepted
    assert "V6-V8" in paper_decision.blocking_checks


def test_scenario_plan_materialization(scenario_yaml, tmp_path):
    plan = plan_protocol(scenario_yaml, tmp_path / "plan", checks="V1,V4,V6", overwrite=True)
    assert plan["mode"] == "plan"
    assert plan["checks"] == ["V1", "V4", "V6"]
    assert plan["num_items"] > 0
    manifest = tmp_path / "plan" / "protocol_plan_manifest.json"
    assert manifest.exists()
    loaded = json.loads(manifest.read_text())
    assert loaded["checks"] == ["V1", "V4", "V6"]
    config_paths = [Path(item["config_path"]) for item in loaded["items"]]
    assert all(p.exists() for p in config_paths)


def test_v1_to_v8_protocol_checks(scenario_yaml, tmp_path):
    scenario = load_scenario(scenario_yaml)
    runners = [run_v1, run_v2, run_v3, run_v4, run_v5, run_v6, run_v7, run_v8]
    results = [runner(scenario, tmp_path) for runner in runners]
    assert all(result.status == ProtocolStatus.PASS for result in results)
    for result in results:
        result_path = tmp_path / CHECK_BY_ID[result.check_id].directory_name / "check_result.json"
        assert result_path.exists()
        assert json.loads(result_path.read_text())["check_id"] == result.check_id
        assert result.artifacts


def test_analyze_protocol_outputs_report_and_summary(scenario_yaml, tmp_path):
    suite = analyze_protocol(scenario_yaml, tmp_path / "analysis", overwrite=True)
    assert suite.decision.accepted
    assert len(suite.results) == 8
    assert (suite.output_root / "first_stage_summary.json").exists()
    report = suite.output_root / "first_stage_protocol_report.md"
    assert report.exists()
    text = report.read_text()
    assert "model-independent structural checks" in text
    assert "V1 Source FDA law check" in text


def test_report_protocol_from_existing_results(scenario_yaml, tmp_path):
    suite = analyze_protocol(scenario_yaml, tmp_path / "analysis", checks="V1,V2,V3,V4,V5", overwrite=True)
    loaded = load_protocol_results(suite.output_root, "V1,V2")
    assert [r.check_id for r in loaded] == ["V1", "V2"]
    regenerated = report_protocol(suite.output_root, checks="V1,V2,V3,V4,V5")
    assert regenerated.decision.accepted
    assert (suite.output_root / "first_stage_protocol_report.md").exists()


def test_protocol_cache_status(scenario_yaml, tmp_path):
    root = tmp_path / "analysis"
    analyze_protocol(scenario_yaml, root, checks="V1,V2", overwrite=True)
    cache = protocol_cache_status(root, checks="V1,V2,V3")
    status = {row["check_id"]: row["status"] for row in cache["checks"]}
    assert status["V1"] == "pass"
    assert status["V2"] == "pass"
    assert status["V3"] == "missing"


def test_protocol_cli_plan_analyze_report_and_invalid(scenario_yaml, tmp_path, capsys):
    out = tmp_path / "protocol_cli"
    code = main(["protocol", "plan", str(scenario_yaml), "--output-root", str(out), "--checks", "V1,V2", "--overwrite"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["mode"] == "plan"
    assert payload["checks"] == ["V1", "V2"]

    code = main(["protocol", "analyze", str(scenario_yaml), "--output-root", str(out), "--checks", "V1,V2,V3,V4,V5", "--overwrite"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["accepted"] is True

    code = main(["protocol", "report", "--output-root", str(out), "--checks", "V1,V2,V3,V4,V5"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["accepted"] is True

    code = main(["protocol", "plan", str(scenario_yaml), "--output-root", str(tmp_path / "bad"), "--checks", "V9"])
    assert code == 1
    assert "unknown protocol" in capsys.readouterr().err


def test_protocol_cli_run_without_real_execution(scenario_yaml, tmp_path, capsys):
    out = tmp_path / "protocol_run"
    code = main(["protocol", "run", str(scenario_yaml), "--output-root", str(out), "--checks", "V1", "--overwrite"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["execute_real"] is False
    assert "skipped" in payload["message"]


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.skipif(os.environ.get("RUN_GPRMAX_PROTOCOL_INTEGRATION") != "1", reason="real protocol gprMax execution is opt-in")
def test_protocol_real_run_marker_is_opt_in(scenario_yaml, tmp_path):
    # This documents the opt-in path; full real execution is intentionally not part of the default unit-test suite.
    code = main(["protocol", "run", str(scenario_yaml), "--output-root", str(tmp_path / "real"), "--checks", "V1", "--execute-real", "--allow-not-accepted"])
    assert code in {0, 2}


def test_overwrite_preserves_other_artifacts(scenario_yaml, tmp_path):
    root = tmp_path / "out"
    raw = root / "real_runs" / "tx_000.out"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"keep")
    with pytest.raises(ValueError):
        plan_protocol(scenario_yaml, root, "V9", overwrite=True)
    plan_protocol(scenario_yaml, root, "V1", overwrite=True)
    assert raw.read_bytes() == b"keep"


def test_protocol_config_roundtrip(tmp_path):
    from dataclasses import replace
    from fda_mimo_gprmax.config import WaveformConfig

    for example in ("minimal_cole_cole_scene", "minimal_cole_cole_catalog_scene"):
        original = load_scenario(Path(__file__).parents[1] / "examples" / f"{example}.yaml")
        wf = WaveformConfig(mode="excitation_file", samples=(0., 1.), time=(0., 1e-10))
        sc = replace(original, waveform=wf, fda=replace(original.fda, df=0., frequencies=(1e9,) * original.nt))
        plan = plan_protocol(sc, tmp_path, "V1")
        loaded = load_scenario(plan["items"][0]["config_path"])
        assert loaded.media.materials == sc.media.materials
        assert loaded.waveform == wf
        assert replace(sc, waveform=replace(wf, samples=(1., 0.))).checksum() != sc.checksum()


def test_sweeps_change_physical_inputs(scenario_yaml, tmp_path):
    from fda_mimo_gprmax.protocol import execute_protocol_real_runs

    items = plan_protocol(scenario_yaml, tmp_path, "V4,V6,V7,V8")["items"]
    configs = {i["variant"]: load_scenario(i["config_path"]) for i in items}
    assert "#material: 4 0.01 1 0 soil" in configs["epsilon_4"].scene.materials
    assert "#sphere: 0.22 0.2 0.08 0.03 pec" in configs["candidate_0"].variant("target").geometry
    assert configs["random_medium_001"].random_seed == 1001
    with pytest.raises(ValueError, match="V6"):
        execute_protocol_real_runs(scenario_yaml, tmp_path, "V1,V6")
    with pytest.raises(ValueError, match="V8"):
        execute_protocol_real_runs(scenario_yaml, tmp_path, "V8")
    assert not (tmp_path / "real_runs").exists()


def test_real_protocol_reuses_only_complete_tx(scenario_yaml, tmp_path, monkeypatch, synthetic_out_factory):
    import subprocess
    import shutil
    from fda_mimo_gprmax.protocol import execute_protocol_real_runs

    raw = synthetic_out_factory("valid.out")
    launched = []
    def solve(command, **kwargs):
        source = Path(command[3])
        launched.append(source.stem)
        shutil.copyfile(raw, source.with_suffix(".out"))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", solve)
    root = tmp_path / "plan"
    first = execute_protocol_real_runs(scenario_yaml, root, "V1,V2,V3")["results"]
    assert len(launched) == 2
    assert [row["status"] for row in first] == ["complete", "cached", "cached"]
    directory = Path(first[0]["run_dir"])
    (directory / "raw/tx_001.out").unlink()
    launched.clear()
    execute_protocol_real_runs(scenario_yaml, root, "V1")
    assert launched == ["generated_tx_001"]
    (directory / "raw/tx_000.out").write_bytes(b"bad")
    launched.clear()
    execute_protocol_real_runs(scenario_yaml, root, "V1")
    assert launched == ["generated_tx_000"]


def test_shared_material_point_reuses_acquisition(scenario_yaml, tmp_path, monkeypatch, synthetic_out_factory):
    import subprocess
    from fda_mimo_gprmax.protocol import execute_protocol_real_runs
    raw = synthetic_out_factory("raw.out").read_bytes()

    def solve(command, **kwargs):
        Path(command[3]).with_suffix(".out").write_bytes(raw)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", solve)
    rows = execute_protocol_real_runs(scenario_yaml, tmp_path / "plan", "V4")["results"]
    assert len({r["run_dir"] for r in rows}) == 5
    assert rows[1]["raw_outputs"] == rows[4]["raw_outputs"]
