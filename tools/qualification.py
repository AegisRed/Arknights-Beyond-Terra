"""Generate local evidence for the 0.2.0 integration review."""

import re
from collections import Counter

from inventory import fingerprint
from paradox import canonical, get, walk


def dlc_conditions(obj):
    return [{"path": list(filter(None, parents)), "check": entry.key,
             "operator": entry.op, "dlc": entry.value, "line": entry.line}
            for parents, entry in walk(obj.entries)
            if entry.key in {"has_dlc", "host_has_dlc", "local_has_dlc", "has_entitlement"}
            and isinstance(entry.value, str)]


def compare_profiles(legacy, candidate):
    def effective(view):
        return {key: tuple(fingerprint(obj) for obj in entries)
                for key, entries in view.items()
                if not key[0].startswith(("localisation/", "asset/"))}
    old, new = effective(legacy), effective(candidate)
    return {
        "unchanged": dict(Counter(key[0] for key, value in old.items() if new.get(key) == value)),
        "added": [list(key) for key in sorted(new.keys() - old.keys())],
        "removed": [list(key) for key in sorted(old.keys() - new.keys())],
        "changed": [list(key) for key in sorted(new.keys() & old.keys()) if new[key] != old[key]],
    }


COMPARISONS = [
    (r"tech_terra_constructrue.*|tech_(moving_citystate_configuration|modular_urban_construction|expanded_residential_block)", "construction",
     "Инфраструктура поселений. ABT переносит мобильную логистику в здание; многоступенчатые районы и перемещаемые носители остаются открытыми."),
    (r"tech_terra_energy_upgrade_.*|tech_basic_orienergy_theory", "energy",
     "Энергетическая отдача и стоимость. В ABT уже есть одна теория для генераторов; четыре дополнительных ступени требуют проверки экономики."),
    (r"tech_terra_mineral.*|tech_originium_mineral_mining.*|tech_secondary_ore_reconcentration_process", "mining",
     "Добыча и переработка. Используется единый originiums и собственное производство; перенос параллельных ступеней требует расчёта отдачи."),
    (r"tech_terra_originium(unit)?_matter_.*|tech_originium_unit_compilation|tech_universal_originium_loop", "manufacturing",
     "Материалы и конверсия. Отдельный переработанный ресурс не вводится; для эффектов на выпуск нужны эквиваленты на общей экономике."),
    (r"tech_terra_(auto_food|food_upgrade_.*)|tech_energy_saving_agricultural_block", "food",
     "Еда и энергоэффективность. Самостоятельная роль возможна на пищевых колониях; общая ветка пока остаётся ванильной."),
    (r"tech_terra_research_.*", "research",
     "Научное производство. Вариант политики ABT увеличивает физику; масштабы донорских зданий требуют оценки раннего темпа исследования."),
    (r"tech_terra_(foundry.*|rare_resource)|tech_(automation_industrial_block|technical_materials_science)", "industry",
     "Промышленность и редкие ресурсы. Один орбитальный завод ABT уже закрывает часть роли; заводские уровни и рабочие места требуют отдельной настройки."),
    (r"tech_terra_(admin|fortress)|tech_centralized_entertainment_block|tech_(joint_certification_motion|rutland_system_of_legal_rights)", "society",
     "Политика, управление и устойчивость. ABT регулирует обращение с оригиниумом; перенос связанных государственных условий требует сценариев."),
    (r"tech_.*(coil_driver|rail_accelarated|gauss_weapon|armory|traditional_weapon|spell_engineering|beam_conduction|high_power_spell|adaptive_material)", "weapons",
     "Боевая роль и слот. ABT добавляет импульсное орудие, решётку и корпус; остальные уровни требуют сравнения урона, стоимости и автопроектирования."),
    (r"tech_active_originium_inerting_position", "medicine",
     "Медицинская ветка ABT использует состояние колонии, предотвращение и карантин; поп-скрипты Crusade не переносятся."),
    (r"tech_terra_sb_track_the_elevator", "infrastructure",
     "Орбитальный лифт ABT использует условие владения колонией и штатные модификаторы строительства."),
]


def review_technologies(technology, definitions, reviews, integration):
    near, donor = technology["near_future"], technology["crusade"]
    integrated = {target: feature["implemented"] for feature in integration["features"]
                  for target in feature["donor"]}
    result = []
    for row in reviews:
        if row["category"] != "technology":
            continue
        ident = row["id"]
        details = donor[ident]
        source = definitions[details["uid"]]
        category = get(source.entries, "category", [])
        categories = {entry.value for entry in category if isinstance(entry.value, str)}
        _, reason = next(((family, reason) for pattern, family, reason in COMPARISONS
                          if re.fullmatch(pattern, ident)), (None, row["reason"]))
        def distance(pair):
            name, other = pair
            fields = other["data"]
            return (name != ident,
                    details["data"].get("area") != fields.get("area"),
                    not bool(categories & {entry[2] for entry in fields.get("category", [])
                                           if isinstance(entry[2], str)}),
                    details["data"].get("tier") != fields.get("tier"),
                    -len(set(details["prerequisite_ids"]) & set(other["prerequisite_ids"])), name)
        neighbors = dict(sorted(near.items(), key=distance)[:3])
        result.append({
            "id": ident, "task01_class": row["status"],
            "implementation": integrated.get(f"technology:{ident}", []),
            "review": reason, "source": details,
            "compare_fields": canonical(source.entries),
            "dlc_checks": dlc_conditions(source),
            "structural_candidates": {
                name: {**other, "compare_fields": canonical(definitions[other["uid"]].entries)}
                for name, other in neighbors.items()
            },
        })
    return result
