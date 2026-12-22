import os
from pathlib import Path
from .config import SUPPORTED_RAW, SUPPORTED_JPEG


def scan_folder(folder: str):
    """
    Uma entrada por fotografia, pareando ARW e JPEG com o mesmo nome (na mesma
    pasta). O JPEG e preferido para a analise. Nunca move/renomeia/altera nada.
    """
    by_key = {}
    for root, _dirs, files in os.walk(folder):
        for name in files:
            path = Path(root) / name
            ext = path.suffix.lower()
            if ext not in SUPPORTED_RAW and ext not in SUPPORTED_JPEG:
                continue
            key = f"{str(path.parent).lower()}|{path.stem.lower()}"
            item = by_key.setdefault(key, {
                "key": key, "stem": path.stem,
                "raw_path": None, "jpeg_path": None,
            })
            if ext in SUPPORTED_RAW:
                item["raw_path"] = str(path)
            else:
                item["jpeg_path"] = str(path)

    results = []
    for item in by_key.values():
        item["analysis_path"] = item["jpeg_path"] or item["raw_path"]
        item["display_name"] = item["stem"]
        try:
            st = os.stat(item["analysis_path"])
            item["file_mtime"], item["file_size"] = st.st_mtime, st.st_size
        except OSError:
            continue
        results.append(item)
    return sorted(results, key=lambda x: (x["analysis_path"].lower()))
