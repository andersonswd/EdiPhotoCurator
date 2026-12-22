"""Navegação entre sequências (rajadas) no painel esquerdo. Só emite sinais."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget


class SequenceNavPanel(QWidget):
    previousRequested = Signal()
    nextRequested = Signal()
    bestRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(QLabel("<b>SEQUÊNCIAS (RAJADAS)</b>"))
        row = QHBoxLayout()
        self.prev_btn = QPushButton("◀ Seq")
        self.next_btn = QPushButton("Seq ▶")
        row.addWidget(self.prev_btn)
        row.addWidget(self.next_btn)
        layout.addLayout(row)
        self.best_btn = QPushButton("Ir ★ destaque")
        layout.addWidget(self.best_btn)
        self.info_label = QLabel("Nenhuma sequência selecionada")
        self.info_label.setWordWrap(True)
        self.info_label.setStyleSheet("color: #9aa3b2; font-size: 9pt;")
        layout.addWidget(self.info_label)
        self.prev_btn.clicked.connect(self.previousRequested)
        self.next_btn.clicked.connect(self.nextRequested)
        self.best_btn.clicked.connect(self.bestRequested)

    def show_record(self, rec):
        gid = rec.get("group_id")
        if gid:
            self.info_label.setText(
                f"Sequência #{gid}: foto {rec.get('group_pos', 1)} de {rec.get('group_size', 1)}"
                + (" (Destaque)" if rec.get("is_best") else ""))
        else:
            self.info_label.setText("Foto avulsa (fora de sequência)")
