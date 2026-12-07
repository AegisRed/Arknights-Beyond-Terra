import sys
import sqlite3
import tempfile
import unittest
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from build import DEFAULT_DIST, DESCRIPTOR, GROWING, STARTUP, build, patch_workshop, plan, verify
from deploy import STANDALONE_NAME, UNIFIED_NAME, archive, installed_pair, replace
from environment import digest_tree
from inventory import files_in
from localisation_audit import START, audit_localisation
import unified
import workshop


ROOT = DEFAULT_DIST.parent


class StandaloneTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.own = self.root / "own"
        self.base = self.root / "near_future"
        self.russian = self.root / "russian"
        self.dist = self.root / "dist"
        self.game = {"version": "v4.6.1", "steam_build": "26940520", "exe_sha256": "fixture"}
        self.env = {"game": self.game, "mods": {}}
        self.pin = {"game": self.game, "mods": {}}
        self.put(self.base, STARTUP, "namespace = fixture\n")
        self.put(self.base, GROWING, "fixture = {}\n")
        self.put(self.base, "gfx/models/portraits/Custom/ARK_Doctor_N.dds", "fixture")
        for language in ("russian", "english", "simp_chinese"):
            self.loc(self.own, language, {key: key for key in START})
        for index, (role, directory) in enumerate((("near_future", self.base), ("russian", self.russian))):
            desc = {"name": role, "version": "fixture", "sha256": "descriptor-fixture",
                    "dependencies": [], "replace_path": []}
            self.put(directory, "descriptor.mod", f'name="{role}"\n')
            self.env["mods"][role] = {"root": str(directory), "descriptor": desc,
                                      "steam_item": {"manifest": str(index)}, "workshop_id": str(index)}
            self.pin["mods"][role] = {**self.env["mods"][role],
                                      "content_hash": digest_tree(directory, files_in(directory))}

    def put(self, root, relative, text, encoding="utf-8"):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding=encoding)
        return path

    def loc(self, root, language, rows, replace=False, encoding="utf-8-sig"):
        directory = "replace/" if replace else ""
        content = f"l_{language}:\n" + "".join(f' {key}:0 "{value}"\n' for key, value in rows.items())
        return self.put(root, f"localisation/{language}/{directory}fixture_l_{language}.yml", content, encoding)

    def test_build_reproducibility_and_corruption_detection(self):
        preview = build(self.env, self.own, self.dist, self.pin, dry_run=True)
        self.assertEqual(preview["mode"], "dependencies")
        self.assertFalse(self.dist.exists())
        first = build(self.env, self.own, self.dist, self.pin)
        self.assertEqual(build(self.env, self.own, self.dist, self.pin), first)
        release = self.dist / STANDALONE_NAME
        self.assertEqual(verify(release), first)
        self.assertFalse((release / STARTUP).exists())
        (release / "descriptor.mod").write_text(DESCRIPTOR, encoding="utf-8")
        with self.assertRaises(ValueError):
            verify(release)

    def test_changed_workshop_input_never_replaces_release(self):
        receipt = build(self.env, self.own, self.dist, self.pin)
        self.put(self.base, STARTUP, "namespace = changed\n")
        with self.assertRaisesRegex(ValueError, "Workshop file contents differ"):
            build(self.env, self.own, self.dist, self.pin)
        self.assertEqual(verify(self.dist / STANDALONE_NAME), receipt)

    def test_bundle_rejects_unreviewed_overlays(self):
        self.put(self.base, "common/events.txt", "a = {}")
        self.put(self.russian, "common/events.txt", "b = {}")
        with self.assertRaisesRegex(ValueError, "Unexpected overlapping file"):
            plan(self.env, self.own, bundle=True)

    def test_staged_deploy_preserves_current_install_on_verification_error(self):
        build(self.env, self.own, self.dist, self.pin)
        user = self.root / "user"
        user.mkdir()
        release = self.dist / STANDALONE_NAME
        replace(user, installed_pair(user, STANDALONE_NAME), release, verify)
        pair = installed_pair(user, STANDALONE_NAME)
        before = verify(pair[0])
        (release / "descriptor.mod").write_text(DESCRIPTOR, encoding="utf-8")
        with self.assertRaises(ValueError):
            replace(user, pair, release, verify)
        self.assertEqual(verify(pair[0]), before)
        self.assertTrue(pair[1].exists())

    def test_authorized_staging_patches_only_targeted_blocks(self):
        blocks = "".join(f'building_originiums_growing_plant_{i} = {{\n'
                         f' upgrades = {{ "building_originiums_mining_plant_{i + 1}" }}\n}}\n'
                         for i in range(1, 5))
        growth = self.put(self.own, GROWING, blocks)
        startup = self.put(self.own, STARTUP, "\t\tevent_target:ark_ruler_doctor = {\n"
                           "\t\t\tchange_leader_portrait = ARK_N_Doctor_N\n"
                           "\t\t\tset_name = NAME_Doctor\n\t\t}\n")
        first = patch_workshop(self.own)
        self.assertEqual(set(first), {GROWING, STARTUP})
        self.assertIn('"building_originiums_growing_plant_4"', growth.read_text())
        self.assertIn('"building_originiums_mining_plant_5"', growth.read_text())
        self.assertIn("ruler = {", startup.read_text())

    def test_authorized_bundle_preserves_source_assets_and_has_one_descriptor(self):
        growing = "".join(f'building_originiums_growing_plant_{i} = {{\n'
                          f' upgrades = {{ "building_originiums_mining_plant_{i + 1}" }}\n}}\n'
                          for i in range(1, 5))
        startup = "\t\tevent_target:ark_ruler_doctor = {\n\t\t\tchange_leader_portrait = ARK_N_Doctor_N\n"
        startup += "\t\t\tset_name = NAME_Doctor\n\t\t}\n"
        self.put(self.base, GROWING, growing)
        self.put(self.base, STARTUP, startup)
        self.put(self.russian, "gfx/interface/gui/ocean_settings/arkocean_setting_bg.dds", "translated")
        for role, base in (("near_future", self.base), ("russian", self.russian)):
            self.pin["mods"][role]["content_hash"] = digest_tree(base, files_in(base))
        receipt = build(self.env, self.own, self.dist, self.pin, bundle=True)
        release = self.dist / STANDALONE_NAME
        self.assertEqual(receipt["dependencies"], [])
        self.assertEqual(verify(release), receipt)
        self.assertTrue((release / "gfx/models/portraits/Custom/ARK_Doctor_N.dds").is_file())
        self.assertEqual([p.relative_to(release).as_posix() for p in release.rglob("*.mod")], ["descriptor.mod"])
        self.assertEqual((self.base / STARTUP).read_text(), startup)
        self.assertIn("ruler = {", (release / STARTUP).read_text())

    def test_effective_localisation_prioritizes_replace_and_reports_invalid_rows(self):
        self.put(self.base, "localisation/english/base_l_english.yml",
                 'l_english:\n test:0 "$GOOD$"\n bad:0 "English"\n absent:0 "English"\n', encoding="utf-8-sig")
        self.loc(self.russian, "russian", {"test": "Перевод $WRONG$"})
        self.loc(self.own, "russian", {"test": "Перевод $GOOD$"}, replace=True)
        self.put(self.russian, "localisation/russian/invalid_l_russian.yml",
                 'l_russian:\n bad:0 "Без BOM"\n', encoding="utf-8")
        result = audit_localisation({"near_future": self.base, "russian": self.russian,
                                    "beyond_terra": self.own}, [])
        self.assertEqual(result["keys"]["test"]["status"], "TRANSLATED")
        self.assertEqual(result["keys"]["bad"]["status"], "INVALID")
        self.assertEqual(result["keys"]["absent"]["status"], "MISSING")
        self.assertEqual(result["file_diagnostics"][0]["source"], "russian")

    def test_unified_fixture_runs_patches_and_rebuilds_byte_for_byte(self):
        growing = "".join(f'building_originiums_growing_plant_{i} = {{\n'
                          f' upgrades = {{ "building_originiums_mining_plant_{i + 1}" }}\n}}\n'
                          for i in range(1, 5))
        startup = ("namespace = fixture\n"
                   "\t\tevent_target:ark_ruler_doctor = {\n"
                   "\t\t\tchange_leader_portrait = ARK_N_Doctor_N\n"
                   "\t\t\tset_name = NAME_Doctor\n\t\t}\n")
        self.put(self.base, STARTUP, startup)
        self.put(self.base, GROWING, growing)
        path = self.put(self.base, "interface/fixture.gfx", 'effectFile = "old"\n')
        data = path.read_bytes()
        patches = self.root / "source-patches.json"
        unified.write_json(patches, [{
            "path": "interface/fixture.gfx", "sha256": sha256(data).hexdigest(),
            "splices": [{"offset": data.index(b"old"), "length": 3,
                         "sha256": sha256(b"old").hexdigest(), "text": "new"}],
        }])
        self.pin["mods"]["near_future"]["content_hash"] = digest_tree(self.base, files_in(self.base))
        self.env["mods"]["crusade"] = self.env["mods"]["russian"]
        self.pin["mods"]["crusade"] = self.pin["mods"]["russian"]
        with patch.object(unified, "SOURCE_PATCHES", patches):
            target, receipt = unified.build(self.env, self.own, self.dist, self.pin)
            self.assertEqual((target, receipt), unified.build(self.env, self.own, self.dist, self.pin))
        self.assertEqual(receipt, unified.verify(target))
        self.assertEqual({STARTUP, GROWING, "interface/fixture.gfx"}, set(receipt["patches"]))
        self.assertIn('effectFile = "new"', (target / "interface/fixture.gfx").read_text(encoding="utf-8"))
        self.assertIn("ruler = {", (target / STARTUP).read_text(encoding="utf-8"))
        self.assertIn('"building_originiums_growing_plant_4"', (target / GROWING).read_text(encoding="utf-8"))
        locale = audit_localisation({"unified": target}, [])
        self.assertTrue(all(all(langs.values()) for langs in locale["startup_static"].values()))
        self.assertFalse(locale["file_diagnostics"])
        candidate = workshop.inventory(target)
        destination = self.dist / "workshop/fixture"
        with self.assertRaisesRegex(ValueError, "approval must cover every reviewed file hash"):
            workshop.stage(target, destination, {"version": candidate["version"], "workshop_sha256": {}})
        self.assertFalse(destination.exists())
        approvals = {"version": candidate["version"], "evidence": "synthetic input",
                     "workshop_sha256": {path: row["sha256"] for path, row in candidate["files"].items()}}
        self.assertEqual(destination, workshop.stage(target, destination, approvals))
        desc = (destination / "descriptor.mod").read_text(encoding="utf-8")
        self.assertIn('name="Arknights: Beyond Terra"', desc)
        self.assertIn('picture="thumbnail.png"', desc)
        self.assertFalse((destination / ".abt-build.json").exists())

    def test_unified_baseline_needs_only_near_future_and_does_not_overlay_translator(self):
        self.put(self.base, "interface/arkocean_settings.gui", 'name="original"\n')
        self.put(self.russian, "interface/arkocean_settings.gui", 'name="translation"\n')
        self.env["mods"]["russian"]["root"] = None
        self.pin["mods"]["near_future"]["content_hash"] = digest_tree(self.base, files_in(self.base))
        release, receipt = unified.build(self.env, self.own, self.dist, self.pin, baseline=True)
        self.assertEqual("unified-baseline", receipt["mode"])
        self.assertEqual({"near_future"}, set(receipt["inputs"]["mods"]))
        self.assertEqual('name="original"\n', (release / "interface/arkocean_settings.gui").read_text())
        self.assertEqual([], unified.verify(release)["dependencies"])

    def test_unified_rebuild_install_archive_restore_and_bad_input(self):
        self.env["mods"]["crusade"] = self.env["mods"]["russian"]
        self.pin["mods"]["crusade"] = self.pin["mods"]["russian"]
        with patch.object(unified, "apply_source_patches", return_value={}):
            target, original = unified.build(self.env, self.own, self.dist, self.pin)
            self.assertEqual((target, original), unified.build(self.env, self.own, self.dist, self.pin))
            self.put(self.russian, "events/updated.txt", "namespace = updated\n")
            with self.assertRaisesRegex(ValueError, "Workshop file contents differ"):
                unified.build(self.env, self.own, self.dist, self.pin)
        user = self.root / "user"
        user.mkdir()
        self.put(user, "mod/legacy.mod", 'name="Existing"\n')
        replace(user, installed_pair(user, UNIFIED_NAME), target, unified.verify)
        pair = installed_pair(user, UNIFIED_NAME)
        self.assertEqual(original, unified.verify(pair[0]))
        archived = archive(user, pair)
        self.assertFalse(pair[0].exists())
        replace(user, installed_pair(user, UNIFIED_NAME), archived / UNIFIED_NAME, unified.verify)
        self.assertEqual(original, unified.verify(pair[0]))
        self.assertEqual('name="Existing"\n', (user / "mod/legacy.mod").read_text())

    def test_unified_playset_inserts_only_its_own_rows(self):
        user = self.root / "user"
        user.mkdir()
        self.env["mods"]["crusade"] = self.env["mods"]["russian"]
        self.pin["mods"]["crusade"] = self.pin["mods"]["russian"]
        with patch.object(unified, "apply_source_patches", return_value={}):
            target, _ = unified.build(self.env, self.own, self.dist, self.pin)
        replace(user, installed_pair(user, UNIFIED_NAME), target, unified.verify)
        with closing(sqlite3.connect(user / "launcher-v2.sqlite")) as db, db:
            db.executescript("""
                CREATE TABLE mods (id, gameRegistryId, displayName, version, tags, requiredVersion,
                                   dirPath, status, source, createdDate, size, steamId);
                CREATE TABLE playsets (id, name, isActive, loadOrder, createdOn, updatedOn, syncState,
                                       isRemoved INTEGER DEFAULT 0);
                CREATE TABLE playsets_mods (playsetId, modId, enabled, position);
                INSERT INTO playsets VALUES ('other','Existing',1,'custom',0,0,NULL,0);
                INSERT INTO mods (id, gameRegistryId) VALUES ('old','mod/old.mod');
                INSERT INTO playsets_mods VALUES ('other','old',1,3);
            """)
        with patch.object(unified, "verify", return_value={"mode": "unified", "files": {}, "inputs": {"game": self.game}}):
            unified.create_playset(user)
            unified.create_playset(user)
        with closing(sqlite3.connect(user / "launcher-v2.sqlite")) as db:
            self.assertEqual([("Existing", 1), (unified.PLAYSET, 0)],
                             db.execute("SELECT name, isActive FROM playsets ORDER BY name DESC").fetchall())
            self.assertEqual([("mod/old.mod", 1, 3), (f"mod/{UNIFIED_NAME}.mod", 1, 0)],
                             db.execute("SELECT m.gameRegistryId, pm.enabled, pm.position FROM playsets_mods pm "
                                        "JOIN mods m ON pm.modId=m.id ORDER BY pm.position DESC").fetchall())


if __name__ == "__main__":
    unittest.main()
