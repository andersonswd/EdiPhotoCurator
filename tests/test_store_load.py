"""PhotoStore.load / pending / add_analysis SEM Qt (passo 2). python -m tests.test_store_load"""
import os
import tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_load_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")

from app.config import ANALYSIS_VERSION, EYE_BACKEND, load_thresholds
from app.eye_backends import backend_version
from app.database import Database
from app.store import PhotoStore

db = Database(tmp / "t.sqlite3")
store = PhotoStore(db, load_thresholds())


def thumb(name):
    p = tmp / f"{name}.jpg"
    p.write_bytes(b"x")
    return str(p)


def scan(name, size=100, mtime=1000.0):
    return {"key": f"k_{name}", "stem": name, "display_name": name, "analysis_path": f"/f/{name}.jpg",
            "raw_path": None, "jpeg_path": f"/f/{name}.jpg", "file_mtime": mtime, "file_size": size}


def analyzed(name, **over):
    row = {**scan(name), "sharpness_score": 50.0, "thumb_path": thumb(name), "analysis_version": ANALYSIS_VERSION,
           "face_count": 0, "taken_at": "2026-12-07T10:00:00.000", "phash": "00" * 8,
           "eyes_version": backend_version(), "eye_backend": EYE_BACKEND}
    row.update(over)
    db.upsert_analysis(row)
    db.commit()


# banco: a (válida), b (versão antiga), c (tamanho mudou), d (miniatura sumiu), e (mtime <1 s), f (mtime >1 s)
analyzed("a"); analyzed("b", analysis_version=ANALYSIS_VERSION - 1); analyzed("c", file_size=999)
analyzed("d", thumb_path=str(tmp / "nao_existe.jpg")); analyzed("e", file_mtime=1000.5); analyzed("f", file_mtime=1003.0)
analyzed("g", eyes_version=backend_version() - 1)          # análise base válida, mas olhos de versão antiga
db.save_decision("k_a", "Aprovada", source="manual")
db.save_decision("k_b", "Rejeitada", source="auto", reason="Muito sem nitidez")
db.save_eyes_flag("k_a", "closed")
db.create_vlm_run("run-1", "modelo", "http://localhost:1234", 1)
db.save_vlm_assessment("run-1", "k_a", "modelo", {"decision": "Pendente", "reason": "ok"})

scanned = [scan(n) for n in "abcdefg"] + [scan("novo")]
store.load(scanned)
rec = store.records_by_key

assert set(rec) == {"k_a", "k_e", "k_g"}, set(rec)    # só as análises BASE que ainda valem
assert not rec["k_a"]["eyes_stale"] and rec["k_g"]["eyes_stale"]
assert rec["k_a"]["sharpness_score"] == 50.0 and rec["k_a"]["analysis_version"] == ANALYSIS_VERSION
print("1. só análises válidas viram records_by_key (versão, tamanho, miniatura, mtime): OK")

by = {r["key"]: r for r in store.scanned}
assert (by["k_a"]["decision"], by["k_a"]["decision_source"], by["k_a"]["eyes_flag"]) == ("Aprovada", "manual", "closed")
assert (rec["k_a"]["decision"], rec["k_a"]["eyes_flag"]) == ("Aprovada", "closed")
assert (by["k_b"]["decision"], by["k_b"]["decision_source"], by["k_b"]["decision_reason"]) == ("Rejeitada", "auto", "Muito sem nitidez")
assert "k_b" not in rec                               # decisão volta mesmo sem análise válida
assert (by["k_novo"]["decision"], by["k_novo"]["decision_source"], by["k_novo"]["eyes_flag"]) == ("Pendente", None, None)
assert by["k_a"]["vlm_assessment"] == db.get_latest_vlm_assessments(["k_a"])["k_a"] and by["k_a"]["vlm_assessment"]
assert by["k_c"]["vlm_assessment"] is None
print("2. decisões/origem/marcas/IA hidratadas para analisadas e não analisadas: OK")

pend = store.pending()
assert sorted(r["key"] for r in pend) == ["k_b", "k_c", "k_d", "k_f", "k_g", "k_novo"]
# k_g: só os olhos voltam à fila (métricas já gravadas seguem no registro); os demais fazem análise completa
g = next(r for r in pend if r["key"] == "k_g")
assert g["analysis_mode"] == "eyes" and g["sharpness_score"] == 50.0
assert all(r.get("analysis_mode") is None for r in pend if r["key"] != "k_g")
allp = store.pending(reanalyze_all=True)
assert len(allp) == 8 and allp is not store.scanned          # cópia: mexer nela não altera o estado
store.add_analysis({"key": "k_novo", "sharpness_score": 7.0})
assert "k_novo" in store.records_by_key and "k_novo" not in [r["key"] for r in store.pending()]
print("3. pending (normal / reanálise) e add_analysis: OK")

# carregar outra pasta substitui tudo e reconstrói o índice para apply_states
store.load([scan("a")])
assert list(store.records_by_key) == ["k_a"] and len(store.scanned) == 1
assert store.apply_states({"k_a": ["Rejeitada", "manual", None, None]}) == 1
assert store.scanned[0]["decision"] == "Rejeitada" and store.records_by_key["k_a"]["decision"] == "Rejeitada"
assert db.get_many(["k_a"])["k_a"]["decision"] == "Rejeitada"
print("4. recarregar substitui o estado e mantém scanned/records/banco sincronizados: OK")
print("STORE LOAD OK")
