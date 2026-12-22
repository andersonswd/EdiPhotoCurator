"""Versão/backend de olhos independentes e limiares por backend (passo 5). python -m tests.test_eye_versioning"""
import json
import os
import sqlite3
import tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_ver_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")

from app import config, eye_backends
from app.core import analyze_eyes_only, analyze_one, analyze_record
from app.database import Database
from app.store import PhotoStore

ROOT = Path(__file__).parent.parent

# ---- 1. banco antigo: análises da 0.10.8 continuam válidas (nenhuma foto volta à fila por causa da migração)
path = tmp / "old.sqlite3"
db = Database(path)
for key, av, fc in (("antiga", 6, 1), ("sem_olhos", 6, None), ("versao_velha", 5, 1)):
    db.upsert_analysis({"key": key, "stem": key, "analysis_path": key, "file_mtime": 1.0, "file_size": 1,
                        "analysis_version": av, "face_count": fc})
db.conn.execute("UPDATE photos SET eyes_version=NULL, eye_backend=NULL")          # como era antes da coluna existir
db.conn.execute("DELETE FROM app_meta WHERE meta_key='eyes_version_migration'")
db.commit(); db.close()
db = Database(path)
rows = db.get_many(["antiga", "sem_olhos", "versao_velha"])
assert (rows["antiga"]["eyes_version"], rows["antiga"]["eye_backend"]) == (1, "blazeface_ear")
assert rows["sem_olhos"]["eyes_version"] is None and rows["versao_velha"]["eyes_version"] is None
db.close(); db = Database(path)                                                    # migração roda uma vez só
assert db.get_many(["antiga"])["antiga"]["eyes_version"] == 1
print("1. migração: análises antigas ganham eyes_version=1 sem reanálise; sem olhos continuam pendentes: OK")

# ---- 2. trocar a versão do backend reprocessa SÓ os olhos
img = ROOT / "tests" / "data" / "face_test.jpg"
st = img.stat()
rec = {"key": "k1", "stem": "face_test", "display_name": "face_test", "analysis_path": str(img),
       "raw_path": None, "jpeg_path": str(img), "file_mtime": st.st_mtime, "file_size": st.st_size}
full = analyze_one(rec)
assert eye_backends.eyes_current(full) and full["eyes_version"] == 1
db.upsert_analysis({**rec, **full}); db.commit()
store = PhotoStore(db, config.load_thresholds())
store.load([dict(rec)])
assert not store.records_by_key["k1"]["eyes_stale"] and store.pending() == []

config.EYE_BACKENDS["blazeface_ear"]["version"] = 2            # "novo modelo"
try:
    assert not eye_backends.eyes_current(full)
    store.load([dict(rec)])
    assert store.records_by_key["k1"]["eyes_stale"]
    todo = store.pending()
    assert len(todo) == 1 and todo[0]["analysis_mode"] == "eyes" and todo[0]["phash"] == full["phash"]
    part = analyze_record(todo[0])                              # o que o processo trabalhador executa
    assert part["eyes_version"] == 2 and part["eye_backend"] == "blazeface_ear"
    assert part["face_count"] == full["face_count"]
    for k in ("phash", "thumb_path", "sharpness_score", "taken_at", "analysis_version"):
        assert k not in part, k                                 # nada da análise base é refeito
    t = json.loads(part["timings_json"])
    assert "decode_eyes_pass" in t and "thumb" in t            # tempos antigos preservados + novo passe
    db.upsert_analysis({**todo[0], **part}); db.commit()
    store.load([dict(rec)])
    assert not store.records_by_key["k1"]["eyes_stale"] and store.pending() == []
    assert db.get_many(["k1"])["k1"]["phash"] == full["phash"]
    print("2. nova versão do backend: só os olhos são refeitos; base preservada; fila zera: OK")

    # ---- 3. falha do backend não apaga a leitura anterior e a foto continua só com olhos pendentes
    real = eye_backends.get_backend
    import app.core as core
    core.get_backend = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("modelo indisponível"))
    config.EYE_BACKENDS["blazeface_ear"]["version"] = 3
    try:
        store.load([dict(rec)])
        out = analyze_eyes_only(store.pending()[0])
        assert list(out) == ["eye_error"] and "modelo indisponível" in out["eye_error"]
        failed_full = analyze_one(rec)
        assert failed_full["eyes_version"] is None and failed_full["analysis_version"] == config.ANALYSIS_VERSION
        assert failed_full["sharpness_score"] > 0               # nitidez vale mesmo sem olhos
    finally:
        core.get_backend = real
    print("3. falha do backend: leitura anterior preservada; análise base não é perdida: OK")
finally:
    config.EYE_BACKENDS["blazeface_ear"]["version"] = 1

# ---- 4. limiares POR backend (e compatibilidade com settings antigos)
config.SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
config.SETTINGS_PATH.write_text(json.dumps({"sharpness_low": 5, "sharpness_medium": 20,
                                            "ear_closed": 0.10, "ear_squint": 0.15}), encoding="utf-8")
assert config.load_thresholds() == (5.0, 20.0, 0.10, 0.15)                    # arquivo da 0.10.8 continua valendo
config.EYE_BACKENDS["modelo_novo"] = {"module": "x", "class": "Y", "version": 1, "ear_closed": 0.30, "ear_squint": 0.45}
try:
    assert config.load_thresholds("modelo_novo") == (5.0, 20.0, 0.30, 0.45)   # não herda os do EAR
    config.save_thresholds(ear_closed=0.33, ear_squint=0.5, backend="modelo_novo")
    assert config.load_thresholds("modelo_novo")[2:] == (0.33, 0.5)
    assert config.load_thresholds()[2:] == (0.10, 0.15)                       # o backend atual não foi afetado
    config.save_thresholds(ear_closed=0.11, ear_squint=0.16)
    assert config.load_thresholds()[2:] == (0.11, 0.16) and config.load_thresholds("modelo_novo")[2:] == (0.33, 0.5)
    assert config.thresholds_are_calibrated()
finally:
    del config.EYE_BACKENDS["modelo_novo"]
print("4. limiares de olhos guardados por backend; settings antigos continuam lidos: OK")
db.close()
print("EYE VERSIONING OK")
