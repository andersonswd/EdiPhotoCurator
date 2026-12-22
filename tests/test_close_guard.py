"""0.13.2 — o botão X sempre pergunta Sim/Não; "Sim" faz a saída segura (para as tarefas num ponto seguro, grava o banco,
registra no Histórico); "Não" não muda nada. python -m tests.test_close_guard"""
import os
import sys

from tests._helpers import isolate_appdata

tmp = isolate_appdata("curator_close_")
del os.environ["EDI_CURATOR_NO_EXIT_PROMPT"]            # aqui queremos a pergunta de verdade

from PySide6.QtWidgets import QApplication  # noqa: E402

import app.main as m  # noqa: E402
from app.database import Database  # noqa: E402
from app.orchestrator import FlowState  # noqa: E402

qapp = QApplication(sys.argv)
asked = []
answer = {"v": False}
m.ask_confirm = lambda parent, title, text, default_yes=False: (asked.append((title, text)), answer["v"])[1]

win = m.MainWindow()
win.show()
assert win.windowTitle().endswith("0.13.4")

# 1. ocioso: pergunta; "Não" mantém a janela; "Sim" fecha
answer["v"] = False
assert win.close() is False and win.isVisible() and not win.flow.closing
title, text = asked[-1]
assert title == "Sair do programa?" and "Deseja sair" in text and "decisões já estão salvas" in text
print("1. X com programa ocioso pergunta 'Deseja sair?' e, com 'Não', nada muda: OK")

# 2. durante tarefa de disco: o texto explica o que acontece e "Não" mantém a tarefa
for state, word in ((FlowState.ORGANIZING, "organização"), (FlowState.INGESTING, "ingestão"),
                    (FlowState.UNDOING, "desfazer"), (FlowState.ANALYZING, "análise")):
    asked.clear()
    win.flow._set_state(state)
    answer["v"] = False
    assert win.close() is False and win.isVisible(), state
    assert word in asked[0][1] and "com segurança" in asked[0][1], asked
    assert win.flow.state is state and not win.flow.closing
print("2. durante organização/ingestão/desfazer/análise: explica a saída segura; 'Não' mantém a tarefa: OK")

# 3. "Sim" durante tarefa: encerra em ordem (cancela e ESPERA os workers, grava o banco, registra no Histórico)
order = []


class FakeWorker:
    def __init__(self, name):
        self.name = name

    def cancel(self):
        order.append(f"cancel:{self.name}")

    def wait(self):
        order.append(f"wait:{self.name}")


win.org_worker, win.worker = FakeWorker("org"), FakeWorker("analise")
real_close_db = win.db.close
win.db.close = lambda: (order.append("db.close"), real_close_db())[1]
win.flow._set_state(FlowState.ORGANIZING)
answer["v"] = True
asked.clear()
assert win.close() is True and win.flow.closing and asked
assert order == ["cancel:org", "cancel:analise", "wait:org", "wait:analise", "db.close"], order   # cancela todos ANTES de esperar
assert not QApplication.overrideCursor(), "o cursor de espera deve ser restaurado"
last = win.history.entries()[0]
assert last.kind == "aviso" and "fechado durante uma tarefa" in last.title and "Desfazer última organização" in last.text
print("3. 'Sim': cancela todas as tarefas, espera terminarem, grava o banco e registra no Histórico: OK")

# 4. as decisões estão no disco ao sair (outra conexão enxerga)
win2 = m.MainWindow()
win2.show()
rec = {"key": "k1", "stem": "A", "analysis_path": "/a.jpg", "file_mtime": 1.0, "file_size": 1, "decision": "Pendente",
       "decision_source": "auto", "decision_reason": None}
win2.db.upsert_analysis(rec, commit=True)
win2.db.save_decision("k1", "Aprovada", "manual", None)
answer["v"] = True
assert win2.close()
other = Database(win2.db.path)
assert other.get_many(["k1"])["k1"]["decision"] == "Aprovada"
other.close()
print("4. decisão tomada logo antes de sair está gravada em disco: OK")

# 5. sessão do Windows terminando / já fechando: não pergunta de novo
win3 = m.MainWindow()
win3.show()
asked.clear()
win3.flow.close()                                      # já está fechando
assert win3.close() and not asked
print("5. se já está fechando, não pergunta de novo: OK")
print("CLOSE GUARD OK")
