# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Free consumer mail providers: an intake that wants a business email refuses their addresses.

The list is ``data/free_mail_domains.txt``. Matching is on the registrable domain (the public suffix plus one label),
case-insensitively, so a subdomain of a listed provider (``mail.gmail.com``) is refused too and a look-alike is not.
There is no public-suffix library in the repository: the suffix comes from a small general rule. When the last label is a
two-letter country code and the label before it is a generic second-level label (``com.sa``, ``co.uk``), the suffix is those
two labels, otherwise the last one. An address that sits on a suffix itself or under a shared-hosting suffix cannot identify
a company and is not a business address either.
"""
from pathlib import Path

LIST_FILE = Path(__file__).resolve().parent.parent / 'data' / 'free_mail_domains.txt'
GENERIC_SECOND_LEVEL_LABELS = frozenset({
    'com', 'co', 'net', 'org', 'gov', 'edu', 'ac', 'mil', 'sch', 'med', 'pub', 'ltd', 'plc', 'me', 'info', 'biz', 'name',
    'nom', 'or', 'ne', 'go', 'gob', 'gouv', 'k12',
})
# Providers that hand every customer a subdomain: mail on them cannot identify a company.
SHARED_HOSTING_SUFFIXES = (
    'github.io', 'gitlab.io', 'web.app', 'firebaseapp.com', 'pages.dev', 'workers.dev', 'vercel.app', 'netlify.app',
    'herokuapp.com', 'blogspot.com', 'wordpress.com',
)


def _free_mail_domains():
    lines = (line.strip().lower() for line in LIST_FILE.read_text(encoding='utf-8').splitlines())
    return frozenset(line for line in lines if line and not line.startswith('#'))


FREE_MAIL_DOMAINS = _free_mail_domains()


def company_domain(email):
    """The registrable domain of an address, or None when it cannot identify a company."""
    host = email[email.rfind('@') + 1:].strip().rstrip('.').lower()
    try:
        host = host.encode('idna').decode('ascii')
    except UnicodeError:
        return None
    if not host or any(host == suffix or host.endswith(f'.{suffix}') for suffix in SHARED_HOSTING_SUFFIXES):
        return None
    labels = host.split('.')
    last = labels[-1]
    long_suffix = len(labels) >= 2 and len(last) == 2 and last.isascii() and last.isalpha() and labels[-2] in GENERIC_SECOND_LEVEL_LABELS
    suffix_length = 2 if long_suffix else 1
    return '.'.join(labels[-(suffix_length + 1):]) if len(labels) > suffix_length else None


def is_business_email(email):
    """Whether ``email`` names a company: its registrable domain exists and is not a free consumer provider."""
    domain = company_domain(email)
    return domain is not None and domain not in FREE_MAIL_DOMAINS
