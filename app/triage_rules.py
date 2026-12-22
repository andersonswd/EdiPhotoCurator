"""Fluxos de triagem em lote (Python PURO, sem Qt): o que perguntar, o que aplicar e o que dizer depois.

Cada ação tem duas fases, como no Finalizar e na Ingestão:
    proposta = flows.plan_*()    # lê o estado, NÃO altera nada; diz se há o que fazer e qual é a pergunta
    resultado = flows.apply_*(proposta)   # só depois da confirmação; devolve um `Outcome`
A interface (app/triage_controller.py) mostra as perguntas/diálogos e traduz o `Outcome` em sinais; uma automação chama as
mesmas funções. As regras de decisão em si estão em app/batch_service.py (BatchService) e app/triage.py.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .batch_service import BackupFailed, sequence_best_updates
from .config import thresholds_are_calibrated


@dataclass(frozen=True)
class Outcome:
    """O que aconteceu e o que a interface deve fazer depois."""
    changed: bool                        # decisões mudaram: reconstruir a galeria
    message: str                         # linha para a barra de status
    show_grid: bool = False              # voltar ao modo grade
    filter: Optional[str] = None         # mostrar este filtro (ex.: "Pendentes")
    result_text: str = ""                # texto do diálogo de resultado (auto-triagem)


@dataclass(frozen=True)
class AutoProposal:
    status: str                          # ready | nothing
    text: str = ""                       # nothing: explicação
    plan: dict = field(default_factory=dict)       # {chave: (decisão, motivo)}
    stats: dict = field(default_factory=dict)      # {"Aprovada": n, "Rejeitada": n, "Pendente": n}
    warning: str = ""                    # limiares não calibrados
    total: int = 0                       # fotos analisadas na pasta

    @property
    def ready(self) -> bool:
        return self.status == "ready"


@dataclass(frozen=True)
class Proposal:
    """Pergunta Sim/Não (undo, destaques, reset) ou aviso."""
    status: str                          # ready | nothing | cannot
    title: str = ""
    text: str = ""
    payload: object = None               # dado para o apply_*

    @property
    def ready(self) -> bool:
        return self.status == "ready"


@dataclass(frozen=True)
class ClearProposal:
    counts: dict                         # auto, human, eyes, vlm, total


class TriageFlows:
    def __init__(self, store, batch, calibrated=thresholds_are_calibrated):
        self.store = store
        self.batch = batch
        self._calibrated = calibrated

    # ----------------------------------------------------------------- auto-triagem
    def plan_auto(self) -> Optional[AutoProposal]:
        if not self.store.records_by_key:
            return None
        plan, stats = self.batch.plan_auto_triage()
        if not plan:
            return AutoProposal("nothing", text=(
                "Não há novas sugestões para aplicar.\n\n"
                "As fotos já têm decisões manuais ou já foram classificadas pela Auto-Triagem. "
                "As decisões existentes foram preservadas."))
        warn = ""
        if not self._calibrated():
            warn = ("\n\n⚠ Os limiares de nitidez/olhos ainda NÃO foram calibrados com as suas fotos "
                    "(são valores iniciais). Confira as rejeitadas antes de finalizar.")
        return AutoProposal("ready", plan=plan, stats=stats, warning=warn, total=len(self.store.records_by_key))

    def apply_auto(self, p: AutoProposal) -> Outcome:
        stats = p.stats
        n = self.batch.apply_auto({k: d for k, (d, _r) in p.plan.items()},
                                  {k: r for k, (_d, r) in p.plan.items()}, "auto-triagem")
        result_text = (
            "Auto-Triagem aplicada\n\n"
            f"Sugestões de aprovação: {stats['Aprovada']}\n"
            f"Sugestões de rejeição: {stats['Rejeitada']}\n"
            f"Pendentes para revisão: {stats['Pendente']}\n\n"
            "Estas são classificações automáticas, não aprovações/rejeições confirmadas pela Edi. "
            "Revise as fotos na grade usando os filtros Aprovadas, Rejeitadas e Pendentes. "
            "Você pode corrigir qualquer classificação clicando na decisão da foto. "
            "Use \"Desfazer último lote\" para reverter as classificações automáticas ainda não alteradas."
        )
        return Outcome(
            changed=bool(n), show_grid=True, filter="Pendentes" if stats["Pendente"] > 0 else None,
            message=(f"Auto-Triagem aplicada: {stats['Aprovada']} sugestões de aprovação, "
                     f"{stats['Rejeitada']} sugestões de rejeição, {stats['Pendente']} para revisar."),
            result_text=result_text)

    # ---------------------------------------------------------------------- desfazer
    def plan_undo(self) -> Proposal:
        f, data = self.batch.find_last_journal()
        if f is None:
            return Proposal("nothing", "Desfazer último lote", "Não há nenhuma operação em lote para desfazer nesta pasta.")
        restore, kept = self.batch.plan_undo(data)
        when = data["created"].replace("T", " ")
        label = data.get("label", "lote")
        if not restore:
            return Proposal("cannot", "Desfazer último lote",
                            f"O último lote ({label}, {when}) já não pode "
                            f"ser desfeito: as {kept} fotos foram alteradas depois por você.")
        return Proposal("ready", "Desfazer último lote",
                        f"Desfazer \"{label}\" de {when}?\n\n"
                        f"• {len(restore)} fotos voltam ao estado anterior\n"
                        f"• {kept} fotos foram alteradas por você depois e serão mantidas",
                        payload=(f, restore, kept))

    def apply_undo(self, p: Proposal) -> Outcome:
        f, restore, kept = p.payload
        self.batch.undo(f, restore)
        return Outcome(True, f"Lote desfeito: {len(restore)} fotos restauradas, {kept} mantidas.")

    # ------------------------------------------------------------ destaques / reset / limpar
    def plan_bests(self, ordered_records) -> Optional[Proposal]:
        if not ordered_records:
            return None
        updates = sequence_best_updates(ordered_records)
        if not updates:
            return Proposal("nothing", "Aprovar destaques", "Nenhum destaque pendente de sequência encontrado.")
        return Proposal("ready", "Aprovar destaques",
                        f"Aprovar {len(updates)} fotos pendentes que são o destaque (mais nítido) de sua "
                        "sequência?\nSerão marcadas como decisão automática e podem ser desfeitas em "
                        "\"Desfazer último lote\".", payload=updates)

    def apply_bests(self, p: Proposal) -> Outcome:
        updates = p.payload
        n = self.batch.apply_auto(updates, {k: "Destaque da sequência (mais nítida)" for k in updates},
                                  "destaques de sequência")
        return Outcome(bool(n), f"{len(updates)} destaques de sequência aprovados (automático; dá para desfazer).")

    def plan_reset(self) -> Optional[Proposal]:
        """Só reseta decisões AUTOMÁTICAS; decisões manuais/legadas nunca são apagadas aqui."""
        if not self.store.records_by_key:
            return None
        autos, protected = self.batch.plan_reset_autos()
        if not autos:
            return Proposal("nothing", "Resetar decisões automáticas",
                            f"Não há decisões automáticas nesta pasta.\n{protected} decisões manuais/legadas foram "
                            "mantidas. Para apagar também essas, use \"Limpar avaliações da pasta...\".")
        return Proposal("ready", "Resetar decisões automáticas",
                        f"Voltar {len(autos)} decisões AUTOMÁTICAS para Pendente?\n"
                        f"{protected} decisões manuais/legadas não serão alteradas.\n\nVocê poderá desfazer em "
                        "\"Desfazer último lote\".", payload=autos)

    def apply_reset(self, p: Proposal) -> Outcome:
        n = self.batch.reset_autos(p.payload)
        return Outcome(True, f"{n} decisões automáticas voltaram para Pendente (dá para desfazer).")

    def plan_clear(self) -> Optional[ClearProposal]:
        if not self.store.records_by_key:
            return None
        return ClearProposal(self.batch.clear_counts())

    def apply_clear(self, options: dict) -> Optional[Outcome]:
        """Limpa avaliações da pasta atual (faz cópia do banco antes e registra lote desfazível)."""
        if not any(options.values()):
            return None
        try:
            res = self.batch.clear(options)
        except BackupFailed as exc:
            return Outcome(False, f"Limpeza NÃO realizada: {exc}. Nada foi alterado. Confira o espaço em disco e "
                                  "tente de novo.")
        msg = f"Limpeza concluída: {res['changed']} fotos alteradas"
        if res["removed_vlm"]:
            msg += f", {res['removed_vlm']} avaliações da IA removidas"
        msg += ". "
        if res["changed"]:
            msg += "Decisões e marcas podem ser desfeitas em \"Desfazer último lote\". "
        if res["backup"]:
            msg += f"Cópia do banco: {res['backup']}"
        return Outcome(True, msg)
