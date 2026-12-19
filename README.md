# FDA-MIMO-GPR gprMax adapter

This package organizes gprMax simulations into frequency-diverse array multiple-input multiple-output ground-penetrating radar (FDA-MIMO-GPR) snapshots. Time-division multiplexing (TDM) activates one transmitter per solver run while all receivers record. The adapter generates inputs, invokes the external finite-difference time-domain (FDTD) solver, and assembles transmitter–receiver channel tensors. It does not modify upstream gprMax. See the [implementation reference](docs/reference.md) for the data flow and processing conventions.

## Installation

Use Python 3.11 or newer in an environment with a working [gprMax installation](https://docs.gprmax.com/en/latest/). gprMax is installed separately and must support the selected Python environment.

```bash
conda activate gprMax
uv pip install -e '.[test]'
fda-mimo-gprmax --version
```

The YAML `execution.executable` selects the solver command; the examples use `python -m gprMax` from the active environment. Set `execution.omp_threads` in YAML to control solver CPU parallelism. Transmitters run sequentially by default. For independent CPU tasks, set `execution.tx_workers` to the number of concurrent solver processes and set `execution.omp_threads` explicitly for each process.

## Run a target/background pair

From the repository root, validate the scenario and generate inputs for inspection:

```bash
fda-mimo-gprmax validate examples/minimal_fda_mimo_scene.yaml
fda-mimo-gprmax workflow examples/minimal_fda_mimo_scene.yaml --dry-run
```

Inspect `runs/scene_001_minimal/target/config/`, then execute and process both variants:

```bash
fda-mimo-gprmax workflow examples/minimal_fda_mimo_scene.yaml --variant target
fda-mimo-gprmax workflow examples/minimal_fda_mimo_scene.yaml --variant background
fda-mimo-gprmax subtract examples/minimal_fda_mimo_scene.yaml
fda-mimo-gprmax inspect-run runs/scene_001_minimal --with-scatter
```

`run` and `workflow` execute gprMax unless `--dry-run` is supplied. `--geometry-only` invokes the solver's geometry path without generating receiver traces. Use a new output directory for each acquisition to avoid overwriting existing inputs, logs, or snapshots.

### Batch runs

The [long-window example](examples/minimal_fda_mimo_scene_long_window.yaml) runs two CPU processes with two OpenMP threads each. It keeps raw outputs, logs and HDF5 snapshots. To apply its batch settings to another scenario, merge these fields into the existing sections.

```yaml
execution:
  tx_workers: 2
  omp_threads: 2
output:
  export_npz: false
  diagnostics: false
```

Each active solver needs its own grid in memory. Keep `tx_workers: 1` for GPU, MPI or inputs with shared writable files. Use `workflow ... --resume` or `run ... --resume` in the original directory to reuse verified transmitter outputs. Use a fresh directory after changing the solver installation or external files referenced by raw commands.

## Choose an example

The following scenarios cover the supported example workflows. Edit their YAML settings rather than adding command-line overrides for model parameters.

| YAML file in `examples/` | Purpose | Main setting |
| --- | --- | --- |
| [minimal_fda_mimo_scene.yaml](examples/minimal_fda_mimo_scene.yaml) | Target/background acquisition | Four transmitters and a lossy half-space |
| [minimal_fda_mimo_scene_long_window.yaml](examples/minimal_fda_mimo_scene_long_window.yaml) | Longer acquisition | Finer FFT frequency spacing at higher simulation cost |
| [minimal_cole_cole_scene.yaml](examples/minimal_cole_cole_scene.yaml) | Dispersive medium | Explicit Cole–Cole parameters |
| [minimal_cole_cole_catalog_scene.yaml](examples/minimal_cole_cole_catalog_scene.yaml) | Catalog-based medium | Built-in material parameters with YAML overrides |

## CLI and paths

The table distinguishes scene-root and variant-directory arguments. Complete options are available through `fda-mimo-gprmax <command> --help`; command definitions are maintained in [cli.py](src/fda_mimo_gprmax/cli.py).

| Command | Operation | Path convention |
| --- | --- | --- |
| `validate` | Validate YAML | No run files written |
| `render` | Generate solver inputs | `--run-dir` is the variant directory. Supply `--variant` with it for multi-variant scenes. |
| `run` | Generate and execute inputs | `--run-dir` is the variant directory |
| `process` | Convert receiver traces to snapshots | `--raw-dir` and `--processed-dir` |
| `workflow` | Render, run, and process one variant | Appends `<variant>/` to `--run-dir` |
| `subtract` | Subtract background from target | `--run-dir` is the scene root |
| `inspect-run` | Inspect existing products and logs | Positional scene root; optional `--output` |

Without an override, runs use `<output.root>/<name>/<variant>/`. Relative YAML `output.root` paths are resolved from the YAML directory; CLI paths are resolved from the working directory. The auxiliary `evidence`, `protocol`, and `protocol-real` commands remain available and are described in [Validation and diagnostics](docs/validation.md).

## Repository and scope

`src/fda_mimo_gprmax/` contains the adapter, `tests/` contains regression tests, and `examples/` contains reusable inputs. Generated `runs/`, `output/`, and local `experiments/` directories are ignored by Git and excluded from distribution. Keep long-lived research datasets in a separate project.

The acquisition model is ideal co-platform TDM FDA-MIMO-GPR. Its primary products are channel tensors; hardware switching, oscillator phase noise, and RF calibration errors are outside the implemented model. Source-spectrum deembedding is not absolute field calibration.

- [Reference](docs/reference.md): scenario configuration, processing, snapshot format, and Python API.
- [Validation and diagnostics](docs/validation.md): local tests, package builds, run inspection, and evidence boundaries.
