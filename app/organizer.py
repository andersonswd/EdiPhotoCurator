"""
Organização final da curadoria (sem Qt).

  <destino>\\01 RAW\\Selecionadas   <- fotos aprovadas (RAW + JPEG + .xmp juntos)
  <destino>\\01 RAW\\Reprovadas     <- fotos rejeitadas
  Pendentes: ficam onde estão.

Regras de segurança (mesma filosofia do script de ingestão):
- nunca sobrescreve: se o nome já existir no destino, o par recebe sufixo _2, _3...
- mover no mesmo disco = renomear (atômico, não copia nada);
- mover entre discos = copiar, conferir SHA-256 e só então apagar o original;
- RAW e JPEG de uma mesma foto andam juntos: se um falhar, o outro volta;
- cada execução gera um diário (JSON) que permite DESFAZER;
- 0.10.9: antes de mover cada foto, a intenção é gravada num arquivo .wal (com fsync). Se o programa ou
  o Windows cair no meio, `recover_journals` reconstrói o diário e o DESFAZER continua possível.
- 0.12: diários gravados com fsync (queda de energia não deixa diário vazio); falha ao gravar o diário NUNCA apaga o
  .wal e é informada (`journal_error`); a recuperação também CONSERTA o banco quando o commit se perdeu (`healed`) e
  remove `.part` órfãos; o desfazer pode ser repetido (idempotente) e faz commit periódico.
"""
import errno
import hashlib
import json
import logging
import os
import shutil
from datetime import datetime
from pathlib import Path

from . import fsutil
from .config import JOURNAL_DIR, RAW_FOLDER_NAME, REJECTED_FOLDER, SELECTED_FOLDER
from .timing import log_event, traced

log = logging.getLogger(__name__)

CATEGORY_BY_DECISION = {"Aprovada": SELECTED_FOLDER, "Rejeitada": REJECTED_FOLDER}
SIDECAR_EXTS = (".xmp",)
_INVALID = set('<>:"|?*')


# ------------------------------------------------------------------ destino
def default_destination_root(folder):
    """Se a pasta aberta está dentro de '01 RAW', o destino padrão é o ensaio (pai de '01 RAW')."""
    p = Path(folder)
    for cand in (p, *p.parents):
        if cand.name.lower() == RAW_FOLDER_NAME.lower():
            return str(cand.parent)
    return str(p)


def validate_destination(path):
    if not path or not path.strip():
        return "informe a pasta de destino."
    p = Path(path.strip().strip('"'))
    if not p.is_absolute():
        return "use um caminho completo com letra de disco (ex: D:\\AA Fotos Edilaine\\...)."
    for part in p.parts[1:]:
        if any(ch in _INVALID for ch in part):
            return "o caminho contém caracteres inválidos."
        if part.endswith(".") or part.endswith(" "):
            return "nenhuma pasta pode terminar com ponto ou espaço."
    if not Path(p.anchor).exists():
        return f"o disco {p.anchor} não foi encontrado."
    return None


def ensure_structure(dest_root):
    for name in (SELECTED_FOLDER, REJECTED_FOLDER):
        (Path(dest_root) / RAW_FOLDER_NAME / name).mkdir(parents=True, exist_ok=True)


def _existing_ancestor(path):
    p = Path(os.path.abspath(path))
    while not p.exists() and p != p.parent:
        p = p.parent
    return p


def _volume(path):
    try:
        return os.stat(_existing_ancestor(path)).st_dev
    except OSError:
        return None


def free_space(path):
    return shutil.disk_usage(_existing_ancestor(path)).free


# -------------------------------------------------------------------- plano
def build_plan(scanned, dest_root, mode="move"):
    """scanned: registros do scanner com 'decision'. Não altera nada em disco."""
    dest_root = Path(dest_root)
    entries, missing = [], []
    pending = already = 0
    taken = set()
    for rec in scanned:
        cat = CATEGORY_BY_DECISION.get(rec.get("decision"))
        if cat is None:
            pending += 1
            continue
        dest_dir = dest_root / RAW_FOLDER_NAME / cat
        srcs = []
        for k in ("raw_path", "jpeg_path"):
            p = rec.get(k)
            if p:
                (srcs.append(p) if os.path.exists(p) else missing.append(p))
        if not srcs:
            continue
        for p in list(srcs):
            for ext in SIDECAR_EXTS:
                sc = str(Path(p).with_suffix(ext))
                if os.path.exists(sc) and sc not in srcs:
                    srcs.append(sc)
        if all(os.path.normcase(os.path.abspath(Path(s).parent)) ==
               os.path.normcase(os.path.abspath(dest_dir)) for s in srcs):
            already += 1
            continue

        def dests(stem):
            return [dest_dir / (stem + Path(s).suffix) for s in srcs]

        stem, n = rec["stem"], 1
        while any(d.exists() or str(d).lower() in taken for d in dests(stem)):
            n += 1
            stem = f'{rec["stem"]}_{n}'
        ds = dests(stem)
        taken.update(str(d).lower() for d in ds)
        mapping = {s: str(d) for s, d in zip(srcs, ds)}
        new_raw = mapping.get(rec.get("raw_path"))
        new_jpg = mapping.get(rec.get("jpeg_path"))
        entries.append({
            "key_old": rec["key"], "key_new": f"{str(dest_dir).lower()}|{stem.lower()}",
            "stem": stem, "category": cat, "decision": rec["decision"],
            "files": [{"src": s, "dst": mapping[s]} for s in srcs],
            "old": {"raw_path": rec.get("raw_path"), "jpeg_path": rec.get("jpeg_path"),
                    "analysis_path": rec.get("analysis_path"), "stem": rec["stem"]},
            "new": {"raw_path": new_raw, "jpeg_path": new_jpg,
                    "analysis_path": new_jpg or new_raw},
        })

    n_files = sum(len(e["files"]) for e in entries)
    bytes_needed = 0
    for e in entries:
        for f in e["files"]:
            if mode == "copy" or _volume(f["src"]) != _volume(f["dst"]):
                try:
                    bytes_needed += os.path.getsize(f["src"])
                except OSError:
                    pass
    return {
        "dest_root": str(dest_root), "mode": mode, "entries": entries,
        "n_selected": sum(1 for e in entries if e["category"] == SELECTED_FOLDER),
        "n_rejected": sum(1 for e in entries if e["category"] == REJECTED_FOLDER),
        "n_files": n_files, "pending": pending, "already": already,
        "missing": missing, "bytes_needed": bytes_needed,
    }


# ----------------------------------------------------------------- execução
def sha256(path, chunk=4 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(chunk)
            if not block:
                return h.hexdigest()
            h.update(block)


def _cross_device(exc):
    return exc.errno == errno.EXDEV or getattr(exc, "winerror", None) == 17


def _fsync_file(path):
    """Força o conteúdo para o disco (o rename/remove seguinte só vale se a cópia já está gravada)."""
    with open(path, "rb+") as f:
        f.flush()
        os.fsync(f.fileno())


def _silent_remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _finalize_noreplace(tmp, dst):
    """tmp -> dst sem sobrescrever. POSIX: link atômico (falha se dst existir). Windows: checagem logo
    antes do os.replace — sobra uma janela de microssegundos; o plano já garante nomes livres."""
    if os.name != "nt":
        try:
            os.link(tmp, dst)
            os.unlink(tmp)
            return
        except FileExistsError:
            raise
        except OSError:
            pass                      # sistema de arquivos sem hardlink: cai no caminho comum
    if os.path.exists(dst):
        raise FileExistsError(f"já existe: {dst}")
    os.replace(tmp, dst)


def _remove_source(src, dst):
    """Apaga o original de uma movimentação entre discos. Se não der, desfaz a cópia para a foto não ficar em dois
    lugares; `dst` só é apagado com o original ainda presente."""
    try:
        os.remove(src)
    except OSError as exc:
        if not os.path.exists(src):
            return                          # o original já saiu: a movimentação está completa
        try:
            os.remove(dst)
        except OSError:
            raise OSError(f"arquivo DUPLICADO: original em {src} e cópia em {dst} ({exc})") from exc
        raise


def transfer(src, dst, mode="move"):
    """Nunca sobrescreve. Retorna 'rename' ou 'copy'."""
    if os.path.exists(dst):
        raise FileExistsError(f"já existe: {dst}")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if mode == "move":
        try:
            os.rename(src, dst)
            return "rename"
        except OSError as exc:
            if not _cross_device(exc):
                raise
    tmp = dst + ".part"
    try:
        shutil.copy2(src, tmp)
        _fsync_file(tmp)                # gravado no disco ANTES de conferir e de apagar o original
        if sha256(src) != sha256(tmp):
            raise OSError(f"verificação SHA-256 falhou ao copiar {os.path.basename(src)}")
        _finalize_noreplace(tmp, dst)
    except BaseException:
        _silent_remove(tmp)             # não deixa .part órfão (erro, cancelamento, disco cheio)
        raise
    if mode == "move":
        _remove_source(src, dst)    # só depois da cópia conferida e gravada
    return "copy"


def _write_journal(path, journal):
    """Troca atômica E durável (fsync do temporário antes do rename, fsync do diretório depois)."""
    fsutil.atomic_write_text(path, json.dumps(journal, ensure_ascii=False, indent=1))


def _log(dest_root, lines):
    try:
        fsutil.append_line_durable(Path(dest_root) / "curadoria_log.txt", "\n".join(lines) + "\n")
    except OSError as exc:                  # o registro é conveniência: não derruba a organização, mas não some
        log_event(log, "organize.log_not_written", logging.WARNING, error=type(exc).__name__)


class _Wal:
    """Registro de intenção (JSON por linha, fsync a cada linha). Dura mesmo se tudo cair de repente."""

    def __init__(self, path, header):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.f = open(path, "a", encoding="utf-8")
        self._line({"t": "header", **header})
        fsutil.fsync_dir(path.parent)           # o próprio arquivo .wal precisa existir depois de uma queda

    def _line(self, obj):
        self.f.write(json.dumps(obj, ensure_ascii=False) + "\n")
        self.f.flush()
        os.fsync(self.f.fileno())

    def intent(self, entry):
        self._line({"t": "intent", "entry": entry})

    def close(self):
        try:
            self.f.close()
        except OSError:
            pass

    def discard(self):
        self.close()
        _silent_remove(self.path)


def _read_wal(path):
    header, entries = None, []
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                obj = json.loads(line)
            except ValueError:
                break                  # última linha cortada pela queda: ignora
            if not isinstance(obj, dict):
                break
            if obj.get("t") == "header":
                header = obj
            elif obj.get("t") == "intent" and isinstance(obj.get("entry"), dict):
                entries.append(obj["entry"])
    return header, entries


@traced("organize.recover", result=lambda r: {"recovered": r["recovered"], "healed": r["healed"],
                                              "duplicates": len(r["duplicates"]), "errors": len(r["errors"])})
def recover_journals(journal_dir=JOURNAL_DIR, db=None):
    """Reconstrói diários de execuções interrompidas (queda, kill, travamento). Só considera movidos os
    arquivos que de fato estão no destino e já não estão na origem.
    -> {recovered, healed, journals, duplicates, errors}
    `duplicates` = arquivos que existem na origem E no destino (cópia concluída, original não apagado):
    nada se perdeu, mas há duplicata para conferir.
    `healed` (0.12) = fotos que o diário já registrava como movidas mas cujo banco ainda apontava para o lugar antigo
    (o commit do banco não chegou ao disco): o banco foi acertado.
    `errors` = um texto por registro (.wal) que NÃO pôde ser recuperado (ilegível, diário corrompido, falha ao
    gravar). Esse .wal é mantido intacto (nada é apagado nem sobrescrito) e a recuperação tenta de novo na
    próxima abertura; os demais registros seguem normalmente.
    SÓ chamar na partida, com o programa sozinho no ar (remove temporários `.tmp` de gravações interrompidas)."""
    out = {"recovered": 0, "healed": 0, "journals": [], "duplicates": [], "errors": []}
    d = Path(journal_dir)
    if not d.exists():
        return out
    fsutil.sweep_orphans(d, "*.tmp")
    for wal in sorted(d.glob("*.wal")):
        try:
            _recover_one(wal, out, db)
        except Exception as exc:                 # um registro ruim não impede os outros, mas NUNCA passa em silêncio
            out["errors"].append(f"{wal.name}: {type(exc).__name__}: {exc}")
    if db is not None and (out["recovered"] or out["healed"]):
        db.commit()
    return out


def _dst_complete(entry):
    files = entry.get("files") or []
    return bool(files) and all(os.path.exists(f["dst"]) and not os.path.exists(f["src"]) for f in files)


def _relocate(db, entry):
    n = entry["new"]
    return db.relocate(entry["key_old"], entry["key_new"], entry["stem"],
                       n["analysis_path"], n["raw_path"], n["jpeg_path"])


def _recover_one(wal, out, db):
    """Recupera UM .wal. Qualquer exceção sobe (o .wal fica no disco); só é removido depois do diário gravado."""
    header, entries = _read_wal(wal)
    if entries and header is None:
        raise ValueError("registro de intenção sem cabeçalho legível (mantido para conferência manual)")
    jpath = wal.with_suffix(".json")
    existing, created = [], None
    if jpath.exists():
        # Diário existente ilegível NÃO é tratado como vazio: reescrevê-lo perderia o que já estava registrado.
        data = json.loads(jpath.read_text(encoding="utf-8"))
        existing, created = list(data.get("entries", [])), data.get("created")
    known = {e.get("key_old") for e in existing}
    if db is not None:
        # O diário diz "movida", mas o commit do banco pode ter ficado para trás: acerta (idempotente).
        for e in existing:
            if not e.get("partial") and _dst_complete(e) and _relocate(db, e):
                out["healed"] += 1
    recovered, duplicates = [], []
    for entry in entries:
        for f in entry.get("files", []):
            _silent_remove(f["dst"] + ".part")             # cópia entre discos interrompida: sobra do .part
        if entry.get("key_old") in known:
            continue
        files = entry.get("files", [])
        moved = [f for f in files if os.path.exists(f["dst"]) and not os.path.exists(f["src"])]
        duplicates += [f["dst"] for f in files if os.path.exists(f["dst"]) and os.path.exists(f["src"])]
        if not moved:
            continue
        e = dict(entry)
        if len(moved) < len(files):
            e["files"], e["partial"] = moved, True       # par pela metade: desfazer devolve o que saiu
        elif db is not None:
            _relocate(db, e)
        recovered.append(e)
    if db is not None:
        db.commit()                                      # banco no disco ANTES de o .wal desaparecer
    if header and (recovered or existing):
        _write_journal(jpath, {"created": created or header.get("created"), "mode": header.get("mode", "move"),
                               "dest_root": header.get("dest_root"), "entries": existing + recovered,
                               "recovered": True})
        out["journals"].append(str(jpath))
    out["duplicates"] += duplicates
    out["recovered"] += len(recovered)
    _silent_remove(wal)


@traced("organize.run", args=lambda plan, *a, **k: {"mode": plan["mode"], "files": plan["n_files"]},
        result=lambda r: {"done": r["done"], "failed": len(r["failed"])})
def execute(plan, progress=None, cancelled=None, db=None, journal_dir=JOURNAL_DIR):
    mode = plan["mode"]
    ensure_structure(plan["dest_root"])
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    journal_path = Path(journal_dir) / f"{stamp}.json"
    journal = {"created": datetime.now().isoformat(timespec="seconds"), "mode": mode,
               "dest_root": plan["dest_root"], "entries": []}
    log = [f"[{journal['created']}] Organização da curadoria ({mode}) -> {plan['dest_root']}"]
    failed, done_files, journal_error = [], 0, None
    n_stranded = 0              # pares que ficaram separados porque a reversão também falhou
    total = max(plan["n_files"], 1)
    # Só mover pode ser desfeito, então só ele precisa de registro de intenção.
    wal = _Wal(journal_path.with_suffix(".wal"), {"created": journal["created"], "mode": mode,
                                                  "dest_root": plan["dest_root"]}) if mode == "move" else None

    try:
        for entry in plan["entries"]:
            if cancelled and cancelled():
                log.append("Cancelado pelo usuário.")
                break
            moved = []
            if wal is not None:
                wal.intent(entry)          # gravado no disco ANTES de mover qualquer arquivo do par
            try:
                for f in entry["files"]:
                    how = transfer(f["src"], f["dst"], mode)
                    moved.append(f)
                    done_files += 1
                    if progress:
                        progress(done_files, total, os.path.basename(f["dst"]))
                    log.append(f'{mode}/{how}: {f["src"]} -> {f["dst"]}')
            except Exception as exc:
                stranded = []
                for f in reversed(moved):          # desfaz o par parcial
                    try:
                        if mode == "move":
                            transfer(f["dst"], f["src"], "move")
                        elif os.path.exists(f["dst"]):
                            os.remove(f["dst"])    # cópia que nós mesmos criamos
                    except Exception as exc2:
                        log.append(f'ATENÇÃO: não consegui reverter {f["dst"]}: {exc2}')
                        stranded.append(f)
                message = f'{entry["old"]["stem"]}: {exc}'
                if stranded:
                    names = ", ".join(os.path.basename(f["dst"]) for f in stranded)
                    message += f" | ATENÇÃO, arquivo fora do lugar (ficou no destino): {names}"
                    if mode == "move":             # entra no diário para o Desfazer poder devolver
                        journal["entries"].append({**entry, "files": stranded, "partial": True})
                        n_stranded += 1
                failed.append(message)
                log.append(f'FALHA {entry["old"]["stem"]}: {exc}')
                continue
            journal["entries"].append(entry)
            if db is not None and mode == "move":
                n = entry["new"]
                db.relocate(entry["key_old"], entry["key_new"], entry["stem"],
                            n["analysis_path"], n["raw_path"], n["jpeg_path"])
            if len(journal["entries"]) % 25 == 0:
                if db is not None:
                    db.commit()
                try:
                    _write_journal(journal_path, journal)
                except OSError as exc:     # o .wal já registra tudo; a gravação final tenta de novo
                    log_event(logging.getLogger(__name__), "organize.journal_checkpoint_failed",
                              logging.WARNING, error=type(exc).__name__, entries=len(journal["entries"]))
    finally:
        if db is not None:
            db.commit()
        if journal["entries"]:
            try:
                _write_journal(journal_path, journal)
            except Exception as exc:       # 0.12: nunca esconder; o .wal fica e a recuperação refaz o diário
                journal_error = f"{type(exc).__name__}: {exc}"
                log_event(logging.getLogger(__name__), "organize.journal_failed", logging.ERROR,
                          error=type(exc).__name__, entries=len(journal["entries"]))
                log.append(f"ATENÇÃO: não consegui gravar o diário ({journal_error}). O registro de intenção foi "
                           "mantido; na próxima abertura do programa o diário será reconstruído.")
        if wal is not None:
            if journal_error:
                wal.close()                # mantém o .wal (única prova do que foi movido)
            else:
                wal.discard()              # diário completo gravado: o registro de intenção não é mais necessário
        failed.sort(key=lambda m: "fora do lugar" not in m and "DUPLICADO" not in m)
        log.append(f'Concluído: {len(journal["entries"]) - n_stranded} fotos, {len(failed)} falha(s).')
        _log(plan["dest_root"], log)
    return {"done": len(journal["entries"]) - n_stranded, "stranded": n_stranded,
            "failed": failed, "journal_error": journal_error,
            "journal": str(journal_path) if journal["entries"] and not journal_error else None,
            "files": done_files}


# ------------------------------------------------------------------- desfazer
def latest_journal(journal_dir=JOURNAL_DIR):
    d = Path(journal_dir)
    if not d.exists():
        return None
    files = sorted(p for p in d.glob("*.json") if not p.name.endswith(".undone.json"))
    for p in reversed(files):
        try:
            if json.loads(p.read_text(encoding="utf-8")).get("mode") != "copy":
                return p
        except (OSError, ValueError, AttributeError):
            return p                    # ilegível: devolve para o erro aparecer na tela, não ser pulado
    return files[-1] if files else None     # só há cópias: a tela explica que não há o que reverter


def describe_journal(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data


@traced("organize.undo", result=lambda r: {"restored": r.get("restored"), "failed": len(r.get("failed") or []),
                                            "already": r.get("already") or None, "cancelled": r.get("cancelled"),
                                            "error": "error" in r or None})
def undo(journal_path, progress=None, cancelled=None, db=None):
    """Devolve as fotos aos lugares originais. 0.12: pode ser REPETIDO (arquivo que já voltou numa tentativa anterior
    — queda, cancelamento — conta como restaurado e o banco é acertado); o diário só vira `.undone.json` quando TUDO
    foi tratado: cancelar no meio mantém o diário para continuar depois (antes ele era marcado como desfeito)."""
    path = Path(journal_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("mode") != "move":
        return {"error": "Essa organização foi uma CÓPIA: os originais nunca saíram do lugar. "
                         "Nada a desfazer."}
    entries = list(reversed(data["entries"]))
    total = max(sum(len(e["files"]) for e in entries), 1)
    done, failed, restored, already, handled = 0, [], 0, 0, 0
    was_cancelled = False
    log = [f"[{datetime.now().isoformat(timespec='seconds')}] DESFAZER organização de {data['created']}"]
    for entry in entries:
        if cancelled and cancelled():
            was_cancelled = True
            break
        ok = True
        for f in entry["files"]:
            done += 1
            if progress:
                progress(done, total, os.path.basename(f["src"]))
            if not os.path.exists(f["dst"]):
                if os.path.exists(f["src"]):
                    already += 1               # já voltou numa tentativa anterior: nada a mover
                    continue
                failed.append(f'{os.path.basename(f["dst"])}: não está mais no destino')
                ok = False
            elif os.path.exists(f["src"]):
                failed.append(f'{os.path.basename(f["src"])}: já existe um arquivo no lugar original')
                ok = False
            else:
                try:
                    transfer(f["dst"], f["src"], "move")
                    log.append(f'{f["dst"]} -> {f["src"]}')
                except Exception as exc:
                    failed.append(f'{os.path.basename(f["src"])}: {exc}')
                    ok = False
        if ok:
            restored += 1
            if db is not None and not entry.get("partial"):     # par parcial nunca mudou de chave no banco
                o = entry["old"]
                db.relocate(entry["key_new"], entry["key_old"], o["stem"],
                            o["analysis_path"], o["raw_path"], o["jpeg_path"])
        handled += 1
        if db is not None and handled % 25 == 0:
            db.commit()                        # uma queda no meio do desfazer não perde o que já foi acertado
    if db is not None:
        db.commit()
    log.append(f"Restauradas: {restored} fotos, {len(failed)} problema(s)"
               + (f", {already} arquivo(s) já estavam de volta" if already else "")
               + (" (CANCELADO: o diário foi mantido para continuar depois)" if was_cancelled else "") + ".")
    _log(data["dest_root"], log)
    if not failed and not was_cancelled:
        os.replace(path, path.with_suffix(".undone.json"))
        fsutil.fsync_dir(path.parent)
    out = {"restored": restored, "failed": failed}
    if already:
        out["already"] = already
    if was_cancelled:
        out["cancelled"] = True
    return out
