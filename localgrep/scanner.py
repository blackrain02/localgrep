import os
import re
import shutil
from typing import List, Dict, Any, Optional

_HAS_RG: Optional[bool] = None

DEFAULT_SKIP_DIRS = {
    "node_modules", ".git", "storage", "dist", "graphify-out", "__pycache__", ".venv", "venv"
}


def has_rg() -> bool:
    """Return True if ripgrep binary is available on PATH."""
    global _HAS_RG
    if _HAS_RG is None:
        _HAS_RG = shutil.which("rg") is not None
    return _HAS_RG


def _should_skip_relpath(rel_path: str, exclude_globs: List[str]) -> bool:
    norm = rel_path.replace("\\", "/")
    parts = norm.split("/")
    for p in parts[:-1]:
        if p in DEFAULT_SKIP_DIRS:
            return True
    for g in exclude_globs:
        clean = g.lstrip("!")
        if clean == "vendor/**" and (norm.startswith("vendor/") or "/vendor/" in norm):
            return True
        if clean == "tests/**" and (norm.startswith("tests/") or "/tests/" in norm):
            return True
        if clean in ("**/lang/**", "lang/**") and (norm.startswith("lang/") or "/lang/" in norm):
            return True
        if clean in ("**/locales/**", "locales/**") and (norm.startswith("locales/") or "/locales/" in norm):
            return True
        if clean == "public/**" and norm.startswith("public/"):
            return True
        if "ziggy" in clean and "ziggy" in os.path.basename(norm):
            return True
        if clean == "*.lock" and norm.endswith(".lock"):
            return True
        if clean == "resources/views/vendor/**" and norm.startswith("resources/views/vendor/"):
            return True
        if clean == "**/prompts/**" and "/prompts/" in norm:
            return True
    return False


def py_find_files(cwd: str, search_dirs: List[str], exclude_globs: Optional[List[str]] = None) -> List[str]:
    """Pure-Python file discovery fallback when rg is unavailable."""
    globs = exclude_globs or []
    results: List[str] = []

    for sd in search_dirs:
        target = sd if os.path.isabs(sd) else os.path.join(cwd, sd)
        if os.path.isfile(target):
            rel = os.path.relpath(target, cwd) if not os.path.isabs(sd) else sd
            results.append(rel)
            continue
        if not os.path.isdir(target):
            continue

        for root, dirs, files in os.walk(target):
            rel_root = os.path.relpath(root, cwd)
            dirs[:] = [
                d for d in dirs
                if d not in DEFAULT_SKIP_DIRS
                and not _should_skip_relpath(os.path.join(rel_root, d, "x") if rel_root != "." else os.path.join(d, "x"), globs)
            ]
            for fn in files:
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, cwd)
                if not _should_skip_relpath(rel, globs):
                    results.append(rel)

    return results


def py_search_text(
    pattern: str,
    cwd: str,
    search_dirs: List[str],
    exclude_globs: Optional[List[str]] = None,
    fixed_string: bool = True,
    case_insensitive: bool = True,
    context_lines: int = 2,
    max_results: int = 50,
) -> List[Dict[str, Any]]:
    """Pure-Python regex/literal search fallback when rg is unavailable."""
    if not pattern:
        return []

    flags = re.IGNORECASE if case_insensitive else 0
    try:
        rx = re.compile(re.escape(pattern) if fixed_string else pattern, flags)
    except re.error:
        rx = re.compile(re.escape(pattern), flags)

    files = py_find_files(cwd, search_dirs, exclude_globs=exclude_globs)
    results: List[Dict[str, Any]] = []

    for rel in files:
        full = rel if os.path.isabs(rel) else os.path.join(cwd, rel)
        try:
            if os.path.getsize(full) > 1024 * 1024:
                continue
            with open(full, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()
        except Exception:
            continue

        for idx, line in enumerate(lines):
            if rx.search(line):
                s = max(0, idx - context_lines)
                e = min(len(lines), idx + context_lines + 1)
                snippet = " ".join(l.strip() for l in lines[s:e] if l.strip())[:160]
                results.append({
                    "score": 100.0,
                    "filepath": rel,
                    "lineno": str(idx + 1),
                    "snippet": snippet,
                })
                if len(results) >= max_results:
                    return results

    return results
