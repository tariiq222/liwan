"""Personal routing revisions and assignment reset on a throwaway PostgreSQL cluster."""
import unittest
from dataclasses import replace

import test_hours_postgres as pg
from fakes import make_tenant
from test_routing import payload

from pbx_agent.cell_db import PostgresCellStore
from pbx_agent.routing import ExtensionRoutingRequest, RoutingRevisionConflict


class RoutingPostgresTest(unittest.TestCase):
    setUpClass = classmethod(pg.HoursPostgresTest.setUpClass.__func__)
    setUp = pg.HoursPostgresTest.setUp

    def seed(self):
        self.store.sync_tenants([make_tenant("acme"), make_tenant("beta")])
        for tenant in ("acme", "beta"):
            for ext in ("1001", "1002"):
                self.store.set_extension_active(tenant, extension=ext, active=True, company_id=1)

    def policy(self, extension="1001", **changes):
        return ExtensionRoutingRequest.model_validate(payload(**changes)).snapshot("acme", extension)

    def test_revisions_restart_outage_and_assignment_tombstones(self):
        self.seed()
        row = self.policy(revision=1_800_000_000_123_456)
        self.store.upsert_extension_routing(row)
        self.store.upsert_extension_routing(row)
        self.assertEqual(self.store.get_extension_routing("acme", extension="1001"), row)
        self.assertIsNone(self.store.get_extension_routing("beta", extension="1001"))
        with self.assertRaises(RoutingRevisionConflict):
            self.store.upsert_extension_routing(self.policy())
        with self.assertRaises(RoutingRevisionConflict):
            self.store.upsert_extension_routing(replace(row, policy=row.policy.model_copy(update={"do_not_disturb": False})))
        restarted = PostgresCellStore(self.dsn)
        self.addCleanup(restarted.close)
        self.assertEqual(restarted.get_extension_routing("acme", extension="1001"), row)
        self.store.set_extension_active("acme", extension="1001", active=False)
        self.store.set_extension_active("acme", extension="1001", active=True, company_id=1)
        self.assertIsNone(self.store.get_extension_routing("acme", extension="1001"))
        with self.assertRaises(RoutingRevisionConflict):
            self.store.upsert_extension_routing(row)
        newer = self.policy(revision=row.revision + 1, do_not_disturb=False)
        self.store.upsert_extension_routing(newer)
        self.store.set_extension_active("acme", extension="1001", active=True, company_id=2)
        self.assertIsNone(self.store.get_extension_routing("acme", extension="1001"))

    def test_lifecycle_clear_cannot_be_overwritten_by_late_routing_cache_update(self):
        import threading
        from unittest import mock

        from pbx_agent.cell_db import CellStoreError
        self.seed()
        committed, release, clearing = threading.Event(), threading.Event(), threading.Event()
        original_run = self.store._run
        errors = []

        def delayed_run(action, *, write):
            result = original_run(action, write=write)
            if threading.current_thread().name == "routing-writer" and write:
                committed.set()
                release.wait(5)
            return result

        def update():
            try:
                self.store.upsert_extension_routing(self.policy())
            except Exception as error:
                errors.append(error)

        def clear():
            clearing.set()
            try:
                self.store.set_extension_active("acme", extension="1001", active=False)
            except Exception as error:
                errors.append(error)

        self.store._run = delayed_run
        writer = threading.Thread(target=update, name="routing-writer")
        clearer = threading.Thread(target=clear)
        writer.start()
        self.assertTrue(committed.wait(5))
        clearer.start()
        self.assertTrue(clearing.wait(5))
        clearer.join(.1)
        release.set()
        writer.join(5)
        clearer.join(5)
        self.store._run = original_run
        self.assertFalse(writer.is_alive() or clearer.is_alive())
        self.assertEqual(errors, [])
        with mock.patch.object(self.store, "_run", side_effect=CellStoreError("outage")):
            self.assertIsNone(self.store.get_extension_routing("acme", extension="1001"))

    def test_typed_columns_own_company_and_revision_without_json_duplicates(self):
        self.seed()
        row = self.policy(revision=1800000000123456)
        self.store.upsert_extension_routing(row)
        company, revision, document = self.conn.execute(
            "SELECT company_id,revision,policy FROM fs_extension_routing WHERE tenant_id='acme' AND extension='1001'").fetchone()
        self.assertEqual((company, revision), (1, 1800000000123456))
        self.assertNotIn("company_id", document)
        self.assertNotIn("revision", document)
        self.assertEqual(self.store.get_extension_routing("acme", extension="1001"), row)
        self.store.upsert_extension_routing(row)

    def test_queue_era_upgrade_is_repeatable_and_preserves_data(self):
        self.seed()
        self.conn.execute("DROP TABLE fs_extension_routing")
        for _ in range(3):
            self.store.check_schema()
        self.store.upsert_extension_routing(self.policy())
        self.assertTrue(self.store.get_extension_routing("acme", extension="1001").do_not_disturb)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM fs_extensions").fetchone(), (4,))
