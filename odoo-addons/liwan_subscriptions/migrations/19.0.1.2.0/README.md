# 19.0.1.2.0

`liwan.subscription.charge` gains `autocharge_state`, `autocharge_reason` and `autocharge_tx_id`, and the hourly cron of the
automatic renewal charge is added. The columns, the index and the cron are created by the ordinary `-u` load. No row is filled:
only an invoice reported after the upgrade is charged automatically, so an invoice that is already open is never charged by
surprise.
