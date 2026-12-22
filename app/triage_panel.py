"""Painel "TRIAGEM EM LOTE": os quatro botões. Só emite sinais; quem decide é o TriageController."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget


class TriagePanel(QWidget):
    approveBestsRequested = Signal()
    undoRequested = Signal()
    resetRequested = Signal()
    clearRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel("<b>TRIAGEM EM LOTE</b>"))
        self.approve_bests_btn = QPushButton("Aprovar todos os ★ destaques")
        self.undo_btn = QPushButton("Desfazer último lote")
        self.undo_btn.setToolTip("Desfaz a última operação em lote desta sessão ou de sessões anteriores: "
                                 "auto-triagem, destaques, reset ou limpeza.")
        self.reset_btn = QPushButton("Resetar decisões automáticas")
        self.clear_btn = QPushButton("Limpar avaliações da pasta...")
        self.clear_btn.setToolTip("Apaga decisões/marcas desta pasta (útil para pastas de teste). "
                                  "Faz uma cópia do banco antes e permite desfazer.")
        for b in (self.approve_bests_btn, self.undo_btn, self.reset_btn, self.clear_btn):
            layout.addWidget(b)
        self.approve_bests_btn.clicked.connect(self.approveBestsRequested)
        self.undo_btn.clicked.connect(self.undoRequested)
        self.reset_btn.clicked.connect(self.resetRequested)
        self.clear_btn.clicked.connect(self.clearRequested)
