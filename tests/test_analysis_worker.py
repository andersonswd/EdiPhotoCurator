"""Adaptador Qt da análise: sinais, cancelamento e `finished_all` sempre emitido. Offscreen.
Rode:  python -m tests.test_analysis_worker"""
import os
import sys
import tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_worker_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

import app.analyzer as az
from app.database import Database

ROOT = Path(__file__).parent.parent
IMG = ROOT / "tests" / "data" / "face_test.jpg"


def real_record(key):
    st = IMG.stat()
    return {"key": key, "stem": key, "display_name": key, "analysis_path": str(IMG), "raw_path": None,
            "jpeg_path": str(IMG), "file_mtime": st.st_mtime, "file_size": st.st_size}


def run_worker(worker, ms=120000):
    log = {"progress": [], "items": [], "failed": [], "finished": 0}
    worker.progress.connect(lambda *a: log["progress"].append(a))
    worker.item_done.connect(log["items"].append)
    worker.failed.connect(log["failed"].append)
    loop = QEventLoop()
    worker.finished_all.connect(lambda: (log.__setitem__("finished", log["finished"] + 1), loop.quit()))
    QTimer.singleShot(ms, loop.quit)
    worker.start()
    loop.exec()
    worker.wait()
    return log


def main():
    app = QApplication(sys.argv)

    # ---- 1. fluxo normal: sinais, banco gravado, outcome
    w = az.AnalysisWorker([real_record(f"a{i}") for i in range(3)], 2)
    log = run_worker(w)
    assert log["finished"] == 1 and len(log["items"]) == 3 and not log["failed"]
    assert [p[0] for p in log["progress"]] == [1, 2, 3]
    assert w.outcome.succeeded == 3 and not w.cancelled
    assert all(m["eyes_stale"] is False for m in log["items"])
    db = Database()
    assert set(db.get_many(["a0", "a1", "a2"])) == {"a0", "a1", "a2"}                 # gravado e confirmado
    db.close()
    print("1. AnalysisWorker: sinais, banco e outcome: OK")

    # ---- 2. cancelado antes de começar: termina e emite finished_all, nada é analisado
    w = az.AnalysisWorker([real_record("c0"), real_record("c1")], 2)
    w.cancel()
    log = run_worker(w)
    assert log["finished"] == 1 and not log["items"] and w.cancelled and w.outcome.cancelled
    print("2. cancelar antes de iniciar: finished_all emitido, nada analisado: OK")

    # ---- 3. banco indisponível: erro avisado e finished_all MESMO ASSIM (a interface destrava)
    real_db = az.Database
    az.Database = lambda *a, **k: (_ for _ in ()).throw(OSError("banco travado"))
    try:
        log = run_worker(az.AnalysisWorker([real_record("d0")], 1))
    finally:
        az.Database = real_db
    assert log["finished"] == 1 and any("Análise interrompida" in f and "banco travado" in f for f in log["failed"])
    print("3. banco indisponível: aviso + finished_all emitido: OK")

    # ---- 4. falha ao criar o pool: fatal_error vira aviso e finished_all sai
    w = az.AnalysisWorker([real_record("e0")], 1)
    w._batch._executor_factory = lambda n: (_ for _ in ()).throw(OSError("sem processos"))
    log = run_worker(w)
    assert log["finished"] == 1 and any("sem processos" in f for f in log["failed"])
    print("4. pool que não sobe: aviso + finished_all emitido: OK")

    # ---- 5. falha por foto chega como 'nome: erro' (formato de sempre)
    w = az.AnalysisWorker([{**real_record("f0"), "analysis_path": str(tmp / "nao_existe.jpg")}], 1)
    log = run_worker(w)
    assert log["finished"] == 1 and len(log["failed"]) == 1 and log["failed"][0].startswith("f0: ")
    assert [p[0] for p in log["progress"]] == [1]
    print("5. falha por foto: 'nome: erro' e progresso contado: OK")
    print("ANALYSIS WORKER OK")


if __name__ == "__main__":
    main()
