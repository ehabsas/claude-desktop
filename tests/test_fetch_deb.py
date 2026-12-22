import hashlib
import io
import tempfile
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


class VerifiedPackageDownloadTests(unittest.TestCase):
    def test_download_is_promoted_only_after_sha256_verification(self):
        payload = b"verified deb payload"
        expected = hashlib.sha256(payload).hexdigest()
        with tempfile.TemporaryDirectory() as directory:
            target = __import__("pathlib").Path(directory) / "package.deb"
            with patch("scripts.fetch_deb.urllib.request.urlopen", return_value=io.BytesIO(payload)):
                actual = fetch_deb.download_verified_package("https://example.invalid/package.deb", target, expected)
            self.assertEqual(actual, expected)
            self.assertEqual(target.read_bytes(), payload)
            self.assertEqual(list(target.parent.glob("*.part")), [])

    def test_failed_digest_does_not_publish_partial_package(self):
        payload = b"tampered payload"
        expected = hashlib.sha256(b"original payload").hexdigest()
        with tempfile.TemporaryDirectory() as directory:
            target = __import__("pathlib").Path(directory) / "package.deb"
            with patch("scripts.fetch_deb.urllib.request.urlopen", return_value=io.BytesIO(payload)):
                with self.assertRaisesRegex(RuntimeError, "SHA256 mismatch"):
                    fetch_deb.download_verified_package("https://example.invalid/package.deb", target, expected)
            self.assertFalse(target.exists())
            self.assertEqual(list(target.parent.glob("*.part")), [])

    def test_invalid_sha256_is_rejected_before_download(self):
        with tempfile.TemporaryDirectory() as directory:
            target = __import__("pathlib").Path(directory) / "package.deb"
            with patch("scripts.fetch_deb.urllib.request.urlopen") as urlopen:
                with self.assertRaisesRegex(RuntimeError, "Invalid SHA256"):
                    fetch_deb.download_verified_package("https://example.invalid/package.deb", target, "bad")
            urlopen.assert_not_called()


class SignedAptIndexTests(unittest.TestCase):
    def configure_gpg(self, run, fingerprint_output=None, verification_results=None):
        fingerprint_output = fingerprint_output or f"pub:::::::::\nfpr:::::::::{FINGERPRINT}:\n"
        results = iter(verification_results or [(0, "")])

        def fake_run(command, **kwargs):
            if "--show-keys" in command:
                return SimpleNamespace(stdout=fingerprint_output, stderr="", returncode=0)
            if "--import" in command:
                return SimpleNamespace(stdout="", stderr="", returncode=0)
            if "--export" in command:
                kwargs["stdout"].write(b"test keyring")
                return SimpleNamespace(stdout="", stderr="", returncode=0)
            if command[0] == "gpgv":
                status, diagnostic = next(results)
                return SimpleNamespace(stdout="", stderr=diagnostic, returncode=status)
            raise AssertionError(f"Unexpected GPG command: {command}")

        run.side_effect = fake_run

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
        self.configure_gpg(run)
        self.assertEqual(fetch_deb.verify_signed_index(index, "amd64"), "InRelease")
        self.assertEqual(run.call_count, 4)
        self.assertIn("gpgv", run.call_args_list[-1].args[0])

    @patch("scripts.fetch_deb.subprocess.run")
    @patch("scripts.fetch_deb.download_bytes")
    def test_uses_detached_release_signature_when_inrelease_signature_is_bad(self, download, run):
        index = b"Package: claude-desktop\n"
        digest = hashlib.sha256(index).hexdigest()
        release = (
            "Origin: Anthropic\n"
            "SHA256:\n"
            f" {digest} 123 main/binary-amd64/Packages\n"
        ).encode()
        download.side_effect = [b"public key", self.make_inrelease(index), release, b"detached signature"]
        self.configure_gpg(run, verification_results=[(1, "BAD signature"), (0, "")])
        self.assertEqual(fetch_deb.verify_signed_index(index, "amd64"), "Release.gpg")
        self.assertEqual(run.call_count, 5)

    @patch("scripts.fetch_deb.subprocess.run")
    @patch("scripts.fetch_deb.download_bytes")
    def test_rejects_when_both_inline_and_detached_signatures_fail(self, download, run):
        index = b"Package: claude-desktop\n"
        release = b"Origin: Anthropic\nSHA256:\n"
        download.side_effect = [b"public key", self.make_inrelease(index), release, b"bad detached signature"]
        self.configure_gpg(run, verification_results=[(1, "BAD InRelease"), (1, "BAD Release")])
        with self.assertRaisesRegex(RuntimeError, "Neither Anthropic InRelease nor detached Release.gpg"):
            fetch_deb.verify_signed_index(index, "amd64")

    @patch("scripts.fetch_deb.subprocess.run")
    @patch("scripts.fetch_deb.download_bytes")
    def test_accepts_crlf_inrelease_after_signature_verification(self, download, run):
        index = b"Package: claude-desktop\n"
        inrelease = self.make_inrelease(index).replace(b"\n", b"\\r\n")
        download.side_effect = [b"public key", inrelease]
        self.configure_gpg(run)
        self.assertEqual(fetch_deb.verify_signed_index(index, "amd64"), "InRelease")

    @patch("scripts.fetch_deb.subprocess.run")
    @patch("scripts.fetch_deb.download_bytes")
    def test_rejects_packages_digest_mismatch(self, download, run):
        index = b"untrusted index"
        download.side_effect = [b"public key", self.make_inrelease(b"different index")]
        self.configure_gpg(run)
        with self.assertRaisesRegex(RuntimeError, "Packages index SHA256 mismatch"):
            fetch_deb.verify_signed_index(index, "amd64")

    @patch("scripts.fetch_deb.subprocess.run")
    @patch("scripts.fetch_deb.download_bytes")
    def test_rejects_expired_signed_inrelease(self, download, run):
        index = b"Package: claude-desktop\n"
        expired = datetime.now(timezone.utc) - timedelta(days=1)
        download.side_effect = [b"public key", self.make_inrelease(index, valid_until=expired)]
        self.configure_gpg(run)
        with self.assertRaisesRegex(RuntimeError, "metadata has expired"):
            fetch_deb.verify_signed_index(index, "amd64")

    @patch("scripts.fetch_deb.subprocess.run")
    @patch("scripts.fetch_deb.download_bytes")
    def test_rejects_additional_untrusted_primary_key(self, download, run):
        download.side_effect = [b"mixed keyring", self.make_inrelease(b"index")]
        fingerprint = (
            f"pub:::::::::\nfpr:::::::::{FINGERPRINT}:\n"
            "pub:::::::::\nfpr:::::::::AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA:\n"
        )
        self.configure_gpg(run, fingerprint_output=fingerprint)
        with self.assertRaisesRegex(RuntimeError, "primary fingerprint mismatch"):
            fetch_deb.verify_signed_index(b"index", "amd64")

    @patch("scripts.fetch_deb.subprocess.run")
    @patch("scripts.fetch_deb.download_bytes")
    def test_rejects_wrong_anthropic_key_fingerprint(self, download, run):
        download.side_effect = [b"wrong key", self.make_inrelease(b"index")]
        fingerprint = "pub:::::::::\nfpr:::::::::AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA:\n"
        self.configure_gpg(run, fingerprint_output=fingerprint)
        with self.assertRaisesRegex(RuntimeError, "fingerprint mismatch"):
            fetch_deb.verify_signed_index(b"index", "amd64")


if __name__ == "__main__":
    unittest.main()
