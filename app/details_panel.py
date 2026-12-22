"""Painel direito: diagnóstico claro da foto selecionada + ações de decisão. Só emite sinais."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from .presentation import decision_origin, detail_text, summary_line
from .vlm_panel import VlmAssessmentPanel


class DetailsPanel(QFrame):
    decisionRequested = Signal(str)      # "Aprovada" | "Rejeitada" | "Pendente"
    openRequested = Signal()
    eyeClosedRequested = Signal()
    eyeOpenRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sidePanel")
        self.setMinimumWidth(280)
        self.setMaximumWidth(400)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        self.detail_title = QLabel("Nenhuma foto selecionada")

        self.detail_title.setTextFormat(Qt.TextFormat.PlainText)   # EXIF/nome de arquivo: nunca HTML
        self.detail_title.setStyleSheet("font-size: 12pt; font-weight: bold;")
        self.detail_title.setWordWrap(True)

        self.summary_box = QLabel("Abra uma pasta ou arraste para começar.")

        self.summary_box.setTextFormat(Qt.TextFormat.PlainText)   # EXIF/nome de arquivo: nunca HTML
        self.summary_box.setWordWrap(True)
        self.summary_box.setStyleSheet(
            "background: #171a1f; border: 1px solid #3d4450; border-radius: 6px; padding: 8px;")

        act_row1 = QHBoxLayout()
        self.approve_btn = QPushButton("Aprovar (A)")
        self.reject_btn = QPushButton("Rejeitar (R)")
        act_row1.addWidget(self.approve_btn)
        act_row1.addWidget(self.reject_btn)

        act_row2 = QHBoxLayout()
        self.reset_btn = QPushButton("Pendente (P)")
        self.open_btn = QPushButton("Tela cheia / Zoom (Espaço)")
        act_row2.addWidget(self.reset_btn)
        act_row2.addWidget(self.open_btn)

        eyes_row = QHBoxLayout()
        self.eye_closed_btn = QPushButton("Olho fechado (C)")
        self.eye_open_btn = QPushButton("Olho aberto (V)")
        eyes_row.addWidget(self.eye_closed_btn)
        eyes_row.addWidget(self.eye_open_btn)

        self.action_buttons = (self.approve_btn, self.reject_btn, self.reset_btn, self.open_btn,
                               self.eye_closed_btn, self.eye_open_btn)
        for b in self.action_buttons:
            b.setEnabled(False)

        self.detail_info = QLabel("")

        self.detail_info.setTextFormat(Qt.TextFormat.PlainText)   # EXIF/nome de arquivo: nunca HTML
        self.detail_info.setWordWrap(True)
        self.detail_info.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.detail_info.setStyleSheet("color: #cfd6e0; font-size: 9.5pt;")

        layout.addWidget(self.detail_title)
        layout.addWidget(self.summary_box)
        self.decision_origin_label = QLabel("Decisão: Pendente · ainda sem decisão humana")
        self.decision_origin_label.setTextFormat(Qt.TextFormat.PlainText)   # EXIF/nome de arquivo: nunca HTML
        self.decision_origin_label.setWordWrap(True)
        self.decision_origin_label.setStyleSheet("color: #cbd5e1; font-size: 9pt; padding: 3px;")
        layout.addWidget(self.decision_origin_label)
        layout.addLayout(act_row1)
        layout.addLayout(act_row2)
        layout.addLayout(eyes_row)
        layout.addWidget(QLabel("<b>AVALIAÇÃO DA IA LOCAL (VLM)</b>"))
        self.vlm_panel = VlmAssessmentPanel()
        layout.addWidget(self.vlm_panel)
        layout.addWidget(QLabel("<b>DETALHES TÉCNICOS & EXIF</b>"))
        layout.addWidget(self.detail_info, 1)

        self.approve_btn.clicked.connect(lambda: self.decisionRequested.emit("Aprovada"))
        self.reject_btn.clicked.connect(lambda: self.decisionRequested.emit("Rejeitada"))
        self.reset_btn.clicked.connect(lambda: self.decisionRequested.emit("Pendente"))
        self.open_btn.clicked.connect(self.openRequested)
        self.eye_closed_btn.clicked.connect(self.eyeClosedRequested)
        self.eye_open_btn.clicked.connect(self.eyeOpenRequested)

    def show_record(self, rec, thresholds):
        self.detail_title.setText(rec["display_name"])
        self.summary_box.setText(summary_line(rec, thresholds))
        self.detail_info.setText(detail_text(rec, *thresholds))
        self.vlm_panel.show_assessment(rec.get("vlm_assessment"))
        self.decision_origin_label.setText(decision_origin(rec))
        for b in self.action_buttons:
            b.setEnabled(True)
