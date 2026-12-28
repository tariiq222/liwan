Adds the private support visit model, unique spent-entry constraint and dedicated tenant support serialization revision (default zero). No existing visit rows or data need conversion. Apply after 19.0.1.19.0 in the owner-approved local identity composition; no production migration is authorized.

Also adds `liwan.support.visit.audit`: a private immutable visit foreign key plus a typed model/id reference
to the owning audit event, unique per event. It duplicates no identity or event payload and grants no ACL.
Existing audit events are not backfilled: no verified historical visit evidence exists for them. Finance,
HR and foundation audit schemas are unchanged; their private loggers link new verified support-request
events atomically through the platform helper.
