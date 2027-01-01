# SPDX-License-Identifier: Apache-2.0
# Copyright © 2025 Rejeb Ben Rejeb
"""Background USB presence poller.

Every ``interval`` seconds, diffs the set of currently-detected configured
devices against the previous poll. Newly-absent devices are torn down
(engine + DisplayGenerator released); newly-present ones get a fresh engine.
Config files are never touched — only in-memory engine instances and the
published device list."""
from __future__ import annotations

import threading
import time

from thermalright_lcd_control.common.logging_config import get_service_logger
from thermalright_lcd_control.device_controller.display import device_registry
from thermalright_lcd_control.device_controller.display.event_bus import Topic


class DevicePresenceMonitor:
    def __init__(self, config_dir: str, controller, event_bus=None,
                 interval: float = 5.0, disconnect_grace_s: float = 20.0):
        self.config_dir = config_dir
        self.controller = controller
        self.event_bus = event_bus
        self.interval = interval
        self.disconnect_grace_s = disconnect_grace_s
        self.logger = get_service_logger()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._present: set[str] = set()
        self._lost_since: dict[str, float] = {}
        self._prompted: set[str] = set()

    def start(self) -> None:
        self._present = device_registry.present_device_ids(self.config_dir)
        now = time.monotonic()
        configured = {
            str(e["id"])
            for e in device_registry.list_devices(self.config_dir)
            if e.get("id")
        }
        for device_id in configured - self._present:
            self._lost_since.setdefault(device_id, now)
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name="device-presence-monitor")
        self._thread.start()

    def stop(self, join_timeout: float = 2.0) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=join_timeout)
            self._thread = None

    def _loop(self) -> None:
        prev_wall = time.time()
        prev_mono = time.monotonic()
        while not self._stop_event.is_set():
            self._stop_event.wait(self.interval)
            if self._stop_event.is_set():
                break
            now_wall = time.time()
            now_mono = time.monotonic()
            # Detect system suspend/hibernation wakeups via wall-clock drift.
            woke = abs((now_wall - prev_wall) - (now_mono - prev_mono)) > 3.0
            prev_wall, prev_mono = now_wall, now_mono
            if woke:
                self.logger.info("System resume detected; re-verifying USB display connections")
                self._stop_event.wait(1.0)
                if self._stop_event.is_set():
                    break
            try:
                self.poll_once(woke=woke)
            except Exception as e:
                self.logger.error(f"Device presence poll failed: {e}", exc_info=True)

    def _stale_device_ids(self, still_present: set[str], woke: bool) -> list[str]:
        engines = getattr(self.controller, "_engines", None) or []
        stale: list[str] = []
        for eng in engines:
            dev_id = str(getattr(eng, "_reload_id", ""))
            if dev_id and dev_id in still_present:
                if woke or getattr(eng, "transport_broken", False):
                    stale.append(dev_id)
        return stale

    def poll_once(self, woke: bool = False) -> None:
        """One presence check + reconciliation. Public so tests can call it
        directly without spinning up the sleep loop."""
        current = device_registry.present_device_ids(self.config_dir)
        appeared = current - self._present
        disappeared = self._present - current
        still_present = current & self._present
        stale = self._stale_device_ids(still_present, woke=woke)

        now = time.monotonic()
        for device_id in disappeared:
            self.logger.info(f"Device no longer detected: {device_id}")
            self._lost_since.setdefault(device_id, now)
            self.controller.remove_device_engine(device_id)
        for device_id in stale:
            updater = getattr(self.controller, "update_device_engine", None)
            if callable(updater):
                self.logger.info(f"Reconnecting display transport for {device_id}")
                updater(device_id, device_id)
        for device_id in appeared:
            self.logger.info(f"Device detected: {device_id}")
            self._lost_since.pop(device_id, None)
            self._prompted.discard(device_id)
            self.controller.add_device_engine(device_id)

        if appeared or disappeared:
            self._present = current
            if self.event_bus is not None:
                entries = [e for e in device_registry.list_devices(self.config_dir)
                          if e.get("id") in current]
                self.event_bus.publish(Topic.DEVICES_CHANGED, entries)

        # Prompt once if a disconnected display stays absent past disconnect_grace_s
        if self.event_bus is not None:
            for device_id, lost_at in list(self._lost_since.items()):
                if device_id in current:
                    self._lost_since.pop(device_id, None)
                    self._prompted.discard(device_id)
                    continue
                if device_id not in self._prompted and (now - lost_at) >= self.disconnect_grace_s:
                    self._prompted.add(device_id)
                    self.logger.info(f"Display {device_id} absent for {now - lost_at:.0f}s; prompting user")
                    self.event_bus.publish(Topic.DEVICE_LOST, device_id)
