"""Tema escuro aplicado ao APLICATIVO inteiro (janelas, pop-ups, diálogos de arquivo, dicas).

Causa do bug da 0.10.2: o estilo da janela principal só definia a COR DO TEXTO (clara); caixas de
mensagem e diálogos mantinham o FUNDO claro padrão do sistema -> texto claro sobre fundo claro.
Aqui definimos a paleta completa (fundo + texto juntos) e um estilo para os diálogos.
"""
from PySide6.QtGui import QColor, QPalette

BG = "#1c2026"
BG_BASE = "#15181e"
BG_ALT = "#222730"
BTN = "#323844"
TEXT = "#f2f4f8"
TEXT_DIM = "#8f98a8"
ACCENT = "#435770"
BORDER = "#4d5666"

DIALOG_QSS = f"""
QDialog, QMessageBox, QInputDialog, QFileDialog {{ background: {BG}; }}
QMessageBox QLabel, QInputDialog QLabel, QDialog QLabel {{ color: {TEXT}; }}
QTextBrowser, QTextEdit, QPlainTextEdit {{
    background: {BG_BASE}; color: {TEXT}; border: 1px solid #343b46; border-radius: 5px;
    selection-background-color: {ACCENT};
}}
QLineEdit, QSpinBox, QComboBox {{
    background: {BTN}; color: {TEXT}; border: 1px solid {BORDER}; border-radius: 5px; padding: 6px;
}}
QPushButton {{
    background: {BTN}; color: {TEXT}; border: 1px solid {BORDER}; border-radius: 5px;
    padding: 7px 14px; min-width: 76px;
}}
QPushButton:hover {{ background: #3c4352; }}
QPushButton:default {{ border: 1px solid #7ca5cc; }}
QPushButton:disabled {{ color: #727a88; background: #292d36; }}
QCheckBox, QRadioButton, QGroupBox {{ color: {TEXT}; }}
QToolTip {{ background: {BTN}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px; }}
QScrollBar:vertical {{ background: {BG_BASE}; width: 12px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #4a5262; border-radius: 5px; min-height: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
"""


def _palette() -> QPalette:
    p = QPalette()
    roles = {
        QPalette.ColorRole.Window: BG, QPalette.ColorRole.WindowText: TEXT,
        QPalette.ColorRole.Base: BG_BASE, QPalette.ColorRole.AlternateBase: BG_ALT,
        QPalette.ColorRole.ToolTipBase: BTN, QPalette.ColorRole.ToolTipText: TEXT,
        QPalette.ColorRole.Text: TEXT, QPalette.ColorRole.Button: BTN,
        QPalette.ColorRole.ButtonText: TEXT, QPalette.ColorRole.BrightText: "#ffffff",
        QPalette.ColorRole.Link: "#7ca5cc", QPalette.ColorRole.Highlight: ACCENT,
        QPalette.ColorRole.HighlightedText: "#ffffff",
        QPalette.ColorRole.PlaceholderText: TEXT_DIM,
    }
    for role, color in roles.items():
        p.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText, QPalette.ColorRole.WindowText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor("#727a88"))
    return p


def apply_dark_theme(app):
    app.setStyle("Fusion")          # mesmo visual em qualquer Windows; respeita a paleta
    app.setPalette(_palette())
    app.setStyleSheet(DIALOG_QSS)


# Estilo da janela principal (cartões, botões, listas, barras). Os diálogos usam DIALOG_QSS.
MAIN_WINDOW_QSS = """
    QMainWindow { background: #1c2026; color: #f2f4f8; }
    QWidget { color: #f2f4f8; font-size: 10pt; }
    QFrame#sidePanel { background: #222730; border: 1px solid #353c48; border-radius: 7px; }
    QPushButton, QComboBox {
        background: #323844; padding: 7px 10px;
        border: 1px solid #4d5666; border-radius: 5px;
    }
    QPushButton:hover { background: #3c4352; }
    QPushButton:checked { background: #4a6b8a; border-color: #7ca5cc; font-weight: bold; }
    QPushButton:disabled { color: #727a88; background: #292d36; }
    QListWidget { background: #15181e; border: 1px solid #343b46; border-radius: 6px; }
    QListWidget::item { background: #242830; border-radius: 5px; }
    QListWidget::item:selected { background: #435770; }
    QProgressBar { border: 1px solid #454d5b; border-radius: 4px; text-align: center; background: #15181e; }
    QProgressBar::chunk { background: #4b9b77; }
"""
