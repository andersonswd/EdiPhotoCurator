def suggest_thresholds(rows, min_each=10, precision=0.9, min_side=5):
    """
    rows: [(score, 'Aprovada'|'Rejeitada'), ...] vindos das decisoes da Edi.

    low  = maior corte abaixo do qual >= 90% das fotos foram rejeitadas.
    high = menor corte (acima de low) acima do qual >= 90% foram aprovadas.
    Se nao der para achar uma faixa assim, usa o corte de melhor acuracia
    balanceada e abre uma faixa de "revisar" ao redor dele (+-10% se as
    decisoes se separam bem, +-15% se se sobrepoem muito).
    Retorna None se houver poucas decisoes.
    """
    pairs = sorted((float(s), d == "Aprovada") for s, d in rows)
    n_app = sum(1 for _, a in pairs if a)
    n_rej = len(pairs) - n_app
    if n_app < min_each or n_rej < min_each:
        return None

    n = len(pairs)
    pre_rej = [0] * (n + 1)
    for i, (_, app) in enumerate(pairs):
        pre_rej[i + 1] = pre_rej[i] + (0 if app else 1)

    def mid(i):
        return (pairs[i - 1][0] + pairs[i][0]) / 2.0

    cuts = [i for i in range(1, n) if pairs[i - 1][0] != pairs[i][0]]

    def app_above(i):
        return (n - i) - (n_rej - pre_rej[i])

    low = None
    for i in cuts:
        if i >= min_side and pre_rej[i] / i >= precision:
            low = mid(i)

    high = None
    if low is not None:
        for i in cuts:
            if mid(i) >= low and (n - i) >= min_side and app_above(i) / (n - i) >= precision:
                high = mid(i)
                break

    best_t, best_bal = None, -1.0
    for i in cuts:
        bal = (pre_rej[i] / n_rej + app_above(i) / n_app) / 2.0
        if bal > best_bal:
            best_bal, best_t = bal, mid(i)

    if low is not None and high is not None and low < high:
        mode = "separado"
    else:
        mode = "separado" if best_bal >= 0.85 else "sobreposto"
        spread = 0.10 if mode == "separado" else 0.15
        low, high = best_t * (1 - spread), best_t * (1 + spread)
    return {"low": low, "high": high, "mode": mode, "n_approved": n_app,
            "n_rejected": n_rej, "balanced_accuracy": best_bal}


def suggest_ear(rows, min_closed=5, min_open=10):
    """
    rows: [(ear_min, marcada_fechada: bool)]. Positivas = fotos que a Edi marcou
    com "olhos fechados" (tecla C); negativas = fotos que ela APROVOU.
      fechado   = corte de melhor acuracia balanceada (ear < corte -> fechado)
      semicerr. = percentil 10 das aprovadas (ou fechado*1.15, o que for maior)
    """
    closed = sorted(float(e) for e, c in rows if c)
    opened = sorted(float(e) for e, c in rows if not c)
    if len(closed) < min_closed or len(opened) < min_open:
        return None
    values = sorted(set(closed + opened))
    best_t, best_bal = None, -1.0
    for a, b in zip(values, values[1:]):
        t = (a + b) / 2.0
        tpr = sum(1 for e in closed if e < t) / len(closed)
        tnr = sum(1 for e in opened if e >= t) / len(opened)
        if (tpr + tnr) / 2.0 > best_bal:
            best_bal, best_t = (tpr + tnr) / 2.0, t
    if best_t is None:
        return None
    p10 = opened[int(0.10 * (len(opened) - 1))]
    squint = max(p10, best_t * 1.15)
    return {"closed": best_t, "squint": squint, "n_closed": len(closed),
            "n_open": len(opened), "balanced_accuracy": best_bal}
