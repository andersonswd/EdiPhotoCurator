import logging
import os
import sys
from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QGuiApplication, QImageReader, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QLabel,
    QMainWindow,
    QFrame,
    QMessageBox,
    QScrollArea,
    QProgressBar,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .analyzer import AnalysisWorker
from .batch_service import BatchService
from .calibration import suggest_ear, suggest_thresholds
from .config import LOCK_PATH, load_thresholds, save_thresholds
from .database import Database
from .details_panel import DetailsPanel
from .dialogs import ContentDialog, ask_confirm, show_message
from .finalize import FinalizeDialog
from .ingest_dialog import IngestDialog
from .ingest_worker import IngestWorker
from .filmstrip_bar import FilmstripBar
from .gallery_view import GalleryView
from .history import HistoryStore
from .history_view import HistoryView
from .instance_lock import InstanceLock
from .qtutils import ElidedLabel, install_qt_translations
from .left_panel import LeftPanel
from .logsetup import configure_logging, install_excepthook
from .lupa_view import LupaView
from .orchestrator import ControlsState, FlowOrchestrator, FlowSnapshot, FlowState
from .organize_worker import OrganizeWorker
from .sequence_compare import SequenceCompareView
from .startup import run_startup_checks
from .store import PhotoStore
from .timing import Stopwatch, Throttle, log_event
from .top_bar import TopBar
from .theme import MAIN_WINDOW_QSS, apply_dark_theme
from .triage_controller import TriageController
from .viewer import PhotoViewer
from .vlm_controller import VlmController

KEY_ROLE = Qt.ItemDataRole.UserRole
log = logging.getLogger(__name__)
SLOW_REFRESH_MS = 500      # redesenho da galeria acima disso vira WARNING no log


def fit_window_size(avail_w, avail_h, want_w, want_h, fill=0.96):
    """Tamanho desejado limitado a `fill` da área útil da tela (nunca maior que a tela)."""
    return min(int(want_w), int(avail_w * fill)), min(int(want_h), int(avail_h * fill))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Edi Photo Curator 0.13.3")
        self._fit_initial_size()
        self.setAcceptDrops(True)
        self._init_state()
        self._build_ui()
        self._connect_signals()
        self._install_shortcuts()
        self.setStyleSheet(MAIN_WINDOW_QSS)
        self._recover_interrupted_runs()

    # ------------------------------------------------------------------ montagem
    def _init_state(self):
        """Estado e serviços (nada visual): quem guarda o quê está em app/store.py e demais módulos."""
        self.db = Database()
        self.store = PhotoStore(self.db, load_thresholds())
        self.batch = BatchService(self.store)
        self.gallery = GalleryView(self.store, self)
        self.vlm = VlmController(self.store, self)
        # Handles das threads (Qt). QUEM DECIDE o fluxo é o orquestrador (app/orchestrator.py, Python puro);
        # esta janela é o adaptador visual: implementa FlowObserver (mostra/pergunta/avisa) e TaskRunner (threads).
        self.worker = None                  # AnalysisWorker ativo (None = parado); solto só em QThread.finished
        self.org_worker = None              # OrganizeWorker ativo (desfazer organização)
        self._org_result = None             # resultado do org_worker, guardado até a thread terminar
        self._org_kind = "undo"             # o que o org_worker faz: "undo" | "organize" (Finalizar)
        self._finalize_dialog = None        # diálogo de Finalizar aberto (recebe andamento e resumo)
        self.ingest_worker = None           # IngestWorker ativo (cópia do cartão)
        self._ingest_result = None          # resultado do ingest_worker, guardado até a thread terminar
        self._ingest_dialog = None          # diálogo de ingestão aberto (recebe andamento, log e resumo)
        self.history = HistoryStore()      # relatórios guardados em disco (aba Histórico)
        self.flow = FlowOrchestrator(self.store, observer=self, runner=self, db=self.db, batch=self.batch,
                                     history=self.history)
        # Triagem em lote: o controlador só pergunta/mostra; plano e aplicação estão em app/triage_rules.py (flow.triage)
        self.triage = TriageController(self.store, self.batch, self, gate=self.flow.request_triage_action,
                                       flows=self.flow.triage, record=self.history.record)
        self._refresh_throttle = Throttle(min_interval=0.5, load=4.0)   # redesenho da galeria durante a análise
        self._refresh_flush_scheduled = False

    def _recover_interrupted_runs(self):
        """Na partida: reconstrói o diário de uma organização interrompida (lógica no orquestrador)."""
        return self.flow.recover_interrupted_runs()

    # ------------------------------------------------------------------ tamanho da janela
    WANT_SIZE = (1540, 920)

    @staticmethod
    def _scrollable(panel):
        """Painel lateral dentro de uma área rolante: sem isso a ALTURA mínima do painel (550 px) obrigava a janela a ser
        mais alta que telas de notebook; agora ele rola quando falta espaço. A largura mínima é mantida (nada cortado)."""
        area = QScrollArea()
        area.setWidget(panel)
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setMinimumWidth(panel.minimumSizeHint().width() + area.verticalScrollBar().sizeHint().width() + 20)   # folga: rótulos longos não cortam
        return area

    def _fit_initial_size(self):
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            self.resize(*self.WANT_SIZE)
            return
        avail = screen.availableGeometry()
        w, h = fit_window_size(avail.width(), avail.height(), *self.WANT_SIZE)
        self.resize(w, h)
        self.move(avail.left() + (avail.width() - w) // 2, avail.top() + (avail.height() - h) // 2)

    def _fit_to_screen(self, screen=None):
        """Garante que a janela cabe na tela em que está (trocar de monitor, mudar a escala do Windows ou a barra de
        tarefas muda a área útil): encolhe se passou e traz de volta se saiu da área visível. Nunca mexe em janela
        maximizada/tela cheia."""
        if self.isMaximized() or self.isFullScreen():
            return
        screen = screen or self.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        frame = self.frameGeometry()
        w, h = fit_window_size(avail.width(), avail.height(), self.width(), self.height())
        if (w, h) != (self.width(), self.height()):
            self.resize(w, h)
            frame = self.frameGeometry()
        x = min(max(frame.x(), avail.left()), max(avail.left(), avail.right() - frame.width() + 1))
        y = min(max(frame.y(), avail.top()), max(avail.top(), avail.bottom() - frame.height() + 1))
        if (x, y) != (frame.x(), frame.y()):
            self.move(x, y)

    def showEvent(self, event):
        super().showEvent(event)
        if not getattr(self, "_screen_hooked", False) and self.windowHandle() is not None:
            self._screen_hooked = True
            handle = self.windowHandle()
            handle.screenChanged.connect(lambda screen: QTimer.singleShot(0, lambda: self._fit_to_screen(screen)))
            screen = self.screen()
            if screen is not None:
                screen.availableGeometryChanged.connect(lambda _rect: QTimer.singleShot(0, self._fit_to_screen))
        QTimer.singleShot(0, self._fit_to_screen)

    def _build_ui(self):
        """Composição: barra superior | esquerda · centro (grade/lupa/sequência) · detalhes | filmstrip | rodapé."""
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        self.top = TopBar()
        root.addWidget(self.top)

        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.left = LeftPanel()
        self.main_splitter.addWidget(self._scrollable(self.left))
        self.center_stack = QStackedWidget()          # 0 grade · 1 lupa · 2 comparação de sequência · 3 histórico
        self.lupa = LupaView(self.store)
        self.seq_view = SequenceCompareView()
        self.history_view = HistoryView(self.history)
        for page in (self.gallery.grid, self.lupa, self.seq_view, self.history_view):
            self.center_stack.addWidget(page)
        self.main_splitter.addWidget(self.center_stack)
        self.details = DetailsPanel()
        self.main_splitter.addWidget(self._scrollable(self.details))
        self.main_splitter.setStretchFactor(0, 0)
        self.main_splitter.setStretchFactor(1, 1)
        self.main_splitter.setStretchFactor(2, 0)
        self.main_splitter.setChildrenCollapsible(False)
        self.main_splitter.setSizes([275, 900, 345])
        root.addWidget(self.main_splitter, 1)

        self.strip_bar = FilmstripBar(self.gallery.filmstrip)
        root.addWidget(self.strip_bar)

        self.progress = QProgressBar()
        self.progress.setFixedHeight(16)
        self.status = ElidedLabel("Pronto.")           # mensagem longa não pode alargar a janela
        self.status.setTextFormat(Qt.TextFormat.PlainText)   # carrega nomes de arquivo/erros: nunca HTML
        root.addWidget(self.progress)
        root.addWidget(self.status)
        self._refresh_controls()            # estado inicial: tudo parado, nada carregado

    def _connect_signals(self):
        top, left = self.top, self.left
        # barra superior
        top.ingestRequested.connect(self.open_ingest)
        top.chooseRequested.connect(self.choose_folder)
        top.analyzeRequested.connect(self.start_analysis)
        top.cancelRequested.connect(self.cancel_analysis)
        top.autoTriageRequested.connect(self._run_auto_triage)
        top.vlmRequested.connect(lambda: self.flow.can_toggle_vlm() and self.vlm.toggle(self.gallery.ordered_records))
        top.finalizeRequested.connect(self.finalize)
        top.reanalyzeToggled.connect(self._on_reanalyze_toggled)
        top.modeRequested.connect(self.set_work_mode)
        top.overlaysToggled.connect(self.lupa.set_overlays)
        # painel esquerdo
        left.filter_box.currentTextChanged.connect(self.gallery.set_filter)
        left.calibrateRequested.connect(self.calibrate)
        left.calibrateEyesRequested.connect(self.calibrate_eyes)
        left.undoOrganizationRequested.connect(self.undo_last)
        left.seq_nav.previousRequested.connect(lambda: self.gallery.jump_sequence(-1))
        left.seq_nav.nextRequested.connect(lambda: self.gallery.jump_sequence(1))
        left.seq_nav.bestRequested.connect(self.gallery.jump_to_best_in_group)
        left.triage_panel.approveBestsRequested.connect(
            lambda: self.triage.approve_sequence_bests(self.gallery.ordered_records))
        left.triage_panel.undoRequested.connect(self.triage.undo)
        left.triage_panel.resetRequested.connect(self.triage.reset_autos)
        left.triage_panel.clearRequested.connect(self.triage.clear_evaluations)
        # triagem e IA local
        self.triage.stateChanged.connect(self.gallery.refresh)
        self.triage.message.connect(self._set_status)
        self.triage.filterRequested.connect(left.filter_box.setCurrentText)
        self.triage.showGridRequested.connect(lambda: self.set_work_mode(0))
        self.vlm.started.connect(self._on_vlm_started)
        self.vlm.progressChanged.connect(self._on_vlm_progress)
        self.vlm.assessmentSaved.connect(self._on_vlm_assessment_saved)
        self.vlm.message.connect(self._set_status)
        self.vlm.finished.connect(self._on_vlm_finished)
        # galeria, centro e detalhes
        self.gallery.keyActivated.connect(lambda _key: self.set_work_mode(1))
        self.gallery.keySelected.connect(self._update_details_for_key)
        self.gallery.countsChanged.connect(self._on_counts_changed)
        self.strip_bar.stepRequested.connect(self.gallery.step_visible)
        self.seq_view.approveRequested.connect(
            lambda k: (self.gallery.select_key(k), self.set_decision("Aprovada")))
        self.details.decisionRequested.connect(self.set_decision)
        self.details.openRequested.connect(self.open_viewer)
        self.details.eyeClosedRequested.connect(self.toggle_eyes_flag)
        self.details.eyeOpenRequested.connect(self.toggle_eyes_open_flag)

    def _install_shortcuts(self):
        # Atalhos que agem sobre a FOTO ATUAL ficam desligados na página Histórico (não há foto à vista: um "A" ou
        # "R" distraído decidiria uma foto que a usuária não está vendo).
        self._photo_shortcuts = []

        def bind(key, slot, photo=True):
            sc = QShortcut(QKeySequence(key), self)
            sc.activated.connect(slot)
            if photo:
                self._photo_shortcuts.append(sc)

        for key, decision in (("A", "Aprovada"), ("R", "Rejeitada"), ("P", "Pendente")):
            bind(key, lambda d=decision: self.set_decision(d))
        bind("T", self._run_auto_triage)
        bind("G", lambda: self.set_work_mode(0), photo=False)
        bind("E", lambda: self.set_work_mode(1), photo=False)
        bind("C", self._shortcut_c)
        bind("H", lambda: self.set_work_mode(3), photo=False)
        bind("V", self.toggle_eyes_open_flag)
        bind("O", self.top.show_overlays_btn.toggle)
        bind(Qt.Key.Key_Space, self.open_viewer)
        bind(Qt.Key.Key_Right, lambda: self.gallery.step_visible(1))
        bind(Qt.Key.Key_Left, lambda: self.gallery.step_visible(-1))

    def dragEnterEvent(self, event):
        if self.flow.can_open_folder() and event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile() and Path(url.toLocalFile()).is_dir():
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event):
        for url in event.mimeData().urls():
            if url.isLocalFile():
                p = Path(url.toLocalFile())
                if p.is_dir():
                    self.load_folder(str(p))
                    event.acceptProposedAction()
                    return

    # ---------------------------------------------------------------- Ingestão (cartão -> SSD -> backups)
    def open_ingest(self):
        """Janela de ingestão. Ao terminar, o ensaio copiado no SSD é aberto aqui, analisado e (opcional)
        recebe a sugestão de Auto-Triagem; a decisão final e o 'Finalizar' continuam sendo da fotógrafa."""
        if not self.flow.request_ingest():          # recusa (e avisa) se houver tarefa ativa
            return
        dlg = self._build_ingest_dialog()
        dlg.exec()

    def _build_ingest_dialog(self):
        """O diálogo só apresenta; o orquestrador (controller) avalia, executa e avisa o andamento."""
        dlg = IngestDialog(self, controller=self.flow)
        dlg.openCuratorRequested.connect(self._open_ingested)
        self._ingest_dialog = dlg
        dlg.finished.connect(lambda *_: setattr(self, "_ingest_dialog", None))
        return dlg

    def _open_ingested(self, info):
        self.flow.ingest_completed(info)

    def _in_ingest_session(self):
        return self.flow.in_ingest_session()

    # ---------------------------------------------------------------- Modos
    def set_work_mode(self, mode_idx: int):
        """Troca de modo (0 grade · 1 lupa · 2 sequência · 3 histórico). Política: só ações EXPLÍCITAS chamam isto (botões,
        atalhos G/E/C, duplo clique, 'Analisar' e a confirmação do plano de triagem). Eventos automáticos —
        resultados parciais da análise, fim da análise, fim da IA Local — nunca trocam o modo."""
        self.center_stack.setCurrentIndex(mode_idx)
        self.top.set_mode(mode_idx)
        for sc in getattr(self, "_photo_shortcuts", ()):
            sc.setEnabled(mode_idx != 3)
        if mode_idx == 1:
            self.lupa.load()
        elif mode_idx == 2:
            self._rebuild_sequence_comparison()
        elif mode_idx == 3:
            self.history_view.show_folder(self.store.current_folder)

    def _shortcut_c(self):
        rec = self.store.records_by_key.get(self.gallery.current_key or "")
        if rec and rec.get("group_size", 1) > 1 and self.center_stack.currentIndex() != 2:
            self.set_work_mode(2)
        else:
            self.toggle_eyes_flag()

    # ---------------------------------------------------------------- Pasta
    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Selecione a pasta do ensaio")
        if folder:
            self.load_folder(folder)

    def load_folder(self, folder):
        self.flow.open_folder(folder)

    def _pending(self):
        return self.store.pending(self.flow.reanalyze_all)

    @property
    def errors(self):
        return self.flow.errors

    @property
    def _closing(self):
        return self.flow.closing

    @property
    def _vlm_active(self):
        return self.flow.state is FlowState.VLM

    def _is_busy(self) -> bool:
        """True enquanto QUALQUER tarefa longa está ativa (análise, organização/desfazer, IA Local, leitura)."""
        return self.flow.is_busy

    def _set_status(self, text: str):
        """Ponto único de escrita na barra de status."""
        self.status.setText(text)

    def _refresh_controls(self):
        self._apply_controls(self.flow.controls())

    def _apply_controls(self, c: ControlsState):
        """Aplica nos widgets o estado calculado pelo orquestrador (única função que habilita/desabilita)."""
        top = self.top
        top.ingest_btn.setEnabled(c.ingest_enabled)
        top.choose_btn.setEnabled(c.choose_enabled)
        top.reanalyze_box.setEnabled(c.reanalyze_enabled)
        if top.reanalyze_box.isChecked() != c.reanalyze_checked:      # ex.: desmarcado ao fim da análise
            top.reanalyze_box.blockSignals(True)
            top.reanalyze_box.setChecked(c.reanalyze_checked)
            top.reanalyze_box.blockSignals(False)
        self.left.undo_btn.setEnabled(c.undo_enabled)
        top.finalize_btn.setEnabled(c.finalize_enabled)
        top.auto_triage_btn.setEnabled(c.auto_triage_enabled)
        if c.analyze_label is not None:
            top.analyze_btn.setText(c.analyze_label)
        top.analyze_btn.setEnabled(c.analyze_enabled)
        top.vlm_btn.setText(c.vlm_label)
        top.vlm_btn.setEnabled(c.vlm_enabled)
        top.cancel_btn.setVisible(c.cancel_visible)
        top.cancel_btn.setEnabled(c.cancel_enabled)
        self.progress.setVisible(c.progress_visible)

    def _run_auto_triage(self):
        """Botão e atalho T passam por aqui: o atalho não respeita 'enabled' do botão."""
        self.flow.request_auto_triage()

    def _on_reanalyze_toggled(self, checked):
        self.flow.set_reanalyze(checked)

    # -------------------------------------------------------------- Análise (pedidos da interface -> orquestrador)
    def start_analysis(self):
        self.flow.start_analysis()

    def cancel_analysis(self):
        self.flow.cancel_analysis()

    # slots dos workers (QObject = entregues na thread da interface) -> eventos do orquestrador
    def _on_analysis_progress(self, current, total, name):
        self.flow.analysis_progress(current, total, name)

    def _on_analysis_failed(self, message):
        self.flow.analysis_failed(message)

    def add_result(self, result):
        self.flow.analysis_result(result)

    def analysis_finished(self):
        """Slot de QThread.finished: a thread já terminou, então soltar a referência é seguro (sem .wait()).
        (O banco do worker já foi fechado em run(), antes do finished_all e portanto antes deste slot.)"""
        worker, self.worker = self.worker, None
        if worker is None:
            return
        self.flow.analysis_finished(worker.cancelled)

    def _on_org_progress(self, current, total, name):
        (self.flow.organize_progress if self._org_kind == "organize" else self.flow.undo_progress)(current, total, name)

    def _on_org_result(self, result):
        self._org_result = result

    def _undo_done(self):
        """Slot de QThread.finished do OrganizeWorker (sem .wait()). Sem result_ready -> None (erro visível)."""
        worker, self.org_worker = self.org_worker, None
        result, self._org_result = self._org_result, None
        if worker is None:
            return
        (self.flow.organize_finished if self._org_kind == "organize" else self.flow.undo_finished)(result)

    # ==================================================== Adaptador do orquestrador — FlowObserver (saídas)
    def on_state_changed(self, snapshot: FlowSnapshot):
        self._apply_controls(snapshot.controls)

    def on_status(self, text: str):
        self._set_status(text)

    def on_progress(self, task: str, current: int, total: int):
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(current)

    def on_folder_opening(self, folder: str):
        self.top.folder_label.setText(folder)
        QApplication.processEvents()                # deixa "Lendo arquivos..." aparecer antes da varredura

    def on_folder_loaded(self, summary):
        self._refresh_gallery()

    def refresh_results(self, final: bool = True):
        """Redesenha a galeria (reenvia keySelected: lupa/sequência se atualizam sozinhas). Os pedidos em lote
        durante a análise (final=False) respeitam um intervalo adaptativo e, se chegarem cedo demais, viram UM
        redesenho agendado; os pedidos finais (fim da análise/IA, pasta carregada) são imediatos."""
        if final or self._refresh_throttle.due():
            self._refresh_gallery()
        elif not self._refresh_flush_scheduled:
            self._refresh_flush_scheduled = True
            QTimer.singleShot(int(self._refresh_throttle.remaining() * 1000) + 20, self._flush_refresh)

    def _flush_refresh(self):
        self._refresh_flush_scheduled = False
        if self.flow.state is FlowState.ANALYZING:  # se já terminou, o redesenho final cobriu
            self._refresh_gallery()

    def _refresh_gallery(self):
        sw = Stopwatch()
        self.gallery.refresh()
        ms = sw.elapsed_ms()
        self._refresh_throttle.mark(ms / 1000.0)
        if ms > SLOW_REFRESH_MS:
            log_event(log, "gallery.refresh_slow", logging.WARNING, ms=ms, items=self.gallery.grid.count())

    def on_analysis_started(self, total: int):
        # 'Analisar' é uma ação explícita: leva à grade UMA vez, no início. Depois disso a usuária manda no modo.
        self.set_work_mode(0)
        self.on_progress("analysis", 0, total)

    def on_ingest_progress(self, stage, done, total, name):
        if self._ingest_dialog is not None:
            self._ingest_dialog.on_progress(stage, done, total, name)

    def on_ingest_log(self, line):
        if self._ingest_dialog is not None:
            self._ingest_dialog.on_log(line)

    def on_ingest_finished(self, summary):
        if self._ingest_dialog is not None:
            self._ingest_dialog.show_summary(summary)
        else:                                       # sem diálogo (ex.: fluxo automatizado): só informa
            self._set_status(summary.message.split("\n")[0])

    def on_organize_progress(self, current, total, name):
        if self._finalize_dialog is not None:
            self._finalize_dialog.on_progress(current, total, name)

    def on_organize_finished(self, summary):
        if self._finalize_dialog is not None:
            self._finalize_dialog.show_summary(summary)
        else:                                       # sem diálogo (ex.: fluxo automatizado): só informa
            self._set_status(summary.text.split("\n")[0])

    def on_analysis_finished(self, outcome):
        if outcome.errors:
            show_message(
                self, "warning", "Alguns arquivos falharam",
                "\n".join(outcome.errors[:15]) + ("\n..." if len(outcome.errors) > 15 else ""),
            )

    def notify(self, level: str, title: str, text: str, defer: bool = False):
        if defer:                                   # no __init__ a janela ainda não foi mostrada
            QTimer.singleShot(0, lambda: show_message(self, level, title, text))
        else:
            show_message(self, level, title, text)

    def confirm(self, title: str, text: str) -> bool:
        return ask_confirm(self, title, text)

    def show_report(self, title: str, text: str):
        ContentDialog(title, text, self, min_width=600, min_height=520).exec()

    def run_auto_triage(self):
        self.triage.run_auto_triage()

    def schedule_auto_triage(self):
        QTimer.singleShot(0, self._run_auto_triage)  # reavalia a trava no momento de disparar

    # ==================================================== Adaptador do orquestrador — TaskRunner (threads)
    def run_analysis(self, todo):
        self.worker = AnalysisWorker(todo)
        self.worker.progress.connect(self._on_analysis_progress)
        self.worker.item_done.connect(self.add_result)
        self.worker.failed.connect(self._on_analysis_failed)
        # Ciclo de vida: QThread.finished (a thread JÁ saiu de run()). Sem .wait() no slot da interface.
        self.worker.finished.connect(self.analysis_finished)
        self.worker.start()

    def stop_analysis(self):
        if self.worker:
            self.worker.cancel()

    def run_ingest(self, plan, files):
        worker = IngestWorker(plan, files)
        self.ingest_worker = worker
        self._ingest_result = None
        worker.progress.connect(self._on_ingest_progress)
        worker.logLine.connect(self._on_ingest_log)
        worker.done.connect(self._on_ingest_result)             # só guarda o resultado...
        worker.finished.connect(self._ingest_thread_done)       # ...e o QThread.finished encerra o ciclo
        worker.start()

    def stop_ingest(self):
        if self.ingest_worker:
            self.ingest_worker.cancel()

    def _on_ingest_progress(self, stage, done, total, name):
        self.flow.ingest_progress(stage, done, total, name)

    def _on_ingest_log(self, line):
        self.flow.ingest_log(line)

    def _on_ingest_result(self, result):
        self._ingest_result = result

    def _ingest_thread_done(self):
        """Slot de QThread.finished da ingestão (sem .wait()). Sem resultado -> None (erro visível)."""
        worker, self.ingest_worker = self.ingest_worker, None
        result, self._ingest_result = self._ingest_result, None
        if worker is None:
            return
        self.flow.ingest_finished(result)

    def run_undo(self, task):
        self._run_disk_task(task, "undo")

    def run_organize(self, task):
        self._run_disk_task(task, "organize")

    def stop_organize(self):
        if self.org_worker:
            self.org_worker.cancel()

    def _run_disk_task(self, task, kind):
        worker = OrganizeWorker(task)
        self._org_kind = kind
        self.org_worker = worker
        self._org_result = None
        worker.progress.connect(self._on_org_progress)
        worker.result_ready.connect(self._on_org_result)       # só guarda o resultado...
        worker.finished.connect(self._undo_done)               # ...e o QThread.finished encerra o ciclo
        worker.start()

    # ----------------------------------------------------- Grade & Filmstrip
    def _on_counts_changed(self, shown, total):
        self.left.count_label.setText(f"{shown} de {total} fotografias")

    # ----------------------------------------------------- Sequências
    def _rebuild_sequence_comparison(self):
        self.seq_view.rebuild(self.gallery.current_key, self.gallery.ordered_records, self.store.records_by_key)

    # ----------------------------------------------------- Detalhes & Lupa
    def _update_details_for_key(self, key: str):
        rec = self.store.records_by_key.get(key)
        if not rec:
            return
        self.details.show_record(rec, self.store.thresholds)
        self.left.seq_nav.show_record(rec)
        self.lupa.set_key(key)
        self.lupa.set_decision_style(rec.get("decision", "Pendente"))
        mode = self.center_stack.currentIndex()
        if mode == 1:
            self.lupa.schedule_load()
        elif mode == 2:
            self._rebuild_sequence_comparison()

    # ------------------------------------------------- IA Local (VLM)
    def _on_vlm_started(self, total):
        self.flow.vlm_started(total)

    def _on_vlm_progress(self, current, total, _name):
        self.flow.vlm_progress(current, total)

    def _on_vlm_assessment_saved(self, key):
        if key == self.gallery.current_key:
            rec = self.store.records_by_key.get(key)
            self.details.vlm_panel.show_assessment(rec.get("vlm_assessment") if rec else None)

    def _on_vlm_finished(self, info):
        self.flow.vlm_finished(info)

    # ------------------------------------------------- Triagem Automática em Lote
    # ------------------------------------------------------------ Decisões
    def set_decision(self, decision: str):
        key = self.gallery.current_key
        if key:
            self.set_decision_for_key(key, decision)

    def set_decision_for_key(self, key: str, decision: str):
        if not self.store.set_decision(key, decision, source="manual"):
            return
        self.gallery.refresh_item(key)
        if key == self.gallery.current_key:
            self._update_details_for_key(key)

    def toggle_eyes_flag(self):
        key = self.gallery.current_key
        if key and key in self.store.records_by_key:
            cur = self.store.records_by_key[key].get("eyes_flag")
            self.set_eyes_flag_for_key(key, "" if cur == "closed" else "closed")

    def toggle_eyes_open_flag(self):
        key = self.gallery.current_key
        if key and key in self.store.records_by_key:
            cur = self.store.records_by_key[key].get("eyes_flag")
            self.set_eyes_flag_for_key(key, "" if cur == "open" else "open")

    def set_eyes_flag_for_key(self, key: str, flag: str):
        if not self.store.set_eyes_flag(key, flag):
            return
        self.gallery.refresh_item(key)
        if key == self.gallery.current_key:
            self._update_details_for_key(key)

    def open_viewer(self, *_):
        key = self.gallery.current_key
        keys = self.gallery.visible_keys()
        if not key or key not in keys:
            return
        dlg = PhotoViewer(keys, keys.index(key), self.store.records_by_key, self.store.thresholds, self)
        dlg.decision_requested.connect(self.set_decision_for_key)
        dlg.eyes_flag_requested.connect(self.set_eyes_flag_for_key)
        dlg.exec()
        self.gallery.select_key(dlg.current_key())

    # --------------------------------------------------------- Calibração
    def calibrate(self):
        result = suggest_thresholds(self.db.decided_scores())
        if result is None:
            QMessageBox.information(
                self,
                "Calibrar nitidez",
                "Aprove e rejeite pelo menos 10 fotos de cada tipo antes de calibrar.",
            )
            return
        low, medium = result["low"], result["high"]
        ans = QMessageBox.question(
            self,
            "Calibrar nitidez",
            f"Limiares atuais: {self.store.thresholds[0]:.1f} / {self.store.thresholds[1]:.1f}\n"
            f"Sugeridos: {low:.1f} / {medium:.1f}\n\nAplicar?",
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.store.thresholds = (low, medium, *self.store.thresholds[2:])
            save_thresholds(low=low, medium=medium)
            self.gallery.refresh()

    def calibrate_eyes(self):
        result = suggest_ear(self.db.eye_calibration_rows())
        if result is None:
            QMessageBox.information(
                self,
                "Calibrar olhos",
                "Marque pelo menos 5 fotos com C (olhos fechados) e 10 com V (olhos abertos).",
            )
            return
        closed, squint = result["closed"], result["squint"]
        ans = QMessageBox.question(
            self,
            "Calibrar olhos",
            f"Limites atuais: {self.store.thresholds[2]:.2f} / {self.store.thresholds[3]:.2f}\n"
            f"Sugeridos: {closed:.2f} / {squint:.2f}\n\nAplicar?",
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.store.thresholds = (*self.store.thresholds[:2], closed, squint)
            save_thresholds(ear_closed=closed, ear_squint=squint)
            self.gallery.refresh()

    # ------------------------------------------------ Finalizar / Desfazer
    def finalize(self):
        plan = self.flow.prepare_finalize()
        if plan is None:                            # tarefa ativa ou nada carregado
            return
        dlg = self._build_finalize_dialog(plan)
        dlg.exec()

    def _build_finalize_dialog(self, plan):
        """O diálogo só apresenta; o orquestrador (controller) avalia, executa e avisa o andamento."""
        dlg = FinalizeDialog(self.store.scanned, plan, self, controller=self.flow)
        self._finalize_dialog = dlg
        dlg.finished.connect(lambda *_: setattr(self, "_finalize_dialog", None))
        return dlg

    def undo_last(self):
        self.flow.request_undo()

    _CLOSE_WARNING = {
        FlowState.ORGANIZING: "Uma organização/gravação de .xmp está em andamento.",
        FlowState.INGESTING: "A ingestão do cartão está em andamento.",
        FlowState.UNDOING: "O desfazer está em andamento.",
        FlowState.ANALYZING: "A análise das fotos está em andamento.",
    }
    _CLOSE_CONSEQUENCE = {
        FlowState.ORGANIZING: ("A foto em andamento termina, nada fica pela metade, e o que já foi feito continua "
                               "registrado (use \"Desfazer última organização\" se quiser reverter)."),
        FlowState.INGESTING: ("A cópia será cancelada com segurança: o cartão não é alterado, mas a pasta do ensaio "
                              "ficará marcada como INCOMPLETA e será preciso ingerir de novo."),
        FlowState.UNDOING: "O diário é mantido: use \"Desfazer última organização\" de novo para continuar de onde parou.",
        FlowState.ANALYZING: "O que já foi analisado fica guardado; o resto é analisado na próxima vez.",
    }

    @staticmethod
    def _session_ending() -> bool:
        app = QGuiApplication.instance()
        return bool(app is not None and app.isSavingSession())

    def _confirm_exit(self) -> bool:
        """Pergunta Sim/Não ao fechar (botão X, Alt+F4...). Não pergunta de novo se já está fechando, se o Windows está
        encerrando a sessão (não dá para bloquear o desligamento) ou em testes automáticos (EDI_CURATOR_NO_EXIT_PROMPT)."""
        if self.flow.closing or os.environ.get("EDI_CURATOR_NO_EXIT_PROMPT") or self._session_ending():
            return True
        state = self.flow.state
        if state in self._CLOSE_WARNING:
            text = (f"{self._CLOSE_WARNING[state]}\n\nSe sair agora, o programa conclui com segurança o que está em "
                    f"andamento antes de fechar. {self._CLOSE_CONSEQUENCE[state]}\n\nDeseja sair mesmo assim?")
        else:
            text = "Deseja sair do Edi Photo Curator?\n\nSuas decisões já estão salvas."
        return ask_confirm(self, "Sair do programa?", text)

    def _safe_shutdown(self):
        """Saída ordenada: avisa, pede às tarefas que parem NO PRÓXIMO PONTO SEGURO (cada uma termina o arquivo/foto em
        andamento e grava seu diário), espera todas terminarem, grava o banco e só então fecha."""
        state = self.flow.state
        busy = state in self._CLOSE_WARNING
        if busy:
            self.status.setText("Encerrando com segurança... aguarde a tarefa chegar a um ponto seguro.")
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            QApplication.processEvents()
        try:
            # Único lugar onde esperar é inevitável: os slots de finished que ainda estiverem na fila ignoram o evento
            # por causa de flow.closing.
            self.flow.close()
            self.vlm.shutdown()
            workers = [w for w in (self.org_worker, self.ingest_worker, self.worker) if w]
            for w in workers:
                w.cancel()                      # primeiro pede a TODAS que parem...
            for w in workers:
                w.wait()                        # ...depois espera: elas encerram em paralelo
            try:
                self.db.conn.commit()           # decisões pendentes de commit (por garantia; já são gravadas a cada ação)
            except Exception:
                logging.getLogger(__name__).warning("event=exit.commit_failed", exc_info=True)
            if busy:
                self.history.record(
                    "aviso", "Programa fechado durante uma tarefa",
                    f"{self._CLOSE_WARNING[state]} O programa foi fechado e parou a tarefa com segurança.\n\n"
                    f"{self._CLOSE_CONSEQUENCE[state]}", folder=self.store.current_folder, level="warning")
            self.db.close()
        finally:
            if busy:
                QApplication.restoreOverrideCursor()

    def closeEvent(self, event):
        # 0.13.2: o botão X sempre pergunta (Sim/Não). "Não" mantém tudo como está; "Sim" faz a saída segura.
        if not self._confirm_exit():
            event.ignore()
            return
        self._safe_shutdown()
        super().closeEvent(event)


def main():
    try:
        QImageReader.setAllocationLimit(1024)
    except AttributeError:
        pass
    configure_logging()
    install_excepthook()
    app = QApplication(sys.argv)
    apply_dark_theme(app)
    install_qt_translations(app)           # botões padrão do Qt em português (Sim/Não...)
    # 0.12: um programa por vez. Dois abertos disputariam banco e diários, e a recuperação da partida de um trataria a
    # organização em andamento do outro como "interrompida". O sistema libera o travamento sozinho se o programa cair.
    lock = InstanceLock(LOCK_PATH)
    if not lock.acquire():
        show_message(None, "warning", "Edi Photo Curator",
                     "O Edi Photo Curator já está aberto (procure a janela na barra de tarefas).\n\n"
                     "Abrir uma segunda cópia poderia corromper o banco e os diários de organização.")
        sys.exit(1)
    report = run_startup_checks()          # integridade do banco, configurações e temporários órfãos
    win = MainWindow()
    win.show()
    if report.messages:
        win.history.record("aviso", "Verificação na partida", report.text, summary=report.messages[0], level="warning")
        win.notify("warning", "Verificação na partida", report.text, defer=True)
    if "--ingest" in sys.argv[1:]:
        QTimer.singleShot(0, win.open_ingest)       # atalho "Ingerir cartão": abre a janela de ingestão direto
    code = app.exec()
    lock.release()
    sys.exit(code)


if __name__ == "__main__":
    main()
