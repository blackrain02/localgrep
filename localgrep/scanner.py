import os
import re
import fnmatch
import shutil
import subprocess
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


def _match_glob(rel_path: str, pattern: str) -> bool:
    norm = rel_path.replace("\\", "/")
    base = os.path.basename(norm)
    pat = pattern.strip()
    if pat.startswith("**/"):
        sub = pat[3:]
        return fnmatch.fnmatch(norm, pat) or fnmatch.fnmatch(norm, sub) or fnmatch.fnmatch(base, sub)
    if "/" not in pat:
        return fnmatch.fnmatch(base, pat)
    return fnmatch.fnmatch(norm, pat)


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
        if _match_glob(norm, clean):
            return True
    return False


def py_find_files(
    cwd: str,
    search_dirs: List[str],
    exclude_globs: Optional[List[str]] = None,
    include_globs: Optional[List[str]] = None,
) -> List[str]:
    """Pure-Python file discovery fallback when rg is unavailable."""
    excludes = exclude_globs or []
    includes = include_globs or []
    results: List[str] = []

    for sd in search_dirs:
        target = sd if os.path.isabs(sd) else os.path.join(cwd, sd)
        if os.path.isfile(target):
            rel = os.path.relpath(target, cwd) if not os.path.isabs(sd) else sd
            if not includes or any(_match_glob(rel, ig) for ig in includes):
                results.append(rel)
            continue
        if not os.path.isdir(target):
            continue

        for root, dirs, files in os.walk(target):
            rel_root = os.path.relpath(root, cwd)
            dirs[:] = sorted([
                d for d in dirs
                if d not in DEFAULT_SKIP_DIRS
                and not _should_skip_relpath(os.path.join(rel_root, d, "x") if rel_root != "." else os.path.join(d, "x"), excludes)
            ])
            for fn in sorted(files):
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, cwd)
                if _should_skip_relpath(rel, excludes):
                    continue
                if includes and not any(_match_glob(rel, ig) for ig in includes):
                    continue
                results.append(rel)

    return results


def find_files(
    cwd: str,
    search_dirs: List[str],
    include_globs: Optional[List[str]] = None,
    exclude_globs: Optional[List[str]] = None,
) -> List[str]:
    """Discover files using rg --files with seamless Pure-Python fallback."""
    includes = include_globs or []
    excludes = exclude_globs or []
    if not search_dirs:
        return []

    if has_rg():
        try:
            cmd = ["rg", "--files", "--sort", "path"]
            for ig in includes:
                cmd += ["-g", ig]
            for eg in excludes:
                g = eg if eg.startswith("!") else f"!{eg}"
                cmd += ["-g", g]
            cmd += search_dirs
            res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
            if res.stdout:
                return [f.strip() for f in res.stdout.strip().split("\n") if f.strip()]
            return []
        except Exception:
            pass

    return py_find_files(cwd, search_dirs, exclude_globs=excludes, include_globs=includes)


def py_search_text(
    pattern: str,
    cwd: str,
    search_dirs: List[str],
    exclude_globs: Optional[List[str]] = None,
    include_globs: Optional[List[str]] = None,
    fixed_string: bool = True,
    case_insensitive: bool = True,
    word_boundary: bool = False,
    context_lines: int = 2,
    max_results: int = 50,
) -> List[Dict[str, Any]]:
    """Pure-Python regex/literal search fallback when rg is unavailable."""
    if not pattern:
        return []

    flags = re.IGNORECASE if case_insensitive else 0
    raw_pat = re.escape(pattern) if fixed_string else pattern
    if word_boundary:
        raw_pat = rf"\b(?:{raw_pat})\b"
    try:
        rx = re.compile(raw_pat, flags)
    except re.error:
        rx = re.compile(re.escape(pattern), flags)

    files = py_find_files(cwd, search_dirs, exclude_globs=exclude_globs, include_globs=include_globs)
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
                ctx_block = [l.rstrip("\r\n") for l in lines[s:e]]
                results.append({
                    "score": 100.0,
                    "filepath": rel,
                    "lineno": str(idx + 1),
                    "line_text": line.rstrip("\r\n"),
                    "context": ctx_block,
                    "snippet": snippet,
                })
                if len(results) >= max_results:
                    return results

    return results


def search_lines(
    pattern: str,
    cwd: str,
    search_dirs: List[str],
    include_globs: Optional[List[str]] = None,
    exclude_globs: Optional[List[str]] = None,
    fixed_string: bool = False,
    case_insensitive: bool = False,
    word_boundary: bool = False,
    files_only: bool = False,
    max_per_file: Optional[int] = None,
    max_results: int = 200,
) -> List[Dict[str, Any]]:
    """Unified line/file search using rg with transparent Pure-Python fallback."""
    if not pattern or not search_dirs:
        return []
    includes = include_globs or []
    excludes = exclude_globs or []

    if has_rg():
        try:
            cmd = ["rg", "--sort", "path"]
            if files_only:
                cmd.append("-l")
            else:
                cmd += ["-H", "-n", "--no-heading"]
            if fixed_string:
                cmd.append("-F")
            if case_insensitive:
                cmd.append("-i")
            if word_boundary:
                cmd.append("-w")
            if max_per_file is not None:
                cmd += ["-m", str(max_per_file)]
            for ig in includes:
                cmd += ["-g", ig]
            for eg in excludes:
                g = eg if eg.startswith("!") else f"!{eg}"
                cmd += ["-g", g]
            cmd += ["-e", pattern] + search_dirs
            res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
            if not res.stdout:
                return []
            out: List[Dict[str, Any]] = []
            for raw in res.stdout.strip().split("\n"):
                if not raw.strip():
                    continue
                if files_only:
                    out.append({"filepath": raw.strip()})
                else:
                    parts = raw.split(":", 2)
                    if len(parts) >= 3:
                        out.append({"filepath": parts[0], "lineno": parts[1], "line_text": parts[2]})
                if len(out) >= max_results:
                    break
            return out
        except Exception:
            pass

    hits = py_search_text(
        pattern, cwd, search_dirs,
        exclude_globs=excludes, include_globs=includes,
        fixed_string=fixed_string, case_insensitive=case_insensitive,
        word_boundary=word_boundary, context_lines=0, max_results=max_results * 2
    )
    if files_only:
        seen = []
        for h in hits:
            if h["filepath"] not in seen:
                seen.append(h["filepath"])
        return [{"filepath": fp} for fp in seen[:max_results]]
    if max_per_file is not None:
        counts: Dict[str, int] = {}
        filtered = []
        for h in hits:
            fp = h["filepath"]
            counts[fp] = counts.get(fp, 0) + 1
            if counts[fp] <= max_per_file:
                filtered.append(h)
            if len(filtered) >= max_results:
                break
        return filtered
    return hits[:max_results]
