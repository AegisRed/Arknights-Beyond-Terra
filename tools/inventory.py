"""Index Stellaris definitions and build a typed, evidence-bearing reference graph."""

import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from paradox import canonical, decode, get, parse, scalars, walk


CONTENT = {
    "common", "events", "gfx", "interface", "localisation", "localisation_synced", "flags",
    "sound", "music", "fonts", "map", "prescripted_countries", "dlc", "dlc_metadata",
}
SCRIPT = {".txt", ".gui", ".gfx", ".asset", ".mod", ".settings", ".dlc"}
LOC_KEY = re.compile(r'^\s*([^#\s:]+):\s*(?:\d+\s*)?"(.*)"\s*(?:#.*)?$')
LOC_HEADER = re.compile(r"^\s*(l_[a-z_]+):\s*$")
COMPONENTS = {"component_templates", "component_sets"}
NAMED_BLOCKS = {"special_projects", "component_templates", "component_sets", "section_templates"}
MERGE = {"on_actions"}
TECH_FIELDS = {"area", "tier", "cost", "category", "prerequisites", "potential", "weight", "weight_modifier", "ai_weight"}
REFERENCE_FIELDS = {
    "has_technology": "technology", "last_increased_tech": "technology", "show_in_tech": "technology",
    "add_research_option": "technology", "has_deposit": "deposits", "add_deposit": "deposits",
    "remove_deposit": "deposits", "has_civic": "governments/civics", "has_origin": "origins",
    "has_trait": "traits", "add_trait": "traits", "remove_trait": "traits",
    "has_building": "buildings", "has_active_building": "buildings", "add_building": "buildings",
    "has_special_project": "special_projects",
    "has_country_flag": "country_flags", "has_planet_flag": "planet_flags", "has_global_flag": "global_flags",
    "has_event_chain": "event_chains", "end_event_chain": "event_chains", "event_chain": "event_chains",
    "component_set": "component_sets", "upgrades_to": "component_templates", "picture": "gfx_symbols",
    "is_planet_class": "planet_classes", "has_starbase_module": "starbase_modules",
    "set_country_flag": "country_flags", "remove_country_flag": "country_flags",
    "set_planet_flag": "planet_flags", "remove_planet_flag": "planet_flags",
    "set_global_flag": "global_flags", "remove_global_flag": "global_flags",
}
EVENT_EFFECTS = {"event", "country_event", "planet_event", "ship_event", "fleet_event",
                 "leader_event", "observer_event", "system_event", "anomaly_event", "carrier_event",
                 "starbase_event", "espionage_operation_event", "situation_event", "first_contact_event"}
DYNAMIC = re.compile(r"\$|\[|\]|^@|^event_target:|^scope:|^variable:|^value:")


def files_in(root):
    return [p for p in root.rglob("*")
            if p.is_file() and not any(part.startswith(".") for part in p.relative_to(root).parts)]


def content_files(root, vanilla=False):
    if not vanilla:
        return files_in(root)
    roots = [root / part for part in sorted(CONTENT) if (root / part).is_dir()]
    return [p for folder in roots for p in files_in(folder)] + [
        root / name for name in ("checksum_manifest.txt", "launcher-settings.json")
        if (root / name).is_file()
    ]


def file_category(relative):
    parts = relative.parts
    head = parts[0]
    if head == "common" and len(parts) >= 3:
        if parts[1] == "governments" and len(parts) >= 4:
            return "/".join(parts[1:3])
        return parts[1]
    return head if len(parts) > 1 else "metadata"


@dataclass(slots=True)
class Definition:
    source: str
    category: str
    name: str
    file: str
    line: int
    entries: list
    namespace: str | None = None

    @property
    def uid(self):
        return f"{self.source}:{self.category}:{self.name}@{self.file}:{self.line}"

    @property
    def key(self):
        return self.category, self.name

    def summary(self):
        return {"uid": self.uid, "source": self.source, "category": self.category,
                "id": self.name, "file": self.file, "line": self.line, "namespace": self.namespace}


def localisation(text):
    language = None
    for line, text_line in enumerate(text.splitlines(), 1):
        header = LOC_HEADER.match(text_line)
        if header:
            language = header[1]
        match = LOC_KEY.match(text_line)
        if match and language:
            yield language, match[1], match[2], line


def read_source(source, root, paths):
    definitions = []
    loc = defaultdict(list)
    diagnostics = []
    manifest = Counter()
    for path in sorted(paths, key=lambda p: p.relative_to(root).as_posix().casefold()):
        rel = path.relative_to(root)
        relpath = rel.as_posix()
        category = file_category(rel)
        manifest[category] += 1

        def append(kind, ident, line, entries, namespace=None):
            if isinstance(ident, str) and ident:
                definitions.append(Definition(source, kind, ident, relpath, line, entries, namespace))

        if category in {"localisation", "localisation_synced"} and path.suffix == ".yml":
            for language, key, value, line in localisation(decode(path)):
                loc[(language, key)].append((relpath, line, value))
                append(f"localisation/{language}", key, line, [])
            continue
        if path.suffix.casefold() not in SCRIPT or category in {"metadata", "dlc", "dlc_metadata", "map"}:
            append(f"asset/{category}", relpath, 1, [])
            continue
        entries, errors = parse(decode(path))
        diagnostics.extend((relpath, line, error) for line, error in errors)
        if category == "inline_scripts":
            append(category, Path(*rel.parts[2:]).with_suffix("").as_posix(), 1, entries)
            continue
        if category in {"interface", "gfx", "sound", "music"}:
            is_graphic = path.suffix in {".gfx", ".gui", ".asset"} or rel.parts[:2] == ("gfx", "projectiles")
            symbol_category = "gfx_symbols" if is_graphic else "audio_symbols"
            for _, item in walk(entries):
                if isinstance(item.value, list):
                    append(symbol_category, get(item.value, "name"), item.line, item.value)
            append(f"asset/{category}", relpath, 1, [])
            continue
        namespace = None
        for item in entries:
            if item.key in {"namespace", "add_namespace"} and isinstance(item.value, str):
                namespace = item.value
                continue
            if item.key and item.key.startswith("@"):
                append("variables", f"{relpath}::{item.key}", item.line, [item])
                continue
            if not isinstance(item.value, list) or not item.key:
                if category in {"scripted_variables", "game_rules"} and item.key:
                    append(category, item.key, item.line, [item])
                continue
            ident, kind = item.key, category
            if category == "events":
                ident = get(item.value, "id")
            elif category in NAMED_BLOCKS:
                ident = get(item.value, "key")
            elif category == "governments/civics" and get(item.value, "is_origin") == "yes":
                kind = "origins"
            append(kind, ident, item.line, item.value, namespace)
    return definitions, loc, diagnostics, dict(sorted(manifest.items()))


def references(obj, symbols):
    for parents, item in walk(obj.entries):
        value, key = item.value, item.key
        parent = parents[-1] if parents else None
        category = REFERENCE_FIELDS.get(key)
        names = scalars(value) if category else []
        if key == "prerequisites":
            category, names = "technology", scalars(value)
        elif key == "tech" and parent in {"give_technology", "add_tech_progress"}:
            category, names = "technology", scalars(value)
        elif key == "id" and parent in EVENT_EFFECTS:
            category, names = "events", scalars(value)
        elif key in EVENT_EFFECTS and isinstance(value, str):
            category, names = "events", [value]
        elif (obj.category == "on_actions" and parent in {"events", "random_events"} and
              isinstance(value, str) and value != "0"):
            category, names = "events", [value]
        elif key == "inline_script":
            category = "inline_scripts"
            names = scalars(get(value, "script")) if isinstance(value, list) else [value]
        elif key == "name" and parent in {"enable_special_project", "abort_special_project"}:
            category, names = "special_projects", scalars(value)
        elif key == "policy" and parent == "set_policy":
            category, names = "policies", scalars(value)
        elif key == "icon" and isinstance(value, str) and value.startswith("GFX_"):
            category, names = "gfx_symbols", [value]
        elif key == "projectile_gfx" and isinstance(value, str):
            category, names = "gfx_symbols", [value]
        elif key == "type" and parent == "has_resource":
            category, names = "strategic_resources", scalars(value)
        elif key == "modifier" and parent in {"add_modifier", "remove_modifier", "has_modifier"}:
            category, names = "static_modifiers", scalars(value)
        elif key in {"has_modifier", "remove_modifier"} and isinstance(value, str):
            category, names = "static_modifiers", [value]
        elif key in {"upgrades", "building", "required_buildings"} and obj.category == "buildings":
            category, names = "buildings", scalars(value)
        elif parent in {"cost", "produces", "upkeep"} and "resources" in parents and key in symbols:
            if "strategic_resources" in symbols[key]:
                category, names = "strategic_resources", [key]
        elif key == "resource" and isinstance(value, str):
            category, names = "strategic_resources", [value]
        for name in names:
            if name:
                yield category, name, key, item.line, bool(DYNAMIC.search(name))
        if key in symbols:
            for script_type in symbols[key] & {"scripted_effects", "scripted_triggers"}:
                if not parents and key == obj.name:
                    continue
                yield script_type, key, "script_call", item.line, False
        for name in (key, value):
            if isinstance(name, str) and name.startswith("@"):
                yield "variables", f"{obj.file}::{name}", "variable", item.line, False


def layers(objects, order, replace_paths):
    rank = {name: index for index, name in enumerate(order)}
    by_file = defaultdict(set)
    for obj in objects:
        if obj.source in rank:
            by_file[obj.file].add(obj.source)
    resolved = defaultdict(list)
    for obj in objects:
        if obj.source not in rank or obj.source != max(by_file[obj.file], key=rank.get):
            continue
        if any(rank[source] > rank[obj.source] and
               obj.file.startswith(path.strip("/") + "/")
               for source in order for path in replace_paths.get(source, [])):
            continue
        resolved[obj.key].append(obj)
    for entries in resolved.values():
        entries.sort(key=lambda obj: (obj.file.casefold(), rank[obj.source], obj.line))
    return resolved


def fingerprint(obj):
    return hashlib.sha256(json.dumps(canonical(obj.entries), ensure_ascii=False).encode()).hexdigest()


def tech_details(obj):
    return {entry.key: canonical([entry])[0][2]
            for entry in obj.entries if entry.key in TECH_FIELDS}


def technology_checks(visible, graph):
    names = {name for category, name in visible if category == "technology"}
    by_uid = {objects[-1].uid: name for (category, name), objects in visible.items()
              if category == "technology"}
    pairs = defaultdict(set)
    grants = defaultdict(set)
    for edge in graph:
        if edge["category"] != "technology" or edge["dynamic"]:
            continue
        node = by_uid.get(edge["from"])
        if edge["via"] == "prerequisites" and node:
            pairs[node].add(edge["id"])
        if edge["via"] in {"tech", "add_research_option"}:
            grants[edge["id"]].add(edge["from"])
    missing = [{"technology": name, "prerequisite": dep}
               for name in sorted(pairs) for dep in sorted(pairs[name] - names)]
    ready = sorted(names - pairs.keys())
    reached = set(ready)
    reverse = defaultdict(set)
    pending = {name: len(deps) for name, deps in pairs.items()}
    for name, deps in pairs.items():
        for dep in deps:
            reverse[dep].add(name)
    for dep in ready:
        for name in sorted(reverse[dep]):
            pending[name] -= 1
            if pending[name] == 0:
                reached.add(name)
                ready.append(name)

    cycles = set()
    active = []
    done = set()

    def visit(name):
        if name in active:
            cycle = active[active.index(name):]
            start = cycle.index(min(cycle))
            cycles.add(tuple(cycle[start:] + cycle[:start]))
            return
        if name in done:
            return
        active.append(name)
        for dep in sorted(pairs[name] & names):
            visit(dep)
        active.pop()
        done.add(name)

    for name in sorted(names - reached):
        visit(name)

    zero = []
    for (category, name), entries in visible.items():
        if category == "technology" and get(entries[-1].entries, "weight") == "0":
            zero.append({"technology": name, "grant_or_option": sorted(grants[name])})
    return {
        "missing_prerequisites": missing, "cycles": sorted(cycles),
        "structurally_unreachable": sorted(names - reached),
        "zero_weight": sorted(zero, key=lambda row: row["technology"]),
    }
