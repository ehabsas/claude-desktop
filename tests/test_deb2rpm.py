import io
import tarfile
import tempfile
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts.deb2rpm import (
    archive_listing_name,
    validate_archive_members,
    validate_data_archive,
    convert_debian_dependencies,
    control_fields,
    resolve_fedora_package,
    rpm_architecture,
    rpm_changelog,
    rpm_file_entries,
    rpm_version,
    run,
    validate_tar_member,
)


class DebianMetadataTests(unittest.TestCase):
    def test_control_parser_keeps_multiline_description(self):
        fields = control_fields(
            "Package: claude-desktop\n"
            "Version: 1.2.3-1\n"
            "Description: Claude Desktop\n"
            " A desktop application\n"
        )
        self.assertEqual(fields["Package"], "claude-desktop")
        self.assertEqual(fields["Description"], "Claude Desktop\nA desktop application")

    def test_supported_debian_architectures_map_to_rpm_architectures(self):
        self.assertEqual(rpm_architecture("amd64"), "x86_64")
        self.assertEqual(rpm_architecture("arm64"), "aarch64")

    def test_unsupported_debian_architecture_fails_closed(self):
        with self.assertRaisesRegex(RuntimeError, "Unsupported official Debian architecture"):
            rpm_architecture("i386")

    def test_debian_version_conversion(self):
        self.assertEqual(rpm_version("1:2.3.4-5"), ("Epoch: 1\n", "2.3.4", "5"))
        self.assertEqual(rpm_version("2:1.0-1"), ("Epoch: 2\n", "1.0", "1"))
        self.assertEqual(rpm_version("1.0-2"), ("", "1.0", "2"))
        self.assertEqual(rpm_version("2.3.4"), ("", "2.3.4", "1"))
        self.assertEqual(rpm_version("1.0~rc1-1"), ("", "1.0~rc1", "1"))

    def test_xz_archive_validation_uses_streaming_reader(self):
        with tempfile.TemporaryDirectory() as directory:
            archive_path = Path(directory) / "payload.tar.xz"
            with tarfile.open(archive_path, mode="w:xz") as archive:
                folder = tarfile.TarInfo("usr/share/claude-desktop")
                folder.type = tarfile.DIRTYPE
                archive.addfile(folder)
                payload = b"app"
                item = tarfile.TarInfo("usr/share/claude-desktop/app")
                item.size = len(payload)
                archive.addfile(item, io.BytesIO(payload))
            names = validate_data_archive(archive_path)
        self.assertIn("usr/share/claude-desktop/", names)
        self.assertIn("usr/share/claude-desktop/app", names)

    def test_tar_directory_listing_keeps_trailing_slash(self):
        member = __import__("tarfile").TarInfo("usr/share")
        member.type = __import__("tarfile").DIRTYPE
        self.assertEqual(archive_listing_name(member), "usr/share/")

    def test_archive_rejects_files_nested_under_symlink_directories(self):
        tarfile = __import__("tarfile")
        link = tarfile.TarInfo("usr/lib/redirect")
        link.type = tarfile.SYMTYPE
        link.linkname = "../share"
        child = tarfile.TarInfo("usr/lib/redirect/payload")
        with self.assertRaisesRegex(RuntimeError, "nested under a symlink"):
            validate_archive_members([link, child])

    def test_archive_rejects_duplicate_file_paths(self):
        tarfile = __import__("tarfile")
        first = tarfile.TarInfo("usr/bin/claude")
        second = tarfile.TarInfo("usr/bin/claude")
        with self.assertRaisesRegex(RuntimeError, "Duplicate or conflicting path"):
            validate_archive_members([first, second])

    def test_archive_rejects_files_nested_under_regular_files(self):
        tarfile = __import__("tarfile")
        parent = tarfile.TarInfo("usr/lib/claude")
        child = tarfile.TarInfo("usr/lib/claude/payload")
        with self.assertRaisesRegex(RuntimeError, "non-directory parent"):
            validate_archive_members([parent, child])

    def test_archive_rejects_parent_directory_traversal(self):
        member = __import__("tarfile").TarInfo("../outside")
        with self.assertRaisesRegex(RuntimeError, "Unsafe path"):
            validate_tar_member(member)

    def test_archive_rejects_absolute_member_paths(self):
        member = __import__("tarfile").TarInfo("/etc/passwd")
        with self.assertRaisesRegex(RuntimeError, "Unsafe path"):
            validate_tar_member(member)

    def test_archive_rejects_symlinks_escaping_buildroot(self):
        member = __import__("tarfile").TarInfo("usr/bin/escape")
        member.type = __import__("tarfile").SYMTYPE
        member.linkname = "../../../../etc/passwd"
        with self.assertRaisesRegex(RuntimeError, "Symlink escapes"):
            validate_tar_member(member)

    def test_archive_allows_internal_relative_symlinks(self):
        member = __import__("tarfile").TarInfo("usr/bin/claude")
        member.type = __import__("tarfile").SYMTYPE
        member.linkname = "../lib/claude-desktop/claude"
        validate_tar_member(member)

    def test_archive_rejects_escaping_hardlinks(self):
        member = __import__("tarfile").TarInfo("usr/bin/escape")
        member.type = __import__("tarfile").LNKTYPE
        member.linkname = "../../etc/passwd"
        with self.assertRaisesRegex(RuntimeError, "Hardlink escapes"):
            validate_tar_member(member)

    def test_archive_rejects_special_device_entries(self):
        member = __import__("tarfile").TarInfo("dev/example")
        member.type = __import__("tarfile").CHRTYPE
        with self.assertRaisesRegex(RuntimeError, "Unsupported special file"):
            validate_tar_member(member)

    def test_rpm_file_list_does_not_claim_shared_parent_directories(self):
        entries = rpm_file_entries(
            [
                "./usr/",
                "./usr/bin/",
                "./usr/bin/claude-desktop",
                "./usr/lib/",
                "./usr/lib/claude-desktop/",
                "./usr/lib/claude-desktop/resources/",
                "./usr/lib/claude-desktop-extra/",
                "./usr/lib/other-claude-desktop/",
                "./usr/share/applications/",
                "./usr/share/applications/claude-desktop.desktop",
            ],
            "claude-desktop",
        )
        self.assertNotIn("%dir /usr", entries)
        self.assertNotIn("%dir /usr/bin", entries)
        self.assertNotIn("%dir /usr/lib", entries)
        self.assertNotIn("%dir /usr/share/applications", entries)
        self.assertIn("%dir /usr/lib/claude-desktop", entries)
        self.assertIn("%dir /usr/lib/claude-desktop/resources", entries)
        self.assertNotIn("%dir /usr/lib/claude-desktop-extra", entries)
        self.assertNotIn("%dir /usr/lib/other-claude-desktop", entries)
        self.assertIn("/usr/bin/claude-desktop", entries)
        self.assertIn("/usr/share/applications/claude-desktop.desktop", entries)

    def test_known_debian_dependency_maps_to_fedora_name(self):
        result = convert_debian_dependencies({"Depends": "libasound2 (>= 1.0), xdg-utils"})
        self.assertIn("Requires: alsa-lib", result)
        self.assertIn("Requires: xdg-utils", result)
        self.assertNotIn("libasound2", "\n".join(result))

    def test_versioned_library_dependency_uses_unversioned_rpm_requirement(self):
        result = convert_debian_dependencies({"Depends": "libasound2 (>= 2:1.2.3-4)"})
        self.assertEqual(result, ["Requires: alsa-lib"])

    def test_versioned_non_library_dependency_fails_closed(self):
        with self.assertRaisesRegex(RuntimeError, "Debian and RPM package versions are not directly comparable"):
            convert_debian_dependencies({"Depends": "xdg-utils (>= 1.0)"})

    def test_reports_all_unmapped_dependencies_in_one_error(self):
        with self.assertRaises(RuntimeError) as raised:
            convert_debian_dependencies({"Depends": "libunknown0, libunknown1"})
        self.assertIn("libunknown0", str(raised.exception))
        self.assertIn("libunknown1", str(raised.exception))

    def test_or_dependency_keeps_all_mapped_alternatives(self):
        result = convert_debian_dependencies({"Depends": "xdg-utils | kde-cli-tools"})
        self.assertEqual(result, ["Requires: (xdg-utils or kde-cli-tools)"])

    def test_or_dependency_fails_when_an_alternative_cannot_be_mapped(self):
        with self.assertRaisesRegex(RuntimeError, "Cannot safely translate OR dependency"):
            convert_debian_dependencies({"Depends": "unknown-helper | libunknown0"})

    def test_kde_cli_tools_maps_to_fedora_package(self):
        result = convert_debian_dependencies({"Depends": "kde-cli-tools"})
        self.assertEqual(result, ["Requires: kde-cli-tools"])

    def test_fedora_provides_lookup_resolves_unique_provider(self):
        with patch("scripts.deb2rpm.run", return_value=SimpleNamespace(stdout="kde-runtime\n")):
            self.assertEqual(resolve_fedora_package("kde-runtime"), "kde-runtime")

    def test_fedora_provides_lookup_rejects_ambiguous_providers(self):
        with patch("scripts.deb2rpm.run", return_value=SimpleNamespace(stdout="provider-a\nprovider-b\n")):
            self.assertIsNone(resolve_fedora_package("virtual-feature"))

    def test_fedora_provides_lookup_targets_release_and_architecture(self):
        with patch("scripts.deb2rpm.run", return_value=SimpleNamespace(stdout="provider-a\n")) as mocked:
            self.assertEqual(
                resolve_fedora_package("virtual-feature", rpm_arch="aarch64", fedora_version="45"),
                "provider-a",
            )
        self.assertEqual(
            mocked.call_args.args[0],
            ["dnf", "--releasever", "45", "--forcearch", "aarch64", "-q", "repoquery",
             "--available", "--whatprovides", "virtual-feature", "--qf", "%{name}"],
        )

    def test_fedora_provides_lookup_rejects_unsupported_target(self):
        with self.assertRaisesRegex(RuntimeError, "Unsupported Fedora release"):
            resolve_fedora_package("virtual-feature", fedora_version="43")

    def test_converter_uses_automatic_fedora_provider_lookup(self):
        result = convert_debian_dependencies(
            {"Depends": "kde-runtime"},
            package_resolver=lambda name: "kde-runtime" if name == "kde-runtime" else None,
        )
        self.assertEqual(result, ["Requires: kde-runtime"])

    def test_unmapped_non_library_dependency_fails_closed(self):
        with self.assertRaisesRegex(RuntimeError, "No Fedora package mapping"):
            convert_debian_dependencies({"Depends": "unknown-helper-package"})

    def test_unmapped_library_dependency_fails_closed(self):
        with self.assertRaisesRegex(RuntimeError, "No Fedora package mapping"):
            convert_debian_dependencies({"Depends": "libunknown0"})

    @patch("scripts.deb2rpm.subprocess.run", side_effect=subprocess.TimeoutExpired("dnf", 120))
    def test_command_runner_reports_timeout(self, _run):
        with self.assertRaisesRegex(RuntimeError, "Command timed out after 120s"):
            run(["dnf", "repoquery"], capture=True, timeout=120)

    def test_libglib2_bin_maps_to_glib2(self):
        result = convert_debian_dependencies({"Depends": "libglib2.0-bin"})
        self.assertEqual(result, ["Requires: glib2"])

    def test_pipewire_runtime_library_maps_to_pipewire_libraries(self):
        result = convert_debian_dependencies({"Depends": "libpipewire-0.3-0"})
        self.assertEqual(result, ["Requires: pipewire-libs"])

    def test_versioned_glib2_bin_dependency_fails_closed(self):
        with self.assertRaisesRegex(RuntimeError, "Debian and RPM package versions are not directly comparable"):
            convert_debian_dependencies({"Depends": "libglib2.0-bin (>= 2.0)"})

    def test_debian_changelog_is_converted(self):
        source = (
            "claude-desktop (1.2.3-1) stable; urgency=medium\n\n"
            "  * Improve desktop integration.\n\n"
            " -- Anthropic Release Bot <release@example.com>  "
            "Tue, 01 Dec 2026 12:00:00 +0000\n"
        )
        result = rpm_changelog(source, "1.2.3", "1")
        self.assertIn("* Tue Dec 01 2026 Anthropic Release Bot <release@example.com> - 1.2.3-1", result)
        self.assertIn("- Improve desktop integration.", result)
        self.assertRegex(
            result,
            r"\* .* Ehab El-Gedawy <ehabsas@gmail\.com> - 1\.2\.3-1\n"
            r"- Build and package Claude Desktop for Fedora from Anthropic's official DEB\.",
        )


if __name__ == "__main__":
    unittest.main()
