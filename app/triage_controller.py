"""
Fluxos de triagem em lote: auto-triagem, destaques de sequência, reset, limpar e desfazer.

A REGRA está no BatchService (sem Qt). Aqui ficam só os diálogos de confirmação e a tradução do
resultado em sinais que a janela principal conecta:
  stateChanged()          algo mudou: reconstruir a galeria
  message(texto)          mensagem para a barra de status
  filterRequested(nome)   mostrar outro filtro
  showGridRequested()     voltar ao modo grade
"""
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QDialog

from .dialogs import (
    ClearEvaluationsDialog, ContentDialog, TriagePlanDialog, TriageResultDialog, ask_confirm, show_message,
)
from .triage_rules import Outcome, TriageFlows


class TriageController(QObject):
    """Adaptador Qt dos fluxos de triagem: pergunta (diálogos) e traduz o `Outcome` em sinais. As regras estão em
    app/triage_rules.py (TriageFlows, sem Qt). `gate()` (opcional) diz se uma ação em lote pode começar agora: a janela
    passa o do orquestrador, que recusa com tarefa em andamento (análise, IA Local, organização, ingestão)."""
    stateChanged = Signal()
    message = Signal(str)
    filterRequested = Signal(str)
    showGridRequested = Signal()

    def __init__(self, store, batch, window=None, gate=None, flows=None, record=None):
        super().__init__(window)
        self.store = store
        self._record = record           # callable(kind, title, text, folder=, summary=, level=) -> Histórico (opcional)
        self.batch = batch
        self.window = window            # só para ancorar os diálogos
        self.flows = flows or TriageFlows(store, batch)
        self.gate = gate

    def _allowed(self):
        return self.gate() if self.gate else True

    def _ask(self, title, text):
        return ask_confirm(self.window, title, text)

    def _tell(self, title, text):
        show_message(self.window, "info", title, text)

    def _log_history(self, out: Outcome, title: str):
        """Guarda o resultado no Histórico (o pop-up some ao fechar; o registro fica). Nunca atrapalha a triagem."""
        if self._record is None or not out.message:
            return
        try:
            self._record("triagem", title, out.result_text or out.message, folder=self.store.current_folder,
                         summary=out.message, level="info" if out.changed else "warning")
        except Exception:
            pass

    def _finish(self, out: Outcome, title: str = ""):
        """Tradução padrão do resultado em sinais (ordem preservada: estado, grade, filtro, mensagem)."""
        if title:
            self._log_history(out, title)
        if out.changed:
            self.stateChanged.emit()
        if out.show_grid:
            self.showGridRequested.emit()
        if out.filter:
            self.filterRequested.emit(out.filter)
        self.message.emit(out.message)

    # ----------------------------------------------------------------- auto-triagem
    def run_auto_triage(self):
        if not self._allowed():
            return
        p = self.flows.plan_auto()
        if p is None:
            return
        if not p.ready:
            ContentDialog("Auto-Triagem", p.text, self.window, min_width=500, min_height=260).exec()
            return
        review = TriagePlanDialog(p.total, p.stats, p.warning, self.window)
        if review.exec() != QDialog.DialogCode.Accepted or not review.apply_requested:
            return
        out = self.flows.apply_auto(p)
        self._finish(out, "Auto-Triagem")
        result_dialog = TriageResultDialog(out.result_text, self.window)
        result_dialog.exec()
        if result_dialog.selected_filter:
            self.filterRequested.emit(result_dialog.selected_filter)
            self.showGridRequested.emit()

    # ---------------------------------------------------------------------- desfazer
    def undo(self):
        """Desfaz o último lote (auto-triagem, destaques, reset ou limpeza)."""
        if not self._allowed():
            return
        p = self.flows.plan_undo()
        if not p.ready:
            self._tell(p.title, p.text)
            return
        if not self._ask(p.title, p.text):
            return
        self._finish(self.flows.apply_undo(p), "Desfazer lote de triagem")

    # ------------------------------------------------------------ destaques/reset/limpar
    def approve_sequence_bests(self, ordered_records):
        if not self._allowed():
            return
        p = self.flows.plan_bests(ordered_records)
        if p is None:
            return
        if not p.ready:
            self._tell(p.title, p.text)
            return
        if not self._ask(p.title, p.text):
            return
        self._finish(self.flows.apply_bests(p), "Aprovar o melhor de cada sequência")

    def reset_autos(self):
        """Só reseta decisões AUTOMÁTICAS; decisões manuais/legadas nunca são apagadas aqui."""
        if not self._allowed():
            return
        p = self.flows.plan_reset()
        if p is None:
            return
        if not p.ready:
            self._tell(p.title, p.text)
            return
        if not self._ask(p.title, p.text):
            return
        self._finish(self.flows.apply_reset(p), "Resetar decisões automáticas")

    def clear_evaluations(self):
        """Limpa avaliações da pasta atual. Faz cópia do banco antes e registra lote desfazível."""
        if not self._allowed():
            return
        p = self.flows.plan_clear()
        if p is None:
            return
        c = p.counts
        dlg = ClearEvaluationsDialog(c["auto"], c["human"], c["eyes"], c["vlm"], c["total"], self.window)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        out = self.flows.apply_clear(dlg.options())
        if out is not None:
            self._finish(out, "Limpar avaliações")
