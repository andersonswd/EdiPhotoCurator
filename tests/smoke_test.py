"""Teste de fumaça com imagens sintéticas. Rode:  python -m tests.smoke_test"""
import os
import sys
import tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_test_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np
from PIL import Image

from app.calibration import suggest_thresholds
from app.config import ANALYSIS_VERSION
from app.core import analyze_one
from app.grouping import assign_groups
from app.scanner import scan_folder


def make_scene(seed, w=3000, h=2000):
    rng = np.random.default_rng(seed)
    img = rng.integers(0, 255, (h // 8, w // 8, 3), dtype=np.uint8)
    img = cv2.resize(img, (w, h), interpolation=cv2.INTER_NEAREST)
    cv2.putText(img, "EDI", (300, 900), cv2.FONT_HERSHEY_SIMPLEX, 12, (255, 255, 255), 25)
    return img


def save(img, path, when=None, orientation=None, subsec="000"):
    exif = Image.Exif()
    if orientation:
        exif[0x0112] = orientation
    if when:
        exif[0x0110] = "ILCE-7M3"
        sub = exif.get_ifd(0x8769)
        sub[0x9003] = when
        sub[0x9291] = subsec
        sub[0x829A] = 1 / 250
        sub[0x829D] = 2.8
        sub[0x8827] = 400
    Image.fromarray(img).save(path, quality=92, exif=exif)


photos = tmp / "ensaio" / "sub"
photos.mkdir(parents=True)
base = make_scene(1)
save(base, photos / "IMG_0001.JPG", "2026:12:07 10:00:00", orientation=6, subsec="10")
save(cv2.GaussianBlur(base, (0, 0), 1.5), photos / "IMG_0002.JPG", "2026:12:07 10:00:01", orientation=6, subsec="40")
save(cv2.GaussianBlur(base, (0, 0), 9), photos / "IMG_0003.JPG", "2026:12:07 10:00:02", orientation=6, subsec="70")
save(make_scene(2), photos / "IMG_0100.JPG", "2026:12:07 10:30:00")
save(cv2.GaussianBlur(make_scene(3), (0, 0), 10), photos / "IMG_0200.jpeg")
(photos / "IMG_0300.ARW").write_bytes(b"not a raw")      # deve falhar sem derrubar tudo
(photos / "IMG_0100.ARW").write_bytes(b"not a raw")      # RAW pareado com JPEG: JPEG vence

recs = scan_folder(str(tmp / "ensaio"))
print("scan:", [(r["display_name"], bool(r["raw_path"]), bool(r["jpeg_path"])) for r in recs])
assert len(recs) == 6, len(recs)

results = {}
for r in recs:
    try:
        results[r["key"]] = {**r, **analyze_one(r)}
    except Exception as exc:
        print("falhou (esperado só para IMG_0300):", r["display_name"], "->", type(exc).__name__)
assert len(results) == 5
by = {v["display_name"]: v for v in results.values()}
for n in sorted(by):
    v = by[n]
    print(f'{n}: nitidez={v["sharpness_score"]:.1f} global={v["sharp_global"]:.1f} '
          f'taken={v["taken_at"]} iso={v.get("iso")} t={v.get("shutter_s")} thumb={Path(v["thumb_path"]).exists()}')
assert by["IMG_0001"]["sharpness_score"] > by["IMG_0002"]["sharpness_score"] > by["IMG_0003"]["sharpness_score"]
assert by["IMG_0100"]["sharpness_score"] > by["IMG_0200"]["sharpness_score"] * 5
assert by["IMG_0001"]["taken_at"].startswith("2026-12-07T10:00:00.100")
assert by["IMG_0001"]["face_count"] == 0 and by["IMG_0001"]["analysis_version"] == ANALYSIS_VERSION

# miniatura respeita orientação EXIF (cena original é paisagem; orientation=6 -> retrato)
tw, th = Image.open(by["IMG_0001"]["thumb_path"]).size
print("thumb IMG_0001 (esperado retrato):", tw, th)
assert th > tw

ordered = assign_groups(list(by.values()))
sizes = {r["display_name"]: (r["group_id"], r["group_size"], r["is_best"]) for r in ordered}
print("grupos:", sizes)
assert sizes["IMG_0001"][1] == 3 and sizes["IMG_0001"][2] and not sizes["IMG_0003"][2]
assert sizes["IMG_0100"][1] == 1

rows = [(s, "Rejeitada") for s in (5, 8, 10, 12, 15, 18, 20, 22, 25, 28, 30)] + \
       [(s, "Aprovada") for s in (60, 70, 80, 90, 100, 120, 140, 160, 200, 250, 300)]
cal = suggest_thresholds(rows)
print("calibração:", cal)
assert cal and cal["mode"] == "separado" and 30 < cal["low"] < cal["high"] < 60
assert suggest_thresholds(rows[:5]) is None

# ---- olhos: rosto real de teste (domínio público, NASA) + olhos "fechados" sintéticos ----
import json, sqlite3
from app.eyes import EyeAnalyzer
from app.calibration import suggest_ear
from app.database import Database

ea = EyeAnalyzer()
face = np.asarray(Image.open(Path(__file__).parent / "data" / "face_test.jpg").convert("RGB")).copy()
r_open = ea.analyze(face, cv2.cvtColor(face, cv2.COLOR_RGB2GRAY))
print("rosto aberto:", r_open["face_count"], round(r_open["ear_min"], 3))
assert r_open["face_count"] == 1 and 0.17 < r_open["ear_min"] < 0.45
faces = json.loads(r_open["faces_json"])
assert len(faces[0]["eyes"]) == 2 and all(0 <= v <= 1 for v in faces[0]["eyes"][0])

H, W = face.shape[:2]
closed = face.copy()
for e in faces[0]["eyes"]:
    x0, y0, x1, y1 = int(e[0] * W), int(e[1] * H), int(e[2] * W), int(e[3] * H)
    skin = face[y1 + 6:y1 + 14, x0:x1].reshape(-1, 3).mean(0)
    cx, cy, ax, ay = (x0 + x1) // 2, (y0 + y1) // 2, (x1 - x0) // 2 - 1, (y1 - y0) // 2 - 1
    mask = np.zeros((H, W), np.uint8)
    cv2.ellipse(mask, (cx, cy), (ax, ay), 0, 0, 360, 255, -1)
    mask = cv2.GaussianBlur(mask, (0, 0), 1.5)[..., None] / 255.0
    closed = (closed * (1 - mask) + np.broadcast_to(skin, (H, W, 3)) * mask).astype(np.uint8)
    cv2.ellipse(closed, (cx, cy + 2), (ax - 3, 3), 0, 0, 180, (70, 45, 35), 1)
r_closed = ea.analyze(closed)
print("olhos pintados fechados:", round(r_closed["ear_min"], 3))
assert r_closed["ear_min"] < r_open["ear_min"] - 0.01
assert ea.analyze(make_scene(7, 800, 600))["face_count"] == 0     # sem rosto

# calibração de olhos
rows = [(e, True) for e in (0.05, 0.07, 0.08, 0.10, 0.12, 0.13)] + \
       [(e, False) for e in (0.22, 0.24, 0.25, 0.26, 0.27, 0.28, 0.29, 0.30, 0.31, 0.33)]
ce = suggest_ear(rows)
print("calibração olhos:", ce)
assert ce and 0.13 < ce["closed"] < 0.22 and ce["squint"] > ce["closed"]
assert suggest_ear(rows[:3]) is None

# migração de um banco da 0.2 (sem colunas novas)
old = tmp / "old.sqlite3"
con = sqlite3.connect(old)
con.execute("CREATE TABLE photos (key TEXT PRIMARY KEY, stem TEXT, analysis_path TEXT, raw_path TEXT,"
            " jpeg_path TEXT, file_mtime REAL, file_size INTEGER, sharpness_score REAL, sharp_global REAL,"
            " bright_mean REAL, clip_high REAL, clip_low REAL, taken_at TEXT, shutter_s REAL, aperture REAL,"
            " iso INTEGER, focal_mm REAL, camera TEXT, lens TEXT, phash TEXT, thumb_path TEXT,"
            " decision TEXT DEFAULT 'Pendente', updated_at TEXT DEFAULT CURRENT_TIMESTAMP)")
con.execute("INSERT INTO photos (key, decision) VALUES ('k', 'Aprovada')")
con.commit(); con.close()
dbm = Database(old)
row = dbm.get_many(["k"])["k"]
assert row["decision"] == "Aprovada" and row["analysis_version"] is None and "eyes_flag" in row
dbm.save_eyes_flag("k", "closed")
assert dbm.get_many(["k"])["k"]["eyes_flag"] == "closed"
dbm.close()
print("migração do banco 0.2: OK")

# ---- interface + análise paralela real (processos) ----
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from app.main import MainWindow

app = QApplication(sys.argv)
win = MainWindow()
win.load_folder(str(tmp / "ensaio"))
assert len(win.store.scanned) == 6 and win.top.analyze_btn.isEnabled()
win.worker_workers = 2
import app.main as m
m.AnalysisWorker.__init__.__defaults__ = (2,)  # 2 processos no teste
win.start_analysis()
timer = QTimer(); timer.setInterval(100)
timer.timeout.connect(lambda: app.quit() if win.worker is None else None)
timer.start()
QTimer.singleShot(120000, app.quit)
app.exec()
timer.stop()
print("após análise:", len(win.store.records_by_key), "erros:", win.errors)
assert len(win.store.records_by_key) == 5 and len(win.errors) == 1
assert win.gallery.grid.count() == 5

# decisão persiste e volta ao reabrir a pasta (sem reanalisar)
win.gallery.grid.setCurrentRow(0)
win.set_decision("Aprovada")
key0 = win.gallery.current_key
win2 = MainWindow()
win2.load_folder(str(tmp / "ensaio"))
assert win2.store.records_by_key[key0]["decision"] == "Aprovada"
assert len(win2.store.pending(win2.top.reanalyze_box.isChecked())) == 1  # só o ARW corrompido continua pendente
print("decisão persistida e cache reaproveitado: OK")

# filtros
win.left.filter_box.setCurrentText("Melhor de cada sequência")
assert len(win.gallery.visible_keys()) == 3, win.gallery.visible_keys()

# visualizador
win.left.filter_box.setCurrentText("Todas")
from app.viewer import PhotoViewer
keys = win.gallery.visible_keys()
viewer = PhotoViewer(keys, 0, win.store.records_by_key, win.store.thresholds, win)
viewer.decision_requested.connect(win.set_decision_for_key)
viewer.show()
QTest.keyClick(viewer, Qt.Key.Key_R)      # rejeita e avança
assert win.store.records_by_key[keys[0]]["decision"] == "Rejeitada" and viewer.index == 1
QTest.keyClick(viewer, Qt.Key.Key_Z)      # 100%
QTest.keyClick(viewer, Qt.Key.Key_F)
QTest.keyClick(viewer, Qt.Key.Key_Left)
assert viewer.index == 0
pm, is_preview = viewer._get_pixmap(keys[0])
print("viewer pixmap:", pm.width(), "x", pm.height(), "preview RAW:", is_preview)
assert pm.height() > pm.width()          # orientação aplicada pelo Qt
rec0 = win.store.records_by_key[keys[0]]
rec0["faces_json"] = r_open["faces_json"]
viewer._show(0)
assert len(viewer.view._overlays) == 3        # 2 caixas de olho + 1 texto EAR
viewer.eyes_flag_requested.connect(win.set_eyes_flag_for_key)
QTest.keyClick(viewer, Qt.Key.Key_C)
# (antes terminava em "or True", o que tornava a verificação vazia) sem EAR medido, a marca C não entra na calibração
assert rec0["eyes_flag"] == "closed" and win.db.eye_calibration_rows() == []
QTest.keyClick(viewer, Qt.Key.Key_O)
assert not viewer.view._overlays[0].isVisible()
win.left.filter_box.setCurrentText("Olhos fechados (suspeita)")
assert keys[0] in win.gallery.visible_keys()
print("TUDO OK")
os._exit(0)
