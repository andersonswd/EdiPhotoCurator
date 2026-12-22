"""
Veredito de olhos de uma foto (sem Qt). Separa a MEDIÇÃO (cada backend grava EAR por rosto em
`faces_json`) da DECISÃO (esta função). Trocar o modelo de olhos no futuro não obriga a mexer na
triagem, nos filtros nem nos rótulos: todos passam por aqui.

Regra desta versão: o veredito considera só os rostos RELEVANTES —
  * o maior rosto sempre conta;
  * os demais só contam se a área for >= EYE_MIN_REL_AREA do maior e a confiança da detecção
    >= EYE_MIN_DET_SCORE.
Assim um rosto minúsculo/desfocado no fundo (landmarks ruins) não reprova sozinho a foto do grupo.
Os limites são PONTO DE PARTIDA, ainda não validados com fotos reais: use tools/eval_eyes.py.
"""
import json

from .config import EAR_CLOSED, EAR_SQUINT, EYE_MIN_DET_SCORE, EYE_MIN_REL_AREA


def _face_area(face):
    try:
        x0, y0, x1, y1 = face["box"]
        return max(0.0, (x1 - x0) * (y1 - y0))
    except (KeyError, TypeError, ValueError):
        return 0.0


def _faces(rec):
    raw = rec.get("faces_json")
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return [f for f in data if isinstance(f, dict)] if isinstance(data, list) else []


def _face_ear(face):
    each = face.get("ear_each")
    if isinstance(each, list) and each:
        vals = [v for v in each if isinstance(v, (int, float))]
        if vals:
            return float(min(vals))
    ear = face.get("ear")
    return float(ear) if isinstance(ear, (int, float)) else None


def split_faces(faces, min_rel_area=None, min_det=None):
    """-> (relevantes, ignorados)."""
    min_rel_area = EYE_MIN_REL_AREA if min_rel_area is None else min_rel_area
    min_det = EYE_MIN_DET_SCORE if min_det is None else min_det
    scored = [(f, _face_ear(f)) for f in faces]
    scored = [(f, e) for f, e in scored if e is not None]
    if not scored:
        return [], []
    biggest = max(scored, key=lambda fe: _face_area(fe[0]))
    top_area = _face_area(biggest[0])
    keep, drop = [], []
    for f, e in scored:
        if f is biggest[0]:
            keep.append((f, e))
            continue
        det = f.get("det_score")
        det_ok = det is None or det >= min_det
        area_ok = top_area <= 0 or _face_area(f) >= min_rel_area * top_area
        (keep if (det_ok and area_ok) else drop).append((f, e))
    return keep, drop


def relevant_ear(rec):
    """Menor EAR individual entre os rostos relevantes. Sem faces_json: cai no `ear_min` gravado."""
    keep, _drop = split_faces(_faces(rec))
    if keep:
        return min(e for _f, e in keep)
    return rec.get("ear_min")


def eye_verdict(rec, ear_closed=EAR_CLOSED, ear_squint=EAR_SQUINT):
    """
    -> {'state', 'ear', 'n_faces', 'n_used', 'n_ignored'}
    state: 'no_analysis' | 'no_face' | 'unknown' | 'closed' | 'squint' | 'open'
           | 'marked_closed' | 'marked_open'   (marcação humana C/V vence sempre)
    """
    base = {"state": "no_analysis", "ear": None, "n_faces": 0, "n_used": 0, "n_ignored": 0}
    flag = rec.get("eyes_flag")
    n = rec.get("face_count")
    keep, drop = split_faces(_faces(rec))
    ear = min(e for _f, e in keep) if keep else rec.get("ear_min")
    used = len(keep) if keep else (n or 0)
    base.update(ear=ear, n_faces=n or 0, n_used=used, n_ignored=len(drop))
    if flag == "closed":
        base["state"] = "marked_closed"
    elif flag == "open":
        base["state"] = "marked_open"
    elif n is None:
        base["state"] = "no_analysis"
    elif n == 0:
        base["state"] = "no_face"
    elif ear is None:
        base["state"] = "unknown"
    elif ear <= ear_closed:
        base["state"] = "closed"
    elif ear < ear_squint:
        base["state"] = "squint"
    else:
        base["state"] = "open"
    return base
