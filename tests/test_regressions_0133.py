"""Regressões da 0.13.3: sequência com rejeição manual, reversão que falha e Desfazer depois de uma cópia."""
import tempfile
from pathlib import Path

from tests._helpers import isolate_appdata

isolate_appdata()

from app import organizer                                   # noqa: E402
from app.triage import evaluate_triage_plan                 # noqa: E402

THRESHOLDS = (100, 200, 0.15, 0.2)


def _photo(key, second, sharp, decision="Pendente", source=None):
    return {"key": key, "display_name": key, "taken_at": f"2026-01-01T10:00:{second:02d}", "phash": "ff00" * 4,
            "face_count": 0, "sharpness_score": sharp, "decision": decision, "decision_source": source}


def _plan(*photos):
    return evaluate_triage_plan(list(photos), THRESHOLDS)["plan"]


def test_manual_rejection_is_not_champion():
    plan = _plan(_photo("a", 0, 500, "Rejeitada", "manual"), _photo("b", 1, 300))
    assert "a" not in plan, plan
    assert plan["b"][0] == "Aprovada", plan


def test_sequence_fully_rejected_by_hand_is_left_alone():
    plan = _plan(_photo("a", 0, 500, "Rejeitada", "manual"), _photo("b", 1, 300, "Rejeitada", "legacy"))
    assert plan == {}, plan


def test_sequence_without_manual_decisions_keeps_behaviour():
    plan = _plan(_photo("a", 0, 500), _photo("b", 1, 300))
    assert plan["a"][0] == "Aprovada" and plan["b"][0] == "Rejeitada", plan


def _shoot(root, name):
    folder = root / name
    folder.mkdir()
    raw, jpg = folder / "f0.ARW", folder / "f0.JPG"
    raw.write_bytes(b"raw")
    jpg.write_bytes(b"jpg")
    rec = {"key": f"{str(folder).lower()}|f0", "stem": "f0", "raw_path": str(raw), "jpeg_path": str(jpg),
           "decision": "Aprovada"}
    return folder, [rec], (raw, jpg)


def test_failed_rollback_is_journaled_and_undoable():
    root = Path(tempfile.mkdtemp())
    folder, recs, originals = _shoot(root, "ensaio")
    journals = root / "journals"
    real, calls = organizer.transfer, []

    def flaky(src, dst, mode="move"):
        calls.append(src)
        if len(calls) > 1:                      # falha o 2º arquivo E a devolução do 1º
            raise PermissionError("arquivo em uso")
        return real(src, dst, mode)

    organizer.transfer = flaky
    try:
        result = organizer.execute(organizer.build_plan(recs, folder, "move"), journal_dir=journals)
    finally:
        organizer.transfer = real
    assert result["done"] == 0 and result["journal"], result
    assert any("fora do lugar" in line for line in result["failed"]), result
    assert not originals[0].exists() and originals[1].exists()
    undone = organizer.undo(result["journal"])
    assert not undone["failed"], undone
    assert all(p.exists() for p in originals)


def test_copy_does_not_hide_previous_move():
    root = Path(tempfile.mkdtemp())
    journals = root / "journals"
    a, recs_a, _ = _shoot(root, "a")
    b, recs_b, _ = _shoot(root, "b")
    organizer.execute(organizer.build_plan(recs_a, a, "move"), journal_dir=journals)
    organizer.execute(organizer.build_plan(recs_b, b, "copy"), journal_dir=journals)
    assert organizer.describe_journal(organizer.latest_journal(journals))["mode"] == "move"
    organizer.undo(organizer.latest_journal(journals))
    # sem mais nada para desfazer, a cópia volta a ser devolvida (a tela explica que não há o que reverter)
    assert organizer.describe_journal(organizer.latest_journal(journals))["mode"] == "copy"


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
    print("REGRESSIONS 0133 OK")
