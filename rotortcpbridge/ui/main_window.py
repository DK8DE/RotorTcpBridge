"""Hauptfenster der RotorTcpBridge-Anwendung."""

from __future__ import annotations

import sys
import time
import threading
from functools import partial

from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QSystemTrayIcon,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QPushButton,
    QFormLayout,
)
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices, QFont, QGuiApplication
from PySide6.QtCore import QEvent, QEventLoop, QUrl, Qt, QTimer, Signal

from .antenna_sync import AntennaSelectionBridge

# Jog-Aktionen die Auto-Repeat unterstützen (Taste halten → Schritt wiederholen)
_JOG_REPEAT_ACTIONS: frozenset[str] = frozenset(
    {"target_plus", "target_minus", "el_target_plus", "el_target_minus"}
)


class _JogRepeatController:
    """Auto-Wiederholung für Jog-Hotkeys.

    Erste Ausführung: sofort beim Tastendruck (durch den Aufrufer).
    Nach ``delay_ms`` wird der Schritt wiederholt solange die Taste physisch
    gedrückt bleibt (geprüft per ``GetAsyncKeyState``).
    Bei ``delay_ms == 0`` ist der Auto-Repeat deaktiviert.
    """

    def __init__(self) -> None:
        self._timer: QTimer | None = None
        self._current_action: str | None = None
        self._current_vk: int | None = None
        self._execute_cb = None
        self._vk_getter = None
        self._delay_getter = None
        if sys.platform == "win32":
            try:
                import ctypes as _ct
                self._user32 = _ct.WinDLL("user32", use_last_error=True)
            except Exception:
                self._user32 = None
        else:
            self._user32 = None

    def setup(self, parent: QWidget, execute_cb, vk_getter, delay_getter) -> None:
        """Bindung: execute_cb(action), vk_getter(action)→int|None, delay_getter()→int."""
        self._execute_cb = execute_cb
        self._vk_getter = vk_getter
        self._delay_getter = delay_getter
        if self._timer is None:
            self._timer = QTimer(parent)
            self._timer.setSingleShot(False)
            self._timer.timeout.connect(self._on_tick)

    def arm(self, action: str) -> None:
        """Nach dem ersten Tastendruck aufrufen: startet den Repeat-Timer.

        Die erste Ausführung muss der Aufrufer selbst vornehmen.
        """
        delay = 0
        try:
            delay = max(0, int(self._delay_getter()))
        except Exception:
            delay = 0
        if delay == 0:
            return
        vk = None
        try:
            vk = self._vk_getter(action)
        except Exception:
            pass
        self._current_action = action
        self._current_vk = vk
        if self._timer is None:
            return
        self._timer.stop()
        self._timer.setInterval(delay)
        self._timer.start()

    def stop(self) -> None:
        if self._timer is not None:
            self._timer.stop()
        self._current_action = None
        self._current_vk = None

    def _on_tick(self) -> None:
        if self._timer is None or self._current_action is None:
            if self._timer is not None:
                self._timer.stop()
            return
        if self._current_vk is not None and not self._is_key_down(self._current_vk):
            self.stop()
            return
        try:
            if self._execute_cb:
                self._execute_cb(self._current_action)
        except Exception:
            pass

    def _is_key_down(self, vk: int) -> bool:
        if self._user32 is None:
            return False
        try:
            return bool(self._user32.GetAsyncKeyState(int(vk)) & 0x8000)
        except Exception:
            return False

from ..app_icon import get_app_icon
from ..i18n import t, tt
from ..shortcut_actions import (
    antenna_offset_for_compass_slot,
    bump_antenna_target_deg,
    bump_el_target_deg,
    set_antenna_azimuth_deg,
)
from ..rig_bridge.cat_commands import normalize_com_port
from ..net_utils import check_internet
from ..version import APP_VERSION
from ..compass.compass_window import CompassWindow
from .statistics_window import StatisticsWindow
from .led_widget import Led
from .log_window import LogWindow
from .settings_window import SettingsWindow
from .weather_window import WeatherWindow
from .map_window import MAP_WEB_LIVE_INTERVAL_MS, MapWindow
from .about_window import AboutWindow
from .rotor_configuration import CommandButtonsWindow
from ..rotor_overview_service import RotorOverviewService
from .rotor_overview_window import RotorOverviewWindow
from .warnings_errors_window import WarningsErrorsWindow
from .rig_freq_utils import (
    apply_rig_freq_band_alert_styles,
    format_rig_freq_mhz,
    parse_rig_freq_mhz_text,
)
from .ui_utils import px_to_dip
from .theme import apply_theme_mode
from .popup_handlers import ErrorPopupHandler, WarningPopupHandler
from .axis_widget import (
    _make_axis_panel,
    fill_axis_panel,
    retranslate_axis_panel,
    update_axis_homing_visibility,
)



class MainWindow(QMainWindow):
    _encoder_type_changed_ui = Signal()
    _az_max_deg_changed_ui = Signal()
    _rotor_type_changed_ui = Signal()
    _internet_check_finished = Signal(bool)
    _browser_relay_attached = Signal()
    web_profile_switch_requested = Signal(str)

    @staticmethod
    def _hamlib_listener_ports_sorted(ham_cfg: dict) -> list[int]:
        ports: list[int] = []
        for it in ham_cfg.get("listeners") or []:
            if isinstance(it, dict) and it.get("port") not in (None, ""):
                try:
                    ports.append(int(it["port"]))
                except (TypeError, ValueError):
                    pass
        return sorted(set(ports))

    @staticmethod
    def _hamlib_listener_names_by_port(ham_cfg: dict) -> dict[int, str]:
        """Port → freier Anzeigename aus der Konfiguration (Rig-Bridge → Hamlib listeners)."""
        out: dict[int, str] = {}
        for it in ham_cfg.get("listeners") or []:
            if not isinstance(it, dict) or it.get("port") in (None, ""):
                continue
            try:
                p = int(it["port"])
            except (TypeError, ValueError):
                continue
            out[p] = str(it.get("name", "") or "").strip()
        return out

    def _active_rig_view(self) -> dict:
        """Liefert eine flache Sicht auf das aktive Rig-Profil.

        Die ``rig_bridge``-Konfig ist profilbasiert (``rigs`` + ``active_rig_id``).
        Viele UI-Stellen lesen aber weiterhin flache Felder wie ``com_port``
        oder die globalen TCP-Protokolle ``flrig``/``hamlib``. Diese
        Helper-Methode gibt ein Dict zurueck, das das aktive Profil mit
        dem globalen ``enabled``-Flag und den global gepflegten
        ``flrig``/``hamlib``-Settings kombiniert. Fuer alte flache Configs
        wird das Dict unveraendert zurueckgeliefert.
        """
        rb = dict(self.cfg.get("rig_bridge") or {})
        rigs = rb.get("rigs")
        global_flrig = dict(rb.get("flrig") or {}) if isinstance(rb.get("flrig"), dict) else {}
        global_hamlib = dict(rb.get("hamlib") or {}) if isinstance(rb.get("hamlib"), dict) else {}
        if not isinstance(rigs, list):
            # Altform: flache Struktur, direkte Ruecklieferung genuegt.
            return rb
        active_id = str(rb.get("active_rig_id", "") or "")
        active: dict | None = None
        for p in rigs:
            if isinstance(p, dict) and str(p.get("id", "")) == active_id:
                active = p
                break
        if active is None:
            for p in rigs:
                if isinstance(p, dict):
                    active = p
                    break
        if not isinstance(active, dict):
            return {
                "enabled": bool(rb.get("enabled", False)),
                "flrig": global_flrig,
                "hamlib": global_hamlib,
            }
        view = dict(active)
        # Globales enabled UND Profil-enabled muessen True sein, damit
        # die Bruecke als aktiv gilt — dieselbe Logik wie im Manager.
        view["enabled"] = bool(rb.get("enabled", False)) and bool(
            active.get("enabled", True)
        )
        view["active_rig_id"] = active_id
        # Flrig/Hamlib stets aus Top-Level uebernehmen (globale Settings,
        # nicht pro Profil). Fallback: sollte das Profil noch alte Felder
        # tragen, diese nur als Default verwenden.
        view["flrig"] = global_flrig or (
            dict(active.get("flrig") or {}) if isinstance(active.get("flrig"), dict) else {}
        )
        view["hamlib"] = global_hamlib or (
            dict(active.get("hamlib") or {}) if isinstance(active.get("hamlib"), dict) else {}
        )
        return view

    def _srv_led_wrap(self, led: Led) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(0, 2, 0, 0)
        l.addWidget(led)
        return w

    def _apply_hw_led_grace(
        self, led: Led, connected: bool, since_attr: str, now: float
    ) -> None:
        """LED grün bei Link; nach Trennung noch kurz grün (3 s), dann rot."""
        if connected:
            setattr(self, since_attr, None)
            led.set_state(True)
            return
        since = getattr(self, since_attr, None)
        if since is None:
            setattr(self, since_attr, now)
            since = now
        led.set_state((now - float(since)) < 3.0)

    def _ensure_rig_hamlib_extra_rows(self, n_extra: int) -> None:
        """Zusätzliche Hamlib-Zeilen (ab dem 2. konfigurierten Port)."""
        lay = getattr(self, "_lay_hamlib_stack", None)
        if lay is None:
            return
        while len(self._rig_hamlib_extra_rows) < n_extra:
            proto_led = Led(self._srv_led_d, self)
            lbl_hp = QLabel("")
            lbl_hp.setWordWrap(False)
            lbl_hp.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            w_r = QWidget(self)
            hl_r = QHBoxLayout(w_r)
            hl_r.setContentsMargins(0, 0, 0, 0)
            hl_r.setSpacing(px_to_dip(self, 6))
            hl_r.addStretch(1)
            lbl_n = QLabel("")
            lbl_n.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            lbl_n.setMinimumWidth(px_to_dip(self, 72))
            cli_led = Led(self._srv_led_d, self)
            hl_r.addWidget(lbl_n, 0)
            hl_r.addWidget(self._srv_led_wrap(cli_led), 0)
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(px_to_dip(self, 6))
            row.addWidget(self._srv_led_wrap(proto_led))
            row.addWidget(lbl_hp, 1)
            row.addWidget(w_r, 0)
            w = QWidget()
            w.setLayout(row)
            lay.addWidget(w)
            self._rig_hamlib_extra_rows.append((w, proto_led, lbl_hp, lbl_n, cli_led))
        for i, (w, *_rest) in enumerate(self._rig_hamlib_extra_rows):
            w.setVisible(i < n_extra)

    def _ensure_pst_serial_rows(self, n: int) -> None:
        """Zeilen für com0com-/Serial-Listener in der Verbindungsübersicht."""
        lay = getattr(self, "_lay_pst_serial_stack", None)
        if lay is None:
            return
        while len(self._pst_serial_rows) < n:
            led = Led(self._srv_led_d, self)
            lbl = QLabel("")
            lbl.setWordWrap(False)
            lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(px_to_dip(self, 6))
            row.addWidget(self._srv_led_wrap(led))
            row.addWidget(lbl, 1)
            w = QWidget()
            w.setLayout(row)
            lay.addWidget(w)
            self._pst_serial_rows.append((w, led, lbl))
        for i, (w, *_rest) in enumerate(self._pst_serial_rows):
            w.setVisible(i < n)

    def __init__(
        self,
        cfg: dict,
        controller,
        pst_server,
        hw_client,
        save_cfg_cb,
        logbuf,
        udp_ucxlog=None,
        udp_pst=None,
        pst_target_push=None,
        udp_aswatch=None,
        aswatch_bridge=None,
        rig_bridge_manager=None,
        pst_serial=None,
        rotctld_server=None,
        gs232_server=None,
        easycomm_server=None,
        dcu1_server=None,
        n1mm_rotor=None,
        map_webserver=None,
        controller_remote_proxy=None,
        ctrl_hw=None,
    ):
        super().__init__()
        self.cfg = cfg
        self.ctrl = controller
        self.pst = pst_server
        self.hw = hw_client
        self.ctrl_hw = ctrl_hw
        self._controller_remote_proxy = controller_remote_proxy
        self.save_cfg_cb = save_cfg_cb
        self.logbuf = logbuf
        self._udp_ucxlog = udp_ucxlog
        self._udp_pst = udp_pst
        self._pst_target_push = pst_target_push
        self._udp_aswatch = udp_aswatch
        self._rig_bridge_manager = rig_bridge_manager
        self.pst_serial = pst_serial
        self._rotctld_server = rotctld_server
        self._gs232_server = gs232_server
        self._easycomm_server = easycomm_server
        self._dcu1_server = dcu1_server
        self._n1mm_rotor = n1mm_rotor
        self._map_webserver = map_webserver
        if aswatch_bridge is not None:
            try:
                aswatch_bridge.users.connect(
                    self._on_aswatch_users, Qt.ConnectionType.QueuedConnection
                )
                aswatch_bridge.airplanes.connect(
                    self._on_aswatch_aircraft, Qt.ConnectionType.QueuedConnection
                )
                aswatch_bridge.asnearest_summary.connect(
                    self._on_asnearest_summary, Qt.ConnectionType.QueuedConnection
                )
            except Exception:
                pass
        self._hw_off_since: float | None = None
        self._hw_el_off_since: float | None = None
        self._last_title: str = ""
        self._ucxlog_blink_phase = 0
        self._ucxlog_blink_active = False
        self._ucxlog_blink_sequence = (True, False, True, False, True, False, True, False, True)
        self._last_pst_az_d10: int | None = None
        self._pst_udp_blink_phase = 0
        self._pst_udp_blink_active = False
        self._pst_udp_blink_sequence = (True, False, True, False, True, False, True, False, True)
        self._pst_tcp_blink_phase = 0
        self._pst_tcp_blink_active = False
        self._pst_tcp_prev_last_rx_ts = 0.0
        self._pst_tcp_blink_sequence = (True, False, True, False, True, False, True, False, True)
        self._rotctld_blink_phase = 0
        self._rotctld_blink_active = False
        self._rotctld_prev_last_rx_ts = 0.0
        self._rotctld_blink_sequence = (True, False, True, False, True, False, True, False, True)
        self._proto_blink = {
            "gs232": {"phase": 0, "active": False, "prev_rx": 0.0},
            "easycomm": {"phase": 0, "active": False, "prev_rx": 0.0},
            "dcu1": {"phase": 0, "active": False, "prev_rx": 0.0},
            "n1mm": {"phase": 0, "active": False, "prev_rx": 0.0},
        }
        self._aswatch_blink_phase = 0
        self._aswatch_blink_active = False
        self._aswatch_blink_sequence = (True, False, True, False, True, False, True, False, True)
        self._rig_serial_blink_phase = 0
        self._rig_serial_blink_active = False
        self._rig_flrig_blink_phase = 0
        self._rig_flrig_blink_active = False
        self._rig_hamlib_blink_phase: dict[int, int] = {}
        self._rig_hamlib_blink_active: dict[int, bool] = {}
        self._rig_blink_sequence = (True, False, True, False, True, False, True, False, True)
        self._last_rig_srv_vis: tuple | None = None
        self._rig_hamlib_extra_rows: list[tuple[QWidget, Led, QLabel, QLabel, Led]] = []
        self._pst_serial_rows: list[tuple[QWidget, Led, QLabel]] = []
        self._pst_serial_blink: dict[str, dict] = {}
        self._last_pst_serial_vis: tuple | None = None
        self._last_srv_rows_vis: tuple | None = None
        self._aswatch_markers_last: list = []
        self._aswatch_aircraft_last: list = []
        self._asnearest_summary_last: list = []
        self._actions_locked_while_moving: bool | None = None
        self._minimized_to_tray: bool = False
        self._last_not_ready_hotkey_popup_ts: float = 0.0

        self._antenna_bridge = AntennaSelectionBridge(self)

        self._update_title_bar()
        self.setWindowIcon(get_app_icon())
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, False)

        menubar = self.menuBar()
        self._menu_setup = menubar.addMenu(t("main.menu_setup"))
        self._act_settings = QAction(t("main.btn_settings"), self)
        self._act_settings.triggered.connect(self._open_settings)
        self._menu_setup.addAction(self._act_settings)
        self._act_commands = QAction(t("main.btn_commands"), self)
        self._act_commands.triggered.connect(self._open_commands)
        self._menu_setup.addAction(self._act_commands)
        self._act_commissioning = QAction(t("main.btn_commissioning"), self)
        self._act_commissioning.triggered.connect(self._open_commissioning)
        self._menu_setup.addAction(self._act_commissioning)
        self._act_statistics = QAction(t("main.menu_statistics"), self)
        self._act_statistics.triggered.connect(self._open_statistics)
        self._menu_setup.addAction(self._act_statistics)
        self._act_delwarn = QAction(t("main.menu_delwarn"), self)
        self._act_delwarn.triggered.connect(self.ctrl.clear_warnings_all)
        self._menu_setup.addAction(self._act_delwarn)

        self._menu_profile = menubar.addMenu(t("main.menu_profile"))
        self._profile_action_group = None
        self._refresh_profile_menu()

        self._menu_window = menubar.addMenu(t("main.menu_window"))
        self._act_win_compass = QAction(t("main.btn_compass"), self)
        self._act_win_compass.triggered.connect(self._open_compass)
        self._menu_window.addAction(self._act_win_compass)
        self._act_win_map = QAction(t("main.btn_map"), self)
        self._act_win_map.triggered.connect(self._open_map)
        self._menu_window.addAction(self._act_win_map)
        self._act_win_rotor_overview = QAction(t("main.menu_rotor_overview"), self)
        self._act_win_rotor_overview.triggered.connect(self._open_rotor_overview)
        self._menu_window.addAction(self._act_win_rotor_overview)
        self._act_win_rotor_overview_web = QAction(t("main.menu_rotor_overview_web"), self)
        self._act_win_rotor_overview_web.setToolTip(tt("main.menu_rotor_overview_web_tooltip"))
        self._act_win_rotor_overview_web.triggered.connect(self._open_rotor_overview_web)
        self._menu_window.addAction(self._act_win_rotor_overview_web)
        self._act_win_weather = QAction(t("main.btn_weather"), self)
        self._act_win_weather.triggered.connect(self._open_weather)
        self._menu_window.addAction(self._act_win_weather)
        self._act_win_weather.setVisible(False)
        self._act_win_warnings_errors = QAction(t("main.menu_win_warnings_errors"), self)
        self._act_win_warnings_errors.triggered.connect(self._open_warnings_errors)
        self._menu_window.addAction(self._act_win_warnings_errors)

        self._menu_protocols = menubar.addMenu(t("main.menu_protocols"))
        self._proto_menu_suppress = False
        self._proto_actions: dict[str, QAction] = {}
        self._build_protocols_menu()
        self._menu_protocols.aboutToShow.connect(self._on_protocols_menu_about_to_show)

        self._menu_help = menubar.addMenu(t("main.menu_help"))
        self._act_version = QAction(t("main.menu_version"), self)
        self._act_version.triggered.connect(self._open_about)
        self._menu_help.addAction(self._act_version)
        self._act_log = QAction(t("main.btn_log"), self)
        self._act_log.triggered.connect(self._toggle_log)
        self._menu_help.addAction(self._act_log)
        self._act_bug_report = QAction(t("main.menu_bug_report"), self)
        self._act_bug_report.triggered.connect(self._on_bug_report)
        self._menu_help.addAction(self._act_bug_report)

        self._tray_icon: QSystemTrayIcon | None = None
        self._tray_menu: QMenu | None = None
        self._act_tray_restore: QAction | None = None
        self._act_tray_compass: QAction | None = None
        self._act_tray_map: QAction | None = None
        self._act_tray_weather: QAction | None = None
        self._act_tray_settings: QAction | None = None
        self._act_tray_commands: QAction | None = None
        self._act_tray_quit: QAction | None = None
        self._init_tray_icon()
        # DK8DE-Selbstmeldungen (UDP 8889)
        self._announce_watcher = None
        self._announce_session_suppress: set[str] = set()
        self._announce_dialog_open = False
        self._announce_pending_device = None
        self._announce_tray_uid = ""

        menubar.setStyleSheet("QMenuBar { font-weight: bold; }")
        _menu_bold = "QMenu { font-weight: bold; }"
        self._menu_setup.setStyleSheet(_menu_bold)
        self._menu_profile.setStyleSheet(_menu_bold)
        self._menu_window.setStyleSheet(_menu_bold)
        self._menu_protocols.setStyleSheet(_menu_bold)
        self._menu_help.setStyleSheet(_menu_bold)

        root = QWidget()
        self.setCentralWidget(root)
        main = QVBoxLayout(root)

        self.gb_control = QGroupBox(t("main.group_control"))
        top = QHBoxLayout(self.gb_control)
        try:
            top.setContentsMargins(
                px_to_dip(self, 8), px_to_dip(self, 6), px_to_dip(self, 8), px_to_dip(self, 6)
            )
        except Exception:
            pass
        self.btn_open_compass = QPushButton(t("main.btn_compass"))
        self.btn_open_map = QPushButton(t("main.btn_map"))
        self.btn_park = QPushButton(t("main.btn_park"))
        top.addWidget(self.btn_open_compass, 1)
        top.addWidget(self.btn_open_map, 1)
        top.addWidget(self.btn_park, 1)

        # Funkgeraet-Zeile: Frequenz + Name des aktiven Rig-Profils (nur Anzeige).
        # Welches Profil aktiv ist, wird in den Einstellungen (Rig-Bridge) gesetzt.
        self._rig_freq_row = QGroupBox(t("main.group_radio"))
        self._rig_freq_row.setVisible(False)
        vl_rf = QVBoxLayout(self._rig_freq_row)
        try:
            vl_rf.setContentsMargins(
                px_to_dip(self, 8), px_to_dip(self, 4), px_to_dip(self, 8), px_to_dip(self, 4)
            )
        except Exception:
            pass
        vl_rf.setSpacing(px_to_dip(self, 4))
        hl_rf = QHBoxLayout()
        hl_rf.setSpacing(px_to_dip(self, 6))
        self._ed_rig_freq = QLineEdit()
        self._ed_rig_freq.setPlaceholderText(t("main.rig_freq_placeholder"))
        _rf_font = QFont(self._ed_rig_freq.font())
        _rf_font.setPointSizeF(max(8.0, _rf_font.pointSizeF() * 2.0) * (2.0 / 3.0))
        self._ed_rig_freq.setFont(_rf_font)
        self._ed_rig_freq.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lbl_rig_freq_unit = QLabel(t("main.rig_freq_suffix"))
        self._lbl_rig_freq_unit.setFont(_rf_font)
        hl_rf.addWidget(self._ed_rig_freq, 1)
        hl_rf.addWidget(self._lbl_rig_freq_unit, 0)
        vl_rf.addLayout(hl_rf)
        self._lbl_active_rig_name = QLabel("")
        self._lbl_active_rig_name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lbl_active_rig_name.setVisible(False)
        self._last_active_rig_id = ""
        vl_rf.addWidget(self._lbl_active_rig_name)
        main.addWidget(self._rig_freq_row)

        self.gb_antenna = QGroupBox(t("main.group_antenna_select"))
        _lay_ant = QVBoxLayout(self.gb_antenna)
        try:
            _lay_ant.setContentsMargins(
                px_to_dip(self, 8), px_to_dip(self, 4), px_to_dip(self, 8), px_to_dip(self, 4)
            )
        except Exception:
            pass
        self._cb_main_antenna = QComboBox()
        self._cb_main_antenna.setMinimumWidth(px_to_dip(self, 160))
        self._cb_main_antenna.addItems(self._get_antenna_dropdown_labels())
        _ant_idx = max(0, min(2, int(self.cfg.get("ui", {}).get("compass_antenna", 0))))
        self._cb_main_antenna.setCurrentIndex(_ant_idx)
        self._cb_main_antenna.currentIndexChanged.connect(self._on_main_antenna_changed)
        _lay_ant.addWidget(self._cb_main_antenna)
        self._last_main_antenna_labels: tuple[str, ...] | None = None
        main.addWidget(self.gb_antenna)

        self._rig_freq_poll_timer = QTimer(self)
        self._rig_freq_poll_timer.setInterval(1000)
        self._rig_freq_poll_timer.timeout.connect(self._on_rig_freq_poll_timer)
        self._ed_rig_freq.editingFinished.connect(self._on_rig_freq_editing_finished)
        _app = QApplication.instance()
        if _app is not None:
            _app.installEventFilter(self)

        self.gb_srv = QGroupBox(t("main.group_server"))
        main.addWidget(self.gb_srv)
        srv_form = QFormLayout(self.gb_srv)
        self._srv_form = srv_form

        led_d = px_to_dip(self, 12)
        self._srv_led_d = led_d
        self.led_pst = Led(led_d, self)
        self.led_rotctld = Led(led_d, self)
        self.led_gs232 = Led(led_d, self)
        self.led_easycomm = Led(led_d, self)
        self.led_dcu1 = Led(led_d, self)
        self.led_n1mm = Led(led_d, self)
        self.led_map_web = Led(led_d, self)
        self.led_ucxlog = Led(led_d, self)
        self.led_pst_udp = Led(led_d, self)
        self.led_aswatch = Led(led_d, self)
        self.led_rig_serial = Led(led_d, self)
        self.led_rig_flrig = Led(led_d, self)
        self.led_rig_hamlib = Led(led_d, self)
        self.led_hw = Led(led_d, self)
        self.led_hw_el = Led(led_d, self)

        self.lbl_pst = QLabel("")
        self.lbl_pst.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.lbl_pst.setWordWrap(False)
        self.lbl_rotctld = QLabel("")
        self.lbl_rotctld.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.lbl_rotctld.setWordWrap(False)
        self.lbl_gs232 = QLabel("")
        self.lbl_gs232.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.lbl_gs232.setWordWrap(False)
        self.lbl_easycomm = QLabel("")
        self.lbl_easycomm.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.lbl_easycomm.setWordWrap(False)
        self.lbl_dcu1 = QLabel("")
        self.lbl_dcu1.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.lbl_dcu1.setWordWrap(False)
        self.lbl_n1mm = QLabel("")
        self.lbl_n1mm.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.lbl_n1mm.setWordWrap(False)
        self.lbl_map_web = QLabel("")
        self.lbl_map_web.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.lbl_map_web.setWordWrap(False)
        self.lbl_hw = QLabel("")
        self.lbl_hw.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.lbl_hw.setWordWrap(False)
        self.lbl_hw_el = QLabel("")
        self.lbl_hw_el.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.lbl_hw_el.setWordWrap(False)
        self._lbl_hw_az_tag = QLabel("AZ")
        self._lbl_hw_az_tag.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self._lbl_hw_el_tag = QLabel("EL")
        self._lbl_hw_el_tag.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )

        # Dual-IP: AZ und EL untereinander (nicht nebeneinander — sonst zu breit).
        hw_col = QVBoxLayout()
        hw_col.setContentsMargins(0, 0, 0, 0)
        hw_col.setSpacing(px_to_dip(self, 2))
        self._hw_led_az_wrap = self._srv_led_wrap(self.led_hw)
        self._hw_led_el_wrap = self._srv_led_wrap(self.led_hw_el)

        hw_az_row = QHBoxLayout()
        hw_az_row.setContentsMargins(0, 0, 0, 0)
        hw_az_row.setSpacing(px_to_dip(self, 6))
        hw_az_row.addWidget(self._hw_led_az_wrap)
        hw_az_row.addWidget(self._lbl_hw_az_tag)
        hw_az_row.addWidget(self.lbl_hw, 1)
        self._hw_az_row_w = QWidget()
        self._hw_az_row_w.setLayout(hw_az_row)

        hw_el_row = QHBoxLayout()
        hw_el_row.setContentsMargins(0, 0, 0, 0)
        hw_el_row.setSpacing(px_to_dip(self, 6))
        hw_el_row.addWidget(self._hw_led_el_wrap)
        hw_el_row.addWidget(self._lbl_hw_el_tag)
        hw_el_row.addWidget(self.lbl_hw_el, 1)
        self._hw_el_row_w = QWidget()
        self._hw_el_row_w.setLayout(hw_el_row)

        hw_col.addWidget(self._hw_az_row_w)
        hw_col.addWidget(self._hw_el_row_w)
        # EL-Zeile / AZ-Tag nur bei Dual-IP bzw. nur-EL sichtbar
        self._hw_el_row_w.setVisible(False)
        self._lbl_hw_az_tag.setVisible(False)
        hw_row_w = QWidget()
        hw_row_w.setLayout(hw_col)
        srv_form.addRow(t("main.srv_hw_label"), hw_row_w)
        self._srv_row_hw_w = hw_row_w

        pst_row = QHBoxLayout()
        pst_row.setContentsMargins(0, 0, 0, 0)
        pst_row.setSpacing(px_to_dip(self, 6))
        pst_row.addWidget(self._srv_led_wrap(self.led_pst))
        pst_row.addWidget(self.lbl_pst, 1)
        pst_row_w = QWidget()
        pst_row_w.setLayout(pst_row)
        srv_form.addRow(t("main.srv_pst_label"), pst_row_w)
        self._srv_row_pst_w = pst_row_w

        rotctld_row = QHBoxLayout()
        rotctld_row.setContentsMargins(0, 0, 0, 0)
        rotctld_row.setSpacing(px_to_dip(self, 6))
        rotctld_row.addWidget(self._srv_led_wrap(self.led_rotctld))
        rotctld_row.addWidget(self.lbl_rotctld, 1)
        rotctld_row_w = QWidget()
        rotctld_row_w.setLayout(rotctld_row)
        srv_form.addRow(t("main.srv_rotctld_label"), rotctld_row_w)
        self._srv_row_rotctld_w = rotctld_row_w

        def _add_proto_srv_row(led, lbl, label_key: str, attr: str) -> None:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(px_to_dip(self, 6))
            row.addWidget(self._srv_led_wrap(led))
            row.addWidget(lbl, 1)
            row_w = QWidget()
            row_w.setLayout(row)
            srv_form.addRow(t(label_key), row_w)
            setattr(self, attr, row_w)

        _add_proto_srv_row(self.led_gs232, self.lbl_gs232, "main.srv_gs232_label", "_srv_row_gs232_w")
        _add_proto_srv_row(
            self.led_easycomm, self.lbl_easycomm, "main.srv_easycomm_label", "_srv_row_easycomm_w"
        )
        _add_proto_srv_row(self.led_dcu1, self.lbl_dcu1, "main.srv_dcu1_label", "_srv_row_dcu1_w")
        _add_proto_srv_row(self.led_n1mm, self.lbl_n1mm, "main.srv_n1mm_label", "_srv_row_n1mm_w")

        map_web_row = QHBoxLayout()
        map_web_row.setContentsMargins(0, 0, 0, 0)
        map_web_row.setSpacing(px_to_dip(self, 6))
        map_web_row.addWidget(self._srv_led_wrap(self.led_map_web))
        map_web_row.addWidget(self.lbl_map_web, 1)
        map_web_row_w = QWidget()
        map_web_row_w.setLayout(map_web_row)
        srv_form.addRow(t("main.srv_map_web_label"), map_web_row_w)
        self._srv_row_map_web_w = map_web_row_w

        ucxlog_row = QHBoxLayout()
        ucxlog_row.setContentsMargins(0, 0, 0, 0)
        ucxlog_row.setSpacing(px_to_dip(self, 6))
        ucxlog_row.addWidget(self._srv_led_wrap(self.led_ucxlog))
        self._lbl_srv_ucxlog_suffix = QLabel("")
        ucxlog_row.addWidget(self._lbl_srv_ucxlog_suffix)
        ucxlog_row.addStretch(1)
        ucxlog_row_w = QWidget()
        ucxlog_row_w.setLayout(ucxlog_row)
        srv_form.addRow(t("main.srv_ucxlog_prefix"), ucxlog_row_w)
        self._srv_row_ucxlog_w = ucxlog_row_w
        try:
            self._lbl_srv_ucxlog_suffix.setText(
                self._udp_bind_status_text(
                    "udp_ucxlog_listen_host", "udp_ucxlog_port", "127.0.0.1", 12040
                )
            )
        except Exception:
            pass

        aswatch_row = QHBoxLayout()
        aswatch_row.setContentsMargins(0, 0, 0, 0)
        aswatch_row.setSpacing(px_to_dip(self, 6))
        aswatch_row.addWidget(self._srv_led_wrap(self.led_aswatch))
        self._lbl_srv_aswatch_suffix = QLabel("")
        self._lbl_srv_aswatch_suffix.setWordWrap(False)
        aswatch_row.addWidget(self._lbl_srv_aswatch_suffix)
        aswatch_row.addStretch(1)
        aswatch_row_w = QWidget()
        aswatch_row_w.setLayout(aswatch_row)
        srv_form.addRow(t("main.srv_aswatch_label"), aswatch_row_w)
        self._srv_row_aswatch_w = aswatch_row_w
        try:
            self._lbl_srv_aswatch_suffix.setText(
                self._udp_bind_status_text(
                    "aswatch_udp_listen_host", "aswatch_udp_port", "127.0.0.1", 9872
                )
            )
        except Exception:
            pass

        pst_udp_row = QHBoxLayout()
        pst_udp_row.setContentsMargins(0, 0, 0, 0)
        pst_udp_row.setSpacing(px_to_dip(self, 6))
        pst_udp_row.addWidget(self._srv_led_wrap(self.led_pst_udp))
        self._lbl_srv_pst_udp_suffix = QLabel("")
        pst_udp_row.addWidget(self._lbl_srv_pst_udp_suffix)
        pst_udp_row.addStretch(1)
        pst_udp_row_w = QWidget()
        pst_udp_row_w.setLayout(pst_udp_row)
        srv_form.addRow(t("main.srv_pst_udp_prefix"), pst_udp_row_w)
        self._srv_row_pst_udp_w = pst_udp_row_w
        try:
            self._lbl_srv_pst_udp_suffix.setText(
                self._udp_bind_status_text("udp_pst_listen_host", "udp_pst_port", "127.0.0.1", 12000)
            )
        except Exception:
            pass

        self._pst_serial_outer = QWidget()
        self._lay_pst_serial_stack = QVBoxLayout(self._pst_serial_outer)
        self._lay_pst_serial_stack.setContentsMargins(0, 0, 0, 0)
        self._lay_pst_serial_stack.setSpacing(px_to_dip(self, 2))
        srv_form.addRow(t("main.srv_pst_serial_label"), self._pst_serial_outer)
        self._srv_row_pst_serial_w = self._pst_serial_outer

        rig_serial_row = QHBoxLayout()
        rig_serial_row.setContentsMargins(0, 0, 0, 0)
        rig_serial_row.setSpacing(px_to_dip(self, 6))
        rig_serial_row.addWidget(self._srv_led_wrap(self.led_rig_serial))
        self.lbl_rig_serial = QLabel("")
        self.lbl_rig_serial.setWordWrap(False)
        rig_serial_row.addWidget(self.lbl_rig_serial, 1)
        rig_serial_row_w = QWidget()
        rig_serial_row_w.setLayout(rig_serial_row)
        srv_form.addRow(t("main.srv_rig_com_label"), rig_serial_row_w)
        self._srv_row_rig_serial_w = rig_serial_row_w

        rig_flrig_row = QHBoxLayout()
        rig_flrig_row.setContentsMargins(0, 0, 0, 0)
        rig_flrig_row.setSpacing(px_to_dip(self, 6))
        rig_flrig_row.addWidget(self._srv_led_wrap(self.led_rig_flrig))
        self.lbl_rig_flrig = QLabel("")
        self.lbl_rig_flrig.setWordWrap(False)
        self.lbl_rig_flrig.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        rig_flrig_row.addWidget(self.lbl_rig_flrig, 1)
        self._w_rig_flrig_right = QWidget(self)
        hl_flr = QHBoxLayout(self._w_rig_flrig_right)
        hl_flr.setContentsMargins(0, 0, 0, 0)
        hl_flr.setSpacing(px_to_dip(self, 6))
        hl_flr.addStretch(1)
        self._lbl_rig_flrig_n = QLabel("")
        self._lbl_rig_flrig_n.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self._lbl_rig_flrig_n.setMinimumWidth(px_to_dip(self, 72))
        self._led_rig_flrig_conn = Led(self._srv_led_d, self)
        hl_flr.addWidget(self._lbl_rig_flrig_n, 0)
        hl_flr.addWidget(self._srv_led_wrap(self._led_rig_flrig_conn), 0)
        rig_flrig_row.addWidget(self._w_rig_flrig_right, 0)
        rig_flrig_row_w = QWidget()
        rig_flrig_row_w.setLayout(rig_flrig_row)
        srv_form.addRow(t("main.srv_rig_flrig_label"), rig_flrig_row_w)
        self._srv_row_rig_flrig_w = rig_flrig_row_w

        self._rig_hamlib_outer = QWidget()
        self._lay_hamlib_stack = QVBoxLayout(self._rig_hamlib_outer)
        self._lay_hamlib_stack.setContentsMargins(0, 0, 0, 0)
        self._lay_hamlib_stack.setSpacing(px_to_dip(self, 2))
        rig_hamlib_row = QHBoxLayout()
        rig_hamlib_row.setContentsMargins(0, 0, 0, 0)
        rig_hamlib_row.setSpacing(px_to_dip(self, 6))
        rig_hamlib_row.addWidget(self._srv_led_wrap(self.led_rig_hamlib))
        self.lbl_rig_hamlib = QLabel("")
        self.lbl_rig_hamlib.setWordWrap(False)
        self.lbl_rig_hamlib.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        rig_hamlib_row.addWidget(self.lbl_rig_hamlib, 1)
        self._w_rig_hamlib_right = QWidget(self)
        hl_hmr = QHBoxLayout(self._w_rig_hamlib_right)
        hl_hmr.setContentsMargins(0, 0, 0, 0)
        hl_hmr.setSpacing(px_to_dip(self, 6))
        hl_hmr.addStretch(1)
        self._lbl_rig_hamlib_n = QLabel("")
        self._lbl_rig_hamlib_n.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self._lbl_rig_hamlib_n.setMinimumWidth(px_to_dip(self, 72))
        self._led_rig_hamlib_conn = Led(self._srv_led_d, self)
        hl_hmr.addWidget(self._lbl_rig_hamlib_n, 0)
        hl_hmr.addWidget(self._srv_led_wrap(self._led_rig_hamlib_conn), 0)
        rig_hamlib_row.addWidget(self._w_rig_hamlib_right, 0)
        rig_hamlib_row_w = QWidget()
        rig_hamlib_row_w.setLayout(rig_hamlib_row)
        self._lay_hamlib_stack.addWidget(rig_hamlib_row_w)
        srv_form.addRow(t("main.srv_rig_hamlib_label"), self._rig_hamlib_outer)
        self._srv_row_rig_hamlib_w = self._rig_hamlib_outer

        try:
            srv_form.setVerticalSpacing(px_to_dip(self, 4))
            srv_form.setContentsMargins(
                px_to_dip(self, 8), px_to_dip(self, 4), px_to_dip(self, 8), px_to_dip(self, 4)
            )
        except Exception:
            pass

        slave_az = self.cfg.get("rotor_bus", {}).get("slave_az", "?")
        slave_el = self.cfg.get("rotor_bus", {}).get("slave_el", "?")
        self.gb_az = QGroupBox(f"AZ ID:{slave_az}")
        self.gb_el = QGroupBox(f"EL ID:{slave_el}")
        main.addWidget(self.gb_az)
        main.addWidget(self.gb_el)
        main.addWidget(self.gb_control)

        self.az_fields = _make_axis_panel(self.gb_az, "az", self.ctrl)
        self.el_fields = _make_axis_panel(self.gb_el, "el", self.ctrl)

        self.btn_park.clicked.connect(self._on_park_clicked)
        try:
            self.btn_park.setToolTip(tt("main.btn_park_tooltip"))
        except Exception:
            pass

        # Referenzierungs-Fehler-Callback: Controller ruft dies aus Hintergrundthread auf
        self.ctrl.on_ref_start_failed = self._on_ref_start_failed
        self._homing_ui_hidden_key = None
        self._encoder_type_changed_ui.connect(self._on_encoder_type_changed_ui)
        self.ctrl.on_encoder_type_changed = self._on_encoder_type_changed
        self.ctrl.on_endstc_changed = self._on_encoder_type_changed
        self._az_max_deg_changed_ui.connect(self._on_az_max_deg_changed_ui)
        self.ctrl.on_az_max_deg_changed = self._on_az_max_deg_changed
        self._rotor_type_changed_ui.connect(self._on_rotor_type_changed_ui)
        self.ctrl.on_rotor_type_changed = self._on_rotor_type_changed
        QTimer.singleShot(0, self._update_homing_buttons_visibility)
        QTimer.singleShot(0, self._on_rotor_type_changed_ui)

        self.t = QTimer(self)
        self.t.timeout.connect(self._tick)
        self._polling_started = False
        self._weather_alert_tick = 0
        self._weather_alert_last_ts: dict[str, float] = {}

        self._internet_online: bool | None = None
        self._internet_checking: bool = False  # Verhindert gleichzeitige Prüfungen
        self._internet_check_timer = QTimer(self)
        self._internet_check_timer.setInterval(3_000)
        self._internet_check_timer.timeout.connect(self._on_internet_check_timer)
        self._internet_check_finished.connect(self._handle_internet_result)
        self._internet_check_timer.start()
        QTimer.singleShot(300, self._on_internet_check_timer)
        QTimer.singleShot(500, self._check_pst_udp_startup_error)

        self._log_win = LogWindow(
            self.logbuf, parent=None, cfg=self.cfg, save_cfg_cb=self.save_cfg_cb
        )
        self._compass_win = CompassWindow(
            self.cfg,
            self.ctrl,
            self.save_cfg_cb,
            parent=None,
            antenna_bridge=self._antenna_bridge,
            open_map_cb=self._open_map,
            rig_bridge_manager=self._rig_bridge_manager,
            switch_profile_cb=self._switch_rotor_profile,
        )
        self._attach_compass_aswatch_provider()
        self._map_win = MapWindow(
            self.cfg,
            self.ctrl,
            self.save_cfg_cb,
            parent=None,
            antenna_bridge=self._antenna_bridge,
            on_asnearest_select_cb=self._on_map_asnearest_select,
            on_map_page_ready_cb=self._on_map_page_ready,
            rig_bridge_manager=self._rig_bridge_manager,
            switch_profile_cb=self._switch_rotor_profile,
        )
        self._rotor_overview_win: RotorOverviewWindow | None = None
        self._overview_service = RotorOverviewService()
        self._map_web_node_cache: dict = {}
        self._overview_service.set_local_node_provider(self._overview_local_node)
        # Broadcast zuerst: Sync-Slots dürfen den TX nicht verhindern; Fire-and-Forget ist separat
        self._antenna_bridge.selection_changed.connect(self._on_antenna_broadcast_aselect)
        self._antenna_bridge.selection_changed.connect(self._sync_main_antenna_combo_from_bridge)
        self._antenna_bridge.selection_changed.connect(self._compass_win.sync_az_rotor_target_from_controller)
        self._antenna_bridge.selection_changed.connect(self._compass_win.sync_antenna_from_external)
        self._antenna_bridge.selection_changed.connect(self._map_win.sync_antenna_from_external)
        # Reader-Thread → UI: QueuedConnection Pflicht (sonst hängt die Antennenwahl von fremden Mastern)
        self._antenna_bridge.setaselect_from_bus.connect(
            self._apply_setaselect_from_bus_ui, Qt.ConnectionType.QueuedConnection
        )
        self._antenna_bridge.aselect_from_query.connect(
            self._apply_aselect_from_query_ui, Qt.ConnectionType.QueuedConnection
        )
        # UDP-PST <ANT>n</ANT> (Hintergrundthread) → gleiche Bridge wie Kompass/Karte
        if self._udp_pst is not None:
            self._udp_pst.on_antenna_selected = (
                lambda idx: self._antenna_bridge.selection_changed.emit(int(idx))
            )
        self.ctrl.on_setaselect_from_bus = (
            lambda n: self._antenna_bridge.setaselect_from_bus.emit(int(n))
        )
        self.ctrl.on_aselect_query_result = (
            lambda n: self._antenna_bridge.aselect_from_query.emit(int(n))
        )
        self._settings_win = SettingsWindow(
            self.cfg,
            self.ctrl,
            self.pst,
            self.hw,
            self.save_cfg_cb,
            self.logbuf,
            after_apply_cb=self._after_settings_applied,
            rig_bridge_manager=self._rig_bridge_manager,
            rebuild_ui_cb=self._rebuild_all_windows,
            map_window=self._map_win,
            pst_serial=self.pst_serial,
            udp_pst=self._udp_pst,
            pst_target_push=self._pst_target_push,
            rotctld_server=self._rotctld_server,
            gs232_server=self._gs232_server,
            easycomm_server=self._easycomm_server,
            dcu1_server=self._dcu1_server,
            n1mm_rotor=self._n1mm_rotor,
            udp_ucxlog=self._udp_ucxlog,
            map_webserver=self._map_webserver,
            switch_profile_cb=self._switch_rotor_profile,
            profiles_changed_cb=self._refresh_profile_menu,
            open_commissioning_cb=self._open_commissioning,
            controller_remote_proxy=self._controller_remote_proxy,
            ctrl_hw=self.ctrl_hw,
            parent=None,
        )
        self._statistics_win = StatisticsWindow(self.cfg, self.ctrl, parent=None)
        self._weather_win = WeatherWindow(self.cfg, self.ctrl, parent=None)
        self._warnings_errors_win = WarningsErrorsWindow(self.ctrl, parent=None)
        self._commands_win = CommandButtonsWindow(
            self.cfg,
            self.ctrl,
            self.save_cfg_cb,
            parent=None,
            after_slave_ids_changed_cb=self._on_rotor_slave_ids_changed_from_commands,
        )

        self.btn_open_compass.clicked.connect(self._open_compass)
        self.btn_open_map.clicked.connect(self._open_map)

        self.web_profile_switch_requested.connect(
            self._on_web_profile_switch_requested,
            Qt.ConnectionType.QueuedConnection,
        )
        self._browser_relay_attached.connect(
            self._schedule_push_web_display_rotor_ids_after_relay,
            Qt.ConnectionType.QueuedConnection,
        )
        self._wire_map_webserver()
        QTimer.singleShot(400, self._start_map_webserver_if_enabled)

        self._fixed_w = None
        self._fixed_h = None
        self._last_axis_vis: tuple[bool, bool] | None = None
        self._last_wind_vis: bool | None = None
        self._error_popup = ErrorPopupHandler()
        self._warning_popup = WarningPopupHandler()
        self._startup_error_check_scheduled = False
        self._firmware_compat_scheduled = False
        self._firmware_compat_result = None
        self._app_online_version: str | None = None

        apply_theme_mode(self.cfg)
        QTimer.singleShot(0, self._repolish_menu_bar_for_os_theme)
        QTimer.singleShot(0, self._refresh_settings_nav_theme)
        self._install_system_theme_change_hooks()
        self._update_axis_visibility()
        self._update_srv_rows_visibility()
        self._apply_fixed_mainwindow_size()
        QTimer.singleShot(1500, self._start_module_announce_watcher)

        self._global_hotkey_controller = None
        if sys.platform == "win32":
            from ..global_hotkeys_win import GlobalHotkeyController

            self._global_hotkey_controller = GlobalHotkeyController(
                lambda: int(self.winId()),
                lambda a: QTimer.singleShot(
                    0, self, partial(self._apply_global_shortcut_action, a)
                ),
            )

        self._jog_repeat = _JogRepeatController()
        self._jog_repeat.setup(
            self,
            execute_cb=self._do_jog_action,
            vk_getter=lambda a: (
                hc.get_action_vk(a)
                if (hc := getattr(self, "_global_hotkey_controller", None)) is not None
                else None
            ),
            delay_getter=lambda: int(
                (self.cfg.get("ui") or {})
                .get("global_shortcuts", {})
                .get("jog_repeat_delay_ms", 350)
            ),
        )

    def _install_system_theme_change_hooks(self) -> None:
        """Bei OS-Theme-Wechsel native Menüleiste nachziehen (nur ohne force_dark)."""
        app = QApplication.instance()
        if not isinstance(app, QApplication) or getattr(app, "_rtb_system_theme_hooks", False):
            return
        setattr(app, "_rtb_system_theme_hooks", True)
        try:
            sh = QGuiApplication.styleHints()
            sh.colorSchemeChanged.connect(
                lambda *_: QTimer.singleShot(0, self._sync_system_theme_ui)
            )
        except Exception:
            pass

    def _sync_system_theme_ui(self) -> None:
        if bool((self.cfg.get("ui") or {}).get("force_dark_mode", True)):
            return
        try:
            # Kein erneutes apply_theme_mode: würde System-Palette unnötig anfassen.
            self._repolish_menu_bar_for_os_theme()
        except Exception:
            pass

    def _refresh_settings_nav_theme(self) -> None:
        """Einstellungs-Sidebar: wird vor erstem apply_theme_mode gebaut, daher nach Theme nachziehen."""
        sw = getattr(self, "_settings_win", None)
        if sw is None:
            return
        try:
            sw.refresh_nav_theme()
        except Exception:
            pass

    def _repolish_menu_bar_for_os_theme(self) -> None:
        mb = self.menuBar()
        if mb is None:
            return
        app = QApplication.instance()
        for w in (
            mb,
            getattr(self, "_menu_setup", None),
            getattr(self, "_menu_window", None),
            getattr(self, "_menu_help", None),
        ):
            if w is None:
                continue
            ss = w.styleSheet()
            w.setStyleSheet("")
            st = app.style() if isinstance(app, QApplication) else w.style()
            if st is not None:
                try:
                    st.unpolish(w)
                    st.polish(w)
                except RuntimeError:
                    pass
            w.setStyleSheet(ss)
        mb.update()

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.WindowStateChange:
            try:
                if (
                    self.isMinimized()
                    and self._tray_available()
                    and bool((self.cfg.get("ui") or {}).get("minimize_to_tray", False))
                ):
                    self._minimized_to_tray = True
                    QTimer.singleShot(0, self.hide)
            except Exception:
                pass
        if event.type() in (
            QEvent.Type.ThemeChange,
            QEvent.Type.ApplicationPaletteChange,
        ):
            if not bool((self.cfg.get("ui") or {}).get("force_dark_mode", True)):
                QTimer.singleShot(0, self._sync_system_theme_ui)
        super().changeEvent(event)

    def _refresh_global_hotkeys(self) -> None:
        hc = getattr(self, "_global_hotkey_controller", None)
        if hc is None:
            return
        try:
            hc.apply_config(self.cfg)
        except Exception:
            pass

    @staticmethod
    def _is_global_motion_shortcut(action: str) -> bool:
        return action in {
            "rot_w",
            "rot_d",
            "rot_s",
            "rot_a",
            "target_plus",
            "target_minus",
            "el_target_plus",
            "el_target_minus",
        }

    def _show_rotor_not_ready_popup(self) -> None:
        """Meldung bei Bewegungs-Hotkey im Offline-Zustand."""
        try:
            if QApplication.activeModalWidget() is not None:
                return
            now = time.time()
            if (now - float(self._last_not_ready_hotkey_popup_ts or 0.0)) < 1.0:
                return
            self._last_not_ready_hotkey_popup_ts = now
            QMessageBox.information(self, t("app.title"), "Rotor nicht fahrbereit.")
        except Exception:
            pass

    def _can_execute_global_motion_shortcut(self, action: str) -> bool:
        """Bewegungs-Hotkeys nur bei verbundener und referenzierter Hardware zulassen."""
        az_motion_actions = {"rot_w", "rot_d", "rot_s", "rot_a", "target_plus", "target_minus"}
        el_motion_actions = {"el_target_plus", "el_target_minus"}
        if action not in az_motion_actions and action not in el_motion_actions:
            return True
        try:
            if not bool(self.hw.is_connected()):
                return False
        except Exception:
            return False
        if action in az_motion_actions:
            try:
                fn = getattr(self.ctrl, "abs_encoder_no_homing_for_axis", None)
                if callable(fn) and bool(fn("AZ")):
                    return bool(getattr(self.ctrl, "enable_az", True))
                if bool(getattr(self.ctrl, "abs_encoder_no_homing", lambda: False)()):
                    return bool(getattr(self.ctrl, "enable_az", True))
                return bool(getattr(self.ctrl.az, "referenced", False))
            except Exception:
                return False
        try:
            if not bool(getattr(self.ctrl, "enable_el", False)):
                return False
            fn = getattr(self.ctrl, "abs_encoder_no_homing_for_axis", None)
            if callable(fn) and bool(fn("EL")):
                return True
            return bool(getattr(self.ctrl.el, "referenced", False))
        except Exception:
            return False

    def _apply_global_shortcut_action(self, action: str) -> None:
        try:
            gs = (self.cfg.get("ui") or {}).get("global_shortcuts") or {}
            if not bool(gs.get("enabled", True)):
                return
            if self._is_global_motion_shortcut(action):
                try:
                    offline = not bool(self.hw.is_connected())
                except Exception:
                    offline = True
                if offline:
                    self._show_rotor_not_ready_popup()
                    return
            if not self._can_execute_global_motion_shortcut(action):
                return
            if action == "rot_w":
                set_antenna_azimuth_deg(
                    self.cfg, self.ctrl, float(gs.get("antenna_deg_w", 0.0))
                )
            elif action == "rot_d":
                set_antenna_azimuth_deg(
                    self.cfg, self.ctrl, float(gs.get("antenna_deg_d", 90.0))
                )
            elif action == "rot_s":
                set_antenna_azimuth_deg(
                    self.cfg, self.ctrl, float(gs.get("antenna_deg_s", 180.0))
                )
            elif action == "rot_a":
                set_antenna_azimuth_deg(
                    self.cfg, self.ctrl, float(gs.get("antenna_deg_a", 270.0))
                )
            elif action == "open_compass":
                self._open_compass()
            elif action == "open_map":
                self._open_map()
            elif action == "open_elevation":
                self._open_elevation_from_shortcut()
            elif action in _JOG_REPEAT_ACTIONS:
                self._do_jog_action(action)
                self._jog_repeat.arm(action)
            elif action == "select_antenna_1":
                self._select_antenna_by_shortcut(0)
            elif action == "select_antenna_2":
                self._select_antenna_by_shortcut(1)
            elif action == "select_antenna_3":
                self._select_antenna_by_shortcut(2)
        except Exception:
            pass

    def _do_jog_action(self, action: str) -> None:
        """Führt einen einzelnen Jog-Schritt aus (auch vom Repeat-Timer aufgerufen)."""
        if not self._can_execute_global_motion_shortcut(action):
            self._jog_repeat.stop()
            return
        gs = (self.cfg.get("ui") or {}).get("global_shortcuts") or {}
        try:
            if action == "target_plus":
                bump_antenna_target_deg(
                    self.cfg, self.ctrl, float(gs.get("target_step_deg", 3.0))
                )
            elif action == "target_minus":
                bump_antenna_target_deg(
                    self.cfg, self.ctrl, -float(gs.get("target_step_deg", 3.0))
                )
            elif action == "el_target_plus":
                bump_el_target_deg(
                    self.ctrl, float(gs.get("el_target_step_deg", 5.0))
                )
            elif action == "el_target_minus":
                bump_el_target_deg(
                    self.ctrl, -float(gs.get("el_target_step_deg", 5.0))
                )
        except Exception:
            pass

    def _select_antenna_by_shortcut(self, idx: int) -> None:
        """Antenne 1–3 wie Hauptfenster-Dropdown (Config, SETASELECT-Broadcast, Bridge)."""
        cb = getattr(self, "_cb_main_antenna", None)
        if cb is None:
            return
        idx = max(0, min(2, int(idx)))
        if cb.currentIndex() == idx:
            return
        cb.blockSignals(True)
        cb.setCurrentIndex(idx)
        cb.blockSignals(False)
        self._on_main_antenna_changed()

    def _open_elevation_from_shortcut(self) -> None:
        try:
            mw = getattr(self, "_map_win", None)
            if mw is not None and hasattr(mw, "_on_elevation_profile"):
                mw._on_elevation_profile()
        except Exception:
            pass

    def nativeEvent(self, eventType, message):
        hc = getattr(self, "_global_hotkey_controller", None)
        if hc is not None:
            r = hc.process_native_event(eventType, message)
            if r is not None:
                return r
        return super().nativeEvent(eventType, message)

    def _open_about(self):
        dlg = AboutWindow(parent=self, ctrl=self.ctrl, cfg=self.cfg)
        dlg.exec()

    def _tray_available(self) -> bool:
        try:
            return bool(self._tray_icon is not None) and bool(
                QSystemTrayIcon.isSystemTrayAvailable()
            )
        except Exception:
            return False

    def _restore_from_tray(self) -> None:
        self._minimized_to_tray = False
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._restore_from_tray()

    def _init_tray_icon(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(self)
        tray.setIcon(get_app_icon())
        tray.setToolTip(t("app.title"))
        menu = QMenu(self)
        self._act_tray_restore = menu.addAction(t("app.title"))
        self._act_tray_restore.triggered.connect(self._restore_from_tray)
        menu.addSeparator()
        self._act_tray_compass = menu.addAction(t("main.btn_compass"))
        self._act_tray_compass.triggered.connect(self._open_compass)
        self._act_tray_map = menu.addAction(t("main.btn_map"))
        self._act_tray_map.triggered.connect(self._open_map)
        self._act_tray_weather = menu.addAction(t("main.btn_weather"))
        self._act_tray_weather.triggered.connect(self._open_weather)
        self._act_tray_settings = menu.addAction(t("main.btn_settings"))
        self._act_tray_settings.triggered.connect(self._open_settings)
        self._act_tray_commands = menu.addAction(t("main.btn_commands"))
        self._act_tray_commands.triggered.connect(self._open_commands)
        menu.addSeparator()
        self._act_tray_quit = menu.addAction(t("main.tray_quit"))
        self._act_tray_quit.triggered.connect(self.close)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self._tray_icon = tray
        self._tray_menu = menu

    def _open_settings(self):
        if not bool(getattr(self._act_settings, "isEnabled", lambda: True)()):
            return
        self._settings_win.show()
        self._settings_win.raise_()
        self._settings_win.activateWindow()

    def _start_module_announce_watcher(self) -> None:
        from ..module_announce_watcher import ModuleAnnounceWatcher

        w = getattr(self, "_announce_watcher", None)
        if w is not None:
            try:
                if w.isRunning():
                    return
            except RuntimeError:
                self._announce_watcher = None
        watcher = ModuleAnnounceWatcher(self)
        watcher.module_announced.connect(
            self._on_module_announced, Qt.ConnectionType.QueuedConnection
        )
        watcher.start()
        self._announce_watcher = watcher

    def _stop_module_announce_watcher(self) -> None:
        w = getattr(self, "_announce_watcher", None)
        self._announce_watcher = None
        if w is None:
            return
        try:
            w.stop()
            w.wait(1500)
        except Exception:
            pass

    def _known_network_module_uids(self) -> set[str]:
        from ..network_modules import is_dk8de_vendor, modules_from_cfg

        out: set[str] = set()
        try:
            for m in modules_from_cfg(self.cfg):
                if not is_dk8de_vendor(getattr(m, "vendor", "")):
                    continue
                uid = str(getattr(m, "uid", "") or "").strip().upper()
                if uid:
                    out.add(uid)
        except Exception:
            pass
        return out

    def _on_module_announced(self, device: object) -> None:
        from ..dk8de_wlan_module import Dk8deDevice
        from ..module_announce_watcher import announce_enabled, dismissed_announce_uids

        if not isinstance(device, Dk8deDevice):
            return
        if not announce_enabled(self.cfg):
            return
        uid = device.uid_norm
        if not uid:
            return
        if uid in dismissed_announce_uids(self.cfg):
            return
        if uid in self._known_network_module_uids():
            return
        if uid in self._announce_session_suppress:
            return
        if self._announce_dialog_open:
            return
        self._announce_session_suppress.add(uid)
        self._announce_pending_device = device
        self._announce_tray_uid = uid
        # Tray-Hinweis (falls verfügbar), Dialog danach
        try:
            tray = self._tray_icon
            if tray is not None and QSystemTrayIcon.isSystemTrayAvailable():
                tray.showMessage(
                    t("settings.network_announce_title"),
                    t(
                        "settings.network_announce_tray",
                        name=device.name or uid,
                        uid=uid,
                        ip=device.ip or "—",
                    ),
                    QSystemTrayIcon.MessageIcon.Information,
                    12000,
                )
        except Exception:
            pass
        QTimer.singleShot(0, self._show_module_announce_dialog)

    def _show_module_announce_dialog(self) -> None:
        from ..dk8de_wlan_module import Dk8deDevice
        from ..module_announce_watcher import dismiss_announce_uid
        from .settings_network_tab import NewModuleAnnounceDialog

        device = self._announce_pending_device
        if not isinstance(device, Dk8deDevice):
            return
        if self._announce_dialog_open:
            return
        self._announce_dialog_open = True
        try:
            dlg = NewModuleAnnounceDialog(device, self)
            dlg.exec()
            choice = dlg.choice
        except Exception:
            self._announce_dialog_open = False
            return
        self._announce_dialog_open = False
        self._announce_pending_device = None
        uid = device.uid_norm
        if choice == NewModuleAnnounceDialog.RESULT_DISMISS:
            if dismiss_announce_uid(self.cfg, uid):
                try:
                    if self.save_cfg_cb:
                        self.save_cfg_cb(self.cfg)
                except Exception:
                    pass
            self._announce_session_suppress.add(uid)
            return
        if choice == NewModuleAnnounceDialog.RESULT_CONFIGURE:
            self._announce_session_suppress.discard(uid)
            self._configure_announced_module(device)
            if uid not in self._known_network_module_uids():
                self._announce_session_suppress.add(uid)
            return
        # Später: diese Session nicht erneut nerven
        self._announce_session_suppress.add(uid)

    def _configure_announced_module(self, device: object) -> None:
        sw = getattr(self, "_settings_win", None)
        if sw is None:
            self._open_settings()
            sw = getattr(self, "_settings_win", None)
        if sw is not None and hasattr(sw, "offer_announced_network_module"):
            sw.offer_announced_network_module(device)
        else:
            self._open_settings()

    def _toggle_log(self):
        if self._log_win.isVisible():
            self._log_win.hide()
        else:
            self._log_win.show()
            self._log_win.raise_()
            self._log_win.activateWindow()
            self._log_win.refresh()

    def _update_title_bar(self) -> None:
        """Titelleiste: App-Name, Version und konfigurierte HW-Art (TCP/UDP/COM)."""
        hl = self.cfg.get("hardware_link", {})
        mode = str(hl.get("mode", "tcp")).strip().lower()
        link = "COM" if mode == "com" else ("UDP" if mode == "udp" else "TCP")
        title = f"{t('app.title')} v{APP_VERSION} {link}"
        try:
            if bool(self.ctrl.drive_sync_hold_active()):
                title = f"{title} — {t('main.profile_sync_title_suffix')}"
        except Exception:
            pass
        if title != self._last_title:
            self._last_title = title
            self.setWindowTitle(title)

    def _udp_bind_status_text(
        self,
        host_key: str,
        port_key: str,
        default_host: str,
        default_port: int,
    ) -> str:
        """Kurzinfo „host:port“ für UDP-Zeilen in der Server-Gruppe (Suffix rechts)."""
        ui = self.cfg.get("ui", {})
        h = str(ui.get(host_key, default_host) or default_host).strip() or default_host
        try:
            p = int(ui.get(port_key, default_port))
        except Exception:
            p = default_port
        return t("main.srv_udp_bind_suffix", host=h, port=p)

    def _refresh_menubar_top_level(self) -> None:
        """Top-Level-Menüs kurz von der Leiste lösen und wieder einhängen.

        Unter Windows aktualisiert die native Titelleisten-Menüleiste die sichtbaren
        Menünamen oft nicht, wenn nur QMenu.setTitle() aufgerufen wird — die
        QAction-Texte in den geöffneten Menüs sind dagegen korrekt.
        """
        mb = self.menuBar()
        menus = (
            self._menu_setup,
            self._menu_profile,
            self._menu_window,
            self._menu_protocols,
            self._menu_help,
        )
        for m in menus:
            act = m.menuAction()
            if act is not None:
                mb.removeAction(act)
        for m in menus:
            mb.addMenu(m)

    _PROTO_MENU_SPECS: tuple[tuple[str, str], ...] = (
        ("pst_tcp", "main.proto_pst_tcp"),
        ("pst_udp", "main.proto_pst_udp"),
        ("rotctld", "main.proto_rotctld"),
        ("gs232", "main.proto_gs232"),
        ("easycomm", "main.proto_easycomm"),
        ("dcu1", "main.proto_dcu1"),
        ("n1mm", "main.proto_n1mm"),
        ("ucxlog", "main.proto_ucxlog"),
        ("pst_serial", "main.proto_pst_serial"),
        ("map_web", "main.proto_map_web"),
    )

    def _build_protocols_menu(self) -> None:
        """Checkable Actions für Emulationsdienste im Menü Protokolle."""
        menu = getattr(self, "_menu_protocols", None)
        if menu is None:
            return
        menu.clear()
        self._proto_actions = {}
        menu.setToolTipsVisible(True)
        for key, label_key in self._PROTO_MENU_SPECS:
            act = QAction(t(label_key), self)
            act.setCheckable(True)
            act.setData(key)
            act.toggled.connect(partial(self._on_protocol_menu_toggled, key))
            menu.addAction(act)
            self._proto_actions[key] = act
        self._sync_protocols_menu_checks()
        self._update_protocols_menu_tooltips()

    def _on_protocols_menu_about_to_show(self) -> None:
        self._sync_protocols_menu_checks()
        self._update_protocols_menu_tooltips()

    def _protocol_label(self, key: str) -> str:
        for k, label_key in self._PROTO_MENU_SPECS:
            if k == key:
                return t(label_key)
        return key

    def _protocol_enabled(self, key: str) -> bool:
        return self._protocol_enabled_in_cfg(self.cfg, key)

    @staticmethod
    def _protocol_enabled_in_cfg(cfg: dict, key: str) -> bool:
        ui = cfg.get("ui", {}) or {}
        if key == "pst_tcp":
            return bool((cfg.get("pst_server") or {}).get("enabled", False))
        if key == "pst_udp":
            return bool(ui.get("udp_pst_enabled", False))
        if key == "rotctld":
            return bool((cfg.get("rotctld_server") or {}).get("enabled", False))
        if key == "gs232":
            return bool((cfg.get("gs232_server") or {}).get("enabled", False))
        if key == "easycomm":
            return bool((cfg.get("easycomm_server") or {}).get("enabled", False))
        if key == "dcu1":
            return bool((cfg.get("dcu1_server") or {}).get("enabled", False))
        if key == "n1mm":
            return bool((cfg.get("n1mm_rotor") or {}).get("enabled", False))
        if key == "ucxlog":
            return bool(ui.get("udp_ucxlog_enabled", False))
        if key == "pst_serial":
            return bool((cfg.get("pst_serial") or {}).get("enabled", False))
        if key == "map_web":
            return bool((cfg.get("map_webserver") or {}).get("enabled", False))
        return False

    def _sync_protocols_menu_checks(self) -> None:
        self._proto_menu_suppress = True
        try:
            for key, act in (self._proto_actions or {}).items():
                act.setChecked(self._protocol_enabled(key))
        finally:
            self._proto_menu_suppress = False

    def _sync_settings_protocol_checks(self) -> None:
        sw = getattr(self, "_settings_win", None)
        if sw is None or not hasattr(sw, "sync_protocol_enabled_from_cfg"):
            return
        try:
            sw.sync_protocol_enabled_from_cfg()
        except Exception as e:
            self._log_exception("_sync_settings_protocol_checks", e)

    @staticmethod
    def _hosts_overlap(h1: str, h2: str) -> bool:
        a = (h1 or "").strip() or "0.0.0.0"
        b = (h2 or "").strip() or "0.0.0.0"
        wild = ("0.0.0.0", "::", "")
        if a in wild or b in wild:
            return True
        return a.casefold() == b.casefold()

    def _effective_protocol_enabled(
        self, *, force_key: str | None = None, force_enabled: bool | None = None
    ) -> dict[str, bool]:
        m = {k: self._protocol_enabled(k) for k, _ in self._PROTO_MENU_SPECS}
        if force_key is None or force_enabled is None:
            return m
        m[force_key] = bool(force_enabled)
        if force_enabled:
            if force_key == "pst_tcp":
                m["pst_udp"] = False
            elif force_key == "pst_udp":
                m["pst_tcp"] = False
            elif force_key == "n1mm":
                m["ucxlog"] = False
            elif force_key == "ucxlog":
                m["n1mm"] = False
        return m

    def _protocol_bind_endpoints(
        self, enabled_map: dict[str, bool]
    ) -> list[tuple[str, str, int, str]]:
        """(key, host, port, transport) für aktivierte Netz-Dienste."""
        cfg = self.cfg
        ui = cfg.get("ui") or {}
        out: list[tuple[str, str, int, str]] = []

        def _add(key: str, host: str, port: int, transport: str) -> None:
            try:
                p = int(port)
            except (TypeError, ValueError):
                return
            if p < 1 or p > 65535:
                return
            out.append((key, (host or "").strip() or "0.0.0.0", p, transport))

        if enabled_map.get("pst_tcp"):
            ps = cfg.get("pst_server") or {}
            host = str(ps.get("listen_host", "0.0.0.0"))
            _add("pst_tcp", host, int(ps.get("listen_port_az", 4001)), "tcp")
            _add("pst_tcp", host, int(ps.get("listen_port_el", 4002)), "tcp")
        if enabled_map.get("pst_udp"):
            _add(
                "pst_udp",
                str(ui.get("udp_pst_listen_host", "127.0.0.1")),
                int(ui.get("udp_pst_port", 12000)),
                "udp",
            )
        if enabled_map.get("rotctld"):
            rc = cfg.get("rotctld_server") or {}
            _add(
                "rotctld",
                str(rc.get("listen_host", "127.0.0.1")),
                int(rc.get("listen_port", 4533)),
                "tcp",
            )
        for key, cfg_key, default_port in (
            ("gs232", "gs232_server", 4003),
            ("easycomm", "easycomm_server", 4535),
            ("dcu1", "dcu1_server", 4004),
        ):
            if not enabled_map.get(key):
                continue
            sec = cfg.get(cfg_key) or {}
            _add(
                key,
                str(sec.get("listen_host", "127.0.0.1")),
                int(sec.get("listen_port", default_port)),
                "tcp",
            )
        if enabled_map.get("n1mm"):
            nr = cfg.get("n1mm_rotor") or {}
            _add(
                "n1mm",
                str(nr.get("listen_host", "127.0.0.1")),
                int(nr.get("listen_port", 12040)),
                "udp",
            )
        if enabled_map.get("ucxlog"):
            _add(
                "ucxlog",
                str(ui.get("udp_ucxlog_listen_host", "127.0.0.1")),
                int(ui.get("udp_ucxlog_port", 12040)),
                "udp",
            )
        if enabled_map.get("map_web"):
            mws = cfg.get("map_webserver") or {}
            _add(
                "map_web",
                str(mws.get("listen_host", "0.0.0.0")),
                int(mws.get("listen_port", 80)),
                "tcp",
            )
        return out

    def _find_protocol_port_conflict(
        self, key: str
    ) -> tuple[str, int, str] | None:
        """Beim Aktivieren: (other_key, port, host) wenn Port kollidiert."""
        enabled_map = self._effective_protocol_enabled(
            force_key=key, force_enabled=True
        )
        endpoints = self._protocol_bind_endpoints(enabled_map)
        mine = [e for e in endpoints if e[0] == key]
        others = [e for e in endpoints if e[0] != key]
        for _k, host, port, transport in mine:
            for other_key, ohost, oport, otransport in others:
                if transport != otransport or port != oport:
                    continue
                if self._hosts_overlap(host, ohost):
                    return other_key, port, host
        # Selbstkollision (z. B. PST AZ/EL gleicher Port)
        for i, (_k1, h1, p1, t1) in enumerate(mine):
            for _k2, h2, p2, t2 in mine[i + 1 :]:
                if t1 == t2 and p1 == p2 and self._hosts_overlap(h1, h2):
                    return key, p1, h1
        return None

    def _protocol_menu_tooltip(self, key: str) -> str:
        cfg = self.cfg
        ui = cfg.get("ui") or {}
        if key == "pst_tcp":
            ps = cfg.get("pst_server") or {}
            return t(
                "main.proto_tooltip_tcp_dual",
                host=str(ps.get("listen_host", "0.0.0.0")),
                port_az=int(ps.get("listen_port_az", 4001)),
                port_el=int(ps.get("listen_port_el", 4002)),
            )
        if key == "pst_udp":
            return t(
                "main.proto_tooltip_udp",
                host=str(ui.get("udp_pst_listen_host", "127.0.0.1")),
                port=int(ui.get("udp_pst_port", 12000)),
            )
        if key == "rotctld":
            rc = cfg.get("rotctld_server") or {}
            return t(
                "main.proto_tooltip_tcp",
                host=str(rc.get("listen_host", "127.0.0.1")),
                port=int(rc.get("listen_port", 4533)),
            )
        if key in ("gs232", "easycomm", "dcu1"):
            cfg_key = {
                "gs232": "gs232_server",
                "easycomm": "easycomm_server",
                "dcu1": "dcu1_server",
            }[key]
            defaults = {"gs232": 4003, "easycomm": 4535, "dcu1": 4004}
            sec = cfg.get(cfg_key) or {}
            return t(
                "main.proto_tooltip_tcp",
                host=str(sec.get("listen_host", "127.0.0.1")),
                port=int(sec.get("listen_port", defaults[key])),
            )
        if key == "n1mm":
            nr = cfg.get("n1mm_rotor") or {}
            return t(
                "main.proto_tooltip_udp_n1mm",
                listen=str(nr.get("listen_host", "127.0.0.1")),
                lport=int(nr.get("listen_port", 12040)),
                bcast=str(nr.get("broadcast_host", "127.0.0.1")),
                bport=int(nr.get("broadcast_port", 13010)),
            )
        if key == "ucxlog":
            return t(
                "main.proto_tooltip_udp",
                host=str(ui.get("udp_ucxlog_listen_host", "127.0.0.1")),
                port=int(ui.get("udp_ucxlog_port", 12040)),
            )
        if key == "pst_serial":
            ps = cfg.get("pst_serial") or {}
            ports = []
            for item in ps.get("listeners") or []:
                if not isinstance(item, dict):
                    continue
                port = str(item.get("port", "") or "").strip()
                if port:
                    ports.append(self._pst_serial_display_port(port))
            if not ports:
                return t("main.proto_tooltip_serial_off")
            return t("main.proto_tooltip_serial", detail=", ".join(ports))
        if key == "map_web":
            mws = cfg.get("map_webserver") or {}
            return t(
                "main.proto_tooltip_tcp",
                host=str(mws.get("listen_host", "0.0.0.0")),
                port=int(mws.get("listen_port", 80)),
            )
        return ""

    def _update_protocols_menu_tooltips(self) -> None:
        for key, act in (self._proto_actions or {}).items():
            tip = self._protocol_menu_tooltip(key)
            act.setToolTip(tip)
            act.setStatusTip(tip)

    def _on_protocol_menu_toggled(self, key: str, checked: bool) -> None:
        if getattr(self, "_proto_menu_suppress", False):
            return
        if checked:
            conflict = self._find_protocol_port_conflict(key)
            if conflict is not None:
                other_key, port, host = conflict
                QMessageBox.warning(
                    self,
                    t("app.title"),
                    t(
                        "main.proto_port_conflict",
                        name=self._protocol_label(key),
                        other=self._protocol_label(other_key),
                        port=port,
                        host=host,
                    ),
                )
                self._sync_protocols_menu_checks()
                return
        self._set_protocol_enabled(key, bool(checked))

    def _set_protocol_enabled(self, key: str, enabled: bool) -> None:
        """Config-Flag setzen, Konflikte auflösen, speichern und Dienst anwenden."""
        ui = self.cfg.setdefault("ui", {})
        if key == "pst_tcp":
            self.cfg.setdefault("pst_server", {})["enabled"] = enabled
            if enabled:
                ui["udp_pst_enabled"] = False
        elif key == "pst_udp":
            ui["udp_pst_enabled"] = enabled
            if enabled:
                self.cfg.setdefault("pst_server", {})["enabled"] = False
        elif key == "rotctld":
            self.cfg.setdefault("rotctld_server", {})["enabled"] = enabled
        elif key == "gs232":
            self.cfg.setdefault("gs232_server", {})["enabled"] = enabled
        elif key == "easycomm":
            self.cfg.setdefault("easycomm_server", {})["enabled"] = enabled
        elif key == "dcu1":
            self.cfg.setdefault("dcu1_server", {})["enabled"] = enabled
        elif key == "n1mm":
            self.cfg.setdefault("n1mm_rotor", {})["enabled"] = enabled
            if enabled:
                ui["udp_ucxlog_enabled"] = False
        elif key == "ucxlog":
            ui["udp_ucxlog_enabled"] = enabled
            if enabled:
                self.cfg.setdefault("n1mm_rotor", {})["enabled"] = False
        elif key == "pst_serial":
            ps = self.cfg.setdefault("pst_serial", {})
            ps["enabled"] = enabled
            # Listener-Haken mitziehen, damit Settings/Apply denselben Zustand behalten.
            for item in ps.get("listeners") or []:
                if isinstance(item, dict):
                    item["enabled"] = bool(enabled)
        elif key == "map_web":
            self.cfg.setdefault("map_webserver", {})["enabled"] = enabled
        else:
            return
        try:
            self.save_cfg_cb(self.cfg)
        except Exception as e:
            self._log_exception("_set_protocol_enabled save", e)
        self._apply_protocol_toggle(key)
        # Gegenseitig ausgeschlossene Dienste ebenfalls anwenden
        if key == "pst_tcp" and enabled:
            self._apply_protocol_toggle("pst_udp")
        elif key == "pst_udp" and enabled:
            self._apply_protocol_toggle("pst_tcp")
        elif key == "n1mm" and enabled:
            self._apply_protocol_toggle("ucxlog")
        elif key == "ucxlog" and enabled:
            self._apply_protocol_toggle("n1mm")
        self._sync_protocols_menu_checks()
        self._sync_settings_protocol_checks()
        self._update_srv_rows_visibility()
        self._show_bind_errors()

    def _apply_protocol_toggle(self, key: str) -> None:
        """Einzelnen Emulationsdienst nach Menü-Toggle starten/stoppen."""
        try:
            if key == "pst_tcp":
                en = bool(self.cfg.get("pst_server", {}).get("enabled", False))
                if en:
                    ps = self.cfg.get("pst_server") or {}
                    self.pst.restart(
                        str(ps.get("listen_host", "0.0.0.0")),
                        int(ps.get("listen_port_az", 4001)),
                        int(ps.get("listen_port_el", 4002)),
                    )
                elif getattr(self.pst, "running", False):
                    self.pst.stop()
                # Gegenseite UDP ggf. stoppen
                if self._udp_pst is not None and not bool(
                    self.cfg.get("ui", {}).get("udp_pst_enabled", False)
                ):
                    self._udp_pst.start(enabled=False)
            elif key == "pst_udp":
                if self._udp_pst is not None:
                    ui = self.cfg.get("ui", {})
                    self._udp_pst.start(
                        enabled=bool(ui.get("udp_pst_enabled", False)),
                        port=int(ui.get("udp_pst_port", 12000)),
                        listen_host=str(ui.get("udp_pst_listen_host", "127.0.0.1")),
                    )
                if not bool(self.cfg.get("pst_server", {}).get("enabled", False)):
                    if getattr(self.pst, "running", False):
                        self.pst.stop()
            elif key == "rotctld":
                srv = self._rotctld_server
                if srv is None:
                    return
                rc = self.cfg.get("rotctld_server") or {}
                if bool(rc.get("enabled", False)):
                    srv.restart(
                        str(rc.get("listen_host", "127.0.0.1")),
                        int(rc.get("listen_port", 4533)),
                    )
                elif getattr(srv, "running", False):
                    srv.stop()
            elif key in ("gs232", "easycomm", "dcu1"):
                self._apply_line_proto_servers_from_cfg()
            elif key in ("n1mm", "ucxlog"):
                self._apply_n1mm_from_cfg()
                if self._udp_ucxlog is not None:
                    ui = self.cfg.get("ui", {})
                    self._udp_ucxlog.start(
                        enabled=bool(ui.get("udp_ucxlog_enabled", False)),
                        port=int(ui.get("udp_ucxlog_port", 12040)),
                        listen_host=str(ui.get("udp_ucxlog_listen_host", "127.0.0.1")),
                    )
            elif key == "pst_serial":
                if self.pst_serial is not None:
                    ps_cfg = self.cfg.get("pst_serial", {}) or {}
                    self.pst_serial.update_config(ps_cfg)
                    if bool(ps_cfg.get("enabled", False)):
                        self.pst_serial.start_all()
                    else:
                        self.pst_serial.stop_all()
            elif key == "map_web":
                self._apply_map_webserver_from_cfg(show_error=False)
        except Exception as e:
            self._log_exception(f"_apply_protocol_toggle {key}", e)

    def _refresh_profile_menu(self) -> None:
        """Menü „Profile“ neu aufbauen; nur sichtbar bei mehr als einem Profil."""
        from ..profile_store import get_active_profile_id, list_profiles

        menu = getattr(self, "_menu_profile", None)
        profiles = list_profiles()
        active = get_active_profile_id()
        if menu is not None:
            self._profile_menu_suppress = True
            try:
                menu.clear()
                menu.setTitle(t("main.menu_profile"))
                group = QActionGroup(self)
                group.setExclusive(True)
                self._profile_action_group = group
                for p in profiles:
                    pid = str(p.get("id") or "")
                    name = str(p.get("name") or pid)
                    act = QAction(name, self)
                    act.setCheckable(True)
                    act.setData(pid)
                    group.addAction(act)
                    menu.addAction(act)
                    act.setChecked(pid == active)
                    act.toggled.connect(partial(self._on_profile_menu_toggled, pid))
            finally:
                self._profile_menu_suppress = False
            act = menu.menuAction()
            if act is not None:
                act.setVisible(len(profiles) >= 2)
        try:
            mw = getattr(self, "_map_win", None)
            if mw is not None and hasattr(mw, "_refresh_profile_dropdown"):
                mw._refresh_profile_dropdown()
        except Exception:
            pass
        try:
            cw = getattr(self, "_compass_win", None)
            if cw is not None and hasattr(cw, "_refresh_profile_dropdown"):
                cw._refresh_profile_dropdown()
        except Exception:
            pass

    def _on_profile_menu_toggled(self, profile_id: str, checked: bool) -> None:
        if getattr(self, "_profile_menu_suppress", False):
            return
        if not checked:
            return
        if self._profile_switch_blocked_by_motion(profile_id):
            QMessageBox.information(
                self, t("app.title"), t("main.profile_switch_blocked_moving")
            )
            self._refresh_profile_menu()
            return
        self._switch_rotor_profile(profile_id)

    def _profile_switch_blocked_by_motion(self, profile_id: str = "") -> bool:
        """Profilwechsel sperren, solange der Rotor fährt (sonst fehlt das Polling der Bewegung)."""
        try:
            from ..profile_store import get_active_profile_id

            if profile_id and str(profile_id) == str(get_active_profile_id()):
                return False
        except Exception:
            pass
        try:
            return bool(self.ctrl.is_any_axis_moving())
        except Exception:
            return False

    def _active_browser_relay(self):
        """Browser-Bus-Relay (Display via Web Serial), falls gerade aktiv — sonst None."""
        relay = getattr(self, "_browser_bus_relay", None)
        try:
            if relay is not None and bool(relay.is_active()):
                return relay
        except Exception:
            pass
        return None

    @staticmethod
    def _controller_link_mode_from_chw(chw: object) -> int:
        """0=RS485, 1=PC-USB, 2=WEB — aus controller_hw eines Profils."""
        ch = chw if isinstance(chw, dict) else {}
        try:
            lm = int(ch.get("link_mode", -1))
        except (TypeError, ValueError):
            lm = -1
        if lm in (0, 1, 2):
            return lm
        if bool(ch.get("usb_remote", False)):
            return 1
        return 0

    def _keep_browser_relay_link(self, relay) -> None:
        """Config des Relays nachziehen und Controller-Link auf den Browser belassen."""
        if relay is None:
            return
        try:
            relay.update_cfg(self.cfg)
        except Exception as e:
            self._log_exception("browser relay update_cfg", e)
        try:
            if bool(relay.is_active()):
                self.ctrl.set_controller_link(relay.ctrl_hw, True)
        except Exception as e:
            self._log_exception("browser relay set_controller_link", e)

    def _release_browser_controller_for_desktop(
        self, *, target_link_mode: int, timeout_s: float = 2.5
    ) -> None:
        """WEB-Relay verlassen: SETLINKMODE am Display, Browser trennt Web Serial, Relay aus.

        Danach ist der COM-Port frei für den Desktop-Proxy (PC-USB) bzw. RS485.
        """
        import time

        relay = self._active_browser_relay()
        if relay is None:
            return
        # Noch über den Browser: Ziel-Modus am Controller setzen (NVS), ACK auf altem Pfad.
        try:
            chw = self.cfg.get("controller_hw") if isinstance(self.cfg.get("controller_hw"), dict) else {}
            dst = int(chw.get("cont_id", 2) or 2)
            mode = int(target_link_mode)
            if dst > 0 and mode in (0, 1, 2) and hasattr(self.ctrl, "sync_ui_command_response"):
                self._keep_browser_relay_link(relay)
                self.ctrl.sync_ui_command_response(
                    dst,
                    "SETLINKMODE",
                    str(mode),
                    "ACK_SETLINKMODE",
                    timeout_s=1.5,
                )
        except Exception as e:
            self._log_exception("_release_browser_controller_for_desktop SETLINKMODE", e)
        try:
            if hasattr(relay, "request_force_disconnect"):
                relay.request_force_disconnect()
        except Exception as e:
            self._log_exception("_release_browser_controller_for_desktop force_disconnect", e)
        deadline = time.time() + max(0.5, float(timeout_s))
        while time.time() < deadline:
            if self._active_browser_relay() is None:
                break
            try:
                from PySide6.QtWidgets import QApplication

                app = QApplication.instance()
                if app is not None:
                    app.processEvents()
            except Exception:
                pass
            time.sleep(0.08)
        still = self._active_browser_relay()
        if still is not None:
            try:
                still.detach()
            except Exception as e:
                self._log_exception("_release_browser_controller_for_desktop detach", e)
        try:
            self.ctrl.set_controller_link(getattr(self, "ctrl_hw", None), False)
        except Exception:
            pass

    def _push_web_display_rotor_ids(self) -> None:
        """Display (Web Serial) auf die Rotor-Slave-IDs des aktiven Profils stellen.

        Der Display im Modus WEB spricht den Rotor direkt an. Hat das Profil eine andere
        Slave-ID als zuvor (z. B. 22 → 20), antwortet sonst niemand — unabhängig davon,
        ob „Hardware-Controller verwenden“ im Profil gesetzt ist.
        """
        relay = self._active_browser_relay()
        if relay is None:
            return
        try:
            from ..rotor_backup import push_controller_rotor_ids

            self._keep_browser_relay_link(relay)
            ok = push_controller_rotor_ids(self.ctrl, self.cfg)
            if not ok:
                self.logbuf.write("WARN", t("main.web_display_ids_push_warn"))
            else:
                self.logbuf.write("INFO", t("main.web_display_ids_pushed"))
        except Exception as e:
            self._log_exception("_push_web_display_rotor_ids", e)

    def _schedule_push_web_display_rotor_ids_after_relay(self) -> None:
        """UI-Thread: Display-IDs nach Browser-Anbindung (Web Serial) verzögert pushen."""
        QTimer.singleShot(700, self, self._push_web_display_rotor_ids)

    def _on_browser_relay_attached(self) -> None:
        """Browser hat POST /api/bus (Relay) — Callback läuft im HTTP-Thread."""
        try:
            self._browser_relay_attached.emit()
        except Exception as e:
            self._log_exception("_on_browser_relay_attached", e)

    def _wait_hw_connected_for_profile_push(self, timeout_s: float = 4.0) -> bool:
        """Kurz warten bis Hardware-Link steht (nach update_cfg / Safe-Reconnect).

        Im Controller-Remote-USB-Modus wartet auf den USB-Controller-Link,
        weil SETCON* dorthin gehen.
        """
        import time

        chw = self.cfg.get("controller_hw") if isinstance(self.cfg.get("controller_hw"), dict) else {}
        use_ctrl = bool(chw.get("enabled", True)) and bool(chw.get("usb_remote", False))
        if self._active_browser_relay() is not None:
            use_ctrl = False  # Display über Browser: Rotor-Link reicht (kein lokaler COM)
        hw = self.ctrl_hw if use_ctrl else getattr(self, "hw", None)
        if hw is None:
            return False
        try:
            if bool(hw.is_connected()):
                return True
        except Exception:
            pass
        deadline = time.time() + max(0.2, float(timeout_s))
        while time.time() < deadline:
            try:
                if bool(hw.is_connected()):
                    return True
            except Exception:
                pass
            try:
                QApplication.processEvents()
            except Exception:
                pass
            time.sleep(0.05)
        try:
            return bool(hw.is_connected())
        except Exception:
            return False

    def _reload_active_profile(self) -> None:
        """Aktives Profil komplett neu anwenden (z. B. nach Ende des Inbetriebnahme-Wizards)."""
        from ..profile_store import get_active_profile_id

        self._switch_rotor_profile(str(get_active_profile_id() or ""), defer_heavy=True, force=True)

    def _switch_rotor_profile(
        self, profile_id: str, *, defer_heavy: bool = False, force: bool = False
    ) -> None:
        """Aktives Profil speichern, neues laden, HW/Server anwenden, Bus-Caches neu lesen.

        ``defer_heavy=True`` (Inbetriebnahme-Wizard): Config/HW sofort, Settings-Rebuild
        und Server-Restarts erst nach dem Event-Loop-Tick — UI bleibt responsiv.
        ``force=True``: auch bei bereits aktivem Profil neu laden und alles anwenden.
        """
        from ..i18n import load_lang
        from ..profile_store import get_active_profile_id, save_active_config, switch_profile

        pid = str(profile_id or "").strip()
        if not pid:
            return
        if pid == get_active_profile_id() and not force:
            self._refresh_profile_menu()
            if not defer_heavy:
                sw = getattr(self, "_settings_win", None)
                if sw is not None and hasattr(sw, "refresh_profiles_list"):
                    try:
                        sw.refresh_profiles_list()
                    except Exception:
                        pass
            return

        if self._profile_switch_blocked_by_motion(pid):
            # Sicherheitsnetz für alle Aufrufer (Menü, Karte, Web): Rotor fährt.
            self.logbuf.write("WARN", t("main.profile_switch_blocked_moving"))
            self._refresh_profile_menu()
            return

        old_lang = str((self.cfg.get("ui") or {}).get("language") or "")
        old_chw = dict(self.cfg.get("controller_hw") or {}) if isinstance(self.cfg.get("controller_hw"), dict) else {}
        try:
            save_active_config(self.cfg)
            new_cfg = switch_profile(pid)
        except Exception as exc:
            QMessageBox.warning(
                self,
                t("app.title"),
                t("main.profile_switch_error", err=str(exc)),
            )
            self._refresh_profile_menu()
            return

        self.cfg.clear()
        self.cfg.update(new_cfg)

        try:
            self.ctrl.update_polling(self.cfg.get("polling_ms", {}))
        except Exception as e:
            self._log_exception("_switch_rotor_profile update_polling", e)
        try:
            from ..axis_link import (
                dual_axis_link_active,
                ensure_setup_axis_endpoints,
                link_cfg_for_axis,
                sync_hardware_link_from_az,
            )
            from ..hardware_client import HardwareClient

            ensure_setup_axis_endpoints(self.cfg)
            sync_hardware_link_from_az(self.cfg)
            az_cfg = link_cfg_for_axis(self.cfg, "az")
            want_dual = dual_axis_link_active(self.cfg)
            self.hw.update_cfg(
                az_cfg if want_dual else (self.cfg.get("hardware_link") or {})
            )
            el_hw = getattr(self.ctrl, "el_hw", None)
            if want_dual:
                el_cfg = link_cfg_for_axis(self.cfg, "el")
                if el_hw is None:
                    el_hw = HardwareClient(el_cfg, self.logbuf)
                    el_hw.start()
                    self.ctrl.set_el_link(el_hw)
                else:
                    el_hw.update_cfg(el_cfg)
                    self.ctrl.set_el_link(el_hw)
            elif el_hw is not None:
                try:
                    el_hw.stop()
                except Exception:
                    pass
                self.ctrl.set_el_link(None)
            proxy = getattr(self, "_controller_remote_proxy", None)
            if proxy is not None and hasattr(proxy, "refresh_rotor_hooks"):
                try:
                    proxy.refresh_rotor_hooks()
                except Exception:
                    pass
        except Exception as e:
            self._log_exception("_switch_rotor_profile el_hw", e)
        try:
            self._apply_controller_link_after_profile_switch(old_chw)
        except Exception as e:
            self._log_exception("_switch_rotor_profile controller_link", e)

        try:
            from ..rotor_backup import apply_live_ids_from_cfg

            apply_live_ids_from_cfg(self.ctrl, self.cfg)
        except Exception as e:
            self._log_exception("_switch_rotor_profile apply_live_ids", e)
            rb = self.cfg.get("rotor_bus") or {}
            try:
                self.ctrl.update_ids(
                    int(rb.get("master_id", 0)),
                    int(rb.get("slave_az", 1)),
                    int(rb.get("slave_el", 1)),
                    bool(rb.get("enable_az", True)),
                    bool(rb.get("enable_el", False)),
                )
            except Exception as e2:
                self._log_exception("_switch_rotor_profile update_ids", e2)

        # Nur wenn neues Profil weiterhin WEB nutzt: Relay behalten.
        new_lm = self._controller_link_mode_from_chw(self.cfg.get("controller_hw"))
        if new_lm == 2:
            self._keep_browser_relay_link(self._active_browser_relay())

        try:
            if hasattr(self.ctrl, "reset_bus_discovery_state"):
                self.ctrl.reset_bus_discovery_state()
        except Exception as e:
            self._log_exception("_switch_rotor_profile reset_bus_discovery_state", e)

        settings_was_visible = False
        sw = getattr(self, "_settings_win", None)
        try:
            settings_was_visible = bool(sw is not None and sw.isVisible())
        except Exception:
            settings_was_visible = False

        self._refresh_profile_menu()

        if defer_heavy:
            # Wizard: sofort zurückkehren; Rest im nächsten Event-Loop-Tick.
            # Settings-Fenster nicht neu bauen — das würde bei offenem Wizard
            # (Einstellungen → Inbetriebnahme) den Parent zerstören und abstürzen.
            QTimer.singleShot(
                0,
                lambda ol=old_lang, oc=dict(old_chw), vis=settings_was_visible: self._switch_rotor_profile_heavy_tail(
                    ol, oc, settings_was_visible=vis, skip_settings_rebuild=True
                ),
            )
            return

        self._switch_rotor_profile_heavy_tail(
            old_lang, old_chw, settings_was_visible=settings_was_visible
        )

    def _switch_rotor_profile_heavy_tail(
        self,
        old_lang: str,
        old_chw: dict,
        *,
        settings_was_visible: bool = False,
        skip_settings_rebuild: bool = False,
    ) -> None:
        """Settings-Rebuild, Server-Restarts und UI nach Profilwechsel."""
        from ..i18n import load_lang

        if not skip_settings_rebuild:
            try:
                self._rebuild_settings_win()
                if settings_was_visible:
                    self._open_settings()
            except Exception as e:
                self._log_exception("_switch_rotor_profile rebuild settings", e)
        elif settings_was_visible:
            # Nach Wizard-Ende nachholen (siehe _flush_settings_rebuild_after_wizard).
            self._settings_rebuild_pending = True

        try:
            self._last_main_antenna_labels = None
            self._refresh_main_antenna_dropdown_labels_if_needed()
        except Exception as e:
            self._log_exception("_switch_rotor_profile antenna_combo", e)

        old_chw_copy = dict(old_chw) if isinstance(old_chw, dict) else {}
        QTimer.singleShot(
            0, lambda: self._finish_profile_switch_hardware(old_chw_copy)
        )

        pst = self.cfg.get("pst_server") or {}
        try:
            if bool(pst.get("enabled", False)):
                self.pst.restart(
                    str(pst.get("listen_host", "0.0.0.0")),
                    int(pst.get("listen_port_az", 4001)),
                    int(pst.get("listen_port_el", 4002)),
                )
            elif getattr(self.pst, "running", False):
                self.pst.stop()
        except Exception as e:
            self._log_exception("_switch_rotor_profile pst.restart", e)

        if self._rotctld_server is not None:
            try:
                rc = self.cfg.get("rotctld_server") or {}
                if bool(rc.get("enabled", False)):
                    if hasattr(self._rotctld_server, "restart"):
                        self._rotctld_server.restart(
                            str(rc.get("listen_host", "127.0.0.1")),
                            int(rc.get("listen_port", 4533)),
                        )
                    elif not getattr(self._rotctld_server, "running", False):
                        self._rotctld_server.start()
                elif getattr(self._rotctld_server, "running", False):
                    self._rotctld_server.stop()
            except Exception as e:
                self._log_exception("_switch_rotor_profile rotctld", e)

        self._apply_line_proto_servers_from_cfg()
        self._apply_n1mm_from_cfg()

        if self._map_webserver is not None:
            try:
                self._apply_map_webserver_from_cfg(show_error=False)
            except Exception as e:
                self._log_exception("_switch_rotor_profile map_webserver", e)

        try:
            if self._rig_bridge_manager is not None and "rig_bridge" in self.cfg:
                self._rig_bridge_manager.update_config(self.cfg["rig_bridge"])
        except Exception as e:
            self._log_exception("_switch_rotor_profile rig_bridge", e)

        new_lang = str((self.cfg.get("ui") or {}).get("language") or "")
        lang_changed = bool(new_lang) and new_lang != old_lang
        if lang_changed:
            try:
                load_lang(new_lang)
            except Exception:
                pass

        self._after_settings_applied()
        self._update_groupbox_titles()
        self._update_axis_visibility()
        self._update_homing_buttons_visibility()
        self._update_encoder_dependent_settings_ui()
        try:
            self._update_wind_visibility()
        except Exception:
            pass
        try:
            self._on_rotor_type_changed_ui()
        except Exception:
            pass

        self._refresh_profile_menu()

        # HTML-Cache als veraltet markieren, aber alten Inhalt behalten bis Rebuild —
        # sonst liefert der Webserver kurz „Map unavailable“ beim Reload.
        try:
            self._map_web_html_cache_ts = 0.0
        except Exception:
            pass

        if lang_changed:
            try:
                self._rebuild_all_windows()
            except Exception as e:
                self._log_exception("_switch_rotor_profile rebuild_all_windows", e)
            try:
                self._tick_map_webserver_cache()
            except Exception:
                pass
            try:
                from ..profile_store import get_active_profile_id

                self._web_profile_applied_id = str(get_active_profile_id() or "")
            except Exception:
                pass
            return

        try:
            if hasattr(self, "_map_win") and self._map_win is not None:
                self._map_win.reload_for_settings_change()
        except Exception:
            pass
        try:
            cw = getattr(self, "_compass_win", None)
            if cw is not None and hasattr(cw, "refresh_visibility"):
                cw.refresh_visibility()
            if cw is not None and hasattr(cw, "update_el_rotor_type_display"):
                cw.update_el_rotor_type_display()
        except Exception:
            pass

        self._retranslate_ui()
        try:
            self._tick_map_webserver_cache()
        except Exception:
            pass
        try:
            from ..profile_store import get_active_profile_id

            self._web_profile_applied_id = str(get_active_profile_id() or "")
        except Exception:
            pass

    def _apply_controller_link_after_profile_switch(self, old_chw: dict) -> None:
        """Controller-Link nach Profilwechsel: WEB↔PC-USB↔RS485 sauber umhängen."""
        import threading

        from ..controller_remote_usb import ControllerRemoteUsbProxy

        new_chw = (
            self.cfg.get("controller_hw")
            if isinstance(self.cfg.get("controller_hw"), dict)
            else {}
        )
        old_lm = self._controller_link_mode_from_chw(old_chw)
        new_lm = self._controller_link_mode_from_chw(new_chw)
        proxy = getattr(self, "_controller_remote_proxy", None)
        if proxy is not None:
            try:
                proxy.update_cfg(self.cfg)
            except Exception as e:
                self._log_exception("_apply_controller_link_after_profile_switch update_cfg", e)

        # WEB verlassen → Browser muss den USB-Port freigeben, sonst blockiert COM.
        if self._active_browser_relay() is not None and new_lm != 2:
            self._release_browser_controller_for_desktop(target_link_mode=new_lm)

        want = ControllerRemoteUsbProxy.want_remote(self.cfg) and new_lm == 1
        web_relay_on = self._active_browser_relay() is not None
        if proxy is None:
            return
        try:
            active = bool(proxy.is_active())
        except Exception:
            active = False
        # WEB-Profil: lokalen COM-Proxy nicht starten (Browser hält den Port).
        if new_lm == 2:
            if active:
                threading.Thread(
                    target=lambda: proxy.stop(send_remote_off=False),
                    name="remote-usb-leave-for-web",
                    daemon=True,
                ).start()
            return
        if active == want:
            return
        if want and web_relay_on:
            # Sollte nach Release nicht mehr vorkommen — defensiv.
            return
        threading.Thread(
            target=lambda: proxy.apply_mode(want, timeout_s=8.0),
            name="remote-usb-profile",
            daemon=True,
        ).start()
        if old_lm != new_lm:
            try:
                self.logbuf.write(
                    "INFO",
                    f"Controller-Link Profilwechsel: {old_lm} → {new_lm}",
                )
            except Exception:
                pass

    def _finish_profile_switch_hardware(self, old_chw: dict) -> None:
        """SETCON*/Antennen nach Profilwechsel — nach dem UI-Rebuild, damit Einstellungen nicht einfrieren."""
        try:
            from ..rotor_backup import push_controller_hw_diff

            new_chw = self.cfg.get("controller_hw") if isinstance(self.cfg.get("controller_hw"), dict) else {}
            new_lm = self._controller_link_mode_from_chw(new_chw)
            relay = self._active_browser_relay()
            if new_lm == 2:
                self._keep_browser_relay_link(relay)
            connected = self._wait_hw_connected_for_profile_push(timeout_s=4.0)
            relay = self._active_browser_relay()
            if new_lm == 2:
                self._keep_browser_relay_link(relay)
            enc3 = False
            try:
                fn = getattr(self.ctrl, "abs_encoder_no_homing", None)
                enc3 = bool(fn()) if callable(fn) else False
            except Exception:
                enc3 = False
            ok_push = push_controller_hw_diff(
                self.ctrl,
                old_chw=old_chw,
                new_chw=new_chw,
                connected=connected,
                encoder_type3=enc3,
                force=True,
                skip_remote=(relay is not None) or new_lm == 2,
            )
            # SETLINKMODE an Controllerspiegeln (falls Push über USB/COM lief)
            if connected and new_lm in (0, 1, 2) and not ((relay is not None) or new_lm == 2):
                try:
                    dst = int(new_chw.get("cont_id", 2) or 2)
                    if dst > 0 and hasattr(self.ctrl, "sync_ui_command_response"):
                        self.ctrl.sync_ui_command_response(
                            dst,
                            "SETLINKMODE",
                            str(int(new_lm)),
                            "ACK_SETLINKMODE",
                            timeout_s=1.5,
                        )
                except Exception as e:
                    self._log_exception("_finish_profile_switch_hardware SETLINKMODE", e)
            if new_lm == 2:
                self._keep_browser_relay_link(self._active_browser_relay())
                self._push_web_display_rotor_ids()
            if not connected:
                self.logbuf.write("WARN", t("main.profile_controller_push_offline"))
            elif not ok_push:
                self.logbuf.write("WARN", t("main.profile_controller_push_warn"))
            try:
                from ..rotor_backup import push_profile_antenna_offsets

                ok_ant = push_profile_antenna_offsets(
                    self.ctrl, self.cfg, connected=connected
                )
                if connected and not ok_ant:
                    self.logbuf.write("WARN", t("main.profile_antenna_offset_push_warn"))
                    if hasattr(self.ctrl, "request_antenna_offsets"):
                        self.ctrl.request_antenna_offsets(priority=1)
            except Exception as e:
                self._log_exception("_finish_profile_switch_hardware antenna", e)
        except Exception as e:
            self._log_exception("_finish_profile_switch_hardware", e)

    def _retranslate_ui(self):
        """Alle Texte des Hauptfensters auf die aktuelle Sprache aktualisieren."""
        self._last_title = ""  # Cache zurücksetzen damit Neuaufbau greift
        self._update_title_bar()
        self._menu_setup.setTitle(t("main.menu_setup"))
        self._act_settings.setText(t("main.btn_settings"))
        self._act_commands.setText(t("main.btn_commands"))
        if getattr(self, "_act_commissioning", None) is not None:
            self._act_commissioning.setText(t("main.btn_commissioning"))
        self._act_statistics.setText(t("main.menu_statistics"))
        self._act_delwarn.setText(t("main.menu_delwarn"))
        self._menu_profile.setTitle(t("main.menu_profile"))
        self._refresh_profile_menu()
        self._menu_window.setTitle(t("main.menu_window"))
        self._act_win_compass.setText(t("main.btn_compass"))
        self._act_win_map.setText(t("main.btn_map"))
        self._act_win_rotor_overview.setText(t("main.menu_rotor_overview"))
        self._act_win_rotor_overview_web.setText(t("main.menu_rotor_overview_web"))
        self._act_win_rotor_overview_web.setToolTip(tt("main.menu_rotor_overview_web_tooltip"))
        self._act_win_weather.setText(t("main.btn_weather"))
        self._act_win_warnings_errors.setText(t("main.menu_win_warnings_errors"))
        self._menu_protocols.setTitle(t("main.menu_protocols"))
        self._build_protocols_menu()
        self._menu_help.setTitle(t("main.menu_help"))
        self._act_version.setText(t("main.menu_version"))
        self._act_log.setText(t("main.btn_log"))
        if getattr(self, "_act_bug_report", None) is not None:
            self._act_bug_report.setText(t("main.menu_bug_report"))
        try:
            if self._tray_icon is not None:
                self._tray_icon.setToolTip(t("app.title"))
            if self._act_tray_restore is not None:
                self._act_tray_restore.setText(t("app.title"))
            if self._act_tray_compass is not None:
                self._act_tray_compass.setText(t("main.btn_compass"))
            if self._act_tray_map is not None:
                self._act_tray_map.setText(t("main.btn_map"))
            if self._act_tray_weather is not None:
                self._act_tray_weather.setText(t("main.btn_weather"))
            if self._act_tray_settings is not None:
                self._act_tray_settings.setText(t("main.btn_settings"))
            if self._act_tray_commands is not None:
                self._act_tray_commands.setText(t("main.btn_commands"))
            if self._act_tray_quit is not None:
                self._act_tray_quit.setText(t("main.tray_quit"))
        except Exception:
            pass
        self._refresh_menubar_top_level()
        self.btn_open_compass.setText(t("main.btn_compass"))
        self.btn_open_map.setText(t("main.btn_map"))
        self.btn_park.setText(t("main.btn_park"))
        try:
            self.btn_park.setToolTip(tt("main.btn_park_tooltip"))
        except Exception:
            pass
        try:
            self.gb_control.setTitle(t("main.group_control"))
        except Exception:
            pass
        try:
            if hasattr(self, "gb_antenna"):
                self.gb_antenna.setTitle(t("main.group_antenna_select"))
        except Exception:
            pass
        try:
            if hasattr(self, "_rig_freq_row"):
                self._rig_freq_row.setTitle(t("main.group_radio"))
        except Exception:
            pass
        # Server-GroupBox: Überschriften + Beschriftungen der Formularzeilen
        try:
            self.gb_srv.setTitle(t("main.group_server"))
            if hasattr(self, "_lbl_rig_freq_unit"):
                self._lbl_rig_freq_unit.setText(t("main.rig_freq_suffix"))
            if hasattr(self, "_ed_rig_freq"):
                self._ed_rig_freq.setPlaceholderText(t("main.rig_freq_placeholder"))
            sf = self._srv_form
            lab = sf.labelForField(self._srv_row_hw_w)
            if isinstance(lab, QLabel):
                lab.setText(t("main.srv_hw_label"))
            lab = sf.labelForField(self._srv_row_pst_w)
            if isinstance(lab, QLabel):
                lab.setText(t("main.srv_pst_label"))
            lab = sf.labelForField(self._srv_row_rotctld_w)
            if isinstance(lab, QLabel):
                lab.setText(t("main.srv_rotctld_label"))
            lab = sf.labelForField(self._srv_row_gs232_w)
            if isinstance(lab, QLabel):
                lab.setText(t("main.srv_gs232_label"))
            lab = sf.labelForField(self._srv_row_easycomm_w)
            if isinstance(lab, QLabel):
                lab.setText(t("main.srv_easycomm_label"))
            lab = sf.labelForField(self._srv_row_dcu1_w)
            if isinstance(lab, QLabel):
                lab.setText(t("main.srv_dcu1_label"))
            lab = sf.labelForField(self._srv_row_n1mm_w)
            if isinstance(lab, QLabel):
                lab.setText(t("main.srv_n1mm_label"))
            lab = sf.labelForField(self._srv_row_map_web_w)
            if isinstance(lab, QLabel):
                lab.setText(t("main.srv_map_web_label"))
            lab = sf.labelForField(self._srv_row_ucxlog_w)
            if isinstance(lab, QLabel):
                lab.setText(t("main.srv_ucxlog_prefix"))
            lab = sf.labelForField(self._srv_row_pst_udp_w)
            if isinstance(lab, QLabel):
                lab.setText(t("main.srv_pst_udp_prefix"))
            lab = sf.labelForField(self._srv_row_pst_serial_w)
            if isinstance(lab, QLabel):
                lab.setText(t("main.srv_pst_serial_label"))
            lab = sf.labelForField(self._srv_row_aswatch_w)
            if isinstance(lab, QLabel):
                lab.setText(t("main.srv_aswatch_label"))
            lab = sf.labelForField(self._srv_row_rig_serial_w)
            if isinstance(lab, QLabel):
                lab.setText(t("main.srv_rig_com_label"))
            lab = sf.labelForField(self._srv_row_rig_flrig_w)
            if isinstance(lab, QLabel):
                lab.setText(t("main.srv_rig_flrig_label"))
            lab = sf.labelForField(self._srv_row_rig_hamlib_w)
            if isinstance(lab, QLabel):
                lab.setText(t("main.srv_rig_hamlib_label"))
            self._lbl_srv_ucxlog_suffix.setText(
                self._udp_bind_status_text(
                    "udp_ucxlog_listen_host", "udp_ucxlog_port", "127.0.0.1", 12040
                )
            )
            self._lbl_srv_pst_udp_suffix.setText(
                self._udp_bind_status_text("udp_pst_listen_host", "udp_pst_port", "127.0.0.1", 12000)
            )
            self._lbl_srv_aswatch_suffix.setText(
                self._udp_bind_status_text(
                    "aswatch_udp_listen_host", "aswatch_udp_port", "127.0.0.1", 9872
                )
            )
        except Exception:
            pass
        # AZ/EL-Achsenfelder
        try:
            retranslate_axis_panel(self.az_fields)
            retranslate_axis_panel(self.el_fields)
        except Exception:
            pass
        try:
            if hasattr(self, "_warnings_errors_win") and self._warnings_errors_win is not None:
                self._warnings_errors_win.retranslate_ui()
        except Exception:
            pass
        try:
            if hasattr(self, "_compass_win") and hasattr(self._compass_win, "sync_heatmap_controls_from_cfg"):
                self._compass_win.sync_heatmap_controls_from_cfg()
        except Exception:
            pass
        try:
            if hasattr(self, "_compass_win") and hasattr(self._compass_win, "retranslate_ui"):
                self._compass_win.retranslate_ui()
        except Exception:
            pass
        try:
            sw = getattr(self, "_settings_win", None)
            if sw is not None and hasattr(sw, "_shortcuts_tab"):
                sw._shortcuts_tab.retranslate_hotkey_combo_texts()
                sw._shortcuts_tab.refresh_antenna_shortcut_row_labels()
            if sw is not None and hasattr(sw, "_weather_tab"):
                sw._weather_tab.retranslate()
        except Exception:
            pass

    def _rebuild_all_windows(self):
        """Alle Fenster schließen und neu erstellen (nach Sprachänderung)."""
        try:
            for attr in (
                "_log_win",
                "_compass_win",
                "_map_win",
                "_rotor_overview_win",
                "_statistics_win",
                "_weather_win",
                "_warnings_errors_win",
                "_commands_win",
            ):
                w = getattr(self, attr, None)
                if w is not None:
                    try:
                        w.close()
                    except Exception:
                        pass
            from ..compass.compass_window import CompassWindow
            from .statistics_window import StatisticsWindow
            from .weather_window import WeatherWindow
            from .rotor_configuration import CommandButtonsWindow
            from .log_window import LogWindow
            from .warnings_errors_window import WarningsErrorsWindow

            self._log_win = LogWindow(
                self.logbuf, parent=None, cfg=self.cfg, save_cfg_cb=self.save_cfg_cb
            )
            self._compass_win = CompassWindow(
                self.cfg,
                self.ctrl,
                self.save_cfg_cb,
                parent=None,
                antenna_bridge=self._antenna_bridge,
                open_map_cb=self._open_map,
                rig_bridge_manager=self._rig_bridge_manager,
                switch_profile_cb=self._switch_rotor_profile,
            )
            self._attach_compass_aswatch_provider()
            self._map_win = MapWindow(
                self.cfg,
                self.ctrl,
                self.save_cfg_cb,
                parent=None,
                antenna_bridge=self._antenna_bridge,
                on_asnearest_select_cb=self._on_map_asnearest_select,
                on_map_page_ready_cb=self._on_map_page_ready,
                rig_bridge_manager=self._rig_bridge_manager,
                switch_profile_cb=self._switch_rotor_profile,
            )
            self._rotor_overview_win = None
            try:
                self._antenna_bridge.selection_changed.disconnect()
            except TypeError:
                pass
            self._antenna_bridge.selection_changed.connect(self._on_antenna_broadcast_aselect)
            self._antenna_bridge.selection_changed.connect(self._compass_win.sync_az_rotor_target_from_controller)
            self._antenna_bridge.selection_changed.connect(self._compass_win.sync_antenna_from_external)
            self._antenna_bridge.selection_changed.connect(self._map_win.sync_antenna_from_external)
            # setaselect_from_bus bleibt an derselben Bridge verbunden (nur Callback am Controller setzen)
            self.ctrl.on_setaselect_from_bus = (
                lambda n: self._antenna_bridge.setaselect_from_bus.emit(int(n))
            )
            self.ctrl.on_aselect_query_result = (
                lambda n: self._antenna_bridge.aselect_from_query.emit(int(n))
            )
            if self._udp_pst is not None:
                self._udp_pst.on_antenna_selected = (
                    lambda idx: self._antenna_bridge.selection_changed.emit(int(idx))
                )
            self._statistics_win = StatisticsWindow(self.cfg, self.ctrl, parent=None)
            self._weather_win = WeatherWindow(self.cfg, self.ctrl, parent=None)
            self._warnings_errors_win = WarningsErrorsWindow(self.ctrl, parent=None)
            self._commands_win = CommandButtonsWindow(
                self.cfg,
                self.ctrl,
                self.save_cfg_cb,
                parent=None,
                after_slave_ids_changed_cb=self._on_rotor_slave_ids_changed_from_commands,
            )
            self._wire_map_webserver()
        except Exception:
            pass
        self._after_settings_applied()
        # Einstellungsfenster verzögert neu erstellen (wir befinden uns noch in seinem Aufrufstack)
        QTimer.singleShot(900, self._rebuild_settings_win)

    def _flush_settings_rebuild_after_wizard(self) -> None:
        """Verzögerten Settings-Rebuild nach Inbetriebnahme ausführen."""
        if not getattr(self, "_settings_rebuild_pending", False):
            return
        self._settings_rebuild_pending = False
        try:
            self._rebuild_settings_win()
        except Exception as e:
            self._log_exception("_flush_settings_rebuild_after_wizard", e)

    def _rebuild_settings_win(self):
        """Einstellungsfenster mit neuer Sprache neu erstellen."""
        try:
            wiz = getattr(self, "_commissioning_wiz", None)
            if wiz is not None and bool(wiz.isVisible()):
                # Nicht zerstören, solange der Wizard (oft aus Einstellungen gestartet) offen ist.
                self._settings_rebuild_pending = True
                return
        except Exception:
            pass
        try:
            old = getattr(self, "_settings_win", None)
            if old is not None:
                try:
                    old.close()
                except Exception:
                    pass
            self._settings_win = SettingsWindow(
                self.cfg,
                self.ctrl,
                self.pst,
                self.hw,
                self.save_cfg_cb,
                self.logbuf,
                after_apply_cb=self._after_settings_applied,
                rig_bridge_manager=self._rig_bridge_manager,
                rebuild_ui_cb=self._rebuild_all_windows,
                map_window=self._map_win,
                pst_serial=self.pst_serial,
                udp_pst=self._udp_pst,
                pst_target_push=self._pst_target_push,
                rotctld_server=self._rotctld_server,
                gs232_server=self._gs232_server,
                easycomm_server=self._easycomm_server,
                dcu1_server=self._dcu1_server,
                n1mm_rotor=self._n1mm_rotor,
                udp_ucxlog=self._udp_ucxlog,
                map_webserver=self._map_webserver,
                switch_profile_cb=self._switch_rotor_profile,
                profiles_changed_cb=self._refresh_profile_menu,
                open_commissioning_cb=self._open_commissioning,
                controller_remote_proxy=self._controller_remote_proxy,
                ctrl_hw=self.ctrl_hw,
                parent=None,
            )
        except Exception:
            pass

    def _web_profiles_payload(self) -> dict:
        """Profil-Liste für Browser-Karte/Kompass (GET /api/profiles)."""
        try:
            from ..profile_store import get_active_profile_id, list_profiles

            active = str(get_active_profile_id() or "")
            applied = str(getattr(self, "_web_profile_applied_id", "") or "")
            if not applied:
                applied = active
            profiles = []
            for p in list_profiles() or []:
                if not isinstance(p, dict):
                    continue
                pid = str(p.get("id") or "").strip()
                if not pid:
                    continue
                name = str(p.get("name") or pid).strip() or pid
                profiles.append(
                    {"id": pid, "name": name, "active": pid == active}
                )
            return {
                "ok": True,
                "active_id": active,
                "applied_id": applied,
                "profiles": profiles,
            }
        except Exception as exc:
            return {
                "ok": False,
                "error": str(exc),
                "active_id": "",
                "applied_id": "",
                "profiles": [],
            }

    def apply_web_profile_switch(self, profile_id: str) -> dict:
        """Profilwechsel aus dem Webserver in den UI-Thread legen."""
        pid = str(profile_id or "").strip()
        if not pid:
            return {"ok": False, "error": "profile_id_required"}
        try:
            from ..profile_store import get_active_profile_id, get_profile_meta

            if get_profile_meta(pid) is None:
                return {"ok": False, "error": "unknown_profile"}
            if pid == get_active_profile_id():
                return {"ok": True, "active_id": pid, "unchanged": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        if self._profile_switch_blocked_by_motion(pid):
            return {
                "ok": False,
                "error": "rotor_moving",
                "title": t("app.title"),
                "message": t("main.profile_switch_blocked_moving"),
            }
        try:
            self.web_profile_switch_requested.emit(pid)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "active_id": pid}

    def _on_web_profile_switch_requested(self, profile_id: str) -> None:
        # applied_id bleibt auf dem alten Profil, bis Switch + HTML-Cache fertig sind.
        try:
            from ..profile_store import get_active_profile_id

            self._web_profile_applied_id = str(get_active_profile_id() or "")
        except Exception:
            pass
        try:
            self._switch_rotor_profile(str(profile_id or ""))
        except Exception as e:
            self._log_exception("_on_web_profile_switch_requested", e)

    def _build_web_shell_html(self) -> str:
        """Gemeinsame Web-Seite (Karte + Kompass, Controller bleibt beim Umschalten verbunden)."""
        from .web_shell_html import build_web_shell_html

        dark = bool((self.cfg.get("ui") or {}).get("force_dark_mode", True))
        return build_web_shell_html(dark=dark)

    def _wire_map_webserver(self) -> None:
        """MapWindow-Provider an den HTTP-Karten-Webserver hängen."""
        srv = getattr(self, "_map_webserver", None)
        mw = getattr(self, "_map_win", None)
        if srv is None or mw is None:
            return
        self._map_web_html_cache = ""
        self._map_web_compass_html_cache = ""
        self._map_web_overview_html_cache = ""
        self._map_web_live_cache: dict = {}
        self._map_web_compass_cache: dict = {}
        self._map_web_overview_cache: dict = {}
        self._map_web_node_cache: dict = {}
        self._map_web_aswatch_cache: tuple = ([], 0)
        self._map_web_aircraft_cache: list = []
        self._map_web_asnearest_cache: list = []
        relay = getattr(self, "_browser_bus_relay", None)
        if relay is None:
            try:
                from ..browser_bus_relay import BrowserBusRelay

                relay = BrowserBusRelay(
                    self.hw,
                    self.ctrl,
                    getattr(srv, "log", None),
                    cfg_getter=lambda: self.cfg,
                    desktop_proxy_getter=lambda: getattr(self, "_controller_remote_proxy", None),
                )
                self._browser_bus_relay = relay
                relay.on_attached = self._on_browser_relay_attached
            except Exception as e:
                self._log_exception("_wire_map_webserver browser relay", e)
                relay = None
        try:
            ov = getattr(self, "_overview_service", None)
            srv.configure(
                bus_handler=(relay.handle if relay is not None else None),
                shell_html_provider=self._build_web_shell_html,
                html_provider=lambda: getattr(self, "_map_web_html_cache", "") or "",
                compass_html_provider=lambda: getattr(self, "_map_web_compass_html_cache", "") or "",
                overview_html_provider=lambda: getattr(self, "_map_web_overview_html_cache", "") or "",
                live_provider=lambda: dict(getattr(self, "_map_web_live_cache", {}) or {}),
                compass_provider=lambda: dict(getattr(self, "_map_web_compass_cache", {}) or {}),
                overview_provider=lambda: dict(getattr(self, "_map_web_overview_cache", {}) or {}),
                node_provider=lambda: dict(getattr(self, "_map_web_node_cache", {}) or {}),
                overview_action_handler=(
                    (lambda action, payload: ov.handle_action(action, payload))
                    if ov is not None
                    else None
                ),
                setaz_handler=mw.apply_web_setaz,
                ui_action_handler=mw.apply_web_ui_action,
                profiles_provider=self._web_profiles_payload,
                profile_switch_handler=self.apply_web_profile_switch,
                aswatch_provider=lambda: tuple(
                    getattr(self, "_map_web_aswatch_cache", ([], 0))
                ),
                aircraft_provider=lambda: list(
                    getattr(self, "_map_web_aircraft_cache", []) or []
                ),
                asnearest_provider=lambda: list(
                    getattr(self, "_map_web_asnearest_cache", []) or []
                ),
            )
        except Exception as e:
            self._log_exception("_wire_map_webserver", e)
        if not hasattr(self, "_map_web_cache_timer") or self._map_web_cache_timer is None:
            self._map_web_cache_timer = QTimer(self)
            self._map_web_cache_timer.timeout.connect(self._tick_map_webserver_cache)
        self._map_web_cache_timer.setInterval(MAP_WEB_LIVE_INTERVAL_MS)
        # Timer läuft dauerhaft; Tick no-opt wenn Server aus (Settings kann live starten)
        if not self._map_web_cache_timer.isActive():
            self._map_web_cache_timer.start()

    def _overview_local_node(self) -> dict:
        cached = getattr(self, "_map_web_node_cache", None)
        if isinstance(cached, dict) and cached:
            return dict(cached)
        return self._build_overview_node_snapshot()

    def _build_overview_node_snapshot(self) -> dict:
        try:
            from ..rotor_overview_node import build_overview_node_snapshot

            return build_overview_node_snapshot(self.ctrl, self.cfg)
        except Exception:
            return {}

    def _tick_map_webserver_cache(self) -> None:
        """Live-/HTML-Caches für den Webserver im UI-Thread aktualisieren."""
        srv = getattr(self, "_map_webserver", None)
        mw = getattr(self, "_map_win", None)
        ov = getattr(self, "_overview_service", None)
        try:
            self._map_web_node_cache = self._build_overview_node_snapshot()
        except Exception:
            pass
        running = bool(srv is not None and getattr(srv, "running", False))
        if not running:
            if ov is not None:
                try:
                    ov.release("web")
                except Exception:
                    pass
            return
        if mw is None:
            return
        try:
            if ov is not None:
                ov.acquire("web")
            # HTML nur selten neu bauen (schwer); Live-State jedes Tick
            # Glättung läuft in get_web_live_payload (immer), damit der Browser-Beam mitgeht.
            self._map_web_live_cache = mw.get_web_live_payload()
            self._map_web_compass_cache = mw.get_web_compass_payload()
            self._map_web_aswatch_cache = mw.get_web_aswatch()
            self._map_web_aircraft_cache = mw.get_web_aircraft()
            self._map_web_asnearest_cache = mw.get_web_asnearest()
            if ov is not None:
                self._map_web_overview_cache = ov.live_payload()
            now = time.time()
            last = float(getattr(self, "_map_web_html_cache_ts", 0.0) or 0.0)
            if (now - last) >= 2.0 or not getattr(self, "_map_web_html_cache", ""):
                self._map_web_html_cache = mw.get_web_map_html()
                self._map_web_compass_html_cache = mw.get_web_compass_html()
                if ov is not None:
                    self._map_web_overview_html_cache = ov.build_web_html()
                self._map_web_html_cache_ts = now
        except Exception:
            pass

    def _start_map_webserver_if_enabled(self) -> None:
        """Beim App-Start starten, wenn aktiviert; bei Port-Konflikt melden."""
        self._apply_map_webserver_from_cfg(show_error=True)

    def _apply_map_webserver_from_cfg(self, *, show_error: bool = False) -> None:
        srv = getattr(self, "_map_webserver", None)
        if srv is None:
            return
        mws = self.cfg.get("map_webserver", {}) or {}
        enabled = bool(mws.get("enabled", False))
        host = str(mws.get("listen_host", "0.0.0.0") or "0.0.0.0")
        try:
            port = int(mws.get("listen_port", 80))
        except Exception:
            port = 80
        ssl_on = bool(mws.get("ssl_enabled", False))
        try:
            if hasattr(srv, "set_password"):
                srv.set_password(str(mws.get("password", "") or ""))
        except Exception:
            pass
        try:
            if hasattr(srv, "set_ssl_enabled"):
                srv.set_ssl_enabled(ssl_on)
        except Exception:
            pass
        timer = getattr(self, "_map_web_cache_timer", None)
        try:
            ov = getattr(self, "_overview_service", None)
            if enabled:
                # Gleicher Host/Port/TLS: kein Restart — sonst bricht die Browserseite
                # beim Profilwechsel kurz mit „nicht erreichbar“ ab.
                same_bind = False
                try:
                    same_bind = bool(getattr(srv, "running", False)) and (
                        str(getattr(srv, "host", "") or "") == host
                        and int(getattr(srv, "port", 0) or 0) == int(port)
                        and bool(getattr(srv, "ssl_enabled", False)) == ssl_on
                    )
                except Exception:
                    same_bind = False
                if same_bind:
                    ok, err = True, ""
                else:
                    ok, err = srv.restart(host, port, ssl_enabled=ssl_on)
                if timer is not None and not timer.isActive():
                    timer.start()
                if ok:
                    if ov is not None:
                        ov.acquire("web")
                else:
                    if ov is not None:
                        ov.release("web")
                    mws["enabled"] = False
                    try:
                        self.save_cfg_cb(self.cfg)
                    except Exception:
                        pass
                    if show_error:
                        QMessageBox.warning(
                            self,
                            t("settings.tab_map_webserver"),
                            t(
                                "settings.map_webserver_port_busy",
                                host=host,
                                port=port,
                                detail=str(err or ""),
                            ),
                        )
            else:
                if getattr(srv, "running", False):
                    srv.stop()
                if ov is not None:
                    ov.release("web")
        except Exception as e:
            self._log_exception("_apply_map_webserver_from_cfg", e)

    def _apply_line_proto_servers_from_cfg(self) -> None:
        """GS-232B / EasyComm / DCU-1 TCP-Server aus Config starten/stoppen."""
        for attr, key, default_port in (
            ("_gs232_server", "gs232_server", 4003),
            ("_easycomm_server", "easycomm_server", 4535),
            ("_dcu1_server", "dcu1_server", 4004),
        ):
            srv = getattr(self, attr, None)
            if srv is None:
                continue
            sec = self.cfg.get(key, {}) or {}
            try:
                if bool(sec.get("enabled", False)):
                    if hasattr(srv, "restart"):
                        srv.restart(
                            str(sec.get("listen_host", "127.0.0.1")),
                            int(sec.get("listen_port", default_port)),
                        )
                    elif not getattr(srv, "running", False):
                        srv.start()
                elif getattr(srv, "running", False):
                    srv.stop()
            except Exception as e:
                self._log_exception(f"_apply_line_proto_servers_from_cfg {key}", e)

    def _apply_n1mm_from_cfg(self) -> None:
        """N1MM Rotor UDP aus Config; UcxLog bei Konflikt stoppen."""
        srv = getattr(self, "_n1mm_rotor", None)
        nr = self.cfg.get("n1mm_rotor", {}) or {}
        n1mm_on = bool(nr.get("enabled", False))
        ui = self.cfg.setdefault("ui", {})
        if n1mm_on and bool(ui.get("udp_ucxlog_enabled", False)):
            ui["udp_ucxlog_enabled"] = False
            udp = getattr(self, "_udp_ucxlog", None)
            if udp is not None:
                try:
                    udp.stop()
                except Exception:
                    pass
        if srv is None:
            return
        try:
            srv.start(
                enabled=n1mm_on,
                listen_host=str(nr.get("listen_host", "127.0.0.1")),
                listen_port=int(nr.get("listen_port", 12040)),
                broadcast_host=str(nr.get("broadcast_host", "127.0.0.1")),
                broadcast_port=int(nr.get("broadcast_port", 13010)),
                rotor_name=str(nr.get("rotor_name", "") or ""),
            )
        except Exception as e:
            self._log_exception("_apply_n1mm_from_cfg", e)

    def _tick_proto_led(self, key: str, srv, led) -> None:
        """LED-Blink bei RX für Line-/UDP-Protokolle."""
        st = self._proto_blink.setdefault(
            key, {"phase": 0, "active": False, "prev_rx": 0.0}
        )
        on = bool(getattr(srv, "running", False)) if srv is not None else False
        if not on:
            st["active"] = False
            st["prev_rx"] = 0.0
            led.set_state(False)
            return
        try:
            last_rx_ts = float(getattr(srv, "last_rx_ts", 0.0) or 0.0)
            prev_rx = float(st.get("prev_rx", 0.0) or 0.0)
            if last_rx_ts > prev_rx + 1e-9:
                st["prev_rx"] = last_rx_ts
                st["phase"] = 0
                st["active"] = True
            # N1MM: auch packet_received_flag
            if getattr(srv, "packet_received_flag", False):
                srv.packet_received_flag = False
                st["phase"] = 0
                st["active"] = True
        except Exception:
            pass
        seq = self._rotctld_blink_sequence
        if st["active"]:
            if st["phase"] < len(seq):
                led.set_state(seq[st["phase"]])
                st["phase"] += 1
            else:
                st["active"] = False
        if not st["active"]:
            led.set_state(True)

    def _com0com_pairs_cached(self):
        """com0com-Paare mit kurzem Cache (Registry-Lesen nicht jeden Tick)."""
        now = time.time()
        ts = float(getattr(self, "_com0com_pairs_ts", 0.0) or 0.0)
        if now - ts < 5.0 and hasattr(self, "_com0com_pairs_cache"):
            return self._com0com_pairs_cache
        try:
            from .. import com0com

            self._com0com_pairs_cache = com0com.list_pairs()
        except Exception:
            self._com0com_pairs_cache = []
        self._com0com_pairs_ts = now
        return self._com0com_pairs_cache

    def _pst_serial_display_port(self, listener_port: str) -> str:
        """Extern sichtbarer COM-Port (Gegenseite des com0com-Paars)."""
        try:
            from .. import com0com

            return com0com.external_port_for_listener(
                listener_port, self._com0com_pairs_cached()
            )
        except Exception:
            return str(listener_port or "").strip()

    def _tick_pst_serial_leds(self) -> None:
        """com0com-/Serial-Listener: Status-LED + Traffic-Blink in der Verbindungsübersicht."""
        specs = self._pst_serial_enabled_specs()
        try:
            self._ensure_pst_serial_rows(len(specs))
            self._srv_form.setRowVisible(self._srv_row_pst_serial_w, bool(specs))
        except Exception:
            pass
        mgr = getattr(self, "pst_serial", None)
        active_ports = {port for port, _tgt in specs}
        for port in list(getattr(self, "_pst_serial_blink", {}).keys()):
            if port not in active_ports:
                self._pst_serial_blink.pop(port, None)
        for i, (port, target) in enumerate(specs):
            if i >= len(self._pst_serial_rows):
                break
            _w, led, lbl = self._pst_serial_rows[i]
            tgt_lbl = self._pst_serial_target_label(target)
            # Anzeige: externer Port (für Fremdsoftware), nicht der interne Listener.
            disp_port = self._pst_serial_display_port(port)
            listener = None
            if mgr is not None:
                try:
                    listener = mgr.get(port)
                except Exception:
                    listener = None
            on = bool(getattr(listener, "running", False)) if listener is not None else False
            # Port wirklich geöffnet? (Reconnect-Phase: running, aber noch kein Handle)
            if on and getattr(listener, "_ser", None) is None:
                on = False
            st = self._pst_serial_blink.setdefault(
                port, {"phase": 0, "active": False, "prev_rx": 0.0}
            )
            if not on:
                st["active"] = False
                st["prev_rx"] = 0.0
                led.set_state(False)
                lbl.setText(
                    t(
                        "main.srv_pst_serial_offline",
                        port=disp_port,
                        target=tgt_lbl,
                    )
                )
                continue
            try:
                last_rx_ts = float(getattr(listener, "last_rx_ts", 0.0) or 0.0)
                prev_rx = float(st.get("prev_rx", 0.0) or 0.0)
                if last_rx_ts > prev_rx + 1e-9:
                    st["prev_rx"] = last_rx_ts
                    st["phase"] = 0
                    st["active"] = True
            except Exception:
                pass
            seq = self._rotctld_blink_sequence
            if st["active"]:
                if st["phase"] < len(seq):
                    led.set_state(seq[st["phase"]])
                    st["phase"] += 1
                else:
                    st["active"] = False
            if not st["active"]:
                led.set_state(True)
            lbl.setText(
                t("main.srv_pst_serial_line", port=disp_port, target=tgt_lbl)
            )

    def _after_settings_applied(self):
        apply_theme_mode(self.cfg)
        # Immer repolish: bei Forced-Dark sonst helle native Win-Menüleiste; bei Systemmodus OS-Farben.
        QTimer.singleShot(0, self._repolish_menu_bar_for_os_theme)
        QTimer.singleShot(0, self._refresh_settings_nav_theme)
        self._update_groupbox_titles()
        self._update_axis_visibility()
        self._update_srv_rows_visibility()
        self._sync_protocols_menu_checks()
        self._update_protocols_menu_tooltips()
        self._apply_fixed_mainwindow_size()
        # PST-Server starten oder stoppen je nach Einstellung
        pst_enabled = bool(self.cfg.get("pst_server", {}).get("enabled", False))
        try:
            if pst_enabled and not self.pst.running:
                self.pst.start()
            elif not pst_enabled and self.pst.running:
                self.pst.stop()
        except Exception as e:
            self._log_exception("_after_settings_applied PST start/stop", e)
        # Hamlib rotctld-Server starten oder stoppen je nach Einstellung
        if self._rotctld_server is not None:
            rc_enabled = bool(self.cfg.get("rotctld_server", {}).get("enabled", False))
            try:
                if rc_enabled and not self._rotctld_server.running:
                    self._rotctld_server.start()
                elif not rc_enabled and self._rotctld_server.running:
                    self._rotctld_server.stop()
            except Exception as e:
                self._log_exception("_after_settings_applied rotctld start/stop", e)
        try:
            self._apply_line_proto_servers_from_cfg()
        except Exception as e:
            self._log_exception("_after_settings_applied line proto servers", e)
        try:
            self._apply_n1mm_from_cfg()
        except Exception as e:
            self._log_exception("_after_settings_applied n1mm", e)
        # Karten-Webserver starten/stoppen je nach Einstellung
        try:
            self._apply_map_webserver_from_cfg(show_error=False)
        except Exception as e:
            self._log_exception("_after_settings_applied map_webserver", e)
        # PST-Serial (com0com) Listener analog aktualisieren
        if self.pst_serial is not None:
            try:
                ps_cfg = self.cfg.get("pst_serial", {}) or {}
                self.pst_serial.update_config(ps_cfg)
                if bool(ps_cfg.get("enabled", False)):
                    self.pst_serial.start_all()
                else:
                    self.pst_serial.stop_all()
            except Exception as e:
                self._log_exception("_after_settings_applied PST-Serial start/stop", e)
        if hasattr(self, "_map_win") and self._map_win is not None:
            try:
                self._map_win.on_settings_applied()
            except Exception as e:
                self._log_exception("_after_settings_applied MapWindow", e)
            if self._internet_online is not None:
                self._map_win.apply_internet_status(self._internet_online)
        if self._udp_ucxlog is not None:
            ui = self.cfg.get("ui", {})
            self._udp_ucxlog.start(
                enabled=bool(ui.get("udp_ucxlog_enabled", False)),
                port=int(ui.get("udp_ucxlog_port", 12040)),
                listen_host=str(ui.get("udp_ucxlog_listen_host", "127.0.0.1")),
            )
        if self._udp_pst is not None:
            ui = self.cfg.get("ui", {})
            self._udp_pst.start(
                enabled=bool(ui.get("udp_pst_enabled", False)),
                port=int(ui.get("udp_pst_port", 12000)),
                listen_host=str(ui.get("udp_pst_listen_host", "127.0.0.1")),
            )
        self._show_bind_errors()
        if self._pst_target_push is not None:
            ui = self.cfg.get("ui", {})
            self._pst_target_push.start(
                enabled=bool(ui.get("pst_target_push_enabled", False)),
                host=str(ui.get("pst_target_push_host", "127.0.0.1")),
                port=int(ui.get("pst_target_push_port", 12000)),
            )
        if self._udp_aswatch is not None:
            ui = self.cfg.get("ui", {})
            self._udp_aswatch.start(
                enabled=bool(ui.get("aswatch_udp_enabled", False)),
                port=int(ui.get("aswatch_udp_port", 9872)),
                listen_host=str(ui.get("aswatch_udp_listen_host", "127.0.0.1")),
            )
        # Hauptfenster-Texte (Server, AZ/EL, Menü, …) nach load_lang / Einstellungen synchronisieren
        self._retranslate_ui()
        if hasattr(self, "_compass_win") and self._compass_win.isVisible():
            self._compass_win._update_groupbox_titles()
            if hasattr(self._compass_win, "_apply_label_colors_from_palette"):
                self._compass_win._apply_label_colors_from_palette()
            if hasattr(self._compass_win, "_apply_compass_control_theme"):
                self._compass_win._apply_compass_control_theme()
        if hasattr(self, "_compass_win") and hasattr(self._compass_win, "sync_heatmap_controls_from_cfg"):
            self._compass_win.sync_heatmap_controls_from_cfg()
        self._refresh_global_hotkeys()

    def _on_internet_check_timer(self) -> None:
        """Internet-Prüfung im Hintergrund, UI-Update auf Hauptthread.
        Nur ein Thread gleichzeitig – verhindert Race Condition durch veraltete Ergebnisse."""
        if self._internet_checking:
            return  # Vorherige Prüfung noch aktiv → überspringen
        self._internet_checking = True

        def do_check() -> None:
            try:
                online = check_internet()
            except Exception as e:
                try:
                    self.logbuf.write("WARN", f"check_internet (Hintergrund): {e}")
                except Exception:
                    pass
                self._internet_check_finished.emit(False)
                return
            self._internet_check_finished.emit(bool(online))

        threading.Thread(target=do_check, daemon=True, name="internet-check").start()

    def _handle_internet_result(self, online: bool) -> None:
        """Ergebnis der Internet-Prüfung auf Hauptthread verarbeiten."""
        self._internet_checking = False  # Flag auf Main-Thread zurücksetzen (thread-safe)
        self._apply_internet_status(online)

    def _apply_internet_status(self, online: bool) -> None:
        """Kartenmodus je nach Internetstatus an MapWindow weiterleiten."""
        self._internet_online = online
        if hasattr(self, "_map_win") and self._map_win is not None:
            self._map_win.apply_internet_status(online)
        cw = getattr(self, "_compass_win", None)
        if cw is not None and hasattr(cw, "apply_internet_status"):
            cw.apply_internet_status(online)

    def _on_aswatch_users(self, items: list) -> None:
        """UDP ASWATCHLIST → Karten-Marker (Hauptthread)."""
        try:
            self._aswatch_markers_last = list(items) if items else []
        except Exception:
            self._aswatch_markers_last = []
        try:
            if hasattr(self, "_map_win") and self._map_win is not None:
                self._map_win.update_aswatch_users(items)
        except Exception:
            pass
        try:
            cw = getattr(self, "_compass_win", None)
            if cw is not None and hasattr(cw, "refresh_om_radar_from_aswatch"):
                cw.refresh_om_radar_from_aswatch()
        except Exception:
            pass

    def _on_aswatch_aircraft(self, items: list) -> None:
        """UDP ASNEAREST → Flugzeug-Marker und Reflexions-Linien (Hauptthread)."""
        try:
            self._aswatch_aircraft_last = list(items) if items else []
        except Exception:
            self._aswatch_aircraft_last = []
        try:
            if hasattr(self, "_map_win") and self._map_win is not None:
                self._map_win.update_aircraft_markers(items)
        except Exception:
            pass

    def _on_asnearest_summary(self, rows: list) -> None:
        """ASNEAREST: Liste Rufzeichen / Entfernung / ETA (Hauptthread)."""
        try:
            self._asnearest_summary_last = list(rows) if rows else []
        except Exception:
            self._asnearest_summary_last = []
        try:
            if hasattr(self, "_map_win") and self._map_win is not None:
                self._map_win.update_asnearest_summary(rows)
        except Exception:
            pass

    def _on_map_asnearest_select(self, dest_key: str | None) -> None:
        """Karten-HTML: Zeile in der ASNEAREST-Tabelle oder Kartenklick (Auswahl löschen)."""
        asw = getattr(self, "_udp_aswatch", None)
        if asw is None:
            return
        try:
            asw.set_asnearest_selected(dest_key)
        except Exception:
            pass

    def _on_map_page_ready(self) -> None:
        """Leaflet geladen: Flugzeug-Marker mit Listener-Zustand synchronisieren (keine veraltete Liste)."""
        asw = getattr(self, "_udp_aswatch", None)
        if asw is None:
            return
        try:
            asw.refresh_aircraft_emit()
        except Exception:
            pass

    def _attach_compass_aswatch_provider(self) -> None:
        """Kompass: OM-Radar aus letzter AirScout/KST-Markerliste."""
        if not hasattr(self, "_compass_win") or self._compass_win is None:
            return
        self._compass_win.set_aswatch_marker_provider(lambda: self._aswatch_markers_last)

    def _on_antenna_broadcast_aselect(self, idx: int) -> None:
        """Kompass/Karte: Antennenwechsel → SETASELECT an AZ-Rotor (Antenne 1–3)."""
        try:
            self.ctrl.broadcast_set_aselect(int(idx) + 1)
        except Exception:
            pass
        # Dipol-Flag mit auf den Bus/Display — sonst kennt der Controller nur Versatz.
        try:
            from ..rotor_backup import push_antenna_dipoles_async

            push_antenna_dipoles_async(self.ctrl, self.cfg)
        except Exception as e:
            self._log_exception("_on_antenna_broadcast_aselect dipoles", e)

    def _apply_aselect_from_query_ui(self, antenna_id_1_to_3: int) -> None:
        """GETASELECT vom AZ-Rotor beim Connect: nur Anzeige/Config, Rotor nicht bewegen."""
        self._apply_setaselect_from_bus_ui(antenna_id_1_to_3, realign=False)

    def _apply_setaselect_from_bus_ui(
        self, antenna_id_1_to_3: int, *, realign: bool = True
    ) -> None:
        """Antenne 1–3 aus Bus übernehmen; cfg + Kompass/Karte, kein selection_changed (kein Echo).

        ``realign=True`` (Live-SETASELECT): optional Nachdrehen laut controller_hw.
        ``realign=False`` (GETASELECT-Sync): nur UI/Config — Hardware ist bereits korrekt.
        """
        if not bool(getattr(self.ctrl, "enable_az", True)):
            return
        try:
            idx = max(0, min(2, int(antenna_id_1_to_3) - 1))
            ui = self.cfg.setdefault("ui", {})
            old = int(ui.get("compass_antenna", 0))
            if old == idx:
                return
            if realign and hasattr(self.ctrl, "align_az_bearing_after_antenna_switch"):
                try:
                    self.ctrl.align_az_bearing_after_antenna_switch(old, idx, self.cfg)
                except Exception:
                    pass
            ui["compass_antenna"] = idx
            try:
                from ..rotor_backup import push_antenna_dipoles_async

                push_antenna_dipoles_async(self.ctrl, self.cfg)
            except Exception as e:
                self._log_exception("_apply_setaselect_from_bus_ui dipoles", e)
            try:
                if self.save_cfg_cb:
                    self.save_cfg_cb(self.cfg)
            except Exception:
                pass
            cw = getattr(self, "_compass_win", None)
            if cw is not None:
                # Immer UI-Soll an Controller-Soll anbinden (Snap oder Nachdrehen).
                if hasattr(cw, "sync_az_rotor_target_from_controller"):
                    try:
                        cw.sync_az_rotor_target_from_controller()
                    except Exception:
                        pass
                cw.sync_antenna_from_external(idx)
            mw = getattr(self, "_map_win", None)
            if mw is not None:
                mw.sync_antenna_from_external(idx)
            cb = getattr(self, "_cb_main_antenna", None)
            if cb is not None:
                cb.blockSignals(True)
                cb.setCurrentIndex(idx)
                cb.blockSignals(False)
        except Exception:
            pass

    def _get_antenna_dropdown_labels(self) -> list[str]:
        """Wie Kompass: Namen mit AZ-Versatz in Klammern."""
        from ..app_config import normalized_antenna_names

        names = normalized_antenna_names(self.cfg)
        offsets: list[float] = []
        for slot in (1, 2, 3):
            v = getattr(self.ctrl.az, f"antoff{slot}", None)
            if v is not None:
                offsets.append(float(v))
            else:
                offs = self.cfg.get("ui", {}).get("antenna_offsets_az", [0.0, 0.0, 0.0])
                try:
                    offsets.append(float(offs[slot - 1]))
                except (IndexError, TypeError, ValueError):
                    offsets.append(0.0)
        return [f"{names[i]} ({offsets[i]:.1f}°)" for i in range(3)]

    def _sync_main_antenna_combo_from_bridge(self, idx: int) -> None:
        """Kompass/Karte/anderes Fenster hat Antenne gewechselt → Hauptfenster-Dropdown."""
        cb = getattr(self, "_cb_main_antenna", None)
        if cb is None:
            return
        idx = max(0, min(2, int(idx)))
        if cb.currentIndex() == idx:
            return
        cb.blockSignals(True)
        cb.setCurrentIndex(idx)
        cb.blockSignals(False)

    def _on_main_antenna_changed(self) -> None:
        """Antennenwahl wie im Kompass: Config, Bus an AZ-Rotor, Bridge."""
        if not bool(getattr(self.ctrl, "enable_az", True)):
            return
        cb = getattr(self, "_cb_main_antenna", None)
        if cb is None:
            return
        old = max(0, min(2, int(self.cfg.get("ui", {}).get("compass_antenna", 0))))
        idx = max(0, min(2, cb.currentIndex()))
        ui = self.cfg.setdefault("ui", {})
        if old != idx and hasattr(self.ctrl, "align_az_bearing_after_antenna_switch"):
            try:
                self.ctrl.align_az_bearing_after_antenna_switch(old, idx, self.cfg)
            except Exception:
                pass
        ui["compass_antenna"] = idx
        if old != idx:
            try:
                if hasattr(self._compass_win, "sync_az_rotor_target_from_controller"):
                    self._compass_win.sync_az_rotor_target_from_controller()
            except Exception:
                pass
        try:
            if self.save_cfg_cb:
                self.save_cfg_cb(self.cfg)
        except Exception:
            pass
        try:
            self._antenna_bridge.selection_changed.emit(idx)
        except Exception:
            pass

    def _refresh_main_antenna_dropdown_labels_if_needed(self) -> None:
        """Versatz-/Namen aus HW oder Config — gleiche Zeilen wie Kompass."""
        cb = getattr(self, "_cb_main_antenna", None)
        if cb is None or not cb.isVisible():
            return
        labels = tuple(self._get_antenna_dropdown_labels())
        if getattr(self, "_last_main_antenna_labels", None) == labels:
            return
        self._last_main_antenna_labels = labels
        idx = max(0, min(2, int(self.cfg.get("ui", {}).get("compass_antenna", 0))))
        cb.blockSignals(True)
        cb.clear()
        cb.addItems(list(labels))
        cb.setCurrentIndex(idx)
        cb.blockSignals(False)

    @staticmethod
    def _bring_tool_window_to_front(w: QWidget) -> None:
        """Hilfsfenster aus Taskleisten-Minimierung holen und in den Vordergrund legen."""
        if w.isMinimized():
            w.showNormal()
        w.show()
        w.raise_()
        w.activateWindow()

    def _open_compass(self):
        try:
            if hasattr(self._compass_win, "_update_groupbox_titles"):
                self._compass_win._update_groupbox_titles()
            if hasattr(self._compass_win, "refresh_visibility"):
                self._compass_win.refresh_visibility()
            if self._internet_online is not None and hasattr(self._compass_win, "apply_internet_status"):
                self._compass_win.apply_internet_status(self._internet_online)
            elif hasattr(self._compass_win, "_update_place_search_visibility"):
                self._compass_win._update_place_search_visibility()
            self._bring_tool_window_to_front(self._compass_win)
        except Exception:
            pass

    def _open_weather(self):
        try:
            self._weather_win.show()
            self._weather_win.raise_()
            self._weather_win.activateWindow()
        except Exception:
            pass

    def _open_warnings_errors(self):
        try:
            self._warnings_errors_win.show()
            self._warnings_errors_win.raise_()
            self._warnings_errors_win.activateWindow()
        except Exception:
            pass

    def _open_map(self):
        try:
            self._bring_tool_window_to_front(self._map_win)
        except Exception:
            pass

    def _open_rotor_overview(self):
        try:
            win = getattr(self, "_rotor_overview_win", None)
            try:
                from PySide6 import shiboken6

                if win is not None and not shiboken6.isValid(win):
                    win = None
                    self._rotor_overview_win = None
            except Exception:
                pass
            if win is None:
                win = RotorOverviewWindow(
                    parent=None,
                    service=getattr(self, "_overview_service", None),
                )
                self._rotor_overview_win = win
                try:
                    win.destroyed.connect(lambda *_: setattr(self, "_rotor_overview_win", None))
                except Exception:
                    pass
            else:
                try:
                    win.retranslate()
                except Exception:
                    pass
            self._bring_tool_window_to_front(win)
        except Exception as exc:
            import traceback

            traceback.print_exc()
            try:
                self.logbuf.write("WARN", f"Rotorübersicht öffnen fehlgeschlagen: {exc}")
            except Exception:
                pass
            try:
                QMessageBox.warning(
                    self,
                    t("main.menu_rotor_overview"),
                    t("overview.open_fail", err=str(exc)),
                )
            except Exception:
                print(f"[overview] open failed: {exc}", flush=True)

    def _map_webserver_browser_base_url(self) -> tuple[str | None, str]:
        """``(url_base, error_key)`` für Browser-Links auf den Karten-Webserver."""
        mws = self.cfg.get("map_webserver", {}) or {}
        if not bool(mws.get("enabled", False)):
            return None, "main.rotor_overview_web_disabled"
        srv = getattr(self, "_map_webserver", None)
        if srv is None or not bool(getattr(srv, "running", False)):
            return None, "main.rotor_overview_web_not_running"
        host = str(getattr(srv, "host", None) or mws.get("listen_host") or "127.0.0.1").strip()
        if host in ("0.0.0.0", "::", ""):
            host = "127.0.0.1"
        try:
            port = int(getattr(srv, "port", None) or mws.get("listen_port") or 80)
        except Exception:
            port = 80
        scheme = "https" if bool(mws.get("ssl_enabled", False)) else "http"
        return f"{scheme}://{host}:{port}", ""

    def _open_rotor_overview_web(self) -> None:
        """Rotorübersicht im Standardbrowser unter ``/rotoren`` öffnen."""
        base, err_key = self._map_webserver_browser_base_url()
        if not base:
            QMessageBox.information(
                self,
                t("main.menu_rotor_overview_web"),
                t(err_key or "main.rotor_overview_web_disabled"),
            )
            return
        url = f"{base}/rotoren"
        try:
            ok = QDesktopServices.openUrl(QUrl(url))
        except Exception as exc:
            ok = False
            try:
                self.logbuf.write("WARN", f"Rotorübersicht Web öffnen: {exc}")
            except Exception:
                pass
        if not ok:
            QMessageBox.warning(
                self,
                t("main.menu_rotor_overview_web"),
                t("main.rotor_overview_web_open_fail", url=url),
            )

    def _on_park_clicked(self) -> None:
        """Parken: alle aktiven Achsen zur jeweiligen Parkposition (GETHOMEPOS → SETPOSDG)."""
        try:
            self.ctrl.park_all()
        except Exception:
            pass

    def _park_on_exit_enabled(self) -> bool:
        return bool((self.cfg.get("ui") or {}).get("ask_park_on_exit", False))

    def _axis_at_park(self, axis, *, tol_deg: float = 0.5) -> bool:
        home = getattr(axis, "home_pos_d10", None)
        if home is None:
            return False
        try:
            pos = float(getattr(axis, "pos_d10", 0) or 0) / 10.0
            tgt = float(home) / 10.0
        except (TypeError, ValueError):
            return False
        if bool(getattr(axis, "position_wrap_360", False)):
            try:
                from ..angle_utils import shortest_delta_deg

                return abs(float(shortest_delta_deg(pos, tgt))) <= float(tol_deg)
            except Exception:
                pass
        return abs(pos - tgt) <= float(tol_deg)

    def _all_enabled_axes_at_park(self) -> bool:
        ok = True
        any_axis = False
        if bool(getattr(self.ctrl, "enable_az", False)):
            any_axis = True
            ok = ok and self._axis_at_park(self.ctrl.az)
        if bool(getattr(self.ctrl, "enable_el", False)):
            any_axis = True
            ok = ok and self._axis_at_park(self.ctrl.el)
        return bool(any_axis and ok)

    def _confirm_park_on_exit(self) -> bool:
        """True = Beenden fortsetzen, False = Abbrechen.

        Ja → schließen. Jetzt Parken → parken, warten, dann schließen.
        """
        try:
            hw_on = bool(self.hw.is_connected())
        except Exception:
            hw_on = False
        if not hw_on:
            return True
        if not (
            bool(getattr(self.ctrl, "enable_az", False))
            or bool(getattr(self.ctrl, "enable_el", False))
        ):
            return True

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(t("main.park_on_exit_title"))
        box.setText(t("main.park_on_exit_text"))
        btn_yes = box.addButton(
            t("main.park_on_exit_yes"), QMessageBox.ButtonRole.AcceptRole
        )
        btn_park = box.addButton(
            t("main.park_on_exit_park_now"), QMessageBox.ButtonRole.ActionRole
        )
        btn_cancel = box.addButton(
            t("main.park_on_exit_cancel"), QMessageBox.ButtonRole.RejectRole
        )
        box.setDefaultButton(btn_yes)
        box.exec()
        clicked = box.clickedButton()
        if clicked is btn_cancel or clicked is None:
            return False
        if clicked is btn_yes:
            return True
        if clicked is not btn_park:
            return False

        # Jetzt Parken
        try:
            self.ctrl.park_all()
        except Exception:
            pass
        return self._wait_until_parked_or_confirm()

    def _wait_until_parked_or_confirm(self, *, timeout_s: float = 90.0) -> bool:
        """Wartet auf Parkposition; bei Timeout nachfragen. True = weiter beenden."""
        dlg = QProgressDialog(t("main.park_on_exit_waiting"), None, 0, 0, self)
        dlg.setWindowTitle(t("main.park_on_exit_title"))
        dlg.setWindowModality(Qt.WindowModality.ApplicationModal)
        dlg.setCancelButton(None)
        dlg.setMinimumDuration(0)
        dlg.show()
        QApplication.processEvents()

        loop = QEventLoop(self)
        deadline = time.time() + max(5.0, float(timeout_s))
        result = {"ok": False}

        def _tick() -> None:
            if self._all_enabled_axes_at_park():
                result["ok"] = True
                loop.quit()
                return
            if time.time() >= deadline:
                result["ok"] = False
                loop.quit()
                return
            QTimer.singleShot(200, _tick)

        QTimer.singleShot(200, _tick)
        loop.exec()
        try:
            dlg.close()
        except Exception:
            pass

        if result["ok"]:
            return True
        reply = QMessageBox.question(
            self,
            t("main.park_on_exit_title"),
            t("main.park_on_exit_timeout"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes

    def _open_commands(self):
        if not bool(getattr(self._act_commands, "isEnabled", lambda: True)()):
            return
        try:
            if hasattr(self._commands_win, "_refresh_dst_dropdown"):
                self._commands_win._refresh_dst_dropdown()
            # Falls Fenster schon sichtbar war: showEvent läuft nicht erneut → Params hier laden.
            if hasattr(self._commands_win, "_read_all_params"):
                QTimer.singleShot(0, self._commands_win._read_all_params)
            self._commands_win.show()
            self._commands_win.raise_()
            self._commands_win.activateWindow()
        except Exception:
            pass

    def _open_commissioning(self) -> None:
        """Aktionen → Inbetriebnahme."""
        if not bool(getattr(self._act_commissioning, "isEnabled", lambda: True)()):
            return
        from .rotor_setup_wizard import CommissioningWizard

        def _open_tab(which: str) -> None:
            sw = getattr(self, "_settings_win", None)
            if sw is not None and hasattr(sw, "open_settings_tab"):
                sw.open_settings_tab(which)

        def _apply_services() -> None:
            for key in ("pst_tcp", "pst_udp", "rotctld", "gs232", "n1mm", "map_web"):
                try:
                    self._apply_protocol_toggle(key)
                except Exception:
                    pass
            try:
                self._apply_line_proto_servers_from_cfg()
            except Exception:
                pass

        def _switch_for_wizard(pid: str) -> None:
            # Schweren Settings-/Server-Teil verzögern, damit „Weiter“ sofort geht.
            self._switch_rotor_profile(pid, defer_heavy=True)

        wiz = getattr(self, "_commissioning_wiz", None)
        if wiz is None:
            wiz = CommissioningWizard(
                self,
                ctrl=self.ctrl,
                cfg=self.cfg,
                save_cfg_cb=self.save_cfg_cb,
                switch_profile_cb=_switch_for_wizard,
                open_settings_tab_cb=_open_tab,
                apply_services_cb=_apply_services,
                get_cfg=lambda: self.cfg,
                controller_remote_proxy=getattr(self, "_controller_remote_proxy", None),
            )
            wiz.reload_profile_cb = self._reload_active_profile
            wiz.finished.connect(lambda *_: self._flush_settings_rebuild_after_wizard())
            self._commissioning_wiz = wiz
        else:
            wiz.ctrl = self.ctrl
            wiz.cfg = self.cfg
            wiz.switch_profile_cb = _switch_for_wizard
            wiz.reload_profile_cb = self._reload_active_profile
            wiz.controller_remote_proxy = getattr(self, "_controller_remote_proxy", None)
        wiz.restart()
        wiz.show()
        wiz.raise_()
        wiz.activateWindow()

    def _open_statistics(self):
        if not bool(getattr(self._act_statistics, "isEnabled", lambda: True)()):
            return
        try:
            self._statistics_win.show()
            self._statistics_win.raise_()
            self._statistics_win.activateWindow()
        except Exception:
            pass

    def _update_actions_locked_by_moving(self) -> None:
        """Sperrt bestimmte Menüaktionen, solange AZ oder EL fährt."""
        try:
            moving = bool(getattr(self.ctrl.az, "moving", False)) or bool(
                getattr(self.ctrl.el, "moving", False)
            )
        except Exception:
            moving = False
        if self._actions_locked_while_moving == moving:
            return
        self._actions_locked_while_moving = moving
        enabled = not moving
        for act_name in (
            "_act_settings",
            "_act_commands",
            "_act_commissioning",
            "_act_statistics",
        ):
            try:
                act = getattr(self, act_name, None)
                if act is not None:
                    act.setEnabled(enabled)
            except Exception:
                pass

    def _update_drive_sync_ui(self) -> None:
        """Parken und Hinweis, solange nach Profilwechsel noch Daten gelesen werden."""
        hold = False
        try:
            hold = bool(self.ctrl.drive_sync_hold_active())
        except Exception:
            hold = False
        try:
            self.btn_park.setEnabled(not hold)
            if hold:
                self.btn_park.setToolTip(tt("main.profile_sync_park_blocked"))
            else:
                self.btn_park.setToolTip(tt("main.btn_park_tooltip"))
        except Exception:
            pass

    def _on_rotor_slave_ids_changed_from_commands(self) -> None:
        """Nach SETID / SETROTORID (Broadcast): Haupt- und Kompass-Titel an Config anpassen."""
        self._update_groupbox_titles()
        cw = getattr(self, "_compass_win", None)
        if cw is not None and hasattr(cw, "_update_groupbox_titles"):
            try:
                cw._update_groupbox_titles()
            except Exception:
                pass
        sw = getattr(self, "_settings_win", None)
        if sw is not None and hasattr(sw, "sync_rotor_bus_ids_from_cfg"):
            try:
                sw.sync_rotor_bus_ids_from_cfg()
            except Exception:
                pass

    def _update_groupbox_titles(self):
        slave_az = self.cfg.get("rotor_bus", {}).get("slave_az", "?")
        slave_el = self.cfg.get("rotor_bus", {}).get("slave_el", "?")
        self.gb_az.setTitle(f"AZ ID:{slave_az}")
        self.gb_el.setTitle(f"EL ID:{slave_el}")
        stw = getattr(self, "_statistics_win", None)
        if stw is not None and hasattr(stw, "refresh_rotor_ids"):
            try:
                stw.refresh_rotor_ids()
            except Exception:
                pass

    def _update_axis_visibility(self):
        # Quelle: Controller-Flags (Settings/Live); Fallback Config.
        # Ohne aktiven AZ-Haken darf die AZ-Box nicht als „offline“ stehen bleiben.
        rb = self.cfg.get("rotor_bus") or {}
        az_on = bool(getattr(self.ctrl, "enable_az", rb.get("enable_az", True)))
        el_on = bool(getattr(self.ctrl, "enable_el", rb.get("enable_el", False)))
        self.gb_az.setVisible(az_on)
        self.gb_el.setVisible(el_on)
        if hasattr(self, "gb_antenna"):
            self.gb_antenna.setVisible(az_on)
            self.gb_antenna.setEnabled(az_on)
        if hasattr(self, "_cb_main_antenna"):
            self._cb_main_antenna.setEnabled(az_on)
        try:
            if hasattr(self, "_compass_win") and hasattr(self._compass_win, "refresh_visibility"):
                self._compass_win.refresh_visibility()
        except Exception:
            pass
        try:
            mw = getattr(self, "_map_win", None)
            if mw is not None and hasattr(mw, "refresh_antenna_visibility"):
                mw.refresh_antenna_visibility()
        except Exception:
            pass

    def _pst_serial_enabled_specs(self) -> list[tuple[str, str]]:
        """Aktivierte com0com-Listener als ``(port, target)``."""
        ps = self.cfg.get("pst_serial") or {}
        if not bool(ps.get("enabled", False)):
            return []
        out: list[tuple[str, str]] = []
        for item in ps.get("listeners") or []:
            if not isinstance(item, dict):
                continue
            if not bool(item.get("enabled", True)):
                continue
            port = str(item.get("port", "") or "").strip()
            if not port:
                continue
            target = str(item.get("target", "rotor") or "rotor").strip() or "rotor"
            out.append((port, target))
        return out

    def _pst_serial_target_label(self, target: str) -> str:
        tgt = (target or "rotor").strip() or "rotor"
        low = tgt.lower()
        if low == "rotor":
            return t("pst_serial.target_rotor")
        if low == "gs232":
            return t("pst_serial.target_gs232")
        if low == "easycomm":
            return t("pst_serial.target_easycomm")
        if low == "dcu1":
            return t("pst_serial.target_dcu1")
        if low.startswith("rig:"):
            pid = tgt.split(":", 1)[1].strip()
            name = ""
            rbm = getattr(self, "_rig_bridge_manager", None)
            if rbm is not None and hasattr(rbm, "list_profiles"):
                try:
                    for p in rbm.list_profiles() or []:
                        if isinstance(p, dict) and str(p.get("id", "")) == pid:
                            name = str(p.get("name") or "").strip()
                            break
                except Exception:
                    pass
            if not name:
                try:
                    for p in (self.cfg.get("rig_bridge") or {}).get("profiles") or []:
                        if isinstance(p, dict) and str(p.get("id", "")) == pid:
                            name = str(p.get("name") or "").strip()
                            break
                except Exception:
                    pass
            if name:
                return t("pst_serial.target_rig_label", name=name)
            return t("pst_serial.target_rig_missing", id=pid)
        return tgt

    def _update_srv_rows_visibility(self) -> None:
        """Server-GroupBox-Zeilen je nach aktivierten Diensten ein-/ausblenden."""
        ui = self.cfg.get("ui", {})
        pst_on = bool(self.cfg.get("pst_server", {}).get("enabled", False))
        rotctld_on = bool(self.cfg.get("rotctld_server", {}).get("enabled", False))
        gs232_on = bool(self.cfg.get("gs232_server", {}).get("enabled", False))
        easycomm_on = bool(self.cfg.get("easycomm_server", {}).get("enabled", False))
        dcu1_on = bool(self.cfg.get("dcu1_server", {}).get("enabled", False))
        n1mm_on = bool(self.cfg.get("n1mm_rotor", {}).get("enabled", False))
        map_web_on = bool(self.cfg.get("map_webserver", {}).get("enabled", False))
        ucxlog_on = bool(ui.get("udp_ucxlog_enabled", False)) and not n1mm_on
        pst_udp_on = bool(ui.get("udp_pst_enabled", False))
        pst_serial_specs = self._pst_serial_enabled_specs()
        pst_serial_on = bool(pst_serial_specs)
        aswatch_on = bool(ui.get("aswatch_udp_enabled", False))
        rb = self._active_rig_view()
        rig_mod = bool(rb.get("enabled", False))
        rig_flrig = rig_mod and bool((rb.get("flrig") or {}).get("enabled", False))
        rig_ham = rig_mod and bool((rb.get("hamlib") or {}).get("enabled", False))
        try:
            self._ensure_pst_serial_rows(len(pst_serial_specs))
            self._last_pst_serial_vis = tuple(pst_serial_specs)
            self._srv_form.setRowVisible(self._srv_row_pst_w, pst_on)
            self._srv_form.setRowVisible(self._srv_row_rotctld_w, rotctld_on)
            self._srv_form.setRowVisible(self._srv_row_gs232_w, gs232_on)
            self._srv_form.setRowVisible(self._srv_row_easycomm_w, easycomm_on)
            self._srv_form.setRowVisible(self._srv_row_dcu1_w, dcu1_on)
            self._srv_form.setRowVisible(self._srv_row_n1mm_w, n1mm_on)
            self._srv_form.setRowVisible(self._srv_row_map_web_w, map_web_on)
            self._srv_form.setRowVisible(self._srv_row_ucxlog_w, ucxlog_on)
            self._srv_form.setRowVisible(self._srv_row_pst_udp_w, pst_udp_on)
            self._srv_form.setRowVisible(self._srv_row_pst_serial_w, pst_serial_on)
            self._srv_form.setRowVisible(self._srv_row_aswatch_w, aswatch_on)
            self._srv_form.setRowVisible(self._srv_row_rig_serial_w, rig_mod)
            self._srv_form.setRowVisible(self._srv_row_rig_flrig_w, rig_flrig)
            self._srv_form.setRowVisible(self._srv_row_rig_hamlib_w, rig_ham)
            vis_key = (
                pst_on,
                rotctld_on,
                gs232_on,
                easycomm_on,
                dcu1_on,
                n1mm_on,
                map_web_on,
                ucxlog_on,
                pst_udp_on,
                pst_serial_on,
                len(pst_serial_specs),
                aswatch_on,
                rig_mod,
                rig_flrig,
                rig_ham,
            )
            if vis_key != getattr(self, "_last_srv_rows_vis", None):
                self._last_srv_rows_vis = vis_key
                # Nach Layout-Update messen (sonst sizeHint noch mit alter Zeilenhöhe)
                QTimer.singleShot(0, self._apply_fixed_mainwindow_size)
        except Exception:
            pass

    def _update_wind_visibility(self) -> bool:
        """Wind-UI ein-/ausblenden. Gibt wind_on zurück."""
        wind_known = bool(getattr(self.ctrl, "wind_enabled_known", False))
        wind_on = bool(getattr(self.ctrl, "wind_enabled", False)) if wind_known else False
        # Fallback nur wenn GETWINDENABLE noch unbekannt (Rotor implementiert es nicht):
        # Wind anzeigen, wenn bereits Winddaten empfangen wurden.
        if not wind_on and not wind_known and hasattr(self.ctrl, "az"):
            tel = getattr(self.ctrl.az, "telemetry", None)
            if tel is not None:
                has_wind = (
                    getattr(tel, "wind_kmh", None) is not None
                    or getattr(tel, "wind_dir_deg", None) is not None
                )
                if has_wind:
                    wind_on = True
        try:
            w3 = self.az_fields.get("wind_bft_pair_w")
            if w3 is not None:
                w3.setVisible(wind_on)
        except Exception:
            pass
        try:
            if hasattr(self, "_act_win_weather"):
                self._act_win_weather.setVisible(wind_on)
            if (not wind_on) and hasattr(self, "_weather_win") and self._weather_win.isVisible():
                self._weather_win.hide()
        except Exception:
            pass
        return wind_on

    def _maybe_weather_threshold_alerts(self) -> None:
        """Prüft gespeicherte Wetter-Schwellen (Einstellungen) und zeigt seltener Meldefenster."""
        self._weather_alert_tick = int(getattr(self, "_weather_alert_tick", 0)) + 1
        if self._weather_alert_tick % 50 != 0:
            return
        ui = self.cfg.get("ui") or {}
        wa = ui.get("weather_alert_thresholds") or {}
        if not isinstance(wa, dict):
            return
        now = time.time()
        cool = 120.0
        if not hasattr(self, "_weather_alert_last_ts"):
            self._weather_alert_last_ts = {}
        last = self._weather_alert_last_ts

        def _show(key: str, title: str, text: str) -> None:
            if now - float(last.get(key, 0.0)) < cool:
                return
            last[key] = now

            def _deferred() -> None:
                try:
                    QMessageBox.warning(self, title, text)
                except Exception:
                    pass

            QTimer.singleShot(0, _deferred)

        try:
            tel = getattr(self.ctrl.az, "telemetry", None)
        except Exception:
            tel = None
        try:
            tel_el = getattr(self.ctrl.el, "telemetry", None)
        except Exception:
            tel_el = None
        if tel is None and tel_el is None:
            return

        if bool(wa.get("temp_alert_enabled", False)):
            # Außentemperatur: AZ bevorzugt, sonst EL (z. B. Profil nur mit EL-Rotor).
            ta = getattr(tel, "temp_ambient_c", None) if tel is not None else None
            if ta is None and tel_el is not None:
                ta = getattr(tel_el, "temp_ambient_c", None)
            if ta is not None:
                try:
                    tmin = float(wa.get("temp_min_c", -15.0))
                    tmax = float(wa.get("temp_max_c", 40.0))
                    cur = float(ta)
                    if cur < tmin:
                        _show(
                            "temp_low",
                            t("main.weather_alert_title"),
                            t("main.weather_alert_temp_below", cur=f"{cur:.1f}", limit=f"{tmin:.1f}"),
                        )
                    elif cur > tmax:
                        _show(
                            "temp_high",
                            t("main.weather_alert_title"),
                            t("main.weather_alert_temp_above", cur=f"{cur:.1f}", limit=f"{tmax:.1f}"),
                        )
                except Exception:
                    pass

        if bool(wa.get("wind_alert_enabled", False)):
            wk = getattr(tel, "wind_kmh", None)
            if wk is not None:
                try:
                    wmax = float(wa.get("wind_max_kmh", 72.0))
                    cur = float(wk)
                    if cur > wmax:
                        _show(
                            "wind",
                            t("main.weather_alert_title"),
                            t("main.weather_alert_wind_above", cur=f"{cur:.1f}", limit=f"{wmax:.1f}"),
                        )
                except Exception:
                    pass

    def _refresh_active_rig_display(self) -> None:
        """Zeigt den Namen des aktiven Rig-Profils (nur Info, keine Auswahl).

        Profilwechsel erfolgt in den Einstellungen (Rig-Bridge → „Aktiv setzen“).
        Aendert sich die aktive Profil-ID, werden CAT-Listener-Responder neu gebaut.
        """
        lbl = getattr(self, "_lbl_active_rig_name", None)
        if lbl is None:
            return
        rbm = getattr(self, "_rig_bridge_manager", None)
        active_id = ""
        active_name = ""
        if rbm is not None:
            try:
                active_id = str(rbm.active_rig_id() or "")
                pr = rbm.get_profile(active_id) if active_id else None
                if isinstance(pr, dict):
                    active_name = str(pr.get("name", "") or "")
            except Exception:
                active_id = ""
                active_name = ""
        if not active_name and active_id:
            active_name = active_id
        if active_name:
            lbl.setText(t("main.active_rig_name", name=active_name))
            lbl.setVisible(True)
        else:
            lbl.clear()
            lbl.setVisible(False)
        prev = str(getattr(self, "_last_active_rig_id", "") or "")
        if active_id and active_id != prev:
            self._last_active_rig_id = active_id
            if prev:
                try:
                    pst = getattr(self, "pst_serial", None)
                    if pst is not None and hasattr(pst, "refresh_rig_listeners"):
                        pst.refresh_rig_listeners()
                except Exception:
                    pass
        elif not prev and active_id:
            self._last_active_rig_id = active_id

    def _on_rig_freq_poll_timer(self) -> None:
        rbm = getattr(self, "_rig_bridge_manager", None)
        if rbm is None:
            return
        try:
            rb_cfg = self.cfg.get("rig_bridge") or {}
            if not bool(rb_cfg.get("enabled", False)):
                return
            st = rbm.status_model()
            if not st.radio_connected or st.connecting:
                return
            rbm.enqueue_read_frequency()
        except Exception:
            pass

    def _on_rig_freq_editing_finished(self) -> None:
        rbm = getattr(self, "_rig_bridge_manager", None)
        if rbm is None:
            return
        try:
            rb_cfg = self.cfg.get("rig_bridge") or {}
            if not bool(rb_cfg.get("enabled", False)):
                return
            st = rbm.status_model()
            if not st.radio_connected:
                return
            hz = parse_rig_freq_mhz_text(self._ed_rig_freq.text())
            if hz is None:
                return
            cur = int(st.frequency_hz or 0)
            if cur > 0 and abs(hz - cur) < 2:
                return
            rbm.enqueue_set_frequency_hz(hz)
        except Exception:
            pass

    def _apply_fixed_mainwindow_size(self):
        # Feste Fensterbreite (DIP) — schmales Hauptfenster; Höhe wächst mit sichtbaren
        # Verbindungszeilen / Achsen. setFixedSize würde sizeHint sonst auf die alte
        # Höhe festnageln — Constraints kurz lösen, dann am Inhalt neu messen.
        width = px_to_dip(self, 365)
        _qmax = 16777215  # QWIDGETSIZE_MAX
        try:
            self.setMinimumSize(0, 0)
            self.setMaximumSize(_qmax, _qmax)
        except Exception:
            pass
        try:
            cw = self.centralWidget()
            if cw is not None:
                lay = cw.layout()
                if lay is not None:
                    lay.invalidate()
                    lay.activate()
                cw.updateGeometry()
            sf = getattr(self, "_srv_form", None)
            if sf is not None:
                sf.invalidate()
                sf.activate()
            self.updateGeometry()
        except Exception:
            pass
        height = 0
        try:
            cw = self.centralWidget()
            if cw is not None:
                height = max(int(cw.sizeHint().height()), int(cw.minimumSizeHint().height()))
            mb = self.menuBar()
            if mb is not None and mb.isVisible():
                height += int(mb.sizeHint().height())
            # Fallback: volles Fenster-Hint (inkl. Frame), falls Central zu klein gemeldet wird
            win_hint = int(self.sizeHint().height())
            if win_hint > height:
                height = win_hint
        except Exception:
            height = int(self.sizeHint().height())
        height = int(height) + px_to_dip(self, 10)
        if height < px_to_dip(self, 300):
            height = px_to_dip(self, 300)
        if self._fixed_w == width and self._fixed_h == height:
            # Constraints wieder setzen (oben gelöst)
            self.setFixedSize(width, height)
            return
        self._fixed_w = width
        self._fixed_h = height
        self.setFixedSize(width, height)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._polling_started:
            self._polling_started = True
            QTimer.singleShot(50, lambda: self.t.start(100))
        self._refresh_global_hotkeys()
        self._update_axis_visibility()
        self._apply_fixed_mainwindow_size()
        if not self._startup_error_check_scheduled:
            self._startup_error_check_scheduled = True
            QTimer.singleShot(400, self._startup_error_poll_and_show)
            QTimer.singleShot(2200, self._startup_error_poll_and_show)
        if not self._firmware_compat_scheduled:
            self._firmware_compat_scheduled = True
            # Bus etwas Zeit geben, dann App-Update-Hinweis + Rotor-Versionscheck.
            QTimer.singleShot(2800, self._startup_firmware_compat_flow)

    def _startup_error_poll_and_show(self) -> None:
        """Nach kurzer Wartezeit Fehler-Popup (Fehlercode kommt per Broadcast ERR, kein GETERR)."""

        def _show() -> None:
            try:
                self._update_axis_visibility()
                if self.gb_az.isVisible():
                    self._error_popup.maybe_show(
                        self, "AZ", getattr(self.ctrl.az, "error_code", 0)
                    )
                if self.gb_el.isVisible():
                    self._error_popup.maybe_show(
                        self, "EL", getattr(self.ctrl.el, "error_code", 0)
                    )
            except Exception:
                pass

        QTimer.singleShot(450, _show)

    def _startup_firmware_compat_flow(self) -> None:
        """Einmalig: ggf. App-Update-Hinweis (GitHub), dann Rotor-Versionscheck."""
        self._run_app_update_check(then=self._run_firmware_compat_check_and_dialogs)

    def _open_download_page(self) -> None:
        try:
            from ..app_update_check import download_page_url

            QDesktopServices.openUrl(QUrl(download_page_url()))
        except Exception:
            try:
                QDesktopServices.openUrl(QUrl("https://dk8.de/de/download/"))
            except Exception:
                pass

    def _run_app_update_check(self, *, then=None) -> None:
        """Bei Internet: neuere GitHub-Release-Version melden (nur Link, kein Download)."""
        result: dict = {"available": False, "remote": None, "done": False}

        def _work() -> None:
            try:
                from ..app_update_check import check_app_update_available
                from ..net_utils import check_internet

                if not check_internet():
                    result["done"] = True
                    return
                available, remote = check_app_update_available()
                result["available"] = bool(available)
                result["remote"] = remote
            except Exception as e:
                try:
                    self._log_exception("_run_app_update_check", e)
                except Exception:
                    pass
            finally:
                result["done"] = True

        th = threading.Thread(target=_work, name="app-update-check", daemon=True)
        th.start()

        def _poll() -> None:
            if th.is_alive() or not result.get("done"):
                QTimer.singleShot(200, _poll)
                return
            remote = result.get("remote")
            if remote:
                self._app_online_version = str(remote)
            if result.get("available") and remote:
                try:
                    box = QMessageBox(self)
                    box.setIcon(QMessageBox.Icon.Information)
                    box.setWindowTitle(t("fw.app_update_title"))
                    box.setText(
                        t(
                            "fw.app_update_msg",
                            current=APP_VERSION,
                            latest=str(remote),
                        )
                    )
                    btn_dl = box.addButton(
                        t("fw.btn_open_download_page"),
                        QMessageBox.ButtonRole.ActionRole,
                    )
                    box.addButton(t("fw.app_update_later"), QMessageBox.ButtonRole.AcceptRole)
                    box.exec()
                    if box.clickedButton() is btn_dl:
                        self._open_download_page()
                except Exception as e:
                    try:
                        self._log_exception("_run_app_update_check.dialog", e)
                    except Exception:
                        pass
            if callable(then):
                QTimer.singleShot(100, then)

        QTimer.singleShot(200, _poll)

    def _run_firmware_compat_check_and_dialogs(self) -> None:
        from ..firmware_compat_check import (
            clear_fw_mismatch_ignore_if_ok,
            fw_ignore_key_module,
            fw_ignore_key_rotor,
            fw_mismatch_is_suppressed,
            remember_fw_mismatch_ignore,
            run_compat_check,
        )
        from ..version import (
            APP_VERSION,
            CONTROLLER_FW_VERSION,
            INCLINOMETER_FW_VERSION,
            LAN_MODULE_FW_VERSION,
            ROTOR_FW_VERSION,
            WLAN_MODULE_FW_VERSION,
        )

        try:
            result = run_compat_check(self.ctrl, self.cfg)
        except Exception as e:
            self._log_exception("_run_firmware_compat_check_and_dialogs", e)
            return
        self._firmware_compat_result = result
        self._apply_firmware_status_to_update_tab(result)

        # Passende Firmware → alte Ignorier-Einträge aufräumen
        ignore_dirty = False
        for ax in result.rotor_axes:
            if ax.ok and ax.found:
                before = dict(self.cfg.get("firmware_mismatch_ignore") or {})
                clear_fw_mismatch_ignore_if_ok(
                    self.cfg,
                    fw_ignore_key_rotor(ax.axis),
                    found=ax.found,
                    expected=ax.expected,
                )
                after = self.cfg.get("firmware_mismatch_ignore") or {}
                if before != after:
                    ignore_dirty = True
        for mod in getattr(result, "modules", None) or []:
            if getattr(mod, "ok", False) and getattr(mod, "found", None):
                key = fw_ignore_key_module(
                    uid=str(getattr(mod, "uid", "") or ""),
                    host=str(getattr(mod, "host", "") or ""),
                    kind=str(getattr(mod, "kind", "") or ""),
                )
                before = dict(self.cfg.get("firmware_mismatch_ignore") or {})
                clear_fw_mismatch_ignore_if_ok(
                    self.cfg,
                    key,
                    found=mod.found,
                    expected=getattr(mod, "expected", ""),
                )
                after = self.cfg.get("firmware_mismatch_ignore") or {}
                if before != after:
                    ignore_dirty = True
        if ignore_dirty and self.save_cfg_cb:
            try:
                self.save_cfg_cb(self.cfg)
            except Exception:
                pass

        # Optionale Info-Zeilen / Modul-Mismatches
        info_parts: list[str] = []
        if result.controller_ok is False and result.controller_found:
            info_parts.append(
                t(
                    "fw.info_controller",
                    found=result.controller_found,
                    expected=CONTROLLER_FW_VERSION,
                )
            )
        for line in result.info_lines:
            s = str(line)
            if s.startswith("inclinometer_pin:"):
                info_parts.append(
                    t("fw.info_inclinometer", expected=INCLINOMETER_FW_VERSION)
                )
            elif s.startswith("module_mismatch:"):
                bits = s.split(":")
                if len(bits) >= 5:
                    info_parts.append(
                        t(
                            "fw.info_module_mismatch",
                            kind=bits[1].upper(),
                            name=bits[2],
                            found=bits[3],
                            expected=bits[4],
                        )
                    )
            elif s.startswith("wlan_pin:"):
                info_parts.append(
                    t("fw.info_wlan", expected=WLAN_MODULE_FW_VERSION)
                )
            elif s.startswith("lan_pin:"):
                info_parts.append(
                    t("fw.info_lan", expected=LAN_MODULE_FW_VERSION)
                )

        # Nur echte Mismatches: Version wurde gelesen und ist zu alt.
        # Offline / nicht lesbar → kein Dialog „Firmware passt nicht“.
        # „Nicht mehr erinnern“: unterdrücken bis die gelesene Version steigt.
        detail_lines: list[str] = []
        pending_ignore: list[tuple[str, str]] = []
        for ax in result.rotor_axes:
            if ax.offline or ax.ok or ax.query_failed or not ax.found:
                continue
            key = fw_ignore_key_rotor(ax.axis)
            if fw_mismatch_is_suppressed(self.cfg, key, ax.found):
                continue
            pending_ignore.append((key, str(ax.found)))
            detail_lines.append(
                t(
                    "fw.rotor_mismatch_axis_line",
                    axis=ax.axis,
                    found=ax.found,
                    expected=ax.expected,
                )
            )
        module_lines: list[str] = []
        for mod in getattr(result, "modules", None) or []:
            if getattr(mod, "offline", False) or getattr(mod, "ok", True) or not getattr(mod, "found", None):
                continue
            key = fw_ignore_key_module(
                uid=str(getattr(mod, "uid", "") or ""),
                host=str(getattr(mod, "host", "") or ""),
                kind=str(getattr(mod, "kind", "") or ""),
            )
            if fw_mismatch_is_suppressed(self.cfg, key, mod.found):
                continue
            pending_ignore.append((key, str(mod.found)))
            module_lines.append(
                t(
                    "fw.module_mismatch_line",
                    kind=str(getattr(mod, "kind", "")).upper(),
                    name=str(getattr(mod, "label", "") or "?"),
                    found=str(mod.found),
                    expected=str(getattr(mod, "expected", "")),
                )
            )

        if not detail_lines and not module_lines:
            return

        all_details = list(detail_lines) + list(module_lines)
        if info_parts:
            # Controller-/Pin-Hinweise nur zusätzlich zum Pflicht-Dialog
            for p in info_parts:
                if p not in all_details:
                    all_details.append(p)

        if detail_lines and not module_lines:
            title = t("fw.rotor_mismatch_title")
            msg = t(
                "fw.rotor_mismatch_msg",
                app=APP_VERSION,
                expected=ROTOR_FW_VERSION,
                details="\n".join(all_details),
            )
        elif module_lines and not detail_lines:
            title = t("fw.module_mismatch_title")
            msg = t(
                "fw.module_mismatch_msg",
                app=APP_VERSION,
                details="\n".join(all_details),
            )
        else:
            title = t("fw.bundle_mismatch_title")
            msg = t(
                "fw.bundle_mismatch_msg",
                app=APP_VERSION,
                expected=ROTOR_FW_VERSION,
                details="\n".join(all_details),
            )

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(title)
        box.setText(msg)
        btn_dl = box.addButton(
            t("fw.btn_open_download_page"),
            QMessageBox.ButtonRole.ActionRole,
        )
        btn_ignore = box.addButton(
            t("fw.mismatch_dont_remind"),
            QMessageBox.ButtonRole.DestructiveRole,
        )
        btn_ignore.setToolTip(tt("fw.mismatch_dont_remind_tooltip"))
        box.addButton(t("fw.rotor_mismatch_ack"), QMessageBox.ButtonRole.AcceptRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is btn_dl:
            self._open_download_page()
        elif clicked is btn_ignore and pending_ignore:
            changed = False
            for key, found in pending_ignore:
                if remember_fw_mismatch_ignore(self.cfg, key, found):
                    changed = True
            if changed and self.save_cfg_cb:
                try:
                    self.save_cfg_cb(self.cfg)
                except Exception:
                    pass

    def _apply_firmware_status_to_update_tab(self, result) -> None:
        info_text = ""
        try:
            from ..version import (
                CONTROLLER_FW_VERSION,
                INCLINOMETER_FW_VERSION,
            )

            parts: list[str] = []
            if result is not None and result.controller_ok is False and result.controller_found:
                parts.append(
                    t(
                        "fw.info_controller",
                        found=result.controller_found,
                        expected=CONTROLLER_FW_VERSION,
                    )
                )
            for line in getattr(result, "info_lines", []) or []:
                s = str(line)
                if s.startswith("inclinometer_pin:"):
                    parts.append(
                        t("fw.info_inclinometer", expected=INCLINOMETER_FW_VERSION)
                    )
                elif s.startswith("module_mismatch:"):
                    bits = s.split(":")
                    if len(bits) >= 5:
                        parts.append(
                            t(
                                "fw.info_module_mismatch",
                                kind=bits[1].upper(),
                                name=bits[2],
                                found=bits[3],
                                expected=bits[4],
                            )
                        )
                # wlan_pin/lan_pin: nur in den Modulzeilen der Tabelle, nicht als Extra-Hinweis
            info_text = "\n".join(parts)
        except Exception:
            info_text = ""
        sw = getattr(self, "_settings_win", None)
        if sw is not None and hasattr(sw, "apply_firmware_compat_status"):
            try:
                sw.apply_firmware_compat_status(
                    info_text=info_text,
                    result=result,
                    app_online=getattr(self, "_app_online_version", None),
                )
            except Exception:
                pass
        elif sw is not None and hasattr(sw, "_apply_version_table_from_result"):
            try:
                if getattr(self, "_app_online_version", None):
                    sw._app_online_version = self._app_online_version
                sw._apply_version_table_from_result(result, extra_info=info_text)
            except Exception:
                pass

    def eventFilter(self, watched, event):  # noqa: N802
        """Klick außerhalb des Frequenzfelds: Fokus entfernen (QLabels nehmen oft keinen Fokus)."""
        try:
            if event.type() == QEvent.Type.MouseButtonPress:
                ed = getattr(self, "_ed_rig_freq", None)
                if ed is not None and ed.hasFocus() and ed.isVisible():
                    if isinstance(watched, QWidget):
                        if watched is not ed and not ed.isAncestorOf(watched):
                            ed.clearFocus()
        except Exception:
            pass
        return False

    def closeEvent(self, event):
        if getattr(self, "_closing_after_park_confirm", False):
            pass
        elif self._park_on_exit_enabled():
            if not self._confirm_park_on_exit():
                event.ignore()
                return
            self._closing_after_park_confirm = True
        try:
            self._stop_module_announce_watcher()
        except Exception:
            pass
        try:
            if self._tray_icon is not None:
                self._tray_icon.hide()
        except Exception:
            pass
        try:
            hc = getattr(self, "_global_hotkey_controller", None)
            if hc is not None:
                hc.unregister_all()
        except Exception:
            pass
        try:
            app = QApplication.instance()
            if app is not None:
                app.removeEventFilter(self)
        except Exception:
            pass
        try:
            for w in (
                getattr(self, "_log_win", None),
                getattr(self, "_settings_win", None),
                getattr(self, "_compass_win", None),
                getattr(self, "_map_win", None),
                getattr(self, "_statistics_win", None),
                getattr(self, "_weather_win", None),
                getattr(self, "_warnings_errors_win", None),
                getattr(self, "_commands_win", None),
            ):
                try:
                    if w is not None:
                        w.close()
                except Exception:
                    pass
        except Exception:
            pass
        super().closeEvent(event)
        # Ohne quitOnLastWindowClosed muss ein echtes Schließen des Hauptfensters die
        # Event-Schleife beenden (hide() in den Tray ruft closeEvent nicht auf).
        try:
            app2 = QApplication.instance()
            if app2 is not None:
                app2.quit()
        except Exception:
            pass

    def _on_encoder_type_changed(self) -> None:
        """GETENCTYPE gelesen — Homing-UI auf UI-Thread aktualisieren (Callback aus HW-Thread)."""
        self._encoder_type_changed_ui.emit()

    def _on_az_max_deg_changed(self) -> None:
        """GETMAXDG gelesen — Overlap-UI auf UI-Thread aktualisieren (Callback aus HW-Thread)."""
        self._az_max_deg_changed_ui.emit()

    def _on_az_max_deg_changed_ui(self) -> None:
        """UI-Thread: Kürzerer-Weg-Checkboxen nach GETMAXDG ein-/ausblenden."""
        self._update_encoder_dependent_settings_ui()

    def _on_rotor_type_changed(self) -> None:
        """GETROTORTYPE gelesen — EL-Grafik 90°/180° (Callback aus HW-Thread)."""
        self._rotor_type_changed_ui.emit()

    def _on_rotor_type_changed_ui(self) -> None:
        """UI-Thread: Elevations-Kompass an Rotortyp anpassen."""
        # Letzten GETROTORTYPE-Wert im Profil merken (Offline-Start / Anzeige).
        try:
            if bool(getattr(self.ctrl, "el_rotor_type_known", False)):
                typ = int(getattr(self.ctrl, "el_rotor_type", None) or 0)
                if typ in (1, 2, 3):
                    self.cfg.setdefault("rotor_bus", {})["el_rotor_type"] = typ
        except Exception:
            pass
        cw = getattr(self, "_compass_win", None)
        if cw is not None and hasattr(cw, "update_el_rotor_type_display"):
            try:
                cw.update_el_rotor_type_display()
            except Exception:
                pass
        mw = getattr(self, "_map_win", None)
        if mw is not None and hasattr(mw, "update_el_rotor_type_display"):
            try:
                mw.update_el_rotor_type_display()
            except Exception:
                pass
        sw = getattr(self, "_statistics_win", None)
        if sw is not None and hasattr(sw, "update_el_rotor_type_display"):
            try:
                sw.update_el_rotor_type_display()
            except Exception:
                pass
        set_win = getattr(self, "_settings_win", None)
        if set_win is not None and hasattr(set_win, "sync_el_rotor_type_display"):
            try:
                set_win.sync_el_rotor_type_display()
            except Exception:
                pass

    def _on_encoder_type_changed_ui(self) -> None:
        """UI-Thread: Home-Elemente nach GETENCTYPE ein-/ausblenden."""
        self._update_homing_buttons_visibility()
        self._update_encoder_dependent_settings_ui()
        try:
            self.ctrl._apply_abs_encoder_referenced()
        except Exception:
            pass

    def _update_encoder_dependent_settings_ui(self) -> None:
        sw = getattr(self, "_settings_win", None)
        if sw is not None and hasattr(sw, "update_encoder_dependent_ui"):
            try:
                sw.update_encoder_dependent_ui()
            except Exception:
                pass

    def _homing_visibility_key(self) -> tuple:
        """(abs_no_homing, hide_az_btn, hide_el_btn) — für Tick-Vergleich nach GETENDSTC."""
        ctrl = self.ctrl
        abs_hide = bool(getattr(ctrl, "abs_encoder_no_homing", lambda: False)())
        fn = getattr(ctrl, "homing_button_hidden_for_axis", None)
        if callable(fn):
            hide_az = bool(fn("az"))
            hide_el = bool(fn("el"))
        else:
            hide_az = hide_el = abs_hide
        return (abs_hide, hide_az, hide_el)

    def _update_homing_buttons_visibility(self) -> None:
        _abs_hide, hide_az, hide_el = self._homing_visibility_key()
        # Main-GUI: keine Homing-Taste; Home-Status-LED nur bei Absolut-Encoder aus.
        az_fields = getattr(self, "az_fields", None)
        if az_fields is not None:
            try:
                update_axis_homing_visibility(az_fields, hide_az)
            except Exception:
                pass
        el_fields = getattr(self, "el_fields", None)
        if el_fields is not None:
            try:
                update_axis_homing_visibility(el_fields, hide_el)
            except Exception:
                pass
        cw = getattr(self, "_compass_win", None)
        if cw is not None and hasattr(cw, "update_homing_buttons_visibility"):
            try:
                cw.update_homing_buttons_visibility()
            except Exception:
                pass
        mw = getattr(self, "_map_win", None)
        if mw is not None and hasattr(mw, "update_homing_buttons_visibility"):
            try:
                mw.update_homing_buttons_visibility()
            except Exception:
                pass

    def _on_ref_start_failed(self, axis: str) -> None:
        """Wird aus Hintergrundthread aufgerufen – auf UI-Thread weiterleiten."""
        from PySide6.QtCore import QTimer as _QTimer

        _QTimer.singleShot(
            0,
            self,
            lambda a=axis: self._show_ref_failed_popup(str(a)),
        )

    def _show_ref_failed_popup(self, axis: str) -> None:
        """Zeigt Hinweis, dass SETREF kein ACK erhalten hat."""
        try:
            QMessageBox.warning(
                self,
                t("main.ref_failed_title"),
                t("main.ref_failed_msg", axis=axis),
            )
        except Exception:
            pass

    def _check_pst_udp_startup_error(self) -> None:
        """Beim Programmstart einmalig alle Bind-Fehler anzeigen."""
        self._show_bind_errors()

    def _on_bug_report(self) -> None:
        """Hilfe → Bug Report: Logs, Profile, Config und Rotor-Backup als ZIP."""
        from datetime import datetime
        from pathlib import Path

        from ..bug_report import create_bug_report_zip
        from ..logutil import appdata_dir

        default_name = f"RotorTcpBridge-bugreport-{datetime.now().strftime('%Y%m%d-%H%M%S')}.zip"
        path_str, _ = QFileDialog.getSaveFileName(
            self,
            t("main.bug_report_title"),
            str(appdata_dir() / default_name),
            "ZIP (*.zip)",
        )
        if not path_str:
            return
        out = Path(path_str)
        if out.suffix.lower() != ".zip":
            out = out.with_suffix(".zip")

        dlg = QProgressDialog(t("main.bug_report_progress"), None, 0, 0, self)
        dlg.setWindowTitle(t("main.menu_bug_report"))
        dlg.setWindowModality(Qt.WindowModality.ApplicationModal)
        dlg.setMinimumDuration(0)
        dlg.setValue(0)
        dlg.show()
        QApplication.processEvents()

        notes = ""
        hw_entries: list[dict] = []
        try:
            hw_on = bool(self.hw and self.hw.is_connected())
        except Exception:
            hw_on = False
        if not hw_on:
            notes = t("main.bug_report_hw_offline")
        else:
            try:
                dlg.setLabelText(t("main.bug_report_progress") + " (HW)")
                QApplication.processEvents()
                hw_entries = self._bug_report_collect_hw_entries(dlg)
            except Exception as e:
                notes = t("main.bug_report_hw_offline") + f"\nHW: {e}"
                self._log_exception("_on_bug_report hw", e)

        try:
            create_bug_report_zip(
                out, cfg=self.cfg, hw_entries=hw_entries, notes=notes
            )
            dlg.close()
            QMessageBox.information(
                self, t("main.menu_bug_report"), t("main.bug_report_done", path=str(out))
            )
        except Exception as e:
            dlg.close()
            QMessageBox.warning(
                self, t("main.menu_bug_report"), t("main.bug_report_failed", err=e)
            )

    def _bug_report_collect_hw_entries(self, dlg: QProgressDialog | None = None) -> list[dict]:
        """HW-Parameter wie Rotor-Config-Backup per GET abfragen (synchron)."""
        from ..command_catalog import command_specs
        from ..rotor_backup import (
            build_backup_work,
            encoder_type_from_backup_entries,
            get_params_for_get,
        )

        enc = None
        try:
            enc = getattr(getattr(self.ctrl, "az", None), "encoder_type", None)
            if enc is not None:
                enc = int(enc)
        except Exception:
            enc = None
        work = build_backup_work(self.cfg, encoder_type=enc)
        data: list[dict] = []
        specs = {str(s.name).upper(): s for s in command_specs()}
        total = max(1, len(work))
        for i, (dst, set_cmd, get_cmd) in enumerate(work):
            if dlg is not None:
                dlg.setLabelText(f"{t('main.bug_report_progress')} {i + 1}/{total}")
                QApplication.processEvents()
            spec = specs.get(str(get_cmd).upper())
            params = get_params_for_get(spec)
            holder: dict = {"ok": False, "params": ""}
            loop = QEventLoop()

            def _done(tel, err, _h=holder, _loop=loop):
                if err or tel is None:
                    _h["ok"] = False
                else:
                    cmd_str = str(getattr(tel, "cmd", "") or "")
                    if cmd_str.upper().startswith("ACK_"):
                        _h["ok"] = True
                        _h["params"] = str(getattr(tel, "params", "") or "").strip()
                _loop.quit()

            try:
                self.ctrl.send_ui_command(
                    int(dst),
                    str(get_cmd),
                    params,
                    expect_prefix=f"ACK_{get_cmd}",
                    timeout_s=1.2,
                    priority=0,
                    on_done=_done,
                )
            except Exception:
                continue
            QTimer.singleShot(1400, loop.quit)
            loop.exec()
            if holder["ok"]:
                data.append({"dst": int(dst), "cmd": set_cmd, "params": holder["params"]})
        # encoder_type ggf. aus Daten ableiten (unused, aber API verfügbar halten)
        _ = encoder_type_from_backup_entries(data)
        return data

    def _collect_bind_errors(self) -> list[str]:
        """Alle aktuellen bind_error_msg / last_error der Emulationsdienste."""
        msgs: list[str] = []
        for attr in (
            "pst",
            "_rotctld_server",
            "_gs232_server",
            "_easycomm_server",
            "_dcu1_server",
            "_n1mm_rotor",
            "_udp_pst",
            "_map_webserver",
        ):
            srv = getattr(self, attr, None)
            if srv is None:
                continue
            msg = getattr(srv, "bind_error_msg", None)
            if not msg:
                msg = getattr(srv, "last_error", None)
            if msg:
                text = str(msg).strip()
                if text and text not in msgs:
                    msgs.append(text)
        return msgs

    def _show_bind_errors(self) -> None:
        """Gebündelte QMessageBox für Portkonflikte / Bind-Fehler."""
        msgs = self._collect_bind_errors()
        if not msgs:
            return
        try:
            QMessageBox.warning(
                self, t("main.bind_error_title"), "\n\n".join(msgs)
            )
        except Exception:
            pass

    def _log_exception(self, context: str, exc: BaseException) -> None:
        """Unerwartete Ausnahme ins Logbuch schreiben (statt still zu schlucken)."""
        try:
            self.logbuf.write("WARN", f"{context}: {type(exc).__name__}: {exc}")
        except Exception:
            pass

    def _notify_pst_position(self) -> None:
        """Sendet AZ-Position via PST-UDP wenn sie sich geändert hat."""
        if self._udp_pst is None or not self._udp_pst.is_active:
            return
        try:
            az_d10 = getattr(self.ctrl.az, "pos_d10", None)
            if az_d10 is None:
                return
            self._udp_pst.notify_position(int(az_d10))
        except Exception as e:
            self._log_exception("PST-UDP notify_position", e)

    def _notify_pst_target(self) -> None:
        """Sendet das aktuelle Soll (AZ/EL) an PstRotators UDP-Control, wenn es sich ändert."""
        push = getattr(self, "_pst_target_push", None)
        if push is None or not push.is_active:
            return
        try:
            az_d10 = getattr(self.ctrl.az, "target_d10", None)
            el_d10 = getattr(self.ctrl.el, "target_d10", None)
            push.notify_target(
                None if az_d10 is None else int(az_d10),
                None if el_d10 is None else int(el_d10),
                az_enabled=bool(getattr(self.ctrl, "enable_az", True)),
                el_enabled=bool(getattr(self.ctrl, "enable_el", True)),
            )
        except Exception as e:
            self._log_exception("PST-UDP notify_target", e)

    def _tick(self):
        try:
            self._tick_body()
        except Exception as e:
            self._log_exception("_tick", e)

    def _tick_body(self):
        import time as _time

        self.ctrl.tick_polling()

        hide_key = self._homing_visibility_key()
        if hide_key != getattr(self, "_homing_ui_hidden_key", None):
            self._homing_ui_hidden_key = hide_key
            self._update_homing_buttons_visibility()

        pst_on = bool(self.pst.running)
        hw_on = bool(self.hw.is_connected())
        if not pst_on:
            self._pst_tcp_blink_active = False
            self._pst_tcp_prev_last_rx_ts = 0.0
            self.led_pst.set_state(False)
        else:
            try:
                last_rx_ts = float(getattr(self.pst, "last_rx_ts", 0.0) or 0.0)
                prev_rx = float(self._pst_tcp_prev_last_rx_ts or 0.0)
                if last_rx_ts > prev_rx + 1e-9:
                    self._pst_tcp_prev_last_rx_ts = last_rx_ts
                    self._pst_tcp_blink_phase = 0
                    self._pst_tcp_blink_active = True
            except Exception as e:
                self._log_exception("_tick pst_tcp_rx", e)
            if self._pst_tcp_blink_active:
                seq = self._pst_tcp_blink_sequence
                if self._pst_tcp_blink_phase < len(seq):
                    self.led_pst.set_state(seq[self._pst_tcp_blink_phase])
                    self._pst_tcp_blink_phase += 1
                else:
                    self._pst_tcp_blink_active = False
            if not self._pst_tcp_blink_active:
                self.led_pst.set_state(True)

        rotctld = getattr(self, "_rotctld_server", None)
        rotctld_on = bool(getattr(rotctld, "running", False)) if rotctld is not None else False
        if not rotctld_on:
            self._rotctld_blink_active = False
            self._rotctld_prev_last_rx_ts = 0.0
            self.led_rotctld.set_state(False)
        else:
            try:
                last_rx_ts = float(getattr(rotctld, "last_rx_ts", 0.0) or 0.0)
                prev_rx = float(self._rotctld_prev_last_rx_ts or 0.0)
                if last_rx_ts > prev_rx + 1e-9:
                    self._rotctld_prev_last_rx_ts = last_rx_ts
                    self._rotctld_blink_phase = 0
                    self._rotctld_blink_active = True
            except Exception as e:
                self._log_exception("_tick rotctld_rx", e)
            if self._rotctld_blink_active:
                seq = self._rotctld_blink_sequence
                if self._rotctld_blink_phase < len(seq):
                    self.led_rotctld.set_state(seq[self._rotctld_blink_phase])
                    self._rotctld_blink_phase += 1
                else:
                    self._rotctld_blink_active = False
            if not self._rotctld_blink_active:
                self.led_rotctld.set_state(True)

        self._tick_proto_led("gs232", getattr(self, "_gs232_server", None), self.led_gs232)
        self._tick_proto_led(
            "easycomm", getattr(self, "_easycomm_server", None), self.led_easycomm
        )
        self._tick_proto_led("dcu1", getattr(self, "_dcu1_server", None), self.led_dcu1)
        self._tick_proto_led("n1mm", getattr(self, "_n1mm_rotor", None), self.led_n1mm)
        try:
            self._tick_pst_serial_leds()
        except Exception as e:
            self._log_exception("_tick_pst_serial_leds", e)

        mws_srv = getattr(self, "_map_webserver", None)
        mws_on = bool(getattr(mws_srv, "running", False)) if mws_srv is not None else False
        try:
            self.led_map_web.set_state(mws_on)
            map_web_cfg_on = bool(self.cfg.get("map_webserver", {}).get("enabled", False))
            self._srv_form.setRowVisible(self._srv_row_map_web_w, map_web_cfg_on)
        except Exception as e:
            self._log_exception("_tick map_web led", e)

        udp = getattr(self, "_udp_ucxlog", None)
        if udp is not None:
            if getattr(udp, "packet_received_flag", False):
                udp.packet_received_flag = False
                self._ucxlog_blink_phase = 0
                self._ucxlog_blink_active = True
            if self._ucxlog_blink_active:
                seq = self._ucxlog_blink_sequence
                if self._ucxlog_blink_phase < len(seq):
                    self.led_ucxlog.set_state(seq[self._ucxlog_blink_phase])
                    self._ucxlog_blink_phase += 1
                else:
                    self._ucxlog_blink_active = False
            if not self._ucxlog_blink_active:
                self.led_ucxlog.set_state(udp.is_active)
        else:
            self.led_ucxlog.set_state(False)

        pst_udp = getattr(self, "_udp_pst", None)
        if pst_udp is not None:
            if getattr(pst_udp, "packet_received_flag", False):
                pst_udp.packet_received_flag = False
                self._pst_udp_blink_phase = 0
                self._pst_udp_blink_active = True
            if self._pst_udp_blink_active:
                seq = self._pst_udp_blink_sequence
                if self._pst_udp_blink_phase < len(seq):
                    self.led_pst_udp.set_state(seq[self._pst_udp_blink_phase])
                    self._pst_udp_blink_phase += 1
                else:
                    self._pst_udp_blink_active = False
            if not self._pst_udp_blink_active:
                self.led_pst_udp.set_state(pst_udp.is_active)
        else:
            self.led_pst_udp.set_state(False)

        asw = getattr(self, "_udp_aswatch", None)
        if asw is not None:
            if getattr(asw, "packet_received_flag", False):
                asw.packet_received_flag = False
                self._aswatch_blink_phase = 0
                self._aswatch_blink_active = True
            if self._aswatch_blink_active:
                seq = self._aswatch_blink_sequence
                if self._aswatch_blink_phase < len(seq):
                    self.led_aswatch.set_state(seq[self._aswatch_blink_phase])
                    self._aswatch_blink_phase += 1
                else:
                    self._aswatch_blink_active = False
            if not self._aswatch_blink_active:
                self.led_aswatch.set_state(asw.is_active)
        else:
            self.led_aswatch.set_state(False)

        rbm = getattr(self, "_rig_bridge_manager", None)
        rb_cfg = self._active_rig_view()
        rig_mod = bool(rb_cfg.get("enabled", False))
        # Anzeige des aktiven Rig-Profils synchron halten (Auswahl nur in Einstellungen).
        try:
            self._refresh_active_rig_display()
        except Exception:
            pass
        s_act = False
        f_act = False
        h_ports: set[int] = set()
        if rbm is not None and rig_mod:
            raw = rbm.take_rig_activity_flags()
            if isinstance(raw, tuple) and len(raw) >= 3:
                s_act, f_act, h_ports = raw[0], raw[1], raw[2]
            else:
                s_act, f_act, h_ports = False, False, set()
            try:
                st = rbm.status_model()
                com_p = st.com_port or str(rb_cfg.get("com_port", "") or "").strip() or "—"
                if st.connecting:
                    self.led_rig_serial.set_blinking_green(True)
                    self._rig_serial_blink_active = False
                    self.lbl_rig_serial.setText(f"{t('main.rig_com_connecting')}  {com_p}")
                else:
                    self.led_rig_serial.set_blinking_green(False)
                    if s_act:
                        self._rig_serial_blink_phase = 0
                        self._rig_serial_blink_active = True
                    seq = self._rig_blink_sequence
                    if self._rig_serial_blink_active:
                        if self._rig_serial_blink_phase < len(seq):
                            self.led_rig_serial.set_state(seq[self._rig_serial_blink_phase])
                            self._rig_serial_blink_phase += 1
                        else:
                            self._rig_serial_blink_active = False
                    if not self._rig_serial_blink_active:
                        self.led_rig_serial.set_state(st.radio_connected)
                    if st.radio_connected:
                        self.lbl_rig_serial.setText(t("main.rig_com_ok", com=com_p))
                    else:
                        self.lbl_rig_serial.setText(t("main.rig_com_off", com=com_p))

                vis_freq = bool(
                    rig_mod and st.radio_connected and not st.connecting
                )
                frw = getattr(self, "_rig_freq_row", None)
                if frw is not None:
                    prev_vis = frw.isVisible()
                    frw.setVisible(vis_freq)
                    if vis_freq and not prev_vis:
                        self._rig_freq_poll_timer.start()
                        self._on_rig_freq_poll_timer()
                    if not vis_freq and prev_vis:
                        self._rig_freq_poll_timer.stop()
                    if vis_freq != prev_vis:
                        self._apply_fixed_mainwindow_size()
                    if vis_freq:
                        hz_disp = int(st.frequency_hz or 0)
                        ed = self._ed_rig_freq
                        if not ed.hasFocus():
                            txt = (
                                format_rig_freq_mhz(hz_disp) if hz_disp > 0 else ""
                            )
                            if ed.text() != txt:
                                ed.blockSignals(True)
                                ed.setText(txt)
                                ed.blockSignals(False)
                        apply_rig_freq_band_alert_styles(
                            ed,
                            getattr(self, "_lbl_rig_freq_unit", None),
                            hz_disp,
                        )
                    else:
                        apply_rig_freq_band_alert_styles(
                            getattr(self, "_ed_rig_freq", None),
                            getattr(self, "_lbl_rig_freq_unit", None),
                            0,
                        )

                fl_en = bool((rb_cfg.get("flrig") or {}).get("enabled", False))
                if fl_en:
                    fl_on = bool(st.protocol_active.get("flrig", False))
                    n_fl = int(st.protocol_clients.get("flrig", 0) or 0)
                    fh = str((rb_cfg.get("flrig") or {}).get("host", "127.0.0.1") or "127.0.0.1")
                    fp = int((rb_cfg.get("flrig") or {}).get("port", 12345) or 12345)
                    if f_act:
                        self._rig_flrig_blink_phase = 0
                        self._rig_flrig_blink_active = True
                    seqf = self._rig_blink_sequence
                    if self._rig_flrig_blink_active:
                        if self._rig_flrig_blink_phase < len(seqf):
                            self.led_rig_flrig.set_state(seqf[self._rig_flrig_blink_phase])
                            self._rig_flrig_blink_phase += 1
                        else:
                            self._rig_flrig_blink_active = False
                    if not self._rig_flrig_blink_active:
                        self.led_rig_flrig.set_state(fl_on)
                    self.lbl_rig_flrig.setText(
                        t("main.rig_flrig_host_port", host=fh, port=fp)
                        if fl_on
                        else t("main.rig_proto_stopped")
                    )
                    self._lbl_rig_flrig_n.setText(
                        t("main.rig_n_clients", n=n_fl) if fl_on else ""
                    )
                    self._led_rig_flrig_conn.set_state(fl_on and n_fl > 0)
                else:
                    self._rig_flrig_blink_phase = 0
                    self._rig_flrig_blink_active = False
                    self.led_rig_flrig.set_state(False)
                    self.lbl_rig_flrig.setText("")
                    self._lbl_rig_flrig_n.setText("")
                    self._led_rig_flrig_conn.set_state(False)

                hm_en = bool((rb_cfg.get("hamlib") or {}).get("enabled", False))
                hm_cfg = rb_cfg.get("hamlib") or {}
                ports = MainWindow._hamlib_listener_ports_sorted(hm_cfg)
                hm_names = MainWindow._hamlib_listener_names_by_port(hm_cfg)
                multi_ham = len(ports) > 1
                n_extra = (len(ports) - 1) if multi_ham else 0
                self._ensure_rig_hamlib_extra_rows(n_extra)
                hm_counts: dict[int, int] = {}
                if rbm is not None:
                    try:
                        hm_counts = rbm.hamlib_listener_client_counts()
                    except Exception:
                        hm_counts = {}
                if hm_en:
                    hm_on = bool(st.protocol_active.get("hamlib", False))
                    n_hm = int(st.protocol_clients.get("hamlib", 0) or 0)
                    hh = str(hm_cfg.get("host", "127.0.0.1") or "127.0.0.1")
                    seqh = self._rig_blink_sequence
                    _blink_keys = set(ports) if multi_ham else ({ports[0]} if len(ports) == 1 else {-1})
                    for k in list(self._rig_hamlib_blink_phase):
                        if k not in _blink_keys:
                            self._rig_hamlib_blink_phase.pop(k, None)
                            self._rig_hamlib_blink_active.pop(k, None)
                    ham_pairs: list[tuple[Led, int]] = []
                    if multi_ham:
                        ham_pairs.append((self.led_rig_hamlib, ports[0]))
                        for i in range(1, len(ports)):
                            ham_pairs.append((self._rig_hamlib_extra_rows[i - 1][1], ports[i]))
                    else:
                        _pk = ports[0] if len(ports) == 1 else -1
                        ham_pairs.append((self.led_rig_hamlib, _pk))
                    for led, pkey in ham_pairs:
                        trig = (pkey != -1 and pkey in h_ports) or (
                            pkey == -1 and bool(h_ports)
                        )
                        if trig:
                            self._rig_hamlib_blink_active[pkey] = True
                            self._rig_hamlib_blink_phase[pkey] = 0
                        if self._rig_hamlib_blink_active.get(pkey):
                            ph = self._rig_hamlib_blink_phase.get(pkey, 0)
                            if ph < len(seqh):
                                led.set_state(seqh[ph])
                                self._rig_hamlib_blink_phase[pkey] = ph + 1
                            else:
                                self._rig_hamlib_blink_active[pkey] = False
                        if not self._rig_hamlib_blink_active.get(pkey):
                            led.set_state(hm_on)
                    if multi_ham:
                        for i, p in enumerate(ports):
                            n_c = int(hm_counts.get(p, 0))
                            txt_hp = (
                                t("main.rig_flrig_host_port", host=hh, port=p)
                                if hm_on
                                else t("main.rig_proto_stopped")
                            )
                            txt_n = t("main.rig_n_clients", n=n_c) if hm_on else ""
                            cli_on = hm_on and n_c > 0
                            tip = hm_names.get(p, "")
                            if i == 0:
                                self.lbl_rig_hamlib.setText(txt_hp)
                                self._lbl_rig_hamlib_n.setText(txt_n)
                                self.lbl_rig_hamlib.setToolTip(tip)
                                self._led_rig_hamlib_conn.set_state(cli_on)
                                row0 = self.lbl_rig_hamlib.parentWidget()
                                if row0 is not None:
                                    row0.setToolTip(tip)
                            else:
                                wrow, _pl, lbl, lbl_n, cli_led = self._rig_hamlib_extra_rows[i - 1]
                                lbl.setText(txt_hp)
                                lbl_n.setText(txt_n)
                                lbl.setToolTip(tip)
                                cli_led.set_state(cli_on)
                                wrow.setToolTip(tip)
                    else:
                        if ports:
                            ham_detail = " · ".join(f"{hh}:{p}" for p in ports)
                        else:
                            ham_detail = f"{hh}:—"
                        self.lbl_rig_hamlib.setText(
                            t("main.rig_hamlib_detail_hosts", detail=ham_detail)
                            if hm_on
                            else t("main.rig_proto_stopped")
                        )
                        self._lbl_rig_hamlib_n.setText(
                            t("main.rig_n_clients", n=n_hm) if hm_on else ""
                        )
                        self._led_rig_hamlib_conn.set_state(hm_on and n_hm > 0)
                        tip1 = hm_names.get(ports[0], "") if len(ports) == 1 else ""
                        self.lbl_rig_hamlib.setToolTip(tip1)
                        row0 = self.lbl_rig_hamlib.parentWidget()
                        if row0 is not None:
                            row0.setToolTip(tip1 if len(ports) == 1 else "")
                else:
                    self._rig_hamlib_blink_phase.clear()
                    self._rig_hamlib_blink_active.clear()
                    self.led_rig_hamlib.set_state(False)
                    self.lbl_rig_hamlib.setText("")
                    self._lbl_rig_hamlib_n.setText("")
                    self.lbl_rig_hamlib.setToolTip("")
                    self._led_rig_hamlib_conn.set_state(False)
                    row0 = self.lbl_rig_hamlib.parentWidget()
                    if row0 is not None:
                        row0.setToolTip("")
                    for wrow, led, lbl, lbl_n, cli_led in self._rig_hamlib_extra_rows:
                        led.set_state(False)
                        lbl.setText("")
                        lbl_n.setText("")
                        lbl.setToolTip("")
                        cli_led.set_state(False)
                        wrow.setToolTip("")

            except Exception as e:
                self._log_exception("_tick rig-bridge LEDs", e)
        else:
            if rbm is not None:
                try:
                    rbm.take_rig_activity_flags()
                except Exception:
                    pass
            self.led_rig_serial.set_blinking_green(False)
            self.led_rig_serial.set_state(False)
            self._rig_flrig_blink_phase = 0
            self._rig_flrig_blink_active = False
            self.led_rig_flrig.set_state(False)
            self._led_rig_flrig_conn.set_state(False)
            self._rig_hamlib_blink_phase.clear()
            self._rig_hamlib_blink_active.clear()
            self.led_rig_hamlib.set_state(False)
            self.lbl_rig_serial.setText("")
            self.lbl_rig_flrig.setText("")
            if hasattr(self, "_lbl_rig_flrig_n"):
                self._lbl_rig_flrig_n.setText("")
            self.lbl_rig_hamlib.setText("")
            if hasattr(self, "_lbl_rig_hamlib_n"):
                self._lbl_rig_hamlib_n.setText("")
            self.lbl_rig_hamlib.setToolTip("")
            self._led_rig_hamlib_conn.set_state(False)
            row0 = self.lbl_rig_hamlib.parentWidget()
            if row0 is not None:
                row0.setToolTip("")
            for wrow, led, lbl, lbl_n, cli_led in getattr(self, "_rig_hamlib_extra_rows", []):
                led.set_state(False)
                lbl.setText("")
                lbl_n.setText("")
                lbl.setToolTip("")
                cli_led.set_state(False)
                wrow.setToolTip("")
            frw = getattr(self, "_rig_freq_row", None)
            if frw is not None and frw.isVisible():
                frw.setVisible(False)
                self._rig_freq_poll_timer.stop()
                self._apply_fixed_mainwindow_size()

        el_hw = getattr(self.ctrl, "el_hw", None)
        el_on = False
        try:
            dual_hw = bool(el_hw is not None)
            if dual_hw:
                el_on = bool(el_hw.is_connected())
            else:
                # Ein Link: EL-Status = derselbe Transport wie AZ
                el_on = bool(hw_on)
        except Exception:
            dual_hw = bool(el_hw is not None)
            el_on = bool(hw_on) if not dual_hw else False
        az_enabled = bool(getattr(self.ctrl, "enable_az", True))
        el_enabled = bool(getattr(self.ctrl, "enable_el", False))
        try:
            now = float(_time.time())
            # LED nur für aktive Achsen; bei nur-EL die EL-LED nutzen.
            if az_enabled:
                self._apply_hw_led_grace(self.led_hw, hw_on, "_hw_off_since", now)
            else:
                self._hw_off_since = None
                self.led_hw.set_state(False)
            if el_enabled and (dual_hw or not az_enabled):
                self._apply_hw_led_grace(self.led_hw_el, el_on, "_hw_el_off_since", now)
            else:
                self._hw_el_off_since = None
                self.led_hw_el.set_state(False)
        except Exception as e:
            self._log_exception("_tick led_hw / HW-Timeout-Anzeige", e)
            self.led_hw.set_state(hw_on if az_enabled else False)
            self.led_hw_el.set_state(
                el_on if (el_enabled and (dual_hw or not az_enabled)) else False
            )

        ps = self.cfg.get("pst_server", {}) or {}
        _h = str(getattr(self.pst, "host", None) or ps.get("listen_host", "0.0.0.0") or "0.0.0.0").strip()
        _pa = getattr(self.pst, "port_az", None)
        _pe = getattr(self.pst, "port_el", None)
        try:
            _paz = int(_pa) if _pa is not None else int(ps.get("listen_port_az", 4001))
        except (TypeError, ValueError):
            _paz = 4001
        try:
            _pel = int(_pe) if _pe is not None else int(ps.get("listen_port_el", 4002))
        except (TypeError, ValueError):
            _pel = 4002
        self.lbl_pst.setText(f"{_h}:{_paz}:{_pel}")

        rc = self.cfg.get("rotctld_server", {}) or {}
        _rch = str(
            getattr(self._rotctld_server, "host", None)
            or rc.get("listen_host", "127.0.0.1")
            or "127.0.0.1"
        ).strip()
        _rcp = getattr(self._rotctld_server, "port", None)
        try:
            _rcport = int(_rcp) if _rcp is not None else int(rc.get("listen_port", 4533))
        except (TypeError, ValueError):
            _rcport = 4533
        self.lbl_rotctld.setText(f"{_rch}:{_rcport}")

        for lbl_attr, srv_attr, cfg_key, default_port in (
            ("lbl_gs232", "_gs232_server", "gs232_server", 4003),
            ("lbl_easycomm", "_easycomm_server", "easycomm_server", 4535),
            ("lbl_dcu1", "_dcu1_server", "dcu1_server", 4004),
        ):
            sec = self.cfg.get(cfg_key, {}) or {}
            srv = getattr(self, srv_attr, None)
            h = str(
                getattr(srv, "host", None) or sec.get("listen_host", "127.0.0.1") or "127.0.0.1"
            ).strip()
            p = getattr(srv, "port", None)
            try:
                port = int(p) if p is not None else int(sec.get("listen_port", default_port))
            except (TypeError, ValueError):
                port = default_port
            getattr(self, lbl_attr).setText(f"{h}:{port}")

        nr = self.cfg.get("n1mm_rotor", {}) or {}
        _n1h = str(nr.get("listen_host", "127.0.0.1") or "127.0.0.1").strip()
        try:
            _n1p = int(nr.get("listen_port", 12040))
        except (TypeError, ValueError):
            _n1p = 12040
        self.lbl_n1mm.setText(f"{_n1h}:{_n1p}")

        mws = self.cfg.get("map_webserver", {}) or {}
        _mwh = str(
            getattr(self._map_webserver, "host", None)
            or mws.get("listen_host", "0.0.0.0")
            or "0.0.0.0"
        ).strip()
        _mwp = getattr(self._map_webserver, "port", None)
        try:
            _mwport = int(_mwp) if _mwp is not None else int(mws.get("listen_port", 80))
        except (TypeError, ValueError):
            _mwport = 80
        self.lbl_map_web.setText(f"{_mwh}:{_mwport}")

        hl = self.cfg["hardware_link"]
        mode = str(hl.get("mode", "tcp") or "tcp").strip().lower()
        ip = str(hl.get("tcp_ip", "") or "")
        port = str(hl.get("tcp_port", "") or "")
        dual_links = False
        az_detail = ""
        el_detail = ""

        def _axis_status_detail(axis: str) -> str:
            from ..axis_link import (
                axis_com_port_from_cfg,
                axis_endpoint_from_cfg,
                axis_link_mode_from_cfg,
            )

            amode = axis_link_mode_from_cfg(self.cfg, axis)
            if amode == "com":
                return normalize_com_port(
                    axis_com_port_from_cfg(self.cfg, axis)
                    or str(hl.get("com_port", "") or "")
                ).upper()
            ah, ap = axis_endpoint_from_cfg(self.cfg, axis)
            if axis == "az":
                return f"{ah or ip}:{ap or port}"
            return f"{ah or ip}:{ap or port}"

        try:
            from ..axis_link import dual_axis_link_active

            az_detail = _axis_status_detail("az")
            el_detail = _axis_status_detail("el")
            dual_links = bool(
                dual_axis_link_active(self.cfg)
                and el_hw is not None
                and az_enabled
                and el_enabled
            )
        except Exception:
            if mode in ("tcp", "udp"):
                az_detail = f"{ip}:{port}"
                el_detail = az_detail
            else:
                az_detail = normalize_com_port(
                    str(hl.get("com_port", "") or "")
                ).upper()
                el_detail = az_detail
            dual_links = False

        # Sichtbarkeit: nur aktive Achsen; Dual-Link nur wenn AZ und EL aktiv.
        show_dual = bool(dual_links)
        show_az_row = bool(az_enabled)
        show_el_row = bool(el_enabled and (show_dual or not az_enabled))
        try:
            az_row = getattr(self, "_hw_az_row_w", None)
            if az_row is not None:
                az_row.setVisible(show_az_row)
            el_row = getattr(self, "_hw_el_row_w", None)
            if el_row is not None:
                el_row.setVisible(show_el_row)
            self._lbl_hw_az_tag.setVisible(show_dual)
            # Bei nur-EL: Tag „EL“ anzeigen, damit klar ist was verbunden ist.
            self._lbl_hw_el_tag.setVisible(show_el_row and (show_dual or not az_enabled))
        except Exception:
            pass

        def _hw_text(connected: bool, endpoint: str) -> str:
            if connected:
                return endpoint
            return f"{t('main.hw_disconnected')}  {endpoint}"

        if show_dual:
            self.lbl_hw.setText(_hw_text(hw_on, az_detail))
            self.lbl_hw_el.setText(_hw_text(el_on, el_detail))
        elif show_el_row and not show_az_row:
            # Nur EL aktiv → LED/Text der EL-Zeile, kein AZ-Offline
            self.lbl_hw.setText("")
            detail = el_detail if mode in ("tcp", "udp") else com_disp
            self.lbl_hw_el.setText(_hw_text(el_on, detail))
        else:
            self.lbl_hw_el.setText("")
            detail = az_detail if mode in ("tcp", "udp") else com_disp
            self.lbl_hw.setText(_hw_text(hw_on, detail) if show_az_row else "")

        try:
            self._lbl_srv_ucxlog_suffix.setText(
                self._udp_bind_status_text(
                    "udp_ucxlog_listen_host", "udp_ucxlog_port", "127.0.0.1", 12040
                )
            )
            self._lbl_srv_pst_udp_suffix.setText(
                self._udp_bind_status_text("udp_pst_listen_host", "udp_pst_port", "127.0.0.1", 12000)
            )
            self._lbl_srv_aswatch_suffix.setText(
                self._udp_bind_status_text(
                    "aswatch_udp_listen_host", "aswatch_udp_port", "127.0.0.1", 9872
                )
            )
        except Exception:
            pass

        self._update_axis_visibility()
        self._refresh_main_antenna_dropdown_labels_if_needed()
        wind_on = self._update_wind_visibility()
        if wind_on:
            self._maybe_weather_threshold_alerts()
        axis_vis = (bool(self.gb_az.isVisible()), bool(self.gb_el.isVisible()))
        size_changed = False
        if self._last_axis_vis != axis_vis:
            self._last_axis_vis = axis_vis
            size_changed = True
        if self._last_wind_vis != wind_on:
            self._last_wind_vis = wind_on
            size_changed = True
        _rb = self._active_rig_view()
        _rig_en = bool(_rb.get("enabled", False))
        _ham_cfg = (_rb.get("hamlib") or {}) if isinstance(_rb.get("hamlib"), dict) else {}
        _ham_ports = (
            MainWindow._hamlib_listener_ports_sorted(_ham_cfg)
            if _rig_en and bool(_ham_cfg.get("enabled", False))
            else []
        )
        _pst_serial_n = len(getattr(self, "_last_pst_serial_vis", ()) or ())
        rig_srv_vis = (
            _rig_en,
            _rig_en and bool((_rb.get("flrig") or {}).get("enabled", False)),
            _rig_en and bool((_rb.get("hamlib") or {}).get("enabled", False)),
            len(_ham_ports),
            _pst_serial_n,
        )
        if getattr(self, "_last_rig_srv_vis", None) != rig_srv_vis:
            self._last_rig_srv_vis = rig_srv_vis
            size_changed = True
        if size_changed:
            self._apply_fixed_mainwindow_size()
        if self.gb_az.isVisible():
            fill_axis_panel(
                self.az_fields,
                self.ctrl.az,
                offset_deg=antenna_offset_for_compass_slot(self.cfg, self.ctrl),
                is_az=True,
            )
            self._error_popup.maybe_show(self, "AZ", getattr(self.ctrl.az, "error_code", 0))
            self._warning_popup.maybe_show(self, "AZ", self.ctrl.az)
        if self.gb_el.isVisible():
            fill_axis_panel(self.el_fields, self.ctrl.el)
            self._error_popup.maybe_show(self, "EL", getattr(self.ctrl.el, "error_code", 0))
            self._warning_popup.maybe_show(self, "EL", self.ctrl.el)

        self._notify_pst_position()
        self._notify_pst_target()
        self._update_actions_locked_by_moving()
        self._update_drive_sync_ui()
        self._update_title_bar()

        if self._log_win.isVisible():
            self._log_win.refresh()
