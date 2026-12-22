"""Comparador de sequência: cartões lado a lado com as fotos da rajada da foto selecionada."""
import html

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from .presentation import decision_color


class SequenceCompareView(QWidget):
    approveRequested = Signal(str)       # chave da foto escolhida no cartão

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        self.header = QLabel("Selecione uma foto em sequência para comparar")
        self.header.setStyleSheet("font-weight: bold; padding: 4px;")
        layout.addWidget(self.header)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.container = QWidget()
        self.cards_layout = QHBoxLayout(self.container)
        self.cards_layout.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.scroll.setWidget(self.container)
        layout.addWidget(self.scroll, 1)

    def rebuild(self, current_key, ordered_records, records_by_key):
        """Reconstrói os cartões da sequência da foto `current_key` (lê o estado atual, não guarda nada)."""
        while self.cards_layout.count():
            child = self.cards_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()

        rec = records_by_key.get(current_key or "")
        gid = rec.get("group_id") if rec else None
        if not gid:
            self.header.setText("Esta foto não faz parte de uma sequência agrupada.")
            return

        members = [r for r in ordered_records if r.get("group_id") == gid]
        self.header.setText(f"Sequência #{gid} — {len(members)} fotos (★ = maior nitidez)")

        for m in members:
            box = QFrame()
            is_sel = m["key"] == current_key
            border_col = decision_color(m.get("decision", "Pendente"))
            box.setStyleSheet(
                f"QFrame {{ background: #222730; border: 2px solid {'#ffffff' if is_sel else border_col}; border-radius: 7px; }}"
            )
            v = QVBoxLayout(box)
            lbl_img = QLabel()
            lbl_img.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pm = QPixmap(m["thumb_path"]) if m.get("thumb_path") else QPixmap()
            if not pm.isNull():
                lbl_img.setPixmap(pm.scaled(270, 210, Qt.AspectRatioMode.KeepAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation))
            star = " ★ DESTAQUE" if m.get("is_best") else ""
            lbl_meta = QLabel(
                f"<b>{html.escape(m['display_name'])}</b>{star}<br>"
                f"Nitidez: {(m.get('sharpness_score') or 0):.1f} · {html.escape(str(m.get('decision', 'Pendente')))}"
            )
            btn_pick = QPushButton("Selecionar e Aprovar")
            btn_pick.clicked.connect(lambda _=False, k=m["key"]: self.approveRequested.emit(k))
            v.addWidget(lbl_img)
            v.addWidget(lbl_meta)
            v.addWidget(btn_pick)
            self.cards_layout.addWidget(box)
