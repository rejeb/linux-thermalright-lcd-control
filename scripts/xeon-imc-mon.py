#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright © 2025 Rejeb Ben Rejeb
"""Optional root helper exposing Intel Xeon E5 v3/v4 DDR4 DIMM TSOD temperatures.

On Haswell-EP / Broadwell-EP platforms (Xeon E5-2600 v3/v4), hardware DIMM TSOD
temperatures are stored in extended PCI config space (offset 0x150..0x158) on
the IMC Channel Thermal Control devices (0x2fb0/0x2fb1/0x2fd0/0x2fd1 and
0x6fb0/0x6fb1/0x6fd0/0x6fd1). Because Linux restricts reads past offset 0x40 to
CAP_SYS_ADMIN, this lightweight daemon exports millidegree sysfs-compatible
files under /run/xeon-imc/ for unprivileged consumption via custom_metrics.yaml.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

OUT_DIR = Path("/run/xeon-imc")
IMC_THERMAL_DEVICES = frozenset({
    "0x2fb0", "0x2fb1", "0x2fd0", "0x2fd1",  # Haswell-EP (Xeon E5 v3)
    "0x6fb0", "0x6fb1", "0x6fd0", "0x6fd1",  # Broadwell-EP (Xeon E5 v4)
})


def discover_imc_buses(pci_root: Path = Path("/sys/bus/pci/devices")) -> dict[str, list[Path]]:
    """Group IMC Channel Thermal Control PCI config files by PCI bus (socket)."""
    sockets: dict[str, list[Path]] = {}
    if not pci_root.exists():
        return sockets
    for dev in sorted(pci_root.iterdir()):
        vendor = dev / "vendor"
        device = dev / "device"
        cfg = dev / "config"
        if not (vendor.exists() and device.exists() and cfg.exists()):
            continue
        try:
            if vendor.read_text(encoding="utf-8").strip().lower() != "0x8086":
                continue
            if device.read_text(encoding="utf-8").strip().lower() not in IMC_THERMAL_DEVICES:
                continue
            bus = dev.name.split(":")[1]  # e.g. '7f' for socket 0, 'ff' for socket 1
            sockets.setdefault(bus, []).append(cfg)
        except Exception:
            continue
    return sockets


def read_dimm_temps(cfg_paths: list[Path]) -> list[int]:
    """Read populated DIMM TSOD temperatures (°C) from PCI config offset 0x150..0x158."""
    temps: list[int] = []
    for cfg in cfg_paths:
        try:
            fd = os.open(cfg, os.O_RDONLY)
            try:
                for dimm in range(3):
                    data = os.pread(fd, 1, 0x150 + dimm * 4)
                    # 0x55 (85°C) is the hardware reset value for unpopulated slots
                    if len(data) == 1 and data[0] not in (0, 0x55) and data[0] < 120:
                        temps.append(data[0])
            finally:
                os.close(fd)
        except Exception:
            continue
    return temps


def main(poll_interval: float = 2.0) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    sockets = discover_imc_buses()
    while True:
        all_temps: list[int] = []
        for idx, (_bus, cfgs) in enumerate(sorted(sockets.items())):
            temps = read_dimm_temps(cfgs)
            if temps:
                all_temps.extend(temps)
                (OUT_DIR / f"cpu{idx}_ram_max_input").write_text(
                    f"{max(temps) * 1000}\n", encoding="utf-8"
                )
        if all_temps:
            (OUT_DIR / "ram_max_input").write_text(
                f"{max(all_temps) * 1000}\n", encoding="utf-8"
            )
        time.sleep(poll_interval)


if __name__ == "__main__":
    main()
