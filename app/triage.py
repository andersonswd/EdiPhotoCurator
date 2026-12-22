"""Motor de Triagem Automática em lote: evita descartar fotos boas e isola apenas dúvidas reais."""
from .eye_verdict import eye_verdict, relevant_ear
from .grouping import assign_groups


def is_manual(rec) -> bool:
    """Decisão da usuária (ou de versão antiga, sem origem registrada): nunca é sobrescrita."""
    return rec.get("decision") in ("Aprovada", "Rejeitada") and rec.get("decision_source") != "auto"


def _photo_quality_score(rec, low_sharp: float) -> float:
    """Pontuação composta de qualidade técnica para ranquear membros de uma rajada."""
    score = float(rec.get("sharpness_score") or 0.0)
    eye_s = rec.get("eye_sharpness")
    if eye_s is not None:
        score = 0.55 * score + 0.45 * float(eye_s)
    f_s = rec.get("focus_sharpness")
    if f_s is not None and f_s > 0:
        score = 0.70 * score + 0.30 * float(f_s)

    if rec.get("eyes_flag") == "closed":
        score *= 0.25
    elif rec.get("eyes_flag") == "open":
        score *= 1.15
    elif rec.get("face_count") and relevant_ear(rec) is not None:
        ear = float(relevant_ear(rec))
        if ear < 0.08:
            score *= 0.35
        elif ear < 0.14:
            score *= 0.85

    if rec.get("focus_on_face") == 1:
        score *= 1.08

    if (rec.get("sharpness_score") or 0.0) < (low_sharp * 0.4):
        score *= 0.50
    return score


def evaluate_triage_plan(records, thresholds, preserve_manual=True):
    """
    Calcula decisões sugeridas para todo o ensaio sem gravar ainda:
      - 'Aprovada'  -> campeãs de sequência ou fotos avulsas tecnicamente sólidas
      - 'Rejeitada' -> apenas defeitos muito evidentes ou clones claramente inferiores de sequência
      - 'Pendente'  -> fila de revisão humana / IA Local (dúvidas de olhos, nitidez ou expressão)
    """
    low, medium, ear_closed, ear_squint = thresholds
    ordered = assign_groups(list(records))

    by_group = {}
    singles = []
    for r in ordered:
        gid = r.get("group_id")
        if gid is None:
            singles.append(r)
        else:
            by_group.setdefault(gid, []).append(r)

    plan = {}

    def classify_single(r):
        if r.get("sharpness_score") is None:
            return "Pendente", "Ainda não analisada"

        sharp = float(r.get("sharpness_score") or 0.0)
        fsharp = r.get("focus_sharpness")
        faces = r.get("face_count") or 0
        ear = eye_verdict(r, ear_closed, ear_squint)["ear"]   # só rostos relevantes (não o menor de TODOS)
        eflag = r.get("eyes_flag")

        if eflag == "closed":
            return "Rejeitada", "Olho fechado (marcado)"
        if faces > 0 and eflag != "open" and ear is not None and ear < (ear_closed * 0.65):
            return "Rejeitada", f"Olho fechado (EAR {ear:.2f})"
        if sharp < (low * 0.45) and (fsharp is None or fsharp < (low * 0.5)):
            return "Rejeitada", f"Muito sem nitidez ({sharp:.1f})"

        if faces > 0 and eflag != "open" and ear is not None and ear < ear_squint:
            return "Pendente", f"Revisar olhos (EAR {ear:.2f})"
        if sharp < low:
            return "Pendente", f"Revisar nitidez ({sharp:.1f})"
        if faces == 0 and sharp < medium:
            return "Pendente", "Sem rosto: revisar cena/nitidez"

        if faces > 0:
            return "Aprovada", "Olhos abertos e nitidez ok"
        return "Aprovada", "Nitidez e exposição ok"

    for r in singles:
        if preserve_manual and is_manual(r):
            continue
        dec, reason = classify_single(r)
        plan[r["key"]] = (dec, reason)

    for gid, members in by_group.items():
        # Foto que a usuária rejeitou não disputa a sequência: senão as demais seriam descartadas como
        # "suplentes" de uma campeã que já saiu.
        candidates = [m for m in members
                      if not (preserve_manual and is_manual(m) and m.get("decision") == "Rejeitada")]
        if not candidates:
            continue
        ranked = sorted(candidates, key=lambda x: _photo_quality_score(x, low), reverse=True)
        champ = ranked[0]
        champ_dec, champ_reason = classify_single(champ)

        if champ_dec != "Rejeitada":
            if not (preserve_manual and is_manual(champ)):
                if champ_dec == "Aprovada":
                    plan[champ["key"]] = ("Aprovada", f"Campeã da sequência #{gid} ({len(members)} fotos)")
                else:
                    plan[champ["key"]] = ("Pendente", f"Melhor da sequência #{gid} — {champ_reason}")
        else:
            if not (preserve_manual and is_manual(champ)):
                plan[champ["key"]] = ("Pendente", f"Sequência #{gid}: revisar antes de rejeitar")

        champ_score = _photo_quality_score(champ, low)
        for idx, m in enumerate(ranked[1:], start=2):
            if preserve_manual and is_manual(m):
                continue
            m_dec, m_reason = classify_single(m)
            if m_dec == "Rejeitada":
                plan[m["key"]] = ("Rejeitada", f"Seq #{gid}: {m_reason}")
                continue
            m_score = _photo_quality_score(m, low)
            if champ_dec == "Aprovada" and (m.get("sharpness_score") or 0.0) >= low and m_score <= champ_score * 0.85:
                plan[m["key"]] = ("Rejeitada", f"Suplente #{idx}/{len(members)} da sequência #{gid}")
            elif champ_dec == "Aprovada":
                plan[m["key"]] = ("Pendente", f"Alternativa próxima na sequência #{gid}")
            else:
                plan[m["key"]] = ("Pendente", f"Suplente da sequência #{gid} para revisar")

    stats = {"Aprovada": 0, "Rejeitada": 0, "Pendente": 0}
    for dec, _ in plan.values():
        stats[dec] = stats.get(dec, 0) + 1

    return {"plan": plan, "stats": stats}
