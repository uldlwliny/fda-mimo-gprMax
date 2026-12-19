"""Target/background snapshot subtraction for scatter products."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import h5py
import numpy as np

from .serialization import COMPRESSION, read_json_dataset


class SubtractionError(RuntimeError):
    """Raised when target/background subtraction cannot be performed."""


@dataclass(frozen=True)
class ScatterResult:
    output_path: Path
    summary: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {"output_path": str(self.output_path), "summary": self.summary}


def _load_snapshot(h5: h5py.File) -> dict[str, Any]:
    path = Path(h5.filename)
    data: dict[str, Any] = {"path": path}
    for key in (
        "snapshot/time_traces", "snapshot/frequency_tensor_raw",
        "snapshot/source_spectra", "snapshot/valid_band_mask",
        "axis/time", "axis/frequencies", "axis/fda_center_frequencies",
        "axis/tx_positions", "axis/rx_positions",
    ):
        if key not in h5:
            raise SubtractionError(f"missing required dataset {key} in {path}")
        name = key.split("/")[-1]
        data[name] = h5[key] if name in {"time_traces", "frequency_tensor_raw"} else h5[key][...]
    data["valid_band_mask"] = data["valid_band_mask"].astype(bool, copy=False)
    data["frequency_tensor_cal"] = h5.get("snapshot/frequency_tensor_cal")
    for key in ("tx_positions", "rx_positions"):
        actual = f"axis/{key}_actual"
        data[key + "_actual"] = h5[actual][...] if actual in h5 else data[key]
    flag = "metadata/actual_positions_available"
    data["actual_positions_available"] = flag in h5 and bool(h5[flag][()])
    for key in ("domain", "grid_spacing"):
        data["scene_" + key] = np.asarray(h5.get("scene/" + key, []))
    data["metadata"] = read_json_dataset(h5, "metadata/config", {})
    return data


def _require_same(name: str, a: np.ndarray, b: np.ndarray, atol: float = 0.0) -> None:
    if a.shape != b.shape:
        raise SubtractionError(f"{name} shape mismatch: {a.shape} != {b.shape}")
    if atol == 0.0:
        ok = np.array_equal(a, b)
    else:
        ok = np.allclose(a, b, rtol=0, atol=atol, equal_nan=True)
    if not ok:
        raise SubtractionError(f"{name} values mismatch")


def validate_pair(target: dict[str, Any], background: dict[str, Any], coordinate_atol: float = 1e-9, source_atol: float = 1e-9) -> list[str]:
    warnings: list[str] = []
    for key in ["time_traces", "frequency_tensor_raw", "source_spectra", "valid_band_mask"]:
        if target[key].shape != background[key].shape:
            raise SubtractionError(f"{key} shape mismatch: {target[key].shape} != {background[key].shape}")
    _require_same("time axis", target["time"], background["time"])
    _require_same("frequency axis", target["frequencies"], background["frequencies"])
    _require_same("FDA center frequencies", target["fda_center_frequencies"], background["fda_center_frequencies"])
    _require_same("Tx positions", target["tx_positions"], background["tx_positions"], atol=coordinate_atol)
    _require_same("Rx positions", target["rx_positions"], background["rx_positions"], atol=coordinate_atol)
    if target.get("actual_positions_available") and background.get("actual_positions_available"):
        for key, label in (("tx_positions_actual", "actual Tx"), ("rx_positions_actual", "actual Rx")):
            _require_same(label, target[key], background[key], atol=coordinate_atol)
    for item in (target, background):
        nt, nr, lt = item["time_traces"].shape
        nf = item["frequencies"].size
        if (lt != item["time"].size or item["frequency_tensor_raw"].shape != (nt, nr, nf)
                or item["valid_band_mask"].shape != (nt, nf)
                or item["source_spectra"].shape != (nt, nf)
                or (item.get("frequency_tensor_cal") is not None
                    and item["frequency_tensor_cal"].shape != (nt, nr, nf))):
            raise SubtractionError("inconsistent tensor and axis shapes")
    if target["scene_domain"].size and background["scene_domain"].size:
        _require_same("domain", target["scene_domain"], background["scene_domain"], atol=0.0)
    if target["scene_grid_spacing"].size and background["scene_grid_spacing"].size:
        _require_same("grid spacing", target["scene_grid_spacing"], background["scene_grid_spacing"], atol=0.0)
    if not np.allclose(target["source_spectra"], background["source_spectra"], rtol=0, atol=source_atol, equal_nan=True):
        warnings.append("target/background source spectra differ beyond tolerance")
    return warnings


def subtract_snapshots(target_snapshot: str | Path, background_snapshot: str | Path, output_path: str | Path, coordinate_atol: float = 1e-9, source_atol: float = 1e-9) -> ScatterResult:
    output_path = Path(output_path)
    for path in (Path(target_snapshot), Path(background_snapshot)):
        if not path.is_file():
            raise SubtractionError(f"snapshot does not exist: {path}")
        if path.resolve() == output_path.resolve():
            raise SubtractionError("scatter output must differ from both inputs")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with (
        h5py.File(target_snapshot, "r") as a,
        h5py.File(background_snapshot, "r") as b,
        TemporaryDirectory(dir=output_path.parent) as temp,
    ):
        target, background = _load_snapshot(a), _load_snapshot(b)
        warnings = validate_pair(target, background, coordinate_atol, source_atol)
        staged = Path(temp) / "scatter.h5"
        with h5py.File(staged, "w") as h5:
            summary = _write_scatter(h5, target, background, warnings)
        staged.replace(output_path)
    return ScatterResult(output_path=output_path, summary=summary)


def _write_scatter(h5, target, background, warnings):
    pair_mask = target["valid_band_mask"] & background["valid_band_mask"]
    scatter = h5.create_group("scatter")
    scatter.create_dataset("valid_band_mask_pair", data=pair_mask, **COMPRESSION)
    target_squared = scatter_squared = 0.0
    for name, dtype in (
        ("time_traces", np.float32), ("frequency_tensor_raw", np.complex64),
        ("frequency_tensor_cal", np.complex64),
    ):
        left, right = target[name], background[name]
        if left is None or right is None:
            continue
        out = scatter.create_dataset(name, shape=left.shape, dtype=dtype, **COMPRESSION)
        for i in range(left.shape[0]):
            block = np.asarray(left[i], dtype=dtype)
            if name == "time_traces":
                target_squared += float(np.linalg.norm(block)) ** 2
            block -= np.asarray(right[i], dtype=dtype)
            if name == "time_traces":
                scatter_squared += float(np.linalg.norm(block)) ** 2
            elif name == "frequency_tensor_cal":
                block[:, ~pair_mask[i]] = complex(np.nan, np.nan)
            out[i] = block
    target_energy = target_squared ** 0.5
    scatter_energy = scatter_squared ** 0.5
    summary = {
        "target_path": str(target["path"]),
        "background_path": str(background["path"]),
        "time_traces_shape": list(target["time_traces"].shape),
        "frequency_tensor_raw_shape": list(target["frequency_tensor_raw"].shape),
        "valid_fraction_pair": float(pair_mask.mean()) if pair_mask.size else None,
        "target_energy_fro": target_energy,
        "scatter_energy_fro": scatter_energy,
        "scatter_to_target_energy_ratio": scatter_energy / target_energy if target_energy else None,
        "warnings": warnings,
    }
    axis = h5.create_group("axis")
    for key in ["time", "frequencies", "fda_center_frequencies", "tx_positions", "rx_positions", "tx_positions_actual", "rx_positions_actual"]:
        axis.create_dataset(key, data=target[key])
    scene = h5.create_group("scene")
    scene.create_dataset("domain", data=target["scene_domain"])
    scene.create_dataset("grid_spacing", data=target["scene_grid_spacing"])
    tgrp = h5.create_group("target")
    tgrp.create_dataset("ref_path", data=str(target["path"]))
    bgrp = h5.create_group("background")
    bgrp.create_dataset("ref_path", data=str(background["path"]))
    meta = h5.create_group("metadata")
    meta.create_dataset("subtraction_summary", data=json.dumps(summary, ensure_ascii=False, sort_keys=True))
    meta.create_dataset("config", data=json.dumps(target["metadata"], ensure_ascii=False, sort_keys=True))
    return summary


def subtract_scene_run(scene_run_dir: str | Path, target_variant: str = "target", background_variant: str = "background") -> ScatterResult:
    scene_run_dir = Path(scene_run_dir)
    target_snapshot = scene_run_dir / target_variant / "processed" / "snapshot.h5"
    background_snapshot = scene_run_dir / background_variant / "processed" / "snapshot.h5"
    output_path = scene_run_dir / "scatter" / "processed" / "scatter_snapshot.h5"
    return subtract_snapshots(target_snapshot, background_snapshot, output_path)
