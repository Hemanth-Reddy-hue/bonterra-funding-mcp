import asyncio
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


@asynccontextmanager
async def client(role):
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(Path(__file__).with_name("server.py"))],
        env={
            "STAFF": "bridge_" + role,
            "FUND_DB": os.getenv("FUND_DB", "funding.sqlite3"),
        },
    )
    async with stdio_client(params) as streams, ClientSession(*streams) as session:
        await session.initialize()
        yield session


async def invoke(session, name, **args):
    result = await session.call_tool(name, args)
    if result.isError:
        raise RuntimeError(result.content)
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


if __name__ == "__main__":
    asyncio.run(demo())
