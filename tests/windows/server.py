"""A print server for the test on Windows: answers like Spool Center's CUPS and writes down every request.

tests/windows/answer.bin is a recorded answer of Spool Center's CUPS to Get-Printer-Attributes. Port 631
speaks http, port 632 https (certificate: crt.pem and key.pem next to this file, made by the workflow).
GET /printers.json is the printer list the Group Policy agent asks for.
"""
import itertools
import json
import re
import ssl
import struct
import sys
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.modules.setdefault("pwd", types.ModuleType("pwd"))   # app.ipp imports it; Windows has none
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
from app import ipp  # noqa: E402

ANSWER = (HERE / "answer.bin").read_bytes()
UUID = re.search(rb"urn:uuid:[0-9a-fA-F-]{36}", ANSWER).group()
LIST = {"format": "spoolcenter-printers", "version": 1, "agent_version": 1, "printers": [
    {"queue": "Lexmark-XC9235", "display": "Printer Room 1", "location": "2nd floor", "generation": 1, "groups": []}]}
MORE = [{"queue": f"Lexmark-XC923{n}", "display": f"Printer Room {n}", "location": "", "generation": 1, "groups": []}
        for n in (6, 7)]
job_ids = itertools.count(1)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def note(self, text):
        print(time.strftime("%H:%M:%S"), self.server.server_port, self.command, self.path, text, flush=True)

    def answer(self, kind, body):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.note("")
        if self.path == "/printers.json":
            more = MORE if (HERE / "more").exists() else []      # run.ps1 creates it
            self.answer("application/json", json.dumps({**LIST, "printers": LIST["printers"] + more}).encode())
        else:
            self.answer("text/html", b"<html>ok</html>")

    def body(self):
        if "chunked" not in (self.headers.get("Transfer-Encoding") or "").lower():
            return self.rfile.read(int(self.headers.get("Content-Length") or 0))
        data = b""
        while size := int(self.rfile.readline().split(b";")[0].strip() or b"0", 16):
            data += self.rfile.read(size)
            self.rfile.readline()
        self.rfile.readline()
        return data

    def do_POST(self):
        data = self.body()
        _, _, op, request_id = struct.unpack(">BBHI", data[:8])
        if op == ipp.OP_GET_PRINTER_ATTRIBUTES:
            self.note("attributes")
            body, last = ANSWER[8:], self.path[-1:].encode()
            if last in b"67":                        # more printers: other name, other UUID
                body = body.replace(b"XC9235", b"XC923" + last).replace(UUID, UUID[:-1] + last)
            # the version of the request, like CUPS: the older internet port of Windows asks with 1.0
            self.answer("application/ipp", data[:2] + ANSWER[2:4] + struct.pack(">I", request_id) + body)
            return
        groups = []
        if op in (0x02, 0x05, 0x06, 0x09):       # Print-Job, Create-Job, Send-Document, Get-Job-Attributes
            if op in (0x02, 0x06):
                kind = next((k for k, mark in (("urf", b"UNIRAST"), ("pwg", b"RaS2"), ("pdf", b"%PDF"),
                                               ("postscript", b"%!PS")) if mark in data[:4000]), "unknown")
                self.note(f"DOCUMENT {len(data)} bytes {kind}")
            job = next(job_ids)
            groups = [(ipp.TAG_JOB, [(ipp.TAG_URI, "job-uri", f"ipp://127.0.0.1:631/jobs/{job}"),
                                     (ipp.TAG_INTEGER, "job-id", job), (ipp.TAG_ENUM, "job-state", 9),
                                     (ipp.TAG_KEYWORD, "job-state-reasons", "job-completed-successfully")])]
        self.answer("application/ipp", ipp.encode_request(0, request_id, [
            (ipp.TAG_CHARSET, "attributes-charset", "utf-8"),
            (ipp.TAG_LANGUAGE, "attributes-natural-language", "en")], groups))


if __name__ == "__main__":
    secure = ThreadingHTTPServer(("0.0.0.0", 632), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(HERE / "crt.pem", HERE / "key.pem")
    secure.socket = context.wrap_socket(secure.socket, server_side=True)
    threading.Thread(target=secure.serve_forever, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 631), Handler).serve_forever()
