"""Discover the local Stellaris inputs without touching the launcher state."""

import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path

from paradox import decode, get, parse, scalars

if os.name == "nt":
    import winreg
else:
    winreg = None


APP_ID = "281990"
WORKSHOP = {"near_future": "2047260446", "crusade": "2644888097", "russian": "3503865590"}


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def digest_tree(folder, files):
    digest = hashlib.sha256()
    size = 0
    files = sorted(files, key=lambda p: p.relative_to(folder).as_posix())
    for path in files:
        relative = path.relative_to(folder).as_posix()
        size += path.stat().st_size
        digest.update(f"{sha256(path)}  {relative}\n".encode())
    return {"sha256_tree": digest.hexdigest(), "files": len(files), "bytes": size}


def script(path):
    return parse(decode(path))[0]


def vdf(path):
    # Steam's KeyValues omit '='. Add it between neighboring keys/values,
    # keeping escaped paths and quoted text intact.
    tokens = re.findall(r'"(?:\\.|[^"\\])*"|[{}]', decode(path))
    frames = [{}]
    key = None
    for token in tokens:
        if token == "{":
            child = {}
            frames[-1][key] = child
            frames.append(child)
            key = None
        elif token == "}":
            frames.pop()
        else:
            value = token[1:-1].replace("\\\\", "\\").replace('\\"', '"')
            if key is None:
                key = value
            else:
                frames[-1][key] = value
                key = None
    return frames[0]


def registry(hive, key, key_name):
    for access in (winreg.KEY_READ | winreg.KEY_WOW64_64KEY, winreg.KEY_READ | winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(hive, key, access=access) as handle:
                return winreg.QueryValueEx(handle, key_name)[0]
        except OSError:
            continue
    return None


def documents():
    key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
    personal = registry(winreg.HKEY_CURRENT_USER, key, "Personal") if winreg else None
    return Path(os.path.expandvars(personal)) if personal else Path.home() / "Documents"


def descriptor(path):
    entries = script(path)
    return {
        "path": str(path),
        "sha256": sha256(path),
        **{key: get(entries, key) for key in ("name", "version", "supported_version", "remote_file_id")},
        "dependencies": scalars(get(entries, "dependencies")),
        "replace_path": [entry.value for entry in entries if entry.key == "replace_path"],
    }


def launcher_playsets(user):
    path = user / "launcher-v2.sqlite"
    if not path.is_file():
        return {"path": str(path), "status": "NOT_FOUND"}
    try:
        # A read-only URI includes any committed launcher WAL entries.
        with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
            tables = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"playsets", "playsets_mods", "mods"} <= tables:
                return {"path": str(path), "status": "UNKNOWN_SCHEMA"}
            mods = {row[1] for row in db.execute("PRAGMA table_info(mods)")}
            display = "m.displayName" if "displayName" in mods else "m.id"
            remote = "m.steamId" if "steamId" in mods else "NULL"
            result = []
            for ident, name, active in db.execute(
                "SELECT id, name, isActive FROM playsets WHERE NOT isRemoved ORDER BY name"
            ):
                entries = db.execute(
                    f"SELECT {display}, {remote}, pm.enabled, pm.position FROM playsets_mods pm "
                    "JOIN mods m ON m.id=pm.modId WHERE pm.playsetId=? ORDER BY pm.position",
                    (ident,),
                )
                result.append({"name": name, "active": bool(active), "mods": [
                    {"name": label, "workshop_id": workshop, "enabled": bool(enabled), "position": pos}
                    for label, workshop, enabled, pos in entries
                ]})
        return {"path": str(path), "status": "PASS", "playsets": result}
    except sqlite3.Error as error:
        return {"path": str(path), "status": "BLOCKED", "error": str(error)}


def discover(steam_root=None, game_dir=None, user_dir=None):
    user = (user_dir or documents() / "Paradox Interactive" / "Stellaris").resolve()
    candidates = [steam_root]
    if winreg:
        candidates.extend((
            registry(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
            registry(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
            Path(os.getenv("ProgramFiles(x86)", "C:\\Program Files (x86)")) / "Steam",
        ))
    libraries = []
    configs = []
    for candidate in filter(None, candidates):
        base = Path(candidate).resolve()
        config = base / "steamapps" / "libraryfolders.vdf"
        if config.is_file() and config not in configs:
            configs.append(config)
            for key, entry in vdf(config).get("libraryfolders", {}).items():
                if key.isdigit():
                    library = Path(entry["path"] if isinstance(entry, dict) else entry).resolve()
                    if library not in libraries:
                        libraries.append(library)
        if (base / "steamapps").is_dir() and base not in libraries:
            libraries.append(base)
    apps = []
    for library in libraries:
        acf = library / "steamapps" / f"appmanifest_{APP_ID}.acf"
        if acf.is_file():
            state = vdf(acf).get("AppState", {})
            path = library / "steamapps" / "common" / state.get("installdir", "Stellaris")
            apps.append((path.resolve(), acf, state))
    game = Path(game_dir).resolve() if game_dir else next(
        (path for path, _, _ in apps if (path / "stellaris.exe").is_file()), None
    )
    if game is None or not (game / "launcher-settings.json").is_file():
        raise ValueError("Stellaris not found; specify --steam-root or --game-dir")
    settings = game / "launcher-settings.json"
    build = json.loads(decode(settings))
    state_path, state = next(((path, state) for folder, path, state in apps if folder == game), (None, {}))
    mods = {}
    for role, workshop_id in WORKSHOP.items():
        launcher_path = user / "mod" / f"ugc_{workshop_id}.mod"
        paths = []
        if launcher_path.is_file():
            path = get(script(launcher_path), "path")
            if path:
                paths.append(Path(path))
        paths.extend(library / "steamapps" / "workshop" / "content" / APP_ID / workshop_id
                     for library in libraries)
        root = next((p.resolve() for p in paths if (p / "descriptor.mod").is_file()), None)
        mods[role] = {"workshop_id": workshop_id, "root": str(root) if root else None}
        if root:
            mods[role]["descriptor"] = descriptor(root / "descriptor.mod")
        if launcher_path.is_file():
            mods[role]["launcher_descriptor"] = descriptor(launcher_path)
        for library in libraries:
            index = library / "steamapps" / "workshop" / f"appworkshop_{APP_ID}.acf"
            if index.is_file():
                state_mod = vdf(index).get("AppWorkshop", {}).get("WorkshopItemsInstalled", {}).get(workshop_id)
                if state_mod:
                    mods[role]["steam_item"] = state_mod
                    break
    dlc = []
    for path in sorted(game.glob("dlc/**/*.dlc")):
        entries = script(path)
        dlc.append({"path": path.relative_to(game).as_posix(), "name": get(entries, "name"),
                    "steam_id": get(entries, "steam_id", get(entries, "steam_appid"))})
    load = user / "dlc_load.json"
    dlc_load = json.loads(decode(load)) if load.is_file() else {}
    return {
        "steam": {"libraries": [str(path) for path in libraries],
                  "configs": [{"path": str(p), "sha256": sha256(p)} for p in configs]},
        "game": {"root": str(game), "app_id": APP_ID, "steam_build": state.get("buildid"),
                 "version": build.get("rawVersion"), "version_display": build.get("version"),
                 "steam_manifest": str(state_path) if state_path else None,
                 "steam_manifest_sha256": sha256(state_path) if state_path else None,
                 "settings_sha256": sha256(settings), "exe_sha256": sha256(game / "stellaris.exe")},
        "mods": mods,
        "user": {"root": str(user), "logs": str(user / "logs"),
                 "playset_backups": str(user / "playsets_backup"), "launcher": launcher_playsets(user)},
        "dlc": {"installed_descriptors": dlc, "disabled_by_user": dlc_load.get("disabled_dlcs"),
                "ownership": "UNVERIFIED"},
    }
