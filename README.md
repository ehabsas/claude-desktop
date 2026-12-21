# Claude Desktop for Fedora

Native Fedora RPM packaging for the official Claude Desktop Debian package.

## GitHub release pipeline

The scheduled and manually dispatched GitHub Actions workflow:

1. Reads Anthropic's stable amd64 APT package index.
2. Selects the newest Debian version and verifies the downloaded DEB against the index's SHA-256.
3. Converts the DEB payload into an RPM SPEC and extracts the Debian changelog shipped inside the package.
4. Builds and validates RPM and SRPM packages in Fedora 44 and Fedora 45 containers.
5. Publishes the RPMs, SRPMs, SPEC, upstream metadata, changelog, and checksums as a versioned GitHub Release.

The workflow does **not** connect to COPR, submit COPR builds, or publish packages to any external RPM repository.

## Dependencies

Debian package names are not blindly copied into RPM `Requires`. Known Debian dependencies are mapped to their Fedora package names. Unmapped Debian library package names are not emitted as invalid Fedora package names; RPM's ELF dependency generator supplies the corresponding shared-library requirements. Unmapped non-library dependencies fail the conversion and require an explicit mapping.

Before artifacts are published, the workflow checks every generated RPM requirement against the package's own Provides and the enabled Fedora repositories.

## Changelog

The RPM changelog is generated from the Debian changelog file inside the downloaded DEB when present. If Anthropic's DEB does not ship one, the generated entry states that explicitly rather than inventing upstream change details.

## Scope

- Fedora 44 and Fedora 45
- x86_64 (Anthropic's amd64 DEB)
- Upstream source: Anthropic's stable APT repository

Run manually from **Actions → Build and publish Claude Desktop RPM → Run workflow**. The optional `force` input rebuilds and updates an already-published version.
