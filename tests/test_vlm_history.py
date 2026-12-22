"""Testes de regressão da VLM: histórico independente e parsing conservador."""
import os
import sys
import tempfile
import types
from pathlib import Path

os.environ.setdefault("LOCALAPPDATA", str(Path(tempfile.mkdtemp()) / "appdata"))

# O parser não depende de Qt; stubs permitem testá-lo em ambientes sem PySide6.
if "PySide6" not in sys.modules:
    qt = types.ModuleType("PySide6")
    qtcore = types.ModuleType("PySide6.QtCore")
    class _QThread:
        pass
    def _signal(*_args, **_kwargs):
        return object()
    qtcore.QThread = _QThread
    qtcore.Signal = _signal
    qt.QtCore = qtcore
    sys.modules["PySide6"] = qt
    sys.modules["PySide6.QtCore"] = qtcore

from app.database import Database
from app.vlm_client import _parse_vlm_json


def test_vlm_does_not_replace_human_decision():
    db = Database(Path(tempfile.mkdtemp()) / "curator.sqlite3")
    db.conn.execute("INSERT INTO photos (key, decision, decision_source) VALUES (?, ?, ?)",
                    ("p1", "Aprovada", "manual"))
    db.conn.commit()
    db.create_vlm_run("r1", "qwen2.5-vl-7b-instruct", "http://localhost:1234/v1/chat/completions", 1, 1)
    verdict = {
        "decision": "Rejeitada", "eyes_status": "closed", "eyes_reason": "claramente fechados",
        "sharpness_status": "acceptable", "sharpness_reason": "nítida",
        "expression": "natural", "composition": "boa", "technical_issues": [],
        "reason": "sugestão independente", "raw_response": "{}",
    }
    db.save_vlm_assessment("r1", "p1", "qwen2.5-vl-7b-instruct", verdict)
    photo = db.get_many(["p1"])["p1"]
    assessment = db.get_latest_vlm_assessment("p1")
    assert photo["decision"] == "Aprovada"
    assert photo["decision_source"] == "manual"
    assert assessment["suggestion"] == "Rejeitada"
    assert assessment["reason"] == "sugestão independente"
    db.close()


def test_parser_is_conservative_with_boolean_strings():
    parsed = _parse_vlm_json('{"decision":"Pendente","eyes_open":"false","sharp_ok":"false","reason":"teste"}')
    assert parsed["eyes_status"] == "inconclusive"
    assert parsed["sharpness_status"] == "inconclusive"
    assert parsed["decision"] == "Pendente"


def test_parser_rejects_non_object_json():
    try:
        _parse_vlm_json('["not", "an", "object"]')
    except ValueError:
        pass
    else:
        raise AssertionError("JSON que não é objeto deveria falhar")


def test_legacy_provenance_migration_preserves_decision():
    import sqlite3
    path = Path(tempfile.mkdtemp()) / "old.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE photos (key TEXT PRIMARY KEY, decision TEXT DEFAULT 'Pendente', decision_source TEXT, decision_reason TEXT, updated_at TEXT DEFAULT CURRENT_TIMESTAMP)")
    conn.execute("INSERT INTO photos (key, decision, decision_source) VALUES ('old', 'Aprovada', 'manual')")
    conn.commit()
    conn.close()
    db = Database(path)
    row = db.get_many(["old"])["old"]
    assert row["decision"] == "Aprovada"
    assert row["decision_source"] == "legacy"
    db.close()


if __name__ == "__main__":
    test_vlm_does_not_replace_human_decision()
    test_parser_is_conservative_with_boolean_strings()
    test_parser_rejects_non_object_json()
    test_legacy_provenance_migration_preserves_decision()
    print("test_vlm_history: OK")
