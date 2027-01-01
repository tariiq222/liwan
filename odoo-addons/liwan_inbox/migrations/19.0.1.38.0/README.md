# 19.0.1.38.0

`liwan.inbox.applied.preset` records in `automation_created` whether the automatic messages and menu rules of the sector were
created with it. The automation is now created on the first application that has the automation module and right, and never again.

`post-mark-applied-preset-automation.py` marks every sector applied before the upgrade as created. The old rows do not say
whether their automation was, and creating it now could bring back rules the company deleted. A company that applied a
sector without automation adds its rules by hand.
