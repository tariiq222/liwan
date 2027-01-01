# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Owner alerts for the eighteen operational events, by email and Telegram, nothing else.

One fact lives here: which eighteen things are worth telling the owner about, what the
owner is told about each, and over which two channels the message travels. The
events are fixed, so no module can send an arbitrary text through this file: it
names one of :class:`AlertEvent` or it does not send. The channels are fixed for
the same reason (owner decision: email and Telegram, never WhatsApp).

The certificate, disk (with ``--path``), inode, connection, queue, cron, checkout and SMS budget checks measure their own value
(standard library, plus ``psql`` for the five database checks, connected through the
usual ``PG*`` variables). A check that cannot measure sends ``check_failed`` and exits
non-zero: it is never read as a pass.

Three rules shape the code, each with a test that fails when the rule is removed:

* Nothing is silent. A channel that cannot deliver raises, the fan-out keeps the
  other channel working, and the returned report names every failed channel. A
  channel the operator did not configure is disabled with a recorded reason, while
  a half-configured channel is refused before anything is sent.
* No secret leaves its environment variable. Tokens and passwords are read from
  the environment, are excluded from ``repr``, are scrubbed from a transport error
  before it is reported, and a message that would render one is withheld from every
  channel and reported as an undelivered alert — loud, never a quiet drop.
* A threshold is an argument with a named default, never a literal inside a
  comparison: RPO one hour (owner decision 2026-11-06), a disk threshold the
  operator sets, and the certificate, inode, connection, stuck-work and unresolved-checkout limits.

``deploy/ci/main-alert.sh`` is this repository's earlier alert and keeps its own
CI job; this module is the operations channel of
``docs/operations/saas-commercial-runbook.md`` §5.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import smtplib
import socket
import ssl
import subprocess
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.message import EmailMessage
from enum import Enum
from typing import TYPE_CHECKING, NoReturn, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

# Owner decision 2026-11-06: a backup older than one hour is a stale backup.
DEFAULT_BACKUP_RPO_SECONDS = 3600
# Operator-set value until a capacity measurement replaces it; the runbook says so.
DEFAULT_DISK_USAGE_PERCENT = 85
# A certificate with less than this left is alerted while there is still time to renew it.
DEFAULT_TLS_MIN_DAYS = 14
DEFAULT_TLS_PORT = 443
DEFAULT_INODE_USAGE_PERCENT = 80
DEFAULT_DB_CONNECTIONS_PERCENT = 80
# The knowledge queue drains every 30 seconds and the export cron runs every 2 minutes, so an hour is stuck, not busy.
DEFAULT_STUCK_SECONDS = 3600
# The Paymob reconciliation starts warning about a checkout a day after it was created, so a day is unresolved, not slow.
DEFAULT_CHECKOUT_UNRESOLVED_SECONDS = 86400
# Nothing closes an abandoned checkout by itself, so the count has an upper age: it is announced for its first week and then drops out.
DEFAULT_CHECKOUT_WINDOW_SECONDS = 7 * 86400
DEFAULT_PSQL = 'psql'
MAINTENANCE_DATABASE = 'postgres'
PROBE_TIMEOUT_SECONDS = 30
SECONDS_PER_DAY = 86400
# The runtime roles own the probed tables, so their code must not run in the probe: names resolve in pg_catalog only, a view or a
# row policy in place of a table is refused, and nothing is written. An expression in an index or in extended statistics still
# runs while the query is planned, and no option stops it, so the monitor role must hold nothing worth reading.
PROBE_SESSION_OPTIONS = (
    '-c search_path=pg_catalog,pg_temp -c row_security=off'
    ' -c restrict_nonsystem_relation_kind=view,foreign-table -c default_transaction_read_only=on'
)
# Every role may read these two columns of another role's session; backend_type needs a privilege the monitor does not hold.
# Background processes lack one of the two. Parallel workers have both and are counted, so the alert can only come slightly early.
SQL_CONNECTIONS = (
    "SELECT count(*), current_setting('max_connections')::int"
    " - current_setting('superuser_reserved_connections')::int"
    ' FROM pg_stat_activity WHERE datid IS NOT NULL AND usesysid IS NOT NULL'
)
# A database without the AI service has no knowledge queue; that is the one absence that is not a failure.
SQL_HAS_KNOWLEDGE_QUEUE = "SELECT (to_regclass('liwan_ai.ai_knowledge_queue') IS NOT NULL)::int"
SQL_STUCK_KNOWLEDGE = (
    'SELECT count(*) FROM ONLY liwan_ai.ai_knowledge_queue'
    ' WHERE created_at < now() - make_interval(secs => {seconds})'
)
# Odoo stores naive UTC. An export writes its row at every step, so an old write_date means no progress.
SQL_STUCK_EXPORTS = (
    "SELECT count(*) FROM ONLY public.liwan_tenant_export WHERE state IN ('requested', 'running')"
    " AND write_date < (now() AT TIME ZONE 'utc') - make_interval(secs => {seconds})"
)
# Overdue is a cron nobody ran; a first failure this old is a cron that keeps failing and being rescheduled.
SQL_STUCK_CRONS = (
    'SELECT count(*) FROM ONLY public.ir_cron WHERE active AND LEAST(nextcall, first_failure_date)'
    " < (now() AT TIME ZONE 'utc') - make_interval(secs => {seconds})"
)
# A tenant database without the stock payment module has no checkouts; that is the other absence that is not a failure.
SQL_HAS_PAYMENT_TRANSACTIONS = "SELECT (to_regclass('public.payment_transaction') IS NOT NULL)::int"
# The gateway checkouts (Paymob and Moyasar) the reconciliation cron still asks about (liwan_payments), old enough to be unresolved.
SQL_UNRESOLVED_CHECKOUTS = (
    'SELECT count(*) FROM ONLY public.payment_transaction AS tx'
    ' JOIN ONLY public.payment_provider AS provider ON provider.id = tx.provider_id'
    " WHERE provider.code IN ('paymob', 'moyasar') AND tx.operation = 'online_redirect' AND tx.source_transaction_id IS NULL"
    " AND tx.provider_reference IS NOT NULL AND tx.state IN ('draft', 'pending', 'error')"
    " AND tx.create_date < (now() AT TIME ZONE 'utc') - make_interval(secs => {seconds})"
    " AND tx.create_date >= (now() AT TIME ZONE 'utc') - make_interval(secs => {window_seconds})"
)
# The daily SMS budgets a tenant database records (liwan.login.code.alert, one row per UTC day and budget): the text of each.
SMS_BUDGET_TEXT = {'signin': 'رسائل رموز الدخول', 'verify_mobile': 'رسائل توثيق الجوال'}
SMS_LEVEL_TEXT = {'near': 'قاربت سقفها اليومي', 'reached': 'بلغت سقفها اليومي ورُفض الإرسال'}
# The newest row of one budget. Yesterday's is read too, so a crossing just before midnight UTC is still told.
SQL_SMS_BUDGET = (
    "SELECT to_char(day, 'YYYY-MM-DD') || ' ' || level FROM ONLY public.liwan_login_code_alert WHERE purpose = '{purpose}'"
    " AND day >= (now() AT TIME ZONE 'utc')::date - 1 ORDER BY day DESC LIMIT 1"
)
SMS_BUDGET_ROW = re.compile(r'(\d{4}-\d{2}-\d{2}) ([a-z]+)')
# Docker's own health states; only UNHEALTHY is an alert, STARTING settles by itself.
DOCKER_HEALTHY = 'healthy'
DOCKER_STARTING = 'starting'
DOCKER_UNHEALTHY = 'unhealthy'
DOCKER_HEALTH_STATES = frozenset({DOCKER_HEALTHY, DOCKER_STARTING, DOCKER_UNHEALTHY})
# The deploy events carry closed, short identifiers only: never a path, a URL or a secret.
DEPLOY_FIELD_PATTERN = re.compile(r'^[a-z0-9][a-z0-9._+-]{0,63}$')
# A database name as the tenant registry spells it (letters, digits, underscore); anything else would be read by psql as a connection string.
DATABASE_PATTERN = re.compile(r'^[A-Za-z][A-Za-z0-9_]{0,62}$')
DEPLOY_CODE_PATTERN = re.compile(r'^[a-z][a-z0-9_]{0,63}$')
# A service of the vendor console is named by its component code; only these two states are alerted.
SERVICE_STATE_TEXT = {'stale': 'متوقفة عن الإبلاغ', 'unavailable': 'غير متاحة'}
# The submission port of the SMTP relay this deployment uses.
DEFAULT_SMTP_PORT = 587
# A hung relay or a black-holed Bot API call must end the run instead of blocking it.
SMTP_TIMEOUT_SECONDS = 30
TELEGRAM_TIMEOUT_SECONDS = 30
TELEGRAM_API_BASE = 'https://api.telegram.org'
# Nothing was sent: a refused environment or a refused input, for the operator to fix;
# a failed delivery is the relay's, and it is a different exit so a cron can tell them apart.
EXIT_OK = 0
EXIT_DELIVERY_FAILED = 1
EXIT_REFUSED = 2
# The check could not measure; the owner was told, and the run still must not look like a pass.
EXIT_CHECK_FAILED = 3
REDACTED = '[redacted]'
WITHHELD_CREDENTIAL = 'refused to send an alert carrying a configured credential'

EMAIL_CHANNEL = 'email'
TELEGRAM_CHANNEL = 'telegram'

ENV_SMTP_HOST = 'LIWAN_ALERT_SMTP_HOST'
ENV_SMTP_PORT = 'LIWAN_ALERT_SMTP_PORT'
ENV_SMTP_FROM = 'LIWAN_ALERT_SMTP_FROM'
ENV_SMTP_TO = 'LIWAN_ALERT_SMTP_TO'
ENV_SMTP_USER = 'LIWAN_ALERT_SMTP_USER'
ENV_SMTP_PASSWORD = 'LIWAN_ALERT_SMTP_PASSWORD'
ENV_SMTP_STARTTLS = 'LIWAN_ALERT_SMTP_STARTTLS'
ENV_TELEGRAM_BOT_TOKEN = 'LIWAN_ALERT_TELEGRAM_BOT_TOKEN'
ENV_TELEGRAM_CHAT_ID = 'LIWAN_ALERT_TELEGRAM_CHAT_ID'

EMAIL_REQUIRED_VARIABLES = (ENV_SMTP_HOST, ENV_SMTP_FROM, ENV_SMTP_TO)
EMAIL_VARIABLES = (*EMAIL_REQUIRED_VARIABLES, ENV_SMTP_PORT, ENV_SMTP_USER, ENV_SMTP_PASSWORD,
                   ENV_SMTP_STARTTLS)
TELEGRAM_VARIABLES = (ENV_TELEGRAM_BOT_TOKEN, ENV_TELEGRAM_CHAT_ID)

TRUE_VALUES = frozenset({'1', 'true', 'yes', 'on'})
FALSE_VALUES = frozenset({'0', 'false', 'no', 'off'})


class AlertError(Exception):
    """An alert cannot be built or sent as asked."""


class AlertConfigError(AlertError):
    """The environment does not describe a usable set of channels."""


class DeliveryError(AlertError):
    """One channel could not deliver one message."""


class AlertDeliveryError(AlertError):
    """A delivery was attempted and at least one channel failed; the text names them."""


class CheckError(Exception):
    """A check could not measure its value; the text is closed and never carries a tool's output."""


class CheckTimeout(CheckError):
    """The database did not answer in time; a caller may stop asking the same server."""


class Severity(Enum):
    """How urgent the owner-facing message is; the label is what the owner reads."""

    CRITICAL = 'critical'
    WARNING = 'warning'

    @property
    def label(self) -> str:
        return 'حرجة' if self is Severity.CRITICAL else 'تحذير'


@dataclass(frozen=True)
class EventSpec:
    """One of the eighteen events: its stable machine name and its owner-facing text."""

    name: str
    title: str
    severity: Severity
    first_action: str


class AlertEvent(Enum):
    """The eighteen events an alert may name. Nothing else can be sent (owner decision)."""

    BACKUP_FAILED = EventSpec(
        name='backup_failed',
        title='فشل النسخ الاحتياطي',
        severity=Severity.CRITICAL,
        first_action='افحص سجل أداة النسخ ومخرجات pg_dump، ثم أعد النسخة بعد إصلاح السبب.',
    )
    BACKUP_STALE = EventSpec(
        name='backup_stale',
        title='تقادم النسخة الاحتياطية',
        severity=Severity.CRITICAL,
        first_action='شغّل نسخة احتياطية الآن، ثم افحص مجدول النسخ والمساحة الحرة على مضيف النسخ.',
    )
    DISK_HIGH = EventSpec(
        name='disk_high',
        title='امتلاء قرص المضيف',
        severity=Severity.WARNING,
        first_action='حرّر مساحة على المضيف (سجلات أو نسخ قديمة) أو وسّع القرص قبل أن يمتلئ.',
    )
    CONTAINER_UNHEALTHY = EventSpec(
        name='container_unhealthy',
        title='حاوية غير سليمة',
        severity=Severity.CRITICAL,
        first_action='افحص الحالة بأمر docker inspect وسجلاتها بأمر docker logs، '
                     'ثم أعد تشغيلها بعد تحديد السبب.',
    )
    RESTORE_DRILL_FAILED = EventSpec(
        name='restore_drill_failed',
        title='فشل تمرين الاستعادة',
        severity=Severity.CRITICAL,
        first_action='لا تعتبر هذه النسخة قابلة للاستعادة؛ أعد تمرين الاستعادة على قاعدة scratch '
                     'واقرأ تقرير التحقق.',
    )
    DEPLOY_FAILED = EventSpec(
        name='deploy_failed',
        title='فشل التحديث وتمت العودة للإصدار السابق',
        severity=Severity.CRITICAL,
        first_action='النظام يعمل على الإصدار السابق والتحديثات متوقفة؛ اقرأ سجل التحديث وسبب الفشل، '
                     'ثم أصلح السبب وامسح حالة الإيقاف ليستأنف التحديث.',
    )
    DEPLOY_ROLLBACK_FAILED = EventSpec(
        name='deploy_rollback_failed',
        title='فشلت العودة للإصدار السابق',
        severity=Severity.CRITICAL,
        first_action='الخدمة متروكة في وضع الصيانة؛ ادخل المضيف فورًا، واقرأ حالة التحديث، '
                     'واستعد من اللقطة أو النسخة الاحتياطية المشفرة.',
    )
    SERVICE_DOWN = EventSpec(
        name='service_down',
        title='خدمة في لوحة المورّد متوقفة أو غير متاحة',
        severity=Severity.CRITICAL,
        first_action='افتح النظرة العامة في لوحة المورّد واقرأ سجل الخدمة بأمر journalctl، '
                     'ثم أعد تشغيلها بعد تحديد السبب.',
    )
    SERVICE_RECOVERED = EventSpec(
        name='service_recovered',
        title='عادت خدمة في لوحة المورّد إلى العمل',
        severity=Severity.WARNING,
        first_action='لا إجراء مطلوب؛ اقرأ سجل الخدمة لتعرف سبب التوقف قبل أن يتكرر.',
    )
    TLS_EXPIRING = EventSpec(
        name='tls_expiring',
        title='شهادة TLS تقترب من الانتهاء',
        severity=Severity.CRITICAL,
        first_action='جدّد الشهادة أو افحص تجديدها الآلي في Caddy، ثم أعد الفحص قبل انتهائها.',
    )
    INODES_HIGH = EventSpec(
        name='inodes_high',
        title='نفاد inodes على المضيف',
        severity=Severity.WARNING,
        first_action='افحص df -i واحذف لقطات الإصدارات والملفات الصغيرة القديمة قبل أن تنفد.',
    )
    DB_CONNECTIONS_HIGH = EventSpec(
        name='db_connections_high',
        title='تشبّع اتصالات PostgreSQL',
        severity=Severity.CRITICAL,
        first_action='اقرأ pg_stat_activity لتعرف الخدمة التي تستهلك الاتصالات قبل أن تُرفض الجديدة.',
    )
    QUEUE_STUCK = EventSpec(
        name='queue_stuck',
        title='طابور عمل متعثر',
        severity=Severity.CRITICAL,
        first_action='افحص سجل خدمة الذكاء الاصطناعي وسجل Odoo لمهمة تصدير البيانات، ثم أصلح سبب التوقف.',
    )
    CRON_STUCK = EventSpec(
        name='cron_stuck',
        title='مهام مجدولة متعثرة',
        severity=Severity.CRITICAL,
        first_action='تأكد أن عامل cron في Odoo يعمل، واقرأ في سجله المهمة المتأخرة أو الفاشلة.',
    )
    DATABASE_UNBOUND = EventSpec(
        name='database_unbound',
        title='قاعدة بيانات ممنوحة لدور Odoo ولا يربطها السجل بعميل',
        severity=Severity.CRITICAL,
        first_action='تأكد أنها ليست قاعدة عميل ثم احذفها أو أزل منحها؛ لا تربطها بالسجل لتمرير الإصدار. '
                     'الخطوات في قسم قاعدة بيانات غير مربوطة في deploy/OPERATIONS.md.',
    )
    CHECKOUT_UNRESOLVED = EventSpec(
        name='checkout_unresolved',
        title='دفعات بوابة الدفع لم تُحسم',
        severity=Severity.WARNING,
        first_action='افتح قسم مطابقة دفعات بوابة الدفع في deploy/OPERATIONS.md، وقارن كل طلب في حساب التاجر '
                     'لدى البوابة (Paymob أو Moyasar) قبل أن تطلب من العميل الدفع مجددًا.',
    )
    SMS_BUDGET_HIGH = EventSpec(
        name='sms_budget_high',
        title='رسائل SMS اليومية لعميل تقترب من سقفها أو بلغته',
        severity=Severity.WARNING,
        first_action='تأكد أن الإرسال استخدام حقيقي كتفعيل موظفين لا محاولات متكررة، وراجع رصيد مزوّد الرسائل. '
                     'عند بلوغ السقف يبقى رمز الدخول بالبريد متاحًا، وينتظر توثيق الجوال حتى 00:00 UTC.',
    )
    CHECK_FAILED = EventSpec(
        name='check_failed',
        title='تعذّر تنفيذ فحص مراقبة',
        severity=Severity.CRITICAL,
        first_action='لا تعتبر الهدف سليمًا؛ شغّل الفحص يدويًا وأصلح سبب تعذّره.',
    )

    @classmethod
    def by_name(cls, name: str) -> AlertEvent:
        """Resolve the stable machine name; anything else is refused."""
        for event in cls:
            if event.value.name == name:
                return event
        raise AlertError(f'unknown alert event: {name!r}')


@dataclass(frozen=True)
class AlertMessage:
    """One alert, rendered from its structured fields in exactly one place.

    ``observed`` is the measured value, or the short failure reason for the two
    events that have no threshold. It is an operational state, never a document:
    no path of a secret file, no credential, no customer personal data.
    """

    event: AlertEvent
    target: str
    observed: str
    timestamp: datetime
    threshold: str | None = None

    def __post_init__(self) -> None:
        _require(isinstance(self.event, AlertEvent), f'unknown alert event: {self.event!r}')
        _require(bool(self.target.strip()),
                 'an alert names the tenant, database, host or container it concerns')
        _require(bool(self.observed.strip()), 'an alert states what was observed or why it failed')
        _require(self.timestamp.utcoffset() is not None, 'an alert timestamp is timezone aware')

    @property
    def severity(self) -> Severity:
        return self.event.value.severity

    @property
    def subject(self) -> str:
        return f'[{self.severity.label}] {self.event.value.title}: {self.target}'

    @property
    def body(self) -> str:
        lines = [
            f'الحدث: {self.event.value.title} ({self.event.value.name})',
            f'الخطورة: {self.severity.label}',
            f'الهدف: {self.target}',
            f'الملاحظ: {self.observed}',
        ]
        if self.threshold is not None:
            lines.append(f'العتبة: {self.threshold}')
        lines.append(f'الوقت (UTC): {self.timestamp.isoformat()}')
        lines.append(f'الإجراء الأول: {self.event.value.first_action}')
        return '\n'.join(lines) + '\n'


class Notifier(Protocol):
    """One delivery channel: a name the report can cite, and one send call."""

    channel: str

    def send(self, message: AlertMessage) -> None:
        """Deliver the message or raise :class:`DeliveryError`."""


@dataclass(frozen=True)
class Delivery:
    """What one channel did with one message."""

    channel: str
    error: str | None = None

    @property
    def delivered(self) -> bool:
        return self.error is None


@dataclass(frozen=True)
class DeliveryReport:
    """Every channel's outcome, with each failed channel named.

    ``withheld_reason`` is set only when the fan-out refused to send at all; the
    message then exists but was never rendered to a channel or to a log.
    """

    deliveries: tuple[Delivery, ...]
    withheld_reason: str | None = None

    @property
    def failed_channels(self) -> tuple[str, ...]:
        return tuple(delivery.channel for delivery in self.deliveries if not delivery.delivered)

    def raise_for_failures(self) -> None:
        """Refuse to end a run that left an alert undelivered."""
        failed = [delivery for delivery in self.deliveries if not delivery.delivered]
        if failed:
            reasons = '; '.join(f'{delivery.channel}: {delivery.error}' for delivery in failed)
            raise AlertDeliveryError(f'alert not delivered by {reasons}')


@dataclass(frozen=True)
class NotifierSet:
    """The configured channels, behind one call that fans out to all of them."""

    notifiers: tuple[Notifier, ...]
    secrets: tuple[str, ...] = ()

    def notify(self, message: AlertMessage) -> DeliveryReport:
        """Send to every channel, then report each outcome.

        One failing channel never stops the other: the loop always reaches every
        channel and the report keeps the failure. Only a transport failure is kept
        here; any other exception is a defect and propagates.

        The credential guard sits here because this set is what knows every
        configured secret: a message that would render one is withheld from all
        channels and reported as a failed delivery, so the leak cannot happen and
        cannot be quiet. Such a message is a caller defect to fix, and it stays
        visible as an undelivered alert on the same run.
        """
        _require(bool(self.notifiers), 'no alert channel is configured: refusing to drop the alert')
        if _carries_credential(message, self.secrets):
            return DeliveryReport(
                tuple(Delivery(channel=notifier.channel, error=WITHHELD_CREDENTIAL)
                      for notifier in self.notifiers),
                withheld_reason=WITHHELD_CREDENTIAL,
            )
        return DeliveryReport(tuple(_deliver(notifier, message) for notifier in self.notifiers))


def _deliver(notifier: Notifier, message: AlertMessage) -> Delivery:
    try:
        notifier.send(message)
    except DeliveryError as error:
        return Delivery(channel=notifier.channel, error=str(error))
    return Delivery(channel=notifier.channel)


@dataclass(frozen=True)
class EmailSettings:
    """The SMTP relay and the owner's mailbox, all from the environment."""

    host: str
    port: int
    sender: str
    recipients: tuple[str, ...]
    username: str
    password: str = field(repr=False)
    starttls: bool = True

    @property
    def secrets(self) -> tuple[str, ...]:
        return (self.password,)


@dataclass(frozen=True)
class TelegramSettings:
    """The bot and the owner's chat, all from the environment."""

    bot_token: str = field(repr=False)
    chat_id: str

    @property
    def secrets(self) -> tuple[str, ...]:
        return (self.bot_token,)


@dataclass(frozen=True)
class ChannelState:
    """A channel as configuration left it: enabled, or disabled with its reason."""

    channel: str
    reason: str | None = None

    @property
    def enabled(self) -> bool:
        return self.reason is None


def _read_tls_expiry(host: str, port: int, server_name: str, ca_file: str | None) -> datetime:
    """``notAfter`` of the served certificate, over a verified handshake."""
    try:
        context = ssl.create_default_context(cafile=ca_file)
        with socket.create_connection((host, port), timeout=PROBE_TIMEOUT_SECONDS) as raw, \
                context.wrap_socket(raw, server_hostname=server_name) as connection:
            not_after = connection.getpeercert()['notAfter']
    except ssl.SSLCertVerificationError as error:
        # OpenSSL's own closed text, such as "certificate has expired".
        raise CheckError(f'the certificate did not verify: {error.verify_message}') from error
    except OSError as error:
        raise CheckError(f'no TLS handshake ({type(error).__name__})') from error
    return datetime.fromtimestamp(ssl.cert_time_to_seconds(not_after), timezone.utc)


def _read_inodes(path: str) -> tuple[int, int]:
    """``(total, free)`` inodes of the filesystem holding ``path``."""
    try:
        stats = os.statvfs(path)
    except OSError as error:
        raise CheckError(f'the filesystem could not be read ({type(error).__name__})') from error
    return stats.f_files, stats.f_ffree


def _read_disk(path: str) -> tuple[int, int]:
    """``(total, free)`` bytes of the filesystem holding ``path``; reserved blocks count as used."""
    try:
        usage = shutil.disk_usage(path)
    except OSError as error:
        raise CheckError(f'the filesystem could not be read ({type(error).__name__})') from error
    return usage.total, usage.free


def _run_query(psql: str, database: str, sql: str) -> str:
    command = [psql, '--no-psqlrc', '--no-password', '--tuples-only', '--no-align',
               '--set', 'ON_ERROR_STOP=1', '--dbname', database, '--command', sql]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=PROBE_TIMEOUT_SECONDS,
                              check=False, env={**os.environ, 'PGOPTIONS': PROBE_SESSION_OPTIONS})
    except subprocess.TimeoutExpired as error:
        raise CheckTimeout(f'psql did not answer in {PROBE_TIMEOUT_SECONDS} seconds') from error
    except OSError as error:
        raise CheckError(f'psql did not run ({type(error).__name__})') from error
    if done.returncode != 0:
        raise CheckError(f'psql exited {done.returncode}')
    return done.stdout.strip()


@dataclass(frozen=True)
class Probes:
    """The measurements a test replaces; the defaults read the real host and database."""

    tls_expiry: Callable[[str, int, str, str | None], datetime] = _read_tls_expiry
    inodes: Callable[[str], tuple[int, int]] = _read_inodes
    disk: Callable[[str], tuple[int, int]] = _read_disk
    query: Callable[[str, str, str], str] = _run_query


@dataclass(frozen=True)
class Transports:
    """The seams a test replaces; ``None`` means the real SMTP/HTTP transport."""

    email: Callable[[EmailMessage], None] | None = None
    telegram: Callable[[str], None] | None = None


class EmailSender:
    """Deliver one alert per call over SMTP, STARTTLS by default."""

    channel = EMAIL_CHANNEL

    def __init__(self, settings: EmailSettings, transport: Callable[[EmailMessage], None] | None = None,
                 smtp_factory: Callable[..., smtplib.SMTP] = smtplib.SMTP) -> None:
        self.settings = settings
        self.transport = transport if transport is not None else self.send_over_smtp
        self.smtp_factory = smtp_factory

    def send(self, message: AlertMessage) -> None:
        try:
            self.transport(self.compose(message))
        except OSError as error:
            # smtplib's SMTPException is an OSError, so a refused connection, a TLS
            # failure and a rejected login all arrive here.
            raise DeliveryError(_describe(error, self.settings.secrets)) from error

    def compose(self, message: AlertMessage) -> EmailMessage:
        email = EmailMessage()
        email['From'] = self.settings.sender
        email['To'] = ', '.join(self.settings.recipients)
        email['Subject'] = message.subject
        email.set_content(message.body, subtype='plain', charset='utf-8')
        return email

    def send_over_smtp(self, email: EmailMessage) -> None:
        settings = self.settings
        with self.smtp_factory(settings.host, settings.port, timeout=SMTP_TIMEOUT_SECONDS) as client:
            client.ehlo()
            if settings.starttls:
                client.starttls(context=ssl.create_default_context())
                client.ehlo()
            if settings.username:
                client.login(settings.username, settings.password)
            client.send_message(email)


class TelegramSender:
    """Deliver one alert per call through the Bot API ``sendMessage`` method."""

    channel = TELEGRAM_CHANNEL

    def __init__(self, settings: TelegramSettings, transport: Callable[[str], None] | None = None,
                 opener: Callable[..., object] = urllib.request.urlopen) -> None:
        self.settings = settings
        self.transport = transport if transport is not None else self.send_over_bot_api
        self.opener = opener

    def send(self, message: AlertMessage) -> None:
        try:
            self.transport(self.render(message))
        except OSError as error:
            # URLError, HTTPError and socket timeouts are all OSErrors.
            raise DeliveryError(_describe(error, self.settings.secrets)) from error

    @staticmethod
    def render(message: AlertMessage) -> str:
        """The subject first, so the notification preview carries the event and its target."""
        return f'{message.subject}\n\n{message.body}'

    def send_over_bot_api(self, text: str) -> None:
        settings = self.settings
        payload = urllib.parse.urlencode({'chat_id': settings.chat_id, 'text': text}).encode('ascii')
        url = f'{TELEGRAM_API_BASE}/bot{settings.bot_token}/sendMessage'
        request = urllib.request.Request(url, data=payload, method='POST')
        with self.opener(request, timeout=TELEGRAM_TIMEOUT_SECONDS) as response:
            if response.status != 200:
                raise DeliveryError(f'the Bot API answered {response.status}')


@dataclass(frozen=True)
class AlertConfig:
    """The channels this environment configures, and the reason for each it does not."""

    email: EmailSettings | None
    telegram: TelegramSettings | None
    states: tuple[ChannelState, ...]

    @classmethod
    def from_environment(cls, env: Mapping[str, str]) -> AlertConfig:
        email, email_state = _email_from_environment(env)
        telegram, telegram_state = _telegram_from_environment(env)
        return cls(email=email, telegram=telegram, states=(email_state, telegram_state))

    @property
    def secrets(self) -> tuple[str, ...]:
        """Every credential this configuration holds; the fan-out never renders one."""
        secrets: list[str] = []
        for settings in (self.email, self.telegram):
            if settings is not None:
                secrets.extend(settings.secrets)
        return tuple(secrets)

    def state(self, channel: str) -> ChannelState:
        for state in self.states:
            if state.channel == channel:
                return state
        raise AlertConfigError(f'unknown alert channel: {channel!r}')

    def build_notifier_set(self, transports: Transports | None = None) -> NotifierSet:
        """Build the enabled channels; a configuration with none is a refusal."""
        seams = transports if transports is not None else Transports()
        notifiers: list[Notifier] = []
        if self.email is not None:
            notifiers.append(EmailSender(self.email, transport=seams.email))
        if self.telegram is not None:
            notifiers.append(TelegramSender(self.telegram, transport=seams.telegram))
        if not notifiers:
            _refuse('no alert channel is configured, so the alert would be dropped')
        return NotifierSet(tuple(notifiers), self.secrets)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AlertError(message)


def _refuse(reason: str, channel: str | None = None) -> NoReturn:
    prefix = f'{channel} alerting: ' if channel else ''
    raise AlertConfigError(f'{prefix}{reason}')


def _carries_credential(message: AlertMessage, secrets: tuple[str, ...]) -> bool:
    rendered = f'{message.subject}\n{message.body}'
    return any(secret and secret in rendered for secret in secrets)


def _describe(error: BaseException, secrets: tuple[str, ...]) -> str:
    """The error's own text, with every configured secret scrubbed out of it."""
    text = f'{type(error).__name__}: {error}'
    for secret in secrets:
        if secret:
            text = text.replace(secret, REDACTED)
    return text


def _present(env: Mapping[str, str], name: str) -> bool:
    return bool(env.get(name, '').strip())


def _require_all(env: Mapping[str, str], channel: str, names: tuple[str, ...]) -> None:
    missing = [name for name in names if not _present(env, name)]
    if missing:
        _refuse(f'{" and ".join(missing)} '
                f'{"is" if len(missing) == 1 else "are"} not set', channel)


def _parse_tls_flag(env: Mapping[str, str]) -> bool:
    """STARTTLS is on unless the operator says otherwise; anything else is refused."""
    value = env.get(ENV_SMTP_STARTTLS, '').strip().lower()
    if not value:
        return True
    if value in TRUE_VALUES:
        return True
    if value in FALSE_VALUES:
        return False
    _refuse(f'{ENV_SMTP_STARTTLS} must be one of {", ".join(sorted(TRUE_VALUES | FALSE_VALUES))}',
            EMAIL_CHANNEL)


def _unset_reason(names: tuple[str, ...]) -> str:
    return f'none of {", ".join(names)} is set'


def _parse_port(env: Mapping[str, str]) -> int:
    raw = env.get(ENV_SMTP_PORT, '').strip()
    if not raw:
        return DEFAULT_SMTP_PORT
    port = int(raw) if raw.isdigit() else 0
    if not 0 < port < 65536:
        _refuse(f'{ENV_SMTP_PORT} must be a port number between 1 and 65535', EMAIL_CHANNEL)
    return port


def _recipients(env: Mapping[str, str]) -> tuple[str, ...]:
    addresses = tuple(part.strip() for part in env[ENV_SMTP_TO].split(',') if part.strip())
    if not addresses:
        _refuse(f'{ENV_SMTP_TO} lists no address', EMAIL_CHANNEL)
    return addresses


def _email_from_environment(env: Mapping[str, str]) -> tuple[EmailSettings | None, ChannelState]:
    if not any(_present(env, name) for name in EMAIL_VARIABLES):
        return None, ChannelState(EMAIL_CHANNEL, _unset_reason(EMAIL_VARIABLES))
    _require_all(env, EMAIL_CHANNEL, EMAIL_REQUIRED_VARIABLES)
    if _present(env, ENV_SMTP_USER) != _present(env, ENV_SMTP_PASSWORD):
        _refuse(f'{ENV_SMTP_USER} and {ENV_SMTP_PASSWORD} are set together or not at all', EMAIL_CHANNEL)
    settings = EmailSettings(
        host=env[ENV_SMTP_HOST].strip(),
        port=_parse_port(env),
        sender=env[ENV_SMTP_FROM].strip(),
        recipients=_recipients(env),
        username=env.get(ENV_SMTP_USER, '').strip(),
        password=env.get(ENV_SMTP_PASSWORD, ''),
        starttls=_parse_tls_flag(env),
    )
    return settings, ChannelState(EMAIL_CHANNEL)


def _telegram_from_environment(env: Mapping[str, str]) -> tuple[TelegramSettings | None, ChannelState]:
    if not any(_present(env, name) for name in TELEGRAM_VARIABLES):
        return None, ChannelState(TELEGRAM_CHANNEL, _unset_reason(TELEGRAM_VARIABLES))
    _require_all(env, TELEGRAM_CHANNEL, TELEGRAM_VARIABLES)
    settings = TelegramSettings(
        bot_token=env[ENV_TELEGRAM_BOT_TOKEN].strip(),
        chat_id=env[ENV_TELEGRAM_CHAT_ID].strip(),
    )
    return settings, ChannelState(TELEGRAM_CHANNEL)


def backup_failed_message(*, database: str, reason: str, timestamp: datetime) -> AlertMessage:
    """A backup run reported a failure; there is no threshold to compare."""
    return AlertMessage(event=AlertEvent.BACKUP_FAILED, target=database, observed=reason,
                        timestamp=timestamp)


def restore_drill_failed_message(*, database: str, reason: str, timestamp: datetime) -> AlertMessage:
    """A restore drill failed; the backup it exercised is not proven restorable."""
    return AlertMessage(event=AlertEvent.RESTORE_DRILL_FAILED, target=database, observed=reason,
                        timestamp=timestamp)


def deploy_message(event: AlertEvent, *, environment: str, release: str, phase: str,
                   reason: str, timestamp: datetime) -> AlertMessage:
    """A deploy ended badly. Every field is a short identifier, so the text carries no free input."""
    _require(event in (AlertEvent.DEPLOY_FAILED, AlertEvent.DEPLOY_ROLLBACK_FAILED),
             f'{event.value.name} is not a deploy event')
    _require(bool(DEPLOY_FIELD_PATTERN.fullmatch(environment)), 'the environment is not a short identifier')
    _require(bool(DEPLOY_FIELD_PATTERN.fullmatch(release)), 'the release is not a short identifier')
    _require(bool(DEPLOY_CODE_PATTERN.fullmatch(phase)), 'the phase is not a lowercase code')
    _require(bool(DEPLOY_CODE_PATTERN.fullmatch(reason)), 'the reason is not a lowercase code')
    return AlertMessage(event=event, target=environment,
                        observed=f'الإصدار {release}، المرحلة {phase}، السبب {reason}',
                        timestamp=timestamp)


def service_message(event: AlertEvent, *, component: str, timestamp: datetime,
                    state: str | None = None) -> AlertMessage:
    """A vendor-console service stopped (``state`` says how) or came back. Only closed codes enter the text."""
    _require(event in (AlertEvent.SERVICE_DOWN, AlertEvent.SERVICE_RECOVERED),
             f'{event.value.name} is not a service event')
    _require(bool(DEPLOY_CODE_PATTERN.fullmatch(component)), 'the component is not a lowercase code')
    if event is AlertEvent.SERVICE_RECOVERED:
        return AlertMessage(event=event, target=component, observed='عادت إلى الحالة السليمة',
                            timestamp=timestamp)
    _require(state in SERVICE_STATE_TEXT, f'a service state is one of {", ".join(sorted(SERVICE_STATE_TEXT))}')
    return AlertMessage(event=event, target=component, observed=f'الحالة {SERVICE_STATE_TEXT[state]}',
                        timestamp=timestamp)


def evaluate_backup_age(*, database: str, age_seconds: float, timestamp: datetime,
                        rpo_seconds: int = DEFAULT_BACKUP_RPO_SECONDS) -> AlertMessage | None:
    """Alert when the newest good backup is older than the RPO; silent at or within it."""
    _require(rpo_seconds > 0, 'the RPO must be a positive number of seconds')
    _require(age_seconds >= 0, 'a backup age cannot be negative')
    if age_seconds <= rpo_seconds:
        return None
    return AlertMessage(
        event=AlertEvent.BACKUP_STALE,
        target=database,
        observed=f'عمر آخر نسخة ناجحة {int(age_seconds)} ثانية',
        threshold=f'RPO {rpo_seconds} ثانية',
        timestamp=timestamp,
    )


def evaluate_disk_usage(*, host: str, used_percent: float, timestamp: datetime,
                        threshold_percent: float = DEFAULT_DISK_USAGE_PERCENT) -> AlertMessage | None:
    """Alert at or above the threshold; below it is silent."""
    _require(0 < threshold_percent <= 100, 'the disk threshold is a percentage between 0 and 100')
    _require(0 <= used_percent <= 100, 'disk usage is a percentage between 0 and 100')
    if used_percent < threshold_percent:
        return None
    return AlertMessage(
        event=AlertEvent.DISK_HIGH,
        target=host,
        observed=f'{used_percent:.1f}% مستخدمة',
        threshold=f'{threshold_percent:.1f}%',
        timestamp=timestamp,
    )


def evaluate_container_health(*, container: str, health: str, timestamp: datetime) -> AlertMessage | None:
    """Alert only for ``unhealthy``; ``starting`` is Docker's own settling window.

    A state Docker does not report is refused rather than read as healthy: a
    container without a healthcheck, or a probe that returned nothing, must not
    look like a passing probe.
    """
    _require(health in DOCKER_HEALTH_STATES,
             f'a container health state is one of {", ".join(sorted(DOCKER_HEALTH_STATES))}')
    if health != DOCKER_UNHEALTHY:
        return None
    return AlertMessage(
        event=AlertEvent.CONTAINER_UNHEALTHY,
        target=container,
        observed=f'الحالة {health}',
        threshold=f'الحالة المطلوبة {DOCKER_HEALTHY}',
        timestamp=timestamp,
    )


def evaluate_tls_expiry(*, endpoint: str, not_after: datetime, timestamp: datetime,
                        min_days: int = DEFAULT_TLS_MIN_DAYS) -> AlertMessage | None:
    """Alert when less than ``min_days`` of the certificate remain."""
    _require(min_days > 0, 'the certificate limit must be a positive number of days')
    days_left = (not_after - timestamp).total_seconds() / SECONDS_PER_DAY
    if days_left >= min_days:
        return None
    return AlertMessage(
        event=AlertEvent.TLS_EXPIRING,
        target=endpoint,
        observed=f'تنتهي خلال {days_left:.1f} يومًا ({not_after.isoformat()})',
        threshold=f'{min_days} يومًا',
        timestamp=timestamp,
    )


def _evaluate_percent(event: AlertEvent, *, target: str, used_percent: float, threshold_percent: float,
                      timestamp: datetime) -> AlertMessage | None:
    _require(0 < threshold_percent <= 100, 'a usage threshold is a percentage between 0 and 100')
    if used_percent < threshold_percent:
        return None
    return AlertMessage(event=event, target=target, observed=f'{used_percent:.1f}% مستخدمة',
                        threshold=f'{threshold_percent:.1f}%', timestamp=timestamp)


def check_disk(probes: Probes, *, host: str, path: str, timestamp: datetime,
               threshold_percent: float = DEFAULT_DISK_USAGE_PERCENT) -> AlertMessage | None:
    total, free = probes.disk(path)
    if total <= 0:
        raise CheckError('the filesystem reports no size')
    return evaluate_disk_usage(host=host, used_percent=100 * (total - free) / total,
                               threshold_percent=threshold_percent, timestamp=timestamp)


def check_inodes(probes: Probes, *, host: str, path: str, timestamp: datetime,
                 threshold_percent: float = DEFAULT_INODE_USAGE_PERCENT) -> AlertMessage | None:
    total, free = probes.inodes(path)
    if total <= 0:
        raise CheckError('the filesystem reports no inode count')
    return _evaluate_percent(AlertEvent.INODES_HIGH, target=host, used_percent=100 * (total - free) / total,
                             threshold_percent=threshold_percent, timestamp=timestamp)


def _query_numbers(probes: Probes, psql: str, database: str, sql: str, columns: int = 1) -> list[int]:
    """One row of ``columns`` non-negative integers; any other answer is a failed check, never zero."""
    fields = probes.query(psql, database, sql).split('|')
    if len(fields) != columns or not all(value.isdigit() for value in fields):
        raise CheckError('psql answered something that is not the expected numbers')
    return [int(value) for value in fields]


def check_db_connections(probes: Probes, *, host: str, psql: str, database: str, timestamp: datetime,
                         threshold_percent: float = DEFAULT_DB_CONNECTIONS_PERCENT) -> AlertMessage | None:
    used, available = _query_numbers(probes, psql, database, SQL_CONNECTIONS, columns=2)
    if available <= 0:
        raise CheckError('PostgreSQL reports no available connections')
    return _evaluate_percent(AlertEvent.DB_CONNECTIONS_HIGH, target=host, used_percent=100 * used / available,
                             threshold_percent=threshold_percent, timestamp=timestamp)


def _stuck_message(event: AlertEvent, *, database: str, counts: dict[str, int], max_age_seconds: int,
                   timestamp: datetime) -> AlertMessage | None:
    stuck = '، '.join(f'{name}: {count}' for name, count in counts.items() if count)
    if not stuck:
        return None
    return AlertMessage(event=event, target=database, observed=stuck,
                        threshold=f'{max_age_seconds} ثانية', timestamp=timestamp)


def check_queues(probes: Probes, *, psql: str, database: str, timestamp: datetime,
                 max_age_seconds: int = DEFAULT_STUCK_SECONDS) -> AlertMessage | None:
    _require(max_age_seconds > 0, 'the stuck age must be a positive number of seconds')
    def stuck(sql: str) -> int:
        return _query_numbers(probes, psql, database, sql.format(seconds=max_age_seconds))[0]

    counts = {'tenant_export': stuck(SQL_STUCK_EXPORTS)}
    try:
        if _query_numbers(probes, psql, database, SQL_HAS_KNOWLEDGE_QUEUE)[0]:
            counts['ai_knowledge_queue'] = stuck(SQL_STUCK_KNOWLEDGE)
    except CheckError as error:
        # The failure still carries what was measured, so a stuck export is not lost with it.
        raise CheckError(f'ai_knowledge_queue: {error}; tenant_export: {counts["tenant_export"]}') from error
    return _stuck_message(AlertEvent.QUEUE_STUCK, database=database, counts=counts,
                          max_age_seconds=max_age_seconds, timestamp=timestamp)


def check_crons(probes: Probes, *, psql: str, database: str, timestamp: datetime,
                max_age_seconds: int = DEFAULT_STUCK_SECONDS) -> AlertMessage | None:
    _require(max_age_seconds > 0, 'the stuck age must be a positive number of seconds')
    count = _query_numbers(probes, psql, database, SQL_STUCK_CRONS.format(seconds=max_age_seconds))[0]
    return _stuck_message(AlertEvent.CRON_STUCK, database=database, counts={'ir_cron': count},
                          max_age_seconds=max_age_seconds, timestamp=timestamp)


def check_checkouts(probes: Probes, *, psql: str, database: str, timestamp: datetime,
                    max_age_seconds: int = DEFAULT_CHECKOUT_UNRESOLVED_SECONDS,
                    window_seconds: int = DEFAULT_CHECKOUT_WINDOW_SECONDS) -> AlertMessage | None:
    _require(max_age_seconds > 0, 'the unresolved age must be a positive number of seconds')
    _require(window_seconds > max_age_seconds, 'the checkout window must be longer than the unresolved age')
    if not _query_numbers(probes, psql, database, SQL_HAS_PAYMENT_TRANSACTIONS)[0]:
        return None
    count = _query_numbers(probes, psql, database,
                           SQL_UNRESOLVED_CHECKOUTS.format(seconds=max_age_seconds,
                                                           window_seconds=window_seconds))[0]
    return _stuck_message(AlertEvent.CHECKOUT_UNRESOLVED, database=database, counts={'gateway_checkout': count},
                          max_age_seconds=max_age_seconds, timestamp=timestamp)


def check_sms_budget(probes: Probes, *, psql: str, database: str, purpose: str,
                     timestamp: datetime) -> AlertMessage | None:
    """Alert when Odoo recorded that today's (or yesterday's) SMS budget of PURPOSE neared or reached its end."""
    row = probes.query(psql, database, SQL_SMS_BUDGET.format(purpose=purpose))
    if not row:
        return None
    match = SMS_BUDGET_ROW.fullmatch(row)
    if not match or match[2] not in SMS_LEVEL_TEXT:
        raise CheckError('psql answered something that is not an SMS budget row')
    return AlertMessage(event=AlertEvent.SMS_BUDGET_HIGH, target=database,
                        observed=f'{SMS_BUDGET_TEXT[purpose]} {SMS_LEVEL_TEXT[match[2]]} يوم {match[1]} (UTC)',
                        timestamp=timestamp)


TENANT_CHECKS = {
    AlertEvent.QUEUE_STUCK: check_queues,
    AlertEvent.CRON_STUCK: check_crons,
    AlertEvent.CHECKOUT_UNRESOLVED: check_checkouts,
}
# Every run the host timer makes per tenant database: the command and what it is asked about.
TENANT_CHECK_RUNS = (
    *((event.value.name,) for event in TENANT_CHECKS),
    *((AlertEvent.SMS_BUDGET_HIGH.value.name, '--purpose', purpose) for purpose in SMS_BUDGET_TEXT),
)
TENANT_CHECK_COMMANDS = frozenset(run[0] for run in TENANT_CHECK_RUNS)
MEASURING_COMMANDS = TENANT_CHECK_COMMANDS | {AlertEvent.TLS_EXPIRING.value.name, AlertEvent.INODES_HIGH.value.name,
                                              AlertEvent.DB_CONNECTIONS_HIGH.value.name}


def database_unbound_message(*, host: str, databases: list[str], timestamp: datetime) -> AlertMessage:
    """Databases the runtime role can be served that the tenant registry does not bind, named so the owner can drop them."""
    _require(bool(databases), 'no unbound database was named')
    _require(all(DATABASE_PATTERN.fullmatch(database) for database in databases), 'a database is not a short identifier')
    return AlertMessage(event=AlertEvent.DATABASE_UNBOUND, target=host, observed='، '.join(databases), timestamp=timestamp)


def check_failed_message(*, check: str, target: str, reason: str, timestamp: datetime) -> AlertMessage:
    """A check could not measure its target, which is therefore not known to be healthy."""
    return AlertMessage(event=AlertEvent.CHECK_FAILED, target=target, observed=f'{check}: {reason}',
                        timestamp=timestamp)


def _check_target(args: argparse.Namespace) -> str:
    """What a self-measuring check was looking at, as its alerts name it."""
    if args.command == AlertEvent.TLS_EXPIRING.value.name:
        return f'{args.server_name or args.host}:{args.port}'
    if args.command in TENANT_CHECK_COMMANDS:
        return args.database
    return args.host


def _check_name(args: argparse.Namespace) -> str:
    """The command, and for the SMS budgets which one, so each budget is remembered and reported apart."""
    if args.command == AlertEvent.SMS_BUDGET_HIGH.value.name:
        return f'{args.command}.{args.purpose}'
    return args.command


def _check_key(args: argparse.Namespace) -> tuple[str, str] | None:
    """What a repeated run of this command is about: the check and its target, for the commands a timer repeats."""
    if args.command in MEASURING_COMMANDS or (args.command == AlertEvent.DISK_HIGH.value.name and args.path is not None):
        return _check_name(args), _check_target(args)
    if args.command in (AlertEvent.BACKUP_FAILED.value.name, AlertEvent.BACKUP_STALE.value.name):
        return args.command, args.database
    if args.command == AlertEvent.DATABASE_UNBOUND.value.name:
        return args.command, args.host
    if args.command == AlertEvent.CHECK_FAILED.value.name:
        return f'{args.command}.{args.check}', args.target
    return None


def _checked_message(event: AlertEvent, args: argparse.Namespace, probes: Probes,
                     timestamp: datetime) -> AlertMessage | None:
    """Measure and evaluate one of the self-measuring events."""
    if event is AlertEvent.TLS_EXPIRING:
        not_after = probes.tls_expiry(args.host, args.port, args.server_name or args.host, args.ca_file)
        return evaluate_tls_expiry(endpoint=_check_target(args), not_after=not_after,
                                   min_days=args.min_days, timestamp=timestamp)
    if event is AlertEvent.DISK_HIGH:
        return check_disk(probes, host=args.host, path=args.path,
                          threshold_percent=args.threshold_percent, timestamp=timestamp)
    if event is AlertEvent.INODES_HIGH:
        return check_inodes(probes, host=args.host, path=args.path,
                            threshold_percent=args.threshold_percent, timestamp=timestamp)
    _require(bool(DATABASE_PATTERN.fullmatch(args.database)), 'the database is not a short identifier')
    if event is AlertEvent.DB_CONNECTIONS_HIGH:
        return check_db_connections(probes, host=args.host, psql=args.psql, database=args.database,
                                    threshold_percent=args.threshold_percent, timestamp=timestamp)
    if event is AlertEvent.SMS_BUDGET_HIGH:
        return check_sms_budget(probes, psql=args.psql, database=args.database, purpose=args.purpose,
                                timestamp=timestamp)
    check = TENANT_CHECKS[event]
    window = {'window_seconds': args.window_seconds} if event is AlertEvent.CHECKOUT_UNRESOLVED else {}
    return check(probes, psql=args.psql, database=args.database,
                 max_age_seconds=args.max_age_seconds, timestamp=timestamp, **window)


def _message_for(args: argparse.Namespace, probes: Probes, timestamp: datetime) -> AlertMessage | None:
    """Build the message the subcommand asked for, or ``None`` when its threshold is not met."""
    event = AlertEvent.by_name(args.command)
    if event is AlertEvent.BACKUP_FAILED:
        return backup_failed_message(database=args.database, reason=args.reason, timestamp=timestamp)
    if event is AlertEvent.BACKUP_STALE:
        return evaluate_backup_age(database=args.database, age_seconds=args.age_seconds,
                                   rpo_seconds=args.rpo_seconds, timestamp=timestamp)
    if event is AlertEvent.DISK_HIGH and args.used_percent is not None:
        return evaluate_disk_usage(host=args.host, used_percent=args.used_percent,
                                   threshold_percent=args.threshold_percent, timestamp=timestamp)
    if event is AlertEvent.CONTAINER_UNHEALTHY:
        return evaluate_container_health(container=args.container, health=args.health,
                                         timestamp=timestamp)
    if event is AlertEvent.RESTORE_DRILL_FAILED:
        return restore_drill_failed_message(database=args.database, reason=args.reason,
                                            timestamp=timestamp)
    if event in (AlertEvent.DEPLOY_FAILED, AlertEvent.DEPLOY_ROLLBACK_FAILED):
        return deploy_message(event, environment=args.environment, release=args.release,
                              phase=args.phase, reason=args.reason, timestamp=timestamp)
    if event is AlertEvent.SERVICE_DOWN:
        return service_message(event, component=args.component, state=args.state, timestamp=timestamp)
    if event is AlertEvent.SERVICE_RECOVERED:
        return service_message(event, component=args.component, timestamp=timestamp)
    if event is AlertEvent.DATABASE_UNBOUND:
        return database_unbound_message(host=args.host, databases=args.databases, timestamp=timestamp)
    if event is AlertEvent.CHECK_FAILED:
        return check_failed_message(check=args.check, target=args.target, reason=args.reason,
                                    timestamp=timestamp)
    if event in (AlertEvent.TLS_EXPIRING, AlertEvent.DISK_HIGH, AlertEvent.INODES_HIGH, AlertEvent.DB_CONNECTIONS_HIGH,
                 AlertEvent.SMS_BUDGET_HIGH, *TENANT_CHECKS):
        return _checked_message(event, args, probes, timestamp)
    raise AlertError(f'no message is defined for the event {event.value.name!r}')


def _report_payload(message: AlertMessage, report: DeliveryReport,
                    config: AlertConfig) -> dict[str, object]:
    """The run's own record. A withheld message contributes no text of its own."""
    payload: dict[str, object] = {
        'event': message.event.value.name,
        'severity': message.severity.value,
        'alerted': True,
        'channels': {delivery.channel: {'delivered': delivery.delivered, 'error': delivery.error}
                     for delivery in report.deliveries},
        'disabled': {state.channel: state.reason for state in config.states if not state.enabled},
    }
    if report.withheld_reason is None:
        payload['target'] = message.target
        payload['subject'] = message.subject
        payload['body'] = message.body
    else:
        payload['withheld'] = report.withheld_reason
    return payload


def _write_json(payload: dict[str, object]) -> None:
    try:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + '\n')
    except UnicodeEncodeError:  # an output that is not UTF-8: the alert is sent already, and a caller reads here that it was
        sys.stdout.write(json.dumps(payload, indent=2) + '\n')


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='alerts.py',
        description='Send one owner alert for one of the eighteen operational events.',
    )
    commands = parser.add_subparsers(dest='command', required=True)
    failed = commands.add_parser(AlertEvent.BACKUP_FAILED.value.name,
                                 help=AlertEvent.BACKUP_FAILED.value.title)
    failed.add_argument('--database', required=True, help='database the backup was taken from')
    failed.add_argument('--reason', required=True,
                        help='short failure reason, never a path or a secret')
    stale = commands.add_parser(AlertEvent.BACKUP_STALE.value.name,
                                help=AlertEvent.BACKUP_STALE.value.title)
    stale.add_argument('--database', required=True, help='database of the newest good backup')
    stale.add_argument('--age-seconds', type=float, required=True,
                       help='seconds since the newest successful backup')
    stale.add_argument('--rpo-seconds', type=int, default=DEFAULT_BACKUP_RPO_SECONDS,
                       help=f'the RPO in seconds (default {DEFAULT_BACKUP_RPO_SECONDS})')
    disk = commands.add_parser(AlertEvent.DISK_HIGH.value.name, help=AlertEvent.DISK_HIGH.value.title)
    disk.add_argument('--host', required=True, help='host whose filesystem was measured')
    measured = disk.add_mutually_exclusive_group(required=True)
    measured.add_argument('--used-percent', type=float, help='used percentage of the filesystem')
    measured.add_argument('--path', help='a path on the filesystem to measure')
    disk.add_argument('--threshold-percent', type=float, default=DEFAULT_DISK_USAGE_PERCENT,
                      help=f'the alert threshold (default {DEFAULT_DISK_USAGE_PERCENT})')
    unhealthy = commands.add_parser(AlertEvent.CONTAINER_UNHEALTHY.value.name,
                                    help=AlertEvent.CONTAINER_UNHEALTHY.value.title)
    unhealthy.add_argument('--container', required=True, help='container whose health was read')
    unhealthy.add_argument('--health', default=DOCKER_UNHEALTHY,
                           choices=sorted(DOCKER_HEALTH_STATES),
                           help=f'the state Docker reported (default {DOCKER_UNHEALTHY})')
    drill = commands.add_parser(AlertEvent.RESTORE_DRILL_FAILED.value.name,
                                help=AlertEvent.RESTORE_DRILL_FAILED.value.title)
    drill.add_argument('--database', required=True, help='database the restore drill targeted')
    drill.add_argument('--reason', required=True,
                       help='short failure reason, never a path or a secret')
    for event in (AlertEvent.DEPLOY_FAILED, AlertEvent.DEPLOY_ROLLBACK_FAILED):
        deploy = commands.add_parser(event.value.name, help=event.value.title)
        deploy.add_argument('--environment', required=True, help='environment name, such as staging')
        deploy.add_argument('--release', required=True, help='release the run was moving to')
        deploy.add_argument('--phase', required=True, help='phase code the run stopped in')
        deploy.add_argument('--reason', required=True,
                            help='closed reason code, lowercase letters, digits and underscores')
    down = commands.add_parser(AlertEvent.SERVICE_DOWN.value.name, help=AlertEvent.SERVICE_DOWN.value.title)
    down.add_argument('--component', required=True, help='component code, such as shared_worker')
    down.add_argument('--state', required=True, choices=sorted(SERVICE_STATE_TEXT),
                      help='how the component is down')
    recovered = commands.add_parser(AlertEvent.SERVICE_RECOVERED.value.name,
                                    help=AlertEvent.SERVICE_RECOVERED.value.title)
    recovered.add_argument('--component', required=True, help='component code, such as shared_worker')
    tls = commands.add_parser(AlertEvent.TLS_EXPIRING.value.name, help=AlertEvent.TLS_EXPIRING.value.title)
    tls.add_argument('--host', required=True, help='address to connect to')
    tls.add_argument('--port', type=int, default=DEFAULT_TLS_PORT, help=f'TLS port (default {DEFAULT_TLS_PORT})')
    tls.add_argument('--server-name', help='name the certificate is verified for (default: --host)')
    tls.add_argument('--ca-file', help='CA bundle of a private certificate (default: the system store)')
    tls.add_argument('--min-days', type=int, default=DEFAULT_TLS_MIN_DAYS,
                     help=f'alert under this many days (default {DEFAULT_TLS_MIN_DAYS})')
    inodes = commands.add_parser(AlertEvent.INODES_HIGH.value.name, help=AlertEvent.INODES_HIGH.value.title)
    inodes.add_argument('--host', required=True, help='host whose filesystem is measured')
    inodes.add_argument('--path', required=True, help='a path on the filesystem to measure')
    inodes.add_argument('--threshold-percent', type=float, default=DEFAULT_INODE_USAGE_PERCENT,
                        help=f'the alert threshold (default {DEFAULT_INODE_USAGE_PERCENT})')
    connections = commands.add_parser(AlertEvent.DB_CONNECTIONS_HIGH.value.name,
                                      help=AlertEvent.DB_CONNECTIONS_HIGH.value.title)
    connections.add_argument('--host', required=True, help='name of the database server in the alert')
    connections.add_argument('--database', default=MAINTENANCE_DATABASE,
                             help=f'database to connect to (default {MAINTENANCE_DATABASE})')
    connections.add_argument('--threshold-percent', type=float, default=DEFAULT_DB_CONNECTIONS_PERCENT,
                             help=f'the alert threshold (default {DEFAULT_DB_CONNECTIONS_PERCENT})')
    tenant_parsers = []
    for event, default_seconds in ((AlertEvent.QUEUE_STUCK, DEFAULT_STUCK_SECONDS),
                                   (AlertEvent.CRON_STUCK, DEFAULT_STUCK_SECONDS),
                                   (AlertEvent.CHECKOUT_UNRESOLVED, DEFAULT_CHECKOUT_UNRESOLVED_SECONDS)):
        tenant_check = commands.add_parser(event.value.name, help=event.value.title)
        tenant_check.add_argument('--database', required=True, help='tenant database to inspect')
        tenant_check.add_argument('--max-age-seconds', type=int, default=default_seconds,
                                  help=f'age at which the work counts (default {default_seconds})')
        if event is AlertEvent.CHECKOUT_UNRESOLVED:
            tenant_check.add_argument('--window-seconds', type=int, default=DEFAULT_CHECKOUT_WINDOW_SECONDS,
                                      help='age after which a checkout is no longer counted '
                                           f'(default {DEFAULT_CHECKOUT_WINDOW_SECONDS})')
        tenant_parsers.append(tenant_check)
    budget = commands.add_parser(AlertEvent.SMS_BUDGET_HIGH.value.name, help=AlertEvent.SMS_BUDGET_HIGH.value.title)
    budget.add_argument('--database', required=True, help='tenant database to inspect')
    budget.add_argument('--purpose', required=True, choices=list(SMS_BUDGET_TEXT), help='which daily SMS budget')
    for database_check in (connections, *tenant_parsers, budget):
        database_check.add_argument('--psql', default=DEFAULT_PSQL, help='psql executable; PG* variables connect it')
    unbound = commands.add_parser(AlertEvent.DATABASE_UNBOUND.value.name,
                                  help=AlertEvent.DATABASE_UNBOUND.value.title)
    unbound.add_argument('--host', required=True, help='name of the database server in the alert')
    unbound.add_argument('--databases', required=True, type=lambda value: [name for name in value.split(',') if name],
                         help='comma-separated databases found granted and unbound')
    broken = commands.add_parser(AlertEvent.CHECK_FAILED.value.name, help=AlertEvent.CHECK_FAILED.value.title)
    broken.add_argument('--check', required=True, help='code of the check that could not run')
    broken.add_argument('--target', required=True, help='what it was checking')
    broken.add_argument('--reason', required=True, help='short failure reason, never a path or a secret')
    return parser


@dataclass(frozen=True)
class Outcome:
    """What one run did: its exit code, and whether at least one channel delivered the message.

    A caller that records "this was announced" (the host service-health timer) reads ``delivered``: with two channels
    and one down, the exit code is ``EXIT_DELIVERY_FAILED`` although the owner was told.
    """

    code: int
    delivered: bool = False
    # The check and target a timer repeats, the message the run built (None: the condition is clear), whether a ``gate``
    # held it back, and whether the database did not answer in time.
    check: tuple[str, str] | None = None
    message: AlertMessage | None = field(default=None, compare=False)
    suppressed: bool = False
    timed_out: bool = False


def dispatch(argv: list[str] | None = None, *, env: Mapping[str, str] | None = None,
             transports: Transports | None = None, now: datetime | None = None,
             probes: Probes | None = None,
             gate: Callable[[tuple[str, str], AlertMessage], bool] | None = None) -> Outcome:
    """Fire one event from the command line; JSON on stdout, never a credential.

    A ``gate`` is asked before a repeatable check's message is sent and returns False to hold it back (the caller has
    announced the same thing already); a held message exits like a delivered one.
    """
    args = build_parser().parse_args(argv)
    timestamp = now if now is not None else datetime.now(timezone.utc)
    try:
        # The channels are resolved before the event is evaluated, so a
        # misconfigured environment is refused on every run and not only on the
        # day the alert was needed.
        config = AlertConfig.from_environment(env if env is not None else os.environ)
        notifiers = config.build_notifier_set(transports)
        code = EXIT_OK
        key = _check_key(args)
        timed_out = False
        try:
            message = _message_for(args, probes if probes is not None else Probes(), timestamp)
        except CheckError as error:
            sys.stderr.write(f'alerts: {args.command} could not run: {error}\n')
            message = check_failed_message(check=_check_name(args), target=_check_target(args),
                                           reason=str(error), timestamp=timestamp)
            code = EXIT_CHECK_FAILED
            timed_out = isinstance(error, CheckTimeout)
        if message is None:
            _write_json({'event': args.command, 'alerted': False})
            return Outcome(EXIT_OK, check=key)
        if gate is not None and key is not None and not gate(key, message):
            _write_json({'event': args.command, 'alerted': False, 'suppressed': True})
            return Outcome(code, check=key, message=message, suppressed=True, timed_out=timed_out)
        report = notifiers.notify(message)
    except AlertError as error:
        sys.stderr.write(f'alerts: {error}\n')
        return Outcome(EXIT_REFUSED)

    _write_json(_report_payload(message, report, config))
    delivered = any(delivery.delivered for delivery in report.deliveries)
    try:
        report.raise_for_failures()
    except AlertDeliveryError as error:
        sys.stderr.write(f'alerts: {error}\n')
        return Outcome(EXIT_DELIVERY_FAILED, delivered, key, message, timed_out=timed_out)
    return Outcome(code, delivered, key, message, timed_out=timed_out)


def main(argv: list[str] | None = None, *, env: Mapping[str, str] | None = None,
         transports: Transports | None = None, now: datetime | None = None,
         probes: Probes | None = None) -> int:
    """The exit code of :func:`dispatch`: 0 done, 1 a channel failed, 2 refused, 3 a check could not run."""
    return dispatch(argv, env=env, transports=transports, now=now, probes=probes).code


if __name__ == '__main__':
    raise SystemExit(main())
