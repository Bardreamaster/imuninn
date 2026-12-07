"""CLI log setup: optional sharklog, plain logging otherwise."""

import logging
import sys

import pytest

from imuninn.cli import setup_logging


@pytest.fixture(autouse=True)
def restore_logging():
    root, pkg = logging.getLogger(), logging.getLogger("imuninn")
    saved = (list(root.handlers), root.level, list(pkg.handlers), pkg.level)
    yield
    root.handlers[:], pkg.handlers[:] = saved[0], saved[2]
    root.setLevel(saved[1])
    pkg.setLevel(saved[3])


def test_without_sharklog(monkeypatch):
    monkeypatch.setitem(sys.modules, "sharklog", None)  # import fails
    logging.getLogger().handlers[:] = []
    assert setup_logging() == "logging"
    assert logging.getLogger().handlers


def test_with_sharklog(capsys):
    pytest.importorskip("sharklog")
    from importlib.metadata import version

    if tuple(int(x) for x in version("sharklog").split(".")[:2]) < (0, 2):
        pytest.skip("sharklog < 0.2 installed")
    assert setup_logging() == "sharklog"
    logging.getLogger("imuninn.test").info("hello from imuninn")
    logging.getLogger("some_library").info("library chatter")
    err = capsys.readouterr().err
    assert "[INFO]: hello from imuninn" in err
    assert "\033[" not in err  # not a terminal: no colour codes
    assert "library chatter" not in err
