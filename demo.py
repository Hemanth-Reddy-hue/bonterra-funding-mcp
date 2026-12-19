import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path


@asynccontextmanager
async def client(role, org="bridge"):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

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
  Use s at home to sign out. Saved requests stay available to the next staff member.
  Type a choice and press Enter.  b Back   q Quit   h Help (home menu)
"""


def request_label(row, people, funds):
    return (
        f"Status: {row['status']}   Amount: {money(row['amount_cents'])}\n"
        f"  Participant: {people[row['participant_id']]}   Fund: {funds[row['fund_id']]}\n"
        f"  Purpose: {row['purpose']!a}"
    )


def show_failure(exc):
    print(ERRORS.get(str(exc), f"Tool error: {exc}"))


class Console:
    def __init__(self, org, role, session):
        self.org = org
        self.role = role
        self.session = session

    async def call(self, tool, **args):
        return await invoke(self.session, tool, quiet=True, **args)

    async def records(self, kind):
        return (await self.call("list_" + kind))[kind]

    async def fund_table(self):
        print("\nFunding sources (USD)  |  Each fund has its own budget.")
        keys = ("allocation", "committed", "paid", "available")
        wide = shutil.get_terminal_size().columns >= 78
        line = "{:>2}  {:<15}" + " {:>13}" * 4
        if wide:
            print(line.format("ID", "Fund", *(k.title() for k in keys)))
            print("-" * 75)
        totals = [0] * len(keys)
        for fid, name in self.funds.items():
            data = await self.call("get_funding_summary", fund_id=fid)
            amounts = [data[k + "_cents"] for k in keys]
            totals = [a + b for a, b in zip(totals, amounts)]
            if wide:
                print(line.format(fid, name, *map(money, amounts)))
            else:
                print(f"Fund ID {fid} | {name} | Available {money(amounts[3])}")
                print(
                    f"  Budget {money(amounts[0])}  Reserved {money(amounts[1])}  Paid {money(amounts[2])}"
                )
        if wide:
            print("-" * 75)
            print(line.format("", "Total", *map(money, totals)))
        print(
            "Committed = reserved for approved requests. Only the selected fund pays."
        )

    async def balances(self, fid):
        data = await self.call("get_funding_summary", fund_id=fid)
        print(
            "  "
            + " | ".join(
                f"{label.title()} {money(data[label + '_cents'])}"
                for label in ("allocation", "committed", "paid", "available")
            )
        )
        return data["available_cents"]

    async def new_request(self):
        print("\n1 of 3  |  Who needs assistance?")
        pid = select("Participant", self.people)
        print("\n2 of 3  |  Which budget should cover the expense?")
        await self.fund_table()
        fid = int(ask("Fund ID from the table: ", set(map(str, self.funds))))
        print(f"Fund ID {fid} | {self.funds[fid]}")
        available = await self.balances(fid)
        print("\n3 of 3  |  Describe the expense and enter the amount.")
        examples = {
            "Rent": "December rent",
            "Medical": "Prescription refill",
            "Transportation": "Bus pass",
            "Utilities": "Electricity bill",
            "Emergency": "Temporary shelter",
        }
        purpose = ask(
            f"Purpose (e.g. {examples.get(self.funds[fid], 'urgent expense')}): "
        )
        while not 1 <= len(purpose) <= 300:
            purpose = ask("Enter a purpose of 1-300 characters: ")
        amount = read_amount()
        print(
            f"\nReview request\n  Participant: {self.people[pid]}\n"
            f"  Funding source: {self.funds[fid]}\n  Purpose: {purpose!a}\n"
            f"  Amount: {money(amount)}"
        )
        if amount > available:
            print(
                "This exceeds available funding. It can be submitted but cannot be approved now."
            )
        else:
            print(
                f"  Available if approved: {money(available - amount)} (submission reserves nothing)"
            )
        if not confirm("Submit this request? It cannot be edited later."):
            print("Cancelled. No request created.")
            raise Back
        return await self.call(
            "create_request",
            participant_id=pid,
            fund_id=fid,
            purpose=purpose,
            amount_cents=amount,
        )

    async def choose_request(self):
        rows = await self.records("requests")
        if not rows:
            print("No requests yet. Create one as a case worker first.")
            raise Back
        return select(
            "Request",
            {r["id"]: request_label(r, self.people, self.funds) for r in rows},
        )

    async def change(self, tool, row):
        verb = ACTIONS[tool][1]
        amount = money(row["amount_cents"])
        if not confirm(f"{verb} {amount} for request #{row['id']}?"):
            print("Cancelled. No changes made.")
            raise Back
        return await self.call(tool, request_id=row["id"])

    def show(self, row):
        print(
            f"\nRequest ID: {row['id']}   {request_label(row, self.people, self.funds)}"
        )

    async def work(self, queue):
        if self.role == "case":
            row = await self.new_request()
            self.show(row)
            print("Submitted for manager review. No money has been reserved.")
            return
        if not queue:
            print("Nothing waiting. Refresh later or sign out.")
            return
        ids = [str(row["id"]) for row in queue]
        default = ids[0] if len(ids) == 1 else None
        hint = f" (Enter for {default})" if default else ""
        rid = int(ask(f"Request ID{hint} or b to go back: ", ids, default))
        row = await self.call("get_request", request_id=rid)
        self.show(row)
        if row["status"] != queue[0]["status"]:
            print("Another staff member updated this request. Refreshing the list.")
            return
        await self.balances(row["fund_id"])
        if self.role == "manager":
            decision = ask(
                "[a] Approve and reserve funds   [r] Reject   [b] Back\n> ", ("a", "r")
            )
            tool = "approve_request" if decision == "a" else "reject_request"
        else:
            ask("[p] Record full simulated payment   [b] Back\n> ", ("p",))
            tool = "record_payment"
        updated = await self.change(tool, row)
        self.show(updated)
        print(
            {
                "Approved": "Funds reserved. Finance can now record payment.",
                "Rejected": "Request closed. Funding unchanged.",
                "Paid": "Payment recorded. Available funding was already reduced at approval.",
            }[updated["status"]]
        )

    async def explore(self):
        # Keep the same shortcuts across roles even when discovery omits a tool.
        shortcuts = {
            "create_request": "6",
            "approve_request": "7",
            "reject_request": "8",
            "record_payment": "9",
        }
        tools = {
            shortcuts.get(t.name, str(i)): t
            for i, t in enumerate((await self.session.list_tools()).tools, 1)
        }
        while True:
            print(
                f"\n{ORGS[self.org]}  /  {ROLES[self.role]}  /  {len(tools)} MCP tools"
            )
            for number, tool in tools.items():
                print(f"{number:>2}  {tool.name:<21} {tool.description}")
            try:
                key = ask(
                    "Tool number or b for home: ",
                    set(tools) | set(shortcuts.values()),
                )
            except Back:
                break
            if key not in tools:
                print(ERRORS["forbidden"])
                continue
            try:
                name = tools[key].name
                print(f"\n{ROLES[self.role]} / {name}")
                result = await self.run_tool(name)
                print(json.dumps(result, indent=2))
            except Back:
                continue
            except RuntimeError as exc:
                show_failure(exc)

    async def run_tool(self, name):
        if name.startswith("list_"):
            return await self.call(name)
        if name == "get_funding_summary":
            return await self.call(name, fund_id=select("Fund", self.funds))
        if name == "create_request":
            return await self.new_request()
        rid = await self.choose_request()
        row = await self.call("get_request", request_id=rid)
        if name == "get_request":
            return row
        return await self.change(name, row)

    async def home(self):
        status, title, action = {
            "case": (None, "Recent requests", "Create a request"),
            "manager": ("Pending", "Pending review", "Review a pending request"),
            "finance": ("Approved", "Awaiting payment", "Record a payment"),
        }[self.role]
        while True:
            print(f"\n--- {ORGS[self.org]} / {ROLES[self.role]} ---")
            self.people = {
                p["id"]: p["name"] for p in await self.records("participants")
            }
            self.funds = {f["id"]: f["name"] for f in await self.records("funds")}
            await self.fund_table()
            rows = await self.records("requests")
            queue = [r for r in rows if r["status"] == status] if status else rows[:5]
            print(f"\n{title} ({len(queue)})")
            if not queue:
                print(
                    "No requests yet. Choose 1 to get started."
                    if not status
                    else "Nothing waiting."
                )
            for row in queue:
                self.show(row)
            try:
                while True:
                    choice = ask(
                        f"\n1  {action}\n2  View all requests (read only)\n"
                        "3  Refresh\n4  MCP tool explorer\n"
                        "s  Sign out   h  Help   q  Exit\nChoose an option: ",
                        set("1234sh"),
                    )
                    if choice != "2":
                        break
                    history = await self.records("requests")
                    print(f"\nAll requests ({len(history)}) - newest first")
                    if not history:
                        print("No requests yet.")
                    for row in history:
                        self.show(row)
                if choice == "s":
                    return
                if choice == "1":
                    await self.work(queue)
                elif choice == "4":
                    await self.explore()
                elif choice == "h":
                    print(GUIDE)
            except Back:
                continue
            except RuntimeError as exc:
                show_failure(exc)


async def interactive(org):
    roles = {"1": "case", "2": "manager", "3": "finance"}
    while True:
        print(f"\n{ORGS[org]} / Emergency assistance / Demo sign-in")
        print(
            "1  Case worker       Submit new requests\n"
            "2  Program manager   Review pending requests\n"
            "3  Finance staff     Pay approved requests\n"
            "q  Exit"
        )
        try:
            role = roles[ask("Sign in as (1-3): ", roles)]
        except Back:
            continue
        except EOFError:
            return
        print(
            f"Connecting as {ROLES[role]}... Use b to go back, s at home to sign out."
        )
        async with client(role, org) as session:
            try:
                await Console(org, role, session).home()
            except EOFError:
                print("Demo closed. Submitted changes are saved.")
                return
            except RuntimeError as exc:
                show_failure(exc)
        print("Signed out. Submitted changes are saved.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Emergency assistance MCP client")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--auto", action="store_true", help="Run the scripted $300 example"
    )
    modes.add_argument("--org", choices=["bridge", "haven"], default="bridge")
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Rerun setup checks and the full test suite before opening the demo",
    )
    args = parser.parse_args()
    if not os.environ.get("BONTERRA_TEST_CHILD"):
        import bootstrap

        try:
            if "FUND_DB" not in os.environ:
                os.chdir(bootstrap.ROOT)
            bootstrap.setup(args.verify)
            bootstrap.initialize_default_database()
        except (RuntimeError, OSError, subprocess.CalledProcessError) as exc:
            parser.exit(1, f"Setup stopped: {exc}\n")
        except KeyboardInterrupt:
            parser.exit(130, "Setup cancelled.\n")
    if not Path(os.getenv("FUND_DB", "funding.sqlite3")).is_file():
        parser.error("Database missing. Run python funding.py reset to initialize it.")
    try:
        asyncio.run(demo() if args.auto else interactive(args.org))
    except KeyboardInterrupt:
        print("Demo closed.")
