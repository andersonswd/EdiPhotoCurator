"""Caracterização (passo 4): detalhes, lupa, comparação de sequências e navegação por sequências.
Descreve o comportamento da janela principal ANTES e DEPOIS da extração. python -m tests.test_details_lupa_seq"""
import json
import os
import sys
import tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_dls_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np
from PIL import Image
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

import app.main as m
from app import presentation
from app.config import load_thresholds
from app.presentation import decision_color

summary_line = getattr(presentation, "summary_line", None) or getattr(m, "_summary_line")

# ------------------------------------------------------------------ fotos: 2 rajadas + 1 avulsa
folder = tmp / "ensaio" / "01 RAW"
folder.mkdir(parents=True)
rng = np.random.default_rng(11)


def base_img(seed):
    r = np.random.default_rng(seed)
    return cv2.resize(r.integers(0, 255, (60, 90, 3), dtype=np.uint8), (900, 600), interpolation=cv2.INTER_NEAREST)


b1, b2, b3 = base_img(1), base_img(2), base_img(3)
spec = [  # nome, imagem, deslocamento de horário (s)
    ("DSC00001", b1, 0), ("DSC00002", cv2.GaussianBlur(b1, (0, 0), 0.8), 1), ("DSC00003", cv2.GaussianBlur(b1, (0, 0), 1.6), 2),
    ("DSC00004", b2, 300), ("DSC00005", cv2.GaussianBlur(b2, (0, 0), 0.8), 301),
    ("DSC00006", b3, 900),
]
T0 = 1_780_000_000
for name, img, off in spec:
    p = folder / f"{name}.JPG"
    Image.fromarray(img).save(p, quality=92)
    os.utime(p, (T0 + off, T0 + off))

QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)

app = QApplication(sys.argv)
m.AnalysisWorker.__init__.__defaults__ = (2,)
win = m.MainWindow(); win.show(); win.resize(1400, 900)


def wait(cond, ms=90000):
    loop = QEventLoop(); t = QTimer(); t.setInterval(50)
    t.timeout.connect(lambda: loop.quit() if cond() else None); t.start()
    QTimer.singleShot(ms, loop.quit); loop.exec(); t.stop()


win.load_folder(str(folder))
win.start_analysis(); wait(lambda: win.worker is None)
assert len(win.store.records_by_key) == 6, win.errors
K = {r["display_name"]: r["key"] for r in win.store.records_by_key.values()}
rec = lambda n: win.store.records_by_key[K[n]]

# sanidade do cenário: duas sequências e uma avulsa, destaque = foto mais nítida
assert rec("DSC00001")["group_id"] == rec("DSC00002")["group_id"] == rec("DSC00003")["group_id"] is not None
assert rec("DSC00004")["group_id"] == rec("DSC00005")["group_id"] != rec("DSC00001")["group_id"]
assert rec("DSC00006").get("group_id") is None and rec("DSC00001")["is_best"] and not rec("DSC00002")["is_best"]
print("0. cenário: 2 sequências + 1 avulsa, destaque = mais nítida: OK")

TH = load_thresholds()

# ---------------------------------------------------------------- A. detalhes
win.gallery.select_key(K["DSC00006"])
assert win.details.detail_title.text() == "DSC00006"
assert win.left.seq_nav.info_label.text() == "Foto avulsa (fora de sequência)"
assert win.details.decision_origin_label.text() == "Decisão atual: Pendente · SEM DECISÃO HUMANA"
assert all(b.isEnabled() for b in win.details.action_buttons)
assert "Arquivo sem metadado de ponto AF" in win.details.summary_box.text() and "Nitidez provável." in win.details.summary_box.text()
assert "JPEG:" in win.details.detail_info.text()
win.details.vlm_panel.toPlainText().startswith("Esta fotografia ainda não foi avaliada")
print("A. detalhes de foto avulsa: título, sequência, origem, botões, resumo: OK")

# ---------------------------------------------------------------- B. origem da decisão
win.set_decision("Aprovada")
assert win.details.decision_origin_label.text() == "Decisão atual: Aprovada · DECISÃO HUMANA"
cases = {"auto": "TRIAGEM AUTOMÁTICA (heurística)", "vlm": "IA LOCAL (VLM)", "legacy": "HISTÓRICO 0.10 (origem não verificável)",
         None: "HISTÓRICO ANTIGO (origem não registrada)"}
for src, label in cases.items():
    win.store.apply_states({K["DSC00006"]: ["Rejeitada", src, "motivo-x", None]})
    win._update_details_for_key(K["DSC00006"])
    assert win.details.decision_origin_label.text() == f"Decisão atual: Rejeitada · {label}", win.details.decision_origin_label.text()
    if src == "auto":
        assert "[Decisão AUTOMÁTICA, não revisada: motivo-x]" in win.details.summary_box.text()
win.store.apply_states({K["DSC00006"]: ["Pendente", None, None, None]})
win._update_details_for_key(K["DSC00006"])
assert win.details.decision_origin_label.text() == "Decisão atual: Pendente · SEM DECISÃO HUMANA"
print("B. rótulo da origem da decisão (manual/auto/vlm/legado/antigo/sem): OK")

# ---------------------------------------------------------------- C. sequências nos detalhes
win.gallery.select_key(K["DSC00002"])
assert win.left.seq_nav.info_label.text() == "Sequência #1: foto 2 de 3"
assert "Parte da sequência #1 (2/3)." in win.details.summary_box.text()
win.gallery.select_key(K["DSC00001"])
assert win.left.seq_nav.info_label.text() == "Sequência #1: foto 1 de 3 (Destaque)"
assert "Destaque da sequência #1 (1/3)." in win.details.summary_box.text()
print("C. informação de sequência/destaque nos detalhes: OK")

# ---------------------------------------------------------------- D. _summary_line (função pura)
base = {"display_name": "x", "sharpness_score": 100.0, "decision": "Pendente"}
assert "Possível olho fechado" in summary_line({**base, "face_count": 1, "ear_min": 0.01}, TH)
assert "Olho semicerrado" in summary_line({**base, "face_count": 1, "ear_min": (TH[2] + TH[3]) / 2}, TH)
assert "Olhos abertos." in summary_line({**base, "face_count": 1, "ear_min": 0.4}, TH)
assert "Foco AF fora do rosto." in summary_line({**base, "focus_x": 0.5, "focus_on_face": 0}, TH)
assert "Ponto de foco AF sem nitidez." in summary_line({**base, "focus_x": 0.5, "focus_sharpness": 0.1}, TH)
assert "Foco AF travado no rosto." in summary_line({**base, "focus_x": 0.5, "focus_on_face": 1, "focus_sharpness": 99}, TH)
assert "Nitidez baixa na região analisada." in summary_line({**base, "sharpness_score": 0.5}, TH)
assert "Nitidez intermediária (revisar)." in summary_line({**base, "sharpness_score": (TH[0] + TH[1]) / 2}, TH)
assert summary_line({}, TH) == "Aguardando análise técnica."
print("D. resumo técnico (olhos, AF, nitidez): OK")

# ---------------------------------------------------------------- E. modo de trabalho
win.set_work_mode(1)
assert win.center_stack.currentIndex() == 1 and win.top.mode_lupa_btn.isChecked() and not win.top.mode_grid_btn.isChecked()
win.set_work_mode(2)
assert win.center_stack.currentIndex() == 2 and win.top.mode_seq_btn.isChecked() and not win.top.mode_lupa_btn.isChecked()
win.set_work_mode(0)
assert win.center_stack.currentIndex() == 0 and win.top.mode_grid_btn.isChecked()
print("E. alternar grade/lupa/sequência: OK")

# ---------------------------------------------------------------- F. lupa
win.gallery.select_key(K["DSC00003"])
win.set_work_mode(1)
pm = win.lupa.canvas.pixmap()
assert pm is not None and not pm.isNull()
assert pm.width() <= win.lupa.canvas.width() and pm.height() <= win.lupa.canvas.height()
assert decision_color("Pendente").lower() in win.lupa.canvas.styleSheet().lower()
win.set_decision("Aprovada")
assert decision_color("Aprovada").lower() in win.lupa.canvas.styleSheet().lower()
# sobreposições: foco AF + olhos desenhados quando ligadas
r3 = rec("DSC00003")
r3.update(focus_x=0.5, focus_y=0.5, focus_w=0.2, focus_h=0.2, focus_on_face=0,
          faces_json=json.dumps([{"ear": 0.3, "ear_each": [0.3, 0.05], "box": [0.3, 0.2, 0.7, 0.8],
                                  "eyes": [[0.35, 0.3, 0.45, 0.36], [0.55, 0.3, 0.65, 0.36]]}]))
win.top.show_overlays_btn.setChecked(False); win.lupa.refit()
off = win.lupa.canvas.pixmap().toImage()
win.top.show_overlays_btn.setChecked(True)             # o próprio botão chama _fit_lupa
on = win.lupa.canvas.pixmap().toImage()
assert off.size() == on.size() and off != on, "as sobreposições deveriam alterar a imagem"
print("F. lupa: pixmap cabe na área, borda segue a decisão, sobreposições AF/olhos: OK")
# redimensionar a janela na lupa reencaixa a foto
win.resize(1100, 800); QApplication.processEvents()
pm2 = win.lupa.canvas.pixmap()
assert pm2.width() <= win.lupa.canvas.width() and pm2.height() <= win.lupa.canvas.height()
print("F2. lupa reencaixa ao redimensionar a janela: OK")

# ---------------------------------------------------------------- G. comparação de sequências
win.gallery.select_key(K["DSC00002"])
win.set_work_mode(2)
assert win.seq_view.header.text() == "Sequência #1 — 3 fotos (★ = maior nitidez)"
assert win.seq_view.cards_layout.count() == 3
cards = [win.seq_view.cards_layout.itemAt(i).widget() for i in range(3)]
assert sum("#ffffff" in c.styleSheet() for c in cards) == 1           # só a selecionada tem borda branca
assert "DESTAQUE" in cards[0].findChildren(type(win.seq_view.header))[1].text()
pick = [b for b in cards[2].findChildren(QPushButton) if b.text() == "Selecionar e Aprovar"][0]
pick.click()
assert win.gallery.current_key == K["DSC00003"] and rec("DSC00003")["decision"] == "Aprovada"
assert win.seq_view.cards_layout.count() == 3                               # reconstruiu (modo sequência)
win.gallery.select_key(K["DSC00006"])
assert win.seq_view.header.text() == "Esta foto não faz parte de uma sequência agrupada." and win.seq_view.cards_layout.count() == 0
win.set_work_mode(0)
print("G. comparação: cabeçalho, cartões, seleção em branco, 'Selecionar e Aprovar', foto avulsa: OK")

# ---------------------------------------------------------------- H. navegação entre sequências
g1, g2 = K["DSC00001"], K["DSC00004"]
win.gallery.select_key(K["DSC00006"]); win.gallery.jump_sequence(1);  assert win.gallery.current_key == g1     # avulsa -> 1ª sequência
win.gallery.select_key(K["DSC00006"]); win.gallery.jump_sequence(-1); assert win.gallery.current_key == g2     # avulsa -> última
win.gallery.select_key(K["DSC00002"]); win.gallery.jump_sequence(1);  assert win.gallery.current_key == g2
win.gallery.select_key(K["DSC00005"]); win.gallery.jump_sequence(1);  assert win.gallery.current_key == g1     # volta ao início
win.gallery.select_key(K["DSC00001"]); win.gallery.jump_sequence(-1); assert win.gallery.current_key == g2
win.gallery.select_key(K["DSC00003"]); win.gallery.jump_to_best_in_group(); assert win.gallery.current_key == g1
win.gallery.select_key(K["DSC00006"]); win.gallery.jump_to_best_in_group(); assert win.gallery.current_key == K["DSC00006"]
# no modo sequência, pular atualiza a comparação
win.set_work_mode(2); win.gallery.select_key(K["DSC00001"]); win.gallery.jump_sequence(1)
assert win.seq_view.header.text() == "Sequência #2 — 2 fotos (★ = maior nitidez)"
win.set_work_mode(0)
# o filtro limita as sequências navegáveis
win.set_decision_for_key(K["DSC00004"], "Aprovada")
win.left.filter_box.setCurrentText("Aprovadas")
assert win.gallery.visible_keys() == [K["DSC00003"], K["DSC00004"]], win.gallery.visible_keys()
win.gallery.select_key(K["DSC00004"]); win.gallery.jump_sequence(1)
assert win.gallery.current_key == K["DSC00003"]        # só a sequência 1 (DSC00003 aprovada) e a 2 estão visíveis
win.left.filter_box.setCurrentText("Todas")
print("H. navegar sequências (laço, avulsa, melhor do grupo, modo sequência, filtro): OK")
print("DETAILS LUPA SEQ OK")
os._exit(0)
