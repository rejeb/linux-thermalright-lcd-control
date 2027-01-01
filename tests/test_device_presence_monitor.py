# SPDX-License-Identifier: Apache-2.0
import unittest
from unittest import mock

from thermalright_lcd_control.device_controller.display.device_presence_monitor import (
    DevicePresenceMonitor,
)
from thermalright_lcd_control.device_controller.display.event_bus import Topic


class TestPollOnce(unittest.TestCase):
    def _monitor(self, present_sequence, list_devices_return=None):
        controller = mock.MagicMock()
        event_bus = mock.MagicMock()
        mon = DevicePresenceMonitor("/cfg", controller, event_bus=event_bus)
        patcher = mock.patch(
            "thermalright_lcd_control.device_controller.display."
            "device_presence_monitor.device_registry.present_device_ids",
            side_effect=present_sequence)
        patcher.start()
        self.addCleanup(patcher.stop)
        if list_devices_return is not None:
            lp = mock.patch(
                "thermalright_lcd_control.device_controller.display."
                "device_presence_monitor.device_registry.list_devices",
                return_value=list_devices_return)
            lp.start()
            self.addCleanup(lp.stop)
        return mon, controller, event_bus

    def test_no_change_does_nothing(self):
        mon, controller, event_bus = self._monitor([{"dev1"}, {"dev1"}])
        mon.start = lambda: None  # not exercising the thread here
        mon._present = {"dev1"}
        mon.poll_once()
        controller.add_device_engine.assert_not_called()
        controller.remove_device_engine.assert_not_called()
        event_bus.publish.assert_not_called()

    def test_disappeared_device_is_removed_and_published(self):
        entries = [{"id": "dev2", "vid": 1, "pid": 2, "width": 1, "height": 1}]
        mon, controller, event_bus = self._monitor([{"dev2"}], list_devices_return=entries)
        mon._present = {"dev1", "dev2"}
        mon.poll_once()
        controller.remove_device_engine.assert_called_once_with("dev1")
        controller.add_device_engine.assert_not_called()
        event_bus.publish.assert_called_once_with(Topic.DEVICES_CHANGED, entries)
        self.assertEqual(mon._present, {"dev2"})

    def test_appeared_device_is_added_and_published(self):
        entries = [{"id": "dev1", "vid": 1, "pid": 2, "width": 1, "height": 1}]
        mon, controller, event_bus = self._monitor([{"dev1"}], list_devices_return=entries)
        mon._present = set()
        mon.poll_once()
        controller.add_device_engine.assert_called_once_with("dev1")
        controller.remove_device_engine.assert_not_called()
        event_bus.publish.assert_called_once_with(Topic.DEVICES_CHANGED, entries)

    def test_publish_list_is_filtered_to_present_only(self):
        all_entries = [{"id": "dev1", "vid": 1, "pid": 2, "width": 1, "height": 1},
                       {"id": "dev2", "vid": 3, "pid": 4, "width": 1, "height": 1}]
        mon, controller, event_bus = self._monitor([{"dev1"}], list_devices_return=all_entries)
        mon._present = set()
        mon.poll_once()
        published = event_bus.publish.call_args.args[1]
        self.assertEqual([e["id"] for e in published], ["dev1"])

    def test_no_event_bus_does_not_crash(self):
        controller = mock.MagicMock()
        mon = DevicePresenceMonitor("/cfg", controller, event_bus=None)
        with mock.patch(
            "thermalright_lcd_control.device_controller.display."
            "device_presence_monitor.device_registry.present_device_ids",
            return_value={"dev1"}), \
            mock.patch(
            "thermalright_lcd_control.device_controller.display."
            "device_presence_monitor.device_registry.list_devices",
            return_value=[{"id": "dev1", "vid": 1, "pid": 2, "width": 1, "height": 1}]):
            mon._present = set()
            mon.poll_once()   # must not raise
        controller.add_device_engine.assert_called_once_with("dev1")


class TestStartStopLifecycle(unittest.TestCase):
    def test_start_seeds_present_set_and_spawns_thread(self):
        controller = mock.MagicMock()
        with mock.patch(
            "thermalright_lcd_control.device_controller.display."
            "device_presence_monitor.device_registry.present_device_ids",
            return_value={"dev1"}):
            mon = DevicePresenceMonitor("/cfg", controller, interval=0.01)
            mon.start()
            thread = mon._thread
            try:
                self.assertEqual(mon._present, {"dev1"})
                self.assertTrue(thread.is_alive())
            finally:
                mon.stop()
        self.assertFalse(thread.is_alive())
        self.assertIsNone(mon._thread)

    def test_stop_before_start_does_not_raise(self):
        mon = DevicePresenceMonitor("/cfg", mock.MagicMock())
        mon.stop()   # must not raise


if __name__ == "__main__":
    unittest.main()


def test_presence_monitor_reconnects_broken_or_resumed_engine(monkeypatch, tmp_path):
    from thermalright_lcd_control.device_controller.display import device_registry
    from thermalright_lcd_control.device_controller.display.device_presence_monitor import (
        DevicePresenceMonitor,
    )

    monkeypatch.setattr(device_registry, "present_device_ids", lambda _d: {"5302_0416_2_23"})
    monkeypatch.setattr(device_registry, "list_devices", lambda _d: [{"id": "5302_0416_2_23"}])

    class _FakeEngine:
        def __init__(self):
            self._reload_id = "5302_0416_2_23"
            self.transport_broken = False

    class _FakeController:
        def __init__(self):
            self._engines = [_FakeEngine()]
            self.rebuilt: list[tuple[str, str]] = []

        def remove_device_engine(self, _dev_id: str) -> None:
            pass

        def add_device_engine(self, _dev_id: str) -> None:
            pass

        def update_device_engine(self, old_id: str, new_id: str) -> None:
            self.rebuilt.append((old_id, new_id))

    ctrl = _FakeController()
    mon = DevicePresenceMonitor(str(tmp_path), ctrl)
    mon._present = {"5302_0416_2_23"}

    # Healthy engine + no wake -> no rebuild
    mon.poll_once(woke=False)
    assert ctrl.rebuilt == []

    # Transport error -> rebuilds engine in-place
    ctrl._engines[0].transport_broken = True
    mon.poll_once(woke=False)
    assert ctrl.rebuilt == [("5302_0416_2_23", "5302_0416_2_23")]

    # Wake from sleep/hibernation -> rebuilds engine even if no I/O error fired yet
    ctrl._engines[0].transport_broken = False
    mon.poll_once(woke=True)
    assert len(ctrl.rebuilt) == 2

def test_presence_monitor_prompts_after_disconnect_grace(monkeypatch, tmp_path):
    from thermalright_lcd_control.device_controller.display import device_registry
    from thermalright_lcd_control.device_controller.display.device_presence_monitor import (
        DevicePresenceMonitor,
    )
    from thermalright_lcd_control.device_controller.display.event_bus import EventBus, Topic

    present_set = {"5302_0416_2_23"}
    monkeypatch.setattr(device_registry, "present_device_ids", lambda _d: set(present_set))
    monkeypatch.setattr(
        device_registry,
        "list_devices",
        lambda _d: [{"id": d} for d in present_set],
    )

    t_now = [100.0]
    monkeypatch.setattr("time.monotonic", lambda: t_now[0])

    bus = EventBus()
    lost_events: list[str] = []
    bus.subscribe(Topic.DEVICE_LOST, lost_events.append)

    class _NoopController:
        def remove_device_engine(self, _d: str) -> None:
            pass

        def add_device_engine(self, _d: str) -> None:
            pass

    mon = DevicePresenceMonitor(str(tmp_path), _NoopController(), event_bus=bus, disconnect_grace_s=20.0)
    mon._present = {"5302_0416_2_23"}

    # Unplug at t=100s -> within 20s grace period (e.g. moving USB ports), no prompt yet
    present_set.clear()
    mon.poll_once()
    assert lost_events == []

    t_now[0] = 115.0
    mon.poll_once()
    assert lost_events == []

    # At t=120s (20s elapsed) -> emits Topic.DEVICE_LOST once
    t_now[0] = 120.0
    mon.poll_once()
    assert lost_events == ["5302_0416_2_23"]

    # Subsequent polls while still unplugged do not spam prompts
    t_now[0] = 130.0
    mon.poll_once()
    assert len(lost_events) == 1

    # Replugging clears state so a future unplug will prompt again after 20s
    present_set.add("5302_0416_2_23")
    mon.poll_once()
    assert mon._lost_since == {}
    assert mon._prompted == set()

def test_presence_monitor_seeds_configured_absent_device_at_start(monkeypatch, tmp_path):
    from thermalright_lcd_control.device_controller.display import device_registry
    from thermalright_lcd_control.device_controller.display.device_presence_monitor import (
        DevicePresenceMonitor,
    )
    from thermalright_lcd_control.device_controller.display.event_bus import EventBus, Topic

    monkeypatch.setattr(device_registry, "present_device_ids", lambda _d: set())
    monkeypatch.setattr(
        device_registry,
        "list_devices",
        lambda _d: [{"id": "5302_0416_2_23"}],
    )

    t_now = [200.0]
    monkeypatch.setattr("time.monotonic", lambda: t_now[0])

    bus = EventBus()
    lost_events: list[str] = []
    bus.subscribe(Topic.DEVICE_LOST, lost_events.append)

    class _NoopController:
        def remove_device_engine(self, _d: str) -> None:
            pass

        def add_device_engine(self, _d: str) -> None:
            pass

    mon = DevicePresenceMonitor(str(tmp_path), _NoopController(), event_bus=bus, disconnect_grace_s=20.0)
    mon.start()
    mon.stop()

    assert "5302_0416_2_23" in mon._lost_since
    t_now[0] = 220.0
    mon.poll_once()
    assert lost_events == ["5302_0416_2_23"]
