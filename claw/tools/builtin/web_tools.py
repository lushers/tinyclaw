"""
claw/tools/builtin/web_tools.py - 网络工具

web_search  搜索网页
  优先级：Brave Search API (BRAVE_API_KEY) > Tavily (TAVILY_API_KEY)
  两者均未配置时返回带配置说明的错误信息。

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

_NO_SEARCH_KEY_MSG = """\
Error: no search API key configured.
Please set one of:
  BRAVE_API_KEY   – get a free key at https://brave.com/search/api/
  TAVILY_API_KEY  – get a free key at https://tavily.com/
Then restart the gateway."""


def _strip_html(text: str) -> str:
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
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

        brave_key = os.environ.get("BRAVE_API_KEY", "")
        tavily_key = os.environ.get("TAVILY_API_KEY", "")

        if brave_key:
            return await self._search_brave(query, max_results, brave_key)
        if tavily_key:
            return await self._search_tavily(query, max_results, tavily_key)
        return _NO_SEARCH_KEY_MSG

    # ── Brave Search ─────────────────────────────────────────────────────────

    async def _search_brave(self, query: str, max_results: int, api_key: str) -> str:
        import httpx

        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                resp = await client.get(
                    "https://api.search.brave.com/res/v1/web/search",
                    params={"q": query, "count": max_results, "text_decorations": False},
                    headers={"Accept": "application/json", "X-Subscription-Token": api_key},
                )
                resp.raise_for_status()
                data = resp.json()

            results = data.get("web", {}).get("results", [])
            if not results:
                return f"No results found for: {query}"

            lines = [f"Search results for: {query}\n"]
            for i, r in enumerate(results[:max_results], 1):
                lines.append(f"{i}. {r.get('title', 'No title')}")
                lines.append(f"   URL: {r.get('url', '')}")
                desc = r.get("description", "")
                if desc:
                    lines.append(f"   {desc[:300]}")
                lines.append("")
            return "\n".join(lines)

        except Exception as exc:
            logger.warning("Brave search failed: %s", exc)
            tavily_key = os.environ.get("TAVILY_API_KEY", "")
            if tavily_key:
                logger.info("Falling back to Tavily")
                return await self._search_tavily(query, max_results, tavily_key)
            return f"Error: Brave search failed: {exc}"

    # ── Tavily ───────────────────────────────────────────────────────────────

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
            return f"Error: Tavily search failed: {exc}"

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
                max_redirects=5,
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
