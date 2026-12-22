"""
Execução paralela da análise em lote (SEM Qt): submissão, coleta, cancelamento e resultado estruturado.

`AnalysisWorker` (app/analyzer.py) é só um adaptador: cria o banco na sua thread, liga os callbacks abaixo a
sinais Qt e devolve o controle. Tudo que é regra mora aqui e pode ser testado sem janela e sem processos
(`executor_factory` aceita ThreadPoolExecutor).

Fluxo de `AnalysisBatch.run`:
    submete todas as fotos -> espera os resultados em ordem de conclusão -> para cada uma:
        mescla com o registro (merge_result) -> `on_result(merged)` (persistir/mostrar) -> `on_progress`
    Falha de UMA foto (na análise ou ao persistir) vira `ItemFailure` e o lote continua.
    Cancelar: para de coletar, cancela o que ainda não começou e espera só as fotos em andamento
    (o resultado delas é descartado, como sempre foi).
    Erro inesperado do lote (não conseguiu criar o pool, pool quebrado na submissão...): `fatal_error`; nunca
    escapa como exceção, para a interface sempre conseguir terminar.
"""
import queue
import threading
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass, field

from .core import analyze_record, focus_on_face
from .eye_backends import eyes_current

# O que descreve uma LEITURA de olhos. Se a nova leitura falhar, este bloco anterior (se ainda vale para o mesmo
# arquivo) é mantido inteiro, com a versão/backend que ele realmente tem.
EYE_FIELDS = ("face_count", "ear_min", "ear_main", "eye_sharpness", "faces_json", "eyes_version", "eye_backend")
POLL_SECONDS = 0.2           # de quanto em quanto tempo um pedido de cancelamento é notado


@dataclass(frozen=True)
class ItemFailure:
    key: str
    name: str
    error: str
    stage: str               # "analysis" (processo/mescla) ou "persist" (on_result falhou)


@dataclass
class BatchOutcome:
    total: int = 0
    processed: int = 0                       # fotos cujo resultado foi coletado (sucesso + falha)
    succeeded: int = 0
    failures: list = field(default_factory=list)
    eye_errors: int = 0                      # fotos salvas SEM leitura nova de olhos
    eyes_preserved: int = 0                  # ...das quais a leitura anterior foi mantida
    cancelled: bool = False                  # o cancelamento deixou fotos sem processar
    pool_broken: bool = False                # um processo morreu (memória, crash de modelo...)
    fatal_error: str = ""


# ----------------------------------------------------------------------------- mescla de resultados
def _same_file(a, b):
    return (a.get("analysis_path") == b.get("analysis_path")
            and a.get("file_size") == b.get("file_size")
            and abs((a.get("file_mtime") or 0) - (b.get("file_mtime") or 0)) < 1.0)


def preserve_previous_eyes(merged, previous):
    """Análise COMPLETA em que os olhos falharam: em vez de gravar olhos vazios por cima de uma leitura boa,
    reaproveita a anterior — só se existir, tiver versão e for do MESMO arquivo (tamanho/data/caminho).
    Mantém versão/backend originais (então `eyes_stale` continua verdadeiro se ela já estava defasada) e
    recalcula `focus_on_face` com os rostos preservados."""
    if not previous or previous.get("eyes_version") is None or previous.get("eye_backend") is None:
        return merged
    if not _same_file(previous, merged):
        return merged
    out = {**merged, **{f: previous.get(f) for f in EYE_FIELDS}}
    out["focus_on_face"] = focus_on_face(out)
    out["eyes_preserved"] = True
    return out


def merge_result(record, partial, previous_lookup=None):
    """Registro + resultado do processo -> registro final, com `eyes_stale` refletindo o que está de fato
    guardado. `previous_lookup(key) -> linha anterior|None` só é consultado quando a análise completa ficou sem
    olhos por falha; falha da própria consulta é ignorada (não derruba a foto)."""
    merged = {**record, **partial}
    merged.pop("analysis_mode", None)
    if merged.get("eye_error") and merged.get("eyes_version") is None and previous_lookup is not None:
        try:
            previous = previous_lookup(merged.get("key"))
        except Exception:
            previous = None
        merged = preserve_previous_eyes(merged, previous)
    merged["eyes_stale"] = not eyes_current(merged)
    return merged


# ----------------------------------------------------------------------------- executor
def process_pool(workers):
    return ProcessPoolExecutor(max_workers=workers)


def _display_name(record):
    return record.get("display_name") or record.get("stem") or str(record.get("key", "?"))


class AnalysisBatch:
    def __init__(self, records, workers=1, analyze=analyze_record, executor_factory=process_pool,
                 previous_lookup=None):
        self.records = list(records)
        self.workers = max(1, workers)
        self._analyze = analyze
        self._executor_factory = executor_factory
        self.previous_lookup = previous_lookup        # pode ser definido depois (o banco nasce na thread certa)
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    @property
    def cancelled(self):
        """Houve pedido de cancelamento (mesmo que o lote já estivesse terminando)."""
        return self._cancel.is_set()

    def run(self, on_result=None, on_failure=None, on_progress=None, on_warning=None):
        """Executa o lote e devolve um BatchOutcome. Os callbacks rodam na thread que chamou `run`.
        on_result(merged) · on_failure(ItemFailure) · on_progress(feitas, total, nome) · on_warning(texto)"""
        out = BatchOutcome(total=len(self.records))
        if not self.records or self.cancelled:
            out.cancelled = self.cancelled and bool(self.records)
            return out
        executor = None
        try:
            executor = self._executor_factory(self.workers)
            finished = queue.Queue()
            futures = {}
            for record in self.records:
                fut = executor.submit(self._analyze, record)
                futures[fut] = record
                fut.add_done_callback(finished.put)
            warned, waiting = False, len(futures)
            while waiting:
                try:
                    fut = finished.get(timeout=POLL_SECONDS)
                except queue.Empty:
                    if self.cancelled:
                        break
                    continue
                if self.cancelled:
                    break
                waiting -= 1
                warned = self._handle(fut, futures[fut], out, warned, on_result, on_failure, on_warning)
                if on_progress:
                    on_progress(out.processed, out.total, _display_name(futures[fut]))
            out.cancelled = self.cancelled and out.processed < out.total
        except Exception as exc:
            out.pool_broken = out.pool_broken or isinstance(exc, BrokenProcessPool)
            out.fatal_error = f"{type(exc).__name__}: {exc}"
        finally:
            if executor is not None:
                executor.shutdown(wait=True, cancel_futures=True)
        return out

    def _handle(self, fut, record, out, warned, on_result, on_failure, on_warning):
        out.processed += 1
        key, name = record.get("key", ""), _display_name(record)

        def fail(exc, stage):
            failure = ItemFailure(str(key), name, str(exc) or type(exc).__name__, stage)
            out.failures.append(failure)
            if on_failure:
                on_failure(failure)

        try:
            merged = merge_result(record, fut.result(), self.previous_lookup)
        except Exception as exc:
            if isinstance(exc, BrokenProcessPool):
                out.pool_broken = True
            fail(exc, "analysis")
            return warned
        if merged.get("eye_error"):
            out.eye_errors += 1
            out.eyes_preserved += bool(merged.get("eyes_preserved"))
            if not warned and on_warning:
                warned = True
                note = " A leitura anterior dos olhos foi mantida." if merged.get("eyes_preserved") else ""
                on_warning("Detecção de olhos indisponível (a nitidez foi analisada normalmente): "
                           f"{merged['eye_error']}.{note}")
        try:
            if on_result:
                on_result(merged)
        except Exception as exc:
            fail(exc, "persist")
            return warned
        out.succeeded += 1
        return warned
