# The pod workflow

Date: 17 December 2026. Status: built. User guide: [docs/pod/panduan.md](../../pod/panduan.md) (Indonesian).

## Intent

Some delivery teams replace sprints with small pods: one business and one technical product developer, working on one bet at a time with a fixed appetite, through four gates. A client signs the direction and the acceptance, and every request outside the contract becomes a change request. Kemudi should make that way of working the easy one.

Not goals: being required for a go-live, sending messages to clients, numbers per person, an in-app team survey.

What would make it a failure even if it works: a gate that can be passed by dragging a card; a board that stops when the AI service is down; a client's documents reaching a model nobody approved; numbers people do not recognise.

## Approaches

1. **Configuration only**: columns, swimlanes and custom fields by hand. Rejected: limits per pod across projects, a clock that stops at the client, and gates cannot be expressed, and each project would drift.
2. **Everything in the orchestrator**: simplest to build. Rejected: the board would depend on Kemudi AI, and "AI off" has to be a normal state.
3. **Split by what must never stop** (built). `services/kemudi-back/kemudi_flow` owns the board: columns, lanes, pods, limits, bet fields, commits and pull requests. `apps/orchestrator/kemudi_ai/pods` owns decisions and numbers: gates, client answers, labels, change requests, clock, scorecard. The web app shows plain cards and a notice when the second does not answer.

## The parts

**Board (`kemudi_flow`, Django app).** Stages `intake, shaping, ready, building, review, client, live, reviewed, archived` map to a project's own statuses by id, so columns can be renamed. A cluster has pods; a project joins a cluster with some of its pods; each pod is a swimlane, plus Expedite. Limits (1 in Shaping, 1 in Building plus Waiting for review, 1 Expedite per cluster) count across the cluster's projects and are checked under a lock when a person starts work; the Delivery Manager goes over one with a reason that lands on the card. Setup is a transaction that can be previewed (run and rolled back), repeated and undone. Commits and pull requests move a card only between Ready, Building and Waiting for review and never refuse: the push already happened, so the card gets a line instead. 22 bet fields are ordinary Taiga custom fields; nothing about a bet is locked in.

**Decisions (`kemudi_ai/pods`).** Acts with the caller's own token, so Taiga decides what a person may see. Append-only rows for gates, client answers, labels and change request versions; evidence files are kept under their SHA-256, and those of a change request only open for people who may see the price. Changes to one project wait for each other. Every decision also writes one comment on the card, in the project's language: the card alone tells the story. Roles come from the cluster (Delivery Manager, Tech Anchor, the pods' pairs, the project's account manager), not from Taiga's admin flag; an admin stands in only while nobody holds the role.

**Numbers.** One calendar (Monday to Friday, 09:00 to 17:00 WIB, public holidays and collective leave from the joint decrees, editable per cluster). Between two events the first day is day 0; an appetite is spent by the day. The scorecard is computed from the cards' own history, so a correction on the board corrects the number.

**AI.** Off for a client project until its written permission is recorded, and only through model hosts the server lists as cleared for the data class (`KEMUDI_LLM_ROUTES`). The check runs before a run and again on every proxied call. A run has one project in front of it: other checkouts are removed first. Awak follows `.kemudi/policy.toml` from the repo's default branch; the same checker runs in the repo's CI, so the rules outlive Kemudi.

**Web.** A board per pod with one signal per card (amber: the pod acts today; red: it goes to the Delivery Manager or the account manager; nothing: nobody has to). Dragging a card over a gate opens the gate's form, and the form moves the card. The Flow page is the Delivery Manager's: what to decide now, which pod may pull, the next review's list, what the client still owes, and the monthly numbers.

## Choices worth knowing

| Question | Choice |
|---|---|
| When does the appetite end? | When G2 passes. Waiting for a release window is not work. |
| G0 passed but the pod is full | The card waits in Intake with G0 on record. |
| Appetite spent: back to which column? | Nothing moves by itself. The card turns red until the Delivery Manager reshapes, splits or stops it. Reshaping is a new G0 with a new appetite; it moves the card to Shaping and asks for G1 again. |
| A bet moved on without the client's signature | Red until it is signed, for the pod's business half. G2 cannot pass and Awak does not start. |
| What the client signed or tested before a reshape | Does not count: it was about another direction. Open questions are withdrawn. |
| "Approved with notes" | Counts for sign-off only when the notes are closed. |
| A signed change request: new card or the same? | The same card, label "in baseline, addendum n". One request keeps one history. |
| Work before the addendum | Only with a written interim approval, ten working days, never for government contracts. |
| Contract label on internal products | None needed; a named sponsor signs G1 and UAT. |
| Two people answer one gate | One decider per gate; somebody else may record it and the card names both. |
| Tech Anchor away | The Delivery Manager ticks for them and names the stand-in. |
| Merging Awak's work | Always a person, on the Git host. Kemudi's own Merge is off for pod projects: without a pull request there is no CI gate, no review and no time to measure. |
| How large may a pull request be? | 400 added plus deleted lines against the default branch, tests included, generated files and acceptance tests not. |
| Expedite and the pod's own bet | The clock of the bet keeps running. |
| Team pulse | Typed in as an average from a survey held elsewhere. In a small team an in-app survey cannot be anonymous. |

## Later

Sub-task cards for Awak, a reviewer model other than the coder's, filling the AGENTS.md line of G2 from Git, review times for hosts without webhooks, a map of contributors per module inside Kemudi.
