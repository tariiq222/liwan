# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Seed and check the payment and integration secret stores across a CI release upgrade."""
import hashlib
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

from odoo.exceptions import UserError

from odoo.addons.liwan_core.models import secret_box
from odoo.addons.liwan_integrations_sa.models.constants import (
    SECRET_PURPOSE as INTEGRATION_PURPOSE,
)
from odoo.addons.liwan_payments.models.payment_provider import ENCRYPTED_KEY_FIELDS
from odoo.addons.liwan_payments.models.payment_provider import (
    SECRET_PURPOSE as PAYMENT_PURPOSE,
)

CONNECTIONS = (
    ('817480000000001', 'connected', 'secret-upgrade-ci-main'),
    ('817480000000002', 'disabled', 'secret-upgrade-ci-branch'),
)
PAYMOB_VALUES = {
    'paymob_secret_key': 'secret-upgrade-ci-paymob',
    'paymob_hmac_key': 'secret-upgrade-ci-hmac',
    'paymob_api_key': 'secret-upgrade-ci-api',
}


def connections(env):
    model = env['liwan.integration.connection']
    return [model.search([('provider', '=', 'meta'), ('external_id', '=', external_id)]).ensure_one()
            for external_id, _, _ in CONNECTIONS]


def paymob(env):
    return env['payment.provider'].search([
        ('company_id', '=', env.ref('base.main_company').id), ('code', '=', 'paymob'),
    ]).ensure_one()


def connection_secret(connection):
    return connection.secret_ids.filtered(lambda row: row.name == 'access_token').ensure_one()


def stored_values(env):
    """Read the stored ciphertext fields, not the computed key views."""
    env.invalidate_all()
    rows = connections(env)
    assert len(set(rows[0].company_id.ids + rows[1].company_id.ids)) == 2, 'expected secrets in two companies'
    values = {}
    for connection, (external_id, state, expected) in zip(rows, CONNECTIONS, strict=True):
        assert connection.state == state, 'connection state changed'
        secret = connection_secret(connection)
        values[external_id] = (INTEGRATION_PURPOSE, secret.value_enc, expected)
    provider = paymob(env)
    assert provider.state == 'enabled', 'Paymob provider must stay enabled'
    for field, expected in PAYMOB_VALUES.items():
        values[field] = (PAYMENT_PURPOSE, provider[ENCRYPTED_KEY_FIELDS[field]], expected)
    # Test only: the ORM exposes the plaintext views, not the unused physical stock columns.
    env.cr.execute('''
        SELECT paymob_secret_key IS NULL AND paymob_hmac_key IS NULL AND paymob_api_key IS NULL
        FROM payment_provider WHERE id = %s
    ''', [provider.id])
    assert env.cr.fetchone() == (True,), 'a stock Paymob plaintext column is not empty'
    return values


def digest(body):
    return hashlib.sha256(body.encode()).hexdigest()


def seed(env, fixture):
    main = env.ref('base.main_company')
    branch = env['res.company'].create({'name': 'Secret upgrade CI branch', 'parent_id': main.id})
    for company, (external_id, state, value) in zip((main, branch), CONNECTIONS, strict=True):
        connection = env['liwan.integration.connection'].create({
            'company_id': company.id, 'provider': 'meta', 'external_id': external_id, 'state': state,
        })
        connection._liwan_store_secrets({'access_token': value})
    env.ref('base.SAR').active = True
    paymob(env).write({
        **PAYMOB_VALUES,
        'paymob_public_key': 'public-upgrade-ci-paymob',
        'paymob_account_country_id': env.ref('base.sa').id,
        'state': 'enabled',
    })

    digests = {}
    # When a newer release tag already includes the ring, it writes k1 values natively.
    labelled_baseline = hasattr(secret_box, 'KEYS_ENV')
    for name, (purpose, token, expected) in stored_values(env).items():
        if labelled_baseline:
            assert token.startswith('k1.'), 'ring-aware baseline did not write k1'
        else:
            assert '.' not in token, 'old baseline did not write bare Fernet'
        assert token != expected and secret_box.decrypt(env, purpose, token) == expected, 'invalid baseline ciphertext'
        digests[name] = digest(token.removeprefix('k1.'))
    fixture.write_text(json.dumps(digests), encoding='utf-8')
    env.cr.commit()
    marker = 'SECRET_UPGRADE_BASELINE_OK' if labelled_baseline else 'SECRET_UPGRADE_BARE_FERNET_OK'
    sys.stdout.write(f'{marker}\n')


def refuse(env, purpose, token):
    try:
        secret_box.decrypt(env, purpose, token)
    except UserError:
        return
    message = 'opening a token with an unknown or absent key id did not fail'
    raise AssertionError(message)


def check_sealed_declarations(env):
    expected = {
        ('liwan.integration.endpoint', 'secret_current_enc'),
        ('liwan.integration.endpoint', 'secret_previous_enc'),
        ('liwan.integration.secret', 'value_enc'),
        ('liwan.payments.statement', 'token_enc'),
        ('payment.provider', 'liwan_paymob_secret_key_enc'),
        ('payment.provider', 'liwan_paymob_hmac_key_enc'),
        ('payment.provider', 'liwan_paymob_api_key_enc'),
        ('payment.provider', 'liwan_moyasar_secret_key_enc'),
        ('payment.provider', 'liwan_moyasar_webhook_secret_enc'),
    }
    declared = {
        (name, field)
        for name in env
        for field in getattr(env[name], '_liwan_sealed_fields', ())
    }
    assert declared == expected, f'sealed registry mismatch: missing={sorted(expected - declared)} extra={sorted(declared - expected)}'


def check(env, fixture):
    check_sealed_declarations(env)
    digests = json.loads(fixture.read_text(encoding='utf-8'))
    values = stored_values(env)
    assert values.keys() == digests.keys(), 'stored fixture inventory changed'
    assert os.environ[secret_box.KEY_ID_ENV] == 'k2', 'upgrade must use k2 as current'
    for name, (purpose, token, expected) in values.items():
        assert token.startswith('k1.') and token != expected, 'expected labelled ciphertext in storage'
        body = token.removeprefix('k1.')
        assert digest(body) == digests[name], 'migration changed the Fernet body'
        assert secret_box.decrypt(env, purpose, token) == expected, 'k1 failed to open with k2 current'
        refuse(env, purpose, f'unknown.{body}')

    check_application_reads(env)

    current_only, = [entry for entry in os.environ[secret_box.KEYS_ENV].split(',') if entry.startswith('k2:')]
    with patch.dict(os.environ, {secret_box.KEYS_ENV: current_only}):
        for purpose, token, _ in values.values():
            refuse(env, purpose, token)
    assert stored_values(env) == values, 'a refused read rewrote stored values'
    sys.stdout.write('SECRET_UPGRADE_FIXTURE_OK\n')


def check_application_reads(env):
    for connection, (_, _, expected) in zip(connections(env), CONNECTIONS, strict=True):
        assert connection._liwan_secret('access_token') == expected, 'connection reader did not open the stored secret'
    provider = paymob(env)
    assert {field: provider[field] for field in PAYMOB_VALUES} == PAYMOB_VALUES, 'Paymob reader did not open all keys'


def token_digests(values):
    return {name: digest(value) for name, (_, value, _) in values.items()}


def check_resealed(env):
    values = stored_values(env)
    assert all(token.startswith('k2.') for _, token, _ in values.values()), 'a stored value did not move to k2'
    for purpose, token, expected in values.values():
        assert secret_box.decrypt(env, purpose, token) == expected, 're-sealed value did not open to the original value'
    check_application_reads(env)
    return token_digests(values)


def record_reseal(env, fixture):
    fixture.write_text(json.dumps(check_resealed(env)), encoding='utf-8')
    sys.stdout.write('SECRET_RESEAL_OK\n')


def verify_rerun(env, fixture):
    assert check_resealed(env) == json.loads(fixture.read_text(encoding='utf-8')), 're-seal rerun changed stored values'
    sys.stdout.write('SECRET_RESEAL_RERUN_OK\n')


def seed_rollback(env, fixture):
    first, last = [connection_secret(row) for row in connections(env)]
    assert first.id < last.id, 'the readable row must be scanned before the unreadable row'
    # The command flushes the k1 row first. The next row names an absent key and prevents the commit.
    with patch.dict(os.environ, {secret_box.KEY_ID_ENV: 'k1'}):
        first.write({'value_enc': secret_box.encrypt(env, INTEGRATION_PURPOSE, CONNECTIONS[0][2])})
    last.write({'value_enc': 'absent.' + last.value_enc.partition('.')[2]})
    fixture.write_text(json.dumps(token_digests(stored_values(env))), encoding='utf-8')
    env.cr.commit()
    sys.stdout.write('SECRET_RESEAL_ROLLBACK_SEED_OK\n')


def verify_rollback(env, fixture):
    values = stored_values(env)
    assert token_digests(values) == json.loads(fixture.read_text(encoding='utf-8')), 'failed re-seal persisted a write'
    first, last = [connection_secret(row) for row in connections(env)]
    assert first.value_enc.startswith('k1.') and last.value_enc.startswith('absent.'), 'rollback fixture labels changed'
    # Restore the disposable fixture without writing ciphertext into an evidence file.
    first.write({'value_enc': secret_box.encrypt(env, INTEGRATION_PURPOSE, CONNECTIONS[0][2])})
    last.write({'value_enc': 'k2.' + last.value_enc.partition('.')[2]})
    env.cr.commit()
    sys.stdout.write('SECRET_RESEAL_ROLLBACK_OK\n')


def verify_retired(env, _fixture):
    current, masters = secret_box._keyring(env)
    assert current == 'k2' and set(masters) == {'k2'}, 'retirement proof requires k2 alone'
    check_resealed(env)
    sys.stdout.write('SECRET_RESEAL_RETIRED_OK\n')


env = globals()['env']  # Odoo shell injects the operator environment.
if not env.su or env.cr.dbname != 'liwan_ci_upgrade_scratch':
    message = 'Secret upgrade fixtures require the isolated CI upgrade database'
    raise RuntimeError(message)
fixture = Path(os.environ['LIWAN_UPGRADE_BOX_FIXTURE'])
{
    'seed': seed,
    'check': check,
    'record-reseal': record_reseal,
    'verify-rerun': verify_rerun,
    'seed-rollback': seed_rollback,
    'verify-rollback': verify_rollback,
    'verify-retired': verify_retired,
}[os.environ['LIWAN_UPGRADE_BOX_STAGE']](env, fixture)
