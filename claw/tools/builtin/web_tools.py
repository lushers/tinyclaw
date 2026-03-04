"""
claw/tools/builtin/web_tools.py - 网络工具

web_search  搜索网页（默认 DuckDuckGo，无需 API Key；
            设置 TAVILY_API_KEY 则自动切换到 Tavily 提高质量）
web_fetch   获取网页内容并提取文本

依赖：httpx（pip install httpx）
"""

from __future__ import annotations

import html
import json
import logging
import os
import re
from typing import Optional

from tiny_adk import BaseTool

logger = logging.getLogger(__name__)

_TIMEOUT = 15.0
MAX_FETCH_CHARS = 20_000
MAX_SEARCH_RESULTS = 5


def _strip_html(text: str) -> str:
    """简单 HTML → 纯文本（不引入 BeautifulSoup 依赖）。"""
    # 移除 script/style 块
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.DOTALL | re.IGNORECASE)
    # 移除标签
    text = re.sub(r"<[^>]+>", " ", text)
    # 解码 HTML 实体
    text = html.unescape(text)
    # 合并空白
    text = re.sub(r"\s+", " ", text).strip()
    return text


# ── web_search ────────────────────────────────────────────────────────────────

class WebSearchTool(BaseTool):
    name: str = "web_search"
    description: str = (
        "Search the web and return a list of relevant results with titles, URLs, and snippets. "
        "Use this to find current information, documentation, or news."
    )

    async def run_async(self, args: dict, context=None) -> str:
        query = args.get("query", "").strip()
        max_results = min(int(args.get("max_results", MAX_SEARCH_RESULTS)), 10)

        if not query:
            return "Error: query is required"

        try:
            import httpx
        except ImportError:
            return "Error: httpx not installed. Run: pip install httpx"

        # 优先使用 Tavily（质量更好），回退到 DuckDuckGo
        tavily_key = os.environ.get("TAVILY_API_KEY", "")
        if tavily_key:
            return await self._search_tavily(query, max_results, tavily_key)
        return await self._search_ddg(query, max_results)

    async def _search_tavily(self, query: str, max_results: int, api_key: str) -> str:
        import httpx

        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                resp = await client.post(
                    "https://api.tavily.com/search",
                    json={
                        "api_key": api_key,
                        "query": query,
                        "max_results": max_results,
                        "search_depth": "basic",
                    },
                )
                resp.raise_for_status()
                data = resp.json()

            results = data.get("results", [])
            if not results:
                return f"No results found for: {query}"

            lines = [f"Search results for: {query}\n"]
            for i, r in enumerate(results[:max_results], 1):
                lines.append(f"{i}. {r.get('title', 'No title')}")
                lines.append(f"   URL: {r.get('url', '')}")
                lines.append(f"   {r.get('content', '')[:300]}\n")
            return "\n".join(lines)

        except Exception as exc:
            logger.warning(f"Tavily search failed: {exc}, falling back to DDG")
            return await self._search_ddg(query, max_results)

    async def _search_ddg(self, query: str, max_results: int) -> str:
        """DuckDuckGo Lite (HTML scraping, no API key)."""
        import httpx

        try:
            async with httpx.AsyncClient(
                timeout=_TIMEOUT,
                follow_redirects=True,
                headers={"User-Agent": "Mozilla/5.0 (compatible; ClawBot/1.0)"},
            ) as client:
                resp = await client.get(
                    "https://lite.duckduckgo.com/lite/",
                    params={"q": query},
                )
                resp.raise_for_status()
                body = resp.text

            # 从 DuckDuckGo Lite 提取结果（结构化 HTML）
            results = self._parse_ddg_lite(body, max_results)
            if not results:
                return f"No results found for: {query}"

            lines = [f"Search results for: {query}\n"]
            for i, (title, url, snippet) in enumerate(results, 1):
                lines.append(f"{i}. {title}")
                lines.append(f"   URL: {url}")
                if snippet:
                    lines.append(f"   {snippet[:250]}")
                lines.append("")
            return "\n".join(lines)

        except Exception as exc:
            return f"Error searching: {exc}"

    @staticmethod
    def _parse_ddg_lite(html_text: str, max_results: int) -> list[tuple[str, str, str]]:
        results = []
        # DDG Lite 将链接放在 <a class="result-link"> 里
        links = re.findall(
            r'<a[^>]+class="result-link"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
            html_text, re.DOTALL
        )
        snippets = re.findall(
            r'<td[^>]+class="result-snippet"[^>]*>(.*?)</td>',
            html_text, re.DOTALL
        )
        for i, (url, title) in enumerate(links[:max_results]):
            snippet = _strip_html(snippets[i]) if i < len(snippets) else ""
            results.append((_strip_html(title), url, snippet))
        return results

    def to_function_declaration(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                    "max_results": {
                        "type": "integer",
                        "description": f"Number of results to return (default: {MAX_SEARCH_RESULTS}, max: 10)",
                    },
                },
                "required": ["query"],
            },
        }


# ── web_fetch ─────────────────────────────────────────────────────────────────

class WebFetchTool(BaseTool):
    name: str = "web_fetch"
    description: str = (
        "Fetch the content of a URL and return it as plain text. "
        "Strips HTML tags. Use to read articles, documentation, or API responses."
    )

    async def run_async(self, args: dict, context=None) -> str:
        url = args.get("url", "").strip()
        max_chars = min(int(args.get("max_chars", MAX_FETCH_CHARS)), MAX_FETCH_CHARS * 2)

        if not url:
            return "Error: url is required"
        if not url.startswith(("http://", "https://")):
            return "Error: url must start with http:// or https://"

        try:
            import httpx
        except ImportError:
            return "Error: httpx not installed. Run: pip install httpx"

        try:
            async with httpx.AsyncClient(
                timeout=_TIMEOUT,
                follow_redirects=True,
                headers={"User-Agent": "Mozilla/5.0 (compatible; ClawBot/1.0)"},
            ) as client:
                resp = await client.get(url)
                resp.raise_for_status()

            content_type = resp.headers.get("content-type", "")
            if "text/html" in content_type or "text/plain" in content_type:
                text = _strip_html(resp.text) if "html" in content_type else resp.text
            elif "application/json" in content_type:
                try:
                    data = resp.json()
                    text = json.dumps(data, ensure_ascii=False, indent=2)
                except Exception:
                    text = resp.text
            else:
                return f"Unsupported content type: {content_type}"

            if len(text) > max_chars:
                text = text[:max_chars] + f"\n\n[... truncated at {max_chars} chars ...]"

            return f"[{url}]\n\n{text}"

        except Exception as exc:
            return f"Error fetching {url}: {exc}"

    def to_function_declaration(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "URL to fetch"},
                    "max_chars": {
                        "type": "integer",
                        "description": f"Max chars to return (default: {MAX_FETCH_CHARS})",
                    },
                },
                "required": ["url"],
            },
        }


web_search = WebSearchTool()
web_fetch = WebFetchTool()
