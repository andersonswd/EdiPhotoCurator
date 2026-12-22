"""0.13.4: duplicata entre discos, cancelamento da IA e proxy.  python -m tests.test_confiabilidade_0134"""
import errno
import json
import os
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from tests._helpers import isolate_appdata

isolate_appdata()

from PIL import Image                                  # noqa: E402
from PySide6.QtCore import QCoreApplication            # noqa: E402

from app import organizer                              # noqa: E402
from app.vlm_client import VlmTriageWorker, evaluate_with_vlm   # noqa: E402


def cross_disk(fail_on):
    """Move 'entre discos' em que apagar os caminhos de `fail_on` falha. -> (src, dst, erro)"""
    root = Path(tempfile.mkdtemp())
    src, dst = root / "a.ARW", root / "destino" / "a.ARW"
    src.write_bytes(b"raw")
    real_rename, real_remove = os.rename, os.remove

    def rename(*_a):
        raise OSError(errno.EXDEV, "outro disco")

    def remove(path):
        if Path(path).name == "a.ARW" and Path(path).parent.name in {root.name if f == "src" else "destino" for f in fail_on}:
            raise PermissionError("em uso")
        real_remove(path)

    os.rename, os.remove = rename, remove
    try:
        organizer.transfer(str(src), str(dst), "move")
        error = None
    except OSError as exc:
        error = exc
    finally:
        os.rename, os.remove = real_rename, real_remove
    return src, dst, error


def test_cross_disk():
    src, dst, error = cross_disk(set())
    assert error is None and not src.exists() and dst.read_bytes() == b"raw"
    src, dst, error = cross_disk({"src"})
    assert error is not None and src.exists() and not dst.exists(), "não pode sobrar duplicata"
    src, dst, error = cross_disk({"src", "dst"})
    assert "DUPLICADO" in str(error) and src.exists() and dst.exists(), error


class Server(BaseHTTPRequestHandler):
    delay, arrived = 0.0, threading.Event()

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        Server.arrived.set()
        time.sleep(Server.delay)
        out = json.dumps({"choices": [{"message": {"content": '{"decision": "Aprovada"}'}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


def test_vlm():
    app = QCoreApplication.instance() or QCoreApplication([])
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Server)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}/v1/chat/completions"
    img = Path(tempfile.mkdtemp()) / "a.jpg"
    Image.new("RGB", (200, 100)).save(img)
    rec = {"key": "k", "display_name": "a", "analysis_path": str(img)}

    # proxy do sistema apontando para uma porta morta: o servidor local tem de ser chamado direto
    for name in ("NO_PROXY", "no_proxy"):
        os.environ.pop(name, None)
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        os.environ[name] = "http://127.0.0.1:9"
    assert evaluate_with_vlm(rec, url, "m", timeout=10)["decision"] == "Aprovada"

    Server.delay = 8
    Server.arrived.clear()
    worker = VlmTriageWorker([rec], url, "m", timeout=20)
    worker.start()
    assert Server.arrived.wait(10)
    t0 = time.monotonic()
    worker.cancel()
    assert worker.wait(3000) and time.monotonic() - t0 < 2, "cancelar esperou o servidor"
    assert worker.cancelled
    srv.shutdown()
    del app


if __name__ == "__main__":
    test_cross_disk()
    test_vlm()
    print("CONFIABILIDADE 0134 OK")
