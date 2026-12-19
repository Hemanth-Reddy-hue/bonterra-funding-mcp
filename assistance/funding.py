import os
import sqlite3
from contextlib import closing
from pathlib import Path

from assistance import DEFAULT_DB

DB = Path(os.getenv("FUND_DB", DEFAULT_DB)).resolve()
ROLES = {"Approved": "manager", "Rejected": "manager", "Paid": "finance"}


def seed_participants(db):
    db.executemany(
        "INSERT INTO participants(id,org,name) VALUES (?,?,?) ON CONFLICT(id) DO NOTHING",
        [
            (1, 1, "Alex Reed"),
            (2, 2, "Sam Kim"),
            (3, 1, "Maya Patel"),
            (4, 1, "Jordan Lee"),
            (5, 1, "Nina Santos"),
            (6, 1, "Eli Brooks"),
            (7, 2, "Priya Rao"),
            (8, 2, "Owen Diaz"),
            (9, 2, "Ava Chen"),
            (10, 2, "Noah Grant"),
        ],
    )


def seed_funds(db):
    # Preserve the original rent IDs so existing requests keep their funding source.
    db.executemany(
        """INSERT INTO funds(id, org, name, allocation_cents)
           VALUES (?, ?, ?, ?) ON CONFLICT(id) DO NOTHING""",
        [
            (1, 1, "Rent", 1_000_000),
            (2, 2, "Rent", 1_000_000),
            (3, 1, "Medical", 1_500_000),
            (4, 1, "Transportation", 500_000),
            (5, 1, "Utilities", 800_000),
            (6, 1, "Emergency", 2_000_000),
            (7, 2, "Medical", 900_000),
            (8, 2, "Transportation", 400_000),
            (9, 2, "Utilities", 600_000),
            (10, 2, "Emergency", 1_200_000),
        ],
    )


def reset(path=None):
    (path or DB).parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path or DB)) as db, db:
        db.executescript("""
        PRAGMA foreign_keys=ON;
        BEGIN IMMEDIATE;
        DROP TABLE IF EXISTS requests;
        DROP TABLE IF EXISTS staff;
        DROP TABLE IF EXISTS participants;
        DROP TABLE IF EXISTS funds;
        DROP TABLE IF EXISTS organizations;
        CREATE TABLE organizations(id INTEGER PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE staff(identity TEXT PRIMARY KEY, org INTEGER REFERENCES organizations,
                           role TEXT CHECK(role IN ('case','manager','finance')));
        CREATE TABLE participants(id INTEGER PRIMARY KEY, org INTEGER REFERENCES organizations,
                                  name TEXT NOT NULL, UNIQUE(org,id));
        CREATE TABLE funds(id INTEGER PRIMARY KEY, org INTEGER REFERENCES organizations,
                           name TEXT NOT NULL, allocation_cents INTEGER NOT NULL CHECK(allocation_cents>0),
                           UNIQUE(org,id));
        CREATE TABLE requests(
            id INTEGER PRIMARY KEY, org INTEGER NOT NULL, participant_id INTEGER NOT NULL,
            fund_id INTEGER NOT NULL, purpose TEXT NOT NULL,
            amount_cents INTEGER NOT NULL CHECK(typeof(amount_cents)='integer' AND amount_cents>0),
            status TEXT NOT NULL DEFAULT 'Pending' CHECK(status IN ('Pending','Approved','Rejected','Paid')),
            FOREIGN KEY(org,participant_id) REFERENCES participants(org,id),
            FOREIGN KEY(org,fund_id) REFERENCES funds(org,id));
        CREATE INDEX by_fund ON requests(org,fund_id,status);
        """)
        for i, prefix, name in [
            (1, "bridge", "Community Bridge"),
            (2, "haven", "Harbor Haven"),
        ]:
            db.execute("INSERT INTO organizations VALUES (?,?)", (i, name))
            for role in ("case", "manager", "finance"):
                db.execute(
                    "INSERT INTO staff VALUES (?,?,?)", (prefix + "_" + role, i, role)
                )
        seed_participants(db)
        seed_funds(db)


def connect():
    db = sqlite3.connect(DB.as_uri() + "?mode=rw", uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def identity(db, staff):
    row = db.execute("SELECT org,role FROM staff WHERE identity=?", (staff,)).fetchone()
    if not row:
        raise ValueError("unknown or missing STAFF")
    return tuple(row)


class Ledger:
    def __init__(self, db, staff):
        self.db = db
        self.org, self.role = identity(db, staff)

    def lookup(self, table, key):
        # Table names are internal constants. IDs and organization are bound.
        row = self.db.execute(
            f"SELECT * FROM {table} WHERE org=? AND id=?", (self.org, key)
        ).fetchone()
        if row is None:
            raise ValueError("not_found")
        result = dict(row)
        del result["org"]
        return result

    def requests(self):
        rows = self.db.execute(
            """SELECT id, participant_id, fund_id, purpose, amount_cents, status
               FROM requests WHERE org=? ORDER BY id DESC""",
            (self.org,),
        )
        return {"requests": [dict(row) for row in rows]}

    def participants(self):
        return {
            "participants": [
                dict(r)
                for r in self.db.execute(
                    "SELECT id,name FROM participants WHERE org=? ORDER BY id",
                    (self.org,),
                )
            ]
        }

    def funds(self):
        return {
            "funds": [
                dict(r)
                for r in self.db.execute(
                    "SELECT id,name,allocation_cents FROM funds WHERE org=? ORDER BY id",
                    (self.org,),
                )
            ]
        }

    def summary(self, fund_id):
        allocation = self.lookup("funds", fund_id)["allocation_cents"]
        totals = dict(
            self.db.execute(
                """
            SELECT status,sum(amount_cents) FROM requests
            WHERE org=? AND fund_id=? AND status IN ('Approved','Paid') GROUP BY status
        """,
                (self.org, fund_id),
            )
        )
        committed, paid = totals.get("Approved", 0), totals.get("Paid", 0)
        return {
            "fund_id": fund_id,
            "allocation_cents": allocation,
            "committed_cents": committed,
            "paid_cents": paid,
            "available_cents": allocation - committed - paid,
        }

    def request(self, request_id):
        return self.lookup("requests", request_id)

    def create(self, participant_id, fund_id, purpose, amount_cents):
        if self.role != "case":
            raise ValueError("forbidden")
        self.lookup("participants", participant_id)
        self.lookup("funds", fund_id)
        cursor = self.db.execute(
            """
            INSERT INTO requests(org,participant_id,fund_id,purpose,amount_cents)
            VALUES (?,?,?,?,?)
        """,
            (self.org, participant_id, fund_id, purpose, amount_cents),
        )
        return self.request(cursor.lastrowid)

    def transition(self, status, request_id):
        if self.role != ROLES[status]:
            raise ValueError("forbidden")
        # Acquire the writer lock before reading either request or budget.
        self.db.execute("BEGIN IMMEDIATE")
        row = self.request(request_id)
        if row["status"] != ("Approved" if status == "Paid" else "Pending"):
            raise ValueError("invalid_state")
        if (
            status == "Approved"
            and self.summary(row["fund_id"])["available_cents"] < row["amount_cents"]
        ):
            raise ValueError("insufficient")
        self.db.execute(
            "UPDATE requests SET status=? WHERE org=? AND id=?",
            (status, self.org, request_id),
        )
        return self.request(request_id)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["reset", "seed-participants", "seed-funds"])
    action = parser.parse_args().action
    if action == "reset":
        reset()
    else:
        with closing(connect()) as db, db:
            if action == "seed-funds":
                seed_funds(db)
            else:
                seed_participants(db)
            print(f"Added {db.total_changes} {action.removeprefix('seed-')}.")
