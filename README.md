# Claude Desktop for Fedora

Native Fedora RPM packaging for the official Claude Desktop Debian package.

## GitHub release pipeline

The scheduled and manually dispatched GitHub Actions workflow. The separate validation workflow runs on pushes and pull requests. Use `validate_only` to run the complete SRPM build, four-target rebuild, and DNF install matrix without publishing or modifying a GitHub Release; `force` explicitly permits updating an existing release.

1. Reads Anthropic's stable APT package indexes independently for `amd64` and `arm64`.
2. Verifies Anthropic's pinned APT signing key and signed APT Release metadata (inline `InRelease`, or detached `Release.gpg` when needed), checks the Packages index digest, selects the newest package using Debian version comparison, verifies the DEB against its SHA-256, and requires both architectures to publish the same version.
3. Downloads both architecture-specific DEBs and validates their archive paths and link targets before extraction. It generates one architecture-aware SPEC containing both payload sources, separate `%ifarch` file/install sections, and dependency conditionals for Fedora 44/45 and both architectures.
4. Builds exactly one SRPM containing both official DEB payloads. The identical SRPM is independently rebuilt on Fedora 44 and Fedora 45 for x86_64 and aarch64, producing four RPMs; every RPM is structurally validated and then installed and smoke-tested with DNF in its matching Fedora environment.
5. Publishes one SPEC, one SRPM, four RPMs, one combined upstream metadata JSON, one changelog, and checksums as a single versioned GitHub Release.

The APT signing key is pinned to fingerprint `31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE`; the signed InRelease file authenticates the architecture-specific Packages index before any package metadata is trusted. The signed `Valid-Until` field is enforced when present. If the inline `InRelease` signature cannot be verified, the fetcher accepts the repository's detached `Release.gpg` only after independently verifying it with the same pinned key. `upstream.json` records the index, signed metadata source, signing-key fingerprint, package URL, and digest. DEBs are downloaded to temporary files and atomically moved into place only after SHA-256 verification. The upstream DEB URL is never constructed by swapping an architecture string in a filename. The fetcher follows Anthropic's documented APT-index method and uses the actual `Filename`, `Architecture`, and `SHA256` fields from each architecture-specific `Packages` index.

The Fedora 44 and 45 container images are pinned to the official multi-architecture manifest digests published by Docker's Fedora image metadata; update these digests deliberately when refreshing the build base. The workflow does **not** connect to COPR, submit COPR builds, or publish packages to any external RPM repository.

## Support and redistribution

This is community-maintained Fedora packaging and is not affiliated with Anthropic. Anthropic currently documents Claude Desktop for Ubuntu 22.04+ and Debian 12+; Fedora is not an officially supported distribution. The RPM may work, but Anthropic does not provide Fedora support.

The RPM and SRPM contain Anthropic's proprietary application payload. This repository's packaging code does not grant rights to that software; review Anthropic's current terms before redistributing the binary artifacts.

## Dependencies

Debian package names are not blindly copied into RPM `Requires`. Explicit Fedora mappings handle known name differences. Other dependencies are resolved against the selected Fedora release and target architecture with `dnf repoquery --whatprovides`; only an unambiguous provider is accepted, with an exact package-name match preferred. Debian version constraints on shared-library packages are not compared directly with Fedora EVRs: the mapped RPM package is required without a fabricated version constraint, while RPM's ELF dependency generator enforces the actual SONAME and symbol ABI requirements. Versioned non-library dependencies fail closed because Debian and RPM package versions are not directly comparable. Unmapped or ambiguous Debian dependencies fail closed instead of being dropped based on a package-name prefix; explicitly mapped shared-library dependencies are complemented by RPM's ELF ABI requirements.

Before artifacts are published, the workflow checks package-level RPM requirements against the package's own Provides and enabled Fedora repositories. ELF SONAME requirements are verified by the actual DNF installation smoke test, which also checks the expected RPM architecture.

## Changelog

The RPM changelog is generated from the Debian changelog file inside the downloaded DEB when present. If Anthropic's DEB does not ship one, the generated entry states that explicitly rather than inventing upstream change details.

## Scope

- Fedora 44 and Fedora 45
- x86_64 (official amd64 DEB)
- aarch64 (official arm64 DEB)
- Upstream source: Anthropic's stable APT repository

Run manually from **Actions → Build and publish Claude Desktop RPM → Run workflow**. The optional `force` input rebuilds and updates an already-published version.
