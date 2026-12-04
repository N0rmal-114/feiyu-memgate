"""Every link between the repository's Markdown files leads somewhere.

A relative link has to name a file or folder that is in the repository, and a `#section` on a Markdown
file has to be one of its headings (as GitHub names them). Links that leave the repository are not
followed: the tests make no network calls. A page that is moved or a heading that is reworded shows up
here instead of as a dead link on the project's front page.
"""
import pathlib
import posixpath
import re
import subprocess
import unittest
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent.parent
# Reports about other projects quote their files and headings; those are not links into this repository.
SKIPPED = ("research/",)

FENCE = re.compile(r"^\s*(```|~~~)")
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
INLINE_CODE = re.compile(r"`[^`\n]*`")
MARKDOWN_LINK = re.compile(r"\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
HTML_LINK = re.compile(r"\b(?:href|src|srcset)=\"([^\"]+)\"")
ANCHOR_TAG = re.compile(r"<a\s+(?:name|id)=\"([^\"]+)\"")


def tracked_markdown():
    done = subprocess.run(["git", "ls-files", "-z", "*.md"], cwd=ROOT, capture_output=True, check=True)
    names = [name for name in done.stdout.decode("utf-8").split("\0") if name]
    return [name for name in names if not name.startswith(SKIPPED)]


def prose_lines(text):
    """The lines outside fenced code blocks."""
    fenced = False
    for line in text.splitlines():
        if FENCE.match(line):
            fenced = not fenced
            continue
        if not fenced:
            yield line


def slug(heading):
    """The fragment GitHub gives a heading: the text of its links, lower case, punctuation dropped."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", heading)
    text = re.sub(r"<[^>]+>", "", text).replace("`", "").replace("*", "")
    text = re.sub(r"[^\w\- ]", "", text.strip().lower())
    return text.replace(" ", "-")


def anchors(text):
    seen = {}
    found = set()
    for line in prose_lines(text):
        match = HEADING.match(line)
        if match:
            name = slug(match.group(2))
            count = seen.get(name, 0)
            seen[name] = count + 1
            found.add(name if not count else "%s-%d" % (name, count))
        found.update(ANCHOR_TAG.findall(line))
    return found


def links(text):
    for line in prose_lines(text):
        line = INLINE_CODE.sub("", line)
        for target in MARKDOWN_LINK.findall(line):
            yield target
        for value in HTML_LINK.findall(line):
            # srcset may list several images, each followed by a size.
            for part in value.split(","):
                if part.strip():
                    yield part.strip().split()[0]


def broken_links():
    files = tracked_markdown()
    texts = {name: (ROOT / name).read_text(encoding="utf-8") for name in files}
    known = {}
    out = []
    for name in files:
        for target in links(texts[name]):
            if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target) or target.startswith("//"):
                continue
            path, _, fragment = target.partition("#")
            path = urllib.parse.unquote(path.split("?")[0])
            fragment = urllib.parse.unquote(fragment)
            if path:
                where = posixpath.normpath(posixpath.join(posixpath.dirname(name), path))
                if where.startswith(".."):
                    out.append("%s: %s leaves the repository" % (name, target))
                    continue
                if not (ROOT / where).exists():
                    out.append("%s: %s is not in the repository" % (name, target))
                    continue
            else:
                where = name
            if fragment and where.lower().endswith(".md") and (ROOT / where).is_file():
                if where not in known:
                    known[where] = anchors(texts.get(where) or (ROOT / where).read_text(encoding="utf-8"))
                if fragment.lower() not in known[where]:
                    out.append("%s: %s names no heading of %s" % (name, target, where))
    return out


class DocsLinksTest(unittest.TestCase):
    def test_every_relative_link_leads_to_a_file_and_a_heading(self):
        self.assertEqual(broken_links(), [])

    def test_the_headings_of_a_page_get_the_fragments_github_gives_them(self):
        page = "# A\n\n## 公开数据集：PerLTQA 与 LoCoMo\n\n### [mem0](https://example.invalid/x)\n\n## `fast_scan`，默认关\n\n## Same\n\n## Same\n"
        self.assertEqual(anchors(page), {"a", "公开数据集perltqa-与-locomo", "mem0", "fast_scan默认关", "same", "same-1"})

    def test_a_heading_inside_a_code_block_is_not_a_heading(self):
        self.assertEqual(anchors("```\n# not one\n```\n\n# One\n"), {"one"})


if __name__ == "__main__":
    for line in broken_links():
        print(line)
