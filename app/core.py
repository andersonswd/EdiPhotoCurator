"""Trabalho pesado de analise de UMA foto. Roda em processos separados."""
import hashlib
import json
import os
import time
from datetime import datetime

import cv2
import imagehash
import numpy as np
from PIL import Image

from .config import ANALYSIS_MAX_SIDE, ANALYSIS_VERSION, CACHE_DIR, THUMB_MAX
from .eye_backends import (backend_version, current_backend_name, eyes_enabled, get_backend,
                           validate_eye_result)
from .focus_point import extract_focus_info
from .image_loader import load_image_and_exif
from .sharpness import exposure_metrics, sharpness_metrics

cv2.setNumThreads(1)  # o paralelismo vem dos processos; evita brigar por nucleos

def thumb_cache_path(record):
    sig = f'{record["key"]}|{int(record["file_mtime"])}|{record["file_size"]}'
    name = hashlib.sha1(sig.encode("utf-8")).hexdigest()[:24] + ".jpg"
    return CACHE_DIR / name


def focus_on_face(result: dict):
    """1 se o ponto de foco cai sobre algum rosto de `faces_json` (com 18% de folga), 0 se há rostos e o foco está
    fora deles, None se não há ponto de foco ou rostos. Puro: só usa campos do próprio resultado."""
    fx, fy = result.get("focus_x"), result.get("focus_y")
    if fx is None or fy is None:
        return None
    try:
        faces = json.loads(result.get("faces_json") or "[]")
    except ValueError:
        faces = []
    if not faces:
        return None
    for f in faces:
        bx0, by0, bx1, by1 = f["box"]
        mx = (bx1 - bx0) * 0.18
        my = (by1 - by0) * 0.18
        if (bx0 - mx) <= fx <= (bx1 + mx) and (by0 - my) <= fy <= (by1 + my):
            return 1
    return 0


def _evaluate_focus_region(gray: np.ndarray, result: dict):
    fx, fy = result.get("focus_x"), result.get("focus_y")
    fw, fh = result.get("focus_w") or 0.08, result.get("focus_h") or 0.08
    result["focus_sharpness"] = None
    result["focus_on_face"] = None
    if fx is None or fy is None:
        return

    h, w = gray.shape[:2]
    x0 = max(0, int((fx - fw / 2.0) * w))
    y0 = max(0, int((fy - fh / 2.0) * h))
    x1 = min(w, int((fx + fw / 2.0) * w))
    y1 = min(h, int((fy + fh / 2.0) * h))
    if x1 - x0 >= 8 and y1 - y0 >= 8:
        roi = cv2.GaussianBlur(gray[y0:y1, x0:x1], (3, 3), 0)
        result["focus_sharpness"] = float(cv2.Laplacian(roi, cv2.CV_32F).var())

    result["focus_on_face"] = focus_on_face(result)


def _ms(t0):
    return round((time.perf_counter() - t0) * 1000.0, 1)


def _run_eyes(im, gray, result, timings):
    """Roda o backend de olhos atual. Se falhar, a nitidez continua valendo: os olhos ficam sem versão e
    só eles voltam à fila (não a foto inteira).

    - Backend e versão são lidos UMA vez (o que roda é o que é carimbado).
    - O resultado é validado e só entra em `result` se estiver completo (tudo ou nada).
    - `timings["eyes"]` só existe quando há uma leitura de olhos; a tentativa que falhou vai para
      `timings["eyes_failed"]`, para não contaminar a média de 'olhos' nem sugerir uma leitura que não existe."""
    result["eyes_version"] = None
    result["eye_backend"] = None
    if not eyes_enabled():
        return
    t0 = time.perf_counter()
    try:
        name = current_backend_name()
        version = backend_version(name)
        found = validate_eye_result(get_backend(name).analyze(np.asarray(im), gray), name)
    except Exception as exc:
        result["eye_error"] = f"{type(exc).__name__}: {exc}"
        timings["eyes_failed"] = _ms(t0)
        return
    result.update(found)
    result["eyes_version"] = version
    result["eye_backend"] = name
    timings["eyes"] = _ms(t0)
    timings.pop("eyes_failed", None)      # uma falha anterior deixou de valer


def analyze_one(record: dict) -> dict:
    timings = {}
    t_all = time.perf_counter()
    t0 = time.perf_counter()
    im, info = load_image_and_exif(record["analysis_path"], ANALYSIS_MAX_SIDE)
    gray = cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2GRAY)
    timings["decode"] = _ms(t0)

    result = {}
    t0 = time.perf_counter()
    result.update(sharpness_metrics(gray))
    result.update(exposure_metrics(gray))
    timings["sharp"] = _ms(t0)
    result.update(info)
    if not result.get("taken_at"):
        result["taken_at"] = datetime.fromtimestamp(record["file_mtime"]).isoformat(
            timespec="milliseconds")

    # Extrai ponto de foco do RAW (preferencialmente, pois preserva MakerNotes completos) ou JPEG
    t0 = time.perf_counter()
    focus_src = record.get("raw_path") or record.get("analysis_path")
    result.update(extract_focus_info(focus_src, im.width, im.height))
    if result.get("focus_x") is None and focus_src != record.get("analysis_path"):
        result.update(extract_focus_info(record["analysis_path"], im.width, im.height))
    timings["focus"] = _ms(t0)

    t0 = time.perf_counter()
    thumb = im.copy()
    thumb.thumbnail((THUMB_MAX, THUMB_MAX), Image.Resampling.BILINEAR, reducing_gap=2.0)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = thumb_cache_path(record)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    thumb.save(tmp, format="JPEG", quality=85)
    os.replace(tmp, path)

    result["phash"] = str(imagehash.phash(thumb))
    result["thumb_path"] = str(path)
    timings["thumb"] = _ms(t0)

    # A análise BASE está completa aqui; os olhos têm versão própria (podem ser refeitos sozinhos).
    result["analysis_version"] = ANALYSIS_VERSION
    _run_eyes(im, gray, result, timings)

    _evaluate_focus_region(gray, result)
    timings["total"] = _ms(t_all)
    result["timings_json"] = json.dumps(timings)
    return result


def analyze_eyes_only(record: dict) -> dict:
    """Refaz SÓ os olhos de uma foto já analisada (novo backend/versão). Mantém nitidez, miniatura,
    pHash e foco; `record` deve trazer os campos gravados (focus_x/y/w/h)."""
    t_all = time.perf_counter()
    timings = {}
    try:
        previous = json.loads(record.get("timings_json") or "{}")
        if isinstance(previous, dict):          # lixo no banco (lista, número) não derruba o passe de olhos
            timings.update(previous)
    except ValueError:
        pass
    t0 = time.perf_counter()
    im, _info = load_image_and_exif(record["analysis_path"], ANALYSIS_MAX_SIDE)
    gray = cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2GRAY)
    timings["decode_eyes_pass"] = _ms(t0)
    result = {"face_count": None, "ear_min": None, "ear_main": None, "eye_sharpness": None,
              "faces_json": None}
    _run_eyes(im, gray, result, timings)
    if result.get("eye_error"):
        # Falhou: devolve SÓ o erro. A leitura anterior, sua versão e os tempos gravados continuam valendo
        # (descrevem a leitura que ficou no banco) e, como a versão segue defasada, a foto continua na fila.
        return {"eye_error": result["eye_error"]}
    merged = {**record, **result}
    _evaluate_focus_region(gray, merged)
    result["focus_sharpness"] = merged.get("focus_sharpness")
    result["focus_on_face"] = merged.get("focus_on_face")
    timings["eyes_pass_total"] = _ms(t_all)
    result["timings_json"] = json.dumps(timings)
    return result


def analyze_record(record: dict) -> dict:
    """Ponto de entrada dos processos: análise completa ou só olhos, conforme `analysis_mode`."""
    if record.get("analysis_mode") == "eyes":
        return analyze_eyes_only(record)
    return analyze_one(record)
