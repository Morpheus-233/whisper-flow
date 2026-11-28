"""
Global input trigger engine for Whisper Flow.

Supports:
- Safe mouse triggers (Middle, Side Back X1, Side Forward X2) with system-wide suppression
- Keyboard single-key, side-specific modifier, modifier-only chord, and modifier+key combos
- Deterministic Wispr-Flow-style TriggerStateMachine ("hybrid", "hold", "toggle")
- Interactive key/mouse binding capture mode with Esc cancellation and Left/Right click safety
- Global preferences shortcut (e.g. Ctrl+Alt+,)

Win32 hook design note:
In pynput's Windows listeners (WH_MOUSE_LL / WH_KEYBOARD_LL), calling
`listener.suppress_event()` inside `win32_event_filter` raises
`SystemHook.SuppressException`, which immediately unwinds before `on_click`,
`on_press`, or `on_release` are dispatched and returns `1` from the hook
procedure to block OS/app propagation. Therefore, on Windows we evaluate all
matching, state transitions, and capture logic directly inside the Win32 event
filters BEFORE invoking `suppress_event()`, guaranteeing both reliable press/
release delivery to Whisper Flow and complete DOWN+UP suppression from other
applications.
"""

from __future__ import annotations

import sys
import threading
import time
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, Signal

# ---------------------------------------------------------------------------
# Binding Validation & Human-Readable Formatting
# ---------------------------------------------------------------------------

UNSAFE_BINDINGS = frozenset({"mouse:left", "mouse:right"})

VALID_MOUSE_BINDINGS = frozenset({"mouse:middle", "mouse:x1", "mouse:x2"})

GENERIC_MODIFIERS = ("ctrl", "alt", "shift", "win")
GENERIC_MODIFIER_SET = frozenset(GENERIC_MODIFIERS)

SIDE_MODIFIER_TO_GENERIC = {
    "ctrl_l": "ctrl",
    "ctrl_r": "ctrl",
    "alt_l": "alt",
    "alt_r": "alt",
    "shift_l": "shift",
    "shift_r": "shift",
    "win_l": "win",
    "win_r": "win",
}

ALL_MODIFIER_NAMES = GENERIC_MODIFIER_SET | frozenset(SIDE_MODIFIER_TO_GENERIC.keys())

_NAMED_KEYS = frozenset(
    {
        # Side-specific modifiers (allowed as standalone or with other modifiers)
        "alt_l",
        "alt_r",
        "ctrl_l",
        "ctrl_r",
        "shift_l",
        "shift_r",
        "win_l",
        "win_r",
        # Navigation & editing
        "space",
        "tab",
        "enter",
        "backspace",
        "delete",
        "insert",
        "home",
        "end",
        "page_up",
        "page_down",
        "up",
        "down",
        "left",
        "right",
        # Locks & system
        "caps_lock",
        "num_lock",
        "scroll_lock",
        "pause",
        "print_screen",
        "menu",
        # Punctuation
        "comma",
        "period",
        "slash",
        "backslash",
        "semicolon",
        "apostrophe",
        "grave",
        "minus",
        "equal",
        "bracket_left",
        "bracket_right",
        # Function keys f1..f24
        *(f"f{i}" for i in range(1, 25)),
    }
)

_SINGLE_ALNUM_KEYS = frozenset(
    [chr(c) for c in range(ord("a"), ord("z") + 1)]
    + [chr(c) for c in range(ord("0"), ord("9") + 1)]
)

VALID_KEYBOARD_KEYS = _NAMED_KEYS | _SINGLE_ALNUM_KEYS

_MOUSE_LABELS = {
    "mouse:middle": "Mouse Button 3 (Middle)",
    "mouse:x1": "Mouse Button 4 (Back)",
    "mouse:x2": "Mouse Button 5 (Forward)",
}

_KEY_LABELS = {
    "ctrl": "Ctrl",
    "alt": "Alt",
    "shift": "Shift",
    "win": "Win",
    "alt_l": "Left Alt",
    "alt_r": "Right Alt",
    "ctrl_l": "Left Ctrl",
    "ctrl_r": "Right Ctrl",
    "shift_l": "Left Shift",
    "shift_r": "Right Shift",
    "win_l": "Left Win",
    "win_r": "Right Win",
    "space": "Space",
    "comma": ",",
    "period": ".",
    "slash": "/",
    "backslash": "\\",
    "semicolon": ";",
    "apostrophe": "'",
    "grave": "`",
    "minus": "-",
    "equal": "=",
    "bracket_left": "[",
    "bracket_right": "]",
    "caps_lock": "Caps Lock",
    "num_lock": "Num Lock",
    "scroll_lock": "Scroll Lock",
    "tab": "Tab",
    "enter": "Enter",
    "backspace": "Backspace",
    "delete": "Delete",
    "insert": "Insert",
    "home": "Home",
    "end": "End",
    "page_up": "Page Up",
    "page_down": "Page Down",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "pause": "Pause",
    "print_screen": "Print Screen",
    "menu": "Menu",
    **{f"f{i}": f"F{i}" for i in range(1, 25)},
}


def _parse_keyboard_binding(
    binding: str,
) -> Optional[tuple[frozenset[str], Optional[str]]]:
    """Parses a `key:...` string into `(required_generic_modifiers, primary_key)`.

    Returns `None` if malformed.
    """
    if not isinstance(binding, str) or binding != binding.strip():
        return None
    lower = binding.lower()
    if not lower.startswith("key:"):
        return None

    body = lower[4:]
    if not body:
        return None

    parts = body.split("+")
    if any(not p or p != p.strip() or " " in p for p in parts):
        return None

    # Disallow duplicate tokens
    if len(set(parts)) != len(parts):
        return None

    required_mods: set[str] = set()
    primary_keys: list[str] = []

    for part in parts:
        if part in GENERIC_MODIFIER_SET:
            required_mods.add(part)
        elif part in VALID_KEYBOARD_KEYS:
            primary_keys.append(part)
        else:
            return None

    # At most one non-generic-modifier key
    if len(primary_keys) > 1:
        return None

    primary_key = primary_keys[0] if primary_keys else None

    # Reject redundant modifier + same side-specific modifier (e.g. ctrl+ctrl_r)
    if primary_key in SIDE_MODIFIER_TO_GENERIC:
        if SIDE_MODIFIER_TO_GENERIC[primary_key] in required_mods:
            return None

    if not required_mods and primary_key is None:
        return None

    return frozenset(required_mods), primary_key


def is_valid_binding(binding: str | None) -> bool:
    """Validates a mouse or keyboard trigger binding string."""
    if not isinstance(binding, str) or not binding or binding != binding.strip():
        return False

    lower = binding.lower()
    if lower in UNSAFE_BINDINGS:
        return False

    if lower.startswith("mouse:"):
        return lower in VALID_MOUSE_BINDINGS

    if lower.startswith("key:"):
        return _parse_keyboard_binding(lower) is not None

    return False


def format_binding_label(binding: str | None) -> str:
    """Formats a trigger binding string into a clean human-readable UI label."""
    if not isinstance(binding, str) or not binding.strip():
        return "Not Bound"

    lower = binding.strip().lower()
    if not is_valid_binding(lower):
        return "Not Bound"

    if lower in _MOUSE_LABELS:
        return _MOUSE_LABELS[lower]

    parsed = _parse_keyboard_binding(lower)
    if parsed is None:
        return "Not Bound"

    required_mods, primary_key = parsed
    labels: list[str] = []
    for mod in GENERIC_MODIFIERS:
        if mod in required_mods:
            labels.append(_KEY_LABELS[mod])

    if primary_key is not None:
        if primary_key in _KEY_LABELS:
            labels.append(_KEY_LABELS[primary_key])
        elif len(primary_key) == 1:
            labels.append(primary_key.upper())
        else:
            labels.append(primary_key.replace("_", " ").title())

    return " + ".join(labels) if labels else "Not Bound"


# ---------------------------------------------------------------------------
# Pure Python Deterministic State Machine
# ---------------------------------------------------------------------------


class TriggerStateMachine:
    """Deterministic dictation trigger state machine with zero Win32 dependency.

    Modes:
      - ``"hybrid"`` (Wispr Flow):
          * Hold (>= hold_threshold_s): push-to-talk (stops on release).
          * Quick tap (< hold_threshold_s): stops on release and arms a double-tap
            window (double_tap_window_s).
          * Second press within double_tap_window_s: enters Hands-Free locked
            recording (stays recording on release).
          * Any press while locked: unlocks and stops recording; its release is
            ignored.
      - ``"hold"``: classic push-to-talk (press starts, release stops).
      - ``"toggle"``: tap to start locked recording, tap again to stop.
    """

    VALID_MODES = frozenset({"hybrid", "hold", "toggle"})

    def __init__(
        self,
        mode: str = "hybrid",
        hold_threshold_s: float = 0.30,
        double_tap_window_s: float = 0.38,
        on_start: Optional[Callable[[], None]] = None,
        on_stop: Optional[Callable[[], None]] = None,
        on_lock_changed: Optional[Callable[[bool], None]] = None,
    ) -> None:
        self._mode = mode if mode in self.VALID_MODES else "hybrid"
        self._hold_threshold_s = float(hold_threshold_s)
        self._double_tap_window_s = float(double_tap_window_s)
        self._on_start = on_start
        self._on_stop = on_stop
        self._on_lock_changed = on_lock_changed

        self._is_recording: bool = False
        self._is_locked: bool = False
        self._is_pressed: bool = False
        self._press_time: float = 0.0
        self._last_quick_tap_time: Optional[float] = None
        self._ignore_next_release: bool = False

    @property
    def is_recording(self) -> bool:
        return self._is_recording

    @property
    def is_locked(self) -> bool:
        return self._is_locked

    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> None:
        self._mode = mode if mode in self.VALID_MODES else "hybrid"
        self._last_quick_tap_time = None

    def reset(self) -> None:
        self._is_recording = False
        self._is_locked = False
        self._is_pressed = False
        self._press_time = 0.0
        self._last_quick_tap_time = None
        self._ignore_next_release = False

    def _emit_start(self) -> None:
        if self._on_start is not None:
            self._on_start()

    def _emit_stop(self) -> None:
        if self._on_stop is not None:
            self._on_stop()

    def _emit_lock(self, locked: bool) -> None:
        if self._on_lock_changed is not None:
            self._on_lock_changed(locked)

    def on_press(self, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else float(now)

        # Ignore OS auto-repeat while physical trigger is already held
        if self._is_pressed:
            return
        self._is_pressed = True

        if self._mode == "hold":
            if not self._is_recording:
                self._is_recording = True
                self._is_locked = False
                self._press_time = ts
                self._emit_start()
            return

        if self._mode == "toggle":
            if not self._is_recording:
                self._is_recording = True
                self._is_locked = True
                self._press_time = ts
                self._emit_start()
                self._emit_lock(True)
            else:
                self._is_recording = False
                self._is_locked = False
                self._emit_lock(False)
                self._emit_stop()
            return

        # "hybrid" mode (Wispr Flow)
        if self._is_locked:
            self._is_locked = False
            self._is_recording = False
            self._last_quick_tap_time = None
            self._ignore_next_release = True
            self._emit_lock(False)
            self._emit_stop()
            return

        if not self._is_recording:
            if (
                self._last_quick_tap_time is not None
                and (ts - self._last_quick_tap_time) <= self._double_tap_window_s
            ):
                self._is_recording = True
                self._is_locked = True
                self._last_quick_tap_time = None
                self._press_time = ts
                self._emit_start()
                self._emit_lock(True)
            else:
                self._is_recording = True
                self._is_locked = False
                self._press_time = ts
                self._emit_start()

    def on_release(self, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else float(now)

        if not self._is_pressed:
            return
        self._is_pressed = False

        if self._mode == "hold":
            if self._is_recording:
                self._is_recording = False
                self._is_locked = False
                self._emit_stop()
            return

        if self._mode == "toggle":
            # Physical release only; recording state changes solely on press
            return

        # "hybrid" mode
        if self._ignore_next_release:
            self._ignore_next_release = False
            return

        if self._is_locked:
            # Stay recording hands-free!
            return

        if self._is_recording:
            held = ts - self._press_time
            if held < self._hold_threshold_s:
                self._last_quick_tap_time = ts
            else:
                self._last_quick_tap_time = None
            self._is_recording = False
            self._emit_stop()


# ---------------------------------------------------------------------------
# Win32 Constants & Virtual Key Mapping
# ---------------------------------------------------------------------------

WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_XBUTTONDOWN = 0x020B
WM_XBUTTONUP = 0x020C

XBUTTON1 = 1
XBUTTON2 = 2

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105

_KEY_PRESS_MSGS = frozenset({WM_KEYDOWN, WM_SYSKEYDOWN})
_KEY_RELEASE_MSGS = frozenset({WM_KEYUP, WM_SYSKEYUP})

VK_TO_KEY_NAME: dict[int, str] = {
    0x08: "backspace",
    0x09: "tab",
    0x0D: "enter",
    0x10: "shift",
    0x11: "ctrl",
    0x12: "alt",
    0x13: "pause",
    0x14: "caps_lock",
    0x1B: "esc",
    0x20: "space",
    0x21: "page_up",
    0x22: "page_down",
    0x23: "end",
    0x24: "home",
    0x25: "left",
    0x26: "up",
    0x27: "right",
    0x28: "down",
    0x2C: "print_screen",
    0x2D: "insert",
    0x2E: "delete",
    0x5B: "win_l",
    0x5C: "win_r",
    0x5D: "menu",
    0x90: "num_lock",
    0x91: "scroll_lock",
    0xA0: "shift_l",
    0xA1: "shift_r",
    0xA2: "ctrl_l",
    0xA3: "ctrl_r",
    0xA4: "alt_l",
    0xA5: "alt_r",
    0xBA: "semicolon",
    0xBB: "equal",
    0xBC: "comma",
    0xBD: "minus",
    0xBE: "period",
    0xBF: "slash",
    0xC0: "grave",
    0xDB: "bracket_left",
    0xDC: "backslash",
    0xDD: "bracket_right",
    0xDE: "apostrophe",
    # Digits 0-9
    **{0x30 + i: str(i) for i in range(10)},
    # Letters a-z
    **{0x41 + i: chr(ord("a") + i) for i in range(26)},
    # Function keys F1-F24
    **{0x70 + i: f"f{i + 1}" for i in range(24)},
}


def _decode_win32_mouse_event(msg: int, data: Any) -> Optional[tuple[str, bool]]:
    """Decodes a Win32 `WH_MOUSE_LL` message into `(binding, is_press)` or `None`."""
    if msg == WM_LBUTTONDOWN:
        return ("mouse:left", True)
    if msg == WM_LBUTTONUP:
        return ("mouse:left", False)
    if msg == WM_RBUTTONDOWN:
        return ("mouse:right", True)
    if msg == WM_RBUTTONUP:
        return ("mouse:right", False)
    if msg == WM_MBUTTONDOWN:
        return ("mouse:middle", True)
    if msg == WM_MBUTTONUP:
        return ("mouse:middle", False)
    if msg in (WM_XBUTTONDOWN, WM_XBUTTONUP):
        mouse_data = getattr(data, "mouseData", 0)
        xbutton = (int(mouse_data) >> 16) & 0xFFFF
        is_press = msg == WM_XBUTTONDOWN
        if xbutton == XBUTTON1:
            return ("mouse:x1", is_press)
        if xbutton == XBUTTON2:
            return ("mouse:x2", is_press)
    return None


def _key_to_generic_modifier(key_name: str) -> Optional[str]:
    if key_name in GENERIC_MODIFIER_SET:
        return key_name
    return SIDE_MODIFIER_TO_GENERIC.get(key_name)


# ---------------------------------------------------------------------------
# InputTriggerManager (QObject)
# ---------------------------------------------------------------------------


class InputTriggerManager(QObject):
    """Global mouse + keyboard trigger & shortcut manager for Whisper Flow."""

    start_recording_requested = Signal()
    stop_recording_requested = Signal()
    cancel_recording_requested = Signal()
    hands_free_lock_changed = Signal(bool)
    open_preferences_requested = Signal()
    binding_captured = Signal(str)
    capture_cancelled = Signal()

    def __init__(self, config: dict, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._lock = threading.RLock()
        self._pending_emissions: list[tuple[str, Any]] = []

        self._primary_trigger: Optional[str] = None
        self._secondary_trigger: Optional[str] = None
        self._preferences_hotkey: Optional[str] = None
        self._suppress_trigger_input: bool = True

        # Pre-parsed keyboard bindings: binding_str -> (required_mods, primary_key)
        self._keyboard_trigger_specs: dict[str, tuple[frozenset[str], Optional[str]]] = {}
        self._mouse_triggers: set[str] = set()
        self._preferences_spec: Optional[tuple[frozenset[str], Optional[str]]] = None

        # State machine (callbacks enqueue emissions to flush outside self._lock)
        self._state_machine = TriggerStateMachine(
            mode="hybrid",
            on_start=lambda: self._pending_emissions.append(("start", None)),
            on_stop=lambda: self._pending_emissions.append(("stop", None)),
            on_lock_changed=lambda locked: self._pending_emissions.append(("lock", locked)),
        )

        # Live physical input tracking
        self._pressed_keys: set[str] = set()
        self._active_trigger: Optional[str] = None
        self._prefs_hotkey_active: bool = False
        self._suppressed_vks: set[int] = set()
        self._suppressed_mouse_buttons: set[str] = set()

        # Capture mode state
        self._capturing: bool = False
        self._capture_allow_mouse: bool = True
        self._capture_modifiers_down: list[str] = []
        self._capture_saw_non_modifier: bool = False

        # Background pynput listeners
        self._mouse_listener: Any = None
        self._keyboard_listener: Any = None
        self._running: bool = False

        self.reload_config(config or {})

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running

    @property
    def is_capturing(self) -> bool:
        with self._lock:
            return self._capturing

    @property
    def primary_trigger(self) -> Optional[str]:
        with self._lock:
            return self._primary_trigger

    @property
    def secondary_trigger(self) -> Optional[str]:
        with self._lock:
            return self._secondary_trigger

    @property
    def preferences_hotkey(self) -> Optional[str]:
        with self._lock:
            return self._preferences_hotkey

    @property
    def trigger_mode(self) -> str:
        with self._lock:
            return self._state_machine.mode

    @property
    def suppress_trigger_input(self) -> bool:
        with self._lock:
            return self._suppress_trigger_input

    @property
    def state_machine(self) -> TriggerStateMachine:
        return self._state_machine

    # ------------------------------------------------------------------
    # Lifecycle & Configuration
    # ------------------------------------------------------------------

    def reload_config(self, config: dict) -> None:
        """Applies updated trigger bindings, mode, suppression, and preferences hotkey."""
        cfg = config or {}
        emissions: list[tuple[str, Any]] = []

        with self._lock:
            primary = cfg.get("primary_trigger")
            secondary = cfg.get("secondary_trigger")
            prefs = cfg.get("preferences_hotkey")
            mode = cfg.get("trigger_mode", "hybrid")
            suppress = cfg.get("suppress_trigger_input", True)

            self._primary_trigger = (
                primary.strip().lower() if is_valid_binding(primary) else None
            )
            self._secondary_trigger = (
                secondary.strip().lower() if is_valid_binding(secondary) else None
            )
            self._suppress_trigger_input = bool(suppress)
            self._state_machine.set_mode(mode if isinstance(mode, str) else "hybrid")

            # Rebuild parsed trigger lookup tables
            self._mouse_triggers.clear()
            self._keyboard_trigger_specs.clear()
            for trig in (self._primary_trigger, self._secondary_trigger):
                if not trig:
                    continue
                if trig.startswith("mouse:"):
                    self._mouse_triggers.add(trig)
                elif trig.startswith("key:"):
                    spec = _parse_keyboard_binding(trig)
                    if spec is not None:
                        self._keyboard_trigger_specs[trig] = spec

            # Preferences hotkey must be a valid keyboard binding
            if is_valid_binding(prefs) and str(prefs).strip().lower().startswith("key:"):
                self._preferences_hotkey = str(prefs).strip().lower()
                self._preferences_spec = _parse_keyboard_binding(self._preferences_hotkey)
            else:
                self._preferences_hotkey = None
                self._preferences_spec = None

            # If an active trigger was removed mid-press, cleanly release it
            valid_active = {self._primary_trigger, self._secondary_trigger}
            if self._active_trigger is not None and self._active_trigger not in valid_active:
                self._active_trigger = None
                self._state_machine.on_release()

            emissions = self._drain_pending_emissions()

        self._flush_emissions(emissions)

    def notify_external_stop(self) -> None:
        """Resets internal state when recording is stopped externally (e.g. pill X/checkmark)."""
        emissions: list[tuple[str, Any]] = []
        with self._lock:
            was_locked = self._state_machine.is_locked
            self._active_trigger = None
            self._state_machine.reset()
            if was_locked:
                emissions.append(("lock", False))
        self._flush_emissions(emissions)

    def begin_capture(self, allow_mouse: bool = True) -> None:
        """Enters interactive key/mouse capture mode, pausing normal trigger execution."""
        with self._lock:
            self._capturing = True
            self._capture_allow_mouse = bool(allow_mouse)
            self._capture_modifiers_down.clear()
            self._capture_saw_non_modifier = False

    def cancel_capture(self) -> None:
        """Cancels interactive capture mode if active."""
        should_emit = False
        with self._lock:
            if self._capturing:
                self._capturing = False
                self._capture_modifiers_down.clear()
                self._capture_saw_non_modifier = False
                should_emit = True
        if should_emit:
            self.capture_cancelled.emit()

    def start(self) -> None:
        """Starts global background mouse and keyboard hook listeners."""
        with self._lock:
            if self._running:
                return
            self._running = True

        try:
            from pynput import keyboard, mouse
        except Exception:
            with self._lock:
                self._running = False
            return

        if sys.platform == "win32":
            try:
                m_listener = mouse.Listener(
                    win32_event_filter=self._mouse_win32_event_filter
                )
                m_listener.daemon = True
                with self._lock:
                    self._mouse_listener = m_listener
                m_listener.start()
            except Exception:
                with self._lock:
                    self._mouse_listener = None

            try:
                k_listener = keyboard.Listener(
                    win32_event_filter=self._keyboard_win32_event_filter
                )
                k_listener.daemon = True
                with self._lock:
                    self._keyboard_listener = k_listener
                k_listener.start()
            except Exception:
                with self._lock:
                    self._keyboard_listener = None
        else:
            # Best-effort non-Windows fallback (no OS suppression)
            try:
                m_listener = mouse.Listener(on_click=self._on_fallback_mouse_click)
                m_listener.daemon = True
                with self._lock:
                    self._mouse_listener = m_listener
                m_listener.start()
            except Exception:
                with self._lock:
                    self._mouse_listener = None

            try:
                k_listener = keyboard.Listener(
                    on_press=self._on_fallback_key_press,
                    on_release=self._on_fallback_key_release,
                )
                k_listener.daemon = True
                with self._lock:
                    self._keyboard_listener = k_listener
                k_listener.start()
            except Exception:
                with self._lock:
                    self._keyboard_listener = None

    def stop(self) -> None:
        """Stops global background listeners and clears live input tracking."""
        with self._lock:
            m_listener = self._mouse_listener
            k_listener = self._keyboard_listener
            self._mouse_listener = None
            self._keyboard_listener = None
            self._running = False
            self._pressed_keys.clear()
            self._suppressed_vks.clear()
            self._suppressed_mouse_buttons.clear()
            self._active_trigger = None
            self._prefs_hotkey_active = False
            self._capturing = False
            self._capture_modifiers_down.clear()
            self._capture_saw_non_modifier = False

        for listener in (m_listener, k_listener):
            if listener is not None:
                try:
                    listener.stop()
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # Win32 Event Filters (Hook Thread)
    # ------------------------------------------------------------------

    def _mouse_win32_event_filter(self, msg: int, data: Any) -> bool:
        """pynput WH_MOUSE_LL event filter.

        Evaluates our logic FIRST so suppressed buttons still drive Whisper Flow,
        then calls `suppress_event()` outside the try/except so SuppressException
        propagates to SystemHook._handler and blocks OS/app propagation.
        """
        try:
            should_suppress = self.process_win32_mouse_event(msg, data)
        except Exception:
            should_suppress = False

        if should_suppress:
            listener = self._mouse_listener
            if listener is not None:
                listener.suppress_event()
        return False

    def _keyboard_win32_event_filter(self, msg: int, data: Any) -> bool:
        """pynput WH_KEYBOARD_LL event filter."""
        try:
            should_suppress = self.process_win32_keyboard_event(msg, data)
        except Exception:
            should_suppress = False

        if should_suppress:
            listener = self._keyboard_listener
            if listener is not None:
                listener.suppress_event()
        return False

    # ------------------------------------------------------------------
    # Core Event Processing (Directly Testable with Mocked Win32 Data)
    # ------------------------------------------------------------------

    def process_win32_mouse_event(
        self, msg: int, data: Any, now: Optional[float] = None
    ) -> bool:
        """Processes a Win32 mouse hook event.

        Returns True iff the event MUST be suppressed from Windows / other apps.
        """
        decoded = _decode_win32_mouse_event(msg, data)
        if decoded is None:
            return False

        button_binding, is_press = decoded
        return self._handle_mouse_button(button_binding, is_press, now=now)

    def process_win32_keyboard_event(
        self, msg: int, data: Any, now: Optional[float] = None
    ) -> bool:
        """Processes a Win32 keyboard hook event.

        Returns True iff the event MUST be suppressed from Windows / other apps.
        """
        if msg in _KEY_PRESS_MSGS:
            is_press = True
        elif msg in _KEY_RELEASE_MSGS:
            is_press = False
        else:
            return False

        vk = int(getattr(data, "vkCode", 0))
        key_name = VK_TO_KEY_NAME.get(vk)
        return self._handle_key_event(vk, key_name, is_press, now=now)

    # ------------------------------------------------------------------
    # Internal Event Matching & Capture State Machine
    # ------------------------------------------------------------------

    def _active_generic_modifiers(self, exclude_key: Optional[str] = None) -> frozenset[str]:
        mods: set[str] = set()
        for k in self._pressed_keys:
            if exclude_key is not None and k == exclude_key:
                continue
            g = _key_to_generic_modifier(k)
            if g is not None:
                mods.add(g)
        return frozenset(mods)

    def _matches_keyboard_spec(
        self,
        spec: tuple[frozenset[str], Optional[str]],
        trigger_key_name: Optional[str],
        *,
        on_press_event: bool,
    ) -> bool:
        required_mods, primary_key = spec
        if primary_key is not None:
            if on_press_event:
                if trigger_key_name != primary_key:
                    return False
                other_mods = self._active_generic_modifiers(exclude_key=primary_key)
                return other_mods == required_mods
            # Still held check
            if primary_key not in self._pressed_keys:
                return False
            other_mods = self._active_generic_modifiers(exclude_key=primary_key)
            return required_mods.issubset(other_mods)

        # Modifier-only chord (e.g. key:ctrl+win)
        active_mods = self._active_generic_modifiers()
        if on_press_event:
            if trigger_key_name is None:
                return False
            key_mod = _key_to_generic_modifier(trigger_key_name)
            if key_mod not in required_mods:
                return False
            # Ensure no non-modifier keys are pressed
            has_non_mod = any(_key_to_generic_modifier(k) is None for k in self._pressed_keys)
            if has_non_mod:
                return False
            return active_mods == required_mods
        return required_mods.issubset(active_mods)

    def _handle_mouse_button(
        self, button_binding: str, is_press: bool, now: Optional[float] = None
    ) -> bool:
        # Left and right clicks are ALWAYS unsafe to bind or suppress.
        if button_binding in UNSAFE_BINDINGS:
            return False

        emissions: list[tuple[str, Any]] = []
        should_suppress = False

        with self._lock:
            # Capture mode takes precedence
            if self._capturing:
                if is_press:
                    if self._capture_allow_mouse and button_binding in VALID_MOUSE_BINDINGS:
                        self._capturing = False
                        self._capture_modifiers_down.clear()
                        self._capture_saw_non_modifier = False
                        self._suppressed_mouse_buttons.add(button_binding)
                        emissions.append(("captured", button_binding))
                        should_suppress = True
                else:
                    if button_binding in self._suppressed_mouse_buttons:
                        self._suppressed_mouse_buttons.discard(button_binding)
                        should_suppress = True
            else:
                if is_press:
                    if button_binding in self._mouse_triggers:
                        if self._active_trigger is None or self._active_trigger == button_binding:
                            self._active_trigger = button_binding
                            self._state_machine.on_press(now=now)
                        if self._suppress_trigger_input:
                            self._suppressed_mouse_buttons.add(button_binding)
                            should_suppress = True
                else:
                    if self._active_trigger == button_binding:
                        self._active_trigger = None
                        self._state_machine.on_release(now=now)
                    if button_binding in self._suppressed_mouse_buttons:
                        self._suppressed_mouse_buttons.discard(button_binding)
                        should_suppress = True
                    elif button_binding in self._mouse_triggers and self._suppress_trigger_input:
                        should_suppress = True

            emissions.extend(self._drain_pending_emissions())

        self._flush_emissions(emissions)
        return should_suppress

    def _handle_key_event(
        self,
        vk: int,
        key_name: Optional[str],
        is_press: bool,
        now: Optional[float] = None,
    ) -> bool:
        emissions: list[tuple[str, Any]] = []
        should_suppress = False

        with self._lock:
            if key_name is not None:
                if is_press:
                    self._pressed_keys.add(key_name)
                else:
                    self._pressed_keys.discard(key_name)

            # ----------------------------------------------------------
            # Interactive Capture Mode
            # ----------------------------------------------------------
            if self._capturing:
                if is_press:
                    if key_name == "esc":
                        self._capturing = False
                        self._capture_modifiers_down.clear()
                        self._capture_saw_non_modifier = False
                        self._suppressed_vks.add(vk)
                        emissions.append(("cancelled", None))
                        should_suppress = True
                    elif key_name is not None:
                        mod_generic = _key_to_generic_modifier(key_name)
                        if mod_generic is not None:
                            if key_name not in self._capture_modifiers_down:
                                self._capture_modifiers_down.append(key_name)
                            self._suppressed_vks.add(vk)
                            should_suppress = True
                        elif key_name in VALID_KEYBOARD_KEYS:
                            # Capture modifier(s) + primary key immediately on keydown
                            held_generic = {
                                _key_to_generic_modifier(m)
                                for m in self._capture_modifiers_down
                            }
                            parts = [m for m in GENERIC_MODIFIERS if m in held_generic]
                            parts.append(key_name)
                            binding = f"key:{'+'.join(parts)}"
                            if is_valid_binding(binding):
                                self._capture_saw_non_modifier = True
                                self._capturing = False
                                self._capture_modifiers_down.clear()
                                self._suppressed_vks.add(vk)
                                emissions.append(("captured", binding))
                                should_suppress = True
                else:
                    # Key release during capture: support single modifier (e.g. Right Alt)
                    # or modifier-only chord (e.g. Ctrl+Win) on release.
                    if (
                        key_name is not None
                        and key_name in self._capture_modifiers_down
                        and not self._capture_saw_non_modifier
                    ):
                        unique_generics = {
                            _key_to_generic_modifier(m)
                            for m in self._capture_modifiers_down
                            if _key_to_generic_modifier(m) is not None
                        }
                        if len(self._capture_modifiers_down) == 1:
                            candidate = f"key:{self._capture_modifiers_down[0]}"
                        else:
                            ordered = [m for m in GENERIC_MODIFIERS if m in unique_generics]
                            candidate = f"key:{'+'.join(ordered)}"
                        if is_valid_binding(candidate):
                            self._capturing = False
                            self._capture_modifiers_down.clear()
                            emissions.append(("captured", candidate))

                    if key_name in self._capture_modifiers_down:
                        self._capture_modifiers_down.remove(key_name)
                    if vk in self._suppressed_vks:
                        self._suppressed_vks.discard(vk)
                        should_suppress = True

                emissions.extend(self._drain_pending_emissions())
                # Release lock and emit
            else:
                # ----------------------------------------------------------
                # Normal Mode (Triggers + Preferences Hotkey)
                # ----------------------------------------------------------
                if is_press:
                    # 0. Esc cancels active recording immediately without pasting
                    if key_name == "esc" and self._state_machine.is_recording:
                        was_locked = self._state_machine.is_locked
                        self._state_machine.reset()
                        self._active_trigger = None
                        if was_locked:
                            emissions.append(("lock", False))
                        emissions.append(("cancel_recording", None))
                        self._suppressed_vks.add(vk)
                        should_suppress = True

                    # 1. Check active trigger key-repeat first
                    if (
                        not should_suppress
                        and self._active_trigger is not None
                        and self._active_trigger in self._keyboard_trigger_specs
                    ):
                        active_spec = self._keyboard_trigger_specs[self._active_trigger]
                        if self._matches_keyboard_spec(
                            active_spec, key_name, on_press_event=True
                        ):
                            self._state_machine.on_press(now=now)
                            if self._suppress_trigger_input:
                                self._suppressed_vks.add(vk)
                                should_suppress = True
                        elif vk in self._suppressed_vks and self._suppress_trigger_input:
                            should_suppress = True

                    # 2. Check for new trigger match (only if no trigger currently held)
                    if not should_suppress and self._active_trigger is None:
                        for trig_binding, spec in self._keyboard_trigger_specs.items():
                            if self._matches_keyboard_spec(
                                spec, key_name, on_press_event=True
                            ):
                                self._active_trigger = trig_binding
                                self._state_machine.on_press(now=now)
                                if self._suppress_trigger_input:
                                    self._suppressed_vks.add(vk)
                                    should_suppress = True
                                break

                    # 3. Check preferences hotkey (e.g. Ctrl+Alt+,)
                    if (
                        not should_suppress
                        and self._preferences_spec is not None
                        and self._matches_keyboard_spec(
                            self._preferences_spec, key_name, on_press_event=True
                        )
                    ):
                        if not self._prefs_hotkey_active:
                            self._prefs_hotkey_active = True
                            emissions.append(("preferences", None))
                        if self._suppress_trigger_input:
                            self._suppressed_vks.add(vk)
                            should_suppress = True
                else:
                    # Key release in normal mode
                    if (
                        self._active_trigger is not None
                        and self._active_trigger in self._keyboard_trigger_specs
                    ):
                        active_spec = self._keyboard_trigger_specs[self._active_trigger]
                        if not self._matches_keyboard_spec(
                            active_spec, key_name, on_press_event=False
                        ):
                            self._active_trigger = None
                            self._state_machine.on_release(now=now)

                    if self._prefs_hotkey_active and self._preferences_spec is not None:
                        if not self._matches_keyboard_spec(
                            self._preferences_spec, key_name, on_press_event=False
                        ):
                            self._prefs_hotkey_active = False

                    # Suppress matching UP for every key whose DOWN we suppressed
                    if vk in self._suppressed_vks:
                        self._suppressed_vks.discard(vk)
                        should_suppress = True

                emissions.extend(self._drain_pending_emissions())

        self._flush_emissions(emissions)
        return should_suppress

    # ------------------------------------------------------------------
    # Non-Windows Fallback Callbacks
    # ------------------------------------------------------------------

    def _on_fallback_mouse_click(self, _x: int, _y: int, button: Any, pressed: bool) -> None:
        name = getattr(button, "name", "")
        mapping = {
            "left": "mouse:left",
            "right": "mouse:right",
            "middle": "mouse:middle",
            "x1": "mouse:x1",
            "x2": "mouse:x2",
        }
        binding = mapping.get(name)
        if binding:
            self._handle_mouse_button(binding, bool(pressed))

    def _fallback_key_to_name_and_vk(self, key: Any) -> tuple[int, Optional[str]]:
        vk = getattr(key, "vk", None)
        if vk is None:
            val = getattr(key, "value", None)
            vk = getattr(val, "vk", None)
        if isinstance(vk, int) and vk in VK_TO_KEY_NAME:
            return vk, VK_TO_KEY_NAME[vk]
        char = getattr(key, "char", None)
        if isinstance(char, str) and len(char) == 1:
            ch = char.lower()
            if ch in _SINGLE_ALNUM_KEYS:
                return ord(ch), ch
            punct = {
                ",": "comma",
                ".": "period",
                "/": "slash",
                "\\": "backslash",
                ";": "semicolon",
                "'": "apostrophe",
                "`": "grave",
                "-": "minus",
                "=": "equal",
                "[": "bracket_left",
                "]": "bracket_right",
            }
            if ch in punct:
                return ord(ch), punct[ch]
        name = getattr(key, "name", None)
        if isinstance(name, str):
            name = name.lower()
            if name == "cmd":
                name = "win_l"
            elif name == "cmd_r":
                name = "win_r"
            elif name == "alt_gr":
                name = "alt_r"
            if name in VALID_KEYBOARD_KEYS or name in GENERIC_MODIFIER_SET or name == "esc":
                return hash(name), name
        return 0, None

    def _on_fallback_key_press(self, key: Any) -> None:
        vk, key_name = self._fallback_key_to_name_and_vk(key)
        self._handle_key_event(vk, key_name, True)

    def _on_fallback_key_release(self, key: Any) -> None:
        vk, key_name = self._fallback_key_to_name_and_vk(key)
        self._handle_key_event(vk, key_name, False)

    # ------------------------------------------------------------------
    # Signal Flushing (Always Outside Lock)
    # ------------------------------------------------------------------

    def _drain_pending_emissions(self) -> list[tuple[str, Any]]:
        if not self._pending_emissions:
            return []
        drained = list(self._pending_emissions)
        self._pending_emissions.clear()
        return drained

    def _flush_emissions(self, emissions: list[tuple[str, Any]]) -> None:
        for kind, payload in emissions:
            if kind == "start":
                self.start_recording_requested.emit()
            elif kind == "stop":
                self.stop_recording_requested.emit()
            elif kind == "cancel_recording":
                self.cancel_recording_requested.emit()
            elif kind == "lock":
                self.hands_free_lock_changed.emit(bool(payload))
            elif kind == "preferences":
                self.open_preferences_requested.emit()
            elif kind == "captured":
                self.binding_captured.emit(str(payload))
            elif kind == "cancelled":
                self.capture_cancelled.emit()
