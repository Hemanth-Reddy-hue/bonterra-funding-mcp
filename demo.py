import argparse
import asyncio
import json
import os
import re
import sys
from contextlib import AsyncExitStack, asynccontextmanager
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


class Back(Exception):
    pass


def ask(prompt, choices=None, default=None):
    while True:
        answer = input(prompt).strip()
        if answer.lower() == "q":
            raise EOFError
        if answer.lower() == "b":
            raise Back
        if not answer and default is not None:
            answer = default
        if choices is None:
            return answer
        if answer.lower() in choices:
            return answer.lower()
        print("Choose one of the displayed options or press b to go back.")


def select(label, items):
    for key, name in items.items():
        print(f"  {label} ID {key} | {name}")
    if not items:
        print(f"No {label.lower()} records available.")
        raise Back
    ids = list(map(str, items))
    default = ids[0] if len(ids) == 1 else None
    hint = f" (Enter for {default})" if default else ""
    return int(ask(f"{label} ID{hint}: ", ids, default))


def confirm(message):
    return ask(f"{message} [y/N] ", ("y", "n"), "n") == "y"


def read_amount():
    while True:
        raw = ask("Amount in dollars (e.g. 125.50): ").removeprefix("$")
        if re.fullmatch(r"[0-9]{1,10}(?:[.][0-9]{1,2})?", raw):
            dollars, _, fraction = raw.partition(".")
            cents = int(dollars) * 100 + int(fraction.ljust(2, "0"))
            if cents:
                return cents
        print("Enter a positive dollar amount with at most two decimal places.")


ROLES = {
    "case": "Case worker",
    "manager": "Program manager",
    "finance": "Finance staff",
}
ORGS = {"bridge": "Community Bridge", "haven": "Harbor Haven"}
ACTIONS = {
    "approve_request": ("manager", "Approve and reserve"),
    "reject_request": ("manager", "Reject permanently without reserving"),
    "record_payment": ("finance", "Record a simulated payment of"),
}
ERRORS = {
    "forbidden": "This role cannot perform that action. No changes made.",
    "invalid_state": "This action is unavailable for the current request status.",
    "insufficient": "Insufficient funds. The request remains Pending.",
    "not_found": "Record not found in this nonprofit.",
    "storage_error": "Storage unavailable. Check the request before retrying.",
}
GUIDE = """
  Case worker      Submit a request. No money is reserved yet.
  Program manager  Approve to reserve the full amount, or reject.
  Finance staff    Record a simulated payment from the reserved money.

  Available = total allocation - committed (reserved) - paid.
  Guided mode switches staff accounts for you. Tool explorer lets you pick one.
  Type a choice and press Enter.  b Back   q Quit   h Help (home menu)
"""


def request_label(row, people, funds):
    return (
        f"{row['status']} | {money(row['amount_cents'])} | "
        f"{people[row['participant_id']]} | {funds[row['fund_id']]} | {row['purpose']!a}"
    )


def show_failure(exc):
    print(ERRORS.get(str(exc), f"Tool error: {exc}"))


class Console:
    def __init__(self, org, stack):
        self.org = org
        self.stack = stack
        self.sessions = {}

    async def session(self, role):
        if role not in self.sessions:
            print(f"Connecting as {ROLES[role]}...")
            self.sessions[role] = await self.stack.enter_async_context(
                client(role, self.org)
            )
        return self.sessions[role]

    async def call(self, role, tool, **args):
        return await invoke(await self.session(role), tool, quiet=True, **args)

    async def records(self, role, kind):
        return (await self.call(role, "list_" + kind))[kind]

    async def balances(self, role, fid):
        data = await self.call(role, "get_funding_summary", fund_id=fid)
        print(
            "  "
            + " | ".join(
                f"{label.title()} {money(data[label + '_cents'])}"
                for label in ("allocation", "committed", "paid", "available")
            )
        )
        return data["available_cents"]

    async def new_request(self, role):
        print("\nNew request  /  Choose who needs help and which fund to use.")
        pid = select("Participant", self.people)
        fid = select("Fund", self.funds)
        available = await self.balances(role, fid)
        purpose = ask("What is the assistance for? (e.g. December rent): ")
        while not 1 <= len(purpose) <= 300:
            purpose = ask("Enter a purpose of 1-300 characters: ")
        amount = read_amount()
        print(
            f"\nReview  | {self.people[pid]} | {self.funds[fid]} | {purpose!a} | {money(amount)}"
        )
        if amount > available:
            print(
                "This exceeds available funding. It can be submitted but cannot be approved now."
            )
        if not confirm("Submit this request? It cannot be edited later."):
            print("Cancelled. No request created.")
            raise Back
        return await self.call(
            role,
            "create_request",
            participant_id=pid,
            fund_id=fid,
            purpose=purpose,
            amount_cents=amount,
        )

    async def choose_request(self, role):
        rows = await self.records(role, "requests")
        if not rows:
            print("No requests yet. Create one as a case worker first.")
            raise Back
        return select(
            "Request",
            {r["id"]: request_label(r, self.people, self.funds) for r in rows},
        )

    async def change(self, role, tool, row):
        verb = ACTIONS[tool][1]
        amount = money(row["amount_cents"])
        if not confirm(f"{verb} {amount} for request #{row['id']}?"):
            print("Cancelled. No changes made.")
            raise Back
        return await self.call(role, tool, request_id=row["id"])

    async def guided(self, row):
        while True:
            print(
                f"\nRequest #{row['id']} | {request_label(row, self.people, self.funds)}"
            )
            await self.balances("case", row["fund_id"])
            if row["status"] == "Pending":
                print("No money reserved yet. Approval reserves the full amount.")
                decision = ask(
                    "Program manager   [a] Approve   [r] Reject   [b] Save for later\n> ",
                    ("a", "r"),
                )
                tool = "approve_request" if decision == "a" else "reject_request"
            elif row["status"] == "Approved":
                print("Funds reserved. Payment moves committed money to paid.")
                ask(
                    "Finance staff   [p] Record simulated payment   [b] Save for later\n> ",
                    ("p",),
                )
                tool = "record_payment"
            else:
                print("Complete. Available funding is unchanged by this final step.")
                return
            role = ACTIONS[tool][0]
            print(f"{ROLES[role]} / {tool}")
            row = await self.change(role, tool, row)

    async def explore(self):
        roles = dict(zip("123", ROLES))
        while True:
            try:
                print("\nMCP tool explorer  |  Choose a demo identity")
                for number, role in roles.items():
                    print(f"  {number}  {ROLES[role]}")
                role = roles[ask("Role number or b for home: ", roles)]
            except Back:
                return
            session = await self.session(role)
            # Keep the same shortcuts across roles even when discovery omits a tool.
            shortcuts = {
                "create_request": "6",
                "approve_request": "7",
                "reject_request": "8",
                "record_payment": "9",
            }
            tools = {
                shortcuts.get(t.name, str(i)): t
                for i, t in enumerate((await session.list_tools()).tools, 1)
            }
            while True:
                print(
                    f"\n{ORGS[self.org]}  /  {ROLES[role]}  /  {len(tools)} MCP tools"
                )
                for number, tool in tools.items():
                    print(f"{number:>2}  {tool.name:<21} {tool.description}")
                try:
                    key = ask(
                        "Tool number or b to change role: ",
                        set(tools) | set(shortcuts.values()),
                    )
                except Back:
                    break
                if key not in tools:
                    print(ERRORS["forbidden"])
                    continue
                try:
                    name = tools[key].name
                    print(f"\n{ROLES[role]} / {name}")
                    result = await self.run_tool(role, name)
                    print(json.dumps(result, indent=2))
                except Back:
                    continue
                except RuntimeError as exc:
                    show_failure(exc)

    async def run_tool(self, role, name):
        if name.startswith("list_"):
            return await self.call(role, name)
        if name == "get_funding_summary":
            return await self.call(role, name, fund_id=select("Fund", self.funds))
        if name == "create_request":
            return await self.new_request(role)
        rid = await self.choose_request(role)
        row = await self.call(role, "get_request", request_id=rid)
        if name == "get_request":
            return row
        return await self.change(role, name, row)

    async def home(self):
        print(f"\n{ORGS[self.org]}  /  Emergency assistance")
        print(GUIDE)
        self.people = {
            p["id"]: p["name"] for p in await self.records("case", "participants")
        }
        self.funds = {f["id"]: f["name"] for f in await self.records("case", "funds")}
        while True:
            print(f"\n--- {ORGS[self.org]}  /  Home ---")
            for fid, name in self.funds.items():
                print(f"Fund ID {fid} | {name}")
                await self.balances("case", fid)
            rows = await self.records("case", "requests")
            if rows:
                print(f"Recent requests ({len(rows)} total, choose 2 for all)")
                for row in rows[:5]:
                    print(
                        f"  Request ID {row['id']} | {request_label(row, self.people, self.funds)}"
                    )
            else:
                print("No requests yet. Choose 1 to get started.")
            try:
                choice = ask(
                    "\n1  New request (guided)\n2  View or continue a request\n"
                    "3  Refresh balances and requests\n4  MCP tool explorer (choose role and tool)\n"
                    "h  Help    q  Exit\nChoose an option: ",
                    set("1234h"),
                )
                if choice == "1":
                    print("Case worker / create_request")
                    await self.guided(await self.new_request("case"))
                elif choice == "2":
                    rid = await self.choose_request("case")
                    await self.guided(
                        await self.call("case", "get_request", request_id=rid)
                    )
                elif choice == "4":
                    await self.explore()
                elif choice == "h":
                    print(GUIDE)
                    print(
                        "For the scripted $300 example, exit and run python demo.py --auto.\n"
                        "For Harbor Haven, run python demo.py --org haven in the virtual environment."
                    )
            except Back:
                continue
            except RuntimeError as exc:
                show_failure(exc)


async def interactive(org):
    async with AsyncExitStack() as stack:
        try:
            await Console(org, stack).home()
        except EOFError:
            print("Demo closed. Submitted changes are saved.")
        except RuntimeError as exc:
            show_failure(exc)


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
