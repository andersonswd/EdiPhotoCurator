"""
Galeria: grade de cartões + filmstrip (faixa inferior), com seleção sincronizada e filtro.

É um QObject (não um único widget) porque a grade e a faixa ficam em pontos diferentes do layout: a
janela principal posiciona `gallery.grid` e `gallery.filmstrip`. Toda a lógica (construir itens,
filtrar, selecionar, navegar) vive aqui e lê o estado do PhotoStore. Só trabalha com CHAVES:
o `load_folder` recria os dicionários de registro, então nunca guardamos referências a eles.

Sinais (a janela principal conecta):
  keySelected(key)   a seleção mudou (por clique, teclado ou código)
  keyActivated(key)  duplo clique em uma foto
  countsChanged(mostradas, total)
"""
from PySide6.QtCore import QObject, QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QListWidget, QListWidgetItem

from .config import ICON_SIZE
from .gallery import BADGE_ROLE, CELL, DECISION_ROLE, STAMP_ROLE, THUMB_ROLE, PhotoDelegate, ThumbCache, ThumbStripDelegate
from .grouping import assign_groups
from .presentation import FILTERS, decision_color, eye_label, label_for_score, matches_filter

KEY_ROLE = Qt.ItemDataRole.UserRole


def card_badge(rec):
    seq = rec.get("group_id")
    size = rec.get("group_size", 1)
    if seq and size > 1:
        pos = rec.get("group_pos", 1)
        star = " ★" if rec.get("is_best") else ""
        return f"S{seq} · {pos}/{size}{star}"
    return ""


def short_card_text(rec, thresholds):
    low, medium, ear_closed, ear_squint = thresholds
    eyes = eye_label(rec, ear_closed, ear_squint)
    sharp = label_for_score(rec.get("sharpness_score"), low, medium)
    if "fechad" in eyes.lower():
        status_txt = "Olho fechado?"
    elif "semicerr" in eyes.lower():
        status_txt = "Olho semicerrado?"
    else:
        status_txt = f"{sharp} · {rec.get('decision', 'Pendente')}"
    return f"{rec['display_name']}\n{status_txt}"


class GalleryView(QObject):
    keySelected = Signal(str)
    keyActivated = Signal(str)
    countsChanged = Signal(int, int)

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.filter_name = FILTERS[0]
        self.ordered_records = []
        self.items_by_key = {}
        self.filmstrip_items_by_key = {}
        self.current_key = None
        self._syncing = False
        self.thumbs = ThumbCache()
        self.grid = self._make_grid(self.thumbs)
        self.filmstrip = self._make_filmstrip(self.thumbs)
        self.grid.currentItemChanged.connect(self._on_current_changed)
        self.filmstrip.currentItemChanged.connect(self._on_current_changed)
        self.grid.itemDoubleClicked.connect(self._on_double_click)

    # ------------------------------------------------------------ construção
    @staticmethod
    def _make_grid(cache):
        grid = QListWidget()
        grid.setViewMode(QListWidget.ViewMode.IconMode)
        grid.setIconSize(QSize(*ICON_SIZE))
        grid.setResizeMode(QListWidget.ResizeMode.Adjust)
        grid.setMovement(QListWidget.Movement.Static)
        grid.setSpacing(8)
        grid.setWordWrap(True)
        grid.setGridSize(CELL)
        grid.setUniformItemSizes(True)
        grid.setItemDelegate(PhotoDelegate(grid, cache))
        return grid

    @staticmethod
    def _make_filmstrip(cache):
        strip = QListWidget()
        strip.setFixedHeight(112)
        strip.setFlow(QListWidget.Flow.LeftToRight)
        strip.setWrapping(False)
        strip.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        strip.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        strip.setIconSize(QSize(110, 74))
        strip.setSpacing(6)
        strip.setUniformItemSizes(True)
        strip.setItemDelegate(ThumbStripDelegate(strip, cache))
        return strip

    # ------------------------------------------------------------- reconstrução
    def refresh(self):
        """Reconstrói grade e faixa na ordem de captura, com as sequências detectadas."""
        current_key = self.current_key
        records = self.store.records_by_key
        self.ordered_records = assign_groups(list(records.values()))

        self.grid.setUpdatesEnabled(False)
        self.grid.blockSignals(True)
        self.filmstrip.setUpdatesEnabled(False)
        self.filmstrip.blockSignals(True)

        self.grid.clear()
        self.filmstrip.clear()
        self.items_by_key = {}
        self.filmstrip_items_by_key = {}

        for rec in self.ordered_records:
            # Sem decodificar nada aqui: o ícone é lido (e cacheado) pelos delegates só para o que aparece.
            thumb, stamp = rec.get("thumb_path"), self._thumb_stamp(rec)

            grid_item = QListWidgetItem(short_card_text(rec, self.store.thresholds))
            grid_item.setData(KEY_ROLE, rec["key"])
            grid_item.setData(THUMB_ROLE, thumb)
            grid_item.setData(STAMP_ROLE, stamp)
            grid_item.setData(DECISION_ROLE, rec.get("decision", "Pendente"))
            grid_item.setData(BADGE_ROLE, card_badge(rec))
            self.grid.addItem(grid_item)
            self.items_by_key[rec["key"]] = grid_item

            strip_item = QListWidgetItem(rec["display_name"])
            strip_item.setData(KEY_ROLE, rec["key"])
            strip_item.setData(THUMB_ROLE, thumb)
            strip_item.setData(STAMP_ROLE, stamp)
            strip_item.setForeground(QColor(decision_color(rec.get("decision", "Pendente"))))
            self.filmstrip.addItem(strip_item)
            self.filmstrip_items_by_key[rec["key"]] = strip_item

        self.grid.blockSignals(False)
        self.grid.setUpdatesEnabled(True)
        self.filmstrip.blockSignals(False)
        self.filmstrip.setUpdatesEnabled(True)

        self._apply_filter()
        if current_key and current_key in self.items_by_key and not self.items_by_key[current_key].isHidden():
            self.select_key(current_key)
        else:
            vis = self.visible_keys()
            if vis:
                self.select_key(vis[0])

    @staticmethod
    def _thumb_stamp(rec):
        """Muda quando a foto ou a versão da análise muda (a miniatura é regravada no mesmo caminho)."""
        return f"{rec.get('file_size')}|{rec.get('file_mtime')}|{rec.get('analysis_version')}"

    def refresh_item(self, key):
        """Atualiza só o cartão e a miniatura da faixa de UMA foto (após mudar decisão/marca)."""
        rec = self.store.records_by_key.get(key)
        if not rec:
            return
        dec = rec.get("decision", "Pendente")
        grid_item = self.items_by_key.get(key)
        if grid_item:
            grid_item.setText(short_card_text(rec, self.store.thresholds))
            grid_item.setData(DECISION_ROLE, dec)
            grid_item.setData(BADGE_ROLE, card_badge(rec))
        strip_item = self.filmstrip_items_by_key.get(key)
        if strip_item:
            strip_item.setForeground(QColor(decision_color(dec)))

    # ------------------------------------------------------------------ filtro
    def set_filter(self, name):
        self.filter_name = name
        self._apply_filter()

    def _apply_filter(self):
        records = self.store.records_by_key
        shown = 0
        for key, item in self.items_by_key.items():
            ok = matches_filter(records[key], self.filter_name, *self.store.thresholds)
            item.setHidden(not ok)
            s_item = self.filmstrip_items_by_key.get(key)
            if s_item:
                s_item.setHidden(not ok)
            if ok:
                shown += 1
        self.countsChanged.emit(shown, len(records))

    # --------------------------------------------------------------- navegação
    def visible_keys(self):
        return [self.grid.item(i).data(KEY_ROLE) for i in range(self.grid.count())
                if not self.grid.item(i).isHidden()]

    def step_visible(self, delta: int):
        keys = self.visible_keys()
        if not keys:
            return
        if self.current_key not in keys:
            self.select_key(keys[0])
            return
        idx = max(0, min(len(keys) - 1, keys.index(self.current_key) + delta))
        self.select_key(keys[idx])

    def jump_sequence(self, direction: int):
        """Vai para a primeira foto da sequência anterior/seguinte (só entre as fotos visíveis; dá a volta)."""
        keys = self.visible_keys()
        if not keys:
            return
        records = self.store.records_by_key
        cur_rec = records.get(self.current_key or "")
        cur_gid = cur_rec.get("group_id") if cur_rec else None
        seq_starts, seen = [], set()
        for k in keys:
            gid = records[k].get("group_id")
            if gid is not None and gid not in seen:
                seen.add(gid)
                seq_starts.append((gid, k))
        if not seq_starts:
            return
        gids = [gid for gid, _ in seq_starts]
        if cur_gid in gids:
            idx = (gids.index(cur_gid) + direction) % len(seq_starts)
        else:
            idx = 0 if direction > 0 else len(seq_starts) - 1
        self.select_key(seq_starts[idx][1])

    def jump_to_best_in_group(self):
        rec = self.store.records_by_key.get(self.current_key or "")
        if not rec or not rec.get("group_id"):
            return
        gid = rec["group_id"]
        for r in self.ordered_records:
            if r.get("group_id") == gid and r.get("is_best"):
                self.select_key(r["key"])
                return

    def select_key(self, key: str):
        if not key or key not in self.store.records_by_key:
            return
        self._syncing = True
        self.current_key = key
        g_item = self.items_by_key.get(key)
        if g_item and not g_item.isHidden():
            self.grid.setCurrentItem(g_item)
            self.grid.scrollToItem(g_item)
        s_item = self.filmstrip_items_by_key.get(key)
        if s_item and not s_item.isHidden():
            self.filmstrip.setCurrentItem(s_item)
            self.filmstrip.scrollToItem(s_item)
        self._syncing = False
        self.keySelected.emit(key)

    # ------------------------------------------------------------------ eventos
    def _on_current_changed(self, current, _prev):
        if self._syncing or not current:
            return
        self.select_key(current.data(KEY_ROLE))

    def _on_double_click(self, item):
        if item is not None:
            self.keyActivated.emit(item.data(KEY_ROLE))
