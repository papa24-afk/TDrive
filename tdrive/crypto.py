import json
import os
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

KDF_ITERATIONS = 600_000
SALT_SIZE = 16
NONCE_SIZE = 12
TAG_SIZE = 16
_VERIFIER = b"tdrive-key-check-v1"
_VERIFIER_AAD = b"tdrive-verifier"


class WrongPassword(Exception):
    pass


def derive_key(password: str, salt: bytes, iterations: int = KDF_ITERATIONS) -> bytes:
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=iterations)
    return kdf.derive(password.encode("utf-8"))


def chunk_aad(chunk_index: int) -> bytes:
    return b"tdrive-chunk:" + str(chunk_index).encode()


class ChunkCipher:
    def __init__(self, key: bytes):
        if len(key) != 32:
            raise ValueError("AES-256 requires a 32 byte key")
        self._key = key
        self._aead = AESGCM(key)

    def encrypt(self, data: bytes, aad: bytes) -> tuple[bytes, bytes]:
        nonce = os.urandom(NONCE_SIZE)
        return nonce, self._aead.encrypt(nonce, data, aad)

    def decrypt(self, nonce: bytes, data: bytes, aad: bytes) -> bytes:
        return self._aead.decrypt(nonce, data, aad)

    def decrypt_slice(self, nonce: bytes, data: bytes, offset: int) -> bytes:
        """Decrypts bytes taken from position `offset` of a GCM ciphertext without the rest of it.

        GCM is CTR mode plus a tag, so any slice can be decrypted on its own; the tag is not checked. Used only to
        start media playback before a whole piece has arrived; full downloads still verify every piece.
        """
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        block, skip = divmod(offset, 16)
        counter = nonce + ((2 + block) & 0xFFFFFFFF).to_bytes(4, "big")
        dec = Cipher(algorithms.AES(self._key), modes.CTR(counter)).decryptor()
        return dec.update(bytes(skip) + data)[skip:]


class Vault:
    """Key derivation parameters and a password verifier, kept outside the index so the index can be restored."""

    def __init__(self, path: Path):
        self.path = path

    def exists(self) -> bool:
        return self.path.exists()

    def _read(self) -> dict:
        return json.loads(self.path.read_text("utf-8"))

    def salt(self) -> bytes:
        return bytes.fromhex(self._read()["salt"])

    def iterations(self) -> int:
        return int(self._read().get("iterations", KDF_ITERATIONS))

    def create(self, password: str, salt: bytes | None = None, iterations: int = KDF_ITERATIONS) -> bytes:
        salt = salt or os.urandom(SALT_SIZE)
        key = derive_key(password, salt, iterations)
        nonce, ct = ChunkCipher(key).encrypt(_VERIFIER, _VERIFIER_AAD)
        payload = {"version": 1, "kdf": "pbkdf2-sha256", "iterations": iterations,
                   "salt": salt.hex(), "verifier": (nonce + ct).hex()}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2), "utf-8")
        os.replace(tmp, self.path)
        return key

    def unlock(self, password: str) -> bytes:
        data = self._read()
        key = derive_key(password, bytes.fromhex(data["salt"]), int(data["iterations"]))
        blob = bytes.fromhex(data["verifier"])
        try:
            ChunkCipher(key).decrypt(blob[:NONCE_SIZE], blob[NONCE_SIZE:], _VERIFIER_AAD)
        except InvalidTag:
            raise WrongPassword("Incorrect password") from None
        return key
