import argparse
import asyncio
import os
import re
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


@asynccontextmanager
async def client(role, org="bridge"):
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(Path(__file__).with_name("server.py"))],
        env={
            "STAFF": org + "_" + role,
            "FUND_DB": os.getenv("FUND_DB", "funding.sqlite3"),
        },
    )
    async with stdio_client(params) as streams, ClientSession(*streams) as session:
        await session.initialize()
        yield session


async def invoke(session, name, *, quiet=False, **args):
    result = await session.call_tool(name, args)
    if result.isError:
        raise RuntimeError(result.content[0].text)
    if not quiet:
        print(name, result.structuredContent)
    return result.structuredContent


async def demo():
    async with client("case") as case:
        tools = (await case.list_tools()).tools
        print("Discovered", [t.name for t in tools])
        assert "list_requests" in {t.name for t in tools} and all(
            t.outputSchema for t in tools
        )
        person = (await invoke(case, "list_participants"))["participants"][0]
        fund = (await invoke(case, "list_funds"))["funds"][0]
        data = {
            "fund_id": fund["id"],
            "participant_id": person["id"],
            "purpose": "Rent",
            "amount_cents": 30000,
        }
        assert (
            await case.call_tool("create_request", dict(data, role="manager"))
        ).isError
        row = await invoke(case, "create_request", **data)
        key = {"request_id": row["id"]}
        assert row["status"] == "Pending"
        assert (await case.call_tool("approve_request", key)).isError
    async with client("manager") as manager:
        approved = await invoke(manager, "approve_request", **key)
        assert approved["status"] == "Approved"
    async with client("finance") as finance:
        await invoke(finance, "record_payment", **key)
        final = await invoke(finance, "get_request", **key)
        assert final["status"] == "Paid"
        return await invoke(finance, "get_funding_summary", fund_id=fund["id"])


def money(cents):
    return f"${cents // 100:,}.{cents % 100:02d}"


def ask(prompt, choices=None):
    while True:
        answer = input(prompt).strip()
        if answer.lower() == "q":
            raise EOFError
        if choices is None or answer in choices:
            return answer
        print("Choose one of the displayed options.")


def read_amount():
    while True:
        raw = ask("Amount in USD (for example 125.50): ")
        if re.fullmatch(r"[0-9]{1,10}(?:[.][0-9]{1,2})?", raw):
            dollars, _, fraction = raw.partition(".")
            cents = int(dollars) * 100 + int(fraction.ljust(2, "0"))
            if cents:
                return cents
        print("Enter a positive dollar amount with at most two decimal places.")


async def dashboard(case, fund_id):
    data = await invoke(case, "get_funding_summary", quiet=True, fund_id=fund_id)
    print(
        " | ".join(
            f"{label.title()} {money(data[label + '_cents'])}"
            for label in ("allocation", "committed", "paid", "available")
        )
    )


async def interactive(org):
    print("Community Bridge" if org == "bridge" else "Harbor Haven")
    print("""Emergency assistance | Local MCP demo

How it works
  1. As a case worker, choose a participant (who needs help) and a fund
     (where the money comes from). Enter a purpose and a USD amount.
  2. As a manager, approve to reserve money or reject to leave it available.
  3. As finance staff, record a simulated payment for the full approved amount.
     The demo switches roles automatically. Paid and rejected requests are final.

Allocation = total budget   Committed = reserved for approved requests
Paid = already paid         Available = allocation minus committed and paid

Type a menu option and press Enter. Use the labeled IDs below when prompted.
Enter b at a decision to return to the menu or q at any prompt to exit.""")
    async with client("case", org) as case:
        await case.list_tools()
        people = (await invoke(case, "list_participants", quiet=True))["participants"]
        funds = (await invoke(case, "list_funds", quiet=True))["funds"]
        names = {p["id"]: p["name"] for p in people}
        sources = {f["id"]: f["name"] for f in funds}
        while True:
            try:
                print("\nParticipants")
                for pid, name in names.items():
                    print(f"  Participant ID {pid} | {name}")
                for fid, name in sources.items():
                    print(f"\nFund ID {fid} | {name}")
                    await dashboard(case, fid)
                rows = (await invoke(case, "list_requests", quiet=True))["requests"]
                print("\nSaved requests (newest first)")
                if not rows:
                    print("  No requests yet. Choose 1 to create your first request.")
                for item in rows:
                    print(
                        f"  Request ID {item['id']} | {item['status']} | "
                        f"{names[item['participant_id']]} | {sources[item['fund_id']]} | "
                        f"{money(item['amount_cents'])} | {item['purpose']!a}"
                    )
                choice = ask(
                    "\n1  Create a new assistance request\n2  View or continue a saved request\n"
                    "3  Refresh balances and requests\nq  Exit\nChoose an option: ",
                    {"1", "2", "3"},
                )
                if choice == "3":
                    continue
                if choice == "1":
                    pid = int(ask("Participant ID: ", set(map(str, names))))
                    fid = int(ask("Fund ID: ", set(map(str, sources))))
                    purpose = ask("Purpose (e.g. December rent): ")
                    while not 1 <= len(purpose) <= 300:
                        purpose = ask("Enter a purpose of 1-300 characters: ")
                    amount = read_amount()
                    print(
                        f"\n{names[pid]} | {sources[fid]} | {purpose} | {money(amount)}"
                    )
                    if ask("Submit as case worker? [y/N] ").lower() != "y":
                        continue
                    row = await invoke(
                        case,
                        "create_request",
                        quiet=True,
                        participant_id=pid,
                        fund_id=fid,
                        purpose=purpose,
                        amount_cents=amount,
                    )
                else:
                    if not rows:
                        continue
                    raw = ask("Request ID from the saved list (b to go back): ")
                    if raw.lower() == "b":
                        continue
                    if raw not in {str(item["id"]) for item in rows}:
                        print("Choose a request ID from the saved list.")
                        continue
                    row = await invoke(
                        case, "get_request", quiet=True, request_id=int(raw)
                    )
                while True:
                    print(
                        f"\nRequest #{row['id']} | {row['status']} | {money(row['amount_cents'])}"
                    )
                    print(
                        f"{names[row['participant_id']]} | {sources[row['fund_id']]} | {row['purpose']!a}"
                    )
                    await dashboard(case, row["fund_id"])
                    if row["status"] == "Pending":
                        action = ask(
                            "Manager: [a] Approve   [r] Reject   [b] Back\n> ",
                            {"a", "r", "b"},
                        )
                        if action == "b":
                            break
                        role, tool = (
                            "manager",
                            "approve_request" if action == "a" else "reject_request",
                        )
                    elif row["status"] == "Approved":
                        if (
                            ask(
                                "Finance: [p] Record full simulated payment   [b] Back\n> ",
                                {"p", "b"},
                            )
                            == "b"
                        ):
                            break
                        role, tool = "finance", "record_payment"
                    else:
                        break
                    async with client(role, org) as staff:
                        row = await invoke(
                            staff, tool, quiet=True, request_id=row["id"]
                        )
            except RuntimeError as exc:
                print(f"Operation failed: {exc}")
            except EOFError:
                return


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Emergency assistance MCP client")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--auto", action="store_true", help="Run the scripted $300 example"
    )
    modes.add_argument("--org", choices=["bridge", "haven"], default="bridge")
    args = parser.parse_args()
    if not Path(os.getenv("FUND_DB", "funding.sqlite3")).is_file():
        parser.error("Database missing. Run python funding.py reset to initialize it.")
    try:
        asyncio.run(demo() if args.auto else interactive(args.org))
    except KeyboardInterrupt:
        print("Demo closed.")
