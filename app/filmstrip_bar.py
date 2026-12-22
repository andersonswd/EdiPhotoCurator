"""Faixa inferior: setas ◀ ▶ (com auto-repetição) em volta do filmstrip da galeria."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget

_ARROW_QSS = "QPushButton { font-size: 14pt; font-weight: bold; }"


def _arrow(text, tooltip):
    b = QPushButton(text)
    b.setFixedSize(38, 108)
    b.setToolTip(tooltip)
    b.setAutoRepeat(True)
    b.setAutoRepeatDelay(300)
    b.setAutoRepeatInterval(90)
    b.setStyleSheet(_ARROW_QSS)
    return b


class FilmstripBar(QWidget):
    stepRequested = Signal(int)          # -1 anterior, +1 próxima

    def __init__(self, filmstrip, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.prev_btn = _arrow("◀", "Foto anterior (seta esquerda)")
        self.next_btn = _arrow("▶", "Próxima foto (seta direita)")
        row.addWidget(self.prev_btn)
        row.addWidget(filmstrip, 1)
        row.addWidget(self.next_btn)
        self.prev_btn.clicked.connect(lambda: self.stepRequested.emit(-1))
        self.next_btn.clicked.connect(lambda: self.stepRequested.emit(1))
