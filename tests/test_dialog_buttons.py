"""0.13.1 — os botões principais dos diálogos de triagem respondem a um CLIQUE REAL (não só a chamar o método).
O bug: 'Aplicar sugestões' usava ApplyRole, que não emite `accepted`: o clique não fazia nada.
python -m tests.test_dialog_buttons"""
import sys

from tests._helpers import isolate_appdata

isolate_appdata("curator_dlg_")

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox  # noqa: E402

from PySide6.QtWidgets import QMessageBox  # noqa: E402

from app.dialogs import ClearEvaluationsDialog, TriagePlanDialog, ask_confirm  # noqa: E402
from app.qtutils import install_qt_translations  # noqa: E402

qapp = QApplication(sys.argv)
assert install_qt_translations(qapp) is not None, "traduções do Qt não encontradas"


def run(dlg, click):
    """Abre o diálogo, clica e devolve o resultado. Rede de segurança: se o clique não fechar, fecha como 'travou'."""
    state = {"stuck": False}
    QTimer.singleShot(100, click)
    QTimer.singleShot(2500, lambda: (state.__setitem__("stuck", True), dlg.reject()))
    code = dlg.exec()
    assert not state["stuck"], "o clique não fechou o diálogo (botão quebrado)"
    return code


stats = {"Aprovada": 3, "Rejeitada": 4, "Pendente": 3}
d = TriagePlanDialog(10, stats, "")
assert d.apply_btn.text() == "Aplicar sugestões" and d.apply_btn.isDefault()
assert run(d, d.apply_btn.click) == QDialog.DialogCode.Accepted and d.apply_requested
print("1. 'Aplicar sugestões' fecha o diálogo e pede a aplicação: OK")

d = TriagePlanDialog(10, stats, "")
cancel = d.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel)
assert run(d, cancel.click) == QDialog.DialogCode.Rejected and not d.apply_requested
print("2. 'Cancelar' fecha sem aplicar: OK")

d = ClearEvaluationsDialog(5, 3, 2, 1, 10)
assert run(d, d.ok_btn.click) == QDialog.DialogCode.Accepted
print("3. 'Limpar selecionados' responde ao clique: OK")

# 4. perguntas Sim/Não em português, padrão "Não" (0.13.2)
def answer_box(which):
    def click():
        box = QApplication.activeModalWidget()
        assert isinstance(box, QMessageBox)
        texts = {b.text().replace("&", "") for b in box.buttons()}
        assert texts == {"Sim", "Não"}, texts
        assert box.defaultButton().text().replace("&", "") == "Não"
        next(b for b in box.buttons() if b.text().replace("&", "") == which).click()
    QTimer.singleShot(100, click)
    QTimer.singleShot(2500, lambda: QApplication.activeModalWidget() and QApplication.activeModalWidget().reject())
    return ask_confirm(None, "Teste", "Posso?")


assert answer_box("Sim") is True and answer_box("Não") is False
print("4. perguntas Sim/Não aparecem em português com padrão 'Não': OK")
print("DIALOG BUTTONS OK")
