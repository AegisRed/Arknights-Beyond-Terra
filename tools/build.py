"""Build and deploy the private local ABT releases."""

import argparse
import json
import shutil
import tempfile
from hashlib import sha256 as sha256_bytes
from pathlib import Path

from deploy import (MARKER, NAME, ROOT, STANDALONE_NAME, archive, installed_pair,
                    locked, replace, safe_path, write_descriptor)
from environment import descriptor, discover, documents, sha256
from inventory import files_in, read_source
from localisation_audit import START, audit_localisation
from paradox import decode, get, parse


DEFAULT_DIST = ROOT / "dist"
RECEIPT = ".abt-build.json"
PIN = ROOT / "manifests" / "TASK01_INPUTS.json"
ROLES = ("near_future", "russian")
DESCRIPTOR = """name="Arknights: Beyond Terra 0.2.0"
version="0.2.0"
supported_version="v4.6.1"
tags={ "Gameplay" "Events" "Technologies" }
"""

GROWING = "common/buildings/ark_buildings.txt"
STARTUP = "events/ARK_check.txt"
TRANSLATED_UI = {
    "gfx/interface/gui/ocean_settings/arkocean_setting_bg.dds",
    "gfx/interface/gui/ocean_settings/arkocean_setting_info.dds",
    "interface/arkocean_settings.gui",
}


def patch_workshop(stage, write=True):
    """Apply narrowly scoped corrections to the pinned Near Future files."""
    changed = {}
    path = stage / GROWING
    data = path.read_bytes()
    before = sha256(path)
    for level in range(1, 4):
        begin = data.index(f"building_originiums_growing_plant_{level} = {{".encode())
        end = data.index(f"building_originiums_growing_plant_{level + 1} = {{".encode(), begin)
        old = f'"building_originiums_mining_plant_{level + 1}"'.encode()
        new = f'"building_originiums_growing_plant_{level + 1}"'.encode()
        text = data[begin:end]
        if text.count(old) != 1:
            raise ValueError(f"Unreviewed growing upgrade at tier {level}")
        data = data[:begin] + text.replace(old, new) + data[end:]
    if write:
        path.write_bytes(data)
    changed[GROWING] = {"before": before, "after": sha256_bytes(data).hexdigest()}

    path = stage / STARTUP
    data = path.read_bytes()
    before = sha256(path)
    old = (
        b"\t\tevent_target:ark_ruler_doctor = {\n"
        b"\t\t\tchange_leader_portrait = ARK_N_Doctor_N\n"
        b"\t\t\tset_name = NAME_Doctor\n"
        b"\t\t}"
    )
    new = (
        b"\t\tcustom_tooltip = abt_ark_doctor_portrait_tooltip\n"
        b"\t\thidden_effect = {\n"
        b"\t\t\truler = {\n"
        b"\t\t\t\tchange_leader_portrait = ARK_N_Doctor_N\n"
        b"\t\t\t\tset_name = NAME_Doctor\n"
        b"\t\t\t}\n"
        b"\t\t}"
    )
    if b"\r\n" in data:
        old, new = old.replace(b"\n", b"\r\n"), new.replace(b"\n", b"\r\n")
    if data.count(old) != 1:
        raise ValueError("Unreviewed Doctor portrait effects")
    data = data.replace(old, new)
    if write:
        path.write_bytes(data)
    changed[STARTUP] = {"before": before, "after": sha256_bytes(data).hexdigest()}
    return changed


def hashes(root):
    records = {}
    for path in sorted(files_in(root), key=lambda path: path.relative_to(root).as_posix()):
        relative = path.relative_to(root).as_posix()
        safe_path(root, relative)
        records[relative] = sha256(path)
    return records


def pinned_inputs(env, pin, roles=ROLES):
    game = env["game"]
    result = {"game": {key: game[key] for key in ("version", "steam_build", "exe_sha256")},
              "mods": {}}
    for key, actual in result["game"].items():
        if actual != pin["game"][key]:
            raise ValueError(f"Stellaris {key}: {actual!r}; expected {pin['game'][key]!r}")
    for role in roles:
        source = env["mods"][role]
        expected = pin["mods"][role]
        if not source["root"]:
            raise ValueError(f"Missing Workshop input: {role}")
        details = source["descriptor"]
        manifest = source.get("steam_item", {}).get("manifest")
        if (details["sha256"] != expected["descriptor"]["sha256"] or
                manifest != expected["steam_item"]["manifest"] or
                source["workshop_id"] != expected["workshop_id"]):
            raise ValueError(f"Workshop metadata differs from the reviewed snapshot: {role}")
        files = hashes(Path(source["root"]))
        digest = sha256_bytes("".join(f"{value}  {name}\n" for name, value in files.items()).encode()).hexdigest()
        if digest != expected["content_hash"]["sha256_tree"]:
            raise ValueError(f"Workshop file contents differ from the reviewed snapshot: {role}")
        result["mods"][role] = {"version": details["version"], "id": source["workshop_id"],
                                "steam_manifest": manifest, "tree_sha256": digest}
    return result


def plan(env, own, bundle, roles=ROLES):
    layers = []
    for role in roles:
        source = env["mods"][role]
        details = source["descriptor"]
        if details["dependencies"] or details["replace_path"]:
            raise ValueError(f"Review new dependency or replace_path in {role}")
        if bundle:
            layers.append((role, Path(source["root"])))
    layers.append(("beyond_terra", own))
    result = {}
    collisions = {}
    for role, base in layers:
        for path in files_in(base):
            relative = path.relative_to(base).as_posix()
            if relative in {"descriptor.mod", "README.md", "thumbnail.png"}:
                continue
            safe_path(base, relative)
            folded = relative.casefold()
            if folded in result:
                old_relative, old_role, previous = result[folded]
                approved = relative in TRANSLATED_UI and (old_role, role) == ("near_future", "russian")
                if relative != old_relative or (not approved and sha256(path) != sha256(previous)):
                    raise ValueError(f"Unexpected overlapping file: {role}:{relative} and {old_role}:{old_relative}")
                collisions[relative] = [old_role, role]
            result[folded] = relative, role, path
    deps = [] if bundle else [env["mods"][role]["descriptor"]["name"] for role in roles]
    return sorted(result.values()), deps, collisions


def verify(folder):
    if not (folder / RECEIPT).is_file():
        raise ValueError(f"Build receipt missing: {folder}")
    data = json.loads(decode(folder / RECEIPT))
    details = descriptor(folder / "descriptor.mod")
    if (details["name"] != "Arknights: Beyond Terra 0.2.0" or details["version"] != "0.2.0"
            or details["supported_version"] != data["inputs"]["game"]["version"]
            or details["dependencies"] != data["dependencies"] or details["replace_path"]
            or details["remote_file_id"] or data["mode"] not in {"standalone", "dependencies"}
            or bool(details["dependencies"]) != (data["mode"] == "dependencies")):
        raise ValueError(f"Unexpected build descriptor: {folder}")
    actual = hashes(folder)
    if actual != data["files"]:
        changed = sorted(name for name in actual.keys() | data["files"].keys()
                         if actual.get(name) != data["files"].get(name))
        raise ValueError(f"Build integrity failure in {folder}: {changed[:12]}")
    return data


def build(env, own, dist, pin, bundle=False, dry_run=False):
    inputs = pinned_inputs(env, pin)
    files, deps, collisions = plan(env, own, bundle)
    receipt = {"mode": "standalone" if bundle else "dependencies", "inputs": inputs,
               "dependencies": deps, "file_overlays": collisions}
    own_defs, _loc, errors, _counts = read_source("beyond_terra", own, files_in(own))
    if errors:
        raise ValueError(f"Own script parse errors: {errors}")
    base = Path(env["mods"]["near_future"]["root"])
    roots = {role: Path(env["mods"][role]["root"]) for role in ROLES}
    locale = audit_localisation({**roots, "beyond_terra": own}, own_defs)
    if not all(all(locale["startup_static"][key].values()) for key in START):
        raise ValueError("Doctor startup localisation is incomplete")
    for required in (STARTUP, GROWING, "gfx/models/portraits/Custom/ARK_Doctor_N.dds"):
        if not (base / required).is_file():
            raise ValueError(f"Missing Near Future input: {required}")
    if dry_run:
        receipt["patches"] = patch_workshop(base, write=False) if bundle else {}
        return {**receipt, "planned_files": len(files) + 1}
    dist.mkdir(parents=True, exist_ok=True)
    target = safe_path(dist, STANDALONE_NAME)
    with locked(dist), tempfile.TemporaryDirectory(prefix=".abt-build-", dir=dist) as temporary:
        stage = Path(temporary) / STANDALONE_NAME
        stage.mkdir()
        for relative, _role, source in files:
            dest = stage / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)
        receipt["patches"] = patch_workshop(stage) if bundle else {}
        desc = DESCRIPTOR
        if deps:
            desc += "dependencies={ " + " ".join(json.dumps(dep) for dep in deps) + " }\n"
        (stage / "descriptor.mod").write_text(desc, encoding="utf-8")
        receipt["files"] = hashes(stage)
        if pinned_inputs(env, pin) != inputs:
            raise ValueError("Workshop changed while staging")
        (stage / RECEIPT).write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n",
                                    encoding="utf-8")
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
    return receipt


def prepare_profiles(env, output, release, managed_legacy):
    data = verify(release)
    near = [(f"ugc_{env['mods'][role]['workshop_id']}.mod", Path(env["mods"][role]["root"]))
            for role in ROLES]
    profiles = {
        "vanilla": [],
        "near-future": near,
        "candidate": [*near, (f"{NAME}.mod", managed_legacy)],
        "standalone": [*(near if data["dependencies"] else []), (f"{STANDALONE_NAME}.mod", release)],
    }
    if not (managed_legacy / "descriptor.mod").is_file() or descriptor(managed_legacy / "descriptor.mod")["version"] != "0.1.0":
        raise ValueError("Profile C requires an original ABT 0.1.0 directory (--legacy-dir)")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.mkdir()
    disabled = [Path(item["path"]).name for item in env["dlc"]["installed_descriptors"]]
    for profile, entries in profiles.items():
        mods = output / profile / "mod"
        mods.mkdir(parents=True)
        for file, folder in entries:
            write_descriptor(folder, mods / file)
        (mods.parent / "dlc_load.json").write_text(json.dumps({
            "disabled_dlcs": disabled,
            "enabled_mods": [f"mod/{file}" for file, _folder in entries],
        }, indent=2) + "\n", encoding="utf-8")
        (mods.parent / "settings.txt").write_text('language="l_russian"\n', encoding="utf-8")
    return {name: str(output / name) for name in profiles}


def back_up_legacy(user):
    folder, file, has_folder, has_file = installed_pair(user)
    if not (has_folder and has_file):
        return None
    backup = safe_path(user, "abt_backups/legacy-0.1.0")
    if backup.exists():
        if not (backup / file.name).is_file() or hashes(folder) != hashes(backup / NAME):
            raise ValueError("Existing legacy backup differs from the installed legacy files")
        return backup
    backup.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".abt-legacy-", dir=backup.parent) as temp:
        stage = Path(temp) / "content"
        stage.mkdir()
        shutil.copytree(folder, stage / NAME)
        shutil.copyfile(file, stage / file.name)
        if hashes(folder) != hashes(stage / NAME) or sha256(file) != sha256(stage / file.name):
            raise ValueError("Legacy backup differs from its source")
        stage.rename(backup)
    return backup


def main():
    import sys

    if "--unified" in sys.argv:
        from unified import main as unified_main

        unified_main([arg for arg in sys.argv[1:] if arg != "--unified"])
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("build", "verify", "install", "uninstall", "restore", "prepare-tests"))
    for option in ("steam-root", "game-dir", "user-dir", "dist", "output", "legacy-dir"):
        parser.add_argument("--" + option, type=Path)
    parser.add_argument("--bundle-authorized", action="store_true",
                        help="Include local Workshop inputs after obtaining their authors' consent")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--backup")
    args = parser.parse_args()
    user = (args.user_dir or documents() / "Paradox Interactive" / "Stellaris").resolve()
    dist = (args.dist or DEFAULT_DIST).resolve()
    target = safe_path(dist, STANDALONE_NAME)
    pin = json.loads(decode(PIN))
    if args.action in {"build", "install", "prepare-tests"}:
        env = discover(args.steam_root, args.game_dir, user)
    if args.action == "build":
        if descriptor(ROOT / "mod" / "descriptor.mod")["version"] != "0.2.0":
            parser.error("Use --unified build to assemble the current checkout.")
        result = build(env, ROOT / "mod", dist, pin, args.bundle_authorized, args.dry_run)
        print(json.dumps({key: value for key, value in result.items() if key != "files"}
                         | {"file_count": len(result.get("files", {})), "target": str(target)}, indent=2))
        return
    if args.action == "verify":
        data = verify(target)
        print(f"PASS: {target} ({len(data['files'])} files, {data['mode']})")
        return
    if args.action == "prepare-tests":
        if not args.output:
            parser.error("--output is required")
        if not args.dry_run:
            legacy = args.legacy_dir or safe_path(user, f"mod/{NAME}")
            print(json.dumps(prepare_profiles(env, args.output.resolve(), target, legacy), indent=2))
        return
    pair = installed_pair(user, STANDALONE_NAME)
    if args.action == "install":
        data = verify(target)
        if data["inputs"] != pinned_inputs(env, pin):
            raise ValueError("Build was created from a different set of inputs")
    if args.action == "restore":
        if not args.backup or Path(args.backup).name != args.backup or args.backup in {".", ".."}:
            parser.error("--backup must be an abt_backups directory name")
        target = safe_path(user, f"abt_backups/{args.backup}/{STANDALONE_NAME}")
        verify(target)
    if args.dry_run:
        print(f"Would {args.action}: {pair[0]}")
        return
    user.mkdir(parents=True, exist_ok=True)
    with locked(user):
        pair = installed_pair(user, STANDALONE_NAME)
        if args.action == "install":
            legacy = back_up_legacy(user)
            if legacy:
                print(f"Legacy backup: {legacy}")
        backup = archive(user, pair) if args.action == "uninstall" else replace(user, pair, target, verify)
        if args.action != "uninstall":
            verify(pair[0])
            if get(parse(decode(pair[1]))[0], "path") != pair[0].as_posix():
                raise ValueError("Launcher descriptor points away from the verified installation")
    print(f"{args.action}: {pair[0]}")
    if backup:
        print(f"Archived: {backup}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from error
