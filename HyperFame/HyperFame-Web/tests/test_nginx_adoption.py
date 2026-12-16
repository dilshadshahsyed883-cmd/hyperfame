"""Offline tests for the guarded HyperFame Nginx adoption helper.

These tests only transform in-memory sample configuration; they never access
/etc/nginx, contact the VPS, or reload a service.
"""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "deploy/nginx-adopt-existing.py"
SPEC = importlib.util.spec_from_file_location("hyperfame_nginx_adoption", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

SAMPLE = f"""server {{
    listen 80;
    server_name {MODULE.DOMAIN};
    return 308 https://{MODULE.DOMAIN}$request_uri;
}}
server {{
    listen 443 ssl;
    server_name {MODULE.DOMAIN};
    ssl_certificate /etc/ssl/example/fullchain.pem;
    ssl_certificate_key /etc/ssl/example/privkey.pem;
    location / {{
        try_files $uri $uri/ =404;
    }}
}}
"""


class HyperFameNginxAdoptionTests(unittest.TestCase):
    def setUp(self):
        self.proxy = MODULE.PROXY.read_text()

    def test_replaces_only_https_root_location(self):
        updated = MODULE.transform_existing_site(SAMPLE, self.proxy)
        self.assertIn(f"server_name {MODULE.DOMAIN};", updated)
        self.assertIn(f"return 308 https://{MODULE.DOMAIN}$request_uri;", updated)
        self.assertEqual(updated.count("server_name "), 2)
        self.assertEqual(updated.count("proxy_pass http://127.0.0.1:18873;"), 1)
        self.assertNotIn("try_files", updated)
        self.assertIn("listen 80;", updated)
        self.assertIn("listen 443 ssl;", updated)

    def test_rejects_wrong_hostname(self):
        wrong = SAMPLE.replace(MODULE.DOMAIN, "other.example")
        with self.assertRaisesRegex(RuntimeError, "OTHER_SERVER_NAME_OR_ALIAS_PRESENT"):
            MODULE.transform_existing_site(wrong, self.proxy)

    def test_rejects_unexpected_existing_proxy_or_include(self):
        with self.assertRaisesRegex(RuntimeError, "UNEXPECTED_EXISTING_PROXY_OR_INCLUDE"):
            MODULE.transform_existing_site(SAMPLE.replace(
                "try_files $uri $uri/ =404;", "proxy_pass http://127.0.0.1:18873;"
            ), self.proxy)

    def test_rejects_unexpected_server_block_count(self):
        with self.assertRaisesRegex(RuntimeError, "EXPECTED_TWO_EXISTING_CONCAT_SERVER_BLOCKS"):
            MODULE.transform_existing_site(SAMPLE + f"\\nserver {{\\n    listen 8080;\\n    server_name {MODULE.DOMAIN};\\n}}", self.proxy)

    def test_audit_hash_must_be_a_sha256_hex_digest(self):
        self.assertTrue(MODULE.SHA256_RE.fullmatch("a" * 64))
        self.assertFalse(MODULE.SHA256_RE.fullmatch("a" * 40))
        self.assertFalse(MODULE.SHA256_RE.fullmatch("z" * 64))


if __name__ == "__main__":
    unittest.main()
