#!/usr/bin/env python3
"""
Updates shared per-Minecraft-version dependency mappings in gradle/common.gradle
(e.g. Spark for dev runtime) by querying Modrinth per tracked Minecraft version.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from update_mod_dependencies import USER_AGENT, version_key  # noqa: E402

SPARK_ENTRY_PATTERN = re.compile(r"^([ \t]*['\"]([^'\"]+)['\"]\s*:\s*['\"])([^'\"]+)(['\"]\s*,?\s*)$", re.MULTILINE)
SPARK_BLOCK_PATTERN = re.compile(r"(def\s+defaultSparkVersions\s*=\s*\[)(.*?)(\])", re.DOTALL)


def fetch_latest_spark(mc_version: str, loader: str = "neoforge") -> dict | None:
    """Queries Modrinth for the newest release (or latest version) of Spark for mc_version."""
    params = urllib.parse.urlencode({
        "game_versions": json.dumps([mc_version]),
        "loaders": json.dumps([loader]),
    })
    url = f"https://api.modrinth.com/v2/project/spark/version?{params}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        versions = json.loads(resp.read().decode("utf-8"))
    if not versions:
        return None
    releases = [v for v in versions if v.get("version_type") == "release"]
    return releases[0] if releases else versions[0]


def update_spark_versions(common_gradle: Path, dry_run: bool) -> list[dict]:
    """Checks all Minecraft version entries in defaultSparkVersions and updates outdated entries."""
    content = common_gradle.read_text(encoding="utf-8")
    block_match = SPARK_BLOCK_PATTERN.search(content)
    if not block_match:
        raise RuntimeError(f"Could not locate defaultSparkVersions block in {common_gradle}")

    block_body = block_match.group(2)
    updates = []

    def replace_entry(match: re.Match) -> str:
        prefix, mc_version, current_val, suffix = match.groups()
        try:
            candidate = fetch_latest_spark(mc_version)
        except Exception as exc:
            print(f"[ERROR] Failed querying Spark for {mc_version}: {exc}", file=sys.stderr)
            return match.group(0)

        if not candidate:
            print(f"Spark ({mc_version}): no NeoForge release found")
            return match.group(0)

        latest_val = candidate["version_number"]
        if latest_val != current_val and version_key(latest_val) > version_key(current_val):
            print(f"Spark ({mc_version}): update available {current_val} -> {latest_val}")
            updates.append({
                "mc_version": mc_version,
                "current": current_val,
                "new": latest_val,
                "url": f"https://modrinth.com/mod/spark/version/{candidate['id']}",
            })
            return f"{prefix}{latest_val}{suffix}"

        print(f"Spark ({mc_version}): up to date ({current_val})")
        return match.group(0)

    updated_body = SPARK_ENTRY_PATTERN.sub(replace_entry, block_body)
    if updates and not dry_run:
        updated_content = content[: block_match.start(2)] + updated_body + content[block_match.end(2) :]
        common_gradle.write_text(updated_content, encoding="utf-8")
    return updates


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Check versions without modifying files or git")
    parser.add_argument("--common-gradle", default="gradle/common.gradle", help="Path to common.gradle")
    parser.add_argument("--base", default=os.environ.get("GITHUB_REF_NAME", "main"), help="Target base branch for PRs")
    args = parser.parse_args()

    common_gradle = Path(args.common_gradle)
    updates = update_spark_versions(common_gradle, args.dry_run)
    if args.dry_run or not updates:
        return

    gh_token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    gh_repo = os.environ.get("GITHUB_REPOSITORY")
    if gh_token and gh_repo:
        remote_url = f"https://x-access-token:{gh_token}@github.com/{gh_repo}.git"
        subprocess.run(["git", "remote", "set-url", "origin", remote_url], check=True)

    branch = "dependencies/shared-spark"
    title = "chore(deps): update shared Spark versions in common.gradle"
    subprocess.run(["git", "checkout", "-B", branch], check=True)
    subprocess.run(["git", "add", str(common_gradle)], check=True)
    subprocess.run(["git", "commit", "-m", title], check=True)
    subprocess.run(["git", "push", "-u", "origin", branch, "--force"], check=True)

    rows = "\n".join(
        f"| `{u['mc_version']}` | `{u['current']}` | [`{u['new']}`]({u['url']}) |"
        for u in updates
    )
    body = (
        "Updates shared `spark` versions in `gradle/common.gradle` per tracked Minecraft version:\n\n"
        "| Minecraft | Current | New |\n"
        "|---|---|---|\n"
        f"{rows}\n"
    )

    existing = subprocess.run(
        ["gh", "pr", "list", "--head", branch, "--state", "open", "--json", "number"],
        capture_output=True,
        text=True,
    )
    prs = json.loads(existing.stdout) if existing.returncode == 0 and existing.stdout.strip() else []
    if prs:
        subprocess.run(["gh", "pr", "edit", str(prs[0]["number"]), "--title", title, "--body", body], check=False)
    else:
        subprocess.run(["gh", "pr", "create", "--title", title, "--body", body, "--base", args.base, "--head", branch], check=False)


if __name__ == "__main__":
    main()
