"""Leitura de imagens e EXIF. Sem dependencia de Qt (roda nos processos filhos)."""
import io
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps

_RASTER = {".jpg", ".jpeg", ".png", ".tif", ".tiff"}


def _num(value):
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return None if f != f else f  # descarta NaN (IFDRational com denominador 0)


def parse_exif(exif):
    if not exif:
        return {}
    try:
        sub = exif.get_ifd(0x8769)
    except Exception:
        sub = {}

    def pick(tag):
        v = sub.get(tag)
        return v if v is not None else exif.get(tag)

    out = {}
    raw_dt = pick(0x9003) or exif.get(0x0132)
    if isinstance(raw_dt, bytes):
        raw_dt = raw_dt.decode(errors="ignore")
    if isinstance(raw_dt, str):
        try:
            d = datetime.strptime(raw_dt.strip()[:19], "%Y:%m:%d %H:%M:%S")
            frac = str(pick(0x9291) or "").strip()
            frac = (frac if frac.isdigit() else "0").ljust(3, "0")[:3]
            out["taken_at"] = d.strftime("%Y-%m-%dT%H:%M:%S") + "." + frac
        except ValueError:
            pass

    iso = pick(0x8827)
    if isinstance(iso, (tuple, list)) and iso:
        iso = iso[0]
    iso = _num(iso)
    out.update({
        "shutter_s": _num(pick(0x829A)),
        "aperture": _num(pick(0x829D)),
        "iso": int(iso) if iso else None,
        "focal_mm": _num(pick(0x920A)),
        "camera": (str(exif.get(0x0110) or "").strip() or None),
        "lens": (str(pick(0xA434) or "").strip() or None),
    })
    return out


def _reduce(im, max_side):
    if max_side and max(im.size) > max_side:
        im.thumbnail((max_side, max_side), Image.Resampling.BILINEAR, reducing_gap=2.0)
    return im


def load_image_and_exif(path: str, max_side=None):
    """
    Devolve (PIL RGB, dict EXIF). Para JPEG usa 'draft': o decodificador
    descarta resolucao ja na decodificacao (varias vezes mais rapido em 24 MP).
    Para ARW usa a previa JPEG embutida (rawpy) -- ver nota no README.
    """
    p = Path(path)
    ext = p.suffix.lower()

    if ext in _RASTER:
        with Image.open(p) as im:
            info = parse_exif(im.getexif())
            if max_side and im.format == "JPEG":
                im.draft("RGB", (max_side, max_side))
            out = ImageOps.exif_transpose(im).convert("RGB")
        return _reduce(out, max_side), info

    if ext == ".arw":
        import rawpy
        with rawpy.imread(str(p)) as raw:
            thumb = raw.extract_thumb()
            flip = raw.sizes.flip
            if thumb.format == rawpy.ThumbFormat.JPEG:
                im = Image.open(io.BytesIO(thumb.data))
                info = parse_exif(im.getexif())
                if im.getexif().get(0x0112, 1) not in (None, 1):
                    im = ImageOps.exif_transpose(im)
                elif flip == 3:
                    im = im.rotate(180)
                elif flip == 5:
                    im = im.rotate(90, expand=True)
                elif flip == 6:
                    im = im.rotate(270, expand=True)
                return _reduce(im.convert("RGB"), max_side), info
            return _reduce(Image.fromarray(thumb.data).convert("RGB"), max_side), {}

    raise ValueError(f"Formato de imagem nao suportado: {p.suffix}")


def load_pil_image(path: str, max_side=None):
    return load_image_and_exif(path, max_side)[0]
