"""Power requests are explicit, scoped to the calling thread, and simulated in tests."""

from types import SimpleNamespace

import pytest

from ra2_use import display, run


def test_default_does_not_touch_power_state(monkeypatch):
    monkeypatch.setattr(display, "_set_state", lambda *_: pytest.fail("Unexpected power change"))
    with display.keep_on(False):
        pass


def test_preserve_the_previous_thread_request_on_interrupt(monkeypatch):
    calls = []
    monkeypatch.setattr(display, "_set_state", lambda flags: calls.append(flags) or 0x80000001)
    with pytest.raises(KeyboardInterrupt), display.keep_on(True):
        raise KeyboardInterrupt
    assert calls == [0x80000002, 0x80000001]


def test_reject_failed_display_request(monkeypatch):
    monkeypatch.setattr(display, "_set_state", lambda *_: 0)
    with pytest.raises(RuntimeError, match="display"), display.keep_on(True):
        pytest.fail("Failed request must not start the game")


def test_doctor_reports_power_state_without_waking(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(display, "_set_state", lambda *_: pytest.fail("Unexpected power change"))
    monkeypatch.setattr(display, "status", lambda: "off")
    monkeypatch.setattr(run.preflight, "Inspection", lambda *a: SimpleNamespace(report={"errors": []}))
    assert run.doctor_main(["--game", str(tmp_path)]) == 0
    assert '"display": "off"' in capsys.readouterr().out


@pytest.mark.parametrize("interrupt", [False, True])
def test_power_query_cleans_up_even_when_registration_is_interrupted(monkeypatch, interrupt):
    handles = []

    def register(guid, flags, subscription, handle):
        handle.value = 113
        if interrupt:
            raise KeyboardInterrupt
        data = display._Setting(length=4, value=1)
        data.guid[:] = guid
        subscription.callback(subscription.context, 0x8013, data)
        return 0

    def unregister(handle):
        handles.append(handle.value)
        return 1  # OS may still call the registered callback.

    fake = SimpleNamespace(PowerSettingRegisterNotification=register, PowerSettingUnregisterNotification=unregister)
    monkeypatch.setattr(display.ctypes, "WinDLL", lambda name: fake)
    if interrupt:
        with pytest.raises(KeyboardInterrupt):
            display.status()
    else:
        assert display.status() == "unknown"
    assert handles == [113]
    assert not display._pending


@pytest.mark.parametrize("options, requested", [([], False), (["--keep-display-on"], True)])
def test_run_passes_the_opt_in_to_the_scoped_launcher(monkeypatch, tmp_path, options, requested):
    def fake_plan(plan, **kwargs):
        assert kwargs["keep_display_on"] is requested
        return tmp_path, {"passed": True}

    monkeypatch.setattr(run, "run_plan", fake_plan)
    assert run.main(["--game", str(tmp_path), "--out", str(tmp_path), "--plan", "test.json", *options]) == 0
