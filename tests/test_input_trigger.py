"""
Comprehensive unit tests for input_trigger.py.

Covers:
1. UNSAFE_BINDINGS & is_valid_binding (mouse, keyboard, modifiers, combos, malformed)
2. format_binding_label (mouse buttons, keyboard combos, side modifiers, punctuation, None/invalid)
3. TriggerStateMachine across all 3 modes ("hold", "toggle", "hybrid"):
   - OS auto-repeat deduplication
   - Hold (>= hold_threshold_s) vs quick tap (< hold_threshold_s)
   - Double-tap Hands-Free lock & subsequent tap unlock + release ignore
   - Boundary timing (now=0.0, exact threshold, expired double-tap window)
   - External reset & invalid mode fallback
4. InputTriggerManager:
   - Mouse binding matching & DOWN+UP suppression (Middle, X1, X2)
   - Left/Right click safety (never bound, never suppressed, never cancels capture)
   - Keyboard binding matching & DOWN+UP suppression without stuck modifiers
   - Single modifier trigger (alt_r), modifier-only chord (ctrl+win), combo (ctrl+shift+space)
   - suppress_trigger_input=False still triggers state machine without calling suppress_event()
   - Verification that win32_event_filter invokes listener.suppress_event() AFTER state transition
   - Preferences hotkey (ctrl+alt+comma) with repeat dedup & suppression
   - Interactive capture mode (Esc cancels, Middle/X1/X2 captured & suppressed, Left/Right ignored,
     allow_mouse=False ignores mouse, modifier+key combo on keydown, single modifier on release,
     modifier-only chord on release, normal triggers paused during capture)
   - reload_config & notify_external_stop
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock
import sys

from PySide6.QtWidgets import QApplication

from input_trigger import (
    UNSAFE_BINDINGS,
    InputTriggerManager,
    TriggerStateMachine,
    WM_KEYDOWN,
    WM_KEYUP,
    WM_LBUTTONDOWN,
    WM_LBUTTONUP,
    WM_MBUTTONDOWN,
    WM_MBUTTONUP,
    WM_RBUTTONDOWN,
    WM_RBUTTONUP,
    WM_SYSKEYDOWN,
    WM_SYSKEYUP,
    WM_XBUTTONDOWN,
    WM_XBUTTONUP,
    XBUTTON1,
    XBUTTON2,
    format_binding_label,
    is_valid_binding,
)


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv[:1])
    return app


def _mouse_data(xbutton: int = 0, flags: int = 0) -> SimpleNamespace:
    return SimpleNamespace(mouseData=(xbutton << 16), flags=flags)


def _key_data(vk: int, flags: int = 0) -> SimpleNamespace:
    return SimpleNamespace(vkCode=vk, scanCode=0, flags=flags)


# Common Win32 VK codes for tests
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LSHIFT = 0xA0
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_LWIN = 0x5B
VK_SPACE = 0x20
VK_ESC = 0x1B
VK_COMMA = 0xBC
VK_F8 = 0x77
VK_A = 0x41


# ---------------------------------------------------------------------------
# 1. UNSAFE_BINDINGS & is_valid_binding
# ---------------------------------------------------------------------------


class TestBindingValidation:
    def test_unsafe_bindings_constant(self):
        assert UNSAFE_BINDINGS == frozenset({"mouse:left", "mouse:right"})

    def test_valid_mouse_bindings(self):
        assert is_valid_binding("mouse:middle") is True
        assert is_valid_binding("mouse:x1") is True
        assert is_valid_binding("mouse:x2") is True

    def test_unsafe_and_invalid_mouse_bindings(self):
        assert is_valid_binding("mouse:left") is False
        assert is_valid_binding("mouse:right") is False
        assert is_valid_binding("MOUSE:LEFT") is False
        assert is_valid_binding("mouse:x3") is False
        assert is_valid_binding("mouse:") is False
        assert is_valid_binding("mouse") is False

    def test_valid_keyboard_bindings(self):
        valid_cases = [
            "key:ctrl+shift+space",
            "key:ctrl+alt+comma",
            "key:ctrl+alt+period",
            "key:alt_r",
            "key:alt_l",
            "key:ctrl_r",
            "key:shift_r",
            "key:caps_lock",
            "key:tab",
            "key:f1",
            "key:f12",
            "key:f24",
            "key:pause",
            "key:insert",
            "key:home",
            "key:end",
            "key:a",
            "key:z",
            "key:0",
            "key:9",
            "key:ctrl+win",
            "key:ctrl+a",
            "key:shift+f8",
        ]
        for b in valid_cases:
            assert is_valid_binding(b) is True, f"Expected valid: {b}"

    def test_invalid_and_malformed_bindings(self):
        invalid_cases = [
            None,
            "",
            "   ",
            "ctrl+shift+space",  # missing key: prefix
            "key:",
            "key:+",
            "key:ctrl+",
            "key:+space",
            "key:ctrl++space",
            "key:ctrl + space",
            " key:space ",
            "key:ctrl+ctrl+space",  # duplicate
            "key:ctrl+ctrl_r",  # redundant generic + side modifier
            "key:a+b",  # two primary keys
            "key:space+tab",  # two primary keys
            "key:f0",
            "key:f25",
            "key:nonexistent_key",
            "gamepad:a",
            123,
        ]
        for b in invalid_cases:
            assert is_valid_binding(b) is False, f"Expected invalid: {b!r}"


# ---------------------------------------------------------------------------
# 2. format_binding_label
# ---------------------------------------------------------------------------


class TestFormatBindingLabel:
    def test_required_exact_labels(self):
        assert format_binding_label(None) == "Not Bound"
        assert format_binding_label("") == "Not Bound"
        assert format_binding_label("mouse:middle") == "Mouse Button 3 (Middle)"
        assert format_binding_label("mouse:x1") == "Mouse Button 4 (Back)"
        assert format_binding_label("mouse:x2") == "Mouse Button 5 (Forward)"
        assert format_binding_label("key:ctrl+shift+space") == "Ctrl + Shift + Space"
        assert format_binding_label("key:ctrl+alt+comma") == "Ctrl + Alt + ,"
        assert format_binding_label("key:alt_r") == "Right Alt"

    def test_other_key_labels_and_invalid_fallbacks(self):
        assert format_binding_label("key:alt_l") == "Left Alt"
        assert format_binding_label("key:ctrl_r") == "Right Ctrl"
        assert format_binding_label("key:shift_r") == "Right Shift"
        assert format_binding_label("key:ctrl+win") == "Ctrl + Win"
        assert format_binding_label("key:caps_lock") == "Caps Lock"
        assert format_binding_label("key:f12") == "F12"
        assert format_binding_label("key:ctrl+alt+period") == "Ctrl + Alt + ."
        assert format_binding_label("key:a") == "A"
        assert format_binding_label("key:pause") == "Pause"
        assert format_binding_label("key:page_up") == "Page Up"
        assert format_binding_label("mouse:left") == "Not Bound"
        assert format_binding_label("bad:binding") == "Not Bound"


# ---------------------------------------------------------------------------
# 3. TriggerStateMachine (Pure Python, Deterministic)
# ---------------------------------------------------------------------------


class TestTriggerStateMachine:
    def _make_sm(self, mode="hybrid", hold_threshold_s=0.30, double_tap_window_s=0.38):
        events: list[tuple] = []
        sm = TriggerStateMachine(
            mode=mode,
            hold_threshold_s=hold_threshold_s,
            double_tap_window_s=double_tap_window_s,
            on_start=lambda: events.append(("start",)),
            on_stop=lambda: events.append(("stop",)),
            on_lock_changed=lambda locked: events.append(("lock", locked)),
        )
        return sm, events

    def test_invalid_mode_defaults_to_hybrid(self):
        sm, _ = self._make_sm(mode="nonsense")
        assert sm.mode == "hybrid"
        sm.set_mode("also_invalid")
        assert sm.mode == "hybrid"

    def test_hold_mode_basic_and_repeat_dedup(self):
        sm, events = self._make_sm(mode="hold")
        sm.on_press(now=1.0)
        sm.on_press(now=1.05)  # OS auto-repeat ignored
        sm.on_press(now=1.10)  # OS auto-repeat ignored
        assert sm.is_recording is True
        assert sm.is_locked is False
        assert events == [("start",)]

        sm.on_release(now=1.5)
        sm.on_release(now=1.6)  # stray release ignored
        assert sm.is_recording is False
        assert sm.is_locked is False
        assert events == [("start",), ("stop",)]

    def test_toggle_mode_and_repeat_dedup(self):
        sm, events = self._make_sm(mode="toggle")
        sm.on_press(now=1.0)
        sm.on_press(now=1.05)  # auto-repeat ignored
        assert sm.is_recording is True
        assert sm.is_locked is True
        assert events == [("start",), ("lock", True)]

        sm.on_release(now=1.15)
        assert sm.is_recording is True
        assert sm.is_locked is True
        assert events == [("start",), ("lock", True)]

        sm.on_press(now=5.0)
        sm.on_press(now=5.05)  # auto-repeat ignored
        assert sm.is_recording is False
        assert sm.is_locked is False
        assert events == [("start",), ("lock", True), ("lock", False), ("stop",)]

        sm.on_release(now=5.1)
        assert events == [("start",), ("lock", True), ("lock", False), ("stop",)]

    def test_hybrid_hold_to_talk_does_not_arm_double_tap(self):
        sm, events = self._make_sm(mode="hybrid", hold_threshold_s=0.30, double_tap_window_s=0.38)
        # Hold for 0.50s (>= 0.30s)
        sm.on_press(now=10.0)
        sm.on_press(now=10.1)  # key repeat ignored
        assert sm.is_recording is True
        assert sm.is_locked is False

        sm.on_release(now=10.50)
        assert sm.is_recording is False
        assert sm.is_locked is False
        assert events == [("start",), ("stop",)]

        # Pressing again quickly after a LONG hold should NOT enter lock
        sm.on_press(now=10.60)
        assert sm.is_recording is True
        assert sm.is_locked is False
        assert events == [("start",), ("stop",), ("start",)]

        sm.on_release(now=11.00)
        assert sm.is_recording is False
        assert events == [("start",), ("stop",), ("start",), ("stop",)]

    def test_hybrid_first_press_near_zero_does_not_false_lock(self):
        sm, events = self._make_sm(mode="hybrid")
        sm.on_press(now=0.05)
        assert sm.is_recording is True
        assert sm.is_locked is False
        assert events == [("start",)]

    def test_hybrid_double_tap_hands_free_lock_and_unlock(self):
        sm, events = self._make_sm(mode="hybrid", hold_threshold_s=0.30, double_tap_window_s=0.38)

        # Tap 1 (quick: 0.10s < 0.30s)
        sm.on_press(now=20.00)
        assert sm.is_recording is True
        assert sm.is_locked is False
        sm.on_release(now=20.10)
        assert sm.is_recording is False
        assert sm.is_locked is False
        assert events == [("start",), ("stop",)]

        # Tap 2 within 0.38s (20.25 - 20.10 = 0.15s <= 0.38s) -> Hands-Free lock!
        sm.on_press(now=20.25)
        sm.on_press(now=20.28)  # repeat ignored
        assert sm.is_recording is True
        assert sm.is_locked is True
        assert events == [("start",), ("stop",), ("start",), ("lock", True)]

        # Release of tap 2 MUST keep recording hands-free
        sm.on_release(now=20.35)
        assert sm.is_recording is True
        assert sm.is_locked is True
        assert events == [("start",), ("stop",), ("start",), ("lock", True)]

        # Tap 3 unlocks and stops recording
        sm.on_press(now=30.00)
        assert sm.is_recording is False
        assert sm.is_locked is False
        assert events == [
            ("start",),
            ("stop",),
            ("start",),
            ("lock", True),
            ("lock", False),
            ("stop",),
        ]

        # Release of unlock tap is ignored and does NOT arm double-tap
        sm.on_release(now=30.08)
        assert sm.is_recording is False
        assert sm.is_locked is False
        assert len(events) == 6

        # Immediate next press starts fresh (NOT locked)
        sm.on_press(now=30.15)
        assert sm.is_recording is True
        assert sm.is_locked is False
        assert events[-1] == ("start",)

    def test_hybrid_expired_double_tap_window(self):
        sm, events = self._make_sm(mode="hybrid", hold_threshold_s=0.30, double_tap_window_s=0.38)

        # Quick tap 1
        sm.on_press(now=1.00)
        sm.on_release(now=1.10)
        assert events == [("start",), ("stop",)]

        # Tap 2 after window expired (1.60 - 1.10 = 0.50 > 0.38)
        sm.on_press(now=1.60)
        assert sm.is_recording is True
        assert sm.is_locked is False
        assert events == [("start",), ("stop",), ("start",)]

    def test_reset_clears_all_state_without_callbacks(self):
        sm, events = self._make_sm(mode="toggle")
        sm.on_press(now=1.0)
        assert sm.is_recording is True
        assert sm.is_locked is True
        events.clear()

        sm.reset()
        assert sm.is_recording is False
        assert sm.is_locked is False
        assert events == []

        # Can press immediately again after reset
        sm.on_press(now=2.0)
        assert sm.is_recording is True
        assert events == [("start",), ("lock", True)]


# ---------------------------------------------------------------------------
# 4. InputTriggerManager (Mocked Win32 Events, Suppression & Capture)
# ---------------------------------------------------------------------------


class TestInputTriggerManager:
    def _make_manager(self, config: dict):
        _ensure_qapp()
        mgr = InputTriggerManager(config)
        signals: list[tuple] = []
        mgr.start_recording_requested.connect(lambda: signals.append(("start",)))
        mgr.stop_recording_requested.connect(lambda: signals.append(("stop",)))
        mgr.hands_free_lock_changed.connect(lambda v: signals.append(("lock", v)))
        mgr.open_preferences_requested.connect(lambda: signals.append(("prefs",)))
        mgr.binding_captured.connect(lambda b: signals.append(("captured", b)))
        mgr.capture_cancelled.connect(lambda: signals.append(("cancelled",)))
        return mgr, signals

    def test_mouse_middle_trigger_and_suppression_down_and_up(self):
        mgr, signals = self._make_manager(
            {
                "primary_trigger": "mouse:middle",
                "trigger_mode": "hybrid",
                "suppress_trigger_input": True,
            }
        )

        # Mock pynput listener with SuppressException behavior
        class _FakeSuppress(Exception):
            pass

        mock_listener = MagicMock()
        mock_listener.suppress_event.side_effect = _FakeSuppress()
        mgr._mouse_listener = mock_listener

        # DOWN: must both trigger state machine AND invoke suppress_event()
        try:
            mgr._mouse_win32_event_filter(WM_MBUTTONDOWN, _mouse_data())
            assert False, "Expected suppress_event() to be raised on Middle DOWN"
        except _FakeSuppress:
            pass
        assert signals == [("start",)]
        assert mgr.state_machine.is_recording is True

        # UP: must both release state machine AND invoke suppress_event()
        try:
            mgr._mouse_win32_event_filter(WM_MBUTTONUP, _mouse_data())
            assert False, "Expected suppress_event() to be raised on Middle UP"
        except _FakeSuppress:
            pass
        assert signals == [("start",), ("stop",)]
        assert mgr.state_machine.is_recording is False
        assert mock_listener.suppress_event.call_count == 2

    def test_mouse_side_buttons_x1_and_x2_suppression(self):
        mgr, signals = self._make_manager(
            {
                "primary_trigger": "mouse:x1",
                "secondary_trigger": "mouse:x2",
                "trigger_mode": "hold",
                "suppress_trigger_input": True,
            }
        )

        # X1 press & release suppressed and triggers start/stop
        assert mgr.process_win32_mouse_event(WM_XBUTTONDOWN, _mouse_data(XBUTTON1), now=1.0) is True
        assert mgr.process_win32_mouse_event(WM_XBUTTONUP, _mouse_data(XBUTTON1), now=1.5) is True
        assert signals == [("start",), ("stop",)]

        # X2 press & release suppressed and triggers start/stop
        assert mgr.process_win32_mouse_event(WM_XBUTTONDOWN, _mouse_data(XBUTTON2), now=2.0) is True
        assert mgr.process_win32_mouse_event(WM_XBUTTONUP, _mouse_data(XBUTTON2), now=2.5) is True
        assert signals == [("start",), ("stop",), ("start",), ("stop",)]

        # Unbound Middle click is NOT suppressed and does NOT trigger
        assert mgr.process_win32_mouse_event(WM_MBUTTONDOWN, _mouse_data(), now=3.0) is False
        assert mgr.process_win32_mouse_event(WM_MBUTTONUP, _mouse_data(), now=3.1) is False
        assert len(signals) == 4

    def test_left_and_right_mouse_buttons_never_bound_or_suppressed(self):
        mgr, signals = self._make_manager(
            {
                "primary_trigger": "mouse:left",
                "secondary_trigger": "mouse:right",
                "suppress_trigger_input": True,
            }
        )
        assert mgr.primary_trigger is None
        assert mgr.secondary_trigger is None

        assert mgr.process_win32_mouse_event(WM_LBUTTONDOWN, _mouse_data()) is False
        assert mgr.process_win32_mouse_event(WM_LBUTTONUP, _mouse_data()) is False
        assert mgr.process_win32_mouse_event(WM_RBUTTONDOWN, _mouse_data()) is False
        assert mgr.process_win32_mouse_event(WM_RBUTTONUP, _mouse_data()) is False
        assert signals == []

    def test_suppress_trigger_input_false_triggers_without_suppressing(self):
        mgr, signals = self._make_manager(
            {
                "primary_trigger": "mouse:middle",
                "trigger_mode": "hold",
                "suppress_trigger_input": False,
            }
        )
        mock_listener = MagicMock()
        mgr._mouse_listener = mock_listener

        mgr._mouse_win32_event_filter(WM_MBUTTONDOWN, _mouse_data())
        mgr._mouse_win32_event_filter(WM_MBUTTONUP, _mouse_data())

        assert mock_listener.suppress_event.call_count == 0
        assert signals == [("start",), ("stop",)]

    def test_keyboard_combo_suppression_avoids_stuck_modifiers(self):
        mgr, signals = self._make_manager(
            {
                "secondary_trigger": "key:ctrl+shift+space",
                "trigger_mode": "hold",
                "suppress_trigger_input": True,
            }
        )

        # Ctrl and Shift DOWN are passed through to OS
        assert mgr.process_win32_keyboard_event(WM_KEYDOWN, _key_data(VK_LCONTROL), now=1.0) is False
        assert mgr.process_win32_keyboard_event(WM_KEYDOWN, _key_data(VK_LSHIFT), now=1.05) is False
        assert signals == []

        # Space DOWN completes combo -> triggers AND suppresses Space
        assert mgr.process_win32_keyboard_event(WM_KEYDOWN, _key_data(VK_SPACE), now=1.10) is True
        assert signals == [("start",)]

        # Space key-repeat -> still suppressed, no duplicate start
        assert mgr.process_win32_keyboard_event(WM_KEYDOWN, _key_data(VK_SPACE), now=1.20) is True
        assert signals == [("start",)]

        # User releases Ctrl FIRST -> Ctrl UP MUST NOT be suppressed (no stuck Ctrl!),
        # and chord release stops recording!
        assert mgr.process_win32_keyboard_event(WM_KEYUP, _key_data(VK_LCONTROL), now=1.60) is False
        assert signals == [("start",), ("stop",)]

        # User releases Space AFTER Ctrl -> Space UP MUST STILL be suppressed to match Space DOWN!
        assert mgr.process_win32_keyboard_event(WM_KEYUP, _key_data(VK_SPACE), now=1.65) is True
        # Shift UP passed through
        assert mgr.process_win32_keyboard_event(WM_KEYUP, _key_data(VK_LSHIFT), now=1.70) is False
        assert signals == [("start",), ("stop",)]

    def test_single_side_modifier_key_trigger_syskeydown(self):
        mgr, signals = self._make_manager(
            {
                "primary_trigger": "key:alt_r",
                "trigger_mode": "hybrid",
                "suppress_trigger_input": True,
            }
        )

        # Windows sends WM_SYSKEYDOWN / WM_SYSKEYUP for Alt keys
        assert mgr.process_win32_keyboard_event(WM_SYSKEYDOWN, _key_data(VK_RMENU), now=1.0) is True
        assert signals == [("start",)]

        assert mgr.process_win32_keyboard_event(WM_SYSKEYUP, _key_data(VK_RMENU), now=1.5) is True
        assert signals == [("start",), ("stop",)]

        # Left Alt must NOT trigger alt_r
        assert mgr.process_win32_keyboard_event(WM_SYSKEYDOWN, _key_data(VK_LMENU), now=2.0) is False
        assert mgr.process_win32_keyboard_event(WM_SYSKEYUP, _key_data(VK_LMENU), now=2.1) is False
        assert signals == [("start",), ("stop",)]

    def test_modifier_only_chord_ctrl_win(self):
        mgr, signals = self._make_manager(
            {
                "primary_trigger": "key:ctrl+win",
                "trigger_mode": "hold",
                "suppress_trigger_input": True,
            }
        )
        assert mgr.process_win32_keyboard_event(WM_KEYDOWN, _key_data(VK_LCONTROL), now=1.0) is False
        assert mgr.process_win32_keyboard_event(WM_KEYDOWN, _key_data(VK_LWIN), now=1.05) is True
        assert signals == [("start",)]

        assert mgr.process_win32_keyboard_event(WM_KEYUP, _key_data(VK_LWIN), now=1.50) is True
        assert mgr.process_win32_keyboard_event(WM_KEYUP, _key_data(VK_LCONTROL), now=1.55) is False
        assert signals == [("start",), ("stop",)]

    def test_preferences_hotkey_and_repeat_dedup(self):
        mgr, signals = self._make_manager(
            {
                "primary_trigger": "mouse:middle",
                "preferences_hotkey": "key:ctrl+alt+comma",
                "suppress_trigger_input": True,
            }
        )
        assert mgr.process_win32_keyboard_event(WM_KEYDOWN, _key_data(VK_LCONTROL), now=1.0) is False
        assert mgr.process_win32_keyboard_event(WM_SYSKEYDOWN, _key_data(VK_LMENU), now=1.05) is False
        assert mgr.process_win32_keyboard_event(WM_SYSKEYDOWN, _key_data(VK_COMMA), now=1.10) is True
        # Repeat while held should be suppressed and NOT re-emit
        assert mgr.process_win32_keyboard_event(WM_SYSKEYDOWN, _key_data(VK_COMMA), now=1.20) is True
        assert signals == [("prefs",)]

        assert mgr.process_win32_keyboard_event(WM_SYSKEYUP, _key_data(VK_COMMA), now=1.25) is True
        assert mgr.process_win32_keyboard_event(WM_KEYUP, _key_data(VK_LMENU), now=1.30) is False
        assert mgr.process_win32_keyboard_event(WM_KEYUP, _key_data(VK_LCONTROL), now=1.35) is False

    def test_capture_mode_mouse_and_left_right_ignored(self):
        mgr, signals = self._make_manager(
            {
                "primary_trigger": "mouse:middle",
                "trigger_mode": "hold",
            }
        )
        mgr.begin_capture(allow_mouse=True)
        assert mgr.is_capturing is True

        # Left and Right clicks are ignored (do NOT cancel, bind, or suppress)
        assert mgr.process_win32_mouse_event(WM_LBUTTONDOWN, _mouse_data()) is False
        assert mgr.process_win32_mouse_event(WM_LBUTTONUP, _mouse_data()) is False
        assert mgr.process_win32_mouse_event(WM_RBUTTONDOWN, _mouse_data()) is False
        assert mgr.process_win32_mouse_event(WM_RBUTTONUP, _mouse_data()) is False
        assert mgr.is_capturing is True
        assert signals == []

        # X1 button captured, suppressed on both DOWN and UP, normal triggers paused
        assert mgr.process_win32_mouse_event(WM_XBUTTONDOWN, _mouse_data(XBUTTON1)) is True
        assert mgr.is_capturing is False
        assert signals == [("captured", "mouse:x1")]
        assert mgr.process_win32_mouse_event(WM_XBUTTONUP, _mouse_data(XBUTTON1)) is True
        assert signals == [("captured", "mouse:x1")]

    def test_capture_mode_allow_mouse_false_ignores_mouse_buttons(self):
        mgr, signals = self._make_manager({"primary_trigger": "mouse:middle"})
        mgr.begin_capture(allow_mouse=False)

        assert mgr.process_win32_mouse_event(WM_MBUTTONDOWN, _mouse_data()) is False
        assert mgr.process_win32_mouse_event(WM_MBUTTONUP, _mouse_data()) is False
        assert mgr.is_capturing is True
        assert signals == []

        # Esc cancels capture
        assert mgr.process_win32_keyboard_event(WM_KEYDOWN, _key_data(VK_ESC)) is True
        assert mgr.process_win32_keyboard_event(WM_KEYUP, _key_data(VK_ESC)) is True
        assert mgr.is_capturing is False
        assert signals == [("cancelled",)]

    def test_capture_mode_keyboard_combo_and_single_modifier(self):
        mgr, signals = self._make_manager({})

        # 1. Capture Ctrl+Shift+Space
        mgr.begin_capture(allow_mouse=True)
        assert mgr.process_win32_keyboard_event(WM_KEYDOWN, _key_data(VK_LCONTROL)) is True
        assert mgr.process_win32_keyboard_event(WM_KEYDOWN, _key_data(VK_LSHIFT)) is True
        assert mgr.is_capturing is True
        assert mgr.process_win32_keyboard_event(WM_KEYDOWN, _key_data(VK_SPACE)) is True
        assert mgr.is_capturing is False
        assert signals == [("captured", "key:ctrl+shift+space")]
        # Paired releases suppressed cleanly
        assert mgr.process_win32_keyboard_event(WM_KEYUP, _key_data(VK_SPACE)) is True
        assert mgr.process_win32_keyboard_event(WM_KEYUP, _key_data(VK_LSHIFT)) is True
        assert mgr.process_win32_keyboard_event(WM_KEYUP, _key_data(VK_LCONTROL)) is True

        # 2. Capture single modifier key (Right Alt) on release
        signals.clear()
        mgr.begin_capture(allow_mouse=True)
        assert mgr.process_win32_keyboard_event(WM_SYSKEYDOWN, _key_data(VK_RMENU)) is True
        assert mgr.is_capturing is True
        assert mgr.process_win32_keyboard_event(WM_SYSKEYUP, _key_data(VK_RMENU)) is True
        assert mgr.is_capturing is False
        assert signals == [("captured", "key:alt_r")]

        # 3. Capture single regular key (F8) on keydown
        signals.clear()
        mgr.begin_capture(allow_mouse=True)
        assert mgr.process_win32_keyboard_event(WM_KEYDOWN, _key_data(VK_F8)) is True
        assert mgr.is_capturing is False
        assert signals == [("captured", "key:f8")]
        assert mgr.process_win32_keyboard_event(WM_KEYUP, _key_data(VK_F8)) is True

    def test_reload_config_and_notify_external_stop(self):
        mgr, signals = self._make_manager(
            {
                "primary_trigger": "mouse:middle",
                "trigger_mode": "toggle",
                "suppress_trigger_input": True,
            }
        )

        # Start locked toggle recording
        mgr.process_win32_mouse_event(WM_MBUTTONDOWN, _mouse_data(), now=1.0)
        mgr.process_win32_mouse_event(WM_MBUTTONUP, _mouse_data(), now=1.1)
        assert mgr.state_machine.is_recording is True
        assert mgr.state_machine.is_locked is True
        assert signals == [("start",), ("lock", True)]

        # External stop (e.g. user clicked X on pill) resets state & clears lock UI
        mgr.notify_external_stop()
        assert mgr.state_machine.is_recording is False
        assert mgr.state_machine.is_locked is False
        assert signals == [("start",), ("lock", True), ("lock", False)]

        # Reload config to hold mode + F8
        signals.clear()
        mgr.reload_config(
            {
                "primary_trigger": "key:f8",
                "secondary_trigger": None,
                "trigger_mode": "hold",
                "suppress_trigger_input": True,
                "preferences_hotkey": "key:ctrl+alt+comma",
            }
        )
        assert mgr.primary_trigger == "key:f8"
        assert mgr.trigger_mode == "hold"

        # Old middle trigger no longer fires
        assert mgr.process_win32_mouse_event(WM_MBUTTONDOWN, _mouse_data(), now=2.0) is False
        assert signals == []

        # New F8 trigger works
        assert mgr.process_win32_keyboard_event(WM_KEYDOWN, _key_data(VK_F8), now=2.5) is True
        assert mgr.process_win32_keyboard_event(WM_KEYUP, _key_data(VK_F8), now=3.0) is True
        assert signals == [("start",), ("stop",)]

    def test_keyboard_win32_event_filter_invokes_suppress_event(self):
        mgr, signals = self._make_manager(
            {
                "primary_trigger": "key:ctrl+shift+space",
                "preferences_hotkey": "key:ctrl+alt+comma",
                "trigger_mode": "hold",
                "suppress_trigger_input": True,
            }
        )

        class _FakeSuppress(Exception):
            pass

        mock_kb = MagicMock()
        mock_kb.suppress_event.side_effect = _FakeSuppress()
        mgr._keyboard_listener = mock_kb

        # Modifiers pass through
        mgr._keyboard_win32_event_filter(WM_KEYDOWN, _key_data(VK_LCONTROL))
        mgr._keyboard_win32_event_filter(WM_KEYDOWN, _key_data(VK_LSHIFT))
        assert mock_kb.suppress_event.call_count == 0

        # Space triggers AND suppresses via listener.suppress_event()
        try:
            mgr._keyboard_win32_event_filter(WM_KEYDOWN, _key_data(VK_SPACE))
            assert False, "Expected suppress_event() on bound combo DOWN"
        except _FakeSuppress:
            pass
        assert signals == [("start",)]

        # Space UP also suppresses AND stops recording
        try:
            mgr._keyboard_win32_event_filter(WM_KEYUP, _key_data(VK_SPACE))
            assert False, "Expected suppress_event() on bound combo UP"
        except _FakeSuppress:
            pass
        assert signals == [("start",), ("stop",)]
        assert mock_kb.suppress_event.call_count == 2

    def test_capture_modifier_only_chord_and_programmatic_cancel(self):
        mgr, signals = self._make_manager({})

        # Capture Ctrl+Win on release
        mgr.begin_capture(allow_mouse=True)
        assert mgr.process_win32_keyboard_event(WM_KEYDOWN, _key_data(VK_LCONTROL)) is True
        assert mgr.process_win32_keyboard_event(WM_KEYDOWN, _key_data(VK_LWIN)) is True
        assert mgr.is_capturing is True
        assert mgr.process_win32_keyboard_event(WM_KEYUP, _key_data(VK_LWIN)) is True
        assert mgr.is_capturing is False
        assert mgr.process_win32_keyboard_event(WM_KEYUP, _key_data(VK_LCONTROL)) is True
        assert signals == [("captured", "key:ctrl+win")]

        # Programmatic cancel_capture emits once and is idempotent
        signals.clear()
        mgr.begin_capture(allow_mouse=True)
        mgr.cancel_capture()
        mgr.cancel_capture()
        assert mgr.is_capturing is False
        assert signals == [("cancelled",)]

    def test_hybrid_double_tap_via_mouse_x1_through_manager(self):
        mgr, signals = self._make_manager(
            {
                "primary_trigger": "mouse:x1",
                "trigger_mode": "hybrid",
                "suppress_trigger_input": True,
            }
        )
        # Quick tap 1
        assert mgr.process_win32_mouse_event(WM_XBUTTONDOWN, _mouse_data(XBUTTON1), now=5.00) is True
        assert mgr.process_win32_mouse_event(WM_XBUTTONUP, _mouse_data(XBUTTON1), now=5.10) is True
        # Quick tap 2 -> locks Hands-Free
        assert mgr.process_win32_mouse_event(WM_XBUTTONDOWN, _mouse_data(XBUTTON1), now=5.25) is True
        assert mgr.process_win32_mouse_event(WM_XBUTTONUP, _mouse_data(XBUTTON1), now=5.35) is True
        assert mgr.state_machine.is_recording is True
        assert mgr.state_machine.is_locked is True
        # Tap 3 -> unlocks & stops
        assert mgr.process_win32_mouse_event(WM_XBUTTONDOWN, _mouse_data(XBUTTON1), now=9.00) is True
        assert mgr.process_win32_mouse_event(WM_XBUTTONUP, _mouse_data(XBUTTON1), now=9.10) is True
        assert mgr.state_machine.is_recording is False
        assert mgr.state_machine.is_locked is False
        assert signals == [
            ("start",),
            ("stop",),
            ("start",),
            ("lock", True),
            ("lock", False),
            ("stop",),
        ]
