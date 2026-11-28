import math
import ctypes
from PySide6.QtCore import Qt, QPoint, QPointF, QTimer, Signal, Slot, QRectF
from PySide6.QtWidgets import QWidget, QMenu, QApplication
from PySide6.QtGui import (
    QPainter,
    QColor,
    QBrush,
    QPen,
    QPainterPath,
    QLinearGradient,
    QRadialGradient,
    QFont,
    QGuiApplication,
    QCursor,
)

user32 = ctypes.windll.user32
GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOPMOST = 0x00000008

WM_SHOW_WHISPER_FLOW = user32.RegisterWindowMessageW("WHISPER_FLOW_SHOW_WIDGET_V3")

WM_NCLBUTTONDOWN = 0x00A1
HTCAPTION = 2

STATE_IDLE = "idle"
STATE_RECORDING = "recording"
STATE_TRANSCRIBING = "transcribing"
STATE_PASTED = "pasted"

# Ultra-Minimal Wispr Flow Matte Obsidian Palette
COLOR_OBSIDIAN_BG = QColor(9, 9, 12, 246)          # #09090C deep matte obsidian
COLOR_EMERALD = QColor("#10B981")                  # Minimal pasted emerald accent
COLOR_WHITE = QColor("#FFFFFF")
COLOR_WAVE_CENTER = QColor(255, 255, 255, 245)     # Pure crisp white center bars
COLOR_WAVE_OUTER = QColor(203, 213, 225, 175)      # Subtle tapered outer bars
COLOR_CANCEL_IDLE = QColor(226, 232, 240, 195)     # Quiet monochrome X on pill hover
COLOR_CANCEL_HOVER = QColor(248, 113, 113, 240)    # Soft crimson X when directly hovered


class FloatingWidget(QWidget):
    toggle_recording_requested = Signal()
    cancel_recording_requested = Signal()
    open_settings_requested = Signal()
    open_studio_requested = Signal()  # Kept for signal compatibility
    model_changed = Signal(str)
    engine_changed = Signal(str)
    language_changed = Signal(str)
    style_changed = Signal(str)
    exit_requested = Signal()
    show_requested_from_external = Signal()

    def __init__(self, config, audio_engine):
        super().__init__()
        self.config = config
        self.audio_engine = audio_engine
        self.current_state = STATE_IDLE

        # Window flags: frameless, always-on-top, tool window, never steals focus
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)

        # Ultra-Minimal Wispr Capsule Geometry (96x30px body + 8px shadow margin)
        self.pill_w = 96
        self.pill_h = 30
        self.btn_size = 22
        self.cap_pad = 4
        self.pad_x = 8
        self.pad_y = 8

        self.setFixedSize(self.pill_w + self.pad_x * 2, self.pill_h + self.pad_y * 2)

        # Internal state (settings live in Preferences/Tray, never drawn as text on the pill)
        self.active_engine = self.config.get("engine_mode", "groq")
        self.active_language = self.config.get("language_mode", "hinglish")
        self.active_style = self._resolve_initial_style()
        self.is_hands_free_locked = False

        # Interactive Hover & Drag Tracking
        self._press_pos = QPoint()
        self._is_potential_drag = False
        self._hover_zone = None  # "cancel", "center", or None
        self._is_hovered = False
        self._hover_alpha = 0.0  # Smooth 0.0 -> 1.0 fade for hover-only X cancel

        # Waveform animation (11 crisp centered vertical bars)
        self.num_bars = 11
        self.audio_bars = [0.16] * self.num_bars
        self.pulse_phase = 0.0

        self.anim_timer = QTimer(self)
        self.anim_timer.timeout.connect(self._on_animation_tick)
        self.anim_timer.start(33)  # ~30 FPS

        # Snappy auto-reset timer for pasted state (220ms flash -> STATE_IDLE)
        self.reset_timer = QTimer(self)
        self.reset_timer.setSingleShot(True)
        self.reset_timer.timeout.connect(self._reset_to_idle)

        # Default strictly to bottom-center of the active monitor
        self.position_bottom_center_active_screen()

    def _resolve_initial_style(self) -> str:
        try:
            from voice_profile import VoiceProfileManager
            s = VoiceProfileManager.get_instance().get_active_style()
            if s:
                return str(s).lower()
        except Exception:
            pass
        return str(self.config.get("speech_style", "professional")).lower()

    def position_bottom_center_active_screen(self):
        """Positions the pill horizontally centered and cleanly above the taskbar on the active screen."""
        screen = QGuiApplication.screenAt(QCursor.pos())
        if screen is None:
            screen = QApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        x = avail.x() + (avail.width() - self.width()) // 2
        y = avail.bottom() - self.height() - 18
        self.move(int(x), int(y))

    def _left_btn_rect(self) -> QRectF:
        return QRectF(
            self.pad_x + self.cap_pad,
            self.pad_y + (self.pill_h - self.btn_size) / 2.0,
            self.btn_size,
            self.btn_size,
        )

    def _right_btn_rect(self) -> QRectF:
        return QRectF(
            self.pad_x + self.pill_w - self.cap_pad - self.btn_size,
            self.pad_y + (self.pill_h - self.btn_size) / 2.0,
            self.btn_size,
            self.btn_size,
        )

    def _pill_rect(self) -> QRectF:
        return QRectF(self.pad_x, self.pad_y, self.pill_w, self.pill_h)

    def _hit_test_zone(self, pos: QPointF):
        if not self._pill_rect().contains(pos):
            return None

        # Subtle hover-only cancel zone on the left cap of the pill
        left_c = self._left_btn_rect().center()
        hit_r = (self.btn_size / 2.0) + 2.0
        dx_l = pos.x() - left_c.x()
        dy_l = pos.y() - left_c.y()
        if (dx_l * dx_l + dy_l * dy_l) <= (hit_r * hit_r):
            return "cancel"

        return "center"

    def nativeEvent(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            try:
                from ctypes import wintypes
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_SHOW_WHISPER_FLOW:
                    self.show_requested_from_external.emit()
                    return True, 0
            except Exception:
                pass
        return super().nativeEvent(event_type, message)

    def enterEvent(self, event):
        self._is_hovered = True
        pos = event.position() if hasattr(event, "position") else QPointF(self.mapFromGlobal(QCursor.pos()))
        self._update_hover_zone(self._hit_test_zone(pos))
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._is_hovered = False
        self._update_hover_zone(None)
        super().leaveEvent(event)

    def _update_hover_zone(self, zone):
        if zone != self._hover_zone:
            self._hover_zone = zone
            if zone == "cancel":
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_no_activate()

    def _apply_no_activate(self):
        """Prevent window from stealing keyboard focus when shown or clicked."""
        try:
            hwnd = int(self.winId())
            style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE | WS_EX_TOPMOST)
        except Exception as e:
            print(f"Error setting WS_EX_NOACTIVATE: {e}")

    @Slot(bool)
    def set_hands_free_locked(self, locked: bool):
        """Updates hands-free lock visual badge on the pill."""
        locked_bool = bool(locked)
        if self.is_hands_free_locked != locked_bool:
            self.is_hands_free_locked = locked_bool
            self.update()

    def set_state(self, state, message=None):
        old_state = self.current_state
        self.current_state = state

        if state == STATE_IDLE:
            self.reset_timer.stop()
            self.is_hands_free_locked = False
            self._hover_zone = None
            self._is_hovered = False
            self._hover_alpha = 0.0
        elif old_state == STATE_IDLE and state == STATE_RECORDING:
            self.reset_timer.stop()
            self.audio_bars = [0.16] * self.num_bars
            self.position_bottom_center_active_screen()
        elif state == STATE_RECORDING:
            self.reset_timer.stop()

        self._apply_no_activate()

        if state == STATE_PASTED:
            self.reset_timer.start(220)

        self.update()

    def _reset_to_idle(self):
        if self.current_state == STATE_PASTED:
            self.set_state(STATE_IDLE)

    @Slot(str)
    @Slot(str, str)
    @Slot(str, str, str)
    def update_status_badges(self, engine: str, language: str = "hinglish", style: str | None = None):
        """Updates internal status badges (engine, language, style) without cluttering the pill UI."""
        self.active_engine = engine
        if language is not None:
            self.active_language = language
        if style is not None:
            self.active_style = str(style).lower()
        self.update()

    def _on_animation_tick(self):
        if not self.isVisible() and self.current_state == STATE_IDLE:
            return

        self.pulse_phase += 0.14
        if self.pulse_phase > 2.0 * math.pi:
            self.pulse_phase -= 2.0 * math.pi

        # Smooth hover-fade interpolation for subtle hover-only cancel X
        target_hover = 1.0 if (self._is_hovered and self.current_state == STATE_RECORDING) else 0.0
        if abs(self._hover_alpha - target_hover) > 0.01:
            self._hover_alpha += (target_hover - self._hover_alpha) * 0.35
        else:
            self._hover_alpha = target_hover

        if self.current_state == STATE_RECORDING:
            vol = self.audio_engine.get_current_volume()
            mid = (self.num_bars - 1) / 2.0
            for i in range(self.num_bars):
                center_dist = abs(i - mid) / mid
                taper = max(0.22, 1.0 - (center_dist * 0.65))
                wave_mod = 0.72 + 0.42 * math.sin(self.pulse_phase * 2.6 + i * 0.85)
                idle_breath = 0.13 + 0.05 * math.sin(self.pulse_phase * 1.4 + i * 0.65)
                target = min(1.0, max(idle_breath, vol * taper * wave_mod))
                self.audio_bars[i] = 0.50 * self.audio_bars[i] + 0.50 * target
            self.update()
        elif self.current_state == STATE_TRANSCRIBING:
            self.update()
        elif self.current_state == STATE_PASTED:
            self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.globalPosition().toPoint()
            self._is_potential_drag = True
        elif event.button() == Qt.MouseButton.RightButton:
            user32.ReleaseCapture()
            self._show_context_menu(event.globalPosition().toPoint())

    def mouseMoveEvent(self, event):
        self._update_hover_zone(self._hit_test_zone(event.position()))

        if (event.buttons() & Qt.MouseButton.LeftButton) and self._is_potential_drag:
            dist = (event.globalPosition().toPoint() - self._press_pos).manhattanLength()
            if dist > 6:
                self._is_potential_drag = False
                hwnd = int(self.winId())
                user32.ReleaseCapture()
                user32.SendMessageW(hwnd, WM_NCLBUTTONDOWN, HTCAPTION, 0)

    def mouseReleaseEvent(self, event):
        try:
            user32.ReleaseCapture()
        except Exception:
            pass
        if event.button() == Qt.MouseButton.LeftButton:
            if self._is_potential_drag:
                self._is_potential_drag = False
                if self.current_state == STATE_IDLE:
                    self.toggle_recording_requested.emit()
                else:
                    zone = self._hit_test_zone(event.position())
                    if zone == "cancel":
                        self.cancel_recording_requested.emit()
                    elif zone in ("done", "center"):
                        self.toggle_recording_requested.emit()

    def _show_context_menu(self, pos):
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu {
                background-color: #0B0D14;
                color: #F1F5F9;
                border: 1px solid rgba(255, 255, 255, 0.14);
                border-radius: 10px;
                padding: 6px;
                font-family: 'Segoe UI', sans-serif;
                font-size: 13px;
            }
            QMenu::item {
                padding: 6px 20px;
                border-radius: 6px;
            }
            QMenu::item:selected {
                background-color: #4F46E5;
                color: #FFFFFF;
            }
            QMenu::separator {
                height: 1px;
                background-color: rgba(255, 255, 255, 0.10);
                margin: 4px 8px;
            }
        """)

        # Speech Style submenu (Professional & Casual only)
        from voice_profile import VoiceProfileManager
        profile_mgr = VoiceProfileManager.get_instance()
        raw_style = (self.active_style or profile_mgr.get_active_style() or "professional").lower()
        cur_style = "casual" if raw_style == "casual" else "professional"

        style_menu = menu.addMenu(f"Style: {'Casual' if cur_style == 'casual' else 'Professional'}")
        style_menu.setStyleSheet(menu.styleSheet())
        for label, key in [("Professional", "professional"), ("Casual", "casual")]:
            act = style_menu.addAction(label)
            if key == cur_style:
                act.setIconText("✓")

            def _make_style_handler(s_key=key):
                def _h():
                    profile_mgr.set_active_style(s_key)
                    self.active_style = s_key
                    self.style_changed.emit(s_key)
                    self.update()
                return _h

            act.triggered.connect(_make_style_handler(key))

        # Engine submenu
        cur_engine = (getattr(self, "active_engine", None) or self.config.get("engine_mode", "groq")).lower()
        engine_menu = menu.addMenu(f"Engine: {'Groq Cloud' if cur_engine != 'local' else 'Local CPU'}")
        engine_menu.setStyleSheet(menu.styleSheet())
        for e_label, e_key in [("Groq Cloud (0% CPU)", "groq"), ("Local CPU (int8 Offline)", "local")]:
            act = engine_menu.addAction(e_label)
            if e_key == cur_engine:
                act.setIconText("✓")

            def _make_e_handler(k=e_key):
                def _h():
                    self.active_engine = k
                    self.config["engine_mode"] = k
                    self.engine_changed.emit(k)
                    self.update()
                return _h

            act.triggered.connect(_make_e_handler(e_key))

        # Language submenu
        cur_lang = (getattr(self, "active_language", None) or self.config.get("language_mode", "hinglish")).lower()
        lang_menu = menu.addMenu(
            f"Language: {'Hinglish' if cur_lang in ('hinglish', 'hi-en', 'hi') else 'English'}"
        )
        lang_menu.setStyleSheet(menu.styleSheet())
        for l_label, l_key in [("Hinglish (Hindi + English)", "hinglish"), ("English Only", "en")]:
            act = lang_menu.addAction(l_label)
            if l_key == cur_lang:
                act.setIconText("✓")

            def _make_l_handler(k=l_key):
                def _h():
                    self.active_language = k
                    self.config["language_mode"] = k
                    self.language_changed.emit(k)
                    self.update()
                return _h

            act.triggered.connect(_make_l_handler(l_key))

        menu.addSeparator()

        settings_action = menu.addAction("Preferences & Microphone...")
        settings_action.triggered.connect(lambda: QTimer.singleShot(0, self.open_settings_requested.emit))

        menu.addSeparator()

        exit_action = menu.addAction("Quit Whisper Flow")
        exit_action.triggered.connect(lambda: QTimer.singleShot(0, self.exit_requested.emit))

        user32.ReleaseCapture()
        menu.exec(pos)

    def _blend_color(self, c1: QColor, c2: QColor, t: float) -> QColor:
        t = max(0.0, min(1.0, t))
        return QColor(
            int(c1.red() + (c2.red() - c1.red()) * t),
            int(c1.green() + (c2.green() - c1.green()) * t),
            int(c1.blue() + (c2.blue() - c1.blue()) * t),
            int(c1.alpha() + (c2.alpha() - c1.alpha()) * t),
        )

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        pill_rect = self._pill_rect()
        pill_r = pill_rect.height() / 2.0
        cy_mid = pill_rect.center().y()
        cx_mid = pill_rect.center().x()

        # ── 1. Clean Soft Elevation Shadow (no double halo rings) ─────────
        for spread, alpha in ((4.0, 14), (2.0, 26), (0.8, 38)):
            shadow_rect = pill_rect.adjusted(-spread, -spread + 1.5, spread, spread + 2.0)
            shadow_path = QPainterPath()
            shadow_path.addRoundedRect(shadow_rect, pill_r + spread, pill_r + spread)
            painter.fillPath(shadow_path, QBrush(QColor(0, 0, 0, alpha)))

        # ── 2. Deep Matte Black Capsule Body ──────────────────────────────
        pill_path = QPainterPath()
        pill_path.addRoundedRect(pill_rect, pill_r, pill_r)
        painter.fillPath(pill_path, QBrush(COLOR_OBSIDIAN_BG))

        # Ultra-subtle vertical top specular gradient for glass depth
        sheen = QLinearGradient(pill_rect.left(), pill_rect.top(), pill_rect.left(), pill_rect.bottom())
        sheen.setColorAt(0.0, QColor(255, 255, 255, 13))
        sheen.setColorAt(0.42, QColor(255, 255, 255, 2))
        sheen.setColorAt(1.0, QColor(0, 0, 0, 14))
        painter.fillPath(pill_path, QBrush(sheen))

        # Razor-thin 1px translucent glass rim
        if self.current_state == STATE_PASTED:
            rim_color = QColor(16, 185, 129, 195)
        elif self._is_hovered:
            rim_color = QColor(255, 255, 255, 58)
        else:
            rim_color = QColor(255, 255, 255, 34)

        painter.setPen(QPen(rim_color, 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(pill_path)

        # ── 3. Content: Pure Waveform / Shimmer / Checkmark ───────────────
        if self.current_state == STATE_PASTED:
            # Minimalist centered emerald checkmark flash
            pen_ok = QPen(
                COLOR_EMERALD,
                2.0,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
            painter.setPen(pen_ok)
            painter.drawLine(QPointF(cx_mid - 4.8, cy_mid + 0.4), QPointF(cx_mid - 1.2, cy_mid + 3.8))
            painter.drawLine(QPointF(cx_mid - 1.2, cy_mid + 3.8), QPointF(cx_mid + 5.2, cy_mid - 3.6))
            return

        # Smoothly reveal subtle monochrome × on the left cap ONLY when hovered while recording
        hover_a = self._hover_alpha if self.current_state == STATE_RECORDING else 0.0
        wave_shift_x = 7.5 * hover_a

        if hover_a > 0.02:
            left_rect = self._left_btn_rect()
            cx_l = left_rect.center().x()
            cy_l = left_rect.center().y()
            cancel_hovered = self._hover_zone == "cancel"

            base_col = COLOR_CANCEL_HOVER if cancel_hovered else COLOR_CANCEL_IDLE
            icon_col = QColor(base_col.red(), base_col.green(), base_col.blue(), int(base_col.alpha() * hover_a))
            painter.setPen(QPen(icon_col, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            d = 3.3
            painter.drawLine(QPointF(cx_l - d, cy_l - d), QPointF(cx_l + d, cy_l + d))
            painter.drawLine(QPointF(cx_l - d, cy_l + d), QPointF(cx_l + d, cy_l - d))

        # Centered 11 crisp rounded vertical waveform bars (zero text, zero badges)
        bar_w = 2.2
        bar_step = 5.0 if hover_a < 0.02 else (5.0 - 0.65 * hover_a)
        total_wave_w = (self.num_bars - 1) * bar_step + bar_w
        wave_start_x = (cx_mid - total_wave_w / 2.0) + wave_shift_x
        mid_idx = (self.num_bars - 1) / 2.0

        painter.setPen(Qt.PenStyle.NoPen)
        for i in range(self.num_bars):
            bx = wave_start_x + i * bar_step
            edge_ratio = abs(i - mid_idx) / mid_idx

            if self.current_state == STATE_RECORDING:
                bh = max(2.8, self.audio_bars[i] * 16.5)
                bar_color = self._blend_color(COLOR_WAVE_CENTER, COLOR_WAVE_OUTER, edge_ratio * 0.75)
            elif self.current_state == STATE_TRANSCRIBING:
                # Minimal flowing white shimmer across the bars
                wave = (math.sin(self.pulse_phase * 2.9 - i * 0.55) + 1.0) / 2.0
                bh = 2.8 + (wave ** 1.6) * 10.5
                alpha = int(95 + 155 * wave)
                bar_color = QColor(248, 250, 252, alpha)
            else:
                taper = max(0.25, 1.0 - edge_ratio * 0.7)
                bh = 2.6 + taper * 5.0
                bar_color = QColor(226, 232, 240, 150)

            painter.setBrush(QBrush(bar_color))
            bar_rect = QRectF(bx, cy_mid - bh / 2.0, bar_w, bh)
            painter.drawRoundedRect(bar_rect, bar_w / 2.0, bar_w / 2.0)
