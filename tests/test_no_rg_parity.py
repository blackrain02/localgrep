import unittest
import os
import tempfile
from unittest.mock import patch

from localgrep.scanner import find_files, search_lines
from localgrep.daemon import get_candidates
from localgrep.router import lookup_route
from localgrep.callers import find_callers
from localgrep.importgraph import analyze_import_graph
from localgrep.contract import extract_contract
from localgrep.schema import get_model_schema
from localgrep.impact import calculate_impact
from localgrep.test_map import map_test_for_file


class TestNoRgFullParity(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.cwd = self.temp_dir.name
        for d in [
            "app/Models",
            "app/Http/Controllers",
            "app/Services",
            "routes",
            "database/migrations",
            "resources/js/Components",
            "tests/Feature",
        ]:
            os.makedirs(os.path.join(self.cwd, d), exist_ok=True)

        with open(os.path.join(self.cwd, "app/Models/Order.php"), "w") as f:
            f.write(
                "<?php\nnamespace App\\Models;\nuse Illuminate\\Database\\Eloquent\\Model;\n"
                "class Order extends Model {\n"
                "    protected $fillable = ['total', 'status'];\n"
                "    protected function casts(): array { return ['total' => 'integer']; }\n"
                "}\n"
            )
        with open(os.path.join(self.cwd, "database/migrations/2026_01_01_000000_create_orders_table.php"), "w") as f:
            f.write(
                "<?php\nSchema::create('orders', function (Blueprint $table) {\n"
                "    $table->id();\n    $table->integer('total');\n    $table->string('status');\n});\n"
            )
        with open(os.path.join(self.cwd, "app/Services/OrderProcessor.php"), "w") as f:
            f.write(
                "<?php\nnamespace App\\Services;\nclass OrderProcessor {\n"
                "    public function settleOrder($id) { return $id * 2; }\n"
                "}\n"
            )
        with open(os.path.join(self.cwd, "app/Http/Controllers/OrderController.php"), "w") as f:
            f.write(
                "<?php\nnamespace App\\Http\\Controllers;\nuse App\\Services\\OrderProcessor;\n"
                "class OrderController {\n"
                "    public function store(OrderProcessor $proc) {\n"
                "        return $proc->settleOrder(10);\n"
                "    }\n"
                "}\n"
            )
        with open(os.path.join(self.cwd, "routes/web.php"), "w") as f:
            f.write(
                "<?php\nuse App\\Http\\Controllers\\OrderController;\n"
                "Route::post('/orders/settle', [OrderController::class, 'store'])->name('orders.settle');\n"
            )
        with open(os.path.join(self.cwd, "resources/js/Components/OrderBadge.vue"), "w") as f:
            f.write("<script setup>\nimport { ref } from 'vue';\ndefineProps<{ status: string }>();\n</script>\n<template><span>{{ status }}</span></template>\n")
        with open(os.path.join(self.cwd, "resources/js/Components/OrderCard.vue"), "w") as f:
            f.write("<script setup>\nimport OrderBadge from './OrderBadge.vue';\n</script>\n<template><OrderBadge status='ok'/></template>\n")
        with open(os.path.join(self.cwd, "tests/Feature/OrderControllerTest.php"), "w") as f:
            f.write("<?php\nuse App\\Services\\OrderProcessor;\ntest('OrderProcessor settleOrder works', function () {\n    expect(OrderProcessor::class)->not->toBeNull();\n});\n")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_all_modules_work_with_rg_disabled(self):
        with patch("localgrep.scanner.has_rg", return_value=False):
            # 1. scanner find_files & search_lines
            php_files = find_files(self.cwd, ["app"], include_globs=["*.php"])
            self.assertIn("app/Models/Order.php", php_files)
            hits = search_lines("settleOrder", self.cwd, ["app"], word_boundary=True, fixed_string=True)
            self.assertTrue(len(hits) >= 2)

            # 2. daemon get_candidates
            cands = get_candidates("settleOrder", self.cwd, top_k=5)
            self.assertTrue(len(cands) >= 1)

            # 3. router lookup_route
            rt = lookup_route("orders.settle", self.cwd)
            self.assertEqual(rt["status"], "ok")
            self.assertEqual(rt["results"][0]["controller"], "OrderController")

            # 4. callers find_callers
            cal = find_callers("settleOrder", self.cwd)
            self.assertEqual(cal["status"], "ok")
            self.assertTrue(cal["total"] >= 1)

            # 5. importgraph
            ig = analyze_import_graph("resources/js/Components/OrderBadge.vue", cwd=self.cwd)
            self.assertEqual(ig["status"], "ok")
            self.assertEqual(ig["total_consumers"], 1)

            # 6. contract by component name (requires file discovery)
            ct = extract_contract("OrderBadge", cwd=self.cwd)
            self.assertEqual(ct["status"], "ok")

            # 7. schema
            sc = get_model_schema("Order", cwd=self.cwd)
            self.assertEqual(sc["status"], "ok")
            self.assertEqual(sc["table"], "orders")

            # 8. impact
            imp = calculate_impact("OrderProcessor", cwd=self.cwd)
            self.assertEqual(imp["status"], "ok")

            # 9. test_map
            tm = map_test_for_file("app/Services/OrderProcessor.php", cwd=self.cwd)
            self.assertEqual(tm["status"], "ok")
            self.assertTrue(len(tm["matched_tests"]) >= 1)


if __name__ == "__main__":
    unittest.main()
