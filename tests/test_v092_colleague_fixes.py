import unittest
import os
import sys
import tempfile
import subprocess
from unittest.mock import patch

from localgrep.events import get_event_map
from localgrep.factory import inspect_model_factory
from localgrep.sample import get_sample_record
from localgrep.contract import extract_php_contract

REPO_ROOT = "/home/javad/www/localgrep"


class TestEventMapDisambiguation(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.cwd = self.temp_dir.name
        for d in [
            "vendor/bina/cmp/app/Providers",
            "vendor/bina/cmp/app/Listeners/User",
            "vendor/bina/customers/app/Providers",
            "vendor/bina/customers/app/Listeners",
        ]:
            os.makedirs(os.path.join(self.cwd, d), exist_ok=True)

        with open(os.path.join(self.cwd, "vendor/bina/cmp/app/Listeners/User/ListenSuccessfulLogin.php"), "w") as f:
            f.write("<?php\nnamespace Bina\\CMP\\Listeners\\User;\nclass ListenSuccessfulLogin {}\n")
        with open(os.path.join(self.cwd, "vendor/bina/customers/app/Listeners/ListenSuccessfulLogin.php"), "w") as f:
            f.write("<?php\nnamespace Bina\\Customers\\Listeners;\nclass ListenSuccessfulLogin {}\n")
        with open(os.path.join(self.cwd, "vendor/bina/cmp/app/Providers/EventServiceProvider.php"), "w") as f:
            f.write(
                "<?php\nuse Illuminate\\Auth\\Events\\Login;\n"
                "use Bina\\CMP\\Listeners\\User\\ListenSuccessfulLogin;\n"
                "class EventServiceProvider {\n"
                "    protected $listen = [\n"
                "        Login::class => [\n"
                "            ListenSuccessfulLogin::class,\n"
                "            \\Bina\\Customers\\Listeners\\ListenSuccessfulLogin::class,\n"
                "        ],\n"
                "    ];\n"
                "}\n"
            )

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_same_name_listeners_resolve_distinct_files(self):
        res = get_event_map("Login", self.cwd)
        self.assertEqual(res["status"], "ok")
        files = [l["listener_file"] for l in res["events"]["Login"]]
        self.assertEqual(len(files), 2)
        self.assertIn("vendor/bina/cmp/app/Listeners/User/ListenSuccessfulLogin.php", files)
        self.assertIn("vendor/bina/customers/app/Listeners/ListenSuccessfulLogin.php", files)


class TestFactoryInlineCommentFix(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.cwd = self.temp_dir.name
        os.makedirs(os.path.join(self.cwd, "database/factories"), exist_ok=True)
        with open(os.path.join(self.cwd, "database/factories/InvoiceFactory.php"), "w") as f:
            f.write(
                "<?php\nclass InvoiceFactory {\n"
                "    public function definition(): array {\n"
                "        return [\n"
                "            'amount' => 1000, // inline comment with comma, ignored\n"
                "            // next line comment\n"
                "            'url' => 'https://example.com/pay',\n"
                "            'status' => 'paid',\n"
                "        ];\n"
                "    }\n"
                "}\n"
            )

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_inline_comments_do_not_bleed_into_values(self):
        res = inspect_model_factory("Invoice", cwd=self.cwd)
        self.assertEqual(res["status"], "ok")
        defs = res["definition_attributes"]
        self.assertEqual(defs["amount"], "1000")
        self.assertEqual(defs["url"], "'https://example.com/pay'")
        self.assertEqual(defs["status"], "'paid'")


class TestSamplePiiMasking(unittest.TestCase):
    def test_masks_email_and_mobile_while_keeping_password_redacted(self):
        fake_row = {
            "id": 1,
            "name": "Ali Rezaei",
            "email": "ali.rezaei@example.com",
            "mobile": "09123456789",
            "password": "hashed_secret_value",
        }
        with patch("localgrep.sample.fetch_sample_row", return_value=fake_row):
            res = get_sample_record("users", cwd=".")
            self.assertEqual(res["status"], "ok")
            by_col = {f["column"]: f for f in res["fields"]}
            self.assertEqual(by_col["password"]["value"], "[REDACTED]")
            self.assertEqual(by_col["email"]["value"], '"a***@example.com"')
            self.assertEqual(by_col["mobile"]["value"], '"09***89"')


class TestContractEloquentAutoMeta(unittest.TestCase):
    def test_eloquent_model_includes_fillable_and_casts_without_full(self):
        php = (
            "<?php\nnamespace App\\Models;\nuse Illuminate\\Database\\Eloquent\\Model;\n"
            "class Product extends Model {\n"
            "    use HasFactory;\n"
            "    protected $fillable = ['name', 'price'];\n"
            "    protected $casts = ['price' => 'integer'];\n"
            "    public function category() { return $this->belongsTo(Category::class); }\n"
            "}\n"
        )
        contract = extract_php_contract(php, full=False)
        self.assertIn("$fillable", contract)
        self.assertIn("$casts", contract)
        self.assertIn("use HasFactory;", contract)


class TestTestIsolateQuotedCommand(unittest.TestCase):
    def test_quoted_command_runs_cleanly(self):
        proc = subprocess.run(
            [sys.executable, os.path.join(REPO_ROOT, "localgrep", "cli.py"), "test-isolate", f"{sys.executable} -c \"print('PASS_OK')\""],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertNotIn("FileNotFoundError", proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
