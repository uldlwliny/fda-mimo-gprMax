# Configuration and data reference

The adapter maps a scenario to one gprMax input per transmitter, then combines receiver traces into a snapshot. A snapshot retains separate transmitter, receiver, and sample axes. The configuration rules below follow [config.py](../src/fda_mimo_gprmax/config.py); runnable inputs are listed in the [README](../README.md#choose-an-example).

## Scenario configuration

The required sections are `domain`, `grid`, `time`, `array`, and `fda`. Other sections have defaults. The table lists the principal fields and their interpretation; lengths, times, and frequencies use metres, seconds, and hertz, respectively.

| Field | Meaning | Requirement or default |
| --- | --- | --- |
| `name`, `random_seed` | Run identifier and recorded seed | `scene`, `0` |
| `domain.size` | Domain dimensions `[x, y, z]` | Required |
| `grid.spacing` | Cell dimensions `[dx, dy, dz]` | Required |
| `time.window` | Acquisition duration | Required |
| `array.tx_positions` | Transmitter coordinates `[Nt, 3]` | Required |
| `array.mode` | Receiver geometry rule | `explicit`; see below |
| `fda` | Transmitter source-frequency schedule | Linear law or explicit list |
| `scene.materials`, `scene.geometry` | Shared raw gprMax commands | Empty lists |
| `variants` | Variant-specific geometry appended to the scene | Target/background geometry can be supplied separately |
| `waveform` | Source waveform | Built-in `ricker`, amplitude `1.0` |
| `receiver.component` | Recorded field or current component | `Ez` |
| `execution` | Solver command and resource settings | `python -m gprMax`, stop on failure |
| `output` | Output location and processing settings | Root `runs`; NPZ and diagnostics enabled |

### Array and frequency schedule

`array.mode: strict` copies transmitter coordinates to the receivers. `offset` adds `array.rx_offset` to each transmitter position; `explicit` takes independent `tx_positions` and `rx_positions`. Co-location preserves both channel axes. `array.polarization` selects `x`, `y`, or `z`; receiver components are `Ex`, `Ey`, `Ez`, `Hx`, `Hy`, `Hz`, `Ix`, `Iy`, or `Iz`.

For `fda.type: linear`, transmitter index `m`, starting at zero, uses `f_m = f0 + m * df`; `f0` is required and `df` defaults to zero. `fda.type: explicit` accepts `frequencies`, with one positive frequency per transmitter; `list` is an alias. Built-in waveforms use these frequencies in the generated `#waveform` commands.

`waveform.mode: excitation_file` accepts `samples` and optional strictly increasing `time` values. It defines the same absolute waveform for every transmitter, so the current adapter rejects this mode when the FDA frequencies differ. Built-in source-spectrum reconstruction uses the installed gprMax waveform implementation. These rules are implemented in [config.py](../src/fda_mimo_gprmax/config.py) and [source_waveform.py](../src/fda_mimo_gprmax/source_waveform.py).

### Materials

Raw material commands remain available through `scene.materials`. Structured `media.materials` entries support the Cole–Cole model using `eps_s` and `eps_inf` for static and high-frequency relative permittivity, `tau` for relaxation time in seconds, `alpha` for broadening with `0 <= alpha < 1`, and `sigma` for conductivity in S/m.

The adapter fits a multi-pole Debye approximation and writes `#material` and `#add_dispersion_debye` commands. `media.fit` controls `n_poles`, `frequency_min`, `frequency_max`, `num_frequencies`, and fit-error thresholds. Configuration metadata retains the original parameters, fitted poles, fit band, and errors. Fit quality applies to the configured band; inspect it when changing source frequencies. See [media.py](../src/fda_mimo_gprmax/media.py) and the [explicit-medium example](../examples/minimal_cole_cole_scene.yaml).

With `media.use_default_catalog: true`, a material may select `from_catalog: S1` through `S5`; explicit fields override catalog values. Structured material identifiers must not duplicate raw `#material` identifiers. The [catalog example](../examples/minimal_cole_cole_catalog_scene.yaml) provides the complete syntax.

### Execution and processing

`execution.executable` accepts a command list or string. `omp_threads` sets `OMP_NUM_THREADS` per solver process. `gpu`, `mpi`, and `extra_args` supply solver arguments. The default `tx_workers: 1` schedules transmitters sequentially. Larger values require CPU execution and a positive explicit thread count. Geometry-only runs stay serial.

`--timeout` applies to each subprocess. A timeout records `timed_out: true` and return code 124. With `failure_policy: stop` the adapter stops dispatching after an observed failure and collects in-flight results. With `continue` it runs the remaining transmitters. The manifest lists results in Tx order. On disk, shared requested coordinates are stored once at `render_plan.receiver_positions`. Python `plan.to_manifest()` and CLI render output retain the per-input field.

`run --resume` and `workflow --resume` check prior success, rendered input and excitation, solver command and configured environment, raw checksum and receiver layout for each Tx. For Python use `render_scenario_inputs(..., record_manifest=False)` followed by `run_plan(..., resume=True)` so the previous manifest survives rendering. Independent processing verifies the outputs against the completed manifest when one exists. Raw directories without a manifest remain readable. See [running.py](../src/fda_mimo_gprmax/running.py).

The following output settings distinguish scientific processing from diagnostic plotting. Their implementation is in [processing.py](../src/fda_mimo_gprmax/processing.py) and [diagnostics.py](../src/fda_mimo_gprmax/diagnostics.py).

| `output` field | Default | Effect |
| --- | --- | --- |
| `root` | `runs` | Output root, relative to the YAML directory |
| `export_npz` | `true` | Write an NPZ copy alongside HDF5 |
| `diagnostics` | `true` | Write processing figures and summary |
| `frequency_range` | Unrestricted | Retain FFT bins within `[f_min, f_max]` |
| `valid_band_threshold` | `0.001` | Source-magnitude threshold relative to each transmitter's peak |
| `window` | `none` | Diagnostic FFT window: `none`, `rect`, `rectangular`, `hann`, or `hamming` |
| `eta` | `1e-12` | Retained compatibility field; not used to regularize source division |

The scientific frequency tensor uses an untapered real FFT multiplied by the solver time step. Source-spectrum deembedding divides each channel spectrum by its transmitter's source spectrum on valid bins; invalid bins contain complex NaNs. `process --no-normalize` omits the deembedded tensor, while `--no-diagnostics` suppresses processing figures. `workflow` enables deembedding. This operation removes the modeled source spectrum and does not perform absolute field calibration.

## Run products

Each variant directory contains `config/` for generated inputs, `raw/tx_000.out`, … for solver outputs, `logs/` for stdout, stderr, and `run_manifest.json`, `processed/` for snapshots, and `figures/` for optional processing diagnostics. The CLI path conventions are specified once in the [README](../README.md#cli-and-paths).

### Snapshot format

Snapshot and scatter tensors use lossless byte shuffling and gzip compression. In a snapshot, `metadata/config_yaml` links to the same JSON dataset as `metadata/config`. The table lists the principal HDF5 datasets. `Nt` and `Nr` are transmitter and receiver counts, `Lt` is the time-sample count, and `Kf` is the retained frequency-bin count. Dataset definitions are maintained in [serialization.py](../src/fda_mimo_gprmax/serialization.py).

| Dataset | Shape and stored type | Meaning |
| --- | --- | --- |
| `/snapshot/time_traces` | `[Nt, Nr, Lt]`, float32 | Recorded channel traces |
| `/snapshot/frequency_tensor_raw` | `[Nt, Nr, Kf]`, complex64 | Untapered FFT of the traces |
| `/snapshot/frequency_tensor_deembedded` | `[Nt, Nr, Kf]`, complex64 | Optional source-spectrum deembedding |
| `/snapshot/frequency_tensor_cal` | Same dataset as above | Backward-compatible HDF5 hard link |
| `/snapshot/source_spectra` | `[Nt, Kf]`, complex64 | Sampled source spectra |
| `/snapshot/valid_band_mask` | `[Nt, Kf]`, bool | Source-band validity |
| `/axis/time`, `/axis/frequencies` | `[Lt]`, `[Kf]`, float64 | Time in s and frequency in Hz |
| `/axis/fda_center_frequencies` | `[Nt]`, float64 | Scheduled source center frequencies in Hz |
| `/axis/tx_positions`, `/axis/rx_positions` | `[Nt, 3]`, `[Nr, 3]`, float64 | Canonical coordinates in m |
| `/scene/*`, `/metadata/*` | Arrays, scalars, or JSON strings | Scene, configuration, versions, and run evidence |

Coordinates are also stored as `tx_positions_requested`, `rx_positions_requested`, `tx_positions_actual`, and `rx_positions_actual` under `/axis`. In the standard processing path, actual receiver coordinates have shape `[Nt, Nr, 3]`, retaining the coordinates from each transmitter run. Quantization-error arrays record actual minus requested positions. Canonical coordinates prefer available solver evidence and fall back to requested values; inspect `/metadata/actual_positions_available` and `coordinate_warnings` before treating them as measured solver geometry.

Read channel data directly with HDF5:

```python
import h5py

with h5py.File("runs/scene_001_minimal/target/processed/snapshot.h5", "r") as h5:
    time_traces = h5["snapshot/time_traces"][...]
    frequency_tensor = h5["snapshot/frequency_tensor_raw"][...]
    frequencies = h5["axis/frequencies"][...]
```

### Background subtraction

`subtract` writes `<scene>/scatter/processed/scatter_snapshot.h5`. It checks tensor shapes, time and frequency axes, FDA frequencies, canonical coordinates, available domain/grid metadata and per-transmitter coordinates when both snapshots report actual positions. It subtracts one transmitter at a time. Source-spectrum differences are recorded as warnings. See [subtraction.py](../src/fda_mimo_gprmax/subtraction.py).

The `/scatter` group contains `time_traces`, `frequency_tensor_raw`, `valid_band_mask_pair`, and, when both inputs contain deembedded tensors, the legacy-named `frequency_tensor_cal`. The pair mask is the intersection of the input masks. `/target/ref_path`, `/background/ref_path`, and `/metadata/subtraction_summary` record provenance and warnings.

## Python API

The CLI composes the same functions available to Python callers. The following example renders inputs, executes gprMax, and writes a snapshot after checking the run results.

```python
from fda_mimo_gprmax import load_scenario
from fda_mimo_gprmax.parsing import parse_tx_outputs
from fda_mimo_gprmax.processing import make_snapshot
from fda_mimo_gprmax.rendering import render_scenario_inputs
from fda_mimo_gprmax.running import run_plan
from fda_mimo_gprmax.serialization import write_processed_snapshot

scenario = load_scenario("examples/minimal_fda_mimo_scene.yaml")
plan = render_scenario_inputs(scenario, "target", run_dir="runs/python/target")
# Inspect plan.inputs before executing the solver.
results = run_plan(scenario, plan, timeout=120)
if len(results) != scenario.nt or not all(result.ok for result in results):
    raise RuntimeError(f"gprMax execution failed; inspect {plan.logs_dir}")
traces = parse_tx_outputs(
    [item.output_path for item in plan.inputs],
    scenario.receiver.component,
    expected_nrx=scenario.nr,
)
snapshot = make_snapshot(traces, scenario, run_results=results)
write_processed_snapshot(snapshot, plan.processed_dir, export_npz=scenario.processing.export_npz)
```

Additional entry points are `subtraction.subtract_scene_run`, `inspection.inspect_run`, and the permittivity and Debye-fit functions in [media.py](../src/fda_mimo_gprmax/media.py). [exact_frequency.py](../src/fda_mimo_gprmax/exact_frequency.py) provides `frequency_transform_at` and `transfer_function_at` for evaluating requested frequencies directly; the CLI snapshot path uses FFT bins. Source signatures remain the reference for optional Python arguments.
