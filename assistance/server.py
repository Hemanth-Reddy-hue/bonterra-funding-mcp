import asyncio
import os
import sqlite3
from contextlib import closing
from functools import partial
from typing import Annotated, Literal

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import Tool
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from assistance import funding

ID = Annotated[int, Field(gt=0, le=2**63 - 1)]
Cents = Annotated[int, Field(gt=0, le=999999999999)]


class Schema(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class RequestKey(Schema):
    request_id: ID


class FundKey(Schema):
    fund_id: ID


class NewRequest(FundKey):
    participant_id: ID
    purpose: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
    ]
    amount_cents: Cents


class Request(NewRequest):
    id: ID
    status: Literal["Pending", "Approved", "Rejected", "Paid"]


class Participant(Schema):
    id: ID
    name: str


class Fund(Participant):
    allocation_cents: int


class Participants(Schema):
    participants: list[Participant]


class Funds(Schema):
    funds: list[Fund]


class Summary(FundKey):
    allocation_cents: int
    committed_cents: int
    paid_cents: int
    available_cents: int


class Requests(Schema):
    requests: list[Request]


L = funding.Ledger
TOOLS = {
    "list_requests": (
        "List this nonprofit's requests, newest first.",
        Schema,
        Requests,
        L.requests,
    ),
    "list_participants": (
        "List local participants.",
        Schema,
        Participants,
        L.participants,
    ),
    "list_funds": (
        "List local funds and their USD allocations in cents.",
        Schema,
        Funds,
        L.funds,
    ),
    "get_request": ("Read a local request and status.", RequestKey, Request, L.request),
    "get_funding_summary": (
        "Read available, committed and paid USD cents.",
        FundKey,
        Summary,
        L.summary,
    ),
    "create_request": (
        "Case worker submits a pending USD request in cents.",
        NewRequest,
        Request,
        L.create,
    ),
    "approve_request": (
        "Manager reserves funds for a pending request.",
        RequestKey,
        Request,
        partial(L.transition, status="Approved"),
    ),
    "reject_request": (
        "Manager rejects a pending request.",
        RequestKey,
        Request,
        partial(L.transition, status="Rejected"),
    ),
    "record_payment": (
        "Finance records full simulated payment once.",
        RequestKey,
        Request,
        partial(L.transition, status="Paid"),
    ),
}
app = Server("community-bridge")
WRITE_ROLES = {
    "create_request": "case",
    "approve_request": funding.ROLES["Approved"],
    "reject_request": funding.ROLES["Rejected"],
    "record_payment": funding.ROLES["Paid"],
}


@app.list_tools()
async def discover():
    with closing(funding.connect()) as db:
        _, role = funding.identity(db, os.environ.get("STAFF"))
    return [
        Tool(
            name=name,
            description=desc,
            inputSchema=args.model_json_schema(),
            outputSchema=result.model_json_schema(),
        )
        for name, (desc, args, result, _) in TOOLS.items()
        if name not in WRITE_ROLES or WRITE_ROLES[name] == role
    ]


def execute(staff, name, arguments):
    if name not in TOOLS:
        raise ValueError("unknown_tool")
    _, inputs, outputs, operation = TOOLS[name]
    try:
        args = inputs.model_validate(arguments).model_dump()
    except ValidationError as exc:
        raise ValueError(
            "invalid_input: " + str(exc.errors(include_input=False))
        ) from None
    try:
        with closing(funding.connect()) as db, db:
            result = operation(L(db, staff), **args)
            return outputs.model_validate(result).model_dump()
    except sqlite3.Error:
        raise ValueError("storage_error") from None


@app.call_tool(validate_input=False)
async def call(name, arguments):
    # Strict Pydantic validation also rejects integral floats and booleans.
    return await asyncio.to_thread(execute, os.environ.get("STAFF"), name, arguments)


async def main():
    with closing(funding.connect()) as db:
        funding.identity(db, os.environ.get("STAFF"))
    async with stdio_server() as (reader, writer):
        await app.run(reader, writer, app.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
