"""Regras do "Finalizar curadoria" (Python PURO, sem Qt): o que validar, quando recusar, o que perguntar, o que executar
e como resumir o resultado. O diálogo (app/finalize.py) só coleta `FinalizeOptions` e mostra o que estas funções decidem;
o orquestrador (app/orchestrator.py) hospeda a execução (estado ORGANIZING). Uma automação usa as mesmas funções:

    proposal = evaluate(scanned, FinalizeOptions(mode="move", dest=r"D:\\Ensaios\\2026-12-07"))
    if proposal.ready: result = proposal.task(progress, cancelled, db); print(summarize(result, ...).text)
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Callable, Optional

from . import organizer as _organizer
from . import xmp_writer as _xmp
from .config import RAW_FOLDER_NAME, REJECTED_FOLDER, SELECTED_FOLDER


@dataclass(frozen=True)
class FinalizeOptions:
    mode: str = "xmp"                    # xmp | move | copy
    dest: str = ""                       # pasta do ensaio (move/copy)
    include_pending: bool = False        # xmp: gravar também as pendentes
    overwrite_existing: bool = False     # xmp: sobrescrever nota/etiqueta já existentes


@dataclass(frozen=True)
class Proposal:
    """Resultado de `evaluate`. `ready` = falta só a confirmação da usuária (title/text são a pergunta)."""
    status: str                          # ready | invalid_destination | nothing | no_space | busy
    level: str                           # confirm | warning | info | error  (como a interface deve apresentar)
    title: str
    text: str
    kind: str = ""                       # xmp | move | copy
    dest_root: str = ""
    task: Optional[Callable] = None      # task(progress, cancelled, db) -> dict; só quando ready

    @property
    def ready(self) -> bool:
        return self.status == "ready"


@dataclass(frozen=True)
class Summary:
    ok: bool                             # False = a tarefa terminou com erro
    text: str
    organized: bool = False              # arquivos foram movidos/copiados: a pasta precisa ser relida
    open_folder: bool = False            # faz sentido oferecer "Abrir pasta"


def gb(n) -> str:
    return f"{n / 1024 ** 3:.2f} GB"


def decision_counts(scanned) -> dict:
    count = {"Aprovada": 0, "Rejeitada": 0, "Pendente": 0}
    for r in scanned:
        d = r.get("decision", "Pendente")
        count[d] = count.get(d, 0) + 1
    return count


def unverified_text(scanned) -> str:
    """Decisões que NÃO sabemos se foram suas: automáticas ou de versões antigas (origem não verificável)."""
    decided = [r for r in scanned if r.get("decision") in ("Aprovada", "Rejeitada")]
    a = sum(1 for r in decided if r.get("decision_source") == "auto")
    l = sum(1 for r in decided if r.get("decision_source") == "legacy")
    parts = []
    if a:
        parts.append(f"{a} vieram da auto-triagem e não foram revisadas por você")
    if l:
        parts.append(f"{l} são de versões antigas, com origem não verificável (podem ter vindo da IA)")
    return "Atenção: " + "; ".join(parts) + "." if parts else ""


def evaluate(scanned, options: FinalizeOptions, organizer_api=_organizer, xmp_api=_xmp) -> Proposal:
    """Valida, simula e monta a pergunta de confirmação. NÃO altera nada em disco (o XMP roda em dry_run)."""
    if options.mode == "xmp":
        return _evaluate_xmp(scanned, options, xmp_api)
    err = organizer_api.validate_destination(options.dest)
    if err:
        return Proposal("invalid_destination", "warning", "Destino inválido", f"Destino: {err}")
    plan = organizer_api.build_plan(scanned, options.dest, options.mode)
    if not plan["entries"]:
        return Proposal("nothing", "info", "Finalizar curadoria",
                        "Não há nada para organizar: nenhuma foto aprovada ou reprovada fora do "
                        f"lugar ({plan['already']} já estão nas pastas certas, {plan['pending']} pendentes).")
    if plan["bytes_needed"]:
        try:
            free = organizer_api.free_space(options.dest)
        except OSError:
            free = None
        if free is not None and free < plan["bytes_needed"] * 1.05:
            return Proposal("no_space", "error", "Espaço insuficiente",
                            f"Necessário: {gb(plan['bytes_needed'] * 1.05)}\nLivre: {gb(free)}")
    extra = ""
    if plan["bytes_needed"] and options.mode == "move":
        extra = (f"\nO destino está em outro disco: {gb(plan['bytes_needed'])} serão copiados, "
                 "conferidos por SHA-256 e só então removidos da origem.")
    if plan["missing"]:
        extra += f"\n{len(plan['missing'])} arquivo(s) não foram encontrados e serão ignorados."
    warn = unverified_text(scanned)
    if warn:
        extra += "\n" + warn
    verb = "MOVER" if options.mode == "move" else "COPIAR"
    text = (f"{verb} {plan['n_files']} arquivos ({plan['n_selected']} fotos aprovadas, "
            f"{plan['n_rejected']} reprovadas)?\n\n"
            f"Selecionadas: {os.path.join(plan['dest_root'], RAW_FOLDER_NAME, SELECTED_FOLDER)}\n"
            f"Reprovadas: {os.path.join(plan['dest_root'], RAW_FOLDER_NAME, REJECTED_FOLDER)}\n"
            f"Pendentes ({plan['pending']}) não serão tocadas.{extra}\n\n"
            "Você poderá desfazer depois (botão \"Desfazer última organização\").")
    return Proposal("ready", "confirm", "Confirmar", text, kind=options.mode, dest_root=plan["dest_root"],
                    task=lambda progress, cancelled, db: organizer_api.execute(plan, progress, cancelled, db))


def _evaluate_xmp(scanned, options, xmp_api) -> Proposal:
    opts = {"include_pending": options.include_pending, "overwrite_existing": options.overwrite_existing}
    dry = xmp_api.export_xmp_batch(scanned, dry_run=True, **opts)          # simulação: nada é gravado
    if not (dry["created"] or dry["updated"]):
        detail = ""
        if dry["skipped_existing"]:
            detail += f"\n{dry['skipped_existing']} já têm nota/etiqueta e foram mantidas."
        if dry["unsupported"]:
            detail += f"\n{len(dry['unsupported'])} sidecars em formato que não consigo ler com certeza foram pulados."
        return Proposal("nothing", "info", "Gravar XMP", "Nada para gravar." + detail, kind="xmp")
    lines = [f"Criar {dry['created']} e atualizar {dry['updated']} sidecars .xmp.",
             f"Mantidos como estão (já têm nota/etiqueta): {dry['skipped_existing']}",
             f"Pulados por segurança (formato incomum/ilegível): {len(dry['unsupported'])}",
             f"Pendentes não gravadas: {dry['skipped_pending']}"]
    if dry["jpeg_only"]:
        lines.append(f"{dry['jpeg_only']} fotos só-JPEG não recebem .xmp: o Lightroom Classic só lê sidecar "
                     "de RAW (nos JPEG ele lê os metadados de dentro do arquivo, que o app não altera).")
    if dry["errors"]:
        lines.append(f"Erros na simulação: {len(dry['errors'])} (ex.: {dry['errors'][0]})")
    warn = unverified_text(scanned)
    if warn:
        lines.append(warn)
    lines.append("\nUma cópia de cada sidecar existente é guardada e você poderá desfazer "
                 "(botão \"Desfazer última organização\").")
    lines.append("Grave ANTES de importar no Lightroom. Em fotos já no catálogo, não use Read Metadata from "
                 "File se elas tiverem edições (ele substitui as edições do catálogo).")
    lines.append('Ao excluir rejeitadas no Lightroom escolha "Remover do catálogo" (não "Excluir do disco").')
    return Proposal("ready", "confirm", "Confirmar gravação de .xmp", "\n".join(lines), kind="xmp",
                    task=lambda progress, cancelled, db: {
                        "xmp": xmp_api.export_xmp_batch(scanned, progress_cb=progress, cancelled=cancelled, **opts)})


def summarize(result: Optional[dict], kind: str = "", dest_root: str = "") -> Summary:
    """Texto final de uma execução. `result` None = a tarefa terminou sem devolver nada (vira erro visível)."""
    if result is None:
        result = {"error": "A tarefa terminou sem devolver resultado. Confira as pastas e o registro."}
    if "error" in result:
        return Summary(False, f"Erro: {result['error']}")
    if "xmp" in result:
        x = result["xmp"]
        msg = f"Concluído: {x['created']} sidecars criados, {x['updated']} atualizados."
        if x["skipped_existing"]:
            msg += f"\n{x['skipped_existing']} mantidos (já tinham nota/etiqueta)."
        if x["unsupported"]:
            msg += f"\n{len(x['unsupported'])} pulados, NÃO alterados:\n" + "\n".join(x["unsupported"][:6])
        if x["errors"]:
            msg += f"\n{len(x['errors'])} erro(s):\n" + "\n".join(x["errors"][:6])
        if x["journal"]:
            msg += "\nPara desfazer: botão \"Desfazer última organização\"."
        if x.get("journal_error"):
            msg += (f"\n\nATENÇÃO: não consegui gravar o diário de desfazer ({x['journal_error']}). O registro de "
                    "intenção foi mantido e o diário será reconstruído na próxima abertura do programa.")
        return Summary(True, msg)
    msg = f"Concluído: {result['done']} fotos organizadas."
    if result["failed"]:
        note = ""
        if result.get("stranded"):
            note = (f"{result['stranded']} foto(s) ficaram SEPARADAS; use \"Desfazer última organização\" "
                    "depois de liberar os arquivos")
        elif not any("fora do lugar" in m or "DUPLICADO" in m for m in result["failed"]):
            note = "nada ficou pela metade"
        msg += (f"\n{len(result['failed'])} falha(s)" + (f" ({note})" if note else "") + ":\n"
                + "\n".join(result["failed"][:8]))
    if result.get("journal_error"):
        msg += (f"\n\nATENÇÃO: não consegui gravar o diário de desfazer ({result['journal_error']}). Os arquivos "
                "JÁ foram movidos. O registro de intenção foi mantido: feche e abra o programa para reconstruir o "
                "diário antes de usar \"Desfazer\".")
    msg += f"\nRegistro: {os.path.join(dest_root, 'curadoria_log.txt')}"
    return Summary(True, msg, organized=bool(result["done"] or result.get("stranded")),
                   open_folder=True)
