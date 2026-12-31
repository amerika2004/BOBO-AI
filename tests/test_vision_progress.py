import unittest
from unittest.mock import Mock, patch

from jarvis.researcher import SearchResult
from jarvis.vision.progress import process


class ProgressTests(unittest.TestCase):
    def test_web_reports_stages_and_result(self):
        researcher = Mock()
        researcher.search.return_value = [SearchResult("Title", "https://example.org", "Text")]
        researcher.fetch.return_value = Mock()
        with patch("jarvis.research_analysis.analyze", return_value=[]):
            events = list(process("web", {"query": "topic"}, Mock(), researcher))
        self.assertEqual([event["percent"] for event in events], [10, 25, 70, 100])
        self.assertEqual(events[-1]["result"]["items"][0]["title"], "Title")

    def test_image_reports_comparison_before_description(self):
        with patch("jarvis.vision.faces.analyze_faces", return_value={"count": 1}), \
             patch("jarvis.vision.describe_image", return_value="Description"):
            events = list(process("image", {"image": "YQ==", "reference": "Yg==",
                                             "question": "Describe"}, Mock(), Mock()))
        self.assertEqual([event["percent"] for event in events], [15, 50, 90, 100])
        self.assertIn("Сравнение", events[0]["stage"])
        self.assertEqual(events[-1]["result"]["description"], "Description")

    def test_invalid_kind_is_rejected(self):
        with self.assertRaises(ValueError):
            list(process("unknown", {}, Mock(), Mock()))
