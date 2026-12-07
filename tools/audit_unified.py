"""Compare Vanilla, the pinned ABT 0.2.0 stack and a verified Unified release."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from audit import feature_map, write_json
from build import DEFAULT_DIST, PIN, hashes, pinned_inputs
from deploy import ROOT, UNIFIED_NAME
from environment import discover
from inventory import (MERGE, SCRIPT, content_files, layers, read_source,
                       references, technology_checks)
from localisation_audit import audit_localisation, effective, load_localisation, placeholders
from paradox import decode, walk
from qualification import compare_profiles, dlc_conditions
from unified import verify


def donor_disposition(review, integration):
    mapped = feature_map(integration)
    merged = {"LANCER2", "LANCER3", "the_highest_arbiter", "the_arbiter", "the_practitioners"}
    policy_categories = {"traditions", "tradition_categories", "ascension_perks"}
    alternate_start = {"country_types", "origins", "governments/civics", "graphical_culture", "name_lists",
                       "portrait_categories", "portrait_sets", "solar_system_initializers", "species_classes",
                       "species_names", "prescripted_countries"}
    assessed = {
        "building_originium_research_lab": ("UNFINISHED", "Два одинаковых ID, оба блочные заглушки без эффектов и профессий."),
        "nomadic_city_construction": ("DEFERRED", "Решение за сплавы и оригиниум устанавливает постоянный модификатор. ABT реализует инфраструктуру через сносимое здание. Модификаторы и фиксированная стоимость были бы дополнительным слоем баланса."),
        "terra_nomadic_city": ("DEFERRED", "Источником постоянного терраформирующего бонуса служит отложенное решение строительства города."),
        "terra_fixed.1": ("INCOMPATIBLE", "Общий глобальный terra_player перезаписывается для игроков, а флаги ИИ опираются на отдельный вид TERRASE."),
        "terra_fixed.2": ("INCOMPATIBLE", "Событие принудительно добавляет донорскую форму гражданской модели любой стране по исследованию. Доступ ABT использует исследование, флаг и выбор политики."),
        "terra_fixed.4": ("INCOMPATIBLE", "Снятие донорских модификаторов после уничтожения страны. Событие вызывается для ИИ, но требует is_ai = no."),
        "terra_fixed.6": ("INCOMPATIBLE", "Вызывает событие очистки .4 на странах ИИ с проваливающимся условием."),
        "terra_fixed.7": ("INCOMPATIBLE", "Принудительно удаляет гражданскую модель Crusade у стран другого вида. Эта стартовая схема отсутствует в Unified."),
        "terra_fixed.21": ("DEFERRED", "Исходник помечает постоянные катастрофы устаревшими. В Near Future используется собственное событие Катастроф."),
        "terra_fixed.22": ("DEFERRED", "Стадия выключенной в источнике раздачи постоянных модификаторов Катастроф."),
        "originiumunit_deficit": ("INCOMPATIBLE", "Штраф относится к исключённому отдельному ресурсу originiumunit."),
        "originium_deficit": ("EQUIVALENT", "Ресурс originiums использует свой deficit_modifier в Near Future."),
        "terra_fixed.3": ("DEFERRED", "Первый Катаклизм связан с альтернативным стартом Crusade и его модификаторами."),
        "terra_fixed.33": ("DEFERRED", "Вызов отключён в донорском on_actions. Удовлетворённость заражённых относится к отдельной системе Crusade."),
        "terra_originium_catastrophe": ("DEFERRED", "Постоянный модификатор другой модели Катастроф. Near Future использует собственные последствия."),
        "terra_terrible_catastrophe": ("DEFERRED", "Тяжёлая стадия отдельной донорской модели Катастроф."),
    }
    for row in review:
        kind, ident = row["category"], row["id"]
        prior = row["status"]
        mapping = mapped.get(f"{kind}:{ident}")
        reason = row["reason"]
        targets = row["targets"]
        if prior == "EQUIVALENT":
            status = "EQUIVALENT"
        elif mapping:
            status = "MERGED" if ident in merged else "INTEGRATED"
            reason, targets = mapping["method"], mapping["implemented"]
        elif ident in assessed:
            status, reason = assessed[ident]
            if ident == "originium_deficit":
                targets = ["originiums_deficit"]
        elif kind == "variables":
            status, reason = "DEFERRED", "Локальная константа отложенных аномалий, указов или альтернативного терранского старта."
        elif kind == "edicts" or (kind == "scripted_effects" and row["file"] in {
            "common/scripted_effects/terra_leader.txt", "common/scripted_effects/terra_start_of_game_effects.txt"
        }):
            status, reason = "DEFERRED", "Служебное определение отдельного старта, лидеров или указов Crusade. Действующие сценарии используют собственные эффекты."
        elif kind in policy_categories:
            status, reason = "DEFERRED", "Традиции и вознесение отложены по ТЗ."
        elif prior in {"OUTDATED", "CONFLICTING"}:
            status = "INCOMPATIBLE"
        elif prior == "UNFINISHED":
            status = "UNFINISHED"
        elif kind.startswith(("asset/", "localisation/")) or kind in {"gfx_symbols", "audio_symbols"}:
            status, reason = "DEFERRED", "Ресурс Crusade не нужен выбранным адаптациям. Используются установленные ресурсы Near Future или Stellaris и собственные строки ABT."
        elif kind == "component_templates" and ident.startswith("yikun_"):
            status, reason = "DEFERRED", "Большой слот уже занят адаптированной артиллерией. Jiuqi пересекается с линией Bajiu по среднему и большому слотам, но меняет дальность и множитель щитов. Нужен сравнительный прогон."
        elif kind == "component_templates" and "CROSSBOW" in ident:
            status, reason = "DEFERRED", "Кинетика малых и средних слотов пересекается с ванилью, большой — с ABT. Варианты отличаются стоимостью, дальностью и уроном; отдельной проверкой боя и автопроектирования не квалифицированы."
        elif kind == "events" and row["namespace"] == "terra_contact_regular_nongestalt":
            status, reason = "DEFERRED", "Сцена зависит от старых проектов, кораблей или глобальных целей полной донорской цепочки. Вход, исследование и последствия реализует ABT; возвращение дополнительных сцен требует связной адаптации."
        elif kind == "buildings" and ident.startswith(("building_terra_", "building_tr_orig", "building_prts_")):
            status, reason = "DEFERRED", "Ветви используют условия старой застройки, должности и экономику Crusade. Сравнение темпов и доступности вместе с рабочими местами 4.6 осталось открытым."
        elif kind in alternate_start or kind == "deposits":
            status, reason = "DEFERRED", "Объект относится к альтернативному терранскому старту или его планетам. Near Future использует собственные классы, стартовую систему и залежи. Нужна проверка конкретных эффектов при переносе вне этой цепочки."
        elif kind == "traits":
            status, reason = "DEFERRED", "Черты донора завязаны на его виды, систему инфекции или набор персонажей. Действующие черты и персонажи Near Future сохранены. Сопоставление индивидуальных бонусов остаётся открытым."
        elif kind in {"event_chains", "special_projects"} or ident.startswith("terra_infp_satisfaction_"):
            status, reason = "DEFERRED", "Часть связной донорской цепочки. Отдельная стадия или модификатор без вызывающего проекта, политики и состояния донора не имеет проверенного входа."
        elif prior == "PARTIAL_OVERLAP" or kind in {"component_sets", "pop_jobs", "on_actions"}:
            status = "DEFERRED"
        else:
            status = "UNRESOLVED"
        yield {**row, "task02_status": prior, "status": status, "reason": reason, "targets": targets}


def duplicates(view):
    return {(kind, ident) for (kind, ident), entries in view.items()
            if len(entries) > 1 and not kind.startswith(("asset/", "localisation/")) and kind not in MERGE}


def on_action_duplicates(view):
    duplicate = set()
    for (kind, ident), objects in view.items():
        if kind != "on_actions":
            continue
        calls = Counter(entry.value for obj in objects for parents, entry in walk(obj.entries)
                        if parents and parents[-1] == "events" and isinstance(entry.value, str))
        duplicate.update((ident, call) for call, count in calls.items() if count > 1)
    return duplicate


def event_scope_diagnostics(view):
    namespaces, targets = set(), defaultdict(set)
    for (kind, ident), objects in view.items():
        for obj in objects:
            if kind == "events" and obj.namespace and not ident.startswith(obj.namespace + "."):
                namespaces.add((obj.namespace, ident))
            for _, entry in walk(obj.entries):
                if entry.key == "save_global_event_target_as" and isinstance(entry.value, str):
                    targets[entry.value].add((kind, ident))
    return namespaces, {(target, tuple(sorted(writers))) for target, writers in targets.items() if len(writers) > 1}


def unresolved(view):
    symbols = defaultdict(set)
    objects = [obj for group in view.values() for obj in group]
    for category, name in view:
        symbols[name].add(category)
    edges = []
    missing, dynamic = set(), set()
    for obj in objects:
        for kind, name, via, line, late in references(obj, symbols):
            if kind in {"variables", "country_flags", "planet_flags", "global_flags"}:
                continue
            edge = (obj.category, obj.name, kind, name)
            if late:
                dynamic.add(edge)
            elif (kind, name) not in view:
                missing.add(edge)
            if kind == "technology" and not late:
                edges.append({"from": obj.uid, "category": kind, "id": name, "via": via,
                              "line": line, "dynamic": False})
    return missing, dynamic, technology_checks(view, edges)


def explicit_assets(roots, objects):
    fields = {"texturefile", "texture", "file", "mesh", "fontfiles", "effectfile",
              "animationmaskfile", "animationtexturefile"}
    missing = set()
    for obj in objects:
        if obj.category != "gfx_symbols":
            continue
        for _, entry in walk(obj.entries):
            value = entry.value
            if (not entry.key or entry.key.casefold() not in fields or not isinstance(value, str)
                    or not value.lower().startswith(("gfx/", "sound/")) or "$" in value):
                continue
            if not any((root / value).is_file() for root in roots):
                missing.add((obj.file, obj.name, value))
    return missing


def run(env, legacy, release, output, donor_review):
    receipt = verify(release)
    pin = json.loads(decode(PIN))
    source_inputs = pinned_inputs(env, pin, ("near_future", "crusade", "russian"))
    if any(receipt["inputs"]["mods"][key] != source_inputs["mods"][key]
           for key in receipt["inputs"]["mods"]):
        raise ValueError("Release and comparison input manifests differ")
    vanilla = Path(env["game"]["root"])
    near, russian = (Path(env["mods"][key]["root"]) for key in ("near_future", "russian"))
    roots = {"vanilla": vanilla, "near_future": near, "russian": russian, "legacy": legacy,
             "unified": release}
    indexed = {label: read_source(label, root, [path for path in content_files(root, label == "vanilla")
                                                if path.suffix.casefold() in SCRIPT])
               for label, root in roots.items()}
    all_objects = [obj for index in indexed.values() for obj in index[0]]
    order_b = ("near_future", "russian", "legacy")
    b = layers(all_objects, order_b, {})
    c = layers(all_objects, ("unified",), {})
    diff = compare_profiles(b, c)
    near_view = layers(all_objects, ("near_future",), {})
    preserved = compare_profiles(near_view, c)
    a = layers(all_objects, ("vanilla",), {})
    b_game = layers(all_objects, ("vanilla", *order_b), {})
    c_game = layers(all_objects, ("vanilla", "unified"), {})
    missing_b, _, prerequisites_b = unresolved(b_game)
    missing_c, dynamic_c, prerequisites_c = unresolved(c_game)
    new_missing = sorted(missing_c - missing_b)
    new_duplicates = sorted(duplicates(c_game) - duplicates(b_game))
    new_on_actions = sorted(on_action_duplicates(c_game) - on_action_duplicates(b_game))
    namespaces_b, targets_b = event_scope_diagnostics(b_game)
    namespaces_c, targets_c = event_scope_diagnostics(c_game)
    new_assets = sorted(explicit_assets((release, vanilla), indexed["unified"][0]) -
                        explicit_assets((near, russian, vanilla), indexed["near_future"][0] + indexed["russian"][0]))
    new_syntax = sorted(set(indexed["unified"][2]) - set(indexed["near_future"][2] + indexed["legacy"][2]))
    locale_roots = {"unified": release}
    locale = audit_localisation(locale_roots, indexed["unified"][0])
    old_loc, _ = load_localisation({key: roots[key] for key in order_b})
    new_loc, _ = load_localisation(locale_roots)
    removed_loc = sorted((lang, key) for (lang, key), rows in old_loc.items()
                         if effective(rows) and not effective(new_loc[lang, key]))
    own_locale_mismatches = sorted(key for (lang, key), rows in new_loc.items()
                                   if lang == "l_russian" and key.startswith("abt_")
                                   and (ru := effective(rows))
                                   and any((other := effective(new_loc[code, key]))
                                           and placeholders(ru["value"]) != placeholders(other["value"])
                                           for code in ("l_english", "l_simp_chinese")))
    base_files = hashes(near)
    patched_sources = {info.get("source", path) for path, info in receipt["patches"].items() if "copy" not in info}
    unexpected_files = sorted(file for file, value in base_files.items()
                              if file not in patched_sources | {"README.md", "descriptor.mod", "thumbnail.png"}
                              and receipt["files"].get(file) != value)
    added_dlc = sorted({(obj.category, obj.name, row["dlc"]) for obj in indexed["unified"][0]
                        for row in dlc_conditions(obj)} - {(obj.category, obj.name, row["dlc"])
                        for obj in indexed["near_future"][0] + indexed["legacy"][0] for row in dlc_conditions(obj)})
    prereqs = {kind: [row for row in prerequisites_c[kind] if row not in prerequisites_b[kind]]
               for kind in ("cycles", "missing_prerequisites")}
    translator_only = {("fonts", "font"), ("gfx_symbols", "ark_cg_16b")}
    vanilla_fallbacks = {key for key in {("economic_categories", "ships"),
                                         ("economic_categories", "planet_enforcers")} if key in a and key in c_game}
    unexpected_removed = sorted(key for key in diff["removed"] if tuple(key) not in translator_only | vanilla_fallbacks)
    problems = {"removed_definitions": unexpected_removed, "unreviewed_near_future_files": unexpected_files,
                "new_duplicate_ids": new_duplicates, "new_repeated_on_actions": new_on_actions,
                "new_namespace_mismatches": sorted(namespaces_c - namespaces_b),
                "new_shared_global_targets": sorted(targets_c - targets_b),
                "new_typed_unresolved": new_missing, "new_asset_references": new_assets,
                "new_parse_diagnostics": new_syntax, "new_dlc_conditions": added_dlc,
                "missing_startup_keys": [key for key, langs in locale["startup_static"].items() if not all(langs.values())],
                "locale_file_diagnostics": locale["file_diagnostics"], "new_abt_substitutions": own_locale_mismatches,
                **prereqs}
    raw_review = json.loads(decode(donor_review))
    integration = json.loads(decode(ROOT / "manifests" / "integration.json"))
    disposition = list(donor_disposition(raw_review, integration))
    report = {"status": "FAIL" if any(problems.values()) else "PASS", "problems": problems,
              "definitions_a": sum(not key[0].startswith(("asset/", "localisation/")) for key in a),
              "b_vs_c": diff, "near_future_vs_c": preserved,
              "near_future_identical_files": sum(receipt["files"].get(file) == hash_ for file, hash_ in base_files.items()),
              "localisation_c": locale["statuses"], "removed_localisation_b_vs_c": removed_loc,
              "inherited_diagnostics": {"typed_unresolved": sorted(missing_c & missing_b),
                                        "duplicate_ids": sorted(duplicates(c_game) & duplicates(b_game)),
                                        "on_actions": sorted(on_action_duplicates(c_game) & on_action_duplicates(b_game)),
                                        "technology": prerequisites_c},
              "dynamic_reference_count": len(dynamic_c), "patches": receipt["patches"],
              "crusade": dict(Counter(row["status"] for row in disposition)),
              "crusade_technologies": dict(Counter(row["status"] for row in disposition if row["category"] == "technology"))}
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "profile-comparison.json", report)
    write_json(output / "crusade-disposition.json", disposition)
    write_json(output / "localisation.json", locale)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--legacy-dir", type=Path, required=True)
    parser.add_argument("--steam-root", type=Path)
    parser.add_argument("--release", type=Path, default=DEFAULT_DIST / UNIFIED_NAME)
    parser.add_argument("--output", type=Path, default=ROOT / "reports/generated/unified")
    parser.add_argument("--donor-review", type=Path, default=ROOT / "reports/generated/crusade-review.json")
    args = parser.parse_args()
    report = run(discover(args.steam_root), args.legacy_dir, args.release, args.output, args.donor_review)
    print(json.dumps({"status": report["status"], "problems": report["problems"],
                      "localisation": report["localisation_c"], "crusade": report["crusade"]}))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
