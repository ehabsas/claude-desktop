import unittest

from scripts.deb2rpm import (
    convert_debian_dependencies,
    control_fields,
    rpm_architecture,
    rpm_changelog,
    rpm_version,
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
        self.assertEqual(rpm_version("2.3.4"), ("", "2.3.4", "1"))

    def test_known_debian_dependency_maps_to_fedora_name(self):
        result = convert_debian_dependencies({"Depends": "libasound2 (>= 1.0), xdg-utils"})
        self.assertIn("Requires: alsa-lib >= 1.0-1", result)
        self.assertIn("Requires: xdg-utils", result)
        self.assertNotIn("libasound2", "\n".join(result))

    def test_unmapped_non_library_dependency_fails_closed(self):
        with self.assertRaisesRegex(RuntimeError, "No Fedora package mapping"):
            convert_debian_dependencies({"Depends": "unknown-helper-package"})

    def test_unmapped_library_is_left_to_elf_dependency_generator(self):
        self.assertEqual(convert_debian_dependencies({"Depends": "libunknown0"}), [])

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


if __name__ == "__main__":
    unittest.main()
