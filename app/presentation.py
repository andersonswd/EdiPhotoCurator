"""Textos e regras de exibicao (sem Qt)."""
import html

from .config import EAR_CLOSED, EAR_SQUINT
from .eye_verdict import eye_verdict


def label_for_score(score, low, medium):
    if score is None:
        return "Não analisada"
    if score < low:
        return "Baixa nitidez"
    if score < medium:
        return "Revisar nitidez"
    return "Nitidez provável"


_LABELS = {
    "marked_closed": "Olhos fechados (marcado)", "marked_open": "Olhos abertos (marcado)",
    "no_analysis": "Olhos: não analisado", "no_face": "Sem rosto detectado",
    "unknown": "Olhos: resultado inconclusivo", "closed": "Olhos fechados?",
    "squint": "Olhos semicerrados?", "open": "Olhos abertos (sem suspeita)",
}


def eye_label(rec, ear_closed=EAR_CLOSED, ear_squint=EAR_SQUINT):
    """Rótulo conservador: o menor EAR individual entre os rostos RELEVANTES (ver eye_verdict)."""
    return _LABELS[eye_verdict(rec, ear_closed, ear_squint)["state"]]


def _eye_suspect(label):
    return label in ("Olhos fechados?", "Olhos semicerrados?", "Olhos fechados (marcado)")


FILTERS = [
    "Todas", "Nitidez provável", "Revisar nitidez", "Baixa nitidez",
    "Melhor de cada sequência", "Somente sequências (2+ fotos)",
    "Olhos fechados (suspeita)", "Olhos semicerrados (revisar)", "Sem rosto detectado",
    "Pendentes", "Aprovadas", "Rejeitadas",
]


def matches_filter(rec, name, low, medium, ear_closed=EAR_CLOSED, ear_squint=EAR_SQUINT):
    if name == "Todas":
        return True
    if name == "Olhos fechados (suspeita)":
        return eye_label(rec, ear_closed, ear_squint) in ("Olhos fechados?", "Olhos fechados (marcado)")
    if name == "Olhos semicerrados (revisar)":
        return eye_label(rec, ear_closed, ear_squint) == "Olhos semicerrados?"
    if name == "Sem rosto detectado":
        return eye_label(rec, ear_closed, ear_squint) == "Sem rosto detectado"
    if name in ("Nitidez provável", "Revisar nitidez", "Baixa nitidez"):
        return label_for_score(rec.get("sharpness_score"), low, medium) == name
    if name == "Melhor de cada sequência":
        return bool(rec.get("is_best"))
    if name == "Somente sequências (2+ fotos)":
        return rec.get("group_size", 1) > 1
    return {"Pendentes": "Pendente", "Aprovadas": "Aprovada",
            "Rejeitadas": "Rejeitada"}.get(name) == rec.get("decision")


def _shutter(s):
    if not s:
        return None
    return f"{s:g} s" if s >= 1 else f"1/{round(1 / s)} s"


def exif_line(rec):
    parts = [
        _shutter(rec.get("shutter_s")),
        f'f/{rec["aperture"]:g}' if rec.get("aperture") else None,
        f'ISO {rec["iso"]}' if rec.get("iso") else None,
        f'{rec["focal_mm"]:g} mm' if rec.get("focal_mm") else None,
    ]
    return " | ".join(p for p in parts if p)


def group_text(rec):
    if rec.get("group_size", 1) > 1:
        star = " (mais nítida)" if rec.get("is_best") else ""
        return f'Sequência {rec["group_id"]}: foto {rec["group_pos"]} de {rec["group_size"]}{star}'
    return ""


def item_text(rec, low, medium, ear_closed=EAR_CLOSED, ear_squint=EAR_SQUINT):
    star = "  *" if rec.get("is_best") and rec.get("group_size", 1) > 1 else ""
    seq = f' | seq {rec["group_id"]}' if rec.get("group_size", 1) > 1 else ""
    text = (f'{rec["display_name"]}{star}\n'
            f'{label_for_score(rec.get("sharpness_score"), low, medium)} | '
            f'{rec.get("sharpness_score") or 0:.1f}\n'
            f'{rec.get("decision", "Pendente")}{seq}')
    eyes = eye_label(rec, ear_closed, ear_squint)
    if _eye_suspect(eyes):
        text += f"\n{eyes}"
    return text


def eye_detail(rec, ear_closed, ear_squint):
    label = eye_label(rec, ear_closed, ear_squint)
    if rec.get("face_count"):
        v = eye_verdict(rec, ear_closed, ear_squint)
        ear = v["ear"] if v["ear"] is not None else rec.get("ear_min")
        extra = (f' (menor EAR individual: {ear:.2f}; {rec["face_count"]} rosto(s))'
                 if ear is not None else f' ({rec["face_count"]} rosto(s))')
        if v["n_ignored"]:
            extra += f'; {v["n_ignored"]} rosto(s) pequeno(s)/incerto(s) fora do veredito'
        if rec.get("eye_sharpness") is not None:
            extra += f'; nitidez nos olhos: {rec["eye_sharpness"]:.0f}'
        return label + extra
    return label


def focus_detail(rec, low=25.0):
    fx, fy = rec.get("focus_x"), rec.get("focus_y")
    if fx is None or fy is None:
        return None
    fsharp = rec.get("focus_sharpness")
    on_face = rec.get("focus_on_face")
    parts = [f"Ponto de foco ({fx * 100:.0f}%, {fy * 100:.0f}%)"]
    if on_face == 1:
        parts.append("no rosto")
    elif on_face == 0:
        parts.append("FORA do rosto")
    if fsharp is not None:
        status = "nítido" if fsharp >= low else "pouco nítido"
        parts.append(f"nitidez no ponto: {fsharp:.1f} ({status})")
    if rec.get("focus_mode"):
        parts.append(str(rec["focus_mode"]))
    return " · ".join(parts)


def detail_text(rec, low, medium, ear_closed=EAR_CLOSED, ear_squint=EAR_SQUINT):
    lines = [
        f'Nitidez: {label_for_score(rec.get("sharpness_score"), low, medium)} '
        f'({rec.get("sharpness_score") or 0:.1f}; imagem inteira: {rec.get("sharp_global") or 0:.1f})',
        f'Decisão: {rec.get("decision", "Pendente")}',
        eye_detail(rec, ear_closed, ear_squint),
    ]
    f_det = focus_detail(rec, low)
    if f_det:
        lines.append(f_det)
    if group_text(rec):
        lines.append(group_text(rec))
    if exif_line(rec):
        lines.append(exif_line(rec))
    if rec.get("lens") or rec.get("camera"):
        lines.append(" | ".join(x for x in (rec.get("camera"), rec.get("lens")) if x))
    if rec.get("taken_at"):
        lines.append("Captura: " + rec["taken_at"].replace("T", " ")[:19])
    warn = []
    if (rec.get("clip_high") or 0) > 5:
        warn.append(f'{rec["clip_high"]:.0f}% de áreas estouradas')
    if (rec.get("clip_low") or 0) > 20:
        warn.append(f'{rec["clip_low"]:.0f}% de áreas muito escuras')
    if warn:
        lines.append("Atenção: " + ", ".join(warn))
    lines += ["", f'JPEG: {rec.get("jpeg_path") or "não encontrado"}',
              f'RAW: {rec.get("raw_path") or "não encontrado"}']
    return "\n".join(lines)


# Tons pastel: verde = aprovada, vermelho = reprovada, amarelo = pendente
DECISION_COLORS = {"Aprovada": "#a8dcb5", "Rejeitada": "#f2a7a7", "Pendente": "#f4e3a1"}
_COLORS = DECISION_COLORS


def decision_color(decision):
    return DECISION_COLORS.get(decision, DECISION_COLORS["Pendente"])


def info_html(rec, low, medium, ear_closed=EAR_CLOSED, ear_squint=EAR_SQUINT, is_preview=False):
    d = rec.get("decision", "Pendente")
    parts = [
        f'<b>{html.escape(rec["display_name"])}</b> &nbsp; '
        f'<span style="color:{_COLORS.get(d, "#ccc")}"><b>{d}</b></span>',
        html.escape(label_for_score(rec.get("sharpness_score"), low, medium)
                    + f' ({rec.get("sharpness_score") or 0:.1f})'),
    ]
    for extra in (eye_detail(rec, ear_closed, ear_squint), focus_detail(rec, low), group_text(rec), exif_line(rec)):
        if extra:
            parts.append(html.escape(extra))
    if is_preview:
        parts.append("<i>Sem JPEG: mostrando a prévia embutida no RAW "
                     "(resolução menor que a foto real).</i>")
    return "<br>".join(parts)


def summary_line(rec, thresholds):
    """Resumo direto e legível do estado técnico da foto para o painel de diagnóstico."""
    low, medium, ear_closed, ear_squint = thresholds
    score = rec.get("sharpness_score")
    sharp_lbl = label_for_score(score, low, medium)
    eyes_lbl = eye_label(rec, ear_closed, ear_squint)

    parts = []
    if "fechad" in eyes_lbl.lower():
        parts.append("Possível olho fechado — confira no zoom.")
    elif "semicerr" in eyes_lbl.lower():
        parts.append("Olho semicerrado — vale conferir.")
    elif "abertos" in eyes_lbl.lower():
        parts.append("Olhos abertos.")

    if rec.get("focus_x") is not None:
        fsharp = rec.get("focus_sharpness")
        if rec.get("focus_on_face") == 0:
            parts.append("Foco AF fora do rosto.")
        elif fsharp is not None and fsharp < low:
            parts.append("Ponto de foco AF sem nitidez.")
        elif rec.get("focus_on_face") == 1:
            parts.append("Foco AF travado no rosto.")
        else:
            parts.append("Ponto de foco AF detectado no assunto.")
    elif rec.get("sharpness_score") is not None:
        parts.append("Arquivo sem metadado de ponto AF (usando nitidez por região).")

    if score is not None:
        if score < low:
            parts.append("Nitidez baixa na região analisada.")
        elif score < medium:
            parts.append("Nitidez intermediária (revisar).")
        else:
            parts.append(f"{sharp_lbl}.")

    if rec.get("group_size", 1) > 1:
        if rec.get("is_best"):
            parts.append(f"Destaque da sequência #{rec['group_id']} ({rec['group_pos']}/{rec['group_size']}).")
        else:
            parts.append(f"Parte da sequência #{rec['group_id']} ({rec['group_pos']}/{rec['group_size']}).")

    if rec.get("decision_source") == "auto" and rec.get("decision") in ("Aprovada", "Rejeitada"):
        parts.append(f"[Decisão AUTOMÁTICA, não revisada: {rec.get('decision_reason') or 'sem motivo registrado'}]")
    return " ".join(parts) if parts else "Aguardando análise técnica."


def decision_origin(rec):
    """Texto 'Decisão atual: X · ORIGEM' (a origem diz QUEM decidiu: pessoa, heurística, IA ou histórico)."""
    dec = rec.get("decision", "Pendente")
    source = rec.get("decision_source")
    if source == "manual":
        origin = "DECISÃO HUMANA"
    elif source == "auto":
        origin = "TRIAGEM AUTOMÁTICA (heurística)"
    elif source == "vlm":
        origin = "IA LOCAL (VLM)"
    elif source == "legacy":
        origin = "HISTÓRICO 0.10 (origem não verificável)"
    elif source is None and dec in ("Aprovada", "Rejeitada"):
        origin = "HISTÓRICO ANTIGO (origem não registrada)"
    else:
        origin = "SEM DECISÃO HUMANA"
    return f"Decisão atual: {dec} · {origin}"
