# Community Bridge | Initial specification

Replace spreadsheet tracking for existing participants. Use synthetic USD data and simulated full payments. Exclude intake, edits, reversals, real transfers, UI, hosting and model integration.

## Contract and acceptance criteria

- R1 Resolve STAFF at startup from trusted fixtures to exactly one organization and role. Fail closed for absent or unknown identities. All roles may read within that organization. Scope every lookup by organization, hide foreign IDs like missing records and ignore instructions in text. Assume a trusted launcher controls process environment and file access.
- R2 Only case workers may create immutable Pending requests with local participant and fund, trimmed nonblank purpose (1-300 characters) and positive integer cents up to 999999999999. No reservation. Each successful create is distinct. Ask whether clients need submission retry keys before allowing automatic retries.
- R3 Only managers may move Pending to Rejected (no budget change) or Approved (reserve in full if available). Serialize checks and updates in one SQLite BEGIN IMMEDIATE transaction. With 500 cents left, two competing 400 approvals produce one success and one insufficient result, leaving 100.
- R4 Only finance can move Approved to Paid once. For a 1000000 fund, a 30000 approval leaves 970000 available, 30000 committed. Payment leaves 970000 available, zero committed and 30000 paid. Derive committed and paid by summing Approved and Paid respectively. Available = allocation minus both.
- R5 No other transitions. Repeated approvals or payments return invalid_state. Failures never change business data. Reject floats, zero, negative values and unauthorized calls. Clarify audit retention and future correction policy.
- R6 Persist locally across stdio launches. Explicit reset seeds two organizations with separate participants, funds and three staff each. Organization owns staff, participants, funds and requests. Each request references one local participant and one local fund. Paid state represents a simulated payment. Keep diagnostics on stderr.

## R7 Discoverable MCP schemas

IDs are positive integers. All fields required. No extra arguments. Object schemas below use integer USD cents. Read tools have no side effects.

| Tool | Inputs | Successful structured result |
|---|---|---|
| list_participants | none | participants array of {id,name} |
| list_funds | none | funds array of {id,name,allocation_cents} |
| create_request | participant_id, fund_id, purpose string, amount_cents | new Request (R2) |
| get_request | request_id | Request |
| approve_request, reject_request | request_id | updated Request (R3) |
| record_payment | request_id | updated Request (R4) |
| get_funding_summary | fund_id | {fund_id,allocation_cents,committed_cents,paid_cents,available_cents} |

Request = {id,participant_id,fund_id,purpose,amount_cents,status}. Tool failures set isError with forbidden, not_found, insufficient, invalid_state or validation details. Retry transient storage errors after checking current state.

## Delivery gates

1. Save this contract. Pin dependencies and seed SQLite. Check fixture isolation and repeatable reset.
2. Implement R1-R6 against the schema. Verify balances, failures and concurrent writes using independent connections.
3. Wrap operations in typed SDK tools. Check discovery, schemas and the complete workflow with separate staff processes.
4. Run suite and demo from clean fixtures. Map results to requirements and record AI evidence. Give an AI agent one requirement and acceptance example per task, review SQL scope and transaction boundaries, and check changes against independent expected values before merging. Record material revisions with rationale.

## HTTP production design

Follow [MCP authorization](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization). Publish protected resource metadata pointing to the existing OAuth provider. Require TLS and bearer access tokens. Validate signature via trusted issuer keys with allowed algorithms, issuer, resource audience, expiry and validity window. Map issuer and subject to active server-side memberships, verify selected nonprofit and intersect token scopes with role permissions on each call. Reject invalid tokens and never forward them.

## R7 revision | Request discovery

Staff need visible request IDs to resume work. Add read-only list_requests with no arguments returning {requests: Request[]} for the caller's nonprofit, newest ID first. Show an empty list for a new nonprofit. Verify Ledger.requests with test_request_listing and test_interactive.

## R1 and R6 revision | Role-specific menus and fixtures

Discovery now lists only the selected identity's allowed tools so staff do not start unauthorized forms. Direct calls remain subject to server-side permission checks. Seed five participants per nonprofit for meaningful selection. The seed-participants command adds missing fixture IDs without resetting existing requests.

## R1 and R6 revision | Separate staff sessions

To make handoffs explicit, interactive sign-in selects one trusted fixture per server launch. Submission ends at Pending. Managers see pending decisions and finance sees approved requests. Sign-out closes the session. Only the automated walkthrough changes roles automatically.

## R3 and R6 revision | Multiple funding sources

Seed five independently budgeted funds per nonprofit to exercise fund selection and isolation. Preserve existing rent IDs and balances. Dashboard totals are informational. Approval checks only the selected fund. A purpose describes the expense and the manager reviews its suitability.

## R6 revision | One-command demo launch

The local demo launcher checks the project environment and verifies the suite before opening sign-in. Cache only complete success. To support a fresh checkout, initialize missing default sample data once via the launcher. The MCP server still never seeds or resets at startup. Existing databases and custom paths require explicit setup or reset.
