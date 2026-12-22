"""0.13.2 — a janela cabe em telas de notebook e NÃO cresce com texto longo (nome de pasta, mensagens).
Antes: a barra superior exigia ~1700 px de largura mínima (e mais ainda com o nome da pasta) e os painéis laterais ~750 px de
altura, então o Qt aumentava a janela além da tela. python -m tests.test_window_fit"""
import os
import sys

from tests._helpers import isolate_appdata

isolate_appdata("curator_fit_")

# No Windows, o modo "offscreen" não usa as fontes do sistema e infla as larguras: medir com o modo gráfico real.
if os.name == "nt":
    os.environ["QT_QPA_PLATFORM"] = "windows"

from PySide6.QtWidgets import QApplication, QScrollArea, QWidget  # noqa: E402

import app.main as m  # noqa: E402

qapp = QApplication(sys.argv)

# 1. regra de tamanho (pura): limita a 96% da área útil e nunca ultrapassa o desejado
assert m.fit_window_size(1920, 1040, 1540, 920) == (1540, 920)             # tela grande: tamanho desejado
assert m.fit_window_size(1366, 728, 1540, 920) == (1311, 698)              # notebook 1366x768
assert m.fit_window_size(1280, 680, 1540, 920) == (1228, 652)              # 1080p com escala de 150%
print("1. tamanho inicial limitado à área útil da tela: OK")

win = m.MainWindow()
win.show()
qapp.processEvents()
base = win.minimumSizeHint()

# 2. o mínimo exigido cabe em telas pequenas (1280x680 de área útil)
def wide_widgets():
    """Só para o erro: quais componentes exigem mais largura (o mais largo primeiro)."""
    found = [(w.minimumSizeHint().width(), type(w).__name__, w.objectName(), str(getattr(w, "text", lambda: "")())[:40])
             for w in win.findChildren(QWidget)]
    rows = "\n".join(str(r) for r in sorted(found, reverse=True)[:6])
    return f"{qapp.platformName()} | fonte {qapp.font().family()} {qapp.font().pointSize()}pt | {base}\n{rows}"


assert base.width() <= 1100 and base.height() <= 600, wide_widgets()
assert win.top.minimumSizeHint().width() <= 900, win.top.minimumSizeHint()
print(f"2. tamanho mínimo da janela {base.width()}x{base.height()} (antes 1715x745): OK")

# 3. texto longo NÃO aumenta a janela, e o texto completo continua disponível
long_path = "D:\\Fotos\\" + "2026-12-20 - Maria Eduarda e Família - Ensaio externo no parque\\" * 5 + "01 RAW"
win.top.folder_label.setText(long_path)
win.status.setText("Erro ao ler " + "arquivo_com_nome_muito_longo_" * 20 + ".ARW")
qapp.processEvents()
assert win.minimumSizeHint() == base, (win.minimumSizeHint(), base)
assert win.top.folder_label.text() == long_path and long_path in win.top.folder_label.toolTip()
assert win.status.text().startswith("Erro ao ler")
shown = win.top.folder_label.__class__.__mro__[1].text(win.top.folder_label)       # texto realmente exibido
assert "…" in shown and len(shown) < len(long_path)
print("3. nome de pasta/mensagem longos são abreviados (dica mostra o completo) e a janela não cresce: OK")

# 4. janela maior que a tela (troca de monitor/escala) volta a caber; janela fora da tela volta para dentro
avail = win.screen().availableGeometry()
win.resize(avail.width() + 700, avail.height() + 700)
win._fit_to_screen()
mw = win.minimumSizeHint()
assert win.height() <= max(int(avail.height() * 0.96), mw.height()), (win.height(), avail.height())
assert win.width() <= max(int(avail.width() * 0.96), mw.width()), (win.width(), avail.width())
win.move(avail.right() + 3000, avail.bottom() + 3000)
win._fit_to_screen()
fr = win.frameGeometry()
assert fr.x() <= avail.right() and fr.y() <= avail.bottom() and fr.x() >= avail.left() - 1, fr
print("4. janela maior que a tela encolhe e janela fora da tela volta para a área visível: OK")

# 5. painéis laterais rolam em vez de impor altura mínima à janela
left_area, details_area = win.main_splitter.widget(0), win.main_splitter.widget(2)
assert isinstance(left_area, QScrollArea) and left_area.widget() is win.left
assert isinstance(details_area, QScrollArea) and details_area.widget() is win.details
assert left_area.minimumSizeHint().height() < 200 and details_area.minimumSizeHint().height() < 200
print("5. painéis esquerdo/direito rolam quando falta altura: OK")

win.close()
print("WINDOW FIT OK")
