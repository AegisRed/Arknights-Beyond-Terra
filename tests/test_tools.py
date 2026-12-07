import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from deploy import MARKER, installed_pair, replace, safe_path, archive
from environment import digest_tree, vdf
from inventory import Definition, layers, localisation, references, technology_checks
from paradox import get, parse, scalars


class ScriptTests(unittest.TestCase):
    def test_nested_blocks_repeats_and_quoted_comments(self):
        source = 'namespace = test # comment\n event = { id = test.1 desc = "x # y \\"z\\"" option = { weight >= 2 } option = { name = second } }'
        entries, errors = parse(source)
        event = get(entries, "event")
        self.assertEqual(errors, [])
        self.assertEqual(get(event, "desc"), 'x # y \\"z\\"')
        self.assertEqual([x.key for x in event].count("option"), 2)
        self.assertEqual(get(event, "option")[0].op, ">=")
        self.assertEqual(entries[1].line, 2)

    def test_inline_conditions_and_lists(self):
        entries, errors = parse("result = { [[!PARAM] set_country_flag = abt_hidden ] prerequisites = { t1 t2 } value = @[ 2 + 3 ] }")
        self.assertEqual(errors, [])
        result = get(entries, "result")
        self.assertEqual(result[0].op, "[[")
        self.assertEqual(scalars(get(result, "prerequisites")), ["t1", "t2"])

    def test_unclosed_block_is_reported(self):
        self.assertTrue(parse("thing = { key = } other = {")[1])

    def test_inline_and_dynamically_parameterized_references(self):
        body = parse('prerequisites = { t1 $TECH$ } inline_script = { script = jobs/miners_add AMOUNT = @qty }')[0]
        tech = Definition("base", "technology", "t2", "common/technology/a.txt", 1, body)
        result = list(references(tech, {}))
        self.assertIn(("technology", "t1", "prerequisites", 1, False), result)
        self.assertIn(("technology", "$TECH$", "prerequisites", 1, True), result)
        self.assertIn(("inline_scripts", "jobs/miners_add", "inline_script", 1, False), result)

    def test_override_resolution(self):
        original = Definition("base", "technology", "old", "common/technology/shared.txt", 1, [])
        replacement = Definition("mod", "technology", "new", original.file, 1, [])
        hidden = Definition("base", "decisions", "old", "common/decisions/x.txt", 1, [])
        view = layers([original, replacement, hidden], ("base", "mod"), {"mod": ["common/decisions"]})
        self.assertEqual(list(view), [("technology", "new")])

    def test_cycles_and_missing_prerequisites(self):
        definitions = {("technology", name): [Definition("base", "technology", name, "tech.txt", idx, [])]
                       for idx, name in enumerate(("a", "b", "c"), 1)}
        graph = [{"from": definitions["technology", name][0].uid, "category": "technology",
                  "id": dep, "via": "prerequisites", "dynamic": False}
                 for name, dep in (("a", "b"), ("b", "a"), ("c", "missing"))]
        result = technology_checks(definitions, graph)
        self.assertEqual(result["cycles"], [("a", "b")])
        self.assertEqual(result["missing_prerequisites"], [{"technology": "c", "prerequisite": "missing"}])

    def test_localisation_does_not_parse_comments(self):
        src = 'l_russian:\n # ignored:0 "value"\n abt_label:0 "Текст: # внутри строки"\n'
        self.assertEqual(list(localisation(src)), [("l_russian", "abt_label", "Текст: # внутри строки", 3)])


class DeploymentTests(unittest.TestCase):
    def test_install_backup_uninstall_and_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            user = Path(tmp).resolve()
            source = user / "source"
            source.mkdir()
            content = 'name="Arknights: Beyond Terra"\n'
            (source / "descriptor.mod").write_text(content, encoding="utf-8")
            other = user / "mod" / "other.mod"
            other.parent.mkdir()
            other.write_text('name="Another mod"', encoding="utf-8")
            self.assertIsNone(replace(user, installed_pair(user), source))
            first = replace(user, installed_pair(user), source)
            self.assertTrue((first / "abt_beyond_terra" / MARKER).is_file())
            archived = archive(user, installed_pair(user))
            self.assertFalse(installed_pair(user)[0].exists())
            replace(user, installed_pair(user), archived / "abt_beyond_terra")
            self.assertEqual(installed_pair(user)[1].read_text(encoding="utf-8").splitlines()[0], content.rstrip())
            self.assertEqual(other.read_text(encoding="utf-8"), 'name="Another mod"')

    def test_rejects_unmanaged_target_and_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            user = Path(tmp).resolve()
            (user / "mod" / "abt_beyond_terra").mkdir(parents=True)
            with self.assertRaises(ValueError):
                installed_pair(user)
            with self.assertRaises(ValueError):
                safe_path(user, "../elsewhere")

    def test_steam_paths_and_stable_tree_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "libraryfolders.vdf"
            first = root / "a.txt"
            config.write_text(r'"libraryfolders" { "0" { "path" "Z:\\SyntheticSteam" } }', encoding="utf-8")
            first.write_bytes(b"hello")
            self.assertEqual(vdf(config)["libraryfolders"]["0"]["path"], r"Z:\SyntheticSteam")
            self.assertEqual(digest_tree(root, [first, config]), digest_tree(root, [config, first]))


if __name__ == "__main__":
    unittest.main()
