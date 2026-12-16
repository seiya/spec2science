"""The codex reading helper `read.py` (issue #534 PR-J3-a, F-J3-1), executed as the leaf runs
it: a subprocess over fixture files in a directory standing for the work tree."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools import leaf_contract

CAP = leaf_contract.CODEX_READ_ADVICE_BYTES
NAME = leaf_contract.CODEX_READ_HELPER_NAME


class CodexReadHelperTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tree = Path(self._tmp.name)
        (self.tree / NAME).write_text(leaf_contract.CODEX_READ_HELPER_TEXT, encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_helper(self, *args: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run([sys.executable, NAME, *args], cwd=self.tree,
                              capture_output=True, check=False, timeout=60)

    def read_all(self, *names: str) -> tuple[bytes, list[bytes]]:
        """Follow the helper's own `next:` commands to the end; the pages' file lines, joined,
        and each page's whole output."""
        pages: list[bytes] = []
        args = list(names)
        body = b""
        for _ in range(10_000):
            out = self.run_helper(*args)
            self.assertEqual(out.returncode, 0, out.stdout)
            pages.append(out.stdout)
            lines = out.stdout.splitlines(keepends=True)
            body += b"".join(ln for ln in lines if not ln.startswith(b"== read.py "))
            last = lines[-1].decode()
            if last == "== read.py end of all files\n":
                return body, pages
            match = re.search(r"next: python3 read\.py (.+)\n$", last)
            self.assertIsNotNone(match, last)
            args = match.group(1).split()
        self.fail("no end of all files")

    def test_pages_reassemble_the_files_exactly_and_stay_under_the_cap(self) -> None:
        unit = CAP // 100
        files = {
            "ascii.txt": "".join(f"line {i} " + "x" * (i % 300) + "\n" for i in range(1000)),
            "two_byte.txt": "".join("\u00e9" * (i % 900) + "\n" for i in range(300)),
            "four_byte.txt": "".join("\U0001d11e" * (i % 400) + "\n" for i in range(300)),
            "no_newline.txt": "".join(f"row {i}\n" for i in range(5000)) + "tail",
            "wide.txt": ("w" * (unit * 30) + "\n") * 7,
            "small.txt": "a\n",
        }
        whole = b""
        for name, text in files.items():
            (self.tree / name).write_text(text, encoding="utf-8")
            whole += text.encode() + (b"" if text.endswith("\n") else b"\n")
        self.assertGreater(len(whole), 3 * CAP)
        body, pages = self.read_all(*files)
        self.assertEqual(body, whole)
        for page in pages:
            self.assertLess(len(page), CAP)
        # The pages are filled across file boundaries: none but the last is under half the cap.
        for page in pages[:-1]:
            self.assertGreater(len(page), CAP // 2)

    def test_every_page_boundary_holds_the_cap(self) -> None:
        """Files whose sizes step over the cap byte by byte: whichever line is last on the page
        (a cut inside a file, a file's end, the end of all files), the page is under it."""
        (self.tree / "b.txt").write_text("b\n" * 3)
        for short in range(0, 400, 7):
            (self.tree / "a.txt").write_text("a" * (CAP - short - 1) + "\n" + "c\n")
            out = self.run_helper("a.txt", "b.txt", "a.txt").stdout
            self.assertLess(len(out), CAP, short)

    def test_the_lines_that_say_where_a_page_is(self) -> None:
        width = CAP // 50
        (self.tree / "f.txt").write_text("".join(f"{i:03d} " + "y" * (width - 5) + "\n"
                                                 for i in range(1, 101)))
        (self.tree / "g.txt").write_text("g\n")
        out = self.run_helper("f.txt", "g.txt").stdout.decode()
        last = out.count("\nyyy") + sum(1 for ln in out.splitlines() if ln[:3].isdigit())
        self.assertTrue(out.startswith("== read.py f.txt: from line 1 of 100\n001 "), out[:80])
        self.assertTrue(out.endswith(f"== read.py f.txt: lines 1-{last} of 100; next: "
                                     f"python3 read.py f.txt:{last + 1} g.txt\n"), out[-120:])
        self.assertEqual(self.run_helper("g.txt").stdout.decode(), (
            "== read.py g.txt: from line 1 of 1\ng\n== read.py g.txt: lines 1-1 of 1; end of "
            "file\n== read.py end of all files\n"))
        self.assertTrue(self.run_helper("f.txt:91").stdout.startswith(
            b"== read.py f.txt: from line 91 of 100\n091 "))

    def test_a_line_over_the_page_is_not_printed(self) -> None:
        size = CAP + 5
        (self.tree / "long.txt").write_text("short\n" + "z" * size + "\nafter\n")
        self.assertEqual(self.run_helper("long.txt", "b").stdout.decode().splitlines()[-1],
                         "== read.py long.txt: lines 1-1 of 3; next: "
                         "python3 read.py long.txt:2 b")
        over = self.run_helper("long.txt:2", "b")
        self.assertEqual(over.returncode, 0)
        piece = CAP // 4
        # A piece needs no raised budget: the line's command is not the row's script.
        self.assertLess(piece, leaf_contract.CODEX_EXEC_OUTPUT_BUDGET_TOKENS
                        * leaf_contract.CODEX_BYTES_PER_TOKEN)
        command = "sed -n '2p' long.txt | cut -b "
        self.assertEqual(over.stdout.decode(), (
            f"== read.py long.txt: line 2 is {size} bytes, too long for one page; read it in "
            f"pieces, one command each: `{command}1-{piece}`, then "
            f"`{command}{piece + 1}-{2 * piece}`, and so on to byte {size}; after it: "
            "python3 read.py long.txt:3 b\n"))
        # Each printed command, run as printed, returns its piece of the line and nothing else,
        # and the pieces to the stated last byte are the whole line.
        pieces = b""
        for a in range(1, size + 1, piece):
            got = subprocess.run(["/bin/sh", "-c", f"{command}{a}-{a + piece - 1}"],
                                 cwd=self.tree, capture_output=True, check=True).stdout
            self.assertLessEqual(len(got), piece + 1)
            pieces += got.rstrip(b"\n")
        self.assertEqual(pieces, b"z" * size)
        (self.tree / "last.txt").write_text("a\n" + "q" * (CAP + 1) + "\n")
        self.assertTrue(self.run_helper("last.txt:2").stdout.endswith(
            b"; after it: end of all files\n"))
        # A long line that follows another file on the page starts the next page.
        (self.tree / "s.txt").write_text("s\n")
        self.assertTrue(self.run_helper("s.txt", "last.txt:2").stdout.endswith(
            b"== read.py next: python3 read.py last.txt:2\n"))

    def test_a_file_that_cannot_be_read_is_named_and_the_others_are_printed(self) -> None:
        (self.tree / "f.txt").write_text("a\nb\n")
        (self.tree / "empty.txt").write_text("")
        os.symlink(self.tree / "f.txt", self.tree / "link.txt")
        for bad in ("absent.txt", "link.txt", "f.txt:0", "f.txt:3", "f.txt:x"):
            with self.subTest(bad):
                out = self.run_helper(bad, "f.txt")
                self.assertEqual(out.returncode, 2)
                lines = out.stdout.splitlines()
                self.assertTrue(lines[0].startswith(b"== read.py "), lines)
                self.assertEqual(lines[2:4], [b"a", b"b"])
                self.assertEqual(lines[-1], b"== read.py end of all files")
        self.assertEqual(self.run_helper("empty.txt").stdout,
                         b"== read.py empty.txt: empty file\n== read.py end of all files\n")
        usage = self.run_helper()
        self.assertEqual((usage.returncode, usage.stdout.count(b"\n")), (2, 1))

    def test_the_codex_reader_row_says_how_to_run_the_helper(self) -> None:
        """The row gives the call to write, its first line included (without it a page reaches
        the leaf cut), and names the helper as a host seed the leaf must not edit."""
        row = leaf_contract.WORKSHOP_READER_TOOL_SURFACE_TEXT["codex_cli"]
        for phrase in (leaf_contract.CODEX_READ_EXEC_PRAGMA + "\ntext((await tools.exec_command("
                       f'{{cmd: "python3 {NAME} <file> <file> ..."}})).output);\n',
                       "until it says `end of all files`", "print one page per `exec`",
                       f"`{NAME}` is a host seed like `CONTRACT.md` \u2014 the host placed it, "
                       "though the list of seeds in your work-tree contract does not name it: "
                       "do not edit it"):
            self.assertEqual(row.count(phrase), 1, phrase)

    def test_the_only_number_in_the_script_is_the_cap(self) -> None:
        numbers = re.findall(r"\d{2,}", leaf_contract.CODEX_READ_HELPER_TEXT)
        self.assertEqual(set(numbers), {str(CAP)})
        self.assertLess(CAP, leaf_contract.CODEX_READ_BUDGET_BYTES)


if __name__ == "__main__":
    unittest.main()
