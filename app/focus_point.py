"""Extração robusta do ponto/área de foco (AF) dos metadados da câmera (Sony MakerNotes / EXIF)."""
from pathlib import Path

try:
    import exifread
except ImportError:
    exifread = None


def _ints(tag):
    if tag is None:
        return []
    vals = getattr(tag, "values", None)
    if vals is None:
        return []
    if isinstance(vals, (bytes, bytearray)):
        return list(vals)
    if isinstance(vals, (int, float)):
        return [int(vals)]
    out = []
    for v in vals:
        try:
            out.append(int(v))
        except Exception:
            pass
    return out


def _orientation_code(tags) -> int:
    for key in ("Image Orientation", "EXIF Orientation"):
        tag = tags.get(key)
        vals = _ints(tag)
        if vals:
            return vals[0]
        s = str(tag or "").lower()
        if "90 cw" in s or "rotated 90" in s:
            return 6
        if "270" in s or "90 ccw" in s:
            return 8
        if "180" in s:
            return 3
    return 1


def _rotate_norm_box(fx: float, fy: float, fw: float, fh: float, orientation: int):
    """Converte coordenadas do sensor (paisagem) para a imagem já rotacionada pelo EXIF."""
    if orientation == 6:  # 90° CW
        return 1.0 - fy, fx, fh, fw
    if orientation == 8:  # 270° CW / 90° CCW
        return fy, 1.0 - fx, fh, fw
    if orientation == 3:  # 180°
        return 1.0 - fx, 1.0 - fy, fw, fh
    return fx, fy, fw, fh


def _find_tag_by_suffix(tags, suffixes):
    for key, val in tags.items():
        kl = key.lower()
        for suf in suffixes:
            if kl.endswith(suf.lower()):
                return val
    return None


def extract_focus_info(path: str, img_w: int = None, img_h: int = None) -> dict:
    """
    Extrai coordenadas normalizadas (0..1) do ponto/quadro de foco AF do arquivo (.ARW / .JPG).
    Suporta Sony Alpha (FocusLocation, Tag 0x2027, Tag 0x2009, FocusPosition2, FocusFrameSize)
    e aplica rotação conforme EXIF Orientation para alinhar com a imagem exibida.
    """
    out = {
        "focus_x": None,
        "focus_y": None,
        "focus_w": None,
        "focus_h": None,
        "focus_mode": None,
    }
    if exifread is None or not path:
        return out

    p = Path(path)
    if not p.exists():
        return out

    try:
        with open(p, "rb") as fh:
            # details=True é obrigatório para MakerNotes; não usar stop_tag em ARW/TIFF
            tags = exifread.process_file(fh, details=True)
    except Exception:
        return out

    if not tags:
        return out

    orientation = _orientation_code(tags)

    mode_tag = _find_tag_by_suffix(tags, ("FocusMode", "AFAreaMode", "Tag 0x201B", "Tag 0x201C"))
    if mode_tag is not None:
        val = str(mode_tag).strip()
        if val:
            out["focus_mode"] = val

    fx = fy = fw = fh_norm = None

    # 1. Sony FocusLocation (Tag 0x2027): [img_w, img_h, focus_x, focus_y] ou [img_w, img_h, focus_x, focus_y, fw, fh]
    fl_tag = _find_tag_by_suffix(tags, ("FocusLocation", "Tag 0x2027"))
    fl = _ints(fl_tag)
    if len(fl) >= 4 and fl[0] > 0 and fl[1] > 0:
        ref_w, ref_h, raw_x, raw_y = fl[0], fl[1], fl[2], fl[3]
        if 0 <= raw_x <= ref_w and 0 <= raw_y <= ref_h:
            fx = raw_x / float(ref_w)
            fy = raw_y / float(ref_h)
            if len(fl) >= 6 and fl[4] > 0 and fl[5] > 0:
                fw = min(0.5, max(0.03, fl[4] / float(ref_w)))
                fh_norm = min(0.5, max(0.03, fl[5] / float(ref_h)))
    elif len(fl) >= 2 and fl[0] > 0 and fl[1] > 0:
        # Quando vem apenas [x, y], compara com resolução do sensor (paisagem)
        sensor_w = max(img_w or 0, img_h or 0) if orientation in (6, 8) else (img_w or 0)
        sensor_h = min(img_w or 0, img_h or 0) if orientation in (6, 8) else (img_h or 0)
        if sensor_w and sensor_h and fl[0] <= sensor_w and fl[1] <= sensor_h:
            fx = fl[0] / float(sensor_w)
            fy = fl[1] / float(sensor_h)

    # 2. Sony FocusPosition2 (Tag 0x2009 ou similar)
    if fx is None:
        fp2_tag = _find_tag_by_suffix(tags, ("FocusPosition2", "FocusPosition", "Tag 0x2009"))
        fp2 = _ints(fp2_tag)
        if len(fp2) >= 2 and (fp2[0] > 0 or fp2[1] > 0):
            scale = 1000.0 if max(fp2[:2]) > 255 else 255.0
            if 0 <= fp2[0] <= scale and 0 <= fp2[1] <= scale:
                fx = fp2[0] / scale
                fy = fp2[1] / scale

    # 3. Tamanho do quadro AF (FocusFrameSize / Tag 0x2028)
    if fx is not None and (fw is None or fh_norm is None):
        ffs_tag = _find_tag_by_suffix(tags, ("FocusFrameSize", "Tag 0x2028"))
        ffs = _ints(ffs_tag)
        sensor_w = max(img_w or 0, img_h or 0) if orientation in (6, 8) else (img_w or 0)
        sensor_h = min(img_w or 0, img_h or 0) if orientation in (6, 8) else (img_h or 0)
        if len(ffs) >= 2 and sensor_w and sensor_h and ffs[0] > 0 and ffs[1] > 0:
            fw = min(0.45, max(0.03, ffs[0] / float(sensor_w)))
            fh_norm = min(0.45, max(0.03, ffs[1] / float(sensor_h)))
        else:
            fw = 0.08
            fh_norm = 0.08

    if fx is not None and fy is not None:
        fx, fy, fw, fh_norm = _rotate_norm_box(fx, fy, fw or 0.08, fh_norm or 0.08, orientation)
        out["focus_x"] = round(max(0.0, min(1.0, fx)), 4)
        out["focus_y"] = round(max(0.0, min(1.0, fy)), 4)
        out["focus_w"] = round(max(0.02, min(0.8, fw)), 4)
        out["focus_h"] = round(max(0.02, min(0.8, fh_norm)), 4)

    return out
