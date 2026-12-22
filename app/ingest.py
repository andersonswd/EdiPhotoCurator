"""
Ingestão do cartão (sem Qt): Cartão -> SSD -> backups, com SHA-256 em cada etapa.

Port do script Ingestao_Fotos.ps1 (v4) para Python. Mesmas regras de segurança:

- O cartão é SOMENTE LIDO. Nada é apagado nem alterado nele.
- Estrutura: <disco>\\<AAAA-MM-DD - Projeto>\\<Ensaio NN - AAAA-MM-DD [- tipo]>\\01 RAW  (+ 02 Exportadas\\Web|Alta)
- Cartão -> SSD (verificado) e SÓ ENTÃO SSD -> cada backup (verificado contra o cartão). Se o SSD falhar, nenhum
  backup é feito.
- Nunca sobrescreve: se a pasta do ensaio já tem arquivos, a ingestão é recusada.
- Cada arquivo é gravado em `.part`, enviado ao disco (fsync) e só então renomeado; `.part` nunca sobra.
- Gera `transacao_log.txt` e `checksums_sha256.txt` em cada ensaio.
- 0.12: cada pasta de ensaio recebe `INGESTAO_INCOMPLETA.txt` ao começar; ele só é removido quando AQUELA pasta foi
  copiada e verificada. Queda de energia, cancelamento ou falha deixam o marcador: o programa avisa ao abrir a pasta e
  ninguém usa por engano um ensaio pela metade. Manifesto, `projeto.txt` e log são gravados de forma durável.

Diferença em relação ao script: o hash do cartão é calculado durante a cópia (uma leitura) e, por padrão, o cartão é
relido depois para conferir (`reread_card`), como o script fazia. Sem robocopy: funciona também fora do Windows.
"""
import ctypes
import hashlib
import logging
import os
import re
import shutil
import subprocess
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import fsutil, organizer
from .config import RAW_FOLDER_NAME
from .timing import log_event, traced

log = logging.getLogger(__name__)

CARD_FOLDER = "DCIM"
STRUCTURE = (RAW_FOLDER_NAME, os.path.join("02 Exportadas", "Web"), os.path.join("02 Exportadas", "Alta"))
LOG_NAME = "transacao_log.txt"
MANIFEST_NAME = "checksums_sha256.txt"
PROJECT_INFO_NAME = "projeto.txt"
INCOMPLETE_MARKER = "INGESTAO_INCOMPLETA.txt"
CHUNK = 4 << 20
SPACE_MARGIN = 1.05          # exige 5% de folga além do tamanho dos arquivos
COPY_ATTEMPTS = 3
_RESERVED = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?$", re.IGNORECASE)
_ENSAIO_RE = re.compile(r"^Ensaio (\d+)")


class IngestCancelled(Exception):
    pass


# ------------------------------------------------------------------ nomes
def validate_name(name):
    """None se o nome serve como nome de pasta; senão, o motivo."""
    if not name or not name.strip():
        return "o nome está vazio."
    if len(name) > 80:
        return "o nome é muito longo (máximo 80 caracteres)."
    if any(c in '\\/:*?"<>|' or ord(c) < 32 for c in name):
        return 'o nome contém caracteres inválidos: \\ / : * ? " < > |'
    if name.endswith(".") or name.endswith(" "):
        return "o nome não pode terminar com ponto ou espaço."
    if _RESERVED.match(name):
        return "esse nome é reservado pelo Windows."
    return None


def project_folder_name(date, name):
    return f"{date} - {name.strip()}"


def ensaio_folder_name(number, date, tipo=""):
    name = f"Ensaio {number:02d} - {date}"
    tipo = (tipo or "").strip()
    return f"{name} - {tipo}" if tipo else name


def next_ensaio(project, roots):
    """(próximo número, legado). Olha TODOS os discos. `legado` = projeto no formato antigo (01 RAW direto)."""
    biggest, legacy = 0, False
    for root in roots:
        proj = Path(root) / project
        if not proj.is_dir():
            continue
        if (proj / RAW_FOLDER_NAME).exists():
            legacy = True
        for d in proj.iterdir():
            m = _ENSAIO_RE.match(d.name) if d.is_dir() else None
            if m:
                biggest = max(biggest, int(m.group(1)))
    return biggest + 1, legacy


def planned_ensaios(project, root):
    """Valor de 'Ensaios previstos' gravado no projeto.txt (0 se não houver)."""
    try:
        text = (Path(root) / project / PROJECT_INFO_NAME).read_text(encoding="utf-8")
        m = re.search(r"Ensaios previstos:\s*(\d+)", text)
        return int(m.group(1)) if m else 0
    except OSError:
        return 0


# ------------------------------------------------------------------ cartões
@dataclass
class Card:
    source: str            # pasta que será copiada (ex.: E:\DCIM)
    drive: str = ""        # "E:" (vazio quando a pasta foi escolhida à mão: não dá para ejetar)
    label: str = ""
    size: int = 0

    def __str__(self):
        extra = f"  -  {self.size / 1024 ** 3:.1f} GB" if self.size else ""
        where = self.drive or self.source
        return f"{where}  {self.label or '(sem nome)'}{extra}"


def manual_card(folder):
    return Card(source=str(folder), drive="", label=Path(folder).name)


def list_cards():
    """Cartões = unidades removíveis com pasta DCIM (Windows). Em outros sistemas, procura em pontos de montagem."""
    cards = []
    if os.name == "nt":
        kernel = ctypes.windll.kernel32
        mask = kernel.GetLogicalDrives()
        for i in range(26):
            if not (mask >> i) & 1:
                continue
            root = f"{chr(65 + i)}:\\"
            if kernel.GetDriveTypeW(root) != 2:      # DRIVE_REMOVABLE
                continue
            src = os.path.join(root, CARD_FOLDER)
            if not os.path.isdir(src):
                continue
            buf = ctypes.create_unicode_buffer(261)
            kernel.GetVolumeInformationW(root, buf, 261, None, None, None, None, 0)
            try:
                size = shutil.disk_usage(root).total
            except OSError:
                size = 0
            cards.append(Card(source=src, drive=f"{chr(65 + i)}:", label=buf.value, size=size))
        return cards
    for base in ("/media", "/run/media", "/Volumes", "/mnt"):
        if not os.path.isdir(base):
            continue
        for first in sorted(Path(base).iterdir()):
            for cand in (first, *(sorted(first.iterdir()) if first.is_dir() else [])):
                if (cand / CARD_FOLDER).is_dir():
                    cards.append(Card(source=str(cand / CARD_FOLDER), label=cand.name))
    return cards


def eject(drive):
    """Ejeta a unidade (Windows). Devolve (ok, mensagem)."""
    if os.name != "nt" or not re.fullmatch(r"[A-Za-z]:", drive or ""):
        return False, "ejetar automaticamente só é possível no Windows com um cartão detectado."
    cmd = f"(New-Object -ComObject Shell.Application).Namespace(17).ParseName('{drive}').InvokeVerb('Eject')"
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", cmd], check=True, timeout=30,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return True, f"Cartão {drive} ejetado."
    except Exception as exc:
        return False, f"não foi possível ejetar automaticamente ({exc}). Use 'Remover com segurança' do Windows."


# ------------------------------------------------------------------ origem
def scan_source(source):
    """[(caminho relativo, tamanho, mtime)] de todos os arquivos. Não segue links/junções."""
    files = []
    for root, _dirs, names in os.walk(source):
        for name in names:
            p = os.path.join(root, name)
            try:
                st = os.stat(p)
            except OSError:
                continue
            files.append((os.path.relpath(p, source), st.st_size, st.st_mtime))
    files.sort(key=lambda f: f[0].lower())
    return files


def suggest_date(files):
    """Dia em que a maioria das fotos foi feita (data de modificação). Vazio se não houver arquivos."""
    days = Counter(datetime.fromtimestamp(m).strftime("%Y-%m-%d") for _r, _s, m in files)
    return days.most_common(1)[0][0] if days else ""


# ------------------------------------------------------------------ plano e checagens
@dataclass
class IngestPlan:
    source: str
    roots: list                  # [SSD, backup1, ...]
    project: str
    ensaio: str
    novo: bool = True
    previstos: int = 0
    require_distinct_disks: bool = True
    reread_card: bool = True

    def project_dirs(self):
        return [str(Path(r) / self.project) for r in self.roots]

    def ensaio_dirs(self):
        return [str(Path(p) / self.ensaio) for p in self.project_dirs()]

    def raw_dirs(self):
        return [str(Path(e) / RAW_FOLDER_NAME) for e in self.ensaio_dirs()]


def _existing_ancestor(path):
    p = Path(path)
    for cand in (p, *p.parents):
        if cand.exists():
            return cand
    return p


def _device(path):
    try:
        return os.stat(_existing_ancestor(path)).st_dev
    except OSError:
        return None


def is_skeleton(path):
    """True se a pasta não existe ou só tem subpastas vazias e, no máximo, o transacao_log.txt (e o marcador de
    ingestão incompleta, que sozinho não representa fotos)."""
    p = Path(path)
    if not p.exists():
        return True
    for root, _dirs, names in os.walk(p):
        if any(n not in (LOG_NAME, INCOMPLETE_MARKER) for n in names):
            return False
    return True


def incomplete_marker_for(folder):
    """Caminho do marcador `INGESTAO_INCOMPLETA.txt` se `folder` (ou uma pasta acima, até 3 níveis: `01 RAW` -> ensaio
    -> projeto) pertence a uma ingestão que não terminou/verificou; senão None."""
    try:
        p = Path(folder)
        for cand in (p, *list(p.parents)[:3]):
            m = cand / INCOMPLETE_MARKER
            if m.is_file():
                return str(m)
    except OSError:
        pass
    return None


def _mark_incomplete(ensaio_dir, plan, how="copiando"):
    text = (f"INGESTÃO NÃO CONCLUÍDA/VERIFICADA — não use esta pasta como cópia final.\n"
            f"Iniciada em: {datetime.now():%Y-%m-%d %H:%M:%S}\nOrigem: {plan.source}\n"
            "Este arquivo é apagado sozinho quando a pasta é copiada e conferida por SHA-256.\n"
            "Se o programa fechou, o Windows caiu ou a ingestão foi cancelada, os arquivos podem estar pela metade. "
            "Confira o transacao_log.txt, renomeie/remova a pasta manualmente e ingira de novo (o cartão não foi alterado).\n")
    fsutil.atomic_write_text(Path(ensaio_dir) / INCOMPLETE_MARKER, text)


def _clear_marker(ensaio_dir):
    try:
        (Path(ensaio_dir) / INCOMPLETE_MARKER).unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        log_event(log, "ingest.marker_not_removed", logging.WARNING, error=type(exc).__name__)


def check_plan(plan, files):
    """(erros, avisos). Erros impedem a ingestão; avisos pedem confirmação."""
    errors, warnings = [], []
    if not files:
        return ["a pasta do cartão está vazia. Nada a copiar."], warnings
    if not os.path.isdir(plan.source):
        return [f"a pasta de origem não existe: {plan.source}"], warnings
    for i, root in enumerate(plan.roots):
        err = organizer.validate_destination(root)
        if err:
            errors.append(f"Destino {i + 1}: {err}")
    if errors:
        return errors, warnings
    src_dev = _device(plan.source)
    devs = [_device(r) for r in plan.roots]
    if plan.require_distinct_disks:               # sempre ligado na interface; só os testes desligam
        for i, d in enumerate(devs):
            if d is not None and d == src_dev:
                errors.append(f"O cartão e o Destino {i + 1} estão no mesmo disco. Abortando por segurança.")
        if len(set(devs)) != len(devs):
            errors.append("Dois destinos estão no MESMO disco. Cada cópia precisa estar em um disco diferente.")
    system = os.environ.get("SystemDrive", "C:").upper()
    for i, r in enumerate(plan.roots):
        if os.name == "nt" and Path(r).drive.upper() == system:
            warnings.append(f"O Destino {i + 1} está no disco do Windows ({system}).")
    if not plan.novo:
        missing = [p for p in plan.project_dirs() if not Path(p).exists()]
        if missing:
            errors.append("O projeto não existe em todos os discos:\n" + "\n".join(missing)
                          + "\nConfira os discos antes de continuar.")
    targets = plan.ensaio_dirs()
    if plan.novo:
        targets = plan.project_dirs() + targets
    busy = [t for t in targets if Path(t).exists() and not is_skeleton(t)]
    if busy:
        errors.append("A pasta já EXISTE com arquivos em:\n" + "\n".join(busy)
                      + "\nUse outro nome/data, ou renomeie/remova a pasta antiga manualmente.")
    total = sum(s for _r, s, _m in files)
    need = int(total * SPACE_MARGIN)
    for i, r in enumerate(plan.roots):
        try:
            free = shutil.disk_usage(_existing_ancestor(r)).free
        except OSError:
            continue
        if free < need:
            errors.append(f"Espaço insuficiente no Destino {i + 1}: necessário {need / 1024 ** 3:.2f} GB, "
                          f"livre {free / 1024 ** 3:.2f} GB.")
    return errors, warnings


# ------------------------------------------------------------------ log
class IngestLog:
    """Acumula o log e o grava em vários arquivos (um por ensaio) assim que eles existirem."""

    def __init__(self, on_line=None):
        self.lines, self.paths, self.on_line = [], [], on_line

    def write(self, msg):
        line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
        self.lines.append(line)
        for p in self.paths:
            self._append(p, line + "\n")
        if self.on_line:
            self.on_line(line)

    @staticmethod
    def _append(path, text):
        fsutil.append_line_durable(path, text)       # poucas linhas por execução: fsync em cada uma é barato

    def add_path(self, path):
        text = "\n".join(self.lines) + "\n"
        if os.path.exists(path):                  # tentativa anterior: preserva e acrescenta
            text = "\n" + text
        self._append(path, text)
        self.paths.append(path)


# ------------------------------------------------------------------ cópia e verificação
class _Progress:
    """Repassa (etapa, feito, total, arquivo) no máximo ~8x por segundo."""

    def __init__(self, cb, cancelled):
        self.cb, self.cancelled = cb, cancelled
        self.stage, self.total, self.done, self.name, self._last = "", 0, 0, "", 0.0

    def start(self, stage, total):
        self.stage, self.total, self.done, self.name = stage, total, 0, ""
        self._emit(force=True)

    def advance(self, n, name=None):
        self.done += n
        if name is not None:
            self.name = name
        if self.cancelled and self.cancelled():
            raise IngestCancelled()
        self._emit()

    def _emit(self, force=False):
        now = time.monotonic()
        if self.cb and (force or now - self._last > 0.12):
            self._last = now
            self.cb(self.stage, self.done, self.total, self.name)


def hash_file(path, prog=None, name=None):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(CHUNK)
            if not block:
                return h.hexdigest()
            h.update(block)
            if prog:
                prog.advance(len(block), name)


def _copy_once(src, dst, prog, name):
    tmp = dst + ".part"
    h = hashlib.sha256()
    try:
        with open(src, "rb") as fi, open(tmp, "wb") as fo:
            while True:
                block = fi.read(CHUNK)
                if not block:
                    break
                h.update(block)
                fo.write(block)
                prog.advance(len(block), name)
            fo.flush()
            os.fsync(fo.fileno())
        try:
            shutil.copystat(src, tmp)             # preserva data de modificação
        except OSError:
            pass
        organizer._finalize_noreplace(tmp, dst)
    except BaseException:
        organizer._silent_remove(tmp)             # nunca deixa .part órfão (erro, cancelamento, disco cheio)
        raise
    return h.hexdigest()


def copy_file(src, dst, prog, name):
    """Copia src -> dst sem sobrescrever, com novas tentativas. Devolve o SHA-256 do que foi LIDO de src."""
    if os.path.exists(dst):
        raise FileExistsError(f"já existe: {dst}")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    last = None
    for attempt in range(COPY_ATTEMPTS):
        mark = prog.done
        try:
            return _copy_once(src, dst, prog, name)
        except (IngestCancelled, FileExistsError):
            raise
        except OSError as exc:
            last = exc
            prog.done = mark                      # a tentativa recomeça este arquivo
            time.sleep(0.5 * (attempt + 1))
    raise OSError(f"falhou depois de {COPY_ATTEMPTS} tentativas: {name}: {last}")


def list_tree(base):
    """{caminho relativo: tamanho} dos arquivos (ignora .part)."""
    out = {}
    for root, _dirs, names in os.walk(base):
        for n in names:
            if n.endswith(".part"):
                continue
            p = os.path.join(root, n)
            out[os.path.relpath(p, base)] = os.path.getsize(p)
    return out


def verify_tree(manifest, base, label, prog):
    """Compara `base` com o manifesto {rel: sha256}. Devolve a lista de problemas (vazia = idêntico)."""
    problems = []
    present = list_tree(base)
    for rel in sorted(manifest):
        if rel not in present:
            problems.append(f"FALTANDO em {label}: {rel}")
            continue
        if hash_file(os.path.join(base, rel), prog, rel) != manifest[rel]:
            problems.append(f"DIFERENTE em {label}: {rel}")
    for rel in sorted(set(present) - set(manifest)):
        problems.append(f"EXTRA em {label}: {rel}")
    return problems


def write_manifest(manifest, path):
    lines = [f"{manifest[rel]} *{rel}" for rel in sorted(manifest)]
    fsutil.atomic_write_text(path, "\n".join(lines) + "\n")


# ------------------------------------------------------------------ execução
@dataclass
class IngestResult:
    ok: bool = False
    cancelled: bool = False
    ssd_ok: bool = False
    message: str = ""
    ssd_ensaio: str = ""
    ssd_raw: str = ""
    files: int = 0
    nbytes: int = 0
    seconds: float = 0.0
    backups_ok: list = field(default_factory=list)
    backups_failed: list = field(default_factory=list)
    log_path: str = ""


def _create_structure(plan, log):
    """Cria as pastas. Se falhar no meio, desfaz só o que esta tentativa criou (e que continua sem arquivos)."""
    created = []
    for r in plan.project_dirs():
        if not Path(r).exists():
            created.append(r)
    try:
        for ensaio in plan.ensaio_dirs():
            if not Path(ensaio).exists():
                created.append(ensaio)
            for sub in STRUCTURE:
                os.makedirs(os.path.join(ensaio, sub), exist_ok=True)
            log.add_path(os.path.join(ensaio, LOG_NAME))
    except OSError as exc:
        log.paths = []
        for p in created:
            if Path(p).exists() and is_skeleton(p):
                shutil.rmtree(p, ignore_errors=True)
        raise OSError(f"Falha ao criar a estrutura de pastas ({exc}). As pastas criadas nesta tentativa foram "
                      "desfeitas e nada foi copiado.") from exc


@traced("ingest.run", args=lambda plan, files, *a, **k: {"files": len(files)},
        result=lambda r: {"ok": r.ok, "cancelled": r.cancelled, "bytes": r.nbytes,
                          "backups_failed": len(r.backups_failed)})
def run_ingest(plan, files, progress=None, cancelled=None, on_log=None):
    """Executa a ingestão. `files` vem de scan_source(). `progress(etapa, feito, total, arquivo)`;
    `cancelled()` -> bool. Nunca apaga nada. Devolve IngestResult (erros inesperados viram exceção)."""
    log = IngestLog(on_log)
    prog = _Progress(progress, cancelled)
    total = sum(s for _r, s, _m in files)
    t0 = time.monotonic()
    ssd_ensaio, ssd_raw = plan.ensaio_dirs()[0], plan.raw_dirs()[0]
    res = IngestResult(ssd_ensaio=ssd_ensaio, ssd_raw=ssd_raw, files=len(files), nbytes=total,
                       log_path=os.path.join(ssd_ensaio, LOG_NAME))
    log.write(f"Início da ingestão. Projeto: {plan.project} | {plan.ensaio}")
    log.write(f"Origem: {plan.source} | Arquivos: {len(files)} | Tamanho: {total / 1024 ** 3:.2f} GB")
    _create_structure(plan, log)
    for ensaio_dir in plan.ensaio_dirs():
        _mark_incomplete(ensaio_dir, plan)           # fica até a pasta ser copiada E verificada
    if plan.novo:
        info = (f"Projeto: {plan.project}\nEnsaios previstos: {plan.previstos}\n"
                f"Criado em: {datetime.now():%Y-%m-%d %H:%M}\n")
        for p in plan.project_dirs():
            fsutil.atomic_write_text(Path(p) / PROJECT_INFO_NAME, info)

    try:
        # --- Etapa 1: cartão -> SSD (uma leitura do cartão; o hash sai da própria leitura)
        log.write("Etapa 1: copiando Cartão -> SSD")
        manifest = {}
        prog.start("Copiando Cartão → SSD", total)
        for rel, _size, _m in files:
            manifest[rel] = copy_file(os.path.join(plan.source, rel), os.path.join(ssd_raw, rel), prog, rel)
        log.write(f"Cópia para o SSD concluída: {len(manifest)} arquivos.")

        # --- Verificação do SSD (e, por padrão, nova leitura do cartão)
        log.write("Verificando SSD contra o cartão (SHA-256)")
        prog.start("Verificando SSD", total)
        problems = verify_tree(manifest, ssd_raw, "SSD", prog)
        if plan.reread_card:
            prog.start("Relendo o cartão", total)
            for rel in manifest:
                if hash_file(os.path.join(plan.source, rel), prog, rel) != manifest[rel]:
                    problems.append(f"DIFERENTE na releitura do cartão: {rel}")
        if problems:
            for p in problems:
                log.write(p)
            log.write("FALHA na verificação do SSD. Os backups NÃO foram feitos. Cartão intacto.")
            res.message = (f"FALHA na verificação do SSD ({len(problems)} problema(s)). Os backups NÃO foram feitos. "
                           f"NÃO formate o cartão. Detalhes em: {res.log_path}")
            return _finish(res, t0)
        res.ssd_ok = True
        log.write(f"SSD verificado: {len(manifest)} arquivos idênticos ao cartão.")
        write_manifest(manifest, os.path.join(ssd_ensaio, MANIFEST_NAME))
        _clear_marker(ssd_ensaio)                    # o SSD está copiado e conferido contra o cartão

        # --- Etapa 2: SSD -> cada backup (o cartão não é mais lido para copiar)
        backups = list(zip(plan.roots[1:], plan.ensaio_dirs()[1:], plan.raw_dirs()[1:]))
        log.write(f"Etapa 2: copiando SSD -> {len(backups)} backup(s)")
        for root, ensaio_dir, raw_dir in backups:
            disk = Path(root).drive or root
            try:
                prog.start(f"Copiando SSD → backup ({disk})", total)
                for rel in manifest:
                    got = copy_file(os.path.join(ssd_raw, rel), os.path.join(raw_dir, rel), prog, rel)
                    if got != manifest[rel]:
                        raise OSError(f"o SSD mudou depois de verificado: {rel}")
                log.write(f"Verificando backup {disk} contra o cartão (SHA-256)")
                prog.start(f"Verificando backup ({disk})", total)
                bad = verify_tree(manifest, raw_dir, f"backup {disk}", prog)
                if bad:
                    for p in bad:
                        log.write(p)
                    raise OSError(f"{len(bad)} arquivo(s) com problema na verificação")
                write_manifest(manifest, os.path.join(ensaio_dir, MANIFEST_NAME))
                _clear_marker(ensaio_dir)
                log.write(f"Backup {disk} verificado: {len(manifest)} arquivos idênticos ao cartão.")
                res.backups_ok.append(disk)
            except IngestCancelled:
                raise
            except Exception as exc:
                log.write(f"FALHA no backup {disk}: {exc}")
                res.backups_failed.append(disk)
        if res.backups_failed:
            res.message = (f"FALHA no(s) backup(s): {', '.join(res.backups_failed)}. O SSD está OK. "
                           f"NÃO formate o cartão. Detalhes em: {res.log_path}")
            return _finish(res, t0)

        res.ok = True
        res.message = (f"OK - {len(manifest)} arquivos ({total / 1024 ** 3:.2f} GB) copiados e conferidos por "
                       f"SHA-256 no SSD e em {len(backups)} backup(s).")
        log.write(f"Status final: {res.message}")
        return _finish(res, t0, log)
    except IngestCancelled:
        res.cancelled = True
        res.message = ("Ingestão cancelada. Nada foi apagado e o cartão está intacto. Já existem arquivos "
                       f"parciais em {ssd_ensaio}: confira/renomeie essa pasta antes de tentar de novo.")
        log.write("CANCELADO pelo usuário.")
        return _finish(res, t0)


def _finish(res, t0, log=None):
    res.seconds = time.monotonic() - t0
    if log:
        s = int(res.seconds)
        log.write(f"Duração: {s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}")
    return res
