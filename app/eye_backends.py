"""
Registro de backends de olhos (sem Qt na importação; os modelos só carregam em `get_backend`).

Contrato de um backend (qualquer classe com):
    name: str, version: int
    analyze(rgb: np.ndarray HxWx3 uint8, gray: np.ndarray|None) -> dict com
        face_count, ear_min, ear_main, eye_sharpness, faces_json
    `faces_json` = lista de rostos com box/eyes normalizados (0-1), `ear_each`, `det_score`.
    Backends que não usam EAR (ex.: classificador de olho, blendshapes) devem gravar em `ear_each`
    um valor 0..~0.4 equivalente OU registrar limiares próprios em config.EYE_BACKENDS.

Para adicionar um backend: (1) criar a classe; (2) registrá-la em config.EYE_BACKENDS com versão e
limiares padrão; (3) trocar config.EYE_BACKEND; (4) rodar `python tools/eval_eyes.py` para comparar.
Somente os OLHOS são reprocessados (ver core.analyze_eyes_only).

Tudo aqui lê `config` NA HORA DA CHAMADA (nada de constantes copiadas na importação): trocar
`config.EYE_BACKEND` ou alterar `config.EYE_BACKENDS[...]` em tempo de execução vale imediatamente.
"""
import importlib
import threading

from . import config

# Chaves que todo backend precisa devolver (ver contrato acima). Só elas são copiadas para o resultado.
EYE_RESULT_KEYS = ("face_count", "ear_min", "ear_main", "eye_sharpness", "faces_json")

_instances = {}          # nome -> (assinatura do registro, instância)
_lock = threading.Lock()


def eyes_enabled():
    return bool(config.EYES_ENABLED)


def current_backend_name():
    return config.EYE_BACKEND


def _info(name):
    try:
        return config.EYE_BACKENDS[name]
    except KeyError:
        raise KeyError(f"backend de olhos desconhecido: {name}") from None


def backend_version(name=None):
    return _info(name or current_backend_name())["version"]


def eyes_current(row, name=None):
    """A análise de olhos guardada em `row` vale para o backend atual? Backend não registrado = não vale."""
    if not eyes_enabled():
        return True
    name = name or current_backend_name()
    try:
        version = backend_version(name)
    except KeyError:
        return False
    return row.get("eye_backend") == name and row.get("eyes_version") == version


def _signature(name):
    info = _info(name)
    return (info["module"], info["class"], info["version"])


def _release(instance):
    close = getattr(instance, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


def get_backend(name=None):
    """Uma instância por processo (carrega os modelos uma única vez).

    A instância é guardada junto com a assinatura do registro (módulo, classe, versão). Se o registro mudar em
    tempo de execução, a instância antiga é descartada (e fechada, se tiver `close()`): nunca devolvemos um
    modelo velho carimbado com a versão nova."""
    name = name or current_backend_name()
    sig = _signature(name)                      # levanta KeyError claro se o nome não estiver registrado
    with _lock:
        cached = _instances.get(name)
        if cached and cached[0] == sig:
            return cached[1]
        if cached:
            _release(_instances.pop(name)[1])
        info = _info(name)
        instance = getattr(importlib.import_module(info["module"]), info["class"])()
        _instances[name] = (sig, instance)
        return instance


def clear_instances():
    """Descarta todas as instâncias carregadas (testes, troca de modelo, liberar memória)."""
    with _lock:
        for _sig, instance in _instances.values():
            _release(instance)
        _instances.clear()


def validate_eye_result(out, name=None):
    """Confere o contrato do backend. Devolve só as chaves do contrato; levanta ValueError se faltar algo,
    para que um resultado incompleto vire falha dos olhos (e não uma leitura 'válida' cheia de vazios)."""
    name = name or current_backend_name()
    if not isinstance(out, dict):
        raise ValueError(f"backend '{name}' devolveu {type(out).__name__}, esperado dict")
    missing = [k for k in EYE_RESULT_KEYS if k not in out]
    if missing:
        raise ValueError(f"backend '{name}' devolveu resultado incompleto (faltam: {', '.join(missing)})")
    return {k: out[k] for k in EYE_RESULT_KEYS}
