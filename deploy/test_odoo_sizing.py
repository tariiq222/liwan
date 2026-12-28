# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The production sizing must follow from the box and the assumptions, not from literals.

Every assertion here fails when the corresponding rule in ``deploy/odoo_sizing.py``
is removed: the arithmetic is recomputed from inputs, the connection chain is
checked as a chain, and the recorded operations page must carry the same numbers
that the module computes today.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from deploy import odoo_sizing
from deploy.stack import render as stack_render

# The size at which one Odoo instance reaches its ceiling (nine workers): named by its size, not by a host.
BOX_A1_4_32 = odoo_sizing.Box(name='VM.Standard.A1.Flex 4 OCPU / 32 GB', ocpu=4, memory_gib=32)

ROOT = Path(__file__).resolve().parents[1]
AI_TENANT_STATE = ROOT / 'apps/ai-service/src/liwan_ai_service/tenant_state.py'
BUFFER_ADMISSION_JS = ROOT / 'apps/web/server/utils/bufferAdmission.mjs'
TENANT_TRANSPORT_TS = ROOT / 'apps/web/server/utils/tenantTransport.ts'
SESSION_ADMISSION_TS = ROOT / 'apps/web/server/utils/apiSessionAdmission.ts'
GUARD_JS = ROOT / 'deploy/shared/guard.mjs'
SIZING_DOC = ROOT / 'docs/operations/odoo-sizing.md'
LOCAL_ENV = ROOT / 'deploy/environments/local.env.example'


def _validator():
    """Import the standalone runtime gate the way the image does (no package path).

    The file is copied into the image beside its launcher, not imported as part of
    this package, so loading it by path is what the container actually does.
    """
    path = ROOT / 'deploy/shared/validate_odoo_config.py'
    spec = importlib.util.spec_from_file_location('_liwan_runtime_gate', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _mem_limit_mib(value):
    """Docker memory string (``9216m``/``9g``) as MiB."""
    text = str(value).strip().lower()
    if text.endswith('m'):
        return int(text[:-1])
    if text.endswith('g'):
        return int(float(text[:-1]) * 1024)
    return int(text) // (1024 * 1024)


class TestBoxValidation(unittest.TestCase):
    def test_refuses_impossible_boxes_and_assumptions(self):
        for box in (
            odoo_sizing.Box(name='no-cpu', ocpu=0, memory_gib=24),
            odoo_sizing.Box(name='negative', ocpu=-4, memory_gib=24),
            odoo_sizing.Box(name='no-memory', ocpu=4, memory_gib=0),
        ):
            with self.subTest(box=box.name), self.assertRaises(odoo_sizing.SizingError):
                odoo_sizing.compute(box, odoo_sizing.Assumptions())

    def test_refuses_assumptions_that_cannot_fit(self):
        box = odoo_sizing.BOX_JEDDAH_A1
        for kwargs in (
            {'tenants': 0},
            {'worker_rss_hard_mib': 0},
            {'postgres_per_connection_mib': 0},
            {'worker_rss_soft_mib': 900, 'worker_rss_hard_mib': 800},
            {'db_maxconn_per_process': 0},
            {'os_headroom_mib': 0},
        ):
            with self.subTest(**kwargs), self.assertRaises(odoo_sizing.SizingError):
                odoo_sizing.compute(box, odoo_sizing.Assumptions(**kwargs))

    def test_refuses_a_box_that_cannot_hold_the_reserved_processes(self):
        tiny = odoo_sizing.Box(name='tiny', ocpu=1, memory_gib=2)
        with self.assertRaises(odoo_sizing.SizingError):
            odoo_sizing.compute(tiny, odoo_sizing.Assumptions())


class TestWorkerCountIsComputed(unittest.TestCase):
    def test_workers_follow_the_cpu_formula_when_memory_allows(self):
        # Odoo's documented formula is 2 * CPU + 1: a 4 OCPU / 32 GiB box holds all nine and serves every tenant.
        sizing = odoo_sizing.compute(BOX_A1_4_32, odoo_sizing.Assumptions())
        self.assertEqual(sizing.workers, 9)
        self.assertEqual(sizing.workers, 2 * 4 + 1)
        self.assertNotIn('workers_memory_cap', sizing.caps_applied)

    def test_the_production_box_holds_three_workers_and_all_forty_tenants(self):
        # The reservations (control plane, odoo-mail, edge, guard, web, AI, pgbouncer, egress, one one-off run, PostgreSQL at
        # its limit as written) leave room for three workers; tenants come first, so the plan keeps the 40 tenants.
        sizing = odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1, odoo_sizing.Assumptions())
        self.assertEqual((sizing.workers, sizing.tenants_served, sizing.pgbouncer_max_db_connections), (3, 40, 90))
        self.assertIn('workers_memory_cap', sizing.caps_applied)
        self.assertNotIn('tenants_memory_cap', sizing.caps_applied)

    def test_nine_workers_need_about_four_ocpu_and_32_gib(self):
        self.assertEqual(odoo_sizing.compute(BOX_A1_4_32, odoo_sizing.Assumptions()).workers, 9)
        self.assertLess(odoo_sizing.compute(odoo_sizing.Box('4/28', 4, 28), odoo_sizing.Assumptions()).workers, 9)

    def test_each_optional_profile_costs_workers_on_a_box_that_could_hold_more(self):
        box = odoo_sizing.Box('4/28', 4, 28)
        base = odoo_sizing.compute(box, odoo_sizing.Assumptions()).workers
        for flags in ({'tiktok_relay': True}, {'tenant_storage': True}, {'restore_slot': True},
                      {'tiktok_relay': True, 'tenant_storage': True, 'restore_slot': True}):
            with self.subTest(flags=flags):
                sizing = odoo_sizing.compute(box, odoo_sizing.Assumptions(**flags))
                self.assertLessEqual(sizing.workers, base)
                reserved = {item['item'] for item in sizing.memory_plan}
                self.assertEqual('tiktok-relay (plan limit)' in reserved, flags.get('tiktok_relay', False))
                self.assertEqual('tenant-storage (plan limit)' in reserved, flags.get('tenant_storage', False))
                self.assertEqual('restore-db (plan limit)' in reserved, flags.get('restore_slot', False))
                self.assertEqual('restore-odoo (plan limit)' in reserved, flags.get('restore_slot', False))
        self.assertLess(odoo_sizing.compute(box, odoo_sizing.Assumptions(restore_slot=True)).workers, base)

    def test_the_optional_services_come_from_the_sizing_key(self):
        self.assertEqual(odoo_sizing.optional_service_assumptions(None), {})
        self.assertEqual(odoo_sizing.optional_service_assumptions(''), {})
        self.assertEqual(odoo_sizing.optional_service_assumptions('tiktok'), {'tiktok_relay': True})
        self.assertEqual(odoo_sizing.optional_service_assumptions(' restore , tenant-storage'),
                         {'restore_slot': True, 'tenant_storage': True})
        with self.assertRaisesRegex(odoo_sizing.SizingError, r'LIWAN_SIZING_SERVICES names unknown services: bogus, tiktok-relay'):
            odoo_sizing.optional_service_assumptions('tenant-storage,tiktok-relay,bogus')
        plain = odoo_sizing.plan_for_profile('e5_6ocpu_48g')
        restoring = odoo_sizing.plan_for_profile('e5_6ocpu_48g', sizing_services='restore')
        self.assertIn('restore-db (plan limit)', {item['item'] for item in restoring.memory_plan})
        self.assertNotIn('restore-db (plan limit)', {item['item'] for item in plain.memory_plan})

    def test_the_cli_prints_the_plan_the_render_writes_for_the_same_key(self):
        for services in ('', 'tiktok', 'restore,tenant-storage'):
            with self.subTest(services=services):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    self.assertEqual(odoo_sizing.main(['--profile', 'e5_6ocpu_48g', '--sizing-services', services]), 0)
                expected = odoo_sizing.plan_for_profile('e5_6ocpu_48g', sizing_services=services).as_report()
                self.assertEqual(json.loads(output.getvalue()), json.loads(json.dumps(expected)))
        error = io.StringIO()
        with contextlib.redirect_stderr(error):
            self.assertEqual(odoo_sizing.main(['--sizing-services', 'bogus']), 1)
        self.assertIn('bogus', error.getvalue())

    def test_a_restore_slot_does_not_fit_the_24_gib_box_and_fits_the_32_and_48_gib_ones(self):
        with self.assertRaises(odoo_sizing.SizingError):
            odoo_sizing.plan_for_profile(None, sizing_services='restore')
        for sizing in (odoo_sizing.plan_for_profile('e5_6ocpu_48g', sizing_services='restore'),
                       odoo_sizing.compute(BOX_A1_4_32, odoo_sizing.Assumptions(restore_slot=True))):
            with self.subTest(box=sizing.box.name):
                self.assertEqual((sizing.workers, sizing.tenants_served), (9, 40))

    def test_every_limit_of_the_service_table_must_be_positive(self):
        for service in odoo_sizing.PLAN_SERVICES:
            with self.subTest(service=service.name), self.assertRaisesRegex(odoo_sizing.SizingError, service.field):
                odoo_sizing.compute(BOX_A1_4_32, odoo_sizing.Assumptions(**{service.field: 0}))

    def test_the_report_lists_every_limit_and_optional_flag_of_the_table(self):
        assumptions = odoo_sizing.compute(BOX_A1_4_32, odoo_sizing.Assumptions()).as_report()['assumptions']
        for service in odoo_sizing.PLAN_SERVICES:
            self.assertIn(service.field, assumptions)
        self.assertEqual(assumptions['proxy_address_budget'], odoo_sizing.DEFAULT_PROXY_ADDRESS_BUDGET)
        report = odoo_sizing.compute(BOX_A1_4_32, odoo_sizing.Assumptions()).as_report()
        self.assertEqual(report['proxy'], {
            'address_budget': 1000, 'bytes_per_address': 273780, 'zones': 18, 'limit_mib': 320, 'gomemlimit_mib': 280,
        })
        for field in odoo_sizing.OPTIONAL_SERVICES.values():
            self.assertIn(field, assumptions)
        self.assertEqual(assumptions['one_off_slot_mib'], 800)

    def test_the_documented_threshold_for_nine_workers_is_pinned(self):
        for gib, workers in ((28, 8), (29, 8), (30, 9), (31, 9), (32, 9)):
            with self.subTest(gib=gib):
                sizing = odoo_sizing.compute(odoo_sizing.Box('x', 4, gib), odoo_sizing.Assumptions())
                self.assertEqual((sizing.workers, sizing.tenants_served), (workers, 40))
        self.assertIn('pool_memory_cap', odoo_sizing.compute(odoo_sizing.Box('x', 4, 30), odoo_sizing.Assumptions()).caps_applied)
        self.assertEqual(odoo_sizing.compute(odoo_sizing.Box('x', 4, 31), odoo_sizing.Assumptions()).caps_applied, ())

    def test_an_optional_service_on_staging_is_refused_by_its_cause(self):
        profile = odoo_sizing.BOX_PROFILES['staging_12g']
        for flags in ({'tiktok_relay': True}, {'tenant_storage': True}, {'restore_slot': True}, {'one_off_slot': True}):
            with self.subTest(flags=flags), self.assertRaisesRegex(
                    odoo_sizing.SizingError, r'memory_fits_box \(.*over-commit \d+ MiB of 4096 MiB swap\).*LIWAN_SIZING_SERVICES'):
                odoo_sizing.compute(profile.box, replace(profile.assumptions, tenants=10, **flags))

    def test_one_off_runs_are_reserved_as_one_slot_of_the_larger_kind(self):
        sizing = odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1, odoo_sizing.Assumptions())
        slots = [item for item in sizing.memory_plan if 'one-off run slot' in str(item['item'])]
        self.assertEqual([item['mib'] for item in slots], [max(sizing.limit_memory_hard_mib, sizing.assumptions.ai_mib)])
        self.assertEqual(odoo_sizing.one_off_slot_mib(sizing.assumptions), 800)
        without = odoo_sizing.compute(BOX_A1_4_32, odoo_sizing.Assumptions(one_off_slot=False))
        self.assertFalse([item for item in without.memory_plan if 'one-off run slot' in str(item['item'])])

    def test_a_bigger_box_gets_more_workers_and_a_smaller_one_fewer(self):
        assumptions = odoo_sizing.Assumptions()
        small = odoo_sizing.compute(odoo_sizing.Box('small', ocpu=2, memory_gib=28), assumptions)
        medium = odoo_sizing.compute(odoo_sizing.Box('medium', ocpu=4, memory_gib=28), assumptions)
        self.assertLess(small.workers, medium.workers)

    def test_a_box_past_one_application_servers_ceiling_is_capped_at_the_gate(self):
        # A bigger machine is not a bigger single Odoo: workers stop where the connection gate stops them, and the
        # plan says so (`workers_gate_cap`) instead of refusing or oversubscribing one instance.
        for ocpu, gib in ((8, 48), (16, 96), (12, 72)):
            with self.subTest(ocpu=ocpu, gib=gib):
                sizing = odoo_sizing.compute(odoo_sizing.Box('large', ocpu=ocpu, memory_gib=gib), odoo_sizing.Assumptions())
                self.assertEqual(sizing.workers, 9)
                self.assertEqual(sizing.workers, sizing.max_workers_ceiling)
                self.assertIn('workers_gate_cap', sizing.caps_applied)
                self.assertEqual(sizing.tenants_served, odoo_sizing.DEFAULT_TENANT_CAPACITY)
                self.assertLessEqual(sizing.odoo_client_connections, odoo_sizing.MAX_ODOO_CLIENT_CONNECTIONS)
        self.assertNotIn('workers_gate_cap', odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1,
                                                                 odoo_sizing.Assumptions()).caps_applied)

    def test_a_fixed_worker_count_past_the_gate_is_refused(self):
        with self.assertRaises(odoo_sizing.SizingError):
            odoo_sizing.compute(odoo_sizing.Box('large', ocpu=16, memory_gib=96), odoo_sizing.Assumptions(fixed_workers=12))

    def test_a_plan_needs_at_least_two_workers(self):
        with self.assertRaises(odoo_sizing.SizingError):
            odoo_sizing.compute(odoo_sizing.Box('one', ocpu=4, memory_gib=24), odoo_sizing.Assumptions(fixed_workers=1))

    def test_memory_caps_the_worker_count_below_the_cpu_formula(self):
        # A 26 GiB box cannot hold 9 workers beside the other containers; the cap bites.
        capped = odoo_sizing.compute(odoo_sizing.Box('cramped', ocpu=8, memory_gib=26), odoo_sizing.Assumptions())
        self.assertLess(capped.workers, 9)
        self.assertGreaterEqual(capped.workers, odoo_sizing.MIN_HTTP_WORKERS)
        self.assertIn('workers_memory_cap', capped.caps_applied)

    def test_a_box_too_small_for_its_own_services_is_refused(self):
        # 6 GiB cannot hold the OS reserve, buffers and the other containers plus two workers.
        with self.assertRaises(odoo_sizing.SizingError):
            odoo_sizing.compute(
                odoo_sizing.Box('tiny', ocpu=8, memory_gib=6),
                odoo_sizing.Assumptions(postgres_shared_buffers_mib=512, web_rss_mib=256, os_headroom_mib=512),
            )


class TestConnectionChain(unittest.TestCase):
    def setUp(self):
        self.sizing = odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1, odoo_sizing.Assumptions())

    def test_every_odoo_process_connection_is_budgeted(self):
        sizing = self.sizing
        clients = (sizing.workers + sizing.max_cron_threads) * sizing.db_maxconn + sizing.db_maxconn_gevent
        self.assertEqual(clients, sizing.odoo_client_connections)
        self.assertLessEqual(clients, sizing.pgbouncer_max_client_conn)

    def test_pgbouncer_server_connections_stay_below_postgres_and_leave_headroom(self):
        sizing = self.sizing
        self.assertLessEqual(
            sizing.pgbouncer_max_db_connections + sizing.postgres_reserved_connections,
            sizing.postgres_max_connections,
        )
        self.assertGreaterEqual(sizing.postgres_max_connections - sizing.postgres_reserved_connections
                                - sizing.pgbouncer_max_db_connections, 100)
        self.assertLessEqual(sizing.pgbouncer_max_db_connections, sizing.postgres_max_connections)

    def test_raising_db_maxconn_past_the_budget_is_refused(self):
        # Odoo's default of 64 connections per process oversubscribes the box.
        with self.assertRaises(odoo_sizing.SizingError):
            odoo_sizing.compute(
                odoo_sizing.BOX_JEDDAH_A1,
                odoo_sizing.Assumptions(db_maxconn_per_process=64),
            )

    def test_the_reported_client_connections_are_what_the_plan_budgeted(self):
        sizing = self.sizing
        self.assertEqual(sizing.odoo_client_connections,
                         (sizing.workers + sizing.max_cron_threads) * sizing.db_maxconn + sizing.db_maxconn_gevent)
        self.assertLessEqual(sizing.odoo_client_connections, sizing.pgbouncer_max_client_conn)

    def test_the_gevent_pool_is_explicit_and_holds_the_listen_connection_plus_working_ones(self):
        sizing = self.sizing
        self.assertEqual(sizing.db_maxconn_gevent, odoo_sizing.ODOO_DB_MAXCONN_GEVENT)
        self.assertEqual(sizing.db_maxconn_gevent,
                         odoo_sizing.GEVENT_LISTEN_CONNECTIONS + odoo_sizing.GEVENT_WORKING_CONNECTIONS)
        self.assertGreater(sizing.db_maxconn_gevent, odoo_sizing.GEVENT_LISTEN_CONNECTIONS)
        self.assertIn(f'db_maxconn_gevent = {sizing.db_maxconn_gevent}\n', sizing.odoo_fragment())
        # A pool of one is the LISTEN connection alone: no request could be served.
        with self.assertRaises(odoo_sizing.SizingError):
            odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1,
                                odoo_sizing.Assumptions(db_maxconn_gevent=odoo_sizing.GEVENT_LISTEN_CONNECTIONS))

    def test_the_postgres_total_counts_every_consumer(self):
        sizing = self.sizing
        ai = sizing.assumptions.ai_state_processes * odoo_sizing.AI_STATE_CONNECTIONS_PER_PROCESS
        self.assertEqual(sizing.ai_state_connections, ai)
        self.assertEqual(sizing.pgbouncer_session_connections,
                         odoo_sizing.GEVENT_LISTEN_CONNECTIONS + sizing.max_cron_threads)
        self.assertEqual(
            sizing.postgres_max_connections,
            sizing.pgbouncer_max_db_connections + sizing.pgbouncer_session_connections + ai
            + odoo_sizing.POSTGRES_RESERVED_CONNECTIONS + odoo_sizing.POSTGRES_HEADROOM_CONNECTIONS)

    def test_every_shape_keeps_the_gevent_and_ai_lines_inside_max_connections(self):
        for box in (odoo_sizing.BOX_JEDDAH_A1, odoo_sizing.Box('mid', 4, 22), odoo_sizing.Box('small', 2, 16)):
            for ai_processes in (0, 1, 2):
                try:
                    sizing = odoo_sizing.compute(box, odoo_sizing.Assumptions(ai_state_processes=ai_processes))
                except odoo_sizing.SizingError:
                    continue  # a box the plan refuses is not a shape it renders
                with self.subTest(box=box.name, ai=ai_processes):
                    self.assertEqual(sizing.ai_state_connections,
                                     ai_processes * odoo_sizing.AI_STATE_CONNECTIONS_PER_PROCESS)
                    self.assertLessEqual(sizing.odoo_client_connections, sizing.pgbouncer_max_client_conn)
                    self.assertGreaterEqual(
                        sizing.postgres_max_connections,
                        sizing.pgbouncer_max_db_connections + sizing.pgbouncer_session_connections
                        + sizing.ai_state_connections + odoo_sizing.POSTGRES_RESERVED_CONNECTIONS)
                    self.assertLessEqual(sizing.memory_total_mib,
                                         box.memory_gib * 1024 - odoo_sizing.MEMORY_RESERVE_MIB)

    def test_the_ai_worst_case_mirrors_the_service_constant(self):
        # `deploy/` imports no app package, so the value is read from the source text: a change there fails here.
        text = AI_TENANT_STATE.read_text(encoding='utf-8')
        pools = int(re.search(r'^MAX_OPEN_POOLS = (\d+)', text, re.M).group(1))
        size = int(re.search(r'^POOL_MAX_SIZE = (\d+)', text, re.M).group(1))
        self.assertRegex(text, r'(?m)^MAX_STATE_CONNECTIONS = MAX_OPEN_POOLS \* POOL_MAX_SIZE\b')
        self.assertEqual(odoo_sizing.AI_STATE_CONNECTIONS_PER_PROCESS, pools * size)

    def test_report_lists_the_invariants_it_checked(self):
        names = {item['name'] for item in self.sizing.invariants}
        self.assertEqual(names, {'connections_fit_pgbouncer', 'pgbouncer_fits_postgres', 'memory_fits_box',
                                 'databases_fit_in_ram', 'only_non_customer_facing_overcommits',
                                 'database_outlives_odoo', 'workers_within_cpu_formula', 'workers_at_least_two',
                                 'guard_buffers_fit', 'web_buffers_fit',
                                 'ledger_writer_progress', 'tenant_pool_within_ceiling'})
        self.assertTrue(all(item['holds'] for item in self.sizing.invariants))


class TestMemoryBudget(unittest.TestCase):
    def test_total_reservation_fits_the_box_with_headroom(self):
        sizing = odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1, odoo_sizing.Assumptions())
        total = sum(item['mib'] for item in sizing.memory_plan)
        self.assertEqual(total, sizing.memory_total_mib)
        self.assertLessEqual(total, odoo_sizing.BOX_JEDDAH_A1.memory_gib * 1024)
        self.assertGreaterEqual(odoo_sizing.BOX_JEDDAH_A1.memory_gib * 1024 - total, 1024)

    def test_odoo_reserves_the_soft_limit_and_may_burst_to_the_hard_one(self):
        sizing = odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1, odoo_sizing.Assumptions())
        gevent = [item for item in sizing.memory_plan if 'gevent' in str(item['item'])]
        self.assertEqual(len(gevent), 1)
        self.assertEqual(gevent[0]['mib'], odoo_sizing.ODOO_GEVENT_PROCESSES * sizing.limit_memory_soft_mib)
        processes = sizing.workers + sizing.max_cron_threads + odoo_sizing.ODOO_GEVENT_PROCESSES
        self.assertEqual(sizing.odoo_reservation_mib, processes * sizing.limit_memory_soft_mib)
        self.assertEqual(sizing.odoo_burst_mib, processes * (sizing.limit_memory_hard_mib - sizing.limit_memory_soft_mib))
        variables = odoo_sizing.compose_variables(sizing)
        ceiling = processes * sizing.limit_memory_hard_mib
        self.assertGreaterEqual(_mem_limit_mib(variables['LIWAN_ODOO_MEM_LIMIT']), ceiling)
        self.assertLess(_mem_limit_mib(variables['LIWAN_ODOO_MEM_LIMIT']), ceiling + 1024)
        self.assertEqual(_mem_limit_mib(variables['LIWAN_ODOO_MEM_RESERVATION']), sizing.odoo_reservation_mib)

    def test_the_reservations_written_to_compose_fit_the_ram_of_every_customer_facing_plan(self):
        """Sum what the rendered variables actually give each container (not the plan's own line items) and compare."""
        boxes = [odoo_sizing.Box(f'{ocpu}/{gib}', ocpu, gib) for ocpu, gib in
                 ((4, 22), (4, 24), (4, 28), (4, 32), (6, 40), (8, 48), (16, 96))]
        flag_sets = ({}, {'restore_slot': True}, {'tiktok_relay': True, 'tenant_storage': True, 'restore_slot': True})
        checked = 0
        for box in boxes:
            for tenants in (1, 10, 20, 40):
                for flags in flag_sets:
                    assumptions = odoo_sizing.Assumptions(tenants=tenants, **flags)
                    try:
                        sizing = odoo_sizing.compute(box, assumptions)
                    except odoo_sizing.SizingError:
                        continue
                    checked += 1
                    variables = odoo_sizing.compose_variables(sizing)
                    written = (_mem_limit_mib(variables['LIWAN_DB_MEM_RESERVATION'])
                               + _mem_limit_mib(variables['LIWAN_ODOO_MEM_RESERVATION'])
                               + _mem_limit_mib(variables[odoo_sizing.PROXY_MEM_LIMIT_KEY])
                               + sum(_mem_limit_mib(variables[service.variable]) for service in odoo_sizing.PLAN_SERVICES
                                     if odoo_sizing.plan_service_runs(assumptions, service))
                               + odoo_sizing.one_off_slot_mib(assumptions)
                               + sum(mib for _, mib in assumptions.fixed_containers)
                               + assumptions.os_headroom_mib)
                    with self.subTest(box=box.name, tenants=tenants, flags=flags):
                        self.assertEqual(written, sizing.memory_total_mib)
                        self.assertLessEqual(written, box.memory_gib * 1024 - odoo_sizing.MEMORY_RESERVE_MIB)
        self.assertGreater(checked, 40)

    def test_the_database_reserves_its_whole_limit(self):
        variables = odoo_sizing.compose_variables(odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1, odoo_sizing.Assumptions()))
        self.assertEqual(variables['LIWAN_DB_MEM_RESERVATION'], variables['LIWAN_DB_MEM_LIMIT'])

    def test_an_out_of_memory_kill_takes_odoo_before_postgresql(self):
        self.assertLess(odoo_sizing.DATABASE_OOM_SCORE_ADJ, 0)
        self.assertGreater(odoo_sizing.ODOO_OOM_SCORE_ADJ, 0)
        sizing = odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1, odoo_sizing.Assumptions())
        self.assertTrue(next(item for item in sizing.invariants if item['name'] == 'database_outlives_odoo')['holds'])
        self.assertEqual(sizing.as_report()['oom_score_adj'], {'database': -900, 'odoo': 500, 'optional_services': 800})
        self.assertGreater(odoo_sizing.OPTIONAL_SERVICE_OOM_SCORE_ADJ, odoo_sizing.ODOO_OOM_SCORE_ADJ)

    def test_the_reservations_are_the_limits_of_the_compose_files(self):
        reserved = dict(odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1, odoo_sizing.Assumptions()).assumptions.fixed_containers)
        limits = odoo_sizing.compose_limits_mib()
        for name in ('control-db', 'control-api', 'vendor-console', 'odoo-mail'):
            with self.subTest(name=name):
                self.assertEqual(reserved[f'{name} (compose limit)'], limits[name])
        one_shot = [mib for item, mib in reserved.items() if item.startswith('one-shot job slot')]
        self.assertEqual(one_shot, [max(limits[name] for name in odoo_sizing.ONE_SHOT_CONTAINERS)])
        # control-worker is dedicated-mode only: it carries a limit but no reservation.
        self.assertIn('control-worker', limits)
        self.assertFalse([item for item in reserved if item.startswith('control-worker')])

    def test_memory_limits_recycle_a_worker_before_the_box_does(self):
        sizing = odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1, odoo_sizing.Assumptions())
        self.assertLess(sizing.limit_memory_soft, sizing.limit_memory_hard)
        self.assertEqual((sizing.limit_memory_soft_mib, sizing.limit_memory_hard_mib), (640, 800))
        # Odoo 19 reads limit_memory_* in bytes; a bare 640 would be a 640-byte limit.
        self.assertEqual((sizing.limit_memory_soft, sizing.limit_memory_hard),
                         (640 * 1024 * 1024, 800 * 1024 * 1024))

    def test_a_memory_tight_box_shrinks_workers_instead_of_overcommitting(self):
        cramped = odoo_sizing.Box('cramped', ocpu=4, memory_gib=23)
        sizing = odoo_sizing.compute(cramped, odoo_sizing.Assumptions())
        self.assertLessEqual(sizing.workers, 2 * cramped.ocpu + 1)
        self.assertLessEqual(sizing.memory_total_mib, cramped.memory_gib * 1024 - 1024)
        self.assertEqual(sizing.overcommit_mib, 0)
        self.assertIn('workers_memory_cap', sizing.caps_applied)

    def test_a_box_that_cannot_serve_every_tenant_says_so_and_keeps_the_most_workers(self):
        sizing = odoo_sizing.compute(odoo_sizing.Box('mid', ocpu=4, memory_gib=23), odoo_sizing.Assumptions())
        self.assertLess(sizing.tenants_served, odoo_sizing.DEFAULT_TENANT_CAPACITY)
        self.assertIn('tenants_memory_cap', sizing.caps_applied)


class TestRenderedFragment(unittest.TestCase):
    def test_odoo_fragment_contains_the_computed_values_and_nothing_secret(self):
        sizing = odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1, odoo_sizing.Assumptions())
        fragment = sizing.odoo_fragment()
        self.assertIn(f'workers = {sizing.workers}\n', fragment)
        self.assertIn('max_cron_threads = 2', fragment)
        self.assertIn('db_maxconn = 8', fragment)
        self.assertIn(f'db_maxconn_gevent = {odoo_sizing.ODOO_DB_MAXCONN_GEVENT}\n', fragment)
        self.assertNotIn('limit_memory_hard_gevent', fragment)  # unset on purpose: it falls back to limit_memory_hard
        self.assertIn(f'limit_memory_soft = {640 * 1024 * 1024}\n', fragment)
        self.assertIn(f'limit_memory_hard = {800 * 1024 * 1024}\n', fragment)
        for forbidden in ('db_password', 'admin_passwd', 'db_host'):
            self.assertNotIn(forbidden, fragment)

    def test_postgres_and_pgbouncer_settings_are_rendered(self):
        sizing = odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1, odoo_sizing.Assumptions())
        postgres = sizing.postgres_settings()
        self.assertEqual(postgres['max_connections'], sizing.postgres_max_connections)
        self.assertEqual(postgres['shared_buffers'], '6GB')
        pgbouncer = sizing.pgbouncer_settings()
        self.assertEqual(pgbouncer['pool_mode'], 'transaction')
        self.assertEqual((pgbouncer['session_database'], pgbouncer['session_pool_mode']), ('postgres', 'session'))
        self.assertEqual(pgbouncer['session_pool_size'], sizing.pgbouncer_session_connections)
        self.assertEqual(pgbouncer['max_db_connections'], sizing.pgbouncer_max_db_connections)

    def test_json_report_round_trips(self):
        sizing = odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1, odoo_sizing.Assumptions())
        restored = json.loads(json.dumps(sizing.as_report()))
        self.assertEqual(restored['box']['ocpu'], 4)
        self.assertEqual(restored['odoo']['workers'], sizing.workers)
        self.assertEqual(restored['postgres']['max_connections'], sizing.postgres_max_connections)


class TestValidatorBudgetMatches(unittest.TestCase):
    """The runtime gate is exercised on real files, and its ceilings match the plan.

    The validator is copied standalone into the image, so it cannot import this
    module; it carries the safety ceilings instead. The plan lives once, in
    ``odoo_sizing``, and these tests prove the two agree and that the gate refuses
    the shapes it exists to refuse.
    """

    def setUp(self):
        self.validator = _validator()
        # The largest plan one Odoo instance may declare: nine workers, the shape the gate's ceilings were set from.
        self.sizing = odoo_sizing.compute(BOX_A1_4_32, odoo_sizing.Assumptions())

    def config(self, fragment):
        return (
            '[options]\n'
            'db_host = synthetic-db\n'
            'db_user = synthetic_user\n'
            'db_password = SYNTHETIC_PASSWORD_MUST_NOT_APPEAR\n'
            'admin_passwd = SYNTHETIC_ADMIN_MUST_NOT_APPEAR\n'
            'dbfilter = ^%h$\n'
            'list_db = False\n'
            'proxy_mode = False\n'
            'data_dir = /var/lib/odoo\n'
            'server_wide_modules = base,web,liwan_shared_dbselect\n'
            f'{fragment}'
        )

    def validate_text(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'synthetic.conf'
            path.write_text(text)
            path.chmod(0o400)
            self.validator.validate_config(path)

    def test_the_generated_production_fragment_passes_the_gate(self):
        self.validate_text(self.config(self.sizing.odoo_fragment()))

    def test_the_production_box_fragment_passes_the_gate(self):
        production = odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1, odoo_sizing.Assumptions())
        self.validate_text(self.config(production.odoo_fragment()))

    def test_the_gate_refuses_worker_counts_above_a_single_box(self):
        over = self.config(self.sizing.odoo_fragment().replace('workers = 9', 'workers = 400'))
        with self.assertRaises(self.validator.ConfigRejected):
            self.validate_text(over)

    def test_the_gate_refuses_an_incomplete_worker_budget(self):
        full = self.sizing.odoo_fragment()
        for missing in ('db_maxconn = 8\n', f'db_maxconn_gevent = {odoo_sizing.ODOO_DB_MAXCONN_GEVENT}\n',
                        'limit_memory_soft = 671088640\n',
                        'limit_memory_hard = 838860800\n'):
            with self.subTest(missing=missing), self.assertRaises(self.validator.ConfigRejected):
                self.validate_text(self.config(full.replace(missing, '')))

    def test_a_bigger_worker_count_requires_its_whole_budget(self):
        # A two-worker local acceptance stack may keep Odoo's defaults; anything
        # larger must state its connection and memory bounds.
        self.validate_text(self.config('workers = 2\n'))
        for fragment in ('workers = 3\n', 'workers = 9\n', 'workers = 9\ndb_maxconn = 8\n'):
            with self.subTest(fragment=fragment), self.assertRaises(self.validator.ConfigRejected):
                self.validate_text(self.config(fragment))

    def test_the_unsized_local_shape_is_bounded_by_the_same_pool_the_plan_reserves(self):
        # Why two workers with no budget is safe and three is not: at Odoo's default
        # 64-connection pool the small shape is (2 + 2) * 64 = 256 connections, inside
        # the production plan's 338 max_connections; three workers is (3 + 2) * 64 =
        # 320 plus the pool itself, and a nine-worker plan is 704.
        default_pool = odoo_sizing.ODOO_DEFAULT_DB_MAXCONN
        self.assertLessEqual((2 + self.sizing.max_cron_threads) * default_pool,
                             self.sizing.postgres_max_connections)
        self.assertGreater((self.sizing.workers + self.sizing.max_cron_threads) * default_pool,
                           self.sizing.postgres_max_connections)

    def test_the_gate_refuses_the_unsized_shape_the_old_gate_forced(self):
        # workers=2 with no budget is accepted only as the local shape; the plan's
        # production fragment must carry the full budget instead.
        self.assertIn('db_maxconn', self.sizing.odoo_fragment())
        self.assertIn('limit_memory_hard', self.sizing.odoo_fragment())

    def test_the_gate_refuses_a_db_maxconn_that_oversubscribes_the_pool(self):
        # Odoo's own default of 64 connections per process would exceed the pool.
        naive = self.config(self.sizing.odoo_fragment().replace('db_maxconn = 8', 'db_maxconn = 64'))
        with self.assertRaises(self.validator.ConfigRejected):
            self.validate_text(naive)

    def test_the_gate_bounds_the_gevent_pool(self):
        gevent = f'db_maxconn_gevent = {odoo_sizing.ODOO_DB_MAXCONN_GEVENT}'
        for value in ('1', '64'):
            with self.subTest(value=value), self.assertRaises(self.validator.ConfigRejected):
                self.validate_text(self.config(self.sizing.odoo_fragment().replace(gevent, f'db_maxconn_gevent = {value}')))

    def test_the_gate_counts_the_gevent_pool_in_the_client_connections(self):
        # Exactly at the ceiling passes; the gevent pool is what pushes (9 + 2) * 8 past it when it is larger.
        self.assertEqual((self.sizing.workers + self.sizing.max_cron_threads) * self.sizing.db_maxconn
                         + self.validator.MAX_DB_MAXCONN_GEVENT, self.validator.MAX_ODOO_CLIENT_CONNECTIONS)
        over = self.config(self.sizing.odoo_fragment().replace('max_cron_threads = 2', 'max_cron_threads = 3'))
        with self.assertRaises(self.validator.ConfigRejected):
            self.validate_text(over)

    def test_the_gate_refuses_a_soft_memory_limit_at_or_above_the_hard_one(self):
        inverted = self.config(self.sizing.odoo_fragment().replace(
            'limit_memory_soft = 671088640', 'limit_memory_soft = 838860800'))
        with self.assertRaises(self.validator.ConfigRejected):
            self.validate_text(inverted)

    def test_the_gate_still_accepts_a_small_local_stack(self):
        # The acceptance stacks size a two-worker box; the gate bounds it, it does not force production numbers.
        self.validate_text(self.config('workers = 2\nmax_cron_threads = 0\n'))

    def test_the_memory_ceilings_are_bytes_and_match_the_plan(self):
        self.assertEqual(self.validator.MAX_LIMIT_MEMORY_HARD, self.sizing.limit_memory_hard)
        self.assertEqual(self.validator.MAX_LIMIT_MEMORY_SOFT, self.sizing.limit_memory_soft)

    def test_the_gate_refuses_a_hard_limit_above_the_plan_in_bytes(self):
        over = self.config(self.sizing.odoo_fragment().replace(
            'limit_memory_hard = 838860800', 'limit_memory_hard = 838860801'))
        with self.assertRaises(self.validator.ConfigRejected):
            self.validate_text(over)

    def test_the_pool_ceiling_matches_the_plan(self):
        self.assertEqual(self.validator.MAX_ODOO_CLIENT_CONNECTIONS,
                         odoo_sizing.MAX_ODOO_CLIENT_CONNECTIONS)
        self.assertEqual(self.validator.MAX_CLIENT_CONNECTIONS, self.sizing.pgbouncer_max_client_conn)
        self.assertEqual(self.validator.MAX_WORKERS, self.sizing.max_workers_ceiling)
        self.assertEqual(self.validator.MAX_DB_MAXCONN, self.sizing.db_maxconn)
        self.assertEqual(self.validator.MAX_DB_MAXCONN_GEVENT, self.sizing.db_maxconn_gevent)
        self.assertLessEqual(self.sizing.odoo_client_connections,
                             self.validator.MAX_ODOO_CLIENT_CONNECTIONS)
        self.assertLessEqual(self.sizing.odoo_client_connections,
                             self.validator.MAX_CLIENT_CONNECTIONS)


def _rendered_services() -> dict:
    """The one stack rendered with the plan's sizing values, the services of every profile (compose config as JSON)."""
    if shutil.which('docker') is None:
        raise unittest.SkipTest('docker CLI not installed: cannot render the stack')
    with tempfile.TemporaryDirectory() as tmp:
        envfile = Path(tmp) / 'sizing.test.env'
        env = {**stack_render.read_env(LOCAL_ENV), 'LIWAN_IMAGE_TAG': 'test', 'ODOO_COMMIT': 'dummy',
               'DB_PASSWORD': 'dummy', 'DB_ADMIN_PASSWORD': 'dummy-admin', 'LIWAN_SHARED_PROXY_TOKEN': 'dummy',
               'LIWAN_SESSION_KEYS': 'dummy', 'LIWAN_SESSION_ACTIVE_KID': 'k1', 'LIWAN_SHARED_ODOO_CONFIG': '/tmp/odoo.conf',
               'LIWAN_TENANT_REGISTRY_DIR': '/tmp', 'LIWAN_CONTROL_STATE_DIR': '/tmp', 'LIWAN_TENANT_STORAGE_FILES_DIR': '/tmp'}
        envfile.write_text(''.join(f'{key}={value}\n' for key, value in env.items()), encoding='utf-8')
        with stack_render.rendered_stack(envfile) as stack:
            done = subprocess.run(
                ['docker', 'compose', '--project-directory', str(ROOT / 'deploy'), '--env-file', str(envfile),
                 '--env-file', str(stack.with_name(stack_render.SIZING_FILE)), '-f', str(stack), '--profile', '*',
                 'config', '--format', 'json'],
                capture_output=True, text=True, timeout=120, cwd=ROOT,
                env={k: v for k, v in os.environ.items() if not k.startswith(('LIWAN_', 'ODOO_', 'DB_'))})
    if done.returncode:
        raise AssertionError(done.stderr.strip()[:600])
    return json.loads(done.stdout)


class TestStackPinsThePlan(unittest.TestCase):
    """The one stack definition is the place the plan's numbers are applied."""

    def setUp(self):
        self.sizing = odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1, odoo_sizing.Assumptions())
        self.document = _rendered_services()
        self.services = self.document['services']

    def test_the_validator_passes_the_rendered_production_fragment(self):
        """The rendered fragment is exactly what the runtime gate accepts."""
        text = (
            '[options]\n'
            'db_host = synthetic-db\n'
            'db_user = synthetic_user\n'
            'db_password = SYNTHETIC_PASSWORD_MUST_NOT_APPEAR\n'
            'admin_passwd = SYNTHETIC_ADMIN_MUST_NOT_APPEAR\n'
            'dbfilter = ^%h$\n'
            'list_db = False\n'
            'proxy_mode = False\n'
            'data_dir = /var/lib/odoo\n'
            'server_wide_modules = base,web,liwan_shared_dbselect\n'
            f'{self.sizing.odoo_fragment()}'
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'synthetic.conf'
            path.write_text(text)
            path.chmod(0o400)
            _validator().validate_config(path)

    def test_the_render_cli_emits_only_sizing_options(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = odoo_sizing.main(['--render', 'odoo'])
        self.assertEqual(code, 0)
        lines = output.getvalue().splitlines()
        self.assertEqual(lines, self.sizing.odoo_fragment().splitlines())
        for line in lines:
            self.assertNotIn('password', line)
            self.assertNotIn('db_host', line)

    def test_the_cli_refuses_a_tenant_count_outside_the_pools_range(self):
        # The pool's own reader enforces the same bound (`deploy/release/pools.py`); the CLI must not render a plan for
        # more tenants than one pool may serve. `compute` keeps accepting any positive count for the tests below.
        ceiling = odoo_sizing.TENANT_CAPACITY_CEILING
        for tenants in ('0', str(ceiling + 1), '500'):
            with self.subTest(tenants=tenants):
                output, error = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                    self.assertEqual(odoo_sizing.main(['--tenants', tenants]), 1)
                self.assertEqual(error.getvalue(), f'odoo_sizing: --tenants is a whole number from 1 to {ceiling}\n')
                self.assertEqual(output.getvalue(), '')
        for tenants in ('1', str(ceiling)):
            with self.subTest(tenants=tenants):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(odoo_sizing.main(['--tenants', tenants]), 0)

    def test_the_odoo_memory_envelope_matches_the_plan(self):
        # The worker budget lives in the config file (the launcher accepts no flags);
        # the stack carries the container envelope for the same plan.
        sizing = self.sizing
        ceiling_mib = (sizing.workers + sizing.max_cron_threads + odoo_sizing.ODOO_GEVENT_PROCESSES) \
            * sizing.limit_memory_hard_mib
        block = self.services['odoo']
        self.assertGreaterEqual(_mem_limit_mib(block['mem_limit']), ceiling_mib)
        self.assertEqual(block['cpu_shares'], 1024)

    def test_every_plan_set_container_is_limited_to_its_plan_line_and_the_kill_order_holds(self):
        sizing, services = self.sizing, self.services
        assumptions = sizing.assumptions
        expected = {'web': assumptions.web_rss_mib, 'proxy': sizing.proxy_mib, 'guard': assumptions.guard_mib,
                    'ai': assumptions.ai_mib, 'pgbouncer': assumptions.pgbouncer_mib,
                    'odoo-egress': assumptions.egress_mib, 'ai-egress': assumptions.egress_mib,
                    'tenant-storage-egress': assumptions.egress_mib, 'tiktok-relay': assumptions.tiktok_relay_mib,
                    'tenant-storage': assumptions.tenant_storage_mib}
        for name, mib in expected.items():
            with self.subTest(service=name):
                self.assertEqual(int(services[name]['mem_limit']), mib * 1024 * 1024)
        self.assertEqual(int(services['proxy']['memswap_limit']), int(services['proxy']['mem_limit']))
        self.assertEqual(services['proxy']['environment']['GOMEMLIMIT'], f'{sizing.proxy_gomemlimit_mib}MiB')
        db, odoo = services['db'], services['odoo']
        self.assertEqual(int(db['mem_reservation']), int(db['mem_limit']))
        self.assertEqual(int(odoo['mem_reservation']), sizing.odoo_reservation_mib * 1024 * 1024)
        self.assertLess(int(odoo['mem_reservation']), int(odoo['mem_limit']))
        self.assertEqual((db['oom_score_adj'], odoo['oom_score_adj']),
                         (odoo_sizing.DATABASE_OOM_SCORE_ADJ, odoo_sizing.ODOO_OOM_SCORE_ADJ))

    def test_the_stack_carries_no_odoo_sizing_flags(self):
        # launch_odoo.py (outside this package) rejects CLI overrides in shared mode;
        # the plan reaches Odoo through the config file rendered by --render odoo.
        self.assertFalse(self.services['odoo'].get('command'))

    def test_postgres_settings_come_from_the_plan(self):
        argv = self.services['db']['command']
        settings = dict(item.split('=', 1) for item in argv if '=' in item)
        self.assertEqual(int(settings['max_connections']), self.sizing.postgres_max_connections)
        self.assertEqual(settings['shared_buffers'], self.sizing.postgres_shared_buffers)
        expected = self.sizing.postgres_settings()
        for key in ('superuser_reserved_connections', 'effective_cache_size',
                    'work_mem', 'maintenance_work_mem'):
            with self.subTest(key=key):
                self.assertEqual(settings[key], str(expected[key]))

    def test_pgbouncer_is_off_until_the_soak_test_passes(self):
        # docs/operations/odoo-sizing.md §6: transaction pooling is unproven at depth.
        self.assertEqual(self.services['pgbouncer']['profiles'], ['pgbouncer'])

    def test_pgbouncer_shares_the_database_network_with_postgres_and_odoo(self):
        # A pgbouncer with no declaration would sit on `default` and reach neither.
        pgbouncer = set(self.services['pgbouncer']['networks'])
        self.assertTrue(pgbouncer)
        self.assertTrue(pgbouncer <= set(self.document['networks']))
        self.assertTrue(pgbouncer & set(self.services['db']['networks']))
        self.assertTrue(pgbouncer & set(self.services['odoo']['networks']))
        self.assertNotIn('default', pgbouncer)

    def test_pgbouncer_is_hardened_like_the_other_services(self):
        block = self.services['pgbouncer']
        self.assertEqual(block['cap_drop'], ['ALL'])
        self.assertIn('no-new-privileges:true', block['security_opt'])
        self.assertIs(block['read_only'], True)
        self.assertIn('tmpfs', block)

    def test_pgbouncer_settings_come_from_the_plan(self):
        expected = self.sizing.pgbouncer_settings()
        ini = self._pgbouncer_ini()
        settings = dict(re.findall(r'^(\w+) = (.*)$', ini['[pgbouncer]'], re.M))
        self.assertEqual(int(settings['max_client_conn']), expected['max_client_conn'])
        self.assertEqual(int(settings['default_pool_size']), expected['default_pool_size'])
        self.assertEqual(int(settings['max_db_connections']), expected['max_db_connections'])
        self.assertEqual(int(settings['reserve_pool_size']), expected['reserve_pool_size'])
        self.assertEqual(settings['pool_mode'], expected['pool_mode'])

    def _pgbouncer_ini(self):
        """The rendered pgbouncer.ini, split by section header (the image reads it from the mounted config)."""
        mount = next(item for item in self.services['pgbouncer']['configs'] if item['target'].endswith('pgbouncer.ini'))
        text = self.document['configs'][mount['source']]['content']
        sections = re.split(r'(?m)^(\[\w+\])$', text)
        return {sections[i]: sections[i + 1] for i in range(1, len(sections), 2)}

    def test_pgbouncer_serves_the_postgres_database_per_session_and_tenants_per_transaction(self):
        # LISTEN imbus and cron_trigger live in the `postgres` database; a transaction pool would drop the LISTEN when
        # the server connection is handed to another client.
        pgbouncer = self.sizing.pgbouncer_settings()
        databases = self._pgbouncer_ini()['[databases]']
        lines = {name.strip(): options for name, options in re.findall(r'^(\S+) = (.*)$', databases, re.M)}
        self.assertEqual(set(lines), {pgbouncer['session_database'], '*'})
        self.assertIn(f'pool_mode={pgbouncer["session_pool_mode"]}', lines['postgres'])
        self.assertIn(f'pool_size={pgbouncer["session_pool_size"]}', lines['postgres'])
        self.assertNotIn('pool_mode', lines['*'])
        self.assertEqual(pgbouncer['pool_mode'], 'transaction')
        settings = self._pgbouncer_ini()['[pgbouncer]']
        self.assertIn('pool_mode = transaction', settings)
        self.assertIn('auth_type = scram-sha-256', settings)

    def test_every_external_image_of_the_stack_is_pinned_by_digest(self):
        text = (stack_render.STACK / 'compose.yml').read_text(encoding='utf-8')
        images = [image for image in re.findall(r'^\s+image:\s*(\S+)', text, re.M) if not image.startswith('liwan-')]
        self.assertTrue(images)
        for image in images:
            with self.subTest(image=image):
                self.assertRegex(image, r'@sha256:[0-9a-f]{64}$')


class TestEveryContainerIsClassified(unittest.TestCase):
    """The reservation list is the compose files' own service list: a new service cannot join the host unclassified."""

    def classified(self):
        groups = {
            'steady, limit read from the compose file': {name for name, _ in odoo_sizing.STEADY_COMPOSE_LIMITED},
            'one-shot': set(odoo_sizing.ONE_SHOT_CONTAINERS),
            'dedicated mode only': set(odoo_sizing.DEDICATED_MODE_ONLY),
            'plan-derived': set(odoo_sizing.PLAN_DERIVED_SERVICES),
            'plan-set': {service.name for service in odoo_sizing.PLAN_SERVICES},
        }
        seen = {}
        for group, names in groups.items():
            for name in names:
                self.assertNotIn(name, seen, f'{name} is in two groups')
                seen[name] = group
        return seen

    def test_every_service_of_both_compose_files_is_classified_and_no_name_is_stale(self):
        found = {}
        for path in (odoo_sizing.STACK_COMPOSE, odoo_sizing.CONTROL_PLANE_COMPOSE):
            found.update(odoo_sizing.compose_services(path))
        classified = self.classified()
        self.assertEqual(sorted(set(found) - set(classified)), [], 'services no group names')
        self.assertEqual(sorted(set(classified) - set(found)), [], 'names that match no service')

    def test_a_limit_written_in_a_compose_file_belongs_to_a_service_the_plan_reserves_or_names(self):
        classified = self.classified()
        for name in odoo_sizing.compose_limits_mib():
            with self.subTest(service=name):
                self.assertIn(classified[name], (
                    'steady, limit read from the compose file', 'one-shot', 'dedicated mode only'))

    def test_every_plan_set_service_carries_its_tables_limit_variable_in_the_stack(self):
        text = odoo_sizing.STACK_COMPOSE.read_text(encoding='utf-8')
        for service in odoo_sizing.PLAN_SERVICES:
            block = re.search(rf'(?ms)^  {re.escape(service.name)}:\n(.*?)(?=^  [\w-]+:\n|^\S)', text).group(1)
            with self.subTest(service=service.name):
                self.assertIn(f'mem_limit: ${{{service.variable}:?', block)
                self.assertTrue(hasattr(odoo_sizing.Assumptions(), service.field))
        proxy_block = re.search(r'(?ms)^  proxy:\n(.*?)(?=^  [\w-]+:\n|^\S)', text).group(1)
        self.assertIn(f'mem_limit: ${{{odoo_sizing.PROXY_MEM_LIMIT_KEY}:?', proxy_block)
        self.assertIn(f'memswap_limit: ${{{odoo_sizing.PROXY_MEM_LIMIT_KEY}:?', proxy_block)
        self.assertIn(f'GOMEMLIMIT: ${{{odoo_sizing.PROXY_GOMEMLIMIT_KEY}:?', proxy_block)
        self.assertFalse(hasattr(odoo_sizing.Assumptions(), 'proxy_mib'))

    def test_the_retryable_services_are_killed_before_odoo_in_every_case(self):
        text = odoo_sizing.STACK_COMPOSE.read_text(encoding='utf-8')
        optional = [service.name for service in odoo_sizing.PLAN_SERVICES if service.runs in odoo_sizing.OPTIONAL_SERVICES]
        self.assertEqual(sorted(optional), ['restore-db', 'restore-odoo', 'tenant-storage', 'tenant-storage-egress', 'tiktok-relay'])
        # `tiktok-relay` carries a customer channel and frees at most 256 MiB: it stays unscored, like `web`.
        retryable = [name for name in optional if name != 'tiktok-relay']
        for name in retryable:
            block = re.search(rf'(?ms)^  {name}:\n(.*?)(?=^  [\w-]+:\n|^\S)', text).group(1)
            with self.subTest(service=name):
                self.assertIn(f'oom_score_adj: {odoo_sizing.OPTIONAL_SERVICE_OOM_SCORE_ADJ}\n', block)
        self.assertEqual(sorted(name for name, score in _compose_scores(text).items()
                                if score == odoo_sizing.OPTIONAL_SERVICE_OOM_SCORE_ADJ), sorted(retryable))
        self.assertGreater(odoo_sizing.OPTIONAL_SERVICE_OOM_SCORE_ADJ, odoo_sizing.ODOO_OOM_SCORE_ADJ)

    def test_the_compose_files_carry_the_kill_order_the_plan_states(self):
        stack = odoo_sizing.STACK_COMPOSE.read_text(encoding='utf-8')
        control = odoo_sizing.CONTROL_PLANE_COMPOSE.read_text(encoding='utf-8')

        def block(text, name):
            return re.search(rf'(?ms)^  {re.escape(name)}:\n(.*?)(?=^  [\w-]+:\n|^\S)', text).group(1)

        self.assertIn(f'oom_score_adj: {odoo_sizing.DATABASE_OOM_SCORE_ADJ}\n', block(stack, 'db'))
        self.assertIn(f'oom_score_adj: {odoo_sizing.DATABASE_OOM_SCORE_ADJ}\n', block(control, 'control-db'))
        self.assertIn(f'oom_score_adj: {odoo_sizing.ODOO_OOM_SCORE_ADJ}\n', block(stack, 'odoo'))
        self.assertIn('mem_reservation: ${LIWAN_DB_MEM_RESERVATION', block(stack, 'db'))
        self.assertIn('mem_reservation: ${LIWAN_ODOO_MEM_RESERVATION', block(stack, 'odoo'))
        control_db = block(control, 'control-db')
        self.assertEqual(re.search(r'mem_reservation: (\w+)', control_db).group(1),
                         re.search(r'mem_limit: (\w+)', control_db).group(1))
        for name in ('web', 'proxy', 'guard', 'pgbouncer', 'odoo-egress', 'odoo-mail', 'tiktok-relay'):
            with self.subTest(service=name):
                self.assertNotIn('oom_score_adj', block(stack, name))


def _compose_scores(text):
    """``{service: oom_score_adj}`` of every service of a compose file that sets one (read from the file, never typed)."""
    services = re.search(r'(?ms)^services:\n(.*?)(?=^\S)', text).group(1)
    scores = {}
    for match in re.finditer(r'(?ms)^  ([\w-]+):\n(.*?)(?=^  [\w-]+:\n|\Z)', services):
        score = re.search(r'(?m)^    oom_score_adj: (-?\d+)\s*$', match.group(2))
        if score:
            scores[match.group(1)] = int(score.group(1))
    return scores


def scale_plans():
    """The plans of the operations page's scale-up table, one ``(box label, plan)`` per box."""
    staging = odoo_sizing.BOX_PROFILES['staging_12g']
    return (
        ('4 / 24', odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1, odoo_sizing.Assumptions())),
        ('staging 2 / 12', odoo_sizing.compute(staging.box, replace(staging.assumptions, tenants=10))),
        ('4 / 28', odoo_sizing.compute(odoo_sizing.Box('4/28', 4, 28), odoo_sizing.Assumptions())),
        ('4 / 30', odoo_sizing.compute(odoo_sizing.Box('4/30', 4, 30), odoo_sizing.Assumptions())),
        ('4 / 32', odoo_sizing.compute(BOX_A1_4_32, odoo_sizing.Assumptions())),
        ('e5 6 / 48', odoo_sizing.plan_for_profile('e5_6ocpu_48g')),
        ('16 / 96', odoo_sizing.compute(odoo_sizing.Box('16/96', 16, 96), odoo_sizing.Assumptions())),
    )


def scale_rows():
    """The scale-up table of the operations page, one line per box, produced by ``compute`` (the page cannot drift).

    The line prints the plan's figures, so every cell is computed, none typed.
    """
    for label, sizing in scale_plans():
        variables = odoo_sizing.compose_variables(sizing)
        yield (f'| {label} | {sizing.workers} | {sizing.web_admission.session_active} / {sizing.web_admission.session_queued} '
               f'| {sizing.tenants_served} | {sizing.pgbouncer_max_db_connections} '
               f'| {variables["LIWAN_DB_MEM_LIMIT"]} | {variables["LIWAN_ODOO_MEM_LIMIT"]} / '
               f'{variables["LIWAN_ODOO_MEM_RESERVATION"]} | {sizing.memory_total_mib} / {sizing.box.memory_gib * 1024} '
               f'| {sizing.overcommit_mib} | {" ".join(sizing.caps_applied) or "-"} |')


class TestLedgerWriterPool(unittest.TestCase):
    """One connection of a tenant's pool always remains for a storage ledger writer."""

    def assert_progress(self, sizing):
        pinned = sizing.workers + 2 * sizing.max_cron_threads
        settings = sizing.pgbouncer_settings()
        self.assertGreaterEqual(settings['default_pool_size'], pinned + 1)
        self.assertLessEqual(settings['default_pool_size'] + settings['reserve_pool_size'], settings['max_db_connections'])
        invariants = {item['name']: item['holds'] for item in sizing.invariants}
        self.assertIs(invariants['ledger_writer_progress'], True)
        self.assertIs(invariants['tenant_pool_within_ceiling'], True)

    def test_each_profile_has_its_pool_and_reserve(self):
        for name, expected in (('jeddah_a1', (8, 2)), ('e5_6ocpu_48g', (14, 3)), ('staging_12g', (5, 2))):
            with self.subTest(profile=name):
                report = odoo_sizing.plan_for_profile(name).as_report()['pgbouncer']
                self.assertEqual((report['default_pool_size'], report['reserve_pool_size']), expected)

    def test_one_tenant_takes_the_ceiling_and_the_reserve_shrinks_to_fit(self):
        for name, expected in (('jeddah_a1', (50, 0)), ('staging_12g', (20, 0))):
            with self.subTest(profile=name):
                sizing = odoo_sizing.plan_for_profile(name, tenants=1)
                settings = sizing.pgbouncer_settings()
                self.assertEqual((settings['default_pool_size'], settings['reserve_pool_size']), expected)
                self.assert_progress(sizing)

    def test_the_floor_binds_and_the_reserve_is_cut_to_what_the_ceiling_has_left(self):
        # No default plan gets here (its largest pool is under its smallest ceiling), so the assumptions are custom: many
        # cron threads on one-connection processes. The floor is 2 + 8 x 2 + 1 = 19 under a ceiling of 20, and the
        # reserve's own rule (19 // 4 = 4) is cut to 1.
        sizing = odoo_sizing.compute(odoo_sizing.Box('16/96', 16, 96), odoo_sizing.Assumptions(
            tenants=2, fixed_workers=2, max_cron_threads=8, db_maxconn_per_process=1, db_maxconn_gevent=2))
        settings = sizing.pgbouncer_settings()
        self.assertEqual((settings['default_pool_size'], settings['reserve_pool_size'], settings['max_db_connections']),
                         (19, 1, 20))
        self.assert_progress(sizing)

    def test_every_documented_plan_keeps_the_progress_connection(self):
        for label, sizing in scale_plans():
            with self.subTest(box=label):
                self.assert_progress(sizing)

    def test_fixed_workers_at_the_gate_keep_the_progress_connection(self):
        box = odoo_sizing.Box('16/96', 16, 96)
        gate = odoo_sizing.compute(box, odoo_sizing.Assumptions()).max_workers_ceiling
        sizing = odoo_sizing.compute(box, odoo_sizing.Assumptions(fixed_workers=gate))
        self.assertEqual(sizing.workers, gate)
        self.assert_progress(sizing)


class TestOperationsRecord(unittest.TestCase):
    def test_the_recorded_page_carries_the_computed_numbers(self):
        sizing = odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1, odoo_sizing.Assumptions())
        text = SIZING_DOC.read_text(encoding='utf-8')
        for expected in (
            f'workers = {sizing.workers}',
            f'max_cron_threads = {sizing.max_cron_threads}',
            f'db_maxconn = {sizing.db_maxconn}',
            f'`{sizing.pgbouncer_max_client_conn}`',
            f'`{sizing.pgbouncer_max_db_connections}`',
            f'`{sizing.postgres_max_connections}`',
            f'| `pgbouncer default_pool_size` | `{sizing.pgbouncer_pool_size}` |',
            f'| `pgbouncer reserve_pool_size` | `{sizing.pgbouncer_reserve_pool_size}` |',
            f'**{sizing.memory_total_mib}**',
            f'**{sizing.memory_free_mib}**',
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, text)
        self.assertIn(str(sizing.tenants), text)
        self.assertIn('RPO', text)
        self.assertIn('RTO', text)

    def test_the_recorded_page_carries_each_profiles_pool_and_reserve(self):
        pools = {}
        for name in ('jeddah_a1', 'e5_6ocpu_48g', 'staging_12g'):
            sizing = odoo_sizing.plan_for_profile(name)
            pools[name] = f'{sizing.pgbouncer_pool_size} + {sizing.pgbouncer_reserve_pool_size} على `{name}`'
        sentence = 'الناتج: ' + '، و'.join(pools.values()) + '.'
        self.assertIn(sentence, ' '.join(SIZING_DOC.read_text(encoding='utf-8').split()))

    def test_the_recorded_memory_table_adds_up_to_the_computed_total(self):
        sizing = odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1, odoo_sizing.Assumptions())
        text = SIZING_DOC.read_text(encoding='utf-8')
        for item in sizing.memory_plan:
            with self.subTest(item=item['item']):
                self.assertIn(f'| {item["item"]} | {item["mib"]} |', text)
        self.assertIn(f'| **{sizing.memory_total_mib}** |', text)

    def test_the_scale_up_table_is_what_the_plan_computes(self):
        text = SIZING_DOC.read_text(encoding='utf-8')
        rows = list(scale_rows())
        self.assertEqual(len(rows), 7)
        for row in rows:
            with self.subTest(row=row):
                self.assertIn(row, text)

    def test_the_documented_kill_order_names_the_compose_scores(self):
        scores = {**_compose_scores(odoo_sizing.STACK_COMPOSE.read_text(encoding='utf-8')),
                  **_compose_scores(odoo_sizing.CONTROL_PLANE_COMPOSE.read_text(encoding='utf-8'))}
        text = SIZING_DOC.read_text(encoding='utf-8')
        order = re.search(r'(?ms)^ترتيب القتل.*?\n\n((?:- [^\n]*\n)+)', text).group(1)
        tiers = {}
        for line in order.splitlines():
            label = re.match(r'- (-?\d+|بلا درجة)', line).group(1)
            tiers[int(label) if label != 'بلا درجة' else None] = set(re.findall(r'`([\w-]+)`', line.split(':', 1)[1]))
        self.assertEqual(sorted(tiers, key=lambda tier: (tier is None, tier)), [-900, 500, 800, None])
        for tier, named in tiers.items():
            with self.subTest(tier=tier):
                if tier is None:
                    self.assertEqual({name for name in named if name in scores}, set())
                else:
                    self.assertEqual(named, {name for name, score in scores.items() if score == tier})
        self.assertEqual(tiers[800], {'restore-db', 'restore-odoo', 'tenant-storage', 'tenant-storage-egress'})
        self.assertIn('tiktok-relay', tiers[None])

    def test_the_page_states_what_is_assumed_and_what_nothing_enforces(self):
        text = SIZING_DOC.read_text(encoding='utf-8')
        assumptions = odoo_sizing.Assumptions()
        # Every container limit of the one service table is a row of the page, computed from the table.
        for service in odoo_sizing.PLAN_SERVICES:
            with self.subTest(limit=service.name):
                self.assertIn(f'| {service.name} | {getattr(assumptions, service.field)} |', text)
        for phrase in ('H12', 'deploy/loadtest/README.md', 'غير مقاسة', 'لا شيء يمنع',
                       f'LIMIT_MEMORY_SOFT_MIB // {odoo_sizing.ODOO_REGISTRY_MIB}',
                       odoo_sizing.SIZING_SERVICES_KEY, 'job-loop.ts',
                       'liwan-effect.socket', 'set_limit_memory_hard',
                       odoo_sizing.WEB_SESSION_POOL_ACTIVE_KEY, odoo_sizing.WEB_SESSION_POOL_QUEUED_KEY,
                       odoo_sizing.PROXY_GOMEMLIMIT_KEY, '273,780', 'reverse_proxy/upstreams',
                       'deploy/control-plane/Caddyfile.snippet', 'deploy/vendor-admin/Caddyfile.snippet',
                       'deploy/control-plane/Caddyfile.platform.snippet',
                       '2026-12-25', '1.25 vCPU'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, text)


class TestProxySizing(unittest.TestCase):
    def test_caddyfile_rate_zones_parse_to_expected_bytes_per_address(self):
        snippets = odoo_sizing.compose_commercial_caddy_snippets()
        self.assertEqual(
            [path.relative_to(ROOT).as_posix() for path in snippets],
            [
                'deploy/control-plane/Caddyfile.snippet',
                'deploy/vendor-admin/Caddyfile.snippet',
                'deploy/control-plane/Caddyfile.platform.snippet',
            ],
        )
        zones = odoo_sizing.caddyfile_rate_zones()
        self.assertEqual(len(zones), 18)
        by_name = {zone.name: zone for zone in zones}
        self.assertEqual(by_name['liwan_payment_events'].events, 120)
        self.assertEqual(by_name['liwan_admin'].events, 600)
        self.assertEqual(by_name['liwan_admin_auth'].events, 20)
        self.assertEqual(by_name['liwan_platform'].events, 1200)
        for zone in zones:
            with self.subTest(zone=zone.name):
                self.assertTrue(zone.name)
                self.assertGreater(zone.events, 0)
                self.assertTrue(zone.window)
        self.assertEqual(odoo_sizing.proxy_bytes_per_address(zones), 273780)

    def test_rate_limit_blocks_with_matchers_are_parsed_alongside_plain_blocks(self):
        text = (
            'example.test {\n'
            '\troute {\n'
            '\t\trate_limit {\n'
            '\t\t\tzone plain_zone {\n'
            '\t\t\t\tkey {client_ip}\n'
            '\t\t\t\tevents 100\n'
            '\t\t\t\twindow 1m\n'
            '\t\t\t}\n'
            '\t\t}\n'
            '\t\trate_limit @api_matcher {\n'
            '\t\t\tzone named_matcher_zone {\n'
            '\t\t\t\tkey {client_ip}\n'
            '\t\t\t\tevents 200\n'
            '\t\t\t\twindow 1m\n'
            '\t\t\t}\n'
            '\t\t}\n'
            '\t\trate_limit /webhooks/* {\n'
            '\t\t\tzone path_matcher_zone {\n'
            '\t\t\t\tkey {client_ip}\n'
            '\t\t\t\tevents 300\n'
            '\t\t\t\twindow 5m\n'
            '\t\t\t}\n'
            '\t\t}\n'
            '\t}\n'
            '}\n'
        )
        zones = odoo_sizing.parse_rate_zones(text)
        self.assertEqual(zones, (
            odoo_sizing.RateZone(name='plain_zone', events=100, window='1m'),
            odoo_sizing.RateZone(name='named_matcher_zone', events=200, window='1m'),
            odoo_sizing.RateZone(name='path_matcher_zone', events=300, window='5m'),
        ))

    def test_mounted_commercial_snippets_deduplicate_identical_zones_and_refuse_conflicts_or_missing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'stack').mkdir()
            (root / 'extra').mkdir()
            main_caddy = root / 'stack' / 'Caddyfile'
            main_caddy.write_text(
                'example.test {\n'
                '\trate_limit {\n'
                '\t\tzone shared_zone {\n'
                '\t\t\tevents 100\n'
                '\t\t\twindow 1m\n'
                '\t\t}\n'
                '\t}\n'
                '}\n',
                encoding='utf-8',
            )
            snippet = root / 'extra' / 'extra.snippet'
            snippet.write_text(
                'extra.test {\n'
                '\trate_limit {\n'
                '\t\tzone shared_zone {\n'
                '\t\t\tevents 100\n'
                '\t\t\twindow 1m\n'
                '\t\t}\n'
                '\t\tzone extra_zone {\n'
                '\t\t\tevents 50\n'
                '\t\t\twindow 1m\n'
                '\t\t}\n'
                '\t}\n'
                '}\n',
                encoding='utf-8',
            )
            compose = root / 'stack' / 'compose.yml'
            compose.write_text(
                'services:\n'
                '  proxy:\n'
                '    volumes:\n'
                '      - ./stack/Caddyfile:/etc/caddy/Caddyfile:ro\n'
                '      - type: bind\n'
                '        source: ./extra/extra.snippet\n'
                '        target: /etc/caddy/commercial/extra.caddy\n'
                '        read_only: true\n',
                encoding='utf-8',
            )
            zones = odoo_sizing.caddyfile_rate_zones(main_caddy, compose)
            self.assertEqual(zones, (
                odoo_sizing.RateZone(name='shared_zone', events=100, window='1m'),
                odoo_sizing.RateZone(name='extra_zone', events=50, window='1m'),
            ))
            # Conflicting events for the same zone name is an explicit error.
            snippet.write_text(
                'extra.test {\n'
                '\trate_limit {\n'
                '\t\tzone shared_zone {\n'
                '\t\t\tevents 200\n'
                '\t\t\twindow 1m\n'
                '\t\t}\n'
                '\t}\n'
                '}\n',
                encoding='utf-8',
            )
            with self.assertRaisesRegex(odoo_sizing.SizingError, "zone 'shared_zone' declared with conflicting"):
                odoo_sizing.caddyfile_rate_zones(main_caddy, compose)
            # A mounted snippet path that does not exist is an explicit error.
            snippet.unlink()
            with self.assertRaisesRegex(odoo_sizing.SizingError, 'mounted commercial Caddy snippet does not exist'):
                odoo_sizing.caddyfile_rate_zones(main_caddy, compose)

    def _proxy_snippets(self, volumes):
        """The snippets counted for a compose file whose ``proxy`` has these ``volumes`` lines."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / 'stack').mkdir()
            (root / 'extra.snippet').write_text('', encoding='utf-8')
            compose = root / 'stack' / 'compose.yml'
            compose.write_text('services:\n  proxy:\n' + volumes + '    restart: always\n', encoding='utf-8')
            return [path.name for path in odoo_sizing.compose_commercial_caddy_snippets(compose)]

    def test_a_mount_of_the_whole_commercial_directory_is_refused(self):
        for target in ('/etc/caddy/commercial', '/etc/caddy/commercial/'):
            for volume in (
                f'      - ./commercial:{target}\n',
                f'      - ./commercial:{target}:ro\n',
                f'      - "./commercial:{target}:ro"\n',
                f'      - snippets:{target}:ro  # every snippet\n',
                f'      - type: bind\n        source: ./commercial\n        target: {target}\n',
                f'      - type: bind\n        target: "{target}"  # every snippet\n        source: ./commercial\n',
                f'      - target: {target}\n        type: volume\n        source: snippets\n',
                f'      - {{ type: bind, source: ./commercial, target: {target} }}\n',
            ):
                with self.subTest(volume=volume), \
                        self.assertRaisesRegex(odoo_sizing.SizingError, 'rate_limit zones cannot be counted'):
                    self._proxy_snippets('    volumes:\n' + volume)

    def test_an_inline_volumes_list_on_the_proxy_is_refused(self):
        for value in ('[./extra.snippet:/etc/caddy/commercial/extra.caddy]', '["caddy_data:/data"]', '[]', '['):
            with self.subTest(value=value), \
                    self.assertRaisesRegex(odoo_sizing.SizingError, 'volumes inline .* cannot be counted'):
                self._proxy_snippets(f'    volumes: {value}\n')

    def test_other_volume_shapes_of_the_proxy_are_still_read(self):
        self.assertEqual(self._proxy_snippets(
            '    volumes:  # one per line\n'
            '      - caddy_data:/data\n'
            '      - ./extra.snippet:/etc/caddy/commercial/extra.caddy:ro\n'), ['extra.snippet'])
        # Another service's volumes do not carry the edge's rate zones.
        self.assertEqual(self._proxy_snippets(
            '    restart: always\n  web:\n    volumes: ["./x:/etc/caddy/commercial"]\n'), [])

    def test_adding_a_zone_raises_bytes_per_address_by_key_plus_event_cost(self):
        base_text = odoo_sizing.STACK_CADDYFILE.read_text(encoding='utf-8')
        base_bytes = odoo_sizing.proxy_bytes_per_address(odoo_sizing.parse_rate_zones(base_text))
        extra_events = 250
        added = base_text + (
            '\nexample.invalid {\n'
            '\troute {\n'
            '\t\trate_limit {\n'
            '\t\t\tzone liwan_extra {\n'
            '\t\t\t\tmatch {\n'
            '\t\t\t\t\tpath /extra/*\n'
            '\t\t\t\t}\n'
            '\t\t\t\tkey {client_ip}\n'
            f'\t\t\t\tevents {extra_events}\n'
            '\t\t\t\twindow 1m\n'
            '\t\t\t}\n'
            '\t\t}\n'
            '\t}\n'
            '}\n'
        )
        updated_bytes = odoo_sizing.proxy_bytes_per_address(odoo_sizing.parse_rate_zones(added))
        self.assertEqual(updated_bytes - base_bytes, 760 + 30 * extra_events)
        self.assertEqual(
            updated_bytes - base_bytes,
            odoo_sizing.PROXY_ZONE_KEY_BYTES + odoo_sizing.PROXY_ZONE_EVENT_BYTES * extra_events,
        )

    def test_formula_and_three_box_profiles(self):
        self.assertEqual(odoo_sizing.PROXY_ZONE_KEY_BYTES, 760)
        self.assertEqual(odoo_sizing.PROXY_ZONE_EVENT_BYTES, 30)
        self.assertEqual(odoo_sizing.PROXY_BASE_MIB, 16)
        self.assertEqual((odoo_sizing.PROXY_GOMEMLIMIT_SHARE.numerator, odoo_sizing.PROXY_GOMEMLIMIT_SHARE.denominator), (7, 8))
        self.assertEqual(odoo_sizing.PROXY_LIMIT_STEP_MIB, 64)
        self.assertEqual(odoo_sizing.compute_proxy_memory(750, 273780), (256, 224))
        self.assertEqual(odoo_sizing.compute_proxy_memory(1000, 273780), (320, 280))
        self.assertEqual(odoo_sizing.compute_proxy_memory(4000, 273780), (1216, 1064))

        cases = (
            ('e5_6ocpu_48g', 40, 4000, 1216, 1064),
            ('jeddah_a1', 40, 1000, 320, 280),
            ('staging_12g', 10, 750, 256, 224),
        )
        for name, tenants, budget, limit_mib, gomemlimit_mib in cases:
            with self.subTest(profile=name):
                sizing = odoo_sizing.plan_for_profile(name, tenants=tenants)
                self.assertEqual(sizing.assumptions.proxy_address_budget, budget)
                self.assertEqual(sizing.proxy_bytes_per_address, 273780)
                self.assertEqual(sizing.proxy_mib, limit_mib)
                self.assertEqual(sizing.proxy_gomemlimit_mib, gomemlimit_mib)
                self.assertTrue(all(item['holds'] for item in sizing.invariants))
                variables = odoo_sizing.compose_variables(sizing)
                self.assertEqual(variables[odoo_sizing.PROXY_MEM_LIMIT_KEY], f'{limit_mib}m')
                self.assertEqual(variables[odoo_sizing.PROXY_GOMEMLIMIT_KEY], f'{gomemlimit_mib}MiB')

    def test_caddyfile_parse_errors_and_invalid_proxy_inputs(self):
        bad_caddyfiles = (
            ('no rate_limit block', 'example.test {\n\trespond 200\n}\n', 'no rate_limit zone'),
            ('empty rate_limit block', 'rate_limit {\n}\n', 'no rate_limit zone'),
            ('zone without events', 'rate_limit {\n\tzone z {\n\t\twindow 1m\n\t}\n}\n', 'no events'),
            ('zone without window', 'rate_limit {\n\tzone z {\n\t\tevents 10\n\t}\n}\n', 'no window'),
            ('zone with zero events', 'rate_limit {\n\tzone z {\n\t\tevents 0\n\t\twindow 1m\n\t}\n}\n', 'invalid events'),
            ('zone with non-numeric events', 'rate_limit {\n\tzone z {\n\t\tevents ten\n\t\twindow 1m\n\t}\n}\n', 'invalid events'),
            ('zone with duplicate events', 'rate_limit {\n\tzone z {\n\t\tevents 10\n\t\tevents 20\n\t\twindow 1m\n\t}\n}\n', 'more than once'),
            ('unclosed zone', 'rate_limit {\n\tzone z {\n\t\tevents 10\n\t\twindow 1m\n}\n', 'unclosed'),
        )
        for label, text, pattern in bad_caddyfiles:
            with self.subTest(case=label), self.assertRaisesRegex(odoo_sizing.SizingError, pattern):
                odoo_sizing.parse_rate_zones(text)
        with self.assertRaisesRegex(odoo_sizing.SizingError, 'proxy address budget'):
            odoo_sizing.compute(BOX_A1_4_32, odoo_sizing.Assumptions(proxy_address_budget=0))
        with self.assertRaisesRegex(odoo_sizing.SizingError, 'rate_limit zone'):
            odoo_sizing.compute(BOX_A1_4_32, odoo_sizing.Assumptions(proxy_rate_zones=()))


class TestWebAdmission(unittest.TestCase):
    def test_one_function_derives_session_pool_and_session_check_concurrency(self):
        expected = {
            2: (4, 64, 1),
            3: (4, 64, 1),
            5: (4, 64, 2),
            6: (4, 64, 3),
            7: (5, 80, 3),
            8: (6, 96, 4),
            9: (7, 112, 4),
        }
        for workers, (active, queued, checks) in expected.items():
            with self.subTest(workers=workers):
                admission = odoo_sizing.compute_web_admission(workers)
                self.assertEqual((admission.session_active, admission.session_queued, admission.session_check_concurrency),
                                 (active, queued, checks))

    def test_the_three_profiles_produce_the_planned_session_pool_and_guard_limits(self):
        cases = (
            ('e5_6ocpu_48g', 40, 9, 7, 112, 4, 384, 1024),
            ('jeddah_a1', 40, 3, 4, 64, 1, 384, 1024),
            ('staging_12g', 10, 2, 4, 64, 1, 256, 512),
        )
        for name, tenants, workers, active, queued, checks, guard_mib, web_mib in cases:
            with self.subTest(profile=name):
                sizing = odoo_sizing.plan_for_profile(name, tenants=tenants)
                self.assertEqual(sizing.workers, workers)
                self.assertEqual(sizing.web_admission, odoo_sizing.WebAdmission(active, queued, checks))
                self.assertEqual(sizing.as_report()['web_admission'], {
                    'session_active': active, 'session_queued': queued, 'session_check_concurrency': checks,
                })
                variables = odoo_sizing.compose_variables(sizing)
                self.assertEqual(variables[odoo_sizing.WEB_SESSION_POOL_ACTIVE_KEY], str(active))
                self.assertEqual(variables[odoo_sizing.WEB_SESSION_POOL_QUEUED_KEY], str(queued))
                self.assertEqual(variables[odoo_sizing.WEB_SESSION_CHECK_CONCURRENCY_KEY], str(checks))
                self.assertEqual(variables['LIWAN_GUARD_MEM_LIMIT'], f'{guard_mib}m')
                self.assertEqual(variables['LIWAN_WEB_MEM_LIMIT'], f'{web_mib}m')
                # The other five pools and the upstream concurrency gate are not sized by the plan.
                self.assertNotIn('NUXT_ODOO_MAX_CONCURRENCY', variables)
                for pool in ('PUBLIC', 'BOOKING', 'INTEGRATION', 'HEAVY', 'PDF'):
                    self.assertNotIn(f'NUXT_ODOO_POOL_{pool}_ACTIVE', variables)
                    self.assertNotIn(f'NUXT_ODOO_POOL_{pool}_QUEUED', variables)

    def test_guard_buffers_invariant_refuses_an_undersized_guard_container(self):
        # At 7 credits (e5_6ocpu_48g, 9 workers): 2 * 7 * 16 = 224 MiB buffers + 128 MiB runtime = 352 MiB.
        # The old 256 MiB limit fails; 352 MiB and the planned 384 MiB pass.
        e5 = odoo_sizing.BOX_PROFILES['e5_6ocpu_48g']
        for too_small in (256, 351):
            with self.subTest(guard_mib=too_small), self.assertRaisesRegex(odoo_sizing.SizingError, 'guard_buffers_fit'):
                odoo_sizing.compute(e5.box, replace(e5.assumptions, guard_mib=too_small))
        self.assertEqual(odoo_sizing.compute(e5.box, replace(e5.assumptions, guard_mib=352)).web_admission.session_active, 7)

        # At 4 credits (staging_12g, 2 workers): 2 * 4 * 16 = 128 MiB buffers + 128 MiB runtime = 256 MiB.
        staging = odoo_sizing.BOX_PROFILES['staging_12g']
        with self.assertRaisesRegex(odoo_sizing.SizingError, 'guard_buffers_fit'):
            odoo_sizing.compute(staging.box, replace(staging.assumptions, tenants=10, guard_mib=255))
        self.assertEqual(odoo_sizing.compute(staging.box, replace(staging.assumptions, tenants=10)).assumptions.guard_mib, 256)

    def test_web_buffers_invariant_refuses_an_undersized_web_container(self):
        # All six pools share the web process: session active credits plus the 9 default active credits of the
        # other five pools (2+2+2+2+1), each holding up to 16 MiB request + 32 MiB response (48 MiB) + 256 MiB runtime.
        # e5_6ocpu_48g (7 session + 9 other = 16 credits): 16 * 48 + 256 = 1024 MiB, exactly the 1024 MiB limit.
        e5 = odoo_sizing.BOX_PROFILES['e5_6ocpu_48g']
        for too_small in (512, 1023):
            with self.subTest(profile='e5_6ocpu_48g', web_rss_mib=too_small), \
                    self.assertRaisesRegex(odoo_sizing.SizingError, 'web_buffers_fit'):
                odoo_sizing.compute(e5.box, replace(e5.assumptions, web_rss_mib=too_small))
        e5_plan = odoo_sizing.plan_for_profile('e5_6ocpu_48g')
        e5_inv = next(item for item in e5_plan.invariants if item['name'] == 'web_buffers_fit')
        self.assertTrue(e5_inv['holds'])
        self.assertIn('1024 MiB of 1024 MiB web limit, over-commit 0 MiB, customer facing True', e5_inv['detail'])

        # jeddah_a1 (4 session + 9 other = 13 credits): 13 * 48 + 256 = 880 MiB <= 1024 MiB.
        jeddah = odoo_sizing.BOX_PROFILES['jeddah_a1']
        for too_small in (512, 879):
            with self.subTest(profile='jeddah_a1', web_rss_mib=too_small), \
                    self.assertRaisesRegex(odoo_sizing.SizingError, 'web_buffers_fit'):
                odoo_sizing.compute(jeddah.box, replace(jeddah.assumptions, web_rss_mib=too_small))
        self.assertEqual(odoo_sizing.compute(jeddah.box, replace(jeddah.assumptions, web_rss_mib=880))
                         .web_admission.session_active, 4)
        jeddah_inv = next(item for item in odoo_sizing.plan_for_profile('jeddah_a1').invariants
                          if item['name'] == 'web_buffers_fit')
        self.assertTrue(jeddah_inv['holds'])
        self.assertIn('880 MiB of 1024 MiB web limit, over-commit 0 MiB, customer facing True', jeddah_inv['detail'])

        # staging_12g (4 session + 9 other = 13 credits -> 880 MiB > 512 MiB web limit): allowed because it is
        # not customer-facing (`customer_facing=False`), with a truthful detail naming the over-commit.
        staging_plan = odoo_sizing.plan_for_profile('staging_12g', tenants=10)
        staging_inv = next(item for item in staging_plan.invariants if item['name'] == 'web_buffers_fit')
        self.assertTrue(staging_inv['holds'])
        self.assertIn('880 MiB of 512 MiB web limit, over-commit 368 MiB, customer facing False', staging_inv['detail'])

    def test_web_admission_mirrors_the_web_and_guard_sources(self):
        # `deploy/` imports no web/guard code, so these mirrored defaults and byte bounds are checked directly
        # against the source files and fail whenever either side drifts.
        admission_text = BUFFER_ADMISSION_JS.read_text(encoding='utf-8')
        pools_block = re.search(r'const DEFAULT_POOL_LIMITS = \{(.*?)\n\}', admission_text, re.S).group(1)
        parsed_pools = {
            match.group(1): (int(match.group(2)), int(match.group(3)))
            for match in re.finditer(r'^\s+(\w+):\s*\{\s*active:\s*(\d+),\s*queued:\s*(\d+)\s*\},?$', pools_block, re.M)
        }
        self.assertEqual(len(parsed_pools), len([line for line in pools_block.splitlines() if line.strip()]))
        self.assertEqual(odoo_sizing.WEB_DEFAULT_POOL_LIMITS, parsed_pools)

        active_bounds = re.search(r'^const ACTIVE_BOUNDS = \{\s*min:\s*(\d+),\s*max:\s*(\d+)\s*\}$', admission_text, re.M)
        queued_bounds = re.search(r'^const QUEUED_BOUNDS = \{\s*min:\s*(\d+),\s*max:\s*(\d+)\s*\}$', admission_text, re.M)
        active_min, active_max = int(active_bounds.group(1)), int(active_bounds.group(2))
        queued_min, queued_max = int(queued_bounds.group(1)), int(queued_bounds.group(2))

        transport_text = TENANT_TRANSPORT_TS.read_text(encoding='utf-8')
        self.assertEqual(odoo_sizing.WEB_MAX_REQUEST_MIB,
                         int(re.search(r'^const MAX_REQUEST = (\d+) \* 1024 \* 1024$', transport_text, re.M).group(1)))
        self.assertEqual(odoo_sizing.WEB_MAX_RESPONSE_MIB,
                         int(re.search(r'^const MAX_RESPONSE = (\d+) \* 1024 \* 1024$', transport_text, re.M).group(1)))

        guard_text = GUARD_JS.read_text(encoding='utf-8')
        session_queues = re.findall(r"^const (\w+) = createBodyAdmission\('session'\)$", guard_text, re.M)
        # Two full-body queues (`acquireExternalBody`, `acquireInternalBody`) plus the 8 KiB demo queue (`acquireDemoBody`).
        self.assertEqual(set(session_queues), {'acquireExternalBody', 'acquireInternalBody', 'acquireDemoBody'})
        self.assertEqual(odoo_sizing.GUARD_FULL_BODY_QUEUES, len(session_queues) - 1)
        self.assertEqual(int(re.search(r'^const DEMO_BODY_LIMIT = (\d+)$', guard_text, re.M).group(1)), 8192)
        self.assertEqual(odoo_sizing.GUARD_MAX_REQUEST_MIB,
                         int(re.search(r'readBodyBytes\(req, res, publicBodyLimit \?\? (\d+) \* 1024 \* 1024\)',
                                       guard_text).group(1)))

        session_text = SESSION_ADMISSION_TS.read_text(encoding='utf-8')
        checks_match = re.search(
            r"name:\s*'NUXT_SESSION_CHECK_CONCURRENCY',\s*fallback:\s*(\d+),\s*min:\s*(\d+),\s*max:\s*(\d+)",
            session_text,
        )
        checks_min, checks_max = int(checks_match.group(2)), int(checks_match.group(3))
        for name in odoo_sizing.BOX_PROFILES:
            tenants = 10 if name == 'staging_12g' else odoo_sizing.DEFAULT_TENANT_CAPACITY
            admission = odoo_sizing.plan_for_profile(name, tenants=tenants).web_admission
            with self.subTest(profile=name):
                self.assertTrue(active_min <= admission.session_active <= active_max)
                self.assertTrue(queued_min <= admission.session_queued <= queued_max)
                self.assertTrue(checks_min <= admission.session_check_concurrency <= checks_max)


class TestBoxProfiles(unittest.TestCase):
    def test_default_profile_matches_jeddah_a1_when_unset_or_blank(self):
        baseline = odoo_sizing.compute(odoo_sizing.BOX_JEDDAH_A1, odoo_sizing.Assumptions())
        for raw in (None, '', '   ', 'jeddah_a1'):
            with self.subTest(profile=raw):
                self.assertEqual(odoo_sizing.plan_for_profile(raw), baseline)

    def test_e5_6ocpu_48g_is_the_customer_facing_x86_box_of_production_and_staging(self):
        profile = odoo_sizing.BOX_PROFILES['e5_6ocpu_48g']
        self.assertEqual((profile.box.ocpu, profile.box.memory_gib), (6, 48))
        self.assertTrue(profile.assumptions.customer_facing)
        self.assertEqual(profile.assumptions.swap_gib, 0)
        sizing = odoo_sizing.plan_for_profile('e5_6ocpu_48g')
        self.assertEqual(sizing.overcommit_mib, 0)
        self.assertGreaterEqual(sizing.memory_free_mib, odoo_sizing.MEMORY_RESERVE_MIB)
        # The connection gate decides the worker count, not the core count: whether an x86 OCPU counts as one core or as
        # its two vCPUs, the CPU formula allows more than nine workers, so the plan is the same.
        self.assertEqual((sizing.workers, sizing.tenants_served), (sizing.max_workers_ceiling, odoo_sizing.DEFAULT_TENANT_CAPACITY))
        self.assertEqual(sizing.caps_applied, ('workers_gate_cap',))
        self.assertGreater(odoo_sizing.WORKERS_PER_CPU_FORMULA * profile.box.ocpu + odoo_sizing.WORKERS_FORMULA_OFFSET,
                           sizing.workers)

    def test_every_optional_service_fits_the_e5_box_together(self):
        sizing = odoo_sizing.plan_for_profile('e5_6ocpu_48g', sizing_services='tiktok,tenant-storage,restore')
        self.assertEqual((sizing.workers, sizing.tenants_served, sizing.overcommit_mib), (9, 40, 0))
        self.assertGreaterEqual(sizing.memory_free_mib, odoo_sizing.MEMORY_RESERVE_MIB)

    def test_staging_12g_is_over_committed_by_design_within_its_swap(self):
        validator = _validator()
        profile = odoo_sizing.BOX_PROFILES['staging_12g']
        self.assertFalse(profile.assumptions.customer_facing)
        self.assertEqual((profile.assumptions.swap_gib, profile.assumptions.fixed_workers, profile.assumptions.max_cron_threads),
                         (4, 2, 1))
        for tenants in (1, 10):
            with self.subTest(tenants=tenants):
                sizing = odoo_sizing.plan_for_profile('staging_12g', tenants=tenants)
                self.assertEqual(sizing.box, odoo_sizing.BOX_STAGING_12G)
                self.assertEqual((sizing.box.ocpu, sizing.box.memory_gib), (2, 12))
                self.assertTrue(all(item['holds'] for item in sizing.invariants))
                self.assertEqual(sizing.workers, 2)
                self.assertEqual(sizing.tenants_served, tenants)
                # Over-committed, but within the swap, and the databases, the OS and the reserve fit in RAM alone.
                memory = sizing.box.memory_gib * 1024
                self.assertGreater(sizing.memory_total_mib, memory - odoo_sizing.MEMORY_RESERVE_MIB)
                self.assertEqual(sizing.overcommit_mib, sizing.memory_total_mib - (memory - odoo_sizing.MEMORY_RESERVE_MIB))
                self.assertLessEqual(sizing.overcommit_mib, sizing.assumptions.swap_gib * 1024)
                databases = sizing.assumptions.postgres_shared_buffers_mib \
                    + sizing.postgres_max_connections * sizing.assumptions.postgres_per_connection_mib \
                    + dict(sizing.assumptions.fixed_containers)['control-db (compose limit)']
                self.assertLessEqual(databases + sizing.assumptions.os_headroom_mib + odoo_sizing.MEMORY_RESERVE_MIB, memory)
                self.assertEqual(sizing.postgres_shared_buffers, '1GB')
                # Staging leaves the one-off slot and the restore slot out of the plan: both are over-commit there.
                self.assertFalse([item for item in sizing.memory_plan if 'one-off run slot' in str(item['item'])
                                  or 'restore' in str(item['item'])])
                variables = odoo_sizing.compose_variables(sizing)
                self.assertEqual(variables['LIWAN_ODOO_MEM_LIMIT'], '4096m')
                self.assertEqual(variables['LIWAN_ODOO_MEM_RESERVATION'], '2560m')
                self.assertEqual(variables['LIWAN_DB_MEM_LIMIT'], '5120m')
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / 'staging.conf'
                    path.write_text(
                        '[options]\n'
                        'db_host = synthetic-db\n'
                        'db_user = synthetic_user\n'
                        'db_password = SYNTHETIC_PASSWORD_MUST_NOT_APPEAR\n'
                        'admin_passwd = SYNTHETIC_ADMIN_MUST_NOT_APPEAR\n'
                        'dbfilter = ^%h$\n'
                        'list_db = False\n'
                        'proxy_mode = False\n'
                        'data_dir = /var/lib/odoo\n'
                        'server_wide_modules = base,web,liwan_shared_dbselect\n'
                        f'{sizing.odoo_fragment()}',
                        encoding='utf-8',
                    )
                    path.chmod(0o400)
                    validator.validate_config(path)

    def test_staging_serves_only_its_declared_ten_tenants(self):
        sizing = odoo_sizing.plan_for_profile('staging_12g', tenants=odoo_sizing.DEFAULT_TENANT_CAPACITY)
        self.assertEqual(sizing.tenants_served, 10)
        self.assertIn('tenants_memory_cap', sizing.caps_applied)

    def test_only_a_non_customer_facing_box_may_over_commit(self):
        profile = odoo_sizing.BOX_PROFILES['staging_12g']
        customer_facing = replace(profile.assumptions, customer_facing=True)
        with self.assertRaises(odoo_sizing.SizingError):
            odoo_sizing.compute(profile.box, customer_facing)
        # A non-customer-facing box without the swap to cover the difference is refused too.
        with self.assertRaises(odoo_sizing.SizingError):
            odoo_sizing.compute(profile.box, replace(profile.assumptions, swap_gib=1))

    def test_no_customer_facing_profile_over_commits(self):
        for name, profile in odoo_sizing.BOX_PROFILES.items():
            with self.subTest(profile=name):
                sizing = odoo_sizing.compute(profile.box, profile.assumptions)
                if profile.assumptions.customer_facing:
                    self.assertEqual(sizing.overcommit_mib, 0)
                    self.assertGreaterEqual(profile.box.memory_gib * 1024 - sizing.memory_total_mib,
                                            odoo_sizing.MEMORY_RESERVE_MIB)

    def test_unknown_profile_is_refused_without_echoing_the_input(self):
        secret = 'hunter2-bogus-profile'
        with self.assertRaises(odoo_sizing.SizingError) as raised:
            odoo_sizing.plan_for_profile(secret)
        self.assertIn(odoo_sizing.BOX_PROFILE_KEY, str(raised.exception))
        self.assertNotIn(secret, str(raised.exception))

    def test_cli_supports_named_profile_and_rejects_conflicting_flags(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = odoo_sizing.main(['--profile', 'staging_12g', '--render', 'json'])
        self.assertEqual(code, 0)
        report = json.loads(output.getvalue())
        self.assertEqual(report['box']['memory_gib'], 12)
        self.assertEqual(report['postgres']['shared_buffers'], '1GB')

        error = io.StringIO()
        with contextlib.redirect_stderr(error):
            self.assertEqual(odoo_sizing.main(['--profile', 'staging_12g', '--memory-gib', '24']), 1)
        self.assertIn('--profile cannot be combined', error.getvalue())


if __name__ == '__main__':
    unittest.main()
