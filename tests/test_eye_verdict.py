"""Veredito de olhos separado da medição (passo 4). Sem Qt. python -m tests.test_eye_verdict"""
import json
import os
import tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_verdict_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")

from app.eye_verdict import eye_verdict, relevant_ear, split_faces
from app.presentation import eye_label
from app.triage import evaluate_triage_plan

TH = (8.0, 25.0, 0.12, 0.17)


def face(side, ear, det=0.9, other=None):
    return {"box": [0.2, 0.2, 0.2 + side, 0.2 + side], "ear": ear,
            "ear_each": [ear, other if other is not None else ear + 0.03], "det_score": det}


def rec(faces, **kw):
    r = {"key": kw.pop("key", "k"), "face_count": len(faces), "faces_json": json.dumps(faces) if faces else None,
         "ear_min": min((f["ear_each"][0] for f in faces), default=None), "eyes_flag": None}
    r.update(kw)
    return r


def state(r):
    return eye_verdict(r, TH[2], TH[3])["state"]


# 1. registros antigos (sem faces_json): comportamento idêntico ao da 0.10.8
for ear, label in ((0.05, "Olhos fechados?"), (0.12, "Olhos fechados?"), (0.15, "Olhos semicerrados?"),
                   (0.30, "Olhos abertos (sem suspeita)")):
    old = {"face_count": 1, "ear_min": ear}
    assert eye_label(old, TH[2], TH[3]) == label, (ear, eye_label(old, TH[2], TH[3]))
assert eye_label({}, *TH[2:]) == "Olhos: não analisado" and eye_label({"face_count": 0}, *TH[2:]) == "Sem rosto detectado"
assert eye_label({"face_count": 1, "ear_min": None}, *TH[2:]) == "Olhos: resultado inconclusivo"
assert eye_label({"face_count": 1, "ear_min": 0.3, "eyes_flag": "closed"}, *TH[2:]) == "Olhos fechados (marcado)"
print("1. registros sem faces_json mantêm os mesmos rótulos da versão anterior: OK")

# 2. rosto minúsculo/duvidoso no fundo não decide sozinho
big_open = face(0.30, 0.28)
tiny_closed = face(0.03, 0.02)                               # área 1% do maior
r = rec([big_open, tiny_closed])
assert r["ear_min"] == 0.02 and relevant_ear(r) == 0.28
v = eye_verdict(r, TH[2], TH[3])
assert v["state"] == "open" and v["n_ignored"] == 1 and v["n_used"] == 1
low_conf = face(0.25, 0.02, det=0.55)                        # grande, mas detecção pouco confiável
assert state(rec([big_open, low_conf])) == "open"
print("2. rosto pequeno ou pouco confiável é ignorado no veredito (e contado): OK")

# 3. rosto comparável com olho fechado CONTA (continua conservador)
second = face(0.26, 0.04)                                    # ~75% da área do maior
assert state(rec([big_open, second])) == "closed"
assert state(rec([face(0.30, 0.04, other=0.28)])) == "closed"          # um olho fechado basta
assert state(rec([face(0.30, 0.15)])) == "squint"
keep, drop = split_faces(json.loads(rec([big_open, second, tiny_closed])["faces_json"]))
assert len(keep) == 2 and len(drop) == 1
print("3. rostos comparáveis continuam valendo; pior olho do rosto vale: OK")

# 4. marcação humana vence sempre; o maior rosto nunca é descartado por confiança baixa
assert state(rec([big_open], eyes_flag="closed")) == "marked_closed"
assert state(rec([face(0.3, 0.02, det=0.5)])) == "closed"
print("4. marcação C/V vence; maior rosto sempre conta: OK")

# 5. a triagem usa o veredito: rosto de fundo não reprova; olho fechado de verdade reprova
def one(faces, key):
    r = rec(faces, key=key, sharpness_score=60.0, taken_at="2026-12-07T10:00:00.000", phash="00" * 8,
            display_name=key, decision="Pendente")
    plan = evaluate_triage_plan([r], TH)["plan"]
    return plan[key]


dec, reason = one([big_open, tiny_closed], "fundo")
assert dec == "Aprovada", (dec, reason)                      # na 0.10.8: Rejeitada ("Olho fechado (EAR 0.02)")
dec, reason = one([face(0.30, 0.03)], "fechado")
assert dec == "Rejeitada" and "Olho fechado" in reason, (dec, reason)
dec, reason = one([face(0.30, 0.15)], "semi")
assert dec == "Pendente" and "Revisar olhos" in reason
print("5. triagem: fundo não reprova; olho fechado reprova; semicerrado vai para revisão: OK")

# 6. calibração usa o mesmo EAR do veredito
from app.database import Database
db = Database(tmp / "t.sqlite3")
for key, faces, flag in (("a", [big_open, tiny_closed], "open"), ("b", [face(0.3, 0.05)], "closed")):
    r = rec(faces)
    db.upsert_analysis({"key": key, "stem": key, "analysis_path": key, "file_mtime": 1.0, "file_size": 1,
                        "face_count": r["face_count"], "ear_min": r["ear_min"], "faces_json": r["faces_json"],
                        "analysis_version": 6})
    db.save_eyes_flag(key, flag)
assert sorted(db.eye_calibration_rows()) == [(0.05, True), (0.28, False)]
db.close()
print("6. calibração de olhos usa o EAR dos rostos relevantes: OK")
print("EYE VERDICT OK")
