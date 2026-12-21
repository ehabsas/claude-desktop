#!/usr/bin/env python3
"""Convert Anthropic's official Claude Desktop DEB into an RPM SPEC."""

import argparse
import gzip
import re
import subprocess
import sys
import tarfile
import tempfile
from email.utils import parsedate_to_datetime
from pathlib import Path

ARCHIVE_SUFFIXES = (".tar.zst", ".tar.xz", ".tar.gz", ".tar.bz2", ".tar.lzma", ".tar")


def run(args, *, capture=False):
    try:
        return subprocess.run(args, check=True, text=capture, stdout=subprocess.PIPE if capture else None)
    except FileNotFoundError as exc:
        raise RuntimeError(f"Required command not found: {args[0]}") from exc
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f"Command failed ({exc.returncode}): {' '.join(args)}") from exc


def control_fields(text):
    fields = {}
    current = None
    for line in text.splitlines():
        if line.startswith((" ", "\t")) and current:
            fields[current] += "\n" + line[1:]
        elif ":" in line:
            current, value = line.split(":", 1)
            current = current.strip()
            fields[current] = value.strip()
        else:
            current = None
    return fields


def safe_rpm_path(name):
    name = name.removeprefix("./").rstrip("/")
    if not name or name == ".":
        return None
    if name.startswith("/") or any(part in ("", ".", "..") for part in name.split("/")):
        raise RuntimeError(f"Unsafe path in DEB data archive: {name}")
    path = "/" + name
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"' if any(c.isspace() for c in path) else path


def rpm_version(deb_version):
    epoch = ""
    if ":" in deb_version:
        epoch, deb_version = deb_version.split(":", 1)
        if not epoch.isdigit():
            raise RuntimeError(f"Invalid Debian epoch: {epoch}")
        epoch = f"Epoch: {epoch}\n"
    if "-" in deb_version:
        version, release = deb_version.rsplit("-", 1)
    else:
        version, release = deb_version, "1"
    allowed = re.compile(r"^[A-Za-z0-9._+~^]+$")
    if not allowed.fullmatch(version) or not allowed.fullmatch(release):
        raise RuntimeError(f"Version cannot safely be represented in RPM: {deb_version}")
    return epoch, version, release


def extract_changelog(data_archive):
    """Return the Debian changelog shipped inside data.tar, if present."""
    listing = run(["tar", "-tf", str(data_archive)], capture=True).stdout.splitlines()
    candidates = [
        name for name in listing
        if re.search(r"(?:^|/)usr/share/doc/claude-desktop/changelog(?:\.Debian)?\.gz$", name)
    ]
    if not candidates:
        candidates = [
            name for name in listing
            if re.search(r"(?:^|/)usr/share/doc/claude-desktop/changelog(?:\.Debian)?$", name)
        ]
    if not candidates:
        return None
    raw = run(["tar", "-xOf", str(data_archive), candidates[0]], capture=True).stdout.encode()
    if candidates[0].endswith(".gz"):
        raw = gzip.decompress(raw)
    return raw.decode("utf-8", errors="replace")


def rpm_changelog(debian_text, version, release):
    if not debian_text:
        return (
            f"* {__import__('datetime').datetime.now().strftime('%a %b %d %Y')} "
            f"Claude Desktop Fedora Maintainers <noreply@example.invalid> - {version}-{release}\n"
            "- Package imported from Anthropic's official Debian binary package.\n"
            "- The upstream DEB did not contain a Debian changelog file.\n"
        )
    blocks = re.split(r"(?m)^(?=[^\s].+\\s\\([^\\n]+\\)\\s)", debian_text.strip())
    output = []
    for block in blocks:
        if not block.strip():
            continue
        header = re.match(r"([^\\s]+)\\s+\\(([^)]+)\\)", block)
        footer = re.search(r"^\\s*--\\s*(.*?)\\s+<([^>]+)>\\s+(.+)$", block, re.M)
        if not header:
            continue
        entry_version = header.group(2)
        epoch, ver, rel = rpm_version(entry_version)
        if footer:
            author, email, date_text = footer.groups()
            try:
                date = parsedate_to_datetime(date_text).strftime("%a %b %d %Y")
            except (TypeError, ValueError):
                date = __import__('datetime').datetime.now().strftime("%a %b %d %Y")
        else:
            author, email = "Claude Desktop Fedora Maintainers", "noreply@example.invalid"
            date = __import__('datetime').datetime.now().strftime("%a %b %d %Y")
        output.append(f"* {date} {author} <{email}> - {ver}-{rel}")
        for line in block.splitlines()[1:]:
            line = line.strip()
            if line.startswith("--"):
                break
            if line.startswith("*"):
                line = "- " + line.lstrip("* ").strip()
            elif line:
                line = "  " + line
            if line:
                output.append(line)
        output.append("")
    if not output:
        raise RuntimeError("The DEB changelog exists but could not be parsed")
    return "\n".join(output).rstrip() + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("deb")
    parser.add_argument("-o", "--output-dir", default="dist")
    args = parser.parse_args()
    deb = Path(args.deb).resolve()
    out = Path(args.output_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if not deb.is_file():
        parser.error(f"DEB not found: {deb}")

    with tempfile.TemporaryDirectory(prefix="claude-deb2rpm-") as tmp:
        tmp = Path(tmp)
        members = run(["ar", "t", str(deb)], capture=True).stdout.splitlines()
        control_members = [m for m in members if re.fullmatch(r"control\\.tar(?:\\.(?:xz|gz|bz2|zst|lzma))?", m)]
        data_members = [m for m in members if re.fullmatch(r"data\\.tar(?:\\.(?:xz|gz|bz2|zst|lzma))?", m)]
        if len(control_members) != 1 or len(data_members) != 1:
            raise RuntimeError("DEB must contain exactly one control.tar.* and one data.tar.* member")
        control_archive = tmp / control_members[0]
        data_archive = out / data_members[0]
        for member, destination in ((control_members[0], control_archive), (data_members[0], data_archive)):
            with destination.open("wb") as stream:
                subprocess.run(["ar", "p", str(deb), member], check=True, stdout=stream)
        control_name = run(["tar", "-xOf", str(control_archive), "./control"], capture=True).stdout
        fields = control_fields(control_name)

    if fields.get("Package") != "claude-desktop":
        raise RuntimeError(f"Unexpected Debian package name: {fields.get('Package')!r}")
    if fields.get("Architecture") != "amd64":
        raise RuntimeError(f"Only the official amd64 package is supported, got {fields.get('Architecture')!r}")
    epoch, version, release = rpm_version(fields["Version"])
    description = fields.get("Description", "Claude Desktop").splitlines()
    summary = description[0].replace("%", "%%")[:200]
    long_description = "\n".join(description[1:]).strip() or summary
    long_description = long_description.replace("%", "%%")
    archive_name = data_archive.name
    if not archive_name.endswith(ARCHIVE_SUFFIXES):
        raise RuntimeError(f"Unsupported data archive format: {archive_name}")
    if archive_name.endswith(".tar.zst"):
        extract = "tar --zstd -xf %{SOURCE0} -C %{buildroot}"
    elif archive_name.endswith(".tar.xz"):
        extract = "tar -xJf %{SOURCE0} -C %{buildroot}"
    elif archive_name.endswith(".tar.gz"):
        extract = "tar -xzf %{SOURCE0} -C %{buildroot}"
    elif archive_name.endswith(".tar.bz2"):
        extract = "tar -xjf %{SOURCE0} -C %{buildroot}"
    elif archive_name.endswith(".tar.lzma"):
        extract = "tar --lzma -xf %{SOURCE0} -C %{buildroot}"
    else:
        extract = "tar -xf %{SOURCE0} -C %{buildroot}"

    listing = run(["tar", "-tvf", str(data_archive)], capture=True).stdout.splitlines()
    files = []
    for line in listing:
        # GNU tar's verbose listing ends with the member path.
        name = line.split(None, 5)[-1] if len(line.split(None, 5)) == 6 else ""
        if not name:
            continue
        is_dir = name.endswith("/")
        path = safe_rpm_path(name)
        if path:
            files.append(("%dir " if is_dir else "") + path)
    if not files:
        raise RuntimeError("Could not derive a non-empty RPM %files list from data.tar")

    changelog = rpm_changelog(extract_changelog(data_archive), version, release)
    (out / "claude-desktop.changes").write_text(changelog, encoding="utf-8")
    spec = f"""Name:           claude-desktop
Version:        {version}
Release:        {release}%{{?dist}}
{epoch}Summary:        {summary}
License:        LicenseRef-proprietary
URL:            https://claude.ai/
ExclusiveArch:  x86_64
Source0:        {archive_name}
AutoReqProv:    yes

%description
{long_description}

%prep

%build

%install
mkdir -p %{{buildroot}}
{extract}

%files
""" + "\n".join(sorted(set(files))) + f"""

%changelog
%include {out / 'claude-desktop.changes'}
"""
    spec_path = out / "claude-desktop.spec"
    spec_path.write_text(spec, encoding="utf-8")
    print(f"SPEC={spec_path}")
    print(f"SOURCE={data_archive}")
    print(f"VERSION={version}")
    print(f"RELEASE={release}")
    print(f"CHANGELOG={out / 'claude-desktop.changes'}")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, subprocess.CalledProcessError, tarfile.TarError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)
