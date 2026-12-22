"""Regras da "Ingerir cartão" (Python PURO, sem Qt): nomes de projeto/ensaio, validação do formulário, verificação do
plano, perguntas de confirmação e resumo do resultado. O diálogo (app/ingest_dialog.py) só coleta um `IngestForm` e mostra
o que estas funções decidem; o orquestrador (app/orchestrator.py) hospeda a execução (estado INGESTING).

    proposal = evaluate(IngestForm(card_source="E:/DCIM", roots=(ssd, backup), novo=True, name="Maria", date="2026-12-07"))
    if proposal.ready: ...   # proposal.warnings pedem "Continuar mesmo assim?"; proposal.summary é a confirmação final
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from . import ingest as _ingest


@dataclass(frozen=True)
class IngestForm:
    """Retrato do formulário (dados prontos; sem widgets)."""
    card_source: Optional[str]            # pasta de origem (DCIM do cartão ou pasta escolhida)
    roots: tuple = ()                     # destinos (SSD, backup...)
    novo: bool = True                     # novo projeto x adicionar ensaio a projeto existente
    name: str = ""                        # novo: nome digitado do projeto/cliente
    project: str = ""                     # existente: texto do combo
    known_projects: tuple = ()            # existente: itens do combo (projetos que existem nos destinos)
    tipo: str = ""                        # tipo do ensaio (opcional)
    date: str = ""                        # yyyy-MM-dd
    previstos: int = 1                    # novo: ensaios previstos no pacote


@dataclass(frozen=True)
class CardInfo:
    count: int
    total_bytes: int
    suggested_date: Optional[str]

    @property
    def text(self) -> str:
        return f"{self.count} arquivos | {self.total_bytes / 1024 ** 3:.2f} GB"


@dataclass(frozen=True)
class IngestProposal:
    status: str                           # ready | invalid | blocked | busy
    text: str = ""                        # invalid/blocked/busy: mensagem para a usuária
    warnings: tuple = ()                  # ready: cada um exige "Continuar mesmo assim?"
    summary: str = ""                     # ready: texto da confirmação final
    plan: object = None
    files: tuple = ()
    card_text: str = ""                   # "N arquivos | X GB" (já relido do cartão)

    @property
    def ready(self) -> bool:
        return self.status == "ready"


@dataclass(frozen=True)
class IngestSummary:
    """Espelha os campos de IngestResult que a interface usa, mais a mensagem final a exibir."""
    ok: bool
    cancelled: bool
    ssd_ok: bool
    message: str
    ssd_raw: str
    ssd_ensaio: str
    level: str                            # info | error
    title: str
    box_text: str                         # texto da caixa final


def fmt_eta(seconds) -> str:
    s = int(min(max(seconds, 0), 359999))
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


# ------------------------------------------------------------------------------ consultas de apoio ao formulário
def list_cards(api=_ingest):
    return api.list_cards()


def manual_card(folder, api=_ingest):
    return api.manual_card(folder)


def card_info(source, api=_ingest) -> Optional[CardInfo]:
    files = api.scan_source(source)
    return CardInfo(len(files), sum(s for _r, s, _m in files), api.suggest_date(files))


def list_projects(root) -> list:
    """Projetos (pastas) já existentes no primeiro destino, do mais novo para o mais antigo."""
    try:
        r = Path(root)
        return sorted((d.name for d in r.iterdir() if d.is_dir()), reverse=True) if r.is_dir() else []
    except OSError:
        return []


def names(form: IngestForm, api=_ingest):
    """(projeto, ensaio, número) para a prévia; projeto vazio se o formulário está incompleto."""
    tipo = form.tipo.strip()
    if form.novo:
        name = form.name.strip()
        project = api.project_folder_name(form.date, name) if name else ""
        return project, api.ensaio_folder_name(1, form.date, tipo), 1
    project = form.project.strip()
    number = 1
    canonical = {p.lower(): p for p in form.known_projects}.get(project.lower())
    if canonical:                          # igual ao build_plan: o projeto casa sem diferenciar maiúsculas
        number, _legacy = api.next_ensaio(canonical, list(form.roots))
    return project, api.ensaio_folder_name(number, form.date, tipo), number


def build_plan(form: IngestForm, api=_ingest):
    """(plano, avisos) ou (None, mensagem de erro)."""
    if not form.card_source:
        return None, "Selecione o cartão (ou escolha uma pasta)."
    roots = list(form.roots)
    for i, r in enumerate(roots):
        if not r:
            return None, f"Destino {i + 1}: informe a pasta."
    warns = []
    if form.novo:
        err = api.validate_name(form.name.strip())
        if err:
            return None, f"Nome do projeto: {err}"
        previstos = form.previstos
    else:
        known = {p.lower(): p for p in form.known_projects}
        if form.project.strip().lower() not in known:
            return None, "Escolha um projeto da lista (digite parte do nome para filtrar)."
        chosen = known[form.project.strip().lower()]
        number, legacy = api.next_ensaio(chosen, roots)
        if legacy and number == 1:
            return None, ("Este projeto usa a estrutura antiga (sem pastas de ensaio). "
                          "Não é possível adicionar ensaios a ele por aqui.")
        previstos = api.planned_ensaios(chosen, roots[0])
        if previstos and number > previstos:
            warns.append(f"Este seria o ensaio {number}, mas o pacote prevê apenas {previstos}.")
    tipo = form.tipo.strip()
    if tipo:
        err = api.validate_name(tipo)
        if err:
            return None, f"Tipo do ensaio: {err}"
    _project, ensaio, _n = names(form, api)
    project = (api.project_folder_name(form.date, form.name) if form.novo
               else {p.lower(): p for p in form.known_projects}[form.project.strip().lower()])
    plan = api.IngestPlan(source=form.card_source, roots=roots, project=project, ensaio=ensaio,
                          novo=form.novo, previstos=previstos)
    return plan, warns


def evaluate(form: IngestForm, api=_ingest) -> IngestProposal:
    """Valida o formulário, relê o cartão e confere os destinos. NÃO copia nada."""
    plan, extra = build_plan(form, api)
    if plan is None:
        return IngestProposal("invalid", extra)
    files = api.scan_source(plan.source)
    card_text = CardInfo(len(files), sum(s for _r, s, _m in files), None).text
    errors, warnings = api.check_plan(plan, files)
    if errors:
        return IngestProposal("blocked", "Nada foi copiado.\n\n" + "\n\n".join(errors), card_text=card_text)
    total = sum(s for _r, s, _m in files)
    summary = (f"CARTÃO\n  {plan.source}  |  {len(files)} arquivos  |  {total / 1024 ** 3:.2f} GB\n\n"
               f"PROJETO\n  {plan.project}\n  {plan.ensaio}\n\nDESTINOS\n  "
               + "\n  ".join(plan.raw_dirs()) + "\n\nIniciar a cópia?")
    return IngestProposal("ready", warnings=tuple(list(extra) + list(warnings)), summary=summary, plan=plan,
                          files=tuple(files), card_text=card_text)


def run_safely(plan, files, progress=None, cancelled=None, on_log=None, api=_ingest):
    """Executa a ingestão; qualquer exceção vira um IngestResult com a mensagem de segurança (cartão intacto)."""
    try:
        return api.run_ingest(plan, list(files), progress=progress, cancelled=cancelled, on_log=on_log)
    except Exception as exc:
        return api.IngestResult(
            message=f"Ocorreu um erro e o processo foi interrompido:\n\n{type(exc).__name__}: {exc}\n\n"
                    "Nenhum arquivo foi apagado. O cartão está intacto. NÃO formate o cartão.",
            ssd_ensaio=plan.ensaio_dirs()[0], ssd_raw=plan.raw_dirs()[0])


def summarize(res, api=_ingest) -> IngestSummary:
    """Mensagem final de uma ingestão. `res` None = a tarefa terminou sem devolver nada (vira erro visível)."""
    if res is None:
        res = api.IngestResult(ok=False, message="A ingestão terminou sem devolver resultado. "
                                                 "Confira as pastas e o log.")
    if res.ok:
        level, title = "info", "Ingestão concluída"
        text = (f"{res.message}\n\nDuração: {fmt_eta(res.seconds)}\n\n"
                "Nada foi apagado do cartão. Use \"Ejetar cartão\" quando quiser.")
    elif res.cancelled:
        level, title, text = "info", "Ingestão cancelada", res.message
    else:
        level, title, text = "error", "Ingestão com problema", res.message
    return IngestSummary(res.ok, res.cancelled, res.ssd_ok, res.message, res.ssd_raw, res.ssd_ensaio, level, title, text)


def eject_card(card, api=_ingest):
    return api.eject(card.drive) if card else (False, "nenhum cartão detectado.")
