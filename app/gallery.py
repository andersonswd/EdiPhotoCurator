from collections import OrderedDict

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem

from .presentation import decision_color

DECISION_ROLE = Qt.ItemDataRole.UserRole + 1
BADGE_ROLE = Qt.ItemDataRole.UserRole + 2
THUMB_ROLE = Qt.ItemDataRole.UserRole + 3        # caminho da miniatura (o ícone só é lido ao desenhar)
STAMP_ROLE = Qt.ItemDataRole.UserRole + 4        # muda quando o arquivo/versão muda: invalida o cache
CELL = QSize(224, 224)
STRIP_CELL = QSize(122, 104)
THUMB_CACHE_SIZE = 1500                          # ~150 KB por miniatura: teto de ~220 MB, qualquer que seja a pasta


class ThumbCache:
    """Cache LRU de ícones. A galeria NÃO decodifica miniaturas ao (re)construir a grade: só as que aparecem na
    tela são lidas, uma vez, e ficam aqui. Antes, cada reconstrução decodificava todas (≈1,4 s em 3000 fotos)."""

    def __init__(self, max_items=THUMB_CACHE_SIZE):
        self.max_items = max_items
        self._icons = OrderedDict()
        self.hits = self.misses = 0

    def icon(self, path, stamp=""):
        if not path:
            return QIcon()
        key = (path, stamp)
        found = self._icons.get(key)
        if found is not None:
            self._icons.move_to_end(key)
            self.hits += 1
            return found
        self.misses += 1
        pm = QPixmap(path)
        if pm.isNull():
            return QIcon()                       # não guarda falha: o arquivo pode aparecer depois
        icon = QIcon(pm)
        self._icons[key] = icon
        while len(self._icons) > self.max_items:
            self._icons.popitem(last=False)
        return icon

    def __len__(self):
        return len(self._icons)

    def clear(self):
        self._icons.clear()


class ThumbStripDelegate(QStyledItemDelegate):
    """Faixa inferior: o ícone vem do cache na hora de desenhar (itens não carregam pixmap)."""

    def __init__(self, parent, cache):
        super().__init__(parent)
        self.cache = cache

    def sizeHint(self, option, index):
        # Tamanho fixo: o sizeHint padrão chama initStyleOption (e portanto decodificaria a miniatura) para
        # TODOS os itens ao calcular o layout, o que anula o carregamento sob demanda.
        return STRIP_CELL

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        icon = self.cache.icon(index.data(THUMB_ROLE), index.data(STAMP_ROLE) or "")
        if not icon.isNull():
            option.icon = icon
            option.features |= QStyleOptionViewItem.ViewItemFeature.HasDecoration


class PhotoDelegate(QStyledItemDelegate):
    """Cartão compacto estilo Lightroom: foco na foto, borda de decisão e badge de sequência."""

    def __init__(self, parent=None, cache=None):
        super().__init__(parent)
        self.cache = cache or ThumbCache()

    def sizeHint(self, option, index):
        return CELL

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        decision = index.data(DECISION_ROLE) or "Pendente"
        color = QColor(decision_color(decision))
        badge = index.data(BADGE_ROLE) or ""
        cell = QRectF(option.rect).adjusted(4, 4, -4, -4)

        card = QPainterPath()
        card.addRoundedRect(cell, 8, 8)
        painter.fillPath(card, QColor("#242830"))

        tint = QColor(color)
        tint.setAlpha(22)
        painter.fillPath(card, tint)

        if option.state & QStyle.StateFlag.State_Selected:
            painter.setPen(QPen(QColor("#ffffff"), 2.2))
        else:
            edge = QColor(color)
            edge.setAlpha(95)
            painter.setPen(QPen(edge, 1.1))
        painter.drawPath(card)

        thumb_area = QRectF(cell.left() + 10, cell.top() + 10, cell.width() - 20, 146)
        icon = self.cache.icon(index.data(THUMB_ROLE), index.data(STAMP_ROLE) or "")
        if icon.isNull():
            icon = index.data(Qt.ItemDataRole.DecorationRole)
        if isinstance(icon, QIcon) and not icon.isNull():
            pm = icon.pixmap(QSize(int(thumb_area.width() - 8), int(thumb_area.height() - 8)))
            if not pm.isNull():
                dpr = pm.devicePixelRatio() or 1.0
                w, h = pm.width() / dpr, pm.height() / dpr
                target = QRectF(thumb_area.center().x() - w / 2, thumb_area.center().y() - h / 2, w, h)
                frame = target.adjusted(-2, -2, 2, 2)
                painter.setPen(QPen(color, 2.5))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(frame, 4, 4)
                painter.drawPixmap(target.toRect(), pm)

        if badge:
            b_font = QFont(option.font)
            b_font.setPointSizeF(8)
            b_font.setBold(True)
            fm_b = QFontMetrics(b_font)
            bw = fm_b.horizontalAdvance(badge) + 12
            bh = fm_b.height() + 4
            b_rect = QRectF(thumb_area.right() - bw - 4, thumb_area.top() + 4, bw, bh)
            b_path = QPainterPath()
            b_path.addRoundedRect(b_rect, 5, 5)
            painter.fillPath(b_path, QColor(18, 21, 26, 215))
            painter.setFont(b_font)
            painter.setPen(QColor("#f5d77f") if "★" in badge else QColor("#dce2ec"))
            painter.drawText(b_rect, int(Qt.AlignmentFlag.AlignCenter), badge)

        lines = (index.data(Qt.ItemDataRole.DisplayRole) or "").split("\n")[:2]
        base = QFont(option.font)
        base.setPointSizeF(8.8)
        bold = QFont(base)
        bold.setBold(True)

        y = thumb_area.bottom() + 6
        width = int(cell.width() - 20)
        for i, line in enumerate(lines):
            fm = QFontMetrics(bold if i == 0 else base)
            painter.setFont(bold if i == 0 else base)
            if i == 0:
                painter.setPen(QColor("#f3f5f8"))
            else:
                low_line = line.lower()
                if "fechad" in low_line:
                    painter.setPen(QColor("#f2a7a7"))
                elif "semicerr" in low_line or "baixa" in low_line or "revisar" in low_line:
                    painter.setPen(QColor("#f4e3a1"))
                else:
                    painter.setPen(color)
            rect = QRectF(cell.left() + 10, y, width, fm.height())
            painter.drawText(
                rect,
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                fm.elidedText(line, Qt.TextElideMode.ElideRight, width),
            )
            y += fm.height() + 2

        painter.restore()
