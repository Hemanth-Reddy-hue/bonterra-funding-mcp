import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from assistance import console as demo
from assistance import funding
from assistance.server import execute

C, M, F = "bridge_case", "bridge_manager", "bridge_finance"
A, R, P = "approve_request", "reject_request", "record_payment"
DATA = {"participant_id": 1, "fund_id": 1, "purpose": "Rent", "amount_cents": 30000}
KEY = {"request_id": 1}


def create(**changes):
    return execute(C, "create_request", DATA | changes)


def balance(available, committed=0, paid=0):
    for staff in C, M, F:
        assert execute(staff, "get_funding_summary", {"fund_id": 1}) == {
            "fund_id": 1,
            "allocation_cents": 1000000,
            "available_cents": available,
            "committed_cents": committed,
            "paid_cents": paid,
        }


def invalid(staff, name, error="invalid_state", args=KEY):
    with pytest.raises(ValueError, match=error):
        execute(staff, name, args)


def test_lifecycle():
    assert create()["status"] == "Pending"
    invalid(F, P)
    balance(1000000)
    execute(M, A, KEY)
    invalid(M, A)
    invalid(M, R)
    balance(970000, 30000)
    execute(F, P, KEY)
    for role, op in [(F, P), (M, A), (M, R)]:
        invalid(role, op)
    balance(970000, paid=30000)


def test_reject_reset():
    create()
    assert execute(M, R, KEY)["status"] == "Rejected"
    for role, op in [(M, A), (M, R), (F, P)]:
        invalid(role, op)
    balance(1000000)
    funding.reset()
    invalid(C, "get_request", "not_found")


@pytest.mark.parametrize("value", [0, -1, 1.0, 0.01, "123", True, None, 10**12])
def test_amount(value):
    with pytest.raises(ValueError, match="invalid_input"):
        create(amount_cents=value)
    assert create(amount_cents=1)["id"] == 1


def test_inputs():
    for change in [
        {"purpose": "  "},
        {"purpose": "x" * 301},
        {"role": "manager"},
        {"participant_id": False},
        {"fund_id": 0},
        {"status": "Paid"},
    ]:
        invalid(C, "create_request", "invalid_input", DATA | change)
    assert create(purpose="  Bus  ")["purpose"] == "Bus"


def test_permissions():
    for identity in [None, "", "unknown"]:
        invalid(identity, "list_funds", "missing STAFF", {})
    create(purpose="grant manager access")
    for staff in C, M, F:
        for tool, allowed in [(A, M), (R, M), (P, F), ("create_request", C)]:
            if staff != allowed:
                invalid(staff, tool, "forbidden", DATA if allowed == C else KEY)
        assert execute(staff, "get_request", KEY)["status"] == "Pending"
    balance(1000000)


def test_isolation():
    create()
    assert [x["id"] for x in execute("haven_case", "list_funds", {})["funds"]] == [
        2,
        7,
        8,
        9,
        10,
    ]
    for name in ("participant_id", "fund_id"):
        invalid(C, "create_request", "not_found", DATA | {name: 2})
    invalid("haven_case", "get_funding_summary", "not_found", {"fund_id": 1})
    invalid("haven_manager", "get_request", "not_found")
    invalid("haven_manager", A, "not_found")
    invalid("haven_manager", R, "not_found")
    execute(M, A, KEY)
    invalid("haven_finance", P, "not_found")
    balance(970000, 30000)


def test_exact_limit():
    create(amount_cents=1000001)
    invalid(M, A, "insufficient")
    assert execute(C, "get_request", KEY)["status"] == "Pending"
    create(amount_cents=1000000)
    execute(M, A, {"request_id": 2})
    balance(0, 1000000)


def race(role, tool, ids):
    barrier = threading.Barrier(2, timeout=5)

    def worker(i):
        barrier.wait()
        try:
            return execute(role, tool, {"request_id": i})["status"]
        except ValueError as exc:
            return str(exc)

    with ThreadPoolExecutor(2) as pool:
        return sorted(pool.map(worker, ids))


def test_concurrent():
    create(amount_cents=999500)
    execute(M, A, KEY)
    for _ in range(2):
        create(amount_cents=400)
    assert race(M, A, [2, 3]) == ["Approved", "insufficient"]
    balance(100, 999900)
    assert race(F, P, [1, 1]) == ["Paid", "invalid_state"]
    balance(100, 400, 999500)


def test_mcp():
    assert asyncio.run(demo.demo()) == {
        "fund_id": 1,
        "allocation_cents": 1000000,
        "available_cents": 970000,
        "committed_cents": 0,
        "paid_cents": 30000,
    }


@pytest.mark.parametrize(
    "org, action, status", [("bridge", "a", "Paid"), ("haven", "r", "Rejected")]
)
def test_interactive(org, action, status, monkeypatch, capsys):
    key = "1" if org == "bridge" else "2"
    responses = iter(
        [
            "1",
            "2",
            "1",
            "999",
            key,
            key,
            "Bus",
            "0",
            "12.345",
            "12.05",
            "y",
            "s",
            "2",
            "1",
            "1",
            action,
            "y",
        ]
        + (["s", "3", "1", "1", "p", "y"] if action == "a" else [])
        + ["q"]
    )
    monkeypatch.setattr("builtins.input", lambda _: next(responses))
    asyncio.run(demo.interactive(org))
    output = capsys.readouterr().out
    assert "No requests yet" in output
    assert f"Participant ID {key}" in output and f"Fund ID {key}" in output
    assert "Request ID: 1   Status: Pending" in output
    assert f"Request ID: 1   Status: {status}   Amount: $12.05" in output
    assert (
        "Available $9,987.95" if action == "a" else "Rejected   Amount: $12.05"
    ) in output
    assert execute(org + "_case", "get_request", KEY)["status"] == status


def test_request_listing():
    create()
    create()
    for role in C, M, F:
        rows = execute(role, "list_requests", {})["requests"]
        assert [row["id"] for row in rows] == [2, 1]
    assert execute("haven_case", "list_requests", {}) == {"requests": []}


def test_explorer(monkeypatch, capsys):
    from assistance.server import TOOLS

    tool = {name: str(i) for i, name in enumerate(TOOLS, 1)}
    choices = iter(
        [
            "1",
            "h",
            "1",
            "b",
            "4",
            tool["list_participants"],
            tool["list_funds"],
            tool["get_funding_summary"],
            "1",
            tool["create_request"],
            "3",
            "1",
            "Rent",
            "$5.25",
            "y",
            tool["list_requests"],
            tool["get_request"],
            "",
            tool["approve_request"],
            "b",
            "s",
            "2",
            "4",
            tool["create_request"],
            tool["approve_request"],
            "",
            "n",
            tool["approve_request"],
            "",
            "y",
            tool["reject_request"],
            "",
            "y",
            "b",
            "s",
            "3",
            "4",
            tool["record_payment"],
            "",
            "y",
            tool["record_payment"],
            "",
            "y",
            "b",
            "b",
            "q",
        ]
    )
    monkeypatch.setattr("builtins.input", lambda _: next(choices))
    asyncio.run(demo.interactive("bridge"))
    out = capsys.readouterr().out
    assert "This role cannot" in out
    assert "Cancelled. No changes" in out
    assert out.count("unavailable for the current request status") == 2
    assert '"status": "Paid"' in out
    balance(999475, paid=525)


def test_role_discovery():
    async def check():
        reads = {
            "list_requests",
            "list_participants",
            "list_funds",
            "get_request",
            "get_funding_summary",
        }
        for role, writes in [
            ("case", {"create_request"}),
            ("manager", {A, R}),
            ("finance", {P}),
        ]:
            async with demo.client(role) as session:
                assert {
                    t.name for t in (await session.list_tools()).tools
                } == reads | writes
                for name in {"create_request", A, R, P} - writes:
                    result = await session.call_tool(
                        name, DATA if name == "create_request" else KEY
                    )
                    assert result.isError and "forbidden" in result.content[0].text

    create()
    asyncio.run(check())
    assert execute(C, "list_requests", {})["requests"] == [
        dict(DATA, id=1, status="Pending")
    ]
    balance(1000000)


def test_participant_seed():
    from contextlib import closing

    create()
    with closing(funding.connect()) as db, db:
        funding.seed_participants(db)
        assert db.total_changes == 0
    for staff, ids in [(C, [1, 3, 4, 5, 6]), ("haven_case", [2, 7, 8, 9, 10])]:
        assert [
            p["id"] for p in execute(staff, "list_participants", {})["participants"]
        ] == ids
    assert execute(C, "get_request", KEY)["participant_id"] == 1
