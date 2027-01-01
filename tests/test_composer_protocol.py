"""Regression tests for transfer atomicity and authenticated-session boundaries."""
import pytest

from phonemic.server.composer import ComposerInbox


def begin(**kw):
    return dict(dict(action="start", id="abc", target="pc", text="说话",
                     sizes=[4, 2], submit=False, live=False), **kw)


def upload(inbox, part=b"1234", i=0, pos=0):
    return inbox.receive(dict(action="part", id="abc", chunk=part, index=i, offset=pos))


def finish(inbox):
    return inbox.receive(dict(action="finish", id="abc"))


def test_no_partial_delivery_and_once_only():
    inbox = ComposerInbox()
    assert inbox.receive(begin()) is None
    assert upload(inbox, b"12") is None
    assert upload(inbox, b"34", pos=2) is None
    assert upload(inbox, b"ab", 1) is None
    assert finish(inbox) == dict(action="deliver", id="abc", target="pc",
                                 text="说话", images=[b"1234", b"ab"], submit=False, live=False)
    with pytest.raises(ValueError):
        inbox.receive(begin())


@pytest.mark.parametrize('kw', [dict(id=""), dict(target=[]), dict(text="a"*12001),
    dict(live=1), dict(submit="false"), dict(sizes=[True]), dict(sizes=[0]),
    dict(sizes=[2**23]), dict(sizes=[6*1024**2]*3), dict(sizes=[1]*5)])
def test_limits(kw):
    with pytest.raises(ValueError):
        ComposerInbox().receive(begin(**kw))


def test_mixed_stale_or_overlong_upload_never_reaches_gui():
    inbox = ComposerInbox()
    inbox.receive(begin())
    with pytest.raises(ValueError):
        upload(inbox, i=1)
    with pytest.raises(ValueError):
        finish(inbox)
    inbox.receive(begin(id="two"))
    with pytest.raises(ValueError):
        upload(inbox)
    with pytest.raises(ValueError):
        finish(ComposerInbox())


def test_text_only_still_requires_commit():
    inbox = ComposerInbox()
    assert inbox.receive(begin(sizes=[])) is None
    assert finish(inbox)["images"] == []
    with pytest.raises(ValueError):
        finish(inbox)


def test_cancel_snip_reaches_desktop_through_busy_gate_and_does_not_unlock_other_requests():
    inbox = ComposerInbox()
    inbox.receive(dict(action="snip", target="pc", id="capture1"))
    inbox.busy = True
    assert inbox.receive(dict(action="cancel_snip", id="capture1")) == {
        "action": "cancel_snip", "id": "capture1"}
    assert inbox.busy  # the desktop's original snip callback, not this frame, releases it
    with pytest.raises(ValueError):
        inbox.receive(dict(action="cancel_snip", id=[]))


def test_late_cancel_snip_does_not_discard_current_image_upload():
    inbox = ComposerInbox()
    inbox.receive(begin(sizes=[4]))
    inbox.receive(dict(action="cancel_snip", id="older"))
    upload(inbox)
    assert finish(inbox)["images"] == [b"1234"]


def test_release_has_no_target_and_does_not_discard_inflight_transfer():
    inbox = ComposerInbox()
    inbox.receive(begin(sizes=[4]))
    assert inbox.receive(dict(action="release")) == {"action": "release"}
    upload(inbox)
    assert finish(inbox)["images"] == [b"1234"]
