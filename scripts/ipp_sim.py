"""A tiny simulated IPP printer for screenshots and manual tests.

It answers Get-Printer-Attributes with a make and model, a location and supply levels, and accepts
Print-Job (the document is read and thrown away; the job is reported as completed at once).

    python3 scripts/ipp_sim.py 127.0.0.1 8701 "HP Color LaserJet MFP M479" "2nd floor" 80,35,62,18,90

The levels are black, cyan, magenta, yellow (colour printer, four values) or black only (one value),
optionally followed by a waste or drum level. Printer URI: ipp://<host>:<port>/ipp/print
A seventh argument names attributes and document formats to leave out: "application/pdf,media-supported".
SIM_REASONS=<file> lets the printer report the state reasons in that file, e.g. "toner-empty-warning".
Only meant for test machines – it has no authentication and listens on the address given.
"""
from __future__ import annotations

import itertools
import os
import struct
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import ipp  # noqa: E402

COLOURS = [("Black toner", "#000000"), ("Cyan toner", "#00FFFF"), ("Magenta toner", "#FF00FF"),
           ("Yellow toner", "#FFFF00")]
_job_ids = itertools.count(101)
_enc_value = ipp._enc_value


def _enc_value_ext(tag: int, value: object) -> bytes:
    if tag == ipp.TAG_RESOLUTION:  # (x, y) in dots per inch
        return struct.pack(">iib", value[0], value[1], 3)
    return _enc_value(tag, value)


ipp._enc_value = _enc_value_ext  # this process only: the simulator also sends resolutions


def _reasons() -> list[str]:
    """What the printer complains about: the content of the file named in SIM_REASONS, read for every question."""
    path = os.environ.get("SIM_REASONS", "")
    return (Path(path).read_text(encoding="utf-8").split() if path and Path(path).exists() else []) or ["none"]


def printer_attrs(cfg: dict) -> list[tuple[int, str, object]]:
    levels = cfg["levels"]
    colour = len(levels) >= 4
    names, cols = [], []
    for i, _ in enumerate(levels):
        if colour and i < 4:
            n, c = COLOURS[i]
        elif i == 0:
            n, c = COLOURS[0]
        else:
            n, c = ("Drum unit", "none")
        names.append(n)
        cols.append(c)
    types = ["toner" if c != "none" else "opc" for c in cols]
    uri = f"ipp://{cfg['host']}:{cfg['port']}/ipp/print"
    attrs = [
        (ipp.TAG_URI, "printer-uri-supported", uri),
        (ipp.TAG_KEYWORD, "uri-security-supported", "none"),
        (ipp.TAG_KEYWORD, "uri-authentication-supported", "none"),
        (ipp.TAG_NAME, "printer-name", cfg["model"]),
        (ipp.TAG_TEXT, "printer-info", cfg["model"]),
        (ipp.TAG_TEXT, "printer-location", cfg["location"]),
        (ipp.TAG_TEXT, "printer-make-and-model", cfg["model"]),
        (ipp.TAG_ENUM, "printer-state", 3),
        (ipp.TAG_KEYWORD, "printer-state-reasons", _reasons()),
        (ipp.TAG_BOOLEAN, "printer-is-accepting-jobs", True),
        (ipp.TAG_INTEGER, "printer-up-time", max(1, int(time.monotonic()))),
        (ipp.TAG_KEYWORD, "ipp-versions-supported", ["1.1", "2.0"]),
        (ipp.TAG_ENUM, "operations-supported", [0x02, 0x04, 0x08, 0x09, 0x0A, 0x0B]),
        (ipp.TAG_ENUM, "print-quality-supported", [4]),
        (ipp.TAG_ENUM, "print-quality-default", 4),
        (ipp.TAG_CHARSET, "charset-configured", "utf-8"),
        (ipp.TAG_CHARSET, "charset-supported", "utf-8"),
        (ipp.TAG_LANGUAGE, "natural-language-configured", "en"),
        (ipp.TAG_LANGUAGE, "generated-natural-language-supported", "en"),
        (ipp.TAG_MIMETYPE, "document-format-default", "application/octet-stream"),
        (ipp.TAG_MIMETYPE, "document-format-supported",
         ["application/octet-stream", "application/pdf", "application/postscript", "image/pwg-raster"]),
        (ipp.TAG_KEYWORD, "compression-supported", "none"),
        (ipp.TAG_RESOLUTION, "pwg-raster-document-resolution-supported", [(300, 300), (600, 600)]),
        (ipp.TAG_KEYWORD, "pwg-raster-document-type-supported",
         ["black_8", "sgray_8", "srgb_8"] if colour else ["black_8", "sgray_8"]),
        (ipp.TAG_KEYWORD, "pwg-raster-document-sheet-back", "normal"),
        (ipp.TAG_RESOLUTION, "printer-resolution-supported", [(300, 300), (600, 600)]),
        (ipp.TAG_RESOLUTION, "printer-resolution-default", [(600, 600)]),
        (ipp.TAG_BOOLEAN, "color-supported", colour),
        (ipp.TAG_KEYWORD, "sides-supported", ["one-sided", "two-sided-long-edge", "two-sided-short-edge"]),
        (ipp.TAG_KEYWORD, "sides-default", "one-sided"),
        (ipp.TAG_KEYWORD, "print-color-mode-supported", ["monochrome", "color"] if colour else ["monochrome"]),
        (ipp.TAG_KEYWORD, "print-color-mode-default", "color" if colour else "monochrome"),
        (ipp.TAG_KEYWORD, "media-supported", ["iso_a4_210x297mm", "iso_a5_148x210mm", "na_letter_8.5x11in"]),
        (ipp.TAG_KEYWORD, "media-default", "iso_a4_210x297mm"),
        (ipp.TAG_KEYWORD, "media-source-supported", ["auto", "tray-1", "tray-2", "manual"]),
        (ipp.TAG_KEYWORD, "media-type-supported", ["stationery", "cardstock"]),
        (ipp.TAG_NAME, "marker-names", names),
        (ipp.TAG_KEYWORD, "marker-types", types),
        (ipp.TAG_NAME, "marker-colors", cols),
        (ipp.TAG_INTEGER, "marker-levels", levels),
        (ipp.TAG_INTEGER, "marker-low-levels", [10] * len(levels)),
        (ipp.TAG_INTEGER, "marker-high-levels", [100] * len(levels)),
    ]
    # a printer that reports less than CUPS needs, e.g. a small Lexmark with AirPrint switched off
    left_out = cfg.get("without", ())
    return [(tag, name, [v for v in value if v not in left_out] if name == "document-format-supported" else value)
            for tag, name, value in attrs if name not in left_out]


def make_handler(cfg: dict):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # quiet
            pass

        def _body(self) -> bytes:
            if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
                out = bytearray()
                while True:
                    size = int(self.rfile.readline().split(b";")[0].strip() or b"0", 16)
                    if size == 0:
                        while self.rfile.readline() not in (b"\r\n", b"\n", b""):
                            pass
                        return bytes(out)
                    out.extend(self.rfile.read(size))
                    self.rfile.readline()
            return self.rfile.read(int(self.headers.get("Content-Length") or 0))

        def do_GET(self):
            body = f"{cfg['model']} (simulated)\n".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            data = self._body()
            if len(data) < 8:
                self.send_error(400)
                return
            _, _, op, req_id = struct.unpack(">BBHI", data[:8])
            groups: list[tuple[int, list]] = []
            if op == ipp.OP_GET_PRINTER_ATTRIBUTES:
                groups.append((ipp.TAG_PRINTER, printer_attrs(cfg)))
            elif op in (ipp.OP_PRINT_JOB, ipp.OP_GET_JOB_ATTRIBUTES):
                jid = next(_job_ids)
                uri = f"ipp://{cfg['host']}:{cfg['port']}/ipp/print/{jid}"
                groups.append((ipp.TAG_JOB, [(ipp.TAG_URI, "job-uri", uri), (ipp.TAG_INTEGER, "job-id", jid),
                                             (ipp.TAG_ENUM, "job-state", 9),
                                             (ipp.TAG_KEYWORD, "job-state-reasons", "job-completed-successfully")]))
            elif op == ipp.OP_GET_JOBS:
                pass
            resp = ipp.encode_request(0x0000, req_id, [(ipp.TAG_CHARSET, "attributes-charset", "utf-8"),
                                                       (ipp.TAG_LANGUAGE, "attributes-natural-language", "en")],
                                      groups)
            self.send_response(200)
            self.send_header("Content-Type", "application/ipp")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

    return Handler


def main() -> None:
    if len(sys.argv) not in (6, 7):
        sys.exit(__doc__)
    host, port, model, location, levels = sys.argv[1:6]
    cfg = {"host": host, "port": int(port), "model": model, "location": location,
           "without": sys.argv[6].split(",") if len(sys.argv) == 7 else [],
           "levels": [max(0, min(100, int(v))) for v in levels.split(",") if v.strip()]}
    ThreadingHTTPServer((host, int(port)), make_handler(cfg)).serve_forever()


if __name__ == "__main__":
    main()
