"""Regras de sequência da Auto-Triagem.  python -m tests.test_triage_sequences"""
from tests._helpers import isolate_appdata

isolate_appdata()

from app.triage import evaluate_triage_plan    # noqa: E402

TH = (100, 200, 0.15, 0.2)          # nitidez baixa, média; olho fechado, semicerrado


def photo(key, second, sharp, **extra):
    return {"key": key, "display_name": key, "taken_at": f"2026-01-01T10:00:{second:02d}", "phash": "ff00" * 4,
            "face_count": 0, "sharpness_score": sharp, "decision": "Pendente", "decision_source": None, **extra}


def decisions(*photos, **kw):
    return {k: v[0] for k, v in evaluate_triage_plan(list(photos), TH, **kw)["plan"].items()}


def main():
    # campeã aprovada: suplente claramente inferior é rejeitada, a próxima fica para revisão
    assert decisions(photo("a", 0, 500), photo("b", 1, 480), photo("c", 2, 300)) == {
        "a": "Aprovada", "b": "Pendente", "c": "Rejeitada"}
    # olho fechado marcado derruba a mais nítida
    assert decisions(photo("a", 0, 500, eyes_flag="closed"), photo("b", 1, 300)) == {"a": "Rejeitada", "b": "Aprovada"}
    # campeã duvidosa: ninguém é descartado por comparação
    assert decisions(photo("a", 0, 150), photo("b", 1, 120)) == {"a": "Pendente", "b": "Pendente"}
    # sequência toda ruim: a melhor fica para revisar antes de rejeitar
    assert decisions(photo("a", 0, 30), photo("b", 1, 20)) == {"a": "Pendente", "b": "Rejeitada"}
    # decisões manuais nunca entram no plano; automáticas podem ser reavaliadas
    manual = dict(decision="Aprovada", decision_source="manual")
    auto = dict(decision="Rejeitada", decision_source="auto")
    assert decisions(photo("a", 0, 500, **manual), photo("b", 1, 300, **auto)) == {"b": "Rejeitada"}
    assert set(decisions(photo("a", 0, 500, **manual), photo("b", 1, 300), preserve_manual=False)) == {"a", "b"}
    # duas sequências e uma avulsa não se misturam
    other = dict(phash="00ff" * 4)
    far = dict(phash="0f0f" * 4, taken_at="2026-01-01T12:00:00")
    assert decisions(photo("a", 0, 500), photo("b", 1, 300), photo("c", 30, 500, **other),
                     photo("d", 31, 300, **other), photo("e", 0, 500, **far)) == {
        "a": "Aprovada", "b": "Rejeitada", "c": "Aprovada", "d": "Rejeitada", "e": "Aprovada"}
    print("TRIAGE SEQUENCES OK")


if __name__ == "__main__":
    main()
