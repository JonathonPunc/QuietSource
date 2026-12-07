import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from quietsource import paths


class TailsPathTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        p = mock.patch("pathlib.Path.home", return_value=self.home)
        p.start()
        self.addCleanup(p.stop)
        e = mock.patch.dict(os.environ, {}, clear=False)
        e.start()
        self.addCleanup(e.stop)
        os.environ.pop("QS_DATA_DIR", None)

    def test_normal_linux(self):
        with mock.patch("quietsource.paths.is_tails", return_value=False):
            self.assertEqual(paths.data_root(), self.home / "QuietSource")
            self.assertIsNone(paths.amnesic_warning())

    def test_tails_with_persistent_storage(self):
        (self.home / "Persistent").mkdir()
        with mock.patch("quietsource.paths.is_tails", return_value=True):
            self.assertEqual(paths.data_root(), self.home / "Persistent" / "QuietSource")
            self.assertIsNone(paths.amnesic_warning())

    def test_tails_without_persistent_storage_warns(self):
        with mock.patch("quietsource.paths.is_tails", return_value=True):
            self.assertEqual(paths.data_root(), self.home / "QuietSource")
            self.assertIn("deleted when Tails shuts down", paths.amnesic_warning())

    def test_override(self):
        os.environ["QS_DATA_DIR"] = "/x/y"
        self.assertEqual(paths.data_root(), Path("/x/y"))

    def test_this_machine_is_not_tails(self):
        self.assertFalse(paths.is_tails())


if __name__ == "__main__":
    unittest.main()


class InstallerSignatureTests(unittest.TestCase):
    """The installer refuses unsigned, unverifiable and tampered bundles."""

    def setUp(self):
        import shutil
        import tempfile
        if not shutil.which("gpg"):
            self.skipTest("gpg not installed")
        root = Path(__file__).resolve().parents[1]
        self.t = Path(tempfile.mkdtemp())
        self.b, self.g, self.g2 = self.t / "b", self.t / "gpg", self.t / "gpg2"
        for d in (self.b, self.g, self.g2):
            d.mkdir(mode=0o700)
        shutil.copy(root / "tools/tails/install.sh", self.b)
        (self.b / "file.txt").write_text("hi")
        self.sums()
        self.gpg(self.g, "--passphrase", "", "--quick-generate-key", "Test signer", "ed25519", "sign", "1d")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.t, ignore_errors=True)

    def gpg(self, home, *args):
        subprocess.run(["gpg", "--batch", "--quiet", "--pinentry-mode", "loopback", *args],
                       env={**os.environ, "GNUPGHOME": str(home)}, check=True,
                       capture_output=True)

    def sums(self):
        names = sorted(p.name for p in self.b.iterdir() if p.name not in ("SHA256SUMS", "SHA256SUMS.asc"))
        subprocess.run(["sh", "-c", "sha256sum " + " ".join(names) + " > SHA256SUMS"], cwd=self.b, check=True)

    def install(self, home, **env):
        r = subprocess.run(["bash", str(self.b / "install.sh")], capture_output=True, text=True,
                           env={**os.environ, "GNUPGHOME": str(home),
                                "QS_INSTALL_DIR": str(self.t / "dest"), **env}, timeout=120)
        return r.stdout + r.stderr

    def sign(self):
        self.gpg(self.g, "--armor", "--detach-sign", "-o", str(self.b / "SHA256SUMS.asc"),
                 str(self.b / "SHA256SUMS"))

    def test_cases(self):
        self.assertIn("isn't signed", self.install(self.g))
        self.assertIn("continuing as asked", self.install(self.g, QS_ALLOW_UNVERIFIED="1").lower())
        self.sign()
        self.assertIn("Signed by key", self.install(self.g))
        self.assertIn("import the project's public key", self.install(self.g2))
        (self.b / "extra.sh").write_text("evil")
        self.sums()  # an attacker can update the checksums, but not the signature
        out = self.install(self.g)
        self.assertIn("does NOT match", out)
