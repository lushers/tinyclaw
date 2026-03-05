---
name: web
description: "Search the web and retrieve web page content for up-to-date information"
always: false
metadata:
  nanobot:
    emoji: "🌐"
    requires:
      env: ["BRAVE_API_KEY", "TAVILY_API_KEY"]
---

# Web Skill

Use web tools to retrieve current information when your training knowledge is insufficient or outdated.

## Tools

### `web_search` — Search the web
```
web_search(query="Python 3.13 release notes")
web_search(query="current Bitcoin price", max_results=3)
```

### `web_fetch` — Read a specific URL
```
web_fetch(url="https://docs.python.org/3/whatsnew/3.13.html")
web_fetch(url="https://api.github.com/repos/user/repo", max_chars=5000)
```

## When to Search

- Current events, news, prices, weather
- Documentation for libraries/frameworks
- User-provided links that need to be read
- Any fact that may have changed since training

## Best Practices

- Start with `web_search` to find relevant sources
- Use `web_fetch` to read the most relevant result in detail
- Cite sources in your response (include the URL)
- If the first search yields poor results, refine the query
- Do not repeat the same search query twice
