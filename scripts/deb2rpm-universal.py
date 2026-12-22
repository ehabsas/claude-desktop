#!/usr/bin/env python3
"""Generate one architecture-aware Claude Desktop SPEC from both official DEBs."""

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

RPM_ARCHES = (("amd64", "x86_64"), ("arm64", "aarch64"))


def run_converter(deb, output, expected_arch, fedora_version):
    subprocess.run(
        [
            sys.executable, str(Path(__file__).with_name("deb2rpm.py")), str(deb),
            "--output-dir", str(output), "--fedora-version", str(fedora_version),
        ],
        check=True,
    )
    spec = (output / "claude-desktop.spec").read_text(encoding="utf-8")
    parsed = parse_spec(spec)
    if not re.search(rf"(?m)^ExclusiveArch:\s*{re.escape(expected_arch)}\s*$", parsed["header"]):
        raise RuntimeError(f"The {deb.name} DEB does not match expected RPM architecture {expected_arch}")
    return parsed


def parse_spec(spec):
    try:
        header, remainder = spec.split("\n%description\n", 1)
        description, remainder = remainder.split("\n%prep\n", 1)
        prep, remainder = remainder.split("\n%build\n", 1)
        build, remainder = remainder.split("\n%install\n", 1)
        install, remainder = remainder.split("\n%files\n", 1)
        files, changelog = remainder.split("\n%changelog\n", 1)
    except ValueError as exc:
        raise RuntimeError("The architecture-specific converter produced an incomplete SPEC") from exc
    sources = re.findall(r"(?m)^Source\d+:\s*(\S+)\s*$", header)
    if len(sources) != 1:
        raise RuntimeError("Expected exactly one DEB payload source in each generated SPEC")
    dependencies = [
        line for line in header.splitlines()
        if re.match(r"^(?:Requires(?:\([^)]*\))?|Provides|Conflicts|Obsoletes):", line)
    ]
    metadata = {}
    for key in ("Name", "Version", "Release", "Summary", "License", "URL"):
        match = re.search(rf"(?m)^{key}:\s*(.*?)\s*$", header)
        if not match:
            raise RuntimeError(f"Generated SPEC is missing {key}")
        metadata[key] = match.group(1)
    if not files.strip():
        raise RuntimeError("Generated SPEC has an empty %files section")
    return {
        "header": header,
        "description": description,
        "install": install.strip(),
        "files": files.strip(),
        "changelog": changelog.strip(),
        "source": sources[0],
        "dependencies": dependencies,
        "metadata": metadata,
    }


def architecture_block(arch, lines):
    return f"%ifarch {arch}\n" + "\n".join(lines) + "\n%endif"


def fedora_dependency_blocks(parsed):
    blocks = []
    for fedora_version in ("44", "45"):
        blocks.append(f"%if 0%{{?fedora}} == {fedora_version}")
        for rpm_arch in ("x86_64", "aarch64"):
            blocks.append(architecture_block(
                rpm_arch, parsed[(fedora_version, rpm_arch)]["dependencies"]
            ))
        blocks.append("%endif")
    return "\n".join(blocks)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("amd64_deb")
    parser.add_argument("arm64_deb")
    parser.add_argument("-o", "--output-dir", default="dist")
    parser.add_argument("--metadata-amd64")
    parser.add_argument("--metadata-arm64")
    args = parser.parse_args()
    output = Path(args.output_dir).resolve()
    output.mkdir(parents=True, exist_ok=True)
    debs = {"amd64": Path(args.amd64_deb).resolve(), "arm64": Path(args.arm64_deb).resolve()}
    for arch, deb in debs.items():
        if not deb.is_file():
            parser.error(f"{arch} DEB not found: {deb}")

    with tempfile.TemporaryDirectory(prefix="claude-universal-spec-") as temporary:
        root = Path(temporary)
        parsed = {}
        for fedora_version in ("44", "45"):
            for deb_arch, rpm_arch in RPM_ARCHES:
                parsed[(fedora_version, rpm_arch)] = run_converter(
                    debs[deb_arch], root / f"fc{fedora_version}-{deb_arch}", rpm_arch, fedora_version
                )

        reference = parsed[("44", "x86_64")]
        for (fedora_version, rpm_arch), item in parsed.items():
            for key in ("Name", "Version", "Release"):
                if item["metadata"][key] != reference["metadata"][key]:
                    raise RuntimeError(f"DEB SPECs disagree on {key} for Fedora {fedora_version} {rpm_arch}")
            if item["description"] != reference["description"]:
                raise RuntimeError(f"DEB descriptions differ for Fedora {fedora_version} {rpm_arch}")
            if item["changelog"] != reference["changelog"]:
                raise RuntimeError(f"DEB changelogs differ for Fedora {fedora_version} {rpm_arch}")
            if item["files"] != parsed[("44", rpm_arch)]["files"]:
                raise RuntimeError(f"DEB file lists differ between Fedora targets for {rpm_arch}")
            if item["install"] != parsed[("44", rpm_arch)]["install"]:
                raise RuntimeError(f"DEB install sections differ between Fedora targets for {rpm_arch}")
        x86 = parsed[("44", "x86_64")]

        source_names = {}
        for deb_arch, rpm_arch in RPM_ARCHES:
            source_basename = parsed[("44", rpm_arch)]["source"]
            source_name = f"claude-desktop-{deb_arch}-{source_basename}"
            source_names[rpm_arch] = source_name
            source_path = root / f"fc44-{deb_arch}" / source_basename
            (output / source_name).write_bytes(source_path.read_bytes())

        header = x86["header"]
        header = re.sub(r"(?m)^ExclusiveArch:.*\n", "ExclusiveArch:  x86_64 aarch64\n", header)
        header = re.sub(r"(?m)^Source\d+:.*\n", "", header)
        header += (
            f"\nSource0:        {source_names['x86_64']}\n"
            f"Source1:        {source_names['aarch64']}\n"
        )
        header = re.sub(
            r"(?m)^(?:Requires(?:\([^)]*\))?|Provides|Conflicts|Obsoletes):.*\n", "", header
        )
        header += "\n" + fedora_dependency_blocks(parsed) + "\n"

        install = "\n".join([
            "mkdir -p %{buildroot}",
            architecture_block("x86_64", [parsed[("44", "x86_64")]["install"].replace("%{SOURCE0}", "%{SOURCE0}")]),
            architecture_block("aarch64", [parsed[("44", "aarch64")]["install"].replace("%{SOURCE0}", "%{SOURCE1}")]),
        ])
        files = "\n".join([
            architecture_block("x86_64", parsed[("44", "x86_64")]["files"].splitlines()),
            architecture_block("aarch64", parsed[("44", "aarch64")]["files"].splitlines()),
        ])
        spec = (
            header.rstrip() + "\n\n%description\n" + x86["description"].strip()
            + "\n\n%prep\n\n%build\n\n%install\n" + install
            + "\n\n%files\n" + files
            + "\n\n%changelog\n" + reference["changelog"] + "\n"
        )
        (output / "claude-desktop.spec").write_text(spec, encoding="utf-8")
        (output / "claude-desktop.changes").write_text(reference["changelog"] + "\n", encoding="utf-8")

        metadata = {}
        for deb_arch, rpm_arch in RPM_ARCHES:
            metadata_path = args.metadata_amd64 if deb_arch == "amd64" else args.metadata_arm64
            if metadata_path:
                data = json.loads(Path(metadata_path).read_text(encoding="utf-8"))
            else:
                data = {"filename": debs[deb_arch].name}
            metadata[rpm_arch] = data
        versions = {metadata[arch].get("version") for arch in metadata}
        if len(versions) != 1 or None in versions:
            raise RuntimeError("The two upstream metadata files must contain the same version")
        (output / "upstream.json").write_text(
            json.dumps({"version": versions.pop(), "architectures": metadata}, indent=2) + "\n",
            encoding="utf-8",
        )

    print(f"SPEC={output / 'claude-desktop.spec'}")
    print(f"VERSION={reference['metadata']['Version']}")
    print(f"SOURCES={source_names['x86_64']},{source_names['aarch64']}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError, json.JSONDecodeError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)
