# Inbox auto-reply canvas (hybrid flow board)

Status: approved by the owner, 2026-12-29
Clickable mockup: a throwaway working file outside the repository (`.scratch/inbox-canvas/mockup.html`, tab "الهجين"); this document is the authority.

## Intent

The owner wants the auto-reply part of the customer messages app to be one board in the
style of n8n: every step of what happens to an incoming message is a node, and clicking
a node edits its settings inside the board. Today the same journey is spread over nine
pages. The inbox is the pilot. When the pattern is settled here it becomes a named
pattern in DESIGN.md and other applications adopt it, each as its own task. Later the
board is the place where a step can be run by an AI agent; that is out of scope now.

## Goals

- One page, `/inbox/rules`, shows and edits the whole incoming-message journey.
- Steps can be dragged anywhere on the board. Connections are drawn by the system and
  are always valid: no dangling step, no loop.
- Every field that exists today in the rule form, the working-hours page, the channel
  automatic messages and the department forms is editable from a panel inside the board.
- The tester runs on the board and lights the path a sample message would take.
- The board is a shared, documented UI pattern (DESIGN.md section plus Storybook story),
  not a one-page exception.

## Non-goals

- No change to how rules are evaluated. Order, `stop` and conditions keep their meaning.
- No free wiring and no branching inside a rule (model B in the mockup).
- No agent step type yet. The node-type list is open so one can be added later.
- No other application moves to the board in this work.
- Campaigns, templates, WhatsApp forms, catalog, reports and channel settings keep their
  pages.

## Anti-goals

- A second way to edit the same thing. The pages the board replaces are deleted, with
  their tests, stories and unused locale keys.
- A board that only works with a mouse on a wide screen.

## Approaches considered

| Approach | What it is | Why not / why |
| --- | --- | --- |
| A. Auto-arranged board | The system places every node; rules reorder by drag | Safe and works on a phone, but the owner wants to place steps himself |
| B. Free wiring | Any node connects to any node by hand | Needs a new rule engine that stores a graph, validation before save, and is hard on a phone |
| Hybrid (chosen) | Free placement, system-drawn connections, full settings in the board | Keeps the current engine; the only new stored fact is each node's position |

The owner chose the hybrid on 2026-12-29 after trying all three in the mockup.

## Design

### The board

Nodes, top to bottom in the default arrangement:

1. Start: a message arrives. Shows the selected channel.
2. Working hours, with the two automatic messages drawn as the engine sends them
   (`models/automation.py`): the away message goes out outside hours; the welcome
   message goes out on a new conversation (or after `welcome_idle_days`), inside hours
   and also outside hours when the away message is off or empty. Each node states its
   condition in words. On TikTok channels LiwanOS sends the away message but not the
   welcome; form responses get neither. A node that does not apply to the selected channel is
   not drawn: a TikTok channel shows no welcome part. TikTok itself shows that account's
   welcome when a chat opens, so it is edited inside the TikTok node, beside the suggested
   questions and chat prompts.
3. One group per rule, in evaluation order. A group holds three nodes in a row: when it
   runs, what it does, what happens after (`stop` or continue).
4. End: where a conversation lands when no rule moved it. A new conversation starts in
   the channel's own department (`inbound_service.py`), so the end node names that department with its members' avatars, and is the general
   inbox only when the channel has none.
   The channel's department is editable from the start node.
5. On resolve: the satisfaction survey.

Each rule group carries a department card in its top corner (the end side of its
header): the department's name and its members' avatars, or "no department" when the
rule moves nothing. The owner rejected separate department nodes joined by lines on
2026-12-29: the responsible department is read inside the rule's own rectangle.
Clicking the card opens that department's settings (name, members, own hours) in the
panel directly (owner, 2026-12-29). Which department a rule uses is chosen in the
rule's action tab; a rule with no department opens that tab from its empty card.
Departments are added and listed from the end node.

In the department's settings, turning on "own hours" shows the department's hours and,
under them, one switch "custom hours for members" that opens the member list, each
member with start and end times picked from dropdowns (owner, 2026-12-29: one
department can have members who each keep their own working time). A member without
separate hours follows the department; a department without own hours follows the
company. Both exist in the model today (`liwan.inbox.hours.range` with `department_id`
or `agent_id`), so this is a new place to edit them, not new storage. An agent has one
schedule, not one per department. When the tenant has HR, a member's working time is
HR's (owner decision 2026-12-29 in the modules split): the board then shows it
read-only with a "request a change" action, once the `liwan_hr_inbox` bridge exists.

Correction after planning (owner, 2026-12-29): member hours are shown as the engine has
them today. `agent_shifts_enabled` is one company-wide switch, an agent has one weekly
shift, an agent with no shift is always in shift, and shifts affect automatic distribution
only. A member does not inherit the team's hours; inheritance would be new engine behaviour
and is left to the `liwan_hr_inbox` bridge design.

Six more steps of the same journey are on the board (owner, 2026-12-29: all six). All
exist in the system today; the board is a new place to edit them.

| Node | Position | Edits | Today |
| --- | --- | --- | --- |
| Opportunity in sales | after start, per channel | `crm_opportunity_mode` (manual, automatic on first message) | channel settings; drawn only with CRM (`liwan_crm_inbox` bridge) |
| TikTok welcome, questions and chat prompts | after start, TikTok channels only | the welcome TikTok shows when a chat opens (text, 250 characters), suggested questions (max 3) and chat prompts (max 6), each with its on/off | channel shortcuts page, removed |
| Distribution | after the rules | `assignment_policy` (manual, round robin, fewest open) and `unavailable_release` | policy card in the app settings |
| First-reply alert | after the team inbox | `first_response_alert_minutes`, 0 is off | policy card |
| Auto-close | before the survey | `auto_close_hours`, 0 is never | policy card |
| New tag | inside the rule's action tab | create a tag while picking tags, for users with `inbox.settings.manage` | tags section |

The policy card keeps visibility and retention, and the tags section keeps add, rename
and delete; the options above leave those pages. A department's own distribution policy is
edited in the department's settings on the board.

A channel picker sits above the board. Rules with no channel show for every channel;
rules bound to another channel are hidden. Welcome, away and survey nodes show the
selected channel's messages, because those are stored per channel.

### Interaction

- Drag a node or a rule group to move it. "Arrange" puts everything back in a column.
- Click a node to open its settings in a panel inside the board. The panel has explicit
  Save and Cancel, and leaving with unsaved changes asks first (existing draft
  protection).
- A plus button on a connection adds a rule at that position as one unsaved draft.
  A rule is always one draft and one Save, whichever of its three nodes is open: the
  panel shows the three parts as tabs, with the name, the active switch and the channel
  in its header and delete in its footer. The server accepts only a whole valid rule,
  so nothing is written until the draft has a condition and at least one action.
  `?node=new&after=<rule id>` is the create link and replaces `/inbox/rules/new`.
- Moving a node and reordering by port are written at once,
  with no Save step. While a panel holds unsaved changes these drags ask first, like
  leaving the page. The reorder call sends every rule of the company, including the
  ones the channel picker hides.
- Dragging from a rule's lower port onto another rule places that rule right after it.
  This calls the existing reorder endpoint; the wires are redrawn from the new order.
- Pan by dragging the background, zoom with the buttons or pinch.
- The tester keeps today's three modes (text, chosen option, form submission with
  answers) and the channel. It runs at the current time by default and offers a date
  and time picker, sent as the endpoint's existing `at`; there is no inside/outside
  switch because the engine derives it from the department's hours. Matched nodes are
  highlighted.
- Keyboard: nodes are focusable in evaluation order, Enter opens the panel, and reorder
  has move-up and move-down actions in the panel so nothing depends on dragging.
- Below 768px the board ignores saved positions and shows the column arrangement; the
  panel opens full width.

### Links and navigation

- `/inbox/rules` is the board. `?node=<key>` selects a node and opens its panel
  (`rule-12.when`, `hours`, `welcome`, `away`, `department-4`, `general`, `survey`), so direct
  links, refresh and back keep working. `?channel=<id>` keeps the picked channel.
- Removed pages: `/inbox/rules/new`, `/inbox/rules/[id]`,
  `/settings/apps/inbox/working-hours`, `/settings/apps/inbox/auto-messages/[id]`,
  `/settings/apps/inbox/channels/[id]/automation`,
  `/settings/apps/inbox/departments/new`, `/settings/apps/inbox/departments/[id]/edit`,
  `/settings/apps/inbox/channels/[id]/shortcuts`,
  and the separate tester card. Places that linked to them link to the board with the
  matching `?node=`.

### Who sees and edits what (coordinator's call, from R10 and the capability rules)

The board is the inbox's "message journey" page and opens with `inbox.enabled`, not
only with `inbox.automation`, because company hours and departments are used without
automation and their own pages are removed. Each node follows its own feature and
capability, on the server as today: rule groups and the tester need `inbox.automation`
and `inbox.automation.manage`; departments need `inbox.settings.manage`; working hours
keep their current gate until the modules split moves them. A node whose feature is
off is not drawn. The board opens for a user who holds any of `inbox.automation.manage`,
`inbox.settings.manage` or `inbox.channels.manage`, and those users may write node
positions. A user who can read a node's data but not manage it sees a read-only panel and
cannot drag that node; where the read route itself needs the manage capability, the node is
a locked title with no panel.

### Backend

The API already covers rules (list, create, read, update, delete, reorder, test),
company and department working hours, channel automatic messages and departments. The
one addition is the position of each node, shared by the whole company so every
manager sees the same drawing. Storage shape is the planner's call under the clean
schema rules (typed coordinates, no JSON blob); positions are layout only and never
affect evaluation. A rule without a stored position is placed by the default
arrangement.

### Shared component

A flow-board component in the shared UI layer (`packages/ui`): pan and zoom, absolute
nodes, system-drawn connectors, ports, a slot for node content and a slot for the side
panel. It knows nothing about the inbox (UI1). It gets a Storybook story and a section
in DESIGN.md that names the pattern and states when a page uses it: a page that shows
what the system does automatically, step by step. It is written in the repo with no
new dependency (coordinator's call: the wiring is system-drawn, so a graph library
would bring more than is used; a dependency would also need approval under
`docs/UPDATE_POLICY.md`). The healthcare price flow is expected to reuse it.

## The four design checks

| Check | Answer |
| --- | --- |
| Options as settings | Nothing new varies between companies. The board edits settings that already exist (rules, hours, automatic messages, departments). Node positions are layout, per company. |
| Links between applications | One: the opportunity node belongs to the `liwan_crm_inbox` bridge and is drawn through the bridge's web slot only when both features are on (R3); the inbox board imports nothing from CRM. Otherwise none. Everything is inside `liwan_inbox` and the inbox folders of `apps/web`; the shared board lives in `packages/ui`. |
| Base and modules | Nodes follow the module that owns them, per the split approved on 2026-12-29: rule groups and the tester need `inbox.automation`; working hours and departments need `inbox.team`. A node whose module is off is not drawn and its endpoints stay gated on the server. With `inbox.automation` off the page still opens for the other nodes; company hours work without automation only after the modules split. |
| Architecture and clean code | Board component in `packages/ui`; inbox node content and panels in the inbox component folder; position storage in `liwan_inbox`. Replaced pages are deleted, not kept beside the board. A new node type is one content component plus one panel, with no change to the board. |

## One pattern (owner decision 2026-12-29)

The hybrid board is the single flow pattern of the whole system; the experience must
be the same everywhere. It replaces `SharedFlowTree` (`packages/ui`, decided
2026-12-28, not used by any page yet): that component, its story, its tests and its
DESIGN.md text are removed when the board lands, and the healthcare price flow is
designed on the board. DESIGN.md section 5 gains the board and its docked settings
panel as a named pattern in place of the `SharedFlowTree` exception. Order: the
customer messages app first; other pages follow, each as its own task, after the inbox
board is settled.

## Teams and HR departments (owner decision 2026-12-29, built later)

A team and an HR department are different things, but a team can follow a department.
With HR on, "new team" offers "from an HR department": the team takes the department's
name and members and stays linked. The link is live: an employee who joins the
department joins the team, one who leaves it leaves the team. A manager can exclude a
department member from the team and add members from outside the department. A team
with no department stays possible, and without HR teams are created by hand as today.
This belongs to the `liwan_hr_inbox` bridge (the same bridge that carries a member's
working time from HR) and is its own task after the board; the board's team panel
leaves a slot for it.

## Wording (owner decision 2026-12-29)

In the customer messages app the group that receives conversations is called «فريق»
(team), not «قسم» (department): «قسم» is the HR department, helpdesk already says
«فريق», and the planned module is `inbox.team`. The end node is «الصندوق العام». The
change covers every inbox string and goes into the DESIGN.md lexicon. This document
still says "department" where it names today's model and fields
(`liwan.inbox.department`); renaming the model belongs to the modules split.

## Dependencies and order

- `inbox.team` is not on `main` yet; the gates above describe `main` as it is.
- The base-and-modules split of `liwan_inbox` is in progress in another session and
  touches the same pages and settings. This work starts from `main` after that split is
  merged, or is coordinated with that session so the two do not edit the same files.
- Agent steps come later as a new node type and are a separate design.

## Left to the planner

- Storage shape and endpoint for node positions, with migration and version bump.
- Split into parts: shared board with story and DESIGN.md section; position storage
  and API; inbox board page with panels; removal of the replaced pages and links.
- Which module owns the welcome, away and survey messages after the split.
- Test plan: unit tests for the board, e2e for edit, reorder, tester, deep link, module
  gating and the phone layout.
