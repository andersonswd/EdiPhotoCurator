"""Tempos e observabilidade (sem Qt).

1. Relatório de tempos por etapa da análise e da IA Local (`summarize`, `format_report`...).
2. Eventos estruturados de log, um padrão só para todo o pipeline (ingestão, análise, IA Local, triagem,
   organização, XMP): `log_event`, `timed`, `traced`, `Stopwatch`. Formato `event=area.acao chave=valor ...`,
   uma linha por evento, fácil de ler e de filtrar (`findstr event=analysis log.txt`).
3. `Throttle`: limita o ritmo de uma operação cara (ex.: redesenhar a galeria durante a análise).

Convenções: `event` em `area.acao` (minúsculo); `elapsed_ms` sempre em milissegundos; valores curtos e sem dados
sensíveis (contagens, durações, resultados), nunca o conteúdo de fotos/EXIF. Texto livre é citado e escapado,
então um nome de arquivo com quebra de linha não consegue forjar outro evento.
"""
import functools
import json
import logging
import math
import re
import time
from contextlib import contextmanager

STAGES = ("decode", "sharp", "focus", "thumb", "eyes")
LABELS = {"decode": "decodificar imagem", "sharp": "nitidez/exposição", "focus": "ponto de foco (EXIF)",
          "thumb": "miniatura + pHash", "eyes": "olhos (detecção+EAR)", "total": "TOTAL por foto"}


def percentile(values, p):
    vals = sorted(values)
    if not vals:
        return None
    k = (len(vals) - 1) * p / 100.0
    lo, hi = math.floor(k), math.ceil(k)
    return vals[lo] if lo == hi else vals[lo] + (vals[hi] - vals[lo]) * (k - lo)


def summarize(values):
    vals = [float(v) for v in values if v is not None]
    if not vals:
        return None
    return {"n": len(vals), "mean": sum(vals) / len(vals), "p50": percentile(vals, 50),
            "p95": percentile(vals, 95), "max": max(vals)}


def parse_timings(rows):
    """rows: textos JSON de `timings_json` -> {etapa: [ms,...]} (ignora linhas inválidas)."""
    out = {}
    for raw in rows:
        try:
            data = json.loads(raw) if raw else None
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        for k, v in data.items():
            if isinstance(v, (int, float)):
                out.setdefault(k, []).append(float(v))
    return out


def project_seconds(mean_ms, n_photos, workers=1):
    """Estimativa simples: n × tempo médio ÷ processos em paralelo (ignora disco/rede)."""
    return n_photos * (mean_ms / 1000.0) / max(1, workers)


def human(seconds):
    if seconds is None:
        return "—"
    if seconds < 90:
        return f"{seconds:.0f} s"
    if seconds < 5400:
        return f"{seconds / 60:.0f} min"
    return f"{seconds / 3600:.1f} h"


def format_report(stage_ms, vlm_seconds, n_photos, workers):
    lines = []
    if stage_ms.get("total"):
        total = summarize(stage_ms["total"])
        lines.append(f"Análise local — {total['n']} fotos medidas (ms por foto)")
        lines.append(f"{'etapa':24s} {'média':>8s} {'mediana':>8s} {'p95':>8s} {'% do total':>11s}")
        for st in (*STAGES, "total"):
            s = summarize(stage_ms.get(st, []))
            if not s:
                continue
            share = "" if st == "total" else f"{100 * s['mean'] / total['mean']:.0f}%"
            lines.append(f"{LABELS[st]:24s} {s['mean']:8.0f} {s['p50']:8.0f} {s['p95']:8.0f} {share:>11s}")
        est = project_seconds(total["mean"], n_photos, workers)
        lines.append(f"Estimativa para {n_photos} fotos com {workers} processo(s): {human(est)} "
                     "(sem contar disco lento/rede).")
    else:
        lines.append("Sem tempos de análise gravados ainda: analise a pasta (ou use 'Reanalisar tudo') com a 0.10.9.")
    lines.append("")
    v = summarize(vlm_seconds)
    if v:
        lines.append(f"IA Local (VLM) — {v['n']} avaliações: média {v['mean']:.1f} s, mediana {v['p50']:.1f} s, "
                     f"p95 {v['p95']:.1f} s.")
        lines.append(f"Estimativa para {n_photos} fotos (uma por vez): {human(n_photos * v['mean'])}.")
    else:
        lines.append("IA Local: nenhum tempo gravado (execute a IA Local com a 0.10.9 para medir).")
    return "\n".join(lines)


# ------------------------------------------------------------------------------ eventos estruturados
_NEEDS_QUOTES = re.compile(r'[\s"=\\]')


def _fmt_value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return f"{v:.3f}".rstrip("0").rstrip(".") if v == v else "nan"
    text = str(v)
    if not text or _NEEDS_QUOTES.search(text) or any(ord(c) < 32 for c in text):
        return json.dumps(text, ensure_ascii=False)         # escapa \n, \t, aspas: uma linha = um evento
    return text


def format_event(event, **fields):
    """'event=analysis.finished total=300 elapsed_ms=1234' (campos None são omitidos)."""
    parts = [f"event={event}"]
    parts += [f"{k}={_fmt_value(v)}" for k, v in fields.items() if v is not None]
    return " ".join(parts)


def log_event(logger, event, level=logging.INFO, **fields):
    logger.log(level, format_event(event, **fields))


class Stopwatch:
    def __init__(self, clock=time.perf_counter):
        self._clock = clock
        self._t0 = clock()

    def elapsed_ms(self):
        return round((self._clock() - self._t0) * 1000.0, 1)

    def restart(self):
        self._t0 = self._clock()


class Span:
    """Devolvido por `timed()`: acrescente campos conhecidos só no fim com `span.set(...)`."""

    def __init__(self):
        self.fields = {}

    def set(self, **fields):
        self.fields.update(fields)


@contextmanager
def timed(logger, event, level=logging.INFO, **fields):
    """with timed(log, "organize.run", mode=m) as span: ...; span.set(done=n)
    Ao sair: um evento com elapsed_ms (status=ok) ou, se houve exceção, status=error + traceback (e a relança)."""
    sw, span = Stopwatch(), Span()
    try:
        yield span
    except Exception as exc:
        merged = {**fields, **span.fields, "status": "error", "error": type(exc).__name__,
                  "elapsed_ms": sw.elapsed_ms()}
        logger.error(format_event(event, **merged), exc_info=True)
        raise
    log_event(logger, event, level, **{**fields, **span.fields, "status": "ok", "elapsed_ms": sw.elapsed_ms()})


def traced(event, args=None, result=None, level=logging.INFO):
    """Decorador de ponto crítico: mede e registra 1 evento por chamada, sem mudar o comportamento.
    `args(*a, **k)` e `result(retorno)` devolvem dicts de campos; `level` pode ser uma função dos argumentos.
    Falha em qualquer um deles NUNCA derruba a função decorada."""
    def deco(fn):
        logger = logging.getLogger(fn.__module__)

        @functools.wraps(fn)
        def wrapper(*a, **k):
            try:
                pre = (args(*a, **k) if args else {}) or {}
            except Exception:
                pre = {}
            try:
                lvl = level(*a, **k) if callable(level) else level
            except Exception:
                lvl = logging.INFO
            with timed(logger, event, lvl, **pre) as span:
                out = fn(*a, **k)
                try:
                    if result:
                        span.set(**(result(out) or {}))
                except Exception:
                    pass
                return out
        return wrapper
    return deco


class Throttle:
    """Limita a frequência de uma operação cara. `due()` diz se já pode rodar; `mark(duracao)` registra a execução
    e adapta o intervalo: nunca menos de `min_interval` e pelo menos `load` x a duração (assim a operação ocupa
    no máximo ~1/load do tempo da interface, por maior que fique a pasta)."""

    def __init__(self, min_interval=0.5, load=4.0, clock=time.monotonic):
        self.min_interval, self.load, self._clock = min_interval, load, clock
        self._interval = min_interval
        self._last = None

    @property
    def interval(self):
        return self._interval

    def due(self):
        return self._last is None or self._clock() - self._last >= self._interval

    def remaining(self):
        return 0.0 if self._last is None else max(0.0, self._interval - (self._clock() - self._last))

    def mark(self, duration=0.0):
        self._last = self._clock()
        self._interval = max(self.min_interval, self.load * max(0.0, duration))

    def reset(self):
        self._last = None
        self._interval = self.min_interval
