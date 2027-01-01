from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from phonemic.gui import ai_input, text_input
from phonemic.gui.composer import DesktopComposer


@pytest.fixture
def desk(monkeypatch):
    target = dict(app="Editor", token="first", blocked="")
    events = []
    monkeypatch.setattr(ai_input, "target_info", lambda: target)
    monkeypatch.setattr(ai_input, "deliver",
                        lambda t, s, imgs, submit, active, done:
                        (events.append(("paste", s, imgs, submit)), done(True, "ok")))
    monkeypatch.setattr(text_input, "send_text", lambda s: events.append(("type", s)))
    monkeypatch.setattr(text_input, "send_backspace", lambda n: events.append(("erase", n)))
    hud = Mock()
    pc = DesktopComposer(hud, SimpleNamespace(correct=lambda s: (s.replace("扣得", "Code"), True)))
    reply = Mock()

    def run(action, text="", live=False, **opts):
        pc.handle((dict(action=action, target="first", text=text, images=[],
                        live=live, submit=False, id="abc") | opts, lambda: True, reply))
    return SimpleNamespace(**locals())


def test_live_ime_corrections_never_duplicated(desk):
    desk.run("preview", "微软", True)
    desk.run("preview", "微信", True)
    desk.run("deliver", "微信", True)
    assert desk.events == [("type","微软"), ("erase",1), ("type","信")]
    assert desk.reply.call_args.args[0]["ok"]


def test_paste_only_and_dictionary(desk):
    desk.run("preview", "确定")
    assert not desk.events
    desk.run("deliver", "扣得", images=[b"img"])
    assert desk.events == [("paste", "Code", [b"img"], False)]


def test_changed_focus_and_cancel_dont_erase_other_window(desk):
    desk.run("preview", "微信", True)
    desk.target["token"] = "second"
    desk.run("deliver", "微信", True, submit=True)
    assert not desk.reply.call_args.args[0]["ok"]
    desk.run("cancel")
    assert desk.events == [("type", "微信")]


def test_live_draft_multiline_never_types_enter(desk):
    desk.run("preview", "x", True)
    desk.run("preview", "x\ny", True)
    desk.run("deliver", "x\ny", True)
    assert desk.events == [("type","x"), ("erase",1), ("paste","x\ny",[],False)]


def test_disconnect_abandons_draft_without_erasing(desk):
    desk.run("preview", "不删除", True)
    desk.pc.reset()
    desk.run("cancel")
    assert desk.events == [("type","不删除")]


def test_preview_does_not_treat_cancel_as_submit(desk):
    desk.run("preview", "确定", True)
    desk.run("cancel")
    assert desk.events == [("type", "确定"), ("erase", 2)]


def test_release_drops_live_anchor_with_no_erase_on_same_window(desk):
    desk.run("preview", "上个会话", True)
    desk.pc.handle((dict(action="release"), lambda: True, desk.reply))
    desk.run("preview", "新内容", True)
    assert desk.events == [("type", "上个会话"), ("type", "新内容")]
    assert not desk.reply.called


def test_release_does_not_interrupt_inflight_capture(desk, capture):
    desk.pc.handle((dict(action="release"), lambda: True, desk.reply))
    assert desk.pc.busy
    desk.run("cancel_snip")
    assert not desk.pc.busy and not desk.events


@pytest.mark.parametrize("trusted,match,success", [(True, True, True), (False, True, False),
                                                  (True, False, False)])
def test_snip_only_pastes_fresh_windows_capture_into_original_window(
        desk, monkeypatch, trusted, match, success):
    from phonemic.gui import composer
    scheduled = []
    state = {"stamp": 10, "time": 0}
    monkeypatch.setattr(composer, "_snip_overlay", lambda: None)
    monkeypatch.setattr(composer, "time", SimpleNamespace(monotonic=lambda: state["time"]))
    monkeypatch.setattr(composer, "_clipboard_stamp", lambda: state["stamp"])
    monkeypatch.setattr(composer, "_owned_by_snipping_tool", lambda: trusted)
    monkeypatch.setattr(composer, "QTimer", SimpleNamespace(
        singleShot=lambda ms, f: scheduled.append(f)))
    monkeypatch.setattr(ai_input, "trigger_snip", lambda target: True)
    monkeypatch.setattr(ai_input, "_shortcut", lambda *k: desk.events.append(k))
    desk.run("snip")
    scheduled.pop(0)()
    assert not desk.events
    state.update(stamp=11, time=2)
    desk.target["token"] = "first" if match else "other"
    for instant in (2, 2.5, 6):
        if scheduled:
            state["time"] = instant
            scheduled.pop(0)()
    assert desk.events == ([(0x11, ord("V"))] if success else [])
    assert desk.reply.call_args.args[0]["ok"] == success


def test_pending_image_cannot_continue_on_replacement_phone(desk, monkeypatch):
    captured = {}
    def delayed(*args):
        captured["active"], captured["done"] = args[-2:]
    monkeypatch.setattr(ai_input, "deliver", delayed)
    desk.run("deliver", "第一台", images=[b"pending"], submit=True)
    assert captured["active"]()
    desk.pc.reset()
    assert not captured["active"]()
    captured["done"](True, "too late")
    assert not desk.reply.called


@pytest.fixture
def capture(desk, monkeypatch):
    from phonemic.gui import composer
    timers = []
    pc = SimpleNamespace(time=0, stamp=1, overlay=None)

    def tick(when):
        pc.time = when
        timers.pop(0)()

    pc.tick, pc.timers = tick, timers
    monkeypatch.setattr(composer, "time", SimpleNamespace(monotonic=lambda: pc.time))
    monkeypatch.setattr(composer, "QTimer", SimpleNamespace(
        singleShot=lambda ms, func: timers.append(func)))
    monkeypatch.setattr(composer, "_clipboard_stamp", lambda: pc.stamp)
    monkeypatch.setattr(composer, "_owned_by_snipping_tool", lambda: True)
    monkeypatch.setattr(composer, "_snip_overlay", lambda: pc.overlay)
    monkeypatch.setattr(ai_input, "trigger_snip", lambda target: True)
    monkeypatch.setattr(ai_input, "_shortcut", lambda *k: desk.events.append(k))
    desk.run("snip")
    return pc


def test_phone_cancel_completes_original_once_and_next_snip_is_independent(desk, capture):
    capture.overlay = (1, 2)
    desk.run("cancel_snip", id="stale")
    assert desk.pc.busy and not desk.events and not desk.reply.called
    desk.pc.handle((dict(action="cancel_snip", id="abc"), lambda: True, desk.reply))
    assert not desk.pc.busy and desk.events == [(0x1B,)]
    assert desk.reply.call_args.args[0]["cancelled"] and desk.reply.call_args.args[0]["id"] == "abc"
    desk.run("snip", id="new")
    desk.run("cancel_snip", id="abc")
    capture.stamp = 2
    capture.tick(1)  # first capture's leftover timer must not touch the new capture
    assert desk.pc.busy and desk.reply.call_count == 1 and len(capture.timers) == 1
    capture.overlay = None
    desk.run("cancel_snip", id="new")
    capture.tick(2)
    assert desk.reply.call_count == 2 and desk.events == [(0x1B,)] and not capture.timers


def test_focus_change_before_escape_only_ends_wait(desk, capture, monkeypatch):
    from phonemic.gui import composer
    monkeypatch.setattr(composer, "_snip_overlay", Mock(side_effect=[(5, 6), None]))
    desk.run("cancel_snip")
    assert not desk.events and not desk.pc.busy
    desk.run("deliver", "继续")
    assert desk.events == [("paste", "继续", [], False)]


@pytest.mark.parametrize("name,expected", [
    ("SnippingTool.exe", (9, 8)), ("ScreenClippingHost.EXE", (9, 8)),
    ("ScreenSketch.exe", (9, 8)), ("NotSnippingTool.exe", None), ("Editor.exe", None),
])
def test_snip_recognition_uses_foreground_process_even_without_child_focus(
        monkeypatch, name, expected):
    from phonemic.gui import composer
    window = SimpleNamespace(name=name, hwnd=9, pid=8, focus=0)
    probe = Mock(return_value=window)
    monkeypatch.setattr(ai_input, "_probe", probe)
    assert composer._snip_overlay() == expected
    probe.assert_called_once_with(allow_unfocused=True)


def test_shortcut_fails_closed_when_foreground_disappears(desk, monkeypatch):
    from phonemic.gui import composer
    monkeypatch.setattr(ai_input, "_probe", Mock(side_effect=OSError("gone")))
    monkeypatch.setattr(ai_input, "_shortcut", lambda *k: desk.events.append(k))
    assert not composer._dismiss_snip()
    assert not desk.events


def test_pc_cancel_ends_wait_soon_after_overlay_exits(desk, capture):
    capture.overlay = (10, 20)
    capture.tick(.2)
    capture.overlay = None
    capture.tick(.45)
    capture.tick(1.15)
    assert not desk.pc.busy and desk.reply.call_args.args[0]["cancelled"]
    assert not capture.timers and not desk.events


def test_capture_appears_just_after_overlay_exits(desk, capture):
    capture.overlay = (10, 20)
    capture.tick(.2)
    capture.overlay = None
    capture.tick(.45)
    capture.stamp = 2
    capture.tick(.63)
    capture.tick(1.25)
    assert not desk.pc.busy and desk.reply.call_args.args[0]["ok"]
    assert desk.events == [(0x11, ord("V"))]


def test_cancel_during_capture_settling_never_pastes(desk, capture):
    capture.stamp = 2
    capture.tick(.3)
    desk.run("cancel_snip")
    capture.tick(1)
    assert not desk.pc.busy and not desk.events and desk.reply.call_count == 1


def test_disconnect_leaves_late_screenshot_and_focus_alone(desk, capture):
    capture.overlay = (1, 2)
    desk.pc.reset()
    capture.stamp = 2
    capture.tick(1)
    desk.run("cancel_snip")
    assert not desk.pc.busy and not desk.events and not desk.reply.called and not capture.timers


def test_timeout_never_pastes_or_closes_unrelated_window(desk, capture):
    capture.stamp = 2
    capture.tick(60)
    desk.run("cancel_snip")
    assert not desk.pc.busy and not desk.events and desk.reply.call_count == 1
    assert not capture.timers


def test_delayed_cancel_cannot_interrupt_paste(desk, monkeypatch):
    done = []
    monkeypatch.setattr(ai_input, "deliver", lambda *args: done.append(args[-1]))
    desk.run("deliver", "第二条", id="new")
    desk.run("cancel_snip", id="old")
    assert desk.pc.busy and not desk.reply.called
    done[0](True, "ok")
    assert not desk.pc.busy and desk.reply.call_count == 1
    assert desk.reply.call_args.args[0]["id"] == "new"
