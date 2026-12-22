"""Executa TODA a suíte (cada módulo em processo próprio, offscreen, com tempo limite) e resume.

    python -m tests.run_all              # tudo
    python -m tests.run_all orchestr     # só os que contêm o texto
    python -m tests.run_all --fast       # pula os mais lentos (análise real em processos)
Código de saída 0 só se tudo passar. Cada teste continua executável sozinho: python -m tests.<nome>.
"""
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SLOW = {"smoke_test", "test_timing", "test_analysis_runner"}
TIMEOUT = 240


def discover():
    names = sorted(p.stem for p in (ROOT / "tests").glob("test_*.py")) + ["smoke_test"]
    return names


def kill_tree(proc):
    """Encerra o teste E os processos que ele criou (um filho órfão mantinha a execução presa)."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    proc.wait()


def run_test(name, env):
    """-> (código de saída | None se estourou o tempo, saída). Usa arquivo, não pipe: um processo neto que
    sobreviva não consegue prender a leitura."""
    with tempfile.TemporaryFile() as out:
        guarded = 'if __name__ == "__main__":' in (ROOT / "tests" / f"{name}.py").read_text(encoding="utf-8")
        target = [f"tests.{name}"] if guarded else ["tests._runner", name]     # ver tests/_runner.py
        proc = subprocess.Popen([sys.executable, "-m", *target], cwd=ROOT, env=env, stdout=out,
                                stderr=subprocess.STDOUT, start_new_session=True)
        try:
            code = proc.wait(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            kill_tree(proc)
            code = None
        out.seek(0)
        return code, out.read().decode("utf-8", errors="replace")


def main(argv):
    fast = "--fast" in argv
    filters = [a for a in argv if not a.startswith("--")]
    names = [n for n in discover() if (not filters or any(f in n for f in filters)) and not (fast and n in SLOW)]
    env = {**os.environ, "QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen"), "PYTHONUTF8": "1"}
    results, t_all = [], time.time()
    for name in names:
        t0 = time.time()
        code, output = run_test(name, env)
        ok = code == 0
        lines = [l for l in output.strip().splitlines() if "propagateSizeHints" not in l]
        tail = [l for l in lines if "OK" in l][-1:] or lines[-1:] or [""]     # prefere a linha final de sucesso
        if code is None:
            tail = ["TEMPO ESGOTADO"]
        extra = "" if ok else "\n    " + "\n    ".join(lines[-8:])
        results.append((name, ok, time.time() - t0, tail[0][:60], extra))
        print(f"{'OK  ' if ok else 'FALHA'} {name:28s} {results[-1][2]:6.1f}s  {tail[0][:60]}{extra}", flush=True)
    bad = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(bad)}/{len(results)} passaram em {time.time() - t_all:.0f}s" + (f"; falharam: {', '.join(r[0] for r in bad)}" if bad else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
