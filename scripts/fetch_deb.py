#!/usr/bin/env python3
"""Fetch Claude Desktop DEBs from Anthropic's architecture-specific APT indexes."""

import argparse
import hashlib
import json
import subprocess
import sys
import urllib.request
from pathlib import Path
from urllib.parse import urljoin, urlparse

BASE = "https://downloads.claude.ai/claude-desktop/apt/stable/"
SUPPORTED_ARCHES = {"amd64", "arm64"}


def paragraphs(text):
    for block in text.split("\n\n"):
        fields = {}
        current = None
        for line in block.splitlines():
            if line.startswith((" ", "\t")) and current:
                fields[current] += "\n" + line[1:]
            elif ":" in line:
                current, value = line.split(":", 1)
                current = current.strip()
                fields[current] = value.strip()
            else:
                current = None
        if fields:
            yield fields


def debian_version_gt(left, right):
    return subprocess.run(
        ["dpkg", "--compare-versions", left, "gt", right],
        check=False,
    ).returncode == 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", default="dist")
    parser.add_argument("--github-output")
    parser.add_argument("--version")
    parser.add_argument("--architecture", choices=sorted(SUPPORTED_ARCHES), default="amd64")
    parser.add_argument("--metadata-only", action="store_true")
    args = parser.parse_args()

    index_url = BASE + f"dists/stable/main/binary-{args.architecture}/Packages"
    request = urllib.request.Request(index_url, headers={"User-Agent": "claude-desktop-fedora-rpm/1"})
    with urllib.request.urlopen(request, timeout=60) as response:
        index = response.read().decode("utf-8")

    packages = [
        item for item in paragraphs(index)
        if item.get("Package") == "claude-desktop"
        and item.get("Architecture") == args.architecture
        and item.get("Filename", "").endswith(".deb")
        and item.get("SHA256", "")
    ]
    if not packages:
        raise RuntimeError(
            f"No {args.architecture} claude-desktop package with SHA256 found in {index_url}"
        )

    if args.version:
        matches = [item for item in packages if item["Version"] == args.version]
        if not matches:
            raise RuntimeError(
                f"Requested upstream version {args.version} is unavailable for {args.architecture}"
            )
        latest = matches[0]
    else:
        latest = packages[0]
        for item in packages[1:]:
            if debian_version_gt(item["Version"], latest["Version"]):
                latest = item

    filename = latest["Filename"]
    parsed = urlparse(filename)
    if parsed.scheme or parsed.netloc or filename.startswith("/") or ".." in Path(filename).parts:
        raise RuntimeError(f"Unsafe upstream package path: {filename}")
    url = urljoin(BASE, filename)
    target_dir = Path(args.output_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / Path(filename).name
    expected = latest["SHA256"].lower()
    actual = expected
    if not args.metadata_only:
        request = urllib.request.Request(url, headers={"User-Agent": "claude-desktop-fedora-rpm/1"})
        digest = hashlib.sha256()
        with urllib.request.urlopen(request, timeout=180) as response, target.open("wb") as output:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
                output.write(chunk)
        actual = digest.hexdigest()
        if actual != expected:
            target.unlink(missing_ok=True)
            raise RuntimeError(f"SHA256 mismatch for {target.name}: expected {expected}, got {actual}")

    metadata = {
        "version": latest["Version"],
        "architecture": latest["Architecture"],
        "filename": Path(filename).name,
        "sha256": actual,
        "url": url,
        "index_url": index_url,
    }
    (target_dir / "upstream.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(metadata, sort_keys=True))
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as output:
            output.write(f"version={latest['Version']}\n")
            output.write(f"architecture={latest['Architecture']}\n")
            output.write(f"deb={target}\n")
            output.write(f"url={url}\n")
            output.write(f"sha256={expected}\n")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, KeyError, subprocess.SubprocessError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)
