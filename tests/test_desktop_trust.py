"""Only a locally remembered signing key on a previously paired LAN session may resume."""

import base64
import hashlib
from unittest.mock import Mock

import pytest
from conftest import isolated_async
from PySide6.QtWidgets import QPushButton, QWidget
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from phonemic.server.desktop_trust import TrustBook, verify_device, Device
from phonemic.gui import share_prompt
from test_desktop_link import setup_link, until

BINDING = b"P" * 32 + b"N" * 16
CHALLENGE = b"A" * 32


def proof(key, nonce=CHALLENGE, binding=BINDING):
    der = key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    signed = b"PhoneMic-AI/desktop/v1\0" + binding + nonce
    signature = key.sign(signed, ec.ECDSA(hashes.SHA256()))
    return dict(
        public=base64.b64encode(der).decode(),
        signature=base64.b64encode(signature).decode(),
    )


def test_device_proof_bound_to_pairing_and_request():
    key = ec.generate_private_key(ec.SECP256R1())
    msg = proof(key)
    device = verify_device(msg, CHALLENGE, BINDING)
    assert isinstance(device, Device)
    assert device.id == hashlib.sha256(base64.b64decode(msg["public"])).hexdigest()
    assert verify_device(msg, b"W" * 32, BINDING) is None
    assert verify_device(msg, CHALLENGE, b"p" * 48) is None
    assert (
        verify_device(
            proof(ec.generate_private_key(ec.SECP384R1())), CHALLENGE, BINDING
        )
        is None
    )
    for bad in ("", "!!", "a" * 8192, None, [], {}, 3):
        assert verify_device(msg | {"signature": bad}, CHALLENGE, BINDING) is None
        assert verify_device(msg | {"public": bad}, CHALLENGE, BINDING) is None


@isolated_async
async def test_no_approval_before_fresh_proof_and_invalid_cannot_remember():
    t = setup_link()
    t.link.binding = BINDING
    await t.link.handle(dict(action="start", device=True))
    assert not t.events and not t.source.calls
    nonce = t.frames[-1]["challenge"]
    assert len(nonce) == 32 and t.link.pending
    await t.link.handle(
        dict(action="identity", **proof(ec.generate_private_key(ec.SECP256R1()), nonce))
    )
    event, request = t.events[-1]
    assert event == "desktop_request" and isinstance(request["device"], Device)
    assert not t.source.calls
    await t.link.handle(
        dict(action="identity", **proof(ec.generate_private_key(ec.SECP256R1()), nonce))
    )
    assert len(t.events) == 1
    request["decide"](True, True)
    await until(lambda: bool(t.source.calls))
    assert any(f.get("remembered") is True for f in t.frames)
    t.link.close()


@isolated_async
async def test_lan_required_even_with_valid_signature():
    t = setup_link()
    t.link.binding = BINDING
    await t.link.handle(dict(action="start", device=True))
    signature = proof(
        ec.generate_private_key(ec.SECP256R1()), t.frames[-1]["challenge"]
    )
    t.allowed = False
    await t.link.handle(dict(action="identity", **signature))
    assert t.frames[-1]["state"] == "unavailable"
    assert not t.source.calls and not any(e[0] == "desktop_request" for e in t.events)
    t.link.close()


@pytest.fixture
def ui(qtbot, tmp_path, monkeypatch):
    owner = QWidget()
    qtbot.addWidget(owner)
    monkeypatch.setattr(share_prompt, "_desktop_ready", lambda: True)
    monkeypatch.setattr(share_prompt, "_foreground", lambda: None)
    path = tmp_path / "trust.json"
    prompt = share_prompt.SharePrompt(owner, trust=TrustBook(path))
    yield prompt, path
    prompt.reset()


def test_one_time_and_unverified_requests_never_save(ui):
    p, path = ui
    for device in [None, Device("a" * 64)]:
        decide = Mock()
        p.request("192.168.1.7", decide, Mock(), device=device)
        assert p.pending
        if device is None:
            assert not p.dialog.findChild(QPushButton, "rememberShare")
        p.dialog.findChild(QPushButton, "allowShare").click()
        decide.assert_called_once_with(True)
        assert not path.exists()
        p.reset()


def test_trust_persists_across_sessions_ip_change_and_revocation(ui, monkeypatch):
    p, path = ui
    device = Device("a" * 64)
    decision, stop = Mock(), Mock()
    p.request("192.168.1.7", decision, stop, device=device)
    p.dialog.findChild(QPushButton, "rememberShare").click()
    decision.assert_called_once_with(True, True)
    assert p.active and not p.pending
    assert TrustBook(path).contains(device)
    assert "192.168" not in path.read_text()
    p.reset()
    for other in (None, Device("b" * 64)):
        p.request("192.168.1.7", Mock(), Mock(), device=other)
        assert p.pending
        p.reset()
    p.request("192.168.1.28", decision, stop, device=device)
    assert p.active and not p.pending and p.indicator.isVisible()
    assert decision.call_count == 2
    p.forget(device.id)
    assert not p.active
    stop.assert_called_once()
    assert not TrustBook(path).contains(device)
    p.request("192.168.1.28", Mock(), Mock(), device=device)
    assert p.pending
    p.reset()
    p.trust.remember(device)
    monkeypatch.setattr(share_prompt, "_desktop_ready", lambda: False)
    deny = Mock()
    p.request("192.168.1.28", deny, stop, device=device)
    deny.assert_called_once_with(False)


def test_corrupt_store_never_allows_unknown_device(tmp_path):
    path = tmp_path / "trust.json"
    for text in ("", "[]", '{"items":["bogus"]}', "null", "broken"):
        path.write_text(text)
        assert not TrustBook(path).contains(Device("a" * 64))
