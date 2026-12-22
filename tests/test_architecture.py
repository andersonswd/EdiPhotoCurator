"""Etapa 5 — guardas de arquitetura (estáticas, sem Qt): camadas e regras que não devem regredir.
python -m tests.test_architecture"""
import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app"


def imports_of(path):
    """Módulos do pacote `app` importados (nomes simples) + pacotes externos de topo."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    internal, external = set(), set()
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom):
            if n.level:                                         # from . import x  /  from .x import y
                if n.module:
                    internal.add(n.module.split(".")[0])
                else:
                    internal.update(a.name for a in n.names)
            elif n.module:
                external.add(n.module.split(".")[0])
        elif isinstance(n, ast.Import):
            external.update(a.name.split(".")[0] for a in n.names)
    return internal, external


# ---- 1. camadas SEM Qt (estático + em tempo de execução)
NO_QT = ["orchestrator", "headless", "finalize_rules", "ingest_rules", "triage_rules", "timing", "logsetup", "store", "batch_service", "organizer", "xmp_writer",
         "ingest", "scanner", "database", "config", "analysis_runner", "core", "triage", "grouping", "presentation",
         "fsutil", "dbguard", "instance_lock", "startup"]
for name in NO_QT:
    _i, ext = imports_of(APP / f"{name}.py")
    assert "PySide6" not in ext, f"app/{name}.py importa Qt, mas é camada sem interface"
code = "import sys; import " + ", ".join(f"app.{n}" for n in NO_QT) + "; print(any(m.startswith('PySide6') for m in sys.modules))"
out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
assert out.stdout.strip() == "False", out.stdout + out.stderr
print(f"1. {len(NO_QT)} módulos de regra/fluxo não carregam Qt: OK")

# ---- 2. apresentação pura: diálogo/painel não guardam regra de fluxo nem tocam em banco/arquivos
FORBIDDEN = {"organizer", "store", "database", "ingest", "xmp_writer", "batch_service", "orchestrator", "headless",
             "analysis_runner", "analyzer", "scanner", "core", "vlm_client", "triage"}
for name in ("dialogs", "details_panel", "top_bar", "left_panel", "gallery", "sequence_compare", "finalize", "ingest_dialog", "triage_controller"):
    internal, _ext = imports_of(APP / f"{name}.py")
    assert not internal & FORBIDDEN, f"app/{name}.py (apresentação) importa regra de negócio: {sorted(internal & FORBIDDEN)}"
print("2. dialogs/details_panel/painéis só apresentam (sem regra de negócio): OK")

# ---- 3. dívida CONHECIDA: estes diálogos ainda executam o fluxo (worker próprio). A lista só pode ENCOLHER.
DEBT = {}                                   # zerada na Etapa 6b (Ingestão): novas entradas só com justificativa
for name, expected in DEBT.items():
    internal, _ext = imports_of(APP / f"{name}.py")
    found = internal & FORBIDDEN
    assert found == expected, (f"app/{name}.py mudou a dívida de arquitetura: tem {sorted(found)}, esperado {sorted(expected)}. "
                               "Menos é ótimo (atualize DEBT e docs/MAINTENANCE.md); mais é regressão.")
for name in ("main",):                                          # janela: composição + adaptador; fluxo está no orquestrador
    internal, _ext = imports_of(APP / f"{name}.py")
    assert not internal & {"organizer", "xmp_writer", "scanner", "ingest"}, "main.py voltou a decidir/executar fluxo"
print("3. dívida de arquitetura (zerada) não voltou; main.py não executa fluxo: OK")

# ---- 4. nenhuma espera síncrona em slot: .wait() só no encerramento do app
ALLOWED_WAIT = {("main.py", "closeEvent"), ("main.py", "_safe_shutdown"), ("vlm_controller.py", "shutdown"),
                # roda dentro do VlmTriageWorker (fora da interface): espera em passos de 0,1 s para aceitar cancelar
                ("vlm_client.py", "_evaluate_cancellable")}
found = set()
for f in APP.glob("*.py"):
    tree = ast.parse(f.read_text(encoding="utf-8"))
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for n in ast.walk(fn):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "wait":
                    found.add((f.name, fn.name))
assert found <= ALLOWED_WAIT, f".wait() fora do encerramento (use QThread.finished): {sorted(found - ALLOWED_WAIT)}"
print("4. .wait() apenas no encerramento e na thread da IA: OK")

# ---- 5. as saídas do fluxo que carregam dado externo (nomes, erros, caminhos) usam os helpers PlainText;
#         (os QMessageBox de calibração têm só texto fixo/números e podem continuar estáticos)
tree = ast.parse((APP / "main.py").read_text(encoding="utf-8"))
guarded = {"notify", "confirm", "on_analysis_finished", "show_report"}
seen = set()
for fn in ast.walk(tree):
    if isinstance(fn, ast.FunctionDef) and fn.name in guarded:
        seen.add(fn.name)
        names = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
        assert "QMessageBox" not in names, f"MainWindow.{fn.name} deve usar dialogs.show_message/ask_confirm (PlainText)"
assert seen == guarded, seen
print("5. notify/confirm/relatórios passam pelos helpers de mensagem seguros: OK")
print("ARCHITECTURE OK")
