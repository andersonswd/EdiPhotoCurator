"""
Fluxo da IA Local (VLM): perguntar endereço/modelo, escolher as fotos, rodar o worker, gravar as
avaliações e montar o relatório. A IA só grava AVALIAÇÕES (tabelas próprias); nunca decide por você.

Sinais (a janela principal conecta):
  started(total)                 a execução começou
  progressChanged(atual, total, nome)
  assessmentSaved(key)           uma avaliação foi gravada
  message(texto)                 mensagem para a barra de status
  finished(dict)                 terminou: {'cancelled','report','status_line','succeeded','failed'}
"""
import uuid

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QInputDialog, QMessageBox

from .config import load_vlm_settings, save_vlm_settings
from .vlm_client import VlmTriageWorker, endpoint_kind

_YES = QMessageBox.StandardButton.Yes
_NO = QMessageBox.StandardButton.No


def select_candidates(ordered_records, records_by_key):
    """Fotos que a IA pode avaliar: tudo que NÃO tem decisão manual (nada é sobrescrito de qualquer
    forma, pois a avaliação da IA é guardada à parte)."""
    return [r for r in ordered_records
            if r["key"] in records_by_key and r.get("decision_source") != "manual"]


def format_report(info):
    h, lg, c = info["human"], info["legacy"], info["counts"]
    return (
        f"Análise VLM {info['status']}\n\n"
        f"Modelo: {info['model']}\n"
        f"Fotografias na fila: {info['total']}\n"
        f"Tentativas: {info['attempted']}\n"
        f"Processadas com resposta válida: {info['succeeded']}\n"
        f"Sugestões de aprovação: {c['Aprovada']}\n"
        f"Sugestões de rejeição: {c['Rejeitada']}\n"
        f"Sugestões inconclusivas/pendentes: {c['Pendente']}\n"
        f"Olhos inconclusivos: {info['eyes_inconclusive']}\n"
        f"Nitidez inconclusiva: {info['sharp_inconclusive']}\n"
        f"Falhas: {info['failed']}\n"
        f"Não processadas: {info['skipped']}\n"
        f"\nDecisões confirmadas manualmente pela Edi (não são sugestões da IA):\n"
        f"  Aprovadas: {h['Aprovada']} | Rejeitadas: {h['Rejeitada']} | Pendentes: {h['Pendente']}\n"
        f"Decisões legadas preservadas: {lg['Aprovada']} aprovadas, "
        f"{lg['Rejeitada']} rejeitadas, {lg['Pendente']} pendentes\n\n"
        "As sugestões da VLM foram salvas separadamente. Nenhuma decisão anterior ou marcação manual de "
        "olhos foi alterada."
    )


class VlmController(QObject):
    started = Signal(int)
    progressChanged = Signal(int, int, str)
    assessmentSaved = Signal(str)
    message = Signal(str)
    finished = Signal(dict)

    def __init__(self, store, window=None):
        super().__init__(window)
        self.store = store
        self.window = window            # só para ancorar os diálogos
        self._worker = None
        self._run_id = None
        self._model = ""
        self._total = self._attempted = self._succeeded = 0
        self._errors = []

    @property
    def running(self):
        return self._worker is not None and self._worker.isRunning()

    # --------------------------------------------------------------- entrada do usuário
    def prompt_settings(self):
        """Pergunta endereço e modelo e valida o endereço. -> dict | None (cancelado/recusado)."""
        cfg = load_vlm_settings()
        url, ok_url = QInputDialog.getText(
            self.window, "IA Local (VLM) — Endpoint",
            "URL da API compatível com OpenAI (LM Studio / Ollama):", text=cfg["url"])
        if not ok_url or not url.strip():
            return None
        model, ok_model = QInputDialog.getText(
            self.window, "IA Local (VLM) — Modelo",
            "Nome do modelo carregado no servidor local:", text=cfg["model"])
        if not ok_model or not model.strip():
            return None
        kind, host = endpoint_kind(url)
        allow_external = False
        if kind == "invalid":
            QMessageBox.warning(
                self.window, "IA Local — endereço inválido",
                "Use um endereço http:// ou https:// de um servidor que o computador consiga "
                f"resolver (ex.: http://localhost:1234/v1/chat/completions).\n\nRecebido: {url.strip()}")
            return None
        if kind == "external":
            ans = QMessageBox.question(
                self.window, "IA Local — endereço NÃO é local",
                f"O servidor \"{host}\" não é este computador nem uma rede local.\n\n"
                "As fotos (cópias reduzidas) seriam ENVIADAS PELA INTERNET para ele — incluindo fotos de "
                "clientes e possivelmente de crianças. Só continue se confiar nesse servidor e tiver "
                "autorização.\n\nEnviar mesmo assim?", _YES | _NO, _NO)
            if ans != _YES:
                return None
            allow_external = True
        save_vlm_settings(url.strip(), model.strip(), cfg["timeout"])
        return {"url": url.strip(), "model": model.strip(), "timeout": cfg["timeout"],
                "allow_external": allow_external}

    def toggle(self, ordered_records):
        """Botão da IA: inicia (após perguntar) ou cancela a execução em andamento."""
        if not self.store.records_by_key:
            return
        if self.running:
            self.cancel()
            self.message.emit("Cancelando IA Local...")
            return
        settings = self.prompt_settings()
        if settings is None:
            return
        candidates = select_candidates(ordered_records, self.store.records_by_key)
        if not candidates:
            QMessageBox.information(
                self.window, "IA Local", "Não há fotografias sem decisão humana atual para avaliar. "
                "As decisões existentes foram preservadas.")
            return
        preserved = sum(1 for r in ordered_records
                        if r.get("decision_source") in ("manual", "legacy")
                        and r.get("decision") in ("Aprovada", "Rejeitada", "Pendente"))
        self.start(candidates, settings, preserved)

    # ------------------------------------------------------------------- execução
    def start(self, candidates, settings, preserved_manual=0):
        self._run_id = uuid.uuid4().hex
        self._model = settings["model"]
        self._total = len(candidates)
        self._attempted = self._succeeded = 0
        self._errors = []
        self.store.db.create_vlm_run(self._run_id, self._model, settings["url"], self._total, preserved_manual)
        self._worker = VlmTriageWorker(candidates, settings["url"], settings["model"],
                                       settings["timeout"], settings.get("allow_external", False))
        self._worker.progress.connect(self._on_progress)
        self._worker.item_done.connect(self._on_item_done)
        self._worker.failed.connect(self._errors.append)
        # Ciclo de vida: QThread.finished (a thread já saiu de run()), sem .wait() no slot da interface.
        self._worker.finished.connect(self._on_finished)
        self.started.emit(self._total)
        self._worker.start()

    def cancel(self):
        if self._worker is not None:
            self._worker.cancel()

    def shutdown(self):
        """Chamado ao fechar o app: para o worker e espera (evita 'QThread destruída em execução')."""
        if self._worker is not None:
            self._worker.cancel()
            self._worker.wait(50_000)

    # ------------------------------------------------------------------- callbacks
    def _on_progress(self, current, total, name):
        self._attempted = max(self._attempted, current)
        self.progressChanged.emit(current, total, name)
        self.message.emit(f"IA Local avaliando {current}/{total}: {name}")

    def _on_item_done(self, key, verdict):
        rec = self.store.records_by_key.get(key)
        if not rec:
            return
        db = self.store.db
        # Só uma avaliação independente: nunca toca em decisão nem em marca de olhos.
        db.save_vlm_assessment(self._run_id, key, self._model, verdict)
        rec["vlm_assessment"] = db.get_latest_vlm_assessment(key)
        self._succeeded += 1
        self.assessmentSaved.emit(key)

    def _on_finished(self):
        worker, self._worker = self._worker, None
        cancelled = bool(getattr(worker, "cancelled", False)) if worker else False
        failed = len(self._errors)
        # a foto interrompida pelo cancelamento não conta como tentativa: entra em "não processadas"
        attempted = self._succeeded + failed if cancelled else max(self._attempted, self._succeeded + failed)
        db = self.store.db
        db.finish_vlm_run(self._run_id, attempted, self._succeeded, failed, cancelled=cancelled)

        zero = {"Aprovada": 0, "Rejeitada": 0, "Pendente": 0}
        human, legacy, counts = dict(zero), dict(zero), dict(zero)
        eyes_inc = sharp_inc = 0
        for rec in self.store.records_by_key.values():
            src, dec = rec.get("decision_source"), rec.get("decision", "Pendente")
            if src == "manual" and dec in human:
                human[dec] += 1
            elif src == "legacy" and dec in legacy:
                legacy[dec] += 1
        for key in self.store.records_by_key:
            a = db.get_latest_vlm_assessment(key)
            if a and a.get("run_id") == self._run_id:
                s = a.get("suggestion", "Pendente")
                counts[s] = counts.get(s, 0) + 1
                eyes_inc += a.get("eyes_status") == "inconclusive"
                sharp_inc += a.get("sharpness_status") == "inconclusive"
        status = "Cancelada" if cancelled else "Concluída"
        info = {"status": status, "model": self._model, "total": self._total, "attempted": attempted,
                "succeeded": self._succeeded, "failed": failed, "skipped": max(0, self._total - attempted),
                "counts": counts, "human": human, "legacy": legacy,
                "eyes_inconclusive": eyes_inc, "sharp_inconclusive": sharp_inc}
        self.finished.emit({
            "cancelled": cancelled, "succeeded": self._succeeded, "failed": failed,
            "report": format_report(info),
            "status_line": (f"IA Local {status.lower()}: {self._succeeded}/{self._total} respostas válidas; "
                            f"{failed} falhas. Decisões anteriores preservadas."),
        })
