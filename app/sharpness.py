import cv2
import numpy as np

_ROWS, _COLS = 6, 8


def sharpness_metrics(gray: np.ndarray):
    """
    gray: uint8 2D. A imagem e dividida em blocos 8x6; calculamos a variancia
    do Laplaciano em cada bloco e usamos o percentil 90.

    Por que nao a imagem inteira? Em retrato com fundo desfocado (bokeh), a
    variancia global fica baixa mesmo com o olho perfeitamente nitido. O
    percentil alto dos blocos mede "existe uma regiao realmente nitida?".
    O leve Gaussiano antes do Laplaciano reduz o efeito do ruido de ISO alto.
    """
    smooth = cv2.GaussianBlur(gray, (3, 3), 0)
    lap = cv2.Laplacian(smooth, cv2.CV_32F)
    h, w = lap.shape
    tiles = []
    for r in range(_ROWS):
        for c in range(_COLS):
            tile = lap[r * h // _ROWS:(r + 1) * h // _ROWS,
                       c * w // _COLS:(c + 1) * w // _COLS]
            tiles.append(float(tile.var()))
    return {
        "sharpness_score": float(np.percentile(tiles, 90)),
        "sharp_global": float(lap.var()),
    }


def exposure_metrics(gray: np.ndarray):
    n = gray.size
    return {
        "bright_mean": float(gray.mean()),
        "clip_high": float((gray >= 250).sum()) / n * 100.0,
        "clip_low": float((gray <= 5).sum()) / n * 100.0,
    }
