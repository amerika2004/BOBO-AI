import argparse
import io
import os
from pathlib import Path

from jarvis.config import Settings
from jarvis.ollama import OllamaClient
from jarvis.vision import describe_image


def main():
    parser = argparse.ArgumentParser(description="Describe an image with a local Ollama model")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--image", type=Path)
    source.add_argument("--screen", action="store_true", help="Capture the current screen once")
    parser.add_argument("--model", default=os.getenv("JARVIS_VISION_MODEL", ""))
    parser.add_argument("--question", default="Опиши изображение")
    args = parser.parse_args()
    if args.screen:
        try:
            from PIL import ImageGrab
        except ImportError:
            parser.error("Screen capture requires Pillow")
        buffer = io.BytesIO()
        ImageGrab.grab().save(buffer, format="PNG")
        image = buffer.getvalue()
    else:
        image = args.image.read_bytes()
    print(describe_image(OllamaClient(Settings.from_env()), image, args.model, args.question))


if __name__ == "__main__":
    main()
