"""The polars CPU-check workaround in app/__init__.py applies only on Windows on ARM."""

import importlib
import os
import platform
import sys

import pytest

import app


@pytest.mark.parametrize(
    ("system", "machine", "skips"),
    [
        ("win32", "ARM64", True),  # x64 Python under emulation on Windows on ARM
        ("win32", "AMD64", False),  # real x64 Windows: polars' check works
        ("darwin", "arm64", False),  # Mac
    ],
)
def test_polars_cpu_check_is_skipped_only_on_windows_arm(monkeypatch, system, machine, skips):
    # setenv first, so monkeypatch restores the original state (unset) afterwards
    monkeypatch.setenv("POLARS_SKIP_CPU_CHECK", "x")
    monkeypatch.delenv("POLARS_SKIP_CPU_CHECK")
    monkeypatch.setattr(sys, "platform", system)
    monkeypatch.setattr(platform, "machine", lambda: machine)
    importlib.reload(app)
    assert ("POLARS_SKIP_CPU_CHECK" in os.environ) is skips
