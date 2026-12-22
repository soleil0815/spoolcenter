"""Is "driverless possible" true? CUPS itself is asked, with the printer's own answer."""

from __future__ import annotations

import ctypes
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from app import device, everywhere, ipp

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import ipp_sim  # noqa: E402

try:
    ctypes.CDLL("libcups.so.2")._ppdCreateFromIPP
    LIBRARY = True
except (OSError, AttributeError):
    LIBRARY = False
needs_cups = pytest.mark.skipif(not LIBRARY, reason="no CUPS library")


@pytest.fixture()
def printer():
    servers = []

    def start(*without: str) -> int:
        cfg = {"host": "127.0.0.1", "port": 0, "model": "Lexmark MB2236adw", "location": "", "levels": [50],
               "without": without}
        server = ThreadingHTTPServer(("127.0.0.1", 0), ipp_sim.make_handler(cfg))
        cfg["port"] = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return cfg["port"]
    yield start
    for s in servers:
        s.shutdown()
        s.server_close()


@needs_cups
def test_complete_and_incomplete_printer(printer):
    good = device.probe("127.0.0.1", printer())
    assert good["driverless"] is True and "incomplete" not in good
    bad = device.probe("127.0.0.1", printer("media-supported", "media-default"))
    assert bad["driverless"] is False and bad["incomplete"] is True and bad["model"] == "Lexmark MB2236adw"


@needs_cups
def test_nonsense_is_no_verdict():
    for answer in (b"", b"\x02\x00", b"\xff" * 5000):
        assert everywhere.verdict(answer) is None


@pytest.mark.parametrize("verdict, driverless", [(True, True), (None, True), (False, False)])
def test_only_a_clear_no_changes_the_offer(printer, monkeypatch, verdict, driverless):
    monkeypatch.setattr(everywhere, "can", lambda *a: verdict)
    got = device.probe("127.0.0.1", printer())
    assert got["driverless"] is driverless and got.get("incomplete", False) is (verdict is False)


def test_no_library_or_no_answer(monkeypatch):
    assert everywhere.can("127.0.0.1", 1, "/", False, 0.2) is None

    def fail(*a, **k):
        raise subprocess.TimeoutExpired("x", 1)
    monkeypatch.setattr(everywhere.subprocess, "run", fail)
    assert everywhere.verdict(b"x") is None


def test_printer_that_never_was_driverless_is_not_asked(printer, monkeypatch):
    monkeypatch.setattr(everywhere, "can", lambda *a: pytest.fail("asked"))
    got = device.probe("127.0.0.1", printer("application/pdf", "image/pwg-raster"))
    assert got["driverless"] is False and "incomplete" not in got


def test_raw_answer_is_what_gets_decoded(printer):
    port = printer()
    op = ipp.std_operation_attrs(f"ipp://127.0.0.1:{port}/ipp/print")
    raw = ipp.network_raw("127.0.0.1", port, "/ipp/print", False, ipp.OP_GET_PRINTER_ATTRIBUTES, op)
    assert ipp.decode_response(raw).first(ipp.TAG_PRINTER)["printer-make-and-model"] == "Lexmark MB2236adw"
