"""Einstellungsfenster für Verbindung und UI-Optionen."""

from __future__ import annotations

import time

from PySide6.QtCore import (
    QEvent,
    QEventLoop,
    QMetaObject,
    QRegularExpression,
    QSize,
    Qt,
    QTimer,
    QUrl,
)
from PySide6.QtGui import (
    QColor,
    QCloseEvent,
    QDesktopServices,
    QFont,
    QGuiApplication,
    QHideEvent,
    QKeyEvent,
    QPalette,
    QRegularExpressionValidator,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QSystemTrayIcon,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..angle_utils import az_extended_range_active
from ..compass.statistic_compass_widget import compute_bin_min_max
from ..app_icon import get_app_icon
from ..command_catalog import command_specs, format_cmd_tooltip
from ..ports import list_serial_port_entries
from ..i18n import format_tooltip_html, load_lang, t, tt
from ..net_utils import ipv4_subnet_broadcast_default
from ..rotor_controller import SYNC_UI_NAK_PREFIX
from ..rig_bridge.manager import RigBridgeManager
from .settings_rig_bridge_tab import RigBridgeTab
from .settings_com0com_tab import Com0ComTab
from .settings_shortcuts_tab import ShortcutsTab
from .settings_weather_tab import WeatherThresholdsTab
from .settings_update_tab import UpdateTab
from .settings_network_tab import NetworkModulesTab
from .antenna_names_panel import (
    ANTENNA_NAME_MAX_LEN,
    ANTENNA_NAME_VALIDATOR_PATTERN,
    sanitize_antenna_name,
)
from .location_panel import LocationPanel
from .settings_controller_tab import ControllerHwTab
from .rotor_link_panel import RotorLinkPanel
from .led_widget import Led
from .ui_utils import px_to_dip


def _sync_got_ack_value(r: str | None) -> bool:
    """True nur bei gültigem ACK-Parameter (nicht Timeout None, nicht NAK-Präfix)."""
    if r is None:
        return False
    return not str(r).startswith(SYNC_UI_NAK_PREFIX)


def _sync_nak_notimpl(r: str | None) -> bool:
    """NAK mit NOTIMPL (optionale Befehle nicht in Firmware) — für LED als Bus-OK zählen."""
    if r is None or not str(r).startswith(SYNC_UI_NAK_PREFIX):
        return False
    return "NOTIMPL" in str(r).upper()


class _SettingsScrollArea(QScrollArea):
    """Scroll-Bereich ohne riesige minimumSizeHint vom Formular-Inhalt (Dialog-Höhe/Breite bleibt steuerbar)."""

    def minimumSizeHint(self) -> QSize:
        sh = super().minimumSizeHint()
        # QLabel-WordWrap und breite Button-Zeilen dürfen den Dialog nicht aufblasen.
        cap_w = px_to_dip(self, 200)
        cap_h = px_to_dip(self, 120)
        return QSize(min(sh.width(), cap_w), min(sh.height(), cap_h))

    def sizeHint(self) -> QSize:
        sh = super().sizeHint()
        cap_w = px_to_dip(self, 520)
        cap_h = px_to_dip(self, 560)
        return QSize(min(sh.width(), cap_w), min(sh.height(), cap_h))


class SettingsWindow(QDialog):
    """Einstellungen + Server/Hardware Buttons."""

    def __init__(
        self,
        cfg: dict,
        controller,
        pst_server,
        hw_client,
        save_cfg_cb,
        logbuf,
        after_apply_cb,
        rig_bridge_manager: RigBridgeManager | None = None,
        rebuild_ui_cb=None,
        map_window=None,
        pst_serial=None,
        udp_pst=None,
        pst_target_push=None,
        rotctld_server=None,
        gs232_server=None,
        easycomm_server=None,
        dcu1_server=None,
        n1mm_rotor=None,
        udp_ucxlog=None,
        map_webserver=None,
        switch_profile_cb=None,
        profiles_changed_cb=None,
        open_commissioning_cb=None,
        controller_remote_proxy=None,
        ctrl_hw=None,
        parent=None,
    ):
        super().__init__(parent)
        self.cfg = cfg
        self.ctrl = controller
        self.pst = pst_server
        self._udp_pst = udp_pst
        self._pst_target_push = pst_target_push
        self._rotctld_server = rotctld_server
        self._gs232_server = gs232_server
        self._easycomm_server = easycomm_server
        self._dcu1_server = dcu1_server
        self._n1mm_rotor = n1mm_rotor
        self._udp_ucxlog = udp_ucxlog
        self._map_webserver = map_webserver
        self.hw = hw_client
        self.ctrl_hw = ctrl_hw
        self._controller_remote_proxy = controller_remote_proxy
        self.save_cfg_cb = save_cfg_cb
        self.logbuf = logbuf
        self.after_apply_cb = after_apply_cb
        self.rig_bridge_manager = rig_bridge_manager
        self.rebuild_ui_cb = rebuild_ui_cb
        self._switch_profile_cb = switch_profile_cb
        self._profiles_changed_cb = profiles_changed_cb
        self._open_commissioning_cb = open_commissioning_cb
        self._map_window = map_window
        self.pst_serial = pst_serial
        self._antenna_giveup_done = False
        # Nur ein Controller-Bus-Load gleichzeitig (sonst verschachteln sich QEventLoops → doppelte TX)
        self._controller_load_busy = False
        self._controller_load_queued = False
        self._antenna_names_load_busy = False
        self._profile_list_busy = False

        self.setWindowTitle(t("settings.title"))
        self.setWindowFlag(Qt.WindowType.WindowMinimizeButtonHint, True)
        self.setWindowIcon(get_app_icon())
        # Breite fix; Mindesthöhe / Start-Höhe beim Öffnen: 680 Referenzpixel.
        self._settings_base_width_dip = 770
        self._settings_min_height_dip = 680
        self._settings_open_height_dip = 680
        self.setFixedWidth(px_to_dip(self, self._settings_base_width_dip))
        self.setMinimumHeight(px_to_dip(self, self._settings_min_height_dip))

        main = QVBoxLayout(self)

        gb_master_rotor = QGroupBox(t("settings.group_master_rotor_ids"))
        form_master_rotor = QFormLayout(gb_master_rotor)
        gb_bus_connection = QGroupBox(t("settings.group_bus_connection"))
        _vl_bus_connection = QVBoxLayout(gb_bus_connection)
        _vl_bus_connection.setContentsMargins(
            px_to_dip(self, 8),
            px_to_dip(self, 8),
            px_to_dip(self, 8),
            px_to_dip(self, 8),
        )
        gb_axes = QGroupBox(t("settings.group_axes"))
        form_axes = QFormLayout(gb_axes)
        gb_ui = QWidget()
        form_ui = QFormLayout(gb_ui)

        self.ed_listen_host = QLineEdit(cfg["pst_server"]["listen_host"])
        self.sp_listen_port_az = QSpinBox()
        self.sp_listen_port_az.setRange(1, 65535)
        self.sp_listen_port_az.setValue(int(cfg["pst_server"]["listen_port_az"]))
        self.sp_listen_port_el = QSpinBox()
        self.sp_listen_port_el.setRange(1, 65535)
        self.sp_listen_port_el.setValue(int(cfg["pst_server"]["listen_port_el"]))
        self.sp_master = QSpinBox()
        self.sp_master.setRange(0, 255)
        self.sp_master.setValue(int(cfg["rotor_bus"]["master_id"]))

        def _clamp_slave_id(v) -> int:
            try:
                x = int(v)
            except (TypeError, ValueError):
                x = 1
            return max(1, min(254, x))

        self.sp_slave_az = QSpinBox()
        self.sp_slave_az.setRange(1, 254)
        self.sp_slave_az.setValue(_clamp_slave_id(cfg["rotor_bus"]["slave_az"]))
        self.sp_slave_el = QSpinBox()
        self.sp_slave_el.setRange(1, 254)
        self.sp_slave_el.setValue(_clamp_slave_id(cfg["rotor_bus"]["slave_el"]))
        self.sp_master.setToolTip(tt("settings.tooltip_master_id"))
        self.sp_slave_az.setToolTip(tt("settings.tooltip_slave_az"))
        self.sp_slave_el.setToolTip(tt("settings.tooltip_slave_el"))
        form_master_rotor.addRow(t("settings.master_id"), self.sp_master)
        form_master_rotor.addRow(t("settings.slave_id_az"), self.sp_slave_az)
        form_master_rotor.addRow(t("settings.slave_id_el"), self.sp_slave_el)

        self.chk_pst_enabled = QCheckBox(t("settings.chk_pst_enabled"))
        self.chk_pst_enabled.setChecked(bool(cfg["pst_server"].get("enabled", False)))
        self.chk_pst_enabled.setToolTip(tt("settings.chk_pst_enabled_tooltip"))
        self.chk_pst_az_report_mod360 = QCheckBox(t("settings.chk_az_report_mod360"))
        self.chk_pst_az_report_mod360.setChecked(
            bool(cfg["pst_server"].get("az_report_mod360", False))
        )
        self.chk_pst_az_report_mod360.setToolTip(tt("settings.chk_az_report_mod360_tooltip"))
        self.ed_listen_host.setToolTip(tt("settings.pst_listen_host_tooltip"))
        self.sp_listen_port_az.setToolTip(tt("settings.pst_port_az_tooltip"))
        self.sp_listen_port_el.setToolTip(tt("settings.pst_port_el_tooltip"))
        _conn_ip_w = px_to_dip(self, 152)  # typ. IPv4-Feld +20 px ggü. 132
        self.ed_listen_host.setMinimumWidth(_conn_ip_w)
        w_spid_tcp_pst = QWidget()
        fl_spid_tcp_pst = QFormLayout(w_spid_tcp_pst)
        fl_spid_tcp_pst.setContentsMargins(0, 0, 0, 0)
        self._lbl_spid_emulation_info = QLabel(t("settings.spid_emulation_info"))
        self._lbl_spid_emulation_info.setWordWrap(True)
        fl_spid_tcp_pst.addRow(self._lbl_spid_emulation_info)
        fl_spid_tcp_pst.addRow(self.chk_pst_enabled)
        fl_spid_tcp_pst.addRow(self.chk_pst_az_report_mod360)
        fl_spid_tcp_pst.addRow(t("settings.pst_listen_host"), self.ed_listen_host)
        fl_spid_tcp_pst.addRow(t("settings.pst_port_az"), self.sp_listen_port_az)
        fl_spid_tcp_pst.addRow(t("settings.pst_port_el"), self.sp_listen_port_el)

        _pst_led_d = max(8, px_to_dip(self, 12))
        row_pst_tcp_status = QWidget()
        hl_pst_tcp = QHBoxLayout(row_pst_tcp_status)
        hl_pst_tcp.setContentsMargins(0, 0, 0, 0)
        hl_pst_tcp.setSpacing(8)
        hl_pst_tcp.addWidget(QLabel(t("rig.lbl_status")))
        self._led_pst_tcp_running = Led(_pst_led_d, self)
        self._led_pst_tcp_running.setToolTip(tt("settings.pst_tcp_led_running_tooltip"))
        hl_pst_tcp.addWidget(self._led_pst_tcp_running, 0, Qt.AlignmentFlag.AlignLeft)
        hl_pst_tcp.addSpacing(10)
        self._lbl_pst_tcp_bind = QLabel("")
        self._lbl_pst_tcp_bind.setWordWrap(True)
        hl_pst_tcp.addWidget(self._lbl_pst_tcp_bind, 1)
        hl_pst_tcp.addStretch(1)
        fl_spid_tcp_pst.addRow(row_pst_tcp_status)

        self._pst_tcp_status_timer = QTimer(self)
        self._pst_tcp_status_timer.setInterval(500)
        self._pst_tcp_status_timer.timeout.connect(self._tick_emulation_status)

        self._rotor_link_panel = RotorLinkPanel(
            cfg, self, ip_min_width=_conn_ip_w
        )
        _vl_bus_connection.addWidget(self._rotor_link_panel)
        # Aliase für bestehenden Settings-Code
        self.cb_hw_mode = self._rotor_link_panel.cb_hw_mode
        self.ed_hw_ip = self._rotor_link_panel.ed_hw_ip
        self.sp_hw_port = self._rotor_link_panel.sp_hw_port
        self.sp_hw_udp_bind_port = self._rotor_link_panel.sp_hw_udp_bind_port
        self.cb_hw_com = self._rotor_link_panel.cb_hw_com
        self.btn_com_refresh = self._rotor_link_panel.btn_com_refresh
        self._sync_bus_mode_rows = self._rotor_link_panel.sync_mode_rows

        self.chk_enable_az = QCheckBox(t("settings.chk_enable_az"))
        self.chk_enable_el = QCheckBox(t("settings.chk_enable_el"))
        self.chk_enable_az.setChecked(bool(cfg["rotor_bus"].get("enable_az", True)))
        self.chk_enable_el.setChecked(bool(cfg["rotor_bus"].get("enable_el", False)))
        if not self.chk_enable_az.isChecked() and not self.chk_enable_el.isChecked():
            self.chk_enable_az.setChecked(True)
        self.chk_enable_az.setToolTip(tt("settings.chk_enable_az_tooltip"))
        self.chk_enable_el.setToolTip(tt("settings.chk_enable_el_tooltip"))
        self.btn_set_enc_zero_az = QPushButton(t("settings.btn_set_enc_zero"))
        self.btn_set_enc_zero_az.setAutoDefault(False)
        self.btn_set_enc_zero_az.setDefault(False)
        self.btn_set_enc_zero_az.setToolTip(tt("settings.btn_set_enc_zero_tooltip"))
        self.btn_set_enc_zero_az.clicked.connect(self._on_set_enc_zero_az)
        self.btn_set_enc_zero_az.setVisible(False)
        _row_enable_az = QWidget()
        _lay_enable_az = QHBoxLayout(_row_enable_az)
        _lay_enable_az.setContentsMargins(0, 0, 0, 0)
        _lay_enable_az.setSpacing(8)
        _lay_enable_az.addWidget(self.chk_enable_az, 1)
        _lay_enable_az.addWidget(self.btn_set_enc_zero_az, 0)
        form_axes.addRow(_row_enable_az)

        form_axes.addRow(self.chk_enable_el)
        self.chk_enable_el.stateChanged.connect(lambda _s: self._on_enable_el_changed_for_rotor_type())

        self.chk_force_dark_mode = QCheckBox(t("settings.chk_dark_mode"))
        self.chk_force_dark_mode.setChecked(bool(cfg.get("ui", {}).get("force_dark_mode", True)))
        self.chk_force_dark_mode.setToolTip(tt("settings.chk_dark_mode_tooltip"))
        gb_display = QGroupBox(t("settings.group_display"))
        fl_display = QFormLayout(gb_display)
        fl_display.addRow(self.chk_force_dark_mode)

        _ui0 = cfg.get("ui", {})
        self.chk_minimize_to_tray = QCheckBox(t("settings.chk_minimize_to_tray"))
        self.chk_minimize_to_tray.setChecked(bool(_ui0.get("minimize_to_tray", False)))
        _tt_mt = tt("settings.chk_minimize_to_tray_tooltip")
        self.chk_minimize_to_tray.setToolTip(_tt_mt)
        _tray_ok = bool(QSystemTrayIcon.isSystemTrayAvailable())
        self.chk_minimize_to_tray.setEnabled(_tray_ok)
        if not _tray_ok:
            self.chk_minimize_to_tray.setToolTip(
                f"{_tt_mt}\n\n{t('settings.chk_minimize_to_tray_no_tray')}"
            )
        fl_display.addRow(self.chk_minimize_to_tray)

        _udp_ip_field_w = px_to_dip(self, 102)  # 82 + 20 px
        _udp_port_field_w = px_to_dip(self, 76 - 15)  # 61 px
        _udp_port_ucx_aswatch_w = px_to_dip(self, 100)  # UCXLog / AirScout / UDP-PST-Port (5 Ziffern)
        _udp_target_field_w = px_to_dip(self, 102)  # Ziel-IP wie Listen-IP (+20 px)
        # Checkbox-Spalte: Basisbreite minus gewünschten Linksschub (kein neg. margin – der clippt Beschriftung)
        _udp_chk_col_w = max(0, px_to_dip(self, 218) - px_to_dip(self, 130))

        def _asnearest_lbl_row(label_text: str) -> QLabel:
            w = QLabel(label_text)
            w.setWordWrap(True)
            w.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            w.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            return w

        self.chk_udp_ucxlog = QCheckBox(t("settings.chk_udp_ucxlog"))
        self.chk_udp_ucxlog.setToolTip(tt("settings.chk_udp_ucxlog_tooltip"))
        self.chk_udp_ucxlog.setChecked(bool(_ui0.get("udp_ucxlog_enabled", False)))
        self.ed_udp_ucxlog_listen = QLineEdit()
        self.ed_udp_ucxlog_listen.setText(str(_ui0.get("udp_ucxlog_listen_host", "127.0.0.1")))
        self.ed_udp_ucxlog_listen.setFixedWidth(_udp_ip_field_w)
        self.ed_udp_ucxlog_listen.setToolTip(tt("settings.ucxlog_udp_listen_tooltip"))
        self.sp_udp_ucxlog_port = QSpinBox()
        self.sp_udp_ucxlog_port.setRange(1, 65535)
        self.sp_udp_ucxlog_port.setValue(int(_ui0.get("udp_ucxlog_port", 12040)))
        self.sp_udp_ucxlog_port.setFixedWidth(_udp_port_ucx_aswatch_w)
        self.sp_udp_ucxlog_port.setToolTip(tt("settings.ucxlog_udp_port_tooltip"))

        self.chk_aswatch_udp = QCheckBox(t("settings.chk_aswatch_udp"))
        self.chk_aswatch_udp.setToolTip(tt("settings.chk_aswatch_udp_tooltip"))
        self.chk_aswatch_udp.setChecked(bool(_ui0.get("aswatch_udp_enabled", False)))
        self.ed_aswatch_udp_listen = QLineEdit()
        self.ed_aswatch_udp_listen.setText(str(_ui0.get("aswatch_udp_listen_host", "127.0.0.1")))
        self.ed_aswatch_udp_listen.setFixedWidth(_udp_ip_field_w)
        self.ed_aswatch_udp_listen.setToolTip(tt("settings.aswatch_udp_listen_tooltip"))
        self.sp_aswatch_udp_port = QSpinBox()
        self.sp_aswatch_udp_port.setRange(1, 65535)
        self.sp_aswatch_udp_port.setValue(int(_ui0.get("aswatch_udp_port", 9872)))
        self.sp_aswatch_udp_port.setFixedWidth(_udp_port_ucx_aswatch_w)
        self.sp_aswatch_udp_port.setToolTip(tt("settings.aswatch_udp_port_tooltip"))

        self.chk_aswatch_aircraft = QCheckBox(t("settings.chk_aswatch_aircraft"))
        self.chk_aswatch_aircraft.setToolTip(format_tooltip_html(t("settings.chk_aswatch_aircraft_tooltip")))
        self.chk_aswatch_aircraft.setChecked(bool(_ui0.get("aswatch_aircraft_enabled", True)))
        self.lbl_asnearest_min_score = _asnearest_lbl_row(t("settings.asnearest_min_score_label"))
        self.sp_asnearest_min_score = QSpinBox()
        self.sp_asnearest_min_score.setRange(0, 100)
        self.sp_asnearest_min_score.setValue(int(_ui0.get("asnearest_min_score", 45)))
        self.sp_asnearest_min_score.setToolTip(format_tooltip_html(t("settings.asnearest_min_score_tooltip")))
        self.lbl_asnearest_min_score.setToolTip(self.sp_asnearest_min_score.toolTip())
        self.sp_asnearest_min_score.setFixedWidth(_udp_port_field_w)
        self.lbl_asnearest_geom_min = _asnearest_lbl_row(t("settings.asnearest_geom_min_label"))
        self.sp_asnearest_geom_min = QSpinBox()
        self.sp_asnearest_geom_min.setRange(0, 100)
        self.sp_asnearest_geom_min.setValue(
            int(round(float(_ui0.get("asnearest_geom_factor_min", 0.20)) * 100.0))
        )
        self.sp_asnearest_geom_min.setToolTip(format_tooltip_html(t("settings.asnearest_geom_min_tooltip")))
        self.lbl_asnearest_geom_min.setToolTip(self.sp_asnearest_geom_min.toolTip())
        self.sp_asnearest_geom_min.setFixedWidth(_udp_port_field_w)
        self.lbl_asnearest_list_max_min = _asnearest_lbl_row(t("settings.asnearest_list_max_minutes_label"))
        self.sp_asnearest_list_max_min = QSpinBox()
        self.sp_asnearest_list_max_min.setRange(0, 999)
        self.sp_asnearest_list_max_min.setValue(
            max(0, int(_ui0.get("asnearest_list_max_minutes", 0)))
        )
        self.sp_asnearest_list_max_min.setToolTip(format_tooltip_html(t("settings.asnearest_list_max_minutes_tooltip")))
        self.lbl_asnearest_list_max_min.setToolTip(self.sp_asnearest_list_max_min.toolTip())
        self.sp_asnearest_list_max_min.setFixedWidth(_udp_port_field_w)
        self.lbl_asnearest_list_max_rows = _asnearest_lbl_row(t("settings.asnearest_list_max_rows_label"))
        self.sp_asnearest_list_max_rows = QSpinBox()
        self.sp_asnearest_list_max_rows.setRange(1, 500)
        self.sp_asnearest_list_max_rows.setValue(int(_ui0.get("asnearest_list_max_rows", 20)))
        self.sp_asnearest_list_max_rows.setToolTip(format_tooltip_html(t("settings.asnearest_list_max_rows_tooltip")))
        self.lbl_asnearest_list_max_rows.setToolTip(self.sp_asnearest_list_max_rows.toolTip())
        self.sp_asnearest_list_max_rows.setFixedWidth(_udp_port_field_w)

        self.chk_map_aswatch_only_asnearest_list = QCheckBox(
            t("settings.map_aswatch_only_asnearest_list")
        )
        self.chk_map_aswatch_only_asnearest_list.setChecked(
            bool(_ui0.get("map_aswatch_only_asnearest_list", False))
        )
        self.chk_map_aswatch_only_asnearest_list.setToolTip(
            format_tooltip_html(t("settings.map_aswatch_only_asnearest_list_tooltip"))
        )
        self.chk_map_aswatch_cluster = QCheckBox(t("settings.map_aswatch_cluster_enabled"))
        self.chk_map_aswatch_cluster.setChecked(bool(_ui0.get("map_aswatch_cluster_enabled", True)))
        self.chk_map_aswatch_cluster.setToolTip(
            format_tooltip_html(t("settings.map_aswatch_cluster_tooltip"))
        )

        self.chk_udp_pst = QCheckBox(t("settings.chk_udp_pst"))
        self.chk_udp_pst.setToolTip(tt("settings.chk_udp_pst_tooltip"))
        self.chk_udp_pst.setChecked(bool(_ui0.get("udp_pst_enabled", False)))
        self.chk_udp_pst_az_report_mod360 = QCheckBox(t("settings.chk_az_report_mod360"))
        self.chk_udp_pst_az_report_mod360.setChecked(
            bool(_ui0.get("udp_pst_az_report_mod360", False))
        )
        self.chk_udp_pst_az_report_mod360.setToolTip(
            tt("settings.chk_az_report_mod360_tooltip")
        )
        self.ed_udp_pst_listen = QLineEdit()
        self.ed_udp_pst_listen.setText(str(_ui0.get("udp_pst_listen_host", "127.0.0.1")))
        self.ed_udp_pst_listen.setFixedWidth(_udp_ip_field_w)
        self.ed_udp_pst_listen.setToolTip(tt("settings.udp_pst_listen_tooltip"))
        self.sp_udp_pst_port = QSpinBox()
        self.sp_udp_pst_port.setRange(1, 65534)
        self.sp_udp_pst_port.setValue(int(_ui0.get("udp_pst_port", 12000)))
        self.sp_udp_pst_port.setFixedWidth(_udp_port_ucx_aswatch_w)
        self.sp_udp_pst_port.setToolTip(tt("settings.udp_pst_port_tooltip"))
        self.ed_udp_pst_send_host = QLineEdit()
        _pst_auto_host = ipv4_subnet_broadcast_default()
        _pst_saved = str(_ui0.get("udp_pst_send_host", "")).strip()
        self.ed_udp_pst_send_host.setText(_pst_saved if _pst_saved else _pst_auto_host)
        self.ed_udp_pst_send_host.setPlaceholderText(_pst_auto_host)
        self.ed_udp_pst_send_host.setFixedWidth(_udp_target_field_w)
        self.ed_udp_pst_send_host.setToolTip(tt("settings.udp_pst_send_host_tooltip"))

        # Ausgehender Ziel-Push an PstRotator (Soll-Zeiger) — laeuft parallel zum SPID-TCP-Server
        self.chk_pst_target_push = QCheckBox(t("settings.chk_pst_target_push"))
        self.chk_pst_target_push.setToolTip(tt("settings.chk_pst_target_push_tooltip"))
        self.chk_pst_target_push.setChecked(bool(_ui0.get("pst_target_push_enabled", False)))
        self.ed_pst_target_push_host = QLineEdit()
        self.ed_pst_target_push_host.setText(str(_ui0.get("pst_target_push_host", "127.0.0.1")))
        self.ed_pst_target_push_host.setFixedWidth(_udp_ip_field_w)
        self.ed_pst_target_push_host.setToolTip(tt("settings.pst_target_push_host_tooltip"))
        self.sp_pst_target_push_port = QSpinBox()
        self.sp_pst_target_push_port.setRange(1, 65535)
        self.sp_pst_target_push_port.setValue(int(_ui0.get("pst_target_push_port", 12000)))
        self.sp_pst_target_push_port.setFixedWidth(_udp_port_ucx_aswatch_w)
        self.sp_pst_target_push_port.setToolTip(tt("settings.pst_target_push_port_tooltip"))
        _tp_base = fl_spid_tcp_pst.rowCount() - 1  # vor der Status-Zeile einfuegen
        if _tp_base < 0:
            _tp_base = 0
        fl_spid_tcp_pst.insertRow(_tp_base, self.chk_pst_target_push)
        fl_spid_tcp_pst.insertRow(
            _tp_base + 1, t("settings.pst_target_push_host"), self.ed_pst_target_push_host
        )
        fl_spid_tcp_pst.insertRow(
            _tp_base + 2, t("settings.pst_target_push_port"), self.sp_pst_target_push_port
        )
        self.chk_pst_target_push.stateChanged.connect(self._on_pst_target_push_toggled)

        _lbl_ip = t("settings.udp_listen_ip_label")
        _lbl_port = t("settings.udp_listen_port_label")
        _lbl_tgt = t("settings.udp_pst_target_short_label")

        def _asn_full_row(lbl: QLabel, sp: QSpinBox) -> QWidget:
            """Eine Zeile: Beschriftung links (wie Checkbox-Zeilen), Wert rechts."""
            row = QWidget()
            lay = QHBoxLayout(row)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(12)
            lay.addWidget(lbl, 1)
            lay.addWidget(sp, 0, Qt.AlignmentFlag.AlignRight)
            return row

        grid_ext_udp = QGridLayout()
        grid_ext_udp.setContentsMargins(0, 0, 0, 0)
        grid_ext_udp.setHorizontalSpacing(8)
        grid_ext_udp.setVerticalSpacing(6)
        grid_ext_udp.setColumnMinimumWidth(0, _udp_chk_col_w)

        grid_ext_udp.addWidget(self.chk_udp_ucxlog, 0, 0, alignment=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        grid_ext_udp.addWidget(QLabel(_lbl_ip), 0, 1, alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        grid_ext_udp.addWidget(self.ed_udp_ucxlog_listen, 0, 2, alignment=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        grid_ext_udp.addWidget(QLabel(_lbl_port), 0, 3, alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        grid_ext_udp.addWidget(self.sp_udp_ucxlog_port, 0, 4, alignment=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        udp_ext_block_w = QWidget()
        udp_ext_block_w.setLayout(grid_ext_udp)

        grid_map_airscout = QGridLayout()
        grid_map_airscout.setContentsMargins(0, 0, 0, 0)
        grid_map_airscout.setHorizontalSpacing(8)
        grid_map_airscout.setVerticalSpacing(6)
        grid_map_airscout.setColumnMinimumWidth(0, _udp_chk_col_w)

        grid_map_airscout.addWidget(self.chk_aswatch_udp, 0, 0, alignment=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        grid_map_airscout.addWidget(QLabel(_lbl_ip), 0, 1, alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        grid_map_airscout.addWidget(self.ed_aswatch_udp_listen, 0, 2, alignment=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        grid_map_airscout.addWidget(QLabel(_lbl_port), 0, 3, alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        grid_map_airscout.addWidget(self.sp_aswatch_udp_port, 0, 4, alignment=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        grid_map_airscout.addWidget(
            self.chk_aswatch_aircraft,
            1,
            0,
            1,
            5,
            alignment=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        )

        grid_map_airscout.addWidget(_asn_full_row(self.lbl_asnearest_min_score, self.sp_asnearest_min_score), 2, 0, 1, 5)
        grid_map_airscout.addWidget(_asn_full_row(self.lbl_asnearest_geom_min, self.sp_asnearest_geom_min), 3, 0, 1, 5)
        grid_map_airscout.addWidget(_asn_full_row(self.lbl_asnearest_list_max_min, self.sp_asnearest_list_max_min), 4, 0, 1, 5)
        grid_map_airscout.addWidget(_asn_full_row(self.lbl_asnearest_list_max_rows, self.sp_asnearest_list_max_rows), 5, 0, 1, 5)
        grid_map_airscout.addWidget(
            self.chk_map_aswatch_only_asnearest_list,
            6,
            0,
            1,
            5,
            alignment=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        )
        grid_map_airscout.addWidget(
            self.chk_map_aswatch_cluster,
            7,
            0,
            1,
            5,
            alignment=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        )

        map_airscout_block_w = QWidget()
        map_airscout_block_w.setLayout(grid_map_airscout)

        gb_external_programs = QGroupBox(t("settings.group_external_programs"))
        _vl_ext_box = QVBoxLayout(gb_external_programs)
        _vl_ext_box.addWidget(udp_ext_block_w)

        gb_map_airscout = QGroupBox(t("settings.group_map_airscout"))
        _vl_map_as = QVBoxLayout(gb_map_airscout)
        _vl_map_as.addWidget(map_airscout_block_w)

        grid_pst = QGridLayout()
        grid_pst.setContentsMargins(0, 0, 0, 0)
        grid_pst.setHorizontalSpacing(8)
        grid_pst.setVerticalSpacing(6)
        grid_pst.setColumnMinimumWidth(0, _udp_chk_col_w)
        # PST: Checkbox über zwei Zeilen; Ziel-IP eine Zeile unter Listen-IP (unter „IP:“)
        grid_pst.addWidget(self.chk_udp_pst, 0, 0, 2, 1, alignment=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        grid_pst.addWidget(QLabel(_lbl_ip), 0, 1, alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        grid_pst.addWidget(self.ed_udp_pst_listen, 0, 2, alignment=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        grid_pst.addWidget(QLabel(_lbl_port), 0, 3, alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        grid_pst.addWidget(self.sp_udp_pst_port, 0, 4, alignment=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        grid_pst.addWidget(QLabel(_lbl_tgt), 1, 1, alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        grid_pst.addWidget(self.ed_udp_pst_send_host, 1, 2, alignment=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        grid_pst.addWidget(
            self.chk_udp_pst_az_report_mod360,
            2,
            0,
            1,
            5,
            alignment=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        )

        udp_pst_block_w = QWidget()
        udp_pst_block_w.setLayout(grid_pst)

        row_udp_pst_status = QWidget()
        hl_udp_pst = QHBoxLayout(row_udp_pst_status)
        hl_udp_pst.setContentsMargins(0, 0, 0, 0)
        hl_udp_pst.setSpacing(8)
        hl_udp_pst.addWidget(QLabel(t("rig.lbl_status")))
        self._led_udp_pst_running = Led(_pst_led_d, self)
        self._led_udp_pst_running.setToolTip(tt("settings.udp_pst_led_running_tooltip"))
        hl_udp_pst.addWidget(self._led_udp_pst_running, 0, Qt.AlignmentFlag.AlignLeft)
        hl_udp_pst.addSpacing(10)
        self._lbl_udp_pst_bind = QLabel("")
        self._lbl_udp_pst_bind.setWordWrap(True)
        hl_udp_pst.addWidget(self._lbl_udp_pst_bind, 1)
        hl_udp_pst.addStretch(1)

        # --- Hamlib rotctld-Server (TCP) ---------------------------------------
        _rc_cfg = self.cfg.get("rotctld_server", {}) or {}
        self._lbl_rotctld_info = QLabel(t("settings.rotctld_info"))
        self._lbl_rotctld_info.setWordWrap(True)
        self.chk_rotctld_enabled = QCheckBox(t("settings.chk_rotctld_enabled"))
        self.chk_rotctld_enabled.setChecked(bool(_rc_cfg.get("enabled", False)))
        self.chk_rotctld_enabled.setToolTip(tt("settings.chk_rotctld_enabled_tooltip"))
        self.chk_rotctld_az_report_mod360 = QCheckBox(t("settings.chk_az_report_mod360"))
        self.chk_rotctld_az_report_mod360.setChecked(
            bool(_rc_cfg.get("az_report_mod360", False))
        )
        self.chk_rotctld_az_report_mod360.setToolTip(
            tt("settings.chk_az_report_mod360_tooltip")
        )
        self.ed_rotctld_host = QLineEdit(str(_rc_cfg.get("listen_host", "127.0.0.1")))
        self.ed_rotctld_host.setMinimumWidth(_conn_ip_w)
        self.ed_rotctld_host.setToolTip(tt("settings.rotctld_listen_host_tooltip"))
        self.sp_rotctld_port = QSpinBox()
        self.sp_rotctld_port.setRange(1, 65535)
        self.sp_rotctld_port.setValue(int(_rc_cfg.get("listen_port", 4533)))
        self.sp_rotctld_port.setToolTip(tt("settings.rotctld_port_tooltip"))

        w_rotctld = QWidget()
        fl_rotctld = QFormLayout(w_rotctld)
        fl_rotctld.setContentsMargins(0, 0, 0, 0)
        fl_rotctld.addRow(self._lbl_rotctld_info)
        fl_rotctld.addRow(self.chk_rotctld_enabled)
        fl_rotctld.addRow(self.chk_rotctld_az_report_mod360)
        fl_rotctld.addRow(t("settings.rotctld_listen_host"), self.ed_rotctld_host)
        fl_rotctld.addRow(t("settings.rotctld_port"), self.sp_rotctld_port)

        row_rotctld_status = QWidget()
        hl_rotctld = QHBoxLayout(row_rotctld_status)
        hl_rotctld.setContentsMargins(0, 0, 0, 0)
        hl_rotctld.setSpacing(8)
        hl_rotctld.addWidget(QLabel(t("rig.lbl_status")))
        self._led_rotctld_running = Led(_pst_led_d, self)
        self._led_rotctld_running.setToolTip(tt("settings.rotctld_led_running_tooltip"))
        hl_rotctld.addWidget(self._led_rotctld_running, 0, Qt.AlignmentFlag.AlignLeft)
        hl_rotctld.addSpacing(10)
        self._lbl_rotctld_bind = QLabel("")
        self._lbl_rotctld_bind.setWordWrap(True)
        hl_rotctld.addWidget(self._lbl_rotctld_bind, 1)
        hl_rotctld.addStretch(1)
        fl_rotctld.addRow(row_rotctld_status)

        self.chk_rotctld_enabled.stateChanged.connect(self._on_rotctld_toggled)

        # Zwei getrennte Gruppenrahmen: SPID-BIG-RAS (TCP, Yaesu-kompatibel) und
        # PST-Rotator (UDP). Beide sind Emulationen unterschiedlicher Protokolle
        # und schliessen sich weiterhin gegenseitig aus (siehe Handler unten).
        gb_spid_emulation = QGroupBox(t("settings.group_spid_emulation"))
        _vl_spid_box = QVBoxLayout(gb_spid_emulation)
        _vl_spid_box.addWidget(w_spid_tcp_pst)

        gb_udp_pst_emulation = QGroupBox(t("settings.group_udp_pst_emulation"))
        _vl_pst_box = QVBoxLayout(gb_udp_pst_emulation)
        self._lbl_udp_pst_emulation_info = QLabel(t("settings.udp_pst_emulation_info"))
        self._lbl_udp_pst_emulation_info.setWordWrap(True)
        _vl_pst_box.addWidget(self._lbl_udp_pst_emulation_info)
        _vl_pst_box.addWidget(udp_pst_block_w)
        _vl_pst_box.addWidget(row_udp_pst_status)

        gb_rotctld_emulation = QGroupBox(t("settings.group_rotctld_server"))
        _vl_rotctld_box = QVBoxLayout(gb_rotctld_emulation)
        _vl_rotctld_box.addWidget(w_rotctld)

        gb_gs232_emulation = self._build_proto_tcp_group(
            cfg_key="gs232_server",
            prefix="gs232",
            group_key="settings.group_gs232_server",
            info_key="settings.gs232_info",
            enabled_key="settings.chk_gs232_enabled",
            enabled_tt="settings.chk_gs232_enabled_tooltip",
            host_tt="settings.gs232_listen_host_tooltip",
            port_label_key="settings.gs232_port",
            port_tt="settings.gs232_port_tooltip",
            led_tt="settings.gs232_led_running_tooltip",
            default_port=4003,
            ip_w=_conn_ip_w,
            led_d=_pst_led_d,
            on_toggled=self._on_gs232_toggled,
        )
        gb_easycomm_emulation = self._build_proto_tcp_group(
            cfg_key="easycomm_server",
            prefix="easycomm",
            group_key="settings.group_easycomm_server",
            info_key="settings.easycomm_info",
            enabled_key="settings.chk_easycomm_enabled",
            enabled_tt="settings.chk_easycomm_enabled_tooltip",
            host_tt="settings.easycomm_listen_host_tooltip",
            port_label_key="settings.easycomm_port",
            port_tt="settings.easycomm_port_tooltip",
            led_tt="settings.easycomm_led_running_tooltip",
            default_port=4535,
            ip_w=_conn_ip_w,
            led_d=_pst_led_d,
            on_toggled=self._on_easycomm_toggled,
        )
        gb_dcu1_emulation = self._build_proto_tcp_group(
            cfg_key="dcu1_server",
            prefix="dcu1",
            group_key="settings.group_dcu1_server",
            info_key="settings.dcu1_info",
            enabled_key="settings.chk_dcu1_enabled",
            enabled_tt="settings.chk_dcu1_enabled_tooltip",
            host_tt="settings.dcu1_listen_host_tooltip",
            port_label_key="settings.dcu1_port",
            port_tt="settings.dcu1_port_tooltip",
            led_tt="settings.dcu1_led_running_tooltip",
            default_port=4004,
            ip_w=_conn_ip_w,
            led_d=_pst_led_d,
            on_toggled=self._on_dcu1_toggled,
        )

        # --- N1MM Rotor UDP ---------------------------------------------------
        _n1_cfg = self.cfg.get("n1mm_rotor", {}) or {}
        self._lbl_n1mm_info = QLabel(t("settings.n1mm_info"))
        self._lbl_n1mm_info.setWordWrap(True)
        self.chk_n1mm_enabled = QCheckBox(t("settings.chk_n1mm_enabled"))
        self.chk_n1mm_enabled.setChecked(bool(_n1_cfg.get("enabled", False)))
        self.chk_n1mm_enabled.setToolTip(tt("settings.chk_n1mm_enabled_tooltip"))
        self.chk_n1mm_az_report_mod360 = QCheckBox(t("settings.chk_az_report_mod360"))
        self.chk_n1mm_az_report_mod360.setChecked(bool(_n1_cfg.get("az_report_mod360", False)))
        self.chk_n1mm_az_report_mod360.setToolTip(tt("settings.chk_az_report_mod360_tooltip"))
        self.ed_n1mm_listen_host = QLineEdit(str(_n1_cfg.get("listen_host", "127.0.0.1")))
        self.ed_n1mm_listen_host.setMinimumWidth(_conn_ip_w)
        self.ed_n1mm_listen_host.setToolTip(tt("settings.n1mm_listen_host_tooltip"))
        self.sp_n1mm_listen_port = QSpinBox()
        self.sp_n1mm_listen_port.setRange(1, 65535)
        self.sp_n1mm_listen_port.setValue(int(_n1_cfg.get("listen_port", 12040)))
        self.sp_n1mm_listen_port.setToolTip(tt("settings.n1mm_listen_port_tooltip"))
        self.ed_n1mm_broadcast_host = QLineEdit(str(_n1_cfg.get("broadcast_host", "127.0.0.1")))
        self.ed_n1mm_broadcast_host.setMinimumWidth(_conn_ip_w)
        self.ed_n1mm_broadcast_host.setToolTip(tt("settings.n1mm_broadcast_host_tooltip"))
        self.sp_n1mm_broadcast_port = QSpinBox()
        self.sp_n1mm_broadcast_port.setRange(1, 65535)
        self.sp_n1mm_broadcast_port.setValue(int(_n1_cfg.get("broadcast_port", 13010)))
        self.sp_n1mm_broadcast_port.setToolTip(tt("settings.n1mm_broadcast_port_tooltip"))
        self.ed_n1mm_rotor_name = QLineEdit(str(_n1_cfg.get("rotor_name", "") or ""))
        self.ed_n1mm_rotor_name.setToolTip(tt("settings.n1mm_rotor_name_tooltip"))
        w_n1mm = QWidget()
        fl_n1mm = QFormLayout(w_n1mm)
        fl_n1mm.setContentsMargins(0, 0, 0, 0)
        fl_n1mm.addRow(self._lbl_n1mm_info)
        fl_n1mm.addRow(self.chk_n1mm_enabled)
        fl_n1mm.addRow(self.chk_n1mm_az_report_mod360)
        fl_n1mm.addRow(t("settings.n1mm_listen_host"), self.ed_n1mm_listen_host)
        fl_n1mm.addRow(t("settings.n1mm_listen_port"), self.sp_n1mm_listen_port)
        fl_n1mm.addRow(t("settings.n1mm_broadcast_host"), self.ed_n1mm_broadcast_host)
        fl_n1mm.addRow(t("settings.n1mm_broadcast_port"), self.sp_n1mm_broadcast_port)
        fl_n1mm.addRow(t("settings.n1mm_rotor_name"), self.ed_n1mm_rotor_name)
        row_n1mm_status = QWidget()
        hl_n1mm = QHBoxLayout(row_n1mm_status)
        hl_n1mm.setContentsMargins(0, 0, 0, 0)
        hl_n1mm.setSpacing(8)
        hl_n1mm.addWidget(QLabel(t("rig.lbl_status")))
        self._led_n1mm_running = Led(_pst_led_d, self)
        self._led_n1mm_running.setToolTip(tt("settings.n1mm_led_running_tooltip"))
        hl_n1mm.addWidget(self._led_n1mm_running, 0, Qt.AlignmentFlag.AlignLeft)
        hl_n1mm.addSpacing(10)
        self._lbl_n1mm_bind = QLabel("")
        self._lbl_n1mm_bind.setWordWrap(True)
        hl_n1mm.addWidget(self._lbl_n1mm_bind, 1)
        hl_n1mm.addStretch(1)
        fl_n1mm.addRow(row_n1mm_status)
        gb_n1mm_emulation = QGroupBox(t("settings.group_n1mm_rotor"))
        _vl_n1mm_box = QVBoxLayout(gb_n1mm_emulation)
        _vl_n1mm_box.addWidget(w_n1mm)
        self.chk_n1mm_enabled.stateChanged.connect(self._on_n1mm_toggled)
        self.chk_udp_ucxlog.stateChanged.connect(self._on_ucxlog_vs_n1mm_toggled)

        pg_links = QWidget()
        vl_links = QVBoxLayout(pg_links)
        vl_links.setContentsMargins(0, 0, 0, 0)
        vl_links.setSpacing(10)
        vl_links.addWidget(gb_master_rotor)
        vl_links.addWidget(gb_bus_connection)
        vl_links.addWidget(gb_axes)
        vl_links.addStretch(1)

        # Globaler „Kürzerer Weg“ für alle Emulationsprotokolle
        self.chk_az_shortest_path = QCheckBox(t("settings.chk_az_shortest_path"))
        self.chk_az_shortest_path.setChecked(bool(_ui0.get("az_shortest_path", False)))
        self.chk_az_shortest_path.setToolTip(tt("settings.chk_az_shortest_path_tooltip"))
        self._lbl_az_shortest_intro = QLabel(t("settings.az_shortest_path_intro"))
        self._lbl_az_shortest_intro.setWordWrap(True)
        self._gb_az_shortest = QGroupBox(t("settings.group_az_shortest_path"))
        _vl_az_short = QVBoxLayout(self._gb_az_shortest)
        _vl_az_short.addWidget(self._lbl_az_shortest_intro)
        _vl_az_short.addWidget(self.chk_az_shortest_path)

        pg_rotor_emulation = QWidget()
        vl_rotor_emu = QVBoxLayout(pg_rotor_emulation)
        vl_rotor_emu.setContentsMargins(0, 0, 0, 0)
        vl_rotor_emu.setSpacing(10)
        vl_rotor_emu.addWidget(gb_spid_emulation)
        vl_rotor_emu.addWidget(gb_udp_pst_emulation)
        vl_rotor_emu.addWidget(gb_rotctld_emulation)
        vl_rotor_emu.addWidget(gb_gs232_emulation)
        vl_rotor_emu.addWidget(gb_easycomm_emulation)
        vl_rotor_emu.addWidget(gb_dcu1_emulation)
        vl_rotor_emu.addWidget(gb_n1mm_emulation)
        vl_rotor_emu.addStretch(1)

        # SPID BIG-RAS (TCP) und UDP PST-Rotator schließen sich aus; beide aus ist erlaubt.
        if self.chk_pst_enabled.isChecked() and self.chk_udp_pst.isChecked():
            self.chk_udp_pst.setChecked(False)
        # N1MM und UcxLog teilen Port 12040 — nicht gleichzeitig aktiv.
        if self.chk_n1mm_enabled.isChecked() and self.chk_udp_ucxlog.isChecked():
            self.chk_n1mm_enabled.setChecked(False)
        self.chk_pst_enabled.stateChanged.connect(self._on_pst_tcp_emulation_toggled)
        self.chk_udp_pst.stateChanged.connect(self._on_udp_pst_emulation_toggled)
        self.chk_az_shortest_path.stateChanged.connect(self._update_az_overlap_checkboxes_ui)

        def _sync_aswatch_aircraft_row():
            en = self.chk_aswatch_udp.isChecked()
            self.chk_map_aswatch_only_asnearest_list.setEnabled(en)
            self.chk_map_aswatch_cluster.setEnabled(en)
            self.chk_aswatch_aircraft.setEnabled(en)
            self.lbl_asnearest_min_score.setEnabled(en and self.chk_aswatch_aircraft.isChecked())
            self.sp_asnearest_min_score.setEnabled(en and self.chk_aswatch_aircraft.isChecked())
            self.lbl_asnearest_geom_min.setEnabled(en and self.chk_aswatch_aircraft.isChecked())
            self.sp_asnearest_geom_min.setEnabled(en and self.chk_aswatch_aircraft.isChecked())
            self.lbl_asnearest_list_max_min.setEnabled(en and self.chk_aswatch_aircraft.isChecked())
            self.sp_asnearest_list_max_min.setEnabled(en and self.chk_aswatch_aircraft.isChecked())
            self.lbl_asnearest_list_max_rows.setEnabled(en and self.chk_aswatch_aircraft.isChecked())
            self.sp_asnearest_list_max_rows.setEnabled(en and self.chk_aswatch_aircraft.isChecked())
            # OM-Radar-Einstellungen nur sichtbar, wenn AirScout/KST aktiv ist
            gb_om = getattr(self, "_gb_compass_om", None)
            if gb_om is not None:
                gb_om.setVisible(en)

        self.chk_aswatch_udp.stateChanged.connect(lambda _=None: _sync_aswatch_aircraft_row())
        self.chk_aswatch_aircraft.stateChanged.connect(lambda _=None: _sync_aswatch_aircraft_row())
        _sync_aswatch_aircraft_row()

        _all_cmd_spec = {s.name.upper(): s for s in command_specs()}
        _spec_setcal = _all_cmd_spec.get("SETCAL")
        _spec_clrstat = _all_cmd_spec.get("CLRSTAT")
        _spec_delcal = _all_cmd_spec.get("DELCAL")
        _spec_getcalvalid = _all_cmd_spec.get("GETCALVALID")
        _spec_getcalstate = _all_cmd_spec.get("GETCALSTATE")

        self.btn_cal_start = QPushButton(t("cmd.btn_start_cal"))
        self.btn_cal_start.setAutoDefault(False)
        self.btn_cal_start.setDefault(False)
        self.btn_cal_del = QPushButton(t("settings.cal_btn_reset_ref"))
        self.btn_cal_del.setAutoDefault(False)
        self.btn_cal_del.setDefault(False)
        self.btn_cal_reset = QPushButton(t("settings.cal_btn_reset_log"))
        self.btn_cal_reset.setAutoDefault(False)
        self.btn_cal_reset.setDefault(False)
        if _spec_setcal:
            self.btn_cal_start.setToolTip(format_cmd_tooltip(_spec_setcal))
        if _spec_delcal:
            self.btn_cal_del.setToolTip(format_cmd_tooltip(_spec_delcal))
        if _spec_clrstat:
            self.btn_cal_reset.setToolTip(format_cmd_tooltip(_spec_clrstat))

        _ui_hm = cfg.get("ui", {})

        pg_stats = QWidget()
        vl_st = QVBoxLayout(pg_stats)
        _st_pad = px_to_dip(self, 5)
        vl_st.setContentsMargins(_st_pad, _st_pad, _st_pad, _st_pad)
        vl_st.setSpacing(10)
        self._lbl_strom_cal_intro = QLabel(t("settings.strom_cal_intro"))
        self._lbl_strom_cal_intro.setWordWrap(True)
        vl_st.addWidget(self._lbl_strom_cal_intro)

        self.gb_strom_limits = QGroupBox(t("settings.strom_limits_group"))
        fl_strom_lim = QFormLayout(self.gb_strom_limits)
        self._lbl_strom_limits_intro = QLabel(t("settings.strom_limits_intro"))
        self._lbl_strom_limits_intro.setWordWrap(True)
        fl_strom_lim.addRow(self._lbl_strom_limits_intro)
        self.sp_iwarn_az = QSpinBox()
        self.sp_iwarn_az.setRange(100, 10000)
        self.sp_iwarn_az.setSingleStep(50)
        self.sp_iwarn_az.setSuffix(" mA")
        self.sp_iwarn_az.setValue(2500)
        self.sp_iwarn_az.setToolTip(tt("settings.strom_iwarn_tooltip"))
        self._lbl_iwarn_az = QLabel(t("settings.strom_iwarn_az"))
        fl_strom_lim.addRow(self._lbl_iwarn_az, self.sp_iwarn_az)
        self.sp_imax_az = QSpinBox()
        self.sp_imax_az.setRange(100, 10000)
        self.sp_imax_az.setSingleStep(50)
        self.sp_imax_az.setSuffix(" mA")
        self.sp_imax_az.setValue(3500)
        self.sp_imax_az.setToolTip(tt("settings.strom_imax_tooltip"))
        self._lbl_imax_az = QLabel(t("settings.strom_imax_az"))
        fl_strom_lim.addRow(self._lbl_imax_az, self.sp_imax_az)
        self.sp_iwarn_el = QSpinBox()
        self.sp_iwarn_el.setRange(100, 10000)
        self.sp_iwarn_el.setSingleStep(50)
        self.sp_iwarn_el.setSuffix(" mA")
        self.sp_iwarn_el.setValue(2500)
        self.sp_iwarn_el.setToolTip(tt("settings.strom_iwarn_tooltip"))
        self._lbl_iwarn_el = QLabel(t("settings.strom_iwarn_el"))
        fl_strom_lim.addRow(self._lbl_iwarn_el, self.sp_iwarn_el)
        self.sp_imax_el = QSpinBox()
        self.sp_imax_el.setRange(100, 10000)
        self.sp_imax_el.setSingleStep(50)
        self.sp_imax_el.setSuffix(" mA")
        self.sp_imax_el.setValue(3500)
        self.sp_imax_el.setToolTip(tt("settings.strom_imax_tooltip"))
        self._lbl_imax_el = QLabel(t("settings.strom_imax_el"))
        fl_strom_lim.addRow(self._lbl_imax_el, self.sp_imax_el)
        vl_st.addWidget(self.gb_strom_limits)
        self._snapshot_iwarn_az: int | None = None
        self._snapshot_imax_az: int | None = None
        self._snapshot_iwarn_el: int | None = None
        self._snapshot_imax_el: int | None = None

        self.gb_strom_cal = QGroupBox(t("settings.cal_label"))
        # Gleiches Layout wie Last-Heatmap-Gruppen (Standard-QGroupBox, kein Sonder-Stylesheet).
        fl_strom_cal = QFormLayout(self.gb_strom_cal)
        self.btn_cal_help = QPushButton(t("settings.stats_help_btn"))
        self.btn_cal_help.setAutoDefault(False)
        self.btn_cal_help.setDefault(False)
        self.btn_cal_help.setToolTip(tt("settings.stats_help_title"))
        self.btn_cal_help.clicked.connect(self._show_stats_calibration_help)
        # Sichtbarer Kreis wie Controller-LED (12×12 dip, radius 6): Led malt mit 1px-Inset kleiner.
        _led_cal_d = px_to_dip(self, 12) + px_to_dip(self, 2)
        self._led_cal_valid = Led(diameter=max(8, _led_cal_d))
        if _spec_getcalvalid:
            self._led_cal_valid.setToolTip(format_cmd_tooltip(_spec_getcalvalid))
        cal_btns = QHBoxLayout()
        cal_btns.setContentsMargins(0, 0, 0, 0)
        cal_btns.addWidget(self.btn_cal_start)
        cal_btns.addWidget(self.btn_cal_del)
        cal_btns.addWidget(self.btn_cal_reset)
        cal_btns.addWidget(self.btn_cal_help)
        cal_btns.addStretch(1)
        cal_btns.addWidget(self._led_cal_valid, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        _w_cal_btns = QWidget()
        _w_cal_btns.setLayout(cal_btns)
        fl_strom_cal.addRow(_w_cal_btns)
        self._pb_cal = QProgressBar()
        self._pb_cal.setRange(0, 100)
        self._pb_cal.setValue(0)
        self._pb_cal.setVisible(False)
        self._pb_cal.setTextVisible(True)
        self._pb_cal.setFormat("%p%")
        self._pb_cal.setMinimumHeight(px_to_dip(self, 14))
        if _spec_getcalstate:
            self._pb_cal.setToolTip(format_cmd_tooltip(_spec_getcalstate))
        fl_strom_cal.addRow(self._pb_cal)
        vl_st.addWidget(self.gb_strom_cal)

        _stats_field_w = px_to_dip(self, 100)

        def _hm_spin(val: int) -> QSpinBox:
            sp = QSpinBox()
            sp.setRange(0, 65535)
            sp.setValue(int(val))
            sp.setMaximumWidth(_stats_field_w)
            return sp

        gb_hm_az = QGroupBox(t("settings.stats_heatmap_group_az"))
        fl_hm_az = QFormLayout(gb_hm_az)
        self.chk_heatmap_custom_az = QCheckBox(t("settings.stats_heatmap_custom"))
        self.chk_heatmap_custom_az.setChecked(bool(_ui_hm.get("heatmap_custom_az", False)))
        fl_hm_az.addRow(self.chk_heatmap_custom_az)
        self.sp_thr_blue_az = _hm_spin(int(_ui_hm.get("heatmap_thr_blue_az", 0)))
        self.sp_norm_min_az = _hm_spin(int(_ui_hm.get("heatmap_norm_min_az", 0)))
        self.sp_norm_max_az = _hm_spin(int(_ui_hm.get("heatmap_norm_max_az", 0)))
        self.sp_thr_red_az = _hm_spin(int(_ui_hm.get("heatmap_thr_red_az", 0)))
        self.sp_thr_blue_az.setToolTip(tt("settings.stats_heatmap_thr_blue_tooltip"))
        self.sp_norm_min_az.setToolTip(tt("settings.stats_heatmap_norm_tooltip"))
        self.sp_norm_max_az.setToolTip(tt("settings.stats_heatmap_norm_tooltip"))
        self.sp_thr_red_az.setToolTip(tt("settings.stats_heatmap_thr_red_tooltip"))
        fl_hm_az.addRow(t("settings.stats_heatmap_thr_blue"), self.sp_thr_blue_az)
        fl_hm_az.addRow(t("settings.stats_heatmap_norm_min"), self.sp_norm_min_az)
        fl_hm_az.addRow(t("settings.stats_heatmap_norm_max"), self.sp_norm_max_az)
        fl_hm_az.addRow(t("settings.stats_heatmap_thr_red"), self.sp_thr_red_az)
        self.btn_apply_cal_az = QPushButton(t("settings.stats_apply_from_cal"))
        self.btn_apply_cal_az.setToolTip(tt("settings.stats_apply_from_cal_tooltip"))
        fl_hm_az.addRow(self.btn_apply_cal_az)
        vl_st.addWidget(gb_hm_az)

        self.gb_strom_cal_el = QGroupBox(t("settings.cal_label_el"))
        fl_strom_cal_el = QFormLayout(self.gb_strom_cal_el)
        self.btn_cal_start_el = QPushButton(t("cmd.btn_start_cal"))
        self.btn_cal_start_el.setAutoDefault(False)
        self.btn_cal_start_el.setDefault(False)
        self.btn_cal_del_el = QPushButton(t("settings.cal_btn_reset_ref"))
        self.btn_cal_del_el.setAutoDefault(False)
        self.btn_cal_del_el.setDefault(False)
        self.btn_cal_reset_el = QPushButton(t("settings.cal_btn_reset_log"))
        self.btn_cal_reset_el.setAutoDefault(False)
        self.btn_cal_reset_el.setDefault(False)
        if _spec_setcal:
            self.btn_cal_start_el.setToolTip(format_cmd_tooltip(_spec_setcal))
        if _spec_delcal:
            self.btn_cal_del_el.setToolTip(format_cmd_tooltip(_spec_delcal))
        if _spec_clrstat:
            self.btn_cal_reset_el.setToolTip(format_cmd_tooltip(_spec_clrstat))
        self.btn_cal_help_el = QPushButton(t("settings.stats_help_btn"))
        self.btn_cal_help_el.setAutoDefault(False)
        self.btn_cal_help_el.setDefault(False)
        self.btn_cal_help_el.setToolTip(tt("settings.stats_help_title"))
        self.btn_cal_help_el.clicked.connect(self._show_stats_calibration_help)
        self._led_cal_valid_el = Led(diameter=max(8, _led_cal_d))
        if _spec_getcalvalid:
            self._led_cal_valid_el.setToolTip(format_cmd_tooltip(_spec_getcalvalid))
        cal_btns_el = QHBoxLayout()
        cal_btns_el.setContentsMargins(0, 0, 0, 0)
        cal_btns_el.addWidget(self.btn_cal_start_el)
        cal_btns_el.addWidget(self.btn_cal_del_el)
        cal_btns_el.addWidget(self.btn_cal_reset_el)
        cal_btns_el.addWidget(self.btn_cal_help_el)
        cal_btns_el.addStretch(1)
        cal_btns_el.addWidget(
            self._led_cal_valid_el, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        _w_cal_btns_el = QWidget()
        _w_cal_btns_el.setLayout(cal_btns_el)
        fl_strom_cal_el.addRow(_w_cal_btns_el)
        self._pb_cal_el = QProgressBar()
        self._pb_cal_el.setRange(0, 100)
        self._pb_cal_el.setValue(0)
        self._pb_cal_el.setVisible(False)
        self._pb_cal_el.setTextVisible(True)
        self._pb_cal_el.setFormat("%p%")
        self._pb_cal_el.setMinimumHeight(px_to_dip(self, 14))
        if _spec_getcalstate:
            self._pb_cal_el.setToolTip(format_cmd_tooltip(_spec_getcalstate))
        fl_strom_cal_el.addRow(self._pb_cal_el)
        vl_st.addWidget(self.gb_strom_cal_el)

        self.gb_hm_el = QGroupBox(t("settings.stats_heatmap_group_el"))
        fl_hm_el = QFormLayout(self.gb_hm_el)
        self.chk_heatmap_custom_el = QCheckBox(t("settings.stats_heatmap_custom"))
        self.chk_heatmap_custom_el.setChecked(bool(_ui_hm.get("heatmap_custom_el", False)))
        fl_hm_el.addRow(self.chk_heatmap_custom_el)
        self.sp_thr_blue_el = _hm_spin(int(_ui_hm.get("heatmap_thr_blue_el", 0)))
        self.sp_norm_min_el = _hm_spin(int(_ui_hm.get("heatmap_norm_min_el", 0)))
        self.sp_norm_max_el = _hm_spin(int(_ui_hm.get("heatmap_norm_max_el", 0)))
        self.sp_thr_red_el = _hm_spin(int(_ui_hm.get("heatmap_thr_red_el", 0)))
        self.sp_thr_blue_el.setToolTip(tt("settings.stats_heatmap_thr_blue_tooltip"))
        self.sp_norm_min_el.setToolTip(tt("settings.stats_heatmap_norm_tooltip"))
        self.sp_norm_max_el.setToolTip(tt("settings.stats_heatmap_norm_tooltip"))
        self.sp_thr_red_el.setToolTip(tt("settings.stats_heatmap_thr_red_tooltip"))
        fl_hm_el.addRow(t("settings.stats_heatmap_thr_blue"), self.sp_thr_blue_el)
        fl_hm_el.addRow(t("settings.stats_heatmap_norm_min"), self.sp_norm_min_el)
        fl_hm_el.addRow(t("settings.stats_heatmap_norm_max"), self.sp_norm_max_el)
        fl_hm_el.addRow(t("settings.stats_heatmap_thr_red"), self.sp_thr_red_el)
        self.btn_apply_cal_el = QPushButton(t("settings.stats_apply_from_cal"))
        self.btn_apply_cal_el.setToolTip(tt("settings.stats_apply_from_cal_tooltip"))
        fl_hm_el.addRow(self.btn_apply_cal_el)
        vl_st.addWidget(self.gb_hm_el)
        vl_st.addStretch(1)

        _chw = cfg.setdefault("controller_hw", {})
        _ui_names = cfg.setdefault("ui", {})
        _antenna_names_cfg = list(
            _ui_names.get(
                "antenna_names",
                [t("settings.antenna_1"), t("settings.antenna_2"), t("settings.antenna_3")],
            )
        )
        while len(_antenna_names_cfg) < 3:
            _antenna_names_cfg.append(f"Antenne {len(_antenna_names_cfg) + 1}")

        # Gemeinsames Controller-Widget (auch Inbetriebnahme-Wizard)
        self._controller_tab = ControllerHwTab(cfg, self)
        self._controller_tab.install_aliases_on(self)
        self._controller_tab.enabled_toggled.connect(self._on_hw_controller_toggled)
        self._controller_tab.usb_remote_toggled.connect(self._on_cont_usb_remote_toggled)
        self._controller_tab.web_toggled.connect(self._on_cont_web_toggled)
        self._controller_tab.setconidf_requested.connect(self._on_broadcast_setconidf)
        self._controller_tab.brightness_released.connect(
            lambda _v: self._on_conled_brightness_released()
        )
        self.chk_cont_wind_anemo.toggled.connect(self._update_wind_dir_display_row_visibility)
        self.sl_cont_display_brightness.valueChanged.connect(
            self._on_conled_brightness_value_changed
        )
        pg_controller = self._controller_tab
        self._apply_controller_enabled_ui()

        self.cb_wind_dir_display = QComboBox()
        self.cb_wind_dir_display.addItem(t("settings.wind_dir_from"), "from")
        self.cb_wind_dir_display.addItem(t("settings.wind_dir_to"), "to")
        wd_mode = str(cfg.get("ui", {}).get("wind_dir_display", "to") or "to").strip().lower()
        if wd_mode not in ("from", "to"):
            wd_mode = "to"
        idx = self.cb_wind_dir_display.findData(wd_mode)
        if idx < 0:
            idx = 1
        self.cb_wind_dir_display.setCurrentIndex(idx)
        self._lbl_wind_dir_display = QLabel(t("settings.wind_dir_display"))
        self._lbl_wind_dir_display.setToolTip(tt("settings.wind_dir_display_tooltip"))
        self.cb_wind_dir_display.setToolTip(tt("settings.wind_dir_display_tooltip"))
        self._gb_wind_dir_display = QGroupBox(t("settings.group_wind_dir_display"))
        _fl_wind_dir = QFormLayout(self._gb_wind_dir_display)
        _fl_wind_dir.addRow(self._lbl_wind_dir_display, self.cb_wind_dir_display)
        self._update_wind_dir_display_row_visibility()

        self.cb_language = QComboBox()
        self.cb_language.addItem("Deutsch", "de")
        self.cb_language.addItem("English", "en")
        cur_lang = str(cfg.get("ui", {}).get("language", "de") or "de").strip().lower()
        lang_idx = self.cb_language.findData(cur_lang)
        if lang_idx >= 0:
            self.cb_language.setCurrentIndex(lang_idx)
        self.cb_language.setToolTip(tt("settings.language_label_tooltip"))
        fl_display.addRow(t("settings.language_label"), self.cb_language)
        form_ui.addRow(gb_display)

        self._location_panel = LocationPanel(cfg, self)
        self._location_panel.install_aliases_on(self)
        form_ui.addRow(self._location_panel)

        gb_park = QGroupBox(t("settings.group_park_position"))
        self._gb_park = gb_park
        fl_park = QFormLayout(gb_park)
        self.chk_ask_park_on_exit = QCheckBox(t("settings.chk_ask_park_on_exit"))
        self.chk_ask_park_on_exit.setChecked(bool(_ui0.get("ask_park_on_exit", False)))
        self.chk_ask_park_on_exit.setToolTip(tt("settings.chk_ask_park_on_exit_tooltip"))
        fl_park.addRow(self.chk_ask_park_on_exit)
        self.sp_park_az = QDoubleSpinBox()
        self.sp_park_az.setRange(0.0, 720.0)
        self.sp_park_az.setDecimals(1)
        self.sp_park_az.setSingleStep(0.1)
        self.sp_park_az.setSuffix(" °")
        self.sp_park_az.setToolTip(tt("settings.park_az_tooltip"))
        self._lbl_park_az = QLabel(t("settings.park_az"))
        fl_park.addRow(self._lbl_park_az, self.sp_park_az)
        self.sp_park_el = QDoubleSpinBox()
        self.sp_park_el.setRange(0.0, 180.0)
        self.sp_park_el.setDecimals(1)
        self.sp_park_el.setSingleStep(0.1)
        self.sp_park_el.setSuffix(" °")
        self.sp_park_el.setToolTip(tt("settings.park_el_tooltip"))
        self._lbl_park_el = QLabel(t("settings.park_el"))
        fl_park.addRow(self._lbl_park_el, self.sp_park_el)
        self._snapshot_home_az: float | None = None
        self._snapshot_home_el: float | None = None
        self._park_home_suppress = False
        form_ui.addRow(gb_park)
        form_ui.addRow(self._gb_az_shortest)
        # --- Linke Spalte: Verbindung ---
        antenna_names = _antenna_names_cfg

        def _antenna_row(
            title: str,
            name_text: str,
            sp_off: QSpinBox,
            sp_angle: QSpinBox,
            sp_range: QSpinBox,
            chk_dipole: QCheckBox,
        ) -> tuple[QWidget, QLineEdit]:
            """Titel über dem Namen; dann Name; darunter Versatz/Öffnung/Reichweite."""
            lbl_title = QLabel(title)
            _f = QFont(lbl_title.font())
            _f.setBold(True)
            lbl_title.setFont(_f)
            name_ed = QLineEdit(self._sanitize_controller_name(name_text))
            name_ed.setMaxLength(ANTENNA_NAME_MAX_LEN)
            name_ed.setValidator(
                QRegularExpressionValidator(
                    QRegularExpression(ANTENNA_NAME_VALIDATOR_PATTERN)
                )
            )
            name_ed.setMinimumWidth(120)
            sp_off.setRange(0, 360)
            sp_off.setValue(0)
            sp_off.setMinimumWidth(50)
            sp_off.setMaximumWidth(64)
            sp_angle.setRange(0, 360)
            sp_angle.setValue(0)
            sp_angle.setMinimumWidth(50)
            sp_angle.setMaximumWidth(64)
            sp_range.setRange(0, 99999)
            sp_range.setValue(100)
            sp_range.setSuffix(" km")
            # Bis 4 Stellen + Suffix — war bei 60px abgeschnitten
            sp_range.setMinimumWidth(px_to_dip(self, 98))
            lbl_rng = QLabel(t("settings.antenna_range_label"))
            lbl_rng.setToolTip(tt("settings.tooltip_antenna_range"))
            row_vals = QHBoxLayout()
            row_vals.setSpacing(8)
            row_vals.setContentsMargins(0, 0, 0, 0)
            row_vals.addWidget(QLabel(t("settings.antenna_offset_unit")))
            row_vals.addWidget(sp_off)
            row_vals.addWidget(QLabel(t("settings.antenna_angle_unit")))
            row_vals.addWidget(sp_angle)
            row_vals.addWidget(lbl_rng)
            row_vals.addWidget(sp_range)
            chk_dipole.setText(t("settings.antenna_dipole_label"))
            chk_dipole.setToolTip(tt("settings.tooltip_antenna_dipole"))
            row_vals.addWidget(chk_dipole)
            row_vals.addStretch(1)
            row_name = QHBoxLayout()
            row_name.setContentsMargins(0, 0, 0, 0)
            row_name.addWidget(name_ed, 1)
            outer = QVBoxLayout()
            outer.setContentsMargins(0, 0, 0, 0)
            outer.setSpacing(6)
            outer.addWidget(lbl_title)
            outer.addLayout(row_name)
            outer.addLayout(row_vals)
            w = QWidget()
            w.setLayout(outer)
            return w, name_ed

        self.gb_antenna_az = QGroupBox(t("settings.group_antenna_config"))
        form_az = QFormLayout(self.gb_antenna_az)
        form_az.setHorizontalSpacing(10)
        form_az.setVerticalSpacing(8)
        _row_ant_bus = QWidget()
        _lay_ant_bus = QHBoxLayout(_row_ant_bus)
        _lay_ant_bus.setContentsMargins(0, 0, 0, 0)
        _lay_ant_bus.setSpacing(px_to_dip(self, 8))
        self._lbl_antenna_names_led = QLabel()
        self._lbl_antenna_names_led.setObjectName("antennaNamesReadLed")
        self._lbl_antenna_names_led.setToolTip(tt("settings.antenna_names_led_tooltip"))
        _led_ant = px_to_dip(self, 12)
        self._lbl_antenna_names_led.setFixedSize(_led_ant, _led_ant)
        self._set_antenna_names_led_ok(False)
        _lay_ant_bus.addWidget(self._lbl_antenna_names_led, 0, Qt.AlignmentFlag.AlignVCenter)
        self._lbl_antenna_names_wait = QLabel(t("settings.antenna_names_wait"))
        self._lbl_antenna_names_wait.setVisible(False)
        self._lbl_antenna_names_wait.setToolTip(tt("settings.antenna_names_wait_tooltip"))
        _lay_ant_bus.addWidget(self._lbl_antenna_names_wait, 0, Qt.AlignmentFlag.AlignVCenter)
        _lay_ant_bus.addStretch(1)
        form_az.addRow(t("settings.antenna_names_bus_row"), _row_ant_bus)
        self.sp_az_antoff_1 = QSpinBox()
        self.sp_az_antoff_2 = QSpinBox()
        self.sp_az_antoff_3 = QSpinBox()
        self.sp_az_angle_1 = QSpinBox()
        self.sp_az_angle_2 = QSpinBox()
        self.sp_az_angle_3 = QSpinBox()
        self.sp_az_range_1 = QSpinBox()
        self.sp_az_range_2 = QSpinBox()
        self.sp_az_range_3 = QSpinBox()
        self.chk_az_dipole_1 = QCheckBox()
        self.chk_az_dipole_2 = QCheckBox()
        self.chk_az_dipole_3 = QCheckBox()
        w1, self.ed_antenna_name_1 = _antenna_row(
            t("settings.antenna_1"),
            antenna_names[0],
            self.sp_az_antoff_1,
            self.sp_az_angle_1,
            self.sp_az_range_1,
            self.chk_az_dipole_1,
        )
        w2, self.ed_antenna_name_2 = _antenna_row(
            t("settings.antenna_2"),
            antenna_names[1],
            self.sp_az_antoff_2,
            self.sp_az_angle_2,
            self.sp_az_range_2,
            self.chk_az_dipole_2,
        )
        w3, self.ed_antenna_name_3 = _antenna_row(
            t("settings.antenna_3"),
            antenna_names[2],
            self.sp_az_antoff_3,
            self.sp_az_angle_3,
            self.sp_az_range_3,
            self.chk_az_dipole_3,
        )
        _tt_an = tt("settings.tooltip_antenna_name")
        _tt_off = tt("settings.tooltip_antenna_offset")
        _tt_ang = tt("settings.tooltip_antenna_angle")
        _tt_rng = tt("settings.tooltip_antenna_range")
        for ed in (self.ed_antenna_name_1, self.ed_antenna_name_2, self.ed_antenna_name_3):
            ed.setToolTip(_tt_an)
        for sp in (self.sp_az_antoff_1, self.sp_az_antoff_2, self.sp_az_antoff_3):
            sp.setToolTip(_tt_off)
        for sp in (self.sp_az_angle_1, self.sp_az_angle_2, self.sp_az_angle_3):
            sp.setToolTip(_tt_ang)
        for sp in (self.sp_az_range_1, self.sp_az_range_2, self.sp_az_range_3):
            sp.setToolTip(_tt_rng)
        for chk in (self.chk_az_dipole_1, self.chk_az_dipole_2, self.chk_az_dipole_3):
            chk.setToolTip(tt("settings.tooltip_antenna_dipole"))
        form_az.addRow(w1)
        form_az.addRow(w2)
        form_az.addRow(w3)
        self.gb_antenna_misc = QGroupBox(t("settings.group_antenna_misc"))
        form_az_misc = QFormLayout(self.gb_antenna_misc)
        form_az_misc.setHorizontalSpacing(10)
        form_az_misc.setVerticalSpacing(8)
        self.sp_antenna_height = QDoubleSpinBox()
        self.sp_antenna_height.setRange(0.0, 9999.0)
        self.sp_antenna_height.setDecimals(1)
        self.sp_antenna_height.setSingleStep(0.5)
        self.sp_antenna_height.setValue(float(cfg.get("ui", {}).get("antenna_height_m", 0.0)))
        self.sp_antenna_height.setSuffix(" m")
        self.sp_antenna_height.setToolTip(tt("settings.antenna_height_tooltip"))
        form_az_misc.addRow(t("settings.antenna_height"), self.sp_antenna_height)
        self._snapshot_mast_height: float | None = None
        self.chk_cont_antenna_realign = QCheckBox(t("settings.antenna_realign_on_switch"))
        self.chk_cont_antenna_realign.setChecked(bool(_chw.get("antenna_realign_on_switch", False)))
        self.chk_cont_antenna_realign.setToolTip(tt("settings.antenna_realign_on_switch_tooltip"))
        form_az_misc.addRow(self.chk_cont_antenna_realign)
        # Initial aus Config (Fallback wenn Rotor noch nicht geantwortet)
        for i, sp in enumerate([self.sp_az_antoff_1, self.sp_az_antoff_2, self.sp_az_antoff_3]):
            try:
                offs = cfg.get("ui", {}).get("antenna_offsets_az", [0, 0, 0])
                if i < len(offs):
                    sp.setValue(int(round(float(offs[i]))))
            except Exception:
                pass
        for i, sp in enumerate([self.sp_az_angle_1, self.sp_az_angle_2, self.sp_az_angle_3]):
            try:
                angles = cfg.get("ui", {}).get("antenna_angles_az", [0, 0, 0])
                if i < len(angles):
                    sp.setValue(int(round(float(angles[i]))))
            except Exception:
                pass
        for i, sp in enumerate([self.sp_az_range_1, self.sp_az_range_2, self.sp_az_range_3]):
            try:
                ranges = cfg.get("ui", {}).get("antenna_ranges_az", [100, 100, 100])
                if i < len(ranges):
                    sp.setValue(int(round(float(ranges[i]))))
            except Exception:
                pass
        for i, chk in enumerate([self.chk_az_dipole_1, self.chk_az_dipole_2, self.chk_az_dipole_3]):
            try:
                dipoles = cfg.get("ui", {}).get("antenna_dipoles_az", [False, False, False])
                if i < len(dipoles):
                    chk.setChecked(bool(dipoles[i]))
            except Exception:
                pass

        self._antenna_offset_spinboxes_az = [
            self.sp_az_antoff_1,
            self.sp_az_antoff_2,
            self.sp_az_antoff_3,
        ]
        self._antenna_angle_spinboxes_az = [
            self.sp_az_angle_1,
            self.sp_az_angle_2,
            self.sp_az_angle_3,
        ]
        self._antenna_range_spinboxes_az = [
            self.sp_az_range_1,
            self.sp_az_range_2,
            self.sp_az_range_3,
        ]
        self._antenna_dipole_checkboxes_az = [
            self.chk_az_dipole_1,
            self.chk_az_dipole_2,
            self.chk_az_dipole_3,
        ]
        self._antenna_name_edits_az = [
            self.ed_antenna_name_1,
            self.ed_antenna_name_2,
            self.ed_antenna_name_3,
        ]
        self._wire_antenna_name_sync()

        def _scroll_page(inner: QWidget) -> QScrollArea:
            inner.setMinimumWidth(0)
            inner.setSizePolicy(
                QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.Preferred,
            )
            sc = _SettingsScrollArea()
            sc.setWidgetResizable(True)
            sc.setFrameShape(QFrame.Shape.NoFrame)
            sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            sc.setWidget(inner)
            sc.setSizePolicy(
                QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.Preferred,
            )
            return sc

        _om_sectors = int(cfg.get("ui", {}).get("compass_om_radar_sectors", 20))
        _om_sectors = max(10, min(100, _om_sectors))
        _dwell_sec = int(cfg.get("ui", {}).get("compass_dwell_sectors", 20))
        _dwell_sec = max(10, min(100, _dwell_sec))
        try:
            _dwell_min = float(cfg.get("ui", {}).get("compass_dwell_full_minutes", 5.0))
        except (TypeError, ValueError):
            _dwell_min = 5.0
        _dwell_min = max(0.05, min(240.0, _dwell_min))
        self.chk_compass_antenna_overlay = QCheckBox(t("settings.compass_antenna_overlay"))
        self.chk_compass_antenna_overlay.setToolTip(tt("settings.compass_antenna_overlay_tooltip"))
        self.chk_compass_antenna_overlay.setChecked(
            bool(cfg.get("ui", {}).get("compass_antenna_overlay", True))
        )
        gb_compass_om = QGroupBox(t("settings.compass_om_radar_group"))
        fl_compass_om = QFormLayout(gb_compass_om)
        self.sp_compass_om_sectors = QSpinBox()
        self.sp_compass_om_sectors.setRange(10, 100)
        self.sp_compass_om_sectors.setValue(_om_sectors)
        self.sp_compass_om_sectors.setToolTip(tt("settings.compass_om_radar_sectors_tooltip"))
        fl_compass_om.addRow(t("settings.compass_om_radar_sectors"), self.sp_compass_om_sectors)
        self._gb_compass_om = gb_compass_om
        gb_compass_om.setVisible(bool(self.chk_aswatch_udp.isChecked()))
        gb_compass_dwell = QGroupBox(t("settings.compass_dwell_group"))
        fl_compass_dwell = QFormLayout(gb_compass_dwell)
        self.sp_compass_dwell_sectors = QSpinBox()
        self.sp_compass_dwell_sectors.setRange(10, 100)
        self.sp_compass_dwell_sectors.setValue(_dwell_sec)
        self.sp_compass_dwell_sectors.setToolTip(tt("settings.compass_dwell_sectors_tooltip"))
        fl_compass_dwell.addRow(t("settings.compass_dwell_sectors"), self.sp_compass_dwell_sectors)
        self.sp_compass_dwell_minutes = QDoubleSpinBox()
        self.sp_compass_dwell_minutes.setRange(0.1, 240.0)
        self.sp_compass_dwell_minutes.setDecimals(1)
        self.sp_compass_dwell_minutes.setSingleStep(0.5)
        self.sp_compass_dwell_minutes.setValue(_dwell_min)
        self.sp_compass_dwell_minutes.setToolTip(tt("settings.compass_dwell_minutes_tooltip"))
        fl_compass_dwell.addRow(t("settings.compass_dwell_minutes"), self.sp_compass_dwell_minutes)

        pg_ui = QWidget()
        vl_ui = QVBoxLayout(pg_ui)
        vl_ui.setContentsMargins(0, 0, 0, 0)
        vl_ui.setSpacing(10)
        vl_ui.addWidget(gb_ui)
        vl_ui.addWidget(self.chk_compass_antenna_overlay)
        vl_ui.addWidget(gb_compass_om)
        vl_ui.addWidget(gb_compass_dwell)
        vl_ui.addWidget(self._gb_wind_dir_display)
        vl_ui.addStretch(1)

        pg_ant = QWidget()
        vl_ant = QVBoxLayout(pg_ant)
        vl_ant.setContentsMargins(0, 0, 0, 0)
        vl_ant.setSpacing(10)
        vl_ant.addWidget(self.gb_antenna_az)
        vl_ant.addWidget(self.gb_antenna_misc)
        vl_ant.addStretch(1)

        # --- Webserver (Gruppe im Tab Protokolle) -------------------------------
        _mws_cfg = self.cfg.get("map_webserver", {}) or {}
        self._lbl_map_webserver_info = QLabel(t("settings.map_webserver_info"))
        self._lbl_map_webserver_info.setWordWrap(True)
        self.chk_map_webserver_enabled = QCheckBox(t("settings.chk_map_webserver_enabled"))
        self.chk_map_webserver_enabled.setChecked(bool(_mws_cfg.get("enabled", False)))
        self.chk_map_webserver_enabled.setToolTip(tt("settings.chk_map_webserver_enabled_tooltip"))
        self.ed_map_webserver_host = QLineEdit(
            str(_mws_cfg.get("listen_host", "0.0.0.0") or "0.0.0.0")
        )
        self.ed_map_webserver_host.setMinimumWidth(_conn_ip_w)
        self.ed_map_webserver_host.setToolTip(tt("settings.map_webserver_listen_host_tooltip"))
        self.sp_map_webserver_port = QSpinBox()
        self.sp_map_webserver_port.setRange(1, 65535)
        try:
            _mws_port = int(_mws_cfg.get("listen_port", 80))
        except Exception:
            _mws_port = 80
        self.sp_map_webserver_port.setValue(max(1, min(65535, _mws_port)))
        self.sp_map_webserver_port.setToolTip(tt("settings.map_webserver_port_tooltip"))
        self.ed_map_webserver_password = QLineEdit(
            str(_mws_cfg.get("password", "rotor") or "")
        )
        self.ed_map_webserver_password.setEchoMode(QLineEdit.EchoMode.Password)
        self.ed_map_webserver_password.setPlaceholderText(
            t("settings.map_webserver_password_placeholder")
        )
        self.ed_map_webserver_password.setMinimumWidth(_conn_ip_w)
        self.ed_map_webserver_password.setToolTip(tt("settings.map_webserver_password_tooltip"))
        self.chk_map_webserver_ssl = QCheckBox(t("settings.chk_map_webserver_ssl"))
        self.chk_map_webserver_ssl.setChecked(bool(_mws_cfg.get("ssl_enabled", False)))
        self.chk_map_webserver_ssl.setToolTip(tt("settings.chk_map_webserver_ssl_tooltip"))
        w_map_ws = QWidget()
        fl_map_ws = QFormLayout(w_map_ws)
        fl_map_ws.setContentsMargins(0, 0, 0, 0)
        fl_map_ws.addRow(self._lbl_map_webserver_info)
        fl_map_ws.addRow(self.chk_map_webserver_enabled)
        fl_map_ws.addRow(t("settings.map_webserver_listen_host"), self.ed_map_webserver_host)
        fl_map_ws.addRow(t("settings.map_webserver_port"), self.sp_map_webserver_port)
        fl_map_ws.addRow(
            t("settings.map_webserver_password"), self.ed_map_webserver_password
        )
        fl_map_ws.addRow(self.chk_map_webserver_ssl)
        row_map_ws_status = QWidget()
        hl_map_ws = QHBoxLayout(row_map_ws_status)
        hl_map_ws.setContentsMargins(0, 0, 0, 0)
        hl_map_ws.setSpacing(8)
        hl_map_ws.addWidget(QLabel(t("rig.lbl_status")))
        self._led_map_webserver_running = Led(_pst_led_d, self)
        self._led_map_webserver_running.setToolTip(tt("settings.map_webserver_led_running_tooltip"))
        hl_map_ws.addWidget(self._led_map_webserver_running, 0, Qt.AlignmentFlag.AlignLeft)
        hl_map_ws.addSpacing(10)
        self._lbl_map_webserver_bind = QLabel("")
        self._lbl_map_webserver_bind.setWordWrap(True)
        hl_map_ws.addWidget(self._lbl_map_webserver_bind, 1)
        hl_map_ws.addStretch(1)
        fl_map_ws.addRow(row_map_ws_status)
        self._lbl_map_webserver_url = QLabel("")
        self._lbl_map_webserver_url.setWordWrap(True)
        fl_map_ws.addRow(self._lbl_map_webserver_url)
        gb_map_ws = QGroupBox(t("settings.tab_map_webserver"))
        _vl_map_ws_box = QVBoxLayout(gb_map_ws)
        _vl_map_ws_box.addWidget(w_map_ws)
        # Webserver ganz oben; „Externe Programme“ / AirScout vor dem Stretch
        vl_rotor_emu.insertWidget(0, gb_map_ws)
        _ins = max(0, vl_rotor_emu.count() - 1)
        vl_rotor_emu.insertWidget(_ins, gb_external_programs)
        vl_rotor_emu.insertWidget(_ins + 1, gb_map_airscout)
        self.chk_map_webserver_enabled.stateChanged.connect(self._on_map_webserver_toggled)
        self.chk_map_webserver_ssl.stateChanged.connect(self._on_map_webserver_toggled)

        # Navigation: vertikale Liste links (scrollbar bei vielen Einträgen), Inhalt rechts
        # Breite ca. 2/3 der vorherigen Sidebar (ein Drittel schmaler)
        _nav_w_min = px_to_dip(self, 88)
        _nav_w_max = px_to_dip(self, 133)
        self._settings_nav = QListWidget()
        self._settings_nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._settings_nav.setWordWrap(True)
        self._settings_nav.setSpacing(0)
        self._settings_nav.setMinimumWidth(_nav_w_min)
        self._settings_nav.setMaximumWidth(_nav_w_max)
        self._settings_nav.setSizePolicy(
            QSizePolicy.Policy.Fixed,
            QSizePolicy.Policy.Preferred,
        )
        self._settings_nav.setUniformItemSizes(True)
        self._settings_stack = QStackedWidget()
        self._settings_stack.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        self._rig_bridge_tab = RigBridgeTab(
            self.cfg,
            self.rig_bridge_manager if self.rig_bridge_manager is not None else RigBridgeManager(self.cfg.get("rig_bridge", {}), self.logbuf.write),
            self.save_cfg_cb,
            self,
        )
        pg_profiles = self._build_rotor_profiles_page()
        self._settings_stack.addWidget(_scroll_page(pg_profiles))
        self._settings_stack.addWidget(_scroll_page(pg_ui))
        self._settings_stack.addWidget(_scroll_page(pg_links))
        self._settings_stack.addWidget(_scroll_page(pg_rotor_emulation))
        self._settings_stack.addWidget(_scroll_page(pg_ant))
        self._settings_stack.addWidget(_scroll_page(pg_stats))
        self._settings_stack.addWidget(_scroll_page(pg_controller))
        self._settings_stack.addWidget(_scroll_page(self._rig_bridge_tab))
        self._com0com_tab = Com0ComTab(
            self.cfg,
            self.pst_serial,
            self.save_cfg_cb,
            self,
            rig_bridge_manager=self.rig_bridge_manager,
        )
        self._settings_stack.addWidget(_scroll_page(self._com0com_tab))
        self._shortcuts_tab = ShortcutsTab(self.cfg, self)
        self._settings_stack.addWidget(_scroll_page(self._shortcuts_tab))
        self._weather_tab = WeatherThresholdsTab(self.cfg, self)
        self._settings_stack.addWidget(_scroll_page(self._weather_tab))
        self._update_tab = UpdateTab(self)
        self._update_tab.softap_toggled.connect(self._on_softap_toggled)
        self._update_tab.refresh_clicked.connect(self._refresh_softap_status)
        self._update_tab.open_webflasher_clicked.connect(self._open_softap_webflasher)
        self._update_tab.open_download_page_clicked.connect(self._open_download_page)
        self._update_tab.versions_refresh_clicked.connect(self._refresh_update_version_status)
        self._app_online_version: str | None = None
        self._settings_stack.addWidget(_scroll_page(self._update_tab))
        self._network_tab = NetworkModulesTab(self.cfg, self)
        self._network_tab.save_requested.connect(self._on_network_modules_save_requested)
        self._network_tab.apply_to_link_requested.connect(self._on_network_apply_to_link)
        self._network_tab.apply_axis_link_requested.connect(self._on_network_apply_axis_link)
        self.chk_enable_az.stateChanged.connect(lambda _s: self._sync_network_dual_axis_apply())
        self.chk_enable_el.stateChanged.connect(lambda _s: self._sync_network_dual_axis_apply())
        self.chk_enable_el.stateChanged.connect(lambda _s: self._sync_link_el_fields())
        # Haken sofort auf Controller + Haupt-GUI (nicht erst nach Speichern),
        # sonst bleibt AZ als „offline“ sichtbar obwohl Polling abgewählt ist.
        self.chk_enable_az.stateChanged.connect(lambda _s: self._apply_axis_enable_live())
        self.chk_enable_el.stateChanged.connect(lambda _s: self._apply_axis_enable_live())
        self._sync_network_dual_axis_apply()
        self._sync_link_el_fields()
        gb_network = QGroupBox(t("settings.tab_network"))
        gb_network.setMinimumWidth(0)
        gb_network.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred
        )
        _vl_network = QVBoxLayout(gb_network)
        _vl_network.setContentsMargins(
            px_to_dip(self, 8),
            px_to_dip(self, 8),
            px_to_dip(self, 8),
            px_to_dip(self, 8),
        )
        _vl_network.addWidget(self._network_tab)
        vl_links.insertWidget(max(0, vl_links.count() - 1), gb_network)
        pg_links.setMinimumWidth(0)
        self._tab_profiles_index = 0
        self._tab_connections_index = 2
        self._tab_antenna_index = 4
        self._tab_statistics_index = 5
        self._tab_controller_index = 6
        self._tab_rig_bridge_index = 7
        self._tab_com0com_index = 8
        self._tab_shortcuts_index = 9
        self._tab_weather_index = 10
        self._tab_update_index = 11
        self._softap_poll_timer = QTimer(self)
        self._softap_poll_timer.setInterval(2000)
        self._softap_poll_timer.timeout.connect(self._refresh_softap_status)
        self._calvalid_timer = QTimer(self)
        self._calvalid_timer.setInterval(5000)
        self._calvalid_timer.timeout.connect(self._poll_getcalvalid_once)
        self._cal_progress_timer = QTimer(self)
        self._cal_progress_timer.setInterval(1000)
        self._cal_progress_timer.timeout.connect(self._tick_cal_progress_poll)
        self._prev_cal_state_for_led_az: int | None = None
        self._prev_cal_state_for_led_el: int | None = None
        self._cal_poll_deadline_ts_az: float = 0.0
        self._cal_poll_deadline_ts_el: float = 0.0
        self._prev_cal_prog_st_az: int = -1
        self._prev_cal_prog_st_el: int = -1
        self._cal_led_want_blink_az: bool = False
        self._cal_led_want_blink_el: bool = False
        self._prev_cal_led_blink_az: bool = False
        self._prev_cal_led_blink_el: bool = False
        for _lbl in (
            t("settings.tab_rotor_profile"),
            t("settings.group_ui"),
            t("settings.tab_connections"),
            t("settings.tab_rotor_emulation"),
            t("settings.tab_antenna"),
            t("settings.tab_statistics"),
            t("settings.tab_controller"),
            "Rig-Bridge",
            t("com0com.tab_title"),
            t("settings.tab_shortcuts"),
            t("settings.tab_weather"),
            t("settings.tab_update"),
        ):
            self._settings_nav.addItem(_lbl)
        self._settings_nav.currentRowChanged.connect(self._on_settings_nav_changed)
        self._settings_nav.setCurrentRow(0)

        self._settings_nav_wrap = QWidget()
        _nav_lay = QVBoxLayout(self._settings_nav_wrap)
        _nav_lay.setContentsMargins(0, 0, 0, 0)
        _nav_lay.addWidget(self._settings_nav)
        self._apply_settings_nav_style()

        self._tabs_body = QWidget()
        self._tabs_body.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        _tabs_h = QHBoxLayout(self._tabs_body)
        _tabs_h.setContentsMargins(0, 0, 0, 0)
        _tabs_h.setSpacing(px_to_dip(self, 10))
        _tabs_h.setAlignment(Qt.AlignmentFlag.AlignTop)
        _tabs_h.addWidget(self._settings_nav_wrap, 0)
        _tabs_h.addWidget(self._settings_stack, 1)
        self._settings_stack.setMinimumSize(0, 0)
        self._tabs_body.setMinimumSize(0, 0)
        main.addWidget(self._tabs_body, 1)

        self.chk_enable_az.installEventFilter(self)
        self.chk_enable_el.installEventFilter(self)
        self.chk_enable_az.stateChanged.connect(self._update_antenna_visibility)
        self.chk_enable_el.stateChanged.connect(self._update_antenna_visibility)
        self.chk_enable_az.stateChanged.connect(lambda _s: self._sync_update_tab_axes_visibility())
        self.chk_enable_el.stateChanged.connect(lambda _s: self._sync_update_tab_axes_visibility())
        self.chk_enable_az.stateChanged.connect(lambda _s: self._update_enc_zero_button_ui())
        self.chk_enable_az.stateChanged.connect(lambda _s: self._update_park_home_visibility())
        self.chk_enable_el.stateChanged.connect(self._shortcuts_tab.refresh_el_visibility)
        self.chk_enable_el.stateChanged.connect(lambda _s: self._update_park_home_visibility())
        self._update_antenna_visibility()
        self._sync_update_tab_axes_visibility()
        self._update_park_home_visibility()
        self._fill_park_home_from_cache()

        # Versatz- und Öffnungswinkel-Änderungen sofort in Config schreiben (Kompass liest daraus)
        for sp in [self.sp_az_antoff_1, self.sp_az_antoff_2, self.sp_az_antoff_3]:
            sp.valueChanged.connect(self._push_antenna_offsets_to_config)
        for sp in [self.sp_az_angle_1, self.sp_az_angle_2, self.sp_az_angle_3]:
            sp.valueChanged.connect(self._push_antenna_angles_to_config)
        for sp in [self.sp_az_range_1, self.sp_az_range_2, self.sp_az_range_3]:
            sp.valueChanged.connect(self._push_antenna_ranges_to_config)
        for chk in [self.chk_az_dipole_1, self.chk_az_dipole_2, self.chk_az_dipole_3]:
            chk.toggled.connect(self._push_antenna_dipoles_to_config)

        # Versatz-Felder live aktualisieren, solange Fenster offen ist
        self._antenna_refresh_timer = QTimer(self)
        self._antenna_refresh_timer.setInterval(200)
        self._antenna_refresh_timer.timeout.connect(self._refresh_antenna_data_once)
        # Periodisch GETANTOFF anfragen (falls Fenster vor HW-Verbindung geöffnet wurde)
        self._antenna_request_timer = QTimer(self)
        self._antenna_request_timer.setInterval(2000)
        self._antenna_request_timer.timeout.connect(self._request_antenna_offsets_if_needed)
        # Nach kurzem Timeout Felder freigeben falls Rotor offline – Nutzer kann manuell eintragen
        self._antenna_giveup_timer = QTimer(self)
        self._antenna_giveup_timer.setSingleShot(True)
        self._antenna_giveup_timer.setInterval(1200)  # 1,2 s – schneller als offline_timeout (2 s)
        self._antenna_giveup_timer.timeout.connect(self._on_antenna_giveup)
        # Hardware-Verbindung: Start CAL / Reset CAL / Reset log CAL; Antennennamen (Rotor)
        self._hw_link_timer = QTimer(self)
        self._hw_link_timer.setInterval(500)
        self._hw_link_timer.timeout.connect(self._tick_hw_link_state)

        self.btn_com_refresh.clicked.connect(
            lambda: self._refresh_com_ports(force=True)
        )
        self._refresh_com_ports(select=cfg["hardware_link"].get("com_port", ""))
        try:
            self._refresh_com_ports_into(
                self.cb_cont_usb_com,
                select=str((cfg.get("controller_link") or {}).get("com_port", "") or ""),
            )
        except Exception:
            pass
        self._apply_controller_usb_remote_ui()

        self.lbl_status = QLabel("")
        self.lbl_status.setStyleSheet("color: gray; font-style: italic;")
        self.lbl_status.setWordWrap(True)
        self.btn_cal_start.clicked.connect(self._on_settings_cal_start_az)
        self.btn_cal_reset.clicked.connect(self._on_settings_cal_reset_az)
        self.btn_cal_del.clicked.connect(self._on_settings_cal_delcal_az)
        self.btn_cal_start_el.clicked.connect(self._on_settings_cal_start_el)
        self.btn_cal_reset_el.clicked.connect(self._on_settings_cal_reset_el)
        self.btn_cal_del_el.clicked.connect(self._on_settings_cal_delcal_el)
        self.btn_apply_cal_az.clicked.connect(self._on_apply_cal_heatmap_az)
        self.btn_apply_cal_el.clicked.connect(self._on_apply_cal_heatmap_el)
        QTimer.singleShot(0, self._update_strom_cal_buttons_enabled)
        btnrow = QHBoxLayout()
        btnrow.addWidget(self.lbl_status, 1)
        btn_save = QPushButton(t("settings.btn_save"))
        btn_save.setAutoDefault(False)
        btn_save.setDefault(False)
        btn_save.clicked.connect(self._save_only)
        btnrow.addWidget(btn_save)
        btn_save_close = QPushButton(t("settings.btn_save_close"))
        btn_save_close.clicked.connect(self._save_and_close)
        btnrow.addWidget(btn_save_close)
        main.addLayout(btnrow)

    def _apply_settings_window_open_size(self) -> None:
        """Beim Öffnen: Zielhöhe 680 Referenzpixel (skaliert), Breite unverändert."""
        w = self.width()
        if w <= 0:
            w = px_to_dip(self, self._settings_base_width_dip)
        h = px_to_dip(self, self._settings_open_height_dip)
        self.resize(w, h)

    def minimumSizeHint(self) -> QSize:
        w = px_to_dip(self, self._settings_base_width_dip)
        h = px_to_dip(self, self._settings_min_height_dip)
        return QSize(w, h)

    def sizeHint(self) -> QSize:
        w = px_to_dip(self, self._settings_base_width_dip)
        h = px_to_dip(self, self._settings_open_height_dip)
        return QSize(w, h)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._apply_settings_nav_style()
        self._connect_settings_nav_os_theme_signals()
        if hasattr(self.ctrl, "set_settings_window_open"):
            self.ctrl.set_settings_window_open(True)
        if hasattr(self.ctrl, "request_immediate_stats"):
            self.ctrl.request_immediate_stats()
        # Menü „Protokolle“ kann enabled-Flags geändert haben → Haken übernehmen.
        self.sync_protocol_enabled_from_cfg()
        self._antenna_giveup_done = False
        self._update_antenna_visibility()
        self._shortcuts_tab.refresh_el_visibility()
        self._update_weather_tab_visibility()
        try:
            self._weather_tab.load_from_cfg()
            self._sync_weather_wind_enable_from_ctrl()
            if not getattr(self, "_weather_wind_enable_connected", False):
                self._weather_tab.chk_wind_enable.toggled.connect(
                    lambda *_: self._update_weather_tab_visibility()
                )
                self._weather_wind_enable_connected = True
        except Exception:
            pass
        try:
            self._network_tab.load_from_cfg()
        except Exception:
            pass
        self._update_antenna_offset_enabled()
        self.update_encoder_dependent_ui()
        self._update_status_on_open()
        self._refresh_el_rotor_type_from_bus()
        self._request_antenna_offsets_if_needed()
        self._antenna_refresh_timer.start()
        self._antenna_request_timer.start()
        self._antenna_giveup_timer.start()
        self._hw_link_timer.start()
        self._pst_tcp_status_timer.start()
        QTimer.singleShot(0, self._tick_emulation_status)
        self._update_strom_cal_buttons_enabled()
        if self._settings_nav.currentRow() == getattr(self, "_tab_statistics_index", -1):
            self._start_calvalid_timer()
        if self._settings_nav.currentRow() == getattr(self, "_tab_update_index", -1):
            self._sync_update_tab_axes_visibility()
            QTimer.singleShot(0, self._refresh_softap_status)
            if not self._softap_poll_timer.isActive():
                self._softap_poll_timer.start()
        # Snapshots: nur geänderte Werte gehen auf den Bus (SETANTOFF / SETCON* …)
        self._capture_antenna_snapshots_from_ui()
        # Vergleichsbasis für SETCON* beim Speichern (sonst snap=None → kein Schreiben)
        self._snapshot_controller = self._controller_snapshot_from_ui()
        self._snapshot_wind_enable = bool(self._weather_tab.wind_enable_wanted())
        QTimer.singleShot(0, self._load_park_home_from_bus)
        QTimer.singleShot(0, self._load_strom_limits_from_bus)
        # Antennennamen vom Rotor (GETANTNAME1–3 am AZ-Slave, nicht Display-Controller)
        try:
            self.ctrl.on_antenna_names_changed = lambda: QTimer.singleShot(
                0, self, self._apply_rotor_antenna_names_from_cache
            )
        except Exception:
            pass
        QTimer.singleShot(0, self._load_rotor_antenna_names_from_bus)
        self._apply_settings_window_open_size()
        QTimer.singleShot(0, self._apply_settings_window_open_size)

    def _connect_settings_nav_os_theme_signals(self) -> None:
        """Solange das Fenster sichtbar ist: OS-Farbschema-Wechsel → Tabliste neu stylen."""
        if getattr(self, "_rtb_nav_scheme_connected", False):
            return
        try:
            sh = QGuiApplication.styleHints()

            def _on_scheme(*_a) -> None:
                QTimer.singleShot(0, self._apply_settings_nav_style)

            self._rtb_nav_on_scheme_changed = _on_scheme
            sh.colorSchemeChanged.connect(self._rtb_nav_on_scheme_changed)
            self._rtb_nav_scheme_connected = True
        except Exception:
            pass

    def _disconnect_settings_nav_os_theme_signals(self) -> None:
        if not getattr(self, "_rtb_nav_scheme_connected", False):
            return
        try:
            h = getattr(self, "_rtb_nav_on_scheme_changed", None)
            if h is not None:
                QGuiApplication.styleHints().colorSchemeChanged.disconnect(h)
        except Exception:
            pass
        self._rtb_nav_scheme_connected = False
        self._rtb_nav_on_scheme_changed = None

    def hideEvent(self, event: QHideEvent) -> None:
        """Minimieren: Polling-Flag zurück (closeEvent kommt bei Minimize nicht)."""
        self._disconnect_settings_nav_os_theme_signals()
        self._antenna_refresh_timer.stop()
        self._antenna_request_timer.stop()
        self._antenna_giveup_timer.stop()
        self._hw_link_timer.stop()
        self._pst_tcp_status_timer.stop()
        self._stop_calvalid_timer()
        try:
            self._softap_poll_timer.stop()
        except Exception:
            pass
        try:
            if getattr(self.ctrl, "on_antenna_names_changed", None) is not None:
                self.ctrl.on_antenna_names_changed = None
        except Exception:
            pass
        if hasattr(self.ctrl, "set_settings_window_open"):
            self.ctrl.set_settings_window_open(False)
        super().hideEvent(event)

    def changeEvent(self, event: QEvent) -> None:
        """Minimize ohne hideEvent: Timer stoppen wie bei hideEvent."""
        if event.type() in (
            QEvent.Type.ThemeChange,
            QEvent.Type.ApplicationPaletteChange,
        ):
            QTimer.singleShot(0, self._apply_settings_nav_style)
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized():
            self._antenna_refresh_timer.stop()
            self._antenna_request_timer.stop()
            self._antenna_giveup_timer.stop()
            self._hw_link_timer.stop()
            self._pst_tcp_status_timer.stop()
            self._stop_calvalid_timer()
            try:
                self._softap_poll_timer.stop()
            except Exception:
                pass
            if hasattr(self.ctrl, "set_settings_window_open"):
                self.ctrl.set_settings_window_open(False)

    def closeEvent(self, event: QCloseEvent) -> None:
        self._disconnect_settings_nav_os_theme_signals()
        self._antenna_refresh_timer.stop()
        self._antenna_request_timer.stop()
        self._antenna_giveup_timer.stop()
        self._hw_link_timer.stop()
        self._pst_tcp_status_timer.stop()
        self._stop_calvalid_timer()
        try:
            self._softap_poll_timer.stop()
        except Exception:
            pass
        if hasattr(self.ctrl, "set_settings_window_open"):
            self.ctrl.set_settings_window_open(False)
        super().closeEvent(event)

    def _on_antenna_giveup(self) -> None:
        """Rotor nicht erreichbar – Felder nach kurzem Timeout trotzdem freigeben."""
        self._antenna_giveup_done = True
        self._update_antenna_offset_enabled()

    def _cal_active_dsts_from_ui(self) -> list[int]:
        """Slave-IDs der aktuell in der Maske aktivierten Achsen (wie Rotor-Konfiguration)."""
        dsts: list[int] = []
        if self.chk_enable_az.isChecked():
            v = int(self.sp_slave_az.value())
            if v not in dsts:
                dsts.append(v)
        if self.chk_enable_el.isChecked():
            v = int(self.sp_slave_el.value())
            if v not in dsts:
                dsts.append(v)
        return dsts or [0]

    def _calvalid_tab_active(self) -> bool:
        return self._settings_nav.currentRow() == getattr(self, "_tab_statistics_index", -1)

    def _start_calvalid_timer(self) -> None:
        self._calvalid_timer.start()
        self._cal_progress_timer.start()
        self._poll_getcalvalid_once()
        self._tick_cal_progress_poll()

    def _stop_calvalid_timer(self) -> None:
        self._calvalid_timer.stop()
        self._cal_progress_timer.stop()
        self._prev_cal_state_for_led_az = None
        self._prev_cal_state_for_led_el = None
        self._cal_poll_deadline_ts_az = 0.0
        self._cal_poll_deadline_ts_el = 0.0
        self._prev_cal_prog_st_az = -1
        self._prev_cal_prog_st_el = -1
        self._cal_led_want_blink_az = False
        self._cal_led_want_blink_el = False
        self._prev_cal_led_blink_az = False
        self._prev_cal_led_blink_el = False
        self._led_cal_valid.set_blinking_green(False)
        self._led_cal_valid_el.set_blinking_green(False)
        self._apply_cal_progress_bar_ui(self._pb_cal, 0, 0)
        self._apply_cal_progress_bar_ui(self._pb_cal_el, 0, 0)

    def _update_strom_cal_sections_visibility(self) -> None:
        """Stromkalibrierung und EL-Heatmap nur bei jeweils aktivierter Achse (Verbindung)."""
        az_on = self.chk_enable_az.isChecked()
        el_on = self.chk_enable_el.isChecked()
        self.gb_strom_cal.setVisible(az_on)
        self.gb_strom_cal_el.setVisible(el_on)
        self.gb_hm_el.setVisible(el_on)
        if hasattr(self, "gb_strom_limits"):
            self.gb_strom_limits.setVisible(az_on or el_on)
            self._lbl_iwarn_az.setVisible(az_on)
            self.sp_iwarn_az.setVisible(az_on)
            self._lbl_imax_az.setVisible(az_on)
            self.sp_imax_az.setVisible(az_on)
            self._lbl_iwarn_el.setVisible(el_on)
            self.sp_iwarn_el.setVisible(el_on)
            self._lbl_imax_el.setVisible(el_on)
            self.sp_imax_el.setVisible(el_on)
        self._update_strom_cal_buttons_enabled()

    def _update_strom_cal_buttons_enabled(self) -> None:
        """Start CAL / Reset CAL / Reset log CAL nur bei Hardware-Verbindung und aktiver Achse."""
        try:
            hw_on = bool(self.hw and self.hw.is_connected())
        except Exception:
            hw_on = False
        az_en = bool(self.chk_enable_az.isChecked())
        el_en = bool(self.chk_enable_el.isChecked())
        en_az = hw_on and az_en
        en_el = hw_on and el_en
        self.btn_cal_start.setEnabled(en_az)
        self.btn_cal_del.setEnabled(en_az)
        self.btn_cal_reset.setEnabled(en_az)
        self.btn_cal_start_el.setEnabled(en_el)
        self.btn_cal_del_el.setEnabled(en_el)
        self.btn_cal_reset_el.setEnabled(en_el)
        self._update_enc_zero_button_ui()

    def _apply_cal_progress_bar_ui(
        self, pb: QProgressBar, st: int, prog: int, stage: int = 0
    ) -> None:
        """Fortschrittsbalken: sichtbar bei Kalibrierfahrt (GETCALSTATE state/progress/stage)."""
        prog = max(0, min(100, int(prog)))
        stage = max(0, min(3, int(stage)))
        if st == 1:
            pb.setVisible(True)
            pb.setRange(0, 100)
            pb.setValue(prog)
            if stage >= 1:
                pb.setFormat(t("settings.cal_progress_stage_fmt").replace("{stage}", str(stage)))
            else:
                pb.setFormat("%p%")
        elif st == 2:
            pb.setVisible(True)
            pb.setRange(0, 100)
            pb.setValue(100)
            pb.setFormat(t("settings.cal_progress_done_fmt"))
        elif st == 3:
            pb.setVisible(True)
            pb.setRange(0, 100)
            pb.setValue(0)
            pb.setFormat(t("settings.cal_progress_abort_fmt"))
        else:
            pb.setVisible(False)
            pb.setValue(0)
            pb.setFormat("%p%")

    def _tick_cal_progress_poll(self) -> None:
        if not self.isVisible() or not self._calvalid_tab_active():
            return
        self._tick_cal_progress_one_axis("az")
        self._tick_cal_progress_one_axis("el")

    def _tick_cal_progress_one_axis(self, which: str) -> None:
        if which == "az":
            if not self.chk_enable_az.isChecked():
                self._apply_cal_progress_bar_ui(self._pb_cal, 0, 0)
                self._cal_led_want_blink_az = False
                self._prev_cal_led_blink_az = False
                self._led_cal_valid.set_blinking_green(False)
                return
            dst = int(self.sp_slave_az.value())
            ax = self.ctrl.az
            pb = self._pb_cal
            dl_attr = "_cal_poll_deadline_ts_az"
            prev_attr = "_prev_cal_prog_st_az"
        else:
            if not self.chk_enable_el.isChecked():
                self._apply_cal_progress_bar_ui(self._pb_cal_el, 0, 0)
                self._cal_led_want_blink_el = False
                self._prev_cal_led_blink_el = False
                self._led_cal_valid_el.set_blinking_green(False)
                return
            dst = int(self.sp_slave_el.value())
            ax = self.ctrl.el
            pb = self._pb_cal_el
            dl_attr = "_cal_poll_deadline_ts_el"
            prev_attr = "_prev_cal_prog_st_el"
        st = int(getattr(ax, "cal_state", 0))
        prog = int(getattr(ax, "cal_progress", 0))
        stage = int(getattr(ax, "cal_stage", 0) or 0)
        self._apply_cal_progress_bar_ui(pb, st, prog, stage)
        now = time.time()
        dl = float(getattr(self, dl_attr) or 0.0)
        prev = int(getattr(self, prev_attr))
        if which == "az":
            want_b_attr = "_cal_led_want_blink_az"
            led = self._led_cal_valid
            prev_blink_attr = "_prev_cal_led_blink_az"
        else:
            want_b_attr = "_cal_led_want_blink_el"
            led = self._led_cal_valid_el
            prev_blink_attr = "_prev_cal_led_blink_el"
        want_b = bool(getattr(self, want_b_attr))
        if st in (2, 3):
            setattr(self, want_b_attr, False)
            want_b = False
        elif want_b and st == 0 and dl > 0.0 and now >= dl:
            setattr(self, want_b_attr, False)
            want_b = False
        prev_blink = bool(getattr(self, prev_blink_attr, False))
        do_blink = want_b and (st == 1 or (st == 0 and now < dl))
        led.set_blinking_green(do_blink)
        if prev_blink and not do_blink:
            QTimer.singleShot(0, self._poll_getcalvalid_once)
        setattr(self, prev_blink_attr, do_blink)
        want_poll = st == 1 or now < dl
        if prev == 1 and st == 2:
            QTimer.singleShot(300, self._poll_getcalvalid_once)
            setattr(self, dl_attr, min(dl, now + 25.0) if dl > now else 0.0)
        elif prev == 1 and st == 3:
            setattr(self, dl_attr, min(dl, now + 15.0) if dl > now else 0.0)
        setattr(self, prev_attr, st)
        if want_poll:
            try:
                self.ctrl.send_ui_command(
                    int(dst),
                    "GETCALSTATE",
                    "0",
                    expect_prefix=None,
                    priority=0,
                    apply_local_state=False,
                )
            except Exception:
                pass

    def _apply_calvalid_led(self, led: Led, r: str | None, axis=None) -> None:
        if r is None or str(r).startswith(SYNC_UI_NAK_PREFIX):
            led.set_state(False)
            if axis is not None:
                try:
                    axis.cal_valid = False
                except Exception:
                    pass
            return
        s = str(r).strip().split(";")[0].strip()
        ok = s == "1"
        led.set_state(ok)
        if axis is not None:
            try:
                axis.cal_valid = bool(ok)
            except Exception:
                pass
        # Gespeicherte CAL (IDLE+VALID): Bins nachladen, falls noch nicht vorhanden.
        if ok and axis is not None:
            self._request_cal_bins_if_missing(axis)

    def _request_cal_bins_if_missing(self, axis) -> None:
        """GETCALBINS anstoßen, wenn gültige CAL vorliegt, aber Stufen-Bins fehlen."""
        try:
            from ..rotor_controller_polling import cal_bins_all_stages_present

            if cal_bins_all_stages_present(axis):
                return
        except Exception:
            try:
                if getattr(axis, "cal_bins_cw", None) is not None and getattr(
                    axis, "cal_bins_ccw", None
                ) is not None:
                    return
            except Exception:
                return
        if axis is getattr(self.ctrl, "az", None):
            if bool(getattr(self.ctrl, "_cal_bins_inflight_az", False)):
                return
            try:
                self.ctrl._fetch_cal_bins(
                    int(self.sp_slave_az.value()), self.ctrl.az, "AZ", priority=1
                )
            except Exception:
                pass
            return
        if axis is getattr(self.ctrl, "el", None):
            if bool(getattr(self.ctrl, "_cal_bins_inflight_el", False)):
                return
            try:
                self.ctrl._fetch_cal_bins_el(
                    int(self.sp_slave_el.value()), self.ctrl.el, "EL", priority=1
                )
            except Exception:
                pass

    def _poll_getcalvalid_axis(
        self, sync, which: str, led: Led, prev_attr: str
    ) -> None:
        if which == "az" and getattr(self, "_cal_led_want_blink_az", False):
            return
        if which == "el" and getattr(self, "_cal_led_want_blink_el", False):
            return
        ax = self.ctrl.az if which == "az" else self.ctrl.el
        dst = int(self.sp_slave_az.value() if which == "az" else self.sp_slave_el.value())
        try:
            r = sync(
                dst,
                "GETCALVALID",
                "0",
                expect_prefix="ACK_GETCALVALID",
                timeout_s=1.2,
            )
        except Exception:
            r = None
        self._apply_calvalid_led(led, r, ax)
        try:
            st = int(getattr(ax, "cal_state", 0))
            prev = getattr(self, prev_attr)
            if prev is not None and prev == 1 and st == 2:
                QTimer.singleShot(400, self._poll_getcalvalid_once)
            setattr(self, prev_attr, st)
        except Exception:
            setattr(self, prev_attr, None)

    def _poll_getcalvalid_once(self) -> None:
        """GETCALVALID je Achse nur wenn AZ/EL unter Verbindung aktiv."""
        if not self.isVisible() or not self._calvalid_tab_active():
            return
        sync = getattr(self.ctrl, "sync_ui_command_response", None)
        if sync is None:
            return
        if self.chk_enable_az.isChecked():
            self._poll_getcalvalid_axis(
                sync, "az", self._led_cal_valid, "_prev_cal_state_for_led_az"
            )
        if self.chk_enable_el.isChecked():
            self._poll_getcalvalid_axis(
                sync, "el", self._led_cal_valid_el, "_prev_cal_state_for_led_el"
            )

    def _can_start_cal(self, which: str) -> bool:
        """Verbindung und Referenz vor SETCAL prüfen; sonst Meldung und kein Senden."""
        hw = getattr(self.ctrl, "hw", None)
        if hw is None or not hw.is_connected():
            msg = t("settings.cal_start_not_connected")
            QMessageBox.warning(self, t("settings.cal_start_title"), msg)
            self.lbl_status.setText(msg)
            return False
        ax = self.ctrl.az if which == "az" else self.ctrl.el
        if not bool(getattr(ax, "online", False)):
            msg = (
                t("settings.cal_start_axis_offline_az")
                if which == "az"
                else t("settings.cal_start_axis_offline_el")
            )
            QMessageBox.warning(self, t("settings.cal_start_title"), msg)
            self.lbl_status.setText(msg)
            return False
        if not bool(getattr(ax, "referenced", False)):
            msg = t("settings.cal_start_need_ref")
            QMessageBox.warning(self, t("settings.cal_start_title"), msg)
            self.lbl_status.setText(msg)
            return False
        return True

    def _on_settings_cal_start_az(self) -> None:
        """SETCAL nur AZ-Slave."""
        if not self.chk_enable_az.isChecked():
            return
        if not self._can_start_cal("az"):
            return
        self._cal_led_want_blink_az = True
        self._led_cal_valid.set_blinking_green(True)
        self._cal_poll_deadline_ts_az = time.time() + 300.0
        self._prev_cal_prog_st_az = -1
        dst = int(self.sp_slave_az.value())
        try:
            self.ctrl.send_ui_command(dst, "SETCAL", "0", expect_prefix=None, priority=0)
        except Exception:
            pass
        self.lbl_status.setText(t("cmd.hint_cal_start"))
        if self._calvalid_tab_active():
            QTimer.singleShot(0, self._tick_cal_progress_poll)
            for ms in (800, 2500, 8000):
                QTimer.singleShot(ms, self._poll_getcalvalid_once)

    def _on_settings_cal_start_el(self) -> None:
        """SETCAL nur EL-Slave."""
        if not self.chk_enable_el.isChecked():
            return
        if not self._can_start_cal("el"):
            return
        self._cal_led_want_blink_el = True
        self._led_cal_valid_el.set_blinking_green(True)
        self._cal_poll_deadline_ts_el = time.time() + 300.0
        self._prev_cal_prog_st_el = -1
        dst = int(self.sp_slave_el.value())
        try:
            self.ctrl.send_ui_command(dst, "SETCAL", "0", expect_prefix=None, priority=0)
        except Exception:
            pass
        self.lbl_status.setText(t("cmd.hint_cal_start"))
        if self._calvalid_tab_active():
            QTimer.singleShot(0, self._tick_cal_progress_poll)
            for ms in (800, 2500, 8000):
                QTimer.singleShot(ms, self._poll_getcalvalid_once)

    def _on_settings_cal_reset_az(self) -> None:
        """CLRSTAT nur AZ."""
        if not self.chk_enable_az.isChecked():
            return
        dst = int(self.sp_slave_az.value())
        try:
            self.ctrl.send_ui_command(dst, "CLRSTAT", "0", expect_prefix=None, priority=0)
        except Exception:
            pass
        self.lbl_status.setText(t("cmd.hint_cal_reset"))
        if self._calvalid_tab_active():
            QTimer.singleShot(300, self._poll_getcalvalid_once)

    def _on_settings_cal_reset_el(self) -> None:
        """CLRSTAT nur EL."""
        if not self.chk_enable_el.isChecked():
            return
        dst = int(self.sp_slave_el.value())
        try:
            self.ctrl.send_ui_command(dst, "CLRSTAT", "0", expect_prefix=None, priority=0)
        except Exception:
            pass
        self.lbl_status.setText(t("cmd.hint_cal_reset"))
        if self._calvalid_tab_active():
            QTimer.singleShot(300, self._poll_getcalvalid_once)

    def _on_settings_cal_delcal_az(self) -> None:
        """DELCAL nur AZ."""
        if not self.chk_enable_az.isChecked():
            return
        dst = int(self.sp_slave_az.value())
        try:
            self.ctrl.send_ui_command(dst, "DELCAL", "0", expect_prefix=None, priority=0)
        except Exception:
            pass
        self.lbl_status.setText(t("cmd.hint_cal_delcal"))
        if self._calvalid_tab_active():
            QTimer.singleShot(300, self._poll_getcalvalid_once)

    def _on_settings_cal_delcal_el(self) -> None:
        """DELCAL nur EL."""
        if not self.chk_enable_el.isChecked():
            return
        dst = int(self.sp_slave_el.value())
        try:
            self.ctrl.send_ui_command(dst, "DELCAL", "0", expect_prefix=None, priority=0)
        except Exception:
            pass
        self.lbl_status.setText(t("cmd.hint_cal_delcal"))
        if self._calvalid_tab_active():
            QTimer.singleShot(300, self._poll_getcalvalid_once)

    def _stats_calibration_help_text(self) -> str:
        """Hilfetext: Stromkalibrierung + Last-Heatmap (wie früher im Tab-Text)."""
        return (
            t("settings.cal_label")
            + "\n\n"
            + t("settings.cal_description")
            + "\n\n"
            + t("settings.stats_help_header_heatmap")
            + "\n\n"
            + t("settings.stats_help_mid")
            + "\n\n"
            + t("settings.stats_heatmap_info")
        )

    def _show_stats_calibration_help(self) -> None:
        """Dialog mit Erklärung zu Stromkalibrierung und Farb-/Schwellenwerten."""
        dlg = QDialog(self)
        dlg.setWindowTitle(t("settings.stats_help_title"))
        dlg.setModal(True)
        dlg.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        root = QVBoxLayout(dlg)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)
        te = QTextEdit()
        te.setReadOnly(True)
        te.setPlainText(self._stats_calibration_help_text())
        te.setMinimumWidth(px_to_dip(self, 480))
        te.setMinimumHeight(px_to_dip(self, 320))
        root.addWidget(te)
        btn_ok = QPushButton(t("about.btn_close"))
        btn_ok.setFixedWidth(100)
        btn_ok.clicked.connect(dlg.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(btn_ok)
        root.addLayout(row)
        dlg.exec()

    def _apply_cal_heatmap_from_bins(self, which: str) -> bool:
        """Min/Max aus CAL-Stufen (1–3) in Heatmap-Felder schreiben."""
        elevation = which == "el"
        ax = self.ctrl.el if elevation else self.ctrl.az
        if ax is None:
            return False
        mn_all: int | None = None
        mx_all: int | None = None
        cw_s = getattr(ax, "cal_bins_stage_cw", None) or []
        ccw_s = getattr(ax, "cal_bins_stage_ccw", None) or []
        for i in range(3):
            cw = cw_s[i] if i < len(cw_s) else None
            ccw = ccw_s[i] if i < len(ccw_s) else None
            mn, mx = compute_bin_min_max(cw, ccw, elevation)
            if mn is None or mx is None:
                continue
            mn_all = mn if mn_all is None else min(mn_all, mn)
            mx_all = mx if mx_all is None else max(mx_all, mx)
        if mn_all is None or mx_all is None:
            mn_all, mx_all = compute_bin_min_max(
                getattr(ax, "cal_bins_cw", None),
                getattr(ax, "cal_bins_ccw", None),
                elevation,
            )
        if mn_all is None or mx_all is None:
            return False
        margin = 50
        suffix = "el" if elevation else "az"
        getattr(self, f"sp_norm_min_{suffix}").setValue(int(mn_all))
        getattr(self, f"sp_norm_max_{suffix}").setValue(int(mx_all))
        getattr(self, f"sp_thr_blue_{suffix}").setValue(max(0, int(mn_all) - margin))
        getattr(self, f"sp_thr_red_{suffix}").setValue(min(65535, int(mx_all) + margin))
        getattr(self, f"chk_heatmap_custom_{suffix}").setChecked(True)
        self.lbl_status.setText(t("settings.stats_apply_ok"))
        return True

    def _cal_led_is_green(self, led: Led) -> bool:
        try:
            return bool(getattr(led, "_on", False))
        except Exception:
            return False

    def _on_apply_cal_heatmap_az(self) -> None:
        """CAL-Bins (AZ): Min/Max in Normfelder übernehmen, Schwellen mit Rand."""
        if self._apply_cal_heatmap_from_bins("az"):
            return
        az = self.ctrl.az
        valid = bool(getattr(az, "cal_valid", False)) or self._cal_led_is_green(
            self._led_cal_valid
        )
        if valid or getattr(az, "cal_state", 0) == 2:
            try:
                az.cal_valid = True
            except Exception:
                pass
            self._request_cal_bins_if_missing(az)
            self.lbl_status.setText(t("settings.stats_cal_waiting"))
            QTimer.singleShot(800, lambda: self._retry_apply_cal_heatmap("az"))
            return
        self.lbl_status.setText(t("settings.stats_cal_no_data"))

    def _on_apply_cal_heatmap_el(self) -> None:
        """CAL-Bins (EL): Min/Max übernehmen."""
        if self._apply_cal_heatmap_from_bins("el"):
            return
        el = getattr(self.ctrl, "el", None)
        if el is None:
            self.lbl_status.setText(t("settings.stats_cal_no_data"))
            return
        valid = bool(getattr(el, "cal_valid", False)) or self._cal_led_is_green(
            self._led_cal_valid_el
        )
        if valid or getattr(el, "cal_state", 0) == 2:
            try:
                el.cal_valid = True
            except Exception:
                pass
            self._request_cal_bins_if_missing(el)
            self.lbl_status.setText(t("settings.stats_cal_waiting"))
            QTimer.singleShot(800, lambda: self._retry_apply_cal_heatmap("el"))
            return
        self.lbl_status.setText(t("settings.stats_cal_no_data"))

    def _retry_apply_cal_heatmap(self, which: str, attempt: int = 0) -> None:
        """Nach GETCALBINS erneut übernehmen (mehrere Versuche, bis Bins da sind)."""
        if self._apply_cal_heatmap_from_bins(which):
            return
        if attempt >= 8:
            self.lbl_status.setText(t("settings.stats_cal_no_data"))
            return
        ax = self.ctrl.el if which == "el" else self.ctrl.az
        self._request_cal_bins_if_missing(ax)
        QTimer.singleShot(
            600, lambda: self._retry_apply_cal_heatmap(which, attempt + 1)
        )

    def _heatmap_scale_valid(self) -> bool:
        """Prüft thr_blue ≤ norm_min ≤ norm_max ≤ thr_red wenn Custom aktiv."""
        for prefix in ("az", "el"):
            chk = getattr(self, f"chk_heatmap_custom_{prefix}", None)
            if chk is None or not chk.isChecked():
                continue
            tb = getattr(self, f"sp_thr_blue_{prefix}").value()
            nm = getattr(self, f"sp_norm_min_{prefix}").value()
            nx = getattr(self, f"sp_norm_max_{prefix}").value()
            tr = getattr(self, f"sp_thr_red_{prefix}").value()
            if not (tb <= nm <= nx <= tr):
                self.lbl_status.setText(t("settings.stats_heatmap_invalid"))
                return False
        return True

    def _on_network_modules_save_requested(self) -> None:
        """Modul hinzugefuegt/uebernommen: sofort in die Config uebernehmen und
        speichern, ohne dass der Nutzer extra auf "Speichern" klicken muss.
        """
        try:
            self._network_tab.apply_to_cfg(self.cfg)
            self.save_cfg_cb(self.cfg)
        except Exception as exc:
            self.logbuf.write("WARN", f"Netzwerk-Module: Sofort-Speichern fehlgeschlagen: {exc}")

    def offer_announced_network_module(self, device: object) -> None:
        """Nach Selbstmeldung: Verbindungen-Tab + Discover/IP-Dialog."""
        self.open_settings_tab("connections")
        tab = getattr(self, "_network_tab", None)
        if tab is not None and hasattr(tab, "offer_announced_device"):
            tab.offer_announced_device(device)

    def _on_network_apply_to_link(self, host: str, port: int) -> None:
        """LAN-Modul → Felder Rotorverbindung (TCP IP/Port)."""
        panel = getattr(self, "_rotor_link_panel", None)
        if panel is not None:
            panel.set_tcp_endpoint(host, port)
            return
        host = str(host or "").strip()
        try:
            port_i = int(port)
        except Exception:
            port_i = 8886
        if not host:
            return
        idx = self.cb_hw_mode.findData("tcp")
        if idx >= 0:
            self.cb_hw_mode.setCurrentIndex(idx)
        self.ed_hw_ip.setText(host)
        self.sp_hw_port.setValue(max(1, min(65535, port_i)))
        try:
            self._sync_bus_mode_rows()
        except Exception:
            pass

    def _on_network_apply_axis_link(self, host: str, port: int, axis: str) -> None:
        """LAN-Modul → TCP für eine Achse (Endpunkt bereits in cfg.ui.setup_axis_endpoints)."""
        panel = getattr(self, "_rotor_link_panel", None)
        if panel is not None:
            panel.set_tcp_endpoint(host, port, axis=str(axis or "az"))
            try:
                panel.apply_to_cfg(self.cfg)
            except Exception:
                pass
        else:
            self._on_network_apply_to_link(host, port)
        try:
            self.save_cfg_cb(self.cfg)
        except Exception:
            pass

    def _sync_network_dual_axis_apply(self) -> None:
        """Netzwerk-Tab: Übernehmen AZ/EL wenn beide Achsen aktiv."""
        tab = getattr(self, "_network_tab", None)
        if tab is None or not hasattr(tab, "set_dual_axis_apply"):
            return
        try:
            tab.set_dual_axis_apply(
                enable_az=bool(self.chk_enable_az.isChecked()),
                enable_el=bool(self.chk_enable_el.isChecked()),
            )
        except Exception:
            pass

    def _sync_link_el_fields(self) -> None:
        panel = getattr(self, "_rotor_link_panel", None)
        if panel is None or not hasattr(panel, "set_el_endpoint_visible"):
            return
        try:
            panel.set_el_endpoint_visible(bool(self.chk_enable_el.isChecked()))
        except Exception:
            pass

    def _apply_pst_emulation_live_from_ui(self) -> None:
        """Checkboxen + Felder → Config speichern; SPID-TCP und UDP-PST sofort starten/stoppen (gegenseitig exklusiv)."""
        if self.chk_pst_enabled.isChecked() and self.chk_udp_pst.isChecked():
            self.chk_udp_pst.blockSignals(True)
            self.chk_udp_pst.setChecked(False)
            self.chk_udp_pst.blockSignals(False)
        self._sync_pst_server_cfg_from_tcp_ui()
        self._sync_udp_pst_cfg_from_ui()
        self._sync_pst_target_push_cfg_from_ui()
        try:
            self.save_cfg_cb(self.cfg)
        except Exception as exc:
            self.logbuf.write("WARN", f"PST-Emulation live: Config speichern fehlgeschlagen: {exc}")
        ps = self.cfg.get("pst_server", {}) or {}
        if bool(ps.get("enabled")):
            try:
                self.pst.restart(
                    str(ps.get("listen_host", "0.0.0.0")),
                    int(ps.get("listen_port_az", 4001)),
                    int(ps.get("listen_port_el", 4002)),
                )
            except Exception as exc:
                self.logbuf.write("WARN", f"PST-TCP live: Neustart fehlgeschlagen: {exc}")
        else:
            try:
                self.pst.stop()
            except Exception as exc:
                self.logbuf.write("WARN", f"PST-TCP live: Stop fehlgeschlagen: {exc}")
        u = getattr(self, "_udp_pst", None)
        if u is not None:
            try:
                ui = self.cfg.get("ui", {}) or {}
                u.start(
                    enabled=bool(ui.get("udp_pst_enabled")),
                    port=int(ui.get("udp_pst_port", 12000)),
                    send_host=None,
                    listen_host=str(ui.get("udp_pst_listen_host", "127.0.0.1")),
                )
            except Exception as exc:
                self.logbuf.write("WARN", f"UDP PST live: {exc}")
        tp = getattr(self, "_pst_target_push", None)
        if tp is not None:
            try:
                ui = self.cfg.get("ui", {}) or {}
                tp.start(
                    enabled=bool(ui.get("pst_target_push_enabled", False)),
                    host=str(ui.get("pst_target_push_host", "127.0.0.1")),
                    port=int(ui.get("pst_target_push_port", 12000)),
                )
            except Exception as exc:
                self.logbuf.write("WARN", f"PST-Ziel-Push live: {exc}")
        if self.after_apply_cb:
            try:
                self.after_apply_cb()
            except Exception as exc:
                self.logbuf.write("WARN", f"PST-Emulation live: after_apply_cb: {exc}")
        self._tick_emulation_status()

    def _on_pst_tcp_emulation_toggled(self, _state: object = None) -> None:
        """SPID BIG-RAS an → UDP-PST aus; jede Änderung sofort auf Dienste anwenden."""
        if self.chk_pst_enabled.checkState() == Qt.CheckState.Checked:
            if self.chk_udp_pst.isChecked():
                self.chk_udp_pst.blockSignals(True)
                self.chk_udp_pst.setChecked(False)
                self.chk_udp_pst.blockSignals(False)
        self._apply_pst_emulation_live_from_ui()

    def _on_pst_target_push_toggled(self, _state: object = None) -> None:
        """PST-Ziel-Push umschalten und sofort auf den Dienst anwenden."""
        self._apply_pst_emulation_live_from_ui()

    def _sync_pst_target_push_cfg_from_ui(self) -> None:
        """PST-Ziel-Push-Felder → ``cfg['ui']``."""
        ui = self.cfg.setdefault("ui", {})
        ui["pst_target_push_enabled"] = bool(self.chk_pst_target_push.isChecked())
        ui["pst_target_push_host"] = self.ed_pst_target_push_host.text().strip() or "127.0.0.1"
        ui["pst_target_push_port"] = int(self.sp_pst_target_push_port.value())

    def _on_udp_pst_emulation_toggled(self, _state: object = None) -> None:
        """UDP-PST an → SPID-TCP aus; jede Änderung sofort auf Dienste anwenden."""
        if self.chk_udp_pst.checkState() == Qt.CheckState.Checked:
            if self.chk_pst_enabled.isChecked():
                self.chk_pst_enabled.blockSignals(True)
                self.chk_pst_enabled.setChecked(False)
                self.chk_pst_enabled.blockSignals(False)
        self._apply_pst_emulation_live_from_ui()

    def _update_status_on_open(self) -> None:
        """Statuszeile beim Öffnen: welche Achsen aktiv und online sind."""
        parts = []
        if self.chk_enable_az.isChecked():
            az_online = bool(getattr(self.ctrl.az, "online", False))
            parts.append(
                t("settings.status_az_active")
                + (t("settings.status_online") if az_online else t("settings.status_offline"))
            )
        if self.chk_enable_el.isChecked():
            el_online = bool(getattr(self.ctrl.el, "online", False))
            parts.append(
                t("settings.status_el_active")
                + (t("settings.status_online") if el_online else t("settings.status_offline"))
            )
        self.lbl_status.setText(" – ".join(parts) if parts else "")

    def _push_antenna_offsets_to_config(self) -> None:
        """Versatz-Spinboxen sofort in Config schreiben, damit Kompass sie nutzt."""
        try:
            self.cfg.setdefault("ui", {})["antenna_offsets_az"] = [
                float(self.sp_az_antoff_1.value()),
                float(self.sp_az_antoff_2.value()),
                float(self.sp_az_antoff_3.value()),
            ]
        except Exception:
            pass

    def _request_antenna_offsets_if_needed(self) -> None:
        """GETANTOFF/GETANGLE/GETANTNAME erneut anfordern (wichtig wenn Fenster vor HW-Verbindung geöffnet wurde)."""
        if not self.hw.is_connected():
            return
        # Ohne AZ-Rotor: keine Antennen-Bus-Befehle (Namen bleiben in der Config).
        if not self.chk_enable_az.isChecked():
            self._apply_antenna_names_from_config_only()
            return
        if hasattr(self.ctrl, "request_antenna_offsets"):
            self.ctrl.request_antenna_offsets()
        if hasattr(self.ctrl, "request_antenna_angles"):
            self.ctrl.request_antenna_angles()
        if hasattr(self.ctrl, "request_antenna_dipoles"):
            self.ctrl.request_antenna_dipoles()
        if hasattr(self.ctrl, "request_antenna_ranges"):
            self.ctrl.request_antenna_ranges()
        if hasattr(self.ctrl, "request_antenna_names"):
            self.ctrl.request_antenna_names()
        if hasattr(self.ctrl, "request_mast_height"):
            self.ctrl.request_mast_height()

    def _set_mast_height_and_wait(self, value_m: float) -> bool:
        """SETMASTHEIGHT senden und auf ACK warten."""
        result: list[bool | None] = [None]
        event_loop = QEventLoop(self)

        def on_done(ok: bool):
            result[0] = ok
            QMetaObject.invokeMethod(event_loop, b"quit", Qt.ConnectionType.QueuedConnection)

        safety_timer = QTimer(self)
        safety_timer.setSingleShot(True)
        safety_timer.timeout.connect(event_loop.quit)
        safety_timer.start(2500)
        self.ctrl.set_mast_height(float(value_m), on_done=on_done)
        event_loop.exec()
        safety_timer.stop()
        return result[0] is True

    def _set_antenna_offset_and_wait(self, axis: str, slot: int, value_deg: float) -> bool:
        """SETANTOFF senden und auf ACK warten. Gibt True nur bei gültigem ACK zurück."""
        result: list[bool | None] = [None]

        event_loop = QEventLoop(self)

        def on_done(ok: bool):
            result[0] = ok
            QMetaObject.invokeMethod(event_loop, b"quit", Qt.ConnectionType.QueuedConnection)

        safety_timer = QTimer(self)
        safety_timer.setSingleShot(True)
        safety_timer.timeout.connect(event_loop.quit)
        safety_timer.start(2500)  # Max. 2,5 s warten, sonst abbrechen
        self.ctrl.set_antenna_offset(axis, slot, value_deg, on_done=on_done)
        event_loop.exec()
        safety_timer.stop()
        return result[0] is True

    def _set_antenna_angle_and_wait(self, axis: str, slot: int, value_deg: float) -> bool:
        """SETANGLE senden und auf ACK warten. Gibt True nur bei gültigem ACK zurück."""
        result: list[bool | None] = [None]

        event_loop = QEventLoop(self)

        def on_done(ok: bool):
            result[0] = ok
            QMetaObject.invokeMethod(event_loop, b"quit", Qt.ConnectionType.QueuedConnection)

        safety_timer = QTimer(self)
        safety_timer.setSingleShot(True)
        safety_timer.timeout.connect(event_loop.quit)
        safety_timer.start(2500)
        self.ctrl.set_antenna_angle(axis, slot, value_deg, on_done=on_done)
        event_loop.exec()
        safety_timer.stop()
        return result[0] is True

    def _set_antenna_dipole_and_wait(self, axis: str, slot: int, value_enabled: bool) -> bool:
        """SETANTDP senden und auf ACK warten. Gibt True nur bei gültigem ACK zurück."""
        result: list[bool | None] = [None]

        event_loop = QEventLoop(self)

        def on_done(ok: bool):
            result[0] = ok
            QMetaObject.invokeMethod(event_loop, b"quit", Qt.ConnectionType.QueuedConnection)

        safety_timer = QTimer(self)
        safety_timer.setSingleShot(True)
        safety_timer.timeout.connect(event_loop.quit)
        safety_timer.start(2500)
        self.ctrl.set_antenna_dipole(axis, slot, value_enabled, on_done=on_done)
        event_loop.exec()
        safety_timer.stop()
        return result[0] is True

    def _set_antenna_range_and_wait(self, axis: str, slot: int, value_km: int) -> bool:
        """SETANTDIS senden und auf ACK warten. Gibt True nur bei gültigem ACK zurück."""
        result: list[bool | None] = [None]

        event_loop = QEventLoop(self)

        def on_done(ok: bool):
            result[0] = ok
            QMetaObject.invokeMethod(event_loop, b"quit", Qt.ConnectionType.QueuedConnection)

        safety_timer = QTimer(self)
        safety_timer.setSingleShot(True)
        safety_timer.timeout.connect(event_loop.quit)
        safety_timer.start(2500)
        self.ctrl.set_antenna_range(axis, slot, int(value_km), on_done=on_done)
        event_loop.exec()
        safety_timer.stop()
        return result[0] is True

    def eventFilter(self, obj, event) -> bool:
        """Verhindert Deaktivieren beider Achsen – mindestens AZ oder EL muss aktiv bleiben."""
        if obj not in (self.chk_enable_az, self.chk_enable_el):
            return super().eventFilter(obj, event)
        az = self.chk_enable_az.isChecked()
        el = self.chk_enable_el.isChecked()
        if event.type() == QEvent.Type.MouseButtonRelease:
            if obj == self.chk_enable_az and az and not el:
                return True
            if obj == self.chk_enable_el and el and not az:
                return True
        if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Select):
                if obj == self.chk_enable_az and az and not el:
                    return True
                if obj == self.chk_enable_el and el and not az:
                    return True
        return super().eventFilter(obj, event)

    def _build_rotor_profiles_page(self) -> QWidget:
        """Erster Settings-Tab: Rotor-Profile verwalten und aktivieren."""
        page = QWidget()
        vl = QVBoxLayout(page)
        self._lbl_profiles_intro = QLabel(t("settings.profiles_intro"))
        self._lbl_profiles_intro.setWordWrap(True)
        vl.addWidget(self._lbl_profiles_intro)

        gb_setup = QGroupBox(t("settings.group_commissioning"))
        self._gb_commissioning = gb_setup
        setup_lay = QVBoxLayout(gb_setup)
        self._lbl_commissioning_intro = QLabel(t("settings.commissioning_intro"))
        self._lbl_commissioning_intro.setWordWrap(True)
        setup_lay.addWidget(self._lbl_commissioning_intro)
        row_setup = QHBoxLayout()
        self.btn_commissioning = QPushButton(t("main.btn_commissioning"))
        self.btn_commissioning.setToolTip(tt("settings.commissioning_btn_tooltip"))
        self.btn_commissioning.clicked.connect(self._on_open_commissioning)
        row_setup.addWidget(self.btn_commissioning)
        row_setup.addStretch(1)
        setup_lay.addLayout(row_setup)
        vl.addWidget(gb_setup)

        gb = QGroupBox(t("settings.group_rotor_profile"))
        self._gb_rotor_profile = gb
        form = QVBoxLayout(gb)
        self.lbl_profile_active = QLabel("")
        form.addWidget(self.lbl_profile_active)
        self.lst_profiles = QListWidget()
        self.lst_profiles.setMinimumHeight(px_to_dip(self, 180))
        self.lst_profiles.currentRowChanged.connect(self._on_profile_list_row_changed)
        form.addWidget(self.lst_profiles)
        row = QHBoxLayout()
        self.btn_profile_new = QPushButton(t("settings.profile_btn_new"))
        self.btn_profile_copy = QPushButton(t("settings.profile_btn_copy"))
        self.btn_profile_rename = QPushButton(t("settings.profile_btn_rename"))
        self.btn_profile_delete = QPushButton(t("settings.profile_btn_delete"))
        self.btn_profile_activate = QPushButton(t("settings.profile_btn_activate"))
        self.btn_profile_export = QPushButton(t("settings.profile_btn_export"))
        self.btn_profile_import = QPushButton(t("settings.profile_btn_import"))
        self.btn_profile_new.setToolTip(tt("settings.profile_btn_new_tooltip"))
        self.btn_profile_copy.setToolTip(tt("settings.profile_btn_copy_tooltip"))
        self.btn_profile_rename.setToolTip(tt("settings.profile_btn_rename_tooltip"))
        self.btn_profile_delete.setToolTip(tt("settings.profile_btn_delete_tooltip"))
        self.btn_profile_activate.setToolTip(tt("settings.profile_btn_activate_tooltip"))
        self.btn_profile_export.setToolTip(tt("settings.profile_btn_export_tooltip"))
        self.btn_profile_import.setToolTip(tt("settings.profile_btn_import_tooltip"))
        self.btn_profile_new.clicked.connect(self._on_profile_new)
        self.btn_profile_copy.clicked.connect(self._on_profile_copy)
        self.btn_profile_rename.clicked.connect(self._on_profile_rename)
        self.btn_profile_delete.clicked.connect(self._on_profile_delete)
        self.btn_profile_activate.clicked.connect(self._on_profile_activate)
        self.btn_profile_export.clicked.connect(self._on_profile_export)
        self.btn_profile_import.clicked.connect(self._on_profile_import)
        row.addWidget(self.btn_profile_new)
        row.addWidget(self.btn_profile_copy)
        row.addWidget(self.btn_profile_rename)
        row.addWidget(self.btn_profile_delete)
        row.addWidget(self.btn_profile_activate)
        row.addStretch(1)
        form.addLayout(row)
        row2 = QHBoxLayout()
        row2.addWidget(self.btn_profile_export)
        row2.addWidget(self.btn_profile_import)
        row2.addStretch(1)
        form.addLayout(row2)
        vl.addWidget(gb)
        vl.addStretch(1)
        self.refresh_profiles_list()
        return page

    def _on_open_commissioning(self) -> None:
        """Öffnet denselben Inbetriebnahme-Assistenten wie Aktionen → Inbetriebnahme."""
        cb = getattr(self, "_open_commissioning_cb", None)
        if callable(cb):
            try:
                cb()
            except Exception:
                pass

    def refresh_profiles_list(self) -> None:
        """Profil-Liste und Aktiv-Label aus dem Index neu aufbauen."""
        from ..profile_store import load_index

        if not hasattr(self, "lst_profiles"):
            return
        self._profile_list_busy = True
        try:
            idx = load_index()
            active = str(idx.get("active_id") or "")
            profiles = list(idx.get("profiles") or [])
            cur_id = None
            item = self.lst_profiles.currentItem()
            if item is not None:
                cur_id = item.data(Qt.ItemDataRole.UserRole)
            self.lst_profiles.clear()
            select_row = 0
            for i, p in enumerate(profiles):
                pid = str(p.get("id") or "")
                name = str(p.get("name") or pid)
                mark = t("settings.profile_active_suffix") if pid == active else ""
                text = f"{name}{mark}"
                it = QListWidgetItem(text)
                it.setData(Qt.ItemDataRole.UserRole, pid)
                it.setData(Qt.ItemDataRole.UserRole + 1, bool(p.get("is_default")))
                self.lst_profiles.addItem(it)
                if cur_id and pid == cur_id:
                    select_row = i
                elif not cur_id and pid == active:
                    select_row = i
            if self.lst_profiles.count() > 0:
                self.lst_profiles.setCurrentRow(select_row)
            active_meta = next(
                (p for p in profiles if p.get("id") == active), None
            )
            aname = str((active_meta or {}).get("name") or active)
            self.lbl_profile_active.setText(
                t("settings.profile_active_label", name=aname)
            )
            self._update_profile_buttons()
        finally:
            self._profile_list_busy = False

    def _selected_profile_id(self) -> str | None:
        item = self.lst_profiles.currentItem() if hasattr(self, "lst_profiles") else None
        if item is None:
            return None
        pid = item.data(Qt.ItemDataRole.UserRole)
        return str(pid) if pid else None

    def _selected_profile_is_default(self) -> bool:
        item = self.lst_profiles.currentItem() if hasattr(self, "lst_profiles") else None
        if item is None:
            return True
        return bool(item.data(Qt.ItemDataRole.UserRole + 1))

    def _on_profile_list_row_changed(self, _row: int) -> None:
        if self._profile_list_busy:
            return
        self._update_profile_buttons()

    def _update_profile_buttons(self) -> None:
        from ..profile_store import get_active_profile_id

        pid = self._selected_profile_id()
        is_def = self._selected_profile_is_default()
        active = get_active_profile_id()
        self.btn_profile_rename.setEnabled(bool(pid))
        self.btn_profile_copy.setEnabled(bool(pid))
        self.btn_profile_export.setEnabled(bool(pid))
        self.btn_profile_delete.setEnabled(bool(pid) and not is_def)
        self.btn_profile_activate.setEnabled(bool(pid) and pid != active)

    def _on_profile_new(self) -> None:
        from ..profile_store import create_profile

        name, ok = QInputDialog.getText(
            self,
            t("settings.profile_dlg_new_title"),
            t("settings.profile_dlg_name_label"),
        )
        if not ok:
            return
        name = str(name or "").strip()
        if not name:
            QMessageBox.warning(
                self, t("settings.title"), t("settings.profile_err_empty_name")
            )
            return
        try:
            create_profile(name, clone_active=False)
        except Exception as exc:
            QMessageBox.warning(
                self,
                t("settings.title"),
                t("settings.profile_err_create", err=str(exc)),
            )
            return
        self.refresh_profiles_list()
        if callable(self._profiles_changed_cb):
            try:
                self._profiles_changed_cb()
            except Exception:
                pass

    def _on_profile_copy(self) -> None:
        from ..profile_store import (
            copy_profile,
            get_active_profile_id,
            get_profile_meta,
            save_active_config,
        )

        src_id = self._selected_profile_id()
        if not src_id:
            return
        meta = get_profile_meta(src_id) or {}
        src_name = str(meta.get("name") or src_id)
        suggested = t("settings.profile_copy_name_suggest", name=src_name)
        name, ok = QInputDialog.getText(
            self,
            t("settings.profile_dlg_copy_title"),
            t("settings.profile_dlg_name_label"),
            text=suggested,
        )
        if not ok:
            return
        name = str(name or "").strip()
        if not name:
            QMessageBox.warning(
                self, t("settings.title"), t("settings.profile_err_empty_name")
            )
            return
        try:
            # Aktives Profil: aktuelle In-Memory-Config mitkopieren
            if src_id == get_active_profile_id():
                save_active_config(self.cfg)
            new_id = copy_profile(src_id, name)
        except Exception as exc:
            QMessageBox.warning(
                self,
                t("settings.title"),
                t("settings.profile_err_copy", err=str(exc)),
            )
            return
        self.refresh_profiles_list()
        # Neue Kopie in der Liste anwählen
        for i in range(self.lst_profiles.count()):
            it = self.lst_profiles.item(i)
            if it is not None and it.data(Qt.ItemDataRole.UserRole) == new_id:
                self.lst_profiles.setCurrentRow(i)
                break
        if callable(self._profiles_changed_cb):
            try:
                self._profiles_changed_cb()
            except Exception:
                pass

    def _on_profile_rename(self) -> None:
        from ..profile_store import get_profile_meta, rename_profile

        pid = self._selected_profile_id()
        if not pid:
            return
        meta = get_profile_meta(pid) or {}
        old = str(meta.get("name") or pid)
        name, ok = QInputDialog.getText(
            self,
            t("settings.profile_dlg_rename_title"),
            t("settings.profile_dlg_name_label"),
            text=old,
        )
        if not ok:
            return
        name = str(name or "").strip()
        if not name:
            QMessageBox.warning(
                self, t("settings.title"), t("settings.profile_err_empty_name")
            )
            return
        try:
            rename_profile(pid, name)
        except Exception as exc:
            QMessageBox.warning(
                self,
                t("settings.title"),
                t("settings.profile_err_rename", err=str(exc)),
            )
            return
        self.refresh_profiles_list()
        if callable(self._profiles_changed_cb):
            try:
                self._profiles_changed_cb()
            except Exception:
                pass

    def _on_profile_delete(self) -> None:
        from ..profile_store import delete_profile, get_active_profile_id, get_profile_meta

        pid = self._selected_profile_id()
        if not pid or self._selected_profile_is_default():
            return
        meta = get_profile_meta(pid) or {}
        name = str(meta.get("name") or pid)
        ret = QMessageBox.question(
            self,
            t("settings.profile_dlg_delete_title"),
            t("settings.profile_dlg_delete_text", name=name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ret != QMessageBox.StandardButton.Yes:
            return
        was_active = pid == get_active_profile_id()
        try:
            delete_profile(pid)
        except Exception as exc:
            QMessageBox.warning(
                self,
                t("settings.title"),
                t("settings.profile_err_delete", err=str(exc)),
            )
            return
        self.refresh_profiles_list()
        if was_active and callable(self._switch_profile_cb):
            from ..profile_store import DEFAULT_PROFILE_ID

            self._switch_profile_cb(DEFAULT_PROFILE_ID)
        elif callable(self._profiles_changed_cb):
            try:
                self._profiles_changed_cb()
            except Exception:
                pass

    def _on_profile_activate(self) -> None:
        from ..profile_store import get_active_profile_id

        pid = self._selected_profile_id()
        if not pid or pid == get_active_profile_id():
            return
        if callable(self._switch_profile_cb):
            self._switch_profile_cb(pid)
        else:
            QMessageBox.information(
                self, t("settings.title"), t("settings.profile_err_no_switch_cb")
            )

    def _on_profile_export(self) -> None:
        from pathlib import Path

        from ..profile_store import (
            export_profile,
            get_active_profile_id,
            get_profile_meta,
            save_active_config,
        )

        pid = self._selected_profile_id()
        if not pid:
            return
        meta = get_profile_meta(pid) or {}
        name = str(meta.get("name") or pid)
        safe = "".join(c if c.isalnum() or c in "-_ " else "_" for c in name).strip() or pid
        suggested = f"{safe}.json"
        path, _ = QFileDialog.getSaveFileName(
            self,
            t("settings.profile_dlg_export_title"),
            suggested,
            t("settings.profile_file_filter"),
        )
        if not path:
            return
        try:
            if pid == get_active_profile_id():
                save_active_config(self.cfg)
            export_profile(pid, Path(path))
        except Exception as exc:
            QMessageBox.warning(
                self,
                t("settings.title"),
                t("settings.profile_err_export", err=str(exc)),
            )
            return
        QMessageBox.information(
            self,
            t("settings.title"),
            t("settings.profile_export_ok", name=name),
        )

    def _on_profile_import(self) -> None:
        from pathlib import Path

        from ..profile_store import import_profile

        path, _ = QFileDialog.getOpenFileName(
            self,
            t("settings.profile_dlg_import_title"),
            "",
            t("settings.profile_file_filter"),
        )
        if not path:
            return
        try:
            new_id = import_profile(Path(path))
        except Exception as exc:
            QMessageBox.warning(
                self,
                t("settings.title"),
                t("settings.profile_err_import", err=str(exc)),
            )
            return
        self.refresh_profiles_list()
        for i in range(self.lst_profiles.count()):
            it = self.lst_profiles.item(i)
            if it is not None and it.data(Qt.ItemDataRole.UserRole) == new_id:
                self.lst_profiles.setCurrentRow(i)
                break
        if callable(self._profiles_changed_cb):
            try:
                self._profiles_changed_cb()
            except Exception:
                pass
        QMessageBox.information(
            self,
            t("settings.title"),
            t("settings.profile_import_ok"),
        )

    def _on_settings_nav_changed(self, row: int) -> None:
        """Linke Liste → rechten Stacked-Inhalt umschalten und Tab-Aktionen auslösen."""
        if row < 0 or row >= self._settings_stack.count():
            return
        self._settings_stack.setCurrentIndex(row)
        self._on_settings_tab_shown(row)

    def _on_settings_tab_shown(self, row: int) -> None:
        """Beim Anzeigen eines Einstellungs-Tabs: laden / Timer starten."""
        if row == getattr(self, "_tab_profiles_index", -1):
            self.refresh_profiles_list()
        if row == getattr(self, "_tab_connections_index", -1):
            try:
                self._network_tab.on_tab_shown()
            except Exception:
                pass
        if row == getattr(self, "_tab_statistics_index", -1):
            self._start_calvalid_timer()
            QTimer.singleShot(0, self._load_strom_limits_from_bus)
        else:
            self._stop_calvalid_timer()
        if row == getattr(self, "_tab_antenna_index", -1):
            QTimer.singleShot(0, self._load_rotor_antenna_names_from_bus)
        if row == getattr(self, "_tab_controller_index", -1):
            # Sofort lesen; falls PC-USB/Link noch nicht bereit → nachziehen bis LED stimmt.
            QTimer.singleShot(0, self._load_controller_from_bus)
            self._schedule_controller_reload_when_connected(250)
        if row == getattr(self, "_tab_shortcuts_index", -1):
            self._shortcuts_tab.refresh_el_visibility()
            self.maybe_refresh_antenna_names_for_shortcuts_tab()
            QTimer.singleShot(0, self._shortcuts_tab.refresh_antenna_shortcut_row_labels)
            QTimer.singleShot(400, self._shortcuts_tab.refresh_antenna_shortcut_row_labels)
        if row == getattr(self, "_tab_update_index", -1):
            # Sofort GETWLAN, danach alle 2 s solange der Tab sichtbar ist.
            self._sync_update_tab_axes_visibility()
            QTimer.singleShot(0, self._refresh_softap_status)
            QTimer.singleShot(50, self._refresh_update_version_status)
            if not self._softap_poll_timer.isActive():
                self._softap_poll_timer.start()
        else:
            try:
                self._softap_poll_timer.stop()
            except Exception:
                pass

    def open_settings_tab(self, which: str) -> None:
        """Öffentliche Navigation: ``connections`` | ``controller`` | ``protocols`` | …"""
        key = str(which or "").strip().lower()
        idx_map = {
            "profiles": getattr(self, "_tab_profiles_index", 0),
            "connections": getattr(self, "_tab_connections_index", 2),
            "protocols": 3,  # settings.tab_rotor_emulation
            "controller": getattr(self, "_tab_controller_index", 6),
            "update": getattr(self, "_tab_update_index", 11),
        }
        row = int(idx_map.get(key, getattr(self, "_tab_connections_index", 2)))
        prev = -1
        try:
            prev = int(self._settings_nav.currentRow())
        except Exception:
            prev = -1
        try:
            self._settings_nav.setCurrentRow(row)
        except Exception:
            self._settings_stack.setCurrentIndex(row)
            self._on_settings_tab_shown(row)
        else:
            # Gleiche Zeile erneut: currentRowChanged feuert nicht → manuell.
            if prev == row:
                self._on_settings_tab_shown(row)
        self.show()
        self.raise_()
        self.activateWindow()

    def _softap_axis_enabled(self, axis: str) -> bool:
        ax = str(axis or "").strip().lower()
        if ax == "inc":
            return self._inclinometer_softap_available()
        try:
            if ax == "az":
                return bool(self.chk_enable_az.isChecked())
            if ax == "el":
                return bool(self.chk_enable_el.isChecked())
        except Exception:
            pass
        if ax == "az":
            return bool(getattr(self.ctrl, "enable_az", True))
        if ax == "el":
            return bool(getattr(self.ctrl, "enable_el", False))
        return False

    def _inclinometer_softap_available(self) -> bool:
        """True wenn Encoder-Typ 4 / Inklinometer am Bus (wie Config-Fenster)."""
        ctrl = self.ctrl
        if ctrl is None:
            return False
        try:
            if bool(getattr(ctrl, "inclinometer_connected", lambda: False)()):
                return True
        except Exception:
            pass
        try:
            if bool(getattr(ctrl, "encoder_type_known", False)) and int(
                getattr(ctrl, "encoder_type", -1)
            ) == 4:
                return True
        except (TypeError, ValueError):
            pass
        try:
            if bool(getattr(ctrl, "encoder_type_el_known", False)) and int(
                getattr(ctrl, "encoder_type_el", -1)
            ) == 4:
                return True
        except (TypeError, ValueError):
            pass
        # Nach Versionscheck: Zeile „Inklinometer“ sichtbar
        try:
            tab = getattr(self, "_update_tab", None)
            if tab is not None:
                widgets = getattr(tab, "_ver_row_widgets", {}).get("inc") or []
                if widgets and bool(widgets[0].isVisible()):
                    return True
        except Exception:
            pass
        return False

    def _sync_update_tab_axes_visibility(self) -> None:
        tab = getattr(self, "_update_tab", None)
        if tab is None or not hasattr(tab, "set_axes_visible"):
            return
        tab.set_axes_visible(
            az_on=self._softap_axis_enabled("az"),
            el_on=self._softap_axis_enabled("el"),
            inc_on=self._softap_axis_enabled("inc"),
        )

    def _slave_id_for_axis(self, axis: str) -> int:
        ax = str(axis or "").strip().lower()
        try:
            if ax == "el":
                dst = int(self.sp_slave_el.value())
            else:
                dst = int(self.sp_slave_az.value())
        except Exception:
            if ax == "el":
                dst = int(getattr(self.ctrl, "slave_el", 0) or 0)
            else:
                dst = int(getattr(self.ctrl, "slave_az", 0) or 0)
        return dst if dst > 0 else 0

    def _slave_dst_for_inc_softap(self) -> int:
        """Slave-ID der Achse mit Inklinometer (Typ 4), sonst EL dann AZ."""
        ctrl = self.ctrl
        prefer: str | None = None
        try:
            if bool(getattr(ctrl, "encoder_type_el_known", False)) and int(
                getattr(ctrl, "encoder_type_el", -1)
            ) == 4:
                prefer = "el"
        except (TypeError, ValueError):
            pass
        if prefer is None:
            try:
                if bool(getattr(ctrl, "encoder_type_known", False)) and int(
                    getattr(ctrl, "encoder_type", -1)
                ) == 4:
                    prefer = "az"
            except (TypeError, ValueError):
                pass
        if prefer is None:
            try:
                mw = self.parent()
                res = getattr(mw, "_firmware_compat_result", None) if mw is not None else None
                axis = str(getattr(res, "inclinometer_axis", "") or "").strip().upper()
                if axis in ("AZ", "EL"):
                    prefer = axis.lower()
            except Exception:
                pass
        if prefer is None:
            prefer = "el" if self._softap_axis_enabled("el") else "az"
        return self._slave_id_for_axis(prefer)

    def _slave_dst_for_softap(self, axis: str) -> int:
        ax = str(axis or "").strip().lower()
        if ax == "inc":
            return self._slave_dst_for_inc_softap()
        return self._slave_id_for_axis(ax)

    def _refresh_softap_status(self) -> None:
        """GETWLAN / GETINCWLAN → LED/Checkbox je sichtbarer Zeile im Update-Tab."""
        tab = getattr(self, "_update_tab", None)
        if tab is None:
            return
        self._sync_update_tab_axes_visibility()
        axes = [a for a in ("az", "el", "inc") if self._softap_axis_enabled(a)]
        if not axes:
            return
        if not bool(getattr(self.hw, "is_connected", lambda: False)()):
            for a in axes:
                tab.set_softap_active(a, False)
                tab.set_status(a, t("settings.update_status_offline"))
            return
        if not hasattr(self.ctrl, "sync_ui_command_response"):
            for a in axes:
                tab.set_status(a, t("settings.update_status_error"))
            return
        for a in axes:
            dst = self._slave_dst_for_softap(a)
            if dst <= 0:
                tab.set_softap_active(a, False)
                tab.set_status(a, t("settings.update_status_error"))
                continue
            if a == "inc":
                get_cmd, ack = "GETINCWLAN", "ACK_GETINCWLAN"
            else:
                get_cmd, ack = "GETWLAN", "ACK_GETWLAN"
            r = self.ctrl.sync_ui_command_response(
                dst, get_cmd, "0", ack, timeout_s=1.2
            )
            if not _sync_got_ack_value(r):
                tab.set_softap_active(a, False)
                tab.set_status(a, t("settings.update_status_error"))
                continue
            try:
                on = int(float(str(r).strip().split(";")[0].replace(",", "."))) != 0
            except Exception:
                on = False
            tab.set_softap_active(a, on)
            tab.set_status(
                a,
                t("settings.update_status_on") if on else t("settings.update_status_off"),
            )

    def _on_softap_toggled(self, axis: str, want_on: bool) -> None:
        """SETWLAN bzw. SETINCWLAN: SoftAP ist nicht persistent."""
        tab = getattr(self, "_update_tab", None)
        if tab is None:
            return
        ax = str(axis or "").strip().lower()
        if ax not in ("az", "el", "inc") or not self._softap_axis_enabled(ax):
            return
        if not bool(getattr(self.hw, "is_connected", lambda: False)()):
            tab.set_softap_active(ax, False)
            tab.set_status(ax, t("settings.update_status_offline"))
            return
        if not hasattr(self.ctrl, "sync_ui_command_response"):
            tab.set_status(ax, t("settings.update_status_error"))
            return
        dst = self._slave_dst_for_softap(ax)
        if dst <= 0:
            tab.set_status(ax, t("settings.update_status_error"))
            return
        tab.set_status(ax, t("settings.update_status_saving"))
        QApplication.processEvents()
        if ax == "inc":
            set_cmd, ack = "SETINCWLAN", "ACK_SETINCWLAN"
        else:
            set_cmd, ack = "SETWLAN", "ACK_SETWLAN"
        r = self.ctrl.sync_ui_command_response(
            dst,
            set_cmd,
            "1" if want_on else "0",
            ack,
            timeout_s=2.0,
        )
        if not _sync_got_ack_value(r):
            tab.set_status(ax, t("settings.update_status_error"))
            QTimer.singleShot(0, self._refresh_softap_status)
            return
        QTimer.singleShot(0, self._refresh_softap_status)

    def _open_softap_webflasher(self) -> None:
        QDesktopServices.openUrl(QUrl("http://192.168.4.1"))

    def _open_download_page(self) -> None:
        try:
            from ..app_update_check import download_page_url

            QDesktopServices.openUrl(QUrl(download_page_url()))
        except Exception:
            try:
                QDesktopServices.openUrl(QUrl("https://dk8.de/de/download/"))
            except Exception:
                pass

    def apply_firmware_compat_status(
        self,
        *,
        rotor_text: str = "",
        info_text: str = "",
        result=None,
        app_online: str | None = None,
    ) -> None:
        """Versionsvergleich im Update-Tab (von MainWindow oder lokalem Refresh)."""
        if app_online is not None:
            self._app_online_version = app_online or None
        self._apply_version_table_from_result(result, extra_info=info_text or rotor_text)

    def _refresh_update_version_status(self) -> None:
        """Bus + GitHub: Softwarestände im Update-Tab neu lesen."""
        tab = getattr(self, "_update_tab", None)
        if tab is None:
            return
        # Sofort „Prüfung…“ für App anzeigen
        try:
            from ..version import (
                APP_VERSION,
                CONTROLLER_FW_VERSION,
                INCLINOMETER_FW_VERSION,
                ROTOR_FW_VERSION,
            )

            tab.set_version_row(
                "app",
                current=f"v{APP_VERSION}",
                online=t("settings.update_ver_checking"),
                status_key="unknown",
                status_text=t("settings.update_ver_status_checking"),
            )

            for key, online in (
                ("controller", CONTROLLER_FW_VERSION),
                ("az", ROTOR_FW_VERSION),
                ("el", ROTOR_FW_VERSION),
                ("inc", INCLINOMETER_FW_VERSION),
            ):
                tab.set_version_row(
                    key,
                    current=t("settings.update_ver_checking"),
                    online=online,
                    status_key="unknown",
                    status_text=t("settings.update_ver_status_checking"),
                )
            if hasattr(tab, "clear_network_module_rows"):
                tab.clear_network_module_rows()
        except Exception:
            pass

        result = None
        try:
            from ..firmware_compat_check import run_compat_check

            result = run_compat_check(self.ctrl, self.cfg)
            mw = self.parent()
            if mw is not None and hasattr(mw, "_firmware_compat_result"):
                try:
                    mw._firmware_compat_result = result
                except Exception:
                    pass
        except Exception:
            result = None

        self._apply_version_table_from_result(result, extra_info="")
        self._fetch_app_online_version_for_update_tab()

    def _fetch_app_online_version_for_update_tab(self) -> None:
        import threading

        box: dict = {"remote": None, "done": False}

        def _work() -> None:
            try:
                from ..app_update_check import check_app_update_available
                from ..net_utils import check_internet

                if check_internet():
                    _avail, remote = check_app_update_available()
                    box["remote"] = remote
            except Exception:
                pass
            finally:
                box["done"] = True

        th = threading.Thread(target=_work, name="update-tab-app-ver", daemon=True)
        th.start()

        def _poll() -> None:
            if th.is_alive() or not box.get("done"):
                QTimer.singleShot(200, _poll)
                return
            remote = box.get("remote")
            self._app_online_version = str(remote) if remote else None
            self._apply_app_row_only()

        QTimer.singleShot(200, _poll)

    def _apply_app_row_only(self) -> None:
        tab = getattr(self, "_update_tab", None)
        if tab is None or not hasattr(tab, "set_version_row"):
            return
        from ..firmware_compat_check import version_tuple
        from ..version import APP_VERSION

        remote = self._app_online_version
        cur = f"v{APP_VERSION}"
        if remote:
            online = str(remote)
            tr, tl = version_tuple(remote), version_tuple(APP_VERSION)
            if tr is None or tl is None:
                sk, st = "unknown", t("settings.update_ver_status_unknown")
            elif tl >= tr:
                sk, st = "ok", t("settings.update_ver_status_ok")
            else:
                sk, st = "update", t("settings.update_ver_status_update")
        else:
            online = t("settings.update_ver_offline_hint")
            sk, st = "unknown", t("settings.update_ver_status_unknown")
        tab.set_version_row(
            "app", current=cur, online=online, status_key=sk, status_text=st
        )

    def _apply_version_table_from_result(self, result, *, extra_info: str = "") -> None:
        tab = getattr(self, "_update_tab", None)
        if tab is None or not hasattr(tab, "set_version_row"):
            return
        from ..firmware_compat_check import version_at_least, version_tuple
        from ..version import (
            CONTROLLER_FW_VERSION,
            INCLINOMETER_FW_VERSION,
            LAN_MODULE_FW_VERSION,
            ROTOR_FW_VERSION,
            WLAN_MODULE_FW_VERSION,
        )

        # Achsen-Sichtbarkeit
        rb = self.cfg.get("rotor_bus") if isinstance(self.cfg.get("rotor_bus"), dict) else {}
        if hasattr(self, "chk_enable_az") and hasattr(self, "chk_enable_el"):
            az_on = bool(self.chk_enable_az.isChecked())
            el_on = bool(self.chk_enable_el.isChecked())
        else:
            az_on = bool(rb.get("enable_az", True))
            el_on = bool(rb.get("enable_el", False))

        self._apply_app_row_only()

        # Controller
        cont_found = getattr(result, "controller_found", None) if result else None
        bus_offline = bool(
            result is not None
            and any(str(x).startswith("bus_offline") for x in (getattr(result, "info_lines", None) or []))
        )
        if bus_offline and not cont_found:
            tab.set_version_row(
                "controller",
                current=t("about.ver_no_bus"),
                online=CONTROLLER_FW_VERSION,
                status_key="offline",
                status_text=t("settings.update_ver_status_nobus"),
            )
        elif cont_found:
            tf, te = version_tuple(cont_found), version_tuple(CONTROLLER_FW_VERSION)
            if tf is not None and te is not None and tf > te:
                sk, st = "ok", t("settings.update_ver_status_newer")
            elif version_at_least(cont_found, CONTROLLER_FW_VERSION):
                sk, st = "ok", t("settings.update_ver_status_ok")
            else:
                sk, st = "update", t("settings.update_ver_status_update")
            tab.set_version_row(
                "controller",
                current=str(cont_found),
                online=CONTROLLER_FW_VERSION,
                status_key=sk,
                status_text=st,
            )
        else:
            tab.set_version_row(
                "controller",
                current=t("about.ver_na"),
                online=CONTROLLER_FW_VERSION,
                status_key="unknown",
                status_text=t("settings.update_ver_status_unknown"),
            )

        axes = {a.axis.upper(): a for a in (getattr(result, "rotor_axes", None) or [])} if result else {}

        def _fill_axis(key: str, axis_name: str, enabled: bool) -> None:
            if not enabled:
                tab.set_version_row(
                    key,
                    current=t("about.ver_na"),
                    online=ROTOR_FW_VERSION,
                    status_key="na",
                    status_text=t("about.ver_na"),
                    visible=False,
                )
                return
            ax = axes.get(axis_name.upper())
            if ax is None:
                tab.set_version_row(
                    key,
                    current=t("about.ver_na") if not bus_offline else t("about.ver_no_bus"),
                    online=ROTOR_FW_VERSION,
                    status_key="offline" if bus_offline else "unknown",
                    status_text=(
                        t("settings.update_ver_status_nobus")
                        if bus_offline
                        else t("settings.update_ver_status_unknown")
                    ),
                    visible=True,
                )
                return
            if ax.offline:
                tab.set_version_row(
                    key,
                    current=t("about.ver_offline"),
                    online=ROTOR_FW_VERSION,
                    status_key="offline",
                    status_text=t("settings.update_ver_status_offline"),
                    visible=True,
                )
                return
            found = ax.found
            if found:
                tf, te = version_tuple(found), version_tuple(ROTOR_FW_VERSION)
                if tf is not None and te is not None and tf > te:
                    sk, st = "ok", t("settings.update_ver_status_newer")
                elif version_at_least(found, ROTOR_FW_VERSION):
                    sk, st = "ok", t("settings.update_ver_status_ok")
                else:
                    sk, st = "update", t("settings.update_ver_status_update")
                tab.set_version_row(
                    key,
                    current=str(found),
                    online=ROTOR_FW_VERSION,
                    status_key=sk,
                    status_text=st,
                    visible=True,
                )
            else:
                tab.set_version_row(
                    key,
                    current=t("about.ver_fail"),
                    online=ROTOR_FW_VERSION,
                    status_key="update",
                    status_text=t("settings.update_ver_status_update"),
                    visible=True,
                )

        _fill_axis("az", "AZ", az_on)
        _fill_axis("el", "EL", el_on)

        # Inklinometer (GETINCVER)
        inc_found = getattr(result, "inclinometer_found", None) if result else None
        inc_ok = getattr(result, "inclinometer_ok", None) if result else None
        inc_axis = getattr(result, "inclinometer_axis", None) if result else None
        show_inc = bool(inc_found) or inc_ok is not None or any(
            str(x).startswith("inclinometer")
            for x in (getattr(result, "info_lines", None) or [])
        )
        if show_inc and inc_found:
            tf, te = version_tuple(inc_found), version_tuple(INCLINOMETER_FW_VERSION)
            if tf is not None and te is not None and tf > te:
                sk, st = "ok", t("settings.update_ver_status_newer")
            elif version_at_least(inc_found, INCLINOMETER_FW_VERSION):
                sk, st = "ok", t("settings.update_ver_status_ok")
            else:
                sk, st = "update", t("settings.update_ver_status_update")
            cur_txt = str(inc_found)
            if inc_axis:
                cur_txt = f"{inc_found} ({inc_axis})"
            tab.set_version_row(
                "inc",
                current=cur_txt,
                online=INCLINOMETER_FW_VERSION,
                status_key=sk,
                status_text=st,
                visible=True,
            )
        elif show_inc:
            tab.set_version_row(
                "inc",
                current=t("about.ver_fail"),
                online=INCLINOMETER_FW_VERSION,
                status_key="unknown",
                status_text=t("settings.update_ver_status_unknown"),
                visible=True,
            )
        else:
            tab.set_version_row(
                "inc",
                current=t("about.ver_na"),
                online=INCLINOMETER_FW_VERSION,
                status_key="na",
                status_text=t("about.ver_na"),
                visible=False,
            )

        # DK8DE WLAN-/LAN-Module: je Modul eine eigene Zeile
        mods = list(getattr(result, "modules", None) or []) if result else []
        module_rows: list[dict] = []
        for kind, expected, type_key in (
            ("wlan", WLAN_MODULE_FW_VERSION, "settings.update_ver_wlan"),
            ("lan", LAN_MODULE_FW_VERSION, "settings.update_ver_lan"),
        ):
            type_lbl = t(type_key)
            for m in mods:
                if str(getattr(m, "kind", "")) != kind:
                    continue
                label = str(getattr(m, "label", "") or getattr(m, "uid", "") or "?")
                host = str(getattr(m, "host", "") or "").strip()
                tip = f"{type_lbl}" + (f" · {host}" if host else "")
                if getattr(m, "offline", False) or not getattr(m, "found", None):
                    module_rows.append(
                        {
                            "name": label,
                            "tooltip": tip,
                            "current": t("about.ver_offline"),
                            "online": expected,
                            "status_key": "offline",
                            "status_text": t("settings.update_ver_status_offline"),
                        }
                    )
                    continue
                found = str(m.found)
                tf, te = version_tuple(found), version_tuple(expected)
                if tf is not None and te is not None and tf > te:
                    sk, st = "ok", t("settings.update_ver_status_newer")
                elif bool(getattr(m, "ok", False)):
                    sk, st = "ok", t("settings.update_ver_status_ok")
                else:
                    sk, st = "update", t("settings.update_ver_status_update")
                module_rows.append(
                    {
                        "name": label,
                        "tooltip": tip,
                        "current": found,
                        "online": expected,
                        "status_key": sk,
                        "status_text": st,
                    }
                )
        if hasattr(tab, "set_network_module_rows"):
            tab.set_network_module_rows(module_rows)

        parts: list[str] = []
        if extra_info and str(extra_info).strip():
            parts.append(str(extra_info).strip())
        if result is not None:
            for line in getattr(result, "info_lines", []) or []:
                s = str(line)
                if s.startswith("inclinometer_pin:"):
                    parts.append(
                        t("fw.info_inclinometer", expected=INCLINOMETER_FW_VERSION)
                    )
                elif s.startswith("inclinometer:") and not inc_found:
                    parts.append(
                        t("fw.info_inclinometer", expected=INCLINOMETER_FW_VERSION)
                    )
                elif s.startswith("module_mismatch:"):
                    # module_mismatch:kind:label:found:expected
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
                # wlan_pin/lan_pin: nicht mehr als Extra-Text — steht schon in den Modulzeilen
        try:
            tab.set_fw_extra_info("\n".join(parts))
        except Exception:
            pass
        try:
            self._sync_update_tab_axes_visibility()
        except Exception:
            pass

    def refresh_nav_theme(self) -> None:
        """Nach globalem Palette-/Style-Wechsel (z. B. Force-Dark): linke Tab-Leiste neu einfärben."""
        if not hasattr(self, "_settings_nav"):
            return
        self._apply_settings_nav_style()

    def _apply_settings_nav_style(self) -> None:
        """Sidebar wie große Kacheln; Farben aus der App-Palette.

        Unter Windows liefert ``self.palette()`` am Top-Level-Dialog oft noch das
        helle Systemschema, während ``QApplication.palette()`` nach erzwungenem
        Dark-Mode korrekt dunkel ist — daher immer die Anwendungspalette.
        """
        app = QApplication.instance()
        p = app.palette() if isinstance(app, QApplication) else self.palette()

        def _hex(c: QColor) -> str:
            return c.name(QColor.NameFormat.HexRgb)

        nav_bg = _hex(p.color(QPalette.ColorRole.Window))
        item_bg = _hex(p.color(QPalette.ColorRole.Base))
        sel_bg = _hex(p.color(QPalette.ColorRole.Highlight))
        sel_fg = _hex(p.color(QPalette.ColorRole.HighlightedText))
        fg = _hex(p.color(QPalette.ColorRole.WindowText))
        sep = "#787878"

        # Feste Zeilenhöhe 45 px (DIP); Hover dunkelgrau mit heller Schrift (nicht Weiß auf Weiß)
        row_h = px_to_dip(self, 45)
        pad_x = px_to_dip(self, 8)
        pad_right_line = px_to_dip(self, 10)
        gap = px_to_dip(self, 2)
        rad = px_to_dip(self, 3)
        hover_bg = "#4f4f4f"
        hover_fg = "#eaeaea"

        self._settings_nav_wrap.setStyleSheet(f"background-color: {nav_bg};")
        self._settings_nav.setStyleSheet(
            f"""
            QListWidget {{
                background-color: {nav_bg};
                border: none;
                border-right: 1px solid {sep};
                outline: none;
                padding-right: {pad_right_line}px;
            }}
            QListWidget::item {{
                background-color: {item_bg};
                color: {fg};
                padding: 0 {pad_x}px;
                margin: {gap}px 4px;
                border-radius: {rad}px;
                min-height: {row_h}px;
                max-height: {row_h}px;
            }}
            QListWidget::item:selected {{
                background-color: {sel_bg};
                color: {sel_fg};
            }}
            QListWidget::item:hover:!selected {{
                background-color: {hover_bg};
                color: {hover_fg};
            }}
            """
        )
        # Repolish im nächsten Tick: zu früh in __init__ kann w.style() noch auf freigegebenen QStyle zeigen.
        QTimer.singleShot(0, self._repolish_settings_nav_widgets)

    def _repolish_settings_nav_widgets(self) -> None:
        """Nach Windows-Theme-Wechsel Stylesheet der Tabliste erzwingen (native Cache)."""
        app = QApplication.instance()
        for w in (
            getattr(self, "_settings_nav_wrap", None),
            getattr(self, "_settings_nav", None),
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
        nav = getattr(self, "_settings_nav", None)
        if nav is not None:
            # QListWidget erbt QAbstractItemView.update(index) — nicht QWidget.update().
            QWidget.update(nav)

    def _update_antenna_visibility(self) -> None:
        self._update_strom_cal_sections_visibility()
        show = self.chk_enable_az.isChecked()
        self.gb_antenna_az.setVisible(show)
        self.gb_antenna_misc.setVisible(show)
        try:
            item = self._settings_nav.item(self._tab_antenna_index)
            if item is not None:
                item.setHidden(not show)
            if not show and self._settings_nav.currentRow() == self._tab_antenna_index:
                self._settings_nav.setCurrentRow(0)
        except Exception:
            pass
        self._update_antenna_offset_enabled()
        if not show:
            # Nur EL: keine GETANTNAME — Namen aus Config/Defaults halten.
            self._apply_antenna_names_from_config_only()
        else:
            # AZ wieder aktiv: Bus-Namen neu laden dürfen.
            self._antenna_names_bus_read_ok = False
            QTimer.singleShot(0, self._load_rotor_antenna_names_from_bus)
        self._update_park_home_visibility()

    def _update_park_home_visibility(self) -> None:
        """Parkwinkel-Felder nur für aktive Achsen zeigen."""
        if not hasattr(self, "sp_park_az"):
            return
        az_on = bool(self.chk_enable_az.isChecked())
        el_on = bool(self.chk_enable_el.isChecked())
        self._lbl_park_az.setVisible(az_on)
        self.sp_park_az.setVisible(az_on)
        self._lbl_park_el.setVisible(el_on)
        self.sp_park_el.setVisible(el_on)

    @staticmethod
    def _home_deg_from_axis(axis) -> float | None:
        d10 = getattr(axis, "home_pos_d10", None)
        if d10 is None:
            return None
        try:
            return float(d10) / 10.0
        except (TypeError, ValueError):
            return None

    def _set_park_spin_value(self, spin: QDoubleSpinBox, deg: float | None) -> None:
        self._park_home_suppress = True
        try:
            if deg is None:
                spin.setValue(0.0)
            else:
                spin.setValue(max(spin.minimum(), min(spin.maximum(), float(deg))))
        finally:
            self._park_home_suppress = False

    def _fill_park_home_from_cache(self) -> None:
        """Parkwinkel aus Controller-Cache in die Spinboxen (ohne Bus)."""
        if not hasattr(self, "sp_park_az"):
            return
        az_deg = self._home_deg_from_axis(getattr(self.ctrl, "az", None))
        el_deg = self._home_deg_from_axis(getattr(self.ctrl, "el", None))
        if self.chk_enable_az.isChecked() and az_deg is not None:
            self._set_park_spin_value(self.sp_park_az, az_deg)
            self._snapshot_home_az = float(az_deg)
        if self.chk_enable_el.isChecked() and el_deg is not None:
            self._set_park_spin_value(self.sp_park_el, el_deg)
            self._snapshot_home_el = float(el_deg)

    def _load_park_home_from_bus(self) -> None:
        """GETHOMEPOS für aktive Achsen; Felder + Snapshot setzen. Ohne Änderung kein SET."""
        if not hasattr(self, "sp_park_az"):
            return
        self._fill_park_home_from_cache()
        if not bool(getattr(self.hw, "is_connected", lambda: False)()):
            return
        if not hasattr(self.ctrl, "sync_ui_command_response"):
            try:
                self.ctrl.request_home_pos(
                    az=bool(self.chk_enable_az.isChecked()),
                    el=bool(self.chk_enable_el.isChecked()),
                )
            except Exception:
                pass
            QTimer.singleShot(400, self._fill_park_home_from_cache)
            return

        def _parse_deg(raw: str | None) -> float | None:
            if raw is None or not _sync_got_ack_value(raw):
                return None
            try:
                return float(str(raw).strip().replace(",", ".").split(";")[0])
            except (TypeError, ValueError):
                return None

        c = self.ctrl
        if self.chk_enable_az.isChecked():
            try:
                dst = int(self.sp_slave_az.value())
            except Exception:
                dst = int(getattr(c, "slave_az", 0) or 0)
            if dst > 0:
                r = c.sync_ui_command_response(
                    dst, "GETHOMEPOS", "0", "ACK_GETHOMEPOS", timeout_s=1.0
                )
                deg = _parse_deg(r)
                if deg is not None:
                    try:
                        c.remember_home_pos_deg(c.az, deg)
                    except Exception:
                        pass
                    self._set_park_spin_value(self.sp_park_az, deg)
                    self._snapshot_home_az = float(deg)
        if self.chk_enable_el.isChecked():
            try:
                dst = int(self.sp_slave_el.value())
            except Exception:
                dst = int(getattr(c, "slave_el", 0) or 0)
            if dst > 0:
                r = c.sync_ui_command_response(
                    dst, "GETHOMEPOS", "0", "ACK_GETHOMEPOS", timeout_s=1.0
                )
                deg = _parse_deg(r)
                if deg is not None:
                    try:
                        c.remember_home_pos_deg(c.el, deg)
                    except Exception:
                        pass
                    self._set_park_spin_value(self.sp_park_el, deg)
                    self._snapshot_home_el = float(deg)

    @staticmethod
    def _format_home_pos_param(deg: float) -> str:
        txt = f"{float(deg):.1f}".rstrip("0").rstrip(".")
        if not txt or txt == "-0":
            txt = "0"
        return txt

    def _home_value_changed(self, snap: float | None, cur: float) -> bool:
        if snap is None:
            # Noch nie vom Bus gelesen → nicht schreiben (nur auslesen beim Öffnen).
            return False
        return abs(float(snap) - float(cur)) > 0.05

    def _save_park_home_if_changed(self) -> bool:
        """SETHOMEPOS nur wenn Winkel gegenüber Snapshot geändert; sonst nichts schreiben."""
        if not hasattr(self, "sp_park_az"):
            return True
        if not bool(getattr(self.hw, "is_connected", lambda: False)()):
            return True
        if not hasattr(self.ctrl, "sync_ui_command_response"):
            return True
        c = self.ctrl
        all_ok = True

        if self.chk_enable_az.isChecked():
            cur = float(self.sp_park_az.value())
            if self._home_value_changed(self._snapshot_home_az, cur):
                try:
                    dst = int(self.sp_slave_az.value())
                except Exception:
                    dst = int(getattr(c, "slave_az", 0) or 0)
                if dst > 0:
                    self.lbl_status.setText(t("settings.park_home_saving_az"))
                    QApplication.processEvents()
                    r = c.sync_ui_command_response(
                        dst,
                        "SETHOMEPOS",
                        self._format_home_pos_param(cur),
                        "ACK_SETHOMEPOS",
                        timeout_s=1.2,
                    )
                    if _sync_got_ack_value(r):
                        self._snapshot_home_az = cur
                        try:
                            c.remember_home_pos_deg(c.az, cur)
                        except Exception:
                            pass
                    else:
                        all_ok = False

        if self.chk_enable_el.isChecked():
            cur = float(self.sp_park_el.value())
            if self._home_value_changed(self._snapshot_home_el, cur):
                try:
                    dst = int(self.sp_slave_el.value())
                except Exception:
                    dst = int(getattr(c, "slave_el", 0) or 0)
                if dst > 0:
                    self.lbl_status.setText(t("settings.park_home_saving_el"))
                    QApplication.processEvents()
                    r = c.sync_ui_command_response(
                        dst,
                        "SETHOMEPOS",
                        self._format_home_pos_param(cur),
                        "ACK_SETHOMEPOS",
                        timeout_s=1.2,
                    )
                    if _sync_got_ack_value(r):
                        self._snapshot_home_el = cur
                        try:
                            c.remember_home_pos_deg(c.el, cur)
                        except Exception:
                            pass
                    else:
                        all_ok = False
        return all_ok

    # Stromschwellen SETIWARN/SETIMAX: UI in mA, Bus in mV (1 A = 130 mV), wie Rotor-Konfiguration.
    _STROM_MV_PER_A = 130.0

    @classmethod
    def _strom_ma_to_mv(cls, ma: int) -> int:
        return int(round(float(ma) * cls._STROM_MV_PER_A / 1000.0))

    @classmethod
    def _strom_mv_to_ma(cls, mv: int) -> int:
        return int(round(float(mv) * 10000.0 / 1300.0))

    def _load_strom_limits_from_bus(self) -> None:
        """GETIWARN/GETIMAX von AZ/EL lesen und SpinBoxes setzen."""
        if not hasattr(self, "sp_iwarn_az"):
            return
        if not bool(getattr(self.hw, "is_connected", lambda: False)()):
            return
        if not hasattr(self.ctrl, "sync_ui_command_response"):
            return
        c = self.ctrl

        def _read_pair(dst: int) -> tuple[int | None, int | None]:
            if dst <= 0:
                return None, None
            r_w = c.sync_ui_command_response(dst, "GETIWARN", "0", "ACK_GETIWARN", timeout_s=1.2)
            r_m = c.sync_ui_command_response(dst, "GETIMAX", "0", "ACK_GETIMAX", timeout_s=1.2)
            warn_ma = imax_ma = None
            if _sync_got_ack_value(r_w):
                try:
                    warn_ma = self._strom_mv_to_ma(int(float(str(r_w).split(";")[0].replace(",", "."))))
                except (TypeError, ValueError):
                    pass
            if _sync_got_ack_value(r_m):
                try:
                    imax_ma = self._strom_mv_to_ma(int(float(str(r_m).split(";")[0].replace(",", "."))))
                except (TypeError, ValueError):
                    pass
            return warn_ma, imax_ma

        if self.chk_enable_az.isChecked():
            try:
                dst = int(self.sp_slave_az.value())
            except Exception:
                dst = int(getattr(c, "slave_az", 0) or 0)
            w, m = _read_pair(dst)
            if w is not None:
                self.sp_iwarn_az.setValue(max(100, min(10000, int(w))))
                self._snapshot_iwarn_az = int(self.sp_iwarn_az.value())
            if m is not None:
                self.sp_imax_az.setValue(max(100, min(10000, int(m))))
                self._snapshot_imax_az = int(self.sp_imax_az.value())
        if self.chk_enable_el.isChecked():
            try:
                dst = int(self.sp_slave_el.value())
            except Exception:
                dst = int(getattr(c, "slave_el", 0) or 0)
            w, m = _read_pair(dst)
            if w is not None:
                self.sp_iwarn_el.setValue(max(100, min(10000, int(w))))
                self._snapshot_iwarn_el = int(self.sp_iwarn_el.value())
            if m is not None:
                self.sp_imax_el.setValue(max(100, min(10000, int(m))))
                self._snapshot_imax_el = int(self.sp_imax_el.value())

    def _save_strom_limits_if_changed(self) -> bool:
        """SETIWARN/SETIMAX nur bei Änderung gegenüber Snapshot schreiben."""
        if not hasattr(self, "sp_iwarn_az"):
            return True
        if not bool(getattr(self.hw, "is_connected", lambda: False)()):
            return True
        if not hasattr(self.ctrl, "sync_ui_command_response"):
            return True
        c = self.ctrl
        all_ok = True

        def _write(dst: int, cmd: str, ma: int, snap_attr: str) -> bool:
            snap = getattr(self, snap_attr, None)
            if snap is None:
                return True
            if int(snap) == int(ma):
                return True
            if dst <= 0:
                return True
            self.lbl_status.setText(t("settings.strom_limits_saving"))
            QApplication.processEvents()
            mv = self._strom_ma_to_mv(int(ma))
            r = c.sync_ui_command_response(dst, cmd, str(mv), f"ACK_{cmd}", timeout_s=1.5)
            if _sync_got_ack_value(r):
                setattr(self, snap_attr, int(ma))
                return True
            return False

        if self.chk_enable_az.isChecked():
            try:
                dst = int(self.sp_slave_az.value())
            except Exception:
                dst = int(getattr(c, "slave_az", 0) or 0)
            if not _write(dst, "SETIWARN", int(self.sp_iwarn_az.value()), "_snapshot_iwarn_az"):
                all_ok = False
            if not _write(dst, "SETIMAX", int(self.sp_imax_az.value()), "_snapshot_imax_az"):
                all_ok = False
        if self.chk_enable_el.isChecked():
            try:
                dst = int(self.sp_slave_el.value())
            except Exception:
                dst = int(getattr(c, "slave_el", 0) or 0)
            if not _write(dst, "SETIWARN", int(self.sp_iwarn_el.value()), "_snapshot_iwarn_el"):
                all_ok = False
            if not _write(dst, "SETIMAX", int(self.sp_imax_el.value()), "_snapshot_imax_el"):
                all_ok = False
        return all_ok

    def _update_antenna_offset_enabled(self) -> None:
        """Versatz-Felder aktivieren: Daten vom Rotor ODER Giveup. Nur AZ."""
        if not hasattr(self, "_antenna_offset_spinboxes_az"):
            return
        az_ready = False
        try:
            if self.chk_enable_az.isChecked():
                az = self.ctrl.az
                az_ready = all(
                    getattr(az, a, None) is not None
                    for a in (
                        "antoff1",
                        "antoff2",
                        "antoff3",
                        "angle1",
                        "angle2",
                        "angle3",
                    )
                )
        except Exception:
            pass
        az_enabled = self.chk_enable_az.isChecked() and (
            az_ready or bool(getattr(self, "_antenna_giveup_done", False))
        )
        for sp in self._antenna_offset_spinboxes_az:
            sp.setEnabled(az_enabled)
        for sp in self._antenna_angle_spinboxes_az:
            sp.setEnabled(az_enabled)
        for sp in self._antenna_range_spinboxes_az:
            sp.setEnabled(az_enabled)
        for chk in getattr(self, "_antenna_dipole_checkboxes_az", []):
            chk.setEnabled(az_enabled)
        # Namen: editierbar sobald AZ aktiv (Speichern → SETANTNAME am Rotor)
        names_en = bool(self.chk_enable_az.isChecked())
        for ed in self._antenna_name_edits_az:
            ed.setEnabled(names_en)

    def _tick_hw_link_state(self) -> None:
        """Periodisch: Verbindungsabhängige Buttons + Antennennamen (Rotor)."""
        self._update_strom_cal_buttons_enabled()
        self._update_antenna_offset_enabled()
        self.update_encoder_dependent_ui()
        self._update_weather_tab_visibility()

    def _wind_sensor_available_for_ui(self) -> bool:
        """True wenn Wind-Anzeige/Sensor aktiv (gleiche Logik wie Hauptfenster-Wetterbutton)."""
        wind_known = bool(getattr(self.ctrl, "wind_enabled_known", False))
        wind_on = bool(getattr(self.ctrl, "wind_enabled", False)) if wind_known else False
        if not wind_on and not wind_known and hasattr(self.ctrl, "az"):
            tel = getattr(self.ctrl.az, "telemetry", None)
            if tel is not None:
                has_wind = (
                    getattr(tel, "wind_kmh", None) is not None
                    or getattr(tel, "wind_dir_deg", None) is not None
                )
                if has_wind:
                    wind_on = True
        return bool(wind_on)

    def _update_weather_tab_visibility(self) -> None:
        """Tab „Wetter“ immer sichtbar; Wind-Warnungen nur bei Checkbox Windmesser."""
        try:
            idx = getattr(self, "_tab_weather_index", -1)
            item = self._settings_nav.item(idx)
            if item is not None:
                item.setHidden(False)
            tab = getattr(self, "_weather_tab", None)
            if tab is None:
                return
            # Wind nur Encoder-Typ 1/2; bei unbekanntem Typ: Absolut 3/4/5 ausschließen
            available = True
            try:
                from ..rotor_setup_steps import wind_alerts_allowed

                enc = getattr(self.ctrl, "encoder_type", None)
                known = bool(getattr(self.ctrl, "encoder_type_known", False))
                if known:
                    available = wind_alerts_allowed(enc)
                else:
                    available = not self._rotor_has_abs_encoder_type3()
            except Exception:
                available = not self._rotor_has_abs_encoder_type3()
            if hasattr(tab, "set_wind_enable_available"):
                tab.set_wind_enable_available(available)
            # Bereich „Wind“ folgt nur der Checkbox (nicht dem aktuellen Rotor-Status)
            if hasattr(tab, "_sync_wind_section_from_checkbox"):
                tab._sync_wind_section_from_checkbox()
            elif hasattr(tab, "set_wind_section_visible"):
                want = bool(tab.wind_enable_wanted()) if hasattr(tab, "wind_enable_wanted") else False
                tab.set_wind_section_visible(want)
        except Exception:
            pass

    def _sync_weather_wind_enable_from_ctrl(self) -> None:
        """Checkbox an GETWINDENABLE angleichen; sonst Default aus."""
        tab = getattr(self, "_weather_tab", None)
        if tab is None or not hasattr(tab, "set_wind_enable_checked"):
            return
        wind_known = bool(getattr(self.ctrl, "wind_enabled_known", False))
        checked = bool(getattr(self.ctrl, "wind_enabled", False)) if wind_known else False
        tab.set_wind_enable_checked(checked)
        self._snapshot_wind_enable = bool(tab.wind_enable_wanted())

    def _save_wind_enable_if_changed(self) -> bool:
        """SETWINDENABLE am AZ-Slave nur bei Änderung gegenüber Snapshot."""
        tab = getattr(self, "_weather_tab", None)
        if tab is None or not hasattr(tab, "wind_enable_wanted"):
            return True
        if not bool(getattr(self.hw, "is_connected", lambda: False)()):
            return True
        if self._rotor_has_abs_encoder_type3():
            return True
        if not hasattr(self.ctrl, "sync_ui_command_response"):
            return True
        want = bool(tab.wind_enable_wanted())
        snap = getattr(self, "_snapshot_wind_enable", None)
        if snap is not None and bool(snap) == want:
            return True
        try:
            dst = int(self.sp_slave_az.value())
        except Exception:
            dst = int(getattr(self.ctrl, "slave_az", 0) or 0)
        if dst <= 0:
            return True
        self.lbl_status.setText(t("settings.weather_wind_enable_saving"))
        QApplication.processEvents()
        r = self.ctrl.sync_ui_command_response(
            dst,
            "SETWINDENABLE",
            "1" if want else "0",
            "ACK_SETWINDENABLE",
            timeout_s=1.5,
        )
        if not _sync_got_ack_value(r):
            return False
        self._snapshot_wind_enable = want
        if hasattr(self.ctrl, "set_wind_enabled_from_value"):
            try:
                self.ctrl.set_wind_enabled_from_value(1 if want else 0)
            except Exception:
                pass
        return True

    def _sync_pst_server_cfg_from_tcp_ui(self) -> None:
        """PST-TCP-Gruppe → ``cfg['pst_server']`` und ``ui.udp_pst_enabled`` (ohne vollständigen Speichern-Dialog)."""
        self.cfg.setdefault("pst_server", {})
        self.cfg["pst_server"]["enabled"] = bool(self.chk_pst_enabled.isChecked())
        self.cfg["pst_server"]["listen_host"] = self.ed_listen_host.text().strip()
        self.cfg["pst_server"]["listen_port_az"] = int(self.sp_listen_port_az.value())
        self.cfg["pst_server"]["listen_port_el"] = int(self.sp_listen_port_el.value())
        shortest = self._az_shortest_checked()
        self.cfg["pst_server"]["az_shortest_path"] = shortest
        self.cfg["pst_server"]["az_report_mod360"] = bool(
            self.chk_pst_az_report_mod360.isChecked() and shortest
        )
        self.cfg.setdefault("ui", {})["udp_pst_enabled"] = bool(self.chk_udp_pst.isChecked())

    def _az_shortest_checked(self) -> bool:
        """Globaler Haken „Kürzerer Weg“ (gilt für alle Emulationsprotokolle)."""
        chk = getattr(self, "chk_az_shortest_path", None)
        if chk is not None:
            return bool(chk.isChecked())
        return bool((self.cfg.get("ui") or {}).get("az_shortest_path", False))

    def _apply_global_az_shortest_to_cfg(self) -> None:
        """Schreibt den globalen „Kürzerer Weg“ in ui und alle Protokoll-Sektionen."""
        shortest = self._az_shortest_checked()
        ui = self.cfg.setdefault("ui", {})
        ui["az_shortest_path"] = shortest
        ui["udp_pst_az_shortest_path"] = shortest
        for sec_name in (
            "pst_server",
            "rotctld_server",
            "gs232_server",
            "easycomm_server",
            "dcu1_server",
            "n1mm_rotor",
        ):
            sec = self.cfg.setdefault(sec_name, {})
            if isinstance(sec, dict):
                sec["az_shortest_path"] = shortest

    def _tick_pst_tcp_status(self) -> None:
        """Status-LED und Bind-Text für den PST-TCP-Emulationsdienst."""
        try:
            pst_on = bool(getattr(self.pst, "running", False))
        except Exception:
            pst_on = False
        self._led_pst_tcp_running.set_state(pst_on)
        host = (self.ed_listen_host.text() or "").strip() or "0.0.0.0"
        try:
            paz = int(self.sp_listen_port_az.value())
            pel = int(self.sp_listen_port_el.value())
        except Exception:
            paz, pel = 4001, 4002
        self._lbl_pst_tcp_bind.setText(t("settings.pst_tcp_bind_detail", host=host, az=paz, el=pel))

    def _tick_emulation_status(self) -> None:
        self._tick_pst_tcp_status()
        self._tick_udp_pst_status()
        self._tick_rotctld_status()
        self._tick_proto_tcp_status("gs232", "_gs232_server", 4003)
        self._tick_proto_tcp_status("easycomm", "_easycomm_server", 4535)
        self._tick_proto_tcp_status("dcu1", "_dcu1_server", 4004)
        self._tick_n1mm_status()
        self._tick_map_webserver_status()

    def _build_proto_tcp_group(
        self,
        *,
        cfg_key: str,
        prefix: str,
        group_key: str,
        info_key: str,
        enabled_key: str,
        enabled_tt: str,
        host_tt: str,
        port_label_key: str,
        port_tt: str,
        led_tt: str,
        default_port: int,
        ip_w: int,
        led_d: int,
        on_toggled,
    ) -> QGroupBox:
        """Gemeinsame UI-Gruppe für GS-232B / EasyComm / DCU-1 TCP-Server."""
        sec = self.cfg.get(cfg_key, {}) or {}
        lbl_info = QLabel(t(info_key))
        lbl_info.setWordWrap(True)
        chk_en = QCheckBox(t(enabled_key))
        chk_en.setChecked(bool(sec.get("enabled", False)))
        chk_en.setToolTip(tt(enabled_tt))
        chk_mod = QCheckBox(t("settings.chk_az_report_mod360"))
        chk_mod.setChecked(bool(sec.get("az_report_mod360", False)))
        chk_mod.setToolTip(tt("settings.chk_az_report_mod360_tooltip"))
        ed_host = QLineEdit(str(sec.get("listen_host", "127.0.0.1")))
        ed_host.setMinimumWidth(ip_w)
        ed_host.setToolTip(tt(host_tt))
        sp_port = QSpinBox()
        sp_port.setRange(1, 65535)
        sp_port.setValue(int(sec.get("listen_port", default_port)))
        sp_port.setToolTip(tt(port_tt))
        setattr(self, f"chk_{prefix}_enabled", chk_en)
        setattr(self, f"chk_{prefix}_az_report_mod360", chk_mod)
        setattr(self, f"ed_{prefix}_host", ed_host)
        setattr(self, f"sp_{prefix}_port", sp_port)
        w = QWidget()
        fl = QFormLayout(w)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.addRow(lbl_info)
        fl.addRow(chk_en)
        fl.addRow(chk_mod)
        fl.addRow(t("settings.rotctld_listen_host"), ed_host)
        fl.addRow(t(port_label_key), sp_port)
        row_st = QWidget()
        hl = QHBoxLayout(row_st)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(8)
        hl.addWidget(QLabel(t("rig.lbl_status")))
        led = Led(led_d, self)
        led.setToolTip(tt(led_tt))
        setattr(self, f"_led_{prefix}_running", led)
        hl.addWidget(led, 0, Qt.AlignmentFlag.AlignLeft)
        hl.addSpacing(10)
        lbl_bind = QLabel("")
        lbl_bind.setWordWrap(True)
        setattr(self, f"_lbl_{prefix}_bind", lbl_bind)
        hl.addWidget(lbl_bind, 1)
        hl.addStretch(1)
        fl.addRow(row_st)
        chk_en.stateChanged.connect(on_toggled)
        gb = QGroupBox(t(group_key))
        vl = QVBoxLayout(gb)
        vl.addWidget(w)
        return gb

    def _sync_proto_tcp_cfg_from_ui(self, prefix: str, cfg_key: str) -> None:
        sec = self.cfg.setdefault(cfg_key, {})
        sec["enabled"] = bool(getattr(self, f"chk_{prefix}_enabled").isChecked())
        sec["listen_host"] = getattr(self, f"ed_{prefix}_host").text().strip() or "127.0.0.1"
        sec["listen_port"] = int(getattr(self, f"sp_{prefix}_port").value())
        shortest = self._az_shortest_checked()
        sec["az_shortest_path"] = shortest
        sec["az_report_mod360"] = bool(
            getattr(self, f"chk_{prefix}_az_report_mod360").isChecked() and shortest
        )

    def _apply_proto_tcp_live(
        self, prefix: str, cfg_key: str, server_attr: str, default_port: int
    ) -> None:
        srv = getattr(self, server_attr, None)
        if srv is None:
            return
        sec = self.cfg.get(cfg_key, {}) or {}
        try:
            if bool(sec.get("enabled")):
                srv.restart(
                    str(sec.get("listen_host", "127.0.0.1")),
                    int(sec.get("listen_port", default_port)),
                )
            else:
                srv.stop()
        except Exception as exc:
            self.logbuf.write("WARN", f"{prefix} live: {exc}")

    def _on_proto_tcp_toggled(
        self, prefix: str, cfg_key: str, server_attr: str, default_port: int
    ) -> None:
        self._sync_proto_tcp_cfg_from_ui(prefix, cfg_key)
        try:
            self.save_cfg_cb(self.cfg)
        except Exception as exc:
            self.logbuf.write("WARN", f"{prefix} live: Config speichern fehlgeschlagen: {exc}")
        self._apply_proto_tcp_live(prefix, cfg_key, server_attr, default_port)
        self._tick_proto_tcp_status(prefix, server_attr, default_port)
        self._show_bind_errors()

    def _tick_proto_tcp_status(
        self, prefix: str, server_attr: str, default_port: int
    ) -> None:
        srv = getattr(self, server_attr, None)
        led = getattr(self, f"_led_{prefix}_running", None)
        lbl = getattr(self, f"_lbl_{prefix}_bind", None)
        ed = getattr(self, f"ed_{prefix}_host", None)
        sp = getattr(self, f"sp_{prefix}_port", None)
        if led is None or lbl is None or ed is None or sp is None:
            return
        try:
            on = bool(getattr(srv, "running", False)) if srv is not None else False
        except Exception:
            on = False
        led.set_state(on)
        err = str(getattr(srv, "bind_error_msg", None) or "").strip()
        if err:
            lbl.setText(err)
            return
        host = (ed.text() or "").strip() or "127.0.0.1"
        try:
            port = int(sp.value())
        except Exception:
            port = default_port
        lbl.setText(t("settings.rotctld_bind_detail", host=host, port=port))

    def _on_gs232_toggled(self, _state: object = None) -> None:
        self._on_proto_tcp_toggled("gs232", "gs232_server", "_gs232_server", 4003)

    def _on_easycomm_toggled(self, _state: object = None) -> None:
        self._on_proto_tcp_toggled("easycomm", "easycomm_server", "_easycomm_server", 4535)

    def _on_dcu1_toggled(self, _state: object = None) -> None:
        self._on_proto_tcp_toggled("dcu1", "dcu1_server", "_dcu1_server", 4004)

    def _sync_n1mm_cfg_from_ui(self) -> None:
        nr = self.cfg.setdefault("n1mm_rotor", {})
        nr["enabled"] = bool(self.chk_n1mm_enabled.isChecked())
        nr["listen_host"] = self.ed_n1mm_listen_host.text().strip() or "127.0.0.1"
        nr["listen_port"] = int(self.sp_n1mm_listen_port.value())
        nr["broadcast_host"] = self.ed_n1mm_broadcast_host.text().strip() or "127.0.0.1"
        nr["broadcast_port"] = int(self.sp_n1mm_broadcast_port.value())
        nr["rotor_name"] = self.ed_n1mm_rotor_name.text().strip()
        shortest = self._az_shortest_checked()
        nr["az_shortest_path"] = shortest
        nr["az_report_mod360"] = bool(
            self.chk_n1mm_az_report_mod360.isChecked() and shortest
        )

    def _apply_n1mm_live(self) -> None:
        srv = getattr(self, "_n1mm_rotor", None)
        if srv is None:
            return
        nr = self.cfg.get("n1mm_rotor", {}) or {}
        try:
            srv.start(
                enabled=bool(nr.get("enabled", False)),
                listen_host=str(nr.get("listen_host", "127.0.0.1")),
                listen_port=int(nr.get("listen_port", 12040)),
                broadcast_host=str(nr.get("broadcast_host", "127.0.0.1")),
                broadcast_port=int(nr.get("broadcast_port", 13010)),
                rotor_name=str(nr.get("rotor_name", "") or ""),
            )
        except Exception as exc:
            self.logbuf.write("WARN", f"N1MM live: {exc}")

    def _stop_ucxlog_listener(self) -> None:
        udp = getattr(self, "_udp_ucxlog", None)
        if udp is None:
            return
        try:
            udp.stop()
        except Exception:
            pass

    def _on_n1mm_toggled(self, _state: object = None) -> None:
        if self.chk_n1mm_enabled.checkState() == Qt.CheckState.Checked:
            if self.chk_udp_ucxlog.isChecked():
                self.chk_udp_ucxlog.blockSignals(True)
                self.chk_udp_ucxlog.setChecked(False)
                self.chk_udp_ucxlog.blockSignals(False)
                self.cfg.setdefault("ui", {})["udp_ucxlog_enabled"] = False
                self._stop_ucxlog_listener()
                self.logbuf.write(
                    "WARN",
                    t("settings.n1mm_ucx_conflict_warn"),
                )
        self._sync_n1mm_cfg_from_ui()
        try:
            self.save_cfg_cb(self.cfg)
        except Exception as exc:
            self.logbuf.write("WARN", f"N1MM live: Config speichern fehlgeschlagen: {exc}")
        self._apply_n1mm_live()
        self._tick_n1mm_status()
        self._show_bind_errors()

    def _on_ucxlog_vs_n1mm_toggled(self, _state: object = None) -> None:
        if self.chk_udp_ucxlog.checkState() == Qt.CheckState.Checked:
            if self.chk_n1mm_enabled.isChecked():
                self.chk_n1mm_enabled.blockSignals(True)
                self.chk_n1mm_enabled.setChecked(False)
                self.chk_n1mm_enabled.blockSignals(False)
                self.cfg.setdefault("n1mm_rotor", {})["enabled"] = False
                self.logbuf.write("WARN", t("settings.n1mm_ucx_conflict_warn"))
                self._apply_n1mm_live()
                self._tick_n1mm_status()
                try:
                    self.save_cfg_cb(self.cfg)
                except Exception:
                    pass

    def _tick_n1mm_status(self) -> None:
        srv = getattr(self, "_n1mm_rotor", None)
        try:
            on = bool(getattr(srv, "running", False)) if srv is not None else False
        except Exception:
            on = False
        self._led_n1mm_running.set_state(on)
        err = str(getattr(srv, "bind_error_msg", None) or "").strip()
        if err:
            self._lbl_n1mm_bind.setText(err)
            return
        host = (self.ed_n1mm_listen_host.text() or "").strip() or "127.0.0.1"
        try:
            port = int(self.sp_n1mm_listen_port.value())
        except Exception:
            port = 12040
        self._lbl_n1mm_bind.setText(
            t("settings.rotctld_bind_detail", host=host, port=port)
        )

    def _sync_rotctld_cfg_from_ui(self) -> None:
        """Hamlib-rotctld-Gruppe → ``cfg['rotctld_server']``."""
        rc = self.cfg.setdefault("rotctld_server", {})
        rc["enabled"] = bool(self.chk_rotctld_enabled.isChecked())
        rc["listen_host"] = self.ed_rotctld_host.text().strip() or "127.0.0.1"
        rc["listen_port"] = int(self.sp_rotctld_port.value())
        shortest = self._az_shortest_checked()
        rc["az_shortest_path"] = shortest
        rc["az_report_mod360"] = bool(
            self.chk_rotctld_az_report_mod360.isChecked() and shortest
        )

    def _apply_rotctld_server_live(self) -> None:
        """rotctld-Server anhand der aktuellen Config starten/neu binden/stoppen."""
        srv = getattr(self, "_rotctld_server", None)
        if srv is None:
            return
        rc = self.cfg.get("rotctld_server", {}) or {}
        try:
            if bool(rc.get("enabled")):
                srv.restart(
                    str(rc.get("listen_host", "127.0.0.1")),
                    int(rc.get("listen_port", 4533)),
                )
            else:
                srv.stop()
        except Exception as exc:
            self.logbuf.write("WARN", f"rotctld live: {exc}")

    def _on_rotctld_toggled(self, _state: object = None) -> None:
        """rotctld-Checkbox: sofort in Config schreiben, speichern und Dienst anwenden."""
        self._sync_rotctld_cfg_from_ui()
        try:
            self.save_cfg_cb(self.cfg)
        except Exception as exc:
            self.logbuf.write("WARN", f"rotctld live: Config speichern fehlgeschlagen: {exc}")
        self._apply_rotctld_server_live()
        self._tick_rotctld_status()
        self._show_bind_errors()

    def _tick_rotctld_status(self) -> None:
        """Status-LED und Bind-Text für den Hamlib-rotctld-Server."""
        srv = getattr(self, "_rotctld_server", None)
        try:
            on = bool(getattr(srv, "running", False)) if srv is not None else False
        except Exception:
            on = False
        self._led_rotctld_running.set_state(on)
        err = str(getattr(srv, "bind_error_msg", None) or "").strip()
        if err:
            self._lbl_rotctld_bind.setText(err)
            return
        host = (self.ed_rotctld_host.text() or "").strip() or "127.0.0.1"
        try:
            port = int(self.sp_rotctld_port.value())
        except Exception:
            port = 4533
        self._lbl_rotctld_bind.setText(
            t("settings.rotctld_bind_detail", host=host, port=port)
        )

    def _sync_map_webserver_cfg_from_ui(self) -> None:
        """Karten-Webserver-Gruppe → ``cfg['map_webserver']``."""
        mws = self.cfg.setdefault("map_webserver", {})
        mws["enabled"] = bool(self.chk_map_webserver_enabled.isChecked())
        mws["listen_host"] = self.ed_map_webserver_host.text().strip() or "0.0.0.0"
        mws["listen_port"] = int(self.sp_map_webserver_port.value())
        mws["password"] = self.ed_map_webserver_password.text()
        mws["ssl_enabled"] = bool(self.chk_map_webserver_ssl.isChecked())

    def _apply_map_webserver_live(self, *, show_error: bool = True) -> None:
        """Karten-Webserver anhand der aktuellen Config starten/neu binden/stoppen."""
        srv = getattr(self, "_map_webserver", None)
        if srv is None:
            return
        mws = self.cfg.get("map_webserver", {}) or {}
        try:
            if hasattr(srv, "set_password"):
                srv.set_password(str(mws.get("password", "") or ""))
        except Exception:
            pass
        try:
            if bool(mws.get("enabled")):
                ok, err = srv.restart(
                    str(mws.get("listen_host", "0.0.0.0")),
                    int(mws.get("listen_port", 80)),
                    ssl_enabled=bool(mws.get("ssl_enabled", False)),
                )
                if not ok:
                    # Checkbox/Config zurücksetzen, damit UI und Realität übereinstimmen
                    mws["enabled"] = False
                    try:
                        self.chk_map_webserver_enabled.blockSignals(True)
                        self.chk_map_webserver_enabled.setChecked(False)
                    finally:
                        self.chk_map_webserver_enabled.blockSignals(False)
                    try:
                        self.save_cfg_cb(self.cfg)
                    except Exception:
                        pass
                    if show_error:
                        host = str(mws.get("listen_host", "0.0.0.0"))
                        try:
                            port = int(mws.get("listen_port", 80))
                        except Exception:
                            port = 80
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
                srv.stop()
        except Exception as exc:
            self.logbuf.write("WARN", f"map_webserver live: {exc}")

    def _on_map_webserver_toggled(self, _state: object = None) -> None:
        """Webserver-Checkbox: sofort speichern und Dienst anwenden."""
        self._sync_map_webserver_cfg_from_ui()
        try:
            self.save_cfg_cb(self.cfg)
        except Exception as exc:
            self.logbuf.write(
                "WARN", f"map_webserver live: Config speichern fehlgeschlagen: {exc}"
            )
        self._apply_map_webserver_live(show_error=True)
        self._tick_map_webserver_status()

    def _tick_map_webserver_status(self) -> None:
        """Status-LED und Bind-/URL-Text für den Karten-Webserver."""
        srv = getattr(self, "_map_webserver", None)
        try:
            on = bool(getattr(srv, "running", False)) if srv is not None else False
        except Exception:
            on = False
        self._led_map_webserver_running.set_state(on)
        host = (self.ed_map_webserver_host.text() or "").strip() or "0.0.0.0"
        try:
            port = int(self.sp_map_webserver_port.value())
        except Exception:
            port = 80
        self._lbl_map_webserver_bind.setText(
            t("settings.map_webserver_bind_detail", host=host, port=port)
        )
        url_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
        scheme = "https" if bool(self.chk_map_webserver_ssl.isChecked()) else "http"
        self._lbl_map_webserver_url.setText(
            t(
                "settings.map_webserver_url_hint",
                host=url_host,
                port=port,
                scheme=scheme,
            )
        )

    def _sync_udp_pst_cfg_from_ui(self) -> None:
        """UDP-PST-Gruppe → ``cfg['ui']`` (Ports, Hosts, aktiv)."""
        ui = self.cfg.setdefault("ui", {})
        ui["udp_pst_enabled"] = bool(self.chk_udp_pst.isChecked())
        ui["udp_pst_port"] = int(self.sp_udp_pst_port.value())
        ui["udp_pst_listen_host"] = self.ed_udp_pst_listen.text().strip()
        ui["udp_pst_send_host"] = self.ed_udp_pst_send_host.text().strip()
        shortest = self._az_shortest_checked()
        ui["az_shortest_path"] = shortest
        ui["udp_pst_az_shortest_path"] = shortest
        ui["udp_pst_az_report_mod360"] = bool(
            self.chk_udp_pst_az_report_mod360.isChecked() and shortest
        )

    def _tick_udp_pst_status(self) -> None:
        """Status-LEDs und Bind-Text für den UDP-PST-Rotator-Emulator."""
        u = getattr(self, "_udp_pst", None)
        if u is None:
            self._led_udp_pst_running.set_state(False)
            self._lbl_udp_pst_bind.setText("")
            return
        on = bool(u.is_active)
        self._led_udp_pst_running.set_state(on)
        err = str(getattr(u, "bind_error_msg", None) or "").strip()
        if err:
            self._lbl_udp_pst_bind.setText(err)
            return
        lh = (self.ed_udp_pst_listen.text() or "").strip() or "127.0.0.1"
        try:
            p = int(self.sp_udp_pst_port.value())
        except Exception:
            p = 12000
        tgt = (self.ed_udp_pst_send_host.text() or "").strip()
        if not tgt:
            tgt = t("settings.udp_pst_bind_target_auto")
        self._lbl_udp_pst_bind.setText(
            t("settings.udp_pst_bind_detail", listen=lh, port=p, target=tgt, reply_port=p + 1)
        )

    def _show_bind_errors(self) -> None:
        """Gebündelte Meldung für Bind-Fehler der Emulationsdienste."""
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
            msg = getattr(srv, "bind_error_msg", None) or getattr(srv, "last_error", None)
            if msg:
                text = str(msg).strip()
                if text and text not in msgs:
                    msgs.append(text)
        if not msgs:
            return
        try:
            QMessageBox.warning(self, t("main.bind_error_title"), "\n\n".join(msgs))
        except Exception:
            pass

    def _push_antenna_angles_to_config(self) -> None:
        """Öffnungswinkel-Spinboxen sofort in Config schreiben."""
        try:
            self.cfg.setdefault("ui", {})["antenna_angles_az"] = [
                float(self.sp_az_angle_1.value()),
                float(self.sp_az_angle_2.value()),
                float(self.sp_az_angle_3.value()),
            ]
        except Exception:
            pass

    def _push_antenna_ranges_to_config(self) -> None:
        """Reichweiten-Spinboxen sofort in Config schreiben."""
        try:
            self.cfg.setdefault("ui", {})["antenna_ranges_az"] = [
                float(self.sp_az_range_1.value()),
                float(self.sp_az_range_2.value()),
                float(self.sp_az_range_3.value()),
            ]
        except Exception:
            pass

    def _push_antenna_dipoles_to_config(self) -> None:
        """Dipol-Checkboxen sofort in Config schreiben."""
        try:
            self.cfg.setdefault("ui", {})["antenna_dipoles_az"] = [
                bool(self.chk_az_dipole_1.isChecked()),
                bool(self.chk_az_dipole_2.isChecked()),
                bool(self.chk_az_dipole_3.isChecked()),
            ]
        except Exception:
            pass

    def _push_antenna_names_to_config(self) -> None:
        """Antennennamen (Kompass/Karte) — gleiche Quelle wie Rotor (GET/SETANTNAME)."""
        try:
            self.cfg.setdefault("ui", {})["antenna_names"] = [
                self.ed_antenna_name_1.text().strip() or t("settings.antenna_1"),
                self.ed_antenna_name_2.text().strip() or t("settings.antenna_2"),
                self.ed_antenna_name_3.text().strip() or t("settings.antenna_3"),
            ]
        except Exception:
            pass

    def _antenna_display_name(self, idx: int) -> str:
        """Anzeige-/Rotor-Name (max. 9 Zeichen, ohne # : $)."""
        fb = (t("settings.antenna_1"), t("settings.antenna_2"), t("settings.antenna_3"))
        return self._sanitize_controller_name(
            self._antenna_name_edits_az[idx].text().strip() or fb[idx],
        )

    def _wire_antenna_name_sync(self) -> None:
        """Namen unter Tab „Antennen“; Config bei Änderung (Rotor-Bus erst beim Speichern)."""
        for i in range(3):
            self._antenna_name_edits_az[i].textChanged.connect(
                lambda _txt="", idx=i: self._on_antenna_name_text_changed(idx),
            )

    def _on_antenna_name_text_changed(self, idx: int) -> None:
        self._push_antenna_names_to_config()

    def _capture_antenna_snapshots_from_ui(self) -> None:
        """Aktuelle Antennen-Felder als Vergleichsbasis (kein NVS-Schreiben ohne Änderung)."""
        self._snapshot_antoff = [
            int(self.sp_az_antoff_1.value()),
            int(self.sp_az_antoff_2.value()),
            int(self.sp_az_antoff_3.value()),
        ]
        self._snapshot_angle = [
            int(self.sp_az_angle_1.value()),
            int(self.sp_az_angle_2.value()),
            int(self.sp_az_angle_3.value()),
        ]
        self._snapshot_antdp = [
            bool(self.chk_az_dipole_1.isChecked()),
            bool(self.chk_az_dipole_2.isChecked()),
            bool(self.chk_az_dipole_3.isChecked()),
        ]
        self._snapshot_range = [
            int(self.sp_az_range_1.value()),
            int(self.sp_az_range_2.value()),
            int(self.sp_az_range_3.value()),
        ]
        self._snapshot_antname = [
            self._antenna_display_name(0),
            self._antenna_display_name(1),
            self._antenna_display_name(2),
        ]
        self._snapshot_mast_height = float(self.sp_antenna_height.value())

    def _antenna_value_changed(self, old_val, new_val) -> bool:
        """True nur wenn Baseline bekannt und Wert wirklich abweicht (sonst kein NVS-Write)."""
        if old_val is None:
            return False
        try:
            if isinstance(new_val, bool) or isinstance(old_val, bool):
                return bool(old_val) != bool(new_val)
            return int(old_val) != int(new_val)
        except Exception:
            return old_val != new_val

    def _refresh_antenna_data_once(self) -> None:
        """Versatz- und Öffnungswinkel-SpinBoxen aus Controller-State übernehmen."""
        if any(
            s.hasFocus()
            for s in self._antenna_offset_spinboxes_az
            + self._antenna_angle_spinboxes_az
            + self._antenna_range_spinboxes_az
            + self._antenna_dipole_checkboxes_az
        ) or (
            hasattr(self, "sp_antenna_height") and self.sp_antenna_height.hasFocus()
        ):
            return
        all_loaded = True
        snap_antoff = list(getattr(self, "_snapshot_antoff", [None, None, None]))
        snap_angle = list(getattr(self, "_snapshot_angle", [None, None, None]))
        snap_antdp = list(getattr(self, "_snapshot_antdp", [None, None, None]))
        snap_range = list(getattr(self, "_snapshot_range", [None, None, None]))
        try:
            if self.chk_enable_az.isChecked():
                az = self.ctrl.az
                for i, (attr, sp) in enumerate(
                    [
                        ("antoff1", self.sp_az_antoff_1),
                        ("antoff2", self.sp_az_antoff_2),
                        ("antoff3", self.sp_az_antoff_3),
                    ]
                ):
                    v = getattr(az, attr, None)
                    if v is None:
                        all_loaded = False
                    else:
                        iv = int(round(v))
                        sp.blockSignals(True)
                        sp.setValue(iv)
                        sp.blockSignals(False)
                        # Vom Gerät geladen = neue Baseline (kein „geändert“ beim Speichern).
                        snap_antoff[i] = iv
                for i, (attr, sp) in enumerate(
                    [
                        ("angle1", self.sp_az_angle_1),
                        ("angle2", self.sp_az_angle_2),
                        ("angle3", self.sp_az_angle_3),
                    ]
                ):
                    v = getattr(az, attr, None)
                    if v is None:
                        all_loaded = False
                    else:
                        iv = int(round(v))
                        sp.blockSignals(True)
                        sp.setValue(iv)
                        sp.blockSignals(False)
                        snap_angle[i] = iv
                for i, (attr, chk) in enumerate(
                    [
                        ("antdp1", self.chk_az_dipole_1),
                        ("antdp2", self.chk_az_dipole_2),
                        ("antdp3", self.chk_az_dipole_3),
                    ]
                ):
                    v = getattr(az, attr, None)
                    if v is None:
                        all_loaded = False
                    else:
                        ui_dips = list(
                            (self.cfg.get("ui") or {}).get(
                                "antenna_dipoles_az", [False, False, False]
                            )
                        )
                        while len(ui_dips) < 3:
                            ui_dips.append(False)
                        # GETANTDP=1 übernimmt; GETANTDP=0 lässt Profil-Häkchen stehen
                        bv = bool(v) or bool(ui_dips[i])
                        chk.blockSignals(True)
                        chk.setChecked(bv)
                        chk.blockSignals(False)
                        snap_antdp[i] = bv
                for i, (attr, sp) in enumerate(
                    [
                        ("antdis1", self.sp_az_range_1),
                        ("antdis2", self.sp_az_range_2),
                        ("antdis3", self.sp_az_range_3),
                    ]
                ):
                    v = getattr(az, attr, None)
                    if v is None:
                        all_loaded = False
                    else:
                        iv = int(v)
                        sp.blockSignals(True)
                        sp.setValue(iv)
                        sp.blockSignals(False)
                        snap_range[i] = iv
                # Antennennamen aus Rotor-Cache (nicht Display-Controller)
                if not any(ed.hasFocus() for ed in self._antenna_name_edits_az):
                    name_ok = True
                    for i, attr in enumerate(("antname1", "antname2", "antname3")):
                        v = getattr(az, attr, None)
                        if v is None:
                            name_ok = False
                        else:
                            self._antenna_name_edits_az[i].blockSignals(True)
                            self._antenna_name_edits_az[i].setText(
                                self._sanitize_controller_name(str(v))
                            )
                            self._antenna_name_edits_az[i].blockSignals(False)
                    if name_ok:
                        self._snapshot_antname = [
                            self._antenna_display_name(0),
                            self._antenna_display_name(1),
                            self._antenna_display_name(2),
                        ]
                        self._push_antenna_names_to_config()
                        self._set_antenna_names_led_ok(True)
                    else:
                        self._set_antenna_names_led_ok(False)
                # Masthöhe (GETMASTHEIGHT) — optional, blockiert nicht den Antennen-Refresh
                mh = getattr(az, "mast_height_m", None)
                if mh is not None:
                    try:
                        mh_f = max(0.0, min(9999.0, float(mh)))
                        self.sp_antenna_height.blockSignals(True)
                        self.sp_antenna_height.setValue(mh_f)
                        self.sp_antenna_height.blockSignals(False)
                        self._snapshot_mast_height = mh_f
                        self.cfg.setdefault("ui", {})["antenna_height_m"] = mh_f
                    except (TypeError, ValueError):
                        pass
                self._snapshot_antoff = snap_antoff
                self._snapshot_angle = snap_angle
                self._snapshot_antdp = snap_antdp
                self._snapshot_range = snap_range
                self._push_antenna_offsets_to_config()
                self._push_antenna_angles_to_config()
                self._push_antenna_dipoles_to_config()
                self._push_antenna_ranges_to_config()
            if all_loaded:
                self._antenna_refresh_timer.stop()
                self._antenna_request_timer.stop()
            self._update_antenna_offset_enabled()
        except Exception:
            pass

    def _on_locator_apply_coords(self) -> None:
        """Maidenhead-Locator → Zellenmitte in die Koordinatenfelder übernehmen (offline)."""
        panel = getattr(self, "_location_panel", None)
        if panel is not None:
            panel.apply_locator_to_coords()
            return

    def _refresh_com_ports(self, select: str = "", *, force: bool = False):
        """Befuellt die COM-Port-Auswahl der Busverbindung (AZ und EL)."""
        panel = getattr(self, "_rotor_link_panel", None)
        if panel is not None and hasattr(panel, "refresh_com_ports"):
            panel.refresh_com_ports(select=select, force=force)
            return
        self._refresh_com_ports_into(self.cb_hw_com, select=select, force=force)

    def _refresh_com_ports_into(
        self, combo: QComboBox, select: str = "", *, force: bool = False
    ):
        """Befuellt eine COM-Port-ComboBox.

        Im Dropdown erscheint ``COMn — <Geraetebeschreibung>`` (soweit die
        Beschreibung vom Windows-Geraetemanager bekannt ist). Der reine
        ``COMn``-String wird als ``userData`` hinterlegt, damit beim Speichern
        immer nur der Port-Name in die Config geschrieben wird.
        """
        entries = list_serial_port_entries(force=force)
        current = (
            select
            or str(combo.currentData() or "").strip()
            or combo.currentText().strip()
        )
        combo.clear()

        if not entries:
            if current:
                combo.addItem(current, current)
            return

        _MAX_LABEL = 50
        for dev, desc in entries:
            label = f"{dev} — {desc}" if desc else dev
            if len(label) > _MAX_LABEL:
                label = label[: _MAX_LABEL - 1].rstrip() + "…"
            combo.addItem(label, dev)
            idx = combo.count() - 1
            if desc:
                combo.setItemData(
                    idx, f"{dev} — {desc}", Qt.ItemDataRole.ToolTipRole
                )

        if current:
            idx = combo.findData(current)
            if idx < 0:
                idx = combo.findText(current)
            if idx >= 0:
                combo.setCurrentIndex(idx)
            else:
                # Alter Port (aktuell nicht angeschlossen) trotzdem beibehalten,
                # sonst verliert der Nutzer die Config-Zuordnung nach einem
                # Refresh ohne angestecktes Geraet.
                combo.addItem(current, current)
                combo.setCurrentIndex(combo.count() - 1)

    def _apply_ids_live(self):
        self.ctrl.update_ids(
            int(self.sp_master.value()),
            int(self.sp_slave_az.value()),
            int(self.sp_slave_el.value()),
            bool(self.chk_enable_az.isChecked()),
            bool(self.chk_enable_el.isChecked()),
        )

    def _apply_axis_enable_live(self) -> None:
        """AZ/EL-Haken live anwenden: Polling-Flags + Sichtbarkeit Hauptfenster."""
        az_on = bool(self.chk_enable_az.isChecked())
        el_on = bool(self.chk_enable_el.isChecked())
        if not az_on and not el_on:
            return
        try:
            self._apply_ids_live()
        except Exception:
            pass
        rb = self.cfg.setdefault("rotor_bus", {})
        if isinstance(rb, dict):
            rb["enable_az"] = az_on
            rb["enable_el"] = el_on
        # Settings hat parent=None — MainWindow über Top-Level finden.
        # Kein volles after_apply (würde Server neu starten).
        try:
            for w in QApplication.topLevelWidgets():
                if hasattr(w, "_update_axis_visibility") and hasattr(w, "gb_az"):
                    w._update_axis_visibility()
                    stw = getattr(w, "_statistics_win", None)
                    if stw is not None and hasattr(stw, "_update_el_visibility"):
                        stw._update_el_visibility()
                    cw = getattr(w, "_compass_win", None)
                    if cw is not None and hasattr(cw, "refresh_visibility"):
                        cw.refresh_visibility()
                    break
        except Exception:
            pass

    def sync_protocol_enabled_from_cfg(self) -> None:
        """Enabled-Haken der Emulationsdienste aus ``cfg`` übernehmen (z. B. nach Menü Protokolle)."""
        cfg = self.cfg
        ui = cfg.get("ui") or {}

        def _set_chk(chk, on: bool) -> None:
            if chk is None:
                return
            want = bool(on)
            if bool(chk.isChecked()) == want:
                return
            chk.blockSignals(True)
            try:
                chk.setChecked(want)
            finally:
                chk.blockSignals(False)

        _set_chk(
            getattr(self, "chk_pst_enabled", None),
            bool((cfg.get("pst_server") or {}).get("enabled", False)),
        )
        _set_chk(
            getattr(self, "chk_udp_pst", None),
            bool(ui.get("udp_pst_enabled", False)),
        )
        _set_chk(
            getattr(self, "chk_rotctld_enabled", None),
            bool((cfg.get("rotctld_server") or {}).get("enabled", False)),
        )
        _set_chk(
            getattr(self, "chk_gs232_enabled", None),
            bool((cfg.get("gs232_server") or {}).get("enabled", False)),
        )
        _set_chk(
            getattr(self, "chk_easycomm_enabled", None),
            bool((cfg.get("easycomm_server") or {}).get("enabled", False)),
        )
        _set_chk(
            getattr(self, "chk_dcu1_enabled", None),
            bool((cfg.get("dcu1_server") or {}).get("enabled", False)),
        )
        _set_chk(
            getattr(self, "chk_n1mm_enabled", None),
            bool((cfg.get("n1mm_rotor") or {}).get("enabled", False)),
        )
        _set_chk(
            getattr(self, "chk_udp_ucxlog", None),
            bool(ui.get("udp_ucxlog_enabled", False)),
        )
        _set_chk(
            getattr(self, "chk_map_webserver_enabled", None),
            bool((cfg.get("map_webserver") or {}).get("enabled", False)),
        )
        _set_chk(
            getattr(self, "chk_map_webserver_ssl", None),
            bool((cfg.get("map_webserver") or {}).get("ssl_enabled", False)),
        )
        try:
            tab = getattr(self, "_com0com_tab", None)
            if tab is not None and hasattr(tab, "_load_from_config"):
                tab._load_from_config()
        except Exception:
            pass

    def sync_rotor_bus_ids_from_cfg(self) -> None:
        """Nach externer cfg-Änderung (z. B. SETID/SETROTORID im Rotor-Konfigurationsfenster): Master/Slave/Enable aus cfg in die Spinboxen spiegeln."""
        rb = self.cfg.get("rotor_bus") or {}

        def _cl(v) -> int:
            try:
                x = int(v)
            except (TypeError, ValueError):
                x = 1
            return max(1, min(254, x))

        try:
            self.sp_master.setValue(max(0, min(255, int(rb.get("master_id", 0)))))
        except (TypeError, ValueError):
            pass
        self.sp_slave_az.setValue(_cl(rb.get("slave_az")))
        self.sp_slave_el.setValue(_cl(rb.get("slave_el")))
        self.chk_enable_az.setChecked(bool(rb.get("enable_az", True)))
        self.chk_enable_el.setChecked(bool(rb.get("enable_el", False)))

    def _el_rotor_type_from_ui(self) -> int:
        """EL-Rotortyp (1/2/3) aus Controller oder Config — für Speichern."""
        try:
            if bool(getattr(self.ctrl, "el_rotor_type_known", False)):
                v = int(getattr(self.ctrl, "el_rotor_type", None) or 0)
                if v in (1, 2, 3):
                    return v
        except (TypeError, ValueError):
            pass
        try:
            v = int((self.cfg.get("rotor_bus") or {}).get("el_rotor_type", 2))
        except (TypeError, ValueError):
            v = 2
        return v if v in (1, 2, 3) else 2

    def _on_enable_el_changed_for_rotor_type(self) -> None:
        if bool(self.chk_enable_el.isChecked()):
            self._refresh_el_rotor_type_from_bus()

    def sync_el_rotor_type_display(self) -> None:
        """Hook für GETROTORTYPE (Kompass/Karte aktualisieren die GUI selbst)."""
        return

    def _refresh_el_rotor_type_from_bus(self) -> None:
        """GETROTORTYPE am EL-Slave anstoßen (GUI folgt über on_rotor_type_changed)."""
        if not bool(self.chk_enable_el.isChecked()):
            return
        if not bool(getattr(self.hw, "is_connected", lambda: False)()):
            return
        if not hasattr(self.ctrl, "request_el_rotor_type"):
            return
        try:
            self.ctrl._el_rotor_type_requested = False
            self.ctrl.request_el_rotor_type()
            self.ctrl._el_rotor_type_requested = True
        except Exception:
            pass

    def _save_clicked(self) -> bool:
        self.lbl_status.setText(t("settings.status_saving"))
        QApplication.processEvents()
        if not self._heatmap_scale_valid():
            return False

        mid = int(self.sp_master.value())
        cid = int(self.sp_controller_id.value())
        if self._controller_hw_enabled() and cid == mid:
            QMessageBox.warning(
                self,
                t("settings.title"),
                t("settings.controller_err_same_as_master", mid=mid),
            )
            self.lbl_status.setText("")
            return False

        self.cfg["pst_server"]["enabled"] = bool(self.chk_pst_enabled.isChecked())
        self.cfg["pst_server"]["listen_host"] = self.ed_listen_host.text().strip()
        self.cfg["pst_server"]["listen_port_az"] = int(self.sp_listen_port_az.value())
        self.cfg["pst_server"]["listen_port_el"] = int(self.sp_listen_port_el.value())
        self._apply_global_az_shortest_to_cfg()
        shortest = self._az_shortest_checked()
        self.cfg["pst_server"]["az_report_mod360"] = bool(
            self.chk_pst_az_report_mod360.isChecked() and shortest
        )

        self._sync_rotctld_cfg_from_ui()
        self._sync_proto_tcp_cfg_from_ui("gs232", "gs232_server")
        self._sync_proto_tcp_cfg_from_ui("easycomm", "easycomm_server")
        self._sync_proto_tcp_cfg_from_ui("dcu1", "dcu1_server")
        # N1MM vs UcxLog: letzter aktiver Haken gewinnt beim Speichern.
        if self.chk_n1mm_enabled.isChecked() and self.chk_udp_ucxlog.isChecked():
            self.chk_udp_ucxlog.setChecked(False)
        self._sync_n1mm_cfg_from_ui()
        self._sync_map_webserver_cfg_from_ui()

        self.cfg["rotor_bus"]["master_id"] = int(self.sp_master.value())
        self.cfg["rotor_bus"]["slave_az"] = int(self.sp_slave_az.value())
        self.cfg["rotor_bus"]["slave_el"] = int(self.sp_slave_el.value())
        self.cfg["rotor_bus"]["enable_az"] = bool(self.chk_enable_az.isChecked())
        self.cfg["rotor_bus"]["enable_el"] = bool(self.chk_enable_el.isChecked())
        self.cfg["rotor_bus"]["el_rotor_type"] = int(self._el_rotor_type_from_ui())

        panel = getattr(self, "_rotor_link_panel", None)
        if panel is not None:
            panel.apply_to_cfg(self.cfg)
        else:
            self.cfg["hardware_link"]["mode"] = str(
                self.cb_hw_mode.currentData() or self.cb_hw_mode.currentText()
            ).strip().lower()
            self.cfg["hardware_link"]["tcp_ip"] = self.ed_hw_ip.text().strip()
            self.cfg["hardware_link"]["tcp_port"] = int(self.sp_hw_port.value())
            self.cfg["hardware_link"]["udp_bind_port"] = int(self.sp_hw_udp_bind_port.value())
            self.cfg["hardware_link"]["com_port"] = str(
                self.cb_hw_com.currentData() or self.cb_hw_com.currentText()
            ).strip()
        self.cfg.setdefault("ui", {})["wind_dir_display"] = str(
            self.cb_wind_dir_display.currentData() or "to"
        )
        self.cfg.setdefault("ui", {})["force_dark_mode"] = bool(
            self.chk_force_dark_mode.isChecked()
        )
        if self.chk_minimize_to_tray.isEnabled():
            self.cfg.setdefault("ui", {})["minimize_to_tray"] = bool(
                self.chk_minimize_to_tray.isChecked()
            )
        self.cfg.setdefault("ui", {})["ask_park_on_exit"] = bool(
            self.chk_ask_park_on_exit.isChecked()
        )
        self.cfg.setdefault("ui", {})["udp_ucxlog_enabled"] = bool(self.chk_udp_ucxlog.isChecked())
        self.cfg.setdefault("ui", {})["udp_ucxlog_port"] = int(self.sp_udp_ucxlog_port.value())
        self.cfg.setdefault("ui", {})["udp_ucxlog_listen_host"] = self.ed_udp_ucxlog_listen.text().strip()
        self.cfg.setdefault("ui", {})["aswatch_udp_enabled"] = bool(self.chk_aswatch_udp.isChecked())
        self.cfg.setdefault("ui", {})["aswatch_udp_port"] = int(self.sp_aswatch_udp_port.value())
        self.cfg.setdefault("ui", {})["aswatch_udp_listen_host"] = self.ed_aswatch_udp_listen.text().strip()
        self.cfg.setdefault("ui", {})["aswatch_aircraft_enabled"] = bool(self.chk_aswatch_aircraft.isChecked())
        self.cfg.setdefault("ui", {})["asnearest_min_score"] = int(self.sp_asnearest_min_score.value())
        self.cfg.setdefault("ui", {})["asnearest_geom_factor_min"] = max(
            0.0, min(1.0, int(self.sp_asnearest_geom_min.value()) / 100.0)
        )
        self.cfg.setdefault("ui", {})["asnearest_list_max_minutes"] = max(
            0, int(self.sp_asnearest_list_max_min.value())
        )
        self.cfg.setdefault("ui", {})["asnearest_list_max_rows"] = max(
            1, min(500, int(self.sp_asnearest_list_max_rows.value()))
        )
        self.cfg.setdefault("ui", {})["map_aswatch_only_asnearest_list"] = bool(
            self.chk_map_aswatch_only_asnearest_list.isChecked()
        )
        self.cfg.setdefault("ui", {})["map_aswatch_cluster_enabled"] = bool(
            self.chk_map_aswatch_cluster.isChecked()
        )
        self.cfg.setdefault("ui", {})["udp_pst_enabled"] = bool(self.chk_udp_pst.isChecked())
        self.cfg.setdefault("ui", {})["udp_pst_port"] = int(self.sp_udp_pst_port.value())
        self.cfg.setdefault("ui", {})["udp_pst_listen_host"] = self.ed_udp_pst_listen.text().strip()
        shortest = self._az_shortest_checked()
        self.cfg.setdefault("ui", {})["az_shortest_path"] = shortest
        self.cfg.setdefault("ui", {})["udp_pst_az_shortest_path"] = shortest
        self.cfg.setdefault("ui", {})["udp_pst_az_report_mod360"] = bool(
            self.chk_udp_pst_az_report_mod360.isChecked() and shortest
        )
        self.cfg.setdefault("ui", {})["udp_pst_send_host"] = self.ed_udp_pst_send_host.text().strip()
        self._sync_pst_target_push_cfg_from_ui()
        new_lang = str(self.cb_language.currentData() or "de")
        lang_changed = self.cfg.get("ui", {}).get("language", "de") != new_lang
        self.cfg.setdefault("ui", {})["language"] = new_lang
        panel_loc = getattr(self, "_location_panel", None)
        if panel_loc is not None:
            panel_loc.apply_to_cfg(self.cfg)
        else:
            self.cfg.setdefault("ui", {})["location_lat"] = float(self.ed_location_lat.value())
            self.cfg.setdefault("ui", {})["location_lon"] = float(self.ed_location_lon.value())
            self.cfg.setdefault("ui", {})["location_locator"] = str(
                self.ed_location_locator.text() or ""
            ).strip()
        self.cfg.setdefault("ui", {})["antenna_height_m"] = float(self.sp_antenna_height.value())
        # Mit AZ: Namen aus den Feldern (werden auch per SETANTNAME geschrieben).
        # Nur EL: Felder sind ausgeblendet — bestehende Config behalten bzw. normalisieren.
        if self.chk_enable_az.isChecked():
            self.cfg.setdefault("ui", {})["antenna_names"] = [
                self.ed_antenna_name_1.text().strip() or t("settings.antenna_1"),
                self.ed_antenna_name_2.text().strip() or t("settings.antenna_2"),
                self.ed_antenna_name_3.text().strip() or t("settings.antenna_3"),
            ]
        else:
            from ..app_config import normalized_antenna_names

            self.cfg.setdefault("ui", {})["antenna_names"] = normalized_antenna_names(
                self.cfg,
                defaults=[
                    t("settings.antenna_1"),
                    t("settings.antenna_2"),
                    t("settings.antenna_3"),
                ],
            )
        self.cfg.setdefault("ui", {})["antenna_offsets_az"] = [
            float(self.sp_az_antoff_1.value()),
            float(self.sp_az_antoff_2.value()),
            float(self.sp_az_antoff_3.value()),
        ]
        self.cfg.setdefault("ui", {})["antenna_angles_az"] = [
            float(self.sp_az_angle_1.value()),
            float(self.sp_az_angle_2.value()),
            float(self.sp_az_angle_3.value()),
        ]
        self.cfg.setdefault("ui", {})["antenna_ranges_az"] = [
            float(self.sp_az_range_1.value()),
            float(self.sp_az_range_2.value()),
            float(self.sp_az_range_3.value()),
        ]
        self.cfg.setdefault("ui", {})["antenna_dipoles_az"] = [
            bool(self.chk_az_dipole_1.isChecked()),
            bool(self.chk_az_dipole_2.isChecked()),
            bool(self.chk_az_dipole_3.isChecked()),
        ]
        uih = self.cfg.setdefault("ui", {})
        uih["heatmap_custom_az"] = bool(self.chk_heatmap_custom_az.isChecked())
        uih["heatmap_thr_blue_az"] = int(self.sp_thr_blue_az.value())
        uih["heatmap_norm_min_az"] = int(self.sp_norm_min_az.value())
        uih["heatmap_norm_max_az"] = int(self.sp_norm_max_az.value())
        uih["heatmap_thr_red_az"] = int(self.sp_thr_red_az.value())
        uih["heatmap_custom_el"] = bool(self.chk_heatmap_custom_el.isChecked())
        uih["heatmap_thr_blue_el"] = int(self.sp_thr_blue_el.value())
        uih["heatmap_norm_min_el"] = int(self.sp_norm_min_el.value())
        uih["heatmap_norm_max_el"] = int(self.sp_norm_max_el.value())
        uih["heatmap_thr_red_el"] = int(self.sp_thr_red_el.value())
        uih["compass_om_radar_sectors"] = int(self.sp_compass_om_sectors.value())
        uih["compass_dwell_sectors"] = int(self.sp_compass_dwell_sectors.value())
        uih["compass_dwell_full_minutes"] = float(self.sp_compass_dwell_minutes.value())
        uih["compass_antenna_overlay"] = bool(self.chk_compass_antenna_overlay.isChecked())
        try:
            self.cfg["rig_bridge"] = self._rig_bridge_tab.to_config()
        except Exception as exc:
            self.logbuf.write("WARN", f"Rig-Bridge Konfiguration lesen fehlgeschlagen: {exc}")

        try:
            self.cfg["pst_serial"] = self._com0com_tab.to_config()
        except Exception as exc:
            self.logbuf.write("WARN", f"PST-Serial Konfigurationsübernahme fehlgeschlagen: {exc}")

        try:
            self._shortcuts_tab.apply_to_cfg(self.cfg)
        except Exception as exc:
            self.logbuf.write("WARN", f"Shortcuts-Konfiguration: {exc}")

        try:
            self._weather_tab.apply_to_cfg(self.cfg)
        except Exception as exc:
            self.logbuf.write("WARN", f"Wetter-Schwellen: {exc}")

        if not self._save_wind_enable_if_changed():
            self.lbl_status.setText(t("settings.weather_wind_enable_write_fail"))
            QApplication.processEvents()
            QMessageBox.warning(
                self,
                t("settings.title"),
                t("settings.weather_wind_enable_write_fail"),
            )
        self._update_weather_tab_visibility()

        try:
            self._network_tab.apply_to_cfg(self.cfg)
        except Exception as exc:
            self.logbuf.write("WARN", f"Netzwerk-Module: {exc}")

        chw = self.cfg.setdefault("controller_hw", {})
        chw["enabled"] = bool(self.chk_hw_controller_enabled.isChecked())
        chw["usb_remote"] = bool(self.chk_cont_usb_remote.isChecked())
        chw["link_mode"] = self._controller_link_mode_from_ui()
        chw["cont_id"] = int(self.sp_controller_id.value())
        chw["cont_id_configured"] = True
        chw["ant_name_1"] = self._antenna_display_name(0)
        chw["ant_name_2"] = self._antenna_display_name(1)
        chw["ant_name_3"] = self._antenna_display_name(2)
        chw["slow_pwm"] = int(self.sp_cont_pwm_slow.value())
        chw["fast_pwm"] = int(self.sp_cont_pwm_fast.value())
        chw["speaker_freq_hz"] = int(self.sp_cont_beep_freq.value())
        chw["speaker_volume"] = int(self.sp_cont_beep_vol.value())
        chw["display_brightness_pct"] = int(self.sl_cont_display_brightness.value())
        chw["wind_anemometer"] = bool(self._controller_wind_anemo_ui_value())
        chw["encoder_delta"] = int(self.cb_cont_encoder_delta.currentData())
        chw["antenna_realign_on_switch"] = bool(self.chk_cont_antenna_realign.isChecked())
        chw["az_rotor_id"] = int(self.sp_cont_az_rotor_id.value())
        chw["el_rotor_id"] = int(self.sp_cont_el_rotor_id.value())
        # Remote USB: Controller spricht denselben Rotor wie die Software — IDs angleichen,
        # sonst GETPOSDG an falsche Slave-ID → Initialisiere/Timeout ohne Position.
        if bool(self.chk_cont_usb_remote.isChecked()) or bool(self.chk_cont_web.isChecked()):
            try:
                az = int(self.sp_slave_az.value()) if self.chk_enable_az.isChecked() else 0
            except Exception:
                az = int(chw["az_rotor_id"])
            try:
                el = int(self.sp_slave_el.value()) if self.chk_enable_el.isChecked() else 0
            except Exception:
                el = int(chw["el_rotor_id"])
            if int(chw["az_rotor_id"]) != az:
                chw["az_rotor_id"] = az
                self.sp_cont_az_rotor_id.blockSignals(True)
                try:
                    self.sp_cont_az_rotor_id.setValue(az)
                finally:
                    self.sp_cont_az_rotor_id.blockSignals(False)
            if int(chw["el_rotor_id"]) != el:
                chw["el_rotor_id"] = el
                self.sp_cont_el_rotor_id.blockSignals(True)
                try:
                    self.sp_cont_el_rotor_id.setValue(el)
                finally:
                    self.sp_cont_el_rotor_id.blockSignals(False)
        cl = self.cfg.setdefault("controller_link", {})
        if not isinstance(cl, dict):
            cl = {}
            self.cfg["controller_link"] = cl
        cl["mode"] = "com"
        cl["com_port"] = str(
            self.cb_cont_usb_com.currentData() or self.cb_cont_usb_com.currentText() or ""
        ).strip()
        cl["baudrate"] = 115200
        cl.setdefault("tcp_ip", "")
        cl.setdefault("tcp_port", 8886)
        cl.setdefault("udp_bind_port", 0)

        # AZ-Versatz, Öffnungswinkel, Dipol, Reichweite, Namen und Masthöhe in den Rotor schreiben
        # (SETANTOFF/SETANGLE/SETANTDP/SETANTDIS/SETANTNAME/SETMASTHEIGHT).
        # Nur übertragen wenn Wert sich gegenüber dem Snapshot tatsächlich geändert hat.
        # Kein Write wenn Baseline fehlt (None) — schützt NVS vor Blind-Schreiben.
        snapshot_antoff = list(getattr(self, "_snapshot_antoff", [None, None, None]))
        snapshot_angle = list(getattr(self, "_snapshot_angle", [None, None, None]))
        snapshot_antdp = list(getattr(self, "_snapshot_antdp", [None, None, None]))
        snapshot_range = list(getattr(self, "_snapshot_range", [None, None, None]))
        snapshot_antname = list(getattr(self, "_snapshot_antname", [None, None, None]))
        snapshot_mast = getattr(self, "_snapshot_mast_height", None)
        wrote_antenna_hw = False
        if self.hw.is_connected() and hasattr(self.ctrl, "set_antenna_offset"):
            all_ok = True
            if self.chk_enable_az.isChecked():
                for slot, sp in [
                    (1, self.sp_az_antoff_1),
                    (2, self.sp_az_antoff_2),
                    (3, self.sp_az_antoff_3),
                ]:
                    new_val = int(sp.value())
                    old_val = snapshot_antoff[slot - 1]
                    if self._antenna_value_changed(old_val, new_val):
                        wrote_antenna_hw = True
                        self.lbl_status.setText(t("settings.status_az_saving", slot=slot))
                        QApplication.processEvents()
                        if not self._set_antenna_offset_and_wait("az", slot, float(new_val)):
                            all_ok = False
                        else:
                            snapshot_antoff[slot - 1] = new_val
                for slot, sp in [
                    (1, self.sp_az_angle_1),
                    (2, self.sp_az_angle_2),
                    (3, self.sp_az_angle_3),
                ]:
                    new_val = int(sp.value())
                    old_val = snapshot_angle[slot - 1]
                    if self._antenna_value_changed(old_val, new_val):
                        wrote_antenna_hw = True
                        self.lbl_status.setText(t("settings.status_angle_saving", slot=slot))
                        QApplication.processEvents()
                        if hasattr(
                            self.ctrl, "set_antenna_angle"
                        ) and not self._set_antenna_angle_and_wait("az", slot, float(new_val)):
                            all_ok = False
                        else:
                            snapshot_angle[slot - 1] = new_val
                for slot, chk in [
                    (1, self.chk_az_dipole_1),
                    (2, self.chk_az_dipole_2),
                    (3, self.chk_az_dipole_3),
                ]:
                    new_val = bool(chk.isChecked())
                    old_val = snapshot_antdp[slot - 1]
                    if self._antenna_value_changed(old_val, new_val):
                        wrote_antenna_hw = True
                        self.lbl_status.setText(t("settings.status_dipole_saving", slot=slot))
                        QApplication.processEvents()
                        if hasattr(
                            self.ctrl, "set_antenna_dipole"
                        ) and not self._set_antenna_dipole_and_wait("az", slot, new_val):
                            all_ok = False
                        else:
                            snapshot_antdp[slot - 1] = new_val
                for slot, sp in [
                    (1, self.sp_az_range_1),
                    (2, self.sp_az_range_2),
                    (3, self.sp_az_range_3),
                ]:
                    new_val = int(sp.value())
                    old_val = snapshot_range[slot - 1]
                    if self._antenna_value_changed(old_val, new_val):
                        wrote_antenna_hw = True
                        self.lbl_status.setText(t("settings.status_range_saving", slot=slot))
                        QApplication.processEvents()
                        if hasattr(
                            self.ctrl, "set_antenna_range"
                        ) and not self._set_antenna_range_and_wait("az", slot, int(new_val)):
                            all_ok = False
                        else:
                            snapshot_range[slot - 1] = new_val
                if hasattr(self.ctrl, "sync_ui_command_response"):
                    dst_az = int(self.sp_slave_az.value())
                    for slot in (1, 2, 3):
                        new_name = self._antenna_display_name(slot - 1)
                        old_name = snapshot_antname[slot - 1]
                        # None = noch nie vom Rotor gelesen → trotzdem schreiben, wenn Wert gesetzt
                        if old_name is not None and str(old_name) == str(new_name):
                            continue
                        wrote_antenna_hw = True
                        self.lbl_status.setText(t("settings.status_antname_saving", slot=slot))
                        QApplication.processEvents()
                        cmd = f"SETANTNAME{slot}"
                        r = self.ctrl.sync_ui_command_response(
                            dst_az, cmd, new_name, f"ACK_{cmd}", timeout_s=1.5
                        )
                        if not _sync_got_ack_value(r):
                            all_ok = False
                        else:
                            snapshot_antname[slot - 1] = new_name
                            try:
                                az = self.ctrl.az
                                setattr(az, f"antname{slot}", new_name)
                            except Exception:
                                pass
                # Masthöhe (SETMASTHEIGHT)
                new_mast = float(self.sp_antenna_height.value())
                if snapshot_mast is None or abs(float(snapshot_mast) - new_mast) >= 0.05:
                    # None = noch nie vom Rotor gelesen → trotzdem schreiben wenn Wert > 0
                    # oder Snapshot bekannt und geändert
                    do_mast = snapshot_mast is not None or new_mast > 0.0
                    if do_mast and hasattr(self.ctrl, "set_mast_height"):
                        wrote_antenna_hw = True
                        self.lbl_status.setText(t("settings.status_mast_saving"))
                        QApplication.processEvents()
                        if self._set_mast_height_and_wait(new_mast):
                            snapshot_mast = new_mast
                        else:
                            all_ok = False
            self._snapshot_antoff = list(snapshot_antoff)
            self._snapshot_angle = list(snapshot_angle)
            self._snapshot_antdp = list(snapshot_antdp)
            self._snapshot_range = list(snapshot_range)
            self._snapshot_antname = list(snapshot_antname)
            self._snapshot_mast_height = snapshot_mast
            if wrote_antenna_hw:
                self.lbl_status.setText(
                    t("settings.status_az_saved") if all_ok else t("settings.status_az_error")
                )
                QApplication.processEvents()
                if not all_ok:
                    QMessageBox.warning(
                        self,
                        t("settings.msgbox_az_title"),
                        t("settings.msgbox_az_error"),
                    )
            else:
                self.lbl_status.setText(t("settings.status_saved"))
                QApplication.processEvents()
        else:
            self.lbl_status.setText(t("settings.status_saved"))
            QApplication.processEvents()

        _pre_cont = getattr(self, "_snapshot_controller", None)
        try:
            _remote_before = bool(_pre_cont[14]) if _pre_cont is not None and len(_pre_cont) > 14 else None
        except Exception:
            _remote_before = None
        if not self._save_controller_hw_if_changed():
            self.lbl_status.setText(t("settings.controller_status_write_fail"))
            QApplication.processEvents()
            QMessageBox.warning(
                self,
                t("settings.title"),
                t("settings.controller_status_write_fail"),
            )
        else:
            # Verbindung zum Controller steht oft erst nach dem Speichern (Mode/USB): Werte
            # und Lese-LED aktualisieren, ohne dass man den Tab wechseln muss.
            try:
                _remote_now = bool(self.chk_cont_usb_remote.isChecked())
                if (
                    self._controller_hw_enabled()
                    and self._controller_tab_is_current()
                    and (
                        not bool(getattr(self, "_controller_led_ok", False))
                        or (_remote_before is not None and _remote_before != _remote_now)
                    )
                ):
                    self._schedule_controller_reload_when_connected(300)
            except Exception:
                pass

        if not self._save_park_home_if_changed():
            self.lbl_status.setText(t("settings.park_home_write_fail"))
            QApplication.processEvents()
            QMessageBox.warning(
                self,
                t("settings.title"),
                t("settings.park_home_write_fail"),
            )

        if not self._save_strom_limits_if_changed():
            self.lbl_status.setText(t("settings.strom_limits_write_fail"))
            QApplication.processEvents()
            QMessageBox.warning(
                self,
                t("settings.title"),
                t("settings.strom_limits_write_fail"),
            )

        self.save_cfg_cb(self.cfg)
        self._apply_ids_live()
        self.pst.restart(
            self.cfg["pst_server"]["listen_host"],
            int(self.cfg["pst_server"]["listen_port_az"]),
            int(self.cfg["pst_server"]["listen_port_el"]),
        )
        self._apply_rotctld_server_live()
        self._apply_map_webserver_live(show_error=True)

        if lang_changed:
            load_lang(new_lang)

        if self._map_window is not None:
            try:
                self._map_window.reload_for_settings_change()
            except Exception:
                pass

        if self.after_apply_cb:
            self.after_apply_cb()

        # PST-Serial (after_apply_cb) zuerst anwenden, dann Rig-Bridge — sonst COM-Konflikt
        # mit virtuellen com0com-Ports (PermissionError 13).
        try:
            if self.rig_bridge_manager is not None and "rig_bridge" in self.cfg:
                self.rig_bridge_manager.update_config(self.cfg["rig_bridge"])
        except Exception as exc:
            self.logbuf.write("WARN", f"Rig-Bridge Konfigurationsübernahme fehlgeschlagen: {exc}")

        if lang_changed and self.rebuild_ui_cb:
            self.rebuild_ui_cb()
        return True

    @staticmethod
    def _parse_hw_int(s: str | None) -> int | None:
        if s is None:
            return None
        try:
            return int(float(str(s).strip().split(";")[0].replace(",", ".")))
        except Exception:
            return None

    @staticmethod
    def _sanitize_controller_name(s: str) -> str:
        return sanitize_antenna_name(s)

    def _rotor_has_abs_encoder_type3(self) -> bool:
        """Absolut-Encoder am Rotor (GETENCTYPE=3/4/5): kein Anemometer an der Achse."""
        try:
            fn = getattr(self.ctrl, "abs_encoder_no_homing", None)
            if callable(fn):
                return bool(fn())
        except Exception:
            pass
        return False

    def _controller_wind_anemo_ui_value(self) -> int:
        """Windmesser-Checkbox → 0/1; bei Absolut-Encoder (3/4/5) immer aus."""
        if self._rotor_has_abs_encoder_type3():
            return 0
        return 1 if self.chk_cont_wind_anemo.isChecked() else 0

    def update_encoder_dependent_ui(self) -> None:
        """Nach GETENCTYPE: abhängige Controller-/UI-Zeilen aktualisieren."""
        self._update_wind_anemo_row_visibility()
        self._update_enc_zero_button_ui()
        self._update_az_overlap_checkboxes_ui()
        self._update_weather_tab_visibility()
        try:
            self._sync_update_tab_axes_visibility()
        except Exception:
            pass

    def _update_az_overlap_checkboxes_ui(self, *_args) -> None:
        """Kürzerer Weg / 0…360-Ausgabe bei MAXDG > 360° (Encoder Typ 1/2/3); Ausgabe nur mit kürzerem Weg.

        Checked-Zustand der 0…360-Box nicht anfassen: Beim Start ist GETMAXDG oft
        noch unbekannt (show=False) — ein Force-Uncheck würde den aus der Config
        geladenen Haken verwerfen, während „Kürzerer Weg“ stehen bleibt.
        Speichern schreibt ``az_report_mod360`` ohnehin nur wenn kürzerer Weg an ist.
        """
        max_known = bool(getattr(self.ctrl, "_max_deg_known", False))
        show = max_known and az_extended_range_active(getattr(self.ctrl, "az", None))
        gb = getattr(self, "_gb_az_shortest", None)
        if gb is not None:
            gb.setVisible(show)
        shortest_on = show and self._az_shortest_checked()
        for attr in (
            "chk_pst_az_report_mod360",
            "chk_udp_pst_az_report_mod360",
            "chk_rotctld_az_report_mod360",
            "chk_gs232_az_report_mod360",
            "chk_easycomm_az_report_mod360",
            "chk_dcu1_az_report_mod360",
            "chk_n1mm_az_report_mod360",
        ):
            chk_mod = getattr(self, attr, None)
            if chk_mod is None:
                continue
            chk_mod.setVisible(shortest_on)
            chk_mod.setEnabled(shortest_on)

    def _update_enc_zero_button_ui(self) -> None:
        """Absolut-Encoder mit Soft-Zero (Typ 3/5): Nullpunkt-Button hinter der AZ-Achse."""
        from ..rotor_setup_steps import setenczero_allowed

        btn = getattr(self, "btn_set_enc_zero_az", None)
        if btn is None:
            return
        et = None
        try:
            if bool(getattr(self.ctrl, "encoder_type_known", False)):
                et = int(getattr(self.ctrl, "encoder_type", -1))
        except (TypeError, ValueError):
            et = None
        show = setenczero_allowed(et) and bool(self.chk_enable_az.isChecked())
        try:
            hw_on = bool(self.hw and self.hw.is_connected())
        except Exception:
            hw_on = False
        az_online = bool(getattr(getattr(self.ctrl, "az", None), "online", False))
        btn.setVisible(show)
        btn.setEnabled(show and hw_on and az_online)

    def _on_set_enc_zero_az(self) -> None:
        try:
            fn = getattr(self.ctrl, "set_enc_zero", None)
            if callable(fn):
                fn("AZ")
        except Exception:
            pass

    def _update_wind_anemo_row_visibility(self) -> None:
        """Windmesser am Controller: bei Absolut-Encoder (Typ 3/4/5) ausblenden."""
        if not hasattr(self, "chk_cont_wind_anemo"):
            return
        hide = self._rotor_has_abs_encoder_type3()
        self.chk_cont_wind_anemo.setVisible(not hide)
        if hide:
            self.chk_cont_wind_anemo.setChecked(False)
        self._update_wind_dir_display_row_visibility()

    def _controller_hw_enabled(self) -> bool:
        """True: Hardware-Controller ist eingeschaltet (Checkbox / Config)."""
        if hasattr(self, "chk_hw_controller_enabled"):
            return self.chk_hw_controller_enabled.isChecked()
        ch = self.cfg.get("controller_hw") or {}
        return bool(ch.get("enabled", True))

    def _on_hw_controller_toggled(self, checked: bool) -> None:
        # Sofort in cfg, damit Backup/Restore ohne „Übernehmen“ den Haken respektiert.
        self.cfg.setdefault("controller_hw", {})["enabled"] = bool(checked)
        self._apply_controller_enabled_ui()
        self._apply_controller_usb_remote_ui()

    def _sync_controller_link_cfg_from_ui(self) -> None:
        cl = self.cfg.setdefault("controller_link", {})
        if not isinstance(cl, dict):
            cl = {}
            self.cfg["controller_link"] = cl
        cl["mode"] = "com"
        cl["com_port"] = str(
            self.cb_cont_usb_com.currentData() or self.cb_cont_usb_com.currentText() or ""
        ).strip()
        cl["baudrate"] = 115200

    def _mark_controller_remote_in_snapshot(self, want_remote: bool) -> None:
        """Nach Mode-Switch: Snapshot-Remote-Bit anpassen, damit Speichern nicht nochmal umschaltet."""
        snap = getattr(self, "_snapshot_controller", None)
        if snap is None:
            return
        cur = list(snap)
        while len(cur) < 15:
            cur.append(0)
        cur[14] = 1 if want_remote else 0
        self._snapshot_controller = tuple(cur)

    def _on_cont_usb_remote_toggled(self, checked: bool) -> None:
        if getattr(self, "_controller_suppress_dirty", False):
            return
        if getattr(self, "_controller_mode_switch_busy", False):
            return
        if checked and bool(self.chk_cont_web.isChecked()):
            self.chk_cont_web.blockSignals(True)
            try:
                self.chk_cont_web.setChecked(False)
            finally:
                self.chk_cont_web.blockSignals(False)
        _chw_cfg = self.cfg.setdefault("controller_hw", {})
        _chw_cfg["usb_remote"] = bool(checked)
        _chw_cfg["link_mode"] = self._controller_link_mode_from_ui()
        self._apply_controller_usb_remote_ui()
        proxy = getattr(self, "_controller_remote_proxy", None)
        if proxy is None:
            return
        try:
            self._sync_controller_link_cfg_from_ui()
            import threading

            from PySide6.QtCore import QTimer

            cfg_snap = dict(self.cfg)
            want = bool(checked)
            self._controller_mode_switch_busy = True
            try:
                self.chk_cont_usb_remote.setEnabled(False)
            except Exception:
                pass
            try:
                self.lbl_status.setText(
                    t("settings.controller_status_remote_usb_on")
                    if want
                    else t("settings.controller_status_reading")
                )
                self._set_controller_wait_visible(True)
            except Exception:
                pass

            def _switch() -> None:
                ok = False
                try:
                    proxy.update_cfg(cfg_snap)
                    ok = bool(proxy.apply_mode(want, timeout_s=8.0))
                except Exception:
                    ok = False

                def _after() -> None:
                    self._controller_mode_switch_busy = False
                    try:
                        self.chk_cont_usb_remote.setEnabled(self._controller_hw_enabled())
                    except Exception:
                        pass
                    try:
                        self._set_controller_wait_visible(False)
                    except Exception:
                        pass
                    if ok:
                        try:
                            self._mark_controller_remote_in_snapshot(want)
                        except Exception:
                            pass
                        try:
                            self._load_controller_from_bus()
                        except Exception:
                            pass
                        try:
                            if not bool(getattr(self, "_controller_led_ok", False)) and (
                                not self._controller_link_connected()
                            ):
                                # Link kommt kurz nach apply_mode: nachladen, sobald verbunden.
                                self._schedule_controller_reload_when_connected(400)
                        except Exception:
                            pass
                    else:
                        try:
                            self.lbl_status.setText(
                                t("settings.controller_status_usb_offline")
                                if want
                                else t("settings.controller_status_write_fail")
                            )
                            self._set_controller_led_ok(False)
                        except Exception:
                            pass

                try:
                    QTimer.singleShot(0, self, _after)
                except Exception:
                    try:
                        _after()
                    except Exception:
                        pass

            threading.Thread(
                target=_switch,
                name="remote-usb-mode",
                daemon=True,
            ).start()
        except Exception:
            self._controller_mode_switch_busy = False

    def _controller_link_mode_from_ui(self) -> int:
        """0 = RS485, 1 = PC-USB (Remote USB), 2 = WEB (Browser / Web Serial)."""
        if bool(getattr(self, "chk_cont_web", None) and self.chk_cont_web.isChecked()):
            return 2
        if bool(getattr(self, "chk_cont_usb_remote", None) and self.chk_cont_usb_remote.isChecked()):
            return 1
        return 0

    def _on_cont_web_toggled(self, checked: bool) -> None:
        if getattr(self, "_controller_suppress_dirty", False):
            return
        if getattr(self, "_controller_mode_switch_busy", False):
            return
        chw = self.cfg.setdefault("controller_hw", {})
        if checked and bool(self.chk_cont_usb_remote.isChecked()):
            # Remote USB beenden (löst den Mode-Wechsel des lokalen COM-Proxys aus);
            # link_mode ist dabei schon WEB.
            chw["link_mode"] = 2
            self.chk_cont_usb_remote.setChecked(False)
        chw["usb_remote"] = bool(self.chk_cont_usb_remote.isChecked())
        chw["link_mode"] = self._controller_link_mode_from_ui()
        self._apply_controller_usb_remote_ui()

    def _apply_controller_usb_remote_ui(self) -> None:
        on = self._controller_hw_enabled() and bool(
            getattr(self, "chk_cont_usb_remote", None)
            and self.chk_cont_usb_remote.isChecked()
        )
        if hasattr(self, "chk_cont_usb_remote"):
            self.chk_cont_usb_remote.setEnabled(self._controller_hw_enabled())
        if hasattr(self, "chk_cont_web"):
            self.chk_cont_web.setEnabled(self._controller_hw_enabled())
        if hasattr(self, "_row_cont_usb_port"):
            self._row_cont_usb_port.setEnabled(on)

    def _apply_controller_enabled_ui(self) -> None:
        """Gruppe „Hardware-Controller“ ein-/ausgrauen; Checkbox bleibt bedienbar."""
        if not hasattr(self, "gb_controller"):
            return
        self.gb_controller.setEnabled(self._controller_hw_enabled())
        self._update_antenna_offset_enabled()
        self.update_encoder_dependent_ui()
        self._apply_controller_usb_remote_ui()

    def _controller_link_connected(self) -> bool:
        """True wenn der Link für Controller-GET/SET steht (USB oder Rotor-Bus)."""
        if bool(getattr(self, "chk_cont_web", None) and self.chk_cont_web.isChecked()):
            # WEB: Display hängt am Browser — Link steht, wenn der Browser-Relay aktiv ist.
            hw = getattr(self.ctrl, "ctrl_hw", None)
            try:
                return bool(
                    getattr(self.ctrl, "usb_remote", False)
                    and hw is not None
                    and hw.is_connected()
                )
            except Exception:
                return False
        if bool(getattr(self, "chk_cont_usb_remote", None) and self.chk_cont_usb_remote.isChecked()):
            hw = getattr(self, "ctrl_hw", None) or getattr(self.ctrl, "ctrl_hw", None)
            try:
                return bool(hw is not None and hw.is_connected())
            except Exception:
                return False
        try:
            return bool(self.hw.is_connected())
        except Exception:
            return False

    def _update_wind_dir_display_row_visibility(self) -> None:
        """Wind-Richtung (UI): nur sinnvoll mit Windmesser (Controller)."""
        if not hasattr(self, "_gb_wind_dir_display"):
            return
        show = (
            bool(self.chk_cont_wind_anemo.isChecked())
            and self.chk_cont_wind_anemo.isVisible()
        )
        self._gb_wind_dir_display.setVisible(show)

    def _controller_bus_dst(self) -> int:
        """RS485-Zieladresse für den Hardware-Controller (Einstellungsfeld Controller-ID)."""
        return int(self.sp_controller_id.value())

    def _controller_bus_read_enabled(self) -> bool:
        """GET* nur, wenn die Controller-ID mindestens einmal gespeichert wurde (bekannt)."""
        if not self._controller_hw_enabled():
            return False
        ch = self.cfg.get("controller_hw") or {}
        if not ch.get("cont_id_configured") and "cont_id" not in ch:
            return False
        if self._controller_bus_dst() == int(self.sp_master.value()):
            return False
        return True

    def _controller_encoder_delta_value(self) -> int:
        v = self.cb_cont_encoder_delta.currentData()
        try:
            i = int(v)
        except (TypeError, ValueError):
            i = 10
        return 1 if i == 1 else 10

    def _update_conled_brightness_label(self) -> None:
        if hasattr(self, "lbl_cont_display_brightness"):
            self.lbl_cont_display_brightness.setText(
                f"{int(self.sl_cont_display_brightness.value())} %"
            )

    def _on_conled_brightness_value_changed(self, _v: int) -> None:
        self._update_conled_brightness_label()

    def _on_conled_brightness_released(self) -> None:
        """SETCONLEDP beim Loslassen (nur bei echter Änderung durch Ziehen); Snapshot → kein Doppel-Write beim Speichern."""
        self._update_conled_brightness_label()
        if not self._controller_hw_enabled():
            return
        if not self._controller_link_connected():
            return
        if not hasattr(self.ctrl, "sync_ui_command_response"):
            return
        dst = self._controller_bus_dst()
        val = int(self.sl_cont_display_brightness.value())
        r = self.ctrl.sync_ui_command_response(
            dst, "SETCONLEDP", str(val), "ACK_SETCONLEDP"
        )
        if _sync_got_ack_value(r):
            self._snapshot_controller = self._controller_snapshot_from_ui()
        else:
            self.lbl_status.setText(t("settings.controller_status_write_fail"))

    def _controller_snapshot_from_ui(
        self,
    ) -> tuple:
        return (
            int(self.sp_controller_id.value()),
            int(self.sp_cont_pwm_slow.value()),
            int(self.sp_cont_pwm_fast.value()),
            int(self.sp_cont_beep_freq.value()),
            int(self.sp_cont_beep_vol.value()),
            int(self.sl_cont_display_brightness.value()),
            self._controller_wind_anemo_ui_value(),
            self._controller_encoder_delta_value(),
            1 if self.chk_cont_antenna_realign.isChecked() else 0,
            1 if self.chk_az_dipole_1.isChecked() else 0,
            1 if self.chk_az_dipole_2.isChecked() else 0,
            1 if self.chk_az_dipole_3.isChecked() else 0,
            int(self.sp_cont_az_rotor_id.value()),
            int(self.sp_cont_el_rotor_id.value()),
            1 if self.chk_cont_usb_remote.isChecked() else 0,
            1 if self.chk_cont_web.isChecked() else 0,
        )

    def _apply_controller_from_cfg_only(self) -> None:
        self._controller_suppress_dirty = True
        try:
            ch = self.cfg.get("controller_hw") or {}
            try:
                self.sp_controller_id.setValue(max(0, min(245, int(ch.get("cont_id", 2)))))
            except (TypeError, ValueError):
                self.sp_controller_id.setValue(2)
            try:
                self.sp_cont_pwm_slow.setValue(max(0, min(100, int(ch.get("slow_pwm", 30)))))
            except (TypeError, ValueError):
                self.sp_cont_pwm_slow.setValue(30)
            try:
                self.sp_cont_pwm_fast.setValue(max(0, min(100, int(ch.get("fast_pwm", 80)))))
            except (TypeError, ValueError):
                self.sp_cont_pwm_fast.setValue(80)
            try:
                self.sp_cont_beep_freq.setValue(
                    max(200, min(4000, int(ch.get("speaker_freq_hz", 1000))))
                )
            except (TypeError, ValueError):
                self.sp_cont_beep_freq.setValue(1000)
            try:
                self.sp_cont_beep_vol.setValue(max(0, min(50, int(ch.get("speaker_volume", 50)))))
            except (TypeError, ValueError):
                self.sp_cont_beep_vol.setValue(50)
            try:
                self.sl_cont_display_brightness.setValue(
                    max(0, min(100, int(ch.get("display_brightness_pct", 100))))
                )
            except (TypeError, ValueError):
                self.sl_cont_display_brightness.setValue(100)
            self._update_conled_brightness_label()
            self.chk_cont_wind_anemo.setChecked(bool(ch.get("wind_anemometer", False)))
            try:
                _ed = int(ch.get("encoder_delta", 10))
            except (TypeError, ValueError):
                _ed = 10
            if _ed not in (1, 10):
                _ed = 10
            self.cb_cont_encoder_delta.setCurrentIndex(0 if _ed == 1 else 1)
            self.chk_cont_antenna_realign.setChecked(bool(ch.get("antenna_realign_on_switch", False)))
            try:
                self.sp_cont_az_rotor_id.setValue(
                    max(0, min(254, int(ch.get("az_rotor_id", 20))))
                )
            except (TypeError, ValueError):
                self.sp_cont_az_rotor_id.setValue(20)
            try:
                self.sp_cont_el_rotor_id.setValue(
                    max(0, min(254, int(ch.get("el_rotor_id", 0))))
                )
            except (TypeError, ValueError):
                self.sp_cont_el_rotor_id.setValue(0)
            try:
                _web_cfg = int(ch.get("link_mode", 0)) == 2
            except (TypeError, ValueError):
                _web_cfg = False
            self.chk_cont_usb_remote.blockSignals(True)
            self.chk_cont_web.blockSignals(True)
            try:
                self.chk_cont_usb_remote.setChecked(
                    bool(ch.get("usb_remote", False)) and not _web_cfg
                )
                self.chk_cont_web.setChecked(_web_cfg)
            finally:
                self.chk_cont_usb_remote.blockSignals(False)
                self.chk_cont_web.blockSignals(False)
            cl = self.cfg.get("controller_link") if isinstance(self.cfg.get("controller_link"), dict) else {}
            try:
                self._refresh_com_ports_into(
                    self.cb_cont_usb_com, select=str(cl.get("com_port", "") or "")
                )
            except Exception:
                pass
            self._apply_controller_usb_remote_ui()
            # cfg hat Vorrang — Proxy an Config halten (nicht an falsch gelesenen Bus)
            try:
                self.cfg.setdefault("controller_hw", {})["usb_remote"] = bool(
                    self.chk_cont_usb_remote.isChecked()
                )
                self.cfg["controller_hw"]["link_mode"] = self._controller_link_mode_from_ui()
                proxy = getattr(self, "_controller_remote_proxy", None)
                if proxy is not None:
                    proxy.update_cfg(self.cfg)
            except Exception:
                pass
            ui_dips = list((self.cfg.get("ui") or {}).get("antenna_dipoles_az", [False, False, False]))
            while len(ui_dips) < 3:
                ui_dips.append(False)
            self.chk_az_dipole_1.setChecked(bool(ui_dips[0]))
            self.chk_az_dipole_2.setChecked(bool(ui_dips[1]))
            self.chk_az_dipole_3.setChecked(bool(ui_dips[2]))
            self._snapshot_controller = self._controller_snapshot_from_ui()
            self._set_controller_led_ok(False)
            self._update_wind_dir_display_row_visibility()
        finally:
            self._controller_suppress_dirty = False

    def _controller_tab_is_current(self) -> bool:
        try:
            return int(self._settings_stack.currentIndex()) == int(
                getattr(self, "_tab_controller_index", -1)
            )
        except Exception:
            return False

    def _schedule_controller_reload_when_connected(self, delay_ms: int = 300, tries: int = 0) -> None:
        """Controller-Werte lesen, sobald der Link steht (Verbindung nach Speichern/Umschalten dauert).

        Ohne das bleibt die Lese-LED rot, bis man den Tab wechselt. Es wird genau einmal geladen,
        sobald der Link verbunden ist; solange er fehlt, wird (begrenzt) erneut geprüft.
        """
        if tries == 0 and getattr(self, "_controller_reload_pending", False):
            return
        self._controller_reload_pending = True

        def _tick() -> None:
            try:
                if (
                    not self.isVisible()
                    or not self._controller_hw_enabled()
                    or not self._controller_tab_is_current()
                ):
                    self._controller_reload_pending = False
                    return
                if getattr(self, "_controller_mode_switch_busy", False) or getattr(
                    self, "_controller_load_busy", False
                ):
                    if tries < 25:
                        self._controller_reload_pending = False
                        self._schedule_controller_reload_when_connected(400, tries + 1)
                    else:
                        self._controller_reload_pending = False
                    return
                if self._controller_link_connected():
                    self._controller_reload_pending = False
                    self._load_controller_from_bus()
                    return
                if tries < 25:
                    self._controller_reload_pending = False
                    self._schedule_controller_reload_when_connected(400, tries + 1)
                else:
                    self._controller_reload_pending = False
            except Exception:
                self._controller_reload_pending = False

        QTimer.singleShot(int(delay_ms), self, _tick)

    def _set_controller_wait_visible(self, visible: bool) -> None:
        """„Warten“ neben der LED nur während laufender Bus-Abfrage."""
        tab = getattr(self, "_controller_tab", None)
        if tab is not None:
            tab.set_wait_visible(visible)
            return
        if not hasattr(self, "_lbl_controller_wait"):
            return
        self._lbl_controller_wait.setVisible(bool(visible))

    def _set_controller_led_ok(self, ok: bool) -> None:
        """LED neben „ID setzen“: grün = alle Controller-Werte vom Bus gelesen, sonst rot."""
        self._controller_led_ok = bool(ok)
        tab = getattr(self, "_controller_tab", None)
        lbl = None
        if tab is not None:
            lbl = getattr(tab, "_lbl_controller_led", None)
        if lbl is None:
            lbl = getattr(self, "_lbl_controller_led", None)
        if lbl is None:
            return
        d = px_to_dip(self, 6)
        s = px_to_dip(self, 12)
        if ok:
            bg, br = "#2e7d32", "#1b5e20"
        else:
            bg, br = "#c62828", "#8e0000"
        lbl.setStyleSheet(
            f"QLabel#controllerReadLed {{ background-color: {bg}; border: 1px solid {br}; "
            f"border-radius: {d}px; min-width: {s}px; max-width: {s}px; "
            f"min-height: {s}px; max-height: {s}px; }}"
        )
        try:
            lbl.update()
        except Exception:
            pass

    def _set_antenna_names_wait_visible(self, visible: bool) -> None:
        if not hasattr(self, "_lbl_antenna_names_wait"):
            return
        self._lbl_antenna_names_wait.setVisible(bool(visible))

    def _set_antenna_names_led_ok(self, ok: bool) -> None:
        """LED Tab Antennen: grün = GETANTNAME1–3 alle OK."""
        self._antenna_names_bus_read_ok = bool(ok)
        if hasattr(self, "_lbl_antenna_names_led"):
            d = px_to_dip(self, 6)
            s = px_to_dip(self, 12)
            if ok:
                bg, br = "#2e7d32", "#1b5e20"
            else:
                bg, br = "#c62828", "#8e0000"
            self._lbl_antenna_names_led.setStyleSheet(
                f"QLabel#antennaNamesReadLed {{ background-color: {bg}; border: 1px solid {br}; "
                f"border-radius: {d}px; min-width: {s}px; max-width: {s}px; "
                f"min-height: {s}px; max-height: {s}px; }}"
            )
        try:
            self._update_antenna_offset_enabled()
        except Exception:
            pass

    def _load_controller_from_bus(self) -> None:
        """Controller-Werte vom Bus lesen. Seriell: kein zweiter paralleler Lauf (QEventLoop-Reentranz)."""
        if getattr(self, "_controller_load_busy", False):
            self._controller_load_queued = True
            return
        self._controller_load_busy = True
        self._controller_load_queued = False
        try:
            self._load_controller_from_bus_impl()
        finally:
            self._controller_load_busy = False
            if self._controller_load_queued:
                QTimer.singleShot(0, self._load_controller_from_bus)

    def maybe_refresh_antenna_names_for_shortcuts_tab(self) -> None:
        """Rotor-Antennennamen lesen, falls noch kein erfolgreicher GETANTNAME-Lauf."""
        if not self.chk_enable_az.isChecked():
            self._apply_antenna_names_from_config_only()
            return
        if bool(getattr(self, "_antenna_names_bus_read_ok", False)):
            return
        QTimer.singleShot(0, self._load_rotor_antenna_names_from_bus)

    def _apply_antenna_names_from_config_only(self) -> None:
        """Ohne AZ: Namen aus Config/Defaults (kein GETANTNAME)."""
        from ..app_config import normalized_antenna_names

        defaults = [
            t("settings.antenna_1"),
            t("settings.antenna_2"),
            t("settings.antenna_3"),
        ]
        names = normalized_antenna_names(self.cfg, defaults=defaults)
        self.cfg.setdefault("ui", {})["antenna_names"] = list(names)
        if not hasattr(self, "_antenna_name_edits_az"):
            return
        self._controller_suppress_dirty = True
        try:
            for i, ed in enumerate(self._antenna_name_edits_az):
                ed.blockSignals(True)
                ed.setText(names[i])
                ed.blockSignals(False)
            self._snapshot_antname = list(names)
            # Kein Bus — LED aus, aber Shortcuts sollen nicht ewig nachladen.
            self._antenna_names_bus_read_ok = True
            self._set_antenna_names_wait_visible(False)
            if hasattr(self, "_lbl_antenna_names_led"):
                self._lbl_antenna_names_led.setStyleSheet(
                    "QLabel#antennaNamesReadLed { background:#888; border-radius:6px; }"
                )
        finally:
            self._controller_suppress_dirty = False
        try:
            st = getattr(self, "_shortcuts_tab", None)
            if st is not None:
                st.refresh_antenna_shortcut_row_labels()
        except Exception:
            pass

    def _load_rotor_antenna_names_from_bus(self) -> None:
        """GETANTNAME1–3 am AZ-Rotor anfordern (asynchron); UI über Refresh/Callback."""
        if getattr(self, "_antenna_names_load_busy", False):
            return
        if not self.chk_enable_az.isChecked():
            self._apply_antenna_names_from_config_only()
            return
        if not self.hw.is_connected():
            self._set_antenna_names_led_ok(False)
            self._set_antenna_names_wait_visible(False)
            return
        self._antenna_names_load_busy = True
        self._set_antenna_names_wait_visible(True)
        try:
            if hasattr(self.ctrl, "request_antenna_names"):
                self.ctrl.request_antenna_names()
            # Kurz warten, dann Cache in die Felder übernehmen (ohne Controller-DST)
            QTimer.singleShot(400, self._apply_rotor_antenna_names_from_cache)
            QTimer.singleShot(1200, self._apply_rotor_antenna_names_from_cache)
            QTimer.singleShot(2000, self._finish_antenna_names_bus_load)
        except Exception:
            self._antenna_names_load_busy = False
            self._set_antenna_names_wait_visible(False)
            self._set_antenna_names_led_ok(False)

    def _finish_antenna_names_bus_load(self) -> None:
        try:
            self._apply_rotor_antenna_names_from_cache()
        finally:
            self._antenna_names_load_busy = False
            self._set_antenna_names_wait_visible(False)

    def _apply_rotor_antenna_names_from_cache(self) -> None:
        """Namen aus Rotor-Cache (ctrl.az.antname*) in die Einstellungsfelder."""
        if not hasattr(self, "_antenna_name_edits_az"):
            return
        try:
            az = self.ctrl.az
        except Exception:
            self._set_antenna_names_led_ok(False)
            return
        names = [
            getattr(az, "antname1", None),
            getattr(az, "antname2", None),
            getattr(az, "antname3", None),
        ]
        ok = all(n is not None for n in names)
        if any(ed.hasFocus() for ed in self._antenna_name_edits_az):
            self._set_antenna_names_led_ok(ok)
            return
        self._controller_suppress_dirty = True
        try:
            for i, n in enumerate(names):
                if n is None:
                    continue
                self._antenna_name_edits_az[i].setText(self._sanitize_controller_name(str(n)))
            if ok:
                self._snapshot_antname = [
                    self._antenna_display_name(0),
                    self._antenna_display_name(1),
                    self._antenna_display_name(2),
                ]
                self._push_antenna_names_to_config()
            self._set_antenna_names_led_ok(ok)
        finally:
            self._controller_suppress_dirty = False
        try:
            st = getattr(self, "_shortcuts_tab", None)
            if st is not None:
                st.refresh_antenna_shortcut_row_labels()
        except Exception:
            pass

    def _load_controller_from_bus_impl(self) -> None:
        if not self._controller_hw_enabled():
            self._apply_controller_from_cfg_only()
            return
        if not hasattr(self.ctrl, "sync_ui_command_response"):
            self._apply_controller_from_cfg_only()
            return
        if getattr(self, "_controller_mode_switch_busy", False):
            # Mode-Switch läuft — danach kommt ohnehin ein Load.
            return
        want_remote = bool(self.chk_cont_usb_remote.isChecked())
        want_web = bool(self.chk_cont_web.isChecked())
        proxy = getattr(self, "_controller_remote_proxy", None)
        # Routing setzen — Mode-Switch macht apply_mode, Load darf nicht nochmal umschalten.
        try:
            if want_web:
                pass  # Link gehört dem Browser-Relay (setzt set_controller_link selbst)
            elif want_remote:
                if proxy is not None and not bool(proxy.is_active()):
                    # Noch nicht im Remote-Mode (z. B. Start): einmalig anstoßen.
                    proxy.update_cfg(self.cfg)
                    if not bool(proxy.apply_mode(True, timeout_s=6.0)):
                        self._apply_controller_from_cfg_only()
                        try:
                            self.lbl_status.setText(t("settings.controller_status_usb_offline"))
                        except Exception:
                            pass
                        return
                else:
                    self.ctrl.set_controller_link(self.ctrl_hw, True)
            else:
                self.ctrl.set_controller_link(self.ctrl_hw, False)
        except Exception:
            pass
        if not self._controller_link_connected():
            self._apply_controller_from_cfg_only()
            if want_remote or want_web:
                try:
                    self.lbl_status.setText(t("settings.controller_status_usb_offline"))
                except Exception:
                    pass
                # Tab ist offen, Link kommt oft erst kurz danach (Proxy/USB) — LED nachziehen.
                if self._controller_tab_is_current():
                    self._schedule_controller_reload_when_connected(300)
            return
        if not self._controller_bus_read_enabled():
            self._apply_controller_from_cfg_only()
            return
        dst = self._controller_bus_dst()
        self.lbl_status.setText(t("settings.controller_status_reading"))
        self._set_controller_led_ok(False)
        self._set_controller_wait_visible(True)
        QApplication.processEvents()
        c = self.ctrl
        # Kurze Timeouts: bei Ausfall nicht 5 s × 12 GETs warten.
        _to = 1.2
        self._controller_suppress_dirty = True
        try:
            acks: list[bool] = []
            p = c.sync_ui_command_response(dst, "GETCONTID", "0", "ACK_GETCONTID", timeout_s=_to)
            acks.append(_sync_got_ack_value(p))
            if p is not None and _sync_got_ack_value(p):
                v = self._parse_hw_int(p)
                if v is None:
                    v = self._parse_hw_int(str(p).split(";")[0].strip())
                if v is not None:
                    self.sp_controller_id.setValue(max(0, min(245, v)))
            # Profil ist die Quelle: weicht der Controller ab (Flash/uploadfs, anderes
            # Profil zuletzt), Profilwert zurückschreiben statt Controllerwert ins Profil
            # zu übernehmen — sonst landet er beim nächsten Speichern im Profil.
            prof_chw = self.cfg.get("controller_hw") if isinstance(self.cfg.get("controller_hw"), dict) else {}
            for sp, cmd, exp, lo, hi, cfg_key, set_cmd in (
                (self.sp_cont_pwm_slow, "GETCONSPWM", "ACK_GETCONSPWM", 0, 100, "slow_pwm", "SETCONSPWM"),
                (self.sp_cont_pwm_fast, "GETCONFPWM", "ACK_GETCONFPWM", 0, 100, "fast_pwm", "SETCONFPWM"),
                (self.sp_cont_beep_freq, "GETCONFRQ", "ACK_GETCONFRQ", 200, 4000, "speaker_freq_hz", "SETCONFRQ"),
                (self.sp_cont_beep_vol, "GETLSL", "ACK_GETLSL", 0, 50, "speaker_volume", "SETLSL"),
                (
                    self.sl_cont_display_brightness,
                    "GETCONLEDP",
                    "ACK_GETCONLEDP",
                    0,
                    100,
                    "display_brightness_pct",
                    "SETCONLEDP",
                ),
            ):
                rp = c.sync_ui_command_response(dst, cmd, "0", exp, timeout_s=_to)
                if cmd in ("GETCONFRQ", "GETLSL", "GETCONLEDP"):
                    if _sync_nak_notimpl(rp):
                        acks.append(True)
                        continue
                    if rp is not None and str(rp).startswith(SYNC_UI_NAK_PREFIX):
                        acks.append(False)
                        continue
                acks.append(_sync_got_ack_value(rp))
                if rp is None or not _sync_got_ack_value(rp):
                    continue
                w = self._parse_hw_int(rp)
                if w is None:
                    w = self._parse_hw_int(str(rp).split(";")[0].strip())
                if w is None:
                    continue
                prof_v = None
                if cfg_key in prof_chw:
                    try:
                        prof_v = max(lo, min(hi, int(prof_chw.get(cfg_key))))
                    except (TypeError, ValueError):
                        prof_v = None
                if prof_v is not None and prof_v != int(w):
                    c.sync_ui_command_response(
                        dst, set_cmd, str(prof_v), "ACK_" + set_cmd, timeout_s=_to
                    )
                    sp.setValue(prof_v)
                else:
                    sp.setValue(max(lo, min(hi, w)))
            if self._rotor_has_abs_encoder_type3():
                acks.append(True)
            else:
                rp_ano = c.sync_ui_command_response(
                    dst, "GETCONANO", "0", "ACK_GETCONANO", timeout_s=_to
                )
                if _sync_nak_notimpl(rp_ano):
                    acks.append(True)
                elif rp_ano is not None and str(rp_ano).startswith(SYNC_UI_NAK_PREFIX):
                    acks.append(False)
                else:
                    acks.append(_sync_got_ack_value(rp_ano))
                    if rp_ano is not None and _sync_got_ack_value(rp_ano):
                        w = self._parse_hw_int(rp_ano)
                        if w is None:
                            w = self._parse_hw_int(str(rp_ano).split(";")[0].strip())
                        if w is not None:
                            self.chk_cont_wind_anemo.setChecked(bool(int(w)))
            rp_del = c.sync_ui_command_response(
                dst, "GETCONDELTA", "0", "ACK_GETCONDELTA", timeout_s=_to
            )
            if _sync_nak_notimpl(rp_del):
                acks.append(True)
            elif rp_del is not None and str(rp_del).startswith(SYNC_UI_NAK_PREFIX):
                acks.append(False)
            else:
                acks.append(_sync_got_ack_value(rp_del))
                if rp_del is not None and _sync_got_ack_value(rp_del):
                    w = self._parse_hw_int(rp_del)
                    if w is None:
                        w = self._parse_hw_int(str(rp_del).split(";")[0].strip())
                    if w is not None:
                        wi = int(w)
                        if wi == 1:
                            self.cb_cont_encoder_delta.setCurrentIndex(0)
                        elif wi == 10:
                            self.cb_cont_encoder_delta.setCurrentIndex(1)
            rp_cha = c.sync_ui_command_response(
                dst, "GETCONCHA", "0", "ACK_GETCONCHA", timeout_s=_to
            )
            if _sync_nak_notimpl(rp_cha):
                acks.append(True)
            elif rp_cha is not None and str(rp_cha).startswith(SYNC_UI_NAK_PREFIX):
                acks.append(False)
            else:
                acks.append(_sync_got_ack_value(rp_cha))
                if rp_cha is not None and _sync_got_ack_value(rp_cha):
                    w = self._parse_hw_int(rp_cha)
                    if w is None:
                        w = self._parse_hw_int(str(rp_cha).split(";")[0].strip())
                    if w is not None:
                        self.chk_cont_antenna_realign.setChecked(bool(int(w)))
            for sp, cmd, exp in (
                (self.sp_cont_az_rotor_id, "GETCONTAZID", "ACK_GETCONTAZID"),
                (self.sp_cont_el_rotor_id, "GETCONTELID", "ACK_GETCONTELID"),
            ):
                rp_id = c.sync_ui_command_response(dst, cmd, "0", exp, timeout_s=_to)
                if _sync_nak_notimpl(rp_id):
                    acks.append(True)
                    continue
                if rp_id is not None and str(rp_id).startswith(SYNC_UI_NAK_PREFIX):
                    acks.append(False)
                    continue
                acks.append(_sync_got_ack_value(rp_id))
                if rp_id is not None and _sync_got_ack_value(rp_id):
                    w = self._parse_hw_int(rp_id)
                    if w is None:
                        w = self._parse_hw_int(str(rp_id).split(";")[0].strip())
                    if w is not None:
                        sp.setValue(max(0, min(254, int(w))))
            rp_rem = c.sync_ui_command_response(
                dst, "GETCONREMOTE", "0", "ACK_GETCONREMOTE", timeout_s=_to
            )
            if _sync_nak_notimpl(rp_rem):
                acks.append(True)
            elif rp_rem is not None and str(rp_rem).startswith(SYNC_UI_NAK_PREFIX):
                acks.append(False)
            else:
                # Checkbox bleibt Config-Quelle — Bus-Wert überschreibt den Haken nicht.
                acks.append(_sync_got_ack_value(rp_rem))
            _n_ctrl_reads = 1 + 5 + 1 + 1 + 1 + 2 + 1
            all_ok = len(acks) == _n_ctrl_reads and all(acks)
            self.lbl_status.setText(t("settings.controller_status_saved"))
            self._set_controller_led_ok(all_ok)
            self._snapshot_controller = self._controller_snapshot_from_ui()
        finally:
            self._controller_suppress_dirty = False
            self._set_controller_wait_visible(False)
            self.update_encoder_dependent_ui()

    def _save_controller_hw_if_changed(self) -> bool:
        if not self._controller_hw_enabled():
            self._snapshot_controller = self._controller_snapshot_from_ui()
            return True
        if not hasattr(self.ctrl, "sync_ui_command_response"):
            self._snapshot_controller = self._controller_snapshot_from_ui()
            return True
        if getattr(self, "_controller_mode_switch_busy", False):
            # Umschaltung läuft (Toggle) — Config ist schon gesetzt; kein paralleles Write.
            return True
        snap = getattr(self, "_snapshot_controller", None)
        cur = self._controller_snapshot_from_ui()
        if snap is not None and len(snap) < len(cur):
            snap = tuple(snap) + tuple(cur[i] for i in range(len(snap), len(cur)))
        if snap is None:
            snap = cur
        if snap == cur:
            return True

        want_remote = bool(cur[14]) if len(cur) > 14 else False
        was_remote = bool(snap[14]) if len(snap) > 14 else False
        proxy = getattr(self, "_controller_remote_proxy", None)
        c = self.ctrl
        all_ok = True
        dst = int(cur[0])
        _to = 1.5

        try:
            self._sync_controller_link_cfg_from_ui()
        except Exception:
            pass
        if proxy is not None:
            try:
                proxy.update_cfg(self.cfg)
            except Exception:
                pass

        # 1) Mode einmalig sicherstellen (Toggle hat das meist schon erledigt).
        proxy_active = bool(proxy.is_active()) if proxy is not None else False
        want_web = bool(cur[15]) if len(cur) > 15 else False
        if want_web:
            # WEB: Link gehört dem Browser-Relay; lokaler COM-Proxy muss aus sein.
            if proxy_active and proxy is not None:
                try:
                    proxy.apply_mode(False, timeout_s=8.0)
                except Exception:
                    pass
        elif want_remote != proxy_active:
            if proxy is None:
                all_ok = False
            else:
                try:
                    if not bool(proxy.apply_mode(want_remote, timeout_s=8.0)):
                        all_ok = False
                except Exception:
                    all_ok = False
            if not all_ok:
                return False
        elif want_remote:
            try:
                c.set_controller_link(self.ctrl_hw, True)
            except Exception:
                pass
        else:
            try:
                c.set_controller_link(self.ctrl_hw, False)
            except Exception:
                pass

        if not self._controller_link_connected():
            # Offline: Config behalten, kein Write-Fail für reine Mode/UI-Änderungen.
            self._snapshot_controller = cur
            return True

        # 2) Nur geänderte Werte schreiben — SETCONREMOTE nicht nochmal (apply_mode).
        if snap[0] != cur[0]:
            id_dst = int(cur[0]) if int(snap[0]) == 0 else int(snap[0])
            r = c.sync_ui_command_response(
                id_dst, "SETCONTID", str(int(cur[0])), "ACK_SETCONTID", timeout_s=_to
            )
            if not _sync_got_ack_value(r):
                all_ok = False
        if snap[1] != cur[1]:
            r = c.sync_ui_command_response(
                dst, "SETCONSPWM", str(int(cur[1])), "ACK_SETCONSPWM", timeout_s=_to
            )
            if not _sync_got_ack_value(r):
                all_ok = False
        if snap[2] != cur[2]:
            r = c.sync_ui_command_response(
                dst, "SETCONFPWM", str(int(cur[2])), "ACK_SETCONFPWM", timeout_s=_to
            )
            if not _sync_got_ack_value(r):
                all_ok = False
        if snap[3] != cur[3]:
            r = c.sync_ui_command_response(
                dst, "SETCONFRQ", str(int(cur[3])), "ACK_SETCONFRQ", timeout_s=_to
            )
            if not _sync_got_ack_value(r):
                all_ok = False
        if snap[4] != cur[4]:
            r = c.sync_ui_command_response(
                dst, "SETLSL", str(int(cur[4])), "ACK_SETLSL", timeout_s=_to
            )
            if not _sync_got_ack_value(r):
                all_ok = False
        if snap[5] != cur[5]:
            r = c.sync_ui_command_response(
                dst, "SETCONLEDP", str(int(cur[5])), "ACK_SETCONLEDP", timeout_s=_to
            )
            if not _sync_got_ack_value(r):
                all_ok = False
        if snap[6] != cur[6] and not self._rotor_has_abs_encoder_type3():
            r = c.sync_ui_command_response(
                dst, "SETCONANO", str(int(cur[6])), "ACK_SETCONANO", timeout_s=_to
            )
            if not _sync_got_ack_value(r):
                all_ok = False
        if snap[7] != cur[7]:
            r = c.sync_ui_command_response(
                dst, "SETCONDELTA", str(int(cur[7])), "ACK_SETCONDELTA", timeout_s=_to
            )
            if not _sync_got_ack_value(r):
                all_ok = False
        if snap[8] != cur[8]:
            r = c.sync_ui_command_response(
                dst, "SETCONCHA", str(int(cur[8])), "ACK_SETCONCHA", timeout_s=_to
            )
            if not _sync_got_ack_value(r):
                all_ok = False
        if len(cur) > 12 and (len(snap) <= 12 or snap[12] != cur[12]):
            r = c.sync_ui_command_response(
                dst, "SETCONTAZID", str(int(cur[12])), "ACK_SETCONTAZID", timeout_s=_to
            )
            if not _sync_got_ack_value(r):
                all_ok = False
        if len(cur) > 13 and (len(snap) <= 13 or snap[13] != cur[13]):
            r = c.sync_ui_command_response(
                dst, "SETCONTELID", str(int(cur[13])), "ACK_SETCONTELID", timeout_s=_to
            )
            if not _sync_got_ack_value(r):
                all_ok = False

        # Nur-Mode-Wechsel ohne andere Diffs: nach apply_mode fertig.
        if was_remote != want_remote and all_ok:
            pass

        if all_ok:
            self._snapshot_controller = cur
        return all_ok

    def _on_broadcast_setconidf(self) -> None:
        """SETCONIDF an Broadcast 255: neue Controller-ID (Wert aus dem Feld)."""
        if not self._controller_hw_enabled():
            QMessageBox.information(
                self,
                t("settings.title"),
                t("settings.controller_broadcast_disabled"),
            )
            return
        if not self._controller_link_connected():
            QMessageBox.information(
                self,
                t("settings.title"),
                t("settings.controller_setconidf_offline"),
            )
            return
        mid = int(self.sp_master.value())
        cid = int(self.sp_controller_id.value())
        if cid == mid:
            QMessageBox.warning(
                self,
                t("settings.title"),
                t("settings.controller_err_same_as_master", mid=mid),
            )
            return
        if not hasattr(self.ctrl, "broadcast_setconidf"):
            return
        self.ctrl.broadcast_setconidf(cid)
        ch = self.cfg.setdefault("controller_hw", {})
        ch["cont_id_configured"] = True
        ch["cont_id"] = int(cid)
        try:
            self.ctrl.set_controller_cont_id(int(cid))
        except Exception:
            pass
        self.lbl_status.setText(t("settings.controller_setconidf_sent"))
        QApplication.processEvents()
        # Kurze Pause, dann alle Controller-Werte wie beim Öffnen der Seite vom Bus lesen
        QTimer.singleShot(250, self._load_controller_from_bus)

    def _save_and_close(self):
        """Speichern (inkl. Antennen-Versätze), Status anzeigen, dann Fenster schließen."""
        if not self._save_clicked():
            return
        self.lbl_status.setText(t("settings.status_closing"))
        QApplication.processEvents()
        QTimer.singleShot(600, self.close)

    def _save_only(self):
        """Wie _save_and_close, aber das Fenster bleibt offen.

        Nuetzlich, wenn man mehrere Aenderungen nacheinander uebernehmen moechte,
        ohne jedes Mal die Einstellungen neu oeffnen zu muessen. Die Erfolgs-
        meldung wird bereits in ``_save_clicked`` gesetzt (``status_saved``).
        """
        self._save_clicked()
        QApplication.processEvents()
