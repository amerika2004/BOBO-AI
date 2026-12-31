import importlib.util
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

try:
    import numpy as np
    from PIL import Image
except ImportError:
    np = None

if importlib.util.find_spec("insightface") is None:
    np = None

from jarvis.vision import faces


@unittest.skipIf(np is None, "face dependencies not installed")
class FaceTests(unittest.TestCase):
    def test_comparison_uses_embeddings_without_returning_them(self):
        buffer = io.BytesIO()
        Image.new("RGB", (100, 100)).save(buffer, format="PNG")
        face = Mock(bbox=[10, 20, 50, 60], det_score=0.95,
                    normed_embedding=np.array([1., 0.]))
        engine = Mock()
        engine.get.return_value = [face]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            folder = root / "models" / "antelopev2"
            folder.mkdir(parents=True)
            (folder / "test.onnx").touch()
            with patch.object(faces, "MODEL_ROOT", root), patch.object(faces, "_engine", engine):
                result = faces.analyze_faces(buffer.getvalue(), buffer.getvalue())
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["cosine_similarity"], 1.)
        self.assertEqual(result["faces"][0]["box"], [.1, .2, .5, .6])
        self.assertNotIn("embedding", str(result))

    def test_missing_model_is_reported(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(faces, "MODEL_ROOT", Path(temporary)), \
             self.assertRaises(faces.FaceModelUnavailable):
            faces.analyze_faces(b"image")
