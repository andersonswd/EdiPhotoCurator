"""Etapa 5 — observabilidade (sem Qt): eventos estruturados, decoradores, Throttle e configuração de log.
python -m tests.test_observability"""
import io
import logging
import subprocess
import sys
from pathlib import Path

from tests._helpers import isolate_appdata

tmp = isolate_appdata("curator_obs_")
ROOT = Path(__file__).resolve().parent.parent

from app import logsetup, organizer, timing  # noqa: E402
from app.timing import Stopwatch, Throttle, format_event, log_event, timed, traced  # noqa: E402


def capture(name):
    buf = io.StringIO()
    h = logging.StreamHandler(buf)
    h.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    lg = logging.getLogger(name)
    lg.addHandler(h); lg.setLevel(logging.DEBUG)
    return buf


# ---- 1. formato: chave=valor, aspas só quando preciso, None omitido, uma linha por evento (sem forjar eventos)
line = format_event("a.b", n=3, ok=True, ratio=1.5, name="x y", gone=None, nl="a\nb event=falso", q='diz "oi"')
assert line == 'event=a.b n=3 ok=true ratio=1.5 name="x y" nl="a\\nb event=falso" q="diz \\"oi\\""', line
assert "\n" not in line and line.count("event=") == 2 and 'nl="a\\nb event=falso"' in line   # o 2º 'event=' está DENTRO de aspas
assert format_event("x", v="") == 'event=x v=""' and format_event("x", f=2.0) == "event=x f=2"
print("1. formato do evento, escape e uma linha por evento: OK")

# ---- 2. timed / traced: ok, erro com traceback, extratores que falham não derrubam a função
buf = capture("t.timed")
with timed(logging.getLogger("t.timed"), "demo.run", mode="move") as span:
    span.set(done=5)
out = buf.getvalue().strip()
assert out.startswith("INFO event=demo.run mode=move done=5 status=ok elapsed_ms="), out
try:
    with timed(logging.getLogger("t.timed"), "demo.fail"):
        raise ValueError("boom")
except ValueError:
    pass
assert "ERROR event=demo.fail status=error error=ValueError" in buf.getvalue() and "Traceback" in buf.getvalue()


@traced("demo.sum", args=lambda a, b: {"a": a}, result=lambda r: {"r": r})
def add(a, b):
    return a + b


buf2 = capture(__name__ if __name__ != "__main__" else "__main__")
assert add(2, 3) == 5 and "event=demo.sum a=2 r=5 status=ok" in buf2.getvalue(), buf2.getvalue()


@traced("demo.bad", args=lambda *a: 1 / 0, result=lambda r: r["x"], level=lambda *a: 1 / 0)
def ident(x):
    return x


assert ident(7) == 7 and "event=demo.bad status=ok" in buf2.getvalue()     # extratores quebrados: função intacta


@traced("demo.dry", level=lambda dry_run=False: logging.DEBUG if dry_run else logging.INFO)
def maybe(dry_run=False):
    return 1


buf2.truncate(0); buf2.seek(0)
maybe(dry_run=True); maybe()
assert buf2.getvalue().count("event=demo.dry") == 2 and "DEBUG event=demo.dry" in buf2.getvalue()
print("2. timed/traced: ok, erro com traceback, extratores seguros, nível dinâmico: OK")

# ---- 3. pontos críticos já instrumentados emitem eventos (organizador, XMP, triagem, ingestão)
buf3 = capture("app")
organizer.recover_journals(journal_dir=tmp / "diarios")
from app import xmp_writer  # noqa: E402
xmp_writer.export_xmp_batch([], dry_run=True)       # prévia: DEBUG
xmp_writer.export_xmp_batch([])                      # gravação real (vazia): INFO
logs = buf3.getvalue()
assert "event=organize.recover recovered=0 healed=0 duplicates=0 errors=0 status=ok" in logs, logs
assert logs.count("event=xmp.export") == 2 and "dry_run=true" in logs and "INFO event=xmp.export records=0 dry_run=false" in logs
import inspect  # noqa: E402
from app import batch_service, ingest  # noqa: E402
for fn, ev in ((organizer.execute, "organize.run"), (organizer.undo, "organize.undo"), (ingest.run_ingest, "ingest.run"),
               (xmp_writer.undo_xmp, "xmp.undo"), (batch_service.BatchService.apply, "triage.apply"),
               (batch_service.BatchService.plan_auto_triage, "triage.plan")):
    assert hasattr(fn, "__wrapped__"), f"{ev} sem @traced"
print("3. ingestão, organização, XMP e triagem instrumentados: OK")

# ---- 4. Throttle: respeita o intervalo e se adapta à duração da operação
clock = [0.0]
th = Throttle(min_interval=0.5, load=4.0, clock=lambda: clock[0])
assert th.due() and th.remaining() == 0
th.mark(0.05)                                         # rápida: vale o piso de 0,5 s
assert not th.due() and abs(th.remaining() - 0.5) < 1e-9
clock[0] = 0.49; assert not th.due()
clock[0] = 0.51; assert th.due()
th.mark(0.5)                                          # lenta (0,5 s): intervalo = 4 x 0,5 = 2 s (≤ 25% do tempo)
assert th.interval == 2.0
clock[0] += 1.9; assert not th.due()
clock[0] += 0.2; assert th.due()
th.reset(); assert th.due() and th.interval == 0.5
sw = Stopwatch(clock=lambda: clock[0]); clock[0] += 1.2345; assert sw.elapsed_ms() == 1234.5
print("4. Throttle adaptativo e Stopwatch: OK")

# ---- 5. logsetup: arquivo rotativo, idempotente, tolerante a falha, exceções não tratadas no log
logdir = tmp / "logs-test"
path = logsetup.configure_logging(logdir, level="INFO", console=False)
path2 = logsetup.configure_logging(logdir, level="INFO", console=False)       # 2ª chamada: não duplica handlers
assert path == path2 == logdir / logsetup.LOG_NAME
app_logger = logging.getLogger("app")
assert sum(getattr(h, logsetup._HANDLER_TAG, False) for h in app_logger.handlers) == 1
log_event(logging.getLogger("app.demo"), "demo.hello", n=1)
for h in app_logger.handlers:
    h.flush()
assert "event=demo.hello n=1" in path.read_text(encoding="utf-8")
blocker = tmp / "arquivo-no-lugar-da-pasta"; blocker.write_text("x")
assert logsetup.configure_logging(blocker / "sub", console=False) is None     # sem permissão/pasta: segue sem arquivo
logsetup.configure_logging(logdir, level="INFO", console=False)
print("5. logsetup: rotativo, idempotente, sem exceção se não puder gravar: OK")

# ---- 6. excepthook: grava event=app.uncaught_exception com traceback
logsetup.configure_logging(logdir, level="INFO", console=False)
seen = []
sys.excepthook = lambda *a: seen.append(a)
logsetup.install_excepthook()
try:
    raise KeyError("x")
except KeyError:
    sys.excepthook(*sys.exc_info())
for h in logging.getLogger("app").handlers:
    h.flush()
text = path.read_text(encoding="utf-8")
assert "event=app.uncaught_exception error=KeyError" in text and "Traceback" in text and seen
sys.excepthook = sys.__excepthook__
print("6. exceções não tratadas vão para o log e ao hook anterior: OK")

# ---- 7. nada disso carrega Qt
out = subprocess.run([sys.executable, "-c", "import sys; import app.timing, app.logsetup, app.organizer, app.xmp_writer, "
                      "app.ingest, app.batch_service; print(any(m.startswith('PySide6') for m in sys.modules))"],
                     cwd=ROOT, capture_output=True, text=True)
assert out.stdout.strip() == "False", out.stdout + out.stderr
print("7. observabilidade e pontos críticos continuam sem Qt: OK")
print("OBSERVABILITY OK")
