"""Progress events for interactive vision and text research."""
import base64
from dataclasses import asdict

from jarvis.ollama import OllamaError


def process(kind, payload, ollama, researcher):
    if kind == "image":
        from jarvis.vision import describe_image
        from jarvis.vision.faces import analyze_faces
        import os

        if not isinstance(payload.get("question"), str) or not 1 <= len(payload["question"].strip()) <= 2000:
            raise ValueError("Некорректный вопрос.")
        image = base64.b64decode(payload["image"], validate=True)
        reference = (base64.b64decode(payload["reference"], validate=True)
                     if payload.get("reference") else None)
        yield {"stage": "Сравнение фотографий" if reference else "Обнаружение лиц", "percent": 15}
        faces = analyze_faces(image, reference)
        yield {"stage": "Описание изображения", "percent": 50}
        model = os.getenv("JARVIS_VISION_MODEL", "qwen2.5vl:7b").strip()
        description, vision_error = None, None
        if model:
            try:
                description = describe_image(
                    ollama, image, model, payload["question"],
                    context=f"AntelopeV2 обнаружил лиц: {faces['count']}. Детектор может ошибаться.")
            except OllamaError:
                vision_error = "Модель описания недоступна."
        yield {"stage": "Подготовка результата", "percent": 90}
        yield {"percent": 100, "result": {"face_analysis": faces, "description": description,
                                          "vision_error": vision_error}}
    elif kind == "web":
        from jarvis.research_analysis import analyze
        from jarvis.researcher import ResearchError

        query = payload.get("query")
        if not isinstance(query, str):
            raise ValueError("Введите текстовый запрос.")
        yield {"stage": "Поиск источников", "percent": 10}
        results = researcher.search(query, limit=5)
        pages = []
        for index, item in enumerate(results[:3]):
            yield {"stage": f"Чтение источника {index + 1} из {min(3, len(results))}",
                   "percent": 25 + index * 15}
            try:
                pages.append(researcher.fetch(item.url))
            except ResearchError:
                continue
        yield {"stage": "Составление сводки", "percent": 70}
        summary_error = None
        try:
            findings = analyze(ollama, query, pages)
        except OllamaError:
            findings = []
            summary_error = "Сводка недоступна. Источники показаны ниже."
        yield {"percent": 100, "result": {"items": [asdict(item) for item in results],
                                         "findings": [asdict(item) for item in findings],
                                         "summary_error": summary_error}}
    else:
        raise ValueError("Неизвестный тип обработки.")
