"""Cliente de IA Local (VLM via LM Studio / Ollama) para avaliar fotos e dúvidas de curadoria."""
import base64
import io
import ipaddress
import json
import re
import socket
import threading
import time
from urllib.parse import urlparse
from pathlib import Path

import requests
from PIL import Image
from PySide6.QtCore import QThread, Signal

from .image_loader import load_image_and_exif

SYSTEM_PROMPT = (
    "Você é um assistente de apoio técnico à curadoria fotográfica. "
    "Não substitua o olhar artístico do fotógrafo. Seja conservador, não invente detalhes "
    "e use inconclusive quando não houver evidência suficiente. "
    "Responda exclusivamente com um objeto JSON válido, sem Markdown, com este formato: "
    '{"decision":"Aprovada|Rejeitada|Pendente",'
    '"eyes_status":"open|closed|inconclusive|not_detected",'
    '"eyes_reason":"explicação curta",'
    '"sharpness_status":"acceptable|blurred|inconclusive",'
    '"sharpness_reason":"explicação curta",'
    '"expression":"descrição breve ou inconclusive",'
    '"composition":"descrição breve ou inconclusive",'
    '"technical_issues":[],"reason":"comentário geral em português"}. '
    "A sugestão de decisão é apenas técnica e nunca deve ser tratada como decisão final humana."
)


def endpoint_kind(url: str):
    """Classifica o endereço da IA: ('local' | 'external' | 'invalid', host).
    'local' = este computador ou rede local/privada. As fotos dos clientes só devem sair do PC para
    'local'; 'external' exige confirmação explícita."""
    try:
        u = urlparse((url or "").strip())
        host = u.hostname
    except ValueError:
        return "invalid", ""
    if u.scheme not in ("http", "https") or not host:
        return "invalid", host or ""
    try:
        return ("external" if ipaddress.ip_address(host).is_global else "local"), host
    except ValueError:
        pass
    if host.lower() == "localhost" or host.lower().endswith(".localhost"):
        return "local", host
    try:
        addrs = {ipaddress.ip_address(i[4][0].split("%")[0]) for i in socket.getaddrinfo(host, None)}
    except (socket.gaierror, ValueError):
        return "invalid", host
    return ("local" if addrs and not any(a.is_global for a in addrs) else "external"), host


def _encode_image_b64(rec: dict, max_side: int = 1024) -> str:
    src = rec.get("thumb_path") if (rec.get("thumb_path") and Path(rec["thumb_path"]).exists()) else rec.get("analysis_path")
    if rec.get("analysis_path") and Path(rec["analysis_path"]).exists():
        im, _ = load_image_and_exif(rec["analysis_path"], max_side)
    else:
        im = Image.open(src).convert("RGB")
        im.thumbnail((max_side, max_side), Image.Resampling.BILINEAR)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _parse_vlm_json(raw_text: str) -> dict:
    """Parse estrito: não transforma strings como 'false' em True."""
    txt = (raw_text or "").strip()
    match = re.search(r"\{.*\}", txt, flags=re.DOTALL)
    if match:
        txt = match.group(0)
    data = json.loads(txt)
    if not isinstance(data, dict):
        raise ValueError("A resposta da VLM não é um objeto JSON")

    allowed_decisions = {"Aprovada", "Rejeitada", "Pendente"}
    decision = data.get("decision", "Pendente")
    if not isinstance(decision, str) or decision.strip().capitalize() not in allowed_decisions:
        decision = "Pendente"
    else:
        decision = decision.strip().capitalize()

    eyes_status = data.get("eyes_status")
    if not isinstance(eyes_status, str) or eyes_status not in {"open", "closed", "inconclusive", "not_detected"}:
        # Compatibilidade com respostas do prompt antigo, sem coerção booleana.
        old = data.get("eyes_open")
        eyes_status = "open" if old is True else "closed" if old is False else "inconclusive"
    sharpness_status = data.get("sharpness_status")
    if not isinstance(sharpness_status, str) or sharpness_status not in {"acceptable", "blurred", "inconclusive"}:
        old_sharp = data.get("sharp_ok")
        sharpness_status = "acceptable" if old_sharp is True else "blurred" if old_sharp is False else "inconclusive"

    def safe_text(value, default=""):
        return value.strip()[:1200] if isinstance(value, str) else default

    issues = data.get("technical_issues", [])
    if not isinstance(issues, list):
        issues = []
    issues = [x.strip()[:300] for x in issues if isinstance(x, str)][:20]

    return {
        "decision": decision,
        "eyes_status": eyes_status,
        "eyes_reason": safe_text(data.get("eyes_reason")),
        "sharpness_status": sharpness_status,
        "sharpness_reason": safe_text(data.get("sharpness_reason")),
        "expression": safe_text(data.get("expression"), "Inconclusivo"),
        "composition": safe_text(data.get("composition"), "Inconclusivo"),
        "technical_issues": issues,
        "reason": safe_text(data.get("reason"), "A avaliação não trouxe comentário."),
        "raw_response": raw_text,
    }


def evaluate_with_vlm(rec: dict, url: str, model: str, timeout: int = 45) -> dict:
    b64 = _encode_image_b64(rec, max_side=1024)
    user_msg = (
        f"Arquivo: {rec.get('display_name')}. "
        f"Métrica local de nitidez: {(rec.get('sharpness_score') or 0.0):.1f}. "
        f"Rostos detectados pelo sistema local: {rec.get('face_count') or 0}. "
        "Avalie somente evidências técnicas visíveis. Indique olhos abertos/fechados apenas "
        "quando estiverem claramente visíveis; caso contrário use inconclusive. "
        "Não descarte por gosto artístico. A decisão deve ser Pendente sempre que houver dúvida. "
        "Explique objetivamente o motivo e liste problemas técnicos observáveis."
    )
    payload = {
        "model": model,
        "temperature": 0.1,
        "max_tokens": 420,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_msg},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                ],
            },
        ],
    }
    # allow_redirects=False: um servidor local não deve poder redirecionar as fotos para outro destino
    # Servidor neste PC/rede local: ignorar o proxy do sistema, senão as fotos passariam por ele.
    direct = {"http": None, "https": None, "all": None} if endpoint_kind(url)[0] == "local" else None
    resp = requests.post(url, json=payload, timeout=timeout, allow_redirects=False, proxies=direct)
    if 300 <= resp.status_code < 400:
        raise RuntimeError(f"redirecionamento bloqueado (HTTP {resp.status_code}); use o endereço direto do servidor")
    resp.raise_for_status()
    body = resp.json()
    content = body["choices"][0]["message"]["content"]
    return _parse_vlm_json(content)


class VlmTriageWorker(QThread):
    progress = Signal(int, int, str)
    item_done = Signal(str, dict)
    failed = Signal(str)
    finished_all = Signal()

    def __init__(self, records: list, url: str, model: str, timeout: int = 45, allow_external: bool = False):
        super().__init__()
        self.allow_external = allow_external
        self.records = list(records)
        self.url = url
        self.model = model
        self.timeout = timeout
        self._cancelled = False
        self.cancelled = False

    def cancel(self):
        self._cancelled = True

    def _evaluate_cancellable(self, rec):
        """Faz a requisição numa thread descartável para que cancelar (ou fechar o programa) não espere o
        servidor responder. -> avaliação | None se cancelado; a resposta atrasada é ignorada."""
        box, done = {}, threading.Event()

        def job():
            try:
                box["ok"] = evaluate_with_vlm(rec, self.url, self.model, timeout=self.timeout)
            except Exception as exc:
                box["error"] = exc
            finally:
                done.set()

        threading.Thread(target=job, daemon=True, name="vlm-request").start()
        while not done.wait(0.1):
            if self._cancelled:
                return None
        if "error" in box:
            raise box["error"]
        return box["ok"]

    def run(self):
        total = len(self.records)
        if not self.allow_external and endpoint_kind(self.url)[0] != "local":
            self.failed.emit("Endereço não local bloqueado: as fotos só são enviadas para este computador/rede local.")
            self.finished_all.emit()
            return
        for idx, rec in enumerate(self.records, start=1):
            if self._cancelled:
                self.cancelled = True
                break
            name = rec.get("display_name") or rec.get("key", "")
            self.progress.emit(idx, total, name)
            try:
                t0 = time.perf_counter()
                verdict = self._evaluate_cancellable(rec)
                if verdict is None:
                    self.cancelled = True
                    break
                verdict["elapsed_s"] = round(time.perf_counter() - t0, 2)   # só medição (tools/timing_report.py)
                self.item_done.emit(rec["key"], verdict)
            except Exception as exc:
                self.failed.emit(f"{name}: {type(exc).__name__}: {exc}")
                if idx == 1:
                    break
        self.finished_all.emit()
