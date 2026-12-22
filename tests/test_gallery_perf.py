"""Etapa 5 — galeria em pastas grandes: miniaturas sob demanda (cache LRU), redesenho barato e em ritmo controlado.
python -m tests.test_gallery_perf"""
import shutil
import sys
import time

from tests._helpers import isolate_appdata, wait_until

tmp = isolate_appdata("curator_gperf_")

import numpy as np
from PIL import Image
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from app.config import load_thresholds
from app.database import Database
from app.gallery import ThumbCache
from app.gallery_view import GalleryView
from app.store import PhotoStore

app = QApplication(sys.argv)

# ---- 1. ThumbCache: LRU limitada, falha não é guardada, carimbo diferente = entrada nova
thumbs = tmp / "t"; thumbs.mkdir()
for i in range(5):
    Image.fromarray(np.random.default_rng(i).integers(0, 255, (60, 90, 3), dtype=np.uint8)).save(thumbs / f"{i}.jpg")
cache = ThumbCache(max_items=3)
icons = [cache.icon(str(thumbs / f"{i}.jpg"), "s") for i in range(5)]
assert len(cache) == 3 and cache.misses == 5 and all(not ic.isNull() for ic in icons)
assert cache.icon(str(thumbs / "4.jpg"), "s") is icons[4] and cache.hits == 1       # mais recente continua
assert cache.icon(str(thumbs / "0.jpg"), "s") is not icons[0]                        # a mais antiga foi descartada
assert cache.icon(str(thumbs / "nao_existe.jpg"), "s").isNull() and len(cache) == 3  # falha: não ocupa o cache
assert cache.icon(None).isNull() and cache.icon("").isNull()
n = len(cache); cache.icon(str(thumbs / "4.jpg"), "outro-carimbo"); assert len(cache) == min(3, n + 1)
print("1. ThumbCache: LRU, falhas e carimbos: OK")

# ---- 2. grade grande: refresh NÃO decodifica miniaturas; só as visíveis entram no cache
N = 3000
base = thumbs / "base.jpg"
db = Database(); store = PhotoStore(db, load_thresholds())
recs = {}
for i in range(N):
    p = thumbs / f"big{i}.jpg"
    shutil.copyfile(base if base.exists() else thumbs / "0.jpg", p)
    key = f"k{i:05d}"
    recs[key] = {"key": key, "display_name": f"IMG_{i:05d}", "analysis_path": str(p), "thumb_path": str(p),
                 "sharpness_score": 100.0, "decision": "Pendente", "file_mtime": 1.0, "file_size": 1, "analysis_version": 1,
                 "capture_time": 1_780_000_000 + i * 5, "taken_at": f"2026-12-07T10:{i // 60 % 60:02d}:{i % 60:02d}.000",
                 "phash": f"{i:016x}"}
store.records_by_key = recs
store.scanned = list(recs.values())
g = GalleryView(store)
t0 = time.perf_counter(); g.refresh(); dt = time.perf_counter() - t0
assert g.grid.count() == N and g.filmstrip.count() == N
assert len(g.thumbs) == 0 and g.thumbs.misses == 0, "o refresh não pode decodificar miniaturas"
assert dt < 1.0, f"refresh de {N} fotos levou {dt:.2f}s (antes da Etapa 5: ~1,7 s; agora ~0,07 s)"
g.grid.resize(900, 600); g.grid.show(); g.filmstrip.resize(900, 112); g.filmstrip.show(); app.processEvents()
g.grid.grab(); g.filmstrip.grab()
assert 0 < len(g.thumbs) < 60, len(g.thumbs)                                          # só o que aparece na tela
t0 = time.perf_counter(); g.refresh(); dt2 = time.perf_counter() - t0
assert dt2 < 1.0 and g.thumbs.hits > 0                                               # 2º refresh reaproveita o cache
print(f"2. {N} fotos: refresh {dt * 1000:.0f} ms / {dt2 * 1000:.0f} ms, cache com {len(g.thumbs)} miniaturas: OK")

# ---- 3. a janela limita o redesenho em lote durante a análise (e o redesenho final é imediato)
import app.main as m  # noqa: E402

win = m.MainWindow(); win.show()
calls = []
real = win.gallery.refresh
win.gallery.refresh = lambda: (calls.append(time.monotonic()), real())[1]
win._refresh_throttle.reset()
win.flow.state = m.FlowState.ANALYZING
for _ in range(50):
    win.refresh_results(final=False)
assert len(calls) == 1, f"50 pedidos em lote devem virar 1 redesenho imediato, não {len(calls)}"
assert win._refresh_flush_scheduled
wait_until(lambda: len(calls) == 2, ms=3000)
assert len(calls) == 2 and not win._refresh_flush_scheduled, calls                   # + 1 agendado no fim do intervalo
win.flow.state = m.FlowState.IDLE
win.refresh_results(final=True); win.refresh_results(final=True)
assert len(calls) == 4, "pedidos finais nunca são adiados"
win.refresh_results(final=False)
assert len(calls) == 4 or win._refresh_flush_scheduled
win.close()
print("3. redesenho em lote limitado por intervalo; final imediato: OK")
print("GALLERY PERF OK")
