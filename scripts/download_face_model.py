"""Install the official AntelopeV2 model pack into the project data directory."""
import hashlib
from pathlib import Path, PurePosixPath
import zipfile

import requests

ROOT = Path(__file__).resolve().parents[1] / "data" / "face-models"
URL = "https://github.com/deepinsight/insightface/releases/download/model-zoo/antelopev2.zip"
SHA256 = "8e182f14fc6e80b3bfa375b33eb6cff7ee05d8ef7633e738d1c89021dcf0c5c5"


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    archive = ROOT / "antelopev2.zip"
    if not archive.exists() or checksum(archive) != SHA256:
        partial = ROOT / "antelopev2.zip.part"
        with requests.get(URL, stream=True, timeout=(20, 120)) as response:
            response.raise_for_status()
            with partial.open("wb") as output:
                for chunk in response.iter_content(1024 * 1024):
                    output.write(chunk)
        if checksum(partial) != SHA256:
            raise RuntimeError("AntelopeV2 checksum mismatch")
        partial.replace(archive)
    target = ROOT / "models" / "antelopev2"
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as pack:
        for entry in pack.infolist():
            if entry.filename.lower().endswith(".onnx"):
                with pack.open(entry) as source, (target / PurePosixPath(entry.filename).name).open("wb") as dest:
                    import shutil
                    shutil.copyfileobj(source, dest)
    print("Installed AntelopeV2:", target)


if __name__ == "__main__":
    main()
