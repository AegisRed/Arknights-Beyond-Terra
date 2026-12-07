"""Shared transactions for local ABT deployment."""

import shutil
import stat
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from paradox import decode, get, parse


ROOT = Path(__file__).resolve().parents[1]
NAME = "abt_beyond_terra"
STANDALONE_NAME = "abt_beyond_terra_020"
LEGACY_UNIFIED_TITLE = "Arknights: Beyond Terra 0.3.0 Unified"
UNIFIED_NAME = "abt_beyond_terra_031"
UNIFIED_VERSION = "0.3.1 Public Beta"
UNIFIED_TITLE = f"Arknights: Beyond Terra {UNIFIED_VERSION}"
MARKER = ".abt-install"


def safe_path(root, relative):
    root = root.resolve()
    path = root / relative
    if not path.resolve().is_relative_to(root):
        raise ValueError(f"Path outside the requested directory: {path}")
    for candidate in (path, *path.parents):
        if candidate == root:
            break
        if candidate.exists() or candidate.is_symlink():
            attributes = getattr(candidate.lstat(), "st_file_attributes", 0)
            if candidate.is_symlink() or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError(f"Junctions and links are not supported here: {candidate}")
    return path


def write_descriptor(content, file):
    data = decode(content / "descriptor.mod").rstrip()
    file.write_text(f'{data}\npath="{content.resolve().as_posix()}"\n', encoding="utf-8")


def installed_pair(user, name=NAME):
    folder = safe_path(user, f"mod/{name}")
    launcher = safe_path(user, f"mod/{name}.mod")
    folder_exists, launcher_exists = folder.exists(), launcher.exists()
    if folder_exists and not safe_path(user, f"mod/{name}/{MARKER}").is_file():
        raise ValueError(f"Refusing to overwrite an unmanaged directory: {folder}")
    if launcher_exists:
        if not launcher.is_file():
            raise ValueError(f"Expected a local descriptor, got {launcher}")
        data, _ = parse(decode(launcher))
        expected = {NAME: "Arknights: Beyond Terra", STANDALONE_NAME: "Arknights: Beyond Terra 0.2.0",
                    UNIFIED_NAME: UNIFIED_TITLE}[name]
        if (get(data, "name") != expected or
                get(data, "path") != folder.as_posix() or get(data, "remote_file_id")):
            raise ValueError(f"Refusing to overwrite an unmanaged descriptor: {launcher}")
    return folder, launcher, folder_exists, launcher_exists


def backup_name():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]


@contextmanager
def locked(user):
    lock = safe_path(user, ".abt-install-lock")
    lock.mkdir(exist_ok=False)
    try:
        yield
    finally:
        lock.rmdir()


def archive(user, pair):
    folder, launcher, has_folder, has_launcher = pair
    if not (has_folder or has_launcher):
        return None
    backup = safe_path(user, f"abt_backups/{backup_name()}")
    backup.mkdir(parents=True)
    if has_folder:
        folder.rename(backup / folder.name)
    try:
        if has_launcher:
            launcher.rename(backup / launcher.name)
    except OSError:
        if has_folder:
            (backup / folder.name).rename(folder)
        raise
    return backup


def replace(user, pair, source, verify=None):
    folder, launcher, _, _ = pair
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".abt-stage-", dir=user) as staging:
        stage = Path(staging)
        content = stage / folder.name
        shutil.copytree(source, content)
        if verify:
            verify(content)
        (content / MARKER).write_text("Arknights: Beyond Terra\n", encoding="utf-8")
        pending = stage / launcher.name
        data = decode(content / "descriptor.mod").rstrip()
        pending.write_text(f'{data}\npath="{folder.as_posix()}"\n', encoding="utf-8")
        backup = archive(user, pair)
        try:
            content.rename(folder)
            pending.rename(launcher)
        except OSError:
            if folder.exists():
                folder.rename(content)
            if backup:
                if (backup / folder.name).exists():
                    (backup / folder.name).rename(folder)
                if (backup / launcher.name).exists():
                    (backup / launcher.name).rename(launcher)
            raise
        return backup


if __name__ == "__main__":
    from build import main

    try:
        main()
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from error
