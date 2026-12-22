"""Painel da avaliação da IA Local (VLM) para a foto selecionada."""
import html

from PySide6.QtWidgets import QTextBrowser

_EYES = {"open": "Abertos", "closed": "Fechados", "inconclusive": "Inconclusivo", "not_detected": "Não detectados"}
_SHARP = {"acceptable": "Adequada", "blurred": "Possível desfoque", "inconclusive": "Inconclusiva"}
PLACEHOLDER = "Esta fotografia ainda não foi avaliada pela IA local."


def format_assessment_html(assessment):
    """HTML da avaliação. TODO texto vindo do modelo é escapado (o modelo pode devolver '<' e '&')."""
    if not assessment:
        return PLACEHOLDER
    esc = html.escape
    eyes = _EYES.get(assessment.get("eyes_status"), "Inconclusivo")
    sharp = _SHARP.get(assessment.get("sharpness_status"), "Inconclusiva")
    reason = esc(assessment.get("reason") or "Sem comentário.")
    eyes_reason = esc(assessment.get("eyes_reason") or "Sem observação específica.")
    sharp_reason = esc(assessment.get("sharpness_reason") or "Sem observação específica.")
    model = esc(assessment.get("model") or "Modelo não informado")
    suggestion = esc(assessment.get("suggestion") or "Pendente")
    expression = esc(assessment.get("expression") or "Inconclusiva")
    composition = esc(assessment.get("composition") or "Inconclusiva")
    when = esc((assessment.get("created_at") or "").replace("T", " ")[:19])
    issues = assessment.get("technical_issues") or []
    issues_text = esc("; ".join(issues)) if issues else "Nenhum problema listado"
    return (
        f"<b>Sugestão VLM: {suggestion}</b><br>"
        f"Olhos: {eyes} — {eyes_reason}<br>"
        f"Nitidez: {sharp} — {sharp_reason}<br>"
        f"Expressão: {expression}<br>Composição: {composition}<br>"
        f"<b>Comentário geral:</b> {reason}<br>"
        f"<b>Problemas:</b> {issues_text}<br>"
        f"<span style='color:#b8a9ce'>Modelo: {model} · {when}</span><br>"
        "<span style='color:#f0c987'>Sugestão da IA — não é decisão humana.</span>"
    )


class VlmAssessmentPanel(QTextBrowser):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setPlainText(PLACEHOLDER)
        self.setOpenExternalLinks(False)
        self.setReadOnly(True)
        self.setStyleSheet(
            "background: #211b2b; border: 1px solid #594675; border-radius: 6px; padding: 8px; color: #e6dff0;"
        )
        self.setMinimumHeight(125)
        self.setMaximumHeight(235)

    def show_assessment(self, assessment):
        self.setText(format_assessment_html(assessment))
