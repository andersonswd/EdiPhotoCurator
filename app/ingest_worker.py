"""Thread da ingestão (adaptador Qt, como analyzer.AnalysisWorker). A regra e o tratamento de erro estão em
app/ingest_rules.run_safely; quem decide o fluxo é app/orchestrator.py."""
from PySide6.QtCore import QThread, Signal

from . import ingest_rules


class IngestWorker(QThread):
    """Roda a ingestão fora da thread da interface. O resultado sai em `done`; conclua no QThread.finished."""
    progress = Signal(str, int, int, str)
    logLine = Signal(str)
    done = Signal(object)

    def __init__(self, plan, files):
        super().__init__()
        self.plan, self.files, self._cancel = plan, files, False

    def cancel(self):
        self._cancel = True

    def run(self):
        res = ingest_rules.run_safely(self.plan, self.files, progress=self.progress.emit,
                                      cancelled=lambda: self._cancel, on_log=self.logLine.emit)
        self.done.emit(res)
