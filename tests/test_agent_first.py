import unittest
import os
import sys
import tempfile
import subprocess
from unittest.mock import patch

from localgrep.scanner import py_find_files, py_search_text
from localgrep.daemon import search_literal_scoped
from localgrep.slice import extract_file_slice

REPO_ROOT = "/home/javad/www/localgrep"


class TestPurePythonScannerFallback(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.cwd = self.temp_dir.name
        os.makedirs(os.path.join(self.cwd, "app"), exist_ok=True)
        os.makedirs(os.path.join(self.cwd, "node_modules", "pkg"), exist_ok=True)
        with open(os.path.join(self.cwd, "app", "Config.php"), "w") as f:
            f.write("<?php\n$a = env('MULTI_LANG');\n$b = env('APP_LOCALE');\n")
        with open(os.path.join(self.cwd, "app", "Lang.php"), "w") as f:
            f.write("<?php\nreturn ['title' => 'سبد خرید'];\n")
        with open(os.path.join(self.cwd, "node_modules", "pkg", "index.js"), "w") as f:
            f.write("const x = 'MULTI_LANG';\n")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_py_find_files_skips_node_modules(self):
        files = py_find_files(self.cwd, ["."])
        self.assertIn("app/Config.php", files)
        self.assertIn("app/Lang.php", files)
        self.assertFalse(any("node_modules" in f for f in files))

    def test_py_search_text_regex_alternation(self):
        res = py_search_text("MULTI_LANG|APP_LOCALE", self.cwd, ["app"], fixed_string=False)
        self.assertEqual(len(res), 2)
        self.assertEqual(res[0]["filepath"], "app/Config.php")

    def test_search_literal_scoped_without_rg_binary(self):
        with patch("localgrep.scanner.has_rg", return_value=False):
            res = search_literal_scoped("سبد خرید", self.cwd, ["app"], top_k=5)
            self.assertEqual(len(res), 1)
            self.assertEqual(res[0]["filepath"], "app/Lang.php")

            files = search_literal_scoped("MULTI_LANG|سبد خرید", self.cwd, ["app"], is_regex=True, files_only=True)
            fps = [r["filepath"] for r in files]
            self.assertIn("app/Config.php", fps)
            self.assertIn("app/Lang.php", fps)


class TestSliceLiteralFallback(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.cwd = self.temp_dir.name
        self.vue_path = os.path.join(self.cwd, "Modal.vue")
        lines = ["<script setup>\n", "const step = ref(1);\n", "</script>\n", "<template>\n"]
        lines += [f"  <div>line {i}</div>\n" for i in range(1, 35)]
        lines.append('  <div v-if="step === 6">Special Step Six</div>\n')
        lines += [f"  <div>after {i}</div>\n" for i in range(1, 25)]
        lines.append("</template>\n")
        with open(self.vue_path, "w") as f:
            f.writelines(lines)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_slice_falls_back_to_literal_window_for_expression(self):
        res = extract_file_slice("Modal.vue", "step === 6", cwd=self.cwd)
        self.assertEqual(res["status"], "ok")
        self.assertIn("Special Step Six", res["skeleton"])
        self.assertIn("pruned", res["skeleton"])

    def test_slice_errors_honestly_when_text_absent(self):
        res = extract_file_slice("Modal.vue", "nonexistent_symbol_xyz", cwd=self.cwd)
        self.assertEqual(res["status"], "error")
        self.assertIn("was not found", res["message"])


class TestCliAgentFirstModes(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.cwd = self.temp_dir.name
        os.makedirs(os.path.join(self.cwd, "app"), exist_ok=True)
        for i in range(1, 7):
            with open(os.path.join(self.cwd, "app", f"Item{i}.php"), "w") as f:
                f.write(f"<?php\nclass Item{i} {{\n    public $tag = 'SHARED_MARKER_{i}';\n    public $common = 'COMMON_TOKEN';\n}}\n")
        with open(os.path.join(self.cwd, "app", "Fa.php"), "w") as f:
            f.write("<?php\n$msg = 'تست دقیق فارسی';\n")

    def tearDown(self):
        self.temp_dir.cleanup()

    def _run_cli(self, *cli_args):
        return subprocess.run(
            [sys.executable, os.path.join(REPO_ROOT, "localgrep", "cli.py"), *cli_args],
            cwd=self.cwd,
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_regex_alternation_and_compact_output(self):
        proc = self._run_cli("-e", "SHARED_MARKER_2|SHARED_MARKER_5", "--compact")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("app/Item2.php:", proc.stdout)
        self.assertIn("app/Item5.php:", proc.stdout)
        self.assertNotIn("===", proc.stdout)

    def test_files_only_flag_replaces_rg_l(self):
        proc = self._run_cli("COMMON_TOKEN", "-l")
        self.assertEqual(proc.returncode, 0)
        lines = [l.strip() for l in proc.stdout.strip().splitlines() if l.strip()]
        self.assertEqual(len(lines), 6)

    def test_exact_flag_supports_persian_across_repo(self):
        proc = self._run_cli("تست دقیق فارسی", "--exact", "--compact")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("app/Fa.php:", proc.stdout)


if __name__ == "__main__":
    unittest.main()
