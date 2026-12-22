"""Etapa 5 — dado externo (nome de arquivo, EXIF, erro, caminho) nunca é interpretado como HTML.
Varre TODOS os QLabel da janela depois de um fluxo real com nomes hostis. python -m tests.test_plaintext"""
import os
import sys

from tests._helpers import HOSTILE_TEXTS, isolate_appdata, wait_until

tmp = isolate_appdata("curator_plain_")

import cv2
import numpy as np
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox

import app.dialogs as dialogs
import app.main as m
from app.ingest_dialog import IngestDialog
from app.sequence_compare import SequenceCompareView

app = QApplication(sys.argv)
m.AnalysisWorker.__init__.__defaults__ = (2,)
QMessageBox.information = staticmethod(lambda *a, **k: None)
QMessageBox.warning = staticmethod(lambda *a, **k: None)
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)   # nunca bloquear
dialogs.ContentDialog.exec = lambda self: 0

MARK = "boom"
# O Windows não permite < > em nomes: os arquivos têm nomes comuns e os nomes hostis entram nos registros em memória.
HOSTILE_FOLDER = os.name != "nt"
folder = tmp / ("ensaio <i>raw" if HOSTILE_FOLDER else "ensaio raw")    # a própria pasta também é "dado externo"
NAMES = {"f1": "<b>boom", "f2": "x<img src=y>boom", "f3": "a&amp;boom"}
folder.mkdir()
for i, name in enumerate(NAMES, 1):
    img = cv2.resize(np.random.default_rng(i).integers(0, 255, (60, 90, 3), dtype=np.uint8), (900, 600),
                     interpolation=cv2.INTER_NEAREST)
    Image.fromarray(img).save(folder / f"{name}.JPG", quality=90)


def audit(root, where):
    """Todo QLabel que mostra o marcador: ou é PlainText com o texto literal, ou está escapado. Nunca cru em AutoText/Rich."""
    bad = []
    for lb in root.findChildren(QLabel):
        text = lb.text()
        if MARK not in text:
            continue
        raw_tag = "<b>boom" in text or "<img src=y>boom" in text or "<i>raw" in text
        if lb.textFormat() == Qt.TextFormat.PlainText:
            continue                                      # literal: seguro
        if raw_tag:
            bad.append((lb.objectName() or type(lb).__name__, lb.textFormat().name, text[:80]))
    assert not bad, f"{where}: rótulos que interpretariam HTML de dado externo: {bad}"


win = m.MainWindow(); win.show(); win.resize(1400, 900)

# ---- 1. pasta com nome hostil + análise real: barra de status, rótulo da pasta, detalhes, lupa
win.load_folder(str(folder))
assert len(win.store.scanned) == 3
for item in win.store.scanned:
    item["display_name"] = NAMES[item["stem"]]
win.start_analysis()
statuses = []
orig = win._set_status
win._set_status = lambda t: (statuses.append(t), orig(t))[1]
wait_until(lambda: win.worker is None)
assert len(win.store.records_by_key) == 3 and any(MARK in s for s in statuses), statuses
assert win.status.textFormat() == Qt.TextFormat.PlainText and win.top.folder_label.textFormat() == Qt.TextFormat.PlainText
assert not HOSTILE_FOLDER or "<i>raw" in win.top.folder_label.text()     # aparece literal, como digitado
for key in list(win.store.records_by_key):
    win.gallery.select_key(key)
    app.processEvents()
    audit(win, "janela principal")
assert any(MARK in lb.text() for lb in win.findChildren(QLabel)), "o teste não exercitou nenhum rótulo com o marcador"
print("1. status, pasta, detalhes e lupa com nomes hostis: OK")

# ---- 2. comparação de sequência (rótulo era HTML com display_name cru) e cartões escapados
recs = {k: dict(r, group_id=1, group_size=3, group_pos=i + 1) for i, (k, r) in enumerate(win.store.records_by_key.items())}
seq = SequenceCompareView(); seq.resize(900, 400)
first = next(iter(recs))
seq.rebuild(first, list(recs.values()), recs)
audit(seq, "sequência")
metas = [lb.text() for lb in seq.findChildren(QLabel) if MARK in lb.text()]
assert metas and all("&lt;" in t or "&amp;" in t for t in metas if "boom" in t and ("<" in t or "&" in t)), metas
assert not any("<img src=y>" in t for t in metas), metas
print("2. SequenceCompareView escapa display_name: OK")

# ---- 3. diálogos: ingestão (nome do projeto digitado) e QMessageBox com texto hostil
dlg = win._build_ingest_dialog()
dlg.rb_new.setChecked(True)
dlg.name_edit.setText("Maria <b>& João")
dlg.tipo_edit.setText("<i>externo")
dlg._update()
pv = dlg.preview.text()
assert "<b>" not in pv and "<i>" not in pv, pv            # a marcação digitada não vira HTML (fica escapada ou é removida)
dlg.stage_label.setText("copiando <b>boom.ARW")
assert dlg.stage_label.textFormat() == Qt.TextFormat.PlainText and "<b>boom" in dlg.stage_label.text()
assert dlg.card_info.textFormat() == Qt.TextFormat.PlainText

shown = []
real_exec = QMessageBox.exec
QMessageBox.exec = lambda self: (shown.append((self.textFormat(), self.text())), QMessageBox.StandardButton.Yes)[1]
for text in HOSTILE_TEXTS:
    shown.clear()
    win.notify("warning", "t", f"erro em {text}")
    if dialogs.might_be_rich(text):
        assert shown and shown[0][0] == Qt.TextFormat.PlainText and text in shown[0][1], (text, shown)
    else:
        assert not shown                                               # sem marcação: caminho estático normal
    shown.clear()
    assert win.confirm("t", f"mover {text}?") is True                  # ambos os caminhos respondem Sim nos fakes
    if dialogs.might_be_rich(text):
        assert shown and shown[0][0] == Qt.TextFormat.PlainText
assert dialogs.might_be_rich("<b>x") and dialogs.might_be_rich("</p>") and not dialogs.might_be_rich("a & b < 3 e 5 > 2")
QMessageBox.exec = real_exec
print("3. ingestão e QMessageBox forçados a PlainText quando há marcação: OK")

# ---- 4. viewer e visualizadores de texto
from app.viewer import PhotoViewer  # noqa: E402

keys = list(win.store.records_by_key)
idx = next(i for i, k in enumerate(keys) if win.store.records_by_key[k]["display_name"] == "<b>boom")
viewer = PhotoViewer(keys, idx, win.store.records_by_key, win.store.thresholds, win)
viewer._show(idx)
t = viewer.info.text()
assert "<b>&lt;b&gt;boom</b>" in t and "<img" not in t.replace("&lt;img", ""), t       # escapado dentro do HTML do viewer
cd = dialogs.ContentDialog("t", "<b>boom</b> <script>x</script>", win)
assert cd.viewer.toPlainText() == "<b>boom</b> <script>x</script>" and "<script>" not in cd.viewer.toHtml().replace("&lt;script&gt;", "")
print("4. viewer e ContentDialog: HTML escapado/literal: OK")
win.close()
print("PLAINTEXT OK")
