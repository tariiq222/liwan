# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Invite the customer's first administrator of a non-SaaS workspace, by email. Usage, after seed_branding.py:
    FIRST_ADMIN_NAME=… FIRST_ADMIN_EMAIL=… odoo shell -c /etc/odoo/odoo.conf -d <db> --no-http < /seed/seed_first_admin.py

The rules are in liwan_platform/models/first_administrator.py. The invitation link is only ever in the email.
"""
import os
import sys
import time

from odoo.exceptions import UserError

# The mail leaves on a daemon thread after the commit and stock's SMTP timeout is 60 s, so the shell waits for the result.
DELIVERY_SECONDS = 120
MESSAGES = {
    'invited': 'first administrator: invitation sent',
    'administered': 'first administrator: a customer account already administers this workspace or is invited to; nobody was invited',
    'commercial': 'first administrator: not a non-SaaS workspace; nothing to do',
}

step = env['liwan.first.administrator']  # noqa: F821
try:
    outcome, user = step._liwan_invite(os.environ)
    env.cr.commit()  # noqa: F821
except UserError as error:
    sys.exit(f'first administrator: nobody was invited: {error}')

if outcome == 'invited':
    deadline = time.monotonic() + DELIVERY_SECONDS
    while (delivery := step._liwan_delivery(user)) == 'pending' and time.monotonic() < deadline:
        time.sleep(1)
        env.cr.rollback()  # noqa: F821
    if delivery != 'sent':
        step._liwan_withdraw(user)
        env.cr.commit()  # noqa: F821
        sys.exit('first administrator: the invitation email was not delivered and the invitation was withdrawn; '
                 'fix the outgoing mail server and run this step again')
print(MESSAGES[outcome])  # noqa: T201
