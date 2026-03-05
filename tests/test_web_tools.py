"""
tests/test_web_tools.py

测试 claw/tools/builtin/web_tools.py
  - web_search: 无 API Key 时返回配置说明、DDG 已被移除
  - web_search: Brave / Tavily 调用（mock httpx 避免真实网络请求）
  - web_fetch:  正常获取、URL 格式校验（mock httpx）
"""

import os
import unittest
from unittest.mock import AsyncMock, MagicMock, patch


def _clear_api_keys():
    os.environ.pop("BRAVE_API_KEY", None)
    os.environ.pop("TAVILY_API_KEY", None)


class TestWebSearchNoKey(unittest.IsolatedAsyncioTestCase):
    """未配置任何 API Key 时应返回友好的配置说明。"""

    def setUp(self):
        _clear_api_keys()

    async def test_no_api_key_returns_config_hint(self):
        from claw.tools.builtin.web_tools import web_search
        result = await web_search.run_async({"query": "test"})
        self.assertIn("Error", result)
        # 应包含至少一个申请链接或配置说明
        self.assertTrue(
            "BRAVE_API_KEY" in result or "TAVILY_API_KEY" in result
        )

    async def test_empty_query_returns_error(self):
        from claw.tools.builtin.web_tools import web_search
        result = await web_search.run_async({"query": ""})
        self.assertIn("Error", result)
        self.assertIn("query", result.lower())

    def test_no_ddg_method(self):
        """确认 DuckDuckGo 方法已被完全移除。"""
        from claw.tools.builtin.web_tools import WebSearchTool
        self.assertFalse(hasattr(WebSearchTool, "_search_ddg"))


class TestWebSearchBrave(unittest.IsolatedAsyncioTestCase):
    """配置 BRAVE_API_KEY 时应调用 Brave Search API。"""

    def setUp(self):
        _clear_api_keys()
        os.environ["BRAVE_API_KEY"] = "test_brave_key"

    def tearDown(self):
        _clear_api_keys()

    async def test_brave_called_with_key(self):
        from claw.tools.builtin.web_tools import web_search

        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.json.return_value = {
            "web": {
                "results": [
                    {"title": "Result 1", "url": "https://example.com", "description": "desc1"},
                    {"title": "Result 2", "url": "https://other.com", "description": "desc2"},
                ]
            }
        }

        with patch("httpx.AsyncClient") as mock_client_cls:
            mock_client = AsyncMock()
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock(return_value=None)
            mock_client.get = AsyncMock(return_value=mock_resp)
            mock_client_cls.return_value = mock_client

            result = await web_search.run_async({"query": "python tutorial"})

        self.assertIn("Result 1", result)
        self.assertIn("example.com", result)

    async def test_brave_no_results(self):
        from claw.tools.builtin.web_tools import web_search

        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.json.return_value = {"web": {"results": []}}

        with patch("httpx.AsyncClient") as mock_client_cls:
            mock_client = AsyncMock()
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock(return_value=None)
            mock_client.get = AsyncMock(return_value=mock_resp)
            mock_client_cls.return_value = mock_client

            result = await web_search.run_async({"query": "xyzzy_no_results"})

        self.assertIn("No results", result)

    async def test_brave_failure_falls_back_to_tavily(self):
        """Brave 失败且配置了 Tavily 时应回退到 Tavily。"""
        _clear_api_keys()
        os.environ["BRAVE_API_KEY"] = "bad_key"
        os.environ["TAVILY_API_KEY"] = "fallback_key"

        from claw.tools.builtin.web_tools import web_search

        tavily_resp = MagicMock()
        tavily_resp.raise_for_status = MagicMock()
        tavily_resp.json.return_value = {
            "results": [{"title": "Tavily Result", "url": "https://t.com", "content": "tc"}]
        }

        call_count = {"n": 0}

        async def fake_get(*args, **kwargs):
            raise Exception("Brave down")

        async def fake_post(*args, **kwargs):
            return tavily_resp

        with patch("httpx.AsyncClient") as mock_client_cls:
            mock_client = AsyncMock()
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock(return_value=None)
            mock_client.get = fake_get
            mock_client.post = fake_post
            mock_client_cls.return_value = mock_client

            result = await web_search.run_async({"query": "fallback test"})

        self.assertIn("Tavily Result", result)

        _clear_api_keys()


class TestWebFetch(unittest.IsolatedAsyncioTestCase):

    async def test_invalid_url_scheme(self):
        from claw.tools.builtin.web_tools import web_fetch
        result = await web_fetch.run_async({"url": "ftp://example.com"})
        self.assertIn("Error", result)
        self.assertIn("http", result.lower())

    async def test_missing_url(self):
        from claw.tools.builtin.web_tools import web_fetch
        result = await web_fetch.run_async({})
        self.assertIn("Error", result)

    async def test_fetch_html(self):
        from claw.tools.builtin.web_tools import web_fetch

        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.headers = {"content-type": "text/html; charset=utf-8"}
        mock_resp.text = "<html><body><h1>Hello</h1><p>World</p></body></html>"

        with patch("httpx.AsyncClient") as mock_client_cls:
            mock_client = AsyncMock()
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock(return_value=None)
            mock_client.get = AsyncMock(return_value=mock_resp)
            mock_client_cls.return_value = mock_client

            result = await web_fetch.run_async({"url": "https://example.com"})

        self.assertIn("Hello", result)
        self.assertIn("World", result)
        # HTML 标签应被剥离
        self.assertNotIn("<h1>", result)

    async def test_fetch_truncation(self):
        from claw.tools.builtin.web_tools import web_fetch

        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.headers = {"content-type": "text/plain"}
        mock_resp.text = "x" * 100_000  # 超过默认限制

        with patch("httpx.AsyncClient") as mock_client_cls:
            mock_client = AsyncMock()
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock(return_value=None)
            mock_client.get = AsyncMock(return_value=mock_resp)
            mock_client_cls.return_value = mock_client

            result = await web_fetch.run_async({
                "url": "https://example.com",
                "max_chars": 100,
            })

        self.assertIn("truncated", result.lower())


if __name__ == "__main__":
    unittest.main()
