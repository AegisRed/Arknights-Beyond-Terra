"""Audit effective localisations in the Workshop/ABT load order."""

import re
from collections import Counter, defaultdict
from pathlib import Path

from inventory import LOC_HEADER, LOC_KEY
from paradox import get, walk


LANGUAGES = ("l_russian", "l_english", "l_simp_chinese")
TOKEN = re.compile(r"\$[^$\n]+\$|\[[^\]\n]+\]|£[\w|:@./+-]+£|§.|\\[nrt]", re.ASCII)
START = {"ark_mod_check.2." + suffix for suffix in ("name", "desc", "a", "b")}
START.update({"ARK_N_Doctor_N", "NAME_Doctor"})
INTENTIONAL = {
    "ARKOCEAN_GUI_INFORMATION5": ("", "Резервная строка панели Морерождённых"),
    "ARKOCEAN_GUI_INFORMATION6": ("", "Резервная строка панели Морерождённых"),
    "civic_tooltip_heavy_taxation_effects": ("", "Намеренно пустая подсказка исходного института"),
    "ark_deathline_5_tooltip": ("§LA R K N I G H T S.§!", "Стилизованный логотип"),
}


def load_localisation(roots):
    diagnostics = []
    records = defaultdict(list)
    paths = {}
    for rank, (source, root) in enumerate(roots.items()):
        for directory in ("localisation", "localisation_synced"):
            for path in (root / directory).rglob("*.yml"):
                relative = path.relative_to(root)
                paths[relative.as_posix().casefold()] = rank, source, relative, path
    for rank, source, relative, path in sorted(
        paths.values(), key=lambda row: ("replace" in row[2].parts, row[0], row[2].as_posix().casefold())
    ):
        data = path.read_bytes()
        has_bom = data.startswith(b"\xef\xbb\xbf")
        try:
            lines = data.decode("utf-8-sig").splitlines()
        except UnicodeDecodeError:
            diagnostics.append({"source": source, "file": relative.as_posix(), "issue": "invalid UTF-8"})
            continue
        current = None
        for number, line in enumerate(lines, 1):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            header = LOC_HEADER.match(line)
            if header:
                current = header[1]
                continue
            match = LOC_KEY.match(line)
            if not match or not current:
                diagnostics.append({"source": source, "file": relative.as_posix(), "line": number,
                                    "issue": "invalid localisation row"})
                continue
            valid = has_bom and path.name.endswith(f"_{current}.yml")
            records[current, match[1]].append({
                "source": source, "file": relative.as_posix(), "line": number,
                "value": match[2], "valid": valid, "replace": "replace" in relative.parts,
            })
        if not has_bom or not current or not path.name.endswith(f"_{current}.yml"):
            diagnostics.append({"source": source, "file": relative.as_posix(),
                                "issue": "missing BOM, language header or matching filename suffix"})
    return records, diagnostics


def effective(rows):
    return next((row for row in reversed(rows) if row["valid"]), None)


def placeholders(text):
    return Counter(token for token in TOKEN.findall(text) if not token.startswith(("§", "\\")))


def audit_localisation(roots, definitions):
    records, diagnostics = load_localisation(roots)
    keys = {key for lang, key in records if lang in LANGUAGES}
    references = set()
    dynamic = set()
    for obj in definitions:
        if obj.category.startswith(("asset/", "localisation/")):
            continue
        for suffix in ("", "_desc", "_DESC", "_name", "_effect"):
            if obj.name + suffix in keys:
                references.add(obj.name + suffix)
        for _, entry in walk(obj.entries):
            if not isinstance(entry.value, str):
                continue
            if entry.value in keys:
                references.add(entry.value)
            if entry.key in {"title", "desc", "text", "custom_tooltip", "name"} and re.search(r"\[|\$", entry.value):
                dynamic.add((obj.file, entry.line, entry.value))
    for rows in records.values():
        row = effective(rows)
        if row:
            references.update(item[1:-1] for item in TOKEN.findall(row["value"]) if item.startswith("$"))
    inventory = {}
    for key in sorted(keys):
        language_rows = {lang: records[lang, key] for lang in LANGUAGES}
        ru, en, zh = (effective(language_rows[lang]) for lang in LANGUAGES)
        issues = []
        if ru:
            value = ru["value"]
            equivalent = zh or en
            conflict = {x["value"] for x in language_rows["l_russian"] if x["valid"]
                        and x["source"] == ru["source"] and x["replace"] == ru["replace"]}
            if len(conflict) > 1:
                issues.append("CONFLICTING")
            if (not value.strip() or value == key or
                (re.search(r"[\u3400-\u9fff]", value) and zh and zh["value"] == value) or
                (en and en["value"] == value and len(value.split()) >= 3 and re.search(r"[A-Za-z]", value))):
                issues.append("UNTRANSLATED")
            if equivalent and placeholders(equivalent["value"]).keys() - placeholders(value).keys():
                issues.append("OUTDATED")
            status = issues[0] if issues else "TRANSLATED"
        else:
            status = "INVALID" if language_rows["l_russian"] else "MISSING"
        exception = INTENTIONAL.get(key)
        if (exception and issues == ["UNTRANSLATED"] and ru and en and zh
                and all(row["value"] == exception[0] for row in (ru, en, zh))):
            status, issues = "INTENTIONAL", []
        inventory[key] = {"status": status, "issues": issues, "statically_referenced": key in references,
                          "english_present": bool(en), "chinese_present": bool(zh),
                          "definitions": {lang: [{k: v for k, v in row.items() if k != "value"} for row in rows]
                                          for lang, rows in language_rows.items() if rows}}
        if status == "INTENTIONAL":
            inventory[key]["reason"] = exception[1]
    start = {key: {lang: effective(records[lang, key]) is not None for lang in LANGUAGES}
             for key in sorted(START)}
    return {"statuses": dict(Counter(row["status"] for row in inventory.values())),
            "keys": inventory, "file_diagnostics": diagnostics, "startup_static": start,
            "dynamic_references": [{"status": "DYNAMIC_UNRESOLVED", "file": path, "line": line, "value": value}
                                   for path, line, value in sorted(dynamic)]}
