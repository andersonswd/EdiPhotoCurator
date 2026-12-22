"""Regressões da 0.5: cobertura dos tiles, EAR individual e calibração manual."""
import os
import tempfile
from pathlib import Path

os.environ.setdefault("LOCALAPPDATA", str(Path(tempfile.mkdtemp()) / "appdata"))

import numpy as np

from app.eyes import EyeAnalyzer, _anchors
from app.presentation import eye_label
from app.database import Database


class EmptyDetector:
    def __init__(self):
        self.calls = 0

    def run(self, _outputs, _inputs):
        self.calls += 1
        return (np.zeros((1, 2304, 16), dtype=np.float32),
                np.full((1, 2304, 1), -100.0, dtype=np.float32))


def test_tiles_cover_large_frame():
    analyzer = EyeAnalyzer.__new__(EyeAnalyzer)
    analyzer.det = EmptyDetector()
    analyzer._det_in = "input"
    analyzer._anchors = _anchors()
    found = analyzer._detect(np.zeros((800, 1200, 3), dtype=np.uint8))
    assert found == []
    # global + tiles de 512 + tiles de 320; evita regressão para um único passe.
    assert analyzer.det.calls > 20, analyzer.det.calls


def test_eye_label_manual_and_conservative():
    assert eye_label({"face_count": 1, "ear_min": 0.12}) == "Olhos fechados?"
    assert eye_label({"face_count": 1, "ear_min": 0.24}) == "Olhos abertos (sem suspeita)"
    assert eye_label({"face_count": 1, "ear_min": None}) == "Olhos: resultado inconclusivo"
    assert eye_label({"face_count": 1, "ear_min": 0.3, "eyes_flag": "closed"}) == "Olhos fechados (marcado)"
    assert eye_label({"face_count": 1, "ear_min": 0.1, "eyes_flag": "open"}) == "Olhos abertos (marcado)"


def test_calibration_uses_only_manual_open_closed_labels():
    db_path = Path(tempfile.mkdtemp()) / "test.sqlite3"
    db = Database(db_path)
    db.conn.execute("INSERT INTO photos (key, ear_min, eyes_flag, decision) VALUES (?, ?, ?, ?)",
                    ("closed", 0.08, "closed", "Pendente"))
    db.conn.execute("INSERT INTO photos (key, ear_min, eyes_flag, decision) VALUES (?, ?, ?, ?)",
                    ("open", 0.28, "open", "Pendente"))
    db.conn.execute("INSERT INTO photos (key, ear_min, decision) VALUES (?, ?, ?)",
                    ("approved_only", 0.31, "Aprovada"))
    rows = db.eye_calibration_rows()
    assert rows == [(0.08, True), (0.28, False)], rows
    db.close()


if __name__ == "__main__":
    test_tiles_cover_large_frame()
    test_eye_label_manual_and_conservative()
    test_calibration_uses_only_manual_open_closed_labels()
    print("test_eye_v05: OK")
