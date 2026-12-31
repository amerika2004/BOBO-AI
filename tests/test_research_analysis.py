import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from jarvis.research_analysis import analyze


class ResearchAnalysisTests(unittest.TestCase):
    def test_only_quotes_present_in_sources_are_kept(self):
        client = Mock()
        client.structured_chat.return_value = {"findings": [
            {"claim": "Scene loads", "source": 0, "quote": "Scene loads slowly."},
            {"claim": "Invented", "source": 0, "quote": "Missing quote"},
            {"claim": "Wrong source", "source": 2, "quote": "Scene loads slowly."}]}
        pages = [SimpleNamespace(title="Page", url="https://example.com", content="Scene loads slowly.")]
        findings = analyze(client, "scene", pages)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].url, pages[0].url)
