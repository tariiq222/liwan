/**
 * SQL: billing's own engine feeds the tenant of the subscription alias (`entitlement_state.source`; a tenant without a state
 * row is billing's). The periodic billing jobs select only these subscriptions: a tenant the billing source or the team feeds
 * has its entitlement and status written by that source, and the database refuses a billing write for it.
 */
export const billingFedSql = (subscription: string) =>
  `COALESCE((SELECT st.source FROM entitlement_state st WHERE st.control_tenant_id=${subscription}.tenant_id),'billing')='billing'`
