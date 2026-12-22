"""Utilidades compartilhadas pelos testes NOVOS (os antigos ainda têm cópias locais de `wait`; migre aos poucos).

    from tests._helpers import isolate_appdata, wait_until      # isolate_appdata() ANTES de importar `app`
"""
import os
import tempfile
from pathlib import Path


def isolate_appdata(prefix="curator_test_") -> Path:
    """Aponta LOCALAPPDATA para uma pasta temporária (banco, cache, logs, diários): o teste nunca toca nos dados reais.
    Precisa rodar antes de qualquer `import app...` (app.config lê a variável na importação)."""
    tmp = Path(tempfile.mkdtemp(prefix=prefix))
    os.environ["LOCALAPPDATA"] = str(tmp / "appdata")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    # Testes fecham janelas por código: sem isto, a pergunta "Deseja sair?" (0.13.2) travaria o teste esperando um clique.
    os.environ["EDI_CURATOR_NO_EXIT_PROMPT"] = "1"
    return tmp


def wait_until(cond, ms=90000, step=30):
    """Roda o laço de eventos do Qt até `cond()` ser verdadeira (ou estourar `ms`). Devolve o valor final de cond()."""
    from PySide6.QtCore import QEventLoop, QTimer
    loop, timer = QEventLoop(), QTimer()
    timer.setInterval(step)
    timer.timeout.connect(lambda: loop.quit() if cond() else None)
    timer.start()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()
    timer.stop()
    return bool(cond())


# Textos que quebrariam uma interface que interpretasse HTML/linhas (nomes de arquivo, EXIF, mensagens de erro).
HOSTILE_TEXTS = ["<b>boom</b>", "x<img src=y>", "a&amp;b", "<script>alert(1)</script>", "linha1\nlinha2 event=forjado"]
