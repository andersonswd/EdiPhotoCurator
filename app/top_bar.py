"""Barra superior: pasta, análise, triagem/IA, modos de trabalho (G/E/C), sobreposições e finalizar."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from .qtutils import ElidedLabel


class TopBar(QWidget):
    ingestRequested = Signal()
    chooseRequested = Signal()
    analyzeRequested = Signal()
    cancelRequested = Signal()
    autoTriageRequested = Signal()
    vlmRequested = Signal()
    finalizeRequested = Signal()
    modeRequested = Signal(int)          # 0 = grade, 1 = lupa, 2 = sequência, 3 = histórico
    overlaysToggled = Signal(bool)
    reanalyzeToggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        # 0.13.2: DUAS linhas. Numa só, os 12 controles exigiam ~1700 px de largura mínima: a janela passava do tamanho de
        # qualquer notebook e crescia mais ainda com o nome da pasta. Linha 1 = ações do fluxo; linha 2 = modos de visualização.
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        views = QHBoxLayout()
        views.setContentsMargins(0, 0, 0, 0)
        outer.addLayout(bar)
        outer.addLayout(views)
        self.folder_label = ElidedLabel("Nenhuma pasta selecionada (arraste uma pasta aqui)")
        self.folder_label.setTextFormat(Qt.TextFormat.PlainText)   # caminho da pasta: nunca HTML
        self.folder_label.setStyleSheet("color: #c7ced8; font-weight: bold;")
        self.ingest_btn = QPushButton("Ingerir cartão...")
        self.ingest_btn.setToolTip(
            "Copia o cartão SD para o SSD e para o(s) backup(s) com verificação SHA-256, cria as pastas do "
            "ensaio e abre a cópia do SSD aqui para a curadoria.")
        self.ingest_btn.setStyleSheet("QPushButton { background: #6b5a3f; font-weight: bold; }"
                                      "QPushButton:disabled { background: #292d36; }")
        self.choose_btn = QPushButton("Abrir pasta")
        self.reanalyze_box = QCheckBox("Reanalisar tudo")
        self.analyze_btn = QPushButton("Analisar")
        self.analyze_btn.setEnabled(False)
        self.cancel_btn = QPushButton("Cancelar")
        self.cancel_btn.setVisible(False)
        self.auto_triage_btn = QPushButton("Auto-Triagem (T)")
        self.auto_triage_btn.setEnabled(False)
        self.auto_triage_btn.setToolTip(
            "Decide automaticamente aprovadas, rejeitadas e clones de sequência, deixando só as dúvidas para você revisar.")
        self.auto_triage_btn.setStyleSheet(
            "QPushButton { background: #3b5978; font-weight: bold; }"
            "QPushButton:disabled { background: #292d36; }")
        self.vlm_btn = QPushButton("IA Local (VLM)")
        self.vlm_btn.setEnabled(False)
        self.vlm_btn.setToolTip(
            "Gera sugestões independentes para fotos sem decisão humana atual. A VLM não altera aprovações, "
            "rejeições nem marcações manuais.")
        self.vlm_btn.setStyleSheet(
            "QPushButton { background: #5a4678; font-weight: bold; }"
            "QPushButton:disabled { background: #292d36; }")

        self.mode_grid_btn = QPushButton("Grade (G)")
        self.mode_lupa_btn = QPushButton("Lupa (E)")
        self.mode_seq_btn = QPushButton("Sequência (C)")
        self.mode_history_btn = QPushButton("Histórico (H)")
        self.mode_history_btn.setToolTip("Relatórios guardados: ingestão, análise, Auto-Triagem, IA Local, finalização.")
        self._mode_buttons = (self.mode_grid_btn, self.mode_lupa_btn, self.mode_seq_btn, self.mode_history_btn)
        for b in self._mode_buttons:
            b.setCheckable(True)
        self.mode_grid_btn.setChecked(True)
        self.show_overlays_btn = QPushButton("Foco/Olhos (O)")
        self.show_overlays_btn.setCheckable(True)
        self.show_overlays_btn.setChecked(True)

        self.finalize_btn = QPushButton("Finalizar...")
        self.finalize_btn.setEnabled(False)
        self.finalize_btn.setStyleSheet(
            "QPushButton { background: #3f6b55; font-weight: bold; }"
            "QPushButton:disabled { background: #343a44; }")

        bar.addWidget(self.folder_label, 1)
        for w in (self.ingest_btn, self.reanalyze_box, self.choose_btn, self.analyze_btn, self.cancel_btn,
                  self.auto_triage_btn, self.vlm_btn):
            bar.addWidget(w)
        bar.addSpacing(12)
        bar.addWidget(self.finalize_btn)
        views.addStretch(1)
        for w in (*self._mode_buttons, self.show_overlays_btn):
            views.addWidget(w)

        self.ingest_btn.clicked.connect(self.ingestRequested)
        self.choose_btn.clicked.connect(self.chooseRequested)
        self.analyze_btn.clicked.connect(self.analyzeRequested)
        self.cancel_btn.clicked.connect(self.cancelRequested)
        self.auto_triage_btn.clicked.connect(self.autoTriageRequested)
        self.vlm_btn.clicked.connect(self.vlmRequested)
        self.finalize_btn.clicked.connect(self.finalizeRequested)
        self.reanalyze_box.toggled.connect(self.reanalyzeToggled)
        self.show_overlays_btn.toggled.connect(self.overlaysToggled)
        for idx, b in enumerate(self._mode_buttons):
            b.clicked.connect(lambda _=False, i=idx: self.modeRequested.emit(i))

    def set_mode(self, idx):
        """Marca o botão do modo atual (programático: não emite modeRequested)."""
        for i, b in enumerate(self._mode_buttons):
            b.setChecked(i == idx)
