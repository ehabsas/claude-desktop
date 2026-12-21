# Claude Desktop for Fedora

Native Fedora RPM packaging for the official Claude Desktop Debian package.

## Build and release

The GitHub Actions workflow checks Anthropic's stable APT package index, downloads the newest amd64 DEB, verifies its SHA-256 checksum from the index, and builds RPM and SRPM packages in Fedora 44 and Fedora 45 environments.

A successful build publishes a GitHub Release containing the RPMs, SRPMs, generated SPEC files, Debian changelog (when shipped in the DEB), and SHA-256 checksums.

This repository does not publish to COPR and does not configure or invoke any COPR service.

## Manual run

Use **Actions → Build and publish Claude Desktop RPM → Run workflow**. The workflow discovers the current stable upstream version automatically.

## Dependency handling

The DEB's Debian package names are not copied into RPM `Requires`. RPM's ELF dependency generator derives Fedora-compatible shared-library requirements from the packaged binaries. This avoids emitting Debian-only package names as Fedora dependencies. Review the generated RPM requirements in each release before installation.

## Scope

- Fedora 44 and 45
- x86_64 (Anthropic's amd64 DEB)
- Upstream source: Anthropic's stable APT repository
