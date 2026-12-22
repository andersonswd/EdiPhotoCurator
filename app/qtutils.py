from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImage, QImageReader, QPixmap
from PySide6.QtWidgets import QLabel, QSizePolicy

from .image_loader import load_pil_image


def install_qt_translations(app, locale="pt_BR"):
    """Traduz os botões padrão do Qt (Sim/Não, Cancelar, Abrir...) usando as traduções que acompanham o PySide6. Sem isso
    as perguntas Sim/Não apareciam como "Yes"/"No". Devolve o tradutor (ou None se o arquivo não existir)."""
    from PySide6.QtCore import QLibraryInfo, QTranslator
    tr = QTranslator(app)
    folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if tr.load(f"qtbase_{locale}", folder) and app.installTranslator(tr):
        return tr
    return None


class ElidedLabel(QLabel):
    """QLabel que NUNCA alarga a janela: o texto longo (caminho de pasta, mensagem de erro) é abreviado com "…" no meio e o
    texto completo fica na dica (tooltip). Um QLabel comum exige largura mínima igual à do texto: foi assim que uma pasta
    de nome longo empurrava a janela para além da tela. `text()` devolve sempre o texto COMPLETO."""

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self._full = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)
        self.setText(text)

    def setText(self, text):
        self._full = str(text)
        self.setToolTip(self._full)
        self._elide()

    def text(self):
        return self._full

    def _elide(self):
        width = max(self.width() - 4, 20)
        QLabel.setText(self, self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideMiddle, width))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def sizeHint(self):
        return QSize(200, super().sizeHint().height())


def pil_to_pixmap(im):
    im = im.convert("RGB")
    w, h = im.size
    data = im.tobytes("raw", "RGB")
    return QPixmap.fromImage(QImage(data, w, h, 3 * w, QImage.Format.Format_RGB888).copy())


def load_preview_pixmap(rec, max_side):
    """Prévia reduzida (decodificação rápida via draft) para o painel lateral."""
    return pil_to_pixmap(load_pil_image(rec["analysis_path"], max_side))


def load_full_pixmap(rec):
    """Foto em resolução total. Retorna (QPixmap, é_prévia_do_RAW)."""
    jpg = rec.get("jpeg_path")
    if jpg and Path(jpg).exists():
        reader = QImageReader(jpg)
        reader.setAutoTransform(True)
        img = reader.read()
        if not img.isNull():
            return QPixmap.fromImage(img), False
    raw = rec.get("raw_path")
    if raw and Path(raw).exists():
        return pil_to_pixmap(load_pil_image(raw)), True
    return QPixmap(), False
