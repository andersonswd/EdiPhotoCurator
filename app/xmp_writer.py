"""
Sidecars XMP para o Lightroom — modo conservador.

Regras (0.9.1):
 - NUNCA substitui um sidecar existente que não consiga ler com certeza
   (vazio, XML quebrado, UTF-16, formato incomum): ele é pulado e listado;
 - edita só xmp:Rating / xmp:Label, preservando o restante do arquivo byte a byte
   (prefixos de namespace, edições do Lightroom, palavras-chave);
 - depois de editar, confere semanticamente que NADA além de Rating/Label mudou;
 - grava de forma atômica (arquivo temporário + os.replace) e, logo antes de substituir, confere de novo
   que o sidecar continua igual ao que foi lido (se o Lightroom mexeu nele nesse intervalo, NÃO grava);
 - lê XML com defusedxml quando disponível e nunca aceita DOCTYPE/ENTITY (XMP não usa);
 - guarda cópia do sidecar original e um diário (JSON) para DESFAZER;
 - por padrão NÃO grava em fotos pendentes e NÃO sobrescreve nota/etiqueta que já existam;
 - 0.12: registro de intenção (.xwal, fsync) ANTES de cada troca de sidecar. Se o programa/Windows cair no meio do lote,
   `recover_wals` reconstrói o diário conferindo o estado real de cada sidecar e o DESFAZER continua possível (antes o
   diário só era gravado no fim: queda no meio = sidecars alterados sem como desfazer);
 - 0.12: o desfazer pode ser repetido e, se cancelado no meio, mantém o diário.
"""
import hashlib
import json
import logging
import os
import re
import shutil
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

from . import fsutil
from .config import JOURNAL_DIR, XMP_BACKUP_DIR
from .timing import log_event, traced

log = logging.getLogger(__name__)

try:
    from defusedxml.ElementTree import fromstring as _defused_fromstring
except ImportError:                      # defusedxml é recomendado (requirements.txt), não obrigatório
    _defused_fromstring = None
_DTD = re.compile(r"<!\s*(DOCTYPE|ENTITY)", re.I)

NS_XMP = "http://ns.adobe.com/xap/1.0/"
NS_XMPDM = "http://ns.adobe.com/xmp/1.0/DynamicMedia/"
_NS = {"xmp": NS_XMP, "xmpDM": NS_XMPDM}
_CLARK = {f"{pfx}:{name}": f"{{{uri}}}{name}"
          for pfx, uri, names in (("xmp", NS_XMP, ("Rating", "Label")), ("xmpDM", NS_XMPDM, ("pick", "good")))
          for name in names}
_OURS = set(_CLARK.values())

# Como o Lightroom Classic (13.2+) guarda cada estado:
#   Rejeitada -> bandeira "rejeitada": xmpDM:pick="-1" + xmpDM:good="false" (+ etiqueta vermelha).
#                NÃO usamos xmp:Rating=-1: é convenção do Bridge, o Lightroom não a usa como rejeição.
#   Aprovada  -> bandeira "pick": xmpDM:pick="1" + xmpDM:good="true", 4 estrelas, etiqueta verde.
#   Pendente  -> (só com opção) 2 estrelas + etiqueta amarela, sem bandeira.
DECISION_ATTRS = {
    "Aprovada": {"xmp:Rating": "4", "xmp:Label": "Green", "xmpDM:pick": "1", "xmpDM:good": "true"},
    "Rejeitada": {"xmp:Label": "Red", "xmpDM:pick": "-1", "xmpDM:good": "false"},
    "Pendente": {"xmp:Rating": "2", "xmp:Label": "Yellow"},
}

_ORDER = ("xmp:Rating", "xmp:Label", "xmpDM:pick", "xmpDM:good")

NEW_TEMPLATE = """<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="EdiPhotoCurator">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
    xmlns:xmp="http://ns.adobe.com/xap/1.0/"
    xmlns:xmpDM="http://ns.adobe.com/xmp/1.0/DynamicMedia/"
{attrs}/>
 </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>
"""

_XMPMETA = re.compile(r"<(?:[\w.-]+:)?xmpmeta\b.*?</(?:[\w.-]+:)?xmpmeta>", re.S)
_DESC_OPEN = re.compile(r"<(?:[\w.-]+:)?Description\b[^>]*?/?>", re.S)


def _decl(uri):
    return re.compile(r'xmlns:([\w.-]+)\s*=\s*"' + re.escape(uri) + '"')


def sidecar_path_for(rec) -> Path:
    base = rec.get("raw_path") or rec.get("jpeg_path") or rec.get("analysis_path")
    return Path(base).with_suffix(".xmp")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fromstring(xml_text):
    """Parse que rejeita DOCTYPE/ENTITY (expansão de entidades, XXE). Erros viram ET.ParseError."""
    if _DTD.search(xml_text):
        raise ET.ParseError("DOCTYPE/ENTITY não é permitido em XMP")
    try:
        return (_defused_fromstring or ET.fromstring)(xml_text)
    except ET.ParseError:
        raise
    except ValueError as exc:            # exceções do defusedxml (DefusedXmlException é ValueError)
        raise ET.ParseError(str(exc))


def _signature(xml_text):
    """Tudo que importa semanticamente, EXCETO os 4 atributos que gravamos."""
    root = _fromstring(xml_text)
    sig = []
    for el in root.iter():
        attrs = tuple(sorted((k, v) for k, v in el.attrib.items() if k not in _OURS))
        sig.append((el.tag, attrs, (el.text or "").strip(), (el.tail or "").strip()))
    return sig


def _current_values(xml_text):
    """-> ({'xmp:Rating': '5', ...}, element_form: bool)"""
    root = _fromstring(xml_text)
    values, element_form = {}, False
    for el in root.iter():
        if el.tag in _OURS:
            element_form = True
        for name, clark in _CLARK.items():
            if el.attrib.get(clark) is not None:
                values[name] = el.attrib[clark]
    return values, element_form


def _has_existing(values):
    return (values.get("xmp:Rating") not in (None, "", "0") or bool(values.get("xmp:Label"))
            or values.get("xmpDM:pick") not in (None, "", "0"))


def _edit_text(text, attrs, overwrite_existing):
    """Retorna (novo_texto | None, status, detalhe). Só edita os atributos de `attrs`."""
    m = _XMPMETA.search(text)
    if not m:
        return None, "unsupported", "bloco xmpmeta não encontrado"
    block = m.group(0)
    try:
        values, element_form = _current_values(block)
    except ET.ParseError as exc:
        return None, "unsupported", f"XML inválido ({exc})"
    if element_form:
        return None, "unsupported", "nota/etiqueta/bandeira gravadas como elemento (formato incomum)"
    if _has_existing(values) and not overwrite_existing:
        shown = ", ".join(f"{k.split(':')[1]}={v}" for k, v in values.items() if v not in ("", "0"))
        return None, "skipped_existing", f"já tem {shown}"

    tags = list(_DESC_OPEN.finditer(block))
    if not tags:
        return None, "unsupported", "nenhum rdf:Description"
    prefixes, add_ns = {}, ""
    for default_pfx, uri in _NS.items():
        d = _decl(uri).search(block)
        if d:
            prefixes[default_pfx] = d.group(1)
        else:
            if re.search(rf"xmlns:{default_pfx}\s*=", block):
                return None, "unsupported", f"prefixo {default_pfx} já usado para outro namespace"
            prefixes[default_pfx] = default_pfx
            add_ns += f' xmlns:{default_pfx}="{uri}"'

    def has_ours(t):
        return any(re.search(rf"\b{re.escape(prefixes[n.split(':')[0]])}:{n.split(':')[1]}\s*=", t)
                   for n in _CLARK)

    target = next((t for t in tags if has_ours(t.group(0))), tags[0])
    tag = target.group(0)
    if add_ns:
        tag = re.sub(r"^(<[\w.:-]+)", lambda mm: mm.group(1) + add_ns, tag, count=1)

    def set_attr(t, qname, value):
        dflt, local = qname.split(":")
        pfx = prefixes[dflt]
        pat = re.compile(rf'(\b{re.escape(pfx)}:{local}\s*=\s*")[^"]*(")')
        if pat.search(t):
            return pat.sub(lambda mm: mm.group(1) + value + mm.group(2), t, count=1)
        close = "/>" if t.endswith("/>") else ">"
        return f'{t[:-len(close)].rstrip()} {pfx}:{local}="{value}"{close}'

    new_tag = tag
    for qname in _ORDER:
        if qname in attrs:
            new_tag = set_attr(new_tag, qname, attrs[qname])
    new_block = block[:target.start()] + new_tag + block[target.end():]
    try:
        if _signature(new_block) != _signature(block):
            return None, "unsupported", "a conferência semântica detectou outra mudança além dos campos gravados"
        new_values, _ = _current_values(new_block)
        if any(new_values.get(k) != v for k, v in attrs.items()):
            return None, "unsupported", "a edição não produziu o valor esperado"
    except ET.ParseError as exc:
        return None, "unsupported", f"resultado inválido ({exc})"
    return text[:m.start()] + new_block + text[m.end():], "update", ""


def _read_text(path: Path):
    """-> (texto, sha256 dos bytes lidos). O hash permite detectar mudança antes de gravar."""
    data = path.read_bytes()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        raise UnicodeError("codificação UTF-16 não suportada")
    return data.decode("utf-8"), _sha256(data)


def _plan_one(rec, include_pending, overwrite_existing):
    decision = rec.get("decision", "Pendente")
    path = sidecar_path_for(rec)
    if decision == "Pendente" and not include_pending:
        return {"path": path, "status": "skipped_pending"}
    if not rec.get("raw_path"):
        # O Lightroom Classic só lê sidecar .xmp de RAW; em JPEG/TIFF/PNG ele lê apenas o que está
        # DENTRO do arquivo. Gravar .xmp para JPEG não teria efeito (e não alteramos seus JPEGs).
        return {"path": path, "status": "skipped_jpeg"}
    attrs = DECISION_ATTRS.get(decision)
    if attrs is None:
        return {"path": path, "status": "skipped_pending"}
    if not path.exists():
        lines = "".join(f'    {q}="{attrs[q]}"\n' for q in _ORDER if q in attrs).rstrip("\n")
        return {"path": path, "status": "create", "text": NEW_TEMPLATE.format(attrs=lines), "expect_absent": True}
    try:
        text, sha_read = _read_text(path)
    except (UnicodeError, OSError) as exc:
        return {"path": path, "status": "unsupported", "detail": str(exc)}
    new_text, status, detail = _edit_text(text, attrs, overwrite_existing)
    return {"path": path, "status": status, "detail": detail, "text": new_text, "sha_read": sha_read}


def _write_atomic(path: Path, new_text: str, backup_dir: Path, expect_sha=None, expect_absent=False,
                  on_intent=None):
    """expect_sha / expect_absent: estado do sidecar quando foi LIDO; se mudou, aborta sem gravar.
    `on_intent(info)` é chamado com a cópia de segurança JÁ no disco e imediatamente ANTES da troca."""
    def still_same():
        if expect_absent and path.exists():
            raise OSError("o sidecar apareceu durante a operação (Lightroom?); nada foi alterado")
        if expect_sha is not None and (not path.exists() or _sha256(path.read_bytes()) != expect_sha):
            raise OSError("o sidecar mudou durante a operação (Lightroom?); nada foi alterado")

    still_same()
    existed = path.exists()
    backup = None
    if existed:
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / f"{hashlib.sha1(str(path).lower().encode()).hexdigest()[:10]}_{path.name}"
        shutil.copy2(path, backup)
        if backup.read_bytes() != path.read_bytes():
            raise OSError("a cópia de segurança não confere; nada foi alterado")
        fsutil.fsync_file(backup)             # a cópia precisa sobreviver a uma queda logo após a troca
    data = new_text.encode("utf-8")
    tmp = path.with_name(path.name + ".curator-tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        still_same()                      # última conferência, o mais perto possível da troca
        if on_intent:
            on_intent({"path": str(path), "action": "updated" if existed else "created",
                       "backup": str(backup) if backup else None, "sha_before": expect_sha,
                       "sha_after": _sha256(data)})
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    fsutil.fsync_dir(path.parent)
    return {"path": str(path), "action": "updated" if existed else "created",
            "backup": str(backup) if backup else None, "sha_before": expect_sha, "sha_after": _sha256(data)}


@traced("xmp.export", args=lambda records, *a, dry_run=False, **k: {"records": len(records), "dry_run": dry_run},
        level=lambda records, *a, dry_run=False, **k: 10 if dry_run else 20,      # prévia (dry_run) só em DEBUG
        result=lambda r: {"created": r["created"], "updated": r["updated"], "errors": len(r["errors"]),
                          "unsupported": len(r["unsupported"])})
def export_xmp_batch(records, include_pending=False, overwrite_existing=False,
                     progress_cb=None, cancelled=None, dry_run=False,
                     journal_dir=JOURNAL_DIR, backup_root=XMP_BACKUP_DIR):
    """
    Retorna dict: created, updated, skipped_existing, skipped_pending, jpeg_only,
    unsupported [str], errors [str], journal (caminho | None), dry_run.
    Com dry_run=True não escreve nada (usado no resumo antes de confirmar).
    """
    out = {"created": 0, "updated": 0, "skipped_existing": 0, "skipped_pending": 0,
           "jpeg_only": 0, "unsupported": [], "errors": [], "journal": None, "journal_error": None,
           "dry_run": dry_run}
    # jpeg_only = fotos só-JPEG PULADAS (o Lightroom Classic não lê sidecar de JPEG)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    backup_dir = Path(backup_root) / stamp
    entries = []
    wal = None
    created_iso = datetime.now().isoformat(timespec="seconds")

    def on_intent(info):                  # cria o registro de intenção só quando há algo a gravar
        nonlocal wal
        if wal is None:
            wal = fsutil.IntentLog(Path(journal_dir) / f"{stamp}_xmp.xwal", {"kind": "xmp", "created": created_iso})
        wal.intent(info)

    total = len(records)
    try:
        for idx, rec in enumerate(records, start=1):
            if cancelled and cancelled():
                break
            name = rec.get("display_name") or Path(sidecar_path_for(rec)).stem
            try:
                res = _plan_one(rec, include_pending, overwrite_existing)
                st = res["status"]
                if st == "skipped_pending":
                    out["skipped_pending"] += 1
                elif st == "skipped_jpeg":
                    out["jpeg_only"] += 1
                elif st == "skipped_existing":
                    out["skipped_existing"] += 1
                elif st == "unsupported":
                    out["unsupported"].append(f'{res["path"].name}: {res.get("detail", "")}')
                else:
                    if not dry_run:
                        entries.append(_write_atomic(res["path"], res["text"], backup_dir,
                                                     expect_sha=res.get("sha_read"),
                                                     expect_absent=bool(res.get("expect_absent")),
                                                     on_intent=on_intent))
                    out["created" if st == "create" else "updated"] += 1
            except Exception as exc:
                out["errors"].append(f"{name}: {type(exc).__name__}: {exc}")
            if progress_cb and (idx % 25 == 0 or idx == total):
                progress_cb(idx, total, name)

        if entries:
            path = Path(journal_dir) / f"{stamp}_xmp.json"
            try:
                fsutil.atomic_write_json(path, {"kind": "xmp", "mode": "xmp", "created": created_iso,
                                                "entries": entries}, indent=1)
                out["journal"] = str(path)
            except Exception as exc:      # 0.12: nunca esconder; o .xwal fica e a recuperação refaz o diário
                out["journal_error"] = f"{type(exc).__name__}: {exc}"
                log_event(log, "xmp.journal_failed", logging.ERROR, error=type(exc).__name__, entries=len(entries))
    finally:
        if wal is not None:
            if out["journal"]:
                wal.discard()             # diário completo e gravado: o registro de intenção cumpriu o papel
            else:
                wal.close()               # exceção ou falha ao gravar o diário: o .xwal é a única prova
    return out


def recover_wals(journal_dir=JOURNAL_DIR):
    """Reconstrói o diário de gravações de .xmp interrompidas (queda no meio do lote). Para cada intenção confere o
    estado REAL do sidecar: igual ao gravado = aplicada (entra no diário); igual ao de antes/ausente = a queda foi antes
    da troca (nada a fazer); qualquer outro = alguém mexeu (Lightroom?): não é tocado e fica em `errors`.
    -> {recovered, journals, errors}. Um .xwal que não pôde ser tratado é MANTIDO e a recuperação tenta de novo."""
    out = {"recovered": 0, "journals": [], "errors": []}
    d = Path(journal_dir)
    if not d.is_dir():
        return out
    for wal in sorted(d.glob("*.xwal")):
        try:
            _recover_xmp_wal(wal, out)
        except Exception as exc:
            out["errors"].append(f"{wal.name}: {type(exc).__name__}: {exc}")
    if out["recovered"] or out["errors"]:
        log_event(log, "recovery.xmp", logging.WARNING if out["errors"] else logging.INFO,
                  recovered=out["recovered"], errors=len(out["errors"]))
    return out


def _recover_xmp_wal(wal, out):
    header, intents = fsutil.read_intent_log(wal)
    if intents and header is None:
        raise ValueError("registro de intenção sem cabeçalho legível (mantido para conferência manual)")
    jpath = wal.with_suffix(".json")
    existing, created = [], None
    if jpath.exists():                    # ilegível NÃO é tratado como vazio (reescrever perderia o que já está lá)
        data = json.loads(jpath.read_text(encoding="utf-8"))
        existing, created = list(data.get("entries", [])), data.get("created")
    known = {e.get("path") for e in existing}
    recovered, problems = [], []
    for it in intents:
        path = Path(it["path"])
        if str(path) in known:
            continue
        current = _sha256(path.read_bytes()) if path.exists() else None
        if current is not None and current == it.get("sha_after"):
            recovered.append({k: it.get(k) for k in ("path", "action", "backup", "sha_before", "sha_after")})
        elif (current is None and it.get("action") == "created") or \
                (current is not None and it.get("sha_before") is not None and current == it.get("sha_before")):
            continue                      # a queda foi antes da troca: o sidecar continua como estava
        else:
            problems.append(f"{path.name}: estado inesperado depois da queda (mudado por outro programa?); não mexi")
    out["errors"] += problems
    if recovered:
        fsutil.atomic_write_json(jpath, {"kind": "xmp", "mode": "xmp",
                                         "created": created or (header or {}).get("created"),
                                         "entries": existing + recovered, "recovered": True}, indent=1)
        out["journals"].append(str(jpath))
        out["recovered"] += len(recovered)
    try:
        wal.unlink()
    except OSError:
        pass


@traced("xmp.undo", result=lambda r: {"restored": r.get("restored"), "failed": len(r.get("failed") or []),
                                      "already": r.get("already"), "cancelled": r.get("cancelled")})
def undo_xmp(journal_path, progress=None, cancelled=None):
    """Restaura os sidecars. Só mexe em arquivo que ainda esteja IGUAL ao que gravamos. Pode ser repetido: o que já
    voltou ao estado de antes conta como restaurado. Cancelar no meio mantém o diário (continua depois)."""
    path = Path(journal_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    entries = list(reversed(data["entries"]))
    restored, already, failed, was_cancelled = 0, 0, [], False
    for i, e in enumerate(entries, start=1):
        if cancelled and cancelled():
            was_cancelled = True
            break
        p = Path(e["path"])
        if progress:
            progress(i, len(entries), p.name)
        try:
            if not p.exists():
                if e["action"] == "created":          # criado por nós e já removido (desfazer anterior)
                    already += 1
                    restored += 1
                else:
                    failed.append(f"{p.name}: não existe mais")
                continue
            current = _sha256(p.read_bytes())
            if current != e["sha_after"]:
                backup = Path(e["backup"]) if e.get("backup") else None
                if e["action"] == "updated" and backup is not None and backup.exists() \
                        and current == _sha256(backup.read_bytes()):
                    already += 1                       # já está como antes (desfazer anterior interrompido)
                    restored += 1
                else:
                    failed.append(f"{p.name}: foi modificado depois (Lightroom?) — não mexi")
                continue
            if e["action"] == "created":
                p.unlink()                           # arquivo criado por nós e ainda intacto
            else:
                tmp = p.with_name(p.name + ".curator-tmp")
                try:
                    shutil.copy2(e["backup"], tmp)
                    fsutil.fsync_file(tmp)
                    os.replace(tmp, p)
                finally:
                    if tmp.exists():
                        try:
                            tmp.unlink()
                        except OSError:
                            pass
            restored += 1
        except Exception as exc:
            failed.append(f"{p.name}: {exc}")
    if not failed and not was_cancelled:
        os.replace(path, path.with_suffix(".undone.json"))
        fsutil.fsync_dir(path.parent)
    out = {"restored": restored, "failed": failed}
    if already:
        out["already"] = already
    if was_cancelled:
        out["cancelled"] = True
    return out
