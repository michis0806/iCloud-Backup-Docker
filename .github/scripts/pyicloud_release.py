"""Prepare the changelog for the next patch release."""

import re
import sys
from datetime import datetime, timezone
from pathlib import Path


def prepare_release(changelog: str, latest_tag: str, pyicloud_version: str, date: str) -> tuple[str, str]:
    match = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", latest_tag)
    if not match:
        raise ValueError(f"Expected a stable version tag, got {latest_tag}")

    major, minor, patch = (int(part) for part in match.groups())
    version = f"{major}.{minor}.{patch + 1}"
    if re.search(rf"^## \[{re.escape(version)}\]", changelog, re.MULTILINE):
        raise ValueError(f"Changelog already contains {version}")

    before, heading, rest = changelog.partition("\n## [Unreleased]\n")
    previous_release = re.search(r"^## \[", rest, re.MULTILINE)
    if not heading or previous_release is None:
        raise ValueError("Changelog must have an Unreleased section and a preceding release")

    entries = rest[:previous_release.start()].strip()
    remaining = rest[previous_release.start():]
    entry = (
        f"- pyicloud auf **{pyicloud_version}** aktualisiert. "
        "[Änderungen in pyicloud]"
        f"(https://github.com/timlaing/pyicloud/releases/tag/{pyicloud_version})"
    )
    if re.search(r"^### Changed$", entries, re.MULTILINE):
        entries = re.sub(r"^### Changed$", f"### Changed\n{entry}", entries, count=1, flags=re.MULTILINE)
    else:
        entries = f"### Changed\n{entry}\n\n{entries}".rstrip()

    changelog = f"{before}{heading}\n## [{version}] - {date}\n\n{entries}\n\n{remaining}"
    return f"v{version}", changelog


if __name__ == "__main__":
    latest_tag, pyicloud_version = sys.argv[1:]
    path = Path("CHANGELOG.md")
    today = datetime.now(timezone.utc).date().isoformat()
    release_tag, changelog = prepare_release(path.read_text(), latest_tag, pyicloud_version, today)
    path.write_text(changelog)
    print(release_tag)
