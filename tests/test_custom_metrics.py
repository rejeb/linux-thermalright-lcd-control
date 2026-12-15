# SPDX-License-Identifier: Apache-2.0
# Copyright © 2025 Rejeb Ben Rejeb
"""Tests for custom sysfs/hwmon metrics loading, discovery, and collection."""

from __future__ import annotations

from pathlib import Path

from thermalright_lcd_control.device_controller.metrics.custom import (
    RESERVED_KEYS,
    CustomMetrics,
    discover_hwmon_sensors,
    load_custom_metrics,
    sanitize_key,
    save_custom_metric,
)


def test_sanitize_key_avoids_reserved_and_invalid_chars():
    assert sanitize_key("CPU 0 Temp!") == "cpu_0_temp"
    assert sanitize_key("12V Rail") == "sensor_12v_rail"
    assert sanitize_key("cpu_temperature") == "custom_cpu_temperature"
    assert sanitize_key("cpu_temperature") not in RESERVED_KEYS


def test_save_and_load_roundtrip(tmp_path: Path):
    cfg = tmp_path / "custom_metrics.yaml"
    save_custom_metric(
        "corsair1_fan",
        {
            "name": "Corsair 1 Fan",
            "label": "COR 1",
            "group": "Fans",
            "path": "/sys/class/hwmon/hwmon*/fan1_input",
            "scale": 1.0,
            "unit": "RPM",
            "prec": 0,
            "sample": 850,
        },
        path=cfg,
    )
    loaded = load_custom_metrics(cfg)
    assert "corsair1_fan" in loaded
    assert loaded["corsair1_fan"]["label"] == "COR 1"
    assert loaded["corsair1_fan"]["unit"] == "RPM"


def test_reserved_keys_ignored_in_yaml(tmp_path: Path):
    cfg = tmp_path / "custom_metrics.yaml"
    cfg.write_text(
        "metrics:\n"
        "  cpu_temperature:\n"
        "    path: /tmp/fake\n"
        "  valid_sensor:\n"
        "    path: /tmp/valid\n"
        "    unit: °C\n",
        encoding="utf-8",
    )
    loaded = load_custom_metrics(cfg)
    assert "cpu_temperature" not in loaded
    assert "valid_sensor" in loaded


def test_custom_metrics_collect_and_missing_probe(tmp_path: Path):
    sensor_file = tmp_path / "temp1_input"
    sensor_file.write_text("43500\n", encoding="utf-8")

    cfg = tmp_path / "custom_metrics.yaml"
    save_custom_metric(
        "package_1",
        {
            "name": "Package 1",
            "label": "CPU 1",
            "group": "CPU",
            "path": str(sensor_file),
            "scale": 0.001,
            "unit": "°C",
            "prec": 0,
            "sample": 40,
        },
        path=cfg,
    )
    save_custom_metric(
        "missing_fan",
        {
            "name": "Missing Fan",
            "label": "FAN",
            "group": "Fans",
            "path": str(tmp_path / "nonexistent_fan_input"),
            "scale": 1.0,
            "unit": "RPM",
            "prec": 0,
            "sample": 0,
        },
        path=cfg,
    )

    provider = CustomMetrics(config_path=cfg)
    assert provider.keys() == frozenset({"package_1", "missing_fan"})
    values = provider.collect()
    assert values["package_1"] == 44
    assert values["missing_fan"] is None


def test_discover_hwmon_sensors_resolves_stable_glob(tmp_path: Path):
    # Simulate /sys/devices/platform/coretemp.1/hwmon/hwmon2
    dev_hwmon = tmp_path / "devices" / "platform" / "coretemp.1" / "hwmon" / "hwmon2"
    dev_hwmon.mkdir(parents=True)
    (dev_hwmon / "name").write_text("coretemp\n", encoding="utf-8")
    (dev_hwmon / "temp1_label").write_text("Package id 1\n", encoding="utf-8")
    (dev_hwmon / "temp1_input").write_text("31000\n", encoding="utf-8")

    sys_hwmon = tmp_path / "class" / "hwmon"
    sys_hwmon.mkdir(parents=True)
    (sys_hwmon / "hwmon2").symlink_to(dev_hwmon)

    discovered = [
        d for d in discover_hwmon_sensors(str(sys_hwmon))
        if d["chip"] == "coretemp"
    ]
    assert len(discovered) == 1
    entry = discovered[0]
    assert entry["chip"] == "coretemp"
    assert entry["sensor"] == "Package id 1"
    assert entry["value"] == 31
    assert entry["unit"] == "°C"
    assert entry["path"].endswith("/coretemp.1/hwmon/hwmon*/temp1_input")


def test_discover_and_resolve_serial_hwmon(tmp_path: Path, monkeypatch):
    # Simulate two identical USB hwmon controllers differentiated by USB serial
    usb_a = tmp_path / "devices" / "usb3" / "3-2.3"
    hwmon_a = usb_a / "3-2.3:1.0" / "0003:1B1C:0C10.0001" / "hwmon" / "hwmon6"
    hwmon_a.mkdir(parents=True)
    (usb_a / "serial").write_text("0305009C93270217\n", encoding="utf-8")
    (hwmon_a / "name").write_text("corsaircpro\n", encoding="utf-8")
    (hwmon_a / "temp1_input").write_text("36240\n", encoding="utf-8")

    usb_b = tmp_path / "devices" / "usb3" / "3-2.4"
    hwmon_b = usb_b / "3-2.4:1.0" / "0003:1B1C:0C10.0006" / "hwmon" / "hwmon7"
    hwmon_b.mkdir(parents=True)
    (usb_b / "serial").write_text("150503C484271F0E\n", encoding="utf-8")
    (hwmon_b / "name").write_text("corsaircpro\n", encoding="utf-8")
    (hwmon_b / "temp1_input").write_text("20200\n", encoding="utf-8")

    sys_hwmon = tmp_path / "class" / "hwmon"
    sys_hwmon.mkdir(parents=True)
    (sys_hwmon / "hwmon6").symlink_to(hwmon_a)
    (sys_hwmon / "hwmon7").symlink_to(hwmon_b)

    discovered = [
        d for d in discover_hwmon_sensors(str(sys_hwmon))
        if d["chip"] == "corsaircpro"
    ]
    paths = {d["path"] for d in discovered}
    assert paths == {
        "hwmon_serial://corsaircpro/0305009C93270217/temp1_input",
        "hwmon_serial://corsaircpro/150503C484271F0E/temp1_input",
    }

    # Verify CustomMetrics resolves the right unit even if hwmon6/hwmon7 swap
    (sys_hwmon / "hwmon6").unlink()
    (sys_hwmon / "hwmon7").unlink()
    (sys_hwmon / "hwmon6").symlink_to(hwmon_b)
    (sys_hwmon / "hwmon7").symlink_to(hwmon_a)

    orig_resolve = CustomMetrics._resolve_serial_path
    monkeypatch.setattr(
        CustomMetrics,
        "_resolve_serial_path",
        staticmethod(lambda uri, hwmon_root=str(sys_hwmon): orig_resolve(uri, hwmon_root)),
    )

    cfg = tmp_path / "custom_metrics.yaml"
    save_custom_metric("vrm_temp", {"path": "hwmon_serial://corsaircpro/0305009C93270217/temp1_input", "scale": 0.001, "unit": "°C", "prec": 0}, path=cfg)
    save_custom_metric("intake_temp", {"path": "hwmon_serial://corsaircpro/150503C484271F0E/temp1_input", "scale": 0.001, "unit": "°C", "prec": 0}, path=cfg)
    values = CustomMetrics(config_path=cfg).collect()
    assert values["vrm_temp"] == 36
    assert values["intake_temp"] == 20


def test_discover_and_read_gpu_usage(tmp_path: Path, monkeypatch):
    from thermalright_lcd_control.device_controller.metrics import custom as custom_mod

    # Simulate AMD GPU on 0000:05:00.0 (sysfs gpu_busy_percent) and NVIDIA GPU on 0000:06:00.0 (nvidia-smi)
    pci_root = tmp_path / "bus" / "pci" / "devices"
    amd_dev = pci_root / "0000:05:00.0"
    amd_dev.mkdir(parents=True)
    (amd_dev / "vendor").write_text("0x1002\n", encoding="utf-8")
    (amd_dev / "gpu_busy_percent").write_text("48\n", encoding="utf-8")

    nv_dev = pci_root / "0000:06:00.0"
    nv_dev.mkdir(parents=True)
    (nv_dev / "vendor").write_text("0x10de\n", encoding="utf-8")

    drm_root = tmp_path / "class" / "drm"
    drm_root.mkdir(parents=True)
    (drm_root / "card0").mkdir()
    (drm_root / "card0" / "device").symlink_to(amd_dev)
    (drm_root / "card1").mkdir()
    (drm_root / "card1" / "device").symlink_to(nv_dev)

    monkeypatch.setattr(custom_mod, "_query_nvidia_smi", lambda: {"0000:06:00.0": 73})

    discovered = custom_mod._discover_gpu_sensors(str(drm_root))
    by_path = {d["path"]: d for d in discovered}
    assert by_path["gpu://0000:05:00.0/usage"]["value"] == 48
    assert by_path["gpu://0000:06:00.0/usage"]["value"] == 73

    cfg = tmp_path / "custom_metrics.yaml"
    save_custom_metric("gpu0", {"path": "gpu://0000:05:00.0/usage", "scale": 1.0, "unit": "%", "prec": 0}, path=cfg)
    save_custom_metric("gpu1", {"path": "gpu://0000:06:00.0/usage", "scale": 1.0, "unit": "%", "prec": 0}, path=cfg)

    provider = CustomMetrics(config_path=cfg)
    orig_read = provider._read_gpu_usage
    monkeypatch.setattr(provider, "_read_gpu_usage", lambda bdf, root=str(pci_root): orig_read(bdf, root))
    assert provider.collect() == {"gpu0": 48, "gpu1": 73}


def test_rate_counters_net_and_zfs(tmp_path: Path, monkeypatch):
    from thermalright_lcd_control.device_controller.metrics import custom as custom_mod

    # 1. Mock network interface rx_bytes / tx_bytes
    net_root = tmp_path / "class" / "net"
    bond0 = net_root / "bond0" / "statistics"
    bond0.mkdir(parents=True)
    (net_root / "bond0" / "operstate").write_text("up\n", encoding="utf-8")
    rx_file = bond0 / "rx_bytes"
    tx_file = bond0 / "tx_bytes"
    rx_file.write_text("1000000\n", encoding="utf-8")
    tx_file.write_text("500000\n", encoding="utf-8")

    # Loopback should be skipped
    lo = net_root / "lo" / "statistics"
    lo.mkdir(parents=True)
    (lo / "rx_bytes").write_text("999\n", encoding="utf-8")
    (lo / "tx_bytes").write_text("999\n", encoding="utf-8")

    net_found = custom_mod._discover_net_sensors(str(net_root))
    assert [d["sensor"] for d in net_found] == ["bond0 Download", "bond0 Upload"]

    # 2. Mock OpenZFS pool iostats kstat table
    zfs_pool = tmp_path / "proc" / "spl" / "kstat" / "zfs" / "HOME"
    zfs_pool.mkdir(parents=True)
    iostats = zfs_pool / "iostats"
    iostats.write_text(
        "315 1 0x01 4 100 0 0\n"
        "name                            type data\n"
        "arc_read_bytes                  4    10000000\n"
        "arc_write_bytes                 4    20000000\n",
        encoding="utf-8",
    )

    zfs_found = custom_mod._discover_zfs_sensors(str(zfs_pool.parent))
    assert [d["sensor"] for d in zfs_found] == ["HOME Read", "HOME Write"]
    assert zfs_found[0]["row"] == 2
    assert zfs_found[0]["field"] == 2

    # 3. Verify rate calculation across two ticks
    cfg = tmp_path / "custom_metrics.yaml"
    save_custom_metric("bond0_rx", {"path": str(rx_file), "mode": "rate", "scale": 1e-6, "unit": "MB/s", "prec": 2}, path=cfg)
    save_custom_metric("zfs_read", {"path": str(iostats), "mode": "rate", "row": 2, "field": 2, "scale": 1e-6, "unit": "MB/s", "prec": 1}, path=cfg)

    t = [100.0]
    monkeypatch.setattr(custom_mod.time, "monotonic", lambda: t[0])

    provider = CustomMetrics(config_path=cfg)
    assert provider.collect() == {"bond0_rx": 0.0, "zfs_read": 0.0}

    # Advance 2.0 seconds and increment rx_bytes by 4,000,000 (2.00 MB/s) and arc_read_bytes by 10,000,000 (5.0 MB/s)
    t[0] = 102.0
    rx_file.write_text("5000000\n", encoding="utf-8")
    iostats.write_text(
        "315 1 0x01 4 100 0 0\n"
        "name                            type data\n"
        "arc_read_bytes                  4    20000000\n"
        "arc_write_bytes                 4    20000000\n",
        encoding="utf-8",
    )
    assert provider.collect() == {"bond0_rx": 2.0, "zfs_read": 5.0}
