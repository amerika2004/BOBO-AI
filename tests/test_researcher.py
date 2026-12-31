import unittest

from jarvis.researcher import ResearchError, _PageTextParser, _SearchParser
from jarvis.tools.windows import parse_voice_request


class SearchHtmlParserTests(unittest.TestCase):
    def test_parses_duckduckgo_html_result_and_redirect_url(self):
        parser = _SearchParser()
        parser.feed(
            '<div class="result"><div class="result__title">'
            '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fdoc">'
            "Official docs</a></div><div class=\"result__snippet\">The current API guide</div></div>"
        )
        parser.close()
        self.assertEqual(len(parser.items), 1)
        self.assertEqual(parser.items[0].url, "https://example.com/doc")
        self.assertEqual(parser.items[0].title, "Official docs")
        self.assertEqual(parser.items[0].snippet, "The current API guide")

    def test_parses_duckduckgo_lite_result(self):
        parser = _SearchParser()
        parser.feed(
            '<a class="result-link" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com">'
            "Example page</a><td class=\"result-snippet\">A short source snippet</td>"
        )
        parser.close()
        self.assertEqual(len(parser.items), 1)
        self.assertEqual(parser.items[0].url, "https://example.com")
        self.assertEqual(parser.items[0].snippet, "A short source snippet")

    def test_page_parser_omits_script_and_style_content(self):
        parser = _PageTextParser()
        parser.feed(
            "<html><head><title>Useful page</title><script>secret()</script></head>"
            "<body><main><p>Verified text</p><style>hidden</style></main></body></html>"
        )
        parser.close()
        self.assertEqual(" ".join(parser.title_parts), "Useful page")
        text = " ".join(parser.parts)
        self.assertIn("Verified text", text)
        self.assertNotIn("secret", text)
        self.assertNotIn("hidden", text)


class ResearchSafetyAndRoutingTests(unittest.TestCase):
    def test_rejects_local_or_non_http_urls(self):
        for url in (
            "file:///C:/Windows/win.ini",
            "http://127.0.0.1/admin",
            "http://localhost/private",
            "http://192.168.1.1/",
        ):
            with self.subTest(url=url):
                from jarvis.researcher import WebResearcher

                self.assertFalse(WebResearcher._is_public_url(url))

    def test_current_information_requests_are_routed_to_research(self):
        for phrase in (
            "Проверь актуальную погоду в Москве",
            "Найди последние новости по GTA 6",
            "Поищи документацию Ollama API",
        ):
            with self.subTest(phrase=phrase):
                request = parse_voice_request(phrase)
                self.assertIsNotNone(request)
                self.assertEqual(request.kind, "research")

    def test_search_provider_error_is_a_controlled_error(self):
        self.assertTrue(issubclass(ResearchError, ValueError))


if __name__ == "__main__":
    unittest.main()


    def test_redirect_target_rejects_private_networks(self):
        from jarvis.researcher import WebResearcher

        with self.assertRaises(ResearchError):
            WebResearcher._redirect_target("https://example.com/start", "http://127.0.0.1/admin")

    def test_redirect_target_resolves_relative_locations(self):
        from jarvis.researcher import WebResearcher

        self.assertEqual(
            WebResearcher._redirect_target("https://example.com/docs/start", "../api"),
            "https://example.com/api",
        )
