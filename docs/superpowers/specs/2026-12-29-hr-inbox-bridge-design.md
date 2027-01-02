# HR and customer inbox bridge: design

Status: approved by the owner on 2026-12-29.

## Intent

A tenant that runs HR already records who works in which department and when. The customer inbox should not ask for
that a second time. With HR, an inbox team can follow an HR department, and an employee's working time comes from HR's
roster. Without HR the inbox behaves as it does today.

## Goals

- A team follows one HR department live: joiners enter, leavers exit, with manual exclude and manual extra members.
- With HR shifts, agents' working time is read from HR and changed only by HR, on request from the inbox.
- The inbox calls the receiving group «فريق» (English "team"), not «قسم».

## Non-goals and anti-goals

- No automatic granting of inbox permissions from HR. An HR move never opens customer conversations to someone by itself.
- The inbox never blocks an HR action.
- No second store of working time.
- Approved leave is not read for availability; the agent's manual status covers it.
- Employees do not raise their own schedule requests here. Company customer-answering hours stay inbox-owned.
- Department hours in the inbox are unchanged.

## Constraints

- R3: the link is a bridge addon `liwan_hr_inbox` (rank 5, `auto_install`, no model of its own, under 700 lines of
  Python outside tests and migrations, both sides' features checked on every route). Fields added to an existing model
  through `_inherit` are allowed. No import between the applications in Odoo or `apps/web`.
- No module requires another module.
- HR and inbox users and employees are distinct ids and are never merged. Mapping: `hr.employee.user_id`, unique per
  company; an employee may have no user.
- Every list envelope stays `{items, total}`.

## Approaches

| Approach | Trade-off |
| --- | --- |
| A. The team's stored member list is kept in step with HR (chosen) | Distribution and conversation visibility already read that list, so they do not change. Needs a sync on every HR or permission change. |
| B. Members computed on every read | No copy, but every reader of the member list, including the visibility record rule, must change. |

The owner left the technical choice to the coordinator; A is chosen.

## Which behaviour applies

| `inbox.team` | `hr.enabled` | `hr.shifts` | Result |
| --- | --- | --- | --- |
| off | any | any | Nothing from the bridge. One shared inbox, manual assignment. |
| on | off | any | Exactly as today. |
| on | on | off | Teams can follow an HR department. Shifts stay inbox-owned. |
| on | on | on | Teams can follow a department, and HR owns agents' working time. |

## Teams that follow an HR department

Owner decisions:

1. Members who receive are the department's employees who have a user account and may reply (the inbox reply
   permission). The others are shown on the team screen as "not receiving", each with the reason: no account, or no
   reply permission. One who later gets an account and the permission starts receiving without any manual step.
2. Each linked team has a switch "include sub-departments", on by default.
3. Saving a link to a department that has nobody who can reply (empty, or no eligible employee) is refused with a clear
   message. Manual extra members do not lift the refusal.
4. When a linked team later has no receiver, the inbox settings managers get a bell, and its messages are distributed
   to everyone who can reply until the team is fixed (what an empty team does today). HR is never blocked.
5. When someone leaves the team, their open conversations of that team follow the existing "unavailable agent" setting
   (`unavailable_release`: keep or release). Someone who can no longer reply at all (left the company, account
   disabled, permission removed) always has them released back to the team.

Coordinator defaults, approved by the owner with the design:

6. The link is made by `inbox.settings.manage`, who sees HR department names and employee names only, even without HR
   read permissions.
7. One department may feed several teams; a team follows at most one department.
8. An excluded person stays excluded even after leaving the department and coming back.
9. Manual extra members must be able to reply.
10. Unlinking, deleting or archiving the department in HR, or switching HR off, leaves the current members in place as
    an ordinary manual team. While HR is off the link is kept but not applied; switching HR back on resumes it. After a
    deletion or unlink there is no link left to resume.
11. HR department moves, departures and permission changes show in the team at once; the daily inbox maintenance pass
    repairs anything missed, including a change dated in the future whose date has arrived.

12. An existing team can be linked (owner decision). Members outside the department who can reply stay as "added by
    hand"; members who cannot reply are removed. A link never renames an existing team; a team created from a department
    takes its name once and does not follow later renames.

Team screen:

```text
Team: Complaints
Follows department: Complaints (from HR)     [x] include sub-departments
Receiving (3):      Sara, Fahd, Noura            [exclude]
Not receiving (2):  Khalid (no account), Reem (no reply permission)
Added by hand:      Majed                        [+ add]
```

Vendor support and the approval fence: the team member list is fenced (`member_ids` in `_liwan_approval_fields`).
The HR change (employee department, department parent) is the protected act: it is declared through the same fence on
the HR side, and the sync then writes as the system and never raises into an HR action.

The «فريق» wording covers the screens, locale strings and DESIGN.md lexicon, and the code too: the inbox `department`
model, routes, contracts and web folders are renamed to `team` in their own pull request before the bridge, so the
bridge is written against one name. Sequencing: the flow board work (PR 1580 and branch `inbox-flow-board`) is writing
inbox files, so the rename starts from `origin/main` only after its pull requests merge; no two writers own the same
files.

## Agents' working time from HR

Owner decision: with HR, an employee's working time belongs to HR. The inbox manager does not edit it; a change goes to
HR as a request and HR applies it.

HR owns an agent's working time when `hr.enabled`, `hr.shifts` and `inbox.team` are all included for the tenant and the
agent's user has an active employee record in the company. Ownership, department following and the sync follow
"included", as availability does today, so a read-only (unpaid) tenant does not flip back; only the writes (link,
request, apply, reject) need write access. Otherwise the inbox keeps its own shifts. This is about the agent, whether
or not their team follows a department.

The HR roster applies as it is (owner decision), including the company's default work week that HR gives every
employee. An agent with no inbox ranges, always in shift today, is then bound to that week. The inbox shifts setting
shows how many agents now follow HR and warns of this effect.

While HR owns it:

- The inbox reads the agent's shifts from HR's roster (planning rows and their work-time lines, in the calendar's
  timezone, breaks excluded). No planning row covering the local day means off shift. Nothing is copied.
- The existing `agent_shifts_enabled` setting still decides whether shifts count at all.
- Writing inbox shifts is refused (409 `shifts_managed_by_hr`); the editor is replaced by the week from HR (days and
  times only, read-only) and "request a change" («اطلب تغيير الدوام»).
- The bridge deletes inbox shift ranges of those agents at install and in the daily maintenance pass. The agent row and
  availability status stay. If HR shifts is later switched off, the inbox editor comes back empty (always in shift).
  There are no live tenants.

The request belongs to `liwan_hr` (HR has no fitting request today, and a bridge defines no model): new
`liwan.hr.shift.request` with company, employee, requester, start date, optional end date, required note, state
`pending` / `applied` / `rejected` / `withdrawn`, decider, decision time, rejection reason and resulting assignment.

- A request carries a start date, an optional end date and a required note; HR picks the schedule. Its dates, like those of a
  new assignment, are from 1900-01-01 to 2999-12-31.
- Vendor support raises no request (403 `support_cannot_decide`), since it could not withdraw one.
- An employee has at most one pending request (409 `shift_request_pending`).
- An applied request keeps the schedule HR picked, even after its assignment is deleted.
- HR reads with `hr.shifts.read`, applies (choosing a schedule) or rejects (with a reason) with `hr.shifts.manage`.
  Applying uses the same code as creating an assignment, with the same overlap refusal. A decided request cannot be
  decided again. Nobody applies their own; vendor support decides nothing.
- The requester, and nobody else, may withdraw a request while it is pending (owner decision 2027-01-01). It is no
  decision: no decider or time is recorded, nobody is notified, and it can no longer be decided.
- Company `hr.shifts.manage` holders get a bell on a new request, but not the requester nor the employee concerned. The requester sees its state on the agent's row.
- Applying or rejecting gives the requester a bell with the outcome and a rejection's reason (owner decision
  2027-01-01); vendor support gets none.
- For a requester without `hr.shifts.read` the outcome bell is the inbox's and opens that person's hours on the
  auto-reply board (`/inbox/rules?member=<user id>`); otherwise it is HR's bell.
- The requester needs `inbox.settings.manage` and sees only their own requests. They still read and may withdraw their own
  once HR no longer owns the person: an archived employee, or someone who no longer replies in the inbox.

## Four design checks

| Check | Answer |
| --- | --- |
| Options as settings | "Include sub-departments": per team, default on, changed by `inbox.settings.manage`, affects membership at once. Leaver conversations reuse `unavailable_release`. HR owning working time when HR shifts is on is a rule for every tenant; `agent_shifts_enabled` still says whether shifts count. |
| Links | One bridge `liwan_hr_inbox`. Department following needs `inbox.team` and `hr.enabled`; the shift part also needs `hr.shifts`. Each route checks what it uses. |
| Base and modules | The link is part of `inbox.team`, the request part of `hr.shifts`. Departments are HR base. Neither module requires the other. |
| Architecture and clean code | Request model and roster reading in `liwan_hr`; small seams in `liwan_inbox` where the bridge extends; link fields, sync, mapping and routes in the bridge; web cards in the inbox folder calling bridge routes only, HR request list in the HR folders. HR is the single source for department membership and working time. |

## Left to the planner and builder

- Roster reading and assignment creation live in HR controllers today and move into `liwan_hr` model methods first.

- Where the sync hooks sit, how the manual extras and exclusions are stored beside the member list, and the seam names.
- Screen layout on the existing team form and on the flow board's team card, without touching files the flow board
  work owns while it is open.
- The documented `sudo()` cases needed to read HR names and map users to employees for callers without HR rights.
