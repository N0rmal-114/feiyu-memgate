"""The gateway's version is written in several places; they have to say the same thing.

A release that changes one of them and forgets another ships a package whose number does not match its
changelog, which is how the number stayed at 0.1.0 through a month of changes.
"""
import contextlib
import io
import pathlib
import re
import tomllib
import unittest

import feiyu_memgate
from feiyu_memgate import cli

ROOT = pathlib.Path(__file__).resolve().parent.parent


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


class VersionTest(unittest.TestCase):
    def test_the_version_is_three_numbers(self):
        self.assertRegex(feiyu_memgate.__version__, r"^\d+\.\d+\.\d+$")

    def test_pyproject_carries_the_same_version_as_the_package(self):
        declared = tomllib.loads(read("pyproject.toml"))["project"]["version"]
        self.assertEqual(declared, feiyu_memgate.__version__)

    def test_the_newest_numbered_section_of_the_changelog_is_this_version(self):
        # A section named "未发布" may sit above it; the first heading that starts with a number is the
        # newest release, and it has to be the one the package says it is.
        numbered = re.findall(r"^## (\d+\.\d+\.\d+)\b", read("CHANGELOG.md"), flags=re.M)
        self.assertTrue(numbered, "the changelog has no numbered section")
        self.assertEqual(numbered[0], feiyu_memgate.__version__)

    def test_changelog_versions_go_down_and_none_is_repeated(self):
        numbered = re.findall(r"^## (\d+\.\d+\.\d+)\b", read("CHANGELOG.md"), flags=re.M)
        as_numbers = [tuple(int(part) for part in version.split(".")) for version in numbered]
        self.assertEqual(as_numbers, sorted(set(as_numbers), reverse=True))

    def test_both_readmes_show_this_version(self):
        for name, sentence in (("README.md", "版本 %s。"), ("README.en.md", "Version %s.")):
            with self.subTest(name=name):
                text = read(name)
                badges = re.findall(r"img\.shields\.io/badge/status-([0-9.]+)-", text)
                self.assertEqual(badges, [feiyu_memgate.__version__])
                self.assertIn(sentence % feiyu_memgate.__version__, text)

    def test_the_command_line_says_which_version_it_is(self):
        # A problem report starts with the version; nobody should have to open Python to find it.
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as stop:
            cli.main(["--version"])
        self.assertEqual(stop.exception.code, 0)
        self.assertEqual(out.getvalue().strip(), "feiyu-memgate " + feiyu_memgate.__version__)


if __name__ == "__main__":
    unittest.main()
