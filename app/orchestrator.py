"""Orquestrador do fluxo do EdiPhotoCurator — Python PURO (nenhum import de Qt).

Quem decide O QUE pode acontecer agora e em QUE ORDEM mora aqui; quem mostra e executa mora na janela
(app/main.py), que é apenas um *adaptador visual*. Documentação completa: docs/ORCHESTRATOR.md.

    entrada (eventos/pedidos)                       saída (efeitos)
    ─────────────────────────                       ──────────────
    MainWindow / script / agente  ──►  FlowOrchestrator  ──►  FlowObserver (mostra, pergunta, avisa)
    workers (Qt) via adaptador    ──►                    ──►  TaskRunner   (inicia/cancela threads)

Estados (FlowState) — exatamente UM ativo por vez; só se sai de IDLE para iniciar uma tarefa:

    IDLE ──open_folder──► LOADING ──► IDLE
    IDLE ──start_analysis─► ANALYZING ──analysis_finished──► IDLE
    IDLE ──vlm_started────► VLM       ──vlm_finished───────► IDLE
    IDLE ──request_undo───► UNDOING   ──undo_finished──────► IDLE
    IDLE ──start_finalize─► ORGANIZING ─organize_finished──► IDLE   (e relê a pasta se organizou arquivos)
    IDLE ──start_ingest───► INGESTING ──ingest_finished────► IDLE   (a janela então pode abrir o ensaio: ingest_completed)

Fora do orquestrador (por enquanto): a Auto-Triagem (TriageController). O orquestrador decide QUANDO ela pode
abrir (request_auto_triage).
"""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Optional, Protocol

from . import organizer as _organizer
from . import xmp_writer as _xmp_writer
from . import finalize_rules, ingest_rules
from .triage_rules import TriageFlows
from .config import JOURNAL_DIR, save_ingest_settings
from .scanner import scan_folder
from .timing import Stopwatch, format_event, log_event

log = logging.getLogger(__name__)
SLOW_LOAD_MS = 1500      # abrir a pasta acima disso vira WARNING no log (disco/rede lento ou pasta enorme)


class FlowState(str, Enum):
    IDLE = "idle"                # nada em andamento
    LOADING = "loading"          # lendo a pasta (síncrono, na thread da interface)
    ANALYZING = "analyzing"      # AnalysisWorker ativo
    VLM = "vlm"                  # IA Local (VlmController) ativa
    UNDOING = "undoing"          # OrganizeWorker desfazendo uma organização
    ORGANIZING = "organizing"    # Finalizar: mover/copiar para Selecionadas/Reprovadas ou gravar .xmp
    INGESTING = "ingesting"      # copiando o cartão para os destinos (SSD + backup)


# ------------------------------------------------------------------------------------------ dados de saída
@dataclass(frozen=True)
class ControlsState:
    """Como a interface deve estar AGORA. Função pura do estado do fluxo + do que há carregado."""
    ingest_enabled: bool
    choose_enabled: bool
    reanalyze_enabled: bool
    reanalyze_checked: bool
    undo_enabled: bool
    finalize_enabled: bool
    auto_triage_enabled: bool
    analyze_enabled: bool
    analyze_label: Optional[str]     # None = manter o rótulo atual (só é recalculado com tudo parado)
    vlm_enabled: bool
    vlm_label: str
    cancel_visible: bool
    cancel_enabled: bool
    progress_visible: bool


@dataclass(frozen=True)
class FolderSummary:
    folder: str
    scanned: int
    analyzed: int
    pending: int
    scan_ms: Optional[float] = None      # varredura da pasta (os.walk + stat)
    load_ms: Optional[float] = None      # hidratação a partir do banco


@dataclass(frozen=True)
class AnalysisOutcome:
    total: int
    cancelled: bool
    errors: tuple


@dataclass(frozen=True)
class FinalizePlan:
    folder: Optional[str]
    default_mode: Optional[str]      # "move" quando a pasta é a do último ensaio ingerido; None = padrão do diálogo
    default_dest: str = ""           # destino sugerido (pasta do ensaio)


@dataclass(frozen=True)
class RecoveryReport:
    recovered: int = 0
    duplicates: tuple = ()
    error: Optional[str] = None          # a verificação inteira falhou
    errors: tuple = ()                   # registros (.wal/.xwal) que não puderam ser recuperados (mantidos no disco)
    healed: int = 0                      # fotos cujo banco foi acertado (o diário já as dava como movidas)
    xmp_recovered: int = 0               # sidecars .xmp de um lote interrompido que voltaram a ter diário


@dataclass(frozen=True)
class FlowSnapshot:
    """Retrato serializável do fluxo (para a interface, logs e automações). `pending` é None com tarefa ativa."""
    state: FlowState
    folder: Optional[str]
    scanned: int
    analyzed: int
    pending: Optional[int]
    reanalyze_all: bool
    cancel_requested: bool
    triage_after_analysis: bool
    errors: int
    in_ingest_session: bool
    controls: ControlsState

    def to_dict(self) -> dict:
        d = asdict(self)
        d["state"] = self.state.value
        return d


# ------------------------------------------------------------------------------------------ portas
class FlowObserver(Protocol):
    """SAÍDA visual/humana. A janela Qt implementa com widgets e diálogos; uma automação, com logs/auto-respostas."""
    def on_state_changed(self, snapshot: FlowSnapshot) -> None: ...
    def on_status(self, text: str) -> None: ...
    def on_progress(self, task: str, current: int, total: int) -> None: ...   # task: analysis | vlm | undo
    def on_folder_opening(self, folder: str) -> None: ...
    def on_folder_loaded(self, summary: FolderSummary) -> None: ...
    def refresh_results(self, final: bool = True) -> None: ...                # a grade deve se redesenhar; final=False
                                                                              # (lote durante a análise) pode ser adiado
    def on_analysis_started(self, total: int) -> None: ...
    def on_analysis_finished(self, outcome: AnalysisOutcome) -> None: ...
    def on_organize_progress(self, current: int, total: int, name: str) -> None: ...
    def on_ingest_progress(self, stage: str, done: int, total: int, name: str) -> None: ...
    def on_ingest_log(self, line: str) -> None: ...
    def on_ingest_finished(self, summary: "ingest_rules.IngestSummary") -> None: ...
    def on_organize_finished(self, summary: "finalize_rules.Summary") -> None: ...
    def notify(self, level: str, title: str, text: str, defer: bool = False) -> None: ...   # info | warning
    def confirm(self, title: str, text: str) -> bool: ...
    def show_report(self, title: str, text: str) -> None: ...
    def run_auto_triage(self) -> None: ...                                    # agora
    def schedule_auto_triage(self) -> None: ...                               # depois que a tela assentar


class TaskRunner(Protocol):
    """SAÍDA de execução: quem de fato cria/inicia/cancela as threads."""
    def run_analysis(self, todo: list) -> None: ...
    def stop_analysis(self) -> None: ...
    def run_undo(self, task: Callable) -> None: ...                         # task(progress, cancelled, db) -> dict
    def run_organize(self, task: Callable) -> None: ...                     # idem (Finalizar)
    def stop_organize(self) -> None: ...
    def run_ingest(self, plan, files: list) -> None: ...                   # copia o cartão (IngestPlan)
    def stop_ingest(self) -> None: ...


class NullObserver:
    """Observador que ignora tudo. `auto_confirm` define a resposta de confirm()."""

    def __init__(self, auto_confirm: bool = False):
        self.auto_confirm = auto_confirm

    def _event(self, name: str, *args: Any) -> None:
        pass

    def on_state_changed(self, snapshot): self._event("on_state_changed", snapshot)
    def on_status(self, text): self._event("on_status", text)
    def on_progress(self, task, current, total): self._event("on_progress", task, current, total)
    def on_folder_opening(self, folder): self._event("on_folder_opening", folder)
    def on_folder_loaded(self, summary): self._event("on_folder_loaded", summary)
    def refresh_results(self, final=True): self._event("refresh_results", final)
    def on_analysis_started(self, total): self._event("on_analysis_started", total)
    def on_analysis_finished(self, outcome): self._event("on_analysis_finished", outcome)
    def on_organize_progress(self, current, total, name): self._event("on_organize_progress", current, total, name)
    def on_organize_finished(self, summary): self._event("on_organize_finished", summary)
    def on_ingest_progress(self, stage, done, total, name): self._event("on_ingest_progress", stage, done, total, name)
    def on_ingest_log(self, line): self._event("on_ingest_log", line)
    def on_ingest_finished(self, summary): self._event("on_ingest_finished", summary)
    def notify(self, level, title, text, defer=False): self._event("notify", level, title, text, defer)
    def show_report(self, title, text): self._event("show_report", title, text)
    def run_auto_triage(self): self._event("run_auto_triage")
    def schedule_auto_triage(self): self._event("schedule_auto_triage")

    def confirm(self, title, text):
        self._event("confirm", title, text)
        return self.auto_confirm


class RecordingObserver(NullObserver):
    """Guarda cada evento em `events` como (nome, *argumentos) — para testes e fluxos automatizados."""

    def __init__(self, auto_confirm: bool = False):
        super().__init__(auto_confirm)
        self.events: list = []

    def _event(self, name, *args):
        self.events.append((name, *args))

    def names(self) -> list:
        return [e[0] for e in self.events]

    def of(self, name: str) -> list:
        return [e[1:] for e in self.events if e[0] == name]


class RecordingRunner:
    """TaskRunner que só registra os pedidos (a automação/teste devolve os resultados chamando o orquestrador)."""

    def __init__(self):
        self.analysis_jobs: list = []
        self.undo_tasks: list = []
        self.organize_tasks: list = []
        self.ingest_jobs: list = []
        self.cancel_calls = 0
        self.organize_stops = 0
        self.ingest_stops = 0

    def run_analysis(self, todo): self.analysis_jobs.append(list(todo))
    def stop_analysis(self): self.cancel_calls += 1
    def run_undo(self, task): self.undo_tasks.append(task)
    def run_organize(self, task): self.organize_tasks.append(task)
    def stop_organize(self): self.organize_stops += 1
    def run_ingest(self, plan, files): self.ingest_jobs.append((plan, list(files)))
    def stop_ingest(self): self.ingest_stops += 1


# ------------------------------------------------------------------------------------------ orquestrador
class FlowOrchestrator:
    ANALYSIS_REFRESH_EVERY = 8       # a grade acompanha a análise em lotes de N fotos (e na primeira)

    def __init__(self, store, observer: FlowObserver, runner: TaskRunner, *, db=None,
                 scan: Callable[[str], list] = scan_folder, organizer_api=_organizer, xmp_api=_xmp_writer,
                 journal_dir=JOURNAL_DIR, ingest_api=None, save_settings=save_ingest_settings, batch=None,
                 history=None):
        self.store = store                      # PhotoStore (ou equivalente): scanned, records_by_key, current_folder,
        self.observer = observer                # load(), pending(), add_analysis()
        self.runner = runner
        self._db = db
        self._scan = scan
        self._organizer = organizer_api         # módulos (ou fakes) acessados na hora da chamada
        self._xmp = xmp_api
        self._journal_dir = journal_dir
        self._ingest_api = ingest_api or ingest_rules._ingest   # módulo (ou fake) de ingestão
        # Fluxos de triagem em lote (plan_*/apply_*): existem quando há um BatchService
        self.triage = TriageFlows(store, batch) if batch is not None else None
        self._save_settings = save_settings
        self.history = history                  # HistoryStore (opcional): guarda os relatórios que antes só eram pop-up

        self.state = FlowState.IDLE
        self.reanalyze_all = False              # "Reanalisar tudo"
        self.cancel_requested = False
        self.triage_after_analysis = False      # pedido pela ingestão: sugerir Auto-Triagem ao fim da análise
        self.errors: list = []                  # falhas por arquivo da última análise
        self.ingest_session: Optional[dict] = None    # {"raw", "ensaio"} do último ensaio ingerido nesta sessão
        self.closing = False
        self._analysis_total = 0
        self._analysis_sw = Stopwatch()
        self._vlm_sw = Stopwatch()
        self._undo_sw = Stopwatch()
        self._organize_sw = Stopwatch()
        self._ingest_sw = Stopwatch()
        self._organize_ctx = ("", "")       # (kind, dest_root) do Finalizar em andamento

    def _record(self, kind, title, text, *, folder=None, summary=None, level="info"):
        """Guarda o relatório no Histórico (se houver). Nunca atrapalha o fluxo."""
        if self.history is None:
            return
        try:
            self.history.record(kind, title, text, folder=folder if folder is not None else self.store.current_folder,
                                summary=summary, level=level)
        except Exception as exc:
            log_event(log, "history.record_failed", logging.WARNING, error=type(exc).__name__)

    # ---------------------------------------------------------------- consultas (sem efeitos)
    @property
    def is_busy(self) -> bool:
        return self.state is not FlowState.IDLE

    def evaluate_ingest(self, form: "ingest_rules.IngestForm") -> "ingest_rules.IngestProposal":
        """Valida o formulário, relê o cartão e confere os destinos (sem copiar nada). Ocupado -> status="busy"."""
        if self.closing or self.state is not FlowState.IDLE:
            return ingest_rules.IngestProposal("busy", "Espere a tarefa em andamento terminar.")
        proposal = ingest_rules.evaluate(form, self._ingest_api)
        log_event(log, "ingest.evaluated", status=proposal.status, warnings=len(proposal.warnings) or None)
        return proposal

    def can_open_folder(self) -> bool:
        return not self.closing and self.state is FlowState.IDLE

    def can_toggle_vlm(self) -> bool:
        """Iniciar a IA exige tudo parado e fotos analisadas; PARAR é sempre permitido enquanto ela roda."""
        if self.state is FlowState.VLM:
            return True
        return self.state is FlowState.IDLE and bool(self.store.records_by_key)

    def in_ingest_session(self) -> bool:
        raw = (self.ingest_session or {}).get("raw")
        cur = self.store.current_folder
        return bool(raw and cur and Path(cur).resolve() == Path(raw).resolve())

    def controls(self) -> ControlsState:
        st = self.state
        busy = st is not FlowState.IDLE
        analyzing = st is FlowState.ANALYZING
        has_records = bool(self.store.records_by_key)
        label, analyze_ok = None, False
        if not busy:                            # o rótulo só é recalculado com tudo parado
            n = len(self.store.pending(self.reanalyze_all))
            if self.reanalyze_all and n:
                label = f"Reanalisar tudo ({n})"
            else:
                label = f"Analisar ({n})" if n else "Tudo analisado"
            analyze_ok = n > 0
        return ControlsState(
            ingest_enabled=not busy,
            choose_enabled=not busy,
            reanalyze_enabled=not busy,
            reanalyze_checked=self.reanalyze_all,
            undo_enabled=not busy,
            finalize_enabled=bool(self.store.scanned) and not busy,
            auto_triage_enabled=has_records and not busy,
            analyze_enabled=analyze_ok,
            analyze_label=label,
            vlm_enabled=has_records and st in (FlowState.IDLE, FlowState.VLM),
            vlm_label="Parar VLM" if st is FlowState.VLM else "IA Local (VLM)",
            cancel_visible=analyzing,
            cancel_enabled=analyzing and not self.cancel_requested,
            progress_visible=st in (FlowState.ANALYZING, FlowState.VLM, FlowState.UNDOING),   # (Finalizar tem barra própria)
        )

    def snapshot(self) -> FlowSnapshot:
        idle = self.state is FlowState.IDLE
        return FlowSnapshot(
            state=self.state,
            folder=self.store.current_folder,
            scanned=len(self.store.scanned),
            analyzed=len(self.store.records_by_key),
            pending=len(self.store.pending(self.reanalyze_all)) if idle else None,
            reanalyze_all=self.reanalyze_all,
            cancel_requested=self.cancel_requested,
            triage_after_analysis=self.triage_after_analysis,
            errors=len(self.errors),
            in_ingest_session=self.in_ingest_session(),
            controls=self.controls(),
        )

    def close(self):
        """A janela está fechando: eventos tardios das threads passam a ser ignorados."""
        self.closing = True

    # ---------------------------------------------------------------- estado
    def _set_state(self, state: FlowState):
        self.state = state
        self.notify_state()

    def notify_state(self):
        """Reemite o estado atual (ex.: a interface mudou algo que afeta os controles)."""
        self.observer.on_state_changed(self.snapshot())

    # ---------------------------------------------------------------- pasta
    def open_folder(self, folder) -> Optional[FolderSummary]:
        """Lê a pasta e hidrata o store. Recusa (devolve None) se houver tarefa ativa."""
        if self.closing:
            return None
        if self.state is not FlowState.IDLE:
            self.observer.on_status("Espere a tarefa em andamento terminar antes de abrir outra pasta.")
            return None
        folder = str(folder)
        previous = self.store.current_folder
        self._set_state(FlowState.LOADING)
        self.store.current_folder = folder
        self.observer.on_status("Lendo arquivos...")
        self.observer.on_folder_opening(folder)
        sw = Stopwatch()
        try:
            scanned = self._scan(folder)
            scan_ms = sw.elapsed_ms()
            sw.restart()
            self.store.load(scanned)
            load_ms = sw.elapsed_ms()
        except Exception as exc:
            log.error(format_event("folder.failed", folder_name=Path(folder).name, error=type(exc).__name__),
                      exc_info=True)
            self.store.current_folder = previous
            self._set_state(FlowState.IDLE)
            self.observer.notify("warning", "Abrir pasta",
                                 f"Não foi possível ler a pasta:\n{folder}\n\n{type(exc).__name__}: {exc}")
            return None
        self.errors = []
        self._set_state(FlowState.IDLE)
        summary = FolderSummary(folder, len(self.store.scanned), len(self.store.records_by_key),
                                len(self.store.pending(self.reanalyze_all)), scan_ms, load_ms)
        log_event(log, "folder.loaded",
                  logging.WARNING if scan_ms + load_ms > SLOW_LOAD_MS else logging.INFO,
                  folder_name=Path(folder).name, scanned=summary.scanned, analyzed=summary.analyzed,
                  pending=summary.pending, scan_ms=scan_ms, load_ms=load_ms)
        self.observer.on_folder_loaded(summary)
        self.observer.on_status(
            f"{summary.scanned} fotografias encontradas "
            f"({summary.analyzed} já analisadas, {summary.pending} pendentes de análise).")
        self._warn_if_incomplete_ingest(folder)
        return summary

    def _warn_if_incomplete_ingest(self, folder):
        """0.12: pasta de uma ingestão que não terminou/verificou (marcador INGESTAO_INCOMPLETA.txt): avisa."""
        find = getattr(self._ingest_api, "incomplete_marker_for", None)
        marker = find(folder) if find else None
        if not marker:
            return
        log_event(log, "folder.incomplete_ingest", logging.WARNING, marker=Path(marker).name)
        self.observer.notify(
            "warning", "Ingestão incompleta",
            "Esta pasta pertence a uma ingestão que NÃO foi concluída e conferida (o programa fechou, o Windows "
            "caiu ou a cópia foi cancelada). Os arquivos podem estar pela metade.\n\n"
            "O cartão original não foi alterado: não o formate. Confira o transacao_log.txt, renomeie ou remova "
            f"essa pasta e ingira de novo.\n\nMarcador: {marker}")

    # ---------------------------------------------------------------- ingestão
    def request_ingest(self) -> bool:
        """A janela de ingestão só pode abrir com tudo parado."""
        if self.closing:
            return False
        if self.is_busy:
            self.observer.notify("info", "Ingerir cartão",
                                 "Espere a análise, a organização ou a IA Local em andamento terminarem.")
            return False
        return True

    def ingest_completed(self, info: dict) -> bool:
        """Ensaio copiado no SSD -> abre a pasta -> (opcional) analisa -> (opcional) sugere Auto-Triagem.
        `info`: {"raw", "ensaio", "analyze": bool, "triage": bool}. Devolve True se uma análise foi iniciada."""
        self.ingest_session = {"raw": info["raw"], "ensaio": info["ensaio"]}
        log_event(log, "ingest.completed", analyze=bool(info.get("analyze")), triage=bool(info.get("triage")))
        if self.open_folder(info["raw"]) is None:
            return False
        if info.get("analyze") and self.store.pending(self.reanalyze_all):
            self.triage_after_analysis = bool(info.get("triage"))
            if self.start_analysis():
                return True
            self.triage_after_analysis = False
        return False

    def start_ingest(self, proposal: "ingest_rules.IngestProposal", analyze: bool = True, triage: bool = True) -> bool:
        """Copia o cartão (proposta `ready` já confirmada). Lembra os destinos e as opções para a próxima vez."""
        if self.closing or self.state is not FlowState.IDLE or not proposal.ready:
            return False
        try:
            self._save_settings(list(proposal.plan.roots), analyze, triage)
        except Exception as exc:                          # preferência não salva não impede a cópia
            log_event(log, "ingest.settings_not_saved", logging.WARNING, error=type(exc).__name__)
        self._ingest_sw.restart()
        log_event(log, "ingest.started", files=len(proposal.files), destinations=len(proposal.plan.roots))
        self._set_state(FlowState.INGESTING)
        try:
            self.runner.run_ingest(proposal.plan, list(proposal.files))
        except Exception as exc:
            log.error(format_event("ingest.start_failed", error=type(exc).__name__), exc_info=True)
            self._set_state(FlowState.IDLE)
            self.observer.notify("warning", "Ingerir cartão", f"Não foi possível iniciar: {exc}")
            return False
        return True

    def cancel_ingest(self):
        if self.state is FlowState.INGESTING:
            self.runner.stop_ingest()

    def ingest_progress(self, stage: str, done: int, total: int, name: str):
        if self.state is FlowState.INGESTING:
            self.observer.on_ingest_progress(stage, done, total, name)

    def ingest_log(self, line: str):
        if self.state is FlowState.INGESTING:
            self.observer.on_ingest_log(line)

    def ingest_finished(self, result):
        """A thread da ingestão terminou (QThread.finished). `result` None = terminou sem devolver nada."""
        if self.closing or self.state is not FlowState.INGESTING:
            return
        summary = ingest_rules.summarize(result, self._ingest_api)
        log_event(log, "ingest.finished", logging.INFO if summary.ok else logging.WARNING, ok=summary.ok,
                  cancelled=summary.cancelled, elapsed_ms=self._ingest_sw.elapsed_ms())
        self._set_state(FlowState.IDLE)
        self._record("ingestao", summary.title or "Ingestão do cartão", summary.box_text or summary.message,
                     folder=summary.ssd_ensaio or None, summary=(summary.message or "").split("\n")[0],
                     level="info" if summary.ok else ("warning" if summary.cancelled else "error"))
        self.observer.on_ingest_finished(summary)

    def eject_card(self, card):
        """Ejetar o cartão (ação do sistema operacional). -> (ok, mensagem)"""
        return ingest_rules.eject_card(card, self._ingest_api)

    # ---------------------------------------------------------------- análise
    def set_reanalyze(self, checked: bool):
        self.reanalyze_all = bool(checked)
        self.notify_state()
        if self.reanalyze_all and self.store.scanned:
            self.observer.on_status(
                "Reanalisar tudo: recalcula nitidez, olhos e sequências de TODAS as fotos. Suas decisões "
                "são mantidas. Para apagar avaliações use \"Limpar avaliações da pasta...\".")

    def start_analysis(self) -> bool:
        if self.closing or self.state is not FlowState.IDLE:
            return False
        todo = self.store.pending(self.reanalyze_all)
        if not todo:
            return False
        self.errors = []
        self.cancel_requested = False
        self._analysis_total = len(todo)
        self._analysis_sw.restart()
        log_event(log, "analysis.started", total=len(todo), reanalyze=self.reanalyze_all)
        self._set_state(FlowState.ANALYZING)
        self.observer.on_analysis_started(len(todo))
        try:
            self.runner.run_analysis(todo)
        except Exception as exc:
            log.error(format_event("analysis.start_failed", error=type(exc).__name__), exc_info=True)
            self._set_state(FlowState.IDLE)
            self.observer.notify("warning", "Análise", f"Não foi possível iniciar a análise: {exc}")
            return False
        return True

    def cancel_analysis(self):
        if self.state is FlowState.ANALYZING and not self.cancel_requested:
            self.cancel_requested = True
            self.runner.stop_analysis()
            self.notify_state()
            self.observer.on_status("Cancelando... (finalizando fotos em andamento)")

    def analysis_progress(self, current: int, total: int, name: str):
        if self.state is not FlowState.ANALYZING:       # sinal atrasado de uma tarefa que já terminou
            return
        self.observer.on_progress("analysis", current, total)
        self.observer.on_status(f"Analisando {current}/{total}: {name}")

    def analysis_failed(self, message: str):
        if self.state is FlowState.ANALYZING:
            self.errors.append(message)

    def analysis_result(self, result: dict):
        """Uma foto analisada. Atualiza em lotes; NUNCA troca o modo de trabalho (isso é só da usuária)."""
        self.store.add_analysis(result)
        n = len(self.store.records_by_key)
        if n == 1 or n % self.ANALYSIS_REFRESH_EVERY == 0:
            self.observer.refresh_results(final=False)

    def analysis_finished(self, cancelled: bool):
        """A thread da análise terminou (QThread.finished). Idempotente: ignora se não está analisando."""
        if self.closing or self.state is not FlowState.ANALYZING:
            return
        self.cancel_requested = False
        self.reanalyze_all = False
        outcome = AnalysisOutcome(self._analysis_total, bool(cancelled), tuple(self.errors))
        log_event(log, "analysis.finished", logging.WARNING if self.errors else logging.INFO,
                  total=outcome.total, analyzed=len(self.store.records_by_key), errors=len(self.errors),
                  cancelled=outcome.cancelled, elapsed_ms=self._analysis_sw.elapsed_ms())
        self._set_state(FlowState.IDLE)
        self.observer.refresh_results()
        self.observer.on_status("Análise concluída. Revise as sugestões antes de finalizar.")
        done = len(self.store.records_by_key)
        head = ("Análise cancelada" if outcome.cancelled else "Análise concluída") + f": {done} foto(s) na pasta"
        if outcome.errors:
            head += f", {len(outcome.errors)} arquivo(s) com falha"
        self._record("analise", "Análise", head + ("\n\nArquivos com falha:\n" + "\n".join(outcome.errors)
                                                   if outcome.errors else ""),
                     summary=head, level="warning" if (outcome.errors or outcome.cancelled) else "info")
        self.observer.on_analysis_finished(outcome)
        if self.triage_after_analysis:
            self.triage_after_analysis = False
            if not cancelled and self.store.records_by_key:
                self.observer.schedule_auto_triage()    # mostra o plano e pede confirmação

    # ---------------------------------------------------------------- triagem / IA Local
    def request_triage_action(self) -> bool:
        """Porta de entrada de QUALQUER ação de triagem em lote (auto, destaques, reset, limpar, desfazer lote): as decisões
        não podem mudar enquanto outra tarefa lê/escreve o mesmo estado."""
        if self.closing:
            return False
        if self.is_busy:
            self.observer.on_status("Espere a tarefa em andamento terminar para aplicar a Auto-Triagem.")
            return False
        return True

    def request_auto_triage(self) -> bool:
        if not self.request_triage_action():
            return False
        self.observer.run_auto_triage()
        return True

    def vlm_started(self, total: int):
        if self.closing:
            return
        if self.state not in (FlowState.IDLE, FlowState.VLM):
            log_event(log, "vlm.unexpected_start", logging.WARNING, state=self.state.value)
            return
        self._vlm_sw.restart()
        log_event(log, "vlm.started", total=total)
        self._set_state(FlowState.VLM)
        self.observer.on_progress("vlm", 0, total)

    def vlm_progress(self, current: int, total: int):
        if self.state is FlowState.VLM:
            self.observer.on_progress("vlm", current, total)

    def vlm_finished(self, info: dict):
        """`info`: {"status_line", "report", ...} do VlmController."""
        if self.closing:
            return
        if self.state is FlowState.VLM:
            log_event(log, "vlm.finished", elapsed_ms=self._vlm_sw.elapsed_ms())
            self._set_state(FlowState.IDLE)
        self.observer.refresh_results()                 # sem trocar de modo
        self.observer.on_status(info["status_line"])
        self._record("ia", "Relatório da IA Local", info["report"], summary=info.get("status_line"))
        self.observer.show_report("Relatório da IA Local", info["report"])

    # ---------------------------------------------------------------- finalizar
    def prepare_finalize(self) -> Optional[FinalizePlan]:
        if self.closing or self.state is not FlowState.IDLE or not self.store.scanned:
            return None
        folder = self.store.current_folder
        try:
            dest = self._organizer.default_destination_root(folder) if folder else ""
        except Exception:
            dest = ""
        return FinalizePlan(folder, "move" if self.in_ingest_session() else None, dest)

    def evaluate_finalize(self, options: "finalize_rules.FinalizeOptions") -> "finalize_rules.Proposal":
        """Valida/simula o Finalizar com as decisões atuais (sem gravar nada). Ocupado -> Proposal(status="busy")."""
        if self.closing or self.state is not FlowState.IDLE:
            return finalize_rules.Proposal("busy", "info", "Finalizar curadoria",
                                           "Espere a tarefa em andamento terminar.")
        proposal = finalize_rules.evaluate(self.store.scanned, options, self._organizer, self._xmp)
        log_event(log, "finalize.evaluated", status=proposal.status, kind=proposal.kind or options.mode)
        return proposal

    def start_finalize(self, proposal: "finalize_rules.Proposal") -> bool:
        """Executa uma Proposal `ready` já confirmada pela usuária. True se a tarefa foi iniciada."""
        if self.closing or self.state is not FlowState.IDLE or not proposal.ready or proposal.task is None:
            return False
        self._organize_ctx = (proposal.kind, proposal.dest_root)
        self._organize_sw.restart()
        log_event(log, "finalize.started", kind=proposal.kind)
        self._set_state(FlowState.ORGANIZING)
        try:
            self.runner.run_organize(proposal.task)
        except Exception as exc:
            log.error(format_event("finalize.start_failed", error=type(exc).__name__), exc_info=True)
            self._set_state(FlowState.IDLE)
            self.observer.notify("warning", "Finalizar curadoria", f"Não foi possível iniciar: {exc}")
            return False
        return True

    def cancel_organize(self):
        if self.state is FlowState.ORGANIZING:
            self.runner.stop_organize()

    def organize_progress(self, current: int, total: int, name: str):
        if self.state is FlowState.ORGANIZING:
            self.observer.on_organize_progress(current, total, name)

    def organize_finished(self, result: Optional[dict]):
        """A thread do Finalizar terminou (QThread.finished). Idempotente fora de ORGANIZING."""
        if self.closing or self.state is not FlowState.ORGANIZING:
            return
        kind, dest_root = self._organize_ctx
        summary = finalize_rules.summarize(result, kind, dest_root)
        log_event(log, "finalize.finished", logging.INFO if summary.ok else logging.WARNING, kind=kind,
                  ok=summary.ok, organized=summary.organized, elapsed_ms=self._organize_sw.elapsed_ms())
        self._set_state(FlowState.IDLE)
        self._record("finalizar", {"move": "Finalizar (mover)", "copy": "Finalizar (copiar)",
                                   "xmp": "Finalizar (gravar .xmp)"}.get(kind, "Finalizar"), summary.text,
                     folder=dest_root or None, level="info" if summary.ok else "error")
        self.observer.on_organize_finished(summary)
        if summary.organized:                       # arquivos mudaram de lugar: relê a pasta
            self.finalize_completed()

    def finalize_completed(self):
        """Arquivos foram organizados: relê a pasta."""
        if self.store.current_folder:
            self.open_folder(self.store.current_folder)

    # ---------------------------------------------------------------- desfazer organização
    def request_undo(self) -> bool:
        """Prepara a tarefa de desfazer (lê o diário, descreve, pede confirmação) e a inicia. True se iniciou."""
        if self.closing:
            return False
        if self.state is not FlowState.IDLE:
            self.observer.on_status("Espere a tarefa em andamento terminar para desfazer.")
            return False
        try:
            journal = self._organizer.latest_journal()
            if journal is None:
                self.observer.notify("info", "Desfazer", "Não há organização para desfazer.")
                return False
            data = self._organizer.describe_journal(journal)
        except Exception as exc:
            log.error(format_event("undo.journal_unreadable", error=type(exc).__name__), exc_info=True)
            self.observer.notify("warning", "Desfazer",
                                 f"Não foi possível ler o diário da última organização "
                                 f"({type(exc).__name__}: {exc}).\nPasta de diários: {self._journal_dir}")
            return False
        created = str(data.get("created", "")).replace("T", " ")
        if data.get("kind") == "xmp":
            what = f"restaurar {len(data['entries'])} sidecars .xmp ao estado de antes ({created})"
            task = lambda progress, cancelled, db: self._xmp.undo_xmp(journal, progress, cancelled)
        elif data.get("mode") == "move":
            what = (f"devolver {len(data['entries'])} fotos (RAW + JPEG) aos lugares originais\n"
                    f"Organização de {created} em {data['dest_root']}")
            task = lambda progress, cancelled, db: self._organizer.undo(journal, progress, cancelled, db)
        else:
            self.observer.notify("info", "Desfazer",
                                 "A última organização foi uma CÓPIA: os originais nunca saíram do lugar.")
            return False
        if not self.observer.confirm("Desfazer última organização", f"Deseja {what}?"):
            return False
        self._undo_sw.restart()
        log_event(log, "undo.started", kind=data.get("kind") or data.get("mode"), entries=len(data.get("entries", [])))
        self._set_state(FlowState.UNDOING)
        self.observer.on_progress("undo", 0, 1)
        try:
            self.runner.run_undo(task)
        except Exception as exc:
            log.error(format_event("undo.start_failed", error=type(exc).__name__), exc_info=True)
            self._set_state(FlowState.IDLE)
            self.observer.notify("warning", "Desfazer", f"Não foi possível iniciar: {exc}")
            return False
        return True

    def undo_progress(self, current: int, total: int, name: str):
        if self.state is not FlowState.UNDOING:
            return
        self.observer.on_progress("undo", current, total)
        self.observer.on_status(f"Restaurando {current}/{total}: {name}")

    def undo_finished(self, result: Optional[dict]):
        """A thread do desfazer terminou (QThread.finished). `result` None = terminou sem devolver resultado."""
        if self.closing or self.state is not FlowState.UNDOING:
            return
        self._set_state(FlowState.IDLE)
        if result is None:
            result = {"error": "A tarefa terminou sem devolver resultado. Nada foi confirmado; confira as pastas."}
        log_event(log, "undo.finished", logging.WARNING if ("error" in result or result.get("failed")) else logging.INFO,
                  restored=result.get("restored"), failed=len(result.get("failed") or []),
                  error="error" in result or None, elapsed_ms=self._undo_sw.elapsed_ms())
        if "error" in result:
            self._record("desfazer", "Desfazer", result["error"], level="warning")
            self.observer.notify("info", "Desfazer", result["error"])
            return
        msg = f"{result['restored']} itens restaurados."
        if result.get("already"):
            msg += f" ({result['already']} já estavam de volta de uma tentativa anterior.)"
        if result.get("cancelled"):
            msg += ("\n\nCANCELADO no meio: o diário foi mantido. Use \"Desfazer última organização\" de novo "
                    "para continuar de onde parou.")
        if result["failed"]:
            msg += (f"\n\n{len(result['failed'])} NÃO foram restaurados (esses arquivos não foram tocados):\n"
                    + "\n".join(result["failed"][:10]))
        self._record("desfazer", "Desfazer", msg, level="warning" if (result["failed"] or result.get("cancelled")) else "info")
        self.observer.notify("info", "Desfazer", msg)
        if self.store.current_folder:
            self.open_folder(self.store.current_folder)

    # ---------------------------------------------------------------- recuperação na partida
    def recover_interrupted_runs(self) -> RecoveryReport:
        """Reconstrói o diário de uma organização interrompida. Falha NÃO é engolida: log + status + aviso."""
        try:
            res = self._organizer.recover_journals(db=self._db)
            recovered, duplicates = res["recovered"], tuple(res["duplicates"])
            errors = tuple(res.get("errors", ()))
            healed = res.get("healed", 0)
            xmp_recovered = 0
            recover_xmp = getattr(self._xmp, "recover_wals", None)
            if recover_xmp is not None:           # 0.12: lote de .xmp interrompido (registro de intenção .xwal)
                try:
                    xres = recover_xmp(journal_dir=self._journal_dir)
                    xmp_recovered = xres.get("recovered", 0)
                    errors += tuple(xres.get("errors", ()))
                except Exception as xexc:
                    log.error(format_event("recovery.xmp_failed", error=type(xexc).__name__), exc_info=True)
                    errors += (f"xmp: {type(xexc).__name__}: {xexc}",)
        except Exception as exc:
            log.error(format_event("recovery.failed", error=type(exc).__name__, journal_dir=self._journal_dir),
                      exc_info=True)
            text = (f"A verificação de organizações interrompidas falhou ({type(exc).__name__}: {exc}).\n\n"
                    "Se o programa ou o Windows caiu durante uma organização anterior, o botão 'Desfazer última "
                    "organização' pode não enxergar essas fotos. Não organize novos ensaios antes de conferir as "
                    f"pastas Selecionadas/Reprovadas e a pasta de diários:\n{self._journal_dir}")
            self.observer.on_status(text.split("\n")[0])
            self.observer.notify("warning", "Não foi possível verificar organizações interrompidas", text, defer=True)
            return RecoveryReport(error=f"{type(exc).__name__}: {exc}")
        if not (recovered or duplicates or errors or healed or xmp_recovered):
            return RecoveryReport()
        log_event(log, "recovery.done", logging.WARNING if (duplicates or errors) else logging.INFO,
                  recovered=recovered, healed=healed or None, xmp_recovered=xmp_recovered or None,
                  duplicates=len(duplicates), errors=len(errors))
        for e in errors:
            log_event(log, "recovery.entry_failed", logging.WARNING, detail=e)
        parts = []
        if recovered:
            parts.append(f"{recovered} foto(s) de uma organização interrompida foram registradas no diário; "
                         "'Desfazer última organização' pode devolvê-las.")
        if healed:
            parts.append(f"{healed} foto(s) já registradas no diário tiveram o banco de dados acertado "
                         "(o programa caiu antes de gravá-lo).")
        if xmp_recovered:
            parts.append(f"{xmp_recovered} sidecar(s) .xmp de uma gravação interrompida foram registrados no diário; "
                         "'Desfazer última organização' pode restaurá-los.")
        if duplicates:
            parts.append(f"{len(duplicates)} arquivo(s) existem na origem e no destino (cópia feita, original "
                         "não apagado). Nada foi perdido; confira as pastas Selecionadas/Reprovadas.")
        if errors:
            parts.append(f"{len(errors)} registro(s) de organização interrompida NÃO puderam ser recuperados "
                         "(nada foi apagado ou alterado; o programa tentará de novo na próxima abertura). "
                         f"Pasta de diários: {self._journal_dir}")
        text = " ".join(parts)
        if errors:
            text += "\n\n" + "\n".join(errors[:10]) + ("\n..." if len(errors) > 10 else "")
        self.observer.on_status(text.split("\n")[0])
        self._record("recuperacao", "Organização interrompida", text, folder="", level="warning" if errors else "info")
        self.observer.notify("warning" if errors else "info", "Organização interrompida", text, defer=True)
        return RecoveryReport(recovered, duplicates, errors=errors, healed=healed, xmp_recovered=xmp_recovered)
