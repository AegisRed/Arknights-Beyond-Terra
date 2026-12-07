"""Verify the development-source snapshot without Stellaris or Steam."""

import argparse
import json
import re
import shutil
import subprocess
from pathlib import Path, PurePosixPath

from deploy import ROOT, UNIFIED_TITLE, UNIFIED_VERSION, safe_path
from environment import descriptor
from inventory import content_files, read_source
from localisation_audit import LANGUAGES, effective, load_localisation, placeholders
from paradox import decode, get, parse, scalars


ROOT_FILES = {
    ".gitattributes", ".gitignore", "AGENTS.md", "README.md", "README.ru.md", "CHANGELOG.md",
    "CONTRIBUTING.md", "CREDITS.md", "SECURITY.md", "SOURCE_TERMS.md", "THIRD_PARTY_NOTICES.md",
    "requirements-ci.txt", ".github/workflows/ci.yml",
    "docs/unified-build.md", "docs/runtime.md", "docs/dlc.md", "docs/glossary.md",
    "docs/workshop/README.md", "docs/workshop/en.md", "docs/workshop/ru.md", "docs/workshop/thumbnail.png",
    "manifests/TASK01_INPUTS.json", "manifests/integration.json", "manifests/unified-patches.json",
    "manifests/distribution.json", "manifests/crusade-task04.json", "manifests/dlc-task04.json",
    "scripts/Install-ABT.ps1", "scripts/Restore-ABT.ps1", "scripts/Test-ABTRuntime.ps1",
    "scripts/Uninstall-ABT.ps1", "mod/descriptor.mod",
}
CODE_PATH = re.compile(
    r"(?:tools/[a-z_]+\.py|tests/test_[a-z_]+\.py|mod/(?:common/[a-z_]+|events)/abt_[a-z_]+\.txt"
    r"|mod/localisation/(?:english|russian|simp_chinese)/abt_(?:originium|crusade)_l_[a-z_]+\.yml)"
)
SECRET = re.compile(
    rb"(?:gh[pousr]_[A-Za-z0-9_]{25,}|github_pat_[A-Za-z0-9_]{30,}|sk-[A-Za-z0-9_-]{20,}|"
    rb"AKIA[A-Z0-9]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|https?://[^\s/:]+:[^\s/@]+@)"
)
PERSONAL = re.compile(rb"(?i)(?:[A-Z]:[\\/]+(?:users[\\/]|epcgm\b|steamlibrary\b)|/home/[a-z0-9_-]+/)")
SHA256 = re.compile(r"[a-f0-9]{64}")


def allowed(name):
    return name in ROOT_FILES or CODE_PATH.fullmatch(name) is not None


def tracked(root):
    rows = subprocess.check_output(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=root)
    return sorted(set(rows.decode("utf-8").strip("\0").split("\0")) - {""})


def check_files(root, names):
    total = 0
    for name in names:
        if not allowed(name):
            raise ValueError(f"Outside the public source allowlist: {name}")
        file = safe_path(root, name)
        size = file.stat().st_size
        if size > 1_000_000:
            raise ValueError(f"File exceeds source size limit: {name}")
        total += size
        data = file.read_bytes()
        if name == "docs/workshop/thumbnail.png":
            if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("Invalid Workshop cover")
        else:
            data.decode("utf-8-sig")
            if b"\0" in data or SECRET.search(data) or PERSONAL.search(data):
                raise ValueError(f"Forbidden binary data, credential or local path pattern: {name}")
    return total


def check_content(root):
    mod = root / "mod"
    path = mod / "descriptor.mod"
    desc = descriptor(path)
    settings, errors = parse(decode(path))
    if (errors or desc["name"] != UNIFIED_TITLE or desc["version"] != UNIFIED_VERSION
            or desc["dependencies"] or desc["replace_path"] or desc["remote_file_id"]
            or get(settings, "path") or get(settings, "archive")
            or not scalars(get(settings, "tags"))):
        raise ValueError("Invalid development descriptor")
    definitions, _, diagnostics, _ = read_source("abt", mod, content_files(mod))
    if diagnostics or not definitions:
        raise ValueError(f"Own parser diagnostics: {diagnostics}")
    for obj in definitions:
        if (obj.category in {"on_actions", "variables", "metadata", "special_projects"}
                or obj.category.startswith(("localisation/", "asset/"))):
            continue
        if not obj.name.startswith("abt_") or (
            obj.category == "events" and (not obj.namespace or not obj.name.startswith(obj.namespace + "."))
        ):
            raise ValueError(f"Unexpected ABT identifier or namespace: {obj.file}: {obj.name}")
    records, diagnostics = load_localisation({"abt": mod})
    if diagnostics:
        raise ValueError(f"Localisation diagnostics: {diagnostics}")
    keys = {key for lang, key in records if key.startswith("abt_")}
    if not keys:
        raise ValueError("ABT localisation is missing")
    for key in sorted(keys):
        rows = [effective(records[lang, key]) for lang in LANGUAGES]
        if not all(rows) or any(placeholders(row["value"]) != placeholders(rows[0]["value"]) for row in rows):
            raise ValueError(f"Missing language or dynamic token mismatch: {key}")
    pin = json.loads(decode(root / "manifests/TASK01_INPUTS.json"))
    if (desc["supported_version"] != pin["game"]["version"] or
            not SHA256.fullmatch(pin["game"]["exe_sha256"]) or
            not SHA256.fullmatch(pin["game"]["content_hash"]["sha256_tree"]) or
            set(pin["mods"]) != {"near_future", "crusade", "russian"}):
        raise ValueError("Invalid pinned Stellaris metadata")
    for item in pin["mods"].values():
        if (not item["workshop_id"].isdigit() or not item["steam_item"]["manifest"].isdigit()
                or not SHA256.fullmatch(item["descriptor"]["sha256"])
                or not SHA256.fullmatch(item["content_hash"]["sha256_tree"])):
            raise ValueError("Invalid pinned Workshop metadata")
    patches = json.loads(decode(root / "manifests/unified-patches.json"))
    for entry in patches:
        for field in ("path", "rename", "copy"):
            if field in entry:
                relative = PurePosixPath(entry[field])
                if relative.is_absolute() or ".." in relative.parts or "\\" in entry[field] or ":" in entry[field]:
                    raise ValueError(f"Invalid patch path: {entry[field]}")
        if not SHA256.fullmatch(entry["sha256"]) or not entry["reason"]:
            raise ValueError("Patch metadata is incomplete")
        for edit in entry.get("splices", []):
            if edit["offset"] < 0 or edit["length"] < 0 or not SHA256.fullmatch(edit["sha256"]):
                raise ValueError(f"Invalid patch splice: {entry['path']}")
    integration = json.loads(decode(root / "manifests/integration.json"))
    definitions_by_name = {obj.name for obj in definitions}
    for feature in integration["features"]:
        for name in feature["implemented"]:
            if name not in definitions_by_name:
                raise ValueError(f"Integration target missing: {name}")
    for manifest in (root / "manifests").glob("*.json"):
        json.loads(decode(manifest))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, help="Copy only public files into an existing clean checkout")
    args = parser.parse_args()
    names = tracked(ROOT)
    if args.export:
        names = [name for name in names if allowed(name)]
        if not ROOT_FILES <= set(names):
            raise ValueError(f"Missing expected public files: {sorted(ROOT_FILES - set(names))}")
        check_files(ROOT, names)
        target = args.export.resolve()
        if not target.is_dir():
            raise ValueError("Expected an existing export directory")
        for name in names:
            dest = safe_path(target, name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(safe_path(ROOT, name), dest)
        check_content(target)
    else:
        total = check_files(ROOT, names)
        check_content(ROOT)
        print(f"PASS: {len(names)} reviewed paths, {total} bytes, scripts, localisation and manifests")


if __name__ == "__main__":
    main()
