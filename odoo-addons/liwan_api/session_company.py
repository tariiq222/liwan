# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Server-owned session company selection and its validated socket projection."""

WORKING_COMPANY_KEY = 'liwan_working_company_id'
SOCKET_COMPANY_CONTEXT = 'liwan_socket_company_id'


def project_socket_company(session, user_id, company_id):
    """Carry an authorized selection into stock Websocket.new_env, without dirtying unchanged sessions.

    Only the authenticated selection endpoint calls this after checking membership.
    Stateless integrations keep their request-only selection and never save a projection.
    """
    if not session.can_save or session.uid != user_id:
        return
    context = session.context or {}
    if context.get(SOCKET_COMPANY_CONTEXT) != company_id:
        session.context = {**context, SOCKET_COMPANY_CONTEXT: company_id}


def socket_company_context(env, selected):
    """Pin one active membership; a revoked/archived selection falls back to the active home company.

    ``selected`` comes from a server session (subscribe) or its server-written
    projection (delivery), never the subscribe message's client context.
    """
    if not env.user.active or env.user._is_public():
        return None
    memberships = env['liwan.access.service']._liwan_membership_company_ids()
    company_id = selected if selected in memberships else env.user.company_id.id
    if company_id not in memberships:
        return None
    return {
        'allowed_company_ids': [company_id],
        'liwan_pinned_company_ids': [company_id],
        'liwan_capability_scope': None,
        'liwan_own_data_route': False,
    }
