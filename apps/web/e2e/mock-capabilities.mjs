// The capabilities the isolated mock grants a request. A browser that carries the cookie
// `mock_caps=reader` is a read-only user: every manage / archive / grant capability is dropped, so
// e2e specs can check what a reader does not see. `mock_caps=no_payroll` drops every `hr.payroll.*` capability (an HR
// manager without payroll access). Without the cookie the session keeps them all.
// `mock_caps=no_sales_reports` drops `sales.reports.read` (a salesperson without the reports right).
// `mock_caps=no_refund` drops `payments.refund` (payments staff who read the online orders without recording refunds).
// `mock_caps=order_reader` keeps `payments.orders.read` as the only `payments.*` capability.
// `mock_caps=inbox_templates` and `mock_caps=inbox_flows` are the audit's limited Customer Messages roles: an agent
// keeps the conversation reads and gets exactly one area capability, never channel administration.
// `mock_caps=ops_desk` ADDS the staff reads of Operations, the Support Desk and Appointments to whichever identity the
// request already has (an opt-in grant for the audit's three staff screens, never a default change).
// `mock_caps=healthcare` ADDS the healthcare application for a manager of its settings and `mock_caps=healthcare_reader`
// for a patient reader, who sees those settings without changing them.
// `mock_caps=sales_subscriptions` ADDS the Subscriptions rights and feature a quotation's subscription terms need.
const WRITE = /\.(manage|archive|grant)$/
const PAYROLL = /^hr\.payroll\./
const INBOX_AGENT = /^inbox\.conversations\.(read|reply)$/
// What those three screens read: the request, monitoring and process lists; the ticket queue and its merge;
// the staff bookings and the types their filter offers.
const OPS_DESK_CAPABILITIES = [
  'operations.requests.read', 'operations.monitoring.read', 'operations.processes.manage',
  'helpdesk.tickets.read', 'helpdesk.requests.read', 'helpdesk.tickets.merge',
  'appointments.bookings.read',
]
// Their plan features; Operations is a base application and carries none.
const OPS_DESK_FEATURES = ['helpdesk.enabled', 'appointments.enabled']
const HEALTHCARE = { features: ['healthcare.enabled'], modules: ['liwan_healthcare'] }
const OPT_IN_GRANTS = {
  healthcare: { ...HEALTHCARE, capabilities: ['healthcare.patients.read', 'healthcare.settings.manage'] },
  healthcare_reader: { ...HEALTHCARE, capabilities: ['healthcare.patients.read'] },
  ops_desk: { capabilities: OPS_DESK_CAPABILITIES, features: OPS_DESK_FEATURES, modules: ['liwan_operations', 'liwan_helpdesk', 'liwan_appointments'] },
  sales_subscriptions: { capabilities: ['subscriptions.read', 'subscriptions.manage'], features: ['subscriptions.enabled'], modules: ['liwan_subscriptions'] },
}

/**
 * The opt-in grant `mock_caps=<name>` asks for: capabilities, plan features and modules added to the identity.
 * Null for every other request, so the default identity, its navigation and the permission specs stay as they are.
 */
export function optInGrantForRequest(cookieHeader) {
  const name = /(?:^|;\s*)mock_caps=(ops_desk|sales_subscriptions|healthcare|healthcare_reader)(?:;|$)/.exec(cookieHeader ?? '')?.[1]
  return name ? OPT_IN_GRANTS[name] : null
}

export function capabilitiesForRequest(cookieHeader, all) {
  const cookie = cookieHeader ?? ''
  const reader = /(?:^|;\s*)mock_caps=reader(?:;|$)/.test(cookie)
  const noPayroll = /(?:^|;\s*)mock_caps=no_payroll(?:;|$)/.test(cookie)
  const noSalesReports = /(?:^|;\s*)mock_caps=no_sales_reports(?:;|$)/.test(cookie)
  const noRefund = /(?:^|;\s*)mock_caps=no_refund(?:;|$)/.test(cookie)
  const orderReader = /(?:^|;\s*)mock_caps=order_reader(?:;|$)/.test(cookie)
  const inboxTemplates = /(?:^|;\s*)mock_caps=inbox_templates(?:;|$)/.test(cookie)
  const inboxFlows = /(?:^|;\s*)mock_caps=inbox_flows(?:;|$)/.test(cookie)
  const inboxAutomation = /(?:^|;\s*)mock_caps=inbox_automation(?:;|$)/.test(cookie)
  let kept = noPayroll ? all.filter(capability => !PAYROLL.test(capability)) : all
  if (noSalesReports) kept = kept.filter(capability => capability !== 'sales.reports.read')
  if (noRefund) kept = kept.filter(capability => capability !== 'payments.refund')
  if (orderReader) kept = kept.filter(capability => !capability.startsWith('payments.') || capability === 'payments.orders.read')
  if (inboxTemplates) {
    kept = kept.filter(capability => !capability.startsWith('inbox.') || INBOX_AGENT.test(capability) || capability === 'inbox.templates.manage')
  }
  if (inboxFlows) {
    kept = kept.filter(capability => !capability.startsWith('inbox.') || INBOX_AGENT.test(capability) || capability === 'inbox.flows.manage')
  }
  if (inboxAutomation) {
    kept = kept.filter(capability => !capability.startsWith('inbox.') || INBOX_AGENT.test(capability) || capability === 'inbox.automation.manage')
  }
  // The opt-in grant is added last, so it holds whether or not the request also carries a drop.
  const grant = optInGrantForRequest(cookie)
  if (grant) kept = [...new Set([...kept, ...grant.capabilities])]
  return reader ? kept.filter(capability => !WRITE.test(capability)) : kept
}

/** The sub-features the request says are switched off, from `mock_feature_off=<key>[,<key>]`. */
export function featuresOffForRequest(cookieHeader) {
  const match = /(?:^|;\s*)mock_feature_off=([^;]+)/.exec(cookieHeader ?? '')
  return match ? decodeURIComponent(match[1]).split(',').map(key => key.trim()).filter(Boolean) : []
}

