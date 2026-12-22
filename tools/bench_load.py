"""Mede abrir uma pasta grande: varredura, hidratação do banco e redesenho da galeria (dados sintéticos, em pasta temporária).

    python tools/bench_load.py            # 3000 fotos
    python tools/bench_load.py 8000

Referência (Etapa 5, 3000 fotos, SSD local): scan ~0,07 s · store.load ~0,09 s · gallery.refresh ~0,06 s
(antes da Etapa 5 o refresh levava ~1,7 s e se repetia durante a análise). Se no seu PC `folder.loaded` /
`gallery.refresh_slow` aparecerem no log com tempos bem maiores, compare com este script.
"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

N = int(sys.argv[1]) if len(sys.argv) > 1 else 3000
tmp = Path(tempfile.mkdtemp(prefix="bench_load_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
from PIL import Image

from app.config import ANALYSIS_VERSION, load_thresholds
from app.database import Database
from app.scanner import scan_folder
from app.store import PhotoStore

folder, thumbs = tmp / "ensaio" / "01 RAW", tmp / "thumbs"
folder.mkdir(parents=True); thumbs.mkdir()
base = thumbs / "base.jpg"
Image.fromarray(np.random.default_rng(1).integers(0, 255, (160, 240, 3), dtype=np.uint8)).save(base, quality=80)
for i in range(N):
    (folder / f"IMG_{i:05d}.JPG").write_bytes(b"x" * 100)
    (folder / f"IMG_{i:05d}.ARW").write_bytes(b"x" * 100)
    shutil.copyfile(base, thumbs / f"t{i}.jpg")

t = time.perf_counter(); scanned = scan_folder(str(folder)); t_scan = time.perf_counter() - t
db = Database(); store = PhotoStore(db, load_thresholds())
for i, r in enumerate(scanned):
    db.upsert_analysis({**r, "analysis_version": ANALYSIS_VERSION, "thumb_path": str(thumbs / f"t{i}.jpg"),
                        "sharpness_score": 100.0, "decision": "Pendente", "capture_time": 1_780_000_000 + i * 5,
                        "phash": f"{i:016x}"})
db.conn.commit()
t = time.perf_counter(); store.load(scanned); t_load = time.perf_counter() - t

from PySide6.QtWidgets import QApplication
app = QApplication([])
from app.gallery_view import GalleryView
g = GalleryView(store)
times = []
for _ in range(3):
    t = time.perf_counter(); g.refresh(); times.append(time.perf_counter() - t)
print(f"{len(scanned)} fotos | scan {t_scan * 1000:.0f} ms | store.load {t_load * 1000:.0f} ms | "
      f"gallery.refresh {', '.join(f'{x * 1000:.0f}' for x in times)} ms | miniaturas decodificadas no refresh: {g.thumbs.misses}")
shutil.rmtree(tmp, ignore_errors=True)
