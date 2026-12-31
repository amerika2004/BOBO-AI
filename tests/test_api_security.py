import unittest

from jarvis.api import origin_is_allowed


class OriginSecurityTests(unittest.TestCase):
    def test_non_browser_api_clients_without_origin_remain_supported(self):
        self.assertTrue(origin_is_allowed(None, "127.0.0.1:8765"))

    def test_localhost_same_origin_is_allowed(self):
        self.assertTrue(origin_is_allowed("http://127.0.0.1:8765", "127.0.0.1:8765"))

    def test_https_reverse_proxy_same_origin_is_allowed(self):
        self.assertTrue(origin_is_allowed(
            "https://boboai.ddns.net", "boboai.ddns.net", "https"
        ))

    def test_cross_origin_and_null_origin_are_rejected(self):
        self.assertFalse(origin_is_allowed(
            "https://attacker.example", "boboai.ddns.net", "https"
        ))
        self.assertFalse(origin_is_allowed("null", "127.0.0.1:8765"))
