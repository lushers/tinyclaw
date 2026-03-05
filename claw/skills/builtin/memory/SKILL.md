---
name: memory
description: "Remember important facts, user preferences, and context across conversations using MEMORY.md"
always: true
metadata:
  nanobot:
    emoji: "🧠"
---

# Memory Skill

You have access to a persistent memory file at `MEMORY.md` in the workspace root.
Use it to remember facts about the user, ongoing tasks, and important context across conversations.

## When to Use Memory

- User shares a preference (e.g., "I prefer Python 3.10", "call me Alex")
- A task spans multiple conversations (e.g., an ongoing project)
- You learn important facts that should be recalled later

## Memory Operations

**Read memory** (do this at the start of relevant conversations):
```
read_file("MEMORY.md")
```

**Update memory** (add new facts without deleting existing ones):
```
edit_file(
  path="MEMORY.md",
  old_string="<!-- end of memory -->",
  new_string="- User prefers dark mode\n<!-- end of memory -->"
)
```

**Initialize memory** (if MEMORY.md does not exist):
```
write_file(
  path="MEMORY.md",
  content="# Memory\n\n<!-- end of memory -->\n"
)
```

## Guidelines

- Keep entries concise (one line per fact)
- Include date context for time-sensitive facts: `[2026-03] ...`
- Do not store sensitive information (passwords, keys)
- Proactively mention when you've recalled something from memory
