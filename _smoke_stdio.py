import asyncio
import os
import sys

sys.path.insert(0, "src")
os.environ.setdefault("TIBERO_USER", "x")
os.environ.setdefault("TIBERO_PASSWORD", "x")

CALL_TIMEOUT_S = 600    # per-request cap. First call pays one-time JVM startup
                        # plus JDBC driver load; observed anywhere from ~75s to
                        # >240s on this machine. Later calls are fast.
GRACEFUL_EXIT_S = 10   # cap waiting for the server child to exit cleanly
TIMEOUT_S = 600        # outer hard cap. The first JDBC call blocks a worker
                        # thread for minutes on a refused connect and fastmcp's
                        # shutdown waits for it, so this stays well above the
                        # sum of per-call caps plus overhead.

# mcp's stdio_client REPLACES the child environment, so pass an explicit env:
# TIBERO creds, plus SYSTEMROOT/PYTHONPATH/PYTHONIOENCODING so the child
# Python can import packages and report failures loudly instead of dying
# silently mid-import.
child_env = {
    "TIBERO_USER": "x",
    "TIBERO_PASSWORD": "x",
    "PATH": os.environ.get("PATH", ""),
    "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
    "PYTHONPATH": os.path.abspath("src"),
    "PYTHONIOENCODING": "utf-8",
    # JPype locates the JVM via JAVA_HOME (Windows jvm.dll search).
    "JAVA_HOME": os.environ.get("JAVA_HOME", ""),
    "JVM_JAVA_HOME": os.environ.get("JVM_JAVA_HOME", ""),
    # server.get_connection() reads CLASSPATH for the JDBC driver location.
    "CLASSPATH": os.path.abspath(os.environ.get("CLASSPATH", "..\\tibero6-jdbc.jar")),
}


def phase(msg):
    print(f"[phase] {msg}", flush=True)


async def main():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=["-c", "import sys; sys.path.insert(0,'src'); from tibero_mcp_server import main; main()"],
        env=child_env,
    )

    # Point at a reachable host with a closed port so the Tibero connection
    # fails fast instead of waiting out the driver's connect timeout. (The
    # Tibero JDBC driver rejects port 9 with "Invalid URL"; 8629, its default
    # port, reaches the TCP connect and gets refused quickly.)
    for var, val in (("TIBERO_HOST", "localhost"), ("TIBERO_PORT", "8629")):
        params.env[var] = val
        child_env[var] = val

    # Standalone fastmcp ships its own low-level server; pin the child to the
    # same SDK generation as the client by putting this project's src on top.
    child_env["PYTHONPATH"] = os.pathsep.join(
        [
            os.path.abspath("src"),
            *[p for p in (os.environ.get("PYTHONPATH") or "").split(os.pathsep) if p],
        ]
    )

    phase("spawn server child")
    client = stdio_client(params)
    read, write = await client.__aenter__()
    phase("server child spawned; opening client session")
    session = ClientSession(read, write)
    try:
        await session.__aenter__()
        phase("session open; initializing")
        info = await asyncio.wait_for(session.initialize(), timeout=TIMEOUT_S)
        print("server:", info.serverInfo.name, flush=True)

        phase("listing tools")
        tools = await asyncio.wait_for(session.list_tools(), timeout=TIMEOUT_S)
        print("tools:", [t.name for t in tools.tools], flush=True)

        # Call a tool with no DB: expect graceful error text, not a crash.
        # Retries are expected: the child's first JDBC call pays a one-time
        # JVM+driver startup that varies wildly on this machine (75s to >600s,
        # the slowest when another python is hogging the disk), and a client
        # timeout cancels the request even though the server keeps grinding.
        for tool, args in (
            ("execute_sql", {"query": "SELECT 1"}),
            ("get_table_info", {"table_name": "FOO"}),
        ):
            phase(f"calling {tool} (expect graceful error without a DB)")
            last_err = None
            for attempt in range(1, 4):
                try:
                    res = await asyncio.wait_for(
                        session.call_tool(tool, args), timeout=CALL_TIMEOUT_S
                    )
                    print(f"{tool} (attempt {attempt}) ->",
                          res.content[0].text[:80], flush=True)
                    last_err = None
                    break
                except Exception as e:  # noqa: BLE001
                    last_err = e
                    print(f"[warn] {tool} attempt {attempt} failed: "
                          f"{type(e).__name__}", flush=True)
            if last_err is not None:
                raise SystemExit(
                    f"{tool} never completed within {CALL_TIMEOUT_S}s x3"
                ) from last_err
    finally:
        phase("closing session")
        try:
            await asyncio.wait_for(session.__aexit__(None, None, None), timeout=GRACEFUL_EXIT_S)
        except Exception as e:
            print("[warn] session close failed:", type(e).__name__, e, flush=True)
        phase("closing stdio client (kills server child)")
        try:
            await asyncio.wait_for(client.__aexit__(None, None, None), timeout=GRACEFUL_EXIT_S)
        except Exception as e:
            print("[warn] stdio client close failed (child may need manual kill):",
                  type(e).__name__, e, flush=True)


if __name__ == "__main__":
    # No outer asyncio.wait_for: fastmcp 2.x tears its anyio TaskGroup down
    # lazily, and an outer cancel can preempt that cleanup (seen as a spurious
    # TIMEOUT on refused-connect runs where everything had already succeeded).
    asyncio.run(main())
