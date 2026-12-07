"""Reproduce the input manifest, donor review, reference graph and tech tree."""

import argparse
import gzip
import html
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from environment import descriptor, digest_tree, discover, sha256
from inventory import (CONTENT, EVENT_EFFECTS, MERGE, content_files, fingerprint, layers,
                       read_source, references, tech_details, technology_checks)
from localisation_audit import audit_localisation
from paradox import decode, get, parse, scalars, walk
from qualification import compare_profiles, dlc_conditions, review_technologies


ROOT = Path(__file__).resolve().parents[1]
SOURCES = ("vanilla", "near_future", "crusade", "russian", "beyond_terra")
BASE = ("vanilla", "near_future", "russian")
CANDIDATE = (*BASE, "beyond_terra")
TECH_REVIEW = [
    (r"tech_originium_mineral_mining(?:_one|_two|_three|_four)?", "EQUIVALENT",
     "Доступность оригиниума и ступени его добычи уже реализуют tech_originiums_mining и цепочка tech_yuanyan_rawmaterial."),
    (r"tech_originium_unit_compilation|tech_terra_originiumunit_matter_[1-3]", "CONFLICTING",
     "Разблокировки требуют второго ресурса originiumunit и собственной производственной системы."),
    (r"tech_terra_(?:constructrue.*|mineral.*|auto_food|food_upgrade.*|energy_upgrade.*|research.*|foundry.*|rare_resource|admin|fortress)",
     "PARTIAL_OVERLAP", "Автоматизированные здания и их надстройки относятся к старой промышленной системе. Соответствующие базовые роли уже выполняют ваниль и Near Future. Автоматические варианты отложены до сравнения зон, рабочих мест и AI."),
    (r"tech_terra_originium_matter_[1-3]", "PARTIAL_OVERLAP",
     "Цепочка производит исходный оригиниум, а второй уровень также открывает dust_filter. Добыча Near Future принята как основа, отдельный туманный фильтр отложен."),
    (r"tech_(?:traditional_weapon_space_innovation|coil_driver_originum|ammo_rail_accelarated|advanced_rail_accelarated|gauss_weapon|ultimate_originum_armory)", "PARTIAL_OVERLAP",
     "Ступени кинетики, включая семейство CROSSBOW и поздние компоненты. Near Future уже имеет кинетические ветки, дополнительные профили урона и цена требуют поштучной балансировки."),
    (r"tech_(?:joint_certification_motion|rutland_system_of_legal_rights)", "UNIQUE",
     "Отдельная линия трибуналов и правового надзора. Разблокирует специальные здания, которые требуют адаптации условий фракций и версии экономики."),
    (r"tech_(?:moving_citystate_configuration|modular_urban_construction|expanded_residential_block|automation_industrial_block|energy_saving_agricultural_block|centralized_entertainment_block)",
     "PARTIAL_OVERLAP", "Связанные решения мобильных городов, районные бонусы и наземная армия. Есть пересечение с планетарной и военной прогрессией Near Future, а условия старых районов требуют теста 4.6."),
    (r"tech_(?:beam_conduction|high_power_spell_research|universal_originium_loop)", "PARTIAL_OVERLAP",
     "Открывает LANCER, модули Yikun или боевое применение Arts. Возврат требует отдельной балансировки на фоне веток лазеров, кинетики и реакторов Near Future."),
]


def write_json(path, data):
    compressed = path.suffix == ".gz"
    stream = gzip.open(path, "wt", encoding="utf-8", compresslevel=1) if compressed else path.open("w", encoding="utf-8")
    with stream as file:
        json.dump(data, file, ensure_ascii=False, indent=None if compressed else 2)
        file.write("\n")


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("steam-root", "game-dir", "user-dir"):
        parser.add_argument("--" + arg, type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "reports" / "generated")
    parser.add_argument("--manifest", type=Path, default=ROOT / "manifests" / "local-inputs.json")
    parser.add_argument("--metadata", action="store_true", help="Only discover paths and versions")
    parser.add_argument("--skip-hashes", action="store_true", help="Skip full content checksums for rapid iteration")
    parser.add_argument("--compare-snapshot", type=Path, help="Compare Near Future with a saved snapshot from a previous audit")
    return parser.parse_args()


def feature_map(integration):
    return {source: feature for feature in integration["features"] for source in feature["donor"]}


def snapshot_near_future(source, definitions, loc, own, output, previous):
    root = Path(source["root"])
    objects = defaultdict(list)
    for obj in definitions:
        if not obj.category.startswith(("asset/", "localisation/")):
            objects[f"{obj.category}:{obj.name}"].append(fingerprint(obj))
    snapshot = {
        "version": source["descriptor"]["version"],
        "manifest": source.get("steam_item", {}).get("manifest"),
        "dependencies": source["descriptor"]["dependencies"],
        "replace_path": source["descriptor"]["replace_path"],
        "files": {p.relative_to(root).as_posix(): sha256(p) for p in sorted(content_files(root))},
        "objects": {key: sorted(items) for key, items in objects.items()},
        "localisation": sorted(f"{language}:{key}" for language, key in loc),
    }
    if previous:
        with gzip.open(previous, "rt", encoding="utf-8") as file:
            old = json.load(file)
        delta = {"old_version": old["version"], "new_version": snapshot["version"],
                 "old_manifest": old["manifest"], "new_manifest": snapshot["manifest"],
                 "dependencies": [old["dependencies"], snapshot["dependencies"]],
                 "replace_path": [old["replace_path"], snapshot["replace_path"]],
                 "abt_collisions": sorted(set(objects) & {f"{obj.category}:{obj.name}" for obj in own
                                                         if obj.category not in MERGE})}
        for field in ("files", "objects", "localisation"):
            before, after = old[field], snapshot[field]
            old_keys, new_keys = set(before), set(after)
            delta[field] = {"added": sorted(new_keys - old_keys), "removed": sorted(old_keys - new_keys),
                            "changed": sorted(key for key in old_keys & new_keys if
                                              isinstance(before, dict) and before[key] != after[key])}
        write_json(output / "near-future-update.json", delta)
    write_json(output / "near-future-snapshot.json.gz", snapshot)


def compare(obj, near, seen, known, mapped):
    key = f"{obj.category}:{obj.name}"
    if key in mapped:
        reason = mapped[key]
        status = "EQUIVALENT" if key in {"strategic_resources:originium", "technology:tech_originium_mineral_mining"} else "PARTIAL_OVERLAP"
        if key in {"technology:tech_terra_sb_track_the_elevator", "technology:tech_alien_adaptive_material_development",
                   "starbase_modules:integrated_refining_module", "starbase_buildings:tack_the_elevator",
                   "technology:tech_basic_orienergy_theory", "events:terra_fixed.20",
                   "technology:tech_high_power_spell_research", "armies:terra_weave_warlock_region"}:
            status = "UNIQUE"
        return status, reason["method"], reason["implemented"], "adapted"
    if key in known:
        return known[key]
    if obj.category == "events":
        if {entry.key for entry in obj.entries} <= {"id", "hide_window", "is_triggered_only"}:
            return "UNFINISHED", "Пустая заглушка без эффектов, вариантов ответа и продолжения.", [], "defer"
        keys = {entry.key for _, entry in walk(obj.entries)}
        if keys & {"every_owned_pop", "set_pop_flag", "has_pop_flag", "remove_pop_flag"}:
            return "OUTDATED", "Использует перебор населения и состояние отдельных попов. Нужна реализация на группах 4.6.", [], "defer"
        if obj.namespace == "terra_game_start":
            return "CONFLICTING", "Стартовая ветка Crusade обрабатывает свой вид, флаги, происхождение и политику. Near Future использует собственную стартовую цепочку.", [], "defer"
        if obj.namespace == "terra_contact_regular_nongestalt":
            return "PARTIAL_OVERLAP", "Дополнительная сцена исходной цепочки связана с проектами, кораблём или глобальными event targets Crusade. ABT реализует вход и последствия независимо.", [], "defer"
    if obj.category == "scripted_effects":
        keys = {entry.key for _, entry in walk(obj.entries)}
        if keys & {"every_owned_pop", "set_pop_flag", "has_pop_flag", "remove_pop_flag"}:
            return "OUTDATED", "Держит индивидуальное состояние попов и их обходы. Цепочка ABT работает на стране и планете.", [], "defer"
    if obj.category in {"component_sets", "component_templates"}:
        if re.fullmatch(r"(?:(?:SMALL|MEDIUM|LARGE)_)?CROSSBOW_\d+|LANCER\d+", obj.name):
            return "PARTIAL_OVERLAP", "Кинетика для борьбы со щитами. Near Future имеет масс-ускорители и ветку Lovro; характеристики и роли меньших слотов требуют отдельного теста.", [], "defer"
        if obj.name.lower().startswith("yikun_"):
            return "UNRESOLVED", "В линейках Yikun есть отдельные параметры и требования по технологии. Нужен сравнительный прогон с реакторами и вспомогательными компонентами Near Future.", [], "defer"
    matches = near.get(obj.key, [])
    if matches and obj.category not in MERGE and not obj.category.startswith(("asset/", "localisation/")):
        if any(fingerprint(match) == fingerprint(obj) for match in matches):
            return "EQUIVALENT", "Совпадают идентификатор и структура определения.", [], "reuse"
        return "CONFLICTING", "Совпадает идентификатор, определения расходятся.", [], "defer"
    if obj.category == "technology":
        for pattern, status, reason in TECH_REVIEW:
            if re.fullmatch(pattern, obj.name):
                return status, reason, [], "reuse" if status == "EQUIVALENT" else "defer"
    if obj.category.startswith(("asset/", "localisation/")) or obj.category in {"gfx_symbols", "audio_symbols"}:
        return "UNRESOLVED", "Вспомогательный ресурс учтён. Семантический эквивалент и права для отдельного переноса не подтверждены.", [], "defer"
    if obj.entries and obj.category not in MERGE and fingerprint(obj) in seen[obj.category]:
        return "EQUIVALENT", "В Near Future найдена такая же структура под другим идентификатором.", [], "reuse"
    return "UNRESOLVED", "Инвентаризировано. Эквивалентность и совместимость по поведению требуют проверки подграфа и сценария в игре.", [], "defer"


def validate(objects, candidate, baseline, loc, diagnostics, graph, descriptor_info, game, integration):
    failures = []
    for file, line, reason in diagnostics:
        failures.append(f"{file}:{line} {reason}")
    if descriptor_info["supported_version"] != game["version"]:
        failures.append("Descriptor does not pin the discovered game version")
    if descriptor_info["replace_path"] or descriptor_info["remote_file_id"]:
        failures.append("A local additive descriptor must omit replace_path and remote_file_id")
    visible_languages = {"l_english", "l_russian", "l_simp_chinese"}
    expected = set()
    abt_objects = {o.uid for o in objects}
    checks = Counter()
    for obj in objects:
        if obj.category.startswith(("asset/", "localisation/")):
            continue
        checks["new_script_objects"] += 1
        if obj.category not in MERGE:
            if not obj.name.startswith("abt_"):
                failures.append(f"Unprefixed object {obj.uid}")
            if obj.key in baseline or len(candidate.get(obj.key, [])) != 1:
                failures.append(f"Override, shadowed or duplicate definition {obj.uid}")
        if obj.category == "events":
            if obj.namespace != "abt_originium" or not obj.name.startswith(obj.namespace + "."):
                failures.append(f"Invalid event namespace {obj.uid}")
            if get(obj.entries, "is_triggered_only") != "yes":
                failures.append(f"Unbounded event {obj.uid}")
            if get(obj.entries, "hide_window") != "yes":
                expected.update(get(obj.entries, field) for field in ("title", "desc"))
                options = [e.value for e in obj.entries if e.key == "option" and isinstance(e.value, list)]
                if not options:
                    failures.append(f"Visible event has no options {obj.uid}")
                expected.update(get(option, "name") for option in options)
        if obj.category in {"technology", "static_modifiers", "starbase_buildings", "decisions", "armies", "buildings"}:
            expected.update({obj.name, obj.name + "_desc"})
        if obj.category == "policies":
            expected.update({"policy_" + obj.name, "policy_" + obj.name + "_desc"})
            for entry in obj.entries:
                if entry.key == "option" and isinstance(entry.value, list):
                    name = get(entry.value, "name")
                    expected.update({name, name + "_desc", name + "_name"})
        if obj.category in {"component_sets", "component_templates", "special_projects"}:
            expected.update({obj.name, obj.name + "_DESC"})
        if obj.category == "technology" and get(obj.entries, "weight") in {None, "0"}:
            failures.append(f"Research weight missing or zero {obj.uid}")
    for language in sorted(visible_languages):
        for key in sorted(expected, key=str):
            if len(loc.get((language, key), [])) != 1:
                failures.append(f"{language}: localisation missing or duplicated: {key}")
            checks["localisation_keys"] += 1
    for obj in objects:
        if obj.category.startswith("asset/") and obj.file.endswith(".yml"):
            failures.append(f"Unexpected localisation path {obj.file}")
    for path in (ROOT / "mod" / "localisation").rglob("*.yml"):
        if not path.read_bytes().startswith(b"\xef\xbb\xbf"):
            failures.append(f"No UTF-8 BOM {path.name}")
    for edge in graph:
        if edge["from"] not in abt_objects or edge["category"] in {"variables", "country_flags", "planet_flags", "global_flags"}:
            continue
        checks["typed_references"] += 1
        if not edge["dynamic"] and (edge["category"], edge["id"]) not in candidate:
            failures.append(f"Missing {edge['category']}:{edge['id']} from {edge['from']}:{edge['line']}")
    stack = {o.name for o in objects if not o.category.startswith(("asset/", "localisation/"))}
    for feature in integration["features"]:
        for key in feature["implemented"]:
            if key not in stack:
                failures.append(f"Missing integrated definition {key}")
    return {"status": "FAIL" if failures else "PASS", "failures": sorted(set(failures)), "checks": dict(checks)}


def tech_html(path, groups, records):
    lines = ['<!doctype html><html lang="ru"><meta charset="utf-8"><title>Beyond Terra — технологии</title>',
             '<style>body{font:16px system-ui;max-width:90rem;margin:2rem auto;padding:0 1rem}',
             'table{border-collapse:collapse;width:100%}td,th{padding:.45em;border-bottom:1px solid #bbb;text-align:left}',
             'code{overflow-wrap:anywhere}tr:target{background:#ffdf91}nav a{margin-right:1rem}'
             'label{margin-right:1rem}details{max-width:35rem}.added{background:#edf7ef}'
             '.graph{overflow:auto}svg{display:block;color:#19354a}svg text{font:13px monospace;fill:currentColor}'
             'svg rect{fill:#e2eef7;stroke:#375a70}svg .external{fill:#f4f4f4;stroke:#888}</style>',
             '<h1>Технологические зависимости</h1><nav>']
    for group in groups:
        lines.append(f'<a href="#{group}">{html.escape(groups[group])}</a>')
    lines.append('</nav><p>На схеме показаны исследования ABT и их непосредственные предпосылки. '
                 'Таблицы содержат полные списки модификаций.</p>')
    lines.append('<p><label>Поиск <input id="query" type="search"></label>'
                 '<label>Уровень <input id="tier" type="number" min="0" max="9"></label>'
                 '<label>Область <select id="area"><option value="">Все</option><option>engineering</option>'
                 '<option>physics</option><option>society</option></select></label>'
                 '<label>Источник <select id="source"><option value="">Все</option><option>vanilla</option>'
                 '<option>near_future</option><option>crusade</option><option>beyond_terra</option></select></label>'
                 '<label><input id="dlc" type="checkbox"> Есть прямое условие DLC</label>'
                 '<label>Размер графа <input id="zoom" type="range" min="65" max="175" value="100"></label></p>')
    lines.extend(branch_svg(records["beyond_terra"]))
    for group, label in groups.items():
        rows = records[group]
        lines.append(f'<h2 id="{group}">{html.escape(label)} ({len(rows)})</h2>')
        lines.append('<table><tr><th>Технология</th><th>Область</th><th>Уровень</th><th>Предпосылки</th><th>Разблокирует</th></tr>')
        for key, row in sorted(rows.items()):
            identifier = html.escape(key, quote=True)
            deps = []
            for name in row["prerequisite_ids"]:
                escaped = html.escape(name, quote=True)
                item = f'<code>{escaped}</code>'
                target_group = group if name in rows else "vanilla"
                deps.append(f'<a href="#{target_group}-{escaped}">{item}</a>' if name in records[target_group] else item)
            unlock = ", ".join(row["unlocks"])
            source = html.escape(row["source"], quote=True)
            area = html.escape(str(row["data"].get("area", "")), quote=True)
            tier = html.escape(str(row["data"].get("tier", "")), quote=True)
            name = html.escape(row.get("title") or key)
            description = html.escape(row.get("description") or "")
            details = html.escape(json.dumps({**row["data"], "effects": row["effects"], "DLC": row["dlc_conditions"],
                                              "review": row.get("review")}, ensure_ascii=False))
            css = ' class="added"' if source == "beyond_terra" else ""
            gated = "yes" if row["dlc_conditions"] else "no"
            lines.append(f'<tr id="{group}-{identifier}" data-area="{area}" data-tier="{tier}"'
                         f' data-source="{source}" data-dlc="{gated}"{css}><td>{name}<br><code>{identifier}</code>'
                         f'<details><summary>Свойства</summary>{description}<p><code>{details}</code></p></details></td>'
                         f'<td>{area}</td><td>{tier}</td>'
                         f'<td>{", ".join(deps)}</td><td>{html.escape(unlock)}</td></tr>')
        lines.append('</table>')
    lines.append("""<script>
const filters = Object.fromEntries([...document.querySelectorAll('input,select')].map(e => [e.id, e]));
const rows = [...document.querySelectorAll('tr[data-area]')];
function applyFilters() {
  const query = filters.query.value.toLowerCase();
  for (const row of rows) {
    row.hidden = !row.textContent.toLowerCase().includes(query)
      || ['area','tier','source'].some(id => filters[id].value && row.dataset[id] !== filters[id].value)
      || (filters.dlc.checked && row.dataset.dlc !== 'yes');
  }
}
for (const input of Object.values(filters)) input.addEventListener('input', applyFilters);
filters.zoom.addEventListener('input', () => {
  document.querySelector('.graph svg').style.zoom = filters.zoom.value / 100;
});
window.addEventListener('hashchange', () => {
  const target = document.getElementById(location.hash.slice(1));
  if (target?.hidden) {
    for (const id of ['query','tier','area','source']) filters[id].value = '';
    filters.dlc.checked = false;
    applyFilters();
    target.scrollIntoView();
  }
});
</script>""")
    path.write_text("\n".join(lines) + "\n</html>\n", encoding="utf-8")


def branch_svg(records):
    abt = {key: value["prerequisite_ids"] for key, value in records.items() if key.startswith("abt_")}
    externals = set().union(*map(set, abt.values())) - abt.keys()
    columns = [sorted(externals)]
    assigned = set(externals)
    remaining = set(abt)
    while remaining:
        ready = sorted(key for key in remaining if set(abt[key]) <= assigned)
        if not ready:
            ready = sorted(remaining)
        columns.append(ready)
        assigned.update(ready)
        remaining.difference_update(ready)
    positions = {key: (15 + 315 * column, 15 + 60 * row)
                 for column, keys in enumerate(columns) for row, key in enumerate(keys)}
    width = max(x for x, _ in positions.values()) + 290
    height = max(y for _, y in positions.values()) + 52
    result = [f'<div class="graph"><svg width="{width}" height="{height}" role="img" '
              f'aria-label="Предпосылки новых исследований">',
              '<defs><marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" '
              'orient="auto"><path d="M0,0 L8,4 L0,8 Z" fill="#72889b"/></marker></defs>']
    for key, deps in abt.items():
        target_x, target_y = positions[key]
        for dep in deps:
            source_x, source_y = positions[dep]
            sx, sy, ty = source_x + 270, source_y + 17, target_y + 17
            result.append(f'<path d="M {sx} {sy} C {sx+28} {sy}, {target_x-28} {ty}, {target_x-2} {ty}" '
                          'fill="none" stroke="#72889b" marker-end="url(#arrow)"/>')
    for key, (x, y) in positions.items():
        escaped = html.escape(key, quote=True)
        css = "" if key in abt else ' class="external"'
        if key in records:
            result.append(f'<a href="#beyond_terra-{escaped}">')
        result.append(f'<rect{css} x="{x}" y="{y}" width="270" height="34" rx="4"/>'
                      f'<text x="{x+8}" y="{y+22}">{escaped}</text>')
        if key in records:
            result.append('</a>')
    return [*result, '</svg></div>']


def report(path, manifest, counts, review, checks, validation):
    lines = ["# Инвентаризация ABT", "",
             f"Игра {manifest['game']['version_display']}, Steam build {manifest['game']['steam_build']}.", "",
             "Категории показывают количество определений, включая повторные записи. Эффективные наборы технологий приведены в дереве.", "",
             "| Категория | Ваниль | Near Future | Crusade | Русификатор | ABT |",
             "|---|---:|---:|---:|---:|---:|"]
    for category in sorted(set().union(*(counts[src] for src in SOURCES))):
        values = " | ".join(str(counts[src].get(category, 0)) for src in SOURCES)
        lines.append(f"| {category} | {values} |")
    lines.extend(["", "## Статусы Crusade", ""])
    for status, total in sorted(Counter(row["status"] for row in review).items()):
        lines.append(f"- {status} — {total}")
    lines.extend(["", "## Зависимости технологий", ""])
    for profile, result in checks.items():
        lines.append(f"- {profile} — {len(result['missing_prerequisites'])} отсутствующих предпосылок, "
                     f"{len(result['cycles'])} циклов, {len(result['structurally_unreachable'])} структурно недостижимых, "
                     f"{len(result['zero_weight'])} с нулевым весом.")
    lines.extend(["", f"Статическая проверка ABT — {validation['status']}.", ""])
    lines.extend(f"- {issue}" for issue in validation["failures"])
    lines.extend(["", "Граф учитывает совпадение относительного пути файлов, replace_path и специальные объединяемые on_actions. Порядок одноимённых объектов моделируется по пути файла и очередности источников. Имена из параметров, областей видимости и переменных остаются неполностью разрешимыми. Отсутствие ребра и потенциальные совпадения требуют экспертной проверки.", ""])
    path.write_text("\n".join(lines), encoding="utf-8")


def main():
    args = arguments()
    manifest = discover(args.steam_root, args.game_dir, args.user_dir)
    args.manifest.parent.mkdir(parents=True, exist_ok=True)
    if args.metadata:
        write_json(args.manifest, manifest)
        return 0
    if any(not entry["root"] for entry in manifest["mods"].values()):
        raise ValueError("Missing installed Near Future, Crusade or Russian translation files")
    args.output.mkdir(parents=True, exist_ok=True)
    mod = ROOT / "mod"
    manifest["beyond_terra"] = {"root": str(mod), "descriptor": descriptor(mod / "descriptor.mod")}
    source_info = {"vanilla": manifest["game"], **manifest["mods"], "beyond_terra": manifest["beyond_terra"]}
    index = {}
    all_objects = []
    localisations, syntax, files, counts = {}, {}, {}, {}
    for src in SOURCES:
        folder = Path(source_info[src]["root"])
        paths = content_files(folder, src == "vanilla")
        print(f"Indexing {src}: {len(paths)} files", flush=True)
        index[src], localisations[src], syntax[src], files[src] = read_source(src, folder, paths)
        source_info[src]["content_hash"] = digest_tree(folder, paths) if not args.skip_hashes else None
        all_objects.extend(index[src])
        counts[src] = dict(sorted(Counter(obj.category for obj in index[src]).items()))
    manifest["hash_scope"] = {
        "vanilla_roots": sorted(CONTENT), "mods": "all non-hidden files",
        "algorithm": "SHA-256 of records '<file sha256>  <relative POSIX path>\\n' sorted by relative path",
    }
    legacy = Path(manifest["user"]["root"]) / "mod" / "abt_beyond_terra"
    has_legacy = ((legacy / "descriptor.mod").is_file() and
                  descriptor(legacy / "descriptor.mod")["version"] == "0.1.0")
    if has_legacy:
        legacy_defs, _, _, _ = read_source("legacy_abt", legacy, content_files(legacy))
    manifest["load_orders"] = {"A": ["vanilla"], "B": list(BASE),
                               "C": [*BASE, "legacy_abt"], "D": list(CANDIDATE),
                               "donor_analysis": ["vanilla", "crusade"]}
    write_json(args.manifest, manifest)

    integration = json.loads(decode(ROOT / "manifests" / "integration.json"))
    mapped = feature_map(integration)
    known = {
        "strategic_resources:originium": ("EQUIVALENT", "Тот же базовый ресурс, в Near Future используется originiums.", ["originiums"], "reuse"),
        "strategic_resources:originiumunit": ("CONFLICTING", "Отдельный переработанный ресурс и расходные цепочки Crusade отложены.", [], "defer"),
        "events:terra_fixed.32": ("OUTDATED", "Использует старый поп-скоуп, индивидуальные флаги населения и циклы пересчёта.", [], "defer"),
        "starbase_buildings:dust_filter": ("PARTIAL_OVERLAP", "Аналог небулярной добычи с оригиниумом. Ванильный nebula_refinery покрывает роль минералов и газа.", [], "defer"),
        "starbase_buildings:signal_tower": ("PARTIAL_OVERLAP", "Расходует оригиниум и повышает единство и удобства. Требуется проверка рентабельности и AI.", [], "defer"),
        "armies:terra_land_warship_cluster_army": ("PARTIAL_OVERLAP", "Наземный корабль уже существует в Near Future. Отличаются стоимость, характеристики и условия доступа.", ["land_warship_army", "galaxy_warship_army"], "reuse"),
    }
    symbols = defaultdict(set)
    definitions = defaultdict(list)
    for obj in all_objects:
        symbols[obj.name].add(obj.category)
        definitions[obj.key].append(obj)
    replace = {src: data.get("descriptor", {}).get("replace_path", []) for src, data in source_info.items()}
    profiles = {"vanilla": ("vanilla",), "near_future": BASE, "crusade": ("vanilla", "crusade"), "beyond_terra": CANDIDATE}
    views = {name: layers(all_objects, order, replace) for name, order in profiles.items()}
    doc = {obj.uid: obj for obj in all_objects}
    edges = []
    inbound = defaultdict(list)
    for obj in all_objects:
        for kind, name, via, line, dynamic in references(obj, symbols):
            resolved = [match.uid for match in definitions.get((kind, name), [])]
            edge = {"from": obj.uid, "category": kind, "id": name, "via": via, "line": line,
                    "dynamic": dynamic, "definitions": resolved,
                    "visible_in": [name_view for name_view, view in views.items() if (kind, name) in view]}
            edges.append(edge)
            inbound[(kind, name)].append(edge)
    reviews = []
    nf = defaultdict(list)
    seen = defaultdict(set)
    for obj in index["near_future"]:
        nf[obj.key].append(obj)
        if obj.entries:
            seen[obj.category].add(fingerprint(obj))
    for obj in index["crusade"]:
        status, reason, targets, action = compare(obj, nf, seen, known, mapped)
        reviews.append({**obj.summary(), "status": status, "reason": reason, "targets": targets,
                        "decision": action, "same_id_in_near_future": [match.uid for match in nf[obj.key]]})
    for key in mapped:
        kind, ident = key.split(":", 1)
        if not any(obj.source == "crusade" for obj in definitions[kind, ident]):
            raise ValueError(f"Unknown donor definition in integration.json: {key}")

    tech = {}
    review_by_tech = {row["id"]: row for row in reviews if row["category"] == "technology"}
    for name in ("vanilla", "near_future", "crusade", "beyond_terra"):
        tech[name] = {}
        for (category, ident), objs in views[name].items():
            obj = objs[-1]
            if category != "technology" or (name != "vanilla" and obj.source == "vanilla"):
                continue
            uses = [edge for edge in inbound[obj.key] if doc[edge["from"]].source in profiles[name]]
            title, desc = "", ""
            for language in ("l_russian", "l_english", "l_simp_chinese"):
                for src in reversed(profiles[name]):
                    titles = localisations[src].get((language, ident), [])
                    if titles:
                        title = titles[-1][2]
                        desc = localisations[src].get((language, ident + "_desc"), [(None, None, "")])[-1][2]
                        break
                if title:
                    break
            tech[name][ident] = {
                **obj.summary(), "data": tech_details(obj), "title": title, "description": desc,
                "review": review_by_tech.get(ident, {}).get("reason") if name == "crusade" else None,
                "prerequisite_ids": scalars(get(obj.entries, "prerequisites")),
                "unlocks": sorted({doc[edge["from"]].name for edge in uses
                                   if edge["via"] in {"prerequisites", "show_in_tech"}
                                   and doc[edge["from"]].category != "technology"}),
                "related_events": sorted({doc[edge["from"]].name for edge in uses
                                          if doc[edge["from"]].category == "events"}),
                "dlc_conditions": sorted({row["dlc"] for row in dlc_conditions(obj)}),
                "effects": [entry.key for entry in obj.entries if entry.key in {"modifier", "on_research_complete"}],
            }
    loc_roots = {src: Path(source_info[src]["root"]) for src in CANDIDATE if src != "vanilla"}
    locale = audit_localisation(loc_roots, [obj for src in loc_roots for obj in index[src]])
    history = compare_profiles(layers([*all_objects, *legacy_defs], (*BASE, "legacy_abt"), replace),
                               views["beyond_terra"]) if has_legacy else None
    preserved = compare_profiles(views["near_future"], views["beyond_terra"])
    dlc = {}
    for src in ("near_future", "crusade", "beyond_terra"):
        dlc[src] = [{**obj.summary(), "checks": conditions}
                    for obj in index[src] if (conditions := dlc_conditions(obj))]
    checks = {name: technology_checks(view, edges) for name, view in views.items()}
    validation = validate(index["beyond_terra"], views["beyond_terra"], views["near_future"],
                          localisations["beyond_terra"], syntax["beyond_terra"], edges,
                          manifest["beyond_terra"]["descriptor"], manifest["game"], integration)
    for key in ("missing_prerequisites", "cycles"):
        new_issues = [issue for issue in checks["beyond_terra"][key] if issue not in checks["near_future"][key]]
        if new_issues:
            validation["status"] = "FAIL"
            validation["failures"].append(f"New {key}: {new_issues}")
    if not all(all(languages.values()) for languages in locale["startup_static"].values()):
        validation["status"] = "FAIL"
        validation["failures"].append("Doctor startup localisation incomplete")
    if preserved["removed"]:
        validation["status"] = "FAIL"
        validation["failures"].append(f"Near Future profile definitions removed: {preserved['removed']}")
    duplicates = {src: [{"category": kind, "id": ident, "definitions": [o.uid for o in objs if o.source == src]}
                        for (kind, ident), objs in definitions.items()
                        if kind not in MERGE and sum(o.source == src for o in objs) > 1] for src in SOURCES}
    print("Writing inventories and graph", flush=True)
    write_json(args.output / "inventory.json.gz", {"objects": [obj.summary() for obj in all_objects],
               "counts": counts, "file_counts": files, "syntax": syntax, "duplicates": duplicates})
    write_json(args.output / "references.json.gz", edges)
    write_json(args.output / "crusade-review.json", reviews)
    write_json(args.output / "technologies.json", {"profiles": tech, "diagnostics": checks})
    write_json(args.output / "technology-comparison.json", review_technologies(tech, doc, reviews, integration))
    write_json(args.output / "localisation.json", locale)
    write_json(args.output / "dlc-review.json", dlc)
    write_json(args.output / "profile-comparison.json", {"legacy_vs_candidate": history, "base_vs_candidate": preserved})
    snapshot_near_future(source_info["near_future"], index["near_future"], localisations["near_future"],
                         index["beyond_terra"], args.output, args.compare_snapshot)
    write_json(args.output / "static-checks.json", validation)
    write_json(args.output / "summary.json", {
        "counts": counts, "source_files": {src: sum(files[src].values()) for src in SOURCES},
        "syntax_counts": {src: len(syntax[src]) for src in SOURCES}, "edges": len(edges),
        "tech_counts": {name: len(row) for name, row in tech.items()},
        "localisation_statuses": locale["statuses"],
        "direct_dlc_counts": {name: len(rows) for name, rows in dlc.items()},
        "crusade": dict(Counter(row["status"] for row in reviews)),
        "crusade_technologies": dict(Counter(row["status"] for row in reviews if row["category"] == "technology")),
        "mechanics": len(integration["features"]),
        "candidate_new_script_conflicts": sum(issue.startswith("Override") for issue in validation["failures"]),
    })
    report(args.output / "AUDIT.md", manifest, counts, reviews, checks, validation)
    tech_html(args.output / "tech-tree.html", {"vanilla": "Stellaris",
             "near_future": "Near Future до интеграции",
             "crusade": "Crusade", "beyond_terra": "Near Future с Beyond Terra"}, tech)
    print(json.dumps(validation, ensure_ascii=True), flush=True)
    return 0 if validation["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
