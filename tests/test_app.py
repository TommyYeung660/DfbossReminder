"""The process: settings that stick, overrides, one-shot output, and the loop.

The loop is driven by a fake client and a fake presenter, so a fetch, a plan, a
draw, a failure and a stale plan are all exercised without a network or a window.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dfbossreminder import app
from dfbossreminder.domain.geometry import Block
from dfbossreminder.domain.plan import build_plan
from dfbossreminder.domain.settings import Settings, parse_settings
from dfbossreminder.services.window import GameWindow, Rect
from dfbossreminder.ui import view
from dfbossreminder.ui.panel import Row

PROFILE = {"gpscoords": ["1057", "1017"], "override": {"account_name": "tommy660"}}
# The window matters: a spawn longer than an hour is a special boss and is exempt from the
# radius, so these two are ordinary city-cycle spawns (an hour each). ``start_time`` used to be
# a placeholder 1, which the fixture survived only while nothing read the window.
BOSS = {
    "1": {"game_id": "1", "event_id": "9001", "locations": [["1057", "1018"]],
          "special_enemy_type": "Bandits",
          "special_enemy_amount": "2", "boss_num": "1", "event_type": "",
          "start_time": "9999996399", "end_time": "9999999999"},      # one hour
    "2": {"game_id": "2", "event_id": "9002", "locations": [["1200", "1200"]],
          "special_enemy_type": "Titan",
          "special_enemy_amount": "1", "boss_num": "2", "event_type": "",
          "start_time": "9999996399", "end_time": "9999999999"},      # one hour
}


class FakeClient:
    def __init__(self, bossmap=None, profile=None, fail: str = "") -> None:
        self.bossmap_payload = bossmap if bossmap is not None else BOSS
        self.profile_payload = profile if profile is not None else PROFILE
        self.fail = fail
        self.bossmap_calls = 0
        self.profile_calls = 0

    def bossmap(self) -> dict:
        self.bossmap_calls += 1
        if self.fail == "bossmap":
            raise app.ProfilerError("boom")
        return self.bossmap_payload

    def profile(self, user_id: str) -> dict:
        self.profile_calls += 1
        if self.fail == "profile":
            raise app.ProfilerError("no profile")
        return self.profile_payload


class FakePresenter:
    """A presenter with no window behind it, so the loop can be tested anywhere."""

    kind = "console"

    def __init__(self) -> None:
        self.draws: list = []
        self.closed = False
        self.moves = 0

    def draw(self, plan, settings, account, status, stale):  # noqa: ANN001
        self.draws.append({"plan": plan, "account": account, "status": status, "stale": stale})

    def describe(self) -> str:
        return "fake"

    def close(self) -> None:
        self.closed = True


# --------------------------------------------------------------------- settings


def test_settings_are_remembered_in_a_file_the_tool_reads_back(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    app.save_settings(path, parse_settings({"user_id": "14008279", "radius_blocks": 20,
                                            "highlights": "red=1015,999;1020,998"}))
    again = app.load_settings(path)
    assert again.user_id == "14008279"
    assert again.radius_blocks == 20
    assert again.highlights[0].matches(Block(1015, 999))
    assert again.highlights[0].rgb == (0xFF, 0x33, 0x33)


def test_a_missing_settings_file_means_defaults() -> None:
    assert app.load_settings(Path("/nonexistent/settings.json")) == Settings()


def test_a_corrupt_settings_file_does_not_stop_the_tool(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text("{ not json", encoding="utf-8")
    assert app.load_settings(path) == Settings()


def test_a_user_id_on_the_command_line_is_validated_and_saved() -> None:
    args = app.build_parser().parse_args(["--user-id", "14008279"])
    settings, save = app.apply_overrides(Settings(), args)
    assert settings.user_id == "14008279"
    assert save


def test_a_name_instead_of_an_id_is_refused_with_the_expected_shape() -> None:
    args = app.build_parser().parse_args(["--user-id", "tommy660"])
    with pytest.raises(SystemExit) as error:
        app.apply_overrides(Settings(), args)
    assert "14008279" in str(error.value)


def test_the_radius_and_the_style_rules_are_settable_and_remembered() -> None:
    args = app.build_parser().parse_args(
        ["--radius", "25", "--highlight", "red=1015,999;1020,998",
         "--highlight", "#00FF00=1057,1017:2"])
    settings, save = app.apply_overrides(Settings(), args)
    assert settings.radius_blocks == 25
    assert len(settings.highlights) == 2
    assert settings.style_colour(Block(1015, 999)) == (0xFF, 0x33, 0x33)
    assert settings.style_colour(Block(1058, 1017)) == (0x00, 0xFF, 0x00)   # within :2
    assert settings.style_colour(Block(1, 1)) is None
    assert save


def test_a_style_rule_adds_to_the_list_and_no_highlights_clears_it() -> None:
    start = parse_settings({"highlights": "red=1015,999"})
    args = app.build_parser().parse_args(["--highlight-add", "green=1057,1017"])
    settings, _ = app.apply_overrides(start, args)
    assert len(settings.highlights) == 2
    cleared, _ = app.apply_overrides(settings, app.build_parser().parse_args(["--no-highlights"]))
    assert cleared.highlights == ()


def test_a_bad_style_rule_on_the_command_line_names_itself() -> None:
    args = app.build_parser().parse_args(["--highlight", "nonsense"])
    with pytest.raises(SystemExit) as error:
        app.apply_overrides(Settings(), args)
    assert "nonsense" in str(error.value)


def test_a_bad_colour_in_a_style_rule_is_refused_rather_than_drawn_white() -> None:
    args = app.build_parser().parse_args(["--highlight", "chartreuse=1015,999"])
    with pytest.raises(SystemExit) as error:
        app.apply_overrides(Settings(), args)
    assert "chartreuse" in str(error.value)


def test_no_save_keeps_a_one_off_run_out_of_the_file() -> None:
    args = app.build_parser().parse_args(["--radius", "12", "--no-save"])
    settings, save = app.apply_overrides(Settings(), args)
    assert settings.radius_blocks == 12
    assert not save


# --------------------------------------------------------------------- one shot


def test_run_once_prints_the_plan_and_writes_json(tmp_path: Path) -> None:
    out = tmp_path / "plan.json"
    lines: list[str] = []
    code = app.run_once(parse_settings({"user_id": "14008279", "radius_blocks": 5}),
                        FakeClient(), str(out), log=lines.append)
    assert code == 0
    assert any("Bandits" in line for line in lines)
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["player"] == {"x": 1057, "y": 1017}
    assert payload["counts"]["shown"] == 1          # only the bandit is within 5 blocks
    assert payload["rows"][0]["distance"] == 1
    assert payload["rows"][0]["bearing"] == "1下"
    # The export carries both the note's code and its text, so a machine and a person
    # can each read what the run thought it was doing.
    assert payload["notes"][0]["code"] == "within"
    assert payload["notes"][0]["text"] == "5 格內"


def test_run_once_reports_a_fetch_failure_rather_than_raising() -> None:
    lines: list[str] = []
    code = app.run_once(parse_settings({"user_id": "14008279"}), FakeClient(fail="bossmap"),
                        log=lines.append)
    assert code == 1
    assert any("boom" in line for line in lines)


def test_main_with_no_user_id_tells_the_player_what_to_do(capsys) -> None:  # noqa: ANN001
    code = app.main(["--settings", "/nonexistent/dir/settings.json", "--show-config"])
    assert code == 0        # --show-config is allowed without an id


# --------------------------------------------------------------------- the loop


def watch(settings=None, client=None, presenter=None, path=None) -> tuple[app.Watch, FakePresenter]:  # noqa: ANN001
    presenter = presenter or FakePresenter()
    settings = settings or parse_settings({"user_id": "14008279", "radius_blocks": 5,
                                           "poll_seconds": 20})
    watch = app.Watch(settings, client or FakeClient(), presenter,
                      path or Path("/nonexistent/settings.json"), log=lambda *_a: None)
    return watch, presenter


def test_the_first_tick_fetches_and_draws_the_nearby_boss() -> None:
    watch_obj, presenter = watch()
    watch_obj.tick(1000.0)
    assert watch_obj.events
    assert len(presenter.draws) == 1
    plan = presenter.draws[0]["plan"]
    assert [row.name for row in plan.rows] == ["Bandits"]
    assert presenter.draws[0]["stale"] is False
    assert "已更新" in presenter.draws[0]["status"]


def test_a_fetch_failure_keeps_the_last_plan_and_marks_it_stale() -> None:
    client = FakeClient()
    watch_obj, presenter = watch(client=client)
    watch_obj.tick(1000.0)                    # good fetch
    client.fail = "bossmap"
    watch_obj.tick(1000.0 + watch_obj.settings.stale_seconds + 1)
    # The old plan is still drawn, and it says it is old rather than pretending.
    assert presenter.draws[-1]["stale"] is True
    assert "過期" in presenter.draws[-1]["status"]
    assert presenter.draws[-1]["plan"].rows


def test_a_failure_before_any_success_says_so_and_draws_nothing() -> None:
    watch_obj, presenter = watch(client=FakeClient(fail="bossmap"))
    watch_obj.tick(1000.0)
    assert presenter.draws[-1]["stale"] is True
    assert "尚未取得資料" in presenter.draws[-1]["status"]
    assert presenter.draws[-1]["plan"].rows == ()


def test_the_fetch_is_gated_by_the_poll_interval() -> None:
    client = FakeClient()
    watch_obj, _ = watch(client=client)
    watch_obj.tick(1000.0)
    watch_obj.tick(1001.0)                    # too soon: no second fetch
    assert client.bossmap_calls == 1
    watch_obj.tick(1000.0 + watch_obj.settings.poll_seconds + 0.1)
    assert client.bossmap_calls == 2


def test_a_position_that_is_unknown_is_never_pretended() -> None:
    watch_obj, presenter = watch(client=FakeClient(profile={"username": "x"}))
    watch_obj.tick(1000.0)
    plan = presenter.draws[-1]["plan"]
    assert plan.player is None
    assert plan.rows[0].distance is None
    assert [note.code for note in plan.notes] == ["no_player"]


def test_the_loop_closes_the_presenter_when_it_stops() -> None:
    watch_obj, presenter = watch()
    watch_obj.run(0.0)
    assert presenter.closed


# --------------------------------------------------------------------- the entry


def test_the_overlay_falls_back_to_the_console_off_windows() -> None:
    # The tool must be runnable on a development machine, and the fallback must be
    # announced rather than silently changing what the player sees.
    notes: list[str] = []
    presenter = app.make_presenter(parse_settings({"presentation": "overlay"}), log=notes.append)
    assert presenter.kind == "console"
    assert any("falling back" in note for note in notes)


def test_the_console_presentation_is_always_available() -> None:
    assert app.make_presenter(parse_settings({"presentation": "console"})).kind == "console"


def test_the_cli_prints_the_effective_settings() -> None:
    code = app.main(["--settings", "/nonexistent/settings.json", "--show-config",
                     "--radius", "15", "--no-save"])
    assert code == 0


def test_a_missing_standard_stream_does_not_crash_the_entry_point(monkeypatch) -> None:  # noqa: ANN001
    # A --noconsole build has no stdout; printing to None would raise on the first
    # message, before the overlay ever appeared.
    monkeypatch.setattr(app.sys, "stdout", None)
    monkeypatch.setattr(app.sys, "stderr", None)
    assert app.main(["--settings", "/nonexistent/settings.json", "--show-config"]) == 0


# ------------------------------------------------------- requirement: no game, no overlay


def test_the_overlay_is_refused_when_the_game_is_not_running(monkeypatch) -> None:  # noqa: ANN001
    # The overlay is a readout of the running client: no client, no rectangle to
    # anchor to and no player to measure from. It must not be opened somewhere
    # arbitrary, and it must not silently become a console either.
    monkeypatch.setattr(app, "find_game_window", lambda *a, **k: None)
    with pytest.raises(app.GameNotRunning) as error:
        app.game_window_or_refuse(log=lambda *_: None)
    assert "not running" in str(error.value)


def test_make_presenter_lets_the_refusal_out_rather_than_falling_back(monkeypatch) -> None:  # noqa: ANN001
    # make_presenter degrades to the console for a missing OS feature, but a missing
    # game is a different answer, so the refusal must not be swallowed.
    monkeypatch.setattr(app.sys, "platform", "win32")
    monkeypatch.setattr(app, "find_game_window", lambda *a, **k: None)
    with pytest.raises(app.GameNotRunning):
        app.make_presenter(parse_settings({"presentation": "overlay"}), log=lambda *_: None)
    with pytest.raises(app.GameNotRunning):
        app.make_presenter(parse_settings({"presentation": "panel"}), log=lambda *_: None)


def test_the_console_presentation_still_runs_without_the_game() -> None:
    # Checking the tool before starting the game is the whole point of the console
    # mode, so it is never gated on the client.
    assert app.make_presenter(parse_settings({"presentation": "console"})).kind == "console"


def test_main_reports_the_refusal_and_exits_non_zero(monkeypatch, capsys) -> None:  # noqa: ANN001
    monkeypatch.setattr(app.sys, "platform", "win32")
    monkeypatch.setattr(app, "find_game_window", lambda *a, **k: None)
    code = app.main(["--settings", "/nonexistent/settings.json", "--user-id", "14008279",
                     "--presentation", "overlay", "--no-save"])
    assert code == 3
    assert "not running" in capsys.readouterr().err


def test_the_config_window_is_a_documented_option() -> None:
    args = app.build_parser().parse_args(["--config"])
    assert args.config is True


# --------------------------------------------------------------------- the settings window


def test_the_settings_window_round_trips_every_field() -> None:
    # The window is only useful if "load, show, save" is the same settings. This drives
    # the pure half of it, so the rule is checked without a display.
    from dfbossreminder.ui.config_gui import describe_round_trip

    original = parse_settings({
        "user_id": "14008279", "radius_blocks": 15, "whitelist_mode": True,
        "whitelist": "1055,986:2=Bunker;1057,1017", "font_size": 14,
        "colours": {"list": "#00FF00", "big": "#FFFF00"}, "opacity": 0.7,
        "anchor": "below-minimap", "minimap_gap": 6, "big_bosses": ["Devil Hound"],
        "width": 340, "height": 200, "max_rows": 14,
    })
    report = describe_round_trip(original)
    assert report["stable"], report["notes"]
    assert report["notes"] == []


def test_the_settings_window_reports_a_value_it_had_to_change() -> None:
    # A radius of 9999 is stored as 200; the window must say so rather than let the
    # player believe the file holds what they typed.
    from dfbossreminder.ui.config_gui import normalized, payload_from_form

    payload = payload_from_form({"radius_blocks": "9999", "font_size": "not a number"})
    settings, notes = normalized(payload)
    assert settings.radius_blocks == 200
    assert any(note.startswith("radius_blocks") for note in notes)


def test_a_half_filled_style_row_is_dropped_rather_than_saved() -> None:
    # A row with no coordinates, or no colour, would be a rule that matches nothing or
    # draws in a colour nobody chose; both are dropped instead of stored.
    from dfbossreminder.ui.config_gui import payload_from_form

    payload = payload_from_form({"highlights": [
        {"colour": "red", "cells": "1015,999"},
        {"colour": "", "cells": "1020,998"},
        {"colour": "green", "cells": "  "},
    ]})
    # The colour is normalised and the cells are parsed on the way out, so the payload is
    # the same shape the file stores - which is what stops "you typed text, we store
    # data" being reported to the player as a change the tool made.
    assert payload["highlights"] == [
        {"colour": "#FF3333", "cells": [{"x": 1015, "y": 999, "radius": 0, "label": ""}]}]


def test_a_style_rule_that_cannot_be_read_keeps_its_text_so_the_difference_shows() -> None:
    from dfbossreminder.ui.config_gui import normalized, payload_from_form

    payload = payload_from_form({"highlights": [{"colour": "red", "cells": "not a cell"},
                                                {"colour": "green", "cells": "3,4"}]})
    settings, notes = normalized(payload)
    # The whole list is dropped by the parser rather than half-applied, and the note says
    # so - the window refuses the save before this can matter, but nothing is silent.
    assert settings.highlights == ()
    assert any(note.startswith("highlights") for note in notes)


# ------------------------------------------------- the settings window's language


def test_every_settings_window_label_is_chinese() -> None:
    # The window was in English while the readout and the console were Chinese. The
    # identifiers the settings file and the flags use stay English on purpose, so this
    # checks the labels around them rather than forbidding ASCII outright.
    import re
    from pathlib import Path

    from dfbossreminder.ui import config_gui

    source = Path(config_gui.__file__).read_text(encoding="utf-8")
    body = source[source.index("def run_config("):]
    where = {"section()": r'section\("([^"]*)"',
             "entry()": r'entry\([\w.]+,\s*"([^"]*)"',
             "check()": r'check\([\w.]+,\s*"([^"]*)"',
             "choice()": r'choice\([\w.]+,\s*"([^"]*)"',
             "a widget label": r'\btext="([^"]*)"'}
    checked = 0
    for name, pattern in where.items():
        for label in re.findall(pattern, body):
            assert re.search(r"[\u4e00-\u9fff]", label), \
                f"{name} label is not Chinese: {label!r}"
            checked += 1
    assert checked >= 25, f"only {checked} labels found: the patterns must have gone stale"
    # The dialogs and the window title too - a Chinese window with an English error box
    # is the same half-finished job. Only the *label* slots are checked, so identifiers
    # and function names are none of this test's business. The dialog titles stay the
    # product name, which is not translated in the console either.
    for name, pattern in {"a dialog message": r'messagebox\.\w+\("[^"]*",\s*\n?\s*f?"([^"]*)"',
                          "the window title": r'root\.title\("([^"]*)"',
                          "the status line": r'status\.configure\(text=f?"([^"]*)"'}.items():
        found = re.findall(pattern, body)
        assert found, f"no strings matched for {name}"
        for label in found:
            assert re.search(r"[\u4e00-\u9fff]", label), \
                f"{name} is not Chinese: {label!r}"


def test_every_colour_in_the_window_has_a_chinese_name() -> None:
    from dfbossreminder.domain.settings import COLOUR_KEYS
    from dfbossreminder.ui.config_gui import COLOUR_LABELS

    assert set(COLOUR_LABELS) == set(COLOUR_KEYS), (
        "a colour with no label would show its raw key in the window")
    assert all(label.strip() for label in COLOUR_LABELS.values())


# ------------------------------------------------- the readout sizes itself


class StubOverlay:
    """Just enough overlay for the sizing rule, which is where a clip would hide."""

    def __init__(self, rows_fitting: int, line_height: int = 15, title_height: int = 18) -> None:
        self.rows_fitting = rows_fitting
        self.line_height = line_height
        self.title_height = title_height
        self.height = title_height + rows_fitting * line_height + 5
        self.top = 100
        self.left = 200

    def height_for(self, rows: int) -> int:
        return self.title_height + rows * self.line_height + 5

    def resize(self, left: int, top: int, width: int, height: int) -> None:
        self.left, self.top, self.height = left, top, height

    def set_content(self, title: str, rows: tuple) -> None:  # noqa: ANN001
        self.title, self.rows = title, rows


def presenter_with(fitting: int) -> app.OverlayPresenter:
    """A presenter whose overlay is a stub, so no Windows call is made."""
    presenter = app.OverlayPresenter.__new__(app.OverlayPresenter)
    presenter.settings = parse_settings({})
    presenter.use_client_area = True
    # A client rectangle to measure against, so the sizing rule is exercised without a
    # game: the presenter's own arithmetic is what is under test.
    presenter.window = type("W", (), {"client": Rect(0, 0, 1280, 720),
                                      "exclusive_fullscreen": False})()
    presenter.notes = []
    presenter.font_cache = None
    presenter.overlay = StubOverlay(fitting)
    # Set here because __new__ skipped __init__: the live position adjustment has to exist
    # before the window can be placed, and the box column is what the drawing path writes
    # to. Both are None because this machine has no Windows to make windows with - the real
    # column is covered by tools/pc/probe-checkboxes.py. (A reminder of why the tests that
    # *can* use the real constructor do: see the controller tests.)
    presenter.adjustment = (0, 0)
    presenter.boxes = None
    presenter.on_check = None
    return presenter


def test_the_window_grows_to_fit_its_rows() -> None:
    # A fixed height dropped the tail of the list, and the tail is the notes.
    presenter = presenter_with(20)
    rows = tuple(Row(f"row {index}") for index in range(12))
    kept = presenter._fit(rows, parse_settings({}))
    assert kept == rows
    assert presenter.overlay.height >= presenter.overlay.height_for(12) - 1


def test_rows_over_the_maximum_height_are_reported_not_dropped_silently() -> None:
    presenter = presenter_with(6)
    rows = tuple(Row(f"row {index}") for index in range(20))
    kept = presenter._fit(rows, parse_settings({"height": presenter.overlay.height}))
    assert len(kept) == 6
    assert kept[-1].text == "（還有 15 行未顯示）"       # 20 - 6 + 1
    assert kept[-1].colour == parse_settings({}).colour("note")


# ------------------------------------------------- start and stop, from the window


class StubController(app.OverlayController):
    """The controller with its presenter and thread taken out.

    Only ``make_presenter`` and the thread are stubbed, so the methods the settings
    window calls are the real ones - which is the point: the window's 開始 must go
    through the same "no game, no overlay" check the command line does.
    """

    def __init__(self, refusal: str = "") -> None:  # noqa: ANN001
        super().__init__(Path("/nonexistent/settings.json"), log=lambda *_a: None)
        self.refusal = refusal
        self.started_with: list = []

    def start(self, settings):  # noqa: ANN001, ANN201
        if self.refusal:
            self.message = self.refusal
            return False, self.refusal
        self.started_with.append(settings)
        self.message = "運行中"
        return True, self.message


def test_the_controller_refuses_to_start_without_the_game_and_says_why(monkeypatch) -> None:
    monkeypatch.setattr(app, "make_presenter", lambda *a, **k: (_ for _ in ()).throw(
        app.GameNotRunning("the Dead Frontier client is not running, so the overlay was "
                           "not opened.")))
    controller = app.OverlayController(Path("/nonexistent/settings.json"), log=lambda *_a: None)
    ok, message = controller.start(parse_settings({"user_id": "14008279"}))
    assert not ok
    assert "not running" in message
    assert not controller.running()


def test_a_nudge_is_a_live_adjustment_and_is_never_saved() -> None:
    # The configured position - what 顯示位置 says - has to stay put, or 重新校正位置 has
    # nothing to return to. Saving the arrows into the offsets is what made it a no-op.
    controller = StubController()
    settings = parse_settings({"anchor": "top-left", "offset_x": 10, "offset_y": 10})
    message = controller.nudge(settings, "right", 5)
    assert "5, 0" in message
    assert controller.adjustment == (5, 0)
    assert (settings.offset_x, settings.offset_y) == (10, 10), "the settings are untouched"
    # And realign puts the adjustment back to zero - the configured position wins.
    controller.nudge(settings, "down", 5)
    assert controller.adjustment == (5, 5)
    ok, _message = controller.realign(settings)
    assert not ok or controller.adjustment == (0, 0)


def test_a_nudge_asks_the_loops_own_thread_to_move_the_window() -> None:
    # The window belongs to the loop's thread: SetWindowPos from the settings window's
    # thread blocks forever, because the owner never pumps a message loop. So the request
    # is queued and the loop performs it - here it is drained by hand, because the test is
    # standing in for that loop.
    import threading

    controller = StubController()
    controller.REQUEST_TIMEOUT = 0.1
    watch_obj, presenter = watch()
    # A loop that is running: some *other* thread owns the window, which is what makes the
    # request go through the queue instead of being done here.
    watch_obj.loop_thread = threading.Thread(target=lambda: None, name="pretend-loop")
    presenter.adjustment = (0, 0)
    controller.watch = watch_obj
    settings = parse_settings({"anchor": "top-left", "offset_x": 0, "offset_y": 0,
                               "radius_blocks": 7})
    message = controller.nudge(settings, "down", 5)
    assert watch_obj.settings.radius_blocks == 5, "queued: the loop has not looked yet"
    assert "未即時移動" in message, "and the window says so rather than pretending"
    watch_obj._drain_requests()
    assert watch_obj.settings.radius_blocks == 7, "the loop's thread adopted the settings"
    # This rig's presenter is the console stub, which has nothing to move - the real one is
    # covered by test_realign_puts_the_readout_back_at_the_configured_position.
    assert presenter.draws == []


def test_a_request_from_the_same_thread_is_done_at_once() -> None:
    # A single-threaded caller (a test, or the console loop) has nothing to hand over, so
    # it must not deadlock waiting for a thread that is itself.
    watch_obj, _presenter = watch()
    fresh = parse_settings({"radius_blocks": 42, "offset_y": 25})
    watch_obj.request_settings(fresh)
    assert watch_obj.settings.radius_blocks == 42
    assert watch_obj.settings.offset_y == 25


def test_a_request_that_nobody_answers_says_so_instead_of_hanging() -> None:
    # Nothing drains the queue here, which is what a fetch in flight looks like.
    controller = StubController()
    controller.REQUEST_TIMEOUT = 0.1
    watch_obj, presenter = watch()
    presenter.adjustment = (3, 3)
    controller.watch = watch_obj
    settings = parse_settings({"anchor": "top-left", "offset_x": 0, "offset_y": 0})
    watch_obj.request_settings = lambda *a, **k: ""                  # never answered
    assert "未即時移動" in controller.nudge(settings, "down", 5)
    ok, message = controller.realign(settings)
    assert not ok and "沒有回應" in message
    assert presenter.adjustment == (3, 3), "and the adjustment is left as it was"
    assert presenter.draws == []


def test_the_loop_stops_when_it_is_asked_to_and_closes_its_presenter() -> None:
    # 停止 has to work while the loop is between fetches, and the window it created has
    # to go with it: a stopped readout that left its window behind is worse than one that
    # never started.
    import threading

    watch_obj, presenter = watch()
    stop = threading.Event()
    thread = threading.Thread(target=watch_obj.run, kwargs={"stop": stop}, daemon=True)
    thread.start()
    stop.set()
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert presenter.closed


class ThreadRecordingPresenter:
    """An overlay that remembers which thread made it, drew it and closed it.

    That is the whole point of the test below. The window must be created and destroyed on
    the same thread, because Windows only lets the creating thread destroy a window: an
    overlay created on the settings window's thread could not be taken down from the
    worker, so 停止 appeared to do nothing, the window stayed, and pressing 開始 again put
    a second overlay on top of it - which is what the player reported, crash included.
    """

    kind = "overlay"

    def __init__(self) -> None:
        import threading

        self.created_on = threading.current_thread().name
        self.closed_on = None
        self.realigned: list = []

    def draw(self, plan, settings, account, status, stale):  # noqa: ANN001
        return None

    def describe(self) -> str:
        return "stub overlay"

    def dump(self, path: str, boxes_path: str = "") -> None:
        # Both surfaces, because the readout is two windows now: the text and the tick-box
        # column. A stub with the old one-argument signature would hide a break in the
        # evidence path - which is the kind of stub that lied about the controller's API
        # once already.
        return None

    adjustment: tuple[int, int] = (0, 0)
    adopted: GameWindow | None = None

    def reposition(self, settings=None, nudge=None, window=None):  # noqa: ANN001
        self.realigned.append((settings, nudge))
        if nudge is not None:
            self.adjustment = tuple(nudge)
        if window is not None:
            self.adopted = window
        return "moved to (10, 20)"

    def close(self) -> None:
        import threading

        self.closed_on = threading.current_thread().name


def controller_rig(monkeypatch) -> tuple:  # noqa: ANN001
    """A real controller whose presenter and network are local, so it can run here.

    The presenter is built **inside** the fake ``make_presenter``, because which thread
    builds it is the thing under test: a rig that made it first would record the test's own
    thread and hide the bug it is here to catch.
    """
    import threading

    state: dict = {"presenter": None}
    made: list = []

    def fake_make_presenter(settings, font_cache=None, log=print):  # noqa: ANN001
        made.append(threading.current_thread().name)
        state["presenter"] = ThreadRecordingPresenter()
        return state["presenter"]

    monkeypatch.setattr(app, "make_presenter", fake_make_presenter)
    monkeypatch.setattr(app, "ProfilerClient", lambda base: FakeClient())
    # A game window the re-measuring path can find by default; tests that care about the
    # move (or about it being gone) replace it.
    state["found"] = app.GameWindow(hwnd=1, pid=1, title="Dead Frontier",
                                    client=Rect(100, 100, 1280, 720),
                                    screen=Rect(0, 0, 1920, 1080), exclusive_fullscreen=False)
    monkeypatch.setattr(app, "find_game_window", lambda: state["found"])
    controller = app.OverlayController(Path("/nonexistent/settings.json"), log=lambda *_a: None)
    return controller, state, made


def test_the_overlay_is_created_and_destroyed_on_the_worker_thread(monkeypatch) -> None:
    import threading

    controller, state, made = controller_rig(monkeypatch)
    caller = threading.current_thread().name
    ok, message = controller.start(parse_settings({"user_id": "14008279"}))
    assert ok, message
    assert made == ["dfboss-overlay"], "the window must be made on the thread that will kill it"
    presenter = state["presenter"]
    assert presenter.created_on == "dfboss-overlay" != caller

    assert controller.stop() == "已停止"
    assert not controller.running()
    assert presenter.closed_on == "dfboss-overlay", "and destroyed on that same thread"


def test_a_second_start_while_running_never_builds_a_second_overlay(monkeypatch) -> None:
    # The reported bug looked like this: 停止 left the first overlay up, so 開始 stacked a
    # second one on it. One overlay per controller, whatever the buttons are pressed.
    controller, _state, made = controller_rig(monkeypatch)
    assert controller.start(parse_settings({"user_id": "14008279"}))[0]
    ok, message = controller.start(parse_settings({"user_id": "14008279"}))
    assert ok and "已經在運行" in message
    assert made == ["dfboss-overlay"], "only one overlay was ever created"
    controller.stop()


def test_stop_reports_a_thread_that_will_not_finish_instead_of_forgetting_it(monkeypatch) -> None:
    # Throwing the handle away on a timeout is what allowed the second overlay: 開始 would
    # then find running() false and build another one over a readout that was still there.
    import threading

    controller, _state, _made = controller_rig(monkeypatch)
    stubborn = threading.Event()

    class StubbornWatch:
        def __init__(self, *args, **kwargs) -> None:      # noqa: ANN002, ANN003
            pass
        def run(self, seconds=None, stop=None):  # noqa: ANN001
            stubborn.wait(timeout=5)          # ignores the stop event on purpose
        def relocate(self, settings):  # noqa: ANN001
            return ""

    monkeypatch.setattr(app, "Watch", StubbornWatch)
    controller.STOP_TIMEOUT = 0.2
    assert controller.start(parse_settings({"user_id": "14008279"}))[0]
    message = controller.stop()
    assert "停止中" in message
    assert controller.running(), "the handle is kept while the thread is alive"
    assert controller.start(parse_settings({"user_id": "14008279"}))[1] == "已經在運行"
    stubborn.set()
    controller.thread.join(timeout=5)


def test_a_start_that_cannot_open_an_overlay_says_so_and_leaves_nothing_running(monkeypatch) -> None:
    # make_presenter falls back to the console rather than failing, and for a window with a
    # 開始 button that is the wrong answer to give quietly: the player would press it and
    # see nothing at all.
    class ConsolePresenter:
        kind = "console"
        def describe(self) -> str:
            return "console output"
        def close(self) -> None:
            return None

    monkeypatch.setattr(app, "make_presenter", lambda *a, **k: ConsolePresenter())
    controller = app.OverlayController(Path("/nonexistent/settings.json"), log=lambda *_a: None)
    ok, message = controller.start(parse_settings({"user_id": "14008279"}))
    assert not ok and "主控台" in message
    assert not controller.running()


def test_a_refused_start_names_the_reason_and_stays_stopped(monkeypatch) -> None:
    def refuse(*_a, **_k):  # noqa: ANN002, ANN003
        raise app.GameNotRunning("the Dead Frontier client is not running, so the overlay "
                                 "was not opened.\nStart the game first.")

    monkeypatch.setattr(app, "make_presenter", refuse)
    controller = app.OverlayController(Path("/nonexistent/settings.json"), log=lambda *_a: None)
    ok, message = controller.start(parse_settings({"user_id": "14008279"}))
    assert not ok and "not running" in message
    assert not controller.running()


def test_realign_puts_the_readout_back_at_the_configured_position(monkeypatch) -> None:
    # The replacement for the deleted auto-follow: with it gone, a game window that moved
    # left the overlay stranded, and this is the button that brings it back.
    controller, state, _made = controller_rig(monkeypatch)
    fresh = parse_settings({"user_id": "14008279", "anchor": "top-left",
                            "offset_x": 30, "offset_y": 40})
    assert controller.realign(fresh) == (False, "未啟動：開始時就會用這個位置")
    controller.start(fresh)
    controller.nudge(fresh, "right", 5)
    controller.watch._drain_requests()
    assert state["presenter"].adjustment == (5, 0)
    ok, message = controller.realign(fresh)
    assert ok and message == "moved to (10, 20)"
    settings_used, nudge_used = state["presenter"].realigned[-1]
    assert settings_used is fresh, "the form's settings are what it moves to"
    assert nudge_used == (0, 0), "and the arrows' adjustment is dropped"
    assert state["presenter"].adjustment == (0, 0)
    assert controller.watch.settings.offset_x == 30, "the running loop adopted them"
    controller.stop()


def test_realign_measures_the_game_window_again(monkeypatch) -> None:
    # The player's own reason for this button: they move the game window while playing, the
    # readout stays where the client used to be, and this is what brings it back. Without
    # the re-measure it recomputed the corner from the rectangle captured at start - i.e.
    # it put the readout back on the old position and changed nothing.
    controller, state, _made = controller_rig(monkeypatch)
    started_with = app.GameWindow(hwnd=1, pid=1, title="Dead Frontier",
                                  client=Rect(100, 100, 1280, 720),
                                  screen=Rect(0, 0, 1920, 1080), exclusive_fullscreen=False)
    moved_to = app.GameWindow(hwnd=1, pid=1, title="Dead Frontier",
                              client=Rect(400, 300, 1280, 720),
                              screen=Rect(0, 0, 1920, 1080), exclusive_fullscreen=False)
    state["found"] = started_with
    settings = parse_settings({"user_id": "14008279"})
    controller.start(settings)
    state["found"] = moved_to                      # the player moved the game window
    ok, _message = controller.realign(settings)
    controller.watch._drain_requests()
    assert ok
    assert state["presenter"].adopted is moved_to, "it re-measured instead of reusing the old"

    # And the arrows must NOT re-measure: a nudge is about the readout, not the client.
    state["found"] = started_with
    controller.nudge = controller.nudge            # (the method, not the adjustment)
    controller.nudge(settings, "right", 5)
    controller.watch._drain_requests()
    assert state["presenter"].adopted is moved_to, "the arrows left the game window alone"
    controller.stop()


def test_realign_says_so_when_the_game_window_has_gone(monkeypatch) -> None:
    # Closing the game and pressing the button must report it, not move the readout
    # somewhere arbitrary.
    controller, state, _made = controller_rig(monkeypatch)
    state["found"] = app.GameWindow(hwnd=1, pid=1, title="Dead Frontier",
                                    client=Rect(100, 100, 1280, 720),
                                    screen=Rect(0, 0, 1920, 1080), exclusive_fullscreen=False)
    settings = parse_settings({"user_id": "14008279"})
    controller.start(settings)
    state["found"] = None
    ok, message = controller.realign(settings)
    controller.watch._drain_requests()
    assert not ok and "找不到" in message
    controller.stop()


# ------------------------------------------------------------- the tick boxes


class ClickingPresenter(FakePresenter):
    """An overlay-shaped presenter whose pump delivers one click, as Windows would.

    ``on_check`` is what the loop sets, and it is called from inside the pump - on the
    loop's own thread, between two sleep slices - so this stands in for the whole path from
    a mouse message to a dismissed boss.
    """

    kind = "overlay"

    def __init__(self, click_at_pump: int = 3) -> None:
        super().__init__()
        self.on_check = None
        self.pumps = 0
        self.click_at_pump = click_at_pump
        self.draws_when_clicked: int | None = None
        # The key the BOSS fixture's Bandits spawn carries: (event_id, the cycle's start), so
        # it has to be kept in step with that fixture.
        self.clicked = ("9001", 9999996399.0)

    def pump_messages(self) -> int:
        self.pumps += 1
        if self.pumps == self.click_at_pump and self.on_check is not None:
            self.on_check(self.clicked)
            self.draws_when_clicked = len(self.draws)
        return 0


def test_the_loop_pumps_a_tick_and_redraws_at_once() -> None:
    # Both halves of the box column's live behaviour, in the loop that owns it: the message
    # queue is pumped (without that, a click is never dispatched and nothing arrives in the
    # window procedure), and a tick redraws on the next slice instead of waiting out the
    # interval - which is the difference between a control and a suggestion.
    presenter = ClickingPresenter()
    watch_obj, _presenter = watch(settings=parse_settings({"user_id": "14008279",
                                                           "radius_blocks": 200,
                                                           "poll_seconds": 20}),
                                  presenter=presenter)
    watch_obj.run(seconds=0.8)
    assert presenter.pumps >= 3, "the loop must pump, or a tick can never be dispatched"
    assert presenter.draws_when_clicked is not None, "the click never reached the loop"
    assert len(presenter.draws) > presenter.draws_when_clicked, "a tick must redraw at once"
    assert ("9001", 9999996399.0) in watch_obj.dismissed
    # The redraw that followed the click is missing that boss's rows, and only its rows.
    assert [row.name for row in presenter.draws[-1]["plan"].rows] == ["Titan"]
    assert presenter.closed


def test_a_console_presenter_has_nothing_to_click() -> None:
    # The handler is only wired where there are windows: a console presenter must not grow
    # an attribute, and the loop must run without one.
    watch_obj, presenter = watch()
    assert not hasattr(presenter, "on_check")
    # Stopped from the start: the first tick still happens, and the loop does not sit out a
    # console interval (five seconds) to prove there was nothing to pump.
    import threading

    stop = threading.Event()
    stop.set()
    watch_obj.run(stop=stop)
    assert presenter.draws


def test_ticking_a_boss_takes_it_out_of_the_plan_and_the_console_says_so() -> None:
    watch_obj, presenter = watch(settings=parse_settings({"user_id": "14008279",
                                                          "radius_blocks": 200}))
    watch_obj.tick(1000.0)
    key = watch_obj.events[0].cycle_key
    watch_obj.dismiss(key)
    plan = watch_obj.plan(1000.0)
    assert [row.name for row in plan.rows] == ["Titan"]
    note = next(note for note in plan.notes if note.code == "dismissed")
    assert note.values()["bosses"] == 1 and note.values()["rows"] == 1
    # And the console keeps saying it, so an empty-looking list is explainable.
    lines = "\n".join(view.console_lines(plan, watch_obj.settings))
    assert "你隱藏了 1 個 boss" in lines


def test_a_fetch_that_drops_the_spawn_forgets_the_dismissal() -> None:
    # A spawn the feed no longer lists is over, so its dismissal goes: that is the end of a
    # cycle as far as the readout is concerned, and it is why the tick-box set cannot grow
    # without bound over a long session.
    client = FakeClient()
    watch_obj, _presenter = watch(client=client,
                                 settings=parse_settings({"user_id": "14008279",
                                                          "radius_blocks": 200,
                                                          "poll_seconds": 20}))
    watch_obj.tick(1000.0)
    watch_obj.dismiss(watch_obj.events[0].cycle_key)
    assert len(watch_obj.dismissed) == 1

    client.bossmap_payload = {key: value for key, value in BOSS.items() if key != "1"}
    watch_obj.tick(1030.0)                                   # past the poll interval
    assert len(watch_obj.dismissed) == 0, "the spawn is gone, so nothing is hidden"
    assert [row.name for row in watch_obj.plan(1030.0).rows] == ["Titan"]


def test_the_overlay_leaves_room_for_the_boxes_in_its_own_lines() -> None:
    # The window draws the rows it is handed, so the room for the boxes has to be inside the
    # text: without the gutter a long name is elided by the drawing rectangle and the block
    # coordinate and bearing - the two fields the row exists for - are what gets eaten.
    from dfbossreminder.domain.bosses import parse_bossmap

    long_name = "1 x Evolved Longarm Mutant Brute of the Northern Wasteland"
    payload = {"1": {"game_id": "1", "locations": [["1057", "1018"]],
                     "special_enemy_type": long_name, "special_enemy_amount": "1",
                     "boss_num": "1", "event_type": "",
                     "start_time": "1", "end_time": "9999999999"}}
    events = parse_bossmap(payload, now=1.0)
    settings = parse_settings({"font_size": 10, "width": 340, "radius_blocks": 200})
    plan = build_plan(events, Block(1057, 1017), settings, 1.0)
    presenter = presenter_with(fitting=8)
    presenter.draw(plan, settings, "tommy660", "", False)
    line = presenter.overlay.rows[0].text
    gutter = app.check_gutter(settings.font_size)
    assert gutter > 0
    assert view.display_width(line) <= view.columns_for(settings, gutter), (
        "the line must fit the width the boxes leave, not the full panel")
    assert "|" in line and "1018" in line, "the coordinate survived the elision"


def test_the_presenter_gives_the_box_column_a_window_of_its_own() -> None:
    # The readout keeps WS_EX_TRANSPARENT - which makes it provably click-through, and also
    # makes it unable to receive a click at all - so the clickable part is a second window.
    presenter = presenter_with(fitting=8)
    assert presenter.boxes is None, "no Windows here: the column is made on the game PC"
    # What can be checked anywhere is that the presenter asks for the room and hands the
    # rows to whatever column it has.
    called: list = []
    presenter.boxes = type("Column", (), {
        "place": lambda self, *a, **k: called.append(("place", a)),
        "set_boxes": lambda self, rows, band, line: called.append(("boxes", rows, band, line)),
        "width": 14})()
    presenter.overlay.left, presenter.overlay.top = 200, 100
    presenter.overlay.title_band = 2
    presenter.overlay.line_height = 15
    presenter.overlay.width = 340
    presenter.overlay.height = 90
    plan = build_plan([], None, parse_settings({}), 1.0)
    presenter.draw(plan, parse_settings({}), "", "", False)
    assert called[0][0] == "place"
    assert called[1][0] == "boxes" and called[1][2:] == (2, 15)


def test_both_surfaces_can_be_written_out_for_evidence() -> None:
    # --dump-frame and --dump-boxes: the pixels of the text and of the boxes, which is what
    # says what the readout drew and which pixels can take a click.
    dumped: list = []

    class Dumping(FakePresenter):
        kind = "overlay"

        def dump(self, path: str, boxes_path: str = "") -> str:  # noqa: ANN001
            dumped.append((path, boxes_path))
            return path

    presenter = Dumping()
    watch_obj, _presenter = watch(settings=parse_settings({"user_id": "14008279",
                                                           "radius_blocks": 200}),
                                  presenter=presenter)
    watch_obj.dump_frame = "readout.bmp"
    watch_obj.dump_boxes = "boxes.bmp"
    watch_obj.tick(1000.0)
    assert dumped == [("readout.bmp", "boxes.bmp")]


# ------------------------------------------------- the automatic re-anchor


class PlacedPresenter(FakePresenter):
    """An overlay-shaped presenter that records where it was asked to move.

    ``reposition`` answers with a note only when the window it was handed differs from the one
    it had, which is the property the loop's silence depends on.
    """

    kind = "overlay"

    def __init__(self) -> None:
        super().__init__()
        self.on_check = None
        self.adjustment = (0, 0)
        self.window = None
        self.moves: list = []

    def reposition(self, settings=None, nudge=None, window=None):  # noqa: ANN001
        if nudge is not None:
            self.adjustment = tuple(nudge)
        # A *measurement* is a new object every time, so "did it move" compares the rectangle
        # the real presenter would compare - the corner it computes - not the object.
        moved = window is not None and (self.window is None
                                        or window.client != self.window.client)
        if window is not None:
            self.window = window
        if not moved:
            return ""
        self.moves.append((nudge, window))
        return "moved to (10, 20)"


def window_at(left: int, top: int) -> GameWindow:
    return GameWindow(hwnd=1, pid=1, title="Dead Frontier",
                      client=Rect(left, top, 1280, 720),
                      screen=Rect(0, 0, 1920, 1080), exclusive_fullscreen=False)


def test_the_readout_re_anchors_itself_on_a_timer(monkeypatch) -> None:
    # The player, 2026-10-07: "每30秒自動做一次overlay 位置校正, overlay 校正按鈕保留". The timer
    # is the button's own code path - measure the client again, put the readout where 顯示位置
    # says - run on the thread that owns the window.
    presenter = PlacedPresenter()
    presenter.window = window_at(50, 50)          # placed at start, somewhere else
    watch_obj, _presenter = watch(settings=parse_settings({"user_id": "14008279",
                                                           "auto_align_seconds": 30.0}),
                                  presenter=presenter)
    monkeypatch.setattr(app, "find_game_window", lambda: window_at(100, 100))
    watch_obj.tick(1000.0)
    assert len(presenter.moves) == 1, "the first check anchors like a start does"
    assert presenter.moves[0][0] is None, "and it asks for the move without a nudge"

    watch_obj.tick(1020.0)
    assert len(presenter.moves) == 1, "twenty seconds is not thirty"
    watch_obj.tick(1031.0)
    assert len(presenter.moves) == 1, "and neither is 'the window has not moved'"

    monkeypatch.setattr(app, "find_game_window", lambda: window_at(300, 100))
    watch_obj.tick(1040.0)
    assert len(presenter.moves) == 1, "the interval restarts at each check"
    watch_obj.tick(1065.0)
    assert len(presenter.moves) == 2, "the client moved, so the readout follows"


def test_a_nought_interval_means_never(monkeypatch) -> None:
    presenter = PlacedPresenter()
    watch_obj, _presenter = watch(settings=parse_settings({"user_id": "14008279",
                                                           "auto_align_seconds": 0}),
                                  presenter=presenter)
    monkeypatch.setattr(app, "find_game_window", lambda: window_at(100, 100))
    watch_obj.tick(1000.0)
    monkeypatch.setattr(app, "find_game_window", lambda: window_at(900, 100))
    watch_obj.tick(1099.0)
    assert presenter.moves == [], "0 turns it off"


def test_the_automatic_pass_keeps_the_players_nudge(monkeypatch) -> None:
    # An automatic pass that cleared the arrows every thirty seconds would be the same "it
    # fights the player" complaint that got the previous version deleted. The button clears
    # the nudge; the timer does not.
    presenter = PlacedPresenter()
    watch_obj, _presenter = watch(settings=parse_settings({"user_id": "14008279",
                                                           "auto_align_seconds": 30.0}),
                                  presenter=presenter)
    presenter.adjustment = (5, 5)
    monkeypatch.setattr(app, "find_game_window", lambda: window_at(100, 100))
    watch_obj.tick(1000.0)
    assert presenter.adjustment == (5, 5)
    assert presenter.moves[0][0] is None, "the move is asked for without a nudge"


def test_a_minimised_client_is_never_used_as_an_anchor(monkeypatch) -> None:
    # A minimised window measures as a rectangle parked off the side of the screen, and
    # anchoring to that would hide the readout where nobody can see it - the one thing an
    # automatic pass must never do.
    presenter = PlacedPresenter()
    watch_obj, _presenter = watch(settings=parse_settings({"user_id": "14008279",
                                                           "auto_align_seconds": 30.0}),
                                  presenter=presenter)
    monkeypatch.setattr(app, "screen_rect", lambda: Rect(0, 0, 1920, 1080))
    monkeypatch.setattr(app, "find_game_window", lambda: window_at(-32000, -32000))
    note = watch_obj.auto_align(1000.0)
    assert "不在畫面上" in note
    assert presenter.moves == [], "and the readout stays where it was"
    assert watch_obj._move(watch_obj.settings, None, remeasure=True) == note


def test_the_console_hears_about_a_move_and_not_about_a_no_op(monkeypatch) -> None:
    said: list[str] = []
    presenter = PlacedPresenter()
    # A presenter that has been placed once already, which is what the loop always starts
    # with: the first check then finds the readout where it belongs and says nothing.
    presenter.window = window_at(100, 100)
    watch_obj, _presenter = watch(settings=parse_settings({"user_id": "14008279",
                                                          "auto_align_seconds": 30.0}),
                                  presenter=presenter)
    watch_obj.log = said.append
    monkeypatch.setattr(app, "find_game_window", lambda: window_at(100, 100))
    watch_obj.tick(1000.0)
    assert not [line for line in said if "auto re-anchor" in line]
    monkeypatch.setattr(app, "find_game_window", lambda: window_at(300, 100))
    watch_obj.tick(1040.0)
    assert any("auto re-anchor: moved to" in line for line in said)


def test_the_last_row_is_never_the_one_that_disappears() -> None:
    # The rows at the end are the ones that say whether an empty readout is correct; a
    # trim that lost them would hide the explanation.
    presenter = presenter_with(4)
    rows = (Row("boss"), Row("boss"), Row("waypoint"), Row("10 格內"), Row("已更新 0 秒前"))
    kept = presenter._fit(rows, parse_settings({"height": presenter.overlay.height}))
    assert "未顯示" in kept[-1].text


def test_the_overlay_is_drawn_without_a_title_line() -> None:
    # The player asked for the header to go: the window over the game is the list, and
    # nothing above it. The console still prints the header (view.console_lines).
    plan = live_plan()
    presenter = presenter_with(20)
    presenter.draw(plan, parse_settings({}), "tommy660", "已更新 0 秒前", False)
    assert presenter.overlay.title == ""
    assert all("DFBossReminder" not in row.text for row in presenter.overlay.rows)


def test_the_overlay_draws_the_bosses_without_the_waypoint_notes_or_age() -> None:
    plan = live_plan()
    presenter = presenter_with(20)
    settings = parse_settings({})
    presenter.draw(plan, settings, "tommy660", "已更新 0 秒前", False)
    texts = [row.text for row in presenter.overlay.rows]
    assert any("Bandits" in text for text in texts), "the boss must still be there"
    assert not any("Secronom Bunker" in text for text in texts)
    assert not any("格內" in text for text in texts)
    assert not any("已更新" in text for text in texts)


def live_plan():  # noqa: ANN202
    """A real plan for the fixture payload, so the row rules are exercised end to end."""
    from dfbossreminder.domain.bosses import parse_bossmap
    from dfbossreminder.domain.geometry import Block
    from dfbossreminder.domain.plan import build_plan

    settings = parse_settings({"radius_blocks": 5})
    events = parse_bossmap(BOSS, now=1000.0)
    return build_plan(events, Block(1057, 1017), settings, now=1000.0)


# --------------------------------------------- the console's encoding


def test_the_streams_are_pinned_to_utf8() -> None:
    # Not left to the environment: the frozen exe ignores PYTHONIOENCODING, so a
    # redirected log came back as Big5 bytes. UTF-8 is also right for a console, since
    # Windows writes to a console through WriteConsoleW (PEP 528) and only decodes our
    # bytes on the way through.
    class Stream:
        def __init__(self) -> None:
            self.options: dict = {}

        def reconfigure(self, **options) -> None:  # noqa: ANN003
            self.options = options

    out, err = Stream(), Stream()
    original = (app.sys.stdout, app.sys.stderr)
    try:
        app.sys.stdout, app.sys.stderr = out, err
        app._make_streams_safe()
    finally:
        app.sys.stdout, app.sys.stderr = original
    for stream in (out, err):
        assert stream.options["encoding"] == "utf-8"
        assert stream.options["errors"] == "replace"
        assert stream.options["line_buffering"]


def test_the_alignment_and_the_game_font_are_settable_from_the_command_line() -> None:
    args = app.build_parser().parse_args(["--align", "right", "--no-game-font"])
    settings, save = app.apply_overrides(Settings(), args)
    assert settings.align == "right"
    assert settings.game_font is False
    assert save
