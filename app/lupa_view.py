"""
Lupa: foto grande no centro com sobreposições (ponto de foco AF e caixas dos olhos) e borda na cor
da decisão. Guarda só a CHAVE da foto atual e consulta o PhotoStore a cada redesenho.
"""
import json

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from .config import PREVIEW_MAX_SIDE
from .presentation import decision_color
from .qtutils import load_preview_pixmap


class LupaView(QWidget):
    CACHE_SIZE = 40

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.key = None
        self.show_overlays = True
        self._pixmap = None
        self._cache = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        self.canvas = QLabel("Selecione uma fotografia para inspecionar")
        self.canvas.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.canvas.setMinimumSize(400, 300)
        self.set_decision_style("Pendente")
        layout.addWidget(self.canvas, 1)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(45)
        self._timer.timeout.connect(self.load)

    # ------------------------------------------------------------------ estado
    def set_key(self, key):
        self.key = key

    def set_overlays(self, enabled):
        self.show_overlays = bool(enabled)
        self.refit()

    def set_decision_style(self, decision):
        self.canvas.setStyleSheet(
            f"background: #111419; border: 3px solid {decision_color(decision)}; border-radius: 6px;")

    def schedule_load(self):
        """Debounce de 45 ms: navegar com as setas fica fluido."""
        self._timer.start()

    # ------------------------------------------------------------------ carga
    def load(self):
        key = self.key
        rec = self.store.records_by_key.get(key or "")
        if not rec:
            return
        pm = self._cache.get(key)
        if pm is None:
            try:
                pm = load_preview_pixmap(rec, PREVIEW_MAX_SIDE)
            except Exception:
                pm = QPixmap()
            if len(self._cache) > self.CACHE_SIZE:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = pm
        self._pixmap = pm
        self.refit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.refit()

    # ----------------------------------------------------------------- desenho
    def refit(self):
        if not self._pixmap or self._pixmap.isNull():
            return
        scaled = self._pixmap.scaled(
            self.canvas.size() - QSize(8, 8),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        rec = self.store.records_by_key.get(self.key or "")
        if rec and self.show_overlays and not scaled.isNull():
            canvas = QPixmap(scaled)
            painter = QPainter(canvas)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            self._paint_overlays(painter, rec, canvas.width(), canvas.height())
            painter.end()
            self.canvas.setPixmap(canvas)
            return
        self.canvas.setPixmap(scaled)

    def _paint_overlays(self, painter, rec, w, h):
        # Caixa do ponto de foco (AF) lida do arquivo (contorno escuro + cor viva para contraste)
        fx, fy = rec.get("focus_x"), rec.get("focus_y")
        if fx is not None and fy is not None:
            fw = rec.get("focus_w") or 0.08
            fh = rec.get("focus_h") or 0.08
            rx, ry = int((fx - fw / 2.0) * w), int((fy - fh / 2.0) * h)
            rw, rh = max(14, int(fw * w)), max(14, int(fh * h))
            painter.setPen(QPen(QColor(0, 0, 0, 210), 4))
            painter.drawRect(rx, ry, rw, rh)
            af_col = QColor("#f87171") if rec.get("focus_on_face") == 0 else QColor("#38bdf8")
            painter.setPen(QPen(af_col, 2, Qt.PenStyle.DashLine))
            painter.drawRect(rx, ry, rw, rh)
            lbl = "AF FORA DO ROSTO" if rec.get("focus_on_face") == 0 else "AF FOCO"
            painter.drawText(rx, max(15, ry - 5), lbl)

        # Caixas dos olhos detectados
        try:
            faces = json.loads(rec.get("faces_json") or "[]")
        except ValueError:
            faces = []
        ear_closed, ear_squint = self.store.thresholds[2], self.store.thresholds[3]
        for f in faces:
            ears = f.get("ear_each") or [f["ear"], f["ear"]]
            for idx_e, (ex0, ey0, ex1, ey1) in enumerate(f.get("eyes", [])):
                ear = ears[min(idx_e, len(ears) - 1)]
                col = QColor("#e5534b" if ear < ear_closed else "#e0b341" if ear < ear_squint else "#4b9b77")
                painter.setPen(QPen(col, 2))
                painter.drawRect(int(ex0 * w), int(ey0 * h), int((ex1 - ex0) * w), int((ey1 - ey0) * h))
