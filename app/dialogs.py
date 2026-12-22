"""Diálogos reutilizáveis (relatórios, limpeza, revisão da auto-triagem). Sem lógica de negócio.

Regras desta camada (verificadas em tests/test_architecture.py e tests/test_plaintext.py):
* só APRESENTA: recebe dados prontos no construtor e devolve a escolha (options(), selected_filter, exec());
  nada de store/banco/organizer/orquestrador aqui — quem decide o fluxo é app/orchestrator.py.
* texto que pode vir de fora (nome de arquivo, EXIF, mensagem de erro, saída da IA) é sempre PlainText:
  `show_message`/`ask_confirm` para QMessageBox, setPlainText nos visualizadores e PlainText nos QLabel.
"""
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QMessageBox, QPushButton, QTextBrowser, QVBoxLayout,
)

_TAG = re.compile(r"<[!/]?[A-Za-z]")


def might_be_rich(text) -> bool:
    """O QMessageBox (formato automático) trataria este texto como HTML? (conservador: qualquer '<' + letra)"""
    return bool(_TAG.search(str(text)))


def show_message(parent, level, title, text):
    """QMessageBox informativo/aviso com texto possivelmente externo. Sem marcação, usa o caminho normal
    (estático); com marcação, abre uma instância forçada a PlainText."""
    text = str(text)
    icons = {"warning": QMessageBox.Icon.Warning, "error": QMessageBox.Icon.Critical}
    statics = {"warning": QMessageBox.warning, "error": QMessageBox.critical}
    if might_be_rich(text):
        box = QMessageBox(icons.get(level, QMessageBox.Icon.Information), title, text,
                          QMessageBox.StandardButton.Ok, parent)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.exec()
        return
    statics.get(level, QMessageBox.information)(parent, title, text)


def ask_confirm(parent, title, text, default_yes=False) -> bool:
    """Pergunta Sim/Não (padrão: Não, ou Sim com default_yes) com texto possivelmente externo, sempre como PlainText."""
    text, yes, no = str(text), QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No
    default = yes if default_yes else no
    if might_be_rich(text):
        box = QMessageBox(QMessageBox.Icon.Question, title, text, yes | no, parent)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setDefaultButton(default)
        return box.exec() == yes
    return QMessageBox.question(parent, title, text, yes | no, default) == yes


class ContentDialog(QDialog):
    """Janela de conteúdo rolável: evita QMessageBox truncar relatórios longos."""
    def __init__(self, title, body, parent=None, buttons=True, min_width=520, min_height=360):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumSize(min_width, min_height)
        layout = QVBoxLayout(self)
        viewer = QTextBrowser(self)
        viewer.setPlainText(body)
        viewer.setOpenExternalLinks(False)
        layout.addWidget(viewer, 1)
        if buttons:
            row = QHBoxLayout()
            row.addStretch(1)
            ok = QPushButton("OK")
            ok.clicked.connect(self.accept)
            row.addWidget(ok)
            layout.addLayout(row)
        self.viewer = viewer


class ClearEvaluationsDialog(QDialog):
    """Escolha explícita do que limpar na pasta atual. Nada vem marcado além das decisões automáticas."""
    def __init__(self, n_auto, n_human, n_eyes, n_vlm, total, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Limpar avaliações da pasta")
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        intro = QLabel(f"Pasta com {total} fotos analisadas. Escolha o que apagar "
                       "(as fotos em si nunca são tocadas):")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.cb_auto = QCheckBox(f"Decisões automáticas da triagem ({n_auto})")
        self.cb_human = QCheckBox(f"Decisões manuais e legadas, SUAS ({n_human})")
        self.cb_eyes = QCheckBox(f"Marcas de olhos (C/V) ({n_eyes})")
        self.cb_vlm = QCheckBox(f"Avaliações da IA Local ({n_vlm}) — NÃO dá para desfazer pelo app")
        self.cb_auto.setChecked(n_auto > 0)
        for cb in (self.cb_auto, self.cb_human, self.cb_eyes, self.cb_vlm):
            layout.addWidget(cb)
        note = QLabel("Antes de limpar, o app salva uma cópia do banco de dados. Decisões e marcas podem "
                      "ser desfeitas em \"Desfazer último lote\".")
        note.setWordWrap(True)
        note.setStyleSheet("color: #aeb7c6;")
        layout.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.ok_btn = buttons.addButton("Limpar selecionados", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        layout.addWidget(buttons)

    def options(self):
        return {"auto": self.cb_auto.isChecked(), "human": self.cb_human.isChecked(),
                "eyes": self.cb_eyes.isChecked(), "vlm": self.cb_vlm.isChecked()}


class TriagePlanDialog(QDialog):
    """Confirmação explícita e legível da auto-triagem, com acesso aos filtros."""
    def __init__(self, total, stats, warn, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Revisar Auto-Triagem")
        self.setMinimumSize(540, 430)
        self.apply_requested = False
        layout = QVBoxLayout(self)
        title = QLabel("Resumo das sugestões automáticas")
        title.setStyleSheet("font-size: 15pt; font-weight: bold;")
        layout.addWidget(title)
        body = QTextBrowser()
        body.setPlainText(
            f"Fotografias analisadas: {total}\n\n"
            f"Sugestões de aprovação: {stats['Aprovada']}\n"
            f"Sugestões de rejeição: {stats['Rejeitada']}\n"
            f"Para revisão humana: {stats['Pendente']}\n\n"
            "As sugestões automáticas não são decisões confirmadas pela Edi. "
            "As decisões manuais existentes serão preservadas. Nada será movido ou apagado.\n"
            + warn
        )
        layout.addWidget(body, 1)
        layout.addWidget(QLabel("Você poderá revisar cada grupo na grade usando os filtros Aprovadas, Rejeitadas e Pendentes."))
        # AcceptRole (não ApplyRole): o QDialogButtonBox só emite `accepted` para AcceptRole/YesRole. Com ApplyRole o
        # clique em "Aplicar sugestões" não fazia NADA (o diálogo ficava aberto) — corrigido na 0.13.1.
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.apply_btn = buttons.addButton("Aplicar sugestões", QDialogButtonBox.ButtonRole.AcceptRole)
        self.apply_btn.setDefault(True)
        buttons.accepted.connect(self._apply)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _apply(self):
        self.apply_requested = True
        self.accept()



class TriageResultDialog(QDialog):
    """Resultado da triagem com atalhos para revisar cada grupo na grade."""
    def __init__(self, body, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Resultado da Auto-Triagem")
        self.setMinimumSize(580, 420)
        self.selected_filter = None
        layout = QVBoxLayout(self)
        viewer = QTextBrowser()
        viewer.setPlainText(body)
        layout.addWidget(viewer, 1)
        layout.addWidget(QLabel("Revisar agora na grade:"))
        row = QHBoxLayout()
        for label, filter_name in (
            ("Ver aprovadas", "Aprovadas"),
            ("Ver rejeitadas", "Rejeitadas"),
            ("Ver pendentes", "Pendentes"),
        ):
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, value=filter_name: self._choose(value))
            row.addWidget(button)
        layout.addLayout(row)
        ok = QPushButton("Fechar")
        ok.clicked.connect(self.accept)
        layout.addWidget(ok)

    def _choose(self, value):
        self.selected_filter = value
        self.accept()
