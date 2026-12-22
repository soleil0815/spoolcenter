"""Asks CUPS itself whether a printer can be set up driverless ("lpadmin -m everywhere").

A printer that accepts a driverless format is not enough: CUPS also needs resolutions, paper sizes and
more, and what exactly differs between its versions (2.4.10 refuses printers that only take PWG raster,
e.g. a small Lexmark with AirPrint switched off). So the printer's answer goes to the very function of
the CUPS library that makes the printer description when a queue is created.

That happens in a process of its own: the answer comes from any device on the network, and a crash in
the library must not take the web interface along.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import tempfile

YES, NO = 0, 3          # exit codes of the process; everything else = could not be found out
TIMEOUT = 10


def can(host: str, port: int, path: str, tls: bool, timeout: float = 5.0) -> bool | None:
    """True / False as CUPS sees it, None if it cannot be asked."""
    from . import ipp
    hostpart = f"[{host}]" if ":" in host else host
    op = ipp.std_operation_attrs(f"{'ipps' if tls else 'ipp'}://{hostpart}:{port}{path}")
    op.append((ipp.TAG_KEYWORD, "requested-attributes", ["all", "media-col-database"]))    # as CUPS asks
    try:
        answer = ipp.network_raw(host, port, path, tls, ipp.OP_GET_PRINTER_ATTRIBUTES, op, timeout)
    except ipp.IppError:
        return None
    return verdict(answer)


def verdict(answer: bytes) -> bool | None:
    try:
        with tempfile.TemporaryDirectory(prefix="sc-everywhere-") as tmp:
            res = subprocess.run([sys.executable, "-I", os.path.abspath(__file__)], input=answer, timeout=TIMEOUT,
                                 capture_output=True, check=False, env={**os.environ, "TMPDIR": tmp})
    except (OSError, subprocess.TimeoutExpired):
        return None
    return {YES: True, NO: False}.get(res.returncode)


def _ask_library(answer: bytes) -> int:
    lib = ctypes.CDLL("libcups.so.2")
    create = lib._ppdCreateFromIPP          # not in the header files, but what cupsd itself calls
    create.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p]
    create.restype = ctypes.c_char_p
    lib.ippNew.restype = ctypes.c_void_p
    lib.ippReadFile.argtypes = [ctypes.c_int, ctypes.c_void_p]
    message = lib.ippNew()
    with tempfile.TemporaryFile() as f:
        f.write(answer)
        f.flush()
        os.lseek(f.fileno(), 0, os.SEEK_SET)
        if lib.ippReadFile(f.fileno(), message) != 3:      # IPP_STATE_DATA: read completely
            return 1
    return YES if create(ctypes.create_string_buffer(1024), 1024, message) else NO


if __name__ == "__main__":
    try:
        code = _ask_library(sys.stdin.buffer.read())
    except (OSError, AttributeError):       # no such library, or a version without this function
        code = 1
    sys.exit(code)
