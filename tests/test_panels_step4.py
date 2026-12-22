"""Componentes extraídos no passo 4, sem a MainWindow. python -m tests.test_panels_step4"""
import json
import os
import sys
import tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_p4_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtWidgets import QApplication, QPushButton

from app.config import load_thresholds
from app.database import Database
from app.details_panel import DetailsPanel
from app.lupa_view import LupaView
from app.presentation import decision_color, decision_origin
from app.sequence_compare import SequenceCompareView
from app.sequence_nav_panel import SequenceNavPanel
from app.store import PhotoStore

app = QApplication(sys.argv)
TH = load_thresholds()

# ---- 1. DetailsPanel: texto, origem, botões; sinais de decisão
panel = DetailsPanel()
assert not any(b.isEnabled() for b in panel.action_buttons)                 # nada selecionado
rec = {"display_name": "IMG_1", "sharpness_score": 120.0, "decision": "Rejeitada", "decision_source": "auto",
       "decision_reason": "Muito sem nitidez", "jpeg_path": "/x/IMG_1.jpg", "raw_path": None}
panel.show_record(rec, TH)
assert panel.detail_title.text() == "IMG_1" and all(b.isEnabled() for b in panel.action_buttons)
assert "AUTOMÁTICA" in panel.summary_box.text() and "Muito sem nitidez" in panel.summary_box.text()
assert panel.decision_origin_label.text() == decision_origin(rec) == "Decisão atual: Rejeitada · TRIAGEM AUTOMÁTICA (heurística)"
assert "JPEG: /x/IMG_1.jpg" in panel.detail_info.text()
got = []
panel.decisionRequested.connect(got.append)
panel.openRequested.connect(lambda: got.append("abrir"))
panel.eyeClosedRequested.connect(lambda: got.append("olho-fechado"))
panel.eyeOpenRequested.connect(lambda: got.append("olho-aberto"))
for b in (panel.approve_btn, panel.reject_btn, panel.reset_btn, panel.open_btn, panel.eye_closed_btn, panel.eye_open_btn):
    b.click()
assert got == ["Aprovada", "Rejeitada", "Pendente", "abrir", "olho-fechado", "olho-aberto"], got
for src, txt in (("manual", "DECISÃO HUMANA"), ("vlm", "IA LOCAL (VLM)"), ("legacy", "HISTÓRICO 0.10"), (None, "HISTÓRICO ANTIGO")):
    assert txt in decision_origin({"decision": "Aprovada", "decision_source": src})
assert decision_origin({"decision": "Pendente"}).endswith("SEM DECISÃO HUMANA")
print("1. DetailsPanel: textos, origem da decisão, botões e sinais: OK")

# ---- 2. SequenceNavPanel
nav = SequenceNavPanel()
ev = []
nav.previousRequested.connect(lambda: ev.append("prev")); nav.nextRequested.connect(lambda: ev.append("next"))
nav.bestRequested.connect(lambda: ev.append("best"))
nav.prev_btn.click(); nav.next_btn.click(); nav.best_btn.click()
assert ev == ["prev", "next", "best"]
nav.show_record({"group_id": 3, "group_pos": 2, "group_size": 4, "is_best": True})
assert nav.info_label.text() == "Sequência #3: foto 2 de 4 (Destaque)"
nav.show_record({})
assert nav.info_label.text() == "Foto avulsa (fora de sequência)"
print("2. SequenceNavPanel: sinais e texto: OK")

# ---- 3. SequenceCompareView: constrói com o estado recebido (não guarda registros)
view = SequenceCompareView()
members = [{"key": f"k{i}", "display_name": f"P{i}", "group_id": 7, "is_best": i == 2, "sharpness_score": 10.0 * i,
            "decision": "Aprovada" if i == 3 else "Pendente"} for i in (1, 2, 3)]
others = {"key": "k9", "display_name": "P9", "group_id": None}
by_key = {r["key"]: r for r in members + [others]}
view.rebuild("k2", members + [others], by_key)
assert view.header.text() == "Sequência #7 — 3 fotos (★ = maior nitidez)" and view.cards_layout.count() == 3
cards = [view.cards_layout.itemAt(i).widget() for i in range(3)]
assert [("#ffffff" in c.styleSheet()) for c in cards] == [False, True, False]
assert decision_color("Aprovada") in cards[2].styleSheet()
picked = []
view.approveRequested.connect(picked.append)
[b for b in cards[0].findChildren(QPushButton) if b.text() == "Selecionar e Aprovar"][0].click()
assert picked == ["k1"]
view.rebuild("k9", members, by_key)
assert view.cards_layout.count() == 0 and "não faz parte" in view.header.text()
view.rebuild(None, members, by_key)
assert view.cards_layout.count() == 0
print("3. SequenceCompareView: cartões, seleção, sinal, foto avulsa/nula: OK")

# ---- 4. LupaView: guarda só a chave; consulta o store a cada redesenho
db = Database(tmp / "l.sqlite3")
store = PhotoStore(db, TH)
for i in (1, 2):
    p = tmp / f"L{i}.jpg"
    Image.new("RGB", (1200, 800), (30 * i, 90, 160)).save(p)
    store.records_by_key[f"k{i}"] = {"key": f"k{i}", "display_name": f"L{i}", "analysis_path": str(p),
                                     "decision": "Pendente"}
lupa = LupaView(store)
lupa.resize(700, 500); lupa.show(); app.processEvents()
lupa.set_key("k1"); lupa.load()
pm = lupa.canvas.pixmap()
assert pm is not None and not pm.isNull() and pm.width() <= lupa.canvas.width() and pm.height() <= lupa.canvas.height()
lupa.set_decision_style("Aprovada")
assert decision_color("Aprovada").lower() in lupa.canvas.styleSheet().lower()
# sobreposições dependem do que o STORE diz agora (dicionário recriado = sem referência velha)
store.records_by_key["k1"] = {**store.records_by_key["k1"], "focus_x": 0.5, "focus_y": 0.5, "focus_w": 0.2, "focus_h": 0.2,
                              "faces_json": json.dumps([{"ear": 0.3, "eyes": [[0.3, 0.3, 0.4, 0.36]]}])}
lupa.set_overlays(False); a = lupa.canvas.pixmap().toImage()
lupa.set_overlays(True);  b = lupa.canvas.pixmap().toImage()
assert a != b
store.records_by_key["k1"] = {k: v for k, v in store.records_by_key["k1"].items() if k not in ("focus_x", "faces_json")}
lupa.refit(); assert lupa.canvas.pixmap().toImage() == a                     # sem AF/olhos = sem desenho extra
lupa.resize(500, 400); app.processEvents()
assert lupa.canvas.pixmap().width() <= lupa.canvas.width()
# chave desconhecida e arquivo ausente não quebram
lupa.set_key("nao-existe"); lupa.load()
store.records_by_key["k2"]["analysis_path"] = str(tmp / "sumiu.jpg")
lupa.set_key("k2"); lupa.load()
# cache limitado
lupa.CACHE_SIZE = 3
for i in range(10):
    p = tmp / f"C{i}.jpg"; Image.new("RGB", (200, 100), (i * 20, 0, 0)).save(p)
    store.records_by_key[f"c{i}"] = {"key": f"c{i}", "display_name": f"C{i}", "analysis_path": str(p), "decision": "Pendente"}
    lupa.set_key(f"c{i}"); lupa.load()
assert len(lupa._cache) <= 4
print("4. LupaView: encaixe, borda, sobreposições, falhas e cache limitado: OK")
print("PANELS STEP4 OK")
