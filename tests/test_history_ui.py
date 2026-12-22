"""0.12 — página Histórico na janela principal. python -m tests.test_history_ui"""
import sys

from tests._helpers import isolate_appdata

tmp = isolate_appdata("curator_histui_")

from PySide6.QtWidgets import QApplication  # noqa: E402

import app.main as m  # noqa: E402
from app.triage_rules import Outcome  # noqa: E402

qapp = QApplication(sys.argv)
win = m.MainWindow()
win.show()
top, hv = win.top, win.history_view

# 1. página vazia: mensagem amigável, sem lista
top.mode_history_btn.click()
assert win.center_stack.currentIndex() == 3 and top.mode_history_btn.isChecked() and not top.mode_grid_btn.isChecked()
assert hv.list.count() == 0 and hv.empty.isVisibleTo(hv) and "Ainda não há relatórios" in hv.empty.text()
print("1. aba vazia explica o que vai aparecer: OK")

# 2. relatórios registrados aparecem (com a aba aberta, na hora) e o texto completo é mostrado
win.history.record("ingestao", "Ingestão concluída", "Cartão copiado.\nSSD: 120 arquivos\nBackup: 120 arquivos",
                   folder=r"/x/Ensaio A/01 RAW")
win.history.record("triagem", "Auto-Triagem", "42 aprovadas\n18 reprovadas", folder="/x/Ensaio A/01 RAW",
                   summary="42 aprovadas, 18 reprovadas")
win.history.record("ia", "Relatório da IA Local", "Fila: 5", folder="/x/Ensaio B", level="warning")
assert win.center_stack.currentIndex() == 3
hv.scope_box.setCurrentText("Todos os ensaios")
assert hv.list.count() == 3 and "IA Local" in hv.list.item(0).text() and "⚠" in hv.list.item(0).text()
hv.list.setCurrentRow(2)
assert "SSD: 120 arquivos" in hv.body.toPlainText() and "Ingestão concluída" in hv.body.toPlainText()
assert hv.copy_btn.isEnabled()
print("2. relatórios novos aparecem na hora e o texto completo fica disponível: OK")

# 3. filtros: tipo e ensaio
hv.kind_box.setCurrentIndex(hv.kind_box.findData("triagem"))
assert hv.list.count() == 1 and "42 aprovadas, 18 reprovadas" in hv.list.item(0).text()
hv.kind_box.setCurrentIndex(0)
win.store.current_folder = "/x/Ensaio A/01 RAW"
win.set_work_mode(0)
win.set_work_mode(3)                                  # reabrir a aba: "Este ensaio" = pasta atual
assert hv.scope_box.currentText() == "Este ensaio" and hv.list.count() == 2, hv.list.count()
win.store.current_folder = None
win.set_work_mode(0)
win.set_work_mode(3)
assert not hv.scope_box.isEnabled() and hv.list.count() == 3                       # sem pasta aberta: mostra tudo
print("3. filtros por tipo e por ensaio (a aba segue a pasta aberta): OK")

# 4. persistência: uma nova janela (= reabrir o programa) enxerga o que foi guardado
win2 = m.MainWindow()
win2.set_work_mode(3)
assert win2.history_view.list.count() == 3
win2.close()
print("4. relatórios continuam disponíveis ao reabrir o programa: OK")

# 5. atalhos que agem na foto atual ficam desligados na aba (A/R/P/C/V não decidem foto invisível); G/E/H seguem
keys = {s.key().toString(): s.isEnabled() for s in win._photo_shortcuts}
assert keys and not any(keys.values()) and {"A", "R", "P", "C", "V", "T"} <= set(keys), keys
others = {s.key().toString(): s for s in win.findChildren(type(win._photo_shortcuts[0])) if s not in win._photo_shortcuts}
assert {"G", "E", "H"} <= set(others) and all(s.isEnabled() for s in others.values())
others["G"].activated.emit()
assert win.center_stack.currentIndex() == 0 and all(s.isEnabled() for s in win._photo_shortcuts)
others["H"].activated.emit()
assert win.center_stack.currentIndex() == 3 and top.mode_history_btn.isChecked()
win.set_work_mode(1)
assert all(s.isEnabled() for s in win._photo_shortcuts)
print("5. na aba Histórico os atalhos de decidir foto ficam desligados; G/E/H continuam: OK")

# 6. a triagem registra o resultado (o pop-up some, o registro fica)
win.set_work_mode(0)
win.triage._finish(Outcome(True, "Auto-Triagem: 3 aprovadas", result_text="Resultado completo\n3 aprovadas"), "Auto-Triagem")
win.triage._finish(Outcome(False, "Limpeza NÃO realizada: sem backup"), "Limpar avaliações")
tri = [e for e in win.history.entries(kind="triagem")][:2]
assert tri[1].title == "Auto-Triagem" and tri[1].text.startswith("Resultado completo") and tri[1].level == "info"
assert tri[0].title == "Limpar avaliações" and tri[0].level == "warning" and "NÃO realizada" in tri[0].text
print("6. Auto-Triagem e demais lotes ficam registrados no Histórico: OK")

win.close()
print("HISTORY UI OK")
