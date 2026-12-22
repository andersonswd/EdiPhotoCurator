import json
from collections import OrderedDict

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QGraphicsPixmapItem, QGraphicsRectItem, QGraphicsScene,
    QGraphicsSimpleTextItem, QGraphicsItem, QGraphicsView, QHBoxLayout, QLabel,
    QVBoxLayout,
)

from .presentation import decision_color, info_html
from .qtutils import load_full_pixmap


class ZoomView(QGraphicsView):
    """Zoom com a roda do mouse, arrastar para mover, duplo clique = 100%."""

    def __init__(self):
        super().__init__()
        self._scene = QGraphicsScene(self)
        self._item = QGraphicsPixmapItem()
        self._item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self._scene.addItem(self._item)
        self.setScene(self._scene)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setBackgroundBrush(QColor("#0e1013"))
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._fit = True
        self._overlays = []

    def clear_overlays(self):
        for it in self._overlays:
            self._scene.removeItem(it)
        self._overlays = []

    def set_overlays(self, faces, ear_closed, ear_squint, focus_box=None):
        """faces: lista de {ear, box, eyes} com coordenadas normalizadas (0-1)."""
        self.clear_overlays()
        rect = self._item.boundingRect()
        w, h = rect.width(), rect.height()
        if focus_box is not None:
            fx, fy, fw, fh, on_face = focus_box
            af_color = QColor("#f87171") if on_face == 0 else QColor("#38bdf8")
            f_pen = QPen(af_color)
            f_pen.setCosmetic(True)
            f_pen.setWidth(2)
            f_pen.setStyle(Qt.PenStyle.DashLine)
            f_rect = QGraphicsRectItem((fx - fw / 2.0) * w, (fy - fh / 2.0) * h, fw * w, fh * h)
            f_rect.setPen(f_pen)
            self._scene.addItem(f_rect)
            self._overlays.append(f_rect)
            f_lbl = QGraphicsSimpleTextItem("AF FORA DO ROSTO" if on_face == 0 else "AF FOCO")
            f_lbl.setBrush(af_color)
            f_lbl.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
            f_lbl.setPos((fx - fw / 2.0) * w, (fy - fh / 2.0) * h - 16)
            self._scene.addItem(f_lbl)
            self._overlays.append(f_lbl)

        for f in faces:
            ears = f.get("ear_each") or [f["ear"], f["ear"]]
            face_color = QColor("#e5534b" if min(ears) < ear_closed else
                                "#e0b341" if min(ears) < ear_squint else "#4b9b77")
            for eye_index, (ex0, ey0, ex1, ey1) in enumerate(f["eyes"]):
                ear = ears[min(eye_index, len(ears) - 1)]
                color = QColor("#e5534b" if ear < ear_closed else
                               "#e0b341" if ear < ear_squint else "#4b9b77")
                pen = QPen(color)
                pen.setCosmetic(True)
                pen.setWidth(2)
                box = QGraphicsRectItem(ex0 * w, ey0 * h, (ex1 - ex0) * w, (ey1 - ey0) * h)
                box.setPen(pen)
                self._scene.addItem(box)
                self._overlays.append(box)
            text = QGraphicsSimpleTextItem("EAR " + "/".join(f"{v:.2f}" for v in ears))
            text.setBrush(face_color)
            text.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
            text.setPos(f["box"][0] * w, f["box"][1] * h - 4)
            self._scene.addItem(text)
            self._overlays.append(text)

    def set_overlays_visible(self, visible):
        for it in self._overlays:
            it.setVisible(visible)

    def set_pixmap(self, pixmap):
        self.clear_overlays()
        self._item.setPixmap(pixmap)
        self._scene.setSceneRect(self._item.boundingRect())
        self.fit()

    def fit(self):
        self._fit = True
        self.resetTransform()
        if not self._item.pixmap().isNull():
            self.fitInView(self._item, Qt.AspectRatioMode.KeepAspectRatio)

    def actual_size(self, center_scene_pos=None):
        self._fit = False
        self.resetTransform()
        self.centerOn(center_scene_pos if center_scene_pos is not None
                      else self._item.boundingRect().center())

    def toggle_zoom(self, center_scene_pos=None):
        if self._fit:
            self.actual_size(center_scene_pos)
        else:
            self.fit()

    def wheelEvent(self, event):
        factor = 1.25 if event.angleDelta().y() > 0 else 0.8
        self._fit = False
        self.scale(factor, factor)

    def mouseDoubleClickEvent(self, event):
        self.toggle_zoom(self.mapToScene(event.position().toPoint()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._fit:
            self.fit()


class PhotoViewer(QDialog):
    decision_requested = Signal(str, str)  # key, decisão
    eyes_flag_requested = Signal(str, str)  # key, "closed", "open" ou ""

    CACHE_SIZE = 7

    def __init__(self, keys, index, records, thresholds, parent=None):
        super().__init__(parent)
        self.keys = keys
        self.index = index
        self.records = records
        self.thresholds = thresholds
        self._cache = OrderedDict()  # key -> (pixmap, is_preview)
        self._is_preview = False
        self._show_eyes = True

        self.view = ZoomView()
        self.info = QLabel()
        self.info.setTextFormat(Qt.TextFormat.RichText)
        self.info.setStyleSheet("padding: 6px 10px;")
        hint = QLabel("←/→ ou Espaço: navegar   A: aprovar   R: rejeitar   P: pendente   "
                      "C: marcar olhos fechados   V: marcar olhos abertos   O: mostrar/ocultar olhos   "
                      "F: ajustar   Z ou duplo clique: 100%   Roda: zoom   Esc: fechar")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #8b93a0; padding: 0 10px 6px 10px;")
        self.advance = QCheckBox("Avançar após aprovar/rejeitar")
        self.advance.setChecked(True)
        self.advance.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        bottom = QHBoxLayout()
        text = QVBoxLayout()
        text.addWidget(self.info)
        text.addWidget(hint)
        bottom.addLayout(text, 1)
        bottom.addWidget(self.advance)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.view, 1)
        layout.addLayout(bottom)

        self.setStyleSheet("QDialog { background: #14171b; } QLabel, QCheckBox { color: #f2f2f2; }")
        self.setWindowState(Qt.WindowState.WindowMaximized)
        self._show(index)

    # --- dados -------------------------------------------------------------
    def current_key(self):
        return self.keys[self.index]

    def _get_pixmap(self, key):
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        entry = load_full_pixmap(self.records[key])
        self._cache[key] = entry
        while len(self._cache) > self.CACHE_SIZE:
            self._cache.popitem(last=False)
        return entry

    def _show(self, index):
        self.index = index
        key = self.keys[index]
        pixmap, self._is_preview = self._get_pixmap(key)
        self.view.set_pixmap(pixmap)
        self.setWindowTitle(f'{self.records[key]["display_name"]}   ({index + 1}/{len(self.keys)})')
        self._draw_overlays()
        self.refresh_info()
        QTimer.singleShot(40, self._prefetch)

    def _prefetch(self):
        for i in (self.index + 1, self.index - 1):
            if 0 <= i < len(self.keys) and self.keys[i] not in self._cache:
                self._get_pixmap(self.keys[i])
                return  # um por vez, para não travar a interface

    def _draw_overlays(self):
        rec = self.records[self.keys[self.index]]
        try:
            faces = json.loads(rec.get("faces_json") or "[]")
        except ValueError:
            faces = []
        focus_box = None
        if rec.get('focus_x') is not None and rec.get('focus_y') is not None:
            focus_box = (rec['focus_x'], rec['focus_y'], rec.get('focus_w') or 0.08, rec.get('focus_h') or 0.08, rec.get('focus_on_face'))
        self.view.set_overlays(faces, self.thresholds[2], self.thresholds[3], focus_box=focus_box)
        self.view.set_overlays_visible(self._show_eyes)

    def refresh_info(self):
        rec = self.records[self.keys[self.index]]
        self.info.setText(info_html(rec, *self.thresholds, is_preview=self._is_preview))
        self.view.setStyleSheet(      # moldura pastel: verde / vermelho / amarelo
            f"QGraphicsView {{ border: 6px solid {decision_color(rec.get('decision'))}; }}")

    # --- ações -------------------------------------------------------------
    def _go(self, delta):
        new = self.index + delta
        if 0 <= new < len(self.keys):
            self._show(new)

    def _decide(self, decision):
        self.decision_requested.emit(self.keys[self.index], decision)
        if (self.advance.isChecked() and decision != "Pendente"
                and self.index < len(self.keys) - 1):
            self._show(self.index + 1)
        else:
            self.refresh_info()

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key.Key_Right, Qt.Key.Key_Space, Qt.Key.Key_Down):
            self._go(1)
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Up, Qt.Key.Key_Backspace):
            self._go(-1)
        elif key == Qt.Key.Key_Home:
            self._show(0)
        elif key == Qt.Key.Key_End:
            self._show(len(self.keys) - 1)
        elif key == Qt.Key.Key_A:
            self._decide("Aprovada")
        elif key == Qt.Key.Key_R:
            self._decide("Rejeitada")
        elif key == Qt.Key.Key_P:
            self._decide("Pendente")
        elif key == Qt.Key.Key_C:
            rec = self.records[self.keys[self.index]]
            self.eyes_flag_requested.emit(
                self.keys[self.index], "" if rec.get("eyes_flag") == "closed" else "closed")
            self.refresh_info()
        elif key == Qt.Key.Key_V:
            rec = self.records[self.keys[self.index]]
            self.eyes_flag_requested.emit(
                self.keys[self.index], "" if rec.get("eyes_flag") == "open" else "open")
            self.refresh_info()
        elif key == Qt.Key.Key_O:
            self._show_eyes = not self._show_eyes
            self.view.set_overlays_visible(self._show_eyes)
        elif key == Qt.Key.Key_F:
            self.view.fit()
        elif key == Qt.Key.Key_Z:
            self.view.toggle_zoom()
        else:
            super().keyPressEvent(event)  # Esc fecha o diálogo
