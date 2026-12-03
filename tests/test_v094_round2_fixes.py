import os
import tempfile
import unittest
from pathlib import Path

from localgrep.audit_diff import scan_lines_for_issues
from localgrep.contract import extract_php_contract
from localgrep.daemon import search_literal_scoped
from localgrep.lint_fast import lint_vue
from localgrep.schema import parse_migration_columns
from localgrep.state_map import parse_vue_reactive_elements


class TestV094Round2Fixes(unittest.TestCase):
    def test_schema_drops_renames_and_chronological_sort(self):
        with tempfile.TemporaryDirectory() as tmp:
            mig_dir = Path(tmp) / "database" / "migrations"
            mig_dir.mkdir(parents=True)

            # Create migration
            (mig_dir / "2024_01_01_000001_create_orders_table.php").write_text(
                """<?php
Schema::create('orders', function (Blueprint $table) {
    $table->id();
    $table->string('delivery_date')->nullable();
    $table->integer('shipping')->default(0);
    $table->integer('service')->default(0);
    $table->timestamps();
    $table->softDeletes();
});
""",
                encoding="utf-8",
            )

            # Alter migration in a subdirectory or unsorted order
            sub_dir = mig_dir / "updates"
            sub_dir.mkdir()
            (sub_dir / "2024_02_01_000002_update_orders_table.php").write_text(
                """<?php
Schema::table('orders', function (Blueprint $table) {
    $table->dropColumn(['delivery_date', 'service']);
    $table->renameColumn('shipping', 'shipping_cost');
    $table->dropSoftDeletes();
});
""",
                encoding="utf-8",
            )

            col_names = [c["name"] for c in parse_migration_columns("orders", tmp)]
            self.assertIn("id", col_names)
            self.assertIn("shipping_cost", col_names)
            self.assertNotIn("delivery_date", col_names)
            self.assertNotIn("service", col_names)
            self.assertNotIn("shipping", col_names)
            self.assertNotIn("deleted_at", col_names)

    def test_state_map_single_line_define_props(self):
        script = "const props = defineProps({ a: String, b: Number, c: Boolean })"
        res = parse_vue_reactive_elements(script)
        self.assertEqual(sorted(res["props"]), ["a", "b", "c"])

    def test_lint_fast_ts_esm_js_import_resolves_ts(self):
        with tempfile.TemporaryDirectory() as tmp:
            js_dir = Path(tmp) / "resources" / "js" / "lib"
            js_dir.mkdir(parents=True)
            (js_dir / "conditions.ts").write_text("export const ok = true;\n", encoding="utf-8")

            vue_file = Path(tmp) / "resources" / "js" / "Comp.vue"
            vue_content = """<script setup lang="ts">
import { ok } from '@/lib/conditions.js'
</script>
<template><div v-if="ok">Hi</div></template>
"""
            vue_file.write_text(vue_content, encoding="utf-8")
            issues = lint_vue(str(vue_file), vue_content.splitlines(True), cwd=tmp)
            unresolved = [i for i in issues if "Unresolved import" in i.get("message", "")]
            self.assertEqual(unresolved, [])

    def test_audit_diff_secrets_and_placeholders(self):
        glpat = "glpat-" + "AbCdEfGhIjKlMnOpQrSt"
        discord = "https://discord" + ".com/api/webhooks/123456789012345678/AbCdEfGhIjKlMnOpQrStUvWxYz"
        aws_sec = "AWS_SECRET" + ' = "' + "wJalrXUtnFEMI/K7MDENG/bPxRfiCY" + 'EXAMPLEKEY"'

        issues_real = scan_lines_for_issues(
            [
                (1, f"token = '{glpat}'"),
                (2, f"hook = '{discord}'"),
                (3, aws_sec),
            ],
            "app/config.php",
        )
        descs = {i["description"] for i in issues_real}
        self.assertIn("GitLab Personal Access Token", descs)
        self.assertIn("Discord Webhook URL", descs)
        self.assertIn("AWS Secret Access Key", descs)

        issues_placeholder = scan_lines_for_issues(
            [
                (1, "$password = 'password';"),
                (2, "password = 'secret'"),
            ],
            "tests/Feature/AuthTest.php",
        )
        self.assertEqual(issues_placeholder, [])

    def test_contract_multi_type_php_no_double_semicolon(self):
        php_code = """<?php
namespace App\\Contracts;

trait SharedTrait {
    public function helper(): void {}
}

interface Printable {
    public function printMe(): string;
}

abstract class BaseReport {
    abstract public function render(): void;
}

final class PdfReport extends BaseReport implements Printable {
    public function printMe(): string { return ''; }
    public function render(): void {}
}
"""
        out = extract_php_contract(php_code)
        self.assertIn("trait SharedTrait {", out)
        self.assertIn("interface Printable {", out)
        self.assertIn("abstract class BaseReport {", out)
        self.assertIn("final class PdfReport extends BaseReport implements Printable {", out)
        self.assertNotIn(";;", out)

    def test_daemon_mixed_persian_latin_exact_search(self):
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp) / "app"
            app_dir.mkdir()
            (app_dir / "Sample.php").write_text(
                "<?php\n// تخفیف ویژه برای discount code\n",
                encoding="utf-8",
            )
            res = search_literal_scoped("تخفیف discount", tmp, ["app"], top_k=5)
            self.assertEqual(len(res), 1)
            self.assertIn("Sample.php", res[0]["filepath"])


if __name__ == "__main__":
    unittest.main()
