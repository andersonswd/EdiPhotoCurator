"""TriageController sem a MainWindow: diálogos simulados, sinais conferidos. python -m tests.test_triage_controller"""
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_tc_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from app import dialogs
from app.batch_service import BatchService
from app.config import load_thresholds
from app.database import Database
from app.store import PhotoStore
from app.triage_controller import TriageController
from app.triage_panel import TriagePanel

app = QApplication(sys.argv)
ANSWER = {"v": QMessageBox.StandardButton.Yes}
PLAN = {"accept": True}
CLEAR = {"accept": True, "opts": {"auto": True, "human": True, "eyes": True, "vlm": False}}
SHOWN = []
QMessageBox.question = staticmethod(lambda *a, **k: ANSWER["v"])
QMessageBox.information = staticmethod(lambda *a, **k: SHOWN.append(a[2]) or QMessageBox.StandardButton.Ok)


def _plan_exec(self):
    self.apply_requested = PLAN["accept"]
    return QDialog.DialogCode.Accepted if PLAN["accept"] else QDialog.DialogCode.Rejected


dialogs.TriagePlanDialog.exec = _plan_exec
dialogs.TriageResultDialog.exec = lambda self: 0
dialogs.ContentDialog.exec = lambda self: SHOWN.append(self.viewer.toPlainText()) or 0
dialogs.ClearEvaluationsDialog.exec = lambda self: QDialog.DialogCode.Accepted if CLEAR["accept"] else QDialog.DialogCode.Rejected
dialogs.ClearEvaluationsDialog.options = lambda self: dict(CLEAR["opts"])


def make():
    db = Database(tmp / f"d{len(list(tmp.glob('d*.sqlite3')))}.sqlite3")
    store = PhotoStore(db, load_thresholds())
    recs = {}
    for i in range(1, 7):
        r = {"key": f"k{i}", "stem": f"P{i}", "display_name": f"P{i}", "analysis_path": f"/x/P{i}.jpg",
             "file_mtime": 1.0, "file_size": 1, "sharpness_score": 120.0 if i % 2 else 0.5, "face_count": 0,
             "ear_min": None, "taken_at": f"2026-12-07T10:{i:02d}:00.000", "phash": f"{i:016x}",
             "decision": "Pendente", "decision_source": None, "decision_reason": None, "eyes_flag": None}
        db.upsert_analysis(r); db.commit(); recs[r["key"]] = r
    store.scanned = [dict(r) for r in recs.values()]
    store.records_by_key = recs
    store.current_folder = "D:/x"
    t = {"n": datetime(2026, 12, 12)}
    def clock():
        t["n"] += timedelta(seconds=1)
        return t["n"]
    base = Path(tempfile.mkdtemp(dir=tmp))
    batch = BatchService(store, journal_dir=base / "j", backup_dir=base / "b", clock=clock)
    ctl = TriageController(store, batch, None)
    ev = {"state": 0, "msgs": [], "filters": [], "grid": 0}
    ctl.stateChanged.connect(lambda: ev.__setitem__("state", ev["state"] + 1))
    ctl.message.connect(ev["msgs"].append)
    ctl.filterRequested.connect(ev["filters"].append)
    ctl.showGridRequested.connect(lambda: ev.__setitem__("grid", ev["grid"] + 1))
    return store, batch, ctl, ev


# ---- 1. cancelar o diálogo não muda nada
store, batch, ctl, ev = make()
PLAN["accept"] = False
ctl.run_auto_triage()
assert ev["state"] == 0 and all(r["decision"] == "Pendente" for r in store.records_by_key.values())
# ---- 2. aplicar: decisões automáticas, sinais, texto do desfazer atualizado
PLAN["accept"] = True
store.set_decision("k2", "Aprovada", source="manual")
ctl.run_auto_triage()
assert ev["state"] == 1 and ev["grid"] >= 1 and any("Auto-Triagem aplicada" in m for m in ev["msgs"])
assert store.records_by_key["k2"]["decision_source"] == "manual"
assert store.records_by_key["k1"]["decision_source"] == "auto" and store.records_by_key["k1"]["decision_reason"]
print("1-2. cancelar não muda nada; aplicar marca como automática e preserva a manual: OK")

# ---- 3. repetir: nada novo
SHOWN.clear()
ctl.run_auto_triage()
assert SHOWN and "Não há novas sugestões" in SHOWN[-1]
print("3. sem novidades: mensagem em vez de diálogo de revisão: OK")

# ---- 4. desfazer (mantém o que a usuária mexeu depois), recusa na pergunta não faz nada
store.set_decision("k3", "Rejeitada")
ANSWER["v"] = QMessageBox.StandardButton.No
n_state = ev["state"]
ctl.undo(); assert ev["state"] == n_state and store.records_by_key["k1"]["decision_source"] == "auto"
ANSWER["v"] = QMessageBox.StandardButton.Yes
ctl.undo()
assert store.records_by_key["k1"]["decision"] == "Pendente" and store.records_by_key["k3"]["decision_source"] == "manual"
assert ev["state"] == n_state + 1 and "Lote desfeito" in ev["msgs"][-1]
print("4. desfazer respeita a pergunta e as alterações posteriores: OK")

# ---- 5. destaques de sequência / reset / limpar
store, batch, ctl, ev = make()
ordered = [dict(store.records_by_key["k1"], group_size=2, is_best=True),
           dict(store.records_by_key["k2"], group_size=2, is_best=False)]
ctl.approve_sequence_bests(ordered)
assert store.records_by_key["k1"]["decision"] == "Aprovada" and store.records_by_key["k1"]["decision_source"] == "auto"
assert store.records_by_key["k2"]["decision"] == "Pendente" and ev["state"] == 1
ctl.reset_autos()
assert store.records_by_key["k1"]["decision"] == "Pendente"
store.set_decision("k4", "Aprovada", source="manual")
ctl.clear_evaluations()
assert store.records_by_key["k4"]["decision"] == "Pendente" and "Limpeza concluída" in ev["msgs"][-1]
CLEAR["accept"] = False
store.set_decision("k5", "Rejeitada")
ctl.clear_evaluations()
assert store.records_by_key["k5"]["decision"] == "Rejeitada"
print("5. destaques, reset e limpeza (com cancelamento): OK")

# ---- 6. painel emite sinais
panel = TriagePanel()
got = []
panel.approveBestsRequested.connect(lambda: got.append("a")); panel.undoRequested.connect(lambda: got.append("u"))
panel.resetRequested.connect(lambda: got.append("r")); panel.clearRequested.connect(lambda: got.append("c"))
for b in (panel.approve_bests_btn, panel.undo_btn, panel.reset_btn, panel.clear_btn):
    b.click()
assert got == ["a", "u", "r", "c"]
print("6. TriagePanel só emite sinais: OK")
print("TRIAGE CONTROLLER OK")
