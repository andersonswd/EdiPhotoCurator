"""Avaliação dos métodos de olhos contra marcações C/V (passo 1). Sem Qt. python -m tests.test_eye_eval"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_eval_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")

from app import eye_eval
from app.database import Database

ROOT = Path(__file__).parent.parent
db = Database(tmp / "t.sqlite3")
TH = (8.0, 25.0, 0.12, 0.17)


def face(area_side, ear, det=0.9):
    return {"box": [0.1, 0.1, 0.1 + area_side, 0.1 + area_side], "ear": ear, "ear_each": [ear, ear + 0.02],
            "det_score": det}


def photo(key, flag, faces, vlm=None):
    ear_min = min((f["ear_each"][0] for f in faces), default=None)
    db.upsert_analysis({"key": key, "stem": key, "analysis_path": key, "file_mtime": 1.0, "file_size": 1,
                        "face_count": len(faces), "ear_min": ear_min,
                        "faces_json": json.dumps(faces) if faces else None, "analysis_version": 6})
    db.save_eyes_flag(key, flag)
    if vlm:
        db.create_vlm_run("r_" + key, "m", "http://localhost", 1)
        db.save_vlm_assessment("r_" + key, key, "m", {"decision": "Pendente", "eyes_status": vlm})


# fechadas (C)
photo(r"d:\ens\a|closed_ok", "closed", [face(0.3, 0.05)], vlm="closed")
photo(r"d:\ens\a|closed_miss", "closed", [face(0.3, 0.25)], vlm="inconclusive")
# abertas (V)
photo(r"d:\ens\a\sub|open_ok", "open", [face(0.3, 0.28)], vlm="open")
photo(r"d:\ens\a|open_bg", "open", [face(0.3, 0.27), face(0.02, 0.03)], vlm="closed")   # rosto minúsculo "fechado"
photo(r"d:\ens\a2|open_mid", "open", [face(0.3, 0.14)])                                  # entre os limites
photo(r"d:\ens_x\a|open_noface", "open", [])
db.commit()

rows = db.eye_eval_rows()
assert len(rows) == 6 and {r["eyes_flag"] for r in rows} == {"closed", "open"}
print("1. linhas rotuladas lidas do banco (com a última leitura da IA): OK")

m = eye_eval.evaluate(rows, eye_eval.predict_ear, TH)
assert (m["n_closed"], m["n_open"]) == (2, 4)
assert m["recall_closed"] == 0.5 and m["false_reject_rate"] == 0.25      # open_bg reprovada por rosto minúsculo
assert m["review_load_open"] == 0.25 and abs(m["coverage"] - 5 / 6) < 1e-9
r = eye_eval.evaluate(rows, eye_eval.predict_ear_relevant, TH)
assert r["false_reject_rate"] == 0.0 and r["recall_closed"] == 0.5       # filtro de relevância tira o falso alarme
v = eye_eval.evaluate(rows, eye_eval.predict_vlm, TH)
assert v["recall_closed"] == 0.5 and v["false_reject_rate"] == 0.25 and v["coverage"] == 0.5
print("2. métricas (EAR todos / EAR relevantes / IA Local): OK")

sw = eye_eval.sweep_ear(rows)
recalls = [rc for _v, rc, _fr in sw]
assert recalls == sorted(recalls) and sw[0][0] == 0.06
print("3. varredura do limite: recall não diminui quando o corte sobe: OK")

# filtro por pasta: pasta e subpastas, sem confundir "a" com "a2" nem tratar "_" como curinga
keys = {r["key"] for r in db.eye_eval_rows(r"d:\ens\a")}
assert keys == {r"d:\ens\a|closed_ok", r"d:\ens\a|closed_miss", r"d:\ens\a\sub|open_ok", r"d:\ens\a|open_bg"}, keys
assert {r["key"] for r in db.eye_eval_rows("d:\\ens_x\\a\\")} == {r"d:\ens_x\a|open_noface"}
assert db.eye_eval_rows(r"d:\ensXx") == []
print("4. filtro por pasta: OK")

rep = eye_eval.format_report(rows, TH)
assert "ATENÇÃO: poucos rótulos" in rep and "ia local" in rep
db.close()

# o relatório por linha de comando é somente leitura e informa quando não há rótulos
out = subprocess.run([sys.executable, "tools/eval_eyes.py", "--db", str(tmp / "t.sqlite3"), "--sweep"],
                     capture_output=True, text=True, cwd=ROOT, env={**os.environ})
assert out.returncode == 0 and "Fotos rotuladas: 2" in out.stdout and "Varredura" in out.stdout, out.stdout + out.stderr
empty = Database(tmp / "vazio.sqlite3"); empty.close()
out = subprocess.run([sys.executable, "tools/eval_eyes.py", "--db", str(tmp / "vazio.sqlite3")],
                     capture_output=True, text=True, cwd=ROOT, env={**os.environ})
assert out.returncode == 1 and "Nenhuma foto com marcação" in out.stdout
print("5. tools/eval_eyes.py (com e sem rótulos): OK")
print("EYE EVAL OK")
