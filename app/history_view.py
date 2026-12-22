"""Página "Histórico": os relatórios que antes só apareciam num pop-up (ingestão, triagem, IA Local, finalizar...).

Só leitura: lista à esquerda (mais novos primeiro), relatório completo à direita. Texto sempre PLANO (os relatórios
carregam nomes de arquivo e erros: nunca HTML).
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QGuiApplication
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QListView, QListWidget, QListWidgetItem,
                               QPlainTextEdit, QPushButton, QSplitter, QVBoxLayout, QWidget)

from .history import KINDS, HistoryEntry, HistoryStore, ensaio_of

_LEVEL_COLOR = {"warning": "#e0b050", "error": "#e07070"}
_SCOPE_THIS, _SCOPE_ALL = "Este ensaio", "Todos os ensaios"


class HistoryView(QWidget):
    def __init__(self, history: HistoryStore, parent=None):
        super().__init__(parent)
        self.history = history
        self._folder = ""
        self._entries: list = []

        title = QLabel("Histórico")
        title.setStyleSheet("font-size: 16px; font-weight: bold;")
        hint = QLabel("Os relatórios de cada etapa ficam guardados aqui, mesmo depois de fechar o aviso ou o programa.")
        hint.setStyleSheet("color: #9aa3b0;")
        hint.setWordWrap(True)

        self.scope_box = QComboBox()
        self.scope_box.addItems([_SCOPE_THIS, _SCOPE_ALL])
        self.kind_box = QComboBox()
        self.kind_box.addItem("Todos os tipos", "")
        for key, label in KINDS.items():
            self.kind_box.addItem(label, key)
        self.copy_btn = QPushButton("Copiar relatório")
        self.copy_btn.setEnabled(False)

        bar = QHBoxLayout()
        bar.addWidget(QLabel("Mostrar:"))
        bar.addWidget(self.scope_box)
        bar.addWidget(self.kind_box)
        bar.addStretch(1)
        bar.addWidget(self.copy_btn)

        self.list = QListWidget()
        self.list.setUniformItemSizes(False)
        self.list.setWordWrap(True)
        self.list.setResizeMode(QListView.ResizeMode.Adjust)          # reflui o texto ao redimensionar
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setMinimumWidth(280)
        self.body = QPlainTextEdit()
        self.body.setReadOnly(True)
        self.body.setPlaceholderText("Selecione um item da lista para ver o relatório completo.")
        # A janela principal só estiliza alguns widgets: o texto do relatório precisa de cores próprias (senão fica
        # branco sobre branco), e os itens da lista precisam respirar para as duas linhas serem lidas com conforto.
        self.body.setStyleSheet("QPlainTextEdit { background: #15181e; color: #e6e9ee; border: 1px solid #343b46; "
                                "border-radius: 6px; padding: 10px; font-size: 13px; }")
        self.list.setStyleSheet("QListWidget::item { padding: 9px 10px; margin: 2px 3px; color: #e6e9ee; }")
        self.list.setSpacing(1)
        self.empty = QLabel("")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        self.empty.setStyleSheet("color: #9aa3b0; padding: 24px;")
        self.empty.setTextFormat(Qt.TextFormat.PlainText)

        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(self.list, 1)
        lv.addWidget(self.empty)
        split.addWidget(left)
        split.addWidget(self.body)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([340, 600])

        root = QVBoxLayout(self)
        root.addWidget(title)
        root.addWidget(hint)
        root.addLayout(bar)
        root.addWidget(split, 1)

        self.scope_box.currentIndexChanged.connect(lambda _=0: self.refresh())
        self.kind_box.currentIndexChanged.connect(lambda _=0: self.refresh())
        self.list.currentRowChanged.connect(self._show_row)
        self.copy_btn.clicked.connect(self._copy)
        history.listeners.append(self._on_new_entry)

    # ------------------------------------------------------------------ API para a janela
    def show_folder(self, folder):
        """Chamado ao abrir a página: 'Este ensaio' passa a ser a pasta atual (ou tudo, se não há pasta aberta)."""
        self._folder = ensaio_of(folder)
        self.scope_box.setEnabled(bool(self._folder))
        self.scope_box.blockSignals(True)               # ao abrir a aba: o ensaio atual (ou tudo, sem pasta aberta)
        self.scope_box.setCurrentText(_SCOPE_THIS if self._folder else _SCOPE_ALL)
        self.scope_box.blockSignals(False)
        self.refresh()

    def refresh(self):
        keep = self._current_id()
        this = self.scope_box.currentText() == _SCOPE_THIS and bool(self._folder)
        self._entries = self.history.entries(folder=self._folder if this else None,
                                             kind=self.kind_box.currentData() or None)
        self.list.blockSignals(True)
        self.list.clear()
        for e in self._entries:
            item = QListWidgetItem(self._label(e))
            item.setData(Qt.ItemDataRole.UserRole, e.id)
            item.setToolTip(e.title)
            color = _LEVEL_COLOR.get(e.level)
            if color:
                item.setForeground(QBrush(QColor(color)))
            self.list.addItem(item)
        self.list.blockSignals(False)
        if not self._entries:
            self.body.clear()
            self.copy_btn.setEnabled(False)
            self.empty.setText("Ainda não há relatórios aqui. Eles aparecem depois da ingestão, da análise, da "
                               "Auto-Triagem, da IA Local e do Finalizar." if self.history.count() == 0 else
                               "Nenhum relatório com este filtro. Troque para \"Todos os ensaios\" ou \"Todos os tipos\".")
        self.empty.setVisible(not self._entries)
        self.list.setVisible(bool(self._entries))
        if self._entries:
            row = next((i for i, e in enumerate(self._entries) if e.id == keep), 0)
            self.list.setCurrentRow(row)
            self._show_row(row)

    # ------------------------------------------------------------------ interno
    @staticmethod
    def _label(e: HistoryEntry) -> str:
        mark = {"warning": "⚠ ", "error": "✖ "}.get(e.level, "")
        return f"{e.when_dt:%d/%m %H:%M}  ·  {mark}{e.kind_label}\n{e.summary}"

    def _current_id(self):
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _show_row(self, row: int):
        if 0 <= row < len(self._entries):
            e = self._entries[row]
            where = f"Ensaio: {e.folder}\n" if e.folder else ""
            self.body.setPlainText(f"{e.title}\n{e.when_dt:%d/%m/%Y %H:%M:%S}\n{where}\n{e.text}")
            self.copy_btn.setEnabled(True)
        else:
            self.body.clear()
            self.copy_btn.setEnabled(False)

    def _copy(self):
        QGuiApplication.clipboard().setText(self.body.toPlainText())

    def _on_new_entry(self, _entry):
        if self.isVisible():                           # fechada, atualiza só quando for aberta (show_folder)
            self.refresh()
