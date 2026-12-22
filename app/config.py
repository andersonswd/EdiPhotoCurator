import json
import logging
import os
import shutil
import threading
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent

# Dados do usuario ficam FORA da pasta do programa: assim, trocar a pasta por
# uma versao nova nao apaga decisoes, cache nem calibracao.
_local = os.environ.get("LOCALAPPDATA")
DATA_DIR = (Path(_local) / "EdiPhotoCurator") if _local else (APP_DIR / "data")
DB_PATH = DATA_DIR / "curator_v2.sqlite3"
CACHE_DIR = DATA_DIR / "cache" / "thumbs"
SETTINGS_PATH = DATA_DIR / "settings.json"
HISTORY_PATH = DATA_DIR / "historico.jsonl"        # relatórios (ingestão, triagem, IA, finalizar...) — app/history.py
DB_BACKUP_DIR = DATA_DIR / "db_backups"          # cópias consistentes do banco (início do dia, antes de limpar/migrar)
LOCK_PATH = DATA_DIR / "app.lock"                # travamento de instância única (ver app/instance_lock.py)

THUMB_MAX = 360          # lado maior da miniatura em cache (px)
ICON_SIZE = (220, 160)   # tamanho mostrado na galeria
ANALYSIS_MAX_SIDE = 2000  # lado maior usado nas metricas (px)
PREVIEW_MAX_SIDE = 1400   # prévia do painel lateral (px)

# Paralelismo: cada processo mantém duas sessões ONNX carregadas.
# Até 8 processos (limite de memória: cada um carrega dois modelos ONNX e uma imagem de ~2000 px).
WORKERS = max(1, min(8, (os.cpu_count() or 4) - 2))

# Limiares de nitidez (metrica: percentil 90 da variancia do Laplaciano por
# bloco). PONTO DE PARTIDA: use "Calibrar nitidez" depois de decidir ~20+ fotos.
DEFAULT_SHARPNESS_LOW = 8.0
DEFAULT_SHARPNESS_MEDIUM = 25.0

# Agrupamento de sequencias (rajadas / poses quase iguais)
GROUP_MAX_GAP_SECONDS = 4.0
GROUP_MAX_HASH_DISTANCE = 12

SUPPORTED_RAW = {".arw"}
SUPPORTED_JPEG = {".jpg", ".jpeg"}


# ---------------------------------------------------------------------------------------------------------------
# Configurações (settings.json) — 0.12: gravação atômica + durável, cópia .bak e NUNCA descartar em silêncio.
#   - arquivo ausente = primeira execução (normal);
#   - arquivo corrompido (JSON inválido) -> é preservado como settings.json.corrupt-<data>, volta a última cópia
#     boa (.bak) e o problema entra em `settings_problems()` para a janela avisar a usuária;
#   - arquivo existe mas não pôde ser LIDO (antivírus, permissão): `load_*` usam os padrões, mas `save_*` RECUSAM
#     gravar (senão sobrescreveriam, com padrões, uma calibração que está intacta no disco).
# ---------------------------------------------------------------------------------------------------------------
_log = logging.getLogger(__name__)
_SETTINGS_LOCK = threading.RLock()
_problems: list = []


class SettingsUnavailable(OSError):
    """settings.json existe mas não pôde ser lido agora; gravar por cima poderia destruir a calibração."""


def _bak_path() -> Path:
    return SETTINGS_PATH.with_name(SETTINGS_PATH.name + ".bak")


def _report_problem(text: str):
    _problems.append(text)
    _log.warning("event=settings.problem detail=%r", text)


def settings_problems() -> list:
    """Avisos sobre configurações (corrompidas/restauradas). Devolve e ZERA a lista: a janela mostra uma vez."""
    with _SETTINGS_LOCK:
        out, _problems[:] = list(_problems), []
        return out


def _load_dict(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("a raiz do arquivo não é um objeto JSON")
    return data


def _restore_from_bak(cause: Exception) -> dict:
    """settings.json existe mas é inválido: guarda o original, tenta a cópia .bak e devolve o que conseguiu."""
    from .fsutil import atomic_write_text, quarantine          # import tardio: fsutil importa timing, não config
    kept = quarantine(SETTINGS_PATH, f"{type(cause).__name__}")
    where = f" O original foi guardado em {kept}." if kept else ""
    try:
        data = _load_dict(_bak_path())
    except Exception:
        _report_problem(f"O arquivo de configurações estava corrompido ({type(cause).__name__}) e não havia cópia "
                        f"boa: nitidez, olhos, IA Local e destinos voltaram ao padrão (refaça a calibração).{where}")
        return {}
    try:
        atomic_write_text(SETTINGS_PATH, json.dumps(data, indent=2))
    except OSError:
        pass
    _report_problem("O arquivo de configurações estava corrompido; restaurei a última cópia boa (suas calibrações "
                    f"foram mantidas; mudanças feitas depois dessa cópia podem ter se perdido).{where}")
    return data


def _read_settings():
    """Dict das configurações (nunca levanta). Ver o bloco acima para o que acontece com arquivo ruim."""
    with _SETTINGS_LOCK:
        try:
            return _load_dict(SETTINGS_PATH)
        except FileNotFoundError:
            return {}
        except (ValueError, UnicodeDecodeError) as exc:         # JSON inválido / não é objeto / bytes inválidos
            return _restore_from_bak(exc)
        except OSError as exc:                                  # existe mas não leu: não mexe no arquivo
            _log.warning("event=settings.unreadable error=%s", type(exc).__name__)
            try:
                return _load_dict(_bak_path())
            except Exception:
                return {}


def _read_for_write() -> dict:
    """Leitura para ler-modificar-gravar: arquivo ausente = {}; ilegível por E/S = recusa (SettingsUnavailable)."""
    try:
        return _load_dict(SETTINGS_PATH)
    except FileNotFoundError:
        return {}
    except (ValueError, UnicodeDecodeError) as exc:
        return _restore_from_bak(exc)
    except OSError as exc:
        raise SettingsUnavailable(f"não foi possível ler {SETTINGS_PATH} ({exc}); nada foi gravado") from exc


def _write_settings(data: dict):
    """Atômico + durável, mantendo a cópia da versão anterior em settings.json.bak."""
    from .fsutil import atomic_write_text
    if SETTINGS_PATH.exists():
        try:
            shutil.copy2(SETTINGS_PATH, _bak_path())
        except OSError as exc:
            _log.warning("event=settings.bak_failed error=%s", type(exc).__name__)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    atomic_write_text(SETTINGS_PATH, json.dumps(data, indent=2))


def update_settings(mutator) -> dict:
    """Ler-modificar-gravar serializado (várias threads/telas salvam configurações). `mutator(dict)` altera no lugar."""
    with _SETTINGS_LOCK:
        data = _read_for_write()
        mutator(data)
        _write_settings(data)
        return data


def _backend_defaults(backend):
    info = EYE_BACKENDS.get(backend) or EYE_BACKENDS[EYE_BACKEND]
    return info["ear_closed"], info["ear_squint"]


def _valid_pair(a, b):
    a, b = float(a), float(b)
    if not 0 < a < b:
        raise ValueError
    return a, b


def load_thresholds(backend=None):
    """(nitidez_baixa, nitidez_media, ear_fechado, ear_semicerrado) — os de olhos são do `backend`."""
    backend = backend or EYE_BACKEND
    data = _read_settings()
    try:
        low, medium = _valid_pair(data["sharpness_low"], data["sharpness_medium"])
    except Exception:
        low, medium = DEFAULT_SHARPNESS_LOW, DEFAULT_SHARPNESS_MEDIUM
    closed, squint = _backend_defaults(backend)
    saved = (data.get("eye_thresholds") or {}).get(backend) if isinstance(data.get("eye_thresholds"), dict) else None
    try:
        if isinstance(saved, dict):
            closed, squint = _valid_pair(saved["ear_closed"], saved["ear_squint"])
        elif backend == "blazeface_ear":          # gravado por versões antigas (valia só para este backend)
            closed, squint = _valid_pair(data["ear_closed"], data["ear_squint"])
    except Exception:
        closed, squint = _backend_defaults(backend)
    return low, medium, closed, squint


def save_thresholds(low=None, medium=None, ear_closed=None, ear_squint=None, backend=None):
    """Salva só o que for informado, preservando o resto. Os limites de olhos ficam POR backend."""
    backend = backend or EYE_BACKEND

    def mutate(data):
        if low is not None and medium is not None:
            data.update(sharpness_low=low, sharpness_medium=medium)
        if ear_closed is not None and ear_squint is not None:
            per = data.get("eye_thresholds") if isinstance(data.get("eye_thresholds"), dict) else {}
            per[backend] = {"ear_closed": ear_closed, "ear_squint": ear_squint}
            data["eye_thresholds"] = per

    update_settings(mutate)

# --- Olhos fechados (modelos ONNX de rosto) --------------------------------
MODELS_DIR = APP_DIR / "app" / "models"
ANALYSIS_VERSION = 6          # versão da análise BASE (nitidez, miniatura, pHash, foco). Olhos: ver EYE_BACKENDS.
EYES_ENABLED = True
# CPU por padrão: os modelos são minúsculos e rodam em paralelo nos processos.
# Para tentar a GPU: pip uninstall onnxruntime; pip install onnxruntime-directml
# e troque por ("DmlExecutionProvider", "CPUExecutionProvider").
EYE_PROVIDERS = ("CPUExecutionProvider",)
# EAR = razão de abertura do olho (0 = fechado, ~0.25-0.35 = aberto).
# PONTO DE PARTIDA: confira com fotos reais da Edi (o painel mostra o valor).
EAR_CLOSED = 0.12
EAR_SQUINT = 0.17

# --- Backends de olhos (0.10.9) ----------------------------------------------
# Cada backend tem versão própria: trocar/atualizar o modelo reprocessa SÓ os olhos (a imagem é relida,
# mas nitidez, miniatura, pHash e foco não são recalculados). Limiares são guardados por backend.
EYE_BACKEND = "blazeface_ear"
EYE_BACKENDS = {
    "blazeface_ear": {"module": "app.eyes", "class": "EyeAnalyzer", "version": 1,
                      "ear_closed": EAR_CLOSED, "ear_squint": EAR_SQUINT},
}
# Veredito (app/eye_verdict.py): rostos pequenos/pouco confiáveis não decidem sozinhos.
# PONTO DE PARTIDA, não validado: compare com `python tools/eval_eyes.py`.
EYE_MIN_REL_AREA = 0.20     # área mínima do rosto, relativa ao maior rosto da foto
EYE_MIN_DET_SCORE = 0.60    # confiança mínima da detecção (rostos que não são o maior)

# --- Organização final da curadoria (mesma convenção do script de ingestão) ---
RAW_FOLDER_NAME = "01 RAW"
SELECTED_FOLDER = "Selecionadas"
REJECTED_FOLDER = "Reprovadas"
JOURNAL_DIR = DATA_DIR / "journals"

# --- Segurança (0.9.1) -------------------------------------------------------
XMP_BACKUP_DIR = DATA_DIR / "xmp_backups"
TRIAGE_JOURNAL_DIR = DATA_DIR / "triage_journals"



# --- IA Local / VLM (LM Studio / Ollama compatível com API /v1/chat/completions) ---
VLM_DEFAULT_URL = "http://localhost:1234/v1/chat/completions"
VLM_DEFAULT_MODEL = "qwen2.5-vl-7b-instruct"
VLM_TIMEOUT_SECONDS = 45

def thresholds_are_calibrated():
    """True só se a usuária já calibrou nitidez E olhos (senão os limiares são chutes)."""
    d = _read_settings()
    per = d.get("eye_thresholds") if isinstance(d.get("eye_thresholds"), dict) else {}
    eyes_ok = EYE_BACKEND in per or (EYE_BACKEND == "blazeface_ear" and "ear_closed" in d and "ear_squint" in d)
    return "sharpness_low" in d and "sharpness_medium" in d and eyes_ok


def load_vlm_settings():
    data = _read_settings()
    url = str(data.get("vlm_url") or VLM_DEFAULT_URL).strip()
    model = str(data.get("vlm_model") or VLM_DEFAULT_MODEL).strip()
    try:
        timeout = max(10, min(180, int(data.get("vlm_timeout") or VLM_TIMEOUT_SECONDS)))
    except Exception:
        timeout = VLM_TIMEOUT_SECONDS
    return {"url": url, "model": model, "timeout": timeout}


def save_vlm_settings(url: str, model: str, timeout: int = VLM_TIMEOUT_SECONDS):
    update_settings(lambda data: data.update(
        vlm_url=url.strip(), vlm_model=model.strip(), vlm_timeout=int(timeout)))


# --- Ingestão do cartão (antes: Ingestao_Fotos.ps1) ---------------------------------------------
# Destinos padrão: o primeiro recebe direto do cartão (SSD); os demais recebem a cópia do primeiro (backups).
# Dá para trocar na janela "Ingerir cartão"; a última escolha fica salva em settings.json.
DEFAULT_INGEST_ROOTS = (r"D:\AA Fotos Edilaine", r"F:\AA Fotos Edilaine")


def load_ingest_settings():
    data = _read_settings().get("ingest")
    data = data if isinstance(data, dict) else {}
    roots = data.get("roots")
    if not (isinstance(roots, list) and roots and all(isinstance(r, str) and r.strip() for r in roots)):
        roots = list(DEFAULT_INGEST_ROOTS)
    return {
        "roots": [r.strip() for r in roots],
        "analyze": bool(data.get("analyze", True)),
        "triage": bool(data.get("triage", True)),
    }


def save_ingest_settings(roots, analyze=True, triage=True):
    update_settings(lambda data: data.__setitem__(
        "ingest", {"roots": [r.strip() for r in roots], "analyze": bool(analyze), "triage": bool(triage)}))
