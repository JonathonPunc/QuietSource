"""Encrypted storage for research runs.

Layout (in ~/QuietSource/vault by default):
    vault.key        a random 256-bit data key, encrypted with a key derived
                     from your passphrase (scrypt)
    runs/<id>.bin    one file per run, AES-256-GCM encrypted with the data key

File names are random, so they reveal nothing about what you researched.
Wiping destroys vault.key; without it the run files are unreadable.
"""

from __future__ import annotations

import base64
import json
import os
import secrets
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from .paths import data_root

DEFAULT_DIR = data_root() / "vault"
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**17, 8, 1
KEY_AAD = b"quietsource-vault-key-v1"
MIN_PASSPHRASE = 10


class VaultError(RuntimeError):
    pass


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def _unb64(s: str) -> bytes:
    return base64.b64decode(s)


def _kek(passphrase: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return Scrypt(salt=salt, length=32, n=n, r=r, p=p).derive(passphrase.encode())


def _write_private(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


class Vault:
    def __init__(self, root: Path = DEFAULT_DIR):
        self.root = Path(root)
        self.key_file = self.root / "vault.key"
        self.runs = self.root / "runs"
        self._key: bytes | None = None

    # ------------------------------------------------------------ keys
    def exists(self) -> bool:
        return self.key_file.exists()

    def create(self, passphrase: str) -> None:
        if self.exists():
            raise VaultError(f"A vault already exists at {self.root}")
        if len(passphrase) < MIN_PASSPHRASE:
            raise VaultError(f"Use a passphrase of at least {MIN_PASSPHRASE} characters.")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.runs.mkdir(exist_ok=True, mode=0o700)
        os.chmod(self.root, 0o700)
        data_key, salt, nonce = AESGCM.generate_key(256), os.urandom(16), os.urandom(12)
        wrapped = AESGCM(_kek(passphrase, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)).encrypt(
            nonce, data_key, KEY_AAD)
        _write_private(self.key_file, json.dumps({
            "v": 1, "kdf": "scrypt", "n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P,
            "salt": _b64(salt), "nonce": _b64(nonce), "wrapped": _b64(wrapped),
        }).encode())
        self._key = data_key

    def unlock(self, passphrase: str) -> None:
        if not self.exists():
            raise VaultError(f"No vault at {self.root}")
        meta = json.loads(self.key_file.read_text())
        kek = _kek(passphrase, _unb64(meta["salt"]), meta["n"], meta["r"], meta["p"])
        try:
            self._key = AESGCM(kek).decrypt(_unb64(meta["nonce"]), _unb64(meta["wrapped"]),
                                            KEY_AAD)
        except InvalidTag:
            raise VaultError("Wrong passphrase.") from None

    def use_key(self, key: bytes) -> None:
        """Use an already-unlocked data key (handed over from the parent process)."""
        if len(key) != 32:
            raise VaultError("Bad vault key")
        self._key = key

    @property
    def key(self) -> bytes:
        if self._key is None:
            raise VaultError("Vault is locked")
        return self._key

    # ------------------------------------------------------------ runs
    def save(self, record: dict) -> str:
        run_id = secrets.token_hex(8)
        nonce = os.urandom(12)
        blob = AESGCM(self.key).encrypt(nonce, json.dumps(record).encode(), run_id.encode())
        self.runs.mkdir(parents=True, exist_ok=True, mode=0o700)
        _write_private(self.runs / f"{run_id}.bin", nonce + blob)
        return run_id

    def update(self, run_id: str, record: dict) -> None:
        """Replace a run's contents, keeping its id."""
        self.load(run_id)  # validates id and key
        nonce = os.urandom(12)
        blob = AESGCM(self.key).encrypt(nonce, json.dumps(record).encode(), run_id.encode())
        _write_private(self.runs / f"{run_id}.bin", nonce + blob)

    def load(self, run_id: str) -> dict:
        if not all(c in "0123456789abcdef" for c in run_id) or not run_id:
            raise VaultError(f"Bad run id {run_id!r}")
        path = self.runs / f"{run_id}.bin"
        if not path.exists():
            raise VaultError(f"No run {run_id}")
        data = path.read_bytes()
        try:
            return json.loads(AESGCM(self.key).decrypt(data[:12], data[12:], run_id.encode()))
        except InvalidTag:
            raise VaultError(f"Run {run_id} is damaged or was tampered with.") from None

    def list(self) -> list[tuple[str, dict]]:
        out = []
        for path in sorted(self.runs.glob("*.bin")) if self.runs.exists() else []:
            rec = self.load(path.stem)
            out.append((path.stem, rec.get("manifest", {})))
        out.sort(key=lambda x: x[1].get("started", ""))
        return out

    def delete(self, run_id: str) -> None:
        self.load(run_id)  # validates id and key
        _shred(self.runs / f"{run_id}.bin")

    def wipe(self) -> int:
        """Destroy the key and all runs. Returns how many runs were removed."""
        count = 0
        if self.runs.exists():
            for path in self.runs.glob("*.bin"):
                _shred(path)
                count += 1
        if self.key_file.exists():
            _shred(self.key_file)
        self._key = None
        return count


def _shred(path: Path) -> None:
    """Overwrite then delete. On SSDs and journaling filesystems overwriting
    isn't guaranteed to reach every old copy, which is why the data is
    encrypted in the first place: destroying the key is what really counts."""
    try:
        size = path.stat().st_size
        with open(path, "r+b") as f:
            f.write(os.urandom(size))
            f.flush()
            os.fsync(f.fileno())
    finally:
        path.unlink(missing_ok=True)
