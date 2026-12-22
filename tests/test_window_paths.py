"""Caminhos da janela principal que os outros testes não exercitam (passo 5): barra superior, atalhos,
arrastar-e-soltar, calibrar, visualizador, finalizar, slots da IA, fechar. python -m tests.test_window_paths"""
import os
import sys
import tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_win_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np
from PIL import Image
from PySide6.QtCore import QEventLoop, QMimeData, QPoint, QTimer, QUrl, Qt
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QShortcut
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

import app.main as m
from app import dialogs as dlg_mod

folder = tmp / "ensaio" / "01 RAW"
folder.mkdir(parents=True)
for i in range(1, 5):
    img = cv2.resize(np.random.default_rng(i).integers(0, 255, (60, 90, 3), dtype=np.uint8), (900, 600),
                     interpolation=cv2.INTER_NEAREST)
    p = folder / f"DSC{i:05d}.JPG"
    Image.fromarray(img).save(p, quality=90)
    os.utime(p, (1_780_000_000 + i * 600, 1_780_000_000 + i * 600))

SHOWN = []
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
QMessageBox.information = staticmethod(lambda *a, **k: SHOWN.append(a[2]) or QMessageBox.StandardButton.Ok)
QMessageBox.warning = staticmethod(lambda *a, **k: SHOWN.append(a[2]) or QMessageBox.StandardButton.Ok)
dlg_mod.ContentDialog.exec = lambda self: SHOWN.append(self.viewer.toPlainText()) or 0
dlg_mod.TriagePlanDialog.exec = lambda self: (setattr(self, 'apply_requested', False), 0)[1]   # revisão: cancelar
dlg_mod.TriageResultDialog.exec = lambda self: 0
FIN = []
m.FinalizeDialog.exec = lambda self: FIN.append(self) or 0
VIEWER = []
m.PhotoViewer.exec = lambda self: VIEWER.append((self.keys, self.index)) or 0
PICK = {"dir": ""}
QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: PICK["dir"])

app = QApplication(sys.argv)
m.AnalysisWorker.__init__.__defaults__ = (2,)
win = m.MainWindow(); win.show(); win.resize(1400, 900)


def wait(cond, ms=90000):
    loop = QEventLoop(); t = QTimer(); t.setInterval(50)
    t.timeout.connect(lambda: loop.quit() if cond() else None); t.start()
    QTimer.singleShot(ms, loop.quit); loop.exec(); t.stop()


# ---- 1. "Abrir pasta" pela barra superior -> carrega; "Analisar" -> analisa
PICK["dir"] = str(folder)
win.top.choose_btn.click()
assert win.store.current_folder == str(folder) and win.top.folder_label.text() == str(folder)
assert win.top.analyze_btn.isEnabled() and win.top.finalize_btn.isEnabled()
win.top.analyze_btn.click()
wait(lambda: win.worker is None)
assert len(win.store.records_by_key) == 4 and win.top.auto_triage_btn.isEnabled() and win.top.vlm_btn.isEnabled()
assert win.left.count_label.text() == "4 de 4 fotografias"
print("1. abrir pasta e analisar pela barra superior: OK")

keys = win.gallery.visible_keys()
# ---- 2. modos de trabalho (botões e atalhos), setas da faixa
win.top.mode_lupa_btn.click(); assert win.center_stack.currentIndex() == 1 and win.top.mode_lupa_btn.isChecked()
win.top.mode_seq_btn.click();  assert win.center_stack.currentIndex() == 2 and win.top.mode_seq_btn.isChecked()
win.top.mode_grid_btn.click(); assert win.center_stack.currentIndex() == 0 and win.top.mode_grid_btn.isChecked()
win.gallery.select_key(keys[0])
win.strip_bar.next_btn.click(); assert win.gallery.current_key == keys[1]
win.strip_bar.prev_btn.click(); assert win.gallery.current_key == keys[0]
win.top.show_overlays_btn.click(); assert win.lupa.show_overlays is False
win.top.show_overlays_btn.click(); assert win.lupa.show_overlays is True
print("2. modos, setas do filmstrip e botão de sobreposições: OK")

# ---- 3. atalhos de teclado (todos): nenhum levanta exceção; decisões/modos reagem
shortcuts = {sc.key().toString(): sc for sc in win.findChildren(QShortcut)}
assert {"A", "R", "P", "T", "G", "E", "C", "V", "O", "Space", "Right", "Left"} <= set(shortcuts), set(shortcuts)
win.gallery.select_key(keys[0])
shortcuts["A"].activated.emit(); assert win.store.records_by_key[keys[0]]["decision"] == "Aprovada"
shortcuts["R"].activated.emit(); assert win.store.records_by_key[keys[0]]["decision"] == "Rejeitada"
shortcuts["P"].activated.emit(); assert win.store.records_by_key[keys[0]]["decision"] == "Pendente"
shortcuts["E"].activated.emit(); assert win.center_stack.currentIndex() == 1
shortcuts["G"].activated.emit(); assert win.center_stack.currentIndex() == 0
shortcuts["Right"].activated.emit(); assert win.gallery.current_key == keys[1]
shortcuts["Left"].activated.emit(); assert win.gallery.current_key == keys[0]
shortcuts["C"].activated.emit(); assert win.store.records_by_key[keys[0]]["eyes_flag"] == "closed"      # avulsa: marca olhos
shortcuts["C"].activated.emit(); assert win.store.records_by_key[keys[0]]["eyes_flag"] is None          # alterna
shortcuts["V"].activated.emit(); assert win.store.records_by_key[keys[0]]["eyes_flag"] == "open"
shortcuts["V"].activated.emit(); assert win.store.records_by_key[keys[0]]["eyes_flag"] is None
shortcuts["O"].activated.emit(); assert win.top.show_overlays_btn.isChecked() is False
shortcuts["O"].activated.emit()
SHOWN.clear(); VIEWER.clear()
shortcuts["T"].activated.emit()                                  # auto-triagem (diálogos simulados)
shortcuts["Space"].activated.emit(); assert VIEWER and VIEWER[-1][0] == keys   # visualizador em tela cheia
print("3. todos os atalhos de teclado funcionam: OK")

# ---- 4. detalhes: botões do painel direito chamam a janela
win.gallery.select_key(keys[1])
win.details.approve_btn.click(); assert win.store.records_by_key[keys[1]]["decision"] == "Aprovada"
win.details.eye_closed_btn.click(); assert win.store.records_by_key[keys[1]]["eyes_flag"] == "closed"
win.details.eye_open_btn.click(); assert win.store.records_by_key[keys[1]]["eyes_flag"] == "open"
win.details.open_btn.click(); assert VIEWER[-1][1] == keys.index(keys[1])
print("4. botões do painel de detalhes: OK")

# ---- 5. painel esquerdo: calibrar (poucos dados -> aviso), desfazer organização, filtro
SHOWN.clear()
win.left.calibrate_btn.click(); assert SHOWN and "pelo menos 10 fotos" in SHOWN[-1]
SHOWN.clear()
win.left.calibrate_eyes_btn.click(); assert SHOWN and "pelo menos 5 fotos" in SHOWN[-1]
SHOWN.clear()
win.left.undo_btn.click(); assert SHOWN and "organização para desfazer" in SHOWN[-1]
win.left.filter_box.setCurrentText("Aprovadas"); assert win.gallery.filter_name == "Aprovadas"
win.left.filter_box.setCurrentText("Todas")
print("5. calibrar, desfazer organização e filtro: OK")

# ---- 6. finalizar abre o diálogo com as fotos da pasta
FIN.clear(); win.top.finalize_btn.click()
assert len(FIN) == 1 and len(FIN[0].scanned) == 4
FIN[0].close()
print("6. finalizar abre o diálogo: OK")

# ---- 7. checkbox Reanalisar tudo e botão da IA (parar/iniciar via slots)
win.top.reanalyze_box.setChecked(True); assert "Reanalisar" in win.top.analyze_btn.text()
win.top.reanalyze_box.setChecked(False)
win._on_vlm_started(3)
assert win.top.vlm_btn.text() == "Parar VLM" and not win.top.analyze_btn.isEnabled() and win.progress.maximum() == 3
win._on_vlm_progress(2, 3, "x"); assert win.progress.value() == 2
win.store.records_by_key[keys[1]]["vlm_assessment"] = {"suggestion": "Aprovada", "reason": "ok", "model": "m"}
win.gallery.select_key(keys[1]); win._on_vlm_assessment_saved(keys[1])
assert "Sugestão VLM: Aprovada" in win.details.vlm_panel.toPlainText()
SHOWN.clear()
win._on_vlm_finished({"status_line": "IA Local concluída", "report": "RELATORIO-X", "cancelled": False})
assert win.top.vlm_btn.text() == "IA Local (VLM)" and win.status.text() == "IA Local concluída" and "RELATORIO-X" in SHOWN[-1]
print("7. slots da IA Local na janela: OK")

# ---- 8. arrastar-e-soltar de pasta carrega a pasta; arquivo comum é ignorado
other = tmp / "outra"; other.mkdir()
shutil_file = tmp / "x.txt"; shutil_file.write_text("x")
mime = QMimeData(); mime.setUrls([QUrl.fromLocalFile(str(other))])
ev = QDragEnterEvent(QPoint(5, 5), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
win.dragEnterEvent(ev); assert ev.isAccepted()
drop = QDropEvent(QPoint(5, 5), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
win.dropEvent(drop)
assert win.store.current_folder == str(other) and win.store.records_by_key == {} and win.left.count_label.text() == "0 de 0 fotografias"
mime2 = QMimeData(); mime2.setUrls([QUrl.fromLocalFile(str(shutil_file))])
ev2 = QDragEnterEvent(QPoint(5, 5), Qt.DropAction.CopyAction, mime2, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
win.dragEnterEvent(ev2); assert not ev2.isAccepted()
print("8. arrastar-e-soltar: OK")

# ---- 8b. aplicar calibração (nitidez e olhos) atualiza o estado, grava a configuração e reconstrói a galeria
from app.config import load_thresholds
m.suggest_thresholds = lambda rows: {"low": 11.0, "high": 33.0}
m.suggest_ear = lambda rows: {"closed": 0.1, "squint": 0.15}
win.left.calibrate_btn.click()
assert win.store.thresholds[:2] == (11.0, 33.0)
win.left.calibrate_eyes_btn.click()
assert win.store.thresholds[2:] == (0.1, 0.15) and win.store.thresholds[:2] == (11.0, 33.0)
assert load_thresholds() == (11.0, 33.0, 0.1, 0.15)          # gravado em disco
print("8b. calibração aplicada: estado + disco: OK")

# ---- 9. fechar a janela para os controladores e fecha o banco sem erro
win.close()
try:
    win.db.conn.execute("SELECT 1")
    raise SystemExit("o banco deveria estar fechado")
except Exception as exc:
    assert "closed" in str(exc).lower()
print("9. closeEvent: controladores parados e banco fechado: OK")
print("WINDOW PATHS OK")
os._exit(0)
