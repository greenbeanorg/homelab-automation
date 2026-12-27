#!/usr/bin/env python3
"""Show how the backed-up config differs from what the role built.

Takes the directory the old config was unpacked into. Comments and blank lines
are ignored, and passwords and keys are masked. Nothing is changed.
"""
import difflib
import pathlib
import re
import sys

SECRET = r"(?:pass|secret|key|token)"


def mask(line):
    # <property name="...password">value</property>
    line = re.sub(rf'(name="[^"]*{SECRET}[^"]*"\s*>)[^<]*', r"\1MASKED", line, flags=re.I)
    # key=value and attribute="value"
    return re.sub(rf'({SECRET}[\w.\-]*\s*=\s*)("[^"]*"|[^\s>]+)', r"\1MASKED", line, flags=re.I)


def settings(path):
    text = path.read_text(errors="replace")
    if path.suffix == ".xml":
        text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    lines = (line.strip() for line in text.splitlines())
    return [mask(line) for line in lines if line and not line.startswith("#")]


def main():
    old_root = pathlib.Path(sys.argv[1])
    for old in sorted(p for p in old_root.rglob("*") if p.is_file()):
        new = pathlib.Path("/") / old.relative_to(old_root)
        if not new.is_file():
            print(f"== {new}: in the backup, not on this server")
            continue
        diff = list(difflib.unified_diff(settings(old), settings(new), "backup", "this server", n=0, lineterm=""))
        print(f"== {new}: {'differs' if diff else 'same settings'}")
        print("\n".join(diff), end="\n" if diff else "")


if __name__ == "__main__":
    main()
