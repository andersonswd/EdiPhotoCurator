"""Etapa 6c — fluxos de triagem em lote sem Qt (app/triage_rules.py): planejar, perguntar, aplicar.
python -m tests.test_triage_rules"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
from app.triage_rules import AutoProposal, Outcome, Proposal, TriageFlows  # noqa: E402

out = subprocess.run([sys.executable, "-c", "import sys, app.triage_rules; print(any(m.startswith('PySide6') for m in sys.modules))"],
                     cwd=ROOT, capture_output=True, text=True)
assert out.stdout.strip() == "False", out.stdout + out.stderr


class Store:
    def __init__(self, n=3):
        self.records_by_key = {f"k{i}": {"key": f"k{i}"} for i in range(n)}


class Batch:
    """BatchService falso: registra o que foi aplicado."""
    def __init__(self):
        self.plan = {"k0": ("Aprovada", "nítida"), "k1": ("Rejeitada", "borrada"), "k2": ("Pendente", "dúvida")}
        self.stats = {"Aprovada": 1, "Rejeitada": 1, "Pendente": 1}
        self.journal = ("j.json", {"created": "2026-12-07T10:00:00", "label": "auto-triagem"})
        self.undo_plan = ([("k0", {})], 2)
        self.autos, self.protected = ["k0", "k1"], 3
        self.changed = 2
        self.calls = []

    def plan_auto_triage(self): return self.plan, self.stats
    def apply_auto(self, decs, reasons, label): self.calls.append(("apply_auto", decs, reasons, label)); return self.changed
    def find_last_journal(self): return self.journal
    def plan_undo(self, data): return self.undo_plan
    def undo(self, f, restore): self.calls.append(("undo", f, restore))
    def plan_reset_autos(self): return self.autos, self.protected
    def reset_autos(self, keys): self.calls.append(("reset", keys)); return len(keys)
    def clear_counts(self): return {"auto": 1, "human": 2, "eyes": 3, "vlm": 4, "total": 6}

    def clear(self, opts):
        self.calls.append(("clear", opts))
        return {"changed": 5, "removed_vlm": 2, "backup": "b.sqlite3"}


# ---- 1. auto-triagem: nada a fazer | pronta (com aviso de calibração) | aplicar
b, calibrated = Batch(), [False]
flows = TriageFlows(Store(), b, calibrated=lambda: calibrated[0])
assert TriageFlows(Store(0), b).plan_auto() is None                              # nenhuma foto analisada
b.plan = {}
p = flows.plan_auto()
assert p.status == "nothing" and not p.ready and "Não há novas sugestões para aplicar." in p.text
b.plan = {"k0": ("Aprovada", "nítida"), "k1": ("Rejeitada", "borrada"), "k2": ("Pendente", "dúvida")}
p = flows.plan_auto()
assert p.ready and p.total == 3 and p.stats == b.stats and "NÃO foram calibrados" in p.warning
calibrated[0] = True
assert flows.plan_auto().warning == ""
o = flows.apply_auto(p)
assert b.calls[-1] == ("apply_auto", {"k0": "Aprovada", "k1": "Rejeitada", "k2": "Pendente"},
                       {"k0": "nítida", "k1": "borrada", "k2": "dúvida"}, "auto-triagem")
assert o.changed and o.show_grid and o.filter == "Pendentes"
assert o.message == "Auto-Triagem aplicada: 1 sugestões de aprovação, 1 sugestões de rejeição, 1 para revisar."
assert "Sugestões de aprovação: 1" in o.result_text and "Desfazer último lote" in o.result_text
b.changed = 0
b.stats = {"Aprovada": 2, "Rejeitada": 0, "Pendente": 0}
o = flows.apply_auto(AutoProposal("ready", plan=b.plan, stats=b.stats))
assert not o.changed and o.filter is None                                          # sem pendentes: não muda o filtro
print("1. auto-triagem: plano, aviso de calibração e aplicação: OK")

# ---- 2. desfazer lote: nada | não dá mais | pronto
b.journal = (None, None)
p = flows.plan_undo()
assert p.status == "nothing" and p.text == "Não há nenhuma operação em lote para desfazer nesta pasta."
b.journal = ("j.json", {"created": "2026-12-07T10:00:00", "label": "auto-triagem"})
b.undo_plan = ([], 4)
p = flows.plan_undo()
assert p.status == "cannot" and "as 4 fotos foram alteradas depois por você" in p.text and "2026-12-07 10:00:00" in p.text
b.undo_plan = ([("k0", {}), ("k1", {})], 1)
p = flows.plan_undo()
assert p.ready and "• 2 fotos voltam ao estado anterior" in p.text and "• 1 fotos foram alteradas" in p.text
o = flows.apply_undo(p)
assert b.calls[-1][0] == "undo" and o == Outcome(True, "Lote desfeito: 2 fotos restauradas, 1 mantidas.")
print("2. desfazer lote: nada, impossível, pronto: OK")

# ---- 3. destaques de sequência
b.changed = 2
assert flows.plan_bests([]) is None
recs = [{"key": "a", "decision": "Pendente", "group_size": 2, "is_best": True},
        {"key": "b", "decision": "Pendente", "group_size": 2, "is_best": False},
        {"key": "c", "decision": "Aprovada", "group_size": 2, "is_best": True}]       # só pendentes e destaque entram
p = flows.plan_bests(recs)
assert p.ready and "Aprovar 1 fotos pendentes" in p.text and set(p.payload) == {"a"}
o = flows.apply_bests(p)
assert b.calls[-1][3] == "destaques de sequência" and b.calls[-1][2] == {"a": "Destaque da sequência (mais nítida)"}
assert o.changed and o.message == "1 destaques de sequência aprovados (automático; dá para desfazer)."
assert flows.plan_bests([{"key": "x", "decision": "Aprovada", "group_size": 2, "is_best": True}]).status == "nothing"
print("3. destaques de sequência: OK")

# ---- 4. resetar automáticas e limpar avaliações
assert TriageFlows(Store(0), b).plan_reset() is None
b.autos = []
p = flows.plan_reset()
assert p.status == "nothing" and "3 decisões manuais/legadas foram mantidas" in p.text
b.autos = ["k0", "k1"]
p = flows.plan_reset()
assert p.ready and "Voltar 2 decisões AUTOMÁTICAS para Pendente?" in p.text and p.payload == ["k0", "k1"]
o = flows.apply_reset(p)
assert o.changed and o.message == "2 decisões automáticas voltaram para Pendente (dá para desfazer)."
assert TriageFlows(Store(0), b).plan_clear() is None
cp = flows.plan_clear()
assert cp.counts == {"auto": 1, "human": 2, "eyes": 3, "vlm": 4, "total": 6}
assert flows.apply_clear({"auto": False, "human": False, "eyes": False, "vlm": False}) is None      # nada marcado
o = flows.apply_clear({"auto": True, "human": False, "eyes": False, "vlm": True})
assert o.changed and o.message.startswith("Limpeza concluída: 5 fotos alteradas, 2 avaliações da IA removidas. ")
assert "Desfazer último lote" in o.message and o.message.endswith("Cópia do banco: b.sqlite3")
print("4. resetar automáticas e limpar avaliações: OK")
print("TRIAGE RULES OK")
