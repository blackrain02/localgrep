import os
import re
import json
import glob
from typing import Dict, Any, List, Optional, Tuple

FRAMEWORK_VENDOR_PATTERNS = [
    r"vendor/laravel/",
    r"vendor/symfony/",
    r"vendor/livewire/",
    r"vendor/fakerphp/",
    r"vendor/composer/",
    r"vendor/monolog/",
    r"vendor/league/",
    r"vendor/doctrine/",
    r"vendor/phpunit/",
    r"vendor/pestphp/",
    r"vendor/nesbot/",
    r"vendor/carbon/",
    r"vendor/guzzlehttp/",
    r"vendor/ramsey/",
    r"vendor/filp/",
    r"vendor/psr/",
    r"vendor/vlucas/",
    r"vendor/nikic/",
    r"vendor/tightenco/",
    r"vendor/nunomaduro/",
    r"vendor/mockery/",
    r"vendor/hamcrest/",
    r"vendor/brick/",
    r"vendor/psy/",
    r"vendor/spatie/",
    r"vendor/egulias/"
]

def is_application_frame(path: str) -> bool:
    """Determine if a file path belongs to application/module code rather than framework vendor plumbing."""
    norm = path.strip().replace("\\", "/")
    if not norm or norm.startswith("[") or norm.startswith("{") or "internal function" in norm.lower() or "eval()'d code" in norm.lower():
        return False
    # Bina platform modules are application domain code
    if "vendor/bina/" in norm:
        return True

    # Check if inside framework vendor
    for pat in FRAMEWORK_VENDOR_PATTERNS:
        if re.search(pat, norm):
            return False

    # Any other vendor package by default is non-application unless explicitly bina
    if norm.startswith("vendor/") or "/vendor/" in norm:
        return False

    # Root app code or modules
    if "Modules/" in norm or "/app/" in norm or norm.startswith("app/"):
        return True
    if "/routes/" in norm or norm.startswith("routes/"):
        return True
    if "/resources/" in norm or norm.startswith("resources/"):
        return True
    if "/config/" in norm or norm.startswith("config/"):
        return True
    if "/database/" in norm or norm.startswith("database/"):
        return True
    if "/public/" in norm or norm.startswith("public/"):
        return False

    return True

def resolve_error_filepath(f_path: str, cwd: str) -> str:
    """Resolve absolute or partial relative path to an existing file in cwd."""
    norm = f_path.strip().replace("\\", "/").replace(r"\/", "/")

    # 1. Direct absolute path if exists
    if os.path.isabs(norm) and os.path.isfile(norm):
        return norm

    # 2. Relative to cwd if exists
    direct = os.path.join(cwd, norm.lstrip("/"))
    if os.path.isfile(direct):
        return direct

    # 3. If absolute but inside cwd and exists
    if os.path.isabs(norm):
        try:
            rel = os.path.relpath(norm, cwd)
            cand = os.path.join(cwd, rel)
            if os.path.isfile(cand):
                return cand
        except Exception:
            pass

    # 4. Search by subpath or basename across cwd
    target_base = os.path.basename(norm)
    # Fast check known project root subtrees
    for prefix in ("", "app", "vendor/bina", "resources", "routes"):
        cand = os.path.join(cwd, prefix, norm.lstrip("/"))
        if os.path.isfile(cand):
            return cand

    # Fast targeted glob search
    for prefix in ("vendor/bina/*", "app", "resources"):
        pattern = os.path.join(cwd, prefix, "**", target_base)
        cands = glob.glob(pattern, recursive=True)
        for c in cands:
            c_norm = c.replace("\\", "/")
            if norm in c_norm or c_norm.endswith(norm):
                return c
        if cands:
            return cands[0]

    return direct

def extract_code_snippet(filepath: str, target_line: int, radius: int = 2) -> List[str]:
    """Read around target line in local file and format with a cursor indicator."""
    if not os.path.isfile(filepath):
        return []

    try:
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()

        total = len(lines)
        start = max(1, target_line - radius)
        end = min(total, target_line + radius)

        snippet = []
        for i in range(start, end + 1):
            line_str = lines[i - 1].rstrip("\r\n")
            prefix = " >> " if i == target_line else "    "
            snippet.append(f"{prefix}{i:4d}: {line_str}")
        return snippet
    except Exception:
        return []

def bind_sql_parameters(sql: str, bindings_str: str) -> str:
    """Inline bindings into SQL '?' placeholders."""
    try:
        bindings = json.loads(bindings_str)
    except Exception:
        try:
            clean = bindings_str.strip()
            if clean.startswith("[") and clean.endswith("]"):
                items = [x.strip().strip("'\"") for x in clean[1:-1].split(",") if x.strip()]
                bindings = items
            else:
                bindings = []
        except Exception:
            bindings = []

    if not isinstance(bindings, list) or not bindings:
        return sql.strip()

    bound_sql = sql
    for b in bindings:
        if b is None or str(b).lower() == "null":
            rep = "NULL"
        elif isinstance(b, (int, float)):
            rep = str(b)
        else:
            b_escaped = str(b).replace("'", "''")
            rep = f"'{b_escaped}'"

        bound_sql = bound_sql.replace("?", rep, 1)

    return bound_sql.strip()

def extract_last_error_block(text: str) -> str:
    """Find the most recent error/exception entry from log text."""
    lines = text.strip().split("\n")
    start_indices = []
    for idx, l in enumerate(lines):
        if re.search(r"\[\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}\].*?\.(ERROR|EMERGENCY|CRITICAL|ALERT):", l):
            start_indices.append(idx)
        elif re.search(r"\b(Fatal error|Uncaught exception|ErrorException)\b", l, re.I):
            start_indices.append(idx)
        elif "Stack trace:" in l or "[stacktrace]" in l:
            start_indices.append(max(0, idx - 1))

    if start_indices:
        last_start = start_indices[-1]
        # Find where this error entry ends: next log entry starting with timestamp
        end_idx = len(lines)
        for idx in range(last_start + 1, len(lines)):
            if re.match(r"^\[\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}\]", lines[idx]):
                end_idx = idx
                break
        return "\n".join(lines[last_start:end_idx])

    return "\n".join(lines[-150:])

def decode_error(raw_input: str, cwd: str = ".") -> Dict[str, Any]:
    """Parse log text or exception trace into structured, high-density summary."""
    clean_input = raw_input.strip().strip("'\"")
    if clean_input.startswith("--file="):
        clean_input = clean_input[7:].strip().strip("'\"")
    elif clean_input.startswith("--file "):
        clean_input = clean_input[7:].strip().strip("'\"")
    elif clean_input.startswith("-f="):
        clean_input = clean_input[3:].strip().strip("'\"")
    elif clean_input.startswith("-f "):
        clean_input = clean_input[3:].strip().strip("'\"")

    # 1. Resolve log aliases or empty input to actual log file
    target_file = None
    if clean_input.lower() in ("", "log", "--log", "laravel.log", "laravel"):
        default_log = os.path.join(cwd, "storage", "logs", "laravel.log")
        if os.path.isfile(default_log):
            target_file = default_log
        else:
            storage_logs = os.path.join(cwd, "storage", "logs")
            if os.path.isdir(storage_logs):
                logs = sorted(
                    [os.path.join(storage_logs, f) for f in os.listdir(storage_logs) if f.endswith(".log")],
                    key=os.path.getmtime,
                    reverse=True
                )
                if logs:
                    target_file = logs[0]
        if not target_file:
            return {
                "status": "error",
                "message": f"Log file not found at '{default_log}'. Ensure Laravel log exists or specify error text directly."
            }
    else:
        # Check if clean_input points to an existing file or is log content
        looks_like_log_content = (
            "\n" in clean_input or
            bool(re.search(r'\[\d{4}-\d{2}-\d{2}', clean_input)) or
            bool(re.search(r'\.(?:ERROR|CRITICAL|EMERGENCY|ALERT|WARNING):', clean_input)) or
            clean_input.startswith(("{", "[")) or
            "{" in clean_input or
            "Exception:" in clean_input or
            "Error:" in clean_input
        )
        cand_path = os.path.join(cwd, clean_input) if not os.path.isabs(clean_input) else clean_input
        if os.path.isfile(cand_path):
            target_file = cand_path
        elif not looks_like_log_content and (clean_input.endswith((".log", ".txt", ".out")) or (("/" in clean_input or "\\" in clean_input) and " " not in clean_input)):
            return {
                "status": "error",
                "message": f"Specified log file not found: '{clean_input}'"
            }

    # 2. Read file or use input directly
    if target_file:
        try:
            if os.path.getsize(target_file) == 0:
                return {
                    "status": "error",
                    "message": f"Log file is empty: '{target_file}'"
                }
            with open(target_file, "r", encoding="utf-8", errors="ignore") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - 65536))
                content = f.read()
            text_to_parse = extract_last_error_block(content)
            if not text_to_parse.strip():
                return {
                    "status": "error",
                    "message": f"No error entries found in log file '{target_file}'."
                }
        except Exception as e:
            return {"status": "error", "message": f"Could not read log file: {str(e)}"}
    else:
        text_to_parse = clean_input

    # 3. Pre-flight validation: verify input contains recognized error patterns
    has_error_structure = (
        bool(re.search(r'\b[A-Za-z0-9_\\]*(?:Exception|Error)\b', text_to_parse)) or
        bool(re.search(r'\.(?:php|vue|ts|js|py)(?::\d+|\s+on\s+line\s+\d+|\(\d+\))', text_to_parse, re.I)) or
        bool(re.search(r'#\d+\s+|(?:Stack trace:|\[stacktrace\]|\bthrown in\b|Traceback \(most recent call last\):)', text_to_parse, re.I)) or
        bool(re.search(r'\.(?:ERROR|CRITICAL|EMERGENCY|ALERT|WARNING):\s*', text_to_parse)) or
        bool(re.search(r'\b(Fatal error|Uncaught|Undefined property|Undefined variable|Undefined index|Undefined constant|Undefined array key|Call to undefined|syntax error|Parse error|SQLSTATE|QueryException)\b', text_to_parse, re.I)) or
        bool(re.search(r'\[object\]\s*\([A-Za-z0-9_\\]+', text_to_parse))
    )

    if not has_error_structure:
        if target_file:
            return {
                "status": "error",
                "message": f"No error or exception entries detected in log file: '{target_file}'"
            }
        clean_preview = clean_input.replace("\n", " ")[:60]
        return {
            "status": "error",
            "message": f"Input does not appear to contain a recognized error, stack trace, or log entry: '{clean_preview}'"
        }

    # 4. Universal file & line extraction (supports JSON, PSR-3, inline, or unadorned file:line)
    inline_app_frame = None
    raw_file = None
    raw_line = 1

    m_json_file = re.search(r'["\']file["\']\s*:\s*["\']([^"\']+\.(?:php|vue|ts|js|py))["\'].*?["\']line["\']\s*:\s*(\d+)', text_to_parse, re.I)
    if not m_json_file:
        m_json_file = re.search(r'["\']line["\']\s*:\s*(\d+).*?["\']file["\']\s*:\s*["\']([^"\']+\.(?:php|vue|ts|js|py))["\']', text_to_parse, re.I)

    m_json_obj = re.search(r'\[object\]\s*\(([a-zA-Z0-9_\\]+)(?:\(code:\s*\d+\))?:\s*(.*?)\s+at\s+([^\)]+\.(?:php|vue|ts|js|py)):(\d+)\)', text_to_parse)
    m_gen_file = re.search(r'(?:(?:in|at|\(|\b)\s*)?([A-Za-z0-9_\-\.\/\\~]+\.(?:php|vue|ts|js|py))(?::(\d+)|\s+on\s+line\s+(\d+)|\((\d+)\))', text_to_parse, re.I)

    if m_json_file:
        if m_json_file.group(1).isdigit():
            raw_file, raw_line = m_json_file.group(2).strip(), int(m_json_file.group(1))
        else:
            raw_file, raw_line = m_json_file.group(1).strip(), int(m_json_file.group(2))
    elif m_json_obj:
        raw_file, raw_line = m_json_obj.group(3).strip(), int(m_json_obj.group(4))
    elif m_gen_file:
        raw_file = m_gen_file.group(1).strip()
        raw_line = int(m_gen_file.group(2) or m_gen_file.group(3) or m_gen_file.group(4) or 1)

    if raw_file:
        resolved_p = resolve_error_filepath(raw_file, cwd)
        rel_p = os.path.relpath(resolved_p, cwd) if os.path.isfile(resolved_p) else raw_file
        inline_app_frame = {
            "index": 0,
            "path": resolved_p,
            "line": raw_line,
            "call": "",
            "is_app": is_application_frame(rel_p),
            "rel_path": rel_p
        }

    # 5. Universal Message & Type extraction
    error_type = "Exception"
    error_message = ""

    # Check for standard Laravel log level prefix (e.g. local.ERROR: Message)
    m_log = re.search(r'(?:\[\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}\]\s+)?(?:[a-zA-Z0-9_\-]+\.)?(?:ERROR|CRITICAL|EMERGENCY|ALERT):\s*([^\{\n]+)', text_to_parse)
    log_prefix_msg = None
    if m_log and m_log.group(1).strip():
        log_prefix_msg = m_log.group(1).strip()
        m_cls_prefix = re.match(r'^[A-Za-z0-9_\\]+(?:Exception|Error):\s*(.*)', log_prefix_msg)
        if m_cls_prefix:
            log_prefix_msg = m_cls_prefix.group(1).strip()

    # Check JSON structured exception / message
    m_json_msg = re.search(r'["\']message["\']\s*:\s*["\']([^"\']+)["\']', text_to_parse)
    m_json_class = re.search(r'["\']class["\']\s*:\s*["\']([^"\']+)["\']', text_to_parse)
    if m_json_class:
        error_type = m_json_class.group(1).split("\\")[-1]

    if m_json_obj:
        error_type = m_json_obj.group(1).split("\\")[-1]
        cand = m_json_obj.group(2).strip()
        if log_prefix_msg and len(log_prefix_msg) > len(cand) and (cand in log_prefix_msg or cand.lower() in ("exception", "error")):
            error_message = log_prefix_msg
        elif cand:
            error_message = cand
        elif log_prefix_msg:
            error_message = log_prefix_msg
    elif m_json_msg and m_json_msg.group(1).strip():
        cand = m_json_msg.group(1).strip()
        if log_prefix_msg and len(log_prefix_msg) > len(cand) and cand in log_prefix_msg:
            error_message = log_prefix_msg
        else:
            error_message = cand

    # PHP Fatal error / Uncaught Error
    if not error_message:
        m_fatal = re.search(r'PHP Fatal error:\s*(?:Uncaught\s+([A-Za-z0-9_\\]+(?:Exception|Error)):\s*)?(.*)', text_to_parse)
        if m_fatal:
            error_type = m_fatal.group(1).split("\\")[-1] if m_fatal.group(1) else "FatalError"
            if m_fatal.group(2).strip():
                error_message = m_fatal.group(2).strip()

    # Standard Exception: Message
    if not error_message:
        m_std = re.search(r'\b([A-Za-z0-9_\\]+(?:Exception|Error)):\s*(.*)', text_to_parse)
        if m_std:
            error_type = m_std.group(1).split("\\")[-1]
            if m_std.group(2).strip():
                error_message = m_std.group(2).strip()

    if not error_message and log_prefix_msg:
        error_message = log_prefix_msg

    # PHP Error phrases (e.g. Undefined property: ...)
    if not error_message:
        m_php_err = re.search(r'\b(Undefined\s+(?:property|variable|index|offset|constant|array\s+key)|Call\s+to\s+undefined\s+(?:method|function)|Class\s+[\'"][^\'"]+[\'"]\s+not\s+found|syntax\s+error[^\n:]*|Uncaught\s+[a-zA-Z0-9_\\]+)\b:?\s*([^\n]+)', text_to_parse, re.I)
        if m_php_err:
            error_message = f"{m_php_err.group(1)}: {m_php_err.group(2)}".strip()

    # Fallback to first non-empty line
    if not error_message:
        for line in text_to_parse.splitlines():
            cl = line.strip()
            if cl and not cl.startswith("#") and not cl.startswith("[stacktrace]"):
                error_message = cl
                break

    # Clean up error_message
    if error_message:
        # Strip leading timestamp and log level prefix
        error_message = re.sub(r'^\[\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}\]\s+[a-zA-Z0-9_\-]+\.(?:ERROR|CRITICAL|EMERGENCY|ALERT):\s*', '', error_message)
        error_message = re.sub(r'^(?:[a-zA-Z0-9_\-]+\.)?(?:ERROR|CRITICAL|EMERGENCY|ALERT):\s*', '', error_message)
        error_message = re.sub(r'^PHP Fatal error:\s*(?:Uncaught\s+[A-Za-z0-9_\\]+:\s*)?', '', error_message)
        # Strip trailing file reference (with in/at/parens or colon line number)
        error_message = re.sub(r'\s+(?:in|at|\()\s+[A-Za-z0-9_\-\.\/\\~]+\.(?:php|vue|ts|js|py)(?::\d+|\s+on\s+line\s+\d+|\(\d+\))?\)?\s*$', '', error_message, flags=re.I)
        error_message = re.sub(r'\s+[A-Za-z0-9_\-\.\/\\~]+\.(?:php|vue|ts|js|py)(?::\d+|\s+on\s+line\s+\d+|\(\d+\))\)?\s*$', '', error_message, flags=re.I)
        error_message = error_message.strip().rstrip(" :-.,")

    # Refine error_type if it is still generic Exception
    if error_type == "Exception":
        if "Undefined" in error_message:
            error_type = "ErrorException"
        elif "Call to undefined" in error_message:
            error_type = "BadMethodCallException"
        elif "Class" in error_message and "not found" in error_message:
            error_type = "ClassNotFoundException"
        elif "syntax error" in error_message.lower():
            error_type = "ParseError"
        elif "SQLSTATE" in error_message or "QueryException" in error_message:
            error_type = "QueryException"

    if not error_message or error_message.lower() in ("at", "in", "exception", "error"):
        if log_prefix_msg and log_prefix_msg.lower() not in ("at", "in", "exception", "error"):
            error_message = log_prefix_msg
        elif raw_file:
            error_message = f"{error_type} in {os.path.basename(raw_file)}:{raw_line}"
        else:
            clean_preview = clean_input.replace("\n", " ")[:60]
            return {
                "status": "error",
                "message": f"Could not determine error message from input: '{clean_preview}'"
            }

    # 6. Extract SQL & Bindings (strict matching only, avoiding English false positives)
    sql_query = None
    m_sql = re.search(r'(?:SQL:\s*|\[SQL\]\s*|\(SQL:\s*)(select|insert|update|delete|create\s+table|alter\s+table|drop\s+table)\s+(.*?)(?=\)\s*(?:\[bindings|\{|$)|\n|$)', text_to_parse, re.IGNORECASE)
    if m_sql:
        raw_sql = f"{m_sql.group(1)} {m_sql.group(2)}".strip()
        m_bind = re.search(r'\[bindings:\s*(\[[^\]]*\])\]', text_to_parse)
        if m_bind:
            sql_query = bind_sql_parameters(raw_sql, m_bind.group(1))
        else:
            sql_query = raw_sql
    else:
        m_sql_strict = re.search(r'\b(select\s+.+?\s+from\s+[^\n;]+|insert\s+into\s+[^\n;]+|update\s+[^\n;]+\s+set\s+[^\n;]+|delete\s+from\s+[^\n;]+|create\s+table\s+[^\n;]+|alter\s+table\s+[^\n;]+|drop\s+table\s+[^\n;]+)', text_to_parse, re.IGNORECASE)
        if m_sql_strict:
            raw_sql = m_sql_strict.group(1).strip()
            if "{" not in raw_sql and 'logger' not in raw_sql.lower():
                sql_query = raw_sql

    # 7. Parse Stack Frames
    frames = []
    # PHP stack traces: #0 /path/file.php(123): call() OR #0 /path/file.php:123
    frame_matches = list(re.finditer(r'#(\d+)\s+([^\(\n:]+)(?:\((\d+)\)|:(\d+))?:?\s*(.*)', text_to_parse))
    is_python_traceback = False
    if frame_matches:
        for fm in frame_matches:
            f_idx = int(fm.group(1))
            f_path = fm.group(2).strip()
            f_line = int(fm.group(3) or fm.group(4) or 1)
            f_call = fm.group(5).strip() if fm.group(5) else ""
            resolved = resolve_error_filepath(f_path, cwd)
            rel_f = os.path.relpath(resolved, cwd) if os.path.isfile(resolved) else f_path
            frames.append({
                "index": f_idx,
                "path": resolved,
                "line": f_line,
                "call": f_call,
                "is_app": is_application_frame(rel_f),
                "rel_path": rel_f
            })
    else:
        # Check Python traceback: File "...", line 123, in foo
        py_matches = list(re.finditer(r'File\s+["\']([^"\']+)["\'],\s+line\s+(\d+)(?:,\s*in\s+([^\n]+))?', text_to_parse))
        if py_matches:
            is_python_traceback = True
            for idx, py_m in enumerate(py_matches):
                f_path = py_m.group(1).strip()
                f_line = int(py_m.group(2))
                f_call = py_m.group(3).strip() if py_m.group(3) else ""
                resolved = resolve_error_filepath(f_path, cwd)
                rel_f = os.path.relpath(resolved, cwd) if os.path.isfile(resolved) else f_path
                frames.append({
                    "index": idx,
                    "path": resolved,
                    "line": f_line,
                    "call": f_call,
                    "is_app": is_application_frame(rel_f),
                    "rel_path": rel_f
                })

    # Select innermost application frame: prioritize explicit app frame
    app_frames = [f for f in frames if f["is_app"]]
    innermost_app_frame = None

    if is_python_traceback:
        if app_frames:
            innermost_app_frame = app_frames[-1]
        elif frames:
            innermost_app_frame = frames[-1]
    else:
        if inline_app_frame and inline_app_frame["is_app"]:
            innermost_app_frame = inline_app_frame
        elif app_frames:
            innermost_app_frame = app_frames[0]
        elif inline_app_frame:
            innermost_app_frame = inline_app_frame
        elif frames:
            innermost_app_frame = frames[0]

    # Extract code snippet for innermost frame
    if innermost_app_frame:
        full_f_path = innermost_app_frame["path"]
        if not os.path.isfile(full_f_path):
            full_f_path = resolve_error_filepath(innermost_app_frame.get("rel_path", full_f_path), cwd)
            innermost_app_frame["path"] = full_f_path
            innermost_app_frame["rel_path"] = os.path.relpath(full_f_path, cwd) if os.path.isfile(full_f_path) else innermost_app_frame.get("rel_path")
        innermost_app_frame["snippet"] = extract_code_snippet(full_f_path, innermost_app_frame["line"])

    total_frames = len(frames) + (1 if inline_app_frame and not frames else 0)
    app_count = len(app_frames) + (1 if inline_app_frame and inline_app_frame["is_app"] and not app_frames else 0)

    return {
        "status": "ok",
        "error_type": error_type,
        "message": error_message,
        "innermost_frame": innermost_app_frame,
        "app_frames_count": app_count,
        "total_frames_count": total_frames,
        "sql_query": sql_query
    }

def format_error_decode_text(res: Dict[str, Any]) -> str:
    """Format decoded error into compact, high-density terminal card."""
    if res.get("status") != "ok":
        return f"Error: {res.get('message', 'Failed to decode error.')}"

    err_type = res.get("error_type", "Exception")
    msg = res.get("message", "Unknown error")
    lines = [
        "=== Decoded Application Error ===",
        f"Type: {err_type}",
        f"Message: {msg}"
    ]

    sql = res.get("sql_query")
    if sql:
        lines.append("")
        lines.append("Decoded SQL Query:")
        lines.append(f"  {sql};")

    frame = res.get("innermost_frame")
    lines.append("")
    if frame and frame.get("is_app", True):
        rel = frame.get("rel_path", frame.get("path"))
        call_str = f" (in {frame['call']})" if frame.get("call") else ""
        lines.append("Innermost App Frame:")
        lines.append(f"  -> {rel}:{frame['line']}{call_str}")

        snippet = frame.get("snippet", [])
        if snippet:
            lines.append("")
            lines.append("Code Context:")
            for s in snippet:
                lines.append(f"  {s}")
    elif frame:
        rel = frame.get("rel_path", frame.get("path"))
        lines.append(f"Innermost Framework Frame: -> {rel}:{frame['line']}")
    else:
        lines.append("Innermost App Frame: None detected in error trace")

    tot = res.get("total_frames_count", 0)
    app_cnt = res.get("app_frames_count", 0)
    lines.append("")
    if tot > 0:
        lines.append(f"Stack Trace Distillation: Pruned {max(0, tot - app_cnt)} framework vendor frames ({app_cnt} app frames preserved).")
    else:
        lines.append("Stack Trace Distillation: Single-line log entry without full stack trace.")

    return "\n".join(lines)
