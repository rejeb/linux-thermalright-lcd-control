# Custom Hardware Sensors (`custom_metrics.yaml`)

Thermalright LCD Control supports user-defined Linux `sysfs`, `hwmon`, `powercap`, `procfs`, and virtual device sensors without modifying application code.

## Using the GUI Importer

1. Open the **Overlay widgets** tab in the configurator.
2. Scroll to the bottom of the **Widgets** palette and click **`+ Import hwmon Sensor…`**.
3. Select any detected sensor (`hwmon` temperatures/fans/power, Intel RAPL package power, per-socket CPU usage/frequency, per-GPU utilization across AMD/NVIDIA/Intel, active network interfaces, or OpenZFS pool I/O), adjust its display name, short label, palette group, unit, or precision, and click **Save**.
4. Drag the newly created tile onto your display canvas. To edit or remove a custom sensor later, **double-click** its tile in the **Widgets** palette.

All custom sensors are stored in `~/.config/thermalright-lcd-control/custom_metrics.yaml`.

---

## Configuration Schema (`custom_metrics.yaml`)

Each entry under `metrics:` defines one widget key and supports the following fields:

| Field | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `name` | `str` | key | Full display name shown in the widget palette. |
| `label` | `str` | `name` | Short text label rendered alongside the value on the LCD. |
| `group` | `str` | `"Custom"` | Palette section header under which the widget is grouped. |
| `path` | `str` | *(required)* | Sysfs/procfs file path, glob pattern (`/sys/devices/.../hwmon*/temp1_input`), or special URI (`hwmon_serial://`, `gpu://`, `cpu_pkg://`, `block_id://`). |
| `mode` | `str` | `""` | Set to `"rate"` for monotonic byte/sector/energy counters; computes `(delta * scale) / dt` per second. |
| `row` | `int` | `None` | Optional 0-based line index for multi-line files (such as `/proc/spl/kstat/zfs/<pool>/iostats`). |
| `field` | `int` | `None` | Optional 0-based whitespace-delimited column index (such as `/sys/block/<dev>/stat` or kstat rows). |
| `scale` | `float` | `1.0` | Multiplier applied to the raw numeric value (e.g., `0.001` to convert millidegrees °C to °C, or `1.0e-6` for bytes to MB). |
| `unit` | `str` | `""` | Unit suffix displayed on the widget (`°C`, `RPM`, `W`, `MHz`, `MB/s`, `KB/s`, `%`). |
| `prec` | `int` | `0` | Decimal places (`0`, `1`, or `2`). |
| `sample` | `float`/`int` | `0` | Preview sample value shown in the widget palette before live polling. |

---

## Supported Path Formats & Examples

### 1. Identical USB `hwmon` Controllers (`hwmon_serial://`)

When multiple identical USB controllers are connected (such as two Corsair Commander Pro hubs), kernel `hwmonX` numbers and USB HID instance counters (`.0001`, `.0003`) can swap across reboots or driver reloads. The GUI importer automatically pins any USB `hwmon` device with a hardware serial number using `hwmon_serial://<chip>/<serial>/<attribute>`:

```yaml
metrics:
  vrm1_temp:
    name: VRM1 Temp
    label: VRM1
    group: Cooling
    path: hwmon_serial://corsaircpro/0305009C93270217/temp1_input
    scale: 0.001
    unit: °C
    prec: 0
    sample: 36
  intake_temp:
    name: Case Intake Temp
    label: INTAKE
    group: Cooling
    path: hwmon_serial://corsaircpro/150503C484271F0E/temp1_input
    scale: 0.001
    unit: °C
    prec: 0
    sample: 22
  front_top_fan:
    name: Front Top Fan
    label: FRONT TOP
    group: Fans
    path: hwmon_serial://corsaircpro/150503C484271F0E/fan6_input
    scale: 1.0
    unit: RPM
    prec: 0
    sample: 850
```

### 2. Multi-GPU Utilization (`gpu://`)

`gpu://<pci_bus_id>/usage` provides vendor-agnostic per-GPU utilization (`0`–`100%`) pinned to the physical PCIe bus ID (`0000:05:00.0`), reading `gpu_busy_percent` directly from sysfs on AMD/Intel GPUs and querying `nvidia-smi` for NVIDIA GPUs:

```yaml
metrics:
  gpu0_usage:
    name: Primary GPU Usage
    label: GPU0
    group: GPU
    path: gpu://0000:05:00.0/usage
    scale: 1.0
    unit: '%'
    prec: 0
    sample: 25
  gpu1_usage:
    name: Secondary GPU Usage
    label: GPU1
    group: GPU
    path: gpu://0000:06:00.0/usage
    scale: 1.0
    unit: '%'
    prec: 0
    sample: 0
```

### 3. Per-Socket CPU Usage & Package Power (`cpu_pkg://` & RAPL)

On multi-socket systems, `cpu_pkg://<socket_id>/usage` computes per-socket utilization from `/proc/stat` topology, while Intel RAPL `energy_uj` counters automatically compute instantaneous package power in Watts:

```yaml
metrics:
  cpu0_usage:
    name: CPU 0 Usage
    label: CPU0
    group: CPU
    path: cpu_pkg://0/usage
    scale: 1.0
    unit: '%'
    prec: 0
    sample: 12
  cpu0_power:
    name: CPU 0 Package Power
    label: PKG0 W
    group: CPU
    path: /sys/class/powercap/intel-rapl:0/energy_uj
    scale: 1.0e-6
    unit: W
    prec: 1
    sample: 45.0
```

*(Note: Linux restricts `/sys/class/powercap/intel-rapl:*/energy_uj` to mode `0400` root by default and resets permissions on boot and hibernate/resume. Use `tmpfiles.d` plus a `/usr/lib/systemd/system-sleep/` hook to grant `0444` read access if needed.)*

### 4. WWN-Pinned Block Devices (`block_id://`) & SATA Drive Temperatures (`drivetemp`)

Kernel `sdX` device letters can shift across reboots. `block_id://<by-id-name>/<subpath>` resolves symlinks under `/dev/disk/by-id/` to `/sys/block/<dev>/<subpath>` (with glob expansion), keeping drive temperatures and block stats locked to each drive's hardware WWN.

To expose SATA HDD/SSD temperatures in `hwmon`, ensure the `drivetemp` kernel module is loaded (`sudo modprobe drivetemp` and `echo drivetemp | sudo tee /etc/modules-load.d/drivetemp.conf`):

```yaml
metrics:
  ssd0_temp:
    name: Pool SSD 0 Temp
    label: SSD0
    group: Storage
    path: block_id://wwn-0x5002538e401dd8f9/device/hwmon/hwmon*/temp1_input
    scale: 0.001
    unit: °C
    prec: 0
    sample: 22
  nvme_read_mb:
    name: NVMe Read Speed
    label: NVME R
    group: Storage
    path: /sys/block/nvme0n1/stat
    mode: rate
    field: 2
    scale: 5.12e-7
    unit: MB/s
    prec: 1
    sample: 0.0
```

*(In `/sys/block/<dev>/stat`, field `2` is sectors read and field `6` is sectors written, always counted in 512-byte units; `512 * 1e-6 = 5.12e-7` scales sectors/s to MB/s.)*

### 5. Per-Interface Network Throughput (`mode: rate`)

Point `mode: rate` at `/sys/class/net/<iface>/statistics/rx_bytes` and `tx_bytes` to measure throughput on a specific physical NIC or bond (`bond0`, `enp8s0`, `wlan0`) without double-counting slave or VLAN interfaces:

```yaml
metrics:
  bond0_rx:
    name: Bond0 Download
    label: NET RX
    group: Network
    path: /sys/class/net/bond0/statistics/rx_bytes
    mode: rate
    scale: 0.001
    unit: KB/s
    prec: 0
    sample: 0
  bond0_tx:
    name: Bond0 Upload
    label: NET TX
    group: Network
    path: /sys/class/net/bond0/statistics/tx_bytes
    mode: rate
    scale: 0.001
    unit: KB/s
    prec: 0
    sample: 0
```

### 6. OpenZFS Pool I/O Counters (`row` + `field` + `mode: rate`)

For ZFS pools, `/proc/spl/kstat/zfs/<pool>/iostats` exposes pool-wide byte counters (`arc_read_bytes` and `arc_write_bytes`) without mirror write amplification. Combine `mode: rate` with `row` and `field` to track per-pool throughput:

```yaml
metrics:
  zfs_home_read:
    name: ZFS HOME Read
    label: HOME R
    group: Storage
    path: /proc/spl/kstat/zfs/HOME/iostats
    mode: rate
    row: 21
    field: 2
    scale: 1.0e-6
    unit: MB/s
    prec: 1
    sample: 0.0
  zfs_home_write:
    name: ZFS HOME Write
    label: HOME W
    group: Storage
    path: /proc/spl/kstat/zfs/HOME/iostats
    mode: rate
    row: 23
    field: 2
    scale: 1.0e-6
    unit: MB/s
    prec: 1
    sample: 0.0
```

---

## Optional: Native DDR4 DIMM Temperatures on Xeon E5 v3/v4 Workstations

On dual-socket or workstation Intel Xeon E5 v3/v4 (`Haswell-EP` / `Broadwell-EP`) boards where DDR4 TSOD sensors are not exposed via `jc42` on the PCH SMBus, the Xeon Integrated Memory Controller (IMC) still polls DIMM temperatures in hardware and stores them in extended PCI configuration space (`0x150`–`0x158`).

Because Linux restricts reads past PCI config offset `0x40` to root, you can run the included lightweight helper `scripts/xeon-imc-mon.py` as a systemd service to export millidegree files under `/run/xeon-imc/`:

```bash
sudo install -m 0755 scripts/xeon-imc-mon.py /usr/local/sbin/xeon-imc-mon

sudo tee /etc/systemd/system/xeon-imc-mon.service > /dev/null << 'UNIT'
[Unit]
Description=Export Intel Xeon E5 IMC DDR4 DIMM temperatures under /run/xeon-imc
After=multi-user.target

[Service]
Type=simple
ExecStart=/usr/local/sbin/xeon-imc-mon
Restart=always

[Install]
WantedBy=multi-user.target
UNIT

sudo systemctl daemon-reload
sudo systemctl enable --now xeon-imc-mon.service
```

Then register `/run/xeon-imc/ram_max_input` (and optionally `cpu0_ram_max_input` / `cpu1_ram_max_input`) in `~/.config/thermalright-lcd-control/custom_metrics.yaml`:

```yaml
metrics:
  ram_max_temp:
    name: RAM Max Temp
    label: RAM
    group: Workstation
    path: /run/xeon-imc/ram_max_input
    scale: 0.001
    unit: °C
    prec: 0
    sample: 38
```
