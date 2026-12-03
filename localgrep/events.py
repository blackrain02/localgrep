import os
import re
import subprocess
from typing import Dict, Any, List

def parse_use_statements(content: str) -> Dict[str, str]:
    """Extract use statements into alias -> full namespace mapping."""
    uses = {}
    for m in re.finditer(r"use\s+([A-Za-z0-9_\\]+)(?:\s+as\s+([A-Za-z0-9_]+))?\s*;", content):
        full = m.group(1).strip("\\")
        alias = m.group(2) if m.group(2) else full.split("\\")[-1]
        uses[alias] = full
    return uses

def inspect_listener_details(listener_cls: str, cwd: str, provider_file: str = "") -> Dict[str, Any]:
    """Inspect listener implementation to detect queue status, queue name, and dispatched jobs."""
    clean_cls = listener_cls.strip().lstrip("\\")
    clean_name = clean_cls.split("\\")[-1]
    ns_parts = [p.lower() for p in clean_cls.split("\\")[:-1] if p and p.lower() not in ("app", "bina", "modules")]

    search_dirs = [d for d in ["app", "vendor/bina", "Modules"] if os.path.isdir(os.path.join(cwd, d))]
    if not search_dirs:
        search_dirs = ["."]

    try:
        from localgrep.scanner import find_files
    except ImportError:
        from scanner import find_files
    files = find_files(cwd, search_dirs, include_globs=[f"{clean_name}.php"])

    target_file = ""
    if len(files) == 1:
        target_file = files[0]
    elif len(files) > 1:
        prov_module = ""
        if "vendor/bina/" in provider_file:
            prov_parts = provider_file.split("/")
            if len(prov_parts) >= 3:
                prov_module = prov_parts[2].lower()

        best_score = -1
        for f in files:
            f_low = f.lower().replace("\\", "/")
            score = sum(10 for p in ns_parts if f"/{p}/" in f_low or f_low.startswith(f"{p}/"))
            if prov_module and f"vendor/bina/{prov_module}/" in f_low:
                score += 5
            if score > best_score:
                best_score = score
                target_file = f

    queued = False
    queue_name = "sync"
    jobs = []

    if target_file and os.path.isfile(os.path.join(cwd, target_file)):
        try:
            with open(os.path.join(cwd, target_file), "r", encoding="utf-8", errors="ignore") as f:
                c = f.read()
            if "implements ShouldQueue" in c or "implements \\Illuminate\\Contracts\\Queue\\ShouldQueue" in c:
                queued = True
                queue_name = "default"
                q_m = re.search(r"public\s+\$queue\s*=\s*['\"]([^'\"]+)['\"]", c)
                if q_m:
                    queue_name = q_m.group(1)

            job_matches = re.findall(r"([A-Za-z0-9_]+Job)::dispatch", c)
            job_matches += re.findall(r"dispatch\s*\(\s*new\s+([A-Za-z0-9_]+Job)", c)
            jobs = sorted(list(set(job_matches)))
        except Exception:
            pass

    return {
        "file": target_file,
        "queued": queued,
        "queue": queue_name,
        "dispatches_jobs": jobs
    }

def get_event_map(query: str, cwd: str) -> Dict[str, Any]:
    """Map all Laravel Events, Listeners, Queue strategies, and Dispatched Jobs."""
    search_dirs = [d for d in ["app", "vendor/bina", "Modules"] if os.path.isdir(os.path.join(cwd, d))]
    if not search_dirs:
        search_dirs = ["."]

    try:
        from localgrep.scanner import find_files
    except ImportError:
        from scanner import find_files
    provider_files = [
        f for f in find_files(cwd, search_dirs, include_globs=["*ServiceProvider.php"])
        if "vendor/laravel/framework" not in f
    ]

    events_map: Dict[str, List[Dict[str, Any]]] = {}

    def _resolve_fqcn(raw_cls: str, uses_map: Dict[str, str]) -> str:
        c = raw_cls.strip().lstrip("\\")
        if "\\" in c:
            prefix = c.split("\\")[0]
            if prefix in uses_map:
                return uses_map[prefix] + "\\" + "\\".join(c.split("\\")[1:])
            return c
        return uses_map.get(c, c)

    def _add_binding(evt_short: str, evt_full: str, l_raw: str, uses_map: Dict[str, str], pf_path: str):
        l_clean = l_raw.strip().lstrip("\\")
        l_short = l_clean.split("\\")[-1]
        l_full = _resolve_fqcn(l_clean, uses_map)
        details = inspect_listener_details(l_full, cwd, provider_file=pf_path)
        entry = {
            "event": evt_short,
            "event_class": evt_full,
            "listener": l_short,
            "listener_class": l_full,
            "listener_file": details["file"],
            "queued": details["queued"],
            "queue": details["queue"],
            "dispatches_jobs": details["dispatches_jobs"],
            "provider_file": pf_path,
        }
        existing = events_map.setdefault(evt_short, [])
        if not any(e["listener_class"] == entry["listener_class"] and e["listener_file"] == entry["listener_file"] for e in existing):
            existing.append(entry)

    for pf in provider_files:
        full_path = os.path.join(cwd, pf)
        try:
            with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
            uses = parse_use_statements(content)

            # 1. protected $listen = [ Event::class => [ Listener::class ] ];
            listen_m = re.search(r"protected\s+\$listen\s*=\s*\[(.*?)\];", content, re.DOTALL)
            if listen_m:
                block = listen_m.group(1)
                for em in re.finditer(r"([A-Za-z0-9_\\]+)::class\s*=>\s*\[(.*?)\]", block, re.DOTALL):
                    event_raw = em.group(1)
                    event_short = event_raw.split("\\")[-1]
                    event_full = _resolve_fqcn(event_raw, uses)
                    for l_name in re.findall(r"([A-Za-z0-9_\\]+)::class", em.group(2)):
                        _add_binding(event_short, event_full, l_name, uses, pf)

            # 2. Event::listen(Event::class, Listener::class)
            for em in re.finditer(r"Event::listen\s*\(\s*([A-Za-z0-9_\\]+)::class\s*,\s*([A-Za-z0-9_\\]+)::class\s*\)", content):
                event_raw, l_name = em.group(1), em.group(2)
                event_short = event_raw.split("\\")[-1]
                event_full = _resolve_fqcn(event_raw, uses)
                _add_binding(event_short, event_full, l_name, uses, pf)

            # 3. Model::observe(Observer::class) or Model::observe([Obs1::class, ...])
            for om in re.finditer(r"([A-Za-z0-9_\\]+)::observe\s*\(\s*(?:\[(.*?)\]|([A-Za-z0-9_\\]+)::class)\s*\)", content, re.DOTALL):
                model_raw = om.group(1)
                model_short = model_raw.split("\\")[-1]
                model_full = _resolve_fqcn(model_raw, uses)
                obs_list = re.findall(r"([A-Za-z0-9_\\]+)::class", om.group(2)) if om.group(2) else [om.group(3)]
                for obs_raw in obs_list:
                    _add_binding(f"eloquent.observer: {model_short}", model_full, obs_raw, uses, pf)
        except Exception:
            continue

    # 4. #[ObservedBy(...)] attributes on Models
    for mf in find_files(cwd, search_dirs, include_globs=["*.php"]):
        if "/Models/" not in mf and not mf.startswith("app/Models/"):
            continue
        try:
            with open(os.path.join(cwd, mf), "r", encoding="utf-8", errors="ignore") as f:
                m_content = f.read()
            if "ObservedBy" not in m_content:
                continue
            m_uses = parse_use_statements(m_content)
            model_short = os.path.basename(mf).replace(".php", "")
            for am in re.finditer(r"#\[\s*ObservedBy\s*\(\s*\[?(.*?)\]?\s*\)\s*\]", m_content, re.DOTALL):
                for obs_raw in re.findall(r"([A-Za-z0-9_\\]+)::class", am.group(1)):
                    _add_binding(f"eloquent.observer: {model_short}", model_short, obs_raw, m_uses, mf)
        except Exception:
            continue

    q_lower = query.lower().strip()
    filtered_map: Dict[str, List[Dict[str, Any]]] = {}

    for evt, listeners in events_map.items():
        if not q_lower:
            filtered_map[evt] = listeners
        else:
            matching_listeners = [
                l for l in listeners
                if q_lower in evt.lower()
                or q_lower in l["event_class"].lower()
                or q_lower in l["listener"].lower()
                or any(q_lower in j.lower() for j in l["dispatches_jobs"])
            ]
            if matching_listeners or q_lower in evt.lower():
                filtered_map[evt] = matching_listeners if matching_listeners else listeners

    total_listeners = sum(len(l) for l in filtered_map.values())
    card_lines = [
        f"=== Laravel Event & Observer Map ({len(filtered_map)} Events, {total_listeners} Listeners; static bindings, excludes runtime closures) ==="
    ]
    for evt, listeners in filtered_map.items():
        evt_class = listeners[0]["event_class"] if listeners else evt
        card_lines.append(f"\n[Event] {evt} ({evt_class})")
        for l in listeners:
            q_type = f"Queue: {l['queue']}" if l["queued"] else "Sync"
            jobs_str = f" -> Dispatches: {', '.join(l['dispatches_jobs'])}" if l["dispatches_jobs"] else ""
            card_lines.append(f"  └── [{q_type}] {l['listener']}{jobs_str}")
            if l.get("listener_file"):
                card_lines.append(f"       File: {l['listener_file']}")

    return {
        "status": "ok",
        "query": query,
        "events_count": len(filtered_map),
        "listeners_count": total_listeners,
        "events": filtered_map,
        "card": "\n".join(card_lines)
    }
