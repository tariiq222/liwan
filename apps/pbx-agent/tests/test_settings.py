from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.settings import Settings, SettingsError  # noqa: E402
from pbx_agent.tenants import TenantConfig, TenantRegistry  # noqa: E402

KEY_A = "ab" * 32
KEY_B = "cd" * 32
KEY_C = "ef" * 32
KEY_D = "12" * 32


def valid_single_env(root: Path) -> dict[str, str]:
    recordings = root / "recordings"
    recordings.mkdir(exist_ok=True)
    return {
        "PBX_CELL_ID": "cell-1",
        "PBX_ESL_HOST": "freeswitch.internal",
        "PBX_ESL_PORT": "8021",
        "PBX_ESL_PASSWORD": "super-secret-esl-password",
        "PBX_XML_CURL_SECRET": "super-secret-xml-curl-token",
        "PBX_CELL_DB_URL": "postgresql://cell:verysecretdbpw@cell-db:5432/telephony_cell",
        "PBX_DATABASE": "liwan_acme",
        "PBX_PUBLIC_HOST": "acme.example.com",
        "PBX_EVENTS_KEY": KEY_A,
        "PBX_REVERSE_KEY": KEY_B,
        "PBX_ODOO_EVENTS_URL": "http://odoo:8069/api/v1/telephony/events",
        "PBX_RECORDINGS_DIR": str(recordings),
        "PBX_QUEUE_PATH": str(root / "queue.sqlite3"),
    }


class SettingsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_reads_single_company_environment(self) -> None:
        settings = Settings.from_env(valid_single_env(self.root))
        self.assertEqual(settings.cell_id, "cell-1")
        self.assertEqual(settings.esl_host, "freeswitch.internal")
        self.assertEqual(settings.esl_port, 8021)
        self.assertEqual(len(settings.tenants), 1)
        tenant = settings.tenants.by_database("liwan_acme")
        self.assertIsNotNone(tenant)
        self.assertEqual(tenant.tenant_id, "liwan_acme")
        self.assertEqual(tenant.domain, "acme.example.com")
        self.assertEqual(tenant.public_ws_url, "wss://acme.example.com/ws")
        self.assertEqual(tenant.events_key, bytes.fromhex(KEY_A))
        self.assertEqual(tenant.reverse_key, bytes.fromhex(KEY_B))

    def test_reads_multi_tenant_json_file(self) -> None:
        tenants_path = self.root / "tenants.json"
        tenants_path.write_text(
            json.dumps(
                {
                    "tenants": [
                        {
                            "tenant_id": "acme",
                            "domain": "acme.example.com",
                            "database": "liwan_acme",
                            "public_host": "acme.example.com",
                            "odoo_events_url": "http://odoo:8069/api/v1/telephony/events",
                            "events_key": KEY_A,
                            "reverse_key": KEY_B,
                            "max_concurrent_calls": 15,
                            "max_outbound_per_minute": 25,
                            "international_calls": False,
                        },
                        {
                            "tenant_id": "beta",
                            "domain": "beta.example.com",
                            "database": "liwan_beta",
                            "public_host": "beta.example.com",
                            "odoo_events_url": "http://odoo:8069/api/v1/telephony/events",
                            "events_key": KEY_C,
                            "reverse_key": KEY_D,
                            "sip_host": "sip.beta.example.com",
                            "sip_port": 5061,
                            "static_address": "198.51.100.10",
                            "international_calls": True,
                        },
                    ]
                }
            ),
            encoding="utf-8",
        )
        env = valid_single_env(self.root)
        for key in ("PBX_DATABASE", "PBX_PUBLIC_HOST", "PBX_EVENTS_KEY", "PBX_REVERSE_KEY", "PBX_ODOO_EVENTS_URL"):
            env.pop(key)
        env["PBX_TENANTS_FILE"] = str(tenants_path)

        settings = Settings.from_env(env)
        self.assertEqual(len(settings.tenants), 2)
        self.assertEqual(settings.tenants.by_domain("acme.example.com").tenant_id, "acme")
        beta = settings.tenants.by_database("liwan_beta")
        self.assertIsNotNone(beta)
        self.assertEqual(beta.sip_host, "sip.beta.example.com")
        self.assertEqual(beta.sip_port, 5061)
        self.assertEqual(beta.static_address, "198.51.100.10")
        self.assertTrue(beta.international_calls)

    def test_refuses_duplicate_tenant_id_domain_database_or_public_host(self) -> None:
        base = TenantConfig(
            tenant_id="acme",
            domain="acme.example.com",
            database="liwan_acme",
            public_host="acme.example.com",
            public_ws_url="wss://acme.example.com/ws",
            odoo_events_url="http://odoo:8069/api/v1/telephony/events",
            events_key=bytes.fromhex(KEY_A),
            reverse_key=bytes.fromhex(KEY_B),
        )
        # Duplicate tenant_id
        with self.assertRaises(SettingsError):
            TenantRegistry([base, TenantConfig(
                tenant_id="acme", domain="b.example.com", database="liwan_b", public_host="b.example.com",
                public_ws_url="wss://b.example.com/ws", odoo_events_url="http://odoo/e",
                events_key=bytes.fromhex(KEY_C), reverse_key=bytes.fromhex(KEY_D),
            )])
        # Duplicate domain
        with self.assertRaises(SettingsError):
            TenantRegistry([base, TenantConfig(
                tenant_id="beta", domain="ACME.EXAMPLE.COM", database="liwan_b", public_host="b.example.com",
                public_ws_url="wss://b.example.com/ws", odoo_events_url="http://odoo/e",
                events_key=bytes.fromhex(KEY_C), reverse_key=bytes.fromhex(KEY_D),
            )])
        # Duplicate database
        with self.assertRaises(SettingsError):
            TenantRegistry([base, TenantConfig(
                tenant_id="beta", domain="b.example.com", database="liwan_acme", public_host="b.example.com",
                public_ws_url="wss://b.example.com/ws", odoo_events_url="http://odoo/e",
                events_key=bytes.fromhex(KEY_C), reverse_key=bytes.fromhex(KEY_D),
            )])
        # Duplicate public_host
        with self.assertRaises(SettingsError):
            TenantRegistry([base, TenantConfig(
                tenant_id="beta", domain="b.example.com", database="liwan_b", public_host="acme.example.com",
                public_ws_url="wss://b.example.com/ws", odoo_events_url="http://odoo/e",
                events_key=bytes.fromhex(KEY_C), reverse_key=bytes.fromhex(KEY_D),
            )])

    def test_keys_come_from_secret_file(self) -> None:
        keys_file = self.root / "keys.env"
        keys_file.write_text(f"# derived keys\nevents={KEY_A}\nreverse={KEY_B}\n", encoding="utf-8")
        env = valid_single_env(self.root)
        env.pop("PBX_EVENTS_KEY")
        env.pop("PBX_REVERSE_KEY")
        env["PBX_KEYS_FILE"] = str(keys_file)
        settings = Settings.from_env(env)
        tenant = settings.tenants.by_database("liwan_acme")
        self.assertEqual(tenant.events_key, bytes.fromhex(KEY_A))
        self.assertEqual(tenant.reverse_key, bytes.fromhex(KEY_B))

    def test_combining_tenants_file_with_single_tenant_vars_is_refused(self) -> None:
        env = valid_single_env(self.root)
        env["PBX_TENANTS_FILE"] = str(self.root / "tenants.json")
        with self.assertRaises(SettingsError) as ctx:
            Settings.from_env(env)
        self.assertEqual(ctx.exception.variable, "PBX_TENANTS_FILE")

    def test_repr_hides_every_secret_and_dsn(self) -> None:
        env = valid_single_env(self.root)
        env["PBX_TURN_URL"] = "turns:turn.example.com:5349"
        env["PBX_TURN_SECRET"] = "secret-turn-credential-value-0123456789"
        settings = Settings.from_env(env)
        text = repr(settings) + " " + repr(settings.tenants.all()[0])
        for secret in (
            "super-secret-esl-password",
            "super-secret-xml-curl-token",
            "verysecretdbpw",
            "secret-turn-credential-value-0123456789",
            KEY_A,
            KEY_B,
        ):
            self.assertNotIn(secret, text)

    def test_missing_and_invalid_variables_never_leak_values(self) -> None:
        env = valid_single_env(self.root)
        env["PBX_CELL_DB_URL"] = "mysql://user:topsecret@host/db"
        with self.assertRaises(SettingsError) as ctx:
            Settings.from_env(env)
        self.assertEqual(ctx.exception.variable, "PBX_CELL_DB_URL")
        self.assertNotIn("topsecret", str(ctx.exception))

        env2 = valid_single_env(self.root)
        env2["PBX_SESSION_SECONDS"] = "60"
        env2["PBX_SESSION_OVERLAP_SECONDS"] = "60"
        with self.assertRaises(SettingsError) as ctx2:
            Settings.from_env(env2)
        self.assertEqual(ctx2.exception.variable, "PBX_SESSION_OVERLAP_SECONDS")

        env3 = valid_single_env(self.root)
        env3["PBX_TURN_URL"] = "turns:turn.example.com:5349"
        with self.assertRaises(SettingsError) as ctx3:
            Settings.from_env(env3)
        self.assertEqual(ctx3.exception.variable, "PBX_TURN_SECRET")


if __name__ == "__main__":
    unittest.main()
