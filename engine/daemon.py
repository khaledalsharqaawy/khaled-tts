#!/usr/bin/env python3
"""خادم حاكي: بيحمّل الموديل مرة واحدة ويخدم طلبات التحويل على سوكت محلي.

الفايدة: مفيش تحميل للموديل مع كل جملة، فالزمن الحقيقي يفضل صغير
(RTF أقل من 0.2 بكتير للنص القصير).
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import threading
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import khaled_engine as eng  # noqa: E402


def sock_path() -> str:
    base = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    d = Path(base) / "khaled"
    try:
        d.mkdir(parents=True, exist_ok=True)
        os.chmod(d, 0o700)
    except OSError:
        d = Path("/tmp") / f"khaled-{os.getuid()}"
        d.mkdir(parents=True, exist_ok=True)
    return str(d / "sock")


class Server:
    def __init__(self, idle_timeout: float = 1800.0):
        self.path = sock_path()
        self.idle_timeout = idle_timeout
        self.lock = threading.Lock()          # بيحمي الموديل (تحويل واحد في المرة)
        self.last = time.time()
        self._lockfh = None

    def claim(self) -> bool:
        """خادم واحد بس: قفل على ملف. لو حد تاني ماسكه، نخرج."""
        import fcntl
        lockpath = os.path.join(os.path.dirname(self.path), "lock")
        fh = open(lockpath, "a+")
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        fh.seek(0); fh.truncate(); fh.write(str(os.getpid())); fh.flush()
        self._lockfh = fh
        return True

    def handle(self, req: dict) -> dict:
        cmd = req.get("cmd", "say")
        if cmd == "ping":
            return {"ok": True, "pid": os.getpid(), "barq": eng.barq_available(),
                    "english": eng.english_backend(), "gemini": eng.gemini_available()}
        if cmd == "voices":
            return {"ok": True, "voices": eng.voice_list(), "barq": eng.barq_available(),
                    "english": eng.english_backend(), "gemini": eng.gemini_available()}
        if cmd != "say":
            return {"ok": False, "error": f"أمر غير معروف: {cmd}"}
        text = req.get("text") or ""
        out = req.get("out")
        if not out:
            return {"ok": False, "error": "مفيش مسار للملف الناتج"}
        with self.lock:
            audio = eng.synthesize(
                text,
                voice_id=req.get("voice") or None,
                speed=float(req.get("speed", 1.0)),
                pitch=float(req.get("pitch", 0.0)),
                volume=float(req.get("volume", 1.0)),
                language=req.get("language", "auto"),
                diacritizer=req.get("diacritizer"),
                numbers_lang=req.get("numbers_lang", "ar"),
                voice_en=req.get("voice_en") or None,
            )
            eng.write_wav(out, audio)
            notice = eng.take_notice()
        resp = {"ok": True, "out": out, "dur": round(len(audio) / eng.SR, 3),
                "voices": dict(getattr(eng, "LAST_VOICES", {}) or {})}
        if notice:
            resp["notice"] = notice
        return resp

    def serve(self):
        try:
            os.unlink(self.path)
        except OSError:
            pass
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(self.path)
        os.chmod(self.path, 0o600)
        srv.listen(16)
        srv.settimeout(5.0)
        while True:
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                if time.time() - self.last > self.idle_timeout:
                    break
                continue
            self.last = time.time()
            # كل اتصال في خيط لوحده: «ping» لازم يترد عليه فورًا حتى لو فيه
            # تحويل طويل شغال. من غير كده العميل بيفتكر الخادم واقع ويقوم
            # بيفتح خادم تاني، والخوادم تتكدّس والذاكرة تخلص.
            threading.Thread(target=self._serve_conn, args=(conn,), daemon=True).start()
        try:
            os.unlink(self.path)
        except OSError:
            pass

    def _serve_conn(self, conn) -> None:
        with conn:
            try:
                data = b""
                while not data.endswith(b"\n"):
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                req = json.loads(data.decode("utf-8") or "{}")
                resp = self.handle(req)
            except Exception as exc:  # noqa: BLE001
                resp = {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                        "trace": traceback.format_exc()[-800:]}
            try:
                conn.sendall((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
            except OSError:
                pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--daemon", action="store_true", help="يشتغل في الخلفية")
    ap.add_argument("--idle-timeout", type=float, default=1800.0)
    args = ap.parse_args()
    s = Server(args.idle_timeout)
    if not s.claim():
        sys.exit(0)          # فيه خادم شغال بالفعل
    # تحميل الموديل قبل فتح السوكت عشان أول طلب ميتأخرش
    eng.Sessions.tts()
    eng.Sessions.rawi()
    if args.daemon:
        if os.fork():
            sys.exit(0)
        os.setsid()
    s.serve()


if __name__ == "__main__":
    main()
