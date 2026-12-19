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

Choose a local demo identity at startup. Each sign-in launches one staff session. Press **s** at home to sign out or **q** to exit. Saved requests persist across restarts.

| Sign-in choice | Home option 1 |
|---|---|
| 1 Case worker | Choose participant and fund IDs, enter purpose and dollars, then confirm with y. Submission ends at Pending. |
| 2 Program manager | Pick a pending request ID. Use a to approve or r to reject, then confirm. |
| 3 Finance staff | Pick an approved request ID and use p to record a simulated full payment, then confirm. |

All roles can use **2** to list all requests with labeled fields and return directly to the menu, **3** to refresh and **4** for the current role's MCP tools. Enter accepts a single displayed ID. Use **b** to go back and **h** for help. Add `--org haven` for Harbor Haven.

For the reproducible walkthrough run `.venv\Scripts\python demo.py --auto`. Each automated demo creates a new $300 request, so reset first to reproduce the original balance. The demo discovers tools, checks denial of a forged role, then starts separate case worker, manager and finance sessions. After a fresh reset expect Paid, 970000 available, 30000 paid and 0 committed in cents.

To start one stdio server for an MCP client, use the following command. It waits for protocol input.

```powershell
$env:STAFF = "bridge_case"
.venv\Scripts\python server.py
```

Use bridge_case, bridge_manager, bridge_finance or the corresponding haven_case, haven_manager, haven_finance. Each organization has five participants and separate Rent, Medical, Transportation, Utilities and Emergency budgets. Run `.venv\Scripts\python funding.py seed-funds` to upgrade an existing database without clearing requests. The dashboard total combines balances for reporting only. A request can use just one fund. To add missing participants to an existing exercise database without clearing requests, run `.venv\Scripts\python funding.py seed-participants`. The launcher and database must be trusted. Anyone who controls them can impersonate staff.

## Verification map

| ID | Implementation | Tests in test_funding.py and test_contract.py (omit test_ prefix) |
|---|---|---|
| R1 | identity, role checks, tenant queries | permissions, isolation, role_discovery, read_scope, startup_rejects_identity |
| R2 | NewRequest, Ledger.create | amount, inputs, missing_field, invalid_ids, live_contract |
| R3 | Ledger.transition and summary | transition_matrix, exact_limit, concurrent, process_races, exact_boundaries_and_fund_separation, independent_funds |
| R4 | Approved to Paid transition | lifecycle, transition_matrix, process_races |
| R5 | execute transaction and schemas | rollback_after_update, live_contract, transition_matrix |
| R6 | reset, connect, main | participant_seed, stdio_and_setup, no_implicit_setup, terminal_recovery, separate_sign_ins, upgrade_funds, nonrent_console |
| R7 | discover, call, demo client | mcp, live_contract, interactive, explorer, role_discovery |

SQLite acquires the writer lock before checking status and funds. Synchronized threads and separate MCP processes compete for 500 cents with two 400-cent approvals. Exactly one succeeds. The process test also races duplicate approvals, approval against rejection and duplicate payments. The rollback test forces a database error after each type of update and compares the complete database before and after.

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

The original implementation session took about 5.5 minutes. The earlier walkthrough and later revisions were not fully timed. Total active time is unknown.

During initial development a lint change removed SQLite Row.keys(), breaking 16 tests. Converting the row to a dictionary fixed the lookup. The verification run below includes the regression checks.

Windows / Python 3.11.0 verification on 2026-12-19 took about three minutes of review and test development in this pass. After the sign-in change, 125 tests passed in 34.62 seconds and the separate-launch handoff test passed in 7.82 seconds (126 total), including 72 role/state/action combinations across two nonprofits. All 36 installed package versions matched requirements.txt. Ruff and pip check passed. After adding read-only history checks for each role, 129 tests passed in 47.40 seconds. With five funds per nonprofit, 133 tests passed in 51.55 seconds. No suite checks were skipped. Other operating systems and production integrations were not tested.
