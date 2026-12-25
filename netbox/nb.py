"""Shared by the loaders: a small NetBox client that creates and updates, never deletes.

The API token comes from ~/.netbox-token.
"""
import json
import os
import pathlib
import sys
import urllib.error
import urllib.parse
import urllib.request

URL = os.environ.get("NETBOX_URL", "http://10.79.20.111:8000") + "/api/"
CHECK = sys.argv[1:] == ["--check"]
GUESTS = "virtualization/virtual-machines"
AUTH = "Bearer " + pathlib.Path("~/.netbox-token").expanduser().read_text().strip()


def call(method, path, body=None):
    headers = {"Authorization": AUTH, "Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(URL + path, None if body is None else json.dumps(body).encode(),
                                 headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        sys.exit(f"{method} {path}: HTTP {e.code} {e.read()[:500].decode(errors='replace')}")
    except urllib.error.URLError as e:
        sys.exit(f"cannot reach {URL}: {e.reason}")


def flat(value):
    """NetBox returns choices as {value, label} and related objects as {id, ...}."""
    if isinstance(value, dict):
        return value.get("value", value.get("id"))
    if isinstance(value, list):
        return sorted(flat(v) for v in value)
    return value


def show(value):
    """The old value in words: a related object by name, not by its id."""
    if isinstance(value, dict) and "display" in value:
        return repr(value["display"])
    return repr(flat(value) if not isinstance(value, dict) or "value" in value else value)


def differs(have, want):
    """Custom fields are compared one by one, so fields we don't manage are left alone."""
    if isinstance(want, dict):
        return any((have or {}).get(k) != v for k, v in want.items())
    return flat(have) != want


class Loader:
    def __init__(self, apply):
        self.apply = apply
        self.count = {"ok": 0, "create": 0, "update": 0, "extra": 0}
        self.seen = {}  # (path, id) -> object as NetBox last returned it
        self.created = set()

    def ensure(self, path, find, fields, owner=""):
        """Make one object match; return its id, or None if a dry run would create it."""
        # Filters on a related object end in _id (site_id); the field itself doesn't (site).
        want = {**{k: v for k, v in find.items() if not k.endswith("_id")}, **fields}
        label = f"{path.split('/')[1]:11} {want.get('name') or want.get('prefix') or want.get('address') or want.get('start_address') or want.get('model')}" + (f" on {owner}" if owner else "")
        found = [] if None in find.values() else call("GET", f"{path}/?" + urllib.parse.urlencode(find))["results"]
        if len(found) > 1:
            sys.exit(f"{label}: {len(found)} matches in NetBox, expected at most one")
        if not found:
            self.count["create"] += 1
            print(f"create  {label}")
            if not self.apply:
                return None
            new = call("POST", f"{path}/", {k: v for k, v in want.items() if v is not None})
            self.created.add((path, new["id"]))
            self.seen[path, new["id"]] = new
            return new["id"]
        self.seen[path, found[0]["id"]] = found[0]
        diff = {k: v for k, v in fields.items() if differs(found[0].get(k), v)}
        if CHECK and path == GUESTS and set(diff) == {"status"}:
            # Guests are started and stopped all the time. That is recorded, not reported.
            call("PATCH", f"{path}/{found[0]['id']}/", diff)
            print(f"power   guest       {found[0]['name']}: {flat(found[0]['status'])} -> {diff['status']} (recorded)")
            diff = {}
        if diff:
            self.count["update"] += 1
            print(f"update  {label}: " + ", ".join(f"{k} {show(found[0].get(k))} -> {v!r}" for k, v in diff.items()))
            if self.apply:
                call("PATCH", f"{path}/{found[0]['id']}/", diff)
        else:
            self.count["ok"] += 1
        return found[0]["id"]

    def extra(self, kind, text):
        """Something in NetBox that shouldn't be. Never deleted, only listed."""
        self.count["extra"] += 1
        print(f"extra   {kind:11} {text}")


def report(count, apply):
    if apply:
        print(f"created {count['create']}, updated {count['update']}, already right {count['ok']}")
    else:
        print(f"{count['ok']} already right, {count['create']} to create, {count['update']} to update")


def run(load, doc):
    """Dry run; or --apply, then a second pass that must find nothing to do; or --check, a
    dry run that exits 1 on any difference and only records guests started or stopped.
    load(apply) returns (counts, problems)."""
    if sys.argv[1:] not in ([], ["--apply"], ["--check"]):
        sys.exit(doc)
    apply = sys.argv[1:] == ["--apply"]
    count, problems = load(apply)
    report(count, apply)
    if apply:
        print("\nreading back:")
        count, problems = load(False)
        if count["create"] or count["update"]:
            sys.exit("FAILED: NetBox does not match")
        print(f"PASS: all {count['ok']} objects match")
    if problems:
        sys.exit(f"{problems} problems need a person, see above")
    if CHECK and (count["create"] or count["update"] or count["extra"]):
        sys.exit("DRIFT: NetBox and the real thing differ, see above")
