# SPDX-License-Identifier: Apache-2.0
"""Tests for overlay arrow-key nudging, X/Y pixel positioning, and alignment."""

from __future__ import annotations

import json

import pytest


class _DummySignal:
    def __init__(self):
        self._slots = []

    def connect(self, fn):
        self._slots.append(fn)

    def emit(self, *args):
        for fn in list(self._slots):
            fn(*args)


class _DummyBackend:
    def __init__(self):
        self.widgets_loaded = _DummySignal()
        self.updated: list[dict] = []
        self._next_id = 1

    def add_widget(self, payload: str) -> str:
        wid = self._next_id
        self._next_id += 1
        return json.dumps({"id": wid})

    def update_widget(self, payload: str) -> None:
        self.updated.append(json.loads(payload))

    def delete_widget(self, wid: int) -> None:
        pass

    def get_metrics(self) -> str:
        return "{}"

    def get_fonts(self) -> str:
        return '["DejaVu Sans", "JetBrains Mono"]'


def test_nudge_selected_and_clamping():
    pytest.importorskip("PySide6")
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication

    from thermalright_lcd_control.gui.native.overlay.editor import OverlayEditor
    from thermalright_lcd_control.gui.native.overlay.view import PreviewView

    _app = QApplication.instance() or QApplication([])
    view = PreviewView()
    view.set_device_size(400, 200)
    backend = _DummyBackend()
    editor = OverlayEditor(backend, view)

    editor.load_widgets(json.dumps([
        {"id": 1, "type": "text", "text": "CPU", "fx": 0.5, "fy": 0.5, "font_size": 16, "color": "#FFFFFF"}
    ]))
    view.set_selection({1})

    # 1px Right arrow nudge -> +1 / 400 = +0.0025
    ev_right = QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Right, Qt.NoModifier)
    view.keyPressEvent(ev_right)
    assert pytest.approx(editor.find(1)["fx"], abs=1e-6) == 0.5025

    # Shift + Down arrow -> +10px / 200 = +0.05
    ev_shift_down = QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Down, Qt.ShiftModifier)
    view.keyPressEvent(ev_shift_down)
    assert pytest.approx(editor.find(1)["fy"], abs=1e-6) == 0.55

    # Large leftward nudge clamps cleanly at left screen edge (0.0)
    view.nudge_selected(-9999.0, 0.0)
    assert editor.find(1)["fx"] >= 0.0


def test_align_selected_single_and_group():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from thermalright_lcd_control.gui.native.overlay.editor import OverlayEditor
    from thermalright_lcd_control.gui.native.overlay.view import PreviewView

    _app = QApplication.instance() or QApplication([])
    view = PreviewView()
    view.set_device_size(400, 200)
    backend = _DummyBackend()
    editor = OverlayEditor(backend, view)

    editor.load_widgets(json.dumps([
        {"id": 1, "type": "text", "text": "A", "fx": 0.25, "fy": 0.20, "font_size": 16, "color": "#FFFFFF"},
        {"id": 2, "type": "text", "text": "B", "fx": 0.60, "fy": 0.70, "font_size": 16, "color": "#FFFFFF"},
    ]))

    # Single widget aligned to screen left -> text_scene_rect().left() == 0
    view.set_selection({1})
    editor.align_selected("left")
    assert pytest.approx(view.items_by_id[1].text_scene_rect().left(), abs=0.5) == 0.0

    # Multi-selection aligned top -> both share the topmost widget's top edge
    view.set_selection({1, 2})
    top_before = min(view.items_by_id[1].text_scene_rect().top(),
                     view.items_by_id[2].text_scene_rect().top())
    editor.align_selected("top")
    assert pytest.approx(view.items_by_id[1].text_scene_rect().top(), abs=0.5) == top_before
    assert pytest.approx(view.items_by_id[2].text_scene_rect().top(), abs=0.5) == top_before


def test_inspector_xy_steppers():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from thermalright_lcd_control.gui.native.overlay.editor import OverlayEditor
    from thermalright_lcd_control.gui.native.overlay.inspector import WidgetInspector
    from thermalright_lcd_control.gui.native.overlay.view import PreviewView

    _app = QApplication.instance() or QApplication([])
    view = PreviewView()
    view.set_device_size(400, 200)
    backend = _DummyBackend()
    editor = OverlayEditor(backend, view)
    inspector = WidgetInspector(editor, backend)

    editor.load_widgets(json.dumps([
        {"id": 1, "type": "text", "text": "Test", "fx": 0.25, "fy": 0.50, "font_size": 16, "color": "#FFFFFF"}
    ]))
    w = editor.find(1)
    view.set_selection({1})
    inspector.open_config(w)

    assert inspector._x_spin.value() == 100
    assert inspector._y_spin.value() == 100

    # Stepping X to 120px updates fx to 120/400 = 0.30
    inspector._x_spin._step(20)
    assert pytest.approx(w["fx"], abs=1e-6) == 0.30
