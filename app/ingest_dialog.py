"""Janela "Ingerir cartão": SÓ APRESENTAÇÃO. Coleta o formulário (IngestForm), mostra a prévia, pergunta, exibe o andamento e o
resumo e entrega o ensaio copiado ao curador. As regras (nomes, validação, verificação do plano, resumo) estão em
app/ingest_rules.py e a execução no orquestrador, acessado pelo `controller`: evaluate_ingest / start_ingest /
cancel_ingest / eject_card. A janela principal chama on_progress(), on_log() e show_summary() conforme ele avisa."""
import html
import os
from pathlib import Path

from PySide6.QtCore import QDate, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDateEdit, QDialog, QFileDialog, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QPlainTextEdit, QProgressBar, QPushButton, QRadioButton, QSpinBox, QVBoxLayout, QWidget,
)

import time

from . import ingest_rules as rules
from .config import load_ingest_settings
from .dialogs import ask_confirm, show_message

STYLE = """
    QDialog { background: #202329; }
    QWidget { color: #f2f2f2; font-size: 10pt; }
    QGroupBox { border: 1px solid #515966; border-radius: 6px; margin-top: 10px; padding-top: 8px; }
    QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
    QLineEdit, QComboBox, QDateEdit, QSpinBox, QPlainTextEdit {
        background: #343a44; padding: 6px; border: 1px solid #515966; border-radius: 5px; }
    QPushButton { background: #343a44; padding: 8px 14px; border: 1px solid #515966; border-radius: 5px; }
    QPushButton:disabled { color: #777; }
    QProgressBar { border: 1px solid #555; border-radius: 4px; text-align: center; }
    QProgressBar::chunk { background: #4b9b77; }
"""


class IngestDialog(QDialog):
    # {"raw": pasta 01 RAW no SSD, "ensaio": pasta do ensaio, "analyze": bool, "triage": bool}
    openCuratorRequested = Signal(dict)

    def __init__(self, parent=None, controller=None):
        super().__init__(parent)
        self.controller = controller
        self.setWindowTitle("Ingerir cartão")
        self.setMinimumWidth(680)
        self.setStyleSheet(STYLE)
        self._running = False
        self.result = None                  # IngestSummary da última ingestão
        self.cards = []
        self._card_for_eject = None
        self._stage, self._stage_t0 = "", 0.0
        settings = load_ingest_settings()

        # 1. o que fazer
        g1 = QGroupBox("1. O que você quer fazer?")
        self.rb_new = QRadioButton("Novo projeto (primeiro ensaio)")
        self.rb_exist = QRadioButton("Adicionar um ensaio a um projeto já existente")
        self.rb_new.setChecked(True)
        v = QVBoxLayout(g1)
        v.addWidget(self.rb_new)
        v.addWidget(self.rb_exist)

        # 2. origem
        g2 = QGroupBox("2. Origem (cartão SD)")
        self.card_combo = QComboBox()
        self.refresh_btn = QPushButton("Procurar de novo")
        self.manual_btn = QPushButton("Escolher pasta...")
        row = QHBoxLayout()
        row.addWidget(self.card_combo, 1)
        row.addWidget(self.refresh_btn)
        row.addWidget(self.manual_btn)
        self.card_info = QLabel("")
        self.card_info.setTextFormat(Qt.TextFormat.PlainText)
        self.card_info.setStyleSheet("color:#9aa3af;")
        v = QVBoxLayout(g2)
        v.addLayout(row)
        v.addWidget(self.card_info)

        # 3. projeto e ensaio
        g3 = QGroupBox("3. Projeto e ensaio")
        self.date_label = QLabel("Data do projeto")
        self.date_edit = QDateEdit(QDate.currentDate())
        self.date_edit.setDisplayFormat("yyyy-MM-dd")
        self.date_edit.setCalendarPopup(True)
        self.name_label = QLabel("Nome do projeto / cliente")
        self.name_edit = QLineEdit()
        self.prev_label = QLabel("Ensaios no pacote")
        self.prev_spin = QSpinBox()
        self.prev_spin.setRange(1, 99)
        self.prev_hint = QLabel("1 = único | 2 = interno + externo | 12 = Reborn")
        self.prev_hint.setStyleSheet("color:#9aa3af;")
        self.exist_label = QLabel("Projeto existente")
        self.proj_combo = QComboBox()
        self.proj_combo.setEditable(True)
        self.tipo_edit = QLineEdit()
        self.tipo_edit.setPlaceholderText("opcional (ex.: Externo)")

        def line(*widgets):
            w = QWidget()
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 0, 0, 0)
            for x in widgets:
                h.addWidget(x)
            h.addStretch()
            return w

        grid = QVBoxLayout(g3)
        self.row_date = line(self.date_label, self.date_edit)
        self.row_name = line(self.name_label, self.name_edit)
        self.name_edit.setMinimumWidth(320)
        self.row_prev = line(self.prev_label, self.prev_spin, self.prev_hint)
        self.row_exist = line(self.exist_label, self.proj_combo)
        self.proj_combo.setMinimumWidth(360)
        self.row_tipo = line(QLabel("Tipo do ensaio"), self.tipo_edit)
        self.tipo_edit.setMinimumWidth(300)
        for w in (self.row_date, self.row_name, self.row_prev, self.row_exist, self.row_tipo):
            grid.addWidget(w)

        # 4. destinos
        g4 = QGroupBox("4. Onde salvar (uma pasta em cada disco)")
        self.roots_box = QVBoxLayout(g4)
        self.root_edits = []
        for i, r in enumerate(settings["roots"]):
            self._add_root_row(r, removable=i > 0)
        self.add_backup_btn = QPushButton("+ Adicionar backup")
        self.roots_box.addWidget(self.add_backup_btn, 0, Qt.AlignmentFlag.AlignLeft)

        # 5. depois da cópia
        g5 = QGroupBox("5. Depois da cópia")
        self.analyze_box = QCheckBox("Abrir o ensaio no curador e analisar (nitidez, olhos, sequências)")
        self.triage_box = QCheckBox("Sugerir a Auto-Triagem ao fim da análise (você revisa antes de aplicar)")
        self.analyze_box.setChecked(settings["analyze"])
        self.triage_box.setChecked(settings["triage"])
        v = QVBoxLayout(g5)
        v.addWidget(self.analyze_box)
        v.addWidget(self.triage_box)
        note = QLabel("A curadoria acontece na cópia do SSD. O(s) backup(s) ficam com o ensaio original completo.")
        note.setStyleSheet("color:#9aa3af;")
        v.addWidget(note)

        self.preview = QLabel("")
        self.preview.setWordWrap(True)
        self.preview.setStyleSheet("background:#171a1f;border:1px solid #444;padding:8px;")

        self.stage_label = QLabel("")
        self.stage_label.setTextFormat(Qt.TextFormat.PlainText)     # nomes de arquivo/mensagens: nunca HTML
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumHeight(130)
        for w in (self.stage_label, self.progress, self.log_view):
            w.setVisible(False)

        self.start_btn = QPushButton("Iniciar ingestão")
        self.start_btn.setStyleSheet("QPushButton { background: #3f6b55; font-weight: bold; }"
                                     "QPushButton:disabled { background: #343a44; }")
        self.open_btn = QPushButton("Abrir no curador")
        self.open_btn.setStyleSheet("QPushButton { background: #3b5978; font-weight: bold; }")
        self.folder_btn = QPushButton("Abrir pasta")
        self.eject_btn = QPushButton("Ejetar cartão")
        self.close_btn = QPushButton("Cancelar")
        for b in (self.open_btn, self.folder_btn, self.eject_btn):
            b.setVisible(False)
        buttons = QHBoxLayout()
        buttons.addStretch()
        for b in (self.folder_btn, self.eject_btn, self.open_btn, self.start_btn, self.close_btn):
            buttons.addWidget(b)

        self.form_widgets = (g1, g2, g3, g4, g5)
        layout = QVBoxLayout(self)
        for g in self.form_widgets:
            layout.addWidget(g)
        layout.addWidget(QLabel("<b>Pasta que será criada:</b>"))
        layout.addWidget(self.preview)
        layout.addWidget(self.stage_label)
        layout.addWidget(self.progress)
        layout.addWidget(self.log_view)
        layout.addLayout(buttons)

        self.refresh_btn.clicked.connect(self.refresh_cards)
        self.manual_btn.clicked.connect(self._choose_folder)
        self.add_backup_btn.clicked.connect(lambda: (self._add_root_row("", removable=True), self._update()))
        self.rb_new.toggled.connect(self._mode_changed)
        self.card_combo.currentIndexChanged.connect(self._card_changed)
        for w in (self.date_edit,):
            w.dateChanged.connect(self._update)
        for w in (self.name_edit, self.tipo_edit):
            w.textChanged.connect(self._update)
        self.proj_combo.currentTextChanged.connect(self._update)
        self.start_btn.clicked.connect(self._start)
        self.close_btn.clicked.connect(self._close_or_cancel)
        self.open_btn.clicked.connect(self._open_curator)
        self.folder_btn.clicked.connect(self._open_folder)
        self.eject_btn.clicked.connect(self._eject)

        self.refresh_cards()
        self._mode_changed()

    # ------------------------------------------------------------ destinos
    def _add_root_row(self, text, removable):
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        idx = len(self.root_edits)
        label = QLabel("SSD (recebe do cartão)" if idx == 0 else "Backup")
        label.setMinimumWidth(150)
        edit = QLineEdit(text)
        browse = QPushButton("Procurar...")
        h.addWidget(label)
        h.addWidget(edit, 1)
        h.addWidget(browse)
        if removable:
            rm = QPushButton("−")
            rm.setFixedWidth(34)
            h.addWidget(rm)
            rm.clicked.connect(lambda: self._remove_root_row(row, edit))
        browse.clicked.connect(lambda: self._browse_root(edit))
        edit.textChanged.connect(self._update)
        edit.editingFinished.connect(self._reload_projects)
        self.root_edits.append(edit)
        self.roots_box.insertWidget(self.roots_box.count() - (1 if hasattr(self, "add_backup_btn") else 0), row)

    def _remove_root_row(self, row, edit):
        self.root_edits.remove(edit)
        row.setParent(None)
        row.deleteLater()
        self._update()

    def _browse_root(self, edit):
        path = QFileDialog.getExistingDirectory(self, "Escolha a pasta de destino", edit.text())
        if path:
            edit.setText(os.path.normpath(path))
            self._reload_projects()

    def _roots(self):
        return [e.text().strip().strip('"') for e in self.root_edits]

    def _reload_projects(self):
        keep = self.proj_combo.currentText()
        self.proj_combo.blockSignals(True)
        self.proj_combo.clear()
        roots = self._roots()
        self.proj_combo.addItems(rules.list_projects(roots[0]) if roots else [])
        self.proj_combo.setEditText(keep)
        self.proj_combo.blockSignals(False)
        self._update()

    # ------------------------------------------------------------ cartão
    def refresh_cards(self):
        manual = [c for c in self.cards if not c.drive]
        self.cards = rules.list_cards() + manual
        self.card_combo.blockSignals(True)
        self.card_combo.clear()
        for c in self.cards:
            self.card_combo.addItem(str(c))
        self.card_combo.blockSignals(False)
        if not self.cards:
            self.card_combo.addItem("Nenhum cartão com pasta DCIM detectado — use \"Escolher pasta...\"")
        self._card_changed()

    def _choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Escolha a pasta a copiar (normalmente a DCIM do cartão)")
        if folder:
            self.add_manual_card(folder)

    def add_manual_card(self, folder):
        self.cards.append(rules.manual_card(os.path.normpath(folder)))
        self.card_combo.blockSignals(True)
        self.card_combo.clear()
        for c in self.cards:
            self.card_combo.addItem(str(c))
        self.card_combo.setCurrentIndex(len(self.cards) - 1)
        self.card_combo.blockSignals(False)
        self._card_changed()

    def _current_card(self):
        i = self.card_combo.currentIndex()
        return self.cards[i] if 0 <= i < len(self.cards) else None

    def _card_changed(self):
        card = self._current_card()
        self.card_info.setText("")
        if card:
            info = rules.card_info(card.source)
            self.card_info.setText(info.text)
            if info.suggested_date:
                self.date_edit.setDate(QDate.fromString(info.suggested_date, "yyyy-MM-dd"))
        self._update()

    # ------------------------------------------------------------ formulário
    def _mode_changed(self):
        novo = self.rb_new.isChecked()
        self.date_label.setText("Data do projeto" if novo else "Data deste ensaio")
        self.row_name.setVisible(novo)
        self.row_prev.setVisible(novo)
        self.row_exist.setVisible(not novo)
        if not novo:
            self._reload_projects()
        self._update()

    def _form(self):
        """Retrato do formulário para as regras (dados prontos, sem widgets)."""
        card = self._current_card()
        return rules.IngestForm(
            card_source=card.source if card else None, roots=tuple(self._roots()), novo=self.rb_new.isChecked(),
            name=self.name_edit.text(), project=self.proj_combo.currentText(),
            known_projects=tuple(self.proj_combo.itemText(i) for i in range(self.proj_combo.count())),
            tipo=self.tipo_edit.text(), date=self.date_edit.date().toString("yyyy-MM-dd"),
            previstos=self.prev_spin.value())

    def _update(self, *_):
        project, ensaio, _n = rules.names(self._form())
        self.preview.setText(f"{html.escape(project or '(informe o nome do projeto)')}"
                             f"<br>&nbsp;&nbsp;&nbsp;&nbsp;→&nbsp;&nbsp;{html.escape(ensaio)}")      # nomes digitados: escapados

    # ------------------------------------------------------------ execução
    def _start(self):
        self.card_info.setText("Lendo o cartão e verificando os destinos...")
        proposal = self.controller.evaluate_ingest(self._form())
        if proposal.card_text:
            self.card_info.setText(proposal.card_text)
        if not proposal.ready:                  # formulário inválido, destino bloqueado ou fluxo ocupado
            if not proposal.card_text:
                self._card_changed()            # restaura a linha do cartão
            show_message(self, "warning", "Ingerir cartão", proposal.text)
            return
        for w in proposal.warnings:
            if not ask_confirm(self, "Ingerir cartão", f"{w}\n\nContinuar mesmo assim?"):
                return
        if not ask_confirm(self, "Ingerir cartão", proposal.summary, default_yes=True):
            return
        self._card_for_eject = self._current_card()
        self._set_running(True)
        if not self.controller.start_ingest(proposal, analyze=self.analyze_box.isChecked(),
                                            triage=self.triage_box.isChecked()):
            self._set_running(False)
            self.stage_label.setText("Não foi possível iniciar a ingestão.")

    def _set_running(self, running):
        self._running = running
        if running:
            for g in self.form_widgets:
                g.setEnabled(False)
            self.start_btn.setEnabled(False)
            self.stage_label.setVisible(True)
            self.progress.setVisible(True)
            self.log_view.setVisible(True)
            self.log_view.clear()
            self.progress.setValue(0)
            self.close_btn.setText("Cancelar ingestão")
        else:
            for g in self.form_widgets:
                g.setEnabled(True)
            self.start_btn.setEnabled(True)
            self.close_btn.setText("Fechar")

    # ---- chamados pela janela principal conforme o orquestrador avisa
    def on_progress(self, stage, done, total, name):
        if stage != self._stage:
            self._stage, self._stage_t0 = stage, time.monotonic()
        seg = max(time.monotonic() - self._stage_t0, 0.5)
        speed = done / seg
        eta = rules.fmt_eta((total - done) / speed) if done and speed else "calculando..."
        self.progress.setValue(int(done / max(total, 1) * 1000))
        self.stage_label.setText(f"{stage}: {done / 1024 ** 3:.2f} de {total / 1024 ** 3:.2f} GB  |  "
                                 f"{speed / 1024 ** 2:,.0f} MB/s  |  faltam ~{eta}\n{name}")

    def on_log(self, line):
        self.log_view.appendPlainText(line)

    def show_summary(self, summary):
        self._running = False
        self.result = summary
        self.progress.setValue(1000 if summary.ok else self.progress.value())
        self.stage_label.setText(summary.message)
        self.close_btn.setText("Fechar")
        self.close_btn.setEnabled(True)
        self.start_btn.setVisible(False)
        if summary.ssd_ok:
            self.folder_btn.setVisible(True)
            self.open_btn.setVisible(True)
            self.open_btn.setText("Abrir no curador" if self.analyze_box.isChecked() else "Abrir no curador (sem analisar)")
        if summary.ok:
            card = self._card_for_eject
            self.eject_btn.setVisible(bool(card and card.drive))
        show_message(self, summary.level, summary.title, summary.box_text)

    # ------------------------------------------------------------ botões finais
    def _open_curator(self):
        if not (self.result and self.result.ssd_ok):
            return
        self.openCuratorRequested.emit({
            "raw": self.result.ssd_raw, "ensaio": self.result.ssd_ensaio,
            "analyze": self.analyze_box.isChecked(),
            "triage": self.analyze_box.isChecked() and self.triage_box.isChecked(),
        })
        self.accept()

    def _open_folder(self):
        if self.result:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.result.ssd_ensaio))

    def _eject(self):
        card = self._card_for_eject
        ok, msg = self.controller.eject_card(card)
        show_message(self, "info", "Ejetar cartão", msg)
        if ok:
            self.eject_btn.setVisible(False)

    def _close_or_cancel(self):
        if self._running:
            if ask_confirm(self, "Cancelar ingestão",
                           "Cancelar a ingestão agora? Nada será apagado; ficam arquivos parciais "
                           "na pasta do ensaio."):
                self.controller.cancel_ingest()
                self.close_btn.setEnabled(False)
            return
        self.reject()

    def reject(self):
        if self._running:                     # Esc / fechar a janela durante a cópia não interrompe nada
            self._close_or_cancel()
            return
        super().reject()
