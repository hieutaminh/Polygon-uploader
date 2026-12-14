"""Polygon Tutor all-in-one: local web UI (Prompt Studio + bank + upload + stress).

Runs a small HTTP server on 127.0.0.1 only and opens the UI in an app window.
Every API call needs the per-run token embedded in the served page.
"""
import csv
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import account
import bank
from polygon_upload import Polygon, load_problem, problem_link, upload, update_scores, watch
from qa import qa

HERE = Path(__file__).resolve().parent
PAGE = HERE / "prompt-studio.html"
TOKEN = secrets.token_urlsafe(24)
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


class Jobs:
    """One background task at a time; the page polls its log."""
    def __init__(self):
        self.lock = threading.Lock()
        self.seq = 0
        self.lines = []
        self.running = False
        self.title = ""
        self.session = None  # (key, secret) entered without saving

    def start(self, title, fn):
        with self.lock:
            if self.running:
                raise ValueError("Đang có tác vụ chạy, chờ xong rồi thử lại.")
            self.running, self.title, self.lines = True, title, []
            self.seq += 1
        def worker():
            try:
                fn(self.log)
                self.log("✓ Hoàn tất.")
            except Exception as exc:  # report every failure to the page
                self.log(f"❌ Lỗi: {exc}")
            finally:
                with self.lock:
                    self.running = False
        threading.Thread(target=worker, daemon=True).start()
        return self.seq

    def log(self, line):
        text = str(line)
        pair = self.pair(silent=True)
        for value in pair or ():
            if value:
                text = text.replace(value, "[hidden]")
        with self.lock:
            self.lines.append(text)

    def pair(self, silent=False):
        if self.session:
            return self.session
        try:
            return account.credentials()
        except Exception:
            if silent:
                return None
            raise

    def api(self):
        pair = self.pair()
        if not pair:
            raise ValueError("Chưa có API key Polygon. Vào tab Tài khoản để nhập.")
        return Polygon(*pair)


JOBS = Jobs()

# Lifetime: the page pings every few seconds; when no page has pinged for a
# while (window closed) and no job is running, the server exits by itself.
LIFE = {"last": time.monotonic(), "seen": False, "bye": 0.0}
IDLE_AFTER = 20     # seconds without any ping
BYE_GRACE = 4       # seconds after the window says goodbye (reload pings again)


def watchdog(server):
    while True:
        time.sleep(2)
        now = time.monotonic()
        if JOBS.running or not LIFE["seen"]:
            if not LIFE["seen"] and now - LIFE["last"] > 120:
                break  # window never opened
            continue
        if LIFE["bye"] and now - LIFE["bye"] > BYE_GRACE and LIFE["bye"] >= LIFE["last"]:
            break
        if now - LIFE["last"] > IDLE_AFTER:
            break
    server.shutdown()


def manifest_file(folder, slug):
    path = Path(folder) / f"{slug}.json"
    path.write_text(bank.manifest(slug), encoding="utf-8")
    return path


def summary(problem):
    plan = problem["score_plan"]
    return {"name": problem["name"], "title": problem["statement"]["name"], "tests": len(plan),
            "samples": sum(1 for t in plan if t.get("testUseInStatements")),
            "points": str(sum(float(t["testPoints"]) for t in plan)),
            "groups": [g["group"] + ":" + g["pointsPolicy"] for g in problem.get("groups", [])],
            "tl": problem["limits"]["timeLimit"], "ml": problem["limits"]["memoryLimit"]}


# ---------- actions ----------

def do_import(body):
    done, errors = [], []
    with tempfile.TemporaryDirectory() as temp:
        for item in body.get("files", []):
            name = Path(str(item.get("name", "bai.json"))).name
            try:
                path = Path(temp) / name
                path.write_text(str(item.get("text", "")), encoding="utf-8")
                slug = bank.put(path)
                done.append(slug)
            except Exception as exc:
                errors.append(f"{name}: {exc}")
    return {"imported": done, "errors": errors}


def do_validate(body):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "check.json"
        path.write_text(str(body.get("text", "")), encoding="utf-8")
        return summary(load_problem(path))


def do_upload(body):
    slugs = [s for s in body.get("slugs", []) if SLUG.fullmatch(str(s))]
    mode = body.get("mode")
    require_ok(slugs, "Chọn ít nhất một bài.")
    if mode == "update":
        require_ok(len(slugs) == 1, "Cập nhật theo ID chỉ cho một bài.")
        pid = int(body.get("pid") or 0)
        require_ok(pid > 0, "Nhập Polygon ID.")
    api = JOBS.api()

    def job(log):
        with tempfile.TemporaryDirectory() as temp:
            if mode == "new":
                from quick import publish_batch
                paths = [manifest_file(temp, s) for s in slugs]
                results = publish_batch(paths, api, log, save_bank=True)
                ready = [(slug, rid) for slug, status, rid in results if rid and status.startswith("READY")]
                fetch_links(api, ready, log)
                log("--- KẾT QUẢ ---")
                links = {r["slug"]: r["link"] for r in bank.rows()}
                for slug, status, rid in results:
                    log(f"{slug} | {status} | ID {rid or '-'} | {links.get(slug) or 'chưa có link'}")
            elif mode == "update":
                problem = load_problem(manifest_file(temp, slugs[0]))
                rid = upload(api, problem, update=pid, build=True, wait=True, log=log,
                             on_target=lambda target: bank.bind(slugs[0], target))
                log(f"Xong {slugs[0]} · Polygon ID {rid}")
                fetch_links(api, [(slugs[0], rid)], log)
            elif mode == "scores":
                for slug in slugs:
                    try:
                        rid = update_scores(api, load_problem(manifest_file(temp, slug)), log=log)
                        bank.bind(slug, rid)
                    except Exception as exc:
                        log(f"❌ {slug}: {exc}")
            elif mode == "grant":
                from polygon_upload import grant_codeforces_all
                grant_codeforces_all(api, log=log)
            else:
                raise ValueError("Chế độ không hợp lệ.")
    titles = {"new": "Upload bài mới", "update": "Cập nhật theo ID", "scores": "Cập nhật điểm", "grant": "Cấp quyền codeforces"}
    return {"job": JOBS.start(titles.get(mode, "?"), job)}


def fetch_links(api, pairs, log):
    """Read and store the Polygon problem URL for each (slug, pid)."""
    for slug, pid in pairs:
        try:
            link = problem_link(api, pid)
            bank.set_link(slug, link)
            log(f"🔗 {slug}: {link}")
        except Exception as exc:
            log(f"⚠ {slug}: chưa lấy được link ({exc})")


def do_links(body):
    rows = {r["slug"]: r for r in bank.rows()}
    force = bool(body.get("force"))
    pairs = [(s, rows[s]["pid"]) for s in body.get("slugs", []) if s in rows and rows[s]["pid"] and (force or not rows[s]["link"])]
    missing = [s for s in body.get("slugs", []) if s in rows and not rows[s]["pid"]]
    if not pairs:
        return {"job": None}
    api = JOBS.api()
    def job(log):
        for s in missing:
            log(f"⚠ {s}: chưa upload nên chưa có link")
        log(f"Đang lấy link cho {len(pairs)} bài (đọc package mới nhất trên Polygon)...")
        fetch_links(api, pairs, log)
    return {"job": JOBS.start("Lấy link Polygon", job)}


LINK_OK = re.compile(r"https://polygon\.codeforces\.com/[A-Za-z0-9]+/[^/\s]+/[^/\s]+")


def do_setlink(body):
    slug, link = str(body.get("slug", "")), str(body.get("link", "")).strip()
    require_ok(not link or LINK_OK.fullmatch(link), "Link phải có dạng https://polygon.codeforces.com/xxxx/tên-chủ/tên-bài")
    bank.set_link(slug, link or None)
    return {"ok": True}


def do_watch(body):
    pid, pkg = int(body.get("pid") or 0), int(body.get("pkg") or 0)
    require_ok(pid > 0 and pkg > 0, "Nhập Problem ID và Package ID.")
    api = JOBS.api()
    return {"job": JOBS.start("Theo dõi package", lambda log: watch(api, pid, pkg, log=log))}


def do_qa(body):
    slug = str(body.get("slug", ""))
    require_ok(SLUG.fullmatch(slug), "Chọn một bài.")
    gen, brute = body.get("generator") or {}, body.get("brute") or {}
    require_ok(gen.get("text"), "Chọn file generator.")
    rounds, size = int(body.get("rounds") or 0), int(body.get("size") or 0)
    save = bool(body.get("save"))
    require_ok(rounds > 0 and size > 0, "Số seed và size phải dương.")
    require_ok(save or brute.get("text"), "Chọn brute để stress, hoặc bật lưu test sinh ra.")

    def source(folder, item, default):
        name = Path(str(item.get("name") or default)).name
        require_ok(name.lower().endswith((".py", ".cpp", ".cc", ".cxx")), f"{name}: chỉ hỗ trợ .py hoặc .cpp")
        path = Path(folder) / name
        path.write_text(item["text"], encoding="utf-8")
        return path

    def job(log):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            src = work / "src"
            src.mkdir()
            g = source(src, gen, "gen.py")
            b = source(src, brute, "brute.py") if brute.get("text") else None
            out = work / f"{slug}-tested.json" if save else None
            log(f"Chạy {rounds} seed, size {size} cho {slug}...")
            stdout = io.StringIO()
            old = sys.stdout
            sys.stdout = stdout
            try:
                qa(manifest_file(work, slug), g, b, rounds, 1, size, out, account.data_dir())
            finally:
                sys.stdout = old
                for line in stdout.getvalue().splitlines():
                    log(line)
            if out:
                bank.put(out)
                log(f"Đã cập nhật bộ test của {slug} trong ngân hàng.")
    return {"job": JOBS.start("Sinh test / Stress", job)}


def do_contest(body):
    url = str(body.get("url", "")).strip()
    require_ok(re.fullmatch(r"https://codeforces\.com/(?:group/[A-Za-z0-9]+/contest|contest|gym)/\d+/?", url),
               "URL contest/mashup/Gym chưa đúng dạng https://codeforces.com/gym/123456")
    rows = {r["slug"]: r for r in bank.rows()}
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Problem slug", "Tên bài", "Polygon ID", "Link Polygon", "Contest"])
    for slug in body.get("slugs", []):
        r = rows.get(slug)
        if r:
            writer.writerow([slug, r["title"], r["pid"] or "", r["link"] or "", url])
    return {"csv": "﻿" + buf.getvalue()}


def require_ok(cond, message):
    if not cond:
        raise ValueError(message)


# ---------- HTTP ----------

class Handler(BaseHTTPRequestHandler):
    server_version = "PolygonTutor"

    def log_message(self, *args):
        pass

    def allowed(self):
        host = self.headers.get("Host", "")
        if host not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
            return False
        origin = self.headers.get("Origin")
        if origin and origin not in (f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"):
            return False
        return True

    def send(self, code, data, kind="application/json; charset=utf-8"):
        raw = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if not self.allowed():
            return self.send(403, {"error": "forbidden"})
        url = urlparse(self.path)
        if url.path == "/hello":
            return self.send(200, {"app": "polygon-tutor"})
        if url.path in ("/", "/index.html"):
            html = PAGE.read_text(encoding="utf-8").replace("__SERVER_TOKEN__", TOKEN)
            return self.send(200, html.encode("utf-8"), "text/html; charset=utf-8")
        if self.headers.get("X-Token") != TOKEN:
            return self.send(403, {"error": "token"})
        q = parse_qs(url.query)
        try:
            if url.path == "/api/state":
                pair = None
                try:
                    pair = JOBS.pair()
                except Exception:
                    pass
                saved = (account.data_dir() / "account.dpapi").exists()
                env = bool(os.getenv("POLYGON_API_KEY"))
                return self.send(200, {"account": bool(pair), "saved": saved, "env": env,
                                       "session": bool(JOBS.session), "dropped": DROPPED})
            if url.path == "/api/bank":
                return self.send(200, {"rows": bank.rows(q.get("q", [""])[0])})
            if url.path == "/api/manifest":
                return self.send(200, {"text": bank.manifest(q["slug"][0])})
            if url.path == "/api/job":
                start = int(q.get("from", ["0"])[0])
                with JOBS.lock:
                    return self.send(200, {"running": JOBS.running, "title": JOBS.title, "seq": JOBS.seq,
                                           "lines": JOBS.lines[start:], "total": len(JOBS.lines)})
        except Exception as exc:
            return self.send(400, {"error": str(exc)})
        self.send(404, {"error": "not found"})

    def do_POST(self):
        if not self.allowed():
            return self.send(403, {"error": "forbidden"})
        url = urlparse(self.path)
        if url.path == "/api/bye" and parse_qs(url.query).get("t", [""])[0] == TOKEN:
            LIFE["bye"] = time.monotonic()
            return self.send(200, {"ok": True})
        if self.headers.get("X-Token") != TOKEN:
            return self.send(403, {"error": "forbidden"})
        if url.path == "/api/ping":
            LIFE["last"], LIFE["seen"] = time.monotonic(), True
            return self.send(200, {"ok": True})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            require_ok(length <= 50 * 1024 * 1024, "Dữ liệu quá lớn.")
            body = json.loads(self.rfile.read(length) or b"{}")
            path = urlparse(self.path).path
            if path == "/api/import":
                return self.send(200, do_import(body))
            if path == "/api/validate":
                return self.send(200, do_validate(body))
            if path == "/api/classify":
                bank.classify(body["slug"], str(body.get("difficulty", "")), str(body.get("lesson", "")))
                return self.send(200, {"ok": True})
            if path == "/api/delete":
                with bank.closing(bank.db()) as conn, conn:
                    conn.execute("DELETE FROM problems WHERE slug=?", (body["slug"],))
                return self.send(200, {"ok": True})
            if path == "/api/upload":
                return self.send(200, do_upload(body))
            if path == "/api/watch":
                return self.send(200, do_watch(body))
            if path == "/api/qa":
                return self.send(200, do_qa(body))
            if path == "/api/links":
                return self.send(200, do_links(body))
            if path == "/api/setlink":
                return self.send(200, do_setlink(body))
            if path == "/api/open":
                target = str(body.get("url", ""))
                require_ok(re.fullmatch(r"https://(codeforces\.com|polygon\.codeforces\.com)/[^\s]*", target), "Chỉ mở link Codeforces/Polygon.")
                webbrowser.open(target)
                return self.send(200, {"ok": True})
            if path == "/api/contest":
                return self.send(200, do_contest(body))
            if path == "/api/account":
                key, secret = str(body.get("key", "")).strip(), str(body.get("secret", "")).strip()
                require_ok(key and secret, "Nhập đủ key và secret.")
                if body.get("save"):
                    account.save(key, secret)
                    JOBS.session = None
                else:
                    JOBS.session = (key, secret)
                return self.send(200, {"ok": True})
            if path == "/api/account/forget":
                JOBS.session = None
                saved = account.data_dir() / "account.dpapi"
                if saved.exists():
                    saved.unlink()
                return self.send(200, {"ok": True})
            if path == "/api/open-polygon":
                webbrowser.open("https://polygon.codeforces.com/")
                return self.send(200, {"ok": True})
        except Exception as exc:
            return self.send(400, {"error": str(exc)})
        self.send(404, {"error": "not found"})


def open_window(url):
    candidates = []
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            candidates += [Path(base) / "Microsoft/Edge/Application/msedge.exe",
                           Path(base) / "Google/Chrome/Application/chrome.exe"]
    for exe in candidates:
        if exe.exists():
            subprocess.Popen([str(exe), f"--app={url}", "--window-size=1440,900"])
            return
    webbrowser.open(url)


DROPPED = []
PORT = 0

class Server(ThreadingHTTPServer):
    # Windows SO_REUSEADDR lets two processes share a port; refuse that.
    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self):
        import socket
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def instance_file():
    return account.data_dir() / "instance.json"


def existing_instance():
    """Return the URL of an already running Polygon Tutor, if any."""
    from urllib.request import urlopen
    try:
        port = int(json.loads(instance_file().read_text(encoding="utf-8"))["port"])
        with urlopen(f"http://127.0.0.1:{port}/hello", timeout=1.5) as r:
            if json.loads(r.read()).get("app") == "polygon-tutor":
                return f"http://127.0.0.1:{port}/"
    except Exception:
        pass
    return None


def alert(text):
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "Polygon Tutor", 0x10)
    except Exception:
        print(text)


if __name__ == "__main__":
    if sys.stdout is None or Path(sys.executable).name.lower() == "pythonw.exe":  # no console
        log_file = open(account.data_dir() / "app.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = log_file
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    for arg in sys.argv[1:]:
        p = Path(arg)
        if p.suffix.lower() == ".json" and p.exists():
            try:
                DROPPED.append(bank.put(p))
            except Exception as exc:
                alert(f"Không nhập được {p.name}: {exc}")
    running = existing_instance()
    if running:
        if "--no-browser" not in sys.argv:
            open_window(running)
        sys.exit(0)
    server = None
    for port in range(8765, 8790):
        try:
            server = Server(("127.0.0.1", port), Handler)
            PORT = port
            break
        except OSError:
            continue
    if not server:
        alert("Không mở được cổng 8765-8789.")
        sys.exit(1)
    url = f"http://127.0.0.1:{PORT}/"
    instance_file().write_text(json.dumps({"port": PORT, "pid": os.getpid()}), encoding="utf-8")
    print(time.strftime("%Y-%m-%d %H:%M:%S"), "Polygon Tutor chạy tại", url)
    if "--no-browser" not in sys.argv:
        open_window(url)
    threading.Thread(target=watchdog, args=(server,), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    try:
        if json.loads(instance_file().read_text(encoding="utf-8")).get("pid") == os.getpid():
            instance_file().unlink()
    except Exception:
        pass
    print(time.strftime("%Y-%m-%d %H:%M:%S"), "Đã tắt.")
