"""Starts the web interface on WEB_PORT – with HTTPS on the same port.

    python3 -m app.serve

HTTPS (WEB_HTTPS=true, the default): the port speaks TLS with the certificate from data/app/tls (a
self-signed one until an own one is stored in the web interface). Someone who opens the address
with http:// on the same port gets a redirect to https:// – the first byte of a connection tells
the two apart (a TLS connection starts with a handshake record, 0x16).

WEB_HTTPS=false: plain HTTP as before, e.g. behind a reverse proxy that does TLS itself.

uvicorn runs the application; only accepting connections is done here (uvicorn's own startup cannot
serve TLS and a redirect on one port). Pinned uvicorn version: see requirements.txt.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import re
import socket
import ssl
import sys
from typing import Any

import uvicorn
from uvicorn.server import STARTUP_FAILURE, Server

from . import applog, config, tls

log = logging.getLogger("spoolcenter")
PEEK_TIMEOUT = 15          # seconds a new connection may stay silent
MAX_PENDING = 256          # connections still waiting for their first byte
# Health checks of Spool Center before 0.7.0 ask http://127.0.0.1:PORT/healthz without TLS and follow
# the redirect into a certificate error. Docker keeps that command in containers that are updated by
# recreating them with their old settings (Watchtower, Dockhand …), so they would stay "unhealthy".
# Such a request from this machine itself is therefore answered over plain HTTP; everything else
# without TLS is still redirected.
_PLAIN_HEALTH = re.compile(rb"(?:GET|HEAD) /healthz(?:[ ?])")
# The printer list for the Group Policy agent (read-only, no sign-in, see app/main.py) – from anywhere:
# the computers often cannot check the server's certificate (self-signed). The application answers
# nothing else on such a plain connection.
_PLAIN_PUBLIC = re.compile(rb"(?:GET|HEAD) /deploy/printers\.json(?:[ ?])")


class _Listener:
    """What uvicorn's shutdown expects of a server: close() and wait_closed()."""

    def __init__(self, sock: socket.socket, task: asyncio.Task[None]):
        self.sock, self.task = sock, task

    def close(self) -> None:
        self.task.cancel()
        self.sock.close()

    async def wait_closed(self) -> None:
        try:
            await self.task
        except (asyncio.CancelledError, OSError):
            pass


class _Redirect(asyncio.Protocol):
    """Answers a plain HTTP request on the HTTPS port with a redirect to https://."""

    def __init__(self, port: int):
        self.port = port
        self.buf = b""
        self.transport: asyncio.Transport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def data_received(self, data: bytes) -> None:
        self.buf += data
        if b"\r\n\r\n" not in self.buf and len(self.buf) < 8192:
            return
        assert self.transport is not None
        head = self.buf.split(b"\r\n\r\n", 1)[0].decode("latin-1")
        lines = head.split("\r\n")
        parts = lines[0].split(" ")
        path = parts[1] if len(parts) == 3 and parts[1].startswith("/") else "/"
        if not re.fullmatch(r"/[\x21-\x7e]*", path):
            path = "/"
        host = ""
        for line in lines[1:]:
            if line.lower().startswith("host:"):
                host = line[5:].strip()
        if not re.fullmatch(r"(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]{1,253})(:\d{1,5})?", host):
            local = self.transport.get_extra_info("sockname") or ("localhost", self.port)
            host = f"{local[0]}:{self.port}"
        body = b""
        self.transport.write(
            b"HTTP/1.1 301 Moved Permanently\r\n"
            + f"Location: https://{host}{path}\r\n".encode("latin-1")
            + b"Content-Length: 0\r\nConnection: close\r\nCache-Control: no-store\r\n\r\n" + body)
        self.transport.close()


def _plain_health_check(conn: socket.socket) -> bool:
    """A plain HTTP request for /healthz from this machine itself (see _PLAIN_HEALTH), or for the
    printer list of the Group Policy agent from anywhere (_PLAIN_PUBLIC)."""
    try:
        head = conn.recv(40, socket.MSG_PEEK)
        if _PLAIN_PUBLIC.match(head):
            return True
        peer = ipaddress.ip_address(conn.getpeername()[0])
        if isinstance(peer, ipaddress.IPv6Address) and peer.ipv4_mapped:
            peer = peer.ipv4_mapped
        if not peer.is_loopback:
            return False
        return _PLAIN_HEALTH.match(head) is not None
    except (OSError, ValueError):
        return False


class SpoolServer(Server):
    def __init__(self, cfg: uvicorn.Config, certs: tls.Certificates | None):
        super().__init__(cfg)
        self.certs = certs
        self._pending = 0

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await self.lifespan.startup()
        if self.lifespan.should_exit:
            sys.exit(STARTUP_FAILURE)
        cfg = self.config

        def create_protocol(_loop: asyncio.AbstractEventLoop | None = None) -> asyncio.Protocol:
            return cfg.http_protocol_class(  # type: ignore[call-arg]
                config=cfg, server_state=self.server_state, app_state=self.lifespan.state, _loop=_loop)

        try:
            sock = socket.create_server((cfg.host, cfg.port), backlog=cfg.backlog, reuse_port=False)
        except OSError as exc:
            log.error("Web interface: cannot listen on port %s: %s", cfg.port, exc)
            await self.lifespan.shutdown()
            sys.exit(STARTUP_FAILURE)
        sock.setblocking(False)
        task = asyncio.get_running_loop().create_task(self._accept(sock, create_protocol))
        self.servers = [_Listener(sock, task)]  # type: ignore[list-item]
        self.started = True

    async def _accept(self, sock: socket.socket, create_protocol: Any) -> None:
        loop = asyncio.get_running_loop()
        tasks: set[asyncio.Task[None]] = set()
        while True:
            conn, _ = await loop.sock_accept(sock)
            if self._pending >= MAX_PENDING:
                conn.close()
                continue
            t = loop.create_task(self._handle(conn, create_protocol))
            tasks.add(t)
            t.add_done_callback(tasks.discard)

    async def _handle(self, conn: socket.socket, create_protocol: Any) -> None:
        loop = asyncio.get_running_loop()
        conn.setblocking(False)
        if self.certs is None or self.certs.context is None:
            await loop.connect_accepted_socket(create_protocol, conn)
            return
        self._pending += 1
        try:
            first = await self._peek(loop, conn)
        finally:
            self._pending -= 1
        try:
            if first == b"\x16":
                # the current context: storing a certificate replaces it (app/tls.py)
                await loop.connect_accepted_socket(create_protocol, conn, ssl=self.certs.context,
                                                   ssl_handshake_timeout=PEEK_TIMEOUT)
            elif first and _plain_health_check(conn):
                await loop.connect_accepted_socket(create_protocol, conn)
            elif first:
                await loop.connect_accepted_socket(lambda: _Redirect(self.config.port), conn)
            else:
                conn.close()
        except (OSError, ssl.SSLError, asyncio.TimeoutError, ConnectionError):
            conn.close()

    @staticmethod
    async def _peek(loop: asyncio.AbstractEventLoop, conn: socket.socket) -> bytes:
        fd = conn.fileno()
        ready = loop.create_future()
        loop.add_reader(fd, lambda: ready.done() or ready.set_result(None))
        try:
            await asyncio.wait_for(ready, PEEK_TIMEOUT)
            return conn.recv(1, socket.MSG_PEEK)
        except (asyncio.TimeoutError, OSError):
            return b""
        finally:
            loop.remove_reader(fd)


def main() -> None:
    cfg = config.load()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    applog.setup(cfg.data_dir)
    certs = None
    if cfg.web_https:
        certs = tls.CERTS = tls.Certificates(os.path.join(cfg.data_dir, "tls"))
        certs.ensure()
        certs.make_context()
    ucfg = uvicorn.Config("app.main:app", host="0.0.0.0", port=cfg.web_port, server_header=False,
                          log_level="warning")
    applog.setup(cfg.data_dir)   # again after uvicorn.Config: it replaces the handlers of its loggers
    SpoolServer(ucfg, certs).run()


if __name__ == "__main__":
    main()
