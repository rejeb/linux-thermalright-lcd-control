# SPDX-License-Identifier: Apache-2.0
# Copyright © 2025 Rejeb Ben Rejeb
"""User-defined sysfs/hwmon/powercap metrics loaded from custom_metrics.yaml."""

from __future__ import annotations

import glob
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

import yaml

from thermalright_lcd_control.device_controller.metrics.base import (
    Metrics,
    read_sysfs_float,
)

RESERVED_KEYS = frozenset({
    "cpu_temperature", "cpu_usage", "cpu_frequency",
    "gpu_temperature", "gpu_usage", "gpu_frequency",
    "memory_usage", "memory_used", "memory_available", "swap_usage",
    "disk_usage", "disk_read_speed", "disk_write_speed",
    "net_download_speed", "net_upload_speed",
    "uptime", "load_avg", "process_count",
})

_TYPE_DEFAULTS: dict[str, tuple[float, str, int]] = {
    "temp": (0.001, "°C", 0),
    "fan": (1.0, "RPM", 0),
    "in": (0.001, "V", 2),
    "power": (0.000001, "W", 1),
    "curr": (0.001, "A", 2),
    "freq": (0.000001, "MHz", 0),
    "pwm": (100.0 / 255.0, "%", 0),
}

def custom_metrics_path() -> Path:
    """Return ~/.config/thermalright-lcd-control/custom_metrics.yaml."""
    cfg_home = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return Path(cfg_home) / "thermalright-lcd-control" / "custom_metrics.yaml"

def sanitize_key(raw: str) -> str:
    """Normalise a user label into a valid ``metric_<key>`` identifier."""
    slug = re.sub(r"[^a-z0-9_]+", "_", raw.strip().lower()).strip("_")
    if not slug or slug[0].isdigit():
        slug = f"sensor_{slug}" if slug else "custom_sensor"
    if slug in RESERVED_KEYS:
        slug = f"custom_{slug}"
    return slug

def load_custom_metrics(path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load and validate custom metric definitions from YAML."""
    target = path or custom_metrics_path()
    if not target.exists():
        return {}
    try:
        with open(target, encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
    except Exception:
        return {}

    entries = raw.get("metrics") if isinstance(raw, dict) else None
    if not isinstance(entries, dict):
        return {}

    validated: dict[str, dict[str, Any]] = {}
    for key, spec in entries.items():
        if not isinstance(key, str) or key in RESERVED_KEYS or not isinstance(spec, dict):
            continue
        sensor_path = str(spec.get("path", "")).strip()
        if not sensor_path:
            continue
        name = str(spec.get("name") or key)
        validated[key] = {
            "name": name,
            "label": str(spec.get("label") or name),
            "group": str(spec.get("group") or "Custom"),
            "path": sensor_path,
            "scale": float(spec.get("scale", 1.0)),
            "unit": str(spec.get("unit", "")),
            "prec": max(0, min(2, int(spec.get("prec", 0)))),
            "sample": spec.get("sample", 0),
            "kind": str(spec.get("kind", "")),
            "mode": str(spec.get("mode", "")),
            "row": spec.get("row"),
            "field": spec.get("field"),
        }
    return validated

def save_custom_metric(key: str, spec: dict[str, Any], path: Path | None = None) -> None:
    """Persist a single custom metric entry to custom_metrics.yaml."""
    target = path or custom_metrics_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    existing: dict[str, Any] = {}
    if target.exists():
        try:
            with open(target, encoding="utf-8") as f:
                existing = yaml.safe_load(f) or {}
        except Exception:
            existing = {}
    metrics = existing.setdefault("metrics", {})
    metrics[key] = spec
    with open(target, "w", encoding="utf-8") as f:
        yaml.safe_dump(existing, f, sort_keys=False, allow_unicode=True)

def delete_custom_metric(key: str, path: Path | None = None) -> bool:
    """Remove a custom metric entry from custom_metrics.yaml."""
    target = path or custom_metrics_path()
    if not target.exists():
        return False
    try:
        with open(target, encoding="utf-8") as f:
            existing = yaml.safe_load(f) or {}
    except Exception:
        return False
    metrics = existing.get("metrics") if isinstance(existing, dict) else None
    if not isinstance(metrics, dict) or key not in metrics:
        return False
    del metrics[key]
    with open(target, "w", encoding="utf-8") as f:
        yaml.safe_dump(existing, f, sort_keys=False, allow_unicode=True)
    return True

def _package_cores(cpu_root: str = "/sys/devices/system/cpu") -> dict[int, list[str]]:
    """Map physical package ID -> list of ``cpuN`` names from sysfs topology."""
    packages: dict[int, list[str]] = {}
    root = Path(cpu_root)
    if not root.exists():
        return packages
    for cpu_dir in sorted(root.glob("cpu[0-9]*"), key=lambda p: int(p.name[3:])):
        pkg_file = cpu_dir / "topology" / "physical_package_id"
        if not pkg_file.exists():
            continue
        try:
            pkg_id = int(pkg_file.read_text(encoding="utf-8").strip())
            packages.setdefault(pkg_id, []).append(cpu_dir.name)
        except Exception:
            continue
    return packages

def _discover_cpu_sensors(
    powercap_root: str = "/sys/class/powercap",
    cpu_root: str = "/sys/devices/system/cpu",
) -> list[dict[str, Any]]:
    """Discover Intel RAPL package power and per-socket CPU usage/frequency."""
    found: list[dict[str, Any]] = []

    # 1. Intel RAPL package energy counters (microjoules -> Watts)
    pcap = Path(powercap_root)
    if pcap.exists():
        for rapl_dir in sorted(pcap.glob("intel-rapl:[0-9]*")):
            energy_file = rapl_dir / "energy_uj"
            name_file = rapl_dir / "name"
            if not energy_file.exists() or not os.access(energy_file, os.R_OK):
                continue
            label = name_file.read_text(encoding="utf-8").strip() if name_file.exists() else rapl_dir.name
            found.append({
                "chip": "intel-rapl",
                "sensor": f"{label} power",
                "kind": "energy_uj",
                "path": str(energy_file),
                "scale": 1e-6,
                "unit": "W",
                "prec": 1,
                "value": 0.0,
            })

    # 2. Per-socket CPU usage & frequency (especially useful on multi-socket systems)
    for pkg_id, cores in sorted(_package_cores(cpu_root).items()):
        found.append({
            "chip": f"cpu-socket-{pkg_id}",
            "sensor": f"CPU {pkg_id} Usage",
            "kind": "cpu_pkg_usage",
            "path": f"cpu_pkg://{pkg_id}/usage",
            "scale": 1.0,
            "unit": "%",
            "prec": 0,
            "value": 0,
        })
        freq_path = Path(cpu_root) / cores[0] / "cpufreq" / "scaling_cur_freq"
        if freq_path.exists():
            val = read_sysfs_float(str(freq_path), 0.001)
            if val is not None:
                found.append({
                    "chip": f"cpu-socket-{pkg_id}",
                    "sensor": f"CPU {pkg_id} Freq",
                    "kind": "freq_khz",
                    "path": str(freq_path),
                    "scale": 0.001,
                    "unit": "MHz",
                    "prec": 0,
                    "value": round(val),
                })
    return found

def _find_device_serial(resolved_hwmon: Path) -> str | None:
    """Walk up sysfs ancestors from a resolved hwmon dir to find a hardware serial."""
    for parent in [resolved_hwmon, *resolved_hwmon.parents]:
        if parent == Path("/sys/devices") or parent == parent.parent:
            break
        serial_file = parent / "serial"
        if serial_file.is_file():
            try:
                val = serial_file.read_text(encoding="utf-8").strip()
                if val:
                    return val
            except Exception:
                continue
    return None


def _query_nvidia_smi() -> dict[str, int]:
    """Return {lowercase_pci_bus_id: gpu_util_pct} via nvidia-smi if available."""
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=pci.bus_id,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=1.5,
        )
    except Exception:
        return {}
    result: dict[str, int] = {}
    for line in out.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 2:
            continue
        # nvidia-smi outputs 00000000:01:00.0 -> normalise to 0000:01:00.0
        bdf = parts[0].lower()
        if len(bdf) == 16 and bdf.startswith("0000"):
            bdf = bdf[4:]
        try:
            result[bdf] = int(float(parts[1]))
        except ValueError:
            continue
    return result


def _discover_gpu_sensors(drm_root: str = "/sys/class/drm") -> list[dict[str, Any]]:
    """Discover per-GPU utilization across AMD, Intel, and NVIDIA via PCI bus ID."""
    found: list[dict[str, Any]] = []
    root = Path(drm_root)
    if not root.exists():
        return found

    nv_utils: dict[str, int] | None = None
    seen_bdfs: set[str] = set()

    for card in sorted(root.glob("card[0-9]*")):
        if "-" in card.name:
            continue
        dev_link = card / "device"
        if not dev_link.exists():
            continue
        try:
            dev_dir = dev_link.resolve()
            bdf = dev_dir.name.lower()
            if bdf in seen_bdfs:
                continue
            seen_bdfs.add(bdf)
            vendor_file = dev_dir / "vendor"
            vendor = vendor_file.read_text(encoding="utf-8").strip().lower() if vendor_file.exists() else ""
        except Exception:
            continue

        busy_file = dev_dir / "gpu_busy_percent"
        val: int | None = None
        if busy_file.is_file():
            raw = read_sysfs_float(str(busy_file), 1.0)
            if raw is not None:
                val = round(raw)
        elif vendor == "0x10de":
            if nv_utils is None:
                nv_utils = _query_nvidia_smi()
            val = nv_utils.get(bdf)

        if val is None:
            continue

        vendor_tag = {"0x1002": "amdgpu", "0x10de": "nvidia", "0x8086": "intel-gpu"}.get(vendor, "gpu")
        found.append({
            "chip": f"{vendor_tag}-{bdf}",
            "sensor": "GPU Usage",
            "kind": "gpu_usage",
            "path": f"gpu://{bdf}/usage",
            "scale": 1.0,
            "unit": "%",
            "prec": 0,
            "value": val,
        })
    return found


def _discover_net_sensors(net_root: str = "/sys/class/net") -> list[dict[str, Any]]:
    """Discover active non-virtual network interface RX/TX byte counters."""
    found: list[dict[str, Any]] = []
    root = Path(net_root)
    if not root.exists():
        return found
    skip_prefixes = ("lo", "docker", "virbr", "lxcbr", "veth", "br-", "tun", "tap")
    for iface in sorted(root.iterdir()):
        name = iface.name
        if name == "lo" or name.startswith(skip_prefixes):
            continue
        oper = iface / "operstate"
        if oper.exists():
            try:
                if oper.read_text(encoding="utf-8").strip().lower() not in ("up", "unknown"):
                    continue
            except Exception:
                continue
        rx_file = iface / "statistics" / "rx_bytes"
        tx_file = iface / "statistics" / "tx_bytes"
        if rx_file.is_file() and tx_file.is_file():
            found.append({
                "chip": f"net-{name}",
                "sensor": f"{name} Download",
                "kind": "net_rx",
                "path": str(rx_file),
                "mode": "rate",
                "scale": 1e-6,
                "unit": "MB/s",
                "prec": 2,
                "value": 0.0,
            })
            found.append({
                "chip": f"net-{name}",
                "sensor": f"{name} Upload",
                "kind": "net_tx",
                "path": str(tx_file),
                "mode": "rate",
                "scale": 1e-6,
                "unit": "MB/s",
                "prec": 2,
                "value": 0.0,
            })
    return found


def _discover_zfs_sensors(zfs_root: str = "/proc/spl/kstat/zfs") -> list[dict[str, Any]]:
    """Discover OpenZFS per-pool read/write byte counters from iostats."""
    found: list[dict[str, Any]] = []
    root = Path(zfs_root)
    if not root.exists():
        return found
    for pool_dir in sorted(root.iterdir()):
        if not pool_dir.is_dir():
            continue
        iostats = pool_dir / "iostats"
        if not iostats.is_file() or not os.access(iostats, os.R_OK):
            continue
        try:
            lines = iostats.read_text(encoding="utf-8").splitlines()
        except Exception:
            continue
        row_map: dict[str, int] = {}
        for idx, line in enumerate(lines):
            parts = line.split()
            if len(parts) >= 3 and parts[0] in ("arc_read_bytes", "arc_write_bytes"):
                row_map[parts[0]] = idx
        if "arc_read_bytes" in row_map:
            found.append({
                "chip": f"zfs-{pool_dir.name}",
                "sensor": f"{pool_dir.name} Read",
                "kind": "zfs_read",
                "path": str(iostats),
                "mode": "rate",
                "row": row_map["arc_read_bytes"],
                "field": 2,
                "scale": 1e-6,
                "unit": "MB/s",
                "prec": 1,
                "value": 0.0,
            })
        if "arc_write_bytes" in row_map:
            found.append({
                "chip": f"zfs-{pool_dir.name}",
                "sensor": f"{pool_dir.name} Write",
                "kind": "zfs_write",
                "path": str(iostats),
                "mode": "rate",
                "row": row_map["arc_write_bytes"],
                "field": 2,
                "scale": 1e-6,
                "unit": "MB/s",
                "prec": 1,
                "value": 0.0,
            })
    return found


def discover_hwmon_sensors(hwmon_root: str = "/sys/class/hwmon") -> list[dict[str, Any]]:
    """Scan Linux hwmon, powercap RAPL, and per-socket CPU sensors."""
    found: list[dict[str, Any]] = _discover_cpu_sensors() + _discover_gpu_sensors() + _discover_net_sensors() + _discover_zfs_sensors()
    root = Path(hwmon_root)
    if not root.exists():
        return found

    for node in sorted(root.iterdir()):
        try:
            resolved = node.resolve()
            chip_file = resolved / "name"
            chip = chip_file.read_text(encoding="utf-8").strip() if chip_file.exists() else node.name
            parent_str = str(resolved.parent)
            if resolved.parent.name == "hwmon":
                stable_dir = f"{parent_str}/hwmon*"
            elif re.fullmatch(r"hwmon\d+", resolved.name):
                stable_dir = f"{parent_str}/hwmon*"
            else:
                stable_dir = str(resolved)
            stable_dir = re.sub(
                r"(/[0-9A-Fa-f]{4}:[0-9A-Fa-f]{4}:[0-9A-Fa-f]{4})\.[0-9A-Fa-f]{4}(/|$)",
                r"\1.*\2",
                stable_dir,
            )
            device_serial = _find_device_serial(resolved)
        except Exception:
            continue

        candidates = sorted(
            list(resolved.glob("*_input")) + list(resolved.glob("*_average"))
        )
        for input_file in candidates:
            prefix_match = re.match(r"^(([a-z]+)\d+)_(?:input|average)$", input_file.name)
            if not prefix_match:
                continue
            channel, kind = prefix_match.group(1), prefix_match.group(2)
            scale, unit, prec = _TYPE_DEFAULTS.get(kind, (1.0, "", 0))
            val = read_sysfs_float(str(input_file), scale)
            if val is None:
                continue

            label_file = resolved / f"{channel}_label"
            sensor_label = (
                label_file.read_text(encoding="utf-8").strip()
                if label_file.exists()
                else channel
            )
            sensor_path = (
                f"hwmon_serial://{chip}/{device_serial}/{input_file.name}"
                if device_serial
                else f"{stable_dir}/{input_file.name}"
            )
            found.append({
                "chip": chip,
                "sensor": sensor_label,
                "kind": kind,
                "path": sensor_path,
                "scale": scale,
                "unit": unit,
                "prec": prec,
                "value": round(val, prec),
            })
    return found

class CustomMetrics(Metrics):
    """Domain provider evaluating user-configured sysfs/hwmon/powercap metrics."""

    def __init__(self, config_path: Path | None = None):
        super().__init__()
        self._config_path = config_path
        self._specs: dict[str, dict[str, Any]] = {}
        self._resolved_cache: dict[str, str] = {}
        self._energy_prev: dict[str, tuple[float, float]] = {}
        self._cpu_prev: dict[int, tuple[int, int]] = {}
        self._pkg_map: dict[int, set[str]] = {}
        self._nv_cache: tuple[float, dict[str, int]] = (0.0, {})
        self.reload()

    def reload(self) -> None:
        self._specs = load_custom_metrics(self._config_path)
        self._resolved_cache.clear()
        self._energy_prev.clear()
        self._cpu_prev.clear()
        self._pkg_map = {k: set(v) for k, v in _package_cores().items()}

    def keys(self) -> frozenset[str]:
        return frozenset(self._specs.keys())

    @staticmethod
    def _read_raw_counter(path: str, field: int | None = None, row: int | None = None) -> float | None:
        if field is None and row is None:
            return read_sysfs_float(path, 1.0)
        try:
            content = Path(path).read_text(encoding="utf-8")
            if row is not None:
                content = content.splitlines()[int(row)]
            parts = content.split()
            idx = int(field) if field is not None else 0
            return float(parts[idx])
        except Exception:
            return None

    def _read_counter_rate(
        self,
        key: str,
        path: str,
        scale: float = 1.0,
        field: int | None = None,
        row: int | None = None,
        is_energy: bool = False,
    ) -> float | None:
        raw_val = self._read_raw_counter(path, field=field, row=row)
        if raw_val is None:
            return None
        now = time.monotonic()
        prev = self._energy_prev.get(key)
        self._energy_prev[key] = (now, raw_val)
        if prev is None:
            return 0.0
        dt = now - prev[0]
        if dt <= 0.05:
            return 0.0
        delta = raw_val - prev[1]
        if delta < 0:
            if is_energy:
                max_file = Path(path).parent / "max_energy_range_uj"
                max_uj = read_sysfs_float(str(max_file), 1.0) or 0.0
                delta += max_uj
            else:
                return 0.0
        return max(0.0, (delta * scale) / dt)

    def _eval_file(self, key: str, resolved_path: str, spec: dict[str, Any], is_energy: bool) -> float | None:
        is_rate = is_energy or spec.get("mode") == "rate"
        field = spec.get("field")
        row = spec.get("row")
        if is_rate:
            return self._read_counter_rate(key, resolved_path, spec["scale"], field=field, row=row, is_energy=is_energy)
        if field is not None or row is not None:
            raw = self._read_raw_counter(resolved_path, field=field, row=row)
            return raw * spec["scale"] if raw is not None else None
        return read_sysfs_float(resolved_path, spec["scale"])

    def _read_pkg_usage(self, pkg_id: int) -> int | None:
        cores = self._pkg_map.get(pkg_id)
        if not cores:
            return None
        idle_sum = 0
        total_sum = 0
        try:
            with open("/proc/stat", encoding="utf-8") as f:
                for line in f:
                    if not line.startswith("cpu") or line.startswith("cpu "):
                        continue
                    parts = line.split()
                    if parts[0] in cores:
                        vals = [int(x) for x in parts[1:]]
                        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
                        idle_sum += idle
                        total_sum += sum(vals)
        except Exception:
            return None

        prev = self._cpu_prev.get(pkg_id)
        self._cpu_prev[pkg_id] = (idle_sum, total_sum)
        if prev is None:
            return 0
        d_total = total_sum - prev[1]
        d_idle = idle_sum - prev[0]
        if d_total <= 0:
            return 0
        return max(0, min(100, round(100.0 * (d_total - d_idle) / d_total)))

    @staticmethod
    def _resolve_serial_path(uri: str, hwmon_root: str = "/sys/class/hwmon") -> str | None:
        """Resolve hwmon_serial://<chip>/<serial>/<filename> to a live sysfs file."""
        parts = uri[len("hwmon_serial://"):].split("/", 2)
        if len(parts) != 3:
            return None
        target_chip, target_serial, filename = parts
        root = Path(hwmon_root)
        if not root.exists():
            return None
        for node in sorted(root.iterdir()):
            try:
                resolved = node.resolve()
                chip_file = resolved / "name"
                chip = chip_file.read_text(encoding="utf-8").strip() if chip_file.exists() else node.name
                if chip != target_chip:
                    continue
                if _find_device_serial(resolved) == target_serial:
                    candidate = resolved / filename
                    if candidate.exists():
                        return str(candidate)
            except Exception:
                continue
        return None

    def _read_gpu_usage(self, bdf: str, pci_root: str = "/sys/bus/pci/devices") -> int | None:
        dev_dir = Path(pci_root) / bdf
        busy_file = dev_dir / "gpu_busy_percent"
        if busy_file.is_file():
            raw = read_sysfs_float(str(busy_file), 1.0)
            return round(raw) if raw is not None else None
        now = time.monotonic()
        ts, cached = self._nv_cache
        if now - ts > 0.8:
            cached = _query_nvidia_smi()
            self._nv_cache = (now, cached)
        return cached.get(bdf.lower())

    def _read_sensor(self, key: str) -> float | int | None:
        spec = self._specs.get(key)
        if not spec:
            return None

        path = spec["path"]
        if path.startswith("gpu://"):
            try:
                bdf = path.split("://", 1)[1].split("/", 1)[0]
                return self._read_gpu_usage(bdf)
            except Exception:
                return None

        if path.startswith("cpu_pkg://"):
            try:
                pkg_id = int(path.split("://", 1)[1].split("/", 1)[0])
                return self._read_pkg_usage(pkg_id)
            except Exception:
                return None

        if path.startswith("block_id://"):
            parts = path[len("block_id://"):].split("/", 1)
            if len(parts) != 2:
                return None
            dev_link = Path("/dev/disk/by-id") / parts[0]
            if not dev_link.exists():
                return None
            path = f"/sys/block/{dev_link.resolve().name}/{parts[1]}"

        is_energy = spec.get("kind") == "energy_uj" or path.endswith("/energy_uj")

        cached = self._resolved_cache.get(key)
        if cached:
            val = self._eval_file(key, cached, spec, is_energy)
            if val is not None:
                return int(round(val)) if spec["prec"] == 0 else round(val, spec["prec"])
            self._resolved_cache.pop(key, None)

        if path.startswith("hwmon_serial://"):
            resolved_path = self._resolve_serial_path(path)
            if not resolved_path:
                return None
            val = self._eval_file(key, resolved_path, spec, is_energy)
            if val is None:
                return None
            self._resolved_cache[key] = resolved_path
            return int(round(val)) if spec["prec"] == 0 else round(val, spec["prec"])

        matches = sorted(glob.glob(path))
        if not matches:
            return None
        val = self._eval_file(key, matches[0], spec, is_energy)
        if val is None:
            return None
        self._resolved_cache[key] = matches[0]
        return int(round(val)) if spec["prec"] == 0 else round(val, spec["prec"])

    def collect(self) -> dict:
        out = {}
        for key in self._specs:
            try:
                out[key] = self._read_sensor(key)
            except Exception as e:
                self.logger.debug(f"Custom metric {key} unavailable: {e}")
                out[key] = None
        return out
