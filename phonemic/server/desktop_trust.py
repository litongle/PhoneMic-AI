"""Desktop sharing grants, independent of input pairing and scoped to a signing key.

Only the user's local approval UI writes this store. A grant is usable only
after the already paired, direct LAN connection proves possession for this start.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile


@dataclass(frozen=True)
class Device:
    id: str

    def __post_init__(self):
        if not re.fullmatch("[a-f0-9]{64}", self.id):
            raise ValueError("设备标识格式无效")

    @property
    def code(self):
        return " ".join(self.id[i : i + 4].upper() for i in range(0, 16, 4))


def verify_device(message, challenge: bytes, binding: bytes) -> Device | None:
    """Check a single purpose, Android Keystore P-256 proof; never accept a claimed id."""
    from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    if len(challenge) != 32 or len(binding) != 48:
        return None
    try:
        public, proof = message["public"], message["signature"]
        if any(not isinstance(v, str) or len(v) > 196 for v in (public, proof)):
            return None
        der = base64.b64decode(public, validate=True)
        key = serialization.load_der_public_key(der)
        if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(
            key.curve, ec.SECP256R1
        ):
            return None
        signature = base64.b64decode(proof, validate=True)
        key.verify(
            signature,
            b"PhoneMic-AI/desktop/v1\0" + binding + challenge,
            ec.ECDSA(hashes.SHA256()),
        )
        canonical = key.public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        return Device(hashlib.sha256(canonical).hexdigest())
    except (
        InvalidSignature,
        UnsupportedAlgorithm,
        ValueError,
        TypeError,
        KeyError,
        OverflowError,
    ):
        return None


class TrustBook:
    """Per-Windows-user opt-in grants. No PINs, IP addresses, private keys or video."""

    def __init__(self, path: Path):
        self.path = path

    def entries(self):
        try:
            data = json.loads(self.path.read_bytes())
            if not isinstance(data, dict) or data.get("version") != 1:
                return {}
            items = data["devices"]
            if not isinstance(items, dict):
                return {}
            return {
                Device(key).id: datetime.fromisoformat(date).isoformat(
                    timespec="seconds"
                )
                for key, date in items.items()
            }
        except (OSError, TypeError, ValueError, KeyError, OverflowError):
            return {}

    def contains(self, device: Device):
        return device.id in self.entries()

    def _save(self, entries):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False)
        try:
            with tmp:
                tmp.write(
                    json.dumps({"version": 1, "devices": entries}).encode("utf-8")
                )
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp.name, self.path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)

    def remember(self, device: Device):
        items = self.entries()
        items[device.id] = datetime.now().isoformat(timespec="seconds")
        self._save(items)

    def forget(self, device_id: str):
        items = self.entries()
        items.pop(device_id, None)
        self._save(items)
