"""Processed snapshot serialization."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import h5py
import numpy as np

from .processing import Snapshot

COMPRESSION = {"compression": "gzip", "shuffle": True}


def _write_json_dataset(group: h5py.Group, name: str, data: Any) -> None:
    group.create_dataset(
        name, data=json.dumps(data, ensure_ascii=False, sort_keys=True)
    )


def _axes(snapshot: Snapshot) -> dict[str, np.ndarray]:
    tx, rx = snapshot.tx_positions, snapshot.rx_positions
    axes = {
        "tx_positions": tx, "rx_positions": rx,
        "time": snapshot.time, "frequencies": snapshot.frequencies,
        "fda_center_frequencies": snapshot.fda_center_frequencies,
    }
    for name, default in (
        ("tx_positions_requested", tx), ("rx_positions_requested", rx),
        ("tx_positions_actual", tx), ("rx_positions_actual", rx[None, :, :]),
    ):
        value = getattr(snapshot, name)
        axes[name] = default if value is None else value
    for suffix, shape in (("tx", tx.shape), ("rx", (len(tx), len(rx), 3))):
        name = f"position_quantization_error_{suffix}"
        value = getattr(snapshot, name)
        axes[name] = np.zeros(shape) if value is None else value
    return axes


def write_snapshot_h5(snapshot: Snapshot, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with h5py.File(path, "w") as h5:
        g = h5.create_group("snapshot")
        for name, dtype in (
            ("time_traces", np.float32),
            ("frequency_tensor_raw", np.complex64),
            ("frequency_tensor_deembedded", np.complex64),
            ("source_spectra", np.complex64),
            ("valid_band_mask", bool),
            ("scatter_tensor", np.complex64),
        ):
            value = getattr(snapshot, name)
            if value is not None:
                g.create_dataset(name, data=np.asarray(value, dtype=dtype), **COMPRESSION)
        if snapshot.frequency_tensor_deembedded is not None:
            g["frequency_tensor_cal"] = g["frequency_tensor_deembedded"]

        axis = h5.create_group("axis")
        for name, value in _axes(snapshot).items():
            axis.create_dataset(name, data=np.asarray(value, dtype=np.float64))

        scene = h5.create_group("scene")
        meta_scene = snapshot.metadata.get("scene", {})
        domain = snapshot.metadata.get("domain", {})
        grid = snapshot.metadata.get("grid", {})
        _write_json_dataset(
            scene, "target_params", snapshot.metadata.get("variants", [])
        )
        _write_json_dataset(scene, "material_table", meta_scene.get("materials", []))
        scene.create_dataset(
            "domain", data=np.asarray(domain.get("size", []), dtype=np.float64)
        )
        scene.create_dataset(
            "grid_spacing", data=np.asarray(grid.get("spacing", []), dtype=np.float64)
        )

        meta = h5.create_group("metadata")
        _write_json_dataset(meta, "config", snapshot.metadata)
        meta["config_yaml"] = meta["config"]
        meta.create_dataset(
            "adapter_version",
            data=str(snapshot.metadata.get("adapter_version", "0.1.0")),
        )
        meta.create_dataset(
            "gprmax_version",
            data=str(snapshot.metadata.get("gprmax_version", "unknown")),
        )
        meta.create_dataset(
            "random_seed", data=int(snapshot.metadata.get("random_seed", 0))
        )
        meta.create_dataset(
            "axis_convention",
            data=str(
                snapshot.metadata.get(
                    "axis_convention",
                    "actual positions preferred; requested positions stored separately",
                )
            ),
        )
        meta.create_dataset(
            "actual_positions_available",
            data=bool(
                snapshot.metadata.get("coordinates", {}).get(
                    "actual_positions_available", False
                )
            ),
        )
        _write_json_dataset(meta, "coordinate_warnings", snapshot.coordinate_warnings)
        _write_json_dataset(
            meta,
            "checksums",
            {
                "config_checksum": snapshot.metadata.get("config_checksum"),
                "input_file_checksums": snapshot.metadata.get("run_evidence", {}).get(
                    "input_file_checksums", []
                ),
                "raw_output_checksums": snapshot.metadata.get("run_evidence", {}).get(
                    "raw_output_checksums", []
                ),
            },
        )
        _write_json_dataset(
            meta, "run_evidence", snapshot.metadata.get("run_evidence", {})
        )
        _write_json_dataset(
            meta, "processing_metrics", snapshot.metadata.get("processing_metrics", {})
        )
        _write_json_dataset(meta, "media", snapshot.metadata.get("media", {}))
        _write_json_dataset(
            meta,
            "numerical_dispersion",
            snapshot.metadata.get("run_evidence", {}).get("numerical_dispersion", {}),
        )
    return path


def write_snapshot_npz(snapshot: Snapshot, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    cal = snapshot.frequency_tensor_deembedded
    if cal is None:
        cal = np.asarray([])
    data: dict[str, Any] = dict(
        time_traces=snapshot.time_traces,
        frequency_tensor_raw=snapshot.frequency_tensor_raw,
        frequency_tensor_deembedded=cal,
        frequency_tensor_cal=cal,
        source_spectra=snapshot.source_spectra,
        valid_band_mask=snapshot.valid_band_mask,
        **_axes(snapshot),
        metadata=json.dumps(snapshot.metadata, ensure_ascii=False, sort_keys=True),
    )
    np.savez_compressed(path, **data)
    return path


def write_processed_snapshot(
    snapshot: Snapshot, processed_dir: str | Path, export_npz: bool = True
) -> dict[str, Path]:
    processed_dir = Path(processed_dir)
    paths = {"h5": write_snapshot_h5(snapshot, processed_dir / "snapshot.h5")}
    if export_npz:
        paths["npz"] = write_snapshot_npz(snapshot, processed_dir / "snapshot.npz")
    return paths


def read_json_dataset(h5: h5py.File, path: str, default: Any = None) -> Any:
    if path not in h5:
        return default
    raw = h5[path][()]
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    try:
        return json.loads(str(raw))
    except json.JSONDecodeError:
        return default
