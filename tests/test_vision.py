import base64
import unittest
from unittest.mock import Mock

from jarvis.vision import describe_image


class VisionTests(unittest.TestCase):
    def test_description_sends_image_to_local_client(self):
        client = Mock()
        client._request.return_value = {"message": {"content": "Описание"}}
        image = b"\x89PNG\r\n\x1a\nexample"
        self.assertEqual(describe_image(client, image, "vision-model"), "Описание")
        payload = client._request.call_args.args[1]
        self.assertEqual(payload["messages"][0]["images"], [base64.b64encode(image).decode()])

    def test_invalid_image_is_rejected(self):
        with self.assertRaises(ValueError):
            describe_image(Mock(), b"not an image", "vision-model")
