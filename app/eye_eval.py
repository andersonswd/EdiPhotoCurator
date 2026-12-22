"""
Avaliação dos "backends" de olhos contra as marcações HUMANAS (C = fechados, V = abertos). Sem Qt.

Cada backend é uma função  predict(row, thresholds) -> 'closed' | 'uncertain' | 'open' | 'no_answer'.
Entram na comparação: o EAR gravado (atual), e a IA Local (VLM) somente LIDA do banco: nenhuma foto é
reenviada e nenhuma decisão é alterada.

Limites honestos: só existem rótulos nas fotos que a Edi marcou com C/V, e essa amostra pode ser
enviesada (ela marca o que chama atenção). Poucos exemplos = números instáveis (veja `n`).
"""
from .eye_verdict import relevant_ear


def _ear_from_row(row, relevant):
    if relevant:
        return relevant_ear(row)
    return row.get("ear_min")


def _predict_ear(row, thresholds, relevant=False):
    if not row.get("face_count"):
        return "no_answer"
    ear = _ear_from_row(row, relevant)
    if ear is None:
        return "no_answer"
    _low, _med, closed, squint = thresholds
    if ear <= closed:
        return "closed"
    if ear < squint:
        return "uncertain"
    return "open"


def predict_ear(row, thresholds):
    """EAR gravado (menor EAR de TODOS os rostos) — comportamento da 0.10.8."""
    return _predict_ear(row, thresholds, relevant=False)


def predict_ear_relevant(row, thresholds):
    """EAR só dos rostos relevantes (tamanho/confiança) — veredito da 0.10.9."""
    return _predict_ear(row, thresholds, relevant=True)


def predict_vlm(row, _thresholds=None):
    status = row.get("vlm_eyes")
    return {"closed": "closed", "open": "open"}.get(status, "no_answer")


PREDICTORS = {
    "ear (todos os rostos)": predict_ear,
    "ear (rostos relevantes)": predict_ear_relevant,
    "ia local (vlm)": predict_vlm,
}


def evaluate(rows, predict, thresholds):
    """rows: dicts com eyes_flag ('closed'|'open') + campos do predictor. -> métricas."""
    c = {"closed": {"closed": 0, "uncertain": 0, "open": 0, "no_answer": 0},
         "open": {"closed": 0, "uncertain": 0, "open": 0, "no_answer": 0}}
    for r in rows:
        truth = r.get("eyes_flag")
        if truth in c:
            c[truth][predict(r, thresholds)] += 1
    n_c, n_o = sum(c["closed"].values()), sum(c["open"].values())
    ans_c, ans_o = n_c - c["closed"]["no_answer"], n_o - c["open"]["no_answer"]

    def ratio(a, b):
        return None if not b else a / b

    return {
        "n_closed": n_c, "n_open": n_o, "counts": c,
        # fechadas que o backend afirmou fechadas / que ao menos mandou revisar
        "recall_closed": ratio(c["closed"]["closed"], n_c),
        "recall_review": ratio(c["closed"]["closed"] + c["closed"]["uncertain"], n_c),
        # abertas que seriam reprovadas por engano / que cairiam na fila de revisão
        "false_reject_rate": ratio(c["open"]["closed"], n_o),
        "review_load_open": ratio(c["open"]["uncertain"], n_o),
        # quantas receberam resposta (rosto detectado / VLM conclusiva)
        "coverage": ratio(ans_c + ans_o, n_c + n_o),
    }


def sweep_ear(rows, relevant=True, closed_values=None):
    """Varre o limite 'fechado' do EAR: ajuda a escolher o corte com os SEUS rótulos."""
    values = closed_values or [round(0.06 + 0.01 * i, 2) for i in range(0, 21)]
    out = []
    for v in values:
        th = (0, 0, v, v)       # sem faixa 'incerta': só fechado/aberto
        m = evaluate(rows, predict_ear_relevant if relevant else predict_ear, th)
        out.append((v, m["recall_closed"], m["false_reject_rate"]))
    return out


def fmt_pct(v):
    return "  —  " if v is None else f"{100 * v:4.0f}%"


def format_report(rows, thresholds):
    n_c = sum(1 for r in rows if r.get("eyes_flag") == "closed")
    n_o = sum(1 for r in rows if r.get("eyes_flag") == "open")
    lines = [f"Fotos rotuladas: {n_c} com olhos FECHADOS (C) e {n_o} com olhos ABERTOS (V).",
             f"Limites de EAR usados: fechado ≤ {thresholds[2]:.2f}, semicerrado < {thresholds[3]:.2f}."]
    if n_c < 5 or n_o < 10:
        lines.append("ATENÇÃO: poucos rótulos (ideal: 5+ fechadas e 10+ abertas; melhor ainda 30+/60+). "
                     "Os percentuais abaixo variam muito com cada foto.")
    lines += ["", f"{'backend':26s} {'acha fechada':>12s} {'ou revisa':>10s} {'reprova aberta':>15s} "
                  f"{'abertas p/ revisão':>19s} {'cobertura':>10s}"]
    for name, fn in PREDICTORS.items():
        m = evaluate(rows, fn, thresholds)
        lines.append(f"{name:26s} {fmt_pct(m['recall_closed']):>12s} {fmt_pct(m['recall_review']):>10s} "
                     f"{fmt_pct(m['false_reject_rate']):>15s} {fmt_pct(m['review_load_open']):>19s} "
                     f"{fmt_pct(m['coverage']):>10s}")
    lines += ["", "Leitura: 'acha fechada' alto e 'reprova aberta' baixo = bom. 'cobertura' baixa = o backend",
              "não opinou em muitas fotos (sem rosto / VLM inconclusiva)."]
    return "\n".join(lines)
