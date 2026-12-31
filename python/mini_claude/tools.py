"""Tool definitions and execution — 10 tools with 5 permission modes.
Tool system inspired by Claude Code's published design: read_file, write_file, edit_file, list_files,
grep_search, run_shell, skill, enter/exit_plan_mode, agent."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import locale
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from .memory import get_memory_dir, read_memory_text
from .frontmatter import parse_frontmatter

# ─── Permission modes ──────────────────────────────────────

PermissionMode = str  # "default" | "plan" | "acceptEdits" | "bypassPermissions" | "dontAsk" | "auto"

READ_TOOLS = {"read_file", "list_files", "grep_search", "web_fetch"}
EDIT_TOOLS = {"write_file", "edit_file"}

# Concurrency-safe tools can run in parallel (read-only, no side effects)
CONCURRENCY_SAFE_TOOLS = {"read_file", "list_files", "grep_search", "web_fetch"}

IS_WIN = sys.platform == "win32"

# ─── Type alias ──────────────────────────────────────────────

ToolDef = dict  # Anthropic tool schema dict

# ─── Tool definitions ───────────────────────────────────────

tool_definitions: list[ToolDef] = [
    {
        "name": "read_file",
        "description": "Read a file with line numbers. Read an existing file before editing or overwriting it, and read it again if it changes.",
        "input_schema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "The path to the file to read"},
            },
            "required": ["file_path"],
        },
    },
    {
        "name": "write_file",
        "description": "Write content to a file and return its path. Creates new files or overwrites existing files; read existing files first.",
        "input_schema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "The path to the file to write"},
                "content": {"type": "string", "description": "The content to write to the file"},
            },
            "required": ["file_path", "content"],
        },
    },
    {
        "name": "edit_file",
        "description": "Edit a file by replacing a unique old_string with new content. Read the file first; include exact whitespace and indentation.",
        "input_schema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "The path to the file to edit"},
                "old_string": {"type": "string", "description": "The exact string to find and replace"},
                "new_string": {"type": "string", "description": "The string to replace it with"},
            },
            "required": ["file_path", "old_string", "new_string"],
        },
    },
    {
        "name": "list_files",
        "description": "List files matching a glob pattern. Returns matching file paths.",
        "input_schema": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": 'Glob pattern to match files (e.g., "**/*.ts", "src/**/*")'},
                "path": {"type": "string", "description": "Base directory to search from. Defaults to current directory."},
            },
            "required": ["pattern"],
        },
    },
    {
        "name": "grep_search",
        "description": "Search for a pattern in files. Returns matching lines with file paths and line numbers.",
        "input_schema": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "The regex pattern to search for"},
                "path": {"type": "string", "description": "Directory or file to search in. Defaults to current directory."},
                "include": {"type": "string", "description": 'File glob pattern to include (e.g., "*.ts", "*.py")'},
            },
            "required": ["pattern"],
        },
    },
    {
        "name": "run_shell",
        "description": "Execute a shell command and return its output. Use this for running tests, installing packages, git operations, etc.",
        "input_schema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "The shell command to execute"},
                "timeout": {"type": "number", "description": "Timeout in milliseconds (default: 30000)"},
            },
            "required": ["command"],
        },
    },
    {
        "name": "skill",
        "description": "Invoke a registered skill by name. Skills are prompt templates loaded from .claude/skills/. Returns the skill's resolved prompt to follow.",
        "input_schema": {
            "type": "object",
            "properties": {
                "skill_name": {"type": "string", "description": "The name of the skill to invoke"},
                "args": {"type": "string", "description": "Optional arguments to pass to the skill"},
            },
            "required": ["skill_name"],
        },
    },
    {
        "name": "web_fetch",
        "description": "Fetch a URL and return its content as text. For HTML pages, tags are stripped to return readable text. For JSON/text responses, content is returned directly.",
        "input_schema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "The URL to fetch"},
                "max_length": {"type": "number", "description": "Maximum content length in characters (default 50000)"},
            },
            "required": ["url"],
        },
    },
    {
        "name": "enter_plan_mode",
        "description": "Enter plan mode to switch to a read-only planning phase. In plan mode, you can only read files and write markdown design docs under doc/plan/.",
        "input_schema": {"type": "object", "properties": {}},
        "deferred": True,
    },
    {
        "name": "exit_plan_mode",
        "description": "Exit plan mode after writing your plan document(s) under doc/plan/. Optionally specify which plan_files and/or inline plan_text to display for user approval.",
        "input_schema": {
            "type": "object",
            "properties": {
                "plan_files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of markdown file paths under doc/plan/ to present for approval.",
                },
                "plan_text": {
                    "type": "string",
                    "description": "Optional inline plan summary/content to display directly for approval.",
                },
            },
        },
        "deferred": True,
    },
    {
        "name": "agent",
        "description": "Launch a sub-agent to handle a task autonomously. Sub-agents have isolated context and return their result. Types: 'explore' (read-only), 'plan' (read-only, structured planning), 'general' (full tools).",
        "input_schema": {
            "type": "object",
            "properties": {
                "description": {"type": "string", "description": "Short (3-5 word) description of the sub-agent's task"},
                "prompt": {"type": "string", "description": "Detailed task instructions for the sub-agent"},
                "type": {"type": "string", "enum": ["explore", "plan", "general"], "description": "Agent type. Default: general"},
            },
            "required": ["description", "prompt"],
        },
    },
    # ─── Tool search (deferred tool loader) ─────────────────────
    {
        "name": "tool_search",
        "description": "Search for available tools by name or keyword. Returns full schema definitions for matching deferred tools so you can use them.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Tool name or search keywords"},
            },
            "required": ["query"],
        },
    },
]

# ─── Deferred tool activation ───────────────────────────────

_activated_tools: set[str] = set()


def reset_activated_tools() -> None:
    _activated_tools.clear()


def get_active_tool_definitions(all_tools: list[ToolDef] | None = None) -> list[ToolDef]:
    """Return tool definitions, excluding deferred tools that haven't been activated.
    Strips the 'deferred' key so it's not sent to the API."""
    tools = all_tools if all_tools is not None else tool_definitions
    return [
        {k: v for k, v in t.items() if k != "deferred"}
        for t in tools
        if not t.get("deferred") or t["name"] in _activated_tools
    ]


def get_deferred_tool_names(all_tools: list[ToolDef] | None = None) -> list[str]:
    """Return names of deferred tools that haven't been activated yet."""
    tools = all_tools if all_tools is not None else tool_definitions
    return [t["name"] for t in tools if t.get("deferred") and t["name"] not in _activated_tools]


# ─── Tool execution ─────────────────────────────────────────


def _decode_text(data: bytes, *, errors: str = "strict") -> tuple[str, str]:
    encoding = "utf-8-sig" if data.startswith(b"\xef\xbb\xbf") else "utf-8"
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError:
        encoding = locale.getencoding()
        text = data.decode(encoding, errors=errors)
    return text.replace("\r\n", "\n").replace("\r", "\n"), encoding


def _read_text_with_encoding(path: Path) -> tuple[str, str]:
    return _decode_text(path.read_bytes())


def _read_file(inp: dict, data: bytes | None = None) -> str:
    try:
        content, _ = _decode_text(data if data is not None else Path(inp["file_path"]).read_bytes())
        lines = content.split("\n")
        numbered = "\n".join(f"{i+1:4d} | {line}" for i, line in enumerate(lines))
        return numbered
    except Exception as e:
        return f"Error reading file: {e}"


def _write_file(inp: dict, data: bytes | None = None, read_file_state: dict[str, str] | None = None) -> str:
    try:
        path = Path(inp["file_path"])
        path.parent.mkdir(parents=True, exist_ok=True)
        encoding = _decode_text(data)[1] if data is not None else (_read_text_with_encoding(path)[1] if path.exists() else "utf-8")
        written_bytes = inp["content"].replace("\n", os.linesep).encode(encoding)
        path.write_text(inp["content"], encoding=encoding)
        if read_file_state is not None:
            read_file_state[os.path.normcase(str(path.resolve()))] = hashlib.sha256(written_bytes).hexdigest()
        _auto_update_memory_index(str(path))
        return f"Successfully wrote to {inp['file_path']}"
    except Exception as e:
        if read_file_state is not None:
            read_file_state.pop(os.path.normcase(str(Path(inp["file_path"]).resolve())), None)
        return f"Error writing file: {e}"


def _auto_update_memory_index(file_path: str) -> None:
    try:
        mem_dir = str(get_memory_dir())
        if file_path.startswith(mem_dir) and file_path.endswith(".md") and not file_path.endswith("MEMORY.md"):
            mem_path = Path(mem_dir)
            lines = ["# Memory Index", ""]
            for f in sorted(mem_path.glob("*.md")):
                if f.name == "MEMORY.md":
                    continue
                try:
                    raw = read_memory_text(f)
                    name_match = re.search(r"^name:\s*(.+)$", raw, re.MULTILINE)
                    type_match = re.search(r"^type:\s*(.+)$", raw, re.MULTILINE)
                    desc_match = re.search(r"^description:\s*(.+)$", raw, re.MULTILINE)
                    if name_match and type_match:
                        n = name_match.group(1).strip()
                        t = type_match.group(1).strip()
                        d = desc_match.group(1).strip() if desc_match else ""
                        date = datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%d")
                        lines.append(f"- **[{n}]({f.name})** ({t}, {date}) — {d}")
                except Exception:
                    pass
            (mem_path / "MEMORY.md").write_text("\n".join(lines), encoding="utf-8")
    except Exception:
        pass


# ─── Edit helpers: quote normalization + diff ───────────────


def _normalize_quotes(s: str) -> str:
    s = re.sub("[\u2018\u2019\u2032]", "'", s)
    s = re.sub('[\u201c\u201d\u2033]', '"', s)
    return s


def _find_actual_string(file_content: str, search_string: str) -> str | None:
    if search_string in file_content:
        return search_string
    norm_search = _normalize_quotes(search_string)
    norm_file = _normalize_quotes(file_content)
    idx = norm_file.find(norm_search)
    if idx != -1:
        return file_content[idx:idx + len(search_string)]
    return None


def _generate_diff(old_content: str, old_string: str, new_string: str) -> str:
    before_change = old_content.split(old_string)[0]
    line_num = before_change.count("\n") + 1
    old_lines = old_string.split("\n")
    new_lines = new_string.split("\n")

    parts = [f"@@ -{line_num},{len(old_lines)} +{line_num},{len(new_lines)} @@"]
    for l in old_lines:
        parts.append(f"- {l}")
    for l in new_lines:
        parts.append(f"+ {l}")
    return "\n".join(parts)


def _edit_file(inp: dict, data: bytes | None = None, read_file_state: dict[str, str] | None = None) -> str:
    try:
        path = Path(inp["file_path"])
        content, encoding = _decode_text(data if data is not None else path.read_bytes())

        actual = _find_actual_string(content, inp["old_string"])
        if not actual:
            return f"Error: old_string not found in {inp['file_path']}"

        count = content.count(actual)
        if count > 1:
            return f"Error: old_string found {count} times in {inp['file_path']}. Must be unique."

        new_content = content.replace(actual, inp["new_string"], 1)
        written_bytes = new_content.replace("\n", os.linesep).encode(encoding)
        path.write_text(new_content, encoding=encoding)
        if read_file_state is not None:
            read_file_state[os.path.normcase(str(path.resolve()))] = hashlib.sha256(written_bytes).hexdigest()

        diff = _generate_diff(content, actual, inp["new_string"])
        quote_note = " (matched via quote normalization)" if actual != inp["old_string"] else ""
        return f"Successfully edited {inp['file_path']}{quote_note}\n\n{diff}"
    except Exception as e:
        if read_file_state is not None:
            read_file_state.pop(os.path.normcase(str(Path(inp["file_path"]).resolve())), None)
        return f"Error editing file: {e}"


def _list_files(inp: dict) -> str:
    try:
        base = Path(inp.get("path") or ".")
        pattern = inp["pattern"]
        files = []
        extra = 0
        for p in base.glob(pattern):
            if p.is_file():
                rel = str(p.relative_to(base) if base != Path(".") else p)
                # Skip node_modules / hidden components by exact path part —
                # a substring test would also drop a file merely *named*
                # like "my_node_modules_note.txt". Skipping dotfiles matches
                # the TS glob behavior (dot:false).
                if any(part == "node_modules" or part.startswith(".") for part in Path(rel).parts):
                    continue
                # Keep at most 200 entries, but keep counting so the model
                # knows how many matches were omitted (matches TS behavior).
                if len(files) < 200:
                    files.append(rel)
                else:
                    extra += 1
        if not files:
            return "No files found matching the pattern."
        result = "\n".join(files)
        if extra:
            result += f"\n... and {extra} more"
        return result
    except Exception as e:
        return f"Error listing files: {e}"


def _grep_search(inp: dict) -> str:
    pattern = inp["pattern"]
    path = inp.get("path") or "."
    include = inp.get("include")

    # Try system grep first (Linux/macOS)
    if not IS_WIN:
        try:
            args = ["grep", "--line-number", "--color=never", "-r"]
            if include:
                args.append(f"--include={include}")
            args.extend(["--", pattern, path])
            result = subprocess.run(
                args, capture_output=True, timeout=10
            )
            if result.returncode == 1:
                return "No matches found."
            if result.returncode == 0:
                output, _ = _decode_text(result.stdout, errors="replace")
                lines = [l for l in output.split("\n") if l]
                output = "\n".join(lines[:100])
                if len(lines) > 100:
                    output += f"\n... and {len(lines) - 100} more matches"
                return output
            # Non-zero exit (not 1) — fall through to Python fallback
        except Exception:
            pass  # Fall through to Python fallback

    # Pure Python fallback (Windows, or system grep unavailable)
    return _grep_python(pattern, path, include)


def _grep_python(pattern: str, directory: str, include: str | None) -> str:
    try:
        regex = re.compile(pattern)
    except re.error as e:
        # A model-supplied bad regex must come back as a tool error string,
        # not crash the agent loop (system grep exit 2 also falls through
        # to here with the same broken pattern).
        return f"Error: invalid regex pattern: {e}"
    include_pattern = include
    matches: list[str] = []
    extra = 0

    def search_file(full: str) -> None:
        nonlocal extra
        if include_pattern and not fnmatch.fnmatch(os.path.basename(full), include_pattern):
            return
        try:
            text, _ = _read_text_with_encoding(Path(full))
            for i, line in enumerate(text.split("\n")):
                if regex.search(line):
                    if len(matches) < 100:
                        matches.append(f"{full}:{i+1}:{line}")
                    else:
                        extra += 1
        except Exception:
            pass

    def walk(d: str) -> None:
        try:
            entries = os.listdir(d)
        except Exception:
            return
        for name in entries:
            if name.startswith(".") or name == "node_modules":
                continue
            full = os.path.join(d, name)
            if os.path.isdir(full):
                walk(full)
                continue
            search_file(full)

    if os.path.isfile(directory):
        search_file(directory)
    else:
        walk(directory)
    if not matches:
        return "No matches found."
    output = "\n".join(matches)
    if extra:
        output += f"\n... and {extra} more matches"
    return output


def _run_shell(inp: dict) -> str:
    try:
        timeout_ms = inp.get("timeout", 30000)
        timeout_s = timeout_ms / 1000
        result = subprocess.run(
            inp["command"],
            shell=True,
            capture_output=True,
            timeout=timeout_s,
        )
        output, _ = _decode_text(result.stdout, errors="replace")
        error_output, _ = _decode_text(result.stderr, errors="replace")
        if result.returncode != 0:
            stderr = f"\nStderr: {error_output}" if error_output else ""
            stdout = f"\nStdout: {output}" if output else ""
            return f"Command failed (exit code {result.returncode}){stdout}{stderr}"
        if error_output:
            return f"{output}\nStderr: {error_output}" if output else f"Stderr: {error_output}"
        return output or "(no output)"
    except subprocess.TimeoutExpired:
        return f"Command timed out after {inp.get('timeout', 30000)}ms"
    except Exception as e:
        return f"Error: {e}"


def _web_fetch(inp: dict) -> str:
    import urllib.request
    import urllib.error

    url = inp.get("url", "")
    max_length = inp.get("max_length", 50000)
    # urllib happily opens file:// and other schemes — that would turn a
    # "web" fetch into local file disclosure. http(s) only (TS fetch already
    # rejects non-http schemes).
    if not url.lower().startswith(("http://", "https://")):
        return "Error: only http(s) URLs are supported"
    req = urllib.request.Request(url, headers={"User-Agent": "mini-claude/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            content_type = resp.headers.get("Content-Type", "")
            text = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return f"HTTP error: {e.code} {e.reason}"
    except urllib.error.URLError as e:
        return f"Error fetching {url}: {e.reason}"
    except Exception as e:
        return f"Error fetching {url}: {e}"

    if "html" in content_type:
        text = re.sub(r"<script[\s\S]*?</script>", "", text, flags=re.IGNORECASE)
        text = re.sub(r"<style[\s\S]*?</style>", "", text, flags=re.IGNORECASE)
        text = re.sub(r"<[^>]*>", " ", text)
        text = text.replace("&nbsp;", " ").replace("&amp;", "&")
        text = text.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
        text = re.sub(r"\s{2,}", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        text = text.strip()

    if len(text) > max_length:
        text = text[:max_length] + f"\n\n[... truncated at {max_length} characters]"

    return text or "(empty response)"


# ─── Dangerous command patterns ─────────────────────────────

DANGEROUS_PATTERNS = [
    re.compile(r"\brm\s"),
    re.compile(r"\bgit\s+(push|reset|clean|checkout\s+\.)"),
    re.compile(r"\bsudo\b"),
    re.compile(r"\bmkfs\b"),
    re.compile(r"\bdd\s"),
    re.compile(r">\s*/dev/"),
    re.compile(r"\bkill\b"),
    re.compile(r"\bpkill\b"),
    re.compile(r"\breboot\b"),
    re.compile(r"\bshutdown\b"),
    re.compile(r"\bdel\s", re.IGNORECASE),
    re.compile(r"\brmdir\s", re.IGNORECASE),
    re.compile(r"\bformat\s", re.IGNORECASE),
    re.compile(r"\btaskkill\s", re.IGNORECASE),
    re.compile(r"\bRemove-Item\s", re.IGNORECASE),
    re.compile(r"\bStop-Process\s", re.IGNORECASE),
]


def is_dangerous(command: str) -> bool:
    return any(p.search(command) for p in DANGEROUS_PATTERNS)


# ─── Permission rules (.claude/settings.json) ───────────────


def _parse_rule(rule: str) -> dict:
    m = re.match(r"^([a-z_]+)\((.+)\)$", rule)
    if m:
        return {"tool": m.group(1), "pattern": m.group(2)}
    return {"tool": rule, "pattern": None}


def _load_settings(file_path: Path) -> dict | None:
    if not file_path.exists():
        return None
    try:
        return json.loads(file_path.read_text())
    except Exception:
        return None


_cached_rules: dict | None = None


def load_permission_rules() -> dict:
    global _cached_rules
    if _cached_rules is not None:
        return _cached_rules

    allow: list[dict] = []
    deny: list[dict] = []

    user_settings = _load_settings(Path.home() / ".claude" / "settings.json")
    project_settings = _load_settings(Path.cwd() / ".claude" / "settings.json")

    for settings in [user_settings, project_settings]:
        if not settings or "permissions" not in settings:
            continue
        perms = settings["permissions"]
        for r in perms.get("allow", []):
            allow.append(_parse_rule(r))
        for r in perms.get("deny", []):
            deny.append(_parse_rule(r))

    _cached_rules = {"allow": allow, "deny": deny}
    return _cached_rules


def _matches_rule(rule: dict, tool_name: str, inp: dict) -> bool:
    if rule["tool"] != tool_name:
        return False
    if rule["pattern"] is None:
        return True

    value = ""
    if tool_name == "run_shell":
        value = inp.get("command", "")
    elif "file_path" in inp:
        value = inp["file_path"]
    else:
        return True

    pattern = rule["pattern"]
    if pattern.endswith("*"):
        return value.startswith(pattern[:-1])
    return value == pattern


def _check_permission_rules(tool_name: str, inp: dict) -> str | None:
    rules = load_permission_rules()
    for rule in rules["deny"]:
        if _matches_rule(rule, tool_name, inp):
            return "deny"
    for rule in rules["allow"]:
        if _matches_rule(rule, tool_name, inp):
            return "allow"
    return None


PLAN_ALLOWED_TOOLS = READ_TOOLS | {"enter_plan_mode", "exit_plan_mode", "tool_search"}


def _is_allowed_plan_file(file_path: str | None, plan_target: str | None) -> bool:
    """Allow edits to either an exact legacy single .md plan file, or any .md
    file strictly inside the active plan directory (blocking ../ traversal)."""
    if not file_path or not plan_target:
        return False
    try:
        candidate = Path(file_path).resolve()
        target = Path(plan_target).resolve()
        if os.path.normcase(str(candidate)) == os.path.normcase(str(target)):
            return True
        if target.suffix.lower() == ".md":
            return False
        if candidate.suffix.lower() != ".md":
            return False
        cand_norm = Path(os.path.normcase(str(candidate)))
        dir_norm = Path(os.path.normcase(str(target)))
        return cand_norm.is_relative_to(dir_norm)
    except Exception:
        return False


def check_permission(
    tool_name: str,
    inp: dict,
    mode: str = "default",
    plan_file_path: str | None = None,
) -> dict:
    """Returns {"action": "allow"|"deny"|"confirm", "message": ...}"""
    # Deny rules always win — even bypassPermissions (--yolo) is constrained
    # by deny rules (docs/06-permissions.md), so check them before any mode
    # shortcut.
    rule_result = _check_permission_rules(tool_name, inp)
    if rule_result == "deny":
        return {"action": "deny", "message": f"Denied by permission rule for {tool_name}"}

    # Plan mode enforces a strict deny-by-default whitelist that beats allow
    # rules and bypass: only read-only/control tools, explore/plan sub-agents,
    # and edits targeting the active plan file are permitted.
    if mode == "plan":
        if tool_name in PLAN_ALLOWED_TOOLS:
            return {"action": "allow"}
        if tool_name == "agent":
            if inp.get("type") in ("explore", "plan"):
                return {"action": "allow"}
            return {"action": "deny", "message": "Only explore/plan sub-agents are allowed in plan mode"}
        if tool_name in EDIT_TOOLS:
            file_path = inp.get("file_path") or inp.get("path")
            if _is_allowed_plan_file(file_path, plan_file_path):
                return {"action": "allow"}
            return {"action": "deny", "message": f"Blocked in plan mode: {tool_name}"}
        if tool_name == "run_shell":
            return {"action": "deny", "message": "Shell commands blocked in plan mode"}
        return {"action": "deny", "message": f"Blocked in plan mode: {tool_name}"}

    if mode == "bypassPermissions":
        return {"action": "allow"}

    if rule_result == "allow":
        return {"action": "allow"}

    if tool_name in READ_TOOLS:
        return {"action": "allow"}

    if tool_name in ("enter_plan_mode", "exit_plan_mode"):
        return {"action": "allow"}

    if mode == "acceptEdits" and tool_name in EDIT_TOOLS:
        return {"action": "allow"}

    needs_confirm = False
    confirm_message = ""

    if tool_name == "run_shell" and is_dangerous(inp.get("command", "")):
        needs_confirm = True
        confirm_message = inp.get("command", "")
    elif tool_name == "write_file" and not Path(inp.get("file_path", "")).exists():
        needs_confirm = True
        confirm_message = f"write new file: {inp.get('file_path', '')}"
    elif tool_name == "edit_file" and not Path(inp.get("file_path", "")).exists():
        needs_confirm = True
        confirm_message = f"edit non-existent file: {inp.get('file_path', '')}"

    if needs_confirm:
        if mode == "dontAsk":
            return {"action": "deny", "message": f"Auto-denied (dontAsk mode): {confirm_message}"}
        return {"action": "confirm", "message": confirm_message}

    return {"action": "allow"}


# ─── Truncate long tool results ─────────────────────────────

MAX_RESULT_CHARS = 50000


def _truncate_result(result: str) -> str:
    if len(result) <= MAX_RESULT_CHARS:
        return result
    keep_each = (MAX_RESULT_CHARS - 60) // 2
    return (
        result[:keep_each]
        + f"\n\n[... truncated {len(result) - keep_each * 2} chars ...]\n\n"
        + result[-keep_each:]
    )


# ─── Execute a tool call ────────────────────────────────────
# "agent" and "skill" tools are handled in agent.py to avoid circular deps.


async def execute_tool(
    name: str, inp: dict, read_file_state: dict[str, str] | None = None
) -> str:
    if name == "read_file":
        path_key = os.path.normcase(str(Path(inp["file_path"]).resolve()))
        try:
            data = Path(inp["file_path"]).read_bytes()
        except OSError as e:
            if read_file_state is not None:
                read_file_state.pop(path_key, None)
            return f"Error reading file: {e}"
        result = _read_file(inp, data)
        if read_file_state is not None:
            if result.startswith("Error"):
                read_file_state.pop(path_key, None)
            else:
                read_file_state[path_key] = hashlib.sha256(data).hexdigest()
        # Return the full result untruncated: the agent layer persists large
        # results to disk first (persistLargeResult), then truncates as a
        # safety net. Truncating here would destroy data before persistence.
        return result

    if name in ("write_file", "edit_file"):
        path = Path(inp["file_path"])
        path_key = os.path.normcase(str(path.resolve()))
        data = None
        if path.exists():
            if read_file_state is not None and path_key not in read_file_state:
                verb = "writing" if name == "write_file" else "editing"
                return f"Error: You must read this file before {verb}. Use read_file first to see its current contents."
            try:
                data = path.read_bytes()
            except OSError as e:
                if read_file_state is not None:
                    read_file_state.pop(path_key, None)
                return f"Error checking file before modification: {e}"
            if read_file_state is not None and hashlib.sha256(data).hexdigest() != read_file_state[path_key]:
                read_file_state.pop(path_key, None)
                return f"Error: {inp['file_path']} was modified since your last read. Please read_file again before modifying it."
        if name == "write_file":
            return _write_file(inp, data, read_file_state)
        return _edit_file(inp, data, read_file_state)

    # tool_search: activate deferred tools and return their schemas
    if name == "tool_search":
        query = (inp.get("query") or "").lower()
        deferred = [t for t in tool_definitions if t.get("deferred")]
        matches = [
            t for t in deferred
            if query in t["name"].lower() or query in (t.get("description") or "").lower()
        ]
        if not matches:
            return "No matching deferred tools found."
        for m in matches:
            _activated_tools.add(m["name"])
        return json.dumps(
            [{"name": t["name"], "description": t.get("description", ""), "input_schema": t["input_schema"]} for t in matches],
            indent=2,
        )

    handlers: dict = {
        "list_files": _list_files,
        "grep_search": _grep_search,
        "run_shell": _run_shell,
        "web_fetch": _web_fetch,
    }
    handler = handlers.get(name)
    if not handler:
        return f"Unknown tool: {name}"
    result = handler(inp)

    return result


def reset_permission_cache() -> None:
    global _cached_rules
    _cached_rules = None
