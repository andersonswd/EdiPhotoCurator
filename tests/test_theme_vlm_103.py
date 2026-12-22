"""0.10.3: legibilidade dos pop-ups (tema) e segurança do endereço da IA Local."""
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_103_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtWidgets import QApplication, QMessageBox

from app.theme import apply_dark_theme
from app.vlm_client import VlmTriageWorker, endpoint_kind, evaluate_with_vlm

# ---- 1. pop-ups legíveis: fundo ESCURO e texto CLARO, juntos
app = QApplication(sys.argv)
apply_dark_theme(app)
box = QMessageBox()
box.setText("Voltar 37 fotos ao estado de antes da triagem?")
box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
box.show(); app.processEvents()
img = box.grab().toImage()
lum = lambda c: 0.2126 * c.red() + 0.7152 * c.green() + 0.0722 * c.blue()
bg = lum(img.pixelColor(3, 3))
brightest = max(lum(img.pixelColor(x, y)) for x in range(0, img.width(), 2) for y in range(0, img.height(), 2))
print(f"pop-up: fundo={bg:.0f} texto mais claro={brightest:.0f}")
assert bg < 60 and brightest > 200 and brightest - bg > 150
print("1. pop-up legível (fundo escuro + texto claro): OK")

# ---- 2. classificação do endereço da IA
cases = {
    "http://localhost:1234/v1/chat/completions": "local",
    "http://127.0.0.1:11434/v1/chat/completions": "local",
    "http://192.168.0.20:1234/v1": "local",
    "http://10.1.2.3:8000": "local",
    "http://[::1]:1234/v1": "local",
    "http://100.64.0.5:1234/v1": "local",       # rede privada tipo Tailscale
    "http://8.8.8.8/v1/chat/completions": "external",
    "https://93.184.216.34/v1": "external",
    "ftp://localhost/x": "invalid",
    "http://": "invalid",
    "localhost:1234": "invalid",
    "": "invalid",
}
for url, want in cases.items():
    got = endpoint_kind(url)[0]
    assert got == want, (url, got, want)
print("2. endereços local/externo/inválido classificados corretamente: OK")

# ---- 3. worker bloqueia endereço externo sem confirmação (nada é enviado)
msgs = []
w = VlmTriageWorker([{"key": "k", "display_name": "x"}], "http://8.8.8.8/v1", "m", 5)
w.failed.connect(msgs.append)
w.run()
assert msgs and "não local" in msgs[0].lower()
print("3. worker bloqueia endereço não local sem autorização: OK")

# ---- 4. servidor local de teste: resposta válida e redirecionamento bloqueado
photo = tmp / "a.jpg"
Image.new("RGB", (800, 600), (120, 130, 140)).save(photo)
rec = {"key": "k", "display_name": "a", "analysis_path": str(photo), "sharpness_score": 12.0, "face_count": 0}
SEEN = {"redirect_followed": False}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); self.rfile.read(n)
        if self.path == "/redir":
            self.send_response(302); self.send_header("Location", "http://127.0.0.1:9/never"); self.end_headers(); return
        body = json.dumps({"choices": [{"message": {"content": json.dumps({
            "decision": "Pendente", "eyes_status": "open", "sharpness_status": "acceptable",
            "reason": "teste"})}}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)


srv = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_port}"
v = evaluate_with_vlm(rec, base + "/ok", "m", timeout=10)
assert v["eyes_status"] == "open" and v["decision"] == "Pendente"
try:
    evaluate_with_vlm(rec, base + "/redir", "m", timeout=10)
    raise SystemExit("redirecionamento deveria ser bloqueado")
except RuntimeError as exc:
    assert "redirecionamento bloqueado" in str(exc)
srv.shutdown()
print("4. resposta válida aceita; redirecionamento bloqueado: OK")
print("THEME+VLM OK")
