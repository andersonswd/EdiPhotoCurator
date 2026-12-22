"""VlmController + VlmAssessmentPanel com servidor local simulado (sem GPU, sem modelo real)."""
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_vlmc_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from app.config import load_thresholds
from app.database import Database
from app.store import PhotoStore
from app.vlm_controller import VlmController, format_report, select_candidates
from app.vlm_panel import PLACEHOLDER, VlmAssessmentPanel, format_assessment_html

app = QApplication(sys.argv)

# ---- servidor simulado: P1 -> Aprovada, P2 -> Rejeitada, P3 -> HTTP 500, demais -> Pendente
VERDICTS = {"P1": "Aprovada", "P2": "Rejeitada"}
HITS = []


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n))
        HITS.append(body)
        idx = len(HITS)
        if idx == 3:
            self.send_response(500); self.end_headers(); return
        decision = {1: "Aprovada", 2: "Rejeitada"}.get(idx, "Pendente")
        content = json.dumps({"decision": decision, "eyes_status": "open", "sharpness_status": "acceptable",
                              "reason": f"foto {idx} <b>ok</b>", "expression": "natural", "composition": "centrada"})
        out = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)


srv = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_port}/v1/chat/completions"

# ---- fotos e store
db = Database(tmp / "v.sqlite3")
store = PhotoStore(db, load_thresholds())
recs = []
for i in range(1, 6):
    img = tmp / f"P{i}.jpg"
    Image.new("RGB", (800, 600), (40 * i, 100, 150)).save(img)
    r = {"key": f"k{i}", "stem": f"P{i}", "display_name": f"P{i}", "analysis_path": str(img),
         "file_mtime": 1.0, "file_size": 1, "sharpness_score": 50.0, "face_count": 0, "ear_min": None,
         "taken_at": f"2026-12-07T10:0{i}:00.000", "phash": f"{i:016x}", "thumb_path": str(img),
         "decision": "Pendente", "decision_source": None, "decision_reason": None, "eyes_flag": None}
    db.upsert_analysis(r); db.commit(); recs.append(r)
store.scanned = [dict(r) for r in recs]
store.records_by_key = {r["key"]: dict(r) for r in recs}
store.apply_states({"k4": ["Aprovada", "manual", None, None], "k5": ["Rejeitada", "legacy", None, None]})
ordered = [store.records_by_key[f"k{i}"] for i in range(1, 6)]

# ---- 1. seleção de candidatas: só a decisão MANUAL fica de fora
cand = select_candidates(ordered, store.records_by_key)
assert [c["key"] for c in cand] == ["k1", "k2", "k3", "k5"]
print("1. candidatas: manual excluída, automática/legada/pendente incluídas: OK")

# ---- 2. execução completa com sinais
ctl = VlmController(store)
ev = {"started": [], "progress": [], "saved": [], "finished": [], "msgs": []}
ctl.started.connect(ev["started"].append)
ctl.progressChanged.connect(lambda c, t, n: ev["progress"].append((c, t)))
ctl.assessmentSaved.connect(ev["saved"].append)
ctl.finished.connect(ev["finished"].append)
ctl.message.connect(ev["msgs"].append)
before = {k: store.state(k) for k in store.records_by_key}
loop = QEventLoop()
ctl.finished.connect(lambda _info: loop.quit())
QTimer.singleShot(60000, loop.quit)
ctl.start(cand, {"url": URL, "model": "modelo-teste", "timeout": 10, "allow_external": False}, preserved_manual=2)
assert ctl.running
loop.exec()
assert not ctl.running and ev["started"] == [4] and len(ev["finished"]) == 1
info = ev["finished"][0]
assert info["succeeded"] == 3 and info["failed"] == 1 and not info["cancelled"], info
assert len(ev["saved"]) == 3 and ev["progress"][-1][1] == 4
assert store.records_by_key["k1"]["vlm_assessment"]["suggestion"] == "Aprovada"
assert store.records_by_key["k2"]["vlm_assessment"]["suggestion"] == "Rejeitada"
assert "vlm_assessment" not in store.records_by_key["k3"] or not store.records_by_key["k3"].get("vlm_assessment")
print("2. execução: sinais, 3 avaliações salvas, 1 falha HTTP contada: OK")

# ---- 3. a IA NUNCA altera decisão, origem ou marca de olhos
after = {k: store.state(k) for k in store.records_by_key}
assert after == before, "a IA alterou decisões"
print("3. decisões/origem/marcas intactas depois da IA: OK")

# ---- 4. o banco registra a execução; o relatório bate com os números
row = db.conn.execute("SELECT model, total_candidates, attempted, succeeded, failed, cancelled, preserved_manual "
                      "FROM vlm_runs").fetchone()
assert tuple(row) == ("modelo-teste", 4, 4, 3, 1, 0, 2), tuple(row)
rep = info["report"]
assert "Fotografias na fila: 4" in rep and "Processadas com resposta válida: 3" in rep
assert "Falhas: 1" in rep and "Sugestões de aprovação: 1" in rep and "Sugestões de rejeição: 1" in rep
assert "Aprovadas: 1 | Rejeitadas: 0" in rep          # 1 decisão manual (k4)
assert "Decisões legadas preservadas: 0 aprovadas, 1 rejeitadas" in rep
print("4. diário da execução no banco e relatório coerentes: OK")

# ---- 5. endereço externo bloqueado sem autorização (nada é enviado)
HITS.clear()
ctl2 = VlmController(store)
loop2 = QEventLoop()
fin2 = []
ctl2.finished.connect(lambda i: (fin2.append(i), loop2.quit()))
QTimer.singleShot(20000, loop2.quit)
ctl2.start(cand[:1], {"url": "http://8.8.8.8/v1/chat/completions", "model": "m", "timeout": 5, "allow_external": False})
loop2.exec()
assert fin2 and fin2[0]["succeeded"] == 0 and HITS == []
print("5. endereço externo sem autorização: nada enviado: OK")

# ---- 6. relatório puro e painel (HTML do modelo é escapado)
assert "Análise VLM Concluída" in format_report({
    "status": "Concluída", "model": "m", "total": 1, "attempted": 1, "succeeded": 1, "failed": 0, "skipped": 0,
    "counts": {"Aprovada": 1, "Rejeitada": 0, "Pendente": 0}, "human": {"Aprovada": 0, "Rejeitada": 0, "Pendente": 0},
    "legacy": {"Aprovada": 0, "Rejeitada": 0, "Pendente": 0}, "eyes_inconclusive": 0, "sharp_inconclusive": 0})
assert format_assessment_html(None) == PLACEHOLDER
evil = {"suggestion": "Aprovada", "reason": "<script>alert(1)</script> & mais", "model": "m<x>",
        "eyes_status": "open", "technical_issues": ["<img src=x>"], "created_at": "2026-12-12T10:00:00"}
h = format_assessment_html(evil)
assert "<script>" not in h and "&lt;script&gt;" in h and "<img" not in h and "m&lt;x&gt;" in h
panel = VlmAssessmentPanel()
panel.show_assessment(store.records_by_key["k1"]["vlm_assessment"])
assert "Sugestão VLM: Aprovada" in panel.toPlainText() and "não é decisão humana" in panel.toPlainText()
panel.show_assessment(None)
assert panel.toPlainText() == PLACEHOLDER
print("6. relatório e painel: HTML do modelo escapado: OK")

# ---- 7. shutdown sem execução não quebra; cancelar sem execução não quebra
ctl.shutdown(); ctl.cancel()
srv.shutdown()
print("VLM CONTROLLER OK")
