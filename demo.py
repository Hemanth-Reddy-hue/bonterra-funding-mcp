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
        assert len(tools) == 8 and all(t.outputSchema for t in tools)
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
    print("Local MCP demo | Enter q at any prompt to exit")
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
                    print(f"  [{pid}] {name}")
                for fid, name in sources.items():
                    print(f"\nFund [{fid}] {name}")
                    await dashboard(case, fid)
                choice = ask(
                    "\n1 New request   2 Open request by ID   3 Refresh   q Exit\n> ",
                    {"1", "2", "3"},
                )
                if choice == "3":
                    continue
                if choice == "1":
                    pid = int(ask("Participant ID: ", set(map(str, names))))
                    fid = int(ask("Fund ID: ", set(map(str, sources))))
                    purpose = ask("Purpose: ")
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
                    raw = ask("Request ID: ")
                    if not re.fullmatch(r"[1-9][0-9]{0,18}", raw) or int(raw) >= 2**63:
                        print("Enter a positive request ID.")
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
