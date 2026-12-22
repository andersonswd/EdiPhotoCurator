"""Fluxo completo na interface (offscreen): cores, finalizar, desfazer. python -m tests.test_finalize_ui"""
import os
import sys
import tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_ui_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np
from PIL import Image
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

import app.main as m
from app.finalize import FinalizeDialog
from app.viewer import PhotoViewer

ensaio = tmp / "AA Fotos" / "2026-12-07 - Teste" / "Ensaio 01 - 2026-12-07"
dcim = ensaio / "01 RAW" / "DCIM" / "100MSDCF"
dcim.mkdir(parents=True)
rng = np.random.default_rng(3)
for i in range(1, 7):
    img = cv2.resize(rng.integers(0, 255, (60, 90, 3), dtype=np.uint8), (900, 600),
                     interpolation=cv2.INTER_NEAREST)
    if i % 2 == 0:
        img = cv2.GaussianBlur(img, (0, 0), 6)
    Image.fromarray(img).save(dcim / f"DSC{i:05d}.JPG", quality=90)
    if i <= 3:
        (dcim / f"DSC{i:05d}.ARW").write_bytes(b"raw" * 1000 + bytes([i]))

QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)
QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)

app = QApplication(sys.argv)
m.AnalysisWorker.__init__.__defaults__ = (2,)
win = m.MainWindow()
win.show()
win.load_folder(str(ensaio / "01 RAW"))
def wait(cond, ms=60000):
    loop = QEventLoop()
    t2 = QTimer(); t2.setInterval(50)
    t2.timeout.connect(lambda: loop.quit() if cond() else None); t2.start()
    QTimer.singleShot(ms, loop.quit); loop.exec(); t2.stop()

win.start_analysis()
wait(lambda: win.worker is None)
assert len(win.store.records_by_key) == 6, win.errors

# decisões: 1,2 aprovadas | 3,4 reprovadas | 5,6 pendentes
keys = win.gallery.visible_keys()
for i, k in enumerate(keys):
    if i < 2: win.set_decision_for_key(k, "Aprovada")
    elif i < 4: win.set_decision_for_key(k, "Rejeitada")
win.gallery.grid.setCurrentRow(1)
win.resize(1250, 800)
QTest.qWait(300)
win.grab().save(str(tmp / "main.png"))
print("screenshot:", tmp / "main.png")
assert win.top.finalize_btn.isEnabled()

# --- viewer colorido
v = PhotoViewer(keys, 0, win.store.records_by_key, win.store.thresholds, win)
v.resize(900, 600); v.show(); QTest.qWait(200)
v.grab().save(str(tmp / "viewer.png"))
v.close()

# --- finalizar (o diálogo só apresenta; o orquestrador avalia, executa e avisa o andamento)
captured = []
FinalizeDialog.exec = lambda self: captured.append(self) or 0          # não bloqueia: o teste conduz o diálogo
win.finalize()
dlg = captured[0]
assert win._finalize_dialog is dlg and dlg.controller is win.flow
dlg.mode_box.setCurrentIndex(dlg.mode_box.findData("move"))   # o padrão da 0.9 é gravar XMP
assert dlg.dest_edit.text() == str(ensaio), dlg.dest_edit.text()
dlg.show(); QTest.qWait(100)
dlg.grab().save(str(tmp / "dialog.png"))
dlg._confirm()
assert win.flow.state is m.FlowState.ORGANIZING and not dlg.ok_btn.isEnabled() and dlg.close_btn.text() == "Cancelar"
wait(lambda: win.flow.state is m.FlowState.IDLE and dlg.close_btn.text() == "Fechar")
assert win.org_worker is None
print("status:", dlg.status.text().replace("\n", " | "))
sel, rej = ensaio / "01 RAW" / "Selecionadas", ensaio / "01 RAW" / "Reprovadas"
assert len(list(sel.glob("*.JPG"))) == 2 and len(list(rej.glob("*.JPG"))) == 2
assert len(list(sel.glob("*.ARW"))) == 2 and len(list(rej.glob("*.ARW"))) == 1   # só fotos 1-3 têm RAW
assert (dcim / "DSC00005.JPG").exists() and (dcim / "DSC00006.JPG").exists()
dlg.close()
QTest.qWait(300)                       # a janela recarrega a pasta
assert len(win.store.records_by_key) == 6
decs = sorted(r["decision"] for r in win.store.records_by_key.values())
print("decisões após recarregar:", decs)
assert decs == ["Aprovada"] * 2 + ["Pendente"] * 2 + ["Rejeitada"] * 2   # decisões acompanharam os arquivos
assert win.store.pending(win.top.reanalyze_box.isChecked()) == []                                              # nada reanalisado
win.grab().save(str(tmp / "main_after.png"))

# --- desfazer
win.undo_last()
wait(lambda: win.org_worker is None)
QTest.qWait(300)
assert (dcim / "DSC00001.JPG").exists() and (dcim / "DSC00003.ARW").exists()
assert not list(sel.glob("*")) and not list(rej.glob("*"))
decs = sorted(r["decision"] for r in win.store.records_by_key.values())
assert decs == ["Aprovada"] * 2 + ["Pendente"] * 2 + ["Rejeitada"] * 2
print("FINALIZE UI OK")
os._exit(0)
