"""Fluxo na interface: auto-triagem com proveniência/desfazer, reset só de automáticas e XMP seguro."""
import hashlib
import os
import sys
import tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_tri_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np
from PIL import Image
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

import app.main as m
from app.store import PhotoStore
from app import dialogs as dlg_mod
from app import presentation
from app.config import DATA_DIR
from app.finalize import FinalizeDialog

folder = tmp / "ensaio" / "01 RAW" / "DCIM"
folder.mkdir(parents=True)
rng = np.random.default_rng(5)
for i in range(1, 7):
    img = cv2.resize(rng.integers(0, 255, (60, 90, 3), dtype=np.uint8), (900, 600), interpolation=cv2.INTER_NEAREST)
    if i % 2 == 0:
        img = cv2.GaussianBlur(img, (0, 0), 6)        # pares = borradas
    Image.fromarray(img).save(folder / f"DSC{i:05d}.JPG", quality=90)
    (folder / f"DSC{i:05d}.ARW").write_bytes(b"raw" + bytes([i]) * 100)

# sidecar do Lightroom já avaliado (5 estrelas) na foto 1, e só com edições na foto 3
LR = ('<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?><x:xmpmeta xmlns:x="adobe:ns:meta/">'
      '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about="" '
      'xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/" '
      '{R}crs:Exposure2012="+0.45"/></rdf:RDF></x:xmpmeta><?xpacket end="w"?>')
(folder / "DSC00001.xmp").write_text(LR.replace("{R}", 'xmp:Rating="5" xmp:Label="Blue" '), encoding="utf-8")
(folder / "DSC00003.xmp").write_text(LR.replace("{R}", ""), encoding="utf-8")
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
before_media = {p.name: sha(p) for p in folder.glob("*") if p.suffix.lower() in (".jpg", ".arw")}
xmp1_before = sha(folder / "DSC00001.xmp")

# padrão seguro: toda pergunta responde "Não" a menos que o teste troque
ANSWER = {"v": QMessageBox.StandardButton.Yes}
QMessageBox.question = staticmethod(lambda *a, **k: ANSWER["v"])
QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)
QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)

PLAN = {"accept": True}
CLEAR = {"accept": True, "opts": {"auto": True, "human": True, "eyes": True, "vlm": False}}
def _plan_exec(self):
    self.apply_requested = PLAN["accept"]
    return QDialog.DialogCode.Accepted if PLAN["accept"] else QDialog.DialogCode.Rejected
dlg_mod.TriagePlanDialog.exec = _plan_exec
dlg_mod.TriageResultDialog.exec = lambda self: 0
dlg_mod.ContentDialog.exec = lambda self: 0
dlg_mod.ClearEvaluationsDialog.exec = lambda self: (QDialog.DialogCode.Accepted if CLEAR["accept"] else QDialog.DialogCode.Rejected)
dlg_mod.ClearEvaluationsDialog.options = lambda self: dict(CLEAR["opts"])

app = QApplication(sys.argv)
m.AnalysisWorker.__init__.__defaults__ = (2,)
win = m.MainWindow(); win.show()

def wait(cond, ms=90000):
    loop = QEventLoop(); t = QTimer(); t.setInterval(50)
    t.timeout.connect(lambda: loop.quit() if cond() else None); t.start()
    QTimer.singleShot(ms, loop.quit); loop.exec(); t.stop()

win.load_folder(str(folder.parent))
win.start_analysis(); wait(lambda: win.worker is None)
assert len(win.store.records_by_key) == 6, win.errors
by_name = {r["display_name"]: r for r in win.store.records_by_key.values()}
key = lambda n: by_name[n]["key"]

# decisão manual numa foto borrada: a triagem NÃO pode mexer
win.set_decision_for_key(key("DSC00002"), "Aprovada")
assert by_name["DSC00002"]["decision_source"] == "manual"

# 1) cancelar o diálogo de revisão -> nada acontece
PLAN["accept"] = False
win.triage.run_auto_triage()
assert all(r["decision"] in ("Pendente", "Aprovada") and r["decision_source"] != "auto" for r in win.store.records_by_key.values())
ANSWER["v"] = QMessageBox.StandardButton.Yes
PLAN["accept"] = True

# 2) aplica: decisões automáticas marcadas, com motivo; manual preservada
win.triage.run_auto_triage()
autos = {n: r for n, r in by_name.items() if r.get("decision_source") == "auto"}
print("automáticas:", {n: (r["decision"], r["decision_reason"]) for n, r in autos.items()})
assert by_name["DSC00002"]["decision"] == "Aprovada" and by_name["DSC00002"]["decision_source"] == "manual"
assert len(autos) >= 4 and all(r["decision_reason"] for r in autos.values())
assert {r["decision"] for r in autos.values()} == {"Aprovada", "Rejeitada"}
row = win.db.get_many([key("DSC00004")])[key("DSC00004")]
assert row["decision"] == "Rejeitada" and row["decision_source"] == "auto"          # gravado no banco com origem
assert "AUTOMÁTICA" in presentation.summary_line(by_name["DSC00004"], win.store.thresholds)

# 3) usuária corrige uma automática -> vira manual e o desfazer não a toca
win.set_decision_for_key(key("DSC00004"), "Aprovada")
win.triage.undo()
assert by_name["DSC00004"]["decision"] == "Aprovada" and by_name["DSC00004"]["decision_source"] == "manual"
assert by_name["DSC00002"]["decision"] == "Aprovada" and by_name["DSC00002"]["decision_source"] == "manual"
for n, r in by_name.items():
    if n not in ("DSC00002", "DSC00004"):
        assert r["decision"] == "Pendente" and r["decision_source"] is None, (n, r["decision"])
print("desfazer auto-triagem: automáticas voltaram, manuais intactas: OK")

# 4) reset só zera automáticas
win.triage.run_auto_triage()
manual_before = {n: r["decision"] for n, r in by_name.items() if r.get("decision_source") == "manual"}
win.triage.reset_autos()
assert {n: r["decision"] for n, r in by_name.items() if r.get("decision_source") == "manual"} == manual_before
assert all(r["decision"] == "Pendente" for n, r in by_name.items() if n not in manual_before)
print("reset: decisões manuais preservadas: OK")

# 5) XMP via diálogo: pendentes fora, sidecar com 5★ mantido, edições preservadas, desfazer completo
win.triage.run_auto_triage()
dlg = win._build_finalize_dialog(win.flow.prepare_finalize())
dlg.mode_box.setCurrentIndex(dlg.mode_box.findData("xmp"))
assert not dlg.xmp_pending_box.isChecked() and not dlg.xmp_overwrite_box.isChecked()
ANSWER["v"] = QMessageBox.StandardButton.No
dlg._confirm()                                         # responde "Não": nada pode ser gravado
assert win.flow.state is m.FlowState.IDLE and sha(folder / "DSC00001.xmp") == xmp1_before
ANSWER["v"] = QMessageBox.StandardButton.Yes
dlg._confirm()
wait(lambda: win.flow.state is m.FlowState.IDLE and "Concluído" in dlg.status.text())
print("XMP:", dlg.status.text().replace("\n", " | "))
assert sha(folder / "DSC00001.xmp") == xmp1_before                      # 5★/azul do Lightroom mantidos
x3 = (folder / "DSC00003.xmp").read_text(encoding="utf-8")
assert "crs:Exposure2012=\"+0.45\"" in x3 and "xmp:Rating=" in x3        # edições + nota nova
assert {p.name: sha(p) for p in folder.glob("*") if p.suffix.lower() in (".jpg", ".arw")} == before_media
dlg.close()

win.undo_last()
wait(lambda: win.org_worker is None)
assert sha(folder / "DSC00001.xmp") == xmp1_before
assert "xmp:Rating=" not in (folder / "DSC00003.xmp").read_text(encoding="utf-8")
assert {p.name: sha(p) for p in folder.glob("*") if p.suffix.lower() in (".jpg", ".arw")} == before_media
print("desfazer XMP via botão: OK; fotos/RAW nunca alterados: OK")

# ---- 0.10.3: "Reanalisar tudo" agora liga o botão e muda o rótulo
assert win.top.analyze_btn.text() == "Tudo analisado" and not win.top.analyze_btn.isEnabled()
win.top.reanalyze_box.setChecked(True)
assert win.top.analyze_btn.isEnabled() and "Reanalisar tudo" in win.top.analyze_btn.text(), win.top.analyze_btn.text()
win.top.reanalyze_box.setChecked(False)
assert win.top.analyze_btn.text() == "Tudo analisado" and not win.top.analyze_btn.isEnabled()
print("Reanalisar tudo: botão reage ao checkbox: OK")

# ---- 0.10.3: desfazer independe do formato do caminho ('/' do seletor vs '\\' do arrastar-e-soltar)
win.triage.reset_autos()                     # estado conhecido
win.triage.run_auto_triage()
n_auto = sum(1 for r in win.store.records_by_key.values() if r.get("decision_source") == "auto")
assert n_auto >= 4
win.store.current_folder = "C:\\outro\\formato\\de caminho"
win.triage.undo()
assert sum(1 for r in win.store.records_by_key.values() if r.get("decision_source") == "auto") == 0
print("Desfazer último lote com caminho em outro formato: OK")

# ---- 0.10.3: reset também é um lote desfazível
win.store.current_folder = str(folder.parent)
win.triage.run_auto_triage()
win.triage.reset_autos()
assert sum(1 for r in win.store.records_by_key.values() if r.get("decision_source") == "auto") == 0
win.triage.undo()                        # desfaz o RESET
assert sum(1 for r in win.store.records_by_key.values() if r.get("decision_source") == "auto") >= 4
print("Reset de automáticas é desfazível: OK")

# ---- 0.10.3: limpar avaliações da pasta (com cópia do banco e desfazer)
win.set_decision_for_key(key("DSC00002"), "Aprovada")          # manual
win.db.create_vlm_run("run-x", "modelo", "http://localhost:1234", 1)
win.db.save_vlm_assessment("run-x", key("DSC00001"), "modelo", {"decision": "Pendente"})
before_states = {k: PhotoStore.state_of(r) for k, r in win.store.records_by_key.items()}
CLEAR["opts"] = {"auto": True, "human": True, "eyes": True, "vlm": False}
win.triage.clear_evaluations()
assert all(r["decision"] == "Pendente" and r["decision_source"] is None for r in win.store.records_by_key.values())
backups = list((DATA_DIR / "db_backups").glob("curator_*_antes_de_limpar.sqlite3"))
assert backups, "a cópia do banco não foi criada"
assert win.db.count_vlm_assessments(list(win.store.records_by_key)) == 1        # IA não foi apagada (opção desligada)
win.triage.undo()                                                    # desfaz a limpeza
assert {k: PhotoStore.state_of(r) for k, r in win.store.records_by_key.items()} == before_states
CLEAR["opts"] = {"auto": False, "human": False, "eyes": False, "vlm": True}
win.triage.clear_evaluations()
assert win.db.count_vlm_assessments(list(win.store.records_by_key)) == 0
print("Limpar avaliações: cópia do banco, desfazer e remoção opcional da IA: OK")

# ---- 0.10.3: decisões legadas aparecem como aviso antes de enviar ao Lightroom
by_name["DSC00003"]["decision_source"] = "legacy"
for sc in win.store.scanned:
    if sc["key"] == by_name["DSC00003"]["key"]:
        sc["decision_source"] = "legacy"; sc["decision"] = "Aprovada"
dlg2 = win._build_finalize_dialog(win.flow.prepare_finalize())
assert "versões antigas" in dlg2._unverified_text()
dlg2.close()
# ---- 0.10.3: reanalisar de verdade mantém as decisões
win.triage.reset_autos()
win.set_decision_for_key(key("DSC00006"), "Rejeitada")
decisions_before = {r["display_name"]: r["decision"] for r in win.store.records_by_key.values()}
win.top.reanalyze_box.setChecked(True)
win.start_analysis()
wait(lambda: win.worker is None)
by_name = {r["display_name"]: r for r in win.store.records_by_key.values()}
assert len(by_name) == 6 and not win.top.reanalyze_box.isChecked()
assert {n: r["decision"] for n, r in by_name.items()} == decisions_before
print("Reanalisar tudo executa e preserva decisões: OK")
print("TRIAGE UI OK")
os._exit(0)
