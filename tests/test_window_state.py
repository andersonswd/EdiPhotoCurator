"""Etapa 3 — estabilidade da janela principal: estado único dos controles, modo de trabalho não intrusivo,
ciclo de vida das threads sem .wait() nos slots e erro visível na recuperação de diários.
python -m tests.test_window_state"""
import os
import sys
import tempfile
import logging
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_state_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np
from PIL import Image
from PySide6.QtCore import QEventLoop, QMimeData, QPoint, QTimer, QUrl, Qt
from PySide6.QtGui import QDragEnterEvent
from PySide6.QtWidgets import QApplication, QMessageBox

import app.main as m
from app import dialogs as dlg_mod
from app import organizer

folder = tmp / "ensaio" / "01 RAW"
folder.mkdir(parents=True)
for i in range(1, 11):
    img = cv2.resize(np.random.default_rng(i).integers(0, 255, (60, 90, 3), dtype=np.uint8), (900, 600),
                     interpolation=cv2.INTER_NEAREST)
    p = folder / f"DSC{i:05d}.JPG"
    Image.fromarray(img).save(p, quality=90)
    os.utime(p, (1_780_000_000 + i * 600, 1_780_000_000 + i * 600))

SHOWN, ASKED = [], []
QMessageBox.question = staticmethod(lambda *a, **k: ASKED.append(a[2]) or QMessageBox.StandardButton.Yes)
QMessageBox.information = staticmethod(lambda *a, **k: SHOWN.append(a[2]) or QMessageBox.StandardButton.Ok)
QMessageBox.warning = staticmethod(lambda *a, **k: SHOWN.append(a[2]) or QMessageBox.StandardButton.Ok)
dlg_mod.ContentDialog.exec = lambda self: SHOWN.append(self.viewer.toPlainText()) or 0

app = QApplication(sys.argv)
m.AnalysisWorker.__init__.__defaults__ = (2,)


def wait(cond, ms=90000):
    loop = QEventLoop(); t = QTimer(); t.setInterval(30)
    t.timeout.connect(lambda: loop.quit() if cond() else None); t.start()
    QTimer.singleShot(ms, loop.quit); loop.exec(); t.stop()


# ---- 0. recuperação de diários: falha NÃO é engolida (log + status + aviso), e a janela sobe normalmente
real_recover = organizer.recover_journals
organizer.recover_journals = lambda **k: (_ for _ in ()).throw(PermissionError("diário bloqueado"))
records = []
handler = logging.Handler(); handler.emit = records.append
logging.getLogger("app").addHandler(handler)           # o log agora nasce no orquestrador (app.orchestrator)
win = m.MainWindow(); win.show(); win.resize(1400, 900)
wait(lambda: any("verificar organizações" in str(s) or "falhou" in str(s) for s in SHOWN), 3000)
organizer.recover_journals = real_recover
assert any("PermissionError" in str(s) and "diário bloqueado" in str(s) for s in SHOWN), SHOWN
assert any(r.levelno >= logging.ERROR and r.exc_info for r in records), "falha não foi registrada no log"
assert "organizações interrompidas" in win.status.text() or "falhou" in win.status.text(), win.status.text()
print("0. _recover_interrupted_runs: falha visível (log + status + aviso): OK")

# ---- 1. estado inicial: nada carregado, tudo parado
t = win.top
assert not win._is_busy() and not win.progress.isVisible()
assert t.ingest_btn.isEnabled() and t.choose_btn.isEnabled()
assert not (t.analyze_btn.isEnabled() or t.auto_triage_btn.isEnabled() or t.vlm_btn.isEnabled()
            or t.finalize_btn.isEnabled())
win.load_folder(str(folder))
assert t.analyze_btn.isEnabled() and t.finalize_btn.isEnabled() and not t.vlm_btn.isEnabled()
print("1. estado inicial e pasta carregada: OK")

# ---- 2. durante a análise: matriz de controles + modo NÃO é forçado
snap = {}
orig_add = win.add_result


def spy_add(result):
    orig_add(result)
    if "mid" not in snap and len(win.store.records_by_key) >= 2:
        snap["mid"] = (t.ingest_btn.isEnabled(), t.choose_btn.isEnabled(), t.analyze_btn.isEnabled(),
                       t.auto_triage_btn.isEnabled(), t.vlm_btn.isEnabled(), t.finalize_btn.isEnabled(),
                       t.cancel_btn.isVisible(), win.progress.isVisible(), win.left.undo_btn.isEnabled())


win.add_result = spy_add
win.start_analysis()
assert win.worker is not None and win._is_busy()
win.set_work_mode(1)                                   # a usuária vai para a lupa durante a análise
wait(lambda: win.worker is None)
assert snap["mid"] == (False, False, False, False, False, False, True, True, False), snap
assert len(win.store.records_by_key) == 10, win.errors
assert win.center_stack.currentIndex() == 1 and t.mode_lupa_btn.isChecked(), "análise forçou o modo"
assert not win._is_busy() and t.ingest_btn.isEnabled() and t.choose_btn.isEnabled()
assert t.auto_triage_btn.isEnabled() and t.vlm_btn.isEnabled() and t.finalize_btn.isEnabled()
assert not t.cancel_btn.isVisible() and not win.progress.isVisible()
assert t.analyze_btn.text() == "Tudo analisado" and not t.analyze_btn.isEnabled()
print("2. análise: controles travados no meio, destravados no fim, modo preservado: OK")

# ---- 3. modo preservado também em add_result incremental e no fim da IA
refreshes = []
real_refresh = win.gallery.refresh
win.gallery.refresh = lambda: (refreshes.append(1), real_refresh())[1]
base = dict(next(iter(win.store.records_by_key.values())))
real_add = win.store.add_analysis
win.store.add_analysis = lambda r: win.store.records_by_key.__setitem__(r["key"], r)   # só para contar
for mode in (1, 2):
    win.set_work_mode(mode)
    refreshes.clear()
    win._refresh_throttle.reset()                        # o redesenho em lote é limitado por intervalo
    for i in range(8):                                  # 10 + 8 registros: cruza o múltiplo de 8 (lote)
        win.add_result({**base, "key": f"extra-{mode}-{i}"})
    assert refreshes, "a atualização em lote deveria ter ocorrido"
    win._on_vlm_started(1)
    win._on_vlm_finished({"status_line": "ok", "report": "R", "cancelled": False})
    assert win.center_stack.currentIndex() == mode and not win._vlm_active, mode
win.store.add_analysis = real_add
win.gallery.refresh = real_refresh
for k in [k for k in win.store.records_by_key if k.startswith("extra-")]:
    del win.store.records_by_key[k]
win.gallery.refresh()
win.set_work_mode(0)
print("3. add_result (lotes) / fim da IA não trocam o modo: OK")

# ---- 4. VLM ativa: bloqueia o resto, mantém "Parar"; análise não destrava a IA nem o contrário
win._on_vlm_started(5)
assert t.vlm_btn.isEnabled() and t.vlm_btn.text() == "Parar VLM" and win.progress.isVisible()
assert not (t.analyze_btn.isEnabled() or t.auto_triage_btn.isEnabled() or t.finalize_btn.isEnabled()
            or t.choose_btn.isEnabled() or t.ingest_btn.isEnabled())
SHOWN.clear(); win.status.setText("-")
win._run_auto_triage()                                  # atalho T com a IA rodando
assert "Espere" in win.status.text()
win.start_analysis(); assert win.worker is None         # e 'Analisar' também é recusado
win.finalize(); win.load_folder(str(folder))            # recusados sem efeito
assert "Espere" in win.status.text()
mime = QMimeData(); mime.setUrls([QUrl.fromLocalFile(str(folder))])
ev = QDragEnterEvent(QPoint(5, 5), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                     Qt.KeyboardModifier.NoModifier)
win.dragEnterEvent(ev); assert not ev.isAccepted(), "arrastar pasta deve ser recusado durante tarefa"
# ações de triagem em lote (painel esquerdo, atalhos) também são recusadas com tarefa ativa: nada pergunta nem muda
def _boom(self):
    raise AssertionError("diálogo de triagem aberto com tarefa ativa")


dlg_mod.TriagePlanDialog.exec = _boom
dlg_mod.ClearEvaluationsDialog.exec = _boom
changed = []
win.triage.stateChanged.connect(lambda: changed.append(1))
ASKED.clear(); SHOWN.clear()
for name, action in (("undo", win.triage.undo), ("reset", win.triage.reset_autos), ("clear", win.triage.clear_evaluations),
                     ("auto", win.triage.run_auto_triage),
                     ("bests", lambda: win.triage.approve_sequence_bests(list(win.store.records_by_key.values())))):
    win.status.setText("-")
    action()
    assert "Espere" in win.status.text(), name
assert not changed and not ASKED and not SHOWN, (changed, ASKED, SHOWN)
win._on_vlm_finished({"status_line": "fim", "report": "R", "cancelled": False})
assert not win._is_busy() and t.vlm_btn.text() == "IA Local (VLM)" and t.auto_triage_btn.isEnabled()
win.triage.undo()                                       # parado: a ação volta a funcionar (aqui: não há lote a desfazer)
assert any("Não há nenhuma operação em lote" in str(s) for s in SHOWN), SHOWN
win.dragEnterEvent(ev); assert ev.isAccepted()
print("4. IA Local: bloqueios coerentes (botões, atalho T, arrastar-e-soltar) e liberação no fim: OK")

# ---- 5. desfazer organização: ciclo por QThread.finished; término sem resultado vira erro visível
class FakeOrgWorker(m.OrganizeWorker):
    def run(self):                                       # termina SEM emitir result_ready
        pass


journal = {"kind": "xmp", "entries": [1], "created": "2026-12-07T10:00:00"}
organizer.latest_journal = lambda: "j.json"
organizer.describe_journal = lambda j: journal
m.OrganizeWorker = FakeOrgWorker
SHOWN.clear()
win.undo_last()
assert win.org_worker is not None and win._is_busy() and not win.left.undo_btn.isEnabled()
assert not t.finalize_btn.isEnabled() and not t.vlm_btn.isEnabled()
wait(lambda: win.org_worker is None)
assert win.org_worker is None and not win._is_busy() and win.left.undo_btn.isEnabled()
assert any("sem devolver resultado" in str(s) for s in SHOWN), SHOWN
print("5. desfazer: travas, QThread.finished e término sem resultado: OK")

# ---- 6. fechar a janela com tudo parado não deixa slots pendentes agindo
win.close()
assert win._closing
print("WINDOW STATE OK")
