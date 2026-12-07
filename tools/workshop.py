"""Inventory a local Unified build and stage it after per-file rights review."""

import argparse
import json
import shutil
import tempfile
from pathlib import Path

from build import DEFAULT_DIST, hashes
from deploy import ROOT, UNIFIED_NAME, UNIFIED_VERSION, locked, safe_path
from environment import descriptor, sha256
from paradox import decode, get, parse, scalars
from unified import verify, write_json


TITLE = "Arknights: Beyond Terra"
TAGS = ("Gameplay", "Events", "Technologies")
COVER = ROOT / "docs/workshop/thumbnail.png"
GAME_DIRS = {"common", "events", "flags", "fonts", "gfx", "interface", "localisation",
             "localisation_synced", "map", "music", "prescripted_countries", "sound"}
FORBIDDEN_SUFFIXES = {".7z", ".bak", ".bundle", ".db", ".exe", ".json", ".log", ".mod", ".py",
                      ".sav", ".sqlite", ".tmp", ".zip"}


def inventory(source, cover=COVER):
    receipt = verify(source)
    if (receipt["mode"] != "unified" or descriptor(source / "descriptor.mod")["version"] != UNIFIED_VERSION):
        raise ValueError("Expected the current Unified release")
    if cover.read_bytes()[:24] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x02\x00\x00\x00\x02\x00":
        raise ValueError("Expected a 512 × 512 Workshop PNG")
    files = {}
    for relative, digest in receipt["files"].items():
        if relative == "descriptor.mod":
            continue
        path = Path(relative)
        if (len(path.parts) < 2 or path.parts[0] not in GAME_DIRS or path.suffix.casefold() in FORBIDDEN_SUFFIXES
                or any(part.casefold() in {"backup", "cache", "logs", "save games"} for part in path.parts)):
            raise ValueError(f"Unreviewed Workshop file: {relative}")
        provenance = "abt" if relative in receipt["own"] else "near_future"
        if relative in receipt["patches"]:
            provenance = "near_future_patched"
        elif provenance == "abt" and ("abt_near_future" in relative or "/replace/" in relative):
            provenance = "near_future_localisation"
        files[relative] = {"sha256": digest, "provenance": provenance}
    files["thumbnail.png"] = {"sha256": sha256(cover), "provenance": "abt_cover"}
    return {"version": UNIFIED_VERSION, "files": files}


def stage(source, output, approvals, cover=COVER):
    candidate = inventory(source, cover)
    digests = {relative: row["sha256"] for relative, row in candidate["files"].items()}
    if (approvals.get("version") != UNIFIED_VERSION or not approvals.get("evidence")
            or approvals.get("workshop_sha256") != digests):
        raise ValueError("Workshop staging blocked: public distribution approval must cover every reviewed file hash")
    game_version = descriptor(source / "descriptor.mod")["supported_version"]
    output.parent.mkdir(parents=True, exist_ok=True)
    with locked(output.parent), tempfile.TemporaryDirectory(prefix=".abt-workshop-", dir=output.parent) as temp:
        if output.exists():
            raise ValueError(f"Workshop destination already exists: {output}")
        stage_dir = Path(temp) / "game"
        stage_dir.mkdir()
        for relative in digests:
            dest = safe_path(stage_dir, relative)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(cover if relative == "thumbnail.png" else safe_path(source, relative), dest)
        desc = stage_dir / "descriptor.mod"
        desc.write_text(f'name="{TITLE}"\nversion="{UNIFIED_VERSION}"\n'
                        f'supported_version="{game_version}"\npicture="thumbnail.png"\n'
                        'tags={ "Gameplay" "Events" "Technologies" }\n', encoding="utf-8", newline="\n")
        settings, errors = parse(decode(desc))
        if (errors or {entry.key for entry in settings} != {"name", "version", "supported_version", "picture", "tags"}
                or get(settings, "picture") != "thumbnail.png" or tuple(scalars(get(settings, "tags"))) != TAGS
                or hashes(stage_dir) != {**digests, "descriptor.mod": sha256(desc)}):
            raise ValueError("Workshop validation failed")
        stage_dir.rename(output)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_DIST / UNIFIED_NAME)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--inventory", type=Path)
    action.add_argument("--approval", type=Path)
    args = parser.parse_args()
    if args.inventory:
        args.inventory.parent.mkdir(parents=True, exist_ok=True)
        write_json(args.inventory, inventory(args.source))
    else:
        path = stage(args.source, DEFAULT_DIST / "workshop/abt_beyond_terra", json.loads(decode(args.approval)))
        print(path)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from error
