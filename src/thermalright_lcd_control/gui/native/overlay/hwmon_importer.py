# SPDX-License-Identifier: Apache-2.0
# Copyright © 2025 Rejeb Ben Rejeb
"""Dialog for importing, editing, and deleting custom Linux hwmon sensors."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from thermalright_lcd_control.device_controller.metrics.base import shared_collector
from thermalright_lcd_control.device_controller.metrics.custom import (
    CustomMetrics,
    delete_custom_metric,
    discover_hwmon_sensors,
    load_custom_metrics,
    sanitize_key,
    save_custom_metric,
)


def _reload_collector() -> None:
    collector = shared_collector()
    for provider in getattr(collector, "_providers", []):
        if isinstance(provider, CustomMetrics):
            provider.reload()
    collector.request_refresh()


class HwmonImporterDialog(QDialog):
    """Browser for importing hwmon sensors, or editing/deleting an existing custom metric."""

    def __init__(self, parent=None, edit_key: str | None = None):
        super().__init__(parent)
        self._edit_key = edit_key
        self._active_path = ""
        self._active_scale = 1.0
        self._active_sample: Any = 0
        self._sensors: list[dict[str, Any]] = []
        self.changed = False

        root = QVBoxLayout(self)

        if edit_key:
            self.setWindowTitle(f"Edit Custom Sensor ({edit_key})")
            self.resize(460, 260)
            spec = load_custom_metrics().get(edit_key)
            if spec:
                self._active_path = spec["path"]
                self._active_scale = spec["scale"]
                self._active_sample = spec["sample"]

            path_lbl = QLabel(f"Sysfs path: {self._active_path}")
            path_lbl.setWordWrap(True)
            path_lbl.setObjectName("faintText")
            root.addWidget(path_lbl)
        else:
            self.setWindowTitle("Import Hardware Sensor (hwmon)")
            self.resize(680, 440)
            self._sensors = discover_hwmon_sensors()

            top = QHBoxLayout()
            info = QLabel("Select a detected sensor below to register it as a draggable overlay widget:")
            info.setWordWrap(True)
            refresh_btn = QPushButton("Rescan")
            refresh_btn.clicked.connect(self._rescan)
            top.addWidget(info, 1)
            top.addWidget(refresh_btn)
            root.addLayout(top)

            self._table = QTableWidget(0, 4, self)
            self._table.setHorizontalHeaderLabels(["Chip", "Sensor", "Live Value", "Stable Sysfs Path"])
            self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
            self._table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
            self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            self._table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
            self._table.itemSelectionChanged.connect(self._on_select)
            root.addWidget(self._table, 1)

        form = QFormLayout()
        self._name_edit = QLineEdit()
        self._label_edit = QLineEdit()
        self._group_edit = QLineEdit("Custom")
        self._unit_edit = QLineEdit()
        self._prec_spin = QSpinBox()
        self._prec_spin.setRange(0, 2)

        form.addRow("Display Name:", self._name_edit)
        form.addRow("Short Label:", self._label_edit)
        form.addRow("Palette Group:", self._group_edit)
        form.addRow("Unit:", self._unit_edit)
        form.addRow("Decimal Precision:", self._prec_spin)
        root.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        if edit_key:
            del_btn = buttons.addButton("Delete", QDialogButtonBox.ButtonRole.DestructiveRole)
            del_btn.clicked.connect(self._delete)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        if edit_key:
            spec = load_custom_metrics().get(edit_key) or {}
            self._name_edit.setText(spec.get("name", edit_key))
            self._label_edit.setText(spec.get("label", edit_key))
            self._group_edit.setText(spec.get("group", "Custom"))
            self._unit_edit.setText(spec.get("unit", ""))
            self._prec_spin.setValue(int(spec.get("prec", 0)))
        else:
            self._populate_table()

    def _rescan(self) -> None:
        self._sensors = discover_hwmon_sensors()
        self._populate_table()

    def _populate_table(self) -> None:
        self._table.setRowCount(len(self._sensors))
        for row, s in enumerate(self._sensors):
            val_str = f"{s['value']} {s['unit']}".strip()
            self._table.setItem(row, 0, QTableWidgetItem(s["chip"]))
            self._table.setItem(row, 1, QTableWidgetItem(s["sensor"]))
            val_item = QTableWidgetItem(val_str)
            val_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self._table.setItem(row, 2, val_item)
            self._table.setItem(row, 3, QTableWidgetItem(s["path"]))
        if self._sensors:
            self._table.selectRow(0)

    def _on_select(self) -> None:
        rows = self._table.selectionModel().selectedRows()
        if not rows:
            return
        s = self._sensors[rows[0].row()]
        self._active_path = s["path"]
        self._active_scale = s["scale"]
        self._active_sample = s["value"]
        pretty = f"{s['chip']} {s['sensor']}".replace("_", " ").title()
        self._name_edit.setText(pretty)
        self._label_edit.setText(s["sensor"].upper())
        self._unit_edit.setText(s["unit"])
        self._prec_spin.setValue(s["prec"])

    def _delete(self) -> None:
        if self._edit_key and delete_custom_metric(self._edit_key):
            self.changed = True
            _reload_collector()
            self.accept()

    def _save(self) -> None:
        if not self._active_path:
            QMessageBox.warning(self, "No Sensor Selected", "Please select a sensor from the table.")
            return
        name = self._name_edit.text().strip() or "Custom Sensor"
        key = self._edit_key or sanitize_key(name)
        spec = {
            "name": name,
            "label": self._label_edit.text().strip() or name,
            "group": self._group_edit.text().strip() or "Custom",
            "path": self._active_path,
            "scale": self._active_scale,
            "unit": self._unit_edit.text().strip(),
            "prec": self._prec_spin.value(),
            "sample": self._active_sample,
        }
        save_custom_metric(key, spec)
        self.changed = True
        _reload_collector()
        self.accept()
