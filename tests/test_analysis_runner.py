"""Etapa 2: executor paralelo puro, falhas de olhos e cache de backends. Sem Qt.
Rode:  python -m tests.test_analysis_runner"""
import json
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_runner_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")

import numpy as np

from app import analysis_runner as ar
from app import config, core, eye_backends
from app.database import Database

ROOT = Path(__file__).parent.parent
IMG = ROOT / "tests" / "data" / "face_test.jpg"


def crash(record):                      # nível de módulo: precisa ser "picklável" pelo ProcessPoolExecutor
    if record["key"] == "boom":
        os._exit(1)
    return {"ok": True}


def threads(n):
    return ThreadPoolExecutor(max_workers=n)


def recs(n, **extra):
    return [{"key": f"k{i}", "display_name": f"IMG{i}", "analysis_path": f"/x/{i}", "file_mtime": 1.0,
             "file_size": 10, **extra} for i in range(n)]


def real_record(key="k1"):
    st = IMG.stat()
    return {"key": key, "stem": "face_test", "display_name": "face_test", "analysis_path": str(IMG),
            "raw_path": None, "jpeg_path": str(IMG), "file_mtime": st.st_mtime, "file_size": st.st_size}


def main():
    # ---- 1. sucesso e falha por foto; o lote continua; progresso e callbacks
    def fn(record):
        if record["key"] == "k2":
            raise RuntimeError("arquivo corrompido")
        return {"sharpness_score": 1.0}

    got, bad, prog, warns = [], [], [], []
    out = ar.AnalysisBatch(recs(5), 2, analyze=fn, executor_factory=threads).run(
        on_result=got.append, on_failure=bad.append, on_progress=lambda *a: prog.append(a), on_warning=warns.append)
    assert (out.total, out.processed, out.succeeded) == (5, 5, 4) and not out.cancelled and not out.fatal_error
    assert [f.key for f in out.failures] == ["k2"] and out.failures[0].stage == "analysis"
    assert "arquivo corrompido" in out.failures[0].error and bad == out.failures
    assert sorted(m["key"] for m in got) == ["k0", "k1", "k3", "k4"] and all("analysis_mode" not in m for m in got)
    assert [p[0] for p in prog] == [1, 2, 3, 4, 5] and all(p[1] == 5 for p in prog)    # progresso inclui as falhas
    assert not warns
    print("1. sucesso/falha por foto, progresso e callbacks: OK")

    # ---- 2. on_result que falha (ex.: banco) vira falha da foto (stage=persist), sem parar o lote
    def sink(m):
        if m["key"] == "k1":
            raise OSError("disco cheio")

    out = ar.AnalysisBatch(recs(3), 2, analyze=lambda r: {}, executor_factory=threads).run(on_result=sink)
    assert out.succeeded == 2 and [(f.key, f.stage) for f in out.failures] == [("k1", "persist")]
    print("2. falha ao persistir vira falha da foto e o lote segue: OK")

    # ---- 3. cancelamento: para de coletar, cancela o que não começou, espera só o que está rodando
    started = []

    def slow(record):
        started.append(record["key"])
        time.sleep(0.15)
        return {}

    batch = ar.AnalysisBatch(recs(12), 1, analyze=slow, executor_factory=threads)
    got = []
    t0 = time.monotonic()
    out = batch.run(on_result=got.append, on_progress=lambda done, *_: batch.cancel() if done == 2 else None)
    assert out.cancelled and batch.cancelled and out.processed == 2 and len(got) == 2, (out, len(got))
    assert len(started) < 12 and time.monotonic() - t0 < 1.5                 # o resto nem começou
    pre = ar.AnalysisBatch(recs(4), 1, analyze=slow, executor_factory=threads)
    pre.cancel()
    n = len(started)
    assert pre.run().cancelled and len(started) == n                        # cancelado antes de começar: nada roda
    assert ar.AnalysisBatch([], 1).run().total == 0
    print("3. cancelamento durante e antes do lote: OK")

    # ---- 4. erro do lote nunca escapa como exceção
    def broken_factory(_n):
        raise OSError("sem memória para criar o pool")

    out = ar.AnalysisBatch(recs(2), 2, executor_factory=broken_factory).run()
    assert "sem memória" in out.fatal_error and out.processed == 0
    print("4. falha fatal vira BatchOutcome.fatal_error: OK")

    # ---- 5. processo que morre: as fotos viram falhas, o lote termina e sinaliza pool_broken
    out = ar.AnalysisBatch([{"key": "boom", "display_name": "boom"}] + recs(3), 2, analyze=crash).run()
    assert out.pool_broken and out.processed == 4 and not out.fatal_error
    assert out.failures and all(f.stage == "analysis" for f in out.failures), out
    print("5. processo morto: lote termina, pool_broken=True, falhas por foto:", len(out.failures), "OK")

    # ---- 6. processos reais com analyze_record: olhos analisados, eyes_stale falso
    got = []
    out = ar.AnalysisBatch([real_record(f"r{i}") for i in range(3)], 2).run(on_result=got.append)
    assert out.succeeded == 3 and not out.failures
    assert all(m["eyes_version"] == 1 and m["eyes_stale"] is False and "eye_error" not in m for m in got)
    print("6. processos reais (analyze_record): OK")

    # ---- 7. mescla: falha só dos olhos (passe de olhos) mantém a leitura anterior e a foto segue defasada
    old = {**real_record(), "face_count": 2, "ear_min": 0.3, "faces_json": "[]", "eyes_version": 0,
           "eye_backend": "blazeface_ear", "analysis_mode": "eyes"}
    m = ar.merge_result(old, {"eye_error": "RuntimeError: modelo"})
    assert m["face_count"] == 2 and m["eyes_version"] == 0 and m["eyes_stale"] is True and "analysis_mode" not in m
    print("7. passe de olhos que falha: leitura anterior e 'defasada' preservadas: OK")

    # ---- 8. mescla: análise COMPLETA sem olhos recupera a leitura anterior do MESMO arquivo
    face = json.dumps([{"box": [0.4, 0.4, 0.6, 0.6], "ear": 0.3, "ear_each": [0.3, 0.3]}])
    rec = real_record()
    prev = {**rec, "face_count": 1, "ear_min": 0.28, "ear_main": 0.28, "eye_sharpness": 50.0, "faces_json": face,
            "eyes_version": 1, "eye_backend": "blazeface_ear"}
    partial = {"sharpness_score": 9.0, "focus_x": 0.5, "focus_y": 0.5, "focus_on_face": None,
               "eyes_version": None, "eye_backend": None, "eye_error": "RuntimeError: x"}
    m = ar.merge_result(rec, partial, lambda k: prev)
    assert m["face_count"] == 1 and m["faces_json"] == face and m["eyes_version"] == 1 and m["eyes_preserved"]
    assert m["focus_on_face"] == 1 and m["eyes_stale"] is False and m["sharpness_score"] == 9.0
    assert m["eye_error"] == "RuntimeError: x"                                  # o erro continua visível
    changed = ar.merge_result(rec, partial, lambda k: {**prev, "file_size": rec["file_size"] + 1})
    assert changed["eyes_version"] is None and changed.get("face_count") is None
    assert changed["eyes_stale"] is True and not changed.get("eyes_preserved")       # outro arquivo: não reaproveita
    noeyes = ar.merge_result(rec, partial, lambda k: {**prev, "eyes_version": None})
    assert noeyes["eyes_stale"] is True and not noeyes.get("eyes_preserved")
    boom = ar.merge_result(rec, partial, lambda k: (_ for _ in ()).throw(RuntimeError("db")))
    assert boom["eyes_stale"] is True                                           # consulta falhou: segue sem preservar
    print("8. análise completa sem olhos: reaproveita leitura anterior só do mesmo arquivo: OK")

    # ---- 9. ponta a ponta com banco: 'Reanalisar tudo' com backend de olhos quebrado NÃO apaga a leitura boa
    db = Database(tmp / "e2e.sqlite3")
    rec = real_record()
    full = core.analyze_one(rec)
    assert full["eyes_version"] == 1
    db.upsert_analysis({**rec, **full}); db.commit()
    good = db.get_many(["k1"])["k1"]
    real = core.get_backend
    core.get_backend = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("modelo indisponível"))
    try:
        warns, got = [], []
        out = ar.AnalysisBatch([dict(rec)], 1, executor_factory=threads,
                               previous_lookup=lambda k: db.get_many([k]).get(k)).run(
            on_result=lambda m: (db.upsert_analysis(m), got.append(m)), on_warning=warns.append)
    finally:
        core.get_backend = real
    db.commit()
    after = db.get_many(["k1"])["k1"]
    for f in ar.EYE_FIELDS + ("focus_on_face",):
        assert after[f] == good[f], f
    assert out.succeeded == 1 and out.eye_errors == 1 and out.eyes_preserved == 1
    assert got[0]["eyes_stale"] is False and "mantida" in warns[0] and "indisponível" in warns[0]
    t = json.loads(after["timings_json"])
    assert "eyes_failed" in t and "eyes" not in t                                # o tempo conta a tentativa real
    print("9. reanálise com backend quebrado preserva a leitura de olhos no banco: OK")
    db.close()

    # ---- 10. core: tempos e contrato
    real = core.get_backend
    try:
        core.get_backend = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x"))
        res = core.analyze_one(real_record())
    finally:
        core.get_backend = real
    t = json.loads(res["timings_json"])
    assert set(t) == {"decode", "sharp", "focus", "thumb", "eyes_failed", "total"}, t
    assert res["eyes_version"] is None and res["eye_backend"] is None and res["analysis_version"] == config.ANALYSIS_VERSION

    # eyes_failed antigo some quando o passe de olhos dá certo; timings_json corrompido não derruba o passe
    ok = core.analyze_eyes_only({**real_record(), "timings_json": json.dumps({"eyes_failed": 5, "total": 100})})
    t = json.loads(ok["timings_json"])
    assert "eyes_failed" not in t and "eyes" in t and t["total"] == 100
    for junk in ("[1, 2]", "42", "{lixo"):
        assert "timings_json" in core.analyze_eyes_only({**real_record(), "timings_json": junk})
    assert core.focus_on_face({"focus_x": 0.5, "focus_y": 0.5, "faces_json": face}) == 1
    assert core.focus_on_face({"focus_x": 0.1, "focus_y": 0.1, "faces_json": face}) == 0
    assert core.focus_on_face({"focus_x": None, "focus_y": 0.1, "faces_json": face}) is None
    assert core.focus_on_face({"focus_x": 0.5, "focus_y": 0.5, "faces_json": "[]"}) is None
    assert core.focus_on_face({"focus_x": 0.5, "focus_y": 0.5, "faces_json": "{lixo"}) is None
    print("10. core: 'eyes_failed' separado de 'eyes', timings corrompidos tolerados, focus_on_face puro: OK")

    # ---- 11. backends: registro lido na hora, instância por assinatura, contrato validado
    from tests import _fake_eyes as fe
    reg = config.EYE_BACKENDS
    reg["fake"] = {"module": "tests._fake_eyes", "class": "FakeA", "version": 1, "ear_closed": 0.1, "ear_squint": 0.2}
    old_name = config.EYE_BACKEND
    try:
        a1 = eye_backends.get_backend("fake")
        assert a1.marker == "A" and eye_backends.get_backend("fake") is a1                 # reaproveita
        reg["fake"]["version"] = 2                                                         # nova versão: recarrega
        a2 = eye_backends.get_backend("fake")
        assert a2 is not a1 and fe.FakeA.closed == 1                                       # a antiga foi fechada
        reg["fake"]["class"] = "FakeB"                                                     # outra classe, mesma versão
        b = eye_backends.get_backend("fake")
        assert b.marker == "B" and fe.FakeA.closed == 2
        reg["fake"]["class"] = "FakeA"
        eye_backends.clear_instances()                                                     # FakeB não tem close()
        assert fe.FakeA.closed == 2 and "fake" not in eye_backends._instances
        eye_backends.get_backend("fake")
        eye_backends.clear_instances()
        assert fe.FakeA.closed == 3 and not eye_backends._instances
        # troca do backend ATUAL em tempo de execução vale para núcleo e carimbo
        config.EYE_BACKEND = "fake"
        assert eye_backends.current_backend_name() == "fake" and eye_backends.backend_version() == 2
        r = real_record()
        res = core.analyze_one(r)
        assert (res["eye_backend"], res["eyes_version"], res["face_count"]) == ("fake", 2, 1), res
        assert eye_backends.eyes_current(res) and not eye_backends.eyes_current({**res, "eyes_version": 1})
        # contrato quebrado vira falha dos olhos, não leitura "válida" vazia
        for cls in ("FakeIncomplete", "FakeNotDict"):
            reg["fake"]["class"] = cls
            res = core.analyze_one(r)
            assert res["eyes_version"] is None and res["eye_error"].startswith("ValueError"), res
        reg["fake"]["class"] = "FakeA"
        # backend ausente: não está "atual" e o erro é claro (sem KeyError escapando do merge)
        config.EYE_BACKEND = "nao_existe"
        assert eye_backends.eyes_current({"eye_backend": "nao_existe", "eyes_version": 1}) is False
        assert "desconhecido" in core.analyze_one(r)["eye_error"]
        m = ar.merge_result(r, {"eye_error": "KeyError"})
        assert m["eyes_stale"] is True
    finally:
        config.EYE_BACKEND = old_name
        del reg["fake"]
        eye_backends.clear_instances()
    assert eye_backends.current_backend_name() == old_name
    enabled = config.EYES_ENABLED
    try:
        config.EYES_ENABLED = False                                                        # também lido na hora
        res = core.analyze_one(real_record())
        assert res["eyes_version"] is None and "eye_error" not in res and eye_backends.eyes_current(res)
    finally:
        config.EYES_ENABLED = enabled
    print("11. backends: instância por assinatura, troca em tempo de execução, contrato e backend ausente: OK")
    # ---- 12. regra não importa Qt (ARQUITETURA.md, regra 1)
    import subprocess
    import sys
    code = ("import sys; import app.analysis_runner, app.core, app.eye_backends; "
            "print(any(m.startswith('PySide6') for m in sys.modules))")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=ROOT,
                       env={**os.environ})
    assert r.stdout.strip() == "False", r.stdout + r.stderr
    print("12. analysis_runner/core/eye_backends não importam Qt: OK")
    print("ANALYSIS RUNNER OK")


if __name__ == "__main__":
    main()
