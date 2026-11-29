from __future__ import annotations

from pathlib import Path
import pytest

from backend.app.sim.engine import REGISTRY


@pytest.fixture(autouse=True)
def _isolate_runtime_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Isolate CANGLAN_RUNTIME_DIR for every test so pytest never pollutes real runtime/saves."""
    monkeypatch.setenv("CANGLAN_RUNTIME_DIR", str(tmp_path / "runtime"))
    REGISTRY._sessions.clear()
    yield
    REGISTRY._sessions.clear()
