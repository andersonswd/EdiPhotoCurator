"""Etapa 6b — regras da Ingestão sem Qt (app/ingest_rules.py): nomes, validação, verificação do plano, resumo.
python -m tests.test_ingest_rules"""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
from app import ingest  # noqa: E402
from app import ingest_rules as ir  # noqa: E402
from app.ingest_rules import IngestForm  # noqa: E402

out = subprocess.run([sys.executable, "-c", "import sys, app.ingest_rules; print(any(m.startswith('PySide6') for m in sys.modules))"],
                     cwd=ROOT, capture_output=True, text=True)
assert out.stdout.strip() == "False", out.stdout + out.stderr


class Api:
    """Delega ao módulo real (nomes, validação, IngestPlan); falseia só o que toca em disco/cartão."""
    def __init__(self):
        self.files = [("a.ARW", 1024 ** 3, 1), ("b.JPG", 1024 ** 3, 2)]
        self.errors, self.warnings = [], []
        self.next, self.planned = (1, False), 0
        self.crash = None
        self.ejected = []

    def __getattr__(self, name):
        return getattr(ingest, name)

    def scan_source(self, source): return self.files
    def suggest_date(self, files): return "2026-12-07"
    def check_plan(self, plan, files): return self.errors, self.warnings
    def next_ensaio(self, project, roots): return self.next
    def planned_ensaios(self, project, root): return self.planned
    def eject(self, drive): self.ejected.append(drive); return True, "ejetado"

    def run_ingest(self, plan, files, progress=None, cancelled=None, on_log=None):
        if self.crash:
            raise self.crash
        on_log("linha"); progress("Copiando", 1, 2, "a.ARW")
        return ingest.IngestResult(ok=True, ssd_ok=True, message="OK", ssd_raw="/raw", ssd_ensaio="/e", seconds=3725)


api = Api()
FORM = dict(card_source="/cartao/DCIM", roots=("/ssd", "/bkp"), novo=True, name="Maria", date="2026-12-07", tipo="Externo")

# ---- 1. nomes (prévia)
proj, ens, n = ir.names(IngestForm(**FORM), api)
assert proj == "2026-12-07 - Maria" and ens == "Ensaio 01 - 2026-12-07 - Externo" and n == 1
assert ir.names(IngestForm(**{**FORM, "name": "  "}), api)[0] == ""                       # incompleto: projeto vazio
api.next = (3, False)
proj, ens, n = ir.names(IngestForm(**{**FORM, "novo": False, "project": "2026-12-07 - Maria",
                                      "known_projects": ("2026-12-07 - Maria",)}), api)
assert (proj, n, ens) == ("2026-12-07 - Maria", 3, "Ensaio 03 - 2026-12-07 - Externo")
assert ir.names(IngestForm(**{**FORM, "novo": False, "project": "outro"}), api)[2] == 1      # fora da lista: número 1
print("1. nomes de projeto e ensaio: OK")

# ---- 2. validação do formulário (cada recusa tem sua mensagem)
def err(**over):
    plan, msg = ir.build_plan(IngestForm(**{**FORM, **over}), api)
    assert plan is None, msg
    return msg

assert err(card_source=None) == "Selecione o cartão (ou escolha uma pasta)."
assert err(roots=("/ssd", "")) == "Destino 2: informe a pasta."
assert err(name="").startswith("Nome do projeto:")
assert err(tipo="a/b").startswith("Tipo do ensaio:")
assert err(novo=False, project="x", known_projects=("y",)) == "Escolha um projeto da lista (digite parte do nome para filtrar)."
api.next = (1, True)
assert "estrutura antiga" in err(novo=False, project="p", known_projects=("p",))
api.next, api.planned = (4, False), 3
plan, warns = ir.build_plan(IngestForm(**{**FORM, "novo": False, "project": "P1".lower(), "known_projects": ("P1",)}), api)
assert plan.project == "P1" and plan.ensaio.startswith("Ensaio 04") and not plan.novo        # case-insensitive, nome canônico
assert warns == ["Este seria o ensaio 4, mas o pacote prevê apenas 3."]
plan, warns = ir.build_plan(IngestForm(**FORM, previstos=2), api)
assert plan.novo and plan.previstos == 2 and plan.project == "2026-12-07 - Maria" and plan.roots == ["/ssd", "/bkp"] and warns == []
print("2. validação do formulário: OK")

# ---- 3. evaluate: invalid | blocked | ready (avisos + resumo) — nunca copia
api.next, api.planned = (1, False), 0
p = ir.evaluate(IngestForm(**{**FORM, "name": ""}), api)
assert p.status == "invalid" and not p.ready and p.text.startswith("Nome do projeto:") and p.plan is None
api.errors = ["destino não existe", "mesmo disco"]
p = ir.evaluate(IngestForm(**FORM), api)
assert p.status == "blocked" and p.text == "Nada foi copiado.\n\ndestino não existe\n\nmesmo disco" and p.card_text == "2 arquivos | 2.00 GB"
api.errors, api.warnings = [], ["backup quase cheio"]
p = ir.evaluate(IngestForm(**FORM), api)
assert p.ready and p.warnings == ("backup quase cheio",) and len(p.files) == 2 and p.plan.project == "2026-12-07 - Maria"
assert "CARTÃO\n  /cartao/DCIM  |  2 arquivos  |  2.00 GB" in p.summary and "Iniciar a cópia?" in p.summary
assert "Ensaio 01 - 2026-12-07 - Externo" in p.summary and "PROJETO\n  2026-12-07 - Maria" in p.summary
assert all(d in p.summary for d in p.plan.raw_dirs()) and len(p.plan.raw_dirs()) == 2          # um destino por linha
ci = ir.card_info("/cartao", api)
assert (ci.count, ci.total_bytes, ci.suggested_date, ci.text) == (2, 2 * 1024 ** 3, "2026-12-07", "2 arquivos | 2.00 GB")
print("3. evaluate: inválido, bloqueado, pronto com avisos: OK")

# ---- 4. execução segura e resumo
events = []
res = ir.run_safely(p.plan, p.files, progress=lambda *a: events.append(a), cancelled=lambda: False,
                    on_log=lambda l: events.append(l), api=api)
assert res.ok and events == ["linha", ("Copiando", 1, 2, "a.ARW")]
api.crash = RuntimeError("disco sumiu")
res = ir.run_safely(p.plan, p.files, api=api)
assert not res.ok and "RuntimeError: disco sumiu" in res.message and "O cartão está intacto. NÃO formate o cartão." in res.message
assert res.ssd_raw == p.plan.raw_dirs()[0] and res.ssd_ensaio == p.plan.ensaio_dirs()[0]
ok = ir.summarize(ingest.IngestResult(ok=True, ssd_ok=True, message="OK", seconds=3725, ssd_raw="/r", ssd_ensaio="/e"), api)
assert ok.level == "info" and ok.title == "Ingestão concluída" and "Duração: 01:02:05" in ok.box_text and ok.ssd_ok and ok.ssd_raw == "/r"
cancelled = ir.summarize(ingest.IngestResult(cancelled=True, message="Cancelada"), api)
assert (cancelled.level, cancelled.title, cancelled.box_text) == ("info", "Ingestão cancelada", "Cancelada")
bad = ir.summarize(ingest.IngestResult(message="falhou"), api)
assert (bad.level, bad.title) == ("error", "Ingestão com problema") and not bad.ok
none = ir.summarize(None, api)
assert none.level == "error" and "sem devolver resultado" in none.message
assert ir.fmt_eta(-5) == "00:00:00" and ir.fmt_eta(3725) == "01:02:05" and ir.fmt_eta(10 ** 9) == "99:59:59"
print("4. run_safely e resumos (concluída, cancelada, erro, sem resultado): OK")

# ---- 5. consultas de apoio
tmp = Path(tempfile.mkdtemp())
(tmp / "2026-01-01 - A").mkdir(); (tmp / "2026-06-01 - B").mkdir(); (tmp / "arquivo.txt").write_text("x")
assert ir.list_projects(tmp) == ["2026-06-01 - B", "2026-01-01 - A"] and ir.list_projects(tmp / "nao") == []
assert ir.eject_card(None, api) == (False, "nenhum cartão detectado.")
assert ir.eject_card(type("C", (), {"drive": "E:"})(), api) == (True, "ejetado") and api.ejected == ["E:"]
print("5. projetos existentes e ejeção: OK")
print("INGEST RULES OK")
