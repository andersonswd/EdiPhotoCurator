"""Thread que executa uma tarefa de disco (organizar/gravar XMP/desfazer) fora da interface.
Faz parte do ADAPTADOR Qt (como analyzer.AnalysisWorker): quem decide o fluxo é app/orchestrator.py."""
from PySide6.QtCore import QThread, Signal

from .database import Database


class OrganizeWorker(QThread):
    """Executa `fn(progress, cancelled, db) -> dict`. O resultado sai em `result_ready`; o ciclo de vida termina em
    QThread.finished (quem usa guarda o resultado e conclui no finished, sem .wait())."""
    progress = Signal(int, int, str)
    result_ready = Signal(dict)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        db = Database()
        try:
            result = self.fn(self.progress.emit, lambda: self._cancel, db)
        except Exception as exc:
            result = {"error": f"{type(exc).__name__}: {exc}"}
        finally:
            db.close()
        self.result_ready.emit(result)
