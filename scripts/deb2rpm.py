#!/usr/bin/env python3
"""Convert Anthropic's official Claude Desktop DEB into an RPM SPEC."""

import argparse
import gzip
import posixpath
import re
import subprocess
import sys
import tarfile
import tempfile
from email.utils import parsedate_to_datetime
from pathlib import Path

ARCHIVE_SUFFIXES = (".tar.zst", ".tar.xz", ".tar.gz", ".tar.bz2", ".tar.lzma", ".tar")


def run(args, *, capture=False, binary=False, timeout=None):
    try:
        return subprocess.run(args, check=True, text=(capture and not binary), stdout=subprocess.PIPE if capture else None, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Command timed out after {exc.timeout}s: {args[0]}") from exc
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

def validate_tar_member(member):
    """Reject archive entries that can escape the RPM buildroot during extraction."""
    safe_rpm_path(member.name)
    if member.issym():
        target = member.linkname
        if not target or target.startswith("/"):
            raise RuntimeError(f"Unsafe absolute or empty symlink target: {member.name} -> {target}")
        resolved = posixpath.normpath(posixpath.join(posixpath.dirname(member.name), target))
        if resolved == ".." or resolved.startswith("../"):
            raise RuntimeError(f"Symlink escapes DEB data archive: {member.name} -> {target}")
    elif member.islnk():
        target = member.linkname
        if not target or target.startswith("/"):
            raise RuntimeError(f"Unsafe absolute or empty hardlink target: {member.name} -> {target}")
        resolved = posixpath.normpath(target)
        if resolved == ".." or resolved.startswith("../"):
            raise RuntimeError(f"Hardlink escapes DEB data archive: {member.name} -> {target}")
    elif not (member.isfile() or member.isdir()):
        raise RuntimeError(f"Unsupported special file in DEB data archive: {member.name}")


def validate_archive_members(members):
    """Reject duplicate paths and paths that traverse symlink/non-directory parents."""
    path_types = {}
    symlink_paths = set()
    for member in members:
        path = posixpath.normpath(member.name)
        if path in ("", "."):
            continue
        if member.issym():
            entry_type = "symlink"
            symlink_paths.add(path)
        elif member.islnk():
            entry_type = "hardlink"
        elif member.isdir():
            entry_type = "directory"
        else:
            entry_type = "file"

        previous = path_types.get(path)
        if previous:
            if previous == "directory" and entry_type == "directory":
                continue
            raise RuntimeError(f"Duplicate or conflicting path in DEB data archive: {path}")
        path_types[path] = entry_type

    for member in members:
        path = posixpath.normpath(member.name)
        if path in ("", "."):
            continue
        parent = posixpath.dirname(path)
        while parent not in ("", "."):
            if parent in symlink_paths:
                raise RuntimeError(
                    f"Archive member is nested under a symlink: {member.name} (parent {parent})"
                )
            parent_type = path_types.get(parent)
            if parent_type and parent_type != "directory":
                raise RuntimeError(
                    f"Archive member has a non-directory parent: {member.name} (parent {parent})"
                )
            parent = posixpath.dirname(parent)

        if member.islnk():
            target = posixpath.normpath(member.linkname)
            if path_types.get(target) != "file":
                raise RuntimeError(
                    f"Hardlink target is missing or not a regular file: {member.name} -> {member.linkname}"
                )


def archive_listing_name(member):
    """Keep GNU tar's trailing-slash convention for directory entries."""
    return member.name.rstrip("/") + "/" if member.isdir() else member.name


def validate_data_archive(data_archive):
    """Validate every tar member before any member is extracted or inspected."""
    names = []
    members = []
    if str(data_archive).endswith(".tar.zst"):
        process = subprocess.Popen(["zstd", "-dc", str(data_archive)], stdout=subprocess.PIPE)
        try:
            with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
                for member in archive:
                    validate_tar_member(member)
                    members.append(member)
                    names.append(archive_listing_name(member))
        finally:
            if process.stdout:
                process.stdout.close()
            status = process.wait()
        if status != 0:
            raise RuntimeError(f"Could not decompress DEB data archive (zstd exit {status})")
    else:
        with tarfile.open(data_archive, mode="r|*") as archive:
            for member in archive:
                validate_tar_member(member)
                members.append(member)
                names.append(archive_listing_name(member))
    validate_archive_members(members)
    return names


def rpm_file_entries(archive_listing, package_name):
    """List payload files, but claim only package-specific directories."""
    entries = []
    for name in archive_listing:
        is_dir = name.endswith("/")
        path = safe_rpm_path(name)
        if not path:
            continue
        normalized_name = name.removeprefix("./").rstrip("/")
        if is_dir and package_name not in normalized_name.split("/"):
            continue
        entries.append(("%dir " if is_dir else "") + path)
    return sorted(set(entries))


def rpm_architecture(deb_arch):
    mapping = {"amd64": "x86_64", "arm64": "aarch64"}
    if deb_arch not in mapping:
        raise RuntimeError(f"Unsupported official Debian architecture: {deb_arch!r}")
    return mapping[deb_arch]

def parse_debian_version(deb_version):
    """Split a Debian version into epoch, upstream version, and optional revision."""
    epoch = "0"
    if ":" in deb_version:
        epoch, deb_version = deb_version.split(":", 1)
        if not epoch.isdigit():
            raise RuntimeError(f"Invalid Debian epoch: {epoch}")
    if "-" in deb_version:
        version, revision = deb_version.rsplit("-", 1)
    else:
        version, revision = deb_version, None
    allowed = re.compile(r"^[A-Za-z0-9.+~^]+$")
    if not allowed.fullmatch(version) or (revision is not None and not allowed.fullmatch(revision)):
        raise RuntimeError(f"Version cannot safely be represented in RPM: {deb_version}")
    return epoch, version, revision


def rpm_version(deb_version):
    """Convert the package's Debian version to the RPM Version/Release fields."""
    epoch, version, revision = parse_debian_version(deb_version)
    epoch_field = f"Epoch: {epoch}\n" if epoch != "0" else ""
    return epoch_field, version, revision or "1"



FEDORA_PACKAGE_MAP = {
    "libc6": "glibc",
    "libuuid1": "libuuid",
    "libatspi2.0-0": "at-spi2-core",
    "libdrm2": "libdrm",
    "libgbm1": "mesa-libgbm",
    "libgtk-3-0": "gtk3",
    "libnotify4": "libnotify",
    "libnss3": "nss",
    "libsecret-1-0": "libsecret",
    "libxcb-dri3-0": "libxcb",
    "libxtst6": "libXtst",
    "libasound2": "alsa-lib",
    "libasound2t64": "alsa-lib",
    "libatk1.0-0": "atk",
    "libatk-bridge2.0-0": "at-spi2-atk",
    "libcairo2": "cairo",
    "libdbus-1-3": "dbus-libs",
    "libexpat1": "expat",
    "libglib2.0-0": "glib2",
    "libglib2.0-bin": "glib2",
    "libpipewire-0.3-0": "pipewire-libs",
    "libnspr4": "nspr",
    "libpango-1.0-0": "pango",
    "libx11-6": "libX11",
    "libxcomposite1": "libXcomposite",
    "libxdamage1": "libXdamage",
    "libxext6": "libXext",
    "libxfixes3": "libXfixes",
    "libxkbcommon0": "libxkbcommon",
    "libxrandr2": "libXrandr",
    "libxshmfence1": "libxshmfence",
    "libxss1": "libXScrnSaver",
    "libxcb1": "libxcb",
    "libxrender1": "libXrender",
    "libxinerama1": "libXinerama",
    "libxcursor1": "libXcursor",
    "libxi6": "libXi",
    "libfontconfig1": "fontconfig",
    "libfreetype6": "freetype",
    "libstdc++6": "libstdc++",
    "libgcc-s1": "libgcc",
    "libz1": "zlib",
    "libudev1": "systemd-libs",
    "libsystemd0": "systemd-libs",
    "libwayland-client0": "libwayland-client",
    "libwayland-cursor0": "libwayland-cursor",
    "libwayland-egl1": "libwayland-egl",
    "libwayland-server0": "libwayland-server",
    "libappindicator3-1": "libappindicator-gtk3",
    "xdg-utils": "xdg-utils",
    "dbus": "dbus",
    "dbus-session-bus": "dbus",
    "default-dbus-session-bus": "dbus",
    "kde-cli-tools": "kde-cli-tools",
}

SHARED_LIBRARY_DEBIAN_PACKAGES = {
    "libc6", "libuuid1", "libatspi2.0-0", "libdrm2", "libgbm1", "libgtk-3-0",
    "libnotify4", "libnss3", "libsecret-1-0", "libxcb-dri3-0", "libxtst6",
    "libasound2", "libasound2t64", "libatk1.0-0", "libatk-bridge2.0-0",
    "libcairo2", "libdbus-1-3", "libexpat1", "libglib2.0-0", "libnspr4",
    "libpango-1.0-0", "libx11-6", "libxcomposite1", "libxdamage1", "libxext6",
    "libxfixes3", "libxkbcommon0", "libxrandr2", "libxshmfence1", "libxss1",
    "libxcb1", "libxrender1", "libxinerama1", "libxcursor1", "libxi6",
    "libfontconfig1", "libfreetype6", "libstdc++6", "libgcc-s1", "libz1",
    "libudev1", "libsystemd0", "libwayland-client0", "libwayland-cursor0",
    "libwayland-egl1", "libwayland-server0", "libappindicator3-1", "libpipewire-0.3-0",
}



def resolve_fedora_package(debian_name, rpm_arch=None, fedora_version=None):
    """Resolve a Debian dependency against the requested Fedora release and architecture."""
    command = ["dnf"]
    if fedora_version:
        if str(fedora_version) not in {"44", "45"}:
            raise RuntimeError(f"Unsupported Fedora release for dependency lookup: {fedora_version}")
        command.extend(["--releasever", str(fedora_version)])
    if rpm_arch:
        if rpm_arch not in {"x86_64", "aarch64"}:
            raise RuntimeError(f"Unsupported RPM architecture for dependency lookup: {rpm_arch}")
        command.extend(["--forcearch", rpm_arch])
    command.extend(["-q", "repoquery", "--available", "--whatprovides", debian_name, "--qf", "%{name}"])
    result = run(command, capture=True, timeout=120)
    candidates = sorted({line.strip() for line in result.stdout.splitlines() if line.strip()})
    if debian_name in candidates:
        return debian_name
    if len(candidates) == 1:
        print(f"[INFO] Resolved Debian dependency {debian_name} via Fedora Provides to {candidates[0]}", file=sys.stderr)
        return candidates[0]
    if len(candidates) > 1:
        print(f"[WARNING] Ambiguous Fedora providers for {debian_name}: " + ", ".join(candidates), file=sys.stderr)
    return None


def split_dependency_groups(value, separator):
    result, current, depth = [], [], 0
    for char in value:
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        if char == separator and depth == 0:
            item = "".join(current).strip()
            if item:
                result.append(item)
            current = []
        else:
            current.append(char)
    item = "".join(current).strip()
    if item:
        result.append(item)
    return result


def convert_debian_dependencies(fields, package_resolver=None):
    lines = []
    errors = []
    for field_name, rpm_tag in (("Pre-Depends", "Requires(pre)"), ("Depends", "Requires")):
        for group in split_dependency_groups(fields.get(field_name, ""), ","):
            alternatives = []
            group_errors = []
            atoms = split_dependency_groups(group, "|")
            for atom in atoms:
                atom = re.sub(r"\s*\[[^\]]*\]", "", atom)
                atom = re.sub(r"\s*<[^>]*>", "", atom).strip()
                match = re.fullmatch(
                    r"([A-Za-z0-9][A-Za-z0-9+.-]*)(?::[A-Za-z0-9_-]+)?"
                    r"(?:\s*\(\s*(<<|<=|=|>=|>>)\s*([^)]+)\s*\))?",
                    atom,
                )
                if not match:
                    group_errors.append(f"Unsupported Debian dependency expression: {atom}")
                    continue
                deb_name, operator, deb_version = match.groups()
                fedora_name = FEDORA_PACKAGE_MAP.get(deb_name)
                if not fedora_name and package_resolver:
                    fedora_name = package_resolver(deb_name)
                if not fedora_name:
                    if len(atoms) > 1:
                        group_errors.append(
                            f"Cannot safely translate OR dependency group {group!r}: "
                            f"no Fedora mapping for alternative {deb_name!r}."
                        )
                    else:
                        group_errors.append(
                            f"No Fedora package mapping for Debian dependency {deb_name}; "
                            "add an explicit mapping instead of emitting a Debian package name."
                        )
                    continue
                if operator:
                    if deb_name not in SHARED_LIBRARY_DEBIAN_PACKAGES:
                        group_errors.append(
                            f"Cannot safely translate versioned Debian dependency {deb_name} "
                            f"({operator} {deb_version.strip()}) to a Fedora RPM version; "
                            "Debian and RPM package versions are not directly comparable."
                        )
                        continue
                    print(
                        f"[INFO] Keeping {fedora_name} as an unversioned requirement for "
                        f"{deb_name}; RPM's ELF dependency generator enforces the required ABI.",
                        file=sys.stderr,
                    )
                alternatives.append(fedora_name)
            if group_errors:
                errors.extend(f"{field_name}: {error}" for error in group_errors)
                continue
            if alternatives:
                expression = alternatives[0] if len(alternatives) == 1 else "(" + " or ".join(alternatives) + ")"
                lines.append(f"{rpm_tag}: {expression}")
    if errors:
        raise RuntimeError("Debian dependency conversion failed:\n" + "\n".join(f"- {error}" for error in errors))
    return lines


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
    raw = run(["tar", "-xOf", str(data_archive), candidates[0]], capture=True, binary=True).stdout
    if candidates[0].endswith(".gz"):
        raw = gzip.decompress(raw)
    return raw.decode("utf-8", errors="replace")


def rpm_changelog(debian_text, version, release):
    from datetime import datetime

    maintainer_entry = (
        f"* {datetime.now().strftime('%a %b %d %Y')} "
        "Ehab El-Gedawy <ehabsas@gmail.com> - "
        f"{version}-{release}\n"
        "- Build and package Claude Desktop for Fedora from Anthropic's official DEB.\n\n"
    )
    if not debian_text:
        return maintainer_entry + (
            "- Package imported from Anthropic's official Debian binary package.\n"
            "- The upstream DEB did not contain a Debian changelog file.\n"
        )
    blocks = re.split(r"(?m)^(?=[^\s].+\s\([^\n]+\)\s)", debian_text.strip())
    output = []
    for block in blocks:
        if not block.strip():
            continue
        header = re.match(r"([^\s]+)\s+\(([^)]+)\)", block)
        footer = re.search(r"^\s*--\s*(.*?)\s+<([^>]+)>\s+(.+)$", block, re.M)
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
    return maintainer_entry + "\n".join(output).rstrip() + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("deb")
    parser.add_argument("-o", "--output-dir", default="dist")
    parser.add_argument("--fedora-version", choices=("44", "45"))
    args = parser.parse_args()
    deb = Path(args.deb).resolve()
    out = Path(args.output_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if not deb.is_file():
        parser.error(f"DEB not found: {deb}")

    with tempfile.TemporaryDirectory(prefix="claude-deb2rpm-") as tmp:
        tmp = Path(tmp)
        members = run(["ar", "t", str(deb)], capture=True).stdout.splitlines()
        control_members = [m for m in members if re.fullmatch(r"control\.tar(?:\.(?:xz|gz|bz2|zst|lzma))?", m)]
        data_members = [m for m in members if re.fullmatch(r"data\.tar(?:\.(?:xz|gz|bz2|zst|lzma))?", m)]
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
    rpm_arch = rpm_architecture(fields.get("Architecture"))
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

    listing = validate_data_archive(data_archive)
    files = rpm_file_entries(listing, fields["Package"])
    if not files:
        raise RuntimeError("Could not derive a non-empty RPM %files list from data.tar")

    changelog = rpm_changelog(extract_changelog(data_archive), version, release)
    (out / "claude-desktop.changes").write_text(changelog, encoding="utf-8")
    dependency_lines = "\n".join(
        convert_debian_dependencies(
            fields,
            package_resolver=lambda name: resolve_fedora_package(
                name, rpm_arch=rpm_arch, fedora_version=args.fedora_version
            ),
        )
    )
    spec = f"""Name:           claude-desktop
Version:        {version}
Release:        {release}%{{?dist}}
Packager:       Ehab El-Gedawy <ehabsas@gmail.com>
{epoch}Summary:        {summary}
License:        LicenseRef-proprietary
URL:            https://claude.ai/
ExclusiveArch:  {rpm_arch}
Source0:        {archive_name}
{dependency_lines}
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
{changelog}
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
