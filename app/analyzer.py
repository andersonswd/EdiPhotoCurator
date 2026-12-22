"""Adaptador Qt da análise em lote. A regra (pool de processos, coleta, cancelamento, erros por foto) está em
app/analysis_runner.py e não conhece Qt; aqui só: criar o banco NESTA thread, ligar callbacks a sinais e garantir
que `finished_all` sempre seja emitido (a interface depende dele para destravar os botões)."""
from PySide6.QtCore import QThread, Signal

from .analysis_runner import AnalysisBatch, BatchOutcome, ItemFailure, merge_result  # noqa: F401 (reexporta)
from .config import WORKERS
from .database import Database


class AnalysisWorker(QThread):
    progress = Signal(int, int, str)
    item_done = Signal(dict)
    failed = Signal(str)
    finished_all = Signal()

    def __init__(self, records, workers=WORKERS):       # único parâmetro com padrão: os testes ajustam __defaults__
        super().__init__()
        self.records = records
        self.workers = max(1, workers)
        self.outcome = None                              # BatchOutcome, preenchido ao terminar
        self._batch = AnalysisBatch(records, self.workers)

    def cancel(self):
        self._batch.cancel()

    @property
    def cancelled(self):
        return self._batch.cancelled

    def run(self):
        db = None
        try:
            db = Database()
            self._batch.previous_lookup = lambda key: db.get_many([key]).get(key)

            def persist(merged):
                db.upsert_analysis(merged)
                self.item_done.emit(merged)

            def on_progress(done, total, name):
                if done % 25 == 0:
                    db.commit()
                self.progress.emit(done, total, name)

            self.outcome = self._batch.run(
                on_result=persist,
                on_failure=lambda f: self.failed.emit(f"{f.name}: {f.error}"),
                on_progress=on_progress,
                on_warning=self.failed.emit)
            if self.outcome.fatal_error:
                self.failed.emit(f"Análise interrompida: {self.outcome.fatal_error}")
        except Exception as exc:                         # ex.: banco indisponível
            self.failed.emit(f"Análise interrompida: {type(exc).__name__}: {exc}")
        finally:
            try:
                if db is not None:
                    db.close()                           # confirma o que faltava gravar
            except Exception as exc:
                self.failed.emit(f"Falha ao finalizar o banco: {type(exc).__name__}: {exc}")
            self.finished_all.emit()
