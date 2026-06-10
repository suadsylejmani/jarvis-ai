"""Tool schemas (for the model) + dispatch (post-approval execution)."""
from pathlib import Path
from . import fs, shell, git, security, web, memory_tools
from ..guards.redactor import redact

# Schemas advertised to the model.
TOOL_SCHEMAS = [
    {
        "name": "read_file",
        "description": "Read a UTF-8 text file inside the allowed workspace.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Absolute or workspace-relative path"}},
            "required": ["path"],
        },
    },
    {
        "name": "write_file",
        "description": "Create or overwrite a text file. Requires user approval.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "content": {"type": "string"},
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "edit_file",
        "description": (
            "Surgically replace ONE exact occurrence of old_string with new_string "
            "in a file. old_string must match exactly (whitespace included) and be "
            "unique in the file. Requires user approval (shown as a diff). Prefer "
            "this over write_file for small changes — it can't clobber the rest "
            "of the file."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "old_string": {"type": "string"},
                "new_string": {"type": "string"},
            },
            "required": ["path", "old_string", "new_string"],
        },
    },
    {
        "name": "search_files",
        "description": (
            "Regex-search files under a directory (recursively). Returns "
            "file:line: match lines. Skips node_modules/.git/binaries; output "
            "is capped. Use this to FIND code instead of reading files one by one."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Directory (or file) to search"},
                "pattern": {"type": "string", "description": "Regular expression"},
                "glob": {"type": "string", "description": "Optional filename filter, e.g. *.ts"},
            },
            "required": ["path", "pattern"],
        },
    },
    {
        "name": "list_dir",
        "description": "List entries of a directory inside the allowed workspace.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    },
    {
        "name": "run_command",
        "description": (
            "Run a shell command in the workspace. Safe commands (lint, test, "
            "typecheck) run automatically; dangerous commands are blocked. "
            "For git, prefer the dedicated git_* tools over run_command."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"command": {"type": "string"}},
            "required": ["command"],
        },
    },
    # --- MVP 3: structured git / GitHub tools ---
    {
        "name": "git_status",
        "description": "Show working-tree status (short + branch). Read-only.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "git_diff",
        "description": "Show the diff. Set staged=true for staged changes. Read-only.",
        "input_schema": {
            "type": "object",
            "properties": {"staged": {"type": "boolean"}},
        },
    },
    {
        "name": "git_create_branch",
        "description": "Create and switch to a new feature branch (e.g. jarvis/feat-x).",
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    },
    {
        "name": "git_add",
        "description": "Stage changes. paths defaults to '.' (all).",
        "input_schema": {
            "type": "object",
            "properties": {"paths": {"type": "string"}},
        },
    },
    {
        "name": "git_commit",
        "description": "Commit staged changes. Requires approval. Blocked on protected branches.",
        "input_schema": {
            "type": "object",
            "properties": {"message": {"type": "string"}},
            "required": ["message"],
        },
    },
    {
        "name": "git_push",
        "description": (
            "Push a feature branch to origin (sets upstream, never force). "
            "Requires approval. Pushing to protected branches (main/master/...) is blocked."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"branch": {"type": "string"}},
            "required": ["branch"],
        },
    },
    {
        "name": "gh_create_pr",
        "description": (
            "Open a GitHub pull request via the gh CLI. Requires approval. "
            "Provide a clean title and a markdown body summarising the change."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "body": {"type": "string"},
                "base": {"type": "string", "description": "Base branch, default main"},
            },
            "required": ["title", "body"],
        },
    },
    # --- MVP 4: deterministic security scanners (read-only) ---
    {
        "name": "scan_secrets",
        "description": "Scan the workspace for hardcoded secrets/keys (gitleaks or built-in).",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "check_env_safety",
        "description": "Check for committed/un-gitignored .env files and client-exposed secret env vars.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "check_route_protection",
        "description": "Heuristically flag Next.js API routes with mutating methods and no visible auth.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "audit_dependencies",
        "description": "Run the package manager's vulnerability audit and summarise findings.",
        "input_schema": {"type": "object", "properties": {}},
    },
]

# --- MVP 5: research, memory, and orchestrator meta-tool schemas ---
# delegate_to_agent / ask_user are advertised to the model but handled inside the
# loop (meta_tools), NOT by dispatch().
EXTRA_SCHEMAS = [
    {
        "name": "web_fetch",
        "description": "Fetch a public http(s) URL and return its text (Research agent). "
                       "Private/internal hosts are blocked.",
        "input_schema": {
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
        },
    },
    {
        "name": "memory_save",
        "description": "Persist a durable note (preference, decision, convention, summary).",
        "input_schema": {
            "type": "object",
            "properties": {
                "scope": {"type": "string", "description": "'global' or a project name"},
                "kind": {"type": "string", "description": "pref|decision|convention|summary"},
                "key": {"type": "string"},
                "value": {"type": "string"},
            },
            "required": ["key", "value"],
        },
    },
    {
        "name": "memory_list",
        "description": "List stored memories, optionally filtered by scope.",
        "input_schema": {
            "type": "object",
            "properties": {"scope": {"type": "string"}},
        },
    },
    {
        "name": "delegate_to_agent",
        "description": (
            "Hand a self-contained task to a specialist sub-agent and get its result. "
            "agent is one of: pm, architect, coding, qa, security, pr_reviewer, "
            "research, devops, memory."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "agent": {"type": "string"},
                "task": {"type": "string", "description": "Full, standalone instructions "
                         "(the sub-agent does not see the conversation)."},
            },
            "required": ["agent", "task"],
        },
    },
    {
        "name": "ask_user",
        "description": "Ask the user a single clarifying question and wait for their reply. "
                       "Use sparingly — only when genuinely blocked.",
        "input_schema": {
            "type": "object",
            "properties": {"question": {"type": "string"}},
            "required": ["question"],
        },
    },
    {
        "name": "new_conversation",
        "description": "Start a fresh conversation thread (archives the current one). "
                       "Use when the user wants to start something new.",
        "input_schema": {
            "type": "object",
            "properties": {"title": {"type": "string", "description": "Short thread title"}},
        },
    },
    {
        "name": "resume_conversation",
        "description": "Resume a past conversation by a fuzzy description (title/project). "
                       "Returns its summary so you can continue where you left off.",
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
    {
        "name": "fork_conversation",
        "description": "Start a fresh session for the SAME ongoing task with a clean context "
                       "window, carrying forward only the summary. Use when the context "
                       "budget is reached and the user agrees to continue in a new session.",
        "input_schema": {
            "type": "object",
            "properties": {"title": {"type": "string"}},
        },
    },
    {
        "name": "show_panel",
        "description": "Pop up a live floating window for the user. target = 'plan', 'all', "
                       "'history' (list of all chat sessions/titles), or an agent name "
                       "(coding, qa, security, pm, architect, research, devops, memory, pr_reviewer).",
        "input_schema": {
            "type": "object",
            "properties": {"target": {"type": "string"}},
        },
    },
    {
        "name": "play_youtube",
        "description": "Play a song/music/video on YouTube. Pass a search query.",
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
    {
        "name": "stop_media",
        "description": "Stop / close the YouTube player currently playing.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "open_url",
        "description": "Open a website in the user's browser. Pass a full https URL.",
        "input_schema": {
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
        },
    },
    {
        "name": "agent_status",
        "description": "List all agents/tasks currently running in parallel (and what "
                       "each is doing). Use when the user asks what's being worked on.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "request_input",
        "description": "Ask the user to type a value you need (API key, access token, "
                       "file key, config value). Pops an input window; set secret=true to "
                       "mask it (and it won't be logged). The user can decline.",
        "input_schema": {
            "type": "object",
            "properties": {
                "label": {"type": "string", "description": "What you need + why"},
                "secret": {"type": "boolean", "description": "true for keys/tokens (masked)"},
            },
            "required": ["label"],
        },
    },
    {
        "name": "request_terminal",
        "description": (
            "Escalate a command you cannot run yourself (blocked by the safety guard — "
            "e.g. git init, package install, reading outside the workspace) to the user. "
            "Pops a terminal pre-filled with the command; the user runs it and you get "
            "the output back. Use this instead of giving up when an action is denied."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "The exact shell command to run"},
                "reason": {"type": "string", "description": "Why you need it"},
            },
            "required": ["command"],
        },
    },
]

ALL_SCHEMAS = {s["name"]: s for s in (TOOL_SCHEMAS + EXTRA_SCHEMAS)}

# Per-agent tool sets (explicit). Reviewers are read-only; only Coding/DevOps mutate.
CODING_TOOLS = [
    "read_file", "write_file", "edit_file", "search_files", "list_dir", "run_command",
    "git_status", "git_diff", "git_create_branch", "git_add",
    "git_commit", "git_push", "gh_create_pr",
]
SECURITY_TOOLS = [
    "read_file", "list_dir", "search_files", "git_status", "git_diff",
    "scan_secrets", "check_env_safety", "check_route_protection", "audit_dependencies",
]
READONLY_TOOLS = ["read_file", "list_dir", "search_files", "git_status", "git_diff"]


def schemas(names: list[str]) -> list[dict]:
    return [ALL_SCHEMAS[n] for n in names if n in ALL_SCHEMAS]


def dispatch(tool_name: str, args: dict, resolved_path: str, workspace: Path) -> str:
    """Execute an already-approved tool call. Returns redacted text result."""
    if tool_name == "read_file":
        result = fs.read_file(resolved_path)
    elif tool_name == "write_file":
        result = fs.write_file(resolved_path, args.get("content", ""))
    elif tool_name == "edit_file":
        result = fs.edit_file(resolved_path, args.get("old_string", ""),
                              args.get("new_string", ""))
    elif tool_name == "search_files":
        result = fs.search_files(resolved_path, args.get("pattern", ""),
                                 args.get("glob", ""))
    elif tool_name == "list_dir":
        result = fs.list_dir(resolved_path)
    elif tool_name == "run_command":
        result = shell.run_command(args.get("command", ""), workspace)
    # --- MVP 3 git tools ---
    elif tool_name == "git_status":
        result = git.git_status(workspace)
    elif tool_name == "git_diff":
        result = git.git_diff(workspace, staged=bool(args.get("staged")))
    elif tool_name == "git_create_branch":
        result = git.git_create_branch(workspace, args.get("name", ""))
    elif tool_name == "git_add":
        result = git.git_add(workspace, args.get("paths", "."))
    elif tool_name == "git_commit":
        result = git.git_commit(workspace, args.get("message", ""))
    elif tool_name == "git_push":
        result = git.git_push(workspace, args.get("branch", ""))
    elif tool_name == "gh_create_pr":
        result = git.gh_create_pr(
            workspace, args.get("title", ""), args.get("body", ""),
            args.get("base", "main"),
        )
    # --- MVP 4 security scanners ---
    elif tool_name == "scan_secrets":
        result = security.scan_secrets(workspace)
    elif tool_name == "check_env_safety":
        result = security.check_env_safety(workspace)
    elif tool_name == "check_route_protection":
        result = security.check_route_protection(workspace)
    elif tool_name == "audit_dependencies":
        result = security.audit_dependencies(workspace)
    # --- MVP 5: research + memory ---
    elif tool_name == "web_fetch":
        result = web.web_fetch(args.get("url", ""))
    elif tool_name == "memory_save":
        result = memory_tools.memory_save(
            args.get("scope", "global"), args.get("kind", "note"),
            args.get("key", ""), args.get("value", ""),
        )
    elif tool_name == "memory_list":
        result = memory_tools.memory_list(args.get("scope", ""))
    else:
        result = f"ERROR: unknown tool {tool_name}"
    return redact(result)
