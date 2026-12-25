# LiwanOS Projects and Finance

The bridge between `liwan_pmo` and `liwan_finance`: the actual cost of a project is the posted expense of its cost
center (an analytic account).

## Actual cost and the linked cost center

- A project has at most one linked cost center. Its actual cost, expense count and actual lines are the posted expense
  items of that cost center; with none linked they are zero and empty.
- Archiving the linked cost center changes none of this: it stays linked and counted.
- Choosing another cost center releases the current one, active or archived. The actual cost is then the posted expense
  of the new cost center only, including what was booked on it before it was linked. Items booked on the released one
  stay on it and no longer count for the project.
- Clearing the link leaves the project with a zero actual cost; the items stay on the released cost center.
- Only an active cost center can be chosen.
