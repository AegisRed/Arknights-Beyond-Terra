"""Build and deploy private standalone ABT releases."""

import argparse
import json
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing
from hashlib import sha256 as sha256_bytes
from pathlib import Path
from uuid import uuid4

from build import DEFAULT_DIST, PIN, RECEIPT, hashes, patch_workshop, pinned_inputs, plan
from deploy import (LEGACY_UNIFIED_TITLE, ROOT, STANDALONE_NAME, UNIFIED_NAME, UNIFIED_TITLE,
                    UNIFIED_VERSION, archive, installed_pair, locked, replace, safe_path,
                    write_descriptor)
from environment import descriptor, discover, documents, sha256
from localisation_audit import START, audit_localisation
from paradox import decode, get, parse, scalars


BASELINE = "abt_unified_baseline"
SOURCE_PATCHES = ROOT / "manifests" / "unified-patches.json"
OWN = ROOT / "mod"
PLAYSET = "ABT — 0.3.1 Beta"
PRIVATE_LOCALE = (
    "localisation/russian/abt_near_future_l_russian.yml",
    "localisation/russian/replace/abt_ark_updates_l_russian.yml",
    *(f"localisation/{language}/replace/abt_{part}_l_{language}.yml"
      for language in ("english", "russian", "simp_chinese") for part in ("ark_checks", "unified_fixes")),
)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def verify(folder):
    receipt = json.loads(decode(folder / RECEIPT))
    info = descriptor(folder / "descriptor.mod")
    settings, errors = parse(decode(folder / "descriptor.mod"))
    titles = {"0.3.0": LEGACY_UNIFIED_TITLE, UNIFIED_VERSION: UNIFIED_TITLE}
    if (receipt["mode"] not in {"unified-baseline", "unified"}
            or info["version"] not in titles or info["name"] != titles[info["version"]]
            or info["supported_version"] != receipt["inputs"]["game"]["version"]
            or info["dependencies"] or info["replace_path"] or info["remote_file_id"]
            or errors or get(settings, "path") or get(settings, "archive")
            or info["sha256"] != receipt["files"].get("descriptor.mod")
            or [path.relative_to(folder).as_posix() for path in folder.rglob("*.mod")] != ["descriptor.mod"]):
        raise ValueError(f"Invalid Unified descriptor in {folder}")
    actual = hashes(folder)
    if actual != receipt["files"]:
        delta = sorted(path for path in actual.keys() | receipt["files"].keys()
                       if actual.get(path) != receipt["files"].get(path))
        raise ValueError(f"Unified integrity failure: {delta[:12]}")
    return receipt


def apply_source_patches(stage):
    patches = patch_workshop(stage)
    manifest = json.loads(decode(SOURCE_PATCHES)) if SOURCE_PATCHES.is_file() else []
    for edit in manifest:
        path = safe_path(stage, edit["path"])
        before = sha256(path)
        if before != edit["sha256"]:
            raise ValueError(f"Expected a reviewed input for {edit['path']}")
        if "rename" in edit or "copy" in edit:
            action = "rename" if "rename" in edit else "copy"
            dest = safe_path(stage, edit[action])
            if dest.exists():
                raise ValueError(f"Source patch would overwrite {dest}")
            if action == "rename":
                path.rename(dest)
            else:
                shutil.copyfile(path, dest)
            patches[edit[action]] = {"source": edit["path"], "before": before, action: edit[action],
                                     "after": sha256(dest)}
            continue
        data = path.read_bytes()
        if "truncate_at" in edit:
            data = data[:edit["truncate_at"]]
        for operation in edit.get("splices", []):
            begin = operation["offset"]
            end = begin + operation["length"]
            if not 0 <= begin <= end <= len(data):
                raise ValueError(f"Source patch beyond file boundary: {edit['path']}")
            if sha256_bytes(data[begin:end]).hexdigest() != operation["sha256"]:
                raise ValueError(f"Unexpected source patch input: {edit['path']}")
            data = data[:begin] + operation["text"].encode("utf-8") + data[end:]
        path.write_bytes(data)
        patches[edit["path"]] = {"before": before, "after": sha256(path)}
    return patches


def build(env, own, dist, pin, baseline=False):
    # Crusade is pinned for provenance and review. All adapted scripts live in mod/.
    roles = ("near_future",) if baseline else ("near_future", "crusade")
    inputs = pinned_inputs(env, pin, roles)
    files, _, overlays = plan(env, own, True, ("near_future",))
    own_hashes = hashes(own)
    metadata = {"mode": "unified-baseline" if baseline else "unified", "inputs": inputs,
                "own": own_hashes, "dependencies": [], "file_overlays": overlays}
    target = safe_path(dist, BASELINE if baseline else UNIFIED_NAME)
    dist.mkdir(parents=True, exist_ok=True)
    with locked(dist), tempfile.TemporaryDirectory(prefix=".abt-unified-", dir=dist) as temporary:
        stage = Path(temporary) / target.name
        stage.mkdir()
        for relative, _role, source in files:
            dest = stage / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)
        metadata["patches"] = {} if baseline else apply_source_patches(stage)
        title, version = (LEGACY_UNIFIED_TITLE, "0.3.0") if baseline else (UNIFIED_TITLE, UNIFIED_VERSION)
        desc = (f'name="{title}"\nversion="{version}"\n'
                f'supported_version="{inputs["game"]["version"]}"\n'
                'tags={ "Gameplay" "Events" "Technologies" }\n')
        (stage / "descriptor.mod").write_text(desc, encoding="utf-8")
        metadata["files"] = hashes(stage)
        if pinned_inputs(env, pin, roles) != inputs or hashes(own) != own_hashes:
            raise ValueError("An input changed during staging")
        write_json(stage / RECEIPT, metadata)
        verify(stage)
        previous = Path(temporary) / "previous"
        if target.exists():
            verify(target)
            target.rename(previous)
        try:
            stage.rename(target)
        except OSError:
            if previous.exists():
                previous.rename(target)
            raise
    return target, metadata


def prepare_profiles(env, output, release, legacy):
    if verify(release)["mode"] != "unified" or descriptor(release / "descriptor.mod")["version"] != UNIFIED_VERSION:
        raise ValueError("Profile C requires Unified")
    if descriptor(legacy / "descriptor.mod")["version"] != "0.2.0":
        raise ValueError("Profile B requires ABT 0.2.0")
    folders = {"A-vanilla": [], "B-020": [
        (f"ugc_{env['mods'][role]['workshop_id']}.mod", Path(env["mods"][role]["root"]))
        for role in ("near_future", "russian")], "C-unified": [(UNIFIED_NAME + ".mod", release)]}
    folders["B-020"].append((STANDALONE_NAME + ".mod", legacy))
    disabled = [Path(row["path"]).name for row in env["dlc"]["installed_descriptors"]]
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise ValueError(f"Isolated profiles already exist: {output}")
    with tempfile.TemporaryDirectory(prefix=".abt-profiles-", dir=output.parent) as temp:
        stage = Path(temp) / "profiles"
        for name, entries in folders.items():
            mods = stage / name / "mod"
            mods.mkdir(parents=True)
            for file, folder in entries:
                write_descriptor(folder, mods / file)
            write_json(mods.parent / "dlc_load.json", {"enabled_mods": [f"mod/{file}" for file, _ in entries],
                                                       "disabled_dlcs": disabled})
            (mods.parent / "settings.txt").write_text('language="l_russian"\n', encoding="utf-8")
        stage.rename(output)


def create_playset(user):
    """Insert a separate inactive local playset in the observed PDX schema."""
    folder, file, has_folder, has_file = installed_pair(user, UNIFIED_NAME)
    if not (has_folder and has_file):
        raise ValueError("Install Unified before registering its playset")
    receipt = verify(folder)
    if receipt["mode"] != "unified" or descriptor(folder / "descriptor.mod")["version"] != UNIFIED_VERSION:
        raise ValueError("A baseline cannot be registered as the Unified playset")
    path = safe_path(user, "launcher-v2.sqlite")
    registry = f"mod/{file.name}"
    now = int(time.time() * 1000)
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=5)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("BEGIN IMMEDIATE")
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("Launcher database failed integrity check")
        existing = db.execute("SELECT id FROM playsets WHERE name=? AND NOT isRemoved", (PLAYSET,)).fetchall()
        if existing:
            entries = db.execute("SELECT m.gameRegistryId, pm.enabled FROM playsets_mods pm "
                                 "JOIN mods m ON pm.modId=m.id WHERE pm.playsetId=?", existing[0]).fetchall()
            if len(existing) == 1 and entries == [(registry, 1)]:
                return
            raise ValueError(f"Existing playset {PLAYSET!r} has a different configuration")
        matches = db.execute("SELECT id, dirPath, source, steamId FROM mods WHERE gameRegistryId=?",
                             (registry,)).fetchall()
        if matches:
            mod_id, local_path, source, steam_id = matches[0]
            if len(matches) != 1 or source != "local" or steam_id or not local_path or Path(local_path) != folder:
                raise ValueError("Launcher already has a conflicting Unified registration")
        else:
            mod_id = str(uuid4())
            tags = scalars(get(parse(decode(file))[0], "tags"))
            size = sum((folder / name).stat().st_size for name in receipt["files"])
            db.execute("INSERT INTO mods (id, gameRegistryId, displayName, version, tags, requiredVersion, "
                       "dirPath, status, source, createdDate, size) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (mod_id, registry, UNIFIED_TITLE, UNIFIED_VERSION, json.dumps(tags),
                        receipt["inputs"]["game"]["version"], str(folder), "ready_to_play", "local", now // 1000, size))
        playset_id = str(uuid4())
        db.execute("INSERT INTO playsets (id, name, isActive, loadOrder, createdOn, updatedOn, syncState) "
                   "VALUES (?,?,?,?,?,?,?)", (playset_id, PLAYSET, 0, "custom", now, now, "NOT_ELIGIBLE"))
        db.execute("INSERT INTO playsets_mods (playsetId, modId, enabled, position) VALUES (?,?,1,0)",
                   (playset_id, mod_id))


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("baseline", "build", "verify", "install", "uninstall", "restore",
                                           "prepare-tests", "playset"))
    for name in ("steam-root", "game-dir", "user-dir", "dist", "output", "legacy-dir"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--backup")
    parser.add_argument("--dry-run", action="store_true", help="Preview an install, uninstall or restore")
    args = parser.parse_args(argv)
    if args.dry_run and args.action not in {"install", "uninstall", "restore"}:
        parser.error("--dry-run applies to install, uninstall and restore")
    user = (args.user_dir or documents() / "Paradox Interactive" / "Stellaris").resolve()
    dist = (args.dist or DEFAULT_DIST).resolve()
    target = safe_path(dist, UNIFIED_NAME)
    if args.action in {"baseline", "build", "prepare-tests"}:
        env = discover(args.steam_root, args.game_dir, user)
    if args.action in {"baseline", "build"}:
        pin = json.loads(decode(PIN))
        own = args.legacy_dir if args.action == "baseline" else OWN
        if own is None or (args.action == "baseline" and descriptor(own / "descriptor.mod")["version"] != "0.2.0"):
            parser.error("baseline requires --legacy-dir pointing to the verified ABT 0.2.0 copy")
        if args.action == "build":
            locale = audit_localisation({"beyond_terra": own}, [])
            if (not all(locale["startup_static"][key]["l_russian"] for key in START)
                    or not all((own / path).is_file() for path in PRIVATE_LOCALE)):
                parser.error("Full Unified requires the private Near Future localisation overlay. See docs/unified-build.md.")
        path, receipt = build(env, own, dist, pin, args.action == "baseline")
        print(f"{path} ({len(receipt['files'])} files)")
        return
    if args.action == "verify":
        print(f"PASS: {target} ({len(verify(target)['files'])} files)")
        return
    if args.action == "prepare-tests":
        if not args.output or not args.legacy_dir:
            parser.error("prepare-tests requires --output and --legacy-dir")
        prepare_profiles(env, args.output.resolve(), target, args.legacy_dir.resolve())
        print(args.output.resolve())
        return
    if args.action == "playset":
        try:
            with locked(user):
                create_playset(user)
        except sqlite3.Error as error:
            raise ValueError(f"Could not register the isolated playset: {error}") from error
        print(PLAYSET)
        return
    if args.action == "restore":
        if not args.backup or Path(args.backup).name != args.backup or args.backup in {".", ".."}:
            parser.error("--backup must name an abt_backups directory")
        target = safe_path(user, f"abt_backups/{args.backup}/{UNIFIED_NAME}")
    if args.action != "uninstall":
        if verify(target)["mode"] != "unified" or descriptor(target / "descriptor.mod")["version"] != UNIFIED_VERSION:
            raise ValueError("Only the current Unified release can be installed")
    if args.dry_run:
        print(f"Would {args.action}: {installed_pair(user, UNIFIED_NAME)[0]}")
        return
    user.mkdir(parents=True, exist_ok=True)
    with locked(user):
        pair = installed_pair(user, UNIFIED_NAME)
        backup = archive(user, pair) if args.action == "uninstall" else replace(user, pair, target, verify)
        if args.action != "uninstall":
            verify(pair[0])
            installed_pair(user, UNIFIED_NAME)
    print(f"{args.action}: {pair[0]}")
    if backup:
        print(f"Archived: {backup}")
