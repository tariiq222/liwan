# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Piped into `odoo-bin shell` on one restored tenant database before the host is rebuilt on it: refuse a database whose
installed LiwanOS modules are newer than the checkout this host runs. Older ones pass; the normal upgrade step raises them."""
import re
import sys

OK_MARKER = 'RESTORED_VERSION_OK'
REFUSED_PREFIX = 'RESTORED_VERSION_REFUSED '
MODULE_PREFIXES = ('liwan_', 'customer_')
VERSION_PATTERN = re.compile(r'\d+(\.\d+)+')


def parse_version(version):
    """The numeric components of an Odoo version such as ``19.0.1.10.0``, or None when it is not one."""
    if not isinstance(version, str) or not VERSION_PATTERN.fullmatch(version):
        return None
    return tuple(int(part) for part in version.split('.'))


def refusal(env, module):
    """The refusal line for one installed module, or an empty string when the checkout is at least as new."""
    installed = module.latest_version or 'none'
    manifest = env['ir.module.module'].get_module_info(module.name)
    checkout = manifest.get('version') if manifest else None
    line = f'{REFUSED_PREFIX}{module.name} installed={installed} checkout={checkout or "missing"}'
    if not manifest:
        return line
    installed_parts, checkout_parts = parse_version(module.latest_version), parse_version(checkout)
    if installed_parts is None or checkout_parts is None or installed_parts > checkout_parts:
        return line
    return ''


def main(env):
    installed = env['ir.module.module'].search([('state', '=', 'installed')], order='name')
    ours = installed.filtered(lambda module: module.name.startswith(MODULE_PREFIXES))
    refused = [line for line in (refusal(env, module) for module in ours) if line]
    for line in refused:
        sys.stdout.write(f'{line}\n')
    if not refused:
        sys.stdout.write(f'{OK_MARKER}\n')
    return int(bool(refused))


if __name__ == '__main__':
    sys.exit(main(globals()['env']))  # The Odoo shell injects this tenant's environment.
