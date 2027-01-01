"""Mobile composer behavior, with the encrypted transport replaced by a spy."""
from pathlib import Path

import pytest

pytest.importorskip("playwright")


@pytest.fixture
def phone(page):
    fragment = Path(__file__).parents[1] / "phonemic/resources/composer.html"
    page.set_viewport_size({"width": 360, "height": 690})
    page.set_content("<!doctype html><body>" + fragment.read_text(encoding="utf-8"))
    page.evaluate("""() => {
        window.outgoing = [];
        window.view = mountComposer({
            post(action, data) {
                outgoing.push({ action, ...data });
                return true;
            },
            legacy() {},
            composer() { view.show(); }
        });
        window.target = token => view.status({
            connected: true, app: 'Code.exe', blocked: '', token
        });
        target('a');
    }""")
    return page


def test_focus_change_follows_window_without_implied_paste(phone):
    draft = phone.locator("#pm-text")
    draft.fill("草稿")
    phone.wait_for_function("outgoing.some(f => f.action === 'preview')")
    phone.evaluate("target('b')")
    draft.fill("继续写")
    phone.evaluate("target('a')")
    assert phone.locator("#pm-fill").is_enabled()
    assert not phone.locator("#pm-bind").count()
    phone.locator("#pm-fill").click()
    assert phone.evaluate("outgoing.at(-1).submit === false && outgoing.at(-1).target === 'a'")
    assert not phone.evaluate("outgoing.some(f => f.target === 'b' && f.action === 'deliver')")
    phone.evaluate("view.result({id: 'stale', ok: true})")
    assert draft.input_value() == "继续写"
    phone.evaluate("view.result({id: outgoing.at(-1).id, ok: false, message: '未填入'})")
    assert draft.input_value() == "继续写"


def test_sharing_attaches_bytes_and_confirmation_checks_target(phone):
    assert phone.evaluate("""async () => {
        const canvas = document.createElement('canvas');
        const blob = await new Promise(done => canvas.toBlob(done));
        const f = new File([blob], 'photo.png', {type: 'image/png'});
        return phoneMicShare('保留此图', [f]);
    }""")
    phone.locator("#pm-send").click()
    phone.evaluate("target('b')")
    assert not phone.evaluate("outgoing.some(f => f.submit)")
    assert not phone.locator("#pm-dialog").is_visible()
    phone.locator("#pm-send").click()
    phone.locator("#pm-confirm").click()
    assert phone.evaluate("""() => {
        const f = outgoing.at(-1);
        return f.action === 'deliver' && f.text === '保留此图' && f.submit && f.target === 'b'
            && f.images[0] instanceof Uint8Array && f.images[0].length > 0;
    }""")
    phone.evaluate("view.result({id: outgoing.at(-1).id, ok: true})")
    assert phone.locator("#pm-text").input_value() == ""
    assert phone.locator("#pm-fill").is_disabled()


def test_preview_failure_stops_updates_and_clear_can_be_undone(phone):
    phone.locator("#pm-live").click()
    phone.locator("#pm-text").fill("第一段")
    phone.wait_for_function("outgoing.some(f => f.action === 'preview' && f.live)")
    phone.evaluate("view.result({id:'preview',ok:false,message:'焦点变更'})")
    phone.locator("#pm-text").fill("第二段")
    phone.locator("#pm-clear").click()
    phone.locator("#pm-undo").click()
    assert phone.locator("#pm-text").input_value() == "第二段"
    assert phone.evaluate("outgoing.filter(f => f.action === 'preview' && f.live).length") == 1


def test_android_share_while_live_stays_local_until_user_action(phone):
    phone.locator("#pm-live").click()
    assert phone.evaluate("phoneMicShare('待核对的内容', [])")
    assert phone.locator("#pm-text").input_value() == "待核对的内容"
    assert phone.locator("#pm-preview").get_attribute("aria-pressed") == "true"
    phone.evaluate("target('b')")
    assert phone.locator("#pm-fill").is_enabled()
    assert not phone.evaluate("outgoing.some(f => f.text || f.submit)")
    phone.evaluate("view.status({connected:false})")
    assert not phone.evaluate("phoneMicShare('晚到的分享', [])")
    assert phone.locator("#pm-text").input_value() == "待核对的内容"


def test_inflight_snip_overlay_never_retargets_the_draft(phone):
    phone.locator("#pm-text").fill("请看这张图")
    phone.locator("#pm-snip").click()
    phone.evaluate("target('snipping-overlay')")
    assert phone.locator("#pm-send").is_disabled()
    phone.evaluate("target('a')")
    phone.evaluate("view.result({id: outgoing.at(-1).id, ok: true})")
    assert phone.locator("#pm-fill").is_enabled()
    assert phone.locator("#pm-text").input_value() == "请看这张图"
    assert not phone.evaluate("outgoing.some(f => f.target !== 'a')")


def test_saved_prompt_edits_the_draft_without_submitting(phone):
    phone.locator("#pm-edit").click()
    phone.locator("#pm-form textarea").first.fill("请汇总变更并运行测试")
    phone.locator("#pm-confirm").click()
    phone.locator("#pm-list button").first.click()
    assert phone.locator("#pm-text").input_value() == "请汇总变更并运行测试"
    phone.locator("#pm-send").click()
    phone.locator("#pm-back").click()
    assert not phone.evaluate("outgoing.some(f => f.action === 'deliver')")


def test_undo_after_clear_does_not_replay_text_into_another_window(phone):
    phone.locator("#pm-live").click()
    phone.locator("#pm-text").fill("私人内容")
    phone.locator("#pm-clear").click()
    phone.evaluate("target('other')")
    phone.locator("#pm-undo").click()
    assert phone.locator("#pm-text").input_value() == "私人内容"
    assert phone.locator("#pm-fill").is_enabled()
    assert phone.locator("#pm-preview").get_attribute("aria-pressed") == "true"
    assert not phone.evaluate("outgoing.some(f => f.target === 'other' && f.live)")


def test_import_preserves_existing_draft_when_attachments_fail(phone):
    phone.locator("#pm-text").fill("既有草稿")
    assert not phone.evaluate("""() => phoneMicShareAsync("追加", [
        new File(["bad"],"bad.png",{type:"image/png"})])""")
    assert not phone.evaluate("""() => phoneMicShareAsync('x'.repeat(12000),[])""")
    assert phone.locator("#pm-text").input_value() == "既有草稿"
    assert not phone.locator("#pm-photos img").count()


def test_prior_undo_after_binding_a_photo_keeps_private_text_local(phone):
    phone.locator("#pm-live").click()
    phone.locator("#pm-text").fill("仅给第一个窗口")
    phone.locator("#pm-clear").click()
    phone.evaluate("target('b')")
    assert phone.evaluate("""async () => {
        const blob = await new Promise(r => document.createElement('canvas').toBlob(r));
        return phoneMicShareAsync('',[new File([blob],"photo.png",{type:"image/png"})]);
    }""")
    phone.locator("#pm-undo").click()
    assert phone.locator("#pm-fill").is_enabled()
    assert phone.locator("#pm-preview").get_attribute("aria-pressed") == "true"
    assert not phone.evaluate("outgoing.some(f => f.target === 'b' && f.live)")


def test_cancel_snip_immediately_unlocks_and_late_result_is_harmless(phone):
    phone.locator("#pm-text").fill("保留图文")
    phone.locator("#pm-snip").click()
    request = phone.evaluate("outgoing.at(-1)")
    button = phone.locator("#pm-cancel-snip")
    assert button.is_visible()
    button.click()
    assert phone.evaluate("outgoing.at(-1)") == {"action":"cancel_snip", "id":request["id"]}
    assert phone.locator("#pm-text").is_editable()
    assert phone.locator("#pm-fill").is_enabled()
    phone.locator("#pm-snip").click()
    phone.evaluate("id=>view.result({id,ok:true})", request["id"])
    assert button.is_visible()
    assert phone.locator("#pm-text").input_value() == "保留图文"


def test_live_focus_change_and_reconnect_follow_but_never_replay(phone):
    phone.locator("#pm-live").click()
    phone.locator("#pm-text").fill("旧窗口")
    phone.wait_for_function("outgoing.some(f=>f.live)")
    phone.evaluate("view.status({connected:true, token:'', blocked:'禁止', app:'pwsh'})")
    assert phone.locator("#pm-fill").is_disabled()
    phone.evaluate("view.status({connected:true, token:'b', app:'ChatGPT', title:'新会话'})")
    assert "新会话" in phone.locator("#pm-to").inner_text()
    assert phone.locator("#pm-fill").is_enabled()
    phone.evaluate("view.status({connected:false});target('c')")
    assert phone.locator("#pm-fill").is_enabled()
    assert phone.locator("#pm-preview").get_attribute("aria-pressed") == "true"
    assert not phone.evaluate("outgoing.some(f=>f.target !== 'a' && (f.text || f.submit))")


def test_recent_text_recall_stays_local_and_can_clear_history(phone):
    draft = phone.locator("#pm-text")
    draft.fill("第一条\n可以修改")
    phone.locator("#pm-fill").click()
    phone.evaluate("view.result({id:outgoing.at(-1).id,ok:true})")
    assert phone.locator("#pm-reedit").is_visible()
    phone.evaluate("target('new');outgoing.length=0")
    phone.locator("#pm-reedit").click()
    assert draft.input_value() == "第一条\n可以修改"
    assert not phone.evaluate("outgoing.some(f=>f.text||f.submit)")
    draft.fill("新的草稿")
    phone.locator("#pm-history").click()
    phone.locator("#pm-records button").first.click()
    phone.locator("#pm-back").click()
    assert draft.input_value() == "新的草稿"
    phone.locator("#pm-history").click()
    phone.locator("#pm-forget").click()
    phone.locator("#pm-confirm").click()
    assert not phone.locator("#pm-reedit").is_visible()
    assert draft.input_value() == "新的草稿"


def test_failures_do_not_create_history(phone):
    phone.locator("#pm-text").fill("未收到回执")
    phone.locator("#pm-fill").click()
    phone.evaluate("view.result({id:outgoing.at(-1).id,ok:false})")
    assert phone.locator("#pm-text").input_value() == "未收到回执"
    assert phone.locator("#pm-fill").is_enabled()
    assert not phone.locator("#pm-reedit").is_visible()
