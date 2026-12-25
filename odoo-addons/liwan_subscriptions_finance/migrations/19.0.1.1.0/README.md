# 19.0.1.1.0

`liwan.subscription.charge` gains `liwan_clock_resumes_on` and `liwan_suspension_resumes_on`. The ordinary `-u` load creates the
empty columns and no row is filled: the next hourly run pauses the clock of every unpaid invoice that a cheque in collection covers,
from that day on.
