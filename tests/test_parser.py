import os
import unittest

from qnxbuildlens.parser import parse_text, attribute_problems

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


class ParserTests(unittest.TestCase):
    def test_attribute_prefix_is_parsed(self):
        build = parse_text("[perms=0644] /etc/app.conf=conf/app.conf\n")
        self.assertEqual(len(build.entries), 1)
        entry = build.entries[0]
        self.assertEqual(entry.destination, "/etc/app.conf")
        self.assertEqual(entry.source, "conf/app.conf")
        self.assertEqual(entry.attr("perms"), "0644")

    def test_plain_path_maps_to_itself(self):
        build = parse_text("libc.so\n")
        entry = build.entries[0]
        self.assertEqual(entry.destination, "libc.so")
        self.assertEqual(entry.source, "libc.so")

    def test_inline_block_keeps_body_and_lines(self):
        text = "name={\nline one\nline two\n}\n"
        build = parse_text(text)
        self.assertEqual(len(build.blocks), 1)
        block = build.blocks[0]
        self.assertEqual(block.body, ["line one", "line two"])
        self.assertEqual(block.start_line, 1)
        self.assertEqual(block.end_line, 4)

    def test_script_section_is_flagged(self):
        text = "[+script] .script = {\n#!/bin/sh\ndisplay_msg hi\n}\n"
        build = parse_text(text)
        self.assertEqual(len(build.scripts), 1)
        self.assertTrue(build.scripts[0].is_script)
        self.assertIn("display_msg", build.script_text)

    def test_continuation_lines_are_joined(self):
        text = "PATH=:/proc/boot \\\nLD_LIBRARY_PATH=:/lib procnto-smp-instr -v\n"
        build = parse_text(text)
        self.assertEqual(len(build.entries), 1)
        self.assertIn("procnto-smp-instr", build.entries[0].destination)

    def test_unclosed_block_is_reported(self):
        build = parse_text("name={\nline one\n")
        self.assertTrue(any("never closed" in err for err in build.parse_errors))

    def test_empty_attribute_brackets_are_reported(self):
        build = parse_text("[] /usr/bin/app=app\n")
        self.assertTrue(any("empty attribute" in err for err in build.parse_errors))

    def test_comments_are_collected_not_parsed(self):
        build = parse_text("# a comment\nlibc.so\n")
        self.assertEqual(len(build.comments), 1)
        self.assertEqual(len(build.entries), 1)

    def test_unknown_attribute_is_a_problem(self):
        build = parse_text("[perm=0644] /etc/conf=conf\n")
        problems = attribute_problems(build.entries[0].attributes)
        self.assertEqual(problems[0][1], "unknown-attribute")

    def test_flag_attribute_with_value_is_a_problem(self):
        build = parse_text("[ditto=yes] /usr/share=/usr/share\n")
        problems = attribute_problems(build.entries[0].attributes)
        self.assertEqual(problems[0][1], "flag-with-value")


if __name__ == "__main__":
    unittest.main()
