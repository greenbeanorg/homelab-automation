#!/usr/bin/env python3
"""Read and change wiki pages from the command line, over XWiki's REST API.

  wiki-page.py get  PAGE FILE    save a page's source to FILE
  wiki-page.py put  PAGE FILE    show what would change, ask, then save FILE as the page
  wiki-page.py edit PAGE         the same with $EDITOR (vi unless set)

PAGE is the path after /bin/view/, such as Operations/Services/NetBox/Operations.
Only existing pages, and only their text: title and syntax stay as they are. Every save is
a new version, so the page's History tab can undo it. The password is asked for each time
and never stored. The wiki is plain http, so run this from inside the home network only.
"""
import base64
import difflib
import getpass
import os
import pathlib
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

WIKI = os.environ.get("WIKI_URL", "http://wiki.greenbean.org/xwiki")
USER = os.environ.get("WIKI_USER", "aba")
NS = "http://www.xwiki.org"


def call(page, auth, body=None):
    spaces = "/".join("spaces/" + urllib.parse.quote(p, safe="") for p in page.strip("/").split("/"))
    headers = {"Authorization": auth, "Accept": "application/xml"}
    if body is not None:
        headers["Content-Type"] = "application/xml; charset=UTF-8"
    req = urllib.request.Request(f"{WIKI}/rest/wikis/xwiki/{spaces}/pages/WebHome", body, headers,
                                 method="GET" if body is None else "PUT")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        why = {401: "wrong password, or no right to do this", 404: "no such page"}.get(e.code, e.reason)
        sys.exit(f"{page}: HTTP {e.code}, {why}")
    except urllib.error.URLError as e:
        sys.exit(f"cannot reach {WIKI}: {e.reason}")


def read(page, auth):
    """(text, version)"""
    root = ET.fromstring(call(page, auth))
    content = root.find(f"{{{NS}}}content")
    if content is None:
        sys.exit(f"{page}: the answer has no content in it")
    return tidy(content.text or ""), root.findtext(f"{{{NS}}}version")


def tidy(text):
    return text.replace("\r\n", "\n").rstrip("\n") + "\n"


def save(page, auth, new, base=None):
    """base is the version the edit started from; None skips that check."""
    old, version = read(page, auth)
    if base and version != base:
        sys.exit(f"{page} changed while you were editing (version {base} -> {version}). Nothing saved.")
    if not new.strip():
        sys.exit("The new text is empty. Nothing saved.")
    if new == old:
        sys.exit("No changes.")
    sys.stdout.writelines(difflib.unified_diff(old.splitlines(True), new.splitlines(True), f"wiki, version {version}", "new", n=1))
    if input(f"\nSave this to {page}? [y/N] ").strip().lower() != "y":
        sys.exit("Nothing saved.")
    root = ET.Element(f"{{{NS}}}page")
    ET.SubElement(root, f"{{{NS}}}content").text = new
    call(page, auth, ET.tostring(root, encoding="utf-8", xml_declaration=True))
    now, after = read(page, auth)
    if now != new:
        sys.exit("FAILED: the wiki does not hold the new text. Check the page's History tab.")
    print(f"PASS: saved as version {after} (was {version})")


def main():
    args = sys.argv[1:]
    if [len(args), *args[:1]] not in ([3, "get"], [3, "put"], [2, "edit"]):
        sys.exit(__doc__)
    page = args[1]
    new = tidy(pathlib.Path(args[2]).read_text("utf-8")) if args[0] == "put" else None
    typed = getpass.getpass(f"wiki password for {USER}: ")
    auth = "Basic " + base64.b64encode(f"{USER}:{typed}".encode()).decode()
    if args[0] == "put":
        save(page, auth, new)
        return
    text, version = read(page, auth)
    if args[0] == "get":
        pathlib.Path(args[2]).write_text(text, "utf-8")
        print(f"{args[2]}: version {version}, {len(text.splitlines())} lines")
        return
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as f:
        f.write(text)
    subprocess.run([*os.environ.get("EDITOR", "vi").split(), f.name], check=True)
    print(f"Your text is in {f.name} if you need it again.")
    save(page, auth, tidy(pathlib.Path(f.name).read_text("utf-8")), version)


if __name__ == "__main__":
    ET.register_namespace("", NS)
    main()

