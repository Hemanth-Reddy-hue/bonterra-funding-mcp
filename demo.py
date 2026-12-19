"""Start the local demo with python demo.py."""

import argparse
import asyncio
import os
import subprocess
from pathlib import Path

from assistance import DEFAULT_DB, bootstrap, console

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
    if not os.environ.get("ASSISTANCE_TEST_CHILD"):
        try:
            bootstrap.setup(args.verify)
            bootstrap.initialize_default_database()
        except (RuntimeError, OSError, subprocess.CalledProcessError) as exc:
            parser.exit(1, f"Setup stopped: {exc}\n")
        except KeyboardInterrupt:
            parser.exit(130, "Setup cancelled.\n")
    if not Path(os.getenv("FUND_DB", DEFAULT_DB)).is_file():
        parser.error(
            "Database missing. Run python -m assistance.funding reset to initialize it."
        )
    try:
        asyncio.run(console.demo() if args.auto else console.interactive(args.org))
    except KeyboardInterrupt:
        print("Demo closed.")
