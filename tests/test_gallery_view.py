"""GalleryView (grade + filmstrip) em modo offscreen. python -m tests.test_gallery_view"""
import os
import sys
import tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_gal_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from app.config import load_thresholds
from app.database import Database
from app.gallery import BADGE_ROLE, DECISION_ROLE
from app.gallery_view import KEY_ROLE, GalleryView
from app.presentation import decision_color
from app.store import PhotoStore

app = QApplication(sys.argv)
db = Database(tmp / "g.sqlite3")
store = PhotoStore(db, load_thresholds())


def photo(i, taken, phash, decision="Pendente", sharp=120.0):
    th = tmp / f"t{i}.jpg"
    Image.new("RGB", (60, 40), (i * 30 % 255, 90, 120)).save(th)
    rec = {"key": f"k{i}", "stem": f"P{i}", "display_name": f"P{i}", "analysis_path": f"/f/P{i}.jpg",
           "file_mtime": 1.0, "file_size": 1, "sharpness_score": sharp, "thumb_path": str(th),
           "face_count": 0, "ear_min": None, "taken_at": taken, "phash": phash,
           "decision": decision, "decision_source": None, "decision_reason": None, "eyes_flag": None}
    db.upsert_analysis(rec); db.commit()
    return rec


# P1/P2 numa sequência (1 s de intervalo, mesmo hash); P3..P5 isoladas; P6 fora de ordem no dicionário
recs = [photo(1, "2026-12-07T10:00:00.000", "ff" * 8, sharp=100.0), photo(2, "2026-12-07T10:00:01.000", "ff" * 8, sharp=140.0),
        photo(3, "2026-12-07T10:05:00.000", "0f" * 8, "Aprovada"), photo(4, "2026-12-07T10:06:00.000", "f0" * 8, "Rejeitada"),
        photo(5, "2026-12-07T10:07:00.000", "aa" * 8, "Aprovada"), photo(6, "2026-12-07T09:59:00.000", "55" * 8)]
store.scanned = [dict(r) for r in recs]
store.records_by_key = {r["key"]: dict(r) for r in recs}

g = GalleryView(store)
sel, act, counts = [], [], []
g.keySelected.connect(sel.append)
g.keyActivated.connect(act.append)
g.countsChanged.connect(lambda s, t: counts.append((s, t)))

# ---- 1. refresh: ordem de captura, grade e faixa espelhadas, primeira foto selecionada
g.refresh()
order = [g.grid.item(i).data(KEY_ROLE) for i in range(g.grid.count())]
assert order == ["k6", "k1", "k2", "k3", "k4", "k5"], order
assert [g.filmstrip.item(i).data(KEY_ROLE) for i in range(g.filmstrip.count())] == order
assert sel[-1] == "k6" and g.current_key == "k6" and counts[-1] == (6, 6)
print("1. refresh: ordem de captura, grade/faixa espelhadas, seleção inicial: OK")

# ---- 2. sequência detectada e destaque marcado
b1 = g.items_by_key["k1"].data(BADGE_ROLE); b2 = g.items_by_key["k2"].data(BADGE_ROLE)
assert b1 == "S1 · 1/2" and b2 == "S1 · 2/2 ★", (b1, b2)
assert g.items_by_key["k3"].data(BADGE_ROLE) == ""
print("2. badges de sequência e destaque: OK")

# ---- 3. filtro
g.set_filter("Aprovadas")
assert g.visible_keys() == ["k3", "k5"] and counts[-1] == (2, 6)
assert g.items_by_key["k1"].isHidden() and g.filmstrip_items_by_key["k1"].isHidden()
g.set_filter("Todas")
assert len(g.visible_keys()) == 6 and counts[-1] == (6, 6)
print("3. filtro esconde na grade e na faixa e emite contagem: OK")

# ---- 4. seleção por clique: emite UMA vez e sincroniza a faixa (sem laço)
sel.clear()
g.grid.setCurrentItem(g.items_by_key["k3"])
assert sel == ["k3"] and g.current_key == "k3"
assert g.filmstrip.currentItem().data(KEY_ROLE) == "k3"
sel.clear()
g.filmstrip.setCurrentItem(g.filmstrip_items_by_key["k4"])
assert sel == ["k4"] and g.grid.currentItem().data(KEY_ROLE) == "k4"
print("4. seleção sincronizada entre grade e faixa, sem emissões duplicadas: OK")

# ---- 5. navegação com limites
g.select_key("k6")
g.step_visible(-1); assert g.current_key == "k6"
g.step_visible(1); assert g.current_key == "k1"
g.select_key("k5")
g.step_visible(1); assert g.current_key == "k5"
g.set_filter("Aprovadas")
g.select_key("k1")                                   # oculta pelo filtro: não muda a seleção da grade
g.set_filter("Todas")
print("5. step_visible respeita os limites: OK")

# ---- 6. refresh preserva a seleção se ainda visível; senão cai na primeira visível
g.select_key("k3")
g.refresh(); assert g.current_key == "k3"
g.set_filter("Rejeitadas")
g.refresh(); assert g.current_key == "k4"            # k3 não é mais visível
g.set_filter("Todas"); g.refresh()
print("6. refresh mantém ou realoca a seleção: OK")

# ---- 7. só chaves: recriar os dicionários (como load_folder) não quebra a galeria
store.records_by_key = {k: dict(v) for k, v in store.records_by_key.items()}
g.select_key("k2")
g.refresh()
assert g.current_key == "k2" and g.items_by_key["k2"].data(KEY_ROLE) == "k2"
sel.clear(); g.select_key("nao-existe"); assert sel == [] and g.current_key == "k2"
print("7. galeria guarda chaves, não dicionários: OK")

# ---- 8. refresh_item: cartão e cor da faixa acompanham a decisão
store.set_decision("k5", "Rejeitada")
g.refresh_item("k5")
assert g.items_by_key["k5"].data(DECISION_ROLE) == "Rejeitada" and "Rejeitada" in g.items_by_key["k5"].text()
assert g.filmstrip_items_by_key["k5"].foreground().color() == QColor(decision_color("Rejeitada"))
print("8. refresh_item atualiza cartão e faixa: OK")

# ---- 9. duplo clique
g.grid.itemDoubleClicked.emit(g.items_by_key["k4"])
assert act == ["k4"]
print("9. duplo clique emite keyActivated: OK")
# ---- 10. navegação por sequências direto na GalleryView
g.set_filter("Todas")
g.select_key("k3"); g.jump_sequence(1);  assert g.current_key == "k1"     # avulsa -> início da única sequência
g.select_key("k3"); g.jump_sequence(-1); assert g.current_key == "k1"     # (única: início = fim)
g.select_key("k2"); g.jump_sequence(1);  assert g.current_key == "k1"     # dá a volta na mesma sequência
g.select_key("k1"); g.jump_to_best_in_group(); assert g.current_key == "k2"   # k2 é a mais nítida (140)
g.select_key("k5"); g.jump_to_best_in_group(); assert g.current_key == "k5"   # avulsa: não muda
g.set_filter("Rejeitadas"); g.select_key("k4")
sel.clear(); g.jump_sequence(1); assert sel == []                          # nenhuma sequência visível: não faz nada
g.set_filter("Todas")
print("10. jump_sequence / jump_to_best_in_group na GalleryView: OK")
print("GALLERY VIEW OK")
