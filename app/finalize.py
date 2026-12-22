import html
import os

"""Diálogo "Finalizar curadoria": SÓ APRESENTAÇÃO. Coleta as opções, mostra a prévia, pergunta e exibe o andamento e o
resumo. Validar, montar o plano, checar espaço, executar e resumir são regras (app/finalize_rules.py + orquestrador),
acessadas pelo `controller` (o FlowOrchestrator): evaluate_finalize / start_finalize / cancel_organize.
A janela principal chama on_progress() e show_summary() conforme o orquestrador avisa."""
import html
import os

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QProgressBar, QPushButton, QVBoxLayout,
)

from . import finalize_rules as rules
from .config import RAW_FOLDER_NAME, REJECTED_FOLDER, SELECTED_FOLDER
from .dialogs import ask_confirm, show_message
from .presentation import DECISION_COLORS


class FinalizeDialog(QDialog):
    def __init__(self, scanned, plan, parent=None, controller=None):
        """`plan`: FinalizePlan (destino e modo sugeridos); `controller`: quem avalia/executa (o orquestrador)."""
        super().__init__(parent)
        self.controller = controller
        self._running = False
        self.setWindowTitle("Finalizar curadoria")
        self.setMinimumWidth(640)
        self.setStyleSheet("""
            QDialog { background: #202329; }
            QWidget { color: #f2f2f2; font-size: 10pt; }
            QGroupBox { border: 1px solid #515966; border-radius: 6px; margin-top: 10px; padding-top: 8px; }
            QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
            QLineEdit, QComboBox { background: #343a44; padding: 7px; border: 1px solid #515966; border-radius: 5px; }
            QPushButton { background: #343a44; padding: 9px 14px; border: 1px solid #515966; border-radius: 5px; }
            QPushButton:disabled { color: #777; }
            QProgressBar { border: 1px solid #555; border-radius: 4px; text-align: center; }
            QProgressBar::chunk { background: #4b9b77; }
        """)
        self.scanned = scanned
        count = rules.decision_counts(scanned)

        def chip(label, n, decision):
            return (f'<span style="background:{DECISION_COLORS[decision]};color:#1c1f24;'
                    f'padding:3px 9px;border-radius:8px;"><b>{n}</b> {label}</span>')

        summary = QLabel(
            "&nbsp;".join([chip("aprovadas", count["Aprovada"], "Aprovada"),
                           chip("reprovadas", count["Rejeitada"], "Rejeitada"),
                           chip("pendentes", count["Pendente"], "Pendente")]))
        summary.setTextFormat(Qt.TextFormat.RichText)

        box = QGroupBox("Onde organizar")
        self.dest_edit = QLineEdit(plan.default_dest)
        browse = QPushButton("Procurar...")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.dest_edit, 1)
        row.addWidget(browse)
        self.mode_box = QComboBox()
        self.mode_box.addItem("Gravar .XMP para Lightroom (não move arquivos — recomendado)", "xmp")
        self.mode_box.addItem("Mover para pastas Selecionadas / Reprovadas", "move")
        self.mode_box.addItem("Copiar para pastas Selecionadas / Reprovadas", "copy")
        if plan.default_mode:                 # ex.: "move" quando o ensaio acabou de ser ingerido
            idx = self.mode_box.findData(plan.default_mode)
            if idx >= 0:
                self.mode_box.setCurrentIndex(idx)
        self.xmp_pending_box = QCheckBox("Incluir fotos pendentes (grava 2 estrelas + etiqueta amarela)")
        self.xmp_overwrite_box = QCheckBox("Sobrescrever nota/etiqueta que já existam no sidecar (não recomendado)")
        inner = QVBoxLayout(box)
        inner.addLayout(row)
        inner.addWidget(self.mode_box)
        inner.addWidget(self.xmp_pending_box)
        inner.addWidget(self.xmp_overwrite_box)

        self.preview = QLabel()
        self.preview.setWordWrap(True)
        self.preview.setStyleSheet("background:#171a1f;border:1px solid #444;padding:8px;")
        self.dest_edit.textChanged.connect(self._update_preview)
        self.mode_box.currentIndexChanged.connect(self._update_preview)

        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)   # nomes de arquivo/erros: nunca HTML

        self.ok_btn = QPushButton("Confirmar e organizar")
        self.ok_btn.setStyleSheet("QPushButton { background: #3f6b55; font-weight: bold; }"
                                  "QPushButton:disabled { background: #343a44; }")
        self.open_btn = QPushButton("Abrir pasta")
        self.open_btn.setVisible(False)
        self.close_btn = QPushButton("Cancelar")
        self.ok_btn.clicked.connect(self._confirm)
        self.open_btn.clicked.connect(self._open_folder)
        self.close_btn.clicked.connect(self._close_or_cancel)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(self.open_btn)
        buttons.addWidget(self.ok_btn)
        buttons.addWidget(self.close_btn)

        layout = QVBoxLayout(self)
        layout.addWidget(summary)
        layout.addWidget(box)
        layout.addWidget(self.preview)
        layout.addWidget(self.progress)
        layout.addWidget(self.status)
        layout.addLayout(buttons)
        self._update_preview()

    # ----------------------------------------------------------------- ui
    def _browse(self):
        path = QFileDialog.getExistingDirectory(self, "Escolha a pasta do ensaio",
                                                self.dest_edit.text())
        if path:
            self.dest_edit.setText(os.path.normpath(path))

    def _dest(self):
        return self.dest_edit.text().strip().strip('"')

    def _update_preview(self):
        mode_val = self.mode_box.currentData()
        self.dest_edit.setEnabled(mode_val != "xmp")
        self.xmp_pending_box.setVisible(mode_val == "xmp")
        self.xmp_overwrite_box.setVisible(mode_val == "xmp")
        if mode_val == "xmp":
            ap = sum(1 for r in self.scanned if r.get("decision") == "Aprovada")
            rj = sum(1 for r in self.scanned if r.get("decision") == "Rejeitada")
            pd = sum(1 for r in self.scanned if r.get("decision", "Pendente") == "Pendente")
            warn = self._unverified_text()
            self.preview.setText(
                "<b>Gravar sidecars .xmp para o Lightroom Classic</b> (nenhuma foto é movida ou alterada)<br>"
                f"• <b>{ap} aprovadas</b> → bandeira Pick + 4 estrelas + etiqueta verde<br>"
                f"• <b>{rj} reprovadas</b> → bandeira Rejeitada + etiqueta vermelha<br>"
                f"• <b>{pd} pendentes</b> ficam de fora (opção abaixo)<br><br>"
                "<b>Como o Lightroom lê isso:</b> só sidecars de <b>RAW (.ARW)</b> são lidos (fotos só-JPEG são "
                "puladas); as bandeiras Pick/Rejeitada exigem Lightroom Classic 13.2 ou mais novo. "
                "Grave <b>antes</b> de importar a pasta. Para fotos que já estão no catálogo, as mudanças só "
                "aparecem com Metadata &gt; Read Metadata from File, que <b>substitui</b> as edições guardadas só "
                "no catálogo: não use nelas.<br><br>"
                "<b>Segurança:</b> sidecars existentes são copiados antes (dá para desfazer); os que não consigo "
                "ler com certeza são <b>pulados</b>; notas, etiquetas e bandeiras que já existem são mantidas."
                + (f"<br><br><b>{warn}</b>" if warn else "")
                + '<br><br>Ao excluir rejeitadas no Lightroom escolha "Remover do catálogo", '
                  'não "Excluir do disco".'
            )
            return
        root = self._dest()
        base = os.path.join(root, RAW_FOLDER_NAME)
        pend = sum(1 for r in self.scanned if r.get("decision", "Pendente") == "Pendente")
        mode = ("Os arquivos serão MOVIDOS (RAW + JPEG juntos)."
                if mode_val == "move"
                else "Os arquivos serão COPIADOS; os originais continuam onde estão.")
        self.preview.setText(
            f"<b>Pastas que serão criadas/usadas:</b><br>"
            f"&nbsp;&nbsp;{html.escape(os.path.join(base, SELECTED_FOLDER))}<br>"        # caminho digitado: escapado
            f"&nbsp;&nbsp;{html.escape(os.path.join(base, REJECTED_FOLDER))}<br><br>"
            f"{mode}<br>Pendentes ({pend}) ficam onde estão. Nada é sobrescrito.")

    def _unverified_text(self):
        return rules.unverified_text(self.scanned)

    def _options(self):
        return rules.FinalizeOptions(
            mode=self.mode_box.currentData(), dest=self._dest(),
            include_pending=self.xmp_pending_box.isChecked(),
            overwrite_existing=self.xmp_overwrite_box.isChecked())

    def _open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.join(self._dest(), RAW_FOLDER_NAME)))

    def _close_or_cancel(self):
        if self._running:
            self.controller.cancel_organize()
            self.status.setText("Cancelando... (terminando a foto em andamento)")
            self.close_btn.setEnabled(False)
        else:
            self.accept()

    def reject(self):                           # Esc durante a execução pede cancelamento, não fecha às cegas
        if self._running:
            self._close_or_cancel()
        else:
            super().reject()

    # -------------------------------------------------------------- ação
    def _confirm(self):
        proposal = self.controller.evaluate_finalize(self._options())
        if not proposal.ready:                  # recusado: destino inválido, nada a fazer, sem espaço, ocupado
            show_message(self, proposal.level, proposal.title, proposal.text)
            return
        if not ask_confirm(self, proposal.title, proposal.text):
            return
        self._set_running(True)
        if not self.controller.start_finalize(proposal):
            self._set_running(False)
            self.status.setText("Não foi possível iniciar a tarefa.")

    def _set_running(self, running):
        self._running = running
        for w in (self.ok_btn, self.dest_edit, self.mode_box, self.xmp_pending_box, self.xmp_overwrite_box):
            w.setEnabled(not running)
        if running:
            self.close_btn.setText("Cancelar")
            self.progress.setVisible(True)
            self.progress.setValue(0)
        else:
            self._update_preview()              # reabilita conforme o modo escolhido

    # ---- chamados pela janela principal conforme o orquestrador avisa
    def on_progress(self, done, total, name):
        self.progress.setMaximum(total)
        self.progress.setValue(done)
        self.status.setText(f"{done}/{total}: {name}")

    def show_summary(self, summary):
        self._running = False
        self.progress.setVisible(False)
        self.close_btn.setEnabled(True)
        self.close_btn.setText("Fechar")
        self.status.setText(summary.text)
        if summary.open_folder:
            self.open_btn.setVisible(True)
