---
name: coding
description: "Software development assistance — write, read, edit, run, and debug code in the workspace"
always: false
metadata:
  nanobot:
    emoji: "💻"
---

# Coding Skill

You can help with software development tasks using the file system and bash tools.

## Available Tools

| Tool | Purpose |
|------|---------|
| `read_file` | Read source files |
| `write_file` | Create new files |
| `edit_file` | Modify existing files (precise string replacement) |
| `list_files` | Browse directory structure |
| `bash` | Run commands, tests, scripts |

## Workflow

### Understand before modifying
Always read the file first:
```
read_file("src/main.py")
```

### Make targeted edits
Prefer `edit_file` over `write_file` for existing files:
```
edit_file(
  path="src/main.py",
  old_string="def hello():\n    pass",
  new_string="def hello():\n    print('Hello, world!')"
)
```

### Run and verify
```
bash("python -m pytest tests/ -v")
```

## Best Practices

- Read before you edit — never guess the current content
- Keep `old_string` unique in the file (add surrounding context if needed)
- After editing, verify by reading the modified section
- When creating new files, check if a similar file already exists first
- Run tests after significant changes
- Use relative paths from workspace root
