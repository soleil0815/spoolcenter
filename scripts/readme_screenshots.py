"""Screenshots for the README (.github/readme/*-en.png / *-de.png) and the manual (app/static/help/img/*.jpg).

Sets up neutral example printers in a running, freshly set-up Spool Center, prints a few example jobs
from several "computers" and photographs the printers, the add dialog, the log and the Windows script
page in English and German (1360 x 820, scale 2). The printers are simulated (scripts/ipp_sim.py),
so no real printer is needed.

Run it on a test machine as root. The simulated printers and "computers" use addresses from the
documentation range 192.0.2.0/24 (CUPS treats every 127.x address as "localhost", so those would not
show host names). Put the addresses on the loopback interface and the names into /etc/hosts – in the
host and, when Spool Center runs in Docker, in the container (e.g. with --add-host):

    for n in 21 22 23 24 31 32 33 34; do ip addr add 192.0.2.$n/32 dev lo; done

    192.0.2.21 hp-m479.example.lan
    192.0.2.22 brother-hl5100.example.lan
    192.0.2.23 kyocera-p3150.example.lan
    192.0.2.24 router.example.lan
    192.0.2.31 pc-0142.example.lan
    192.0.2.32 pc-0157.example.lan
    192.0.2.33 macbook-lena.example.lan
    192.0.2.34 nb-0088.example.lan

The printers listen on port 80, because CUPS of the Spool Center under test holds port 631 on all
addresses. Remove the addresses afterwards with "ip addr del 192.0.2.$n/32 dev lo".

    python3 scripts/readme_screenshots.py --password ADMIN-PASSWORD [--url https://127.0.0.1:8631]
                                          [--cups-port 631]

Needs Playwright with Chromium, Pillow and the HP drivers (hpcups) in the Spool Center under test. Example
printers and templates are removed and created again; use an instance without real printers.
Run it whenever the interface changes visibly, so the GitHub page shows the current program.
"""
from __future__ import annotations

import argparse
import http.client
import socket
import socketserver
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / ".github" / "readme"
MANUAL = ROOT / "app" / "static" / "help" / "img"
sys.path.insert(0, str(ROOT))
from app import ipp  # noqa: E402

SERVER = "printserver.example.lan"   # how the browser reaches Spool Center in the pictures

# (queue, name, location, device host, kind, port, driver, levels, model, shared)
PRINTERS = {
    "en": [
        ("office-2", "Office 2nd floor", "Room 2.14", "hp-m479.example.lan", "ipp", 80, "everywhere",
         "72,41,63,14", "HP Color LaserJet MFP M479", True),
        ("reception", "Reception", "Ground floor", "brother-hl5100.example.lan", "ipp", 80, "everywhere",
         "54", "Brother HL-L5100DN", True),
        ("library", "Library", "Reading room", "kyocera-p3150.example.lan", "ipp", 80, "everywhere",
         "6", "Kyocera ECOSYS P3150dn", True),
        ("workshop", "Workshop", "Building B", "router.example.lan", "socket", 9100, "model",
         "", "HP LaserJet 1320", False),
    ],
    "de": [
        ("buero-2og", "Büro 2. OG", "Raum 2.14", "hp-m479.example.lan", "ipp", 80, "everywhere",
         "72,41,63,14", "HP Color LaserJet MFP M479", True),
        ("empfang", "Empfang", "Erdgeschoss", "brother-hl5100.example.lan", "ipp", 80, "everywhere",
         "54", "Brother HL-L5100DN", True),
        ("bibliothek", "Bibliothek", "Lesesaal", "kyocera-p3150.example.lan", "ipp", 80, "everywhere",
         "6", "Kyocera ECOSYS P3150dn", True),
        ("werkstatt", "Werkstatt", "Gebäude B", "router.example.lan", "socket", 9100, "model",
         "", "HP LaserJet 1320", False),
    ],
}
# (user, computer, printer index, pages)
JOBS = [("mmeyer", "pc-0142.example.lan", 0, 3), ("lwagner", "macbook-lena.example.lan", 0, 1),
        ("tschulz", "pc-0157.example.lan", 1, 2), ("kbecker", "nb-0088.example.lan", 2, 12),
        ("mmeyer", "pc-0142.example.lan", 1, 1), ("lwagner", "macbook-lena.example.lan", 2, 4)]
TEMPLATE = {"en": "Staff printers", "de": "Drucker Mitarbeitende"}


def resolve(name: str) -> str:
    try:
        addr = socket.gethostbyname(name)
    except OSError:
        sys.exit(f"{name} does not resolve – add the example names to /etc/hosts (see the top of this script)")
    try:
        with socket.socket() as s:
            s.bind((addr, 0))
    except OSError:
        sys.exit(f"{addr} ({name}) is not an address of this machine – see the top of this script")
    return addr


def pdf(pages: int) -> bytes:
    """A minimal PDF with numbered, otherwise empty A4 pages."""
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", ""]
    kids = []
    for i in range(pages):
        page_no, content_no = len(objs) + 1, len(objs) + 2
        kids.append(f"{page_no} 0 R")
        stream = f"BT /F1 24 Tf 72 760 Td (Example page {i + 1}) Tj ET"
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {content_no} 0 R "
                    f"/Resources << /Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >> >> >>")
        objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {pages} >>"
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objs, 1):
        offsets.append(len(out))
        out.extend(f"{n} 0 obj\n{body}\nendobj\n".encode())
    xref = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.extend(f"{off:010d} 00000 n \n".encode())
    out.extend(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(out)


class _Sink(socketserver.BaseRequestHandler):
    def handle(self):
        while self.request.recv(65536):
            pass


def start_devices(lang: str) -> tuple[list, list]:
    procs, servers = [], []
    seen = set()
    for spec in PRINTERS[lang]:
        _, _, loc, host, kind, port, _, levels, model, _ = spec
        addr = resolve(host)
        if (addr, port) in seen:
            continue
        seen.add((addr, port))
        if kind == "ipp":
            procs.append(subprocess.Popen([sys.executable, str(ROOT / "scripts" / "ipp_sim.py"), addr, str(port),
                                           model, loc, levels]))
        else:
            socketserver.ThreadingTCPServer.allow_reuse_address = True
            srv = socketserver.ThreadingTCPServer((addr, port), _Sink)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            servers.append(srv)
    time.sleep(1.5)
    return procs, servers


def stop_devices(procs: list, servers: list) -> None:
    for p in procs:
        p.terminate()
        p.wait(10)
    for srv in servers:
        srv.shutdown()
        srv.server_close()


class Api:
    def __init__(self, url: str, password: str):
        import httpx
        # a test instance: its certificate is self-signed
        self.c = httpx.Client(base_url=url, timeout=120, verify=False)
        r = self.c.post("/api/login", json={"username": "admin", "password": password})
        r.raise_for_status()
        self.h = {"X-CSRF-Token": r.json()["csrf"]}

    def __call__(self, method: str, path: str, body=None):
        r = self.c.request(method, path, headers=self.h, json=body)
        if r.status_code >= 400:
            sys.exit(f"{method} {path}: {r.status_code} {r.text[:300]}")
        return r.json()


def reset(api: Api) -> None:
    for p in api("GET", "/api/printers")["printers"]:
        api("DELETE", f"/api/printers/{p['name']}")
    for tp in api("GET", "/api/templates")["templates"]:
        api("DELETE", f"/api/templates/{tp['id']}")


def create(api: Api, lang: str) -> None:
    hp = api("GET", "/api/drivers?q=laserjet%201320")["drivers"]
    hp = [d for d in hp if "hpcups" in d["name"]]
    if not hp:
        sys.exit("hpcups driver for the HP LaserJet 1320 not found")
    for queue, name, loc, host, kind, port, driver, _, model, shared in PRINTERS[lang]:
        api("POST", "/api/printers", {
            "name": queue, "display": name, "location": loc, "host": host, "kind": kind, "port": port,
            "path": "/ipp/print" if kind == "ipp" else "", "tls": False, "driver": driver,
            "ppd": hp[0]["ppd"] if driver == "model" else "", "shared": shared, "model": model, "defaults": {}})


def print_jobs(api: Api, lang: str, cups_port: int) -> None:
    queues = [p[0] for p in PRINTERS[lang]]
    before = len(api("GET", "/api/jobs?which=completed")["jobs"])
    for user, computer, idx, pages in JOBS:
        queue = queues[idx]
        uri = f"ipp://localhost:{cups_port}/printers/{queue}"
        attrs = ipp.std_operation_attrs(uri, user) + [(ipp.TAG_NAME, "job-name", f"Document {pages}"),
                                                      (ipp.TAG_MIMETYPE, "document-format", "application/pdf")]
        body = ipp.encode_request(ipp.OP_PRINT_JOB, 1, attrs) + pdf(pages)
        conn = http.client.HTTPConnection("127.0.0.1", cups_port, timeout=60,
                                          source_address=(resolve(computer), 0))
        conn.request("POST", f"/printers/{queue}", body, {"Content-Type": "application/ipp", "Host": "localhost"})
        res = conn.getresponse()
        data = res.read()
        if res.status != 200 or not ipp.decode_response(data).ok:
            sys.exit(f"print job for {queue} from {computer} failed: HTTP {res.status}")
        time.sleep(1.2)
    for _ in range(60):
        if len(api("GET", "/api/jobs?which=completed")["jobs"]) >= before + len(JOBS):
            return
        time.sleep(1)
    sys.exit("example jobs did not complete")


async def shoot(url: str, password: str, lang: str, browser: str) -> None:
    from playwright.async_api import async_playwright
    port = url.rsplit(":", 1)[-1].strip("/")
    base = f"{url.split('://', 1)[0]}://{SERVER}:{port}"
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path=browser or None,
                                    args=[f"--host-resolver-rules=MAP {SERVER} 127.0.0.1", "--no-sandbox"])
        # a test instance with its self-signed certificate
        ctx = await b.new_context(viewport={"width": 1360, "height": 820}, device_scale_factor=2, ignore_https_errors=True,
                                  locale="de-DE" if lang == "de" else "en-GB", color_scheme="light")
        page = await ctx.new_page()
        await page.goto(base + "/")
        await page.fill("input[autocomplete=username]", "admin")
        await page.fill("input[autocomplete=current-password]", password)
        await page.click("button[type=submit]")
        await page.wait_for_selector(".pcard")
        sel = page.locator("select.langsel")
        if await sel.count():
            await sel.first.select_option(lang)
        await page.wait_for_timeout(1500)
        await page.click("nav button[data-page=printers]")
        await page.wait_for_selector(".pcard .bar")
        await page.wait_for_timeout(800)
        await page.screenshot(path=str(OUT / f"printers-{lang}.png"))

        await page.click(".pagehead .btn.primary")
        await page.fill("dialog input", "hp-m479.example.lan:80")
        await page.click("dialog button[type=submit]")
        await page.wait_for_selector("dialog .found", timeout=60000)
        await page.wait_for_timeout(800)
        await page.screenshot(path=str(OUT / f"add-{lang}.png"))
        await page.keyboard.press("Escape")

        await page.click("nav button[data-page=log]")
        await page.wait_for_selector("table tbody tr")
        await page.wait_for_timeout(1500)
        await page.screenshot(path=str(OUT / f"log-{lang}.png"))

        await page.click("nav button[data-page=deploy]")
        await page.wait_for_selector("#dep-gpo .picktable")
        await page.wait_for_timeout(500)
        await page.screenshot(path=str(OUT / f"gpo-page-{lang}.png"))
        await page.click(".tabs [aria-controls=dep-windows]")
        form = page.locator("#dep-windows")
        boxes = form.locator(".picktable tbody input[type=checkbox]")
        for i in range(3):
            await boxes.nth(i).check()
        await form.locator("select").last.select_option(PRINTERS[lang][0][0])
        title = form.locator("input[type=text]").first
        await title.fill(TEMPLATE[lang])
        await form.locator(".btn.primary").first.click()
        await page.wait_for_selector("pre.code")
        await page.wait_for_timeout(800)
        await page.evaluate("window.scrollTo(0, 0)")     # the picker, not the script below
        await page.wait_for_timeout(300)
        await page.screenshot(path=str(OUT / f"deploy-{lang}.png"))
        await b.close()


def manual_images(lang: str) -> None:
    """The same pictures for the manual: smaller JPEG files, they are part of the image."""
    from PIL import Image
    for name in ("printers", "add", "log", "deploy", "gpo-page"):
        with Image.open(OUT / f"{name}-{lang}.png") as im:
            im.convert("RGB").resize((1600, 965), Image.Resampling.LANCZOS).save(MANUAL / f"{name}-{lang}.jpg", quality=82, optimize=True)


def main() -> None:
    import asyncio
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="https://127.0.0.1:8631")
    ap.add_argument("--password", required=True)
    ap.add_argument("--cups-port", type=int, default=631)
    ap.add_argument("--browser", default="", help="Chromium/Chrome executable instead of Playwright's own")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    api = Api(args.url, args.password)
    for lang in ("en", "de"):
        procs, servers = start_devices(lang)
        try:
            reset(api)
            create(api, lang)
            time.sleep(3)   # supply levels are read in the background
            print_jobs(api, lang, args.cups_port)
            asyncio.run(shoot(args.url, args.password, lang, args.browser))
            manual_images(lang)
            reset(api)
        finally:
            stop_devices(procs, servers)
        print(f"{lang}: done")


if __name__ == "__main__":
    main()
