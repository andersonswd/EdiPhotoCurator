"""Etapa 6a — regras do Finalizar sem Qt (app/finalize_rules.py): avaliar, recusar, perguntar e resumir.
python -m tests.test_finalize_rules"""
import subprocess
import sys
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
from app import finalize_rules as fr  # noqa: E402
from app.finalize_rules import FinalizeOptions, Proposal, evaluate, summarize  # noqa: E402

out = subprocess.run([sys.executable, "-c", "import sys, app.finalize_rules; print(any(m.startswith('PySide6') for m in sys.modules))"],
                     cwd=ROOT, capture_output=True, text=True)
assert out.stdout.strip() == "False", out.stdout + out.stderr


class FakeOrg:
    def __init__(self):
        self.err = None
        self.entries = [1, 2]
        self.bytes_needed = 0
        self.free = 10 * 1024 ** 3
        self.missing = []
        self.executed = []

    def validate_destination(self, dest): return self.err

    def build_plan(self, scanned, dest, mode):
        return {"entries": self.entries, "already": 3, "pending": 4, "bytes_needed": self.bytes_needed,
                "missing": self.missing, "n_files": 7, "n_selected": 2, "n_rejected": 1, "dest_root": dest, "mode": mode}

    def free_space(self, dest):
        if isinstance(self.free, Exception):
            raise self.free
        return self.free

    def execute(self, plan, progress, cancelled, db):
        self.executed.append(plan)
        return {"done": 5, "failed": []}


class FakeXmp:
    def __init__(self, **dry):
        self.dry = {"created": 2, "updated": 1, "skipped_existing": 0, "unsupported": [], "skipped_pending": 4,
                    "jpeg_only": 0, "errors": []}
        self.dry.update(dry)
        self.calls = []

    def export_xmp_batch(self, scanned, dry_run=False, progress_cb=None, cancelled=None, **opts):
        self.calls.append((dry_run, opts))
        return self.dry if dry_run else {**self.dry, "journal": "j.json"}


scanned = [{"decision": "Aprovada", "decision_source": "auto"}, {"decision": "Aprovada", "decision_source": "manual"},
           {"decision": "Rejeitada", "decision_source": "legacy"}, {"decision": "Pendente"}, {}]

# ---- 1. contagens e aviso de decisões não verificadas
assert fr.decision_counts(scanned) == {"Aprovada": 2, "Rejeitada": 1, "Pendente": 2}
w = fr.unverified_text(scanned)
assert w.startswith("Atenção: 1 vieram da auto-triagem") and "1 são de versões antigas" in w and w.endswith(".")
assert fr.unverified_text([{"decision": "Aprovada", "decision_source": "manual"}]) == ""
print("1. contagens e decisões não verificadas: OK")

# ---- 2. mover/copiar: recusas e confirmação
org = FakeOrg()
org.err = "pasta não existe"
p = evaluate(scanned, FinalizeOptions("move", "/x"), org)
assert (p.status, p.level, p.title, p.ready, p.task) == ("invalid_destination", "warning", "Destino inválido", False, None)
assert p.text == "Destino: pasta não existe"
org.err, org.entries = None, []
p = evaluate(scanned, FinalizeOptions("move", "/x"), org)
assert p.status == "nothing" and p.level == "info" and "3 já estão nas pastas certas, 4 pendentes" in p.text
org.entries, org.bytes_needed, org.free = [1], 2 * 1024 ** 3, 1 * 1024 ** 3
p = evaluate(scanned, FinalizeOptions("move", "/x"), org)
assert p.status == "no_space" and p.level == "error" and "Necessário: 2.10 GB" in p.text and "Livre: 1.00 GB" in p.text
org.free = OSError("sem leitura")                                    # não conseguir medir espaço não bloqueia
p = evaluate(scanned, FinalizeOptions("move", "/x"), org)
assert p.ready and p.level == "confirm" and p.kind == "move" and p.dest_root == "/x"
assert "MOVER 7 arquivos (2 fotos aprovadas, 1 reprovadas)?" in p.text and "outro disco: 2.00 GB" in p.text
assert "Atenção:" in p.text and "Pendentes (4) não serão tocadas." in p.text and 'Desfazer última organização' in p.text
org.missing, org.bytes_needed = ["a", "b"], 0
p = evaluate(scanned, FinalizeOptions("copy", "/x"), org)
assert p.text.startswith("COPIAR 7 arquivos") and "2 arquivo(s) não foram encontrados" in p.text and "outro disco" not in p.text
assert org.executed == [] and p.task(None, None, None) == {"done": 5, "failed": []} and len(org.executed) == 1   # só executa a task
print("2. mover/copiar: destino inválido, nada a fazer, sem espaço, confirmação: OK")

# ---- 3. XMP: simulação (nada gravado), recusa e confirmação
x = FakeXmp(created=0, updated=0, skipped_existing=3, unsupported=["a.xmp"])
p = evaluate(scanned, FinalizeOptions("xmp", include_pending=True), xmp_api=x)
assert p.status == "nothing" and "3 já têm nota/etiqueta" in p.text and "1 sidecars em formato" in p.text
assert x.calls == [(True, {"include_pending": True, "overwrite_existing": False})]
x = FakeXmp(jpeg_only=2, errors=["e1"])
p = evaluate(scanned, FinalizeOptions("xmp", overwrite_existing=True), xmp_api=x)
assert p.ready and p.kind == "xmp" and p.title == "Confirmar gravação de .xmp"
assert "Criar 2 e atualizar 1 sidecars" in p.text and "2 fotos só-JPEG" in p.text and "Erros na simulação: 1 (ex.: e1)" in p.text
assert "Atenção:" in p.text and "Remover do catálogo" in p.text
res = p.task(None, None, None)
assert res["xmp"]["journal"] == "j.json" and x.calls[-1] == (False, {"include_pending": False, "overwrite_existing": True})
print("3. XMP: simulação, recusa e confirmação: OK")

# ---- 4. resumo do resultado
assert summarize(None) == fr.Summary(False, "Erro: A tarefa terminou sem devolver resultado. Confira as pastas e o registro.")
assert summarize({"error": "boom"}) == fr.Summary(False, "Erro: boom")
s = summarize({"xmp": {"created": 2, "updated": 1, "skipped_existing": 1, "unsupported": ["u"], "errors": ["e"],
                       "journal": "j"}}, "xmp")
assert s.ok and not s.organized and "2 sidecars criados, 1 atualizados" in s.text and "1 mantidos" in s.text
assert "pulados, NÃO alterados:\nu" in s.text and "1 erro(s):\ne" in s.text and "Desfazer última organização" in s.text
s = summarize({"done": 4, "failed": ["x.jpg: erro"]}, "move", "/dest")
assert s.ok and s.organized and s.open_folder and "4 fotos organizadas" in s.text and "1 falha(s)" in s.text
assert s.text.endswith(os.path.join("/dest", "curadoria_log.txt"))
s = summarize({"done": 0, "failed": []}, "move", "/dest")
assert s.ok and not s.organized and s.open_folder                  # nada movido: não relê a pasta, mas oferece abrir
print("4. resumos: erro, XMP, organizado, nada organizado: OK")
print("FINALIZE RULES OK")
