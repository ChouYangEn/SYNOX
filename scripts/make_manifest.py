"""Write setup/files.txt: every file a SYNOX download carries (the same list as the release ZIP, scripts/make_zip.py).

    python scripts/make_manifest.py           rewrite setup/files.txt
    python scripts/make_manifest.py --check   exit 1 when it is out of date (tests/test_install_manifest.py)

Why: when someone unpacks a newer SYNOX on top of an older one (or Setup.bat / Update.bat hands a new download over
to the SYNOX already on this PC), files the new version no longer has would stay behind. `synox install-here`
(src/synox/instances.py, tidy) deletes exactly "listed last time, not listed now" -- never anything that is in no
list (config.json, data/, packs/, the user's own files). Run this after adding, moving or deleting a tracked file.
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_zip  # noqa: E402

ROOT = make_zip.ROOT
REL = "setup/files.txt"
HEADER = ("# Every file a SYNOX download carries (scripts/make_manifest.py writes this; do not edit by hand).\n"
          "# Setup.bat / Update.bat delete files an older SYNOX had that are no longer here (synox install-here).\n")


def wanted() -> list:
    files = {f.replace("\\", "/") for f in make_zip.tracked_files() if not make_zip.excluded(f)
             and os.path.isfile(os.path.join(ROOT, f))}
    files.add(REL)
    return sorted(files)


def render() -> str:
    return HEADER + "".join(f + "\n" for f in wanted())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    path = os.path.join(ROOT, *REL.split("/"))
    text = render()
    if args.check:
        try:
            now = open(path, "r", encoding="utf-8", newline="").read()
        except OSError:
            now = ""
        if now != text:
            print(f"{REL} is out of date: run  python scripts/make_manifest.py")
            return 1
        return 0
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    print(f"wrote {REL} ({len(wanted())} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
