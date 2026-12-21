# Claude Desktop for Fedora

Native Fedora RPM packaging for the official Claude Desktop Debian package.

## GitHub release pipeline

The scheduled and manually dispatched GitHub Actions workflow:

1. Reads Anthropic's stable APT package indexes independently for `amd64` and `arm64`.
2. Selects the newest package from each index using Debian version comparison, verifies the DEB against that index entry's SHA-256, and requires both architectures to publish the same version.
3. Converts each DEB payload into an RPM SPEC and extracts the Debian changelog shipped inside the package.
4. Builds and validates four RPM targets in Fedora 44 and Fedora 45 containers: x86_64 from the official amd64 DEB, and aarch64 from the official arm64 DEB.
5. Publishes the RPMs, SRPMs, per-target SPEC/upstream metadata/changelog, and combined checksums as one versioned GitHub Release.

The upstream DEB URL is never constructed by swapping an architecture string in a filename. The fetcher follows Anthropic's documented APT-index method and uses the actual `Filename`, `Architecture`, and `SHA256` fields from each architecture-specific `Packages` index.

The workflow does **not** connect to COPR, submit COPR builds, or publish packages to any external RPM repository.

## Dependencies

Debian package names are not blindly copied into RPM `Requires`. Known Debian dependencies are mapped to their Fedora package names. Unmapped Debian library package names are not emitted as invalid Fedora package names; RPM's ELF dependency generator supplies the corresponding shared-library requirements. Unmapped non-library dependencies fail the conversion and require an explicit mapping.

Before artifacts are published, the workflow checks every generated RPM requirement against the package's own Provides and the enabled Fedora repositories, and verifies the expected RPM architecture.

## Changelog

The RPM changelog is generated from the Debian changelog file inside the downloaded DEB when present. If Anthropic's DEB does not ship one, the generated entry states that explicitly rather than inventing upstream change details.

## Scope

- Fedora 44 and Fedora 45
- x86_64 (official amd64 DEB)
- aarch64 (official arm64 DEB)
- Upstream source: Anthropic's stable APT repository

Run manually from **Actions → Build and publish Claude Desktop RPM → Run workflow**. The optional `force` input rebuilds and updates an already-published version.
