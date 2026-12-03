"""Check the configured Lean Math MCP server and its isolated verifier."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from LibraryCheck import DATA

ROOT = Path(__file__).resolve().parent


async def check(data_dir):
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(ROOT / "MathServer.py")],
        cwd=str(ROOT),
        env={**os.environ, "PLUGIN_DATA": str(data_dir.resolve())},
    )
    async with asyncio.timeout(90):
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                tools = {tool.name for tool in (await session.list_tools()).tools}
                if not {"lean_check_declarations", "lean_verification_result"} <= tools:
                    raise RuntimeError("Required Lean verification tools are missing.")

                async def call(name, arguments):
                    result = await session.call_tool(name, arguments)
                    if result.is_error:
                        raise RuntimeError(f"{name}: {result.content}")
                    return result.structured_content or json.loads(result.content[0].text)

                result = await call("lean_check_declarations", {
                    "modules": ["Mathlib.Algebra.Group.Basic"],
                    "declarations": [{
                        "kind": "theorem",
                        "name": "ChatMathSmoke",
                        "type": "True",
                        "proof_lines": ["trivial"],
                    }],
                })
                while result.get("status") == "pending":
                    result = await call("lean_verification_result", {"job_id": result["job_id"]})
                if result.get("verified") is not True:
                    raise RuntimeError(result.get("diagnostic") or str(result))

    print("OK: MCP stdio connection, Mathlib import, and Docker proof verification.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DATA,
                        help="same data directory used for setup_lean.py")
    args = parser.parse_args()
    try:
        asyncio.run(check(args.data_dir))
    except TimeoutError:
        parser.exit(1, "Initial check timed out after 90 seconds. Check the Docker engine and the data directory.\n")
    except Exception as err:
        while isinstance(err, ExceptionGroup) and len(err.exceptions) == 1:
            err = err.exceptions[0]
        parser.exit(1, f"Initial check failed: {err}\n")


if __name__ == "__main__":
    main()

