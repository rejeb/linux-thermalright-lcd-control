# SPDX-License-Identifier: Apache-2.0
"""Tests for SingleInstanceGuard local socket locking."""

from __future__ import annotations

import uuid
import pytest


def test_single_instance_guard_blocks_second_and_signals():
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QCoreApplication
    from thermalright_lcd_control.gui.shared.bootstrap import SingleInstanceGuard

    app = QCoreApplication.instance() or QCoreApplication([])
    sock_key = f"tr-lcd-test-{uuid.uuid4().hex}"

    primary = SingleInstanceGuard(key=sock_key)
    raised = []
    primary.activate_requested.connect(lambda: raised.append(True))
    assert primary.try_lock() is True

    secondary = SingleInstanceGuard(key=sock_key)
    assert secondary.try_lock(raise_existing=True) is False
    app.processEvents()
    assert raised == [True]
