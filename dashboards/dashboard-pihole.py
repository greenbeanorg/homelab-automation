#!/usr/bin/env python3
import argparse
import curses
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import textwrap
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime

# ============================================================================
# HOW IT CONNECTS
# ============================================================================
#
# The same file runs on a native Pi-hole v6 install (bare metal, VM, LXC) and
# on a Docker host. With no options it works out:
#
#   1. Mode:     native if pihole-FTL is installed here, otherwise a running
#                Pi-hole container.
#   2. Port:     read from Pi-hole's own webserver.port setting.
#   3. Login: the --password option, the PIHOLE_PASSWORD variable, or /etc/pihole/cli_pw
#                (inside the container in Docker mode). FTL regenerates cli_pw
#                on every start, so nothing needs to be stored here.
#
# Run with --check to print what was detected.
#
# ============================================================================
# CONFIG
# ============================================================================

REFRESH = 3
HISTORY = 40
RETRY = 15  # seconds between login attempts after a failure

# ============================================================================
# ARGUMENTS
# ============================================================================


def parse_args():
    parser = argparse.ArgumentParser(
        description="Pi-hole v6 terminal dashboard (native or Docker)"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--docker",
        action="store_true",
        help="Force Docker mode (default: auto-detect)",
    )
    mode.add_argument(
        "--native",
        action="store_true",
        help="Force native mode (default: auto-detect)",
    )
    parser.add_argument(
        "--container",
        default=None,
        help="Docker container name (default: auto-detect)",
    )
    parser.add_argument(
        "--refresh",
        type=float,
        default=REFRESH,
        help="Refresh interval in seconds",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Pi-hole webserver port (default: read from Pi-hole)",
    )
    parser.add_argument(
        "--https",
        action="store_true",
        help="Use https with --port",
    )
    parser.add_argument(
        "--password",
        default=None,
        help=(
            "Admin or app password, if cli_pw can't be used. Visible in "
            "`ps`; prefer the PIHOLE_PASSWORD environment variable."
        ),
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Print detected settings and one set of stats, then exit",
    )
    return parser.parse_args()


ARGS = parse_args()
HOSTNAME = socket.gethostname().split(".")[0]

# ============================================================================
# COLORS
# ============================================================================

CYAN = 1
GREEN = 2
YELLOW = 3
RED = 4
WHITE = 5

# ============================================================================
# GLOBAL DATA
# ============================================================================

query_history = deque(maxlen=HISTORY)
blocked_history = deque(maxlen=HISTORY)
last_queries = None
last_blocked = None
last_sample = None

_target = None       # {"container": name or None, "exec": bool, "base": url}
_session_sid = None  # "" means Pi-hole has no password set
_retry_at = 0        # time.monotonic() before which we don't log in again
_last_error = None
_ftl_version = None

# ============================================================================
# COMMAND HELPERS
# ============================================================================


class PiholeError(Exception):
    """A problem worth showing to the user as-is."""


def run(cmd, stdin=None, timeout=10):
    """Return (stdout, error). error is None on success."""

    try:
        result = subprocess.run(
            cmd,
            input=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError:
        return "", f"{cmd[0]}: command not found"
    except (OSError, subprocess.SubprocessError) as exc:
        return "", str(exc)

    if result.returncode != 0:
        error = result.stderr.strip() or f"{cmd[0]} exited {result.returncode}"
        return result.stdout.strip(), error

    return result.stdout.strip(), None


def pihole_cli(cmd, stdin=None):
    """Run a command where Pi-hole lives: here, or inside its container."""

    container = _target["container"] if _target else None

    if container:
        cmd = ["docker", "exec", "-i", container] + cmd

    return run(cmd, stdin)


# ============================================================================
# DETECTION
# ============================================================================


def find_container():
    if ARGS.container:
        return ARGS.container

    output, error = run(["docker", "ps", "--format", "{{.Names}}\t{{.Image}}"])

    if error:
        raise PiholeError(f"Can't list Docker containers: {error}")

    rows = [line.split("\t") for line in output.splitlines() if "\t" in line]

    for name, image in rows:
        if re.search(r"(^|/)pihole/pihole(:|@|$)", image):
            return name

    for name, _ in rows:
        if name == "pihole":
            return name

    raise PiholeError(
        "No running Pi-hole container found. Check `docker ps`, or pass "
        "--container NAME."
    )


def candidate_urls():
    """Possible API addresses, plain http first."""

    if ARGS.port:
        scheme = "https" if ARGS.https else "http"
        return [f"{scheme}://127.0.0.1:{ARGS.port}"]

    # e.g. "80o,443os,[::]:80o,[::]:443os"  (s = TLS, r = redirect)
    output, _ = pihole_cli(["pihole-FTL", "--config", "webserver.port"])
    http, https = [], []

    for entry in output.split(","):
        match = re.fullmatch(r"(?:(.+):)?(\d+)([a-z]*)", entry.strip())

        if not match:
            continue

        address, port, flags = match.groups()

        if address and address.startswith("["):
            continue  # IPv6 listener

        if address in (None, "0.0.0.0"):
            address = "127.0.0.1"

        if "s" in flags:
            https.append(f"https://{address}:{port}")
        elif "r" not in flags:
            http.append(f"http://{address}:{port}")

    return (http + https) or ["http://127.0.0.1:80", "https://127.0.0.1:443"]


def detect():
    """Work out mode, container and URL. Raises PiholeError on failure."""

    global _target

    if ARGS.native:
        docker = False
    elif ARGS.docker or ARGS.container:
        docker = True
    elif shutil.which("pihole-FTL"):
        docker = False
    elif shutil.which("docker"):
        docker = True
    else:
        raise PiholeError(
            "No Pi-hole found: neither pihole-FTL nor docker is on this host."
        )

    target = {"container": None, "exec": False, "base": None}

    if docker:
        target["container"] = find_container()

        network, error = run(
            [
                "docker", "inspect", "--type", "container",
                "-f", "{{.HostConfig.NetworkMode}}", target["container"],
            ]
        )

        if error:
            raise PiholeError(f"Can't inspect the container: {error}")

        # With host networking the API is on our own loopback. Otherwise
        # send requests from inside the container, so published ports and
        # other web servers on this host don't matter.
        target["exec"] = network != "host"

    _target = target

    try:
        tried = candidate_urls()

        for url in tried:
            target["base"] = url
            data, error = request("GET", "/api/auth")

            if isinstance(data, dict) and "session" in data:
                return

        raise PiholeError(
            f"No Pi-hole API at {', '.join(tried)} "
            f"({error or 'unexpected reply'}). "
            "Is Pi-hole running? If its port is unusual, pass --port."
        )
    except PiholeError:
        _target = None
        raise


def describe_target():
    if _target is None:
        return "not detected"

    if _target["container"]:
        return f"docker ({_target['container']}) {_target['base']}"

    return f"native {_target['base']}"


# ============================================================================
# HTTP
# ============================================================================

# Always loopback or the listener address from Pi-hole's own config, where the
# certificate is self-signed. Any http_proxy in the environment is ignored.
_tls = ssl.create_default_context()
_tls.check_hostname = False
_tls.verify_mode = ssl.CERT_NONE

_opener = urllib.request.build_opener(
    urllib.request.ProxyHandler({}),
    urllib.request.HTTPSHandler(context=_tls),
)


def request(method, path, body=None, sid=None):
    """Return (decoded JSON or None, error or None)."""

    url = _target["base"] + path
    headers = {"Content-Type": "application/json"}

    if sid:
        headers["X-FTL-SID"] = sid

    payload = json.dumps(body) if body is not None else None

    if _target["exec"]:
        # curl reads its options from stdin, which keeps the password and
        # session ID out of the process list. A JSON string is also valid
        # curl config quoting for these values.
        config = [f"url = {json.dumps(url)}", f"request = {method}"]
        config += [
            f"header = {json.dumps(f'{key}: {value}')}"
            for key, value in headers.items()
        ]
        if payload is not None:
            config.append(f"data = {json.dumps(payload)}")

        text, error = pihole_cli(
            ["curl", "-sSk", "--noproxy", "*", "--max-time", "4", "-K", "-"],
            "\n".join(config) + "\n",
        )

        if error:
            return None, error
    else:
        req = urllib.request.Request(
            url,
            data=payload.encode() if payload is not None else None,
            headers=headers,
            method=method,
        )
        try:
            with _opener.open(req, timeout=4) as response:
                text = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            # Pi-hole explains itself in a JSON body on 4xx.
            text = exc.read().decode("utf-8", "replace")
        except (OSError, ValueError) as exc:
            return None, str(getattr(exc, "reason", exc))

    if not text:
        return None, None

    try:
        return json.loads(text), None
    except ValueError:
        return None, "The reply wasn't JSON"


# ============================================================================
# AUTH
# ============================================================================


def get_password():
    password = ARGS.password or os.environ.get("PIHOLE_PASSWORD")

    if password:
        return password

    output, error = pihole_cli(["cat", "/etc/pihole/cli_pw"])

    if output:
        return output

    raise PiholeError(
        f"Can't read /etc/pihole/cli_pw ({error or 'file is empty'}). "
        "Run as root or join the pihole group, or set PIHOLE_PASSWORD."
    )


def authenticate():
    global _session_sid, _ftl_version

    _ftl_version = None

    detect()  # each login, as the port or container may have changed

    data, error = request("GET", "/api/auth")

    if data is None:
        raise PiholeError(f"Pi-hole API not answering: {error or 'no reply'}")

    if data.get("session", {}).get("valid"):
        _session_sid = ""  # no password set on this Pi-hole
        return

    data, error = request("POST", "/api/auth", {"password": get_password()})
    data = data if isinstance(data, dict) else {}
    session = data.get("session") or {}

    # Go by the sid: v6 can report valid=true with sid=null.
    if session.get("sid"):
        _session_sid = session["sid"]
        return

    reason = (
        error
        or (data.get("error") or {}).get("message")
        or session.get("message")
        or "no session returned"
    )
    raise PiholeError(f"Pi-hole refused the login: {reason}")


def logout():
    """Free our API session; Pi-hole only allows a limited number."""

    global _session_sid

    if _target and _session_sid:
        request("DELETE", "/api/auth", sid=_session_sid)

    _session_sid = None


def api_get(path):
    """
    GET an API path, logging in when needed. Returns None on failure and
    leaves the reason in _last_error. After a failed login it waits RETRY
    seconds, because Pi-hole rate-limits repeated attempts.
    """

    global _session_sid, _retry_at, _last_error

    for attempt in range(2):

        if _session_sid is None:

            if time.monotonic() < _retry_at:
                return None

            try:
                authenticate()
            except PiholeError as exc:
                _last_error = str(exc)
                _retry_at = time.monotonic() + RETRY
                return None

        data, error = request("GET", path, sid=_session_sid)

        if isinstance(data, dict) and "error" not in data:
            _last_error = None
            return data

        if data is None:
            _last_error = f"Pi-hole API not answering: {error or 'no reply'}"
            _session_sid = None
            return None

        _last_error = str((data.get("error") or {}).get("message"))
        _session_sid = None  # expired, or FTL restarted: log in once more

    return None


def get_stats_summary():
    return api_get("/api/stats/summary")


def get_blocking_status():
    return api_get("/api/dns/blocking")


# ============================================================================
# SYSTEM  (host stats -- unaffected by the API change, still read directly)
# ============================================================================


def get_uptime():
    try:
        with open("/proc/uptime") as f:
            seconds = int(float(f.read().split()[0]))
        days, rem = divmod(seconds, 86400)
        hours, rem = divmod(rem, 3600)
        minutes, _ = divmod(rem, 60)
        if days:
            return f"{days}d {hours}h {minutes}m"
        return f"{hours}h {minutes}m"
    except Exception:
        return "Unknown"


def get_load():
    try:
        with open("/proc/loadavg") as f:
            return float(f.read().split()[0])
    except Exception:
        return 0


def get_memory():
    try:
        mem_total = 0
        mem_available = 0
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    mem_total = int(line.split()[1])
                elif line.startswith("MemAvailable:"):
                    mem_available = int(line.split()[1])
        used = mem_total - mem_available
        percent = used / mem_total * 100 if mem_total else 0
        return used, mem_total, percent
    except Exception:
        return 0, 0, 0


def human_bytes(kib):
    value = float(kib)
    units = ["KiB", "MiB", "GiB", "TiB"]
    for unit in units:
        if value < 1024:
            return f"{value:.1f}{unit}"
        value /= 1024
    return f"{value:.1f}PiB"


# ============================================================================
# PI-HOLE STATUS  (now via /api/dns/blocking; "FTL up" = API reachable)
# ============================================================================


def get_status():

    blocking_data = get_blocking_status()

    ftl_up = blocking_data is not None

    blocking_enabled = False

    if isinstance(blocking_data, dict):
        blocking_enabled = (
            str(blocking_data.get("blocking", "")).lower() == "enabled"
        )

    return {
        "ftl": ftl_up,
        "blocking": blocking_enabled,
    }


def get_ftl_version():
    # Cached: the dashboard redraws every few seconds, and a `docker exec`
    # each time is slow on small boards. authenticate() clears the cache, so
    # an FTL upgrade (which drops the session) is picked up.
    global _ftl_version

    if _ftl_version is None:
        output, _ = pihole_cli(["pihole-FTL", "--version"])
        match = re.search(r"v\d[\w.\-]*", output)
        _ftl_version = match.group(0) if match else "Unknown"

    return _ftl_version


# ============================================================================
# PI-HOLE STATS
# ============================================================================


def parse_stats(data):
    """
    Map the v6 /api/stats/summary JSON shape onto the flat dict the
    rest of this script expects:

        {
          "queries": {"total": .., "blocked": .., "percent_blocked": ..,
                      "unique_domains": ..},
          "clients": {"total": ..},
          "gravity": {"domains_being_blocked": ..}
        }
    """

    stats = {
        "queries": 0,
        "blocked": 0,
        "percent": 0.0,
        "domains": 0,
        "clients": 0,
        "blocklist": 0,
    }

    if not isinstance(data, dict):
        return stats

    queries = data.get("queries")
    clients = data.get("clients")
    gravity = data.get("gravity")

    queries = queries if isinstance(queries, dict) else {}
    clients = clients if isinstance(clients, dict) else {}
    gravity = gravity if isinstance(gravity, dict) else {}

    try:
        stats["queries"] = int(queries.get("total") or 0)
        stats["blocked"] = int(queries.get("blocked") or 0)
        stats["percent"] = float(queries.get("percent_blocked") or 0)
        stats["domains"] = int(queries.get("unique_domains") or 0)
        stats["clients"] = int(clients.get("total") or 0)
        stats["blocklist"] = int(gravity.get("domains_being_blocked") or 0)

    except (TypeError, ValueError):
        pass

    return stats


# ============================================================================
# TRAFFIC
# ============================================================================


def update_traffic(stats):
    global last_queries
    global last_blocked
    global last_sample

    now = time.monotonic()

    queries = stats["queries"]
    blocked = stats["blocked"]

    if last_sample is None:
        qps = 0
        bps = 0
    else:
        elapsed = max(0.1, now - last_sample)
        qps = max(0, (queries - last_queries) / elapsed)
        bps = max(0, (blocked - last_blocked) / elapsed)

    last_queries = queries
    last_blocked = blocked
    last_sample = now

    query_history.append(qps)
    blocked_history.append(bps)

    return qps, bps


# ============================================================================
# FORMATTING
# ============================================================================


def human_number(value):
    value = float(value)
    if value >= 1_000_000_000:
        return f"{value / 1e9:.2f}B"
    if value >= 1_000_000:
        return f"{value / 1e6:.2f}M"
    if value >= 1_000:
        return f"{value / 1e3:.1f}K"
    return f"{value:.0f}"


def rate(value):
    if value >= 1000:
        return f"{value / 1000:.1f}K/s"
    return f"{value:.1f}/s"


# ============================================================================
# CURSES HELPERS
# ============================================================================


def safe_add(stdscr, y, x, text, attr=0):
    height, width = stdscr.getmaxyx()
    if y < 0 or y >= height or x < 0 or x >= width:
        return
    try:
        stdscr.addnstr(y, x, str(text), max(0, width - x - 1), attr)
    except curses.error:
        pass


def title(stdscr, y, x, width, text):
    safe_add(
        stdscr, y, x,
        f" {text} ".ljust(width),
        curses.color_pair(CYAN) | curses.A_BOLD,
    )
    return y + 1


def spark(values, width):
    if not values:
        return ""
    values = list(values)
    if len(values) > width:
        values = values[-width:]
    maximum = max(values)
    if maximum <= 0:
        return "▁" * len(values)
    chars = "▁▂▃▄▅▆▇█"
    result = ""
    for value in values:
        index = int((value / maximum) * 7)
        index = max(0, min(7, index))
        result += chars[index]
    return result


def draw_graph(stdscr, y, x, width, label, values, color):
    safe_add(stdscr, y, x, f"{label:<5}", curses.A_BOLD)
    safe_add(
        stdscr, y, x + 6,
        spark(values, max(5, width - 7)),
        color | curses.A_BOLD,
    )


# ============================================================================
# PAGE: OVERVIEW
# ============================================================================


def page_overview(stdscr, x, width, stats, qps, bps, status):

    y = 3
    y = title(stdscr, y, x, width, "PI-HOLE STATUS")

    safe_add(stdscr, y, x, "FTL", curses.A_BOLD)
    safe_add(
        stdscr, y, x + 12,
        "✓ ONLINE" if status["ftl"] else "✗ DOWN",
        curses.color_pair(GREEN if status["ftl"] else RED) | curses.A_BOLD,
    )
    y += 1

    safe_add(stdscr, y, x, "Blocking", curses.A_BOLD)
    safe_add(
        stdscr, y, x + 12,
        "✓ ENABLED" if status["blocking"] else "○ DISABLED",
        curses.color_pair(
            GREEN if status["blocking"] else YELLOW
        ) | curses.A_BOLD,
    )
    y += 1

    safe_add(stdscr, y, x, "FTL version", curses.A_BOLD)
    safe_add(
        stdscr, y, x + 12, get_ftl_version(),
        curses.color_pair(CYAN) | curses.A_BOLD,
    )
    y += 1

    safe_add(stdscr, y, x, "Uptime", curses.A_BOLD)
    safe_add(
        stdscr, y, x + 12, get_uptime(),
        curses.color_pair(GREEN) | curses.A_BOLD,
    )
    y += 2

    y = title(stdscr, y, x, width, "QUERIES")

    rows = [
        ("Total", human_number(stats["queries"]), CYAN),
        ("Rate", rate(qps), GREEN),
        ("Blocked", human_number(stats["blocked"]), RED),
        ("Block rate", f"{stats['percent']:.1f}%", YELLOW),
        ("Domains", human_number(stats["domains"]), CYAN),
        ("Clients", human_number(stats["clients"]), CYAN),
    ]

    for label, value, color in rows:
        safe_add(stdscr, y, x, label, curses.A_BOLD)
        safe_add(
            stdscr, y, x + 12, value,
            curses.color_pair(color) | curses.A_BOLD,
        )
        y += 1

    y += 1
    y = title(stdscr, y, x, width, "LIVE TRAFFIC")

    draw_graph(
        stdscr, y, x, width, "QPS", query_history, curses.color_pair(GREEN)
    )
    y += 1
    draw_graph(
        stdscr, y, x, width, "BLK", blocked_history, curses.color_pair(RED)
    )


# ============================================================================
# PAGE: TRAFFIC
# ============================================================================


def page_traffic(stdscr, x, width, stats, qps, bps):

    y = 3
    y = title(stdscr, y, x, width, "LIVE DNS TRAFFIC")

    safe_add(stdscr, y, x, "Queries/sec", curses.A_BOLD)
    safe_add(
        stdscr, y, x + 16, rate(qps),
        curses.color_pair(GREEN) | curses.A_BOLD,
    )
    y += 1

    safe_add(stdscr, y, x, "Blocked/sec", curses.A_BOLD)
    safe_add(
        stdscr, y, x + 16, rate(bps),
        curses.color_pair(RED) | curses.A_BOLD,
    )
    y += 2

    y = title(stdscr, y, x, width, "QUERY HISTORY")

    draw_graph(
        stdscr, y, x, width, "QPS", query_history, curses.color_pair(GREEN)
    )
    y += 1
    draw_graph(
        stdscr, y, x, width, "BLK", blocked_history, curses.color_pair(RED)
    )
    y += 3

    y = title(stdscr, y, x, width, "TOTALS")

    safe_add(stdscr, y, x, "Queries", curses.A_BOLD)
    safe_add(stdscr, y, x + 16, human_number(stats["queries"]))
    y += 1

    safe_add(stdscr, y, x, "Blocked", curses.A_BOLD)
    safe_add(
        stdscr, y, x + 16, human_number(stats["blocked"]),
        curses.color_pair(RED) | curses.A_BOLD,
    )
    y += 1

    safe_add(stdscr, y, x, "Blocklist size", curses.A_BOLD)
    safe_add(stdscr, y, x + 16, human_number(stats["blocklist"]))


# ============================================================================
# PAGE: SYSTEM
# ============================================================================


def page_system(stdscr, x, width):

    y = 3
    y = title(stdscr, y, x, width, "SYSTEM")

    load = get_load()
    used, total, percent = get_memory()

    safe_add(stdscr, y, x, "Load", curses.A_BOLD)
    safe_add(
        stdscr, y, x + 12, f"{load:.2f}",
        curses.color_pair(
            GREEN if load < 2 else YELLOW if load < 5 else RED
        ) | curses.A_BOLD,
    )
    y += 1

    safe_add(stdscr, y, x, "Memory", curses.A_BOLD)
    safe_add(
        stdscr, y, x + 12, f"{percent:.1f}%",
        curses.color_pair(
            GREEN if percent < 80 else YELLOW if percent < 90 else RED
        ) | curses.A_BOLD,
    )
    y += 1

    safe_add(
        stdscr, y, x,
        f"{human_bytes(used)} / {human_bytes(total)}",
    )
    y += 2

    y = title(stdscr, y, x, width, "UPTIME")
    safe_add(
        stdscr, y, x, get_uptime(),
        curses.color_pair(GREEN) | curses.A_BOLD,
    )
    y += 3

    y = title(stdscr, y, x, width, "PI-HOLE")
    safe_add(stdscr, y, x, "FTL", curses.A_BOLD)
    safe_add(
        stdscr, y, x + 12, get_ftl_version(),
        curses.color_pair(CYAN) | curses.A_BOLD,
    )
    y += 1

    safe_add(stdscr, y, x, "API auth", curses.A_BOLD)
    safe_add(
        stdscr, y, x + 12,
        "✓ OK" if _last_error is None else "✗ FAILED",
        curses.color_pair(
            GREEN if _last_error is None else RED
        ) | curses.A_BOLD,
    )
    y += 1

    safe_add(stdscr, y, x, "Mode", curses.A_BOLD)
    safe_add(stdscr, y, x + 12, describe_target())


# ============================================================================
# RIGHT PANEL
# ============================================================================


def right_panel(stdscr, x, width, stats, qps, bps):

    y = 3
    y = title(stdscr, y, x, width, "AT A GLANCE")

    rows = [
        ("Queries", human_number(stats["queries"]), CYAN),
        ("QPS", rate(qps), GREEN),
        ("Blocked", human_number(stats["blocked"]), RED),
        ("Blocked/s", rate(bps), RED),
        ("Block %", f"{stats['percent']:.1f}%", YELLOW),
        ("Domains", human_number(stats["domains"]), CYAN),
        ("Clients", human_number(stats["clients"]), CYAN),
        ("Uptime", get_uptime(), GREEN),
    ]

    for label, value, color in rows:
        safe_add(stdscr, y, x, label, curses.A_BOLD)
        safe_add(
            stdscr, y, x + 15, value,
            curses.color_pair(color) | curses.A_BOLD,
        )
        y += 1

    y += 2
    y = title(stdscr, y, x, width, "TRAFFIC")

    draw_graph(
        stdscr, y, x, width, "QPS", query_history,
        curses.color_pair(GREEN) | curses.A_BOLD,
    )
    y += 1
    draw_graph(
        stdscr, y, x, width, "BLK", blocked_history,
        curses.color_pair(RED) | curses.A_BOLD,
    )


# ============================================================================
# MAIN DASHBOARD
# ============================================================================


def dashboard(stdscr):
    try:
        curses.curs_set(0)
    except curses.error:
        pass  # some terminals can't hide the cursor
    stdscr.nodelay(True)
    stdscr.keypad(True)

    curses.start_color()
    curses.use_default_colors()
    curses.init_pair(CYAN, curses.COLOR_CYAN, -1)
    curses.init_pair(GREEN, curses.COLOR_GREEN, -1)
    curses.init_pair(YELLOW, curses.COLOR_YELLOW, -1)
    curses.init_pair(RED, curses.COLOR_RED, -1)
    curses.init_pair(WHITE, curses.COLOR_WHITE, -1)

    pages = ["OVERVIEW", "TRAFFIC", "SYSTEM"]
    page = 0

    stats = {
        "queries": 0,
        "blocked": 0,
        "percent": 0,
        "domains": 0,
        "clients": 0,
        "blocklist": 0,
    }

    status = {"ftl": False, "blocking": False}

    qps = 0
    bps = 0
    last_refresh = 0

    while True:

        now = time.monotonic()

        if now - last_refresh >= ARGS.refresh:

            last_refresh = now

            raw_summary = get_stats_summary()

            # Only update on a successful fetch, so a transient hiccup keeps
            # the last known-good numbers, and the first good sample after an
            # outage isn't graphed as a huge spike from zero.
            if raw_summary is not None:
                stats = parse_stats(raw_summary)
                qps, bps = update_traffic(stats)

            status = get_status()

            stdscr.erase()
            height, width = stdscr.getmaxyx()

            # -----------------------------------------------------------
            # HEADER
            # -----------------------------------------------------------

            header = f" PI-HOLE  •  {HOSTNAME}  •  {pages[page]}"

            safe_add(
                stdscr, 0, 0, header,
                curses.color_pair(CYAN) | curses.A_BOLD,
            )

            timestamp = datetime.now().strftime("%a %b %d %H:%M:%S")

            safe_add(
                stdscr, 0, max(0, width - len(timestamp) - 1), timestamp,
                curses.color_pair(CYAN) | curses.A_BOLD,
            )

            safe_add(
                stdscr, 1, 0, "─" * max(1, width - 1),
                curses.color_pair(CYAN),
            )

            # -----------------------------------------------------------
            # TWO-COLUMN LAYOUT
            # -----------------------------------------------------------

            left_width = max(36, int(width * 0.43))
            right_x = left_width + 2
            right_width = max(20, width - right_x - 1)

            for row in range(2, height - 1):
                safe_add(
                    stdscr, row, left_width, "│",
                    curses.color_pair(CYAN),
                )

            # -----------------------------------------------------------
            # NO API SESSION
            # -----------------------------------------------------------

            if not status["ftl"]:

                safe_add(
                    stdscr, 4, 2, "✗ PI-HOLE API NOT AVAILABLE",
                    curses.color_pair(RED) | curses.A_BOLD,
                )
                safe_add(stdscr, 6, 2, f"Mode: {describe_target()}")

                error_lines = textwrap.wrap(
                    _last_error or "Unknown error", max(20, left_width - 4)
                )
                for offset, line in enumerate(error_lines):
                    safe_add(stdscr, 8 + offset, 2, line)

            else:

                # -------------------------------------------------------
                # LEFT PAGE
                # -------------------------------------------------------

                if page == 0:
                    page_overview(
                        stdscr, 1, left_width - 2, stats, qps, bps, status
                    )
                elif page == 1:
                    page_traffic(stdscr, 1, left_width - 2, stats, qps, bps)
                elif page == 2:
                    page_system(stdscr, 1, left_width - 2)

                # -------------------------------------------------------
                # RIGHT
                # -------------------------------------------------------

                right_panel(stdscr, right_x, right_width, stats, qps, bps)

            # -----------------------------------------------------------
            # FOOTER
            # -----------------------------------------------------------

            safe_add(
                stdscr, height - 1, 0,
                " ←/→ page   1-3 jump   r refresh   q quit",
                curses.color_pair(CYAN) | curses.A_BOLD,
            )

            stdscr.refresh()

        # -----------------------------------------------------------
        # KEYBOARD
        # -----------------------------------------------------------

        try:
            key = stdscr.getch()
        except curses.error:
            key = -1

        if key in (ord("q"), ord("Q")):
            break
        elif key in (curses.KEY_RIGHT, ord("l")):
            page = (page + 1) % len(pages)
            last_refresh = 0
        elif key in (curses.KEY_LEFT, ord("h")):
            page = (page - 1) % len(pages)
            last_refresh = 0
        elif key in (ord("1"), ord("2"), ord("3")):
            page = int(chr(key)) - 1
            last_refresh = 0
        elif key in (ord("r"), ord("R")):
            last_refresh = 0

        time.sleep(0.05)


# ============================================================================
# ENTRY
# ============================================================================


def check():
    """Print what was detected and one set of stats, without curses."""

    summary = get_stats_summary()
    print(f"Host:     {HOSTNAME}")
    print(f"Mode:     {describe_target()}")

    if summary is None:
        print(f"Error:    {_last_error}")
        return 1

    stats = parse_stats(summary)
    status = get_status()
    print(f"FTL:      {get_ftl_version()}")
    print(f"Blocking: {'enabled' if status['blocking'] else 'disabled'}")
    print(f"Queries:  {stats['queries']} ({stats['percent']:.1f}% blocked)")
    print(f"Lists:    {stats['blocklist']} domains")
    logout()
    return 0


def main():
    if ARGS.check:
        raise SystemExit(check())

    try:
        curses.wrapper(dashboard)
    except KeyboardInterrupt:
        pass
    finally:
        logout()


if __name__ == "__main__":
    main()
