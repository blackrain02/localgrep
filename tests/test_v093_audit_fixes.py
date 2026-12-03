import unittest
import os
import tempfile
import subprocess
from unittest.mock import patch

from localgrep.audit_diff import scan_lines_for_issues
from localgrep.patch import apply_patch
from localgrep.schema import get_model_schema
from localgrep.events import get_event_map
from localgrep.contract import extract_contract, extract_vue_contract
from localgrep.lint_fast import lint_fast_file
from localgrep.router import lookup_route
from localgrep.topo import get_project_topology
from localgrep.sample import get_sample_record
from localgrep.callers import find_callers


class TestAuditSecretMatrix(unittest.TestCase):
    def test_detects_all_new_secret_patterns_without_false_positive_hex(self):
        secrets = [
            "ghp_" + "16C7e42F292c6912E7710c838347Ae178B4a",
            "gho_" + "16C7e42F292c6912E7710c838347Ae178B4a",
            "sk_live_" + "51H1234567890abcdef1234",
            "xoxb-" + "1234567890-1234567890-abcdef",
            "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9." + "eyJzdWIiOiIxMjM0NTY3ODkwIn0." + "dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
            "postgres://" + "admin:SuperSecret99@db.example.com:5432/app",
            "AIza" + "SyDummyGoogleApiKey1234567890123456789",
            "sk-proj-" + "DummyOpenAiProjectKey1234567890abcdef",
            "SG." + "DummySendGridKey12345." + "DummySecret67890abcdef",
            "SK" + "0123456789abcdef" * 2,
            "npm_" + "1234567890abcdefghijklmnopqrstuvwxyz",
            "pass" + "word = 'MyHardcodedPassword123'",
            "api_" + "key: deadbeef1234567890abcdef",
        ]
        for s in secrets:
            issues = scan_lines_for_issues([(1, f"$v = '{s}';" if "=" not in s and ":" not in s else s)], "t.php")
            self.assertTrue(len(issues) >= 1, f"Missed secret: {s}")

        benign = scan_lines_for_issues([(1, "$hash = 'a1b2c3d4e5f60718293a4b5c6d7e8f90';")], "t.php")
        self.assertEqual(benign, [])


class TestPatchCrlfPreservation(unittest.TestCase):
    def test_preserves_crlf_line_endings(self):
        with tempfile.TemporaryDirectory() as td:
            fpath = os.path.join(td, "crlf.php")
            with open(fpath, "wb") as f:
                f.write(b"<?php\r\nclass X {\r\n    public function a() { return 1; }\r\n}\r\n")
            res = apply_patch(fpath, "return 1;", "return 42;", cwd=td)
            self.assertEqual(res["status"], "ok")
            with open(fpath, "rb") as f:
                data = f.read()
            self.assertEqual(data.count(b"\r\n"), 4)
            self.assertIn(b"return 42;", data)


class TestSchemaAlterAndRelations(unittest.TestCase):
    def test_reads_schema_table_alters_and_complex_relations(self):
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, "app/Models"), exist_ok=True)
            os.makedirs(os.path.join(td, "database/migrations"), exist_ok=True)
            with open(os.path.join(td, "app/Models/User.php"), "w") as f:
                f.write(
                    "<?php\nnamespace App\\Models;\nclass User {\n"
                    "    public function orders() {\n"
                    "        if (true) { return $this->hasMany(Order::class); }\n"
                    "    }\n"
                    "}\n"
                )
            with open(os.path.join(td, "database/migrations/2025_01_01_create_users_table.php"), "w") as f:
                f.write("<?php\nSchema::create('users', function (Blueprint $table) {\n    $table->id();\n    $table->string('email');\n    $table->rememberToken();\n});\n")
            with open(os.path.join(td, "database/migrations/2025_02_01_add_2fa_columns.php"), "w") as f:
                f.write("<?php\nSchema::table('users', function (Blueprint $table) {\n    $table->text('two_factor_secret')->nullable();\n});\n")

            sc = get_model_schema("User", td)
            col_names = [c["name"] for c in sc["columns"]]
            self.assertIn("remember_token", col_names)
            self.assertIn("two_factor_secret", col_names)
            rel_names = [r["name"] for r in sc["relations"]]
            self.assertIn("orders", rel_names)


class TestEventMapObservers(unittest.TestCase):
    def test_detects_model_observe_and_observed_by(self):
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, "app/Providers"), exist_ok=True)
            os.makedirs(os.path.join(td, "app/Models"), exist_ok=True)
            os.makedirs(os.path.join(td, "app/Observers"), exist_ok=True)
            with open(os.path.join(td, "app/Observers/ProductObserver.php"), "w") as f:
                f.write("<?php\nclass ProductObserver {}\n")
            with open(os.path.join(td, "app/Providers/AppServiceProvider.php"), "w") as f:
                f.write("<?php\nProduct::observe(ProductObserver::class);\n")
            with open(os.path.join(td, "app/Models/Order.php"), "w") as f:
                f.write("<?php\n#[ObservedBy([ProductObserver::class])]\nclass Order {}\n")

            res = get_event_map("", td)
            self.assertIn("eloquent.observer: Product", res["events"])
            self.assertIn("eloquent.observer: Order", res["events"])


class TestContractAndLintFixes(unittest.TestCase):
    def test_vue_generic_define_props_keeps_closing_parens(self):
        vue = "<script setup lang=\"ts\">\nconst props = defineProps<{ title: string }>()\n</script>\n"
        c = extract_vue_contract(vue)
        self.assertIn("defineProps<{ title: string }>()", c)

    def test_contract_missing_explicit_path_returns_error(self):
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, "app/Models"), exist_ok=True)
            with open(os.path.join(td, "app/Models/User.php"), "w") as f:
                f.write("<?php\nclass User {}\n")
            res = extract_contract("/totally/bogus/path/User.php", cwd=td)
            self.assertEqual(res["status"], "error")

    def test_lint_fast_catches_unresolved_vue_import(self):
        with tempfile.TemporaryDirectory() as td:
            vpath = os.path.join(td, "Comp.vue")
            with open(vpath, "w") as f:
                f.write("<template><div>hi</div></template>\n<script setup>\nimport Foo from './MissingComp.vue';\n</script>\n")
            res = lint_fast_file(vpath, cwd=td)
            self.assertEqual(res["status"], "error")
            self.assertIn("Unresolved import path", res["issues"][0]["message"])


class TestRouteTopoSampleFixes(unittest.TestCase):
    def test_route_ignores_short_fuzzy_substring_noise(self):
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, "routes"), exist_ok=True)
            with open(os.path.join(td, "routes/web.php"), "w") as f:
                f.write("<?php\nRoute::get('/intelligence/knowledge', [KController::class, 'index']);\n")
            res = lookup_route("zz-no", td)
            self.assertEqual(res["results"], [])

    def test_topo_reads_modules_statuses_json(self):
        with tempfile.TemporaryDirectory() as td:
            with open(os.path.join(td, "composer.json"), "w") as f:
                f.write('{"require": {"laravel/framework": "^13.0"}}')
            with open(os.path.join(td, "modules_statuses.json"), "w") as f:
                f.write('{"CRM": true, "Baran": true, "Legacy": false}')
            res = get_project_topology(td)
            self.assertEqual(res["modules_count"], 2)
            self.assertEqual(res["modules"], ["Baran", "CRM"])

    def test_sample_masks_user_names_as_pii(self):
        fake = {"id": 1, "name": "Javad", "first_name": "Javad", "last_name": "Ahmadi", "email": "j@example.com"}
        with patch("localgrep.sample.fetch_sample_row", return_value=fake):
            res = get_sample_record("users", cwd=".")
            by_col = {f["column"]: f["value"] for f in res["fields"]}
            self.assertNotIn("Javad", by_col["name"])
            self.assertNotIn("Ahmadi", by_col["last_name"])


if __name__ == "__main__":
    unittest.main()
