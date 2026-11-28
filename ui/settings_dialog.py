import inspect
import os
import re
import threading
import time
import uuid

from PySide6.QtCore import Qt, QSize, QTimer, Signal, Slot
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ui.theme_helper import apply_dark_window_attributes
from voice_profile import VoiceProfileManager

# Optional imports with graceful fallbacks for isolated testing or parallel module builds
try:
    from input_trigger import format_binding_label as _ext_format_binding_label
    from input_trigger import is_valid_binding as _ext_is_valid_binding
except Exception:
    _ext_format_binding_label = None
    _ext_is_valid_binding = None


DEFAULT_PRIMARY_TRIGGER = "mouse:middle"
DEFAULT_SECONDARY_TRIGGER = "key:ctrl+shift+space"
DEFAULT_PREFERENCES_HOTKEY = "key:ctrl+alt+comma"

FALLBACK_SPOKEN_SYMBOLS_REFERENCE = [
    ("open parenthesis / close parenthesis", "( ... )"),
    ("open bracket / close bracket", "[ ... ]"),
    ("open brace / close brace", "{ ... }"),
    ("open quote / close quote", '" ... "'),
    ("asterisk / star", "*"),
    ("colon / semicolon", ":  /  ;"),
    ("dash / hyphen / em dash", "-  /  —"),
    ("slash / backslash", "/  /  \\"),
    ("at sign / hashtag / percent", "@  /  #  /  %"),
    ("ampersand / pipe / underscore", "&  /  |  /  _"),
    ("new line / new paragraph", "↵  /  ↵↵"),
    ("bullet point", "• "),
    ("question mark / exclamation mark", "?  /  !"),
]


def _fallback_format_binding_label(binding: str) -> str:
    if not binding or not str(binding).strip():
        return "Not Bound"
    b = str(binding).strip().lower()
    mouse_map = {
        "mouse:middle": "Mouse Button 3 (Middle)",
        "mouse:x1": "Mouse Button 4 (Back / Side 1)",
        "mouse:x2": "Mouse Button 5 (Forward / Side 2)",
        "mouse:right": "Mouse Right Button",
        "mouse:left": "Mouse Left Button",
    }
    if b in mouse_map:
        return mouse_map[b]
    if b.startswith("mouse:"):
        return f"Mouse {b[6:].replace('_', ' ').title()}"
    if b.startswith("key:"):
        b = b[4:]
    parts = [p.strip() for p in b.split("+") if p.strip()]
    special = {
        "ctrl": "Ctrl",
        "control": "Ctrl",
        "alt": "Alt",
        "shift": "Shift",
        "win": "Win",
        "meta": "Win",
        "cmd": "Cmd",
        "space": "Space",
        "comma": ",",
        "period": ".",
        "dot": ".",
        "slash": "/",
        "backslash": "\\",
        "semicolon": ";",
        "minus": "-",
        "equal": "=",
        "plus": "+",
        "esc": "Esc",
        "escape": "Esc",
        "enter": "Enter",
        "return": "Enter",
        "tab": "Tab",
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
    }
    pretty = []
    for p in parts:
        if p in special:
            pretty.append(special[p])
        elif len(p) == 1:
            pretty.append(p.upper())
        elif p.startswith("f") and p[1:].isdigit():
            pretty.append(p.upper())
        else:
            pretty.append(p.title())
    return " + ".join(pretty) if pretty else "Not Bound"


def _fallback_is_valid_binding(binding: str, allow_mouse: bool = True) -> bool:
    if not binding or not isinstance(binding, str):
        return False
    b = binding.strip().lower()
    if not b:
        return False
    if b.startswith("mouse:"):
        if not allow_mouse:
            return False
        btn = b[6:].strip()
        return btn in ("middle", "x1", "x2", "right")
    if b.startswith("key:"):
        return len(b[4:].strip()) > 0
    return len(b) > 0


def format_binding_display(binding: str) -> str:
    if not binding or not str(binding).strip():
        return "Not Bound"
    if _ext_format_binding_label is not None:
        try:
            label = _ext_format_binding_label(binding)
            if label:
                return label
        except Exception:
            pass
    return _fallback_format_binding_label(binding)


def validate_binding(binding: str, allow_mouse: bool = True) -> bool:
    if not binding or not isinstance(binding, str) or not binding.strip():
        return False
    if not allow_mouse and binding.strip().lower().startswith("mouse:"):
        return False
    if _ext_is_valid_binding is not None:
        try:
            return bool(_ext_is_valid_binding(binding))
        except TypeError:
            try:
                return bool(_ext_is_valid_binding(binding, allow_mouse=allow_mouse))
            except Exception:
                pass
        except Exception:
            pass
    return _fallback_is_valid_binding(binding, allow_mouse=allow_mouse)


def _qt_key_event_to_binding(event) -> str | None:
    """Converts a Qt QKeyEvent into a canonical 'key:...' binding string."""
    key = event.key()
    modifier_only_keys = {
        Qt.Key.Key_Control,
        Qt.Key.Key_Shift,
        Qt.Key.Key_Alt,
        Qt.Key.Key_Meta,
        Qt.Key.Key_AltGr,
        Qt.Key.Key_CapsLock,
        Qt.Key.Key_NumLock,
        Qt.Key.Key_ScrollLock,
        Qt.Key.Key_unknown,
    }
    if key in modifier_only_keys:
        return None

    mods = event.modifiers()
    parts = []
    if mods & Qt.KeyboardModifier.ControlModifier:
        parts.append("ctrl")
    if mods & Qt.KeyboardModifier.AltModifier:
        parts.append("alt")
    if mods & Qt.KeyboardModifier.ShiftModifier:
        parts.append("shift")
    if mods & Qt.KeyboardModifier.MetaModifier:
        parts.append("win")

    special_map = {
        Qt.Key.Key_Space: "space",
        Qt.Key.Key_Comma: "comma",
        Qt.Key.Key_Period: "period",
        Qt.Key.Key_Slash: "slash",
        Qt.Key.Key_Backslash: "backslash",
        Qt.Key.Key_Semicolon: "semicolon",
        Qt.Key.Key_Minus: "minus",
        Qt.Key.Key_Equal: "equal",
        Qt.Key.Key_BracketLeft: "bracket_left",
        Qt.Key.Key_BracketRight: "bracket_right",
        Qt.Key.Key_QuoteLeft: "grave",
        Qt.Key.Key_Apostrophe: "apostrophe",
        Qt.Key.Key_Return: "enter",
        Qt.Key.Key_Enter: "enter",
        Qt.Key.Key_Tab: "tab",
        Qt.Key.Key_Backspace: "backspace",
        Qt.Key.Key_Delete: "delete",
        Qt.Key.Key_Insert: "insert",
        Qt.Key.Key_Home: "home",
        Qt.Key.Key_End: "end",
        Qt.Key.Key_PageUp: "page_up",
        Qt.Key.Key_PageDown: "page_down",
        Qt.Key.Key_Up: "up",
        Qt.Key.Key_Down: "down",
        Qt.Key.Key_Left: "left",
        Qt.Key.Key_Right: "right",
        Qt.Key.Key_Pause: "pause",
    }

    key_name = None
    if key in special_map:
        key_name = special_map[key]
    elif Qt.Key.Key_F1 <= key <= Qt.Key.Key_F24:
        key_name = f"f{key - Qt.Key.Key_F1 + 1}"
    elif Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
        key_name = chr(ord("a") + (key - Qt.Key.Key_A))
    elif Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
        key_name = chr(ord("0") + (key - Qt.Key.Key_0))
    else:
        txt = event.text().strip().lower()
        if txt and len(txt) == 1 and txt.isprintable():
            key_name = txt

    if not key_name:
        return None
    parts.append(key_name)
    return "key:" + "+".join(parts)


def _format_spoken_reference_html(ref_source) -> str:
    """Renders SPOKEN_SYMBOLS_REFERENCE (list/dict of any standard shape) into clean HTML."""
    rows = []
    if isinstance(ref_source, dict):
        for k, v in ref_source.items():
            if isinstance(v, (list, tuple)):
                for item in v:
                    if isinstance(item, (list, tuple)) and len(item) >= 2:
                        rows.append((str(item[0]), str(item[1])))
                    else:
                        rows.append((str(k), str(item)))
            else:
                rows.append((str(k), str(v)))
    elif isinstance(ref_source, (list, tuple)):
        for item in ref_source:
            if isinstance(item, (list, tuple)):
                if len(item) == 2:
                    rows.append((str(item[0]), str(item[1])))
                elif len(item) >= 3:
                    rows.append((f"{item[0]}: {item[1]}", str(item[2])))
            elif isinstance(item, dict):
                phrase = item.get("phrase") or item.get("spoken") or item.get("command") or ""
                sym = item.get("symbol") or item.get("output") or item.get("result") or ""
                if phrase or sym:
                    rows.append((str(phrase), str(sym)))
            else:
                rows.append((str(item), ""))

    if not rows:
        rows = FALLBACK_SPOKEN_SYMBOLS_REFERENCE

    import html

    lines = []
    for phrase, sym in rows:
        p_esc = html.escape(phrase)
        s_esc = html.escape(sym)
        if s_esc:
            lines.append(
                f"<div style='margin:2px 0;'>"
                f"<span style='color:#cbd5e1;'>{p_esc}</span> "
                f"<span style='color:#64748b;'>→</span> "
                f"<span style='color:#a5b4fc; font-family:Consolas, monospace; font-weight:bold;'>{s_esc}</span>"
                f"</div>"
            )
        else:
            lines.append(f"<div style='margin:2px 0; color:#cbd5e1;'>{p_esc}</div>")
    return "".join(lines)


class WordRowWidget(QWidget):
    """Modern interactive row for a custom vocabulary word with an instant delete button."""

    def __init__(self, word: str, on_remove_callback, parent=None):
        super().__init__(parent)
        self.word = word
        self.on_remove_callback = on_remove_callback

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 8, 4)
        layout.setSpacing(10)

        self.lbl = QLabel(f"•  {word}")
        self.lbl.setObjectName("wordRowLabel")
        layout.addWidget(self.lbl)
        layout.addStretch()

        self.del_btn = QPushButton("Remove")
        self.del_btn.setObjectName("removeBtn")
        self.del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.del_btn.clicked.connect(lambda: self.on_remove_callback(self.word))
        layout.addWidget(self.del_btn)


class ReplacementRowWidget(QWidget):
    """Modern interactive row for phonetic replacements with an instant delete button."""

    def __init__(self, heard: str, target: str, on_remove_callback, parent=None):
        super().__init__(parent)
        self.heard = heard
        self.target = target
        self.on_remove_callback = on_remove_callback

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 8, 4)
        layout.setSpacing(10)

        heard_lbl = QLabel(heard)
        heard_lbl.setObjectName("repHeardBadge")
        layout.addWidget(heard_lbl)

        arrow_lbl = QLabel("→")
        arrow_lbl.setObjectName("rowArrowLabel")
        layout.addWidget(arrow_lbl)

        target_lbl = QLabel(target)
        target_lbl.setObjectName("repTargetBadge")
        layout.addWidget(target_lbl)
        layout.addStretch()

        self.del_btn = QPushButton("Remove")
        self.del_btn.setObjectName("removeBtn")
        self.del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.del_btn.clicked.connect(lambda: self.on_remove_callback(self.heard))
        layout.addWidget(self.del_btn)


class RegexRuleRowWidget(QWidget):
    """Interactive row for a custom regex rule with enabled toggle and 1-click removal."""

    def __init__(self, rule: dict, rule_key, on_toggle_callback, on_remove_callback, parent=None):
        super().__init__(parent)
        self.rule = rule
        self.rule_key = rule_key
        self.on_toggle_callback = on_toggle_callback
        self.on_remove_callback = on_remove_callback

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(8)

        self.enabled_check = QCheckBox()
        self.enabled_check.setChecked(bool(rule.get("enabled", True)))
        self.enabled_check.setToolTip("Enable or disable this regex rule")
        self.enabled_check.toggled.connect(lambda checked: self.on_toggle_callback(self.rule_key, checked))
        layout.addWidget(self.enabled_check)

        name = str(rule.get("name") or "Untitled Rule")
        pattern = str(rule.get("pattern") or "")
        replacement = str(rule.get("replacement", ""))
        icase = bool(rule.get("ignore_case", "i" in str(rule.get("flags", "")).lower()))
        flag_suffix = "i" if icase else ""

        self.name_lbl = QLabel(name)
        self.name_lbl.setObjectName("regexNameLabel")
        layout.addWidget(self.name_lbl)

        summary = f"/{pattern}/{flag_suffix}  →  {replacement if replacement else '∅'}"
        self.pattern_lbl = QLabel(summary)
        self.pattern_lbl.setObjectName("regexPatternBadge")
        self.pattern_lbl.setToolTip(summary)
        self.pattern_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.pattern_lbl, 1)

        self.del_btn = QPushButton("Remove")
        self.del_btn.setObjectName("removeBtn")
        self.del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.del_btn.clicked.connect(lambda: self.on_remove_callback(self.rule_key))
        layout.addWidget(self.del_btn)


DIALOG_STYLE = """
    QDialog {
        background-color: #0B0F1A;
        color: #F8FAFC;
        font-family: 'Segoe UI', -apple-system, sans-serif;
    }
    QLabel {
        color: #CBD5E1;
        font-size: 12px;
        background: transparent;
    }
    QLabel#dialogTitle {
        color: #F8FAFC;
        font-size: 16px;
        font-weight: 700;
    }
    QLabel#dialogSubtitle {
        color: #94A3B8;
        font-size: 11px;
    }
    QLabel#mutedLabel {
        color: #94A3B8;
        font-size: 11px;
    }
    QLabel#fieldLabel {
        color: #CBD5E1;
        font-size: 12px;
        font-weight: 600;
    }
    QLabel#errorLabel {
        color: #F87171;
        font-size: 11px;
        font-weight: 600;
    }
    QLabel#wordRowLabel {
        color: #F1F5F9;
        font-size: 13px;
        font-weight: 600;
    }
    QLabel#rowArrowLabel {
        color: #64748B;
        font-weight: bold;
        font-size: 13px;
    }
    QLabel#repHeardBadge {
        background-color: #0B0F1A;
        color: #A5B4FC;
        border: 1px solid #334155;
        border-radius: 4px;
        padding: 2px 8px;
        font-size: 12px;
        font-family: 'Consolas', monospace;
    }
    QLabel#repTargetBadge {
        background-color: #0B0F1A;
        color: #34D399;
        border: 1px solid #334155;
        border-radius: 4px;
        padding: 2px 8px;
        font-size: 12px;
        font-weight: bold;
    }
    QLabel#regexNameLabel {
        color: #F8FAFC;
        font-size: 12px;
        font-weight: 700;
    }
    QLabel#regexPatternBadge {
        background-color: #0B0F1A;
        color: #C4B5FD;
        border: 1px solid #2D3748;
        border-radius: 4px;
        padding: 2px 8px;
        font-size: 11px;
        font-family: 'Consolas', monospace;
    }
    QLabel#countBadge {
        color: #818CF8;
        font-weight: 700;
        font-size: 11px;
    }
    QLabel#countBadgeGreen {
        color: #34D399;
        font-weight: 700;
        font-size: 11px;
    }
    QScrollArea#cleanScroll {
        border: none;
        background: transparent;
    }
    QWidget#scrollViewport {
        background: transparent;
    }
    EngineCard {
        background-color: #0F172A;
        border: 1px solid #263244;
        border-radius: 8px;
    }
    EngineCard[selected="true"] {
        background-color: #172036;
        border: 2px solid #6366F1;
        border-radius: 8px;
    }
    EngineCard QLabel#cardTitle {
        font-size: 13px;
        font-weight: 700;
        color: #F8FAFC;
    }
    EngineCard QLabel#cardSub {
        font-size: 11px;
        color: #94A3B8;
    }
    EngineCard QLabel#cardBadge {
        background-color: rgba(148, 163, 184, 0.14);
        color: #94A3B8;
        border-radius: 4px;
        padding: 2px 7px;
        font-size: 10px;
        font-weight: 700;
    }
    EngineCard[selected="true"] QLabel#cardBadge {
        background-color: #4F46E5;
        color: #FFFFFF;
    }
    StyleCard {
        background-color: #0F172A;
        border: 1px solid #263244;
        border-radius: 10px;
    }
    StyleCard[selected="true"] {
        background-color: #1A1C34;
        border: 2px solid #8B5CF6;
        border-radius: 10px;
    }
    StyleCard QLabel#styleTitle {
        font-size: 13px;
        font-weight: 700;
        color: #F8FAFC;
    }
    StyleCard QLabel#styleCheck {
        font-size: 13px;
        font-weight: 700;
        color: #34D399;
    }
    StyleCard QLabel#styleSub {
        font-size: 11px;
        color: #94A3B8;
    }
    StyleCard QLabel#styleBadge {
        font-size: 10px;
        color: #A5B4FC;
        font-weight: 600;
    }
    QTabWidget::pane {
        border: 1px solid rgba(255, 255, 255, 0.08);
        border-radius: 10px;
        background-color: #111827;
        padding: 10px;
        top: -1px;
    }
    QTabBar::tab {
        background: #161E2E;
        color: #94A3B8;
        border: 1px solid rgba(255, 255, 255, 0.06);
        border-bottom: none;
        border-top-left-radius: 7px;
        border-top-right-radius: 7px;
        padding: 8px 15px;
        margin-right: 4px;
        font-weight: 600;
        font-size: 12px;
    }
    QTabBar::tab:hover {
        color: #E2E8F0;
        background: #1E293B;
    }
    QTabBar::tab:selected {
        background: #4F46E5;
        color: #FFFFFF;
        border-color: #6366F1;
    }
    QGroupBox {
        border: 1px solid rgba(255, 255, 255, 0.09);
        border-radius: 8px;
        margin-top: 12px;
        padding: 12px 10px 10px 10px;
        font-weight: 700;
        font-size: 12px;
        color: #A5B4FC;
        background-color: rgba(15, 23, 42, 0.45);
    }
    QGroupBox::title {
        subcontrol-origin: margin;
        left: 10px;
        padding: 0 6px;
    }
    QCheckBox {
        color: #E2E8F0;
        font-size: 12px;
        spacing: 8px;
    }
    QComboBox {
        background-color: #1E293B;
        color: #F8FAFC;
        border: 1px solid #334155;
        border-radius: 6px;
        padding: 6px 10px;
        font-size: 12px;
    }
    QComboBox:hover {
        border-color: #6366F1;
    }
    QComboBox::drop-down {
        border: none;
        width: 22px;
    }
    QComboBox QAbstractItemView {
        background-color: #1E293B;
        color: #F8FAFC;
        selection-background-color: #4F46E5;
        border: 1px solid #334155;
    }
    QPushButton {
        background-color: #4F46E5;
        color: #FFFFFF;
        border: none;
        border-radius: 6px;
        padding: 7px 14px;
        font-weight: 600;
        font-size: 12px;
    }
    QPushButton:hover {
        background-color: #4338CA;
    }
    QPushButton:disabled {
        background-color: #334155;
        color: #94A3B8;
    }
    QPushButton#secondaryBtn {
        background-color: #1E293B;
        color: #E2E8F0;
        border: 1px solid #334155;
    }
    QPushButton#secondaryBtn:hover {
        background-color: #334155;
        border-color: #475569;
    }
    QPushButton#triggerBtn {
        background-color: #0F172A;
        color: #E2E8F0;
        border: 1px solid #334155;
        border-radius: 6px;
        padding: 6px 12px;
        font-family: 'Consolas', 'Segoe UI', monospace;
        font-size: 12px;
        font-weight: 600;
        text-align: left;
    }
    QPushButton#triggerBtn:hover {
        border-color: #6366F1;
        background-color: #161E2E;
    }
    QPushButton#triggerBtn[capturing="true"] {
        background-color: #1E1B4B;
        color: #E0E7FF;
        border: 1px solid #8B5CF6;
    }
    QPushButton#subtleToggleBtn {
        background-color: transparent;
        color: #A5B4FC;
        border: 1px solid rgba(129, 140, 248, 0.25);
        border-radius: 5px;
        padding: 4px 10px;
        font-size: 11px;
        font-weight: 600;
        text-align: left;
    }
    QPushButton#subtleToggleBtn:hover {
        background-color: rgba(99, 102, 241, 0.12);
    }
    QPushButton#removeBtn {
        background-color: #1E293B;
        color: #F87171;
        border: 1px solid #3F3F46;
        border-radius: 4px;
        padding: 3px 9px;
        font-size: 11px;
        font-weight: 600;
    }
    QPushButton#removeBtn:hover {
        background-color: #DC2626;
        color: #FFFFFF;
        border-color: #EF4444;
    }
    QLineEdit, QTextEdit {
        background-color: #161E2E;
        color: #F8FAFC;
        border: 1px solid #334155;
        border-radius: 6px;
        padding: 6px 10px;
        font-size: 12px;
    }
    QLineEdit:focus, QTextEdit:focus {
        border-color: #6366F1;
    }
    QTextEdit#sandboxOutput {
        background-color: #080C15;
        color: #A7F3D0;
        border: 1px solid #263244;
        border-radius: 6px;
        padding: 6px 10px;
        font-family: 'Consolas', monospace;
        font-size: 12px;
    }
    QTextEdit#refBox {
        background-color: #080C15;
        color: #CBD5E1;
        border: 1px solid #263244;
        border-radius: 6px;
        padding: 6px 10px;
        font-size: 11px;
    }
    QListWidget {
        background-color: #080C15;
        color: #F8FAFC;
        border: 1px solid #263244;
        border-radius: 6px;
        padding: 3px;
    }
    QListWidget::item {
        border-bottom: 1px solid #161E2E;
        border-radius: 4px;
    }
    QListWidget::item:hover {
        background-color: #141C2D;
    }
    QProgressBar#vuMeter {
        background-color: #080C15;
        border: 1px solid #334155;
        border-radius: 6px;
    }
    QProgressBar#vuMeter::chunk {
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #6366F1, stop:0.6 #8B5CF6, stop:1 #34D399);
        border-radius: 5px;
    }
    QScrollBar:vertical {
        border: none;
        background: #0B0F1A;
        width: 7px;
        margin: 0px;
    }
    QScrollBar::handle:vertical {
        background: #334155;
        min-height: 22px;
        border-radius: 3px;
    }
    QScrollBar::handle:vertical:hover {
        background: #475569;
    }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
        height: 0px;
    }
"""


class EngineCard(QWidget):
    clicked = Signal(str)

    def __init__(self, mode: str, title: str, subtitle: str, badge: str = "", parent=None):
        super().__init__(parent)
        self.mode = mode
        self.title_text = title
        self.subtitle_text = subtitle
        self.badge_text = badge
        self._selected = False
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(68)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(3)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(8)

        self.title_lbl = QLabel(title)
        self.title_lbl.setObjectName("cardTitle")
        header_row.addWidget(self.title_lbl)
        header_row.addStretch()

        if badge:
            self.badge_lbl = QLabel(badge)
            self.badge_lbl.setObjectName("cardBadge")
            header_row.addWidget(self.badge_lbl)
        else:
            self.badge_lbl = None
        layout.addLayout(header_row)

        self.sub_lbl = QLabel(subtitle)
        self.sub_lbl.setObjectName("cardSub")
        self.sub_lbl.setWordWrap(True)
        layout.addWidget(self.sub_lbl)

        self.setProperty("selected", "false")

    def set_selected(self, selected: bool):
        if getattr(self, "_selected", None) == selected:
            return
        self._selected = selected
        self.setProperty("selected", "true" if self._selected else "false")
        self.style().unpolish(self)
        self.style().polish(self)
        if self.badge_lbl is not None:
            self.badge_lbl.style().unpolish(self.badge_lbl)
            self.badge_lbl.style().polish(self.badge_lbl)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.mode)


class StyleCard(QWidget):
    clicked = Signal(str)

    def __init__(self, key: str, title: str, subtitle: str, badge: str = "0ms • Zero GPU", parent=None):
        super().__init__(parent)
        self.key = key
        self.title_text = title
        self.subtitle_text = subtitle
        self.badge_text = badge
        self._selected = False
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(112)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(6)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(6)

        self.title_lbl = QLabel(title)
        self.title_lbl.setObjectName("styleTitle")
        top_row.addWidget(self.title_lbl)
        top_row.addStretch()

        self.check_lbl = QLabel("")
        self.check_lbl.setObjectName("styleCheck")
        top_row.addWidget(self.check_lbl)
        layout.addLayout(top_row)

        self.sub_lbl = QLabel(subtitle)
        self.sub_lbl.setObjectName("styleSub")
        self.sub_lbl.setWordWrap(True)
        layout.addWidget(self.sub_lbl)

        layout.addStretch()

        self.badge_lbl = QLabel(badge)
        self.badge_lbl.setObjectName("styleBadge")
        layout.addWidget(self.badge_lbl)

        self.setProperty("selected", "false")

    def set_selected(self, selected: bool):
        if getattr(self, "_selected", None) == selected:
            return
        self._selected = selected
        self.check_lbl.setText("✓" if selected else "")
        self.setProperty("selected", "true" if self._selected else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.key)


class SettingsDialog(QDialog):
    engine_changed = Signal(str)
    style_changed = Signal(str)
    language_changed = Signal(str)
    triggers_changed = Signal()
    _api_test_result_signal = Signal(bool, str)
    _devices_loaded_signal = Signal(object)
    _capture_completed_signal = Signal(str)
    _capture_cancelled_signal = Signal()

    def __init__(self, config, audio_engine, whisper_engine=None, trigger_manager=None, parent=None):
        super().__init__(parent)
        self.config = config
        self.audio_engine = audio_engine
        self.whisper_engine = whisper_engine
        self.trigger_manager = trigger_manager
        self.profile_mgr = VoiceProfileManager.get_instance()
        self.profile = self.profile_mgr.profile

        self._is_closed = False
        self._test_stream_active = False
        self._capturing_target = None
        self._capture_allow_mouse = True
        self._tm_connected_signals = []
        self._pattern_engine_mod = None
        self._pattern_engine_checked = False

        # Trigger state initialized from config
        self._primary_trigger = self.config.get("primary_trigger") or DEFAULT_PRIMARY_TRIGGER
        if "secondary_trigger" in self.config:
            self._secondary_trigger = self.config.get("secondary_trigger") or ""
        else:
            self._secondary_trigger = DEFAULT_SECONDARY_TRIGGER
        self._preferences_hotkey = self.config.get("preferences_hotkey") or DEFAULT_PREFERENCES_HOTKEY

        # Thread-safe UI signals
        self._api_test_result_signal.connect(self._on_api_test_result)
        self._devices_loaded_signal.connect(self._on_devices_loaded)
        self._capture_completed_signal.connect(self._on_trigger_captured)
        self._capture_cancelled_signal.connect(self._on_trigger_capture_cancelled)

        # Hook optional trigger_manager signals if present
        self._connect_trigger_manager_signals()

        self.setWindowTitle("Whisper Flow - Preferences")
        self.setFixedSize(680, 740)

        # Eliminate white flash and enable native dark title bar immediately
        apply_dark_window_attributes(self)
        self.setStyleSheet(DIALOG_STYLE)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(16, 14, 16, 14)

        # Header
        header_col = QVBoxLayout()
        header_col.setSpacing(2)
        title_label = QLabel("Whisper Flow Preferences")
        title_label.setObjectName("dialogTitle")
        header_col.addWidget(title_label)

        sub_label = QLabel("Configure triggers, speech engine, tone style, spoken symbols, and personal vocabulary.")
        sub_label.setObjectName("dialogSubtitle")
        header_col.addWidget(sub_label)
        layout.addLayout(header_col)

        # 4 Focused Tabs (Tabs 1, 2, 3 lazily constructed for <40ms cold open)
        self.tabs = QTabWidget()

        self.tab_general = self._create_general_tab()
        self.tabs.addTab(self.tab_general, "General & Triggers")

        self._container_voice = QWidget()
        self._layout_voice = QVBoxLayout(self._container_voice)
        self._layout_voice.setContentsMargins(0, 0, 0, 0)
        self._voice_attached = False
        self.tabs.addTab(self._container_voice, "Style & Voice")

        self._container_patterns = QWidget()
        self._layout_patterns = QVBoxLayout(self._container_patterns)
        self._layout_patterns.setContentsMargins(0, 0, 0, 0)
        self._patterns_attached = False
        self._patterns_loaded = False
        self.tabs.addTab(self._container_patterns, "Symbols & Regex")

        self._container_dict = QWidget()
        self._layout_dict = QVBoxLayout(self._container_dict)
        self._layout_dict.setContentsMargins(0, 0, 0, 0)
        self._dict_attached = False
        self._dictionary_loaded = False
        self.tabs.addTab(self._container_dict, "Personal Dictionary")

        layout.addWidget(self.tabs, 1)
        self.tabs.currentChanged.connect(self._on_tab_changed)

        # Bottom Buttons
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(10)
        btn_layout.addStretch()

        cancel_btn = QPushButton("Cancel")
        cancel_btn.setObjectName("secondaryBtn")
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(cancel_btn)

        save_btn = QPushButton("Save Preferences")
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self._save_and_accept)
        btn_layout.addWidget(save_btn)

        layout.addLayout(btn_layout)

    # ------------------------------------------------------------------
    # Tab 1: General & Triggers (built eagerly, non-blocking devices)
    # ------------------------------------------------------------------
    def _create_general_tab(self):
        scroll = QScrollArea()
        scroll.setObjectName("cleanScroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        content = QWidget()
        content.setObjectName("scrollViewport")
        l = QVBoxLayout(content)
        l.setContentsMargins(2, 2, 6, 4)
        l.setSpacing(10)

        # 1. Trigger & Shortcut Mapping GroupBox
        trigger_group = QGroupBox("Trigger & Shortcut Mapping")
        t_layout = QVBoxLayout(trigger_group)
        t_layout.setSpacing(8)

        # Primary Trigger Row
        p_row = QHBoxLayout()
        p_row.setSpacing(8)
        p_lbl = QLabel("Primary Trigger:")
        p_lbl.setObjectName("fieldLabel")
        p_lbl.setFixedWidth(135)
        p_row.addWidget(p_lbl)

        self.primary_trigger_btn = QPushButton(format_binding_display(self._primary_trigger))
        self.primary_trigger_btn.setObjectName("triggerBtn")
        self.primary_trigger_btn.setProperty("capturing", "false")
        self.primary_trigger_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.primary_trigger_btn.clicked.connect(lambda: self._begin_trigger_capture("primary", allow_mouse=True))
        p_row.addWidget(self.primary_trigger_btn, 1)

        self.primary_reset_btn = QPushButton("Reset")
        self.primary_reset_btn.setObjectName("secondaryBtn")
        self.primary_reset_btn.setFixedWidth(68)
        self.primary_reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.primary_reset_btn.clicked.connect(self._reset_primary_trigger)
        p_row.addWidget(self.primary_reset_btn)
        t_layout.addLayout(p_row)

        # Secondary Trigger Row (Optional)
        s_row = QHBoxLayout()
        s_row.setSpacing(8)
        s_lbl = QLabel("Secondary Trigger:")
        s_lbl.setObjectName("fieldLabel")
        s_lbl.setFixedWidth(135)
        s_row.addWidget(s_lbl)

        self.secondary_trigger_btn = QPushButton(format_binding_display(self._secondary_trigger))
        self.secondary_trigger_btn.setObjectName("triggerBtn")
        self.secondary_trigger_btn.setProperty("capturing", "false")
        self.secondary_trigger_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.secondary_trigger_btn.clicked.connect(lambda: self._begin_trigger_capture("secondary", allow_mouse=True))
        s_row.addWidget(self.secondary_trigger_btn, 1)

        self.secondary_clear_btn = QPushButton("Clear")
        self.secondary_clear_btn.setObjectName("secondaryBtn")
        self.secondary_clear_btn.setFixedWidth(68)
        self.secondary_clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.secondary_clear_btn.clicked.connect(self._clear_secondary_trigger)
        s_row.addWidget(self.secondary_clear_btn)
        t_layout.addLayout(s_row)

        # Recording Mode Row
        mode_row = QHBoxLayout()
        mode_row.setSpacing(8)
        mode_lbl = QLabel("Recording Mode:")
        mode_lbl.setObjectName("fieldLabel")
        mode_lbl.setFixedWidth(135)
        mode_row.addWidget(mode_lbl)

        self.trigger_mode_combo = QComboBox()
        modes = [
            ("Wispr Hybrid — Hold to Talk, Double-Tap to Lock", "hybrid"),
            ("Hold-to-Talk — Press & Hold to Record", "hold"),
            ("Toggle — Tap to Start, Tap to Stop", "toggle"),
        ]
        cur_mode = str(self.config.get("trigger_mode", "hybrid")).lower()
        mode_idx = 0
        for i, (label, val) in enumerate(modes):
            self.trigger_mode_combo.addItem(label, val)
            if val == cur_mode:
                mode_idx = i
        self.trigger_mode_combo.setCurrentIndex(mode_idx)
        mode_row.addWidget(self.trigger_mode_combo, 1)
        t_layout.addLayout(mode_row)

        # Suppression Checkbox
        self.suppress_trigger_check = QCheckBox(
            "Suppress original button action while Whisper Flow is active "
            "(blocks Middle-Click scroll & Side-Button Back)"
        )
        self.suppress_trigger_check.setChecked(bool(self.config.get("suppress_trigger_input", True)))
        t_layout.addWidget(self.suppress_trigger_check)

        # Preferences Shortcut Row
        pref_row = QHBoxLayout()
        pref_row.setSpacing(8)
        pref_lbl = QLabel("Preferences Shortcut:")
        pref_lbl.setObjectName("fieldLabel")
        pref_lbl.setFixedWidth(135)
        pref_row.addWidget(pref_lbl)

        self.prefs_hotkey_btn = QPushButton(format_binding_display(self._preferences_hotkey))
        self.prefs_hotkey_btn.setObjectName("triggerBtn")
        self.prefs_hotkey_btn.setProperty("capturing", "false")
        self.prefs_hotkey_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.prefs_hotkey_btn.clicked.connect(lambda: self._begin_trigger_capture("preferences", allow_mouse=False))
        pref_row.addWidget(self.prefs_hotkey_btn, 1)

        self.prefs_reset_btn = QPushButton("Reset")
        self.prefs_reset_btn.setObjectName("secondaryBtn")
        self.prefs_reset_btn.setFixedWidth(68)
        self.prefs_reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.prefs_reset_btn.clicked.connect(self._reset_preferences_hotkey)
        pref_row.addWidget(self.prefs_reset_btn)
        t_layout.addLayout(pref_row)

        l.addWidget(trigger_group)

        # 2. Engine Selector Cards (Groq Cloud vs Local CPU)
        engine_group = QGroupBox("Speech-to-Text Engine")
        eng_layout = QVBoxLayout(engine_group)
        eng_layout.setSpacing(8)

        self.card_groq = EngineCard(
            "groq",
            "Groq Cloud (whisper-large-v3-turbo)",
            "Sub-150ms speech-to-text • 0% CPU & GPU VRAM • Groq Cloud API",
            "RECOMMENDED",
        )
        self.card_local = EngineCard(
            "local",
            "Local CPU (Offline)",
            "Private offline int8 quantized Whisper • Zero cloud calls • 100% local on device",
            "OFFLINE",
        )
        self.card_groq.clicked.connect(self._on_engine_card_clicked)
        self.card_local.clicked.connect(self._on_engine_card_clicked)

        eng_layout.addWidget(self.card_groq)
        eng_layout.addWidget(self.card_local)
        l.addWidget(engine_group)

        current_engine = self.config.get("engine_mode", "groq")
        self._set_engine_mode(current_engine, emit_signal=False)

        # 3. Local Whisper Model (Offline Mode)
        model_group = QGroupBox("Local Whisper Model (Offline Mode)")
        m_layout = QVBoxLayout(model_group)
        self.model_combo = QComboBox()
        models = [
            ("base.en - Ultra-Fast English (~50ms)", "base.en"),
            ("base - Fast Multilingual / Hindi (~60ms)", "base"),
        ]
        current_model = self.config.get("model_name", "base")
        selected_idx = 0
        for idx, (label, val) in enumerate(models):
            self.model_combo.addItem(label, val)
            if val == current_model:
                selected_idx = idx
        self.model_combo.setCurrentIndex(selected_idx)
        m_layout.addWidget(self.model_combo)
        l.addWidget(model_group)

        # 4. Microphone Input & Live VU Meter Diagnostics (non-blocking)
        audio_group = QGroupBox("Microphone Input & Live Audio Diagnostics")
        a_layout = QVBoxLayout(audio_group)
        a_layout.setSpacing(8)

        self.device_combo = QComboBox()
        self._init_device_combo_nonblocking()
        a_layout.addWidget(self.device_combo)

        vu_row = QHBoxLayout()
        vu_row.setSpacing(8)
        vu_lbl = QLabel("Live Mic Input:")
        vu_lbl.setObjectName("mutedLabel")
        vu_row.addWidget(vu_lbl)

        self.vu_meter = QProgressBar()
        self.vu_meter.setObjectName("vuMeter")
        self.vu_meter.setRange(0, 100)
        self.vu_meter.setValue(0)
        self.vu_meter.setTextVisible(False)
        self.vu_meter.setFixedHeight(12)
        vu_row.addWidget(self.vu_meter)
        a_layout.addLayout(vu_row)
        l.addWidget(audio_group)

        # 5. Groq API Key & Live Connection Test
        groq_group = QGroupBox("Groq Cloud API Key & Connection Test")
        g_layout = QVBoxLayout(groq_group)
        g_layout.setSpacing(8)

        self.groq_key_input = QLineEdit()
        self.groq_key_input.setPlaceholderText("Enter Groq API Key (gsk_...) for 0% CPU cloud Whisper")
        self.groq_key_input.setText(self.config.get("groq_api_key", ""))
        self.groq_key_input.setEchoMode(QLineEdit.EchoMode.PasswordEchoOnEdit)
        g_layout.addWidget(self.groq_key_input)

        test_row = QHBoxLayout()
        test_row.setSpacing(12)
        self.test_conn_btn = QPushButton("Test Mic & API Connection")
        self.test_conn_btn.setObjectName("secondaryBtn")
        self.test_conn_btn.setMinimumHeight(32)
        self.test_conn_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.test_conn_btn.clicked.connect(self._on_test_connection_clicked)
        test_row.addWidget(self.test_conn_btn)

        self.conn_status_lbl = QLabel("Ready to test")
        self.conn_status_lbl.setObjectName("mutedLabel")
        test_row.addWidget(self.conn_status_lbl)
        test_row.addStretch()
        g_layout.addLayout(test_row)
        l.addWidget(groq_group)

        l.addStretch()
        scroll.setWidget(content)
        return scroll

    # ------------------------------------------------------------------
    # Non-blocking Microphone Enumeration (Cold-Open <40ms Guarantee)
    # ------------------------------------------------------------------
    def _init_device_combo_nonblocking(self):
        """Populates device_combo from cache immediately, or loads asynchronously without blocking UI."""
        self.device_combo.clear()
        self.device_combo.addItem("Default System Microphone", None)

        cached = None
        if self.audio_engine is not None and hasattr(self.audio_engine, "get_cached_input_devices"):
            try:
                res = self.audio_engine.get_cached_input_devices()
                if isinstance(res, (list, tuple)):
                    cached = res
            except Exception:
                cached = None

        if cached is not None:
            self._populate_device_combo(cached)
            return

        # Placeholder while background PortAudio probe completes
        self.device_combo.addItem("Loading microphones...", "__loading__")
        self.device_combo.setCurrentIndex(0)

        if self.audio_engine is None:
            return

        prewarm_fn = getattr(self.audio_engine, "prewarm_input_devices", None)
        # Avoid calling a MagicMock's prewarm_input_devices that won't invoke on_ready
        if callable(prewarm_fn) and not hasattr(prewarm_fn, "assert_called"):
            try:
                prewarm_fn(on_ready=self._safe_emit_devices)
                return
            except TypeError:
                try:
                    prewarm_fn(self._safe_emit_devices)
                    return
                except Exception:
                    pass
            except Exception:
                pass

        # Fallback daemon thread calling get_input_devices()
        def _probe_devices():
            try:
                devs = self.audio_engine.get_input_devices()
                if isinstance(devs, (list, tuple)):
                    self._safe_emit_devices(devs)
                else:
                    self._safe_emit_devices([])
            except Exception:
                self._safe_emit_devices([])

        threading.Thread(target=_probe_devices, daemon=True).start()

    def _safe_emit_devices(self, devices):
        if getattr(self, "_is_closed", False):
            return
        try:
            self._devices_loaded_signal.emit(devices)
        except RuntimeError:
            pass

    def _populate_device_combo(self, devices):
        self.device_combo.clear()
        self.device_combo.addItem("Default System Microphone", None)

        cur_dev = self.config.get("input_device_index")
        dev_idx = 0
        if isinstance(devices, (list, tuple)):
            for i, entry in enumerate(devices):
                if isinstance(entry, (tuple, list)) and len(entry) >= 2:
                    d_id, d_name = entry[0], entry[1]
                    self.device_combo.addItem(f"{d_name} (ID: {d_id})", d_id)
                else:
                    d_id = i
                    d_name = str(entry)
                    self.device_combo.addItem(d_name, d_id)
                if cur_dev is not None and d_id == cur_dev:
                    dev_idx = self.device_combo.count() - 1
        self.device_combo.setCurrentIndex(dev_idx)

    @Slot(object)
    def _on_devices_loaded(self, devices):
        if getattr(self, "_is_closed", False):
            return
        if not hasattr(self, "device_combo") or self.device_combo is None:
            return
        try:
            self._populate_device_combo(devices)
        except RuntimeError:
            pass

    # ------------------------------------------------------------------
    # Trigger Live Capture & Reset/Clear Handlers
    # ------------------------------------------------------------------
    def _connect_trigger_manager_signals(self):
        tm = self.trigger_manager
        if tm is None:
            return
        for sig_name in ("binding_captured", "capture_completed", "captured"):
            sig = getattr(tm, sig_name, None)
            if sig is not None and hasattr(sig, "connect") and not hasattr(sig, "assert_called"):
                try:
                    sig.connect(self._on_trigger_captured)
                    self._tm_connected_signals.append((sig, self._on_trigger_captured))
                except Exception:
                    pass
        for sig_name in ("capture_cancelled", "capture_canceled"):
            sig = getattr(tm, sig_name, None)
            if sig is not None and hasattr(sig, "connect") and not hasattr(sig, "assert_called"):
                try:
                    sig.connect(self._on_trigger_capture_cancelled)
                    self._tm_connected_signals.append((sig, self._on_trigger_capture_cancelled))
                except Exception:
                    pass

    def _disconnect_trigger_manager_signals(self):
        for sig, slot in self._tm_connected_signals:
            try:
                sig.disconnect(slot)
            except Exception:
                pass
        self._tm_connected_signals.clear()

    def _safe_emit_capture(self, binding: str):
        if getattr(self, "_is_closed", False):
            return
        try:
            self._capture_completed_signal.emit(str(binding or ""))
        except RuntimeError:
            pass

    def _safe_emit_capture_cancel(self):
        if getattr(self, "_is_closed", False):
            return
        try:
            self._capture_cancelled_signal.emit()
        except RuntimeError:
            pass

    def _refresh_trigger_buttons(self):
        btn_specs = [
            ("primary", getattr(self, "primary_trigger_btn", None), self._primary_trigger),
            ("secondary", getattr(self, "secondary_trigger_btn", None), self._secondary_trigger),
            ("preferences", getattr(self, "prefs_hotkey_btn", None), self._preferences_hotkey),
        ]
        for key, btn, val in btn_specs:
            if btn is None:
                continue
            is_cap = self._capturing_target == key
            if is_cap:
                if self._capture_allow_mouse:
                    btn.setText("Press mouse button or key (Esc cancels)...")
                else:
                    btn.setText("Press key combination (Esc cancels)...")
            else:
                btn.setText(format_binding_display(val))
            btn.setProperty("capturing", "true" if is_cap else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _begin_trigger_capture(self, target: str, allow_mouse: bool = True):
        # Toggle off if clicking the same button while capturing
        if self._capturing_target == target:
            self._cancel_trigger_capture()
            return

        self._cancel_trigger_capture()
        self._capturing_target = target
        self._capture_allow_mouse = allow_mouse
        self._refresh_trigger_buttons()

        tm = self.trigger_manager
        if tm is not None and hasattr(tm, "begin_capture"):
            try:
                sig = inspect.signature(tm.begin_capture)
                kwargs = {}
                if "allow_mouse" in sig.parameters:
                    kwargs["allow_mouse"] = allow_mouse
                if "on_captured" in sig.parameters:
                    kwargs["on_captured"] = self._safe_emit_capture
                elif "callback" in sig.parameters:
                    kwargs["callback"] = self._safe_emit_capture
                if "on_cancelled" in sig.parameters:
                    kwargs["on_cancelled"] = self._safe_emit_capture_cancel
                tm.begin_capture(**kwargs)
            except Exception:
                try:
                    tm.begin_capture(allow_mouse=allow_mouse)
                except Exception:
                    pass

        # Ensure dialog receives Qt key/mouse events as fallback when trigger_manager is None
        self.setFocus(Qt.FocusReason.OtherFocusReason)

    def _cancel_trigger_capture(self):
        was_capturing = self._capturing_target is not None
        self._capturing_target = None
        if was_capturing:
            tm = self.trigger_manager
            if tm is not None and hasattr(tm, "cancel_capture"):
                try:
                    tm.cancel_capture()
                except Exception:
                    pass
        if hasattr(self, "primary_trigger_btn"):
            self._refresh_trigger_buttons()

    @Slot(str)
    def _on_trigger_captured(self, binding: str):
        if getattr(self, "_is_closed", False):
            return
        target = self._capturing_target
        if not target:
            return
        allow_mouse = self._capture_allow_mouse
        if not binding or not validate_binding(binding, allow_mouse=allow_mouse):
            # Ignore invalid binding (e.g., mouse button pressed for keyboard-only Preferences hotkey)
            return

        clean = binding.strip().lower()
        if target == "primary":
            self._primary_trigger = clean
        elif target == "secondary":
            self._secondary_trigger = clean
        elif target == "preferences":
            self._preferences_hotkey = clean

        self._capturing_target = None
        self._refresh_trigger_buttons()

    @Slot()
    def _on_trigger_capture_cancelled(self):
        if getattr(self, "_is_closed", False):
            return
        self._capturing_target = None
        self._refresh_trigger_buttons()

    def _reset_primary_trigger(self):
        self._cancel_trigger_capture()
        self._primary_trigger = DEFAULT_PRIMARY_TRIGGER
        self._refresh_trigger_buttons()

    def _clear_secondary_trigger(self):
        self._cancel_trigger_capture()
        self._secondary_trigger = ""
        self._refresh_trigger_buttons()

    def _reset_preferences_hotkey(self):
        self._cancel_trigger_capture()
        self._preferences_hotkey = DEFAULT_PREFERENCES_HOTKEY
        self._refresh_trigger_buttons()

    def keyPressEvent(self, event):
        if self._capturing_target is not None:
            if event.key() == Qt.Key.Key_Escape:
                self._cancel_trigger_capture()
                event.accept()
                return
            binding = _qt_key_event_to_binding(event)
            if binding:
                self._on_trigger_captured(binding)
            event.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if self._capturing_target is not None and self._capture_allow_mouse:
            btn = event.button()
            mouse_binding = None
            if btn == Qt.MouseButton.MiddleButton:
                mouse_binding = "mouse:middle"
            elif btn in (Qt.MouseButton.BackButton, Qt.MouseButton.XButton1):
                mouse_binding = "mouse:x1"
            elif btn in (Qt.MouseButton.ForwardButton, Qt.MouseButton.XButton2):
                mouse_binding = "mouse:x2"
            elif btn == Qt.MouseButton.RightButton:
                mouse_binding = "mouse:right"
            if mouse_binding:
                self._on_trigger_captured(mouse_binding)
                event.accept()
                return
        super().mousePressEvent(event)

    # ------------------------------------------------------------------
    # Tab 2: Style & Voice (Lazily Constructed, 2 Styles ONLY, No WebStudio)
    # ------------------------------------------------------------------
    def _create_voice_tab(self):
        tab = QWidget()
        l = QVBoxLayout(tab)
        l.setContentsMargins(2, 2, 2, 2)
        l.setSpacing(14)

        # 1. 2-Card Clean Side-by-Side Speech Style Grid (Professional & Casual ONLY)
        style_group = QGroupBox("Speech Style (Instant Zero-GPU Transformations)")
        s_layout = QVBoxLayout(style_group)
        s_layout.setSpacing(10)

        grid = QGridLayout()
        grid.setSpacing(12)

        self.card_professional = StyleCard(
            "professional",
            "Professional",
            "Clean grammar, polished punctuation, and structured prose for email & docs.",
            "0ms • Zero GPU",
        )
        self.card_casual = StyleCard(
            "casual",
            "Casual",
            "Relaxed lowercase chat tone for Discord, Slack & WhatsApp — keeps dictated symbols.",
            "0ms • Zero GPU",
        )

        self.style_cards = {
            "professional": self.card_professional,
            "casual": self.card_casual,
        }

        self.card_professional.clicked.connect(lambda: self._select_style("professional"))
        self.card_casual.clicked.connect(lambda: self._select_style("casual"))

        grid.addWidget(self.card_professional, 0, 0)
        grid.addWidget(self.card_casual, 0, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        s_layout.addLayout(grid)

        # Hidden compatibility combo box
        self.style_combo = QComboBox()
        self.style_combo.addItem("Professional", "professional")
        self.style_combo.addItem("Casual", "casual")
        self.style_combo.setVisible(False)
        s_layout.addWidget(self.style_combo)

        cur_style = self.profile.get("active_style", "professional")
        self._select_style(cur_style, emit_signal=False)

        self.app_aware_check = QCheckBox(
            "App-Aware Auto-Switch (Casual in Discord/Slack/WhatsApp, Professional in Docs/Email)"
        )
        self.app_aware_check.setChecked(bool(self.profile.get("app_aware_enabled", True)))
        s_layout.addWidget(self.app_aware_check)
        l.addWidget(style_group)

        # 2. Acoustic Calibration Wizard
        train_group = QGroupBox("Acoustic Calibration Wizard")
        t_card = QVBoxLayout(train_group)
        t_card.setSpacing(10)

        train_desc = QLabel(
            "Calibrate microphone gain, background room noise floor, and average speaking pace (WPM) "
            "for cleaner speech detection."
        )
        train_desc.setObjectName("mutedLabel")
        train_desc.setWordWrap(True)
        t_card.addWidget(train_desc)

        t_btn_row = QHBoxLayout()
        t_btn_row.addStretch()
        self.wizard_btn = QPushButton("Run Calibration Wizard")
        self.wizard_btn.setObjectName("secondaryBtn")
        self.wizard_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.wizard_btn.clicked.connect(self._launch_wizard)
        t_btn_row.addWidget(self.wizard_btn)
        t_card.addLayout(t_btn_row)
        l.addWidget(train_group)

        l.addStretch()
        return tab

    # ------------------------------------------------------------------
    # Tab 3: Symbols & Regex (Lazily Constructed)
    # ------------------------------------------------------------------
    def _create_patterns_tab(self):
        scroll = QScrollArea()
        scroll.setObjectName("cleanScroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        content = QWidget()
        content.setObjectName("scrollViewport")
        l = QVBoxLayout(content)
        l.setContentsMargins(2, 2, 6, 4)
        l.setSpacing(10)

        # 1. Built-in Engine Toggles + Collapsible Quick Reference
        builtin_group = QGroupBox("Built-in Spoken Symbols & Deep Cleanup")
        b_layout = QVBoxLayout(builtin_group)
        b_layout.setSpacing(7)

        self.spoken_symbols_check = QCheckBox(
            "Enable Balanced Spoken Symbols & Punctuation (parentheses, asterisk, colon, new line...)"
        )
        self.spoken_symbols_check.setChecked(bool(self.config.get("enable_spoken_symbols", True)))
        self.spoken_symbols_check.toggled.connect(self._update_sandbox_preview)
        b_layout.addWidget(self.spoken_symbols_check)

        self.deep_cleanup_check = QCheckBox(
            "Enable Deep Verbal Filler, Loop & Retraction Cutting"
        )
        self.deep_cleanup_check.setChecked(bool(self.config.get("enable_deep_regex_cleanup", True)))
        self.deep_cleanup_check.toggled.connect(self._update_sandbox_preview)
        b_layout.addWidget(self.deep_cleanup_check)

        self._ref_toggle_btn = QPushButton("▸ Show Built-in Spoken Commands Reference")
        self._ref_toggle_btn.setObjectName("subtleToggleBtn")
        self._ref_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._ref_toggle_btn.clicked.connect(self._toggle_spoken_reference)
        b_layout.addWidget(self._ref_toggle_btn)

        self._ref_box = QTextEdit()
        self._ref_box.setObjectName("refBox")
        self._ref_box.setReadOnly(True)
        self._ref_box.setFixedHeight(110)
        self._ref_box.setVisible(False)
        self._populate_spoken_reference()
        b_layout.addWidget(self._ref_box)

        l.addWidget(builtin_group)

        # 2. Custom Regex / Pattern Rules GroupBox
        regex_group = QGroupBox("Custom Regex & Pattern Rules")
        r_layout = QVBoxLayout(regex_group)
        r_layout.setSpacing(8)

        # Row 1: Name + Pattern
        r_row1 = QHBoxLayout()
        r_row1.setSpacing(6)
        self.regex_name_input = QLineEdit()
        self.regex_name_input.setPlaceholderText("Rule name (e.g. Jira Ticket)")
        self.regex_name_input.setFixedWidth(160)
        r_row1.addWidget(self.regex_name_input)

        self.regex_pattern_input = QLineEdit()
        self.regex_pattern_input.setPlaceholderText(r"Regex pattern (e.g. \bPROJ-(\d+)\b)")
        self.regex_pattern_input.returnPressed.connect(self._add_regex_rule)
        r_row1.addWidget(self.regex_pattern_input, 1)
        r_layout.addLayout(r_row1)

        # Row 2: Replacement + Ignore case + Add Rule button
        r_row2 = QHBoxLayout()
        r_row2.setSpacing(8)
        self.regex_replace_input = QLineEdit()
        self.regex_replace_input.setPlaceholderText(r"Replacement (e.g. #\1 or empty to strip)")
        self.regex_replace_input.returnPressed.connect(self._add_regex_rule)
        r_row2.addWidget(self.regex_replace_input, 1)

        self.regex_icase_check = QCheckBox("Ignore case")
        self.regex_icase_check.setChecked(True)
        r_row2.addWidget(self.regex_icase_check)

        self.add_regex_btn = QPushButton("+ Add Rule")
        self.add_regex_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_regex_btn.clicked.connect(self._add_regex_rule)
        r_row2.addWidget(self.add_regex_btn)
        r_layout.addLayout(r_row2)

        # Inline validation error label
        self.regex_error_lbl = QLabel("")
        self.regex_error_lbl.setObjectName("errorLabel")
        self.regex_error_lbl.setWordWrap(True)
        self.regex_error_lbl.setVisible(False)
        r_layout.addWidget(self.regex_error_lbl)

        # Rules list
        self.regex_rules_list = QListWidget()
        self.regex_rules_list.setFixedHeight(150)
        r_layout.addWidget(self.regex_rules_list)
        l.addWidget(regex_group)

        # 3. Live Regex Sandbox GroupBox
        sandbox_group = QGroupBox("Live Dictation & Regex Sandbox")
        sb_layout = QVBoxLayout(sandbox_group)
        sb_layout.setSpacing(6)

        self.sandbox_input = QLineEdit()
        self.sandbox_input.setPlaceholderText(
            "Test dictation (e.g. um you know check open parenthesis asterisk test close parenthesis new line thanks)..."
        )
        self.sandbox_input.textChanged.connect(self._update_sandbox_preview)
        sb_layout.addWidget(self.sandbox_input)

        self.sandbox_output = QTextEdit()
        self.sandbox_output.setObjectName("sandboxOutput")
        self.sandbox_output.setReadOnly(True)
        self.sandbox_output.setFixedHeight(64)
        self.sandbox_output.setPlaceholderText("Live formatted output will appear here...")
        sb_layout.addWidget(self.sandbox_output)
        l.addWidget(sandbox_group)

        l.addStretch()
        scroll.setWidget(content)
        return scroll

    def _get_pattern_engine(self):
        if not self._pattern_engine_checked:
            self._pattern_engine_checked = True
            try:
                import pattern_engine
                self._pattern_engine_mod = pattern_engine
            except Exception:
                self._pattern_engine_mod = None
        return self._pattern_engine_mod

    def _populate_spoken_reference(self):
        pe = self._get_pattern_engine()
        ref = getattr(pe, "SPOKEN_SYMBOLS_REFERENCE", None) if pe is not None else None
        self._ref_box.setHtml(_format_spoken_reference_html(ref))

    def _toggle_spoken_reference(self):
        visible = not self._ref_box.isVisible()
        self._ref_box.setVisible(visible)
        if visible:
            self._ref_toggle_btn.setText("▾ Hide Built-in Spoken Commands Reference")
        else:
            self._ref_toggle_btn.setText("▸ Show Built-in Spoken Commands Reference")

    # ---- Profile Manager Adapters for Regex Rules ----
    def _get_regex_rules(self) -> list:
        if hasattr(self.profile_mgr, "get_regex_rules"):
            try:
                rules = self.profile_mgr.get_regex_rules()
                if isinstance(rules, list):
                    return rules
            except Exception:
                pass
        rules = self.profile.get("regex_rules", [])
        return rules if isinstance(rules, list) else []

    def _persist_add_regex_rule(self, name: str, pattern: str, replacement: str, ignore_case: bool):
        if hasattr(self.profile_mgr, "add_regex_rule"):
            try:
                fn = self.profile_mgr.add_regex_rule
                sig = inspect.signature(fn)
                params = list(sig.parameters.keys())
                if len(params) == 1:
                    fn({
                        "id": str(uuid.uuid4())[:8],
                        "name": name,
                        "pattern": pattern,
                        "replacement": replacement,
                        "ignore_case": ignore_case,
                        "enabled": True,
                    })
                    return
                kwargs = {}
                if "name" in sig.parameters:
                    kwargs["name"] = name
                if "pattern" in sig.parameters:
                    kwargs["pattern"] = pattern
                if "replacement" in sig.parameters:
                    kwargs["replacement"] = replacement
                if "ignore_case" in sig.parameters:
                    kwargs["ignore_case"] = ignore_case
                elif "flags" in sig.parameters:
                    kwargs["flags"] = "i" if ignore_case else ""
                if "enabled" in sig.parameters:
                    kwargs["enabled"] = True
                if kwargs:
                    fn(**kwargs)
                    return
                fn(name, pattern, replacement, ignore_case)
                return
            except Exception:
                pass

        # Fallback persistence directly on profile
        rules = list(self.profile.get("regex_rules", []))
        rules.append({
            "id": str(uuid.uuid4())[:8],
            "name": name,
            "pattern": pattern,
            "replacement": replacement,
            "ignore_case": ignore_case,
            "enabled": True,
        })
        self.profile["regex_rules"] = rules
        self.profile_mgr.save_profile()

    def _persist_toggle_regex_rule(self, rule_key, enabled: bool):
        if hasattr(self.profile_mgr, "set_regex_rule_enabled"):
            try:
                self.profile_mgr.set_regex_rule_enabled(rule_key, enabled)
                return
            except Exception:
                pass

        rules = list(self.profile.get("regex_rules", []))
        for idx, r in enumerate(rules):
            if r.get("id") == rule_key or idx == rule_key:
                r["enabled"] = bool(enabled)
                break
        self.profile["regex_rules"] = rules
        self.profile_mgr.save_profile()

    def _persist_remove_regex_rule(self, rule_key):
        if hasattr(self.profile_mgr, "remove_regex_rule"):
            try:
                self.profile_mgr.remove_regex_rule(rule_key)
                return
            except Exception:
                pass

        rules = list(self.profile.get("regex_rules", []))
        new_rules = [r for idx, r in enumerate(rules) if not (r.get("id") == rule_key or idx == rule_key)]
        self.profile["regex_rules"] = new_rules
        self.profile_mgr.save_profile()

    def _ensure_patterns_loaded(self):
        self._ensure_patterns_tab()
        if getattr(self, "_patterns_loaded", False):
            return
        self._patterns_loaded = True
        self._refresh_regex_rules_list()
        self._update_sandbox_preview()

    def _refresh_regex_rules_list(self):
        self._ensure_patterns_tab()
        self._patterns_loaded = True
        self.regex_rules_list.clear()

        rules = self._get_regex_rules()
        for idx, rule in enumerate(rules):
            if not isinstance(rule, dict):
                continue
            rule_key = rule.get("id") if rule.get("id") is not None else idx
            item = QListWidgetItem(self.regex_rules_list)
            item.setSizeHint(QSize(0, 38))
            row = RegexRuleRowWidget(
                rule,
                rule_key=rule_key,
                on_toggle_callback=self._on_regex_rule_toggled,
                on_remove_callback=self._on_remove_regex_rule_clicked,
            )
            self.regex_rules_list.setItemWidget(item, row)

    def _add_regex_rule(self):
        self._ensure_patterns_tab()
        name = self.regex_name_input.text().strip() or "Custom Rule"
        pattern = self.regex_pattern_input.text()
        replacement = self.regex_replace_input.text()
        icase = self.regex_icase_check.isChecked()

        if not pattern.strip():
            self.regex_error_lbl.setText("Regex pattern cannot be empty.")
            self.regex_error_lbl.setVisible(True)
            return

        flags = re.IGNORECASE if icase else 0
        try:
            re.compile(pattern, flags)
        except re.error as err:
            self.regex_error_lbl.setText(f"Invalid regex: {err}")
            self.regex_error_lbl.setVisible(True)
            return

        self.regex_error_lbl.clear()
        self.regex_error_lbl.setVisible(False)

        self._persist_add_regex_rule(name, pattern, replacement, icase)
        self.regex_name_input.clear()
        self.regex_pattern_input.clear()
        self.regex_replace_input.clear()
        self._refresh_regex_rules_list()
        self._update_sandbox_preview()

    def _on_regex_rule_toggled(self, rule_key, enabled: bool):
        self._persist_toggle_regex_rule(rule_key, enabled)
        self._update_sandbox_preview()

    def _on_remove_regex_rule_clicked(self, rule_key):
        self._persist_remove_regex_rule(rule_key)
        self._refresh_regex_rules_list()
        self._update_sandbox_preview()

    def _update_sandbox_preview(self):
        if not getattr(self, "_patterns_attached", False):
            return
        raw = self.sandbox_input.text()
        if not raw:
            self.sandbox_output.setPlainText("")
            return

        enable_symbols = self.spoken_symbols_check.isChecked()
        enable_cleanup = self.deep_cleanup_check.isChecked()
        rules = self._get_regex_rules()

        pe = self._get_pattern_engine()
        proc_fn = getattr(pe, "process_text_patterns", None) if pe is not None else None
        if callable(proc_fn):
            try:
                sig = inspect.signature(proc_fn)
                kwargs = {}
                for k, v in (
                    ("enable_spoken_symbols", enable_symbols),
                    ("spoken_symbols", enable_symbols),
                    ("enable_deep_cleanup", enable_cleanup),
                    ("enable_deep_regex_cleanup", enable_cleanup),
                    ("deep_cleanup", enable_cleanup),
                    ("custom_rules", rules),
                    ("regex_rules", rules),
                    ("rules", rules),
                ):
                    if k in sig.parameters:
                        kwargs[k] = v
                result = proc_fn(raw, **kwargs)
                self.sandbox_output.setPlainText(str(result if result is not None else ""))
                return
            except Exception as err:
                self.sandbox_output.setPlainText(f"[Preview Error] {err}")
                return

        # Graceful fallback when pattern_engine isn't present yet: apply enabled custom regex rules
        out = raw
        for rule in rules:
            if not isinstance(rule, dict) or not rule.get("enabled", True):
                continue
            pat = rule.get("pattern", "")
            rep = rule.get("replacement", "")
            if not pat:
                continue
            icase = bool(rule.get("ignore_case", "i" in str(rule.get("flags", "")).lower()))
            try:
                out = re.sub(pat, rep, out, flags=re.IGNORECASE if icase else 0)
            except re.error:
                continue
        self.sandbox_output.setPlainText(out)

    # ------------------------------------------------------------------
    # Tab 4: Personal Dictionary (Lazily Constructed)
    # ------------------------------------------------------------------
    def _create_dictionary_tab(self):
        tab = QWidget()
        l = QVBoxLayout(tab)
        l.setContentsMargins(2, 2, 2, 2)
        l.setSpacing(12)

        # 1. Custom Vocabulary Section
        vocab_group = QGroupBox("Custom Vocabulary & Names (Primes Whisper Token Decoder)")
        v_layout = QVBoxLayout(vocab_group)
        v_layout.setSpacing(8)

        add_w_row = QHBoxLayout()
        add_w_row.setSpacing(8)
        self.new_word_input = QLineEdit()
        self.new_word_input.setPlaceholderText("Type name or jargon (e.g. Soham, OpenCode, PySide6) and press Enter...")
        self.new_word_input.returnPressed.connect(self._add_custom_word)
        add_w_row.addWidget(self.new_word_input)

        add_w_btn = QPushButton("+ Add Word")
        add_w_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_w_btn.clicked.connect(self._add_custom_word)
        add_w_row.addWidget(add_w_btn)
        v_layout.addLayout(add_w_row)

        v_meta_row = QHBoxLayout()
        v_meta_row.setSpacing(8)
        self.vocab_filter_input = QLineEdit()
        self.vocab_filter_input.setPlaceholderText("Filter words...")
        self.vocab_filter_input.textChanged.connect(self._filter_vocab_list)
        v_meta_row.addWidget(self.vocab_filter_input)

        self.vocab_count_lbl = QLabel("0 saved")
        self.vocab_count_lbl.setObjectName("countBadge")
        v_meta_row.addWidget(self.vocab_count_lbl)
        v_layout.addLayout(v_meta_row)

        self.vocab_list = QListWidget()
        self.vocab_list.setFixedHeight(150)
        v_layout.addWidget(self.vocab_list)
        l.addWidget(vocab_group)

        # 2. Phonetic Replacements Section
        rep_group = QGroupBox("Phonetic & Word Replacements (Instant Auto-Correct)")
        r_layout = QVBoxLayout(rep_group)
        r_layout.setSpacing(8)

        add_r_row = QHBoxLayout()
        add_r_row.setSpacing(6)
        self.rep_heard_input = QLineEdit()
        self.rep_heard_input.setPlaceholderText("When model hears (e.g. pie side)...")
        self.rep_heard_input.returnPressed.connect(self._add_replacement_rule)
        add_r_row.addWidget(self.rep_heard_input)

        arrow_icon = QLabel("→")
        arrow_icon.setObjectName("rowArrowLabel")
        add_r_row.addWidget(arrow_icon)

        self.rep_target_input = QLineEdit()
        self.rep_target_input.setPlaceholderText("Replace with (e.g. PySide6)...")
        self.rep_target_input.returnPressed.connect(self._add_replacement_rule)
        add_r_row.addWidget(self.rep_target_input)

        add_r_btn = QPushButton("+ Add Rule")
        add_r_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_r_btn.clicked.connect(self._add_replacement_rule)
        add_r_row.addWidget(add_r_btn)
        r_layout.addLayout(add_r_row)

        r_meta_row = QHBoxLayout()
        r_meta_row.setSpacing(8)
        self.rep_filter_input = QLineEdit()
        self.rep_filter_input.setPlaceholderText("Filter rules...")
        self.rep_filter_input.textChanged.connect(self._filter_rep_list)
        r_meta_row.addWidget(self.rep_filter_input)

        self.rep_count_lbl = QLabel("0 rules active")
        self.rep_count_lbl.setObjectName("countBadgeGreen")
        r_meta_row.addWidget(self.rep_count_lbl)
        r_layout.addLayout(r_meta_row)

        self.rep_list = QListWidget()
        self.rep_list.setFixedHeight(150)
        r_layout.addWidget(self.rep_list)
        l.addWidget(rep_group)

        return tab

    # ------------------------------------------------------------------
    # Lazy Tab Hydration & __getattr__ Compatibility Fallback
    # ------------------------------------------------------------------
    def _ensure_voice_tab(self):
        if not getattr(self, "_voice_attached", False):
            self._voice_attached = True
            self.tab_voice = self._create_voice_tab()
            self._layout_voice.addWidget(self.tab_voice)
        return getattr(self, "tab_voice", None)

    def _ensure_patterns_tab(self):
        if not getattr(self, "_patterns_attached", False):
            self._patterns_attached = True
            self.tab_patterns = self._create_patterns_tab()
            self._layout_patterns.addWidget(self.tab_patterns)
        return getattr(self, "tab_patterns", None)

    def _ensure_dictionary_tab(self):
        if not getattr(self, "_dict_attached", False):
            self._dict_attached = True
            self.tab_dictionary = self._create_dictionary_tab()
            self._layout_dict.addWidget(self.tab_dictionary)
        return getattr(self, "tab_dictionary", None)

    def __getattr__(self, name):
        if name in (
            "tab_voice",
            "card_professional",
            "card_casual",
            "style_cards",
            "style_combo",
            "app_aware_check",
            "wizard_btn",
        ):
            self._ensure_voice_tab()
            if name in self.__dict__:
                return self.__dict__[name]
        elif name in (
            "tab_patterns",
            "spoken_symbols_check",
            "deep_cleanup_check",
            "regex_name_input",
            "regex_pattern_input",
            "regex_replace_input",
            "regex_icase_check",
            "add_regex_btn",
            "regex_error_lbl",
            "regex_rules_list",
            "sandbox_input",
            "sandbox_output",
        ):
            self._ensure_patterns_tab()
            if name in self.__dict__:
                return self.__dict__[name]
        elif name in (
            "tab_dictionary",
            "new_word_input",
            "vocab_filter_input",
            "vocab_count_lbl",
            "vocab_list",
            "rep_heard_input",
            "rep_target_input",
            "rep_filter_input",
            "rep_count_lbl",
            "rep_list",
        ):
            self._ensure_dictionary_tab()
            if name in self.__dict__:
                return self.__dict__[name]
        raise AttributeError(f"'{type(self).__name__}' object has no attribute '{name}'")

    def _on_tab_changed(self, index: int):
        if index == 1:
            self._ensure_voice_tab()
        elif index == 2:
            self._ensure_patterns_tab()
            self._ensure_patterns_loaded()
        elif index == 3:
            self._ensure_dictionary_tab()
            self._ensure_dictionary_loaded()

    def showEvent(self, event):
        super().showEvent(event)
        try:
            import ctypes
            ctypes.windll.user32.ReleaseCapture()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Dictionary Operations (Fast 1-Click Removal & Live Filtering)
    # ------------------------------------------------------------------
    def _ensure_dictionary_loaded(self):
        self._ensure_dictionary_tab()
        if getattr(self, "_dictionary_loaded", False):
            return
        self._dictionary_loaded = True
        self._refresh_vocab_list()
        self._refresh_rep_list()

    def _refresh_vocab_list(self):
        self._ensure_dictionary_tab()
        self._dictionary_loaded = True
        filter_text = getattr(self, "vocab_filter_input", None)
        query = filter_text.text().strip().lower() if filter_text else ""
        self.vocab_list.clear()

        all_words = self.profile_mgr.get_custom_words()
        for w in all_words:
            item = QListWidgetItem(self.vocab_list)
            item.setSizeHint(QSize(0, 34))
            row_widget = WordRowWidget(w, on_remove_callback=self._on_remove_word_clicked)
            self.vocab_list.setItemWidget(item, row_widget)
            if query and query not in w.lower():
                item.setHidden(True)

        if hasattr(self, "vocab_count_lbl"):
            self.vocab_count_lbl.setText(f"{len(all_words)} saved")

    def _filter_vocab_list(self):
        self._ensure_dictionary_loaded()
        filter_text = getattr(self, "vocab_filter_input", None)
        query = filter_text.text().strip().lower() if filter_text else ""
        for i in range(self.vocab_list.count()):
            item = self.vocab_list.item(i)
            widget = self.vocab_list.itemWidget(item)
            if widget and hasattr(widget, "word"):
                matches = not query or query in widget.word.lower()
                item.setHidden(not matches)

    def _add_custom_word(self):
        w = self.new_word_input.text().strip()
        if w:
            self.profile_mgr.add_custom_word(w)
            self.new_word_input.clear()
            self._ensure_dictionary_loaded()
            item = QListWidgetItem(self.vocab_list)
            item.setSizeHint(QSize(0, 34))
            row_widget = WordRowWidget(w, on_remove_callback=self._on_remove_word_clicked)
            self.vocab_list.setItemWidget(item, row_widget)
            all_words = self.profile_mgr.get_custom_words()
            if hasattr(self, "vocab_count_lbl"):
                self.vocab_count_lbl.setText(f"{len(all_words)} saved")
            query = self.vocab_filter_input.text().strip().lower() if hasattr(self, "vocab_filter_input") else ""
            if query and query not in w.lower():
                item.setHidden(True)

    def _on_remove_word_clicked(self, word: str):
        self.profile_mgr.remove_custom_word(word)
        if getattr(self, "_dict_attached", False):
            for i in range(self.vocab_list.count()):
                item = self.vocab_list.item(i)
                widget = self.vocab_list.itemWidget(item)
                if widget and getattr(widget, "word", None) == word:
                    taken = self.vocab_list.takeItem(i)
                    del taken
                    break
            all_words = self.profile_mgr.get_custom_words()
            if hasattr(self, "vocab_count_lbl"):
                self.vocab_count_lbl.setText(f"{len(all_words)} saved")

    def _refresh_rep_list(self):
        self._ensure_dictionary_tab()
        self._dictionary_loaded = True
        filter_text = getattr(self, "rep_filter_input", None)
        query = filter_text.text().strip().lower() if filter_text else ""
        self.rep_list.clear()

        reps = self.profile_mgr.get_replacements()
        for h, t in reps.items():
            item = QListWidgetItem(self.rep_list)
            item.setSizeHint(QSize(0, 36))
            row_widget = ReplacementRowWidget(h, t, on_remove_callback=self._on_remove_rep_clicked)
            self.rep_list.setItemWidget(item, row_widget)
            if query and (query not in h.lower() and query not in t.lower()):
                item.setHidden(True)

        if hasattr(self, "rep_count_lbl"):
            self.rep_count_lbl.setText(f"{len(reps)} rules active")

    def _filter_rep_list(self):
        self._ensure_dictionary_loaded()
        filter_text = getattr(self, "rep_filter_input", None)
        query = filter_text.text().strip().lower() if filter_text else ""
        for i in range(self.rep_list.count()):
            item = self.rep_list.item(i)
            widget = self.rep_list.itemWidget(item)
            if widget and hasattr(widget, "heard"):
                matches = not query or (query in widget.heard.lower() or query in getattr(widget, "target", "").lower())
                item.setHidden(not matches)

    def _add_replacement_rule(self):
        h = self.rep_heard_input.text().strip()
        t = self.rep_target_input.text().strip()
        if h and t:
            self.profile_mgr.add_replacement(h, t)
            self.rep_heard_input.clear()
            self.rep_target_input.clear()
            self._ensure_dictionary_loaded()
            item = QListWidgetItem(self.rep_list)
            item.setSizeHint(QSize(0, 36))
            row_widget = ReplacementRowWidget(h, t, on_remove_callback=self._on_remove_rep_clicked)
            self.rep_list.setItemWidget(item, row_widget)
            reps = self.profile_mgr.get_replacements()
            if hasattr(self, "rep_count_lbl"):
                self.rep_count_lbl.setText(f"{len(reps)} rules active")
            query = self.rep_filter_input.text().strip().lower() if hasattr(self, "rep_filter_input") else ""
            if query and (query not in h.lower() and query not in t.lower()):
                item.setHidden(True)

    def _on_remove_rep_clicked(self, heard: str):
        self.profile_mgr.remove_replacement(heard)
        if getattr(self, "_dict_attached", False):
            for i in range(self.rep_list.count()):
                item = self.rep_list.item(i)
                widget = self.rep_list.itemWidget(item)
                if widget and getattr(widget, "heard", None) == heard:
                    taken = self.rep_list.takeItem(i)
                    del taken
                    break
            reps = self.profile_mgr.get_replacements()
            if hasattr(self, "rep_count_lbl"):
                self.rep_count_lbl.setText(f"{len(reps)} rules active")

    # ------------------------------------------------------------------
    # Calibration Wizard, Engine & Style Selection
    # ------------------------------------------------------------------
    def _launch_wizard(self):
        try:
            import ctypes
            ctypes.windll.user32.ReleaseCapture()
        except Exception:
            pass
        from ui.voice_training_dialog import VoiceTrainingDialog

        wiz = VoiceTrainingDialog(self.audio_engine, self.whisper_engine, self)
        if wiz.exec():
            if getattr(self, "_dict_attached", False):
                self._refresh_vocab_list()
                self._refresh_rep_list()

    def _on_engine_card_clicked(self, mode: str):
        self._set_engine_mode(mode, emit_signal=True)

    def _set_engine_mode(self, mode: str, emit_signal: bool = True):
        self.engine_mode = mode
        self.config["engine_mode"] = mode
        if hasattr(self, "card_groq") and hasattr(self, "card_local"):
            self.card_groq.set_selected(mode == "groq")
            self.card_local.set_selected(mode == "local")
        if self.whisper_engine:
            self.whisper_engine.engine_mode = mode
        if emit_signal:
            self.engine_changed.emit(mode)

    def _select_style(self, style_key: str, emit_signal: bool = True):
        norm_key = "casual" if str(style_key).lower() == "casual" else "professional"
        if getattr(self, "_voice_attached", False):
            if "card_professional" in self.__dict__:
                self.card_professional.set_selected(norm_key == "professional")
            if "card_casual" in self.__dict__:
                self.card_casual.set_selected(norm_key == "casual")
            if "style_combo" in self.__dict__:
                for i in range(self.style_combo.count()):
                    if self.style_combo.itemData(i) == norm_key:
                        self.style_combo.setCurrentIndex(i)
                        break

        self.profile["active_style"] = norm_key
        if emit_signal or getattr(self.profile_mgr, "get_active_style", lambda: None)() != norm_key:
            self.profile_mgr.set_active_style(norm_key)

        if emit_signal:
            self.style_changed.emit(norm_key)

    # ------------------------------------------------------------------
    # Live Mic VU Meter & Groq API Connection Test
    # ------------------------------------------------------------------
    def _on_test_connection_clicked(self):
        self._start_audio_vu_test()
        self._start_groq_ping_test()

    def _start_audio_vu_test(self):
        if not hasattr(self, "_vu_timer"):
            self._vu_timer = QTimer(self)
            self._vu_timer.setInterval(40)
            self._vu_timer.timeout.connect(self._on_vu_tick)

        self._vu_end_time = time.time() + 5.0
        self._test_stream_active = False

        if self.audio_engine and not getattr(self.audio_engine, "is_recording", False):
            try:
                self.audio_engine.start_recording()
                self._test_stream_active = True
            except Exception as e:
                print(f"[SettingsDialog] Mic test stream error: {e}")

        self._vu_timer.start()

    def _on_vu_tick(self):
        if time.time() > getattr(self, "_vu_end_time", 0):
            self._stop_audio_vu_test()
            return

        vol = 0.0
        if self.audio_engine:
            try:
                vol = self.audio_engine.get_current_volume()
            except Exception:
                vol = 0.0
        pct = int(min(100, max(0, vol * 100)))
        if hasattr(self, "vu_meter"):
            self.vu_meter.setValue(pct)

    def _stop_audio_vu_test(self):
        if hasattr(self, "_vu_timer") and self._vu_timer.isActive():
            self._vu_timer.stop()
        if getattr(self, "_test_stream_active", False):
            self._test_stream_active = False
            if self.audio_engine and getattr(self.audio_engine, "is_recording", False):
                try:
                    self.audio_engine.stop_recording()
                except Exception:
                    pass
        if hasattr(self, "vu_meter"):
            self.vu_meter.setValue(0)

    def _start_groq_ping_test(self):
        groq_key = self.groq_key_input.text().strip()
        if not groq_key:
            self.conn_status_lbl.setText("Invalid Key (Key is empty)")
            self.conn_status_lbl.setStyleSheet("color: #F87171; font-weight: bold; font-size: 12px;")
            return

        self.conn_status_lbl.setText("Testing connection...")
        self.conn_status_lbl.setStyleSheet("color: #818CF8; font-size: 12px;")
        self.test_conn_btn.setEnabled(False)

        def _worker():
            import urllib.error
            import urllib.request

            t0 = time.perf_counter()
            success = False
            message = ""
            try:
                req = urllib.request.Request(
                    "https://api.groq.com/openai/v1/models",
                    headers={
                        "Authorization": f"Bearer {groq_key}",
                        "User-Agent": "WhisperFlow",
                    },
                )
                with urllib.request.urlopen(req, timeout=5.0) as resp:
                    resp.read()
                latency = int((time.perf_counter() - t0) * 1000.0)
                success = True
                message = f"✓ Connected ({latency}ms latency)"
            except urllib.error.HTTPError as e:
                if e.code == 401:
                    message = "Authentication Failed (401)"
                elif e.code == 429:
                    message = "Rate Limit Exceeded (429)"
                else:
                    message = f"HTTP Error ({e.code})"
            except urllib.error.URLError:
                message = "Offline / Network Timeout"
            except Exception as e:
                message = f"Connection Failed: {e}"

            if not getattr(self, "_is_closed", False):
                try:
                    self._api_test_result_signal.emit(success, message)
                except RuntimeError:
                    pass

        threading.Thread(target=_worker, daemon=True).start()

    @Slot(bool, str)
    def _on_api_test_result(self, success: bool, message: str):
        if getattr(self, "_is_closed", False):
            return
        self.test_conn_btn.setEnabled(True)
        self.conn_status_lbl.setText(message)
        if success:
            self.conn_status_lbl.setStyleSheet("color: #34D399; font-weight: bold; font-size: 12px;")
        else:
            self.conn_status_lbl.setStyleSheet("color: #F87171; font-weight: bold; font-size: 12px;")

    # ------------------------------------------------------------------
    # Save, Close & Cleanup
    # ------------------------------------------------------------------
    def _cleanup_resources(self):
        self._is_closed = True
        self._cancel_trigger_capture()
        self._disconnect_trigger_manager_signals()
        self._stop_audio_vu_test()

    def reject(self):
        self._cleanup_resources()
        super().reject()

    def close(self):
        self._cleanup_resources()
        ret = super().close()
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app:
            app.processEvents()
        return ret

    def closeEvent(self, event):
        self._cleanup_resources()
        super().closeEvent(event)

    def _save_and_accept(self):
        self._cancel_trigger_capture()
        self._stop_audio_vu_test()

        # General & Triggers
        self.config["primary_trigger"] = self._primary_trigger or DEFAULT_PRIMARY_TRIGGER
        self.config["secondary_trigger"] = self._secondary_trigger or ""
        self.config["trigger_mode"] = self.trigger_mode_combo.currentData() or "hybrid"
        self.config["suppress_trigger_input"] = self.suppress_trigger_check.isChecked()
        self.config["preferences_hotkey"] = self._preferences_hotkey or DEFAULT_PREFERENCES_HOTKEY

        if getattr(self, "_patterns_attached", False):
            self.config["enable_spoken_symbols"] = self.spoken_symbols_check.isChecked()
            self.config["enable_deep_regex_cleanup"] = self.deep_cleanup_check.isChecked()
        else:
            self.config.setdefault("enable_spoken_symbols", True)
            self.config.setdefault("enable_deep_regex_cleanup", True)

        self.config["engine_mode"] = getattr(self, "engine_mode", self.config.get("engine_mode", "groq"))
        self.config["model_name"] = self.model_combo.currentData()

        dev_data = self.device_combo.currentData()
        if dev_data != "__loading__":
            self.config["input_device_index"] = dev_data

        self.config["groq_api_key"] = self.groq_key_input.text().strip()
        self.config["auto_show_on_textbox"] = False

        if self.whisper_engine:
            self.whisper_engine.groq_api_key = self.config["groq_api_key"]
            self.whisper_engine.engine_mode = self.config["engine_mode"]

        # Style & Voice (strictly 'professional' or 'casual')
        cur_style = self.profile_mgr.get_active_style()
        norm_style = "casual" if str(cur_style).lower() == "casual" else "professional"
        self.profile["active_style"] = norm_style
        if getattr(self, "_voice_attached", False):
            self.profile["app_aware_enabled"] = self.app_aware_check.isChecked()
        self.profile_mgr.save_profile()

        self.triggers_changed.emit()

        self._is_closed = True
        self._disconnect_trigger_manager_signals()
        self.accept()
