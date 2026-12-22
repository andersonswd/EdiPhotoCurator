"""Medição de tempo por etapa (passo 2). Sem Qt. python -m tests.test_timing"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_timing_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")

from app import timing
from app.core import analyze_one
from app.database import Database

ROOT = Path(__file__).parent.parent

assert timing.percentile([1, 2, 3, 4, 5], 50) == 3 and timing.percentile([], 50) is None
s = timing.summarize([10, 20, None, 30])
assert s["n"] == 3 and s["mean"] == 20 and s["max"] == 30
parsed = timing.parse_timings([json.dumps({"eyes": 100, "total": 150}), "lixo{", None, json.dumps([1]),
                               json.dumps({"eyes": 300, "total": 350, "x": "texto"})])
assert parsed == {"eyes": [100.0, 300.0], "total": [150.0, 350.0]}
assert timing.project_seconds(500, 3000, 4) == 375 and timing.human(375) == "6 min" and timing.human(40000) == "11.1 h"
print("1. estatística de tempos (mediana, p95, projeção, linhas inválidas ignoradas): OK")

# análise real de uma foto: todas as etapas medidas e gravadas
db = Database(tmp / "t.sqlite3")
img = ROOT / "tests" / "data" / "face_test.jpg"
st = img.stat()
rec = {"key": "k1", "stem": "face_test", "display_name": "face_test", "analysis_path": str(img),
       "raw_path": None, "jpeg_path": str(img), "file_mtime": st.st_mtime, "file_size": st.st_size}
res = analyze_one(rec)
t = json.loads(res["timings_json"])
assert set(t) == {"decode", "sharp", "focus", "thumb", "eyes", "total"}, t
assert t["total"] >= max(v for k, v in t.items() if k != "total")
assert res["eyes_version"] == 1 and res["eye_backend"] == "blazeface_ear"
db.upsert_analysis({**rec, **res}); db.commit()
assert len(db.timing_rows()) == 1
print("2. analyze_one grava tempo por etapa e versão dos olhos:", {k: round(v) for k, v in t.items()}, "ms: OK")

# IA Local: só o tempo é guardado; avaliações antigas (sem tempo) não entram na estatística
db.create_vlm_run("r1", "m", "http://localhost:1234", 2)
db.save_vlm_assessment("r1", "k1", "m", {"decision": "Pendente", "elapsed_s": 12.34})
db.save_vlm_assessment("r1", "k1", "m", {"decision": "Pendente"})
assert db.vlm_elapsed_seconds() == [12.34] and db.count_photos() == 1
print("3. tempo da IA Local gravado (sem alterar o comportamento dela): OK")
db.close()

out = subprocess.run([sys.executable, "tools/timing_report.py", "--db", str(tmp / "t.sqlite3"), "--photos", "3000",
                      "--workers", "4"], capture_output=True, text=True, cwd=ROOT, env={**os.environ})
assert out.returncode == 0 and "olhos (detecção+EAR)" in out.stdout and "IA Local (VLM) — 1 avaliações" in out.stdout \
    and "3000 fotos" in out.stdout, out.stdout + out.stderr
print("4. tools/timing_report.py: OK")
print("TIMING OK")
