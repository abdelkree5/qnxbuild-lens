import os
import unittest

from qnxbuildlens.parser import parse_file, summarize
from qnxbuildlens.report import counts, render_json
from qnxbuildlens.rules import Options, check, dependencies

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIXTURES = os.path.join(ROOT, "fixtures")


def rules_for(name, options=None):
    build = parse_file(os.path.join(FIXTURES, name))
    return {d.rule for d in check(build, options)}


class ReferenceFixtureTests(unittest.TestCase):
    def test_reference_image_is_clean(self):
        build = parse_file(os.path.join(FIXTURES, "good.build"))
        diags = check(build, Options(arch="x86_64"))
        self.assertEqual(diags, [], [d.message for d in diags])

    def test_summary_counts_entries(self):
        build = parse_file(os.path.join(FIXTURES, "good.build"))
        summary = summarize(build)
        self.assertGreaterEqual(summary["entries"], 10)
        self.assertEqual(summary["scripts"], 1)
        self.assertEqual(summary["parse_errors"], 0)


class RuleTests(unittest.TestCase):
    def test_unknown_and_malformed_attributes(self):
        found = rules_for("bad-attributes.build")
        self.assertIn("QBL001", found)   # unknown attribute
        self.assertIn("QBL002", found)   # flag given a value
        self.assertIn("QBL013", found)   # perms not octal
        self.assertIn("QBL014", found)   # uid not numeric
        self.assertIn("QBL015", found)   # moffset without raw

    def test_dangling_symlink(self):
        self.assertIn("QBL005", rules_for("dangling-links.build"))

    def test_script_command_not_in_image(self):
        self.assertIn("QBL008", rules_for("script-missing-binary.build"))

    def test_missing_runtime_pieces(self):
        found = rules_for("no-runtime.build")
        self.assertIn("QBL009", found)
        self.assertIn("QBL010", found)

    def test_duplicate_destination(self):
        self.assertIn("QBL003", rules_for("dup-paths.build"))

    def test_architecture_mismatch(self):
        found = rules_for("arch-mismatch.build", Options(arch="ntox86_64"))
        self.assertIn("QBL011", found)

    def test_architecture_matches_when_asked_correctly(self):
        found = rules_for("arch-mismatch.build", Options(arch="armle-v7"))
        self.assertNotIn("QBL011", found)

    def test_missing_source_under_target_root(self):
        found = rules_for(
            "good.build",
            Options(target_root=os.path.join(ROOT, "does-not-exist")),
        )
        self.assertIn("QBL016", found)


class ReportTests(unittest.TestCase):
    def test_json_report_shape(self):
        build = parse_file(os.path.join(FIXTURES, "dup-paths.build"))
        diags = check(build)
        payload = render_json("dup-paths.build", diags, summarize(build))
        self.assertIn('"diagnostics"', payload)
        self.assertIn('"rule": "QBL003"', payload)

    def test_counts_add_up(self):
        build = parse_file(os.path.join(FIXTURES, "no-runtime.build"))
        diags = check(build)
        totals = counts(diags)
        self.assertEqual(sum(totals.values()), len(diags))


class DependencyTests(unittest.TestCase):
    def test_manifest_lists_sources_links_and_commands(self):
        build = parse_file(os.path.join(FIXTURES, "good.build"))
        manifest = dependencies(build)
        self.assertIn("libc.so", manifest["sources"])
        self.assertTrue(any(link["path"] == "/bin/sh" for link in manifest["links"]))
        self.assertIn("devc-ser8250", manifest["script_commands"])


if __name__ == "__main__":
    unittest.main()
