"""Painel esquerdo: filtro, sequências, triagem em lote e calibração."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QFrame, QLabel, QPushButton, QVBoxLayout

from .presentation import FILTERS
from .sequence_nav_panel import SequenceNavPanel
from .triage_panel import TriagePanel


class LeftPanel(QFrame):
    calibrateRequested = Signal()
    calibrateEyesRequested = Signal()
    undoOrganizationRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sidePanel")
        self.setMinimumWidth(230)
        self.setMaximumWidth(330)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        layout.addWidget(QLabel("<b>FILTRO</b>"))
        self.filter_box = QComboBox()
        self.filter_box.addItems(FILTERS)
        layout.addWidget(self.filter_box)

        self.count_label = QLabel("0 fotografias")
        self.count_label.setStyleSheet("color: #9aa3b2;")
        layout.addWidget(self.count_label)

        self.seq_nav = SequenceNavPanel()
        layout.addWidget(self.seq_nav)
        self.triage_panel = TriagePanel()
        layout.addWidget(self.triage_panel)

        layout.addWidget(QLabel("<b>CALIBRAÇÃO</b>"))
        self.calibrate_btn = QPushButton("Calibrar nitidez")
        self.calibrate_eyes_btn = QPushButton("Calibrar olhos")
        layout.addWidget(self.calibrate_btn)
        layout.addWidget(self.calibrate_eyes_btn)

        layout.addStretch()
        self.undo_btn = QPushButton("Desfazer última organização")
        layout.addWidget(self.undo_btn)

        self.calibrate_btn.clicked.connect(self.calibrateRequested)
        self.calibrate_eyes_btn.clicked.connect(self.calibrateEyesRequested)
        self.undo_btn.clicked.connect(self.undoOrganizationRequested)
