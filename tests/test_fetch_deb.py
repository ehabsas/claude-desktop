import hashlib
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from scripts import fetch_deb


FINGERPRINT = fetch_deb.KEY_FINGERPRINT


class DebianVersionComparisonTests(unittest.TestCase):
    @patch("scripts.fetch_deb.subprocess.run")
    def test_dpkg_greater_result(self, run):
        run.return_value = SimpleNamespace(returncode=0)
        self.assertTrue(fetch_deb.debian_version_gt("2.0", "1.0"))

    @patch("scripts.fetch_deb.subprocess.run")
    def test_dpkg_not_greater_result(self, run):
        run.return_value = SimpleNamespace(returncode=1)
        self.assertFalse(fetch_deb.debian_version_gt("1.0", "2.0"))

    @patch("scripts.fetch_deb.subprocess.run")
    def test_dpkg_execution_error_is_not_treated_as_not_greater(self, run):
        run.return_value = SimpleNamespace(returncode=2)
        with self.assertRaisesRegex(RuntimeError, "could not compare"):
            fetch_deb.debian_version_gt("bad", "1.0")


class SignedAptIndexTests(unittest.TestCase):
    def make_inrelease(self, index_bytes, architecture="amd64", valid_until=None):
        digest = hashlib.sha256(index_bytes).hexdigest()
        expiry = f"Valid-Until: {format_datetime(valid_until)}\n" if valid_until else ""
        return (
            "-----BEGIN PGP SIGNED MESSAGE-----\n"
            "Hash: SHA256\n\n"
            "Origin: Anthropic\n"
            f"{expiry}"
            "SHA256:\n"
            f" {digest} 123 main/binary-{architecture}/Packages\n"
            "-----BEGIN PGP SIGNATURE-----\n"
            "test signature data\n"
        ).encode()

    @patch("scripts.fetch_deb.subprocess.run")
    @patch("scripts.fetch_deb.download_bytes")
    def test_verifies_pinned_key_signature_and_packages_digest(self, download, run):
        index = b"Package: claude-desktop\nVersion: 1.2.3\n"
        download.side_effect = [b"public key", self.make_inrelease(index)]
        run.return_value = SimpleNamespace(
            stdout=f"pub:::::::::\nfpr:::::::::{FINGERPRINT}:\n",
            returncode=0,
        )
        fetch_deb.verify_signed_index(index, "amd64")
        self.assertEqual(run.call_count, 3)
        self.assertIn("gpgv", run.call_args_list[-1].args[0])

    @patch("scripts.fetch_deb.subprocess.run")
    @patch("scripts.fetch_deb.download_bytes")
    def test_rejects_packages_digest_mismatch(self, download, run):
        index = b"untrusted index"
        download.side_effect = [b"public key", self.make_inrelease(b"different index")]
        run.return_value = SimpleNamespace(
            stdout=f"pub:::::::::\nfpr:::::::::{FINGERPRINT}:\n",
            returncode=0,
        )
        with self.assertRaisesRegex(RuntimeError, "Packages index SHA256 mismatch"):
            fetch_deb.verify_signed_index(index, "amd64")

    @patch("scripts.fetch_deb.subprocess.run")
    @patch("scripts.fetch_deb.download_bytes")
    def test_rejects_expired_signed_inrelease(self, download, run):
        index = b"Package: claude-desktop\\n"
        expired = datetime.now(timezone.utc) - timedelta(days=1)
        download.side_effect = [b"public key", self.make_inrelease(index, valid_until=expired)]
        run.return_value = SimpleNamespace(
            stdout=f"pub:::::::::\\nfpr:::::::::{FINGERPRINT}:\\n",
            returncode=0,
        )
        with self.assertRaisesRegex(RuntimeError, "metadata has expired"):
            fetch_deb.verify_signed_index(index, "amd64")

    @patch("scripts.fetch_deb.subprocess.run")
    @patch("scripts.fetch_deb.download_bytes")
    def test_rejects_wrong_anthropic_key_fingerprint(self, download, run):
        download.side_effect = [b"wrong key", self.make_inrelease(b"index")]
        run.return_value = SimpleNamespace(
            stdout="pub:::::::::\nfpr:::::::::AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA:\n",
            returncode=0,
        )
        with self.assertRaisesRegex(RuntimeError, "fingerprint mismatch"):
            fetch_deb.verify_signed_index(b"index", "amd64")


if __name__ == "__main__":
    unittest.main()
