#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
محمّل الفيديوهات — سيرفر محلي/سحابي بسيط فوق yt-dlp + ffmpeg.
Standard library only (works with the Windows embeddable Python).
"""
import glob
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, quote, unquote, parse_qs

BASE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(BASE, "static")
BIN = os.path.join(BASE, "bin")
WORK = os.path.join(tempfile.gettempdir(), "video-downloader-jobs")
os.makedirs(WORK, exist_ok=True)

HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8756"))
COOKIES = os.environ.get("COOKIES_FILE") or os.path.join(BASE, "cookies.txt")
MAX_JOBS = int(os.environ.get("MAX_CONCURRENT", "2"))
ACCESS_PIN = os.environ.get("ACCESS_PIN", "").strip()
CONTACT_PHONE = os.environ.get("CONTACT_PHONE", "").strip()
CONTACT_FB = os.environ.get("CONTACT_FB", "").strip()
MAX_FILESIZE = int(float(os.environ.get("MAX_FILESIZE_MB", "300")) * 1024 * 1024)
JOB_TIMEOUT = int(os.environ.get("JOB_TIMEOUT", "600"))
SERVE_GRACE = int(os.environ.get("SERVE_GRACE", "180"))
JOB_TTL = int(os.environ.get("JOB_TTL", "1200"))

IS_WIN = os.name == "nt"

# ---------------------------------------------------------------- tool paths
def _first_existing(paths):
    for p in paths:
        if p and os.path.isfile(p):
            return p
    return None


def find_ytdlp():
    env = os.environ.get("YTDLP_PATH")
    cands = [env, os.path.join(BIN, "yt-dlp.exe"), os.path.join(BIN, "yt-dlp")]
    found = _first_existing(cands)
    if found:
        return [found]
    w = shutil.which("yt-dlp") or shutil.which("yt-dlp.exe")
    if w:
        return [w]
    try:
        import yt_dlp  # noqa: F401
        return [sys.executable, "-m", "yt_dlp"]
    except Exception:
        return None


YTDLP = find_ytdlp()


def find_ffmpeg_dir():
    env = os.environ.get("FFMPEG_DIR")
    if env and os.path.isdir(env):
        return env
    exe = "ffmpeg.exe" if IS_WIN else "ffmpeg"
    if os.path.isfile(os.path.join(BIN, exe)):
        return BIN
    w = shutil.which("ffmpeg")
    if w:
        return os.path.dirname(w)
    return None


FFMPEG_DIR = find_ffmpeg_dir()


PROXY_PORT = 0


def base_args(playlist=False):
    a = ([] if playlist else ["--no-playlist"]) + ["--no-warnings", "--newline", "--no-check-formats",
         "--socket-timeout", "20", "--retries", "5", "--fragment-retries", "10",
         "--concurrent-fragments", "4", "--geo-bypass"]
    if FFMPEG_DIR:
        a += ["--ffmpeg-location", FFMPEG_DIR]
    if os.path.isfile(COOKIES):
        a += ["--cookies", COOKIES]
    if PROXY_PORT:
        a += ["--proxy", "http://127.0.0.1:%d" % PROXY_PORT]
    deno = os.path.join(BIN, "deno.exe" if IS_WIN else "deno")
    if os.path.isfile(deno):
        a += ["--js-runtimes", "deno:" + deno]
    elif shutil.which("deno"):
        a += ["--js-runtimes", "deno"]
    return a


# ---------------------------------------------------------------- helpers
class JobError(Exception):
    pass


def human_size(n):
    if not n:
        return ""
    n = float(n)
    for unit in ["بايت", "ك.ب", "م.ب", "ج.ب"]:
        if n < 1024 or unit == "ج.ب":
            return ("%d %s" % (n, unit)) if unit == "بايت" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return ""


ARABIC_ERRORS = [
    (r"Sign in to confirm you.?re not a bot|not a bot",
     "يوتيوب رفض الطلب من السيرفر ده لأنه بيعتبره بوت. جرّب من نسخة اللابتوب، أو حدّث yt-dlp."),
    (r"Unsupported URL|is not a valid URL",
     "اللينك ده مش مدعوم. تأكد إنه لينك فيديو كامل (مش لينك صفحة رئيسية)."),
    (r"[Pp]rivate video|This video is private",
     "الفيديو خاص، مش متاح للتحميل."),
    (r"Sign in to confirm your age|age.?restricted|age.?gate",
     "الفيديو محتاج تسجيل دخول (محتوى مقيد بالعمر). حط ملف cookies.txt جنب البرنامج."),
    (r"[Ll]ogin required|[Ss]ign in|login_required|cookies",
     "الموقع طالب تسجيل دخول. حط ملف cookies.txt جنب البرنامج وجرب تاني."),
    (r"Video unavailable|This video is not available|has been removed",
     "الفيديو مش متاح (اتشال أو محجوب)."),
    (r"HTTP Error 404|404: Not Found",
     "اللينك غلط أو المحتوى اتحذف (404)."),
    (r"HTTP Error 403|403: Forbidden",
     "الموقع رفض الطلب (403). جرّب تاني أو استخدم cookies.txt."),
    (r"not available in your country|geo.?restrict|blocked in your country",
     "المحتوى محجوب جغرافياً."),
    (r"Requested format is not available",
     "الجودة اللي اخترتها مش متاحة للفيديو ده. جرّب \"أفضل جودة\"."),
    (r"Unable to download webpage|Failed to resolve|getaddrinfo|Connection",
     "مش قادر أوصل للموقع. اتأكد من النت."),
    (r"is live|live event",
     "البث المباشر مش مدعوم."),
    (r"No video formats found|no video format",
     "اللينك ده مش فيه فيديو للتحميل. ممكن يكون بوست صور بس، وده مش مدعوم حالياً."),
    (r"playlist", "ده لينكات قائمة تشغيل. حط لينك فيديو واحد."),
    (r"larger than max-filesize|max-filesize",
     "الفيديو أكبر من الحد المسموح على السيرفر. جرب جودة أقل."),
]


def arabic_error(raw):
    txt = raw or ""
    for pat, msg in ARABIC_ERRORS:
        if re.search(pat, txt):
            return msg
    tail = [l.strip() for l in txt.strip().splitlines() if l.strip()]
    tail = [l for l in tail if not l.startswith("WARNING")]
    detail = tail[-1] if tail else "خطأ غير معروف"
    detail = re.sub(r"^ERROR:\s*", "", detail)
    detail = re.sub(r"\[[a-zA-Z:]+\]\s*[^:]*:\s*", "", detail)
    return "التحميل فشل: " + detail[:220]


BLOCKED_HOSTNAMES = {
    "localhost", "metadata", "metadata.google.internal", "instance-data",
    "metadata.goog", "metadata.azure.com", "169.254.169.254",
}


def ip_blocked(ip):
    """True for anything that is not a plain public internet address."""
    try:
        a = ipaddress.ip_address(str(ip).split("%")[0])
    except Exception:
        return True
    if a.version == 6 and a.ipv4_mapped is not None:
        return ip_blocked(a.ipv4_mapped)
    return bool(a.is_private or a.is_loopback or a.is_link_local or a.is_multicast
                or a.is_reserved or a.is_unspecified)


def host_blocked(host):
    """Resolve the host and refuse it if any address is internal."""
    h = (host or "").strip().strip("[]").lower().rstrip(".")
    if not h:
        return True
    if h in BLOCKED_HOSTNAMES or h.endswith(".local") or h.endswith(".internal") \
            or h.endswith(".localhost") or h.endswith(".home.arpa"):
        return True
    try:
        infos = socket.getaddrinfo(h, None)
    except Exception:
        return True
    if not infos:
        return True
    for info in infos:
        if ip_blocked(info[4][0]):
            return True
    return False


def safe_url(u):
    try:
        p = urlparse(u.strip())
    except Exception:
        return False
    if p.scheme not in ("http", "https"):
        return False
    if not p.hostname:
        return False
    return not host_blocked(p.hostname)


class BlockProxy(threading.Thread):
    """Minimal HTTP proxy that refuses internal targets.

    yt-dlp sends every extractor request and every media fetch through it, so a
    redirect or a media URL that points inside the network is refused too.
    """

    daemon = True

    def __init__(self):
        super().__init__(daemon=True)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(128)
        self.port = self.sock.getsockname()[1]
        self.refused = []

    def run(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except Exception:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    @staticmethod
    def _pipe(src, dst):
        try:
            while True:
                chunk = src.recv(65536)
                if not chunk:
                    break
                dst.sendall(chunk)
        except Exception:
            pass
        finally:
            try:
                dst.shutdown(socket.SHUT_WR)
            except Exception:
                pass

    def _handle(self, conn):
        up = None
        try:
            conn.settimeout(30)
            data = b""
            while b"\r\n\r\n" not in data and len(data) < 65536:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                data += chunk
            if not data:
                return
            first = data.split(b"\r\n\r\n")[0].decode("latin-1").split("\r\n")[0]
            bits = first.split()
            if len(bits) < 2:
                return
            method, target = bits[0].upper(), bits[1]
            if method == "CONNECT":
                host, _, port = target.partition(":")
                port = int(port or 443)
            else:
                u = urlparse(target)
                if u.scheme != "http":
                    return
                host, port = u.hostname, (u.port or 80)
            if not host or host_blocked(host):
                self.refused.append("%s %s" % (method, target))
                if len(self.refused) > 100:
                    del self.refused[:-100]
                try:
                    conn.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                except Exception:
                    pass
                return
            up = socket.create_connection((host, port), timeout=30)
            if method == "CONNECT":
                conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            else:
                up.sendall(data)
            threading.Thread(target=self._pipe, args=(up, conn), daemon=True).start()
            self._pipe(conn, up)
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass
            try:
                if up:
                    up.close()
            except Exception:
                pass


def run_info(url):
    if not YTDLP:
        raise JobError("محرّك التحميل (yt-dlp) مش موجود. شغّل ملف التثبيت تاني.")
    cmd = YTDLP + base_args() + ["-J", url]
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=90, creationflags=(0x08000000 if IS_WIN else 0))
    except subprocess.TimeoutExpired:
        raise JobError("الموقع خد وقت طويل في الرد. جرّب تاني.")
    out = p.stdout.decode("utf-8", "replace").strip()
    err = p.stderr.decode("utf-8", "replace")
    if p.returncode != 0 or not out:
        raise JobError(arabic_error(err))
    try:
        info = json.loads(out.splitlines()[-1])
    except Exception:
        raise JobError("مش قادر أقرأ بيانات الفيديو من الموقع ده.")
    if info.get("_type") == "playlist" and info.get("entries"):
        entries = [e for e in info["entries"] if e]
        if len(entries) > 1:
            return {"_carousel": True, "entries": entries,
                    "title": info.get("title") or "", "count": len(entries)}
        info = entries[0] if entries else {}
    return info


def _dim(f):
    """smaller side of the frame, so a 1080x1920 phone video reads as 1080p"""
    h = f.get("height") or 0
    w = f.get("width") or 0
    if h and w:
        return min(int(h), int(w))
    return int(h)


def build_options(info):
    formats = info.get("formats") or []
    vids = [f for f in formats if f.get("vcodec") not in (None, "none") and f.get("height")]
    auds = [f for f in formats if f.get("acodec") not in (None, "none")]
    audio_only = [f for f in auds if f.get("vcodec") in (None, "none")]
    best_audio = 0
    for f in audio_only:
        s = f.get("filesize") or f.get("filesize_approx") or 0
        if s > best_audio:
            best_audio = s
    per_height = {}
    for f in vids:
        h = _dim(f)
        if h < 120:
            continue
        s = f.get("filesize") or f.get("filesize_approx") or 0
        tbr = f.get("tbr") or 0
        cur = per_height.get(h)
        if cur is None or tbr > cur[0]:
            per_height[h] = (tbr, s)
    heights = sorted(per_height.keys(), reverse=True)
    opts = []
    if heights:
        opts.append({"key": "best", "label": "أفضل جودة", "height": heights[0],
                     "size": "", "note": ""})
        for h in heights[:8]:
            s = per_height[h][1]
            total = (s + best_audio) if s and best_audio and not _has_muxed(vids, h) else s
            opts.append({"key": "h%d" % h, "label": "%dp" % h, "height": h,
                         "size": human_size(total) if total else "", "note": ""})
    else:
        opts.append({"key": "best", "label": "أفضل جودة", "height": 0, "size": "", "note": ""})
    opts.append({"key": "mp3", "label": "صوت MP3", "height": 0, "size": "", "note": ""})
    opts.append({"key": "m4a", "label": "صوت M4A", "height": 0, "size": "", "note": ""})
    return opts


def _has_muxed(vids, h):
    for f in vids:
        if _dim(f) == h and f.get("acodec") not in (None, "none"):
            return True
    return False


def selector_for(key):
    # progressive (single file) first: no ffmpeg merge, much lighter on the server
    if key == "best":
        return "b/bv*+ba", False
    if key == "mp3":
        return "ba/b", "mp3"
    if key == "m4a":
        return "ba/b", "m4a"
    m = re.match(r"^h(\d+)$", key or "")
    if m:
        h = m.group(1)
        return ("bv*[height<=?%s]+ba/b[height<=?%s]/b" % (h, h)), False
    return "b/bv*+ba", False


def _esc(t):
    return (t or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def contact_html():
    """Two contact lines built from env vars. Empty when nothing is configured."""
    lines = []
    if CONTACT_PHONE:
        wa = re.sub(r"\D", "", CONTACT_PHONE)
        if wa.startswith("00"):
            wa = wa[2:]
        lines.append(
            '<div class="cline"><span class="lbl">واتساب</span>'
            '<a href="https://wa.me/%s" dir="ltr" target="_blank" rel="noopener noreferrer">%s</a></div>'
            % (_esc(wa), _esc(CONTACT_PHONE)))
    if CONTACT_FB:
        u = CONTACT_FB if re.match(r"^https?://", CONTACT_FB) else "https://" + CONTACT_FB
        lines.append(
            '<div class="cline"><a href="%s" target="_blank" rel="noopener noreferrer">فيسبوك</a></div>'
            % _esc(u))
    if not lines:
        return ""
    return '<div class="contact">' + "".join(lines) + "</div>"


# ---------------------------------------------------------------- jobs
JOBS = {}
JOBS_LOCK = threading.Lock()


def new_job(url, key, title):
    jid = uuid.uuid4().hex[:12]
    d = os.path.join(WORK, jid)
    os.makedirs(d, exist_ok=True)
    sel, audio_fmt = selector_for(key)
    job = {"id": jid, "url": url, "key": key, "dir": d, "status": "queued",
           "carousel": (key == "carousel"), "files": [],
           "percent": 0.0, "speed": "", "eta": "", "stage": 1,
           "stages": 2 if "+" in sel else 1, "title": title, "filename": "",
           "path": "", "size": 0, "error": "", "log": [], "created": time.time(),
           "proc": None}
    with JOBS_LOCK:
        JOBS[jid] = job
    return job


def _upd(job, **kw):
    with JOBS_LOCK:
        job.update(kw)


def _log(job, line):
    with JOBS_LOCK:
        job["log"].append(line)
        if len(job["log"]) > 200:
            del job["log"][:-200]


PROG = re.compile(r"\[download\]\s+(\d+(?:\.\d+)?)%\s+of\s+~?\s*([\d.]+\s*\w+)(?:\s+at\s+([^\s]+))?(?:\s+ETA\s+([\d:]+))?")


def _run_carousel(job, cmd):
    _upd(job, status="running")
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             creationflags=(0x08000000 if IS_WIN else 0))
    except Exception as e:
        _upd(job, status="error", error="مش قادر أشغّل محرّك التحميل: %s" % e)
        return
    _upd(job, proc=p)
    tail = []
    n_done = 0
    for raw in p.stdout:
        line = raw.decode("utf-8", "replace").rstrip()
        if not line:
            continue
        tail.append(line)
        if len(tail) > 40:
            del tail[0]
        _log(job, line)
        if "[download] Destination:" in line or "has already been downloaded" in line:
            n_done += 1
            _upd(job, percent=min(95.0, 10.0 + n_done * 12.0))
    p.wait()
    files = [f for f in glob.glob(os.path.join(job["dir"], "*"))
             if os.path.isfile(f) and not f.endswith((".part", ".ytdl", ".temp"))]
    files.sort(key=lambda f: os.path.basename(f))
    if not files:
        _upd(job, status="error", error=arabic_error("\n".join(tail)))
        return
    _upd(job, status="done", percent=100.0, speed="", eta="", files=files,
         path=files[0], filename=os.path.basename(files[0]),
         size=sum(os.path.getsize(f) for f in files))


def worker(job):
    url = job["url"]
    sel, audio_fmt = selector_for(job["key"])
    outtmpl = os.path.join(job["dir"], "%(title).90B [%(id)s].%(ext)s")
    if job.get("carousel"):
        outtmpl = os.path.join(job["dir"], "%(playlist_index)02d-%(id)s.%(ext)s")
        cmd = YTDLP + base_args(playlist=True) + ["-o", outtmpl, "--progress", "--ignore-errors",
                                                  "--max-filesize", str(MAX_FILESIZE)]
        cmd.append(url)
        return _run_carousel(job, cmd)
    cmd = YTDLP + base_args() + ["-f", sel, "-o", outtmpl, "--progress",
                                 "--max-filesize", str(MAX_FILESIZE)]
    if audio_fmt:
        cmd += ["-x", "--audio-format", audio_fmt, "--audio-quality", "0"]
    else:
        cmd += ["--merge-output-format", "mp4"]
    cmd.append(url)
    _upd(job, status="running")
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             creationflags=(0x08000000 if IS_WIN else 0))
    except Exception as e:
        _upd(job, status="error", error="مش قادر أشغّل محرّك التحميل: %s" % e)
        return
    _upd(job, proc=p)
    stage = 1
    dl_count = 0
    tail = []

    def _kill():
        if job["status"] in ("running", "merging", "queued"):
            _upd(job, status="error",
                 error="التحميل خد وقت أطول من المسموح (%d ثانية). جرب جودة أقل أو موقع تاني." % JOB_TIMEOUT)
            try:
                p.kill()
            except Exception:
                pass

    watchdog = threading.Timer(JOB_TIMEOUT, _kill)
    watchdog.daemon = True
    watchdog.start()
    for raw in p.stdout:
        line = raw.decode("utf-8", "replace").rstrip()
        if not line:
            continue
        tail.append(line)
        if len(tail) > 40:
            del tail[0]
        _log(job, line)
        if line.startswith("[download] Destination:"):
            dl_count += 1
        m = PROG.search(line)
        if m:
            pct = float(m.group(1))
            overall = (50.0 + pct / 2.0) if dl_count >= 2 else pct
            _upd(job, percent=round(min(overall, 99.0), 1),
                 speed=(m.group(3) or ""), eta=(m.group(4) or ""))
        elif "[Merger]" in line or "[ExtractAudio]" in line or "[FixupM3u8]" in line:
            _upd(job, percent=99.0, speed="", eta="", status="merging")
    p.wait()
    watchdog.cancel()
    if p.returncode != 0:
        if job["status"] == "canceled":
            return
        _upd(job, status="error", error=arabic_error("\n".join(tail)))
        return
    files = [f for f in glob.glob(os.path.join(job["dir"], "*"))
             if os.path.isfile(f) and not f.endswith(".part")
             and not f.endswith(".ytdl") and not f.endswith(".temp")]
    if not files:
        _upd(job, status="error", error="التحميل خلص بس مفيش ملف اتكوّن. جرّب جودة تانية.")
        return
    files.sort(key=lambda f: os.path.getsize(f), reverse=True)
    best = files[0]
    _upd(job, status="done", percent=100.0, speed="", eta="", files=files,
         path=best, filename=os.path.basename(best), size=os.path.getsize(best))


_pending = []
_active = 0
_cond = threading.Condition()


def job_position(jid):
    with _cond:
        for i, j in enumerate(_pending):
            if j["id"] == jid:
                return i + 1
    return 0


def enqueue(job):
    with _cond:
        _pending.append(job)
        _cond.notify()


def _run_one(job):
    global _active
    try:
        worker(job)
    except Exception as e:
        _upd(job, status="error", error="خطأ داخلي: %s" % e)
    finally:
        with _cond:
            _active -= 1
            _cond.notify()


def dispatcher():
    global _active
    while True:
        with _cond:
            while not _pending or _active >= MAX_JOBS:
                _cond.wait()
            job = _pending.pop(0)
            _active += 1
        threading.Thread(target=_run_one, args=(job,), daemon=True).start()


def reap():
    while True:
        time.sleep(60)
        now = time.time()
        with JOBS_LOCK:
            dead = [k for k, j in JOBS.items()
                    if now - j["created"] > JOB_TTL
                    or (j["status"] in ("error", "canceled") and now - j["created"] > 300)]
            for k in dead:
                j = JOBS.pop(k, None)
                if j:
                    try:
                        shutil.rmtree(j["dir"], ignore_errors=True)
                    except Exception:
                        pass


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "VideoDownloader/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    # ---------- responses
    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except Exception:
            n = 0
        if n <= 0 or n > 20000:
            return {}
        raw = self.rfile.read(n)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    def _pin_ok(self):
        if not ACCESS_PIN:
            return True
        got = self.headers.get("X-Pin") or ""
        if not got:
            got = parse_qs(urlparse(self.path).query).get("pin", [""])[0]
        return got == ACCESS_PIN

    # ---------- routes
    def do_GET(self):
        path = urlparse(self.path).path
        if path.startswith("/api/") and path != "/api/health" and not self._pin_ok():
            return self._json(401, {"ok": False, "need_pin": True, "error": "محتاج كود الدخول."})
        if path in ("/", "/index.html"):
            return self._index()
        if path == "/api/health":
            return self._json(200, {"ok": True, "engine": bool(YTDLP), "ffmpeg": bool(FFMPEG_DIR),
                                    "pin": bool(ACCESS_PIN)})
        if path.startswith("/static/"):
            name = os.path.basename(path[len("/static/"):])
            ctype = "application/octet-stream"
            if name.endswith(".css"):
                ctype = "text/css"
            elif name.endswith(".js"):
                ctype = "application/javascript"
            elif name.endswith(".webmanifest"):
                ctype = "application/manifest+json; charset=utf-8"
            elif name.endswith(".png"):
                ctype = "image/png"
            return self._file(os.path.join(STATIC, name), ctype)
        if path == "/favicon.ico":
            return self._send(204, b"", "image/x-icon")
        m = re.match(r"^/api/job/([0-9a-f]{6,})/file$", path)
        if m:
            return self._serve_file(m.group(1))
        m = re.match(r"^/api/job/([0-9a-f]{6,})$", path)
        if m:
            return self._job_state(m.group(1))
        return self._json(404, {"ok": False, "error": "مش موجود"})

    def do_HEAD(self):
        path = urlparse(self.path).path
        m = re.match(r"^/api/job/([0-9a-f]{6,})/file$", path)
        if m and not self._pin_ok():
            self.send_response(401)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if m and self._pin_ok():
            with JOBS_LOCK:
                job = JOBS.get(m.group(1))
            if job and job["status"] == "done" and os.path.isfile(job["path"]):
                size = os.path.getsize(job["path"])
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(size))
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()
                return
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        path = urlparse(self.path).path
        if path.startswith("/api/") and not self._pin_ok():
            return self._json(401, {"ok": False, "need_pin": True, "error": "محتاج كود الدخول."})
        data = self._body()
        if path == "/api/pincheck":
            return self._json(200, {"ok": True})
        if path == "/api/info":
            return self._info(data)
        if path == "/api/download":
            return self._download(data)
        m = re.match(r"^/api/job/([0-9a-f]{6,})/cancel$", path)
        if m:
            return self._cancel(m.group(1))
        return self._json(404, {"ok": False, "error": "مش موجود"})

    # ---------- handlers
    def _index(self):
        try:
            with open(os.path.join(STATIC, "index.html"), "rb") as f:
                html = f.read().decode("utf-8")
        except Exception:
            return self._send(404, "not found", "text/plain; charset=utf-8")
        html = html.replace("<!--CONTACT-->", contact_html())
        self._send(200, html, "text/html; charset=utf-8")

    def _file(self, p, ctype):
        if not os.path.isfile(p):
            return self._send(404, "not found", "text/plain; charset=utf-8")
        with open(p, "rb") as f:
            data = f.read()
        self._send(200, data, ctype)

    def _info(self, data):
        url = (data.get("url") or "").strip()
        if not url:
            return self._json(400, {"ok": False, "error": "حط لينك الأول."})
        if not safe_url(url):
            return self._json(400, {"ok": False, "error": "ده مش لينك صحيح. لازم يبدأ بـ http أو https."})
        try:
            info = run_info(url)
        except JobError as e:
            return self._json(200, {"ok": False, "error": str(e)})
        if info.get("_carousel"):
            first = info["entries"][0]
            return self._json(200, {
                "ok": True,
                "url": url,
                "carousel": True,
                "count": info["count"],
                "title": info.get("title") or first.get("title") or "كاروسيل صور",
                "thumbnail": first.get("thumbnail") or "",
                "duration": "",
                "uploader": first.get("uploader") or first.get("channel") or "",
                "site": (first.get("extractor_key") or "Instagram"),
                "options": [{"key": "carousel", "label": "كل الصور (%d)" % info["count"],
                             "height": 0, "size": "", "note": ""}],
            })
        dur = info.get("duration") or 0
        mins, secs = divmod(int(dur or 0), 60)
        opts = build_options(info)
        return self._json(200, {
            "ok": True,
            "url": info.get("webpage_url") or url,
            "title": info.get("title") or info.get("description") or "فيديو",
            "thumbnail": info.get("thumbnail") or "",
            "duration": ("%d:%02d" % (mins, secs)) if dur else "",
            "uploader": info.get("uploader") or info.get("channel") or "",
            "site": (info.get("extractor_key") or info.get("extractor") or "").replace("Generic", "موقع"),
            "options": opts,
        })

    def _download(self, data):
        url = (data.get("url") or "").strip()
        key = (data.get("quality") or "best").strip()
        title = (data.get("title") or "").strip()
        if not safe_url(url):
            return self._json(400, {"ok": False, "error": "لينك غير صحيح."})
        with JOBS_LOCK:
            waiting = len([j for j in JOBS.values() if j["status"] in ("queued", "running", "merging")])
        if waiting >= MAX_JOBS * 12:
            return self._json(429, {"ok": False,
                                    "error": "الطابور مليان دلوقتي. جرب تاني بعد شوية."})
        job = new_job(url, key, title)
        enqueue(job)
        return self._json(200, {"ok": True, "job": job["id"],
                                "position": job_position(job["id"])})

    def _job_state(self, jid):
        with JOBS_LOCK:
            job = JOBS.get(jid)
            if not job:
                return self._json(404, {"ok": False, "error": "التحميل مش موجود (خلص أو اتلغى)."})
            return self._json(200, {
                "ok": True, "id": jid, "status": job["status"],
                "position": job_position(jid),
                "percent": job["percent"], "speed": job["speed"], "eta": job["eta"],
                "filename": job["filename"], "size": human_size(job["size"]),
                "bytes": job["size"],
                "count": len(job.get("files") or []),
                "files": [{"i": i, "name": os.path.basename(f), "size": human_size(os.path.getsize(f))}
                          for i, f in enumerate((job.get("files") or [])[:30])],
                "error": job["error"], "title": job["title"],
            })

    def _cancel(self, jid):
        with JOBS_LOCK:
            job = JOBS.get(jid)
        if not job:
            return self._json(404, {"ok": False, "error": "مش موجود"})
        p = job.get("proc")
        job["status"] = "canceled"
        if p:
            try:
                p.kill()
            except Exception:
                pass
        shutil.rmtree(job["dir"], ignore_errors=True)
        return self._json(200, {"ok": True})

    def _serve_file(self, jid):
        with JOBS_LOCK:
            job = JOBS.get(jid)
        if not job or job["status"] != "done" or not os.path.isfile(job["path"]):
            return self._json(404, {"ok": False, "error": "الملف مش جاهز."})
        files = job.get("files") or ([job["path"]] if job.get("path") else [])
        try:
            idx = int(parse_qs(urlparse(self.path).query).get("i", ["0"])[0])
        except Exception:
            idx = 0
        if idx < 0 or idx >= len(files):
            return self._json(404, {"ok": False, "error": "الملف مش موجود."})
        p = files[idx]
        size = os.path.getsize(p)
        name = os.path.basename(p)
        ext = os.path.splitext(name)[1] or ".mp4"
        ascii_name = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.splitext(name)[0]).strip("_")[:60]
        ascii_name = (ascii_name or "video") + ext

        # iOS needs "inline" to play the preview in the page, and Range requests to play/seek.
        inline = parse_qs(urlparse(self.path).query).get("dl", ["0"])[0] != "1"
        disp_type = "inline" if inline else "attachment"
        disp = '%s; filename="%s"; filename*=UTF-8\'\'%s' % (disp_type, ascii_name, quote(name))

        ctype = "video/mp4"
        if ext.lower() == ".mp3":
            ctype = "audio/mpeg"
        elif ext.lower() in (".m4a", ".aac"):
            ctype = "audio/mp4"
        elif ext.lower() == ".webm":
            ctype = "video/webm"

        start, end, partial = 0, size - 1, False
        rng = self.headers.get("Range") or ""
        if rng.startswith("bytes="):
            try:
                spec = rng.split("=", 1)[1].split(",")[0].strip()
                a, _, b = spec.partition("-")
                if a:
                    start = int(a)
                if b:
                    end = min(int(b), size - 1)
                elif not a:
                    start = 0
                if not a and b:
                    start = max(0, size - int(b))
                if 0 <= start <= end < size:
                    partial = True
                else:
                    start, end, partial = 0, size - 1, False
            except Exception:
                start, end, partial = 0, size - 1, False
        length = end - start + 1

        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Content-Disposition", disp)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "private, max-age=600")
        if partial:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            with open(p, "rb") as f:
                f.seek(start)
                left = length
                while left > 0:
                    chunk = f.read(min(256 * 1024, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except Exception:
            pass


def lan_ip():
    try:
        s = __import__("socket").socket(__import__("socket").AF_INET, __import__("socket").SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return ""


def main():
    if not YTDLP:
        print("!! yt-dlp مش موجود. شغّل setup مرة واحدة.")
    global PROXY_PORT
    proxy = BlockProxy()
    proxy.start()
    PROXY_PORT = proxy.port
    threading.Thread(target=reap, daemon=True).start()
    threading.Thread(target=dispatcher, daemon=True).start()
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    srv.daemon_threads = True
    print("=" * 46)
    print("  محمّل الفيديوهات شغال")
    print("  على الجهاز :  http://127.0.0.1:%d" % PORT)
    ip = lan_ip()
    if ip:
        print("  من الموبايل :  http://%s:%d" % (ip, PORT))
    print("  محرّك yt-dlp: %s" % ("تمام" if YTDLP else "ناقص"))
    print("  ffmpeg     : %s" % ("تمام" if FFMPEG_DIR else "ناقص"))
    print("=" * 46)
    print("  سيب الشاشة دي مفتوحة. عشان تقفل: اقفل الشاشة.")
    if not os.environ.get("NO_BROWSER"):
        def _open():
            time.sleep(1.2)
            try:
                import webbrowser
                webbrowser.open("http://127.0.0.1:%d" % PORT)
            except Exception:
                pass
        threading.Thread(target=_open, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
