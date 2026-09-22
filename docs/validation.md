# Validation and diagnostics

Adapter regression tests, synthetic evidence, and inspection of real solver outputs answer different questions. The following table separates their inputs and the conclusions supported by each path. Implementations are in [tests/](../tests/), [validation.py](../src/fda_mimo_gprmax/validation.py), [protocol.py](../src/fda_mimo_gprmax/protocol.py), and [inspection.py](../src/fda_mimo_gprmax/inspection.py).

| Path | Input | What it establishes |
| --- | --- | --- |
| `pytest` | Temporary fixtures; installed waveform implementation where used | Behavior covered by the regression tests |
| `evidence` | Synthetic traces and scenarios | Rendering, parsing, FFT, deembedding, and subtraction checks |
| `protocol analyze` | Deterministic synthetic constructions | V1–V8 analysis and reporting behavior |
| `workflow` followed by `inspect-run` | Solver outputs, snapshots, and logs | Run-product availability and reported diagnostics |

A successful synthetic report is not full-wave physical validation. For a real acquisition, inspect solver return codes, manifest results, coordinate evidence, source-band coverage, and numerical-dispersion warnings together.

## Tests and packaging

Run the default suite in the installed environment:

```bash
conda activate gprMax
uv pip install -e '.[test]'
python -m pytest -q
ruff check src tests
ty check --python "$CONDA_PREFIX/bin/python" src
uv build
```

Tests create temporary fixtures and do not depend on archived experiments or checked-in run products. Built-in source reconstruction uses the installed gprMax waveform code. Full FDTD test paths are disabled by default; their existing opt-in switches are:

```bash
RUN_GPRMAX_INTEGRATION=1 python -m pytest -q tests/test_validation.py -m integration
RUN_GPRMAX_PROTOCOL_INTEGRATION=1 python -m pytest -q tests/test_protocol.py -m integration
```

These integration tests include failure/reporting paths, so a passing test does not by itself assert successful solver execution. For an actual target/background acquisition, use the [README workflow](../README.md#run-a-targetbackground-pair) with a fresh scene root supplied through `--run-dir`.

The wheel contains the Python adapter. The source distribution also includes tests, example YAML files, and these Markdown documents. Local experiments, generated runs, and agent configuration are excluded; gprMax remains a separate installation.

## Inspect real runs

`inspect-run <scene-root> --with-scatter` reads existing products and writes `diagnostics/run_analysis_summary.json`, `run_analysis_report.md`, CSV tables, and figures. `--output` selects another diagnostics directory. The table lists the decision labels currently emitted by [inspect_run](../src/fda_mimo_gprmax/inspection.py); these are product-status labels rather than a comprehensive physical acceptance test.

| Decision | Current trigger |
| --- | --- |
| `NOT_ACCEPTED` | Neither qualifying target products nor rendered configurations are found |
| `ACCEPTED_FOR_ENGINEERING_SMOKE` | Rendered configurations exist, or the target-only paper-mode check downgrades the result |
| `ACCEPTED_FOR_REAL_FULLWAVE_TARGET_SNAPSHOT` | Target raw output and processed snapshot are present |
| `ACCEPTED_FOR_TARGET_BACKGROUND_SCATTER` | Target/background raw outputs and snapshots, plus a readable scatter snapshot, are present |

### Frequency and geometry evidence

`PASS-CONFIG` checks whether the snapshot's recorded source frequencies form a linear sequence. Although the simulator supports explicit nonuniform frequency lists, this inspection rule can label them `FAIL`. `PASS-SPECTRAL` uses the stored resolution criterion: FFT spacing no greater than half the smallest nonzero FDA step. It is not an independent peak-frequency accuracy test; spectral peaks are reported separately. `WARNING-SPECTRAL-UNRESOLVED` indicates insufficient resolution under that criterion. A longer time window refines frequency spacing at higher simulation cost.

Requested and solver-derived coordinates are stored separately as described in the [snapshot reference](reference.md#snapshot-format). Coordinate availability and grid quantization matter when interpreting channel phases. Numerical-dispersion risk uses the absolute phase-velocity error reported in solver logs: LOW below 2%, MODERATE from 2% to below 5%, HIGH from 5% to below 10%, and SEVERE at 10% or above. Missing log evidence should not be interpreted as measured low dispersion. See [log_analysis.py](../src/fda_mimo_gprmax/log_analysis.py).

`--paper-mode` currently downgrades a target-only result when spectral resolution is insufficient or dispersion risk is HIGH/SEVERE; it does not implement a complete publication-quality validation procedure. `protocol-real <scene-root>` wraps the same inspection with target/background variants and paper mode. Its V1–V4 labels summarize frequency, tensor, coordinate, and dispersion evidence; V5–V8 remain `NOT_EVALUATED` in the current implementation.

## Auxiliary evidence commands

### Synthetic evidence

```bash
fda-mimo-gprmax evidence examples/minimal_fda_mimo_scene.yaml --output-dir output/evidence/check
```

The five cases check one-transmitter rendering, receiver-index parsing, a known FFT peak, source-spectrum division on valid bins, and recovery of a known background difference. Results are written to `summary.json`, `validation_report.md`, and case-specific artifacts. `--include-smoke --timeout 120` adds a real solver execution check. Exit code `2` denotes failed evidence; setup errors handled by the CLI return `1`.

### Protocol compatibility commands

The retained protocol checks cover source frequencies (V1), tensor structure (V2), geometry (V3), medium trends (V4), FDA degeneracy (V5), depth dependence (V6), dictionary differences (V7), and random-medium covariance (V8). Plan, analyze, and report commands operate as follows:

```bash
fda-mimo-gprmax protocol plan examples/minimal_fda_mimo_scene.yaml --output-root output/protocol/check
fda-mimo-gprmax protocol analyze examples/minimal_fda_mimo_scene.yaml --output-root output/protocol/check
fda-mimo-gprmax protocol report --output-root output/protocol/check
```

`protocol run` plans and reports cache status unless `--execute-real` is supplied. With that option it executes the planned gprMax scenarios; `protocol analyze` still uses its synthetic constructions rather than analyzing those full-wave products. Protocol reports include per-check `check_result.json`, `first_stage_summary.json`, and `first_stage_protocol_report.md`.

The synthetic report decision requires V1–V4 to pass and V5 to reach at least warning. `--paper-mode` additionally requires two of V6–V8 to pass. `--allow-not-accepted` changes the CLI exit behavior, not the reported decision. `--overwrite` can remove an existing evidence/protocol output tree; use a dedicated directory for each evaluation.
