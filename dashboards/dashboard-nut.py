#!/usr/bin/env python3

import curses
import socket
import subprocess
import time
from collections import deque
from datetime import datetime


# ============================================================================
# CONFIG
# ============================================================================

# Nothing here is host-specific: the UPS list comes from the local upsd
# (`upsc -l localhost`), so the same file runs on any NUT server.

HOST_LABEL = socket.gethostname().split(".")[0]

NUT_HOST = "localhost"

# NUT server (upsd) listen port, used for the client-connection check
NUT_PORT = 3493

# systemd units to watch. nut-driver@<ups> is added for each UPS found.
SERVICES = ["nut-server", "nut-monitor"]

# Filled in by discover_upses(), e.g. ["office-apc@localhost"]
UPS_NAMES = []

REFRESH_SECONDS = 2

HISTORY_LENGTH = 30          # Number of samples kept for sparklines

PAGE_NAMES = [
    "OVERVIEW",
    "BATTERY",
    "POWER",
    "SERVICES",
    "SYSTEM",
]

# Pages that show the selected UPS (the others are about the host)
UPS_PAGES = (0, 1, 2)


# ============================================================================
# COMMAND HELPERS
# ============================================================================

def run_command(command, timeout=3):
    """
    Run a command, returning stdout only on a zero exit code.

    Use this for commands where a non-zero exit means "this command's
    output is not meaningful data" (e.g. `upsc` against an unreachable
    upsd, or a UPS name that doesn't exist). Do NOT use this for
    commands like `systemctl is-active` where a non-zero exit is
    itself meaningful and stdout is still valid — use
    run_command_raw() for those instead.
    """

    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
        )

        if result.returncode != 0:
            return ""

        return result.stdout.strip()

    except Exception:
        return ""


def run_command_raw(command, timeout=3):
    """
    Run a command and return (stdout, returncode) regardless of exit
    status. Used for commands where a non-zero exit code is a normal,
    meaningful result rather than a failure to fetch data —
    `systemctl is-active` returns 3 for "inactive" and 1 for "failed",
    and that text is exactly what we want to display.
    """

    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
        )

        return result.stdout.strip(), result.returncode

    except Exception:
        return "", -1


# ============================================================================
# NUMBER HELPERS
# ============================================================================

def safe_float(value):

    try:
        return float(value)

    except (TypeError, ValueError):
        return None


def fmt_percent(value):

    if value is None:
        return "N/A"

    return f"{value:.0f}%"


def fmt_voltage(value):

    if value is None:
        return "N/A"

    return f"{value:.1f} V"


def fmt_hz(value):

    if value is None:
        return "N/A"

    return f"{value:.1f} Hz"


def fmt_seconds(value):
    """
    Convert a battery.runtime style value (seconds, possibly a
    string or float) into a human string like "1h 12m".
    """

    seconds = safe_float(value)

    if seconds is None:
        return "Unknown"

    seconds = int(seconds)

    days, remainder = divmod(seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, secs = divmod(remainder, 60)

    if days:
        return f"{days}d {hours}h {minutes}m"

    if hours:
        return f"{hours}h {minutes}m"

    if minutes:
        return f"{minutes}m {secs}s"

    return f"{secs}s"


# ============================================================================
# NUT (upsc) PARSING
# ============================================================================

def get_ups_vars(ups_name):
    """
    Parse `upsc <ups_name>` output, which is plain "key: value" lines,
    e.g.:

        battery.charge: 100
        ups.status: OL

    Returns None if upsc failed (upsd not running, wrong UPS name,
    etc.) rather than an empty dict, so the UI can distinguish
    "UPS not reachable" from "UPS reachable but reports nothing".
    """

    output = run_command(["upsc", ups_name])

    if not output:
        return None

    data = {}

    for line in output.splitlines():

        line = line.strip()

        if not line or ":" not in line:
            continue

        key, value = line.split(":", 1)

        data[key.strip()] = value.strip()

    return data


def short_name(ups_name):
    """office-apc@localhost -> office-apc"""

    return ups_name.split("@", 1)[0]


def status_label_and_color(status_raw):
    """
    ups.status is a space-separated set of flags, e.g. "OL", "OB LB",
    "OL CHRG". Boil that down to one human label and a color pair.
    """

    if not status_raw:
        return "UNKNOWN", 5

    tokens = status_raw.split()

    if "LB" in tokens:
        return "LOW BATTERY", 4

    if "OB" in tokens:
        return "ON BATTERY", 4

    if "OL" in tokens:

        if "CHRG" in tokens:
            return "CHARGING", 5

        return "ONLINE", 3

    return status_raw, 5


# ============================================================================
# SERVICE / CLIENT CHECKS
# ============================================================================

def get_service_status(service):
    """
    Returns one of: active, inactive, failed, activating,
    deactivating, unknown.
    """

    output, _ = run_command_raw(
        ["systemctl", "is-active", service]
    )

    return output.strip() if output else "unknown"


def service_color(status):

    if status == "active":
        return 3  # green

    if status in ("activating", "deactivating"):
        return 5  # yellow

    return 4  # red (inactive / failed / unknown)


def get_nut_clients():
    """
    Parse `ss -tn sport = :NUT_PORT` to list connected upsd clients.
    Returns a list of "ip:port" strings for the peer side of each
    established connection. Empty list if none, or if `ss` itself
    is unavailable.
    """

    output = run_command(
        ["ss", "-tn", "sport", "=", f":{NUT_PORT}"]
    )

    if not output:
        return []

    lines = output.splitlines()

    clients = []

    for line in lines[1:]:  # skip the "State Recv-Q ..." header

        parts = line.split()

        if len(parts) >= 5:
            clients.append(parts[4])

    return clients


# ============================================================================
# HISTORY
# ============================================================================

def new_history():

    return {
        key: deque(maxlen=HISTORY_LENGTH)
        for key in ("charge", "load", "battery_voltage", "input_voltage")
    }


# One set of sparkline samples per UPS, filled in by discover_upses()
histories = {}


def discover_upses():
    """
    Ask upsd which UPSes it serves. Does nothing if upsd isn't
    answering; the main loop calls this again until it is.
    """

    for name in run_command(["upsc", "-l", NUT_HOST]).split():

        ups_name = f"{name}@{NUT_HOST}"

        UPS_NAMES.append(ups_name)
        SERVICES.append(f"nut-driver@{name}")
        histories[ups_name] = new_history()


def update_history(history, ups_vars):

    charge = safe_float(ups_vars.get("battery.charge"))
    load = safe_float(ups_vars.get("ups.load"))
    battery_voltage = safe_float(ups_vars.get("battery.voltage"))
    input_voltage = safe_float(ups_vars.get("input.voltage"))

    history["charge"].append(charge or 0)
    history["load"].append(load or 0)
    history["battery_voltage"].append(battery_voltage or 0)
    history["input_voltage"].append(input_voltage or 0)


# ============================================================================
# SYSTEM STATS  (generic host stats — identical role to wg_dashboard's
# SYSTEM page; pi2b is just another host)
# ============================================================================

previous_cpu = None


def get_cpu_usage():

    global previous_cpu

    try:

        with open("/proc/stat", "r") as f:
            line = f.readline()

        values = list(map(int, line.split()[1:]))

        idle = values[3] + values[4]
        total = sum(values)

        current = (total, idle)

        if previous_cpu is None:
            previous_cpu = current
            return 0.0

        previous_total, previous_idle = previous_cpu

        total_delta = total - previous_total
        idle_delta = idle - previous_idle

        previous_cpu = current

        if total_delta <= 0:
            return 0.0

        return 100.0 * (1.0 - idle_delta / total_delta)

    except Exception:
        return 0.0


def get_memory():

    try:

        values = {}

        with open("/proc/meminfo") as f:

            for line in f:

                parts = line.split()

                if len(parts) >= 2:
                    values[parts[0].rstrip(":")] = int(parts[1])

        total = values.get("MemTotal", 0)
        available = values.get("MemAvailable", 0)

        used = total - available

        percent = used / total * 100 if total else 0

        return used * 1024, total * 1024, percent

    except Exception:
        return 0, 0, 0


def get_load():

    try:
        import os
        return os.getloadavg()

    except Exception:
        return (0.0, 0.0, 0.0)


def get_uptime():

    try:

        with open("/proc/uptime") as f:
            seconds = int(float(f.read().split()[0]))

        days, remainder = divmod(seconds, 86400)
        hours, remainder = divmod(remainder, 3600)
        minutes, _ = divmod(remainder, 60)

        if days:
            return f"{days}d {hours}h {minutes}m"

        return f"{hours}h {minutes}m"

    except Exception:
        return "Unknown"


# ============================================================================
# UI HELPERS  (identical to wg_dashboard.py, unchanged)
# ============================================================================

def safe_addstr(stdscr, y, x, text, attr=0):

    height, width = stdscr.getmaxyx()

    if y < 0 or y >= height:
        return

    if x < 0 or x >= width:
        return

    length = max(0, width - x - 1)

    try:
        stdscr.addnstr(y, x, str(text), length, attr)

    except curses.error:
        pass


def truncate(text, width):

    text = str(text)

    if len(text) <= width:
        return text

    if width <= 3:
        return text[:width]

    return text[:width - 3] + "..."


def title(stdscr, y, x, width, text):

    safe_addstr(
        stdscr,
        y,
        x,
        f" {text} ".ljust(width),
        curses.color_pair(2) | curses.A_BOLD,
    )


def section(stdscr, y, x, width, text):

    title(stdscr, y, x, width, text)

    return y + 1


# ============================================================================
# SPARKLINE / BAR  (identical to wg_dashboard.py, unchanged)
# ============================================================================

def sparkline(values, width):

    if width <= 0:
        return ""

    if not values:
        return " " * width

    values = list(values)

    if len(values) > width:
        values = values[-width:]

    maximum = max(values)

    if maximum <= 0:
        return "▁" * len(values)

    chars = "▁▂▃▄▅▆▇█"

    result = ""

    for value in values:

        index = int((value / maximum) * (len(chars) - 1))
        index = max(0, min(len(chars) - 1, index))

        result += chars[index]

    return result


def graph(stdscr, y, x, width, label, values, color):

    available = max(5, width - len(label) - 2)

    line = sparkline(values, available)

    safe_addstr(stdscr, y, x, f"{label:<5}", curses.A_BOLD)
    safe_addstr(stdscr, y, x + 6, line, color)


def bar(value, width=20):

    value = max(0, min(100, float(value)))

    filled = int(width * value / 100)

    return "█" * filled + "░" * (width - filled)


# ============================================================================
# HEADER
# ============================================================================

def draw_header(stdscr, page, ups_name):

    height, width = stdscr.getmaxyx()

    text = f" NUT UPS  •  {HOST_LABEL}  •  {PAGE_NAMES[page]} "

    if ups_name and page in UPS_PAGES:
        text += f" •  {short_name(ups_name)} "

    safe_addstr(
        stdscr, 0, 0, text,
        curses.color_pair(2) | curses.A_BOLD,
    )

    timestamp = datetime.now().strftime("%a %b %d %H:%M:%S")

    safe_addstr(
        stdscr,
        0,
        max(0, width - len(timestamp) - 1),
        timestamp,
        curses.color_pair(2) | curses.A_BOLD,
    )

    safe_addstr(
        stdscr, 1, 0, "─" * max(1, width - 1),
        curses.color_pair(2),
    )


# ============================================================================
# PAGE 1 — OVERVIEW
# ============================================================================

def draw_overview(stdscr, x, width, ups_vars, history, charge, load):

    y = 3

    model = ups_vars.get(
        "device.model",
        ups_vars.get("ups.model", "Unknown model"),
    )

    mfr = ups_vars.get("device.mfr", ups_vars.get("ups.mfr", ""))

    y = section(stdscr, y, x, width, "UPS")

    safe_addstr(stdscr, y, x, truncate(f"{mfr} {model}".strip(), width))

    y += 2

    status_raw = ups_vars.get("ups.status", "")

    label, color = status_label_and_color(status_raw)

    y = section(stdscr, y, x, width, "STATUS")

    safe_addstr(
        stdscr, y, x, f"● {label}",
        curses.color_pair(color) | curses.A_BOLD,
    )

    safe_addstr(
        stdscr, y, x + 20,
        f"({status_raw})" if status_raw else "",
        curses.color_pair(2),
    )

    y += 2

    y = section(stdscr, y, x, width, "BATTERY")

    safe_addstr(stdscr, y, x, "Charge", curses.A_BOLD)

    charge_color = (
        curses.color_pair(3) if (charge or 0) >= 50
        else curses.color_pair(5) if (charge or 0) >= 20
        else curses.color_pair(4)
    )

    safe_addstr(
        stdscr, y, x + 12, fmt_percent(charge),
        charge_color | curses.A_BOLD,
    )

    y += 1

    safe_addstr(stdscr, y, x, "Runtime", curses.A_BOLD)

    safe_addstr(
        stdscr, y, x + 12,
        fmt_seconds(ups_vars.get("battery.runtime")),
    )

    y += 1

    safe_addstr(stdscr, y, x, "Load", curses.A_BOLD)

    load_color = (
        curses.color_pair(3) if (load or 0) < 60
        else curses.color_pair(5) if (load or 0) < 85
        else curses.color_pair(4)
    )

    safe_addstr(
        stdscr, y, x + 12, fmt_percent(load),
        load_color | curses.A_BOLD,
    )

    y += 2

    y = section(stdscr, y, x, width, "TRENDS")

    graph(stdscr, y, x, width, "CHG", history["charge"], curses.color_pair(3))

    y += 1

    graph(stdscr, y, x, width, "LOAD", history["load"], curses.color_pair(2))


# ============================================================================
# PAGE 2 — BATTERY
# ============================================================================

def draw_battery(stdscr, x, width, ups_vars, history, charge, batt_v):

    y = 3

    y = section(stdscr, y, x, width, "CHARGE")

    charge_color = (
        curses.color_pair(3) if (charge or 0) >= 50
        else curses.color_pair(5) if (charge or 0) >= 20
        else curses.color_pair(4)
    )

    safe_addstr(
        stdscr, y, x,
        bar(charge or 0, min(24, width - 12)),
        charge_color,
    )

    safe_addstr(
        stdscr, y, x + 27, fmt_percent(charge),
        curses.A_BOLD,
    )

    y += 2

    y = section(stdscr, y, x, width, "DETAILS")

    safe_addstr(stdscr, y, x, "Voltage", curses.A_BOLD)
    safe_addstr(stdscr, y, x + 14, fmt_voltage(batt_v))

    y += 1

    safe_addstr(stdscr, y, x, "Low charge", curses.A_BOLD)
    safe_addstr(
        stdscr, y, x + 14,
        fmt_percent(safe_float(ups_vars.get("battery.charge.low"))),
    )

    y += 1

    safe_addstr(stdscr, y, x, "Runtime", curses.A_BOLD)
    safe_addstr(
        stdscr, y, x + 14,
        fmt_seconds(ups_vars.get("battery.runtime")),
    )

    y += 1

    safe_addstr(stdscr, y, x, "Runtime low", curses.A_BOLD)
    safe_addstr(
        stdscr, y, x + 14,
        fmt_seconds(ups_vars.get("battery.runtime.low")),
    )

    y += 1

    safe_addstr(stdscr, y, x, "Type", curses.A_BOLD)
    safe_addstr(
        stdscr, y, x + 14,
        ups_vars.get("battery.type", "N/A"),
    )

    y += 2

    y = section(stdscr, y, x, width, "TRENDS")

    graph(stdscr, y, x, width, "CHG", history["charge"], curses.color_pair(3))

    y += 1

    graph(
        stdscr, y, x, width, "VOLT",
        history["battery_voltage"], curses.color_pair(2),
    )


# ============================================================================
# PAGE 3 — POWER
# ============================================================================

def draw_power(stdscr, x, width, ups_vars, history, load, in_v):

    y = 3

    y = section(stdscr, y, x, width, "INPUT")

    safe_addstr(stdscr, y, x, "Voltage", curses.A_BOLD)
    safe_addstr(stdscr, y, x + 14, fmt_voltage(in_v))

    y += 1

    safe_addstr(stdscr, y, x, "Frequency", curses.A_BOLD)
    safe_addstr(
        stdscr, y, x + 14,
        fmt_hz(safe_float(ups_vars.get("input.frequency"))),
    )

    y += 2

    y = section(stdscr, y, x, width, "OUTPUT")

    safe_addstr(stdscr, y, x, "Voltage", curses.A_BOLD)
    safe_addstr(
        stdscr, y, x + 14,
        fmt_voltage(safe_float(ups_vars.get("output.voltage"))),
    )

    y += 2

    y = section(stdscr, y, x, width, "LOAD")

    load_color = (
        curses.color_pair(3) if (load or 0) < 60
        else curses.color_pair(5) if (load or 0) < 85
        else curses.color_pair(4)
    )

    safe_addstr(
        stdscr, y, x,
        bar(load or 0, min(24, width - 12)),
        load_color,
    )

    safe_addstr(stdscr, y, x + 27, fmt_percent(load), curses.A_BOLD)

    y += 2

    y = section(stdscr, y, x, width, "TRENDS")

    graph(
        stdscr, y, x, width, "VOLT",
        history["input_voltage"], curses.color_pair(3),
    )

    y += 1

    graph(stdscr, y, x, width, "LOAD", history["load"], curses.color_pair(2))


# ============================================================================
# PAGE 4 — SERVICES
# ============================================================================

def draw_services(stdscr, x, width):

    y = 3

    y = section(stdscr, y, x, width, "NUT SERVICES")

    for service in SERVICES:

        status = get_service_status(service)

        color = curses.color_pair(service_color(status)) | curses.A_BOLD

        marker = "●" if status == "active" else "○"

        safe_addstr(
            stdscr, y, x,
            f"{marker} {truncate(service, width - 14)}",
            color,
        )

        safe_addstr(
            stdscr, y, x + width - 12,
            status.upper(),
            color,
        )

        y += 1

    y += 1

    y = section(stdscr, y, x, width, "CONNECTED CLIENTS")

    clients = get_nut_clients()

    if not clients:

        safe_addstr(
            stdscr, y, x, "None connected",
            curses.color_pair(5),
        )

    else:

        for client in clients:

            safe_addstr(
                stdscr, y, x,
                truncate(f"→ {client}", width),
            )

            y += 1

            if y >= stdscr.getmaxyx()[0] - 3:
                break


# ============================================================================
# PAGE 5 — SYSTEM  (identical structure to wg_dashboard.py's SYSTEM page)
# ============================================================================

def draw_system(stdscr, x, width):

    y = 3

    cpu = get_cpu_usage()
    mem_used, mem_total, mem_percent = get_memory()
    load1, load5, load15 = get_load()
    uptime = get_uptime()

    y = section(stdscr, y, x, width, "CPU")

    cpu_color = (
        curses.color_pair(3) if cpu < 80
        else curses.color_pair(5) if cpu < 90
        else curses.color_pair(4)
    )

    safe_addstr(
        stdscr, y, x,
        bar(cpu, min(24, width - 12)),
        cpu_color,
    )

    safe_addstr(stdscr, y, x + 27, f"{cpu:.1f}%", curses.A_BOLD)

    y += 2

    y = section(stdscr, y, x, width, "MEMORY")

    mem_color = (
        curses.color_pair(3) if mem_percent < 80
        else curses.color_pair(5) if mem_percent < 90
        else curses.color_pair(4)
    )

    safe_addstr(
        stdscr, y, x,
        bar(mem_percent, min(24, width - 12)),
        mem_color,
    )

    safe_addstr(stdscr, y, x + 27, f"{mem_percent:.1f}%", curses.A_BOLD)

    y += 1

    def human_bytes(value):

        value = float(value)

        for unit in ["B", "KiB", "MiB", "GiB", "TiB"]:

            if abs(value) < 1024:

                if unit == "B":
                    return f"{value:.0f} {unit}"

                return f"{value:.1f} {unit}"

            value /= 1024

        return f"{value:.1f} PiB"

    safe_addstr(
        stdscr, y, x,
        f"{human_bytes(mem_used)} / {human_bytes(mem_total)}",
    )

    y += 2

    y = section(stdscr, y, x, width, "LOAD AVERAGE")

    safe_addstr(
        stdscr, y, x,
        f"{load1:.2f}   {load5:.2f}   {load15:.2f}",
        curses.A_BOLD,
    )

    y += 2

    y = section(stdscr, y, x, width, "UPTIME")

    safe_addstr(
        stdscr, y, x, uptime,
        curses.color_pair(3) | curses.A_BOLD,
    )


# ============================================================================
# RIGHT SIDE — always-on status for every UPS, plus services
# ============================================================================

def draw_unavailable(stdscr, x, ups_name):

    safe_addstr(
        stdscr, 4, x, "✗ NUT DATA NOT AVAILABLE",
        curses.color_pair(4) | curses.A_BOLD,
    )

    command = f"upsc {ups_name}" if ups_name else f"upsc -l {NUT_HOST}"

    safe_addstr(stdscr, 6, x, f"No answer from `{command}`.")
    safe_addstr(stdscr, 7, x, "Check that nut-server and the UPS driver are")
    safe_addstr(stdscr, 8, x, "running on this host.")


def draw_glance(stdscr, x, width, readings, selected):

    height = stdscr.getmaxyx()[0]

    y = 3

    if not UPS_NAMES:

        title(stdscr, y, x, width, "UPS")

        safe_addstr(
            stdscr, y + 1, x, "✗ NO UPS FOUND",
            curses.color_pair(4) | curses.A_BOLD,
        )

        y += 3

    for index, ups_name in enumerate(UPS_NAMES):

        marker = "▶" if index == selected else " "

        title(
            stdscr, y, x, width,
            truncate(f"{marker} {short_name(ups_name)}", width - 2),
        )

        y += 1

        ups_vars = readings[ups_name]

        if not ups_vars:

            safe_addstr(
                stdscr, y, x, "✗ NO DATA",
                curses.color_pair(4) | curses.A_BOLD,
            )

            y += 2
            continue

        label, color = status_label_and_color(
            ups_vars.get("ups.status", "")
        )

        safe_addstr(
            stdscr, y, x, f"● {label}",
            curses.color_pair(color) | curses.A_BOLD,
        )

        y += 1

        for name, value in (
            ("Charge", fmt_percent(safe_float(ups_vars.get("battery.charge")))),
            ("Load", fmt_percent(safe_float(ups_vars.get("ups.load")))),
            ("Runtime", fmt_seconds(ups_vars.get("battery.runtime"))),
        ):

            safe_addstr(stdscr, y, x, name, curses.A_BOLD)
            safe_addstr(stdscr, y, x + 10, value)

            y += 1

        y += 1

    if y >= height - 2:
        return

    title(stdscr, y, x, width, "SERVICES")

    y += 1

    for service in SERVICES:

        if y >= height - 1:
            break

        status = get_service_status(service)

        marker = "●" if status == "active" else "○"

        safe_addstr(
            stdscr, y, x,
            f"{marker} " + truncate(service, width - 3),
            curses.color_pair(service_color(status)) | curses.A_BOLD,
        )

        y += 1


# ============================================================================
# MAIN DASHBOARD
# ============================================================================

def dashboard(stdscr):

    curses.curs_set(0)

    stdscr.nodelay(True)
    stdscr.keypad(True)

    curses.start_color()

    try:

        curses.use_default_colors()

        curses.init_pair(1, curses.COLOR_WHITE, -1)
        curses.init_pair(2, curses.COLOR_CYAN, -1)
        curses.init_pair(3, curses.COLOR_GREEN, -1)
        curses.init_pair(4, curses.COLOR_RED, -1)
        curses.init_pair(5, curses.COLOR_YELLOW, -1)
        curses.init_pair(6, curses.COLOR_WHITE, -1)

    except curses.error:
        pass

    page = 0

    selected = 0            # index into UPS_NAMES

    last_refresh = 0        # 0 = redraw now
    last_poll = None        # when upsc last ran

    readings = {}           # ups name -> latest upsc values

    while True:

        now = time.monotonic()

        if last_refresh == 0 or now - last_refresh >= REFRESH_SECONDS:

            last_refresh = now

            # Key presses redraw at once, but only poll (and add a
            # sparkline sample) on the normal interval.
            if last_poll is None or now - last_poll >= REFRESH_SECONDS:

                last_poll = now

                if not UPS_NAMES:
                    discover_upses()

                for name in UPS_NAMES:

                    readings[name] = get_ups_vars(name)

                    if readings[name]:
                        update_history(histories[name], readings[name])

            ups_name = UPS_NAMES[selected] if UPS_NAMES else None
            ups_vars = readings.get(ups_name)
            history = histories.get(ups_name)

            stdscr.erase()

            height, width = stdscr.getmaxyx()

            # -----------------------------------------------------------
            # HEADER
            # -----------------------------------------------------------

            draw_header(stdscr, page, ups_name)

            # -----------------------------------------------------------
            # TWO COLUMN LAYOUT
            # -----------------------------------------------------------

            left_width = max(38, int(width * 0.55))

            right_x = left_width + 2

            right_width = width - right_x - 1

            for row in range(2, max(2, height - 1)):

                safe_addstr(
                    stdscr, row, left_width, "│",
                    curses.color_pair(2),
                )

            # -----------------------------------------------------------
            # LEFT SIDE — current page
            # -----------------------------------------------------------

            if page == 3:

                draw_services(stdscr, 1, left_width - 2)

            elif page == 4:

                draw_system(stdscr, 1, left_width - 2)

            elif not ups_vars:

                draw_unavailable(stdscr, 2, ups_name)

            else:

                charge = safe_float(ups_vars.get("battery.charge"))
                load = safe_float(ups_vars.get("ups.load"))
                batt_v = safe_float(ups_vars.get("battery.voltage"))
                in_v = safe_float(ups_vars.get("input.voltage"))

                if page == 0:

                    draw_overview(
                        stdscr, 1, left_width - 2,
                        ups_vars, history, charge, load,
                    )

                elif page == 1:

                    draw_battery(
                        stdscr, 1, left_width - 2,
                        ups_vars, history, charge, batt_v,
                    )

                elif page == 2:

                    draw_power(
                        stdscr, 1, left_width - 2,
                        ups_vars, history, load, in_v,
                    )

            # -----------------------------------------------------------
            # RIGHT SIDE
            # -----------------------------------------------------------

            draw_glance(stdscr, right_x, right_width, readings, selected)

            # -----------------------------------------------------------
            # FOOTER
            # -----------------------------------------------------------

            footer = " ←/→ page   1-5 jump   u/Tab switch UPS   r refresh   q quit"

            safe_addstr(
                stdscr, height - 1, 0, footer,
                curses.color_pair(2) | curses.A_BOLD,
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
            page = (page + 1) % len(PAGE_NAMES)
            last_refresh = 0

        elif key in (curses.KEY_LEFT, ord("h")):
            page = (page - 1) % len(PAGE_NAMES)
            last_refresh = 0

        elif key == ord("1"):
            page = 0
            last_refresh = 0

        elif key == ord("2"):
            page = 1
            last_refresh = 0

        elif key == ord("3"):
            page = 2
            last_refresh = 0

        elif key == ord("4"):
            page = 3
            last_refresh = 0

        elif key == ord("5"):
            page = 4
            last_refresh = 0

        elif key in (ord("u"), ord("U"), ord("\t")):
            selected = (selected + 1) % max(1, len(UPS_NAMES))
            last_refresh = 0

        elif key in (ord("r"), ord("R")):
            last_poll = None
            last_refresh = 0

        time.sleep(0.05)


# ============================================================================
# ENTRY POINT
# ============================================================================

def main():

    try:
        curses.wrapper(dashboard)

    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()