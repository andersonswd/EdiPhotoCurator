"""Execução SÍNCRONA e sem Qt para o orquestrador (automações, scripts, testes de ponta a ponta).

`HeadlessRunner` implementa a porta TaskRunner de app/orchestrator.py: em vez de threads, executa a tarefa
dentro de `run_analysis` / `run_undo` e devolve cada evento ao orquestrador (`analysis_result`,
`analysis_progress`, `analysis_finished`, `undo_finished`...). Quando `flow.start_analysis()` retorna, a análise
já terminou. É o mesmo contrato que a janela cumpre com AnalysisWorker/OrganizeWorker (QThread).

    runner = HeadlessRunner(workers=2)
    flow = FlowOrchestrator(store, observer, runner, db=db)
    runner.bind(flow)
    flow.open_folder(pasta); flow.start_analysis()          # bloqueia até concluir
"""
from __future__ import annotations

from . import ingest_rules
from .analysis_runner import AnalysisBatch, process_pool
from .database import Database


class HeadlessRunner:
    def __init__(self, workers: int = 1, executor_factory=process_pool, db_factory=Database):
        self.workers = workers
        self._executor_factory = executor_factory
        self._db_factory = db_factory
        self.flow = None
        self._batch = None

    def bind(self, flow) -> "HeadlessRunner":
        self.flow = flow
        return self

    # ---- TaskRunner
    def run_analysis(self, todo: list) -> None:
        flow, db = self.flow, self._db_factory()
        batch = self._batch = AnalysisBatch(todo, workers=self.workers, executor_factory=self._executor_factory,
                                            previous_lookup=lambda key: db.get_many([key]).get(key))

        def persist(merged):
            db.upsert_analysis(merged)
            flow.analysis_result(merged)

        def on_progress(done, total, name):
            if done % 25 == 0:
                db.commit()
            flow.analysis_progress(done, total, name)

        try:
            out = batch.run(on_result=persist,
                            on_failure=lambda f: flow.analysis_failed(f"{f.name}: {f.error}"),
                            on_progress=on_progress, on_warning=flow.analysis_failed)
            if out.fatal_error:
                flow.analysis_failed(f"Análise interrompida: {out.fatal_error}")
        except Exception as exc:                             # ex.: banco indisponível
            flow.analysis_failed(f"Análise interrompida: {type(exc).__name__}: {exc}")
        finally:
            try:
                db.close()
            except Exception as exc:
                flow.analysis_failed(f"Falha ao finalizar o banco: {type(exc).__name__}: {exc}")
            self._batch = None
        flow.analysis_finished(batch.cancelled)

    def stop_analysis(self) -> None:
        if self._batch is not None:
            self._batch.cancel()

    def run_undo(self, task) -> None:
        self.flow.undo_finished(self._run_task(task, self.flow.undo_progress))

    def run_organize(self, task) -> None:
        self.flow.organize_finished(self._run_task(task, self.flow.organize_progress))

    def stop_organize(self) -> None:
        pass                                                   # síncrono: não há como cancelar de fora

    def run_ingest(self, plan, files) -> None:
        flow = self.flow
        res = ingest_rules.run_safely(plan, files, progress=flow.ingest_progress, cancelled=lambda: False,
                                      on_log=flow.ingest_log, api=flow._ingest_api)
        flow.ingest_finished(res)

    def stop_ingest(self) -> None:
        pass

    def _run_task(self, task, progress) -> dict:
        db = self._db_factory()
        try:
            return task(progress, lambda: False, db)
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}
        finally:
            db.close()
