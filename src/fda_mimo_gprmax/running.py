"""External gprMax execution and run manifest helpers."""

from __future__ import annotations

import hashlib
import json
import os
import statistics
import subprocess
import sys
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from .config import ScenarioConfig, stable_json
from .parsing import OutputParseError, inspect_output
from .rendering import RenderedInput, RenderPlan


def _format_duration(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes, sec = divmod(int(round(seconds)), 60)
    if minutes < 60:
        return f"{minutes}m {sec:02d}s"
    hours, minute = divmod(minutes, 60)
    return f"{hours}h {minute:02d}m"


def _emit_progress(message: str) -> None:
    """Emit human-readable progress without contaminating stdout JSON."""
    print(f"[fda-mimo-gprmax] {message}", file=sys.stderr, flush=True)


def file_sha256(path: str | Path) -> str:
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def file_identity(path: Path) -> tuple[int, ...]:
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


@dataclass(frozen=True)
class CommandPlan:
    tx_index: int
    command: tuple[str, ...]
    cwd: Path
    env: dict[str, str]
    input_path: Path
    expected_output_path: Path
    stdout_path: Path
    stderr_path: Path
    geometry_only: bool = False
    component: str | None = None
    expected_nrx: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "tx_index": self.tx_index,
            "command": list(self.command),
            "cwd": str(self.cwd),
            "env": self.env,
            "input_path": str(self.input_path),
            "expected_output_path": str(self.expected_output_path),
            "stdout_path": str(self.stdout_path),
            "stderr_path": str(self.stderr_path),
            "geometry_only": self.geometry_only,
        }


@dataclass(frozen=True)
class RunResult:
    tx_index: int
    command: tuple[str, ...]
    returncode: int
    elapsed_seconds: float
    stdout_path: Path
    stderr_path: Path
    output_path: Path
    output_exists: bool
    output_checksum: str | None
    geometry_only: bool = False
    timed_out: bool = False
    cached: bool = False
    identity: tuple[int, ...] | None = None

    @property
    def ok(self) -> bool:
        if self.geometry_only:
            return self.returncode == 0
        return self.returncode == 0 and self.output_exists

    def to_dict(self) -> dict[str, Any]:
        return {
            "tx_index": self.tx_index,
            "command": list(self.command),
            "returncode": self.returncode,
            "elapsed_seconds": self.elapsed_seconds,
            "stdout_path": str(self.stdout_path),
            "stderr_path": str(self.stderr_path),
            "output_path": str(self.output_path),
            "output_exists": self.output_exists,
            "output_checksum": self.output_checksum,
            "geometry_only": self.geometry_only,
            "ok": self.ok,
            "timed_out": self.timed_out,
            "cached": self.cached,
        }


def build_command_plan(
    scenario: ScenarioConfig,
    plan: RenderPlan,
    item: RenderedInput,
    geometry_only: bool = False,
) -> CommandPlan:
    command = [*scenario.execution.executable, str(item.input_path)]
    if geometry_only:
        command.append("--geometry-only")
        command.extend(scenario.execution.extra_args)
    else:
        command.extend(scenario.execution.command_suffix())
    env: dict[str, str] = {}
    if scenario.execution.omp_threads is not None:
        env["OMP_NUM_THREADS"] = str(scenario.execution.omp_threads)
    return CommandPlan(
        tx_index=item.tx_index,
        command=tuple(command),
        cwd=plan.run_dir,
        env=env,
        input_path=item.input_path,
        expected_output_path=item.output_path,
        stdout_path=plan.logs_dir / f"gprmax_stdout_tx_{item.tx_index:03d}.txt",
        stderr_path=plan.logs_dir / f"gprmax_stderr_tx_{item.tx_index:03d}.txt",
        geometry_only=geometry_only,
        component=item.component,
        expected_nrx=scenario.nr,
    )


def output_is_stale(
    item: RenderedInput, manifest: dict[str, Any] | None = None
) -> bool:
    if not item.output_path.exists():
        return True
    if manifest is None:
        return False
    prior = manifest.get("render_plan", {}).get("inputs", [])
    for rec in prior:
        if rec.get("tx_index") == item.tx_index:
            return (rec.get("checksum") != item.checksum or
                    rec.get("excitation_checksum") != item.excitation_checksum)
    return True


def _gprmax_output_for_input(input_path: Path) -> Path:
    """Return the path gprMax uses for its output given an input file.

    gprMax writes the output file to the same directory as the input file
    with the same base name but a ``.out`` extension.
    """
    return input_path.with_suffix(".out")


def run_command(command_plan: CommandPlan, timeout: float | None = None) -> RunResult:
    env = os.environ.copy()
    env.update(command_plan.env)
    command_plan.stdout_path.parent.mkdir(parents=True, exist_ok=True)
    generated = _gprmax_output_for_input(command_plan.input_path)
    expected = command_plan.expected_output_path
    timed_out = False
    existed = expected.exists()
    exists = False
    start = time.perf_counter()
    with (
        TemporaryDirectory(dir=generated.parent) as temp,
        command_plan.stdout_path.open("w", encoding="utf-8") as stdout,
        command_plan.stderr_path.open("w", encoding="utf-8") as stderr,
    ):
        prior = Path(temp) / generated.name
        if generated.exists() and not command_plan.geometry_only:
            generated.replace(prior)
        try:
            proc = subprocess.run(
                command_plan.command, cwd=command_plan.cwd, env=env,
                stdout=stdout, stderr=stderr, text=True, timeout=timeout, check=False,
            )
            code = proc.returncode
            if not command_plan.geometry_only and code == 0:
                if generated.is_file():
                    inspect_output(generated, command_plan.component, command_plan.expected_nrx)
                    expected.parent.mkdir(parents=True, exist_ok=True)
                    generated.replace(expected)
                    exists = True
                elif not existed:
                    exists = expected.is_file()
        except subprocess.TimeoutExpired as exc:
            print(exc, file=stderr)
            timed_out = True
            code = 124
        except (OSError, ValueError, OutputParseError) as exc:
            print(exc, file=stderr)
            code = 1
        finally:
            if prior.exists():
                prior.replace(generated)
    elapsed = time.perf_counter() - start
    identity = file_identity(expected) if exists else None
    checksum = file_sha256(expected) if exists else None
    return RunResult(
        tx_index=command_plan.tx_index,
        command=command_plan.command,
        returncode=code,
        timed_out=timed_out,
        elapsed_seconds=elapsed,
        stdout_path=command_plan.stdout_path,
        stderr_path=command_plan.stderr_path,
        output_path=command_plan.expected_output_path,
        output_exists=exists,
        output_checksum=checksum,
        identity=identity,
        geometry_only=command_plan.geometry_only,
    )


def write_manifest(
    plan: RenderPlan,
    scenario: ScenarioConfig,
    command_plans: list[CommandPlan],
    results: list[RunResult] | None = None,
    stage: str = "planned",
) -> Path:
    payload = _manifest_basis(plan, scenario, command_plans)
    return _record(plan, payload, results or [], stage)


def _manifest_basis(plan, scenario, command_plans):
    rendered = plan.to_manifest(compact=True)
    return {
        "scenario": scenario.metadata(),
        "media": scenario.media.metadata(),
        "render_plan": rendered,
        "commands": [cmd.to_dict() for cmd in command_plans],
        "checksums": {
            "manifest_basis": hashlib.sha256(
                stable_json(rendered).encode("utf-8")
            ).hexdigest(),
        },
    }


def _record(plan, basis, results, stage):
    payload = {**basis, "stage": stage, "results": [res.to_dict() for res in results]}
    path = plan.logs_dir / "run_manifest.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    return path


def _resume_results(plan: RenderPlan, commands: list[CommandPlan]) -> list[RunResult]:
    try:
        prior = json.loads((plan.logs_dir / "run_manifest.json").read_text())
        inputs = {r["tx_index"]: r for r in prior["render_plan"]["inputs"]}
        old_commands = {r["tx_index"]: r for r in prior["commands"]}
        results = {r["tx_index"]: r for r in prior["results"]}
    except (OSError, ValueError, TypeError, KeyError):
        return []

    cached = []
    for item, cmd in zip(plan.inputs, commands, strict=True):
        idx = item.tx_index
        record = results.get(idx, {})
        previous = inputs.get(idx, {})
        if (not record.get("ok") or record.get("geometry_only")
                or old_commands.get(idx) != cmd.to_dict()
                or previous.get("checksum") != item.checksum
                or previous.get("excitation_checksum") != item.excitation_checksum):
            continue
        try:
            identity = file_identity(item.output_path)
            digest = file_sha256(item.output_path)
            if digest != record.get("output_checksum"):
                continue
            inspect_output(item.output_path, item.component, cmd.expected_nrx)
        except (OSError, ValueError, OutputParseError):
            continue
        cached.append(RunResult(
            idx, cmd.command, 0, 0.0, cmd.stdout_path, cmd.stderr_path,
            item.output_path, True, digest, cached=True, identity=identity,
        ))
    return cached


def run_plan(
    scenario: ScenarioConfig,
    plan: RenderPlan,
    geometry_only: bool = False,
    timeout: float | None = None,
    progress: bool = True,
    heartbeat_seconds: float = 30.0,
    resume: bool = False,
) -> list[RunResult]:
    commands = [
        build_command_plan(scenario, plan, item, geometry_only=geometry_only)
        for item in plan.inputs
    ]
    results = _resume_results(plan, commands) if resume and not geometry_only else []
    reused = {r.tx_index for r in results}
    basis = _manifest_basis(plan, scenario, commands)
    _record(plan, basis, results, "planned")
    total = len(commands)
    start = time.perf_counter()
    prefix = f"{plan.scenario_name}/{plan.variant}"
    workers = 1 if geometry_only else scenario.execution.tx_workers
    heartbeat = heartbeat_seconds if progress and heartbeat_seconds > 0 else None
    pending = (c for c in commands if c.tx_index not in reused)
    active = {}
    stopped = False

    def report(cmd: CommandPlan, status: str) -> None:
        if not progress:
            return
        eta = "unknown"
        durations = [r.elapsed_seconds for r in results if not r.cached]
        if durations:
            median = statistics.median(durations)
            eta = _format_duration(median * (total - len(results)) / workers)
        _emit_progress(
            f"{prefix}: Tx {cmd.tx_index + 1}/{total} (tx_{cmd.tx_index:03d}) {status} | "
            f"elapsed {_format_duration(time.perf_counter() - start)} | sim ETA {eta}"
        )

    if progress:
        mode = "geometry-only" if geometry_only else "FDTD"
        _emit_progress(f"{prefix}: {mode} start | {total} Tx | {len(reused)} cached")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while True:
            while not stopped and len(active) < workers:
                cmd = next(pending, None)
                if cmd is None:
                    break
                report(cmd, "START")
                active[pool.submit(run_command, cmd, timeout)] = cmd
            if not active:
                break
            done, _ = wait(active, timeout=heartbeat, return_when=FIRST_COMPLETED)
            if not done:
                for current in active.values():
                    report(current, "RUNNING")
                continue
            for future in done:
                cmd = active.pop(future)
                result = future.result()
                results.append(result)
                report(cmd, "DONE" if result.ok else f"FAILED(rc={result.returncode})")
                if not result.ok and scenario.execution.failure_policy == "stop":
                    stopped = True
            results.sort(key=lambda r: r.tx_index)
            if active or (not stopped and len(results) < total):
                _record(plan, basis, results, "running")

    count = sum(r.ok for r in results)
    _record(plan, basis, results, "complete" if count == total else "failed")
    if progress:
        _emit_progress(
            f"{prefix}: simulation phase finished | {count}/{total} Tx OK | "
            f"elapsed {_format_duration(time.perf_counter() - start)}"
        )
    return results
