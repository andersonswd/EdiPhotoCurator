"""Fluxo unificado, de ponta a ponta (offscreen): janela de ingestão -> SSD + backup -> curador analisa ->
decisões -> Selecionadas/Reprovadas. Rode:  python -m tests.test_ingest_ui"""
import os
import sys
import tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_ingui_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np
from PIL import Image
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

import app.main as m
from app import config, ingest, organizer
from app.ingest_dialog import IngestDialog
from app.scanner import scan_folder

# ---- cartão simulado: 4 fotos (ARW falso + JPEG real) em DCIM
card = tmp / "cartao" / "DCIM" / "100MSDCF"
card.mkdir(parents=True)
for i in range(1, 5):
    img = cv2.resize(np.random.default_rng(i).integers(0, 255, (60, 90, 3), dtype=np.uint8), (900, 600),
                     interpolation=cv2.INTER_NEAREST)
    p = card / f"DSC{i:05d}.JPG"
    Image.fromarray(img).save(p, quality=90)
    (card / f"DSC{i:05d}.ARW").write_bytes(os.urandom(200_000))
    os.utime(p, (1_780_000_000 + i * 600, 1_780_000_000 + i * 600))
card_dir = str(tmp / "cartao" / "DCIM")

SHOWN = []
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
for name in ("information", "warning", "critical"):
    setattr(QMessageBox, name, staticmethod(lambda *a, **k: SHOWN.append(a[2]) or QMessageBox.StandardButton.Ok))

# testes rodam tudo no mesmo disco: relaxa só a regra de discos distintos
_check = ingest.check_plan
ingest.check_plan = lambda plan, files: (setattr(plan, "require_distinct_disks", False), _check(plan, files))[1]

app = QApplication(sys.argv)
m.AnalysisWorker.__init__.__defaults__ = (2,)


def wait(cond, ms=120000):
    loop = QEventLoop(); t = QTimer(); t.setInterval(50)
    t.timeout.connect(lambda: loop.quit() if cond() else None); t.start()
    QTimer.singleShot(ms, loop.quit); loop.exec(); t.stop()


# ---- 1. configuração padrão e persistência
cfg = config.load_ingest_settings()
assert cfg["roots"] == list(config.DEFAULT_INGEST_ROOTS) and cfg["analyze"] and cfg["triage"]

# ---- 2. janela de ingestão: formulário -> prévia -> cópia (o diálogo só apresenta; o orquestrador executa)
win = m.MainWindow(); win.show(); win.resize(1400, 900)
dlg = win._build_ingest_dialog()
assert dlg.controller is win.flow
ssd, bkp = str(tmp / "D" / "AA Fotos"), str(tmp / "F" / "AA Fotos")
dlg.root_edits[0].setText(ssd)
dlg.root_edits[1].setText(bkp)
dlg.add_manual_card(card_dir)
assert dlg.date_edit.date().toString("yyyy-MM-dd").startswith("2026-")      # data sugerida pelas fotos
assert "arquivos" in dlg.card_info.text()
dlg.start_btn.click()                                                      # nome vazio: barrado
assert not dlg._running and win.flow.state is m.FlowState.IDLE and any("Nome do projeto" in s for s in SHOWN)
dlg.name_edit.setText("Maria & João")
dlg.tipo_edit.setText("Externo")
assert "Ensaio 01" in dlg.preview.text() and "Maria &amp; João" in dlg.preview.text().replace("&", "&amp;").replace("&amp;amp;", "&amp;")
dlg.triage_box.setChecked(True)
dlg.start_btn.click()
assert win.flow.state is m.FlowState.INGESTING and dlg._running and dlg.close_btn.text() == "Cancelar ingestão"
wait(lambda: dlg.result is not None)
assert win.flow.state is m.FlowState.IDLE and win.ingest_worker is None
res = dlg.result
assert res and res.ok, getattr(res, "message", None)
proj = f"{dlg.date_edit.date().toString('yyyy-MM-dd')} - Maria & João"
ensaio = f"Ensaio 01 - {dlg.date_edit.date().toString('yyyy-MM-dd')} - Externo"
for root in (ssd, bkp):
    raw = Path(root) / proj / ensaio / "01 RAW"
    assert len(list(raw.rglob("DSC*"))) == 8, raw
assert dlg.open_btn.isVisible() or not dlg.isVisible()
assert dlg.progress.value() == 1000 and "OK" in dlg.stage_label.text()
assert config.load_ingest_settings()["roots"] == [ssd, bkp]                # destinos lembrados
print("1-2. janela de ingestão: formulário, cópia SSD+backup e configuração salva: OK")

# ---- 3. entrega ao curador: abre, analisa e propõe a Auto-Triagem
got = []
dlg.openCuratorRequested.connect(got.append)
dlg.open_btn.click()
assert got and got[0]["raw"] == res.ssd_raw and got[0]["analyze"] and got[0]["triage"]

TRIAGE = []
win.triage.run_auto_triage = lambda: TRIAGE.append(True)
FIN = []
m.FinalizeDialog.exec = lambda self: FIN.append(self.mode_box.currentData()) or 0
win._open_ingested(got[0])
assert win.store.current_folder == res.ssd_raw and win.top.ingest_btn.isEnabled() is False   # analisando
wait(lambda: win.worker is None and len(win.store.records_by_key) == 4)
assert len(win.store.records_by_key) == 4 and win.top.ingest_btn.isEnabled()
wait(lambda: bool(TRIAGE), 5000)
assert TRIAGE == [True]                                                    # sugerida ao fim da análise
print("3. ensaio aberto no curador, analisado e Auto-Triagem sugerida: OK")

# ---- 4. Finalizar abre em 'Mover' para o ensaio recém-ingerido (e no padrão para outras pastas)
win.finalize()
assert FIN == ["move"], FIN
other = tmp / "outra"; other.mkdir()
Image.fromarray(np.zeros((60, 90, 3), dtype=np.uint8)).save(other / "X.JPG")
win.load_folder(str(other))
win.finalize()
assert FIN[-1] == "xmp", FIN
print("4. 'Finalizar' propõe Mover só no ensaio ingerido: OK")

# ---- 5. decisões -> Selecionadas / Reprovadas no SSD; backup continua completo
win.load_folder(res.ssd_raw)
keys = sorted(win.store.records_by_key)
decisions = {keys[0]: "Aprovada", keys[1]: "Aprovada", keys[2]: "Rejeitada"}     # keys[3] fica pendente
for k, d in decisions.items():
    win.store.set_decision(k, d, source="manual")
scanned = [dict(r) for r in win.store.scanned]
dest = organizer.default_destination_root(res.ssd_raw)
assert dest == res.ssd_ensaio
plan = organizer.build_plan(win.store.scanned, dest, "move")
out = organizer.execute(plan, db=win.db)
raw_ssd = Path(res.ssd_raw)
sel, rej = raw_ssd / "Selecionadas", raw_ssd / "Reprovadas"
assert len(list(sel.glob("*.ARW"))) == 2 and len(list(sel.glob("*.JPG"))) == 2, list(sel.iterdir())
assert len(list(rej.glob("*"))) == 2
assert len(list(raw_ssd.rglob("DSC*"))) == 8                             # nada se perdeu (1 pendente ficou no lugar)
raw_bkp = Path(bkp) / proj / ensaio / "01 RAW"
assert len(list(raw_bkp.rglob("DSC*"))) == 8 and not (raw_bkp / "Selecionadas").exists()   # backup intacto
# manifesto do SSD ainda confere com o backup: provas de que os bytes são os da ingestão
man = (Path(res.ssd_ensaio) / ingest.MANIFEST_NAME).read_text(encoding="utf-8").splitlines()
hashes = {line.split(" *", 1)[1]: line.split(" *", 1)[0] for line in man}
by_name = {Path(rel).name: h for rel, h in hashes.items()}
for f in raw_ssd.rglob("DSC*"):
    assert ingest.hash_file(str(f)) == by_name[f.name], f
print("5. curadoria: aprovadas/reprovadas no SSD, backup intacto, hashes conferem com o manifesto: OK")

win.close()
dlg.deleteLater()
print("INGEST UI OK")
