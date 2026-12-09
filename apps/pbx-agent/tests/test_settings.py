from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.settings import DEFAULT_SIP_TLS_CERT_DIR, Settings, SettingsError  # noqa: E402
from pbx_agent.tenants import RecordingBucketConfig, TenantConfig, TenantRegistry  # noqa: E402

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

    def test_recording_s3_env_vars_are_all_or_nothing_and_cannot_combine_with_tenants_file(self) -> None:
        base_env = valid_single_env(self.root)
        default_settings = Settings.from_env(base_env)
        self.assertIsNone(default_settings.tenants.all()[0].recording_storage)

        # Partial S3 config raises SettingsError naming the missing variable
        partial = dict(base_env)
        partial["PBX_RECORDING_S3_ENDPOINT"] = "https://ns.compat.objectstorage.me-riyadh-1.oraclecloud.com"
        partial["PBX_RECORDING_S3_REGION"] = "me-riyadh-1"
        with self.assertRaises(SettingsError) as ctx_partial:
            Settings.from_env(partial)
        self.assertEqual(ctx_partial.exception.variable, "PBX_RECORDING_S3_BUCKET")

        # Setting ONLY PBX_RECORDING_S3_PREFIX without the 5 required vars raises SettingsError
        prefix_only = dict(base_env)
        prefix_only["PBX_RECORDING_S3_PREFIX"] = "custom/recordings"
        with self.assertRaises(SettingsError) as ctx_prefix_only:
            Settings.from_env(prefix_only)
        self.assertEqual(ctx_prefix_only.exception.variable, "PBX_RECORDING_S3_ENDPOINT")

        # Complete S3 config loads RecordingBucketConfig (normalizing default :443 port) and hides credentials in repr()
        full = dict(base_env)
        full.update(
            {
                "PBX_RECORDING_S3_ENDPOINT": "https://ns.compat.objectstorage.me-riyadh-1.oraclecloud.com:443/",
                "PBX_RECORDING_S3_REGION": "me-riyadh-1",
                "PBX_RECORDING_S3_BUCKET": "liwan-acme-rec",
                "PBX_RECORDING_S3_ACCESS_KEY": "ak-single-secret-id",
                "PBX_RECORDING_S3_SECRET_KEY": "sk-single-secret-key",
                "PBX_RECORDING_S3_PREFIX": "calls/wav",
            }
        )
        loaded = Settings.from_env(full)
        cfg = loaded.tenants.all()[0].recording_storage
        self.assertIsNotNone(cfg)
        assert cfg is not None
        self.assertEqual(cfg.endpoint, "https://ns.compat.objectstorage.me-riyadh-1.oraclecloud.com")
        self.assertEqual(cfg.region, "me-riyadh-1")
        self.assertEqual(cfg.bucket, "liwan-acme-rec")
        self.assertEqual(cfg.prefix, "calls/wav")
        self.assertNotIn("ak-single-secret-id", repr(cfg))
        self.assertNotIn("sk-single-secret-key", repr(cfg))

        # Combining PBX_TENANTS_FILE with PBX_RECORDING_S3_* is refused
        combo = dict(base_env)
        for key in ("PBX_DATABASE", "PBX_PUBLIC_HOST", "PBX_EVENTS_KEY", "PBX_REVERSE_KEY", "PBX_ODOO_EVENTS_URL"):
            combo.pop(key)
        combo["PBX_TENANTS_FILE"] = str(self.root / "tenants.json")
        combo["PBX_RECORDING_S3_BUCKET"] = "liwan-acme-rec"
        with self.assertRaises(SettingsError) as ctx_combo:
            Settings.from_env(combo)
        self.assertEqual(ctx_combo.exception.variable, "PBX_TENANTS_FILE")

    def test_tenants_json_recording_storage_and_duplicate_bucket_rejection(self) -> None:
        tenants_path = self.root / "tenants_s3.json"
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
                            "recording_storage": {
                                "endpoint": "https://ns.compat.objectstorage.me-riyadh-1.oraclecloud.com",
                                "region": "me-riyadh-1",
                                "bucket": "liwan-acme-recordings",
                                "access_key": "ak-acme",
                                "secret_key": "sk-acme",
                            },
                        },
                        {
                            "tenant_id": "beta",
                            "domain": "beta.example.com",
                            "database": "liwan_beta",
                            "public_host": "beta.example.com",
                            "odoo_events_url": "http://odoo:8069/api/v1/telephony/events",
                            "events_key": KEY_C,
                            "reverse_key": KEY_D,
                            "recording_storage": {
                                "endpoint": "https://ns.compat.objectstorage.me-riyadh-1.oraclecloud.com",
                                "region": "me-riyadh-1",
                                "bucket": "liwan-beta-recordings",
                                "access_key": "ak-beta",
                                "secret_key": "sk-beta",
                                "prefix": "",
                            },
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
        acme = settings.tenants.by_tenant_id("acme")
        beta = settings.tenants.by_tenant_id("beta")
        assert acme is not None and beta is not None
        assert acme.recording_storage is not None and beta.recording_storage is not None
        self.assertEqual(acme.recording_storage.prefix, "telephony/recordings")
        self.assertEqual(beta.recording_storage.prefix, "")

        # Duplicate bucket across tenants in TenantRegistry is refused
        dup_bucket = RecordingBucketConfig(
            endpoint="https://ns.compat.objectstorage.me-riyadh-1.oraclecloud.com",
            region="me-riyadh-1",
            bucket="liwan-acme-recordings",
            access_key="ak-other",
            secret_key="sk-other",
        )
        with self.assertRaises(SettingsError) as ctx_dup:
            TenantRegistry(
                [
                    acme,
                    TenantConfig(
                        tenant_id="gamma",
                        domain="gamma.example.com",
                        database="liwan_gamma",
                        public_host="gamma.example.com",
                        public_ws_url="wss://gamma.example.com/ws",
                        odoo_events_url="http://odoo/events",
                        events_key=bytes.fromhex(KEY_C),
                        reverse_key=bytes.fromhex(KEY_D),
                        recording_storage=dup_bucket,
                    ),
                ]
            )
        self.assertEqual(ctx_dup.exception.variable, "PBX_TENANTS_FILE")

    def test_sip_tls_and_cert_dir_env_vars(self) -> None:
        env = valid_single_env(self.root)
        default_s = Settings.from_env(env)
        self.assertFalse(default_s.sip_tls)
        self.assertEqual(default_s.sip_tls_cert_dir, DEFAULT_SIP_TLS_CERT_DIR)
        self.assertEqual(default_s.sip_tls_cert_dir, "/etc/freeswitch-tls")
        self.assertEqual(default_s.recording_announce_sound, "/usr/share/freeswitch/sounds/liwan/call-recorded.wav")

        tls_env = dict(env)
        tls_env["PBX_SIP_TLS"] = "true"
        tls_env["PBX_SIP_TLS_CERT_DIR"] = "/etc/freeswitch/certs"
        tls_s = Settings.from_env(tls_env)
        self.assertTrue(tls_s.sip_tls)
        self.assertEqual(tls_s.sip_tls_cert_dir, "/etc/freeswitch/certs")

        bad_bool = dict(env)
        bad_bool["PBX_SIP_TLS"] = "maybe"
        with self.assertRaises(SettingsError) as ctx_bool:
            Settings.from_env(bad_bool)
        self.assertEqual(ctx_bool.exception.variable, "PBX_SIP_TLS")

        bad_dir = dict(env)
        bad_dir["PBX_SIP_TLS_CERT_DIR"] = "relative/certs"
        with self.assertRaises(SettingsError) as ctx_dir:
            Settings.from_env(bad_dir)
        self.assertEqual(ctx_dir.exception.variable, "PBX_SIP_TLS_CERT_DIR")

    def test_admin_token_validation_and_secret_non_leakage(self) -> None:
        env = valid_single_env(self.root)
        self.assertIsNone(Settings.from_env(env).admin_token)

        token = "secret-admin-token-value-" + "a" * 16
        ok_env = dict(env)
        ok_env["PBX_ADMIN_TOKEN"] = token
        settings = Settings.from_env(ok_env)
        self.assertEqual(settings.admin_token, token)
        self.assertNotIn(token, repr(settings))

        for bad_val in ("too-short", "x" * 16 + " " + "y" * 20):
            bad_env = dict(env)
            bad_env["PBX_ADMIN_TOKEN"] = bad_val
            with self.assertRaises(SettingsError) as ctx:
                Settings.from_env(bad_env)
            self.assertEqual(ctx.exception.variable, "PBX_ADMIN_TOKEN")
            self.assertNotIn(bad_val, str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
