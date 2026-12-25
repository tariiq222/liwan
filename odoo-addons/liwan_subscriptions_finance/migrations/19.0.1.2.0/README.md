# 19.0.1.2.0

`liwan.subscription` gains `billing_visited_at` and a partial index on it. The ordinary `-u` load creates the empty column and no
row is filled: a subscription that was never visited takes its turn first, so the next hourly run stamps every subscription
it is responsible for.
