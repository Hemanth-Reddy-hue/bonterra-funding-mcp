# Community Bridge emergency assistance

A local Python MCP server for nonprofit staff. [Initial specification and plan](SPEC.md) were saved in ef60146 before coding. See the R7 revision for request discovery.

## Run from the repository root (PowerShell, Python 3.11)

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m pip check
.venv\Scripts\python funding.py reset
.venv\Scripts\python -m pytest -q
.venv\Scripts\python demo.py
```

Reset replaces the exercise tables in funding.sqlite3. Use FUND_DB to select a dedicated file. Stop clients before resetting. Tests use temporary databases.
### Using the terminal

- **1 New request** walks you through submission, approval or rejection, and simulated payment. Press Enter to accept a single displayed ID. Enter dollars, review the details and confirm with y. Choose a to approve, r to reject or p to pay. The client selects the correct fixture for each action.
- **2 View or continue** shows all saved requests. Select an ID to inspect it or finish the next step. **3 Refresh** reloads balances and recent requests.
- **4 MCP tool explorer** lets you pick a role. All roles see five read tools. Only case workers see create (6), managers see approve and reject (7 and 8), and finance sees payment (9). Inputs use dollars and JSON results use cents. Direct calls to unauthorized tools are also denied. Confirmed changes persist in the same database as guided mode.
- **b** goes back, **h** shows help at home and **q** exits. Use `.venv\Scripts\python demo.py --org haven` to practice with the second nonprofit.
For the reproducible walkthrough run `.venv\Scripts\python demo.py --auto`. Each automated demo creates a new $300 request, so reset first to reproduce the original balance. The demo discovers tools, checks denial of a forged role, then starts separate case worker, manager and finance sessions. After a fresh reset expect Paid, 970000 available, 30000 paid and 0 committed in cents.

To start one stdio server for an MCP client, use the following command. It waits for protocol input.

```powershell
$env:STAFF = "bridge_case"
.venv\Scripts\python server.py
```

Use bridge_case, bridge_manager, bridge_finance or the corresponding haven_case, haven_manager, haven_finance. Each organization has a rent fund and five synthetic participants. To add missing participants to an existing exercise database without clearing requests, run `.venv\Scripts\python funding.py seed-participants`. The launcher and database must be trusted. Anyone who controls them can impersonate staff.

## Verification map

| Requirement | Implementation | Tests in test_funding.py (test_ prefix) |
|---|---|---|
| R1 | funding.identity, Ledger.lookup and role checks | permissions, isolation |
| R2 | server.NewRequest, Ledger.create | inputs, amount, lifecycle |
| R3 | Ledger.transition, summary | exact_limit, reject_reset, concurrent |
| R4 | Ledger.transition, summary | lifecycle, concurrent |
| R5 | server.execute transaction context | lifecycle, reject_reset, inputs |
| R6 | funding.reset, connect, server.main | reject_reset, mcp, interactive, explorer |
| R7 | server.TOOLS, discover, call, demo.py | mcp, interactive, explorer |

Two synchronized workers open independent database connections. SQLite serializes writers before the status and balance reads. The first approval commits before the next can check funds. The test expects exactly one of two 400-cent requests to succeed with 500 cents left. It also races two payments on one approval and checks the totals.

## How I used Codex

- **Understanding the problem.** I first used Codex to work through the assignment and understand each staff role. Together we sketched a basic state diagram. I then refined it to show when money is reserved, paid or left untouched. The assignment's $300 example helped me check that payment keeps the available balance at $9,700.
- **Writing the code.** I used Codex to implement the MCP tools, role checks and SQLite transactions. The demo verified that a case worker could submit a request but could not approve it, and that the manager and finance staff could complete the workflow.
- **Writing automated tests.** I used Codex to write tests for invalid requests, permissions, duplicate payments and competing approvals. For example, with 500 cents available, only one of two simultaneous 400-cent approvals succeeded, leaving 100 cents.

```mermaid
stateDiagram-v2
    [*] --> Pending : Submit without reserving funds
    Pending --> Approved : Reserve full amount
    Pending --> Rejected : Leave balance unchanged
    Approved --> Paid : Move committed amount to paid
```

## Delivery notes

Local simulated USD only. No OAuth runtime or remote transport. A create retry can submit a second request. Next priorities are business agreement on submission keys and audit retention, followed by integration with the production identity provider described in the specification.

Verification on Windows with Python 3.11.0 took place during approximately 5.5 minutes of implementation-session work including specification, AI interaction and testing. The earlier assignment walkthrough was untimed, so total active time is unknown.

The initial 16 tests passed. A lint rewrite then removed SQLite Row.keys(), causing all 16 to fail in a clean environment. The traceback showed iteration returned values. Converting the row to a dictionary before dropping org corrected the lookup. Final clean-environment run passed 16/16 in 6.11 seconds. Ruff and pip check passed. Unknown STAFF exited 1. The standalone demo matched the expected balance. Other operating systems were not tested. After adding interactive mode, 18/18 tests passed, including both organizations and the approve/pay and reject paths. With request discovery and isolation checks, 19/19 passed. The suite passed 22/22 after adding role-specific MCP discovery and repeatable participant seeding (test_role_discovery and test_participant_seed).
