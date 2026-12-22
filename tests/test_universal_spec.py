import importlib.util
import unittest
from pathlib import Path

module_path = Path(__file__).resolve().parents[1] / "scripts" / "deb2rpm-universal.py"
spec = importlib.util.spec_from_file_location("deb2rpm_universal", module_path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
architecture_block = module.architecture_block
fedora_dependency_blocks = module.fedora_dependency_blocks
parse_spec = module.parse_spec


SPEC = """Name: claude-desktop
Version: 1.2.3
Release: 1%{?dist}
Summary: Claude
License: LicenseRef-proprietary
URL: https://claude.ai/
ExclusiveArch: x86_64
Source0: data.tar.xz
Requires: glibc
AutoReqProv: yes

%description
Claude Desktop

%prep

%build

%install
mkdir -p %{buildroot}
tar -xJf %{SOURCE0} -C %{buildroot}

%files
/usr/bin/claude-desktop

%changelog
* Tue Dec 01 2026 Maintainer <maintainer@example.invalid> - 1.2.3-1
- Initial package
"""


class UniversalSpecTests(unittest.TestCase):
    def test_parses_generated_architecture_spec(self):
        parsed = parse_spec(SPEC)
        self.assertEqual(parsed["source"], "data.tar.xz")
        self.assertEqual(parsed["metadata"]["Version"], "1.2.3")
        self.assertEqual(parsed["dependencies"], ["Requires: glibc"])
        self.assertIn("/usr/bin/claude-desktop", parsed["files"])

    def test_architecture_block_is_closed(self):
        self.assertEqual(
            architecture_block("aarch64", ["Requires: glibc", "Requires: gtk3"]),
            "%ifarch aarch64\nRequires: glibc\nRequires: gtk3\n%endif",
        )

    def test_parser_rejects_missing_source(self):
        with self.assertRaisesRegex(RuntimeError, "exactly one DEB payload source"):
            parse_spec(SPEC.replace("Source0: data.tar.xz\n", ""))

    def test_dependencies_are_conditioned_by_fedora_and_architecture(self):
        parsed = {
            ("44", "x86_64"): {"dependencies": ["Requires: libfoo44"]},
            ("44", "aarch64"): {"dependencies": ["Requires: libfoo44-arm"]},
            ("45", "x86_64"): {"dependencies": ["Requires: libfoo45"]},
            ("45", "aarch64"): {"dependencies": ["Requires: libfoo45-arm"]},
        }
        result = fedora_dependency_blocks(parsed)
        self.assertIn("%if 0%{?fedora} == 44", result)
        self.assertIn("%if 0%{?fedora} == 45", result)
        self.assertIn("%ifarch x86_64\nRequires: libfoo44\n%endif", result)
        self.assertIn("%ifarch aarch64\nRequires: libfoo45-arm\n%endif", result)


if __name__ == "__main__":
    unittest.main()
