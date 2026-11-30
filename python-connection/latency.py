"""One small, account-free HTTPS request per manually requested latency check."""
import asyncio
import os
import shutil

HOST = "www.gstatic.com"
URL = "https://" + HOST + "/generate_204"


async def check(env):
    curl = shutil.which("curl.exe" if os.name == "nt" else "curl")
    if not curl:
        return {"state": "failed", "error": "CURL_MISSING"}
    proc = await asyncio.create_subprocess_exec(
        curl, "--disable", "--silent", "--output", os.devnull, "--max-time", "12",
        "--connect-timeout", "6", "--write-out", "%{http_code} %{time_starttransfer}",
        URL, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output, _ = await asyncio.wait_for(proc.communicate(), 15)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    parts = output.decode("ascii", errors="replace").split()
    if proc.returncode == 0 and len(parts) == 2 and parts[0] == "204":
        return {"state": "response", "http_status": "204", "elapsed_ms": round(1000 * float(parts[1]))}
    return {"state": "failed", "error": "TIMEOUT" if proc.returncode == 28 else "TEST_RESPONSE"}


def force_probe_route(config):
    # Preserve blocks. A direct route for the test host would measure the local network.
    return dict(config, proxy=[HOST, *config.get("proxy", [])])
