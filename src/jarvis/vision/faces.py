"""Local AntelopeV2 image analysis. No images or embeddings are persisted."""
from __future__ import annotations

import io
import threading
from pathlib import Path

from jarvis.vision import MAX_IMAGE_BYTES

_lock = threading.Lock()
_engine = None
MODEL_ROOT = Path(__file__).resolve().parents[3] / "data" / "face-models"


class FaceModelUnavailable(RuntimeError):
    pass


def analyze_faces(image: bytes, reference: bytes | None = None) -> dict:
    """Return face locations and detection scores for a user-supplied image."""
    global _engine
    if not image or len(image) > MAX_IMAGE_BYTES:
        raise ValueError("Изображение должно быть не больше 8 МБ.")
    try:
        import numpy as np
        from insightface.app import FaceAnalysis
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise FaceModelUnavailable("Установите зависимости face в окружение Python.") from exc

    root = MODEL_ROOT
    model_dir = root / "models" / "antelopev2"
    if not model_dir.is_dir() or not list(model_dir.glob("*.onnx")):
        raise FaceModelUnavailable("Установите пакет AntelopeV2 скриптом setup_face_model.ps1.")

    try:
        with Image.open(io.BytesIO(image)) as source:
            if source.format not in {"JPEG", "PNG"} or source.width * source.height > 25_000_000:
                raise ValueError("Поддерживаются JPEG и PNG до 25 мегапикселей.")
            picture = ImageOps.exif_transpose(source).convert("RGB")
            pixels = np.asarray(picture)[:, :, ::-1].copy()
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Не удалось прочитать изображение.") from exc
    height, width = pixels.shape[:2]
    with _lock:
        try:
            if _engine is None:
                engine = FaceAnalysis(name="antelopev2", root=str(root),
                                      allowed_modules=["detection", "recognition"],
                                      providers=["CPUExecutionProvider"])
                engine.prepare(ctx_id=-1, det_size=(640, 640))
                _engine = engine
            faces = _engine.get(pixels)
        except Exception as exc:
            raise FaceModelUnavailable("Не удалось загрузить или выполнить AntelopeV2.") from exc
    results = []
    for face in faces:
        x1, y1, x2, y2 = map(float, face.bbox)
        results.append({
            "box": [max(0, min(1, x1 / width)), max(0, min(1, y1 / height)),
                    max(0, min(1, x2 / width)), max(0, min(1, y2 / height))],
            "detection_score": round(float(face.det_score), 4),
        })
    result = {"model": "antelopev2", "count": len(results), "faces": results}
    if reference is not None:
        if not reference or len(reference) > MAX_IMAGE_BYTES:
            raise ValueError("Некорректное сравнительное фото.")
        try:
            with Image.open(io.BytesIO(reference)) as source:
                if source.format not in {"JPEG", "PNG"} or source.width * source.height > 25_000_000:
                    raise ValueError("Некорректное сравнительное фото.")
                ref_pixels = np.asarray(ImageOps.exif_transpose(source).convert("RGB"))[:, :, ::-1].copy()
        except (OSError, Image.DecompressionBombError) as exc:
            raise ValueError("Не удалось прочитать сравнительное фото.") from exc
        with _lock:
            ref_faces = _engine.get(ref_pixels)
        if len(faces) != 1 or len(ref_faces) != 1:
            raise ValueError("Для сравнения на каждом фото должно быть ровно одно лицо.")
        a, b = faces[0].normed_embedding, ref_faces[0].normed_embedding
        if a is None or b is None:
            raise FaceModelUnavailable("Модель не вернула признаки лица.")
        result["cosine_similarity"] = round(float(np.dot(a, b)), 4)
    return result
