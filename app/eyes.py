"""
Detecção de rosto + olhos abertos/fechados (ONNX Runtime, sem Qt).

Fluxo: BlazeFace (full range) acha rostos -> recorte alinhado pelos olhos ->
Face Mesh (468 pontos) -> EAR (eye aspect ratio) de cada olho.
Ver app/models/NOTICE.txt para a origem dos modelos.
"""
import json
import math

import cv2
import numpy as np

from .config import EYE_PROVIDERS, MODELS_DIR

_DET_SIZE = 192
_LM_SIZE = 192
_MIN_SCORE = 0.5
_NMS_IOU = 0.3
_ROI_SCALE = 1.5

# pontos da malha de 468: [canto, cima1, cima2, canto, baixo2, baixo1]
_EYE_A = [33, 160, 158, 133, 153, 144]
_EYE_B = [362, 385, 387, 263, 373, 380]


def _anchors():
    n = _DET_SIZE // 4
    ys, xs = np.mgrid[0:n, 0:n]
    return np.stack([(xs.ravel() + 0.5) / n, (ys.ravel() + 0.5) / n], axis=1).astype(np.float32)


def _sigmoid(x):
    return 1.0 / (1.0 + np.exp(-np.clip(x, -80, 80)))


def _nms(boxes, scores, iou_thr):
    order = np.argsort(-scores)
    keep = []
    while order.size:
        i = order[0]
        keep.append(i)
        if order.size == 1:
            break
        rest = order[1:]
        x0 = np.maximum(boxes[i, 0], boxes[rest, 0])
        y0 = np.maximum(boxes[i, 1], boxes[rest, 1])
        x1 = np.minimum(boxes[i, 2], boxes[rest, 2])
        y1 = np.minimum(boxes[i, 3], boxes[rest, 3])
        inter = np.clip(x1 - x0, 0, None) * np.clip(y1 - y0, 0, None)
        area_i = (boxes[i, 2] - boxes[i, 0]) * (boxes[i, 3] - boxes[i, 1])
        area_r = (boxes[rest, 2] - boxes[rest, 0]) * (boxes[rest, 3] - boxes[rest, 1])
        iou = inter / np.maximum(area_i + area_r - inter, 1e-9)
        order = rest[iou <= iou_thr]
    return keep


def _ear(pts):
    p = pts
    horiz = np.linalg.norm(p[0] - p[3])
    if horiz < 1e-6:
        return None
    return float((np.linalg.norm(p[1] - p[5]) + np.linalg.norm(p[2] - p[4])) / (2.0 * horiz))


class EyeAnalyzer:
    name = "blazeface_ear"      # chave em config.EYE_BACKENDS
    version = 1

    def __init__(self, providers=EYE_PROVIDERS):
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1       # o paralelismo vem dos processos
        opts.inter_op_num_threads = 1
        opts.log_severity_level = 3
        self.det = ort.InferenceSession(str(MODELS_DIR / "face_detection_full_range.onnx"),
                                        opts, providers=list(providers))
        self.lm = ort.InferenceSession(str(MODELS_DIR / "face_landmark.onnx"),
                                       opts, providers=list(providers))
        self._det_in = self.det.get_inputs()[0].name
        self._lm_in = self.lm.get_inputs()[0].name
        self._anchors = _anchors()

    # ------------------------------------------------------------ detecção
    def _detect(self, rgb):
        """Detecção em múltiplas escalas e tiles para recuperar rostos pequenos.

        O passe global preserva rostos grandes; os tiles aumentam a escala efetiva
        dos rostos distantes antes de entrar no BlazeFace. O NMS global remove
        duplicatas entre tiles sobrepostos.
        """
        h, w = rgb.shape[:2]
        candidates = []

        def detect_region(region, ox, oy, region_scale=1.0):
            rh, rw = region.shape[:2]
            scale = _DET_SIZE / max(rh, rw)
            nw, nh = max(1, round(rw * scale)), max(1, round(rh * scale))
            small = cv2.resize(region, (nw, nh), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
            canvas = np.zeros((_DET_SIZE, _DET_SIZE, 3), np.uint8)
            px, py = (_DET_SIZE - nw) // 2, (_DET_SIZE - nh) // 2
            canvas[py:py + nh, px:px + nw] = small
            tensor = (canvas.astype(np.float32) / 127.5 - 1.0)[None]
            raw_boxes, raw_scores = self.det.run(None, {self._det_in: tensor})
            scores = _sigmoid(raw_scores[0, :, 0])
            mask = scores > _MIN_SCORE
            if not mask.any():
                return
            pts = raw_boxes[0].reshape(-1, 8, 2) / _DET_SIZE
            pts[:, 0] += self._anchors
            pts[:, 2:] += self._anchors[:, None, :]
            pts = pts[mask]
            scores = scores[mask]
            center, size = pts[:, 0], pts[:, 1]
            boxes = np.concatenate([center - size / 2, center + size / 2], axis=1)
            keep = _nms(boxes, scores, _NMS_IOU)

            def to_global(xy):
                x = (xy[..., 0] * _DET_SIZE - px) / nw * rw + ox
                y = (xy[..., 1] * _DET_SIZE - py) / nh * rh + oy
                return np.stack([x, y], axis=-1)

            for i in keep:
                b = to_global(boxes[i].reshape(2, 2)).reshape(4)
                kp = to_global(pts[i, 2:])
                # descarta caixas quase totalmente fora da imagem
                x0, y0, x1, y1 = b
                if x1 <= 0 or y1 <= 0 or x0 >= w or y0 >= h:
                    continue
                candidates.append({"score": float(scores[i]), "box": b, "kp": kp})

        # Passe global para rostos médios/grandes.
        detect_region(rgb, 0, 0)

        def starts(length, tile, step):
            if length <= tile:
                return [0]
            vals = list(range(0, max(1, length - tile + 1), step))
            last = length - tile
            if vals[-1] != last:
                vals.append(last)
            return vals

        # Dois tamanhos complementares: 512px e 320px. O segundo recupera
        # rostos pequenos que ainda ficam abaixo do limite no passe de 512px.
        for tile, step in ((512, 384), (320, 224)):
            if h <= tile and w <= tile:
                continue
            for y in starts(h, tile, step):
                for x in starts(w, tile, step):
                    crop = rgb[y:min(y + tile, h), x:min(x + tile, w)]
                    if crop.size:
                        detect_region(crop, x, y)

        if not candidates:
            return []
        boxes = np.asarray([c["box"] for c in candidates], dtype=np.float32)
        scores = np.asarray([c["score"] for c in candidates], dtype=np.float32)
        keep = _nms(boxes, scores, 0.35)
        # Mantém no máximo 100 rostos para evitar custo descontrolado em cenas
        # com falsos positivos; a etapa de landmarks filtra detecções espúrias.
        keep = sorted(keep, key=lambda i: -scores[i])[:100]
        return [candidates[i] for i in keep]

    # ------------------------------------------------------------ landmarks
    def _landmarks(self, rgb, face):
        x0, y0, x1, y1 = face["box"]
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        side = max(x1 - x0, y1 - y0) * _ROI_SCALE
        ea, eb = face["kp"][0], face["kp"][1]
        phi = math.atan2(eb[1] - ea[1], eb[0] - ea[0])   # inclinação da linha dos olhos
        c, s = math.cos(phi), math.sin(phi)
        k = side / _LM_SIZE
        # mapa destino(192x192) -> origem
        m = np.array([[c * k, -s * k, cx - (c * k + -s * k) * _LM_SIZE / 2],
                      [s * k, c * k, cy - (s * k + c * k) * _LM_SIZE / 2]], np.float64)
        crop = cv2.warpAffine(rgb, m, (_LM_SIZE, _LM_SIZE),
                              flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                              borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0))
        tensor = (crop.astype(np.float32) / 255.0)[None]
        data, flag = self.lm.run(None, {self._lm_in: tensor})
        if _sigmoid(float(flag.reshape(-1)[-1])) < 0.5:
            return None, None
        pts = data.reshape(-1, 3)[:468, :2].astype(np.float64)   # pixels do recorte
        ones = np.ones((len(pts), 1))
        src = np.hstack([pts, ones]) @ m.T                        # pixels da imagem
        return pts, src

    # -------------------------------------------------------------- API
    def analyze(self, rgb: np.ndarray, gray=None):
        """
        rgb: uint8 HxWx3 (já com orientação correta). Retorna dict com:
        face_count, ear_min, ear_main, eye_sharpness, faces_json
        (coordenadas normalizadas 0-1 da imagem, para desenhar sobreposição).
        """
        h, w = rgb.shape[:2]
        out = {"face_count": 0, "ear_min": None, "ear_main": None,
               "eye_sharpness": None, "faces_json": None}
        detections = self._detect(rgb)
        faces = []
        for det in detections:
            crop_pts, src = self._landmarks(rgb, det)
            if crop_pts is None:
                continue
            ears = []
            boxes = []
            for idx in (_EYE_A, _EYE_B):
                e = _ear(crop_pts[idx])
                ears.append(e)
                ep = src[idx]
                pad = 0.35 * (ep[:, 0].max() - ep[:, 0].min())
                boxes.append([float(ep[:, 0].min() - pad), float(ep[:, 1].min() - pad),
                              float(ep[:, 0].max() + pad), float(ep[:, 1].max() + pad)])
            if len(ears) != 2 or any(e is None for e in ears):
                continue
            bx = det["box"]
            faces.append({"area": float((bx[2] - bx[0]) * (bx[3] - bx[1])),
                          # Para recall, o menor EAR individual é preservado:
                          # um olho fechado não pode ser mascarado pelo outro aberto.
                          "ear": float(min(ears)), "ear_each": [float(e) for e in ears],
                          "box": [float(v) for v in bx], "eyes": boxes,
                          "det_score": round(float(det["score"]), 4)})
        if not faces:
            return out

        faces.sort(key=lambda f: -f["area"])
        out["face_count"] = len(faces)
        out["ear_main"] = faces[0]["ear"]
        out["ear_min"] = min(min(f["ear_each"]) for f in faces)

        if gray is not None:      # nitidez na região dos olhos do rosto principal
            vals = []
            for (ex0, ey0, ex1, ey1) in faces[0]["eyes"]:
                x0, y0 = max(0, int(ex0)), max(0, int(ey0))
                x1, y1 = min(w, int(ex1)), min(h, int(ey1))
                if x1 - x0 >= 8 and y1 - y0 >= 8:
                    vals.append(float(cv2.Laplacian(
                        cv2.GaussianBlur(gray[y0:y1, x0:x1], (3, 3), 0), cv2.CV_32F).var()))
            if vals:
                out["eye_sharpness"] = max(vals)

        def norm(v, i):
            return round(v / (w if i % 2 == 0 else h), 4)

        out["faces_json"] = json.dumps([{
            "ear": round(f["ear"], 3),
            "ear_each": [round(v, 3) for v in f["ear_each"]],
            "det_score": f["det_score"],
            "box": [norm(v, i) for i, v in enumerate(f["box"])],
            "eyes": [[norm(v, i) for i, v in enumerate(e)] for e in f["eyes"]],
        } for f in faces])
        return out
