import unittest
import os
import sys
import json
import tempfile
import subprocess

from localgrep.daemon import get_candidates, search_literal_scoped
from localgrep.slice import extract_file_slice
from localgrep.error_decode import decode_error, is_application_frame
from localgrep.router import lookup_route
from localgrep.audit_diff import get_untracked_files, audit_file_direct
from localgrep.selftest import run_selftest

REPO_ROOT = "/home/javad/www/localgrep"
DEMO_DIR = "/home/javad/www/demo"


class TestPathScopedSearch(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.cwd = self.temp_dir.name
        os.makedirs(os.path.join(self.cwd, "app", "Services"), exist_ok=True)
        os.makedirs(os.path.join(self.cwd, "resources", "js", "Lang", "Public"), exist_ok=True)
        os.makedirs(os.path.join(self.cwd, "vendor", "bina", "shop", "routes"), exist_ok=True)

        with open(os.path.join(self.cwd, "app", "Services", "AlphaService.php"), "w") as f:
            f.write("<?php\nclass AlphaService {\n    public function processToken() { return 'alpha'; }\n}\n")
        with open(os.path.join(self.cwd, "app", "Services", "BetaService.php"), "w") as f:
            f.write("<?php\nclass BetaService {\n    public function processToken() { return 'beta'; }\n}\n")
        with open(os.path.join(self.cwd, "resources", "js", "Lang", "Public", "fa.ts"), "w") as f:
            f.write("export default {\n    cart: 'سبد خرید',\n    checkout: 'تکمیل خرید',\n};\n")
        with open(os.path.join(self.cwd, "vendor", "bina", "shop", "routes", "web.php"), "w") as f:
            f.write("<?php\nRoute::get('/shop-special', [ShopController::class, 'index']);\n")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_scoped_search_to_single_file(self):
        res = get_candidates("processToken", self.cwd, top_k=5, search_dirs=["app/Services/BetaService.php"], explicit_paths=True)
        self.assertTrue(len(res) >= 1)
        for r in res:
            self.assertEqual(r["filepath"], "app/Services/BetaService.php")

    def test_scoped_search_includes_vendor_when_explicit(self):
        res = get_candidates("ShopController", self.cwd, top_k=5, search_dirs=["vendor/bina/shop/routes/web.php"], explicit_paths=True)
        self.assertTrue(len(res) >= 1)
        self.assertIn("vendor/bina/shop/routes/web.php", res[0]["filepath"])

    def test_scoped_search_persian_literal_in_lang_file(self):
        res = get_candidates("سبد خرید", self.cwd, top_k=5, search_dirs=["resources/js/Lang/Public/fa.ts"], explicit_paths=True)
        self.assertTrue(len(res) >= 1)
        self.assertEqual(res[0]["filepath"], "resources/js/Lang/Public/fa.ts")
        self.assertIn("سبد خرید", res[0]["snippet"])

    def test_cli_nonexistent_path_returns_error(self):
        proc = subprocess.run(
            [sys.executable, os.path.join(REPO_ROOT, "localgrep", "cli.py"), "processToken", "does/not/exist.php"],
            cwd=self.cwd,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("not found", proc.stdout.lower() + proc.stderr.lower())


class TestSubcommandHelp(unittest.TestCase):
    def test_patch_help_exits_zero(self):
        proc = subprocess.run(
            [sys.executable, os.path.join(REPO_ROOT, "localgrep", "cli.py"), "patch", "--help"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("Usage: lg patch", proc.stdout)
        self.assertNotIn("Search block is required", proc.stdout + proc.stderr)

    def test_other_subcommands_help_exit_zero(self):
        for sub in ("route", "slice", "verify-patch", "error-decode", "audit-diff"):
            proc = subprocess.run(
                [sys.executable, os.path.join(REPO_ROOT, "localgrep", "cli.py"), sub, "-h"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(proc.returncode, 0, f"Failed for {sub} -h")
            self.assertIn("Usage: lg", proc.stdout)


class TestVueSectionSlice(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.cwd = self.temp_dir.name
        self.vue_path = os.path.join(self.cwd, "TestComp.vue")
        with open(self.vue_path, "w") as f:
            f.write(
                "<script setup lang=\"ts\">\n"
                "import { ref } from 'vue';\n"
                "const count = ref(0);\n"
                "function inc() { count.value++; }\n"
                "</script>\n\n"
                "<template>\n"
                "  <div class=\"card\">\n"
                "    <button @click=\"inc\">{{ count }}</button>\n"
                "  </div>\n"
                "</template>\n\n"
                "<style scoped>\n"
                ".card { color: red; }\n"
                "</style>\n"
            )

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_slice_vue_template_angle_brackets(self):
        res = extract_file_slice("TestComp.vue", "<template>", cwd=self.cwd)
        self.assertEqual(res["status"], "ok")
        self.assertIn("<template>", res["skeleton"])
        self.assertIn("<button @click=\"inc\">", res["skeleton"])
        self.assertIn("pruned", res["skeleton"])
        self.assertNotIn("const count = ref(0)", res["skeleton"])

    def test_slice_vue_template_plain(self):
        res = extract_file_slice("TestComp.vue", "template", cwd=self.cwd)
        self.assertEqual(res["status"], "ok")
        self.assertIn("<template>", res["skeleton"])

    def test_slice_vue_script_section(self):
        res = extract_file_slice("TestComp.vue", "<script>", cwd=self.cwd)
        self.assertEqual(res["status"], "ok")
        self.assertIn("const count = ref(0);", res["skeleton"])
        self.assertNotIn("<button @click", res["skeleton"])


class TestErrorDecodeInternalFrames(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.cwd = self.temp_dir.name
        os.makedirs(os.path.join(self.cwd, "app", "Services"), exist_ok=True)
        with open(os.path.join(self.cwd, "app", "Services", "FileSync.php"), "w") as f:
            f.write("<?php\nnamespace App\\Services;\nclass FileSync {\n    public function sync() {\n        touch('/tmp/x');\n    }\n}\n")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_internal_function_not_app_frame(self):
        self.assertFalse(is_application_frame("[internal function]"))
        self.assertFalse(is_application_frame("{main}"))
        self.assertFalse(is_application_frame("eval()'d code"))

    def test_skips_internal_function_for_real_app_frame(self):
        log_text = (
            "[2026-12-01 15:43:12] local.ERROR: touch(): Utime failed: Operation not permitted "
            '{"exception":"[object] (ErrorException(code: 0): touch(): Utime failed: Operation not permitted at /vendor/laravel/framework/src/Illuminate/Foundation/Bootstrap/HandleExceptions.php:255)\n'
            "[stacktrace]\n"
            "#0 [internal function]: Illuminate\\Foundation\\Bootstrap\\HandleExceptions->{closure}()\n"
            f"#1 {self.cwd}/vendor/laravel/framework/src/Illuminate/Foundation/Bootstrap/HandleExceptions.php(266): forward()\n"
            f"#2 {self.cwd}/app/Services/FileSync.php(5): touch('/tmp/x')\n"
            "#3 {main}\n"
            '"}'
        )
        res = decode_error(log_text, cwd=self.cwd)
        self.assertEqual(res["status"], "ok")
        self.assertIsNotNone(res["innermost_frame"])
        self.assertEqual(res["innermost_frame"]["rel_path"], "app/Services/FileSync.php")
        self.assertEqual(res["innermost_frame"]["line"], 5)


class TestRouteFilters(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.cwd = self.temp_dir.name
        os.makedirs(os.path.join(self.cwd, "routes"), exist_ok=True)
        with open(os.path.join(self.cwd, "routes", "web.php"), "w") as f:
            f.write(
                "<?php\n"
                "use App\\Http\\Controllers\\OrderController;\n"
                "Route::get('/wholesale/apply', [OrderController::class, 'wholesale'])->name('wholesale.apply');\n"
                "Route::get('/admin/tickets', [OrderController::class, 'tickets'])->name('admin.tickets.index');\n"
                "Route::post('/admin/orders', [OrderController::class, 'store'])->name('admin.orders.store');\n"
                "Route::get('/about', [OrderController::class, 'about'])->name('pages.about');\n"
            )

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_route_name_comma_separated_filter(self):
        res = lookup_route("--name=wholesale,tickets", cwd=self.cwd)
        self.assertEqual(res["status"], "ok")
        names = [r["name"] for r in res["results"]]
        self.assertIn("wholesale.apply", names)
        self.assertIn("admin.tickets.index", names)
        self.assertNotIn("pages.about", names)

    def test_route_path_filter(self):
        res = lookup_route("--path=admin/orders", cwd=self.cwd)
        self.assertEqual(res["status"], "ok")
        uris = [r["uri"] for r in res["results"]]
        self.assertIn("/admin/orders", uris)
        self.assertEqual(len(uris), 1)

    def test_route_combined_method_name_path(self):
        res = lookup_route("POST --name=admin --path=admin/orders", cwd=self.cwd)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(len(res["results"]), 1)
        self.assertEqual(res["results"][0]["name"], "admin.orders.store")


class TestAuditDiffUntrackedOptimization(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.cwd = self.temp_dir.name
        subprocess.run(["git", "init"], cwd=self.cwd, capture_output=True, check=True)
        with open(os.path.join(self.cwd, "dump.sql"), "w") as f:
            f.write("SELECT * FROM users;\n")
        with open(os.path.join(self.cwd, "big.txt"), "w") as f:
            f.write("x" * (600 * 1024))
        with open(os.path.join(self.cwd, "bad.php"), "w") as f:
            f.write("<?php\ndd($x);\n")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_skips_sql_and_oversized_untracked_keeps_php(self):
        untracked = get_untracked_files(self.cwd)
        self.assertNotIn("dump.sql", untracked)
        self.assertIn("bad.php", untracked)
        self.assertEqual(audit_file_direct(os.path.join(self.cwd, "big.txt"), "big.txt"), [])
        self.assertTrue(len(audit_file_direct(os.path.join(self.cwd, "bad.php"), "bad.php")) >= 1)


class TestSelftestAndMcp(unittest.TestCase):
    def test_selftest_search_accuracy_non_empty_detail(self):
        res = run_selftest(cwd=DEMO_DIR)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["failed"], 0)
        acc = [t for t in res["tests"] if t["name"] == "search_accuracy"][0]
        self.assertFalse(acc["detail"].endswith(": "))

    def test_mcp_server_lists_all_tools(self):
        py_bin = "/home/javad/.local/localgrep/venv/bin/python"
        if not os.path.isfile(py_bin):
            py_bin = sys.executable
        proc = subprocess.Popen(
            [py_bin, os.path.join(REPO_ROOT, "localgrep", "mcp_server.py")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            init_req = json.dumps({
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "test", "version": "1.0"}},
            }) + "\n"
            proc.stdin.write(init_req)
            proc.stdin.flush()
            init_resp = json.loads(proc.stdout.readline())
            self.assertIn("result", init_resp)

            notif = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
            proc.stdin.write(notif)
            proc.stdin.flush()

            list_req = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}) + "\n"
            proc.stdin.write(list_req)
            proc.stdin.flush()
            list_resp = json.loads(proc.stdout.readline())
            tool_names = [t["name"] for t in list_resp["result"]["tools"]]
            for expected in ("localgrep_search", "localgrep_factory", "localgrep_importgraph", "localgrep_diff_context", "localgrep_selftest", "localgrep_error_decode", "localgrep_patch"):
                self.assertIn(expected, tool_names)
        finally:
            proc.terminate()
            proc.wait(timeout=3)


if __name__ == "__main__":
    unittest.main()
