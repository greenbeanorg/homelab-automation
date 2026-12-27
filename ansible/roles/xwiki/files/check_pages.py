#!/usr/bin/env python3
"""Check the login page, then read one page as the view-only user.

The page's source, as stored in the restored database, comes on stdin. Its
headings must appear in the rendered page. Run on the control node, so that the
request also passes through the firewall and nginx.

  CHECK_PASSWORD=... check_pages.py <address> <page path> <user>
"""
import base64
import html
import os
import re
import sys
import urllib.error
import urllib.request


class SameHostOnly(urllib.request.HTTPRedirectHandler):
    """A redirect to another server, such as the live wiki, is a failure."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.request.urlparse(newurl).netloc != req.host:
            sys.exit(f"FAIL redirected away from the test server, to {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), SameHostOnly)


def fetch(url, headers=None):
    try:
        with OPENER.open(urllib.request.Request(url, headers=headers or {}), timeout=300) as reply:
            return reply.status, reply.read().decode(errors="replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode(errors="replace")


def plain(text):
    return " ".join(html.unescape(re.sub(r"<[^>]*>", "", text)).split())


def source_headings(source):
    """Headings written as plain words. Ones with links or macros are skipped.

    Code blocks are skipped too: a shell comment looks like a Markdown heading.
    """
    source = re.sub(r"^[ \t]*(```|~~~).*?^[ \t]*\1", "", source, flags=re.M | re.S)
    source = re.sub(r"\{\{code\b.*?\{\{/code\}\}", "", source, flags=re.S)
    found = []
    for line in source.splitlines():
        match = re.match(r"^\s*(?:=+|#+ )\s*(.*?)\s*=*\s*$", line)
        if match and re.fullmatch(r"[\w ,.:()'?&/+-]+", match[1]) and "//" not in match[1]:
            found.append(" ".join(match[1].split()))
    return found


def page_headings(page):
    _, marker, content = page.partition('id="xwikicontent"')
    if not marker:
        return []
    return [plain(h) for h in re.findall(r"<h[1-6]\b[^>]*>(.*?)</h[1-6]>", content, flags=re.S)]


def main():
    address, path, user = sys.argv[1:4]
    base = f"http://{address}"
    wanted = source_headings(sys.stdin.read())
    if not wanted:
        sys.exit("FAIL no plain headings found in the page source")

    status, page = fetch(f"{base}/xwiki/bin/login/XWiki/XWikiLogin")
    if status not in (200, 401) or 'name="j_username"' not in page or 'name="j_password"' not in page:
        sys.exit(f"FAIL login page: status {status}, no login form")
    print(f"ok   login page shows its form (status {status})")

    _, anonymous = fetch(base + path)
    if set(wanted) <= set(page_headings(anonymous)):
        sys.exit("FAIL the page can be read without logging in")
    print("ok   the page is not readable without logging in")

    token = base64.b64encode(f"{user}:{os.environ['CHECK_PASSWORD']}".encode()).decode()
    status, page = fetch(f"{base}{path}?basicauth=1", {"Authorization": f"Basic {token}"})
    shown = page_headings(page)
    missing = [heading for heading in wanted if heading not in shown]
    if status != 200 or missing:
        sys.exit(f"FAIL {path} as {user}: status {status}, headings missing: {missing}")
    print(f"ok   {path} as {user} shows all {len(wanted)} headings from the database")


if __name__ == "__main__":
    main()
