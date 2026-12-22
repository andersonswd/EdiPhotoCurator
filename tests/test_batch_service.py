"""PhotoStore + BatchService SEM Qt (passo 1 da refatoração). python -m tests.test_batch_service"""
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_batch_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")

from app.batch_service import BatchService, sequence_best_updates
from app.config import load_thresholds
from app.database import Database
from app.store import PhotoStore

# ---- 0. a camada de regra NÃO pode depender de Qt (testável sem janela)
code = ("import sys; import app.store, app.batch_service; "
        "bad = [m for m in sys.modules if m.startswith('PySide6')]; "
        "assert not bad, bad; print('sem Qt')")
out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=Path(__file__).parent.parent)
assert out.returncode == 0 and "sem Qt" in out.stdout, out.stderr
print("0. store/batch_service não importam PySide6: OK")


def make(n_photos=6):
    db = Database(tmp / f"db_{len(list(tmp.glob('db_*')))}.sqlite3")
    store = PhotoStore(db, load_thresholds())
    scanned, records = [], {}
    for i in range(1, n_photos + 1):
        rec = {"key": f"k{i}", "stem": f"P{i}", "display_name": f"P{i}", "analysis_path": f"/x/P{i}.jpg",
               "file_mtime": 1.0, "file_size": 10,
               "sharpness_score": 120.0 if i % 2 else 0.5,     # ímpares nítidas, pares borradas
               "face_count": 0, "ear_min": None, "taken_at": f"2026-12-07T10:{i:02d}:00.000",
               "phash": f"{i:016x}", "decision": "Pendente", "decision_source": None,
               "decision_reason": None, "eyes_flag": None}
        db.upsert_analysis(rec); db.commit()
        scanned.append(dict(rec)); records[rec["key"]] = dict(rec)
    store.scanned = scanned
    store.records_by_key = records
    store.current_folder = "D:/Ensaio/01 RAW"
    t = {"now": datetime(2026, 12, 12, 10, 0, 0)}
    def clock():
        t["now"] += timedelta(seconds=1)
        return t["now"]
    base = Path(tempfile.mkdtemp(dir=tmp))          # diários e cópias isolados por cenário
    svc = BatchService(store, journal_dir=base / "journals", backup_dir=base / "backups", clock=clock)
    return db, store, svc


# ---- 1. store: banco + records + scanned mudam juntos; chaves desconhecidas são ignoradas
db, store, svc = make()
assert store.records_by_key["k1"] is not store.scanned[0]                # dois dicionários distintos
assert store.apply_states({"k1": ["Aprovada", "manual", None, None], "zzz": ["Aprovada", "manual", None, None]}) == 1
assert store.records_by_key["k1"]["decision"] == "Aprovada" and store.scanned[0]["decision"] == "Aprovada"
assert db.get_many(["k1"])["k1"]["decision"] == "Aprovada" and db.get_many(["k1"])["k1"]["decision_source"] == "manual"
assert store.set_decision("k2", "Rejeitada") and store.state("k2") == ["Rejeitada", "manual", None, None]
assert store.set_eyes_flag("k2", "closed") and store.scanned[1]["eyes_flag"] == "closed"
assert db.get_many(["k2"])["k2"]["eyes_flag"] == "closed"
assert store.set_decision("nao-existe", "Aprovada") is False
store.scanned = [dict(store.scanned[0])]                                  # reatribuir reconstrói o índice
assert store.apply_states({"k1": ["Rejeitada", "manual", None, None]}) == 1 and store.scanned[0]["decision"] == "Rejeitada"
print("1. PhotoStore mantém banco, registros e scanned sincronizados: OK")

# ---- 2. triagem automática: só mudanças reais, manuais/legadas protegidas, diário v2
db, store, svc = make()
store.set_decision("k2", "Aprovada", source="manual")                    # manual numa borrada
store.set_decision("k4", "Aprovada", source="legacy")                    # legado numa borrada
plan, stats = svc.plan_auto_triage()
assert "k2" not in plan and "k4" not in plan, plan
assert plan["k1"][0] == "Aprovada" and plan["k6"][0] == "Rejeitada" and plan["k6"][1]
assert stats == {"Aprovada": 3, "Rejeitada": 1, "Pendente": 0}, stats
n = svc.apply_auto({k: d for k, (d, _r) in plan.items()}, {k: r for k, (_d, r) in plan.items()}, "auto-triagem")
assert n == len(plan) and store.records_by_key["k1"]["decision_source"] == "auto"
assert store.records_by_key["k2"]["decision_source"] == "manual" and store.records_by_key["k4"]["decision_source"] == "legacy"
journals = sorted(svc.journal_dir.glob("*.json"))
data = json.loads(journals[-1].read_text(encoding="utf-8"))
assert data["version"] == 2 and set(data["applied"]) == set(plan) and data["previous"]["k1"][0] == "Pendente"
plan2, _ = svc.plan_auto_triage()
assert plan2 == {}, "reaplicar a triagem não deve propor nada novo"
print("2. triagem: só mudanças reais, manuais/legadas intactas, diário v2: OK")

# ---- 3. desfazer: independe do texto do caminho, respeita o que a usuária mexeu depois
store.current_folder = "C:\\formato\\totalmente\\outro"
store.set_decision("k3", "Rejeitada")                                    # usuária corrige uma automática
f, data = svc.find_last_journal()
restore, kept = svc.plan_undo(data)
assert f is not None and "k3" not in restore and kept == 1 and "k1" in restore
assert svc.undo(f, restore) == len(restore)
assert store.records_by_key["k1"]["decision"] == "Pendente" and store.records_by_key["k1"]["decision_source"] is None
assert store.records_by_key["k3"]["decision"] == "Rejeitada" and store.records_by_key["k3"]["decision_source"] == "manual"
assert store.records_by_key["k2"]["decision_source"] == "manual"
assert svc.find_last_journal() == (None, None)                           # lote já desfeito
assert any(p.name.endswith(".undone.json") for p in svc.journal_dir.glob("*.json"))
print("3. desfazer: sem depender do caminho, preservando alterações posteriores: OK")

# ---- 4. diário no formato antigo (0.9.x/0.10.x) ainda é desfeito
db, store, svc = make(3)
svc.journal_dir.mkdir(parents=True, exist_ok=True)
store.apply_states({"k1": ["Aprovada", "auto", "Nitidez ok", None]})
(svc.journal_dir / "20260101_000000_000000.json").write_text(json.dumps({
    "label": "auto-triagem", "folder": "x", "created": "2026-01-01T00:00:00",
    "applied": {"k1": ["Aprovada", "Nitidez ok"]}, "previous": {"k1": ["Pendente", None, None]}}), encoding="utf-8")
f, data = svc.find_last_journal()
restore, kept = svc.plan_undo(data)
assert restore == {"k1": ("Pendente", None, None, None)} and kept == 0
print("4. diário antigo (v1) continua desfazível: OK")

# ---- 5. reset só das automáticas
db, store, svc = make()
store.apply_states({"k1": ["Aprovada", "auto", "x", None], "k2": ["Rejeitada", "auto", "y", None],
                    "k3": ["Aprovada", "manual", None, None], "k4": ["Rejeitada", "legacy", None, None]})
autos, protected = svc.plan_reset_autos()
assert sorted(autos) == ["k1", "k2"] and protected == 2
assert svc.reset_autos(autos) == 2
assert store.state("k1")[:3] == ["Pendente", None, None] and store.state("k3")[0] == "Aprovada" and store.state("k4")[0] == "Rejeitada"
f, data = svc.find_last_journal()
restore, kept = svc.plan_undo(data)
assert len(restore) == 2 and svc.undo(f, restore) == 2 and store.state("k1")[1] == "auto"
print("5. reset só das automáticas, também desfazível: OK")

# ---- 6. limpar: opções, cópia do banco, olhos, IA, desfazer; rodízio de cópias
db, store, svc = make()
store.apply_states({"k1": ["Aprovada", "auto", "x", None], "k2": ["Rejeitada", "manual", None, "closed"],
                    "k3": ["Aprovada", "legacy", None, None]})
db.create_vlm_run("run-1", "modelo", "http://localhost:1234", 1)
db.save_vlm_assessment("run-1", "k1", "modelo", {"decision": "Pendente"})
c = svc.clear_counts()
assert (c["auto"], c["human"], c["eyes"], c["vlm"], c["total"]) == (1, 2, 1, 1, 6), c
before = {k: store.state(k) for k in store.records_by_key}
res = svc.clear({"auto": True, "human": False, "eyes": False, "vlm": False})
assert res["changed"] == 1 and store.state("k1")[0] == "Pendente" and store.state("k2")[0] == "Rejeitada"
assert res["backup"] is not None and Path(res["backup"]).exists()
res = svc.clear({"auto": True, "human": True, "eyes": True, "vlm": True})
assert res["removed_vlm"] == 1 and db.count_vlm_assessments(list(store.records_by_key)) == 0
assert all(store.state(k) == ["Pendente", None, None, None] for k in store.records_by_key)
f, data = svc.find_last_journal()
restore, kept = svc.plan_undo(data)
svc.undo(f, restore)
assert store.state("k2") == before["k2"] and store.state("k3") == before["k3"]
for _ in range(12):
    svc.backup_database("rodizio")
assert len(list(svc.backup_dir.glob("curator_*_rodizio*.sqlite3"))) == 10              # rodízio de 10 POR etiqueta (0.12)
assert len(list(svc.backup_dir.glob("curator_*_antes_de_limpar*.sqlite3"))) == 2       # e não empurra as outras para fora
print("6. limpar: cópia do banco, IA opcional, desfazer e rodízio de 10 cópias por etiqueta: OK")

# ---- 7. destaques de sequência (função pura)
recs = [{"key": "a", "group_size": 3, "is_best": True, "decision": "Pendente"},
        {"key": "b", "group_size": 3, "is_best": False, "decision": "Pendente"},
        {"key": "c", "group_size": 1, "is_best": True, "decision": "Pendente"},
        {"key": "d", "group_size": 2, "is_best": True, "decision": "Rejeitada"}]
assert sequence_best_updates(recs) == {"a": "Aprovada"}
print("7. destaques de sequência: OK")

# ---- 8. lote vazio/desconhecido não escreve diário; diários nunca se sobrescrevem
db, store, svc = make(2)
assert svc.apply({"zzz": ["Aprovada", "auto", None, None]}, "nada") == 0 and not svc.journal_dir.exists()
svc.clock = lambda: datetime(2026, 1, 1, 0, 0, 0)                          # relógio congelado
svc.apply({"k1": ["Aprovada", "auto", "a", None]}, "um")
svc.apply({"k2": ["Aprovada", "auto", "b", None]}, "dois")
assert len(list(svc.journal_dir.glob("*.json"))) == 2
print("8. lote vazio não grava; diários com nomes únicos: OK")
print("BATCH SERVICE OK")
