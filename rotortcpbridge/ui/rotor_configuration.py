"""Fenster 'Befehle' für RotorTcpBridge."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QCloseEvent, QFontDatabase, QShowEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..axis_link import ensure_axis_tcp_link
from ..rs485_protocol import BROADCAST_DST, build
from ..command_catalog import command_specs, format_cmd_tooltip
from ..app_icon import get_app_icon
from ..i18n import format_tooltip, t, tt
from ..rotor_backup import (
    apply_gui_config_from_backup,
    apply_live_ids_from_cfg,
    build_backup_work,
    controller_hw_enabled,
    encoder_type_from_backup_entries,
    encoder_type_from_ctrl,
    extract_gui_config_for_backup,
    filter_restore_entries_for_encoder,
    get_params_for_get,
    load_rotor_config_xml,
    parse_encoder_type_value,
    save_rotor_config_xml,
)
from ..backup import backups_dir


_CMD_RE = re.compile(r"^[A-Z0-9_]+$")
# Nicht im oberen CMD-Dropdown: nur über dedizierte UI (z. B. Broadcast-Ziel 255).
_HIDE_FROM_MANUAL_CMD_COMBO = frozenset(
    {
        "SETROTORID",
        "SETINCSWAPXY",
        "SETINCINVREF",
        "SETINCINVSEN",
        "SETINCINVROT",
        "SETINCMOUNT",
        "SETINCLIM180",
        "SETINCCAL",
        "SETINCFS1G",
        "SETINCDEC",
        "SETINCFILT",
        "SETINCWLAN",
        "SETINCDBG",
    }
)
_SET_TO_GET_SPECIAL_MAP = {
    "SETSWAPTEMP": "GETSWAPTMP",
    "SETHOMERETURN": "GETHOMRETURN",
    "SETISFILTERLEN": "GETFILTERLEN",
    "SETISGRACEMS": "GETGRACEMS",
    "SETTEMPA": "GETTEMPAW",
    "SETTEMPM": "GETTEMPMW",
}

# Block 1: (label_key, SET-CMD, GET-CMD) – GETTEMPMW für SETTEMPM
_BLOCK1_DEFS = [
    ("cmd.label_rotor_id", "SETID", "GETID"),
    ("cmd.label_rotor_type", "SETROTORTYPE", "GETROTORTYPE"),
    ("cmd.label_enc_type", "SETENCTYPE", "GETENCTYPE"),
    ("cmd.label_enc_counts_ring", "SETENCCRI", "GETENCCRI"),
    ("cmd.label_enc_counts_axis", "SETENCCAX", "GETENCCAX"),
    ("cmd.label_wind_sensor", "SETWINDENABLE", "GETWINDENABLE"),
    ("cmd.label_wind_offset", "SETWINDDIROF", "GETWINDDIROF"),
    ("cmd.label_max_motor_temp", "SETTEMPM", "GETTEMPMW"),
    ("cmd.label_swap_temp", "SETSWAPTEMP", "GETSWAPTMP"),
    ("cmd.label_ramp", "SETRAMP", "GETRAMP"),
    ("cmd.label_arrtol", "SETARRTOL", "GETARRTOL"),
    ("cmd.label_pos_timeout", "SETPOSTIMEOUT", "GETPOSTIMEOUT"),
    ("cmd.label_homing_timeout", "SETHOMETIMEOUT", "GETHOMETIMEOUT"),
    ("cmd.label_home_pos", "SETHOMEPOS", "GETHOMEPOS"),
    ("cmd.label_max_angle", "SETMAXDG", "GETMAXDG"),
    ("cmd.label_wlan", "SETWLAN", "GETWLAN"),
]

# Block 2
_BLOCK2_DEFS = [
    ("cmd.label_end_switches", "SETENDSTC", "GETENDSTC"),
    ("cmd.label_end_inv", "SETENDINV", "GETENDINV"),
    ("cmd.label_home_return", "SETHOMERETURN", "GETHOMRETURN"),
    ("cmd.label_homing_pwm", "SETHOMEPWM", "GETHOMEPWM"),
    ("cmd.label_homing_seek_pwm", "SETHOMESEEKPPWM", "GETHOMESEEKPPWM"),
    ("cmd.label_homing_backoff_pwm", "SETHOMEBACKOFF", "GETHOMEBACKOFF"),
    ("cmd.label_home_bl_scale", "SETHOMEBLSCALE", "GETHOMEBLSCALE"),
    ("cmd.label_min_pwm", "SETMINPWM", "GETMINPWM"),
    ("cmd.label_dgcal", "SETDGCAL", "GETDGCAL"),
    ("cmd.label_current_warn", "SETIWARN", "GETIWARN"),
    ("cmd.label_current_max", "SETIMAX", "GETIMAX"),
    ("cmd.label_cal_pwm1", "SETCALPWM1", "GETCALPWM1"),
    ("cmd.label_cal_pwm2", "SETCALPWM2", "GETCALPWM2"),
    ("cmd.label_cal_pwm3", "SETCALPWM3", "GETCALPWM3"),
]


def _BLOCK1():
    return [(t(key), sc, gc) for key, sc, gc in _BLOCK1_DEFS]


def _BLOCK2():
    return [(t(key), sc, gc) for key, sc, gc in _BLOCK2_DEFS]


# Tupel: (min, max, unit, is_current_mA, is_timeout_s)
# is_current_mA : Eingabe mA, Senden/Empfangen mV  (0–1300 mV = 0–10 A)
# is_timeout_s  : Eingabe Sekunden, Senden/Empfangen ms
_PARAM_SPEC = {
    "SETID": (1, 254, "ID", False, False),
    "SETROTORTYPE": (1, 3, "", False, False),
    "SETENCTYPE": (1, 5, "", False, False),
    "SETENCCRI": (None, None, "Cnt.", False, False),
    "SETENCCAX": (None, None, "Cnt.", False, False),
    "SETWINDENABLE": (0, 1, "", False, False),
    "SETWINDDIROF": (0, 360, "°", False, False),
    "SETTEMPM": (0, 90, "°C", False, False),
    "SETSWAPTEMP": (0, 1, "", False, False),
    "SETRAMP": (0, 60, "°", False, False),
    "SETARRTOL": (0, 5, "°", False, False),
    "SETPOSTIMEOUT": (1, 600, "s", False, True),
    "SETHOMETIMEOUT": (1, 600, "s", False, True),
    "SETENDSTC": (0, 2, "", False, False),
    "SETENDINV": (0, 1, "", False, False),
    "SETHOMERETURN": (0, 1, "", False, False),
    "SETHOMEPWM": (0, 100, "%", False, False),
    "SETHOMESEEKPPWM": (0, 100, "%", False, False),
    # Homing: PWM (%) zum Herausfahren aus dem Endschalter.
    "SETHOMEBACKOFF": (0, 100, "%", False, False),
    "SETHOMEBLSCALE": (0, 1, "0…1", False, False),
    "SETHOMEPOS": (0, 720, "°", False, False),
    "SETMINPWM": (15, 100, "%", False, False),
    "SETMAXDG": (0, 720, "°", False, False),
    "SETWLAN": (0, 1, "", False, False),
    "SETDGCAL": (-360, 360, "°", False, False),
    "SETIWARN": (100, 10000, "mA", True, False),
    "SETIMAX": (100, 10000, "mA", True, False),
    "SETCALPWM1": (0, 100, "%", False, False),
    "SETCALPWM2": (0, 100, "%", False, False),
    "SETCALPWM3": (0, 100, "%", False, False),
}

_MV_PER_A = 130.0  # 1300 mV = 10 A

# SET-Befehle, bei denen nur ganzzahlige Prozentwerte erlaubt sind (keine Kommastellen).
_INTEGER_PERCENT_SET_CMDS = frozenset(
    {
        "SETHOMEPWM",
        "SETHOMESEEKPPWM",
        "SETHOMEBACKOFF",
        "SETMINPWM",
        "SETCALPWM1",
        "SETCALPWM2",
        "SETCALPWM3",
    }
)

# SET mit Dezimalwert 0..1 (kein int()-Truncate wie bei Homing-Winkeln).
_FLOAT_01_SET_CMDS = frozenset({"SETHOMEBLSCALE"})
# SET mit Dezimal-Winkel (Nachkommastellen behalten).
_FLOAT_ANGLE_SET_CMDS = frozenset({"SETDGCAL", "SETHOMEPOS", "SETMAXDG"})
# Ankunftstoleranz u. ä. mit bis zu 2 Nachkommastellen
_FLOAT_PREC2_SET_CMDS = frozenset({"SETARRTOL"})

# Spezielle Steuerelemente statt freier Zahleneingabe
_PARAM_COMBO_SET_CMDS = frozenset({"SETROTORTYPE", "SETENCTYPE", "SETENDSTC"})
_PARAM_CHECK_SET_CMDS = frozenset(
    {"SETWINDENABLE", "SETSWAPTEMP", "SETHOMERETURN", "SETWLAN", "SETENDINV"}
)

# Dropdown-Optionen: (Wert, i18n-Key)
_PARAM_COMBO_OPTIONS: dict[str, tuple[tuple[int, str], ...]] = {
    "SETROTORTYPE": (
        (1, "cmd.opt_rotor_type_1"),
        (2, "cmd.opt_rotor_type_2"),
        (3, "cmd.opt_rotor_type_3"),
    ),
    "SETENCTYPE": (
        (1, "cmd.opt_enc_type_1"),
        (2, "cmd.opt_enc_type_2"),
        (3, "cmd.opt_enc_type_3"),
        (4, "cmd.opt_enc_type_4"),
        (5, "cmd.opt_enc_type_5"),
    ),
    "SETENDSTC": (
        (0, "cmd.opt_endstc_0"),
        (1, "cmd.opt_endstc_1"),
        (2, "cmd.opt_endstc_2"),
    ),
}

_PARAM_EDIT_WIDTH = 90
_PARAM_COMBO_WIDTH = 86
_PARAM_BTN_WIDTH = 55
_PARAM_UNIT_WIDTH = 48
_PARAM_EDIT_LEFT_MARGIN = 5
_PARAM_LABEL_MIN_WIDTH = 170


class _HwTransferProgressDialog(QDialog):
    """Fortschritt für Backup/Wiederherstellen: Balken, Status, Abbrechen — kein Schließen per X."""

    cancelled = Signal()

    def __init__(self, title: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowIcon(get_app_icon())
        self.setModal(True)
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setMinimumWidth(420)
        self._allow_close = False
        self._cancel_requested = False

        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        self._lbl = QLabel(t("cmd.hint_backup_start"))
        self._lbl.setWordWrap(True)
        self._lbl.setMinimumHeight(40)
        lay.addWidget(self._lbl)
        self._bar = QProgressBar()
        self._bar.setRange(0, 1)
        self._bar.setValue(0)
        self._bar.setTextVisible(True)
        lay.addWidget(self._bar)
        row = QHBoxLayout()
        row.addStretch(1)
        self._btn_cancel = QPushButton(t("cmd.btn_cancel_transfer"))
        self._btn_cancel.setAutoDefault(False)
        self._btn_cancel.setDefault(False)
        self._btn_cancel.clicked.connect(self._on_cancel)
        row.addWidget(self._btn_cancel)
        lay.addLayout(row)

    def _on_cancel(self) -> None:
        if self._cancel_requested:
            return
        self._cancel_requested = True
        self._btn_cancel.setEnabled(False)
        self._lbl.setText(t("cmd.hint_transfer_cancelling"))
        self.cancelled.emit()

    def set_progress(self, current: int, total: int, text: str) -> None:
        total_i = max(0, int(total))
        cur_i = max(0, min(int(current), total_i if total_i > 0 else int(current)))
        if total_i <= 0:
            self._bar.setRange(0, 0)  # busy
        else:
            self._bar.setRange(0, total_i)
            self._bar.setValue(cur_i)
        self._lbl.setText(str(text or ""))

    def finish_and_close(self) -> None:
        self._allow_close = True
        self.accept()

    def reject(self) -> None:  # noqa: A003 — Qt API
        if self._allow_close:
            super().reject()
        else:
            self._on_cancel()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._allow_close:
            event.accept()
            return
        event.ignore()
        self._on_cancel()


class _GuiCallEvent(QEvent):
    """Führt eine Callback-Funktion im Thread des Empfängers aus (z. B. nach postEvent vom Reader)."""

    _registered_type: Optional[QEvent.Type] = None

    @classmethod
    def _type(cls) -> QEvent.Type:
        if cls._registered_type is None:
            cls._registered_type = QEvent.Type(QEvent.registerEventType())
        return cls._registered_type

    def __init__(self, fn: Callable[[], None]) -> None:
        super().__init__(self._type())
        self.fn = fn


class CommandButtonsWindow(QDialog):
    """Dialog mit Rotor-Parametern (Lesen/Schreiben) sowie Backup/Restore."""

    sig_get_result = Signal(str, str, str)
    sig_send_result = Signal(str, str, str, str)
    sig_backup_step_done = Signal(bool, str, str, int, str, str)
    sig_restore_step_done = Signal(bool, str, int, str, str)
    # Reader-/Worker-Thread → GUI: Slave-ID hat sich geändert (zuverlässiger als postEvent)
    sig_slave_id_renumbered = Signal(int, int)

    def __init__(
        self,
        cfg: dict,
        controller,
        save_cfg_cb,
        parent=None,
        after_slave_ids_changed_cb: Optional[Callable[[], None]] = None,
    ):
        super().__init__(parent)
        self.cfg = cfg
        self.ctrl = controller
        self.save_cfg_cb = save_cfg_cb
        self._after_slave_ids_changed_cb = after_slave_ids_changed_cb

        self.setWindowTitle(t("cmd.title"))
        self.setWindowFlag(Qt.WindowType.WindowMinimizeButtonHint, True)
        self.setWindowIcon(get_app_icon())
        self.setFixedSize(830, 798)

        self._backup_state: Optional[dict] = None
        self._restore_state: Optional[dict] = None
        self._xfer_progress: Optional[_HwTransferProgressDialog] = None
        self._BACKUP_DELAY_MS = 500
        self._RESTORE_DELAY_MS = 500
        self._BACKUP_MAX_RETRIES = 3
        self._RESTORE_MAX_RETRIES = 3
        self._block_auto_send = False
        self._auto_query_inflight = False
        self._auto_query_pending_cmd: str = ""
        self._auto_query_timer = QTimer(self)
        self._auto_query_timer.setSingleShot(True)
        self._auto_query_timer.timeout.connect(self._run_auto_query)

        # GET-Blöcke: Runde 1 alle Parameter, danach nur noch fehlgeschlagene bis max. Runde.
        self._PARAM_GET_MAX_ROUNDS = 4
        self._param_get_batch_id: int = 0
        self._param_get_round1_pending: int = 0
        self._param_get_round1_failed: list[tuple[int, str, str]] = []

        all_cmd_specs = command_specs()
        self._all_spec_by_name = {c.name: c for c in all_cmd_specs}
        set_cmds = {c.name for c in all_cmd_specs if c.name.startswith("SET")}
        get_cmds_hidden = set()
        for set_cmd in set_cmds:
            candidate = f"GET{set_cmd[3:]}"
            if candidate in self._all_spec_by_name:
                get_cmds_hidden.add(candidate)
            mapped = _SET_TO_GET_SPECIAL_MAP.get(set_cmd)
            if mapped and mapped in self._all_spec_by_name:
                get_cmds_hidden.add(mapped)
        self._cmd_specs = [
            c
            for c in all_cmd_specs
            if not (c.name.startswith("GET") and c.name in get_cmds_hidden)
            and c.name not in _HIDE_FROM_MANUAL_CMD_COMBO
        ]
        self._spec_by_name = {c.name: c for c in self._cmd_specs}
        self._param_rows: dict[str, tuple[QWidget, QPushButton]] = {}
        self._send_set_inflight: set[tuple[int, str]] = set()
        self._set_rotor_id_broadcast_inflight: bool = False
        # DST-Listenindex beim Senden von SETID/SETROTORID (Fallback für cfg-Zuordnung)
        self._id_change_combo_index: int = 0
        self._slave_renumber_old_snap: int | None = None

        root = QVBoxLayout(self)

        # Befehl zusammenstellen (oben)
        gb = QGroupBox(t("cmd.group_build"))
        gb.setToolTip(tt("cmd.tooltip_group_build"))
        gb.setFixedHeight(255)
        root.addWidget(gb)
        gl = QGridLayout(gb)

        self.cb_dst = self._make_dst_combo()
        self.cb_dst.currentIndexChanged.connect(self._on_dst_changed)
        self.cb_dst.currentIndexChanged.connect(self._update_frame)
        self.cb_cmd = QComboBox()
        self.cb_cmd.setEditable(True)
        self.cb_cmd.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        for spec in self._cmd_specs:
            self.cb_cmd.addItem(spec.name)
            idx = self.cb_cmd.count() - 1
            self.cb_cmd.setItemData(idx, format_cmd_tooltip(spec), Qt.ItemDataRole.ToolTipRole)
        last_cmd = (
            str(self.cfg.get("ui", {}).get("last_cmd", "SETPOSDG") or "SETPOSDG").strip().upper()
        )
        if last_cmd and last_cmd in self._spec_by_name:
            self.cb_cmd.setCurrentText(last_cmd)
        elif self.cb_cmd.count() > 0:
            self.cb_cmd.setCurrentIndex(0)

        self.lbl_cmd_info = QLabel("")
        self.lbl_cmd_info.setWordWrap(True)
        self.lbl_cmd_info.setMinimumHeight(70)
        self.lbl_cmd_info.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.lbl_cmd_info.setStyleSheet(
            "color: #111; background: #f2f2f2; border: 1px solid #c8c8c8; border-radius: 4px; padding: 6px;"
        )
        self.lbl_cmd_info.setToolTip(tt("cmd.tooltip_cmd_info"))

        self.ed_params = QLineEdit("0")
        self.ed_params.setPlaceholderText(t("cmd.params_placeholder"))
        self.ed_params.setToolTip(tt("cmd.tooltip_params"))

        self.ed_frame = QLineEdit()
        self.ed_frame.setReadOnly(True)
        self.ed_frame.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.ed_frame.setToolTip(tt("cmd.tooltip_frame"))

        btn_box = QVBoxLayout()
        self.btn_send = QPushButton(t("cmd.btn_send"))
        self.btn_send.setAutoDefault(False)
        self.btn_send.setDefault(False)
        self.btn_send.setToolTip(tt("cmd.tooltip_btn_send"))
        self.btn_backup = QPushButton(t("cmd.btn_backup"))
        self.btn_backup.setAutoDefault(False)
        self.btn_backup.setToolTip(tt("cmd.tooltip_btn_backup"))
        self.btn_restore = QPushButton(t("cmd.btn_restore"))
        self.btn_restore.setAutoDefault(False)
        self.btn_restore.setToolTip(tt("cmd.tooltip_btn_restore"))
        btn_box.addWidget(self.btn_send)
        btn_box.addWidget(self.btn_backup)
        btn_box.addWidget(self.btn_restore)

        self.cb_dst.setToolTip(tt("cmd.tooltip_dst"))
        self.cb_cmd.setToolTip(tt("cmd.tooltip_cmd"))

        lbl_dst = QLabel(t("cmd.dst_label"))
        lbl_dst.setToolTip(tt("cmd.tooltip_dst"))
        lbl_cmd = QLabel(t("cmd.cmd_label"))
        lbl_cmd.setToolTip(tt("cmd.tooltip_cmd"))
        lbl_params = QLabel(t("cmd.params_label"))
        lbl_params.setToolTip(tt("cmd.tooltip_params"))
        lbl_frame = QLabel(t("cmd.frame_label"))
        lbl_frame.setToolTip(tt("cmd.tooltip_frame"))

        gl.addWidget(lbl_dst, 0, 0)
        gl.addWidget(self.cb_dst, 0, 1)
        gl.addWidget(lbl_cmd, 0, 2)
        gl.addWidget(self.cb_cmd, 0, 3)
        gl.addWidget(lbl_params, 1, 0)
        gl.addWidget(self.ed_params, 1, 1, 1, 3)
        gl.addWidget(self.lbl_cmd_info, 3, 0, 1, 5)
        gl.addWidget(lbl_frame, 2, 0)
        gl.addWidget(self.ed_frame, 2, 1, 1, 3)
        gl.addLayout(btn_box, 0, 4, 3, 1)

        self.cb_cmd.currentIndexChanged.connect(self._update_frame)
        self.cb_cmd.currentIndexChanged.connect(self._on_cmd_index_changed)
        self.cb_cmd.editTextChanged.connect(self._update_frame)
        self.ed_params.textChanged.connect(self._update_frame)
        self.btn_send.clicked.connect(self._send_current)
        self.ed_params.returnPressed.connect(self._send_current)

        # Zwei Blöcke nebeneinander – Grid: Label | Eingabe | Einheit | Button
        blocks_h = QHBoxLayout()
        blocks_h.setSpacing(16)

        gb1 = QGroupBox(t("cmd.group_params"))
        gl1 = QGridLayout(gb1)
        gl1.setHorizontalSpacing(4)
        gl1.setVerticalSpacing(4)
        gl1.setColumnMinimumWidth(0, _PARAM_LABEL_MIN_WIDTH)
        gl1.setColumnMinimumWidth(1, _PARAM_EDIT_LEFT_MARGIN + _PARAM_EDIT_WIDTH)
        for row, (label, set_cmd, get_cmd) in enumerate(_BLOCK1()):
            ed, btn = self._add_param_row_to_grid(gl1, row, label, set_cmd, get_cmd)
            self._param_rows[get_cmd] = (ed, btn)
        self._fit_param_grid_input_column(gl1)
        blocks_h.addWidget(gb1, 1)

        gb2 = QGroupBox(t("cmd.group_homing"))
        gb2_layout = QVBoxLayout(gb2)
        gb2_layout.setContentsMargins(4, 4, 4, 4)
        gb2_layout.setSpacing(4)

        gl2 = QGridLayout()
        gl2.setHorizontalSpacing(4)
        gl2.setVerticalSpacing(4)
        gl2.setColumnMinimumWidth(0, _PARAM_LABEL_MIN_WIDTH)
        gl2.setColumnMinimumWidth(1, _PARAM_EDIT_LEFT_MARGIN + _PARAM_EDIT_WIDTH)
        for row, (label, set_cmd, get_cmd) in enumerate(_BLOCK2()):
            ed, btn = self._add_param_row_to_grid(gl2, row, label, set_cmd, get_cmd)
            self._param_rows[get_cmd] = (ed, btn)
        self._fit_param_grid_input_column(gl2)
        gb2_layout.addLayout(gl2)

        # (CAL Buttons entfernt – nicht mehr gewünscht)

        blocks_h.addWidget(gb2, 1)

        root.addLayout(blocks_h, 1)

        row_setrid = QHBoxLayout()
        row_setrid.setSpacing(8)
        lbl_new_id = QLabel(t("cmd.label_new_rotor_id") + ":")
        self.ed_set_rotor_id = QLineEdit()
        self.ed_set_rotor_id.setFixedWidth(_PARAM_EDIT_WIDTH)
        self.ed_set_rotor_id.setPlaceholderText("1…254")
        self.ed_set_rotor_id.setToolTip(format_tooltip(t("cmd.tooltip_setrotorid_new")))
        lbl_new_id.setToolTip(format_tooltip(t("cmd.tooltip_setrotorid_new")))
        self.btn_set_rotor_id = QPushButton(t("cmd.btn_set_rotor_id"))
        self.btn_set_rotor_id.setAutoDefault(False)
        self.btn_set_rotor_id.setDefault(False)
        self.btn_set_rotor_id.setToolTip(format_tooltip(t("cmd.tooltip_setrotorid_new")))
        self.btn_inclinometer_config = QPushButton(t("inc.btn_open"))
        self.btn_inclinometer_config.setAutoDefault(False)
        self.btn_inclinometer_config.setDefault(False)
        self.btn_inclinometer_config.setToolTip(format_tooltip(t("inc.tooltip_open")))
        self.btn_inclinometer_config.setVisible(False)
        self._inclinometer_win: Optional[QDialog] = None
        row_setrid.addWidget(lbl_new_id)
        row_setrid.addWidget(self.ed_set_rotor_id)
        row_setrid.addWidget(self.btn_set_rotor_id)
        row_setrid.addWidget(self.btn_inclinometer_config)
        row_setrid.addStretch(1)
        root.addLayout(row_setrid)

        self.btn_set_rotor_id.clicked.connect(self._on_set_rotor_id_broadcast_clicked)
        self.ed_set_rotor_id.returnPressed.connect(self._on_set_rotor_id_broadcast_clicked)
        self.btn_inclinometer_config.clicked.connect(self._on_inclinometer_config_clicked)

        ed_enc, _ = self._param_rows.get("GETENCTYPE", (None, None))
        if isinstance(ed_enc, QComboBox):
            ed_enc.currentIndexChanged.connect(self._update_inclinometer_btn)
        self._update_inclinometer_btn()

        self.btn_backup.clicked.connect(self._on_backup_clicked)
        self.btn_restore.clicked.connect(self._on_restore_clicked)

        self.lbl_hint = QLabel(t("cmd.hint_default"))
        self.lbl_hint.setStyleSheet("color: gray; font-style: italic;")
        root.addWidget(self.lbl_hint)

        self.sig_get_result.connect(self._apply_get_result)
        self.sig_send_result.connect(self._apply_send_result)
        self.sig_backup_step_done.connect(self._on_backup_step_done)
        self.sig_restore_step_done.connect(self._on_restore_step_done)
        self.sig_slave_id_renumbered.connect(self._commit_slave_id_renumber)

    def event(self, e: QEvent) -> bool:
        if e.type() == _GuiCallEvent._type() and isinstance(e, _GuiCallEvent):
            try:
                e.fn()
            except Exception:
                pass
            return True
        return super().event(e)

    def _invoke_on_gui(self, fn: Callable[[], None]) -> None:
        """Ruft fn im GUI-Thread aus (on_done von send_ui_command läuft im Reader-Thread)."""
        QCoreApplication.postEvent(self, _GuiCallEvent(fn))

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._backup_state is not None or self._restore_state is not None:
            event.ignore()
            return
        super().closeEvent(event)

    def reject(self) -> None:  # noqa: A003 — Qt API
        if self._backup_state is not None or self._restore_state is not None:
            return
        super().reject()

    def _xfer_in_progress(self) -> bool:
        return self._backup_state is not None or self._restore_state is not None

    def _open_xfer_progress(self, title: str, total: int, start_text: str) -> None:
        self._close_xfer_progress()
        dlg = _HwTransferProgressDialog(title, parent=self)
        dlg.cancelled.connect(self._on_xfer_cancel_requested)
        dlg.set_progress(0, max(1, int(total)), start_text)
        self._xfer_progress = dlg
        dlg.show()

    def _update_xfer_progress(self, current: int, total: int, text: str) -> None:
        dlg = self._xfer_progress
        if dlg is not None:
            try:
                dlg.set_progress(current, total, text)
            except RuntimeError:
                pass
        self.lbl_hint.setText(text)

    def _close_xfer_progress(self) -> None:
        dlg = self._xfer_progress
        self._xfer_progress = None
        if dlg is None:
            return
        try:
            dlg.finish_and_close()
        except RuntimeError:
            pass

    def _on_xfer_cancel_requested(self) -> None:
        if self._backup_state is not None:
            self._backup_state["cancelled"] = True
        if self._restore_state is not None:
            self._restore_state["cancelled"] = True
        self.lbl_hint.setText(t("cmd.hint_transfer_cancelling"))

    def _xfer_was_cancelled(self, state: Optional[dict]) -> bool:
        return bool(state and state.get("cancelled"))

    def _resolve_encoder_type_for_xfer(self) -> Optional[int]:
        """Encoder-Typ für Backup/Restore: Controller-Cache, sonst GETENCTYPE am AZ-Slave."""
        et = encoder_type_from_ctrl(self.ctrl)
        if et is not None:
            return et
        rb = self.cfg.get("rotor_bus") if isinstance(self.cfg.get("rotor_bus"), dict) else {}
        try:
            dst = int(rb.get("slave_az", 20))
        except Exception:
            dst = 20
        try:
            if not hasattr(self.ctrl, "sync_ui_command_response"):
                return None
            rp = self.ctrl.sync_ui_command_response(
                dst, "GETENCTYPE", "0", "ACK_GETENCTYPE"
            )
            if rp is None:
                return None
            return parse_encoder_type_value(rp)
        except Exception:
            return None

    @staticmethod
    def _format_xfer_failures(items: list) -> str:
        """Kompakte Liste fehlgeschlagener Schritte für Hinweis/MessageBox."""
        lines: list[str] = []
        for it in items or []:
            try:
                dst = int(it.get("dst", 0))
            except Exception:
                dst = 0
            cmd = str(it.get("cmd", "") or "").strip() or "?"
            err = str(it.get("err", "") or "").strip()
            if err:
                lines.append(f"• DST {dst}: {cmd} — {err}")
            else:
                lines.append(f"• DST {dst}: {cmd}")
        return "\n".join(lines)

    def _make_dst_combo(self) -> QComboBox:
        cb = QComboBox()
        for v in self._active_slave_ids():
            cb.addItem(f"ID {v}")
            cb.setItemData(cb.count() - 1, int(v), Qt.ItemDataRole.UserRole)
        if cb.count() == 0:
            cb.addItem("ID 0")
            cb.setItemData(0, 0, Qt.ItemDataRole.UserRole)
        return cb

    def _on_dst_changed(self) -> None:
        self._read_all_params()

    def _current_cmd(self) -> str:
        return str(self.cb_cmd.currentText() or "").strip().upper()

    def _current_params(self) -> str:
        return str(self.ed_params.text() or "").strip()

    def _get_query_cmd_for_selection(self, selected_cmd: str) -> str:
        cmd = str(selected_cmd or "").strip().upper()
        if not cmd:
            return ""
        if cmd.startswith("GET"):
            return cmd if cmd in self._all_spec_by_name else ""
        if not cmd.startswith("SET"):
            return ""
        candidate = f"GET{cmd[3:]}"
        if candidate in self._all_spec_by_name:
            return candidate
        mapped = _SET_TO_GET_SPECIAL_MAP.get(cmd)
        return mapped if mapped and mapped in self._all_spec_by_name else ""

    def _on_cmd_index_changed(self) -> None:
        if self._block_auto_send:
            return
        cmd_sel = self._current_cmd()
        spec = self._spec_by_name.get(str(cmd_sel or "").strip().upper())
        query_cmd = self._get_query_cmd_for_selection(cmd_sel)
        if query_cmd:
            self._auto_query_pending_cmd = query_cmd
            self._auto_query_timer.start(180)
        elif spec is not None and spec.params_literal is not None:
            self._block_auto_send = True
            try:
                self.ed_params.setText(str(spec.params_literal).strip())
            finally:
                self._block_auto_send = False
            self._update_frame()

    def _run_auto_query(self) -> None:
        cmd = str(self._auto_query_pending_cmd or "").strip().upper()
        if not cmd:
            return
        spec = self._all_spec_by_name.get(cmd)
        if spec is None:
            return
        if self._auto_query_inflight:
            self._auto_query_timer.start(120)
            return
        params_to_send = (
            str(spec.params_literal)
            if spec.kind == "none" and spec.params_literal is not None
            else "0"
        )
        dst = self._current_dst()
        self._block_auto_send = True
        try:
            self.ed_params.setText("…")
        finally:
            self._block_auto_send = False
        self._auto_query_inflight = True

        def done(tel, err):
            self._auto_query_inflight = False
            if err or tel is None:
                self.sig_get_result.emit(cmd, "", str(err or "keine Antwort"))
            else:
                self.sig_get_result.emit(cmd, str(tel.params).strip(), "")

        try:
            self.ctrl.send_ui_command(
                dst,
                cmd,
                params_to_send,
                expect_prefix=f"ACK_{cmd}",
                priority=0,
                on_done=done,
            )
        except Exception as e:
            self._auto_query_inflight = False
            self.lbl_hint.setText(f"{cmd}: Senden fehlgeschlagen ({e})")

    def _update_frame(self) -> None:
        cmd = self._current_cmd()
        params = self._current_params()
        dst = self._current_dst()
        src = self._master_id()
        spec = self._all_spec_by_name.get(cmd)
        if spec is not None:
            info = format_cmd_tooltip(spec)
            if cmd.startswith("GET") and params and params != "…":
                lit = (
                    str(spec.params_literal).strip()
                    if spec.kind == "none" and spec.params_literal is not None
                    else None
                )
                if lit is None or params != lit:
                    info = f"{info}\n{t('catalog.response')}: {params}"
            self.lbl_cmd_info.setText(info)
        else:
            self.lbl_cmd_info.setText("")
        try:
            self.cfg.setdefault("ui", {})["last_cmd"] = cmd
        except Exception:
            pass
        if cmd and not _CMD_RE.match(cmd):
            self.ed_frame.setText("CMD ungültig (nur A-Z/0-9/_)")
            return
        params_for_preview = params
        if (
            spec is not None
            and cmd.startswith("GET")
            and spec.kind == "none"
            and spec.params_literal is not None
        ):
            params_for_preview = str(spec.params_literal)
        try:
            self.ed_frame.setText(build(src, dst, cmd, params_for_preview))
        except Exception:
            self.ed_frame.setText("–")

    @Slot()
    def _send_current(self) -> None:
        dst = self._current_dst()
        cmd = self._current_cmd()
        params = self._current_params()
        if not cmd:
            QMessageBox.warning(self, "Befehl", "CMD ist leer.")
            return
        if not _CMD_RE.match(cmd):
            QMessageBox.warning(self, "Befehl", "CMD enthält ungültige Zeichen (nur A-Z/0-9/_).")
            return
        spec = self._all_spec_by_name.get(cmd)
        if spec is not None and spec.kind == "none" and spec.params_literal is not None:
            if cmd.startswith("GET") or self._get_query_cmd_for_selection(cmd) == "":
                params = str(spec.params_literal)
        if cmd == "SETID":
            self._id_change_combo_index = max(0, self.cb_dst.currentIndex())
            self._slave_renumber_old_snap = int(dst)
        if cmd in ("SETPOSDG", "SETPOSCC"):
            warn = self._warn_if_az_target_above_max(params)
            if warn:
                QMessageBox.warning(self, "Befehl", warn)
                return
        try:

            def done(tel, err):
                if err:
                    self.sig_send_result.emit(cmd, "", "", str(err))
                    return
                if tel is None:
                    # SETPOSCC: Fire-and-forget, kein ACK vom Rotor
                    self.sig_send_result.emit(cmd, "", "", "")
                    return
                self.sig_send_result.emit(
                    cmd,
                    str(getattr(tel, "cmd", "") or ""),
                    str(getattr(tel, "params", "") or ""),
                    "",
                )
                if cmd == "SETMAXDG" and hasattr(self.ctrl, "request_max_deg"):
                    try:
                        self.ctrl.request_max_deg()
                    except Exception:
                        pass
                if cmd == "SETARRTOL" and hasattr(self.ctrl, "request_arrtol"):
                    try:
                        dst_i = int(dst)
                        self.ctrl.request_arrtol(
                            az=(dst_i == int(getattr(self.ctrl, "slave_az", -1))),
                            el=(dst_i == int(getattr(self.ctrl, "slave_el", -1))),
                        )
                    except Exception:
                        pass
                if cmd == "SETID":
                    try:
                        nid = int(float(str(params).replace(",", ".")))
                    except (ValueError, TypeError):
                        nid = None
                    if nid is not None:
                        od = int(dst)
                        self.sig_slave_id_renumbered.emit(int(od), int(nid))

            self.ctrl.send_ui_command(
                dst,
                cmd,
                params,
                expect_prefix=f"ACK_{cmd}",
                priority=0,
                on_done=done,
            )
        except Exception as e:
            QMessageBox.warning(self, "Befehl", f"Senden fehlgeschlagen: {e}")

    def _build_timeout_s_tooltip(self, set_cmd: str, min_s: float, max_s: float) -> str:
        """Tooltip für Timeout-Eingabefelder (Eingabe Sekunden, Hardware ms)."""
        key_map = {
            "SETPOSTIMEOUT": "cmd.tooltip_setpostimeout_s",
            "SETHOMETIMEOUT": "cmd.tooltip_sethometimeout_s",
        }
        help_line = t(key_map.get(set_cmd, "cmd.tooltip_setpostimeout_s"))
        note_line = t("cmd.tooltip_timeout_s_note")
        range_line = f"{t('catalog.range')}: {int(min_s)} .. {int(max_s)} s"
        return "\n".join([set_cmd, help_line, note_line, range_line])

    def _build_current_ma_tooltip(self, set_cmd: str, min_ma: float, max_ma: float) -> str:
        """Tooltip für mA-Eingabefelder (SETIWARN / SETIMAX)."""
        key_map = {
            "SETIWARN": "cmd.tooltip_setiwarn_ma",
            "SETIMAX": "cmd.tooltip_setimax_ma",
        }
        help_line = t(key_map.get(set_cmd, "cmd.tooltip_setiwarn_ma"))
        note_line = t("cmd.tooltip_current_ma_note")
        range_line = f"{t('catalog.range')}: {int(min_ma)} .. {int(max_ma)} mA"
        return "\n".join([set_cmd, help_line, note_line, range_line])

    @staticmethod
    def _fit_param_grid_input_column(grid: QGridLayout) -> None:
        """Spalte 1 mindestens so breit wie das breiteste Eingabefeld/Combo."""
        widest = _PARAM_EDIT_WIDTH
        for r in range(grid.rowCount()):
            item = grid.itemAtPosition(r, 1)
            w = item.widget() if item is not None else None
            if w is None:
                continue
            widest = max(widest, int(w.sizeHint().width()), int(w.minimumWidth()))
            # Combos liegen in einem Wrap-Widget — innere Breite berücksichtigen
            for child in w.findChildren(QComboBox):
                widest = max(widest, int(child.width()), int(child.minimumWidth()))
            for child in w.findChildren(QCheckBox):
                widest = max(widest, int(child.width()), int(child.minimumWidth()))
        grid.setColumnMinimumWidth(1, _PARAM_EDIT_LEFT_MARGIN + widest)

    def _add_param_row_to_grid(
        self, grid: QGridLayout, row: int, label: str, set_cmd: str, get_cmd: str
    ):
        """Grid-Spalten: 0=Label (links), 1=Eingabe/Combo/Check, 2=Einheit, 3=Button."""
        param_spec = _PARAM_SPEC.get(set_cmd, (None, None, "", False, False))
        min_v, max_v, unit, is_current_mA, is_timeout_s = param_spec
        lab = QLabel(label + ":")
        lab.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        cmd_spec = self._all_spec_by_name.get(set_cmd) or self._all_spec_by_name.get(get_cmd)
        if is_current_mA and min_v is not None and max_v is not None:
            tooltip = self._build_current_ma_tooltip(set_cmd, min_v, max_v)
        elif is_timeout_s and min_v is not None and max_v is not None:
            tooltip = self._build_timeout_s_tooltip(set_cmd, min_v, max_v)
        else:
            tooltip = format_cmd_tooltip(cmd_spec) if cmd_spec is not None else ""
        if tooltip:
            lab.setToolTip(format_tooltip(tooltip))

        if set_cmd in _PARAM_COMBO_SET_CMDS:
            ed: QWidget = QComboBox()
            for val, key in _PARAM_COMBO_OPTIONS.get(set_cmd, ()):
                ed.addItem(t(key), int(val))
            # Breite am längsten Eintrag + Platz für Dropdown-Pfeil/Rahmen.
            fm = ed.fontMetrics()
            text_w = max(
                (fm.horizontalAdvance(ed.itemText(i)) for i in range(ed.count())),
                default=0,
            )
            combo_w = max(_PARAM_EDIT_WIDTH, int(text_w) + 36)
            ed.setFixedWidth(combo_w)
            unit_txt = ""
        elif set_cmd in _PARAM_CHECK_SET_CMDS:
            # SETENDINV: aus = aktiv LOW (Default), an = aktiv HIGH
            chk_key = (
                "cmd.chk_endinv_high" if set_cmd == "SETENDINV" else "cmd.chk_enabled"
            )
            ed = QCheckBox(t(chk_key))
            ed.setFixedWidth(
                max(_PARAM_COMBO_WIDTH, 110) if set_cmd == "SETENDINV" else _PARAM_COMBO_WIDTH
            )
            unit_txt = ""
        else:
            ed = QLineEdit()
            ed.setPlaceholderText("–")
            ed.setFixedWidth(_PARAM_EDIT_WIDTH)
            unit_txt = unit if unit else ""

        if tooltip:
            ed.setToolTip(format_tooltip(tooltip))
        ed_wrap = QWidget()
        ed_layout = QHBoxLayout(ed_wrap)
        ed_layout.setContentsMargins(_PARAM_EDIT_LEFT_MARGIN, 0, 0, 0)
        ed_layout.setSpacing(0)
        ed_layout.addWidget(ed)
        btn = QPushButton("Set")
        btn.setFixedWidth(_PARAM_BTN_WIDTH)
        btn.setAutoDefault(False)
        btn.setDefault(False)
        grid.addWidget(lab, row, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(ed_wrap, row, 1, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        unit_lbl = QLabel(unit_txt)
        unit_lbl.setFixedWidth(_PARAM_UNIT_WIDTH)
        unit_lbl.setStyleSheet("color: gray;")
        unit_lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(unit_lbl, row, 2, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(btn, row, 3, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        def _on_set():
            self._send_set(set_cmd, self._param_widget_raw(ed), ed)

        btn.clicked.connect(_on_set)
        if isinstance(ed, QLineEdit):
            ed.returnPressed.connect(_on_set)
        return ed, btn

    @staticmethod
    def _param_widget_raw(widget: QWidget) -> str:
        """Aktuellen Steuerwert als SET-Parameterstring lesen."""
        if isinstance(widget, QComboBox):
            data = widget.currentData()
            try:
                return str(int(data))
            except (TypeError, ValueError):
                return ""
        if isinstance(widget, QCheckBox):
            return "1" if widget.isChecked() else "0"
        if isinstance(widget, QLineEdit):
            return widget.text().strip()
        return ""

    @staticmethod
    def _param_widget_set_display(widget: QWidget, value: str) -> None:
        """GET-/Anzeige-Wert in das passende Steuerelement schreiben."""
        raw = str(value or "").strip()
        if isinstance(widget, QComboBox):
            try:
                v = int(float(raw.replace(",", ".")))
            except (TypeError, ValueError):
                return
            for i in range(widget.count()):
                try:
                    if int(widget.itemData(i)) == v:
                        widget.blockSignals(True)
                        widget.setCurrentIndex(i)
                        widget.blockSignals(False)
                        return
                except (TypeError, ValueError):
                    continue
            return
        if isinstance(widget, QCheckBox):
            on = False
            try:
                on = int(float(raw.replace(",", "."))) != 0
            except (TypeError, ValueError):
                on = raw.lower() in ("1", "true", "ein", "on", "yes")
            widget.blockSignals(True)
            widget.setChecked(bool(on))
            widget.blockSignals(False)
            return
        if isinstance(widget, QLineEdit):
            widget.setText(raw)
            widget.setPlaceholderText("")

    @staticmethod
    def _param_widget_mark_empty(widget: QWidget) -> None:
        """Nur LineEdit: leeren Placeholder setzen (Combo/Check bleiben unverändert)."""
        if isinstance(widget, QLineEdit) and str(widget.text() or "").strip() == "":
            widget.setPlaceholderText("–")

    def _current_dst(self) -> int:
        idx = self.cb_dst.currentIndex()
        if idx < 0:
            return 0
        role = Qt.ItemDataRole.UserRole
        v = self.cb_dst.itemData(idx, role)
        if v is None:
            v = self.cb_dst.itemData(idx)
        try:
            return int(v)
        except Exception:
            pass
        try:
            return int(v.value())
        except Exception:
            return 0

    @staticmethod
    def _int_rotor_bus_slave(raw) -> int | None:
        if raw is None:
            return None
        try:
            return int(float(str(raw).strip().replace(",", ".")))
        except Exception:
            return None

    def _rotor_bus_keys_with_slave_id(self, slave: int) -> set[str]:
        """Alle cfg-Keys (slave_az/slave_el) aktiver Achsen, deren Wert der Slave-ID entspricht."""
        rb = self.cfg.get("rotor_bus", {})
        try:
            sid = int(slave)
        except Exception:
            return set()
        keys: set[str] = set()
        for k, axis in (("slave_az", "az"), ("slave_el", "el")):
            if not self._axis_enabled(axis):
                continue
            v = self._int_rotor_bus_slave(rb.get(k))
            if v is not None and v == sid:
                keys.add(k)
        return keys

    def _active_slave_ids(self) -> list[int]:
        """Slave-IDs nur der in den Einstellungen aktivierten Achsen (AZ/EL)."""
        return list(self._cal_active_dsts())

    def _rotor_bus_keys_for_dst_combo_row(self, row: int) -> set[str]:
        """Welche cfg-Keys zur DST-Listenzeile `row` gehören (nur aktivierte Achsen)."""
        rb = self.cfg.get("rotor_bus", {})
        from collections import defaultdict

        id_to_keys: dict[int, set[str]] = defaultdict(set)
        ordered: list[int] = []
        for k, axis in (("slave_az", "az"), ("slave_el", "el")):
            if not self._axis_enabled(axis):
                continue
            v = self._int_rotor_bus_slave(rb.get(k))
            if v is None:
                continue
            id_to_keys[v].add(k)
            if v not in ordered:
                ordered.append(v)
        if not ordered:
            return {"slave_el"} if self._axis_enabled("el") and not self._axis_enabled("az") else {"slave_az"}
        r = max(0, min(int(row), len(ordered) - 1))
        vid = ordered[r]
        out = set(id_to_keys.get(vid, set()))
        if out:
            return out
        return {"slave_el"} if self._axis_enabled("el") and not self._axis_enabled("az") else {"slave_az"}

    def _master_id(self) -> int:
        try:
            return int(self.cfg.get("rotor_bus", {}).get("master_id", 0))
        except Exception:
            return 0

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._refresh_dst_dropdown()
        self._update_frame()
        # Nach Dropdown-Aufbau explizit Parameter der aktuell gewählten (aktiven) ID laden.
        QTimer.singleShot(0, self._read_all_params)
        try:
            qcmd = self._get_query_cmd_for_selection(self._current_cmd())
            if qcmd:
                self._auto_query_pending_cmd = qcmd
                self._auto_query_timer.start(350)
        except Exception:
            pass

    def _refresh_dst_dropdown(self) -> None:
        prev = self._current_dst() if self.cb_dst.count() > 0 else None
        self.cb_dst.blockSignals(True)
        self.cb_dst.clear()
        ids = self._active_slave_ids()
        if not ids:
            ids = [0]
        for v in ids:
            self.cb_dst.addItem(f"ID {v}")
            self.cb_dst.setItemData(self.cb_dst.count() - 1, int(v), Qt.ItemDataRole.UserRole)
        # Vorherige Auswahl behalten, falls noch in der Liste; sonst erste aktive ID.
        if prev is not None:
            for i in range(self.cb_dst.count()):
                try:
                    vd = self.cb_dst.itemData(i, Qt.ItemDataRole.UserRole)
                    if vd is None:
                        vd = self.cb_dst.itemData(i)
                    if int(vd) == int(prev):
                        self.cb_dst.setCurrentIndex(i)
                        break
                except Exception:
                    continue
            else:
                self.cb_dst.setCurrentIndex(0)
        else:
            self.cb_dst.setCurrentIndex(0)
        self.cb_dst.blockSignals(False)

    def _select_dst_data_id(self, slave_id: int) -> None:
        self.cb_dst.blockSignals(True)
        try:
            sid = int(slave_id)
            role = Qt.ItemDataRole.UserRole
            for i in range(self.cb_dst.count()):
                try:
                    vd = self.cb_dst.itemData(i, role)
                    if vd is None:
                        vd = self.cb_dst.itemData(i)
                    if int(vd) == sid:
                        self.cb_dst.setCurrentIndex(i)
                        break
                except Exception:
                    continue
        finally:
            self.cb_dst.blockSignals(False)

    def _persist_slave_id_to_cfg_and_controller(self, old_slave_id: int, new_slave_id: int) -> None:
        """cfg + Controller auf neue Slave-ID; ohne GET-Sturm (der kommt verzögert)."""
        rb = self.cfg.setdefault("rotor_bus", {})
        try:
            oid = int(old_slave_id)
            nid = int(new_slave_id)
        except Exception:
            return
        if nid < 1 or nid > 254:
            return
        snap = getattr(self, "_slave_renumber_old_snap", None)
        oid_eff = oid
        if snap is not None:
            try:
                oid_eff = int(snap)
            except Exception:
                pass
        self._slave_renumber_old_snap = None

        keys: set[str] = set()
        keys |= self._rotor_bus_keys_with_slave_id(oid_eff)
        keys |= self._rotor_bus_keys_with_slave_id(oid)
        if not keys:
            keys = self._rotor_bus_keys_for_dst_combo_row(
                int(getattr(self, "_id_change_combo_index", 0))
            )
        if not keys:
            keys = {"slave_az"}
        for k in keys:
            rb[k] = int(nid)
        try:
            mid = int(rb.get("master_id", 0))
        except Exception:
            mid = 0
        try:
            self.ctrl.update_ids(
                mid,
                int(rb.get("slave_az", 0)),
                int(rb.get("slave_el", 0)),
                bool(rb.get("enable_az", True)),
                bool(rb.get("enable_el", False)),
            )
        except Exception:
            pass
        try:
            self.save_cfg_cb(self.cfg)
        except Exception:
            pass
        self._refresh_dst_dropdown()
        self._select_dst_data_id(nid)
        self._update_frame()
        cb = self._after_slave_ids_changed_cb
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    def _commit_slave_id_renumber(self, old_slave_id: int, new_slave_id: int) -> None:
        """Nach SETID / SETROTORID: sofort speichern, nach 2 s alle Parameter per GET neu einlesen (Bus stabil)."""
        self._persist_slave_id_to_cfg_and_controller(old_slave_id, new_slave_id)
        QTimer.singleShot(2000, self._reread_all_params_if_visible)

    def _reread_all_params_if_visible(self) -> None:
        """Alle Parameter-Zeilen per GET neu laden (DST wie Combo)."""
        try:
            if self.isVisible():
                self._read_all_params()
        except Exception:
            pass

    @Slot()
    def _on_set_rotor_id_broadcast_clicked(self) -> None:
        if self._set_rotor_id_broadcast_inflight:
            return
        raw = str(self.ed_set_rotor_id.text() or "").strip()
        converted, err = self._validate_and_convert_param("SETID", raw)
        if err or not converted:
            QMessageBox.warning(
                self, t("cmd.btn_set_rotor_id"), err or t("cmd.msgbox_set_empty")
            )
            return
        try:
            new_id = int(float(str(converted).replace(",", ".")))
        except (ValueError, TypeError):
            QMessageBox.warning(self, t("cmd.btn_set_rotor_id"), t("cmd.msgbox_set_empty"))
            return

        mb = QMessageBox(self)
        mb.setIcon(QMessageBox.Icon.Warning)
        mb.setWindowTitle(t("cmd.msgbox_setrotorid_title"))
        mb.setText(t("cmd.msgbox_setrotorid_text"))
        mb.setStandardButtons(
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel
        )
        mb.setDefaultButton(QMessageBox.StandardButton.Cancel)
        ok_btn = mb.button(QMessageBox.StandardButton.Ok)
        cancel_btn = mb.button(QMessageBox.StandardButton.Cancel)
        if ok_btn is not None:
            ok_btn.setText(t("cmd.msgbox_setrotorid_ok"))
        if cancel_btn is not None:
            cancel_btn.setText(t("cmd.msgbox_setrotorid_cancel"))
        if mb.exec() != QMessageBox.StandardButton.Ok:
            return

        self._id_change_combo_index = max(0, self.cb_dst.currentIndex())
        old_dst = self._current_dst()
        try:
            self._slave_renumber_old_snap = int(old_dst)
        except Exception:
            self._slave_renumber_old_snap = None

        # Broadcast muss über die IP der gewählten Achse gehen (setup_axis_endpoints).
        axis = "az"
        keys = self._rotor_bus_keys_with_slave_id(int(old_dst)) if old_dst else set()
        if not keys:
            keys = self._rotor_bus_keys_for_dst_combo_row(self._id_change_combo_index)
        if "slave_el" in keys and "slave_az" not in keys:
            axis = "el"
        ok_link, link_detail = ensure_axis_tcp_link(
            self.ctrl,
            self.cfg,
            axis,
            save_cfg_cb=self.save_cfg_cb,
            timeout_s=5.0,
        )
        if not ok_link:
            QMessageBox.warning(
                self,
                t("cmd.btn_set_rotor_id"),
                t("cmd.msgbox_setrotorid_link_fail", detail=link_detail, axis=axis.upper()),
            )
            return

        self._set_rotor_id_broadcast_inflight = True
        self.btn_set_rotor_id.setEnabled(False)

        def done(tel, err, nid=new_id, o_dst=old_dst):
            self._set_rotor_id_broadcast_inflight = False
            self.btn_set_rotor_id.setEnabled(True)
            if err:
                self.sig_send_result.emit("SETROTORID", "", "", str(err))
                # Kein ACK (z. B. Timeout), Rotor kann trotzdem umgestellt sein → nach 2 s cfg/DST/GETs nachziehen
                if str(err) == "timeout":
                    self.sig_slave_id_renumbered.emit(int(o_dst), int(nid))
                return
            if tel is None:
                self.sig_send_result.emit("SETROTORID", "", "", "")
                self.sig_slave_id_renumbered.emit(int(o_dst), int(nid))
                return
            self.sig_send_result.emit(
                "SETROTORID",
                str(getattr(tel, "cmd", "") or ""),
                str(getattr(tel, "params", "") or ""),
                "",
            )
            self.sig_slave_id_renumbered.emit(int(o_dst), int(nid))

        try:
            self.ctrl.send_ui_command(
                int(BROADCAST_DST),
                "SETROTORID",
                str(new_id),
                expect_prefix="ACK_SETROTORID",
                timeout_s=3.0,
                priority=0,
                on_done=done,
                apply_local_state=False,
            )
        except Exception as e:
            self._set_rotor_id_broadcast_inflight = False
            self.btn_set_rotor_id.setEnabled(True)
            QMessageBox.warning(self, t("cmd.btn_set_rotor_id"), t("cmd.msgbox_send_failed", err=e))

    def _on_param_round1_item_done(
        self, bid: int, success: bool, dst: int, get_cmd: str, params: str
    ) -> None:
        """Läuft im GUI-Thread: zählt Runde 1 zu Ende, startet ggf. Nachrunden nur für Fehlversuche."""
        if bid != self._param_get_batch_id:
            return
        if not success:
            self._param_get_round1_failed.append((dst, get_cmd, params))
        self._param_get_round1_pending -= 1
        if self._param_get_round1_pending > 0:
            return
        failed = list(self._param_get_round1_failed)
        self._param_get_round1_failed.clear()
        self._run_param_get_retry_round(bid, 2, failed)

    def _run_param_get_retry_round(
        self, bid: int, round_no: int, failed_items: list[tuple[int, str, str]]
    ) -> None:
        """Nachrunde (2..N): nur fehlgeschlagene GETs erneut senden."""
        if bid != self._param_get_batch_id:
            return
        failed = list(failed_items or [])
        if not failed:
            return
        if round_no > int(self._PARAM_GET_MAX_ROUNDS):
            return
        block = _BLOCK1() + _BLOCK2()
        order = {gc: i for i, (_, _, gc) in enumerate(block)}
        failed.sort(key=lambda t: order.get(t[1], 999))
        pending = len(failed)
        next_failed: list[tuple[int, str, str]] = []

        def on_item_done(success: bool, dst: int, get_cmd: str, params: str) -> None:
            nonlocal pending
            if bid != self._param_get_batch_id:
                return
            if not success:
                next_failed.append((dst, get_cmd, params))
            pending -= 1
            if pending > 0:
                return
            if next_failed and (round_no + 1) <= int(self._PARAM_GET_MAX_ROUNDS):
                self._run_param_get_retry_round(bid, round_no + 1, next_failed)

        for dst, get_cmd, params in failed:
            if bid != self._param_get_batch_id:
                return

            def done(tel, err, gc=get_cmd, b=bid, di=int(dst), pr=str(params)):
                if b != self._param_get_batch_id:
                    return
                ok = not err and tel is not None
                if err or tel is None:
                    self.sig_get_result.emit(gc, "", str(err or "keine Antwort"))
                else:
                    val = str(getattr(tel, "params", "") or "").strip()
                    self.sig_get_result.emit(gc, val, "")
                self._invoke_on_gui(lambda: on_item_done(ok, di, gc, pr))

            try:
                self.ctrl.send_ui_command(
                    int(dst),
                    get_cmd,
                    str(params),
                    expect_prefix=f"ACK_{get_cmd}",
                    timeout_s=1.0,
                    priority=1,
                    on_done=done,
                )
            except Exception:
                ed, _ = self._param_rows.get(get_cmd, (None, None))
                if ed is not None:
                    self._param_widget_mark_empty(ed)
                    if isinstance(ed, QLineEdit):
                        ed.setPlaceholderText(t("cmd.err_placeholder"))
                self._invoke_on_gui(lambda di=int(dst), gc=get_cmd, pr=str(params): on_item_done(False, di, gc, pr))

    def _read_all_params(self) -> None:
        """GET-Befehle senden: zuerst alle, danach bis Runde 4 nur die ohne erfolgreiche Antwort."""
        dst = self._current_dst()
        self._param_get_batch_id += 1
        bid = self._param_get_batch_id
        items: list[tuple[str, QWidget, str]] = []
        for label, set_cmd, get_cmd in _BLOCK1() + _BLOCK2():
            ed, btn = self._param_rows.get(get_cmd, (None, None))
            if ed is None:
                continue
            spec = self._all_spec_by_name.get(get_cmd)
            params = get_params_for_get(spec) if spec else "0"
            items.append((get_cmd, ed, params))

        self._param_get_round1_failed.clear()
        self._param_get_round1_pending = len(items)
        if self._param_get_round1_pending == 0:
            return

        dst_i = int(dst)

        def make_done(get_cmd: str, params: str):
            def done(tel, err, gc=get_cmd, pr=params):
                if bid != self._param_get_batch_id:
                    return
                ok = not err and tel is not None
                if ok:
                    val = str(getattr(tel, "params", "") or "").strip()
                    self.sig_get_result.emit(gc, val, "")
                else:
                    self.sig_get_result.emit(gc, "", str(err or "keine Antwort"))
                self._invoke_on_gui(
                    lambda: self._on_param_round1_item_done(bid, ok, dst_i, gc, pr)
                )

            return done

        for get_cmd, ed, params in items:
            try:
                self.ctrl.send_ui_command(
                    dst,
                    get_cmd,
                    params,
                    expect_prefix=f"ACK_{get_cmd}",
                    timeout_s=0.8,
                    priority=0,
                    on_done=make_done(get_cmd, params),
                )
            except Exception:
                if isinstance(ed, QLineEdit):
                    ed.setPlaceholderText(t("cmd.err_placeholder"))
                self._invoke_on_gui(
                    lambda gc=get_cmd, pr=params: self._on_param_round1_item_done(
                        bid, False, dst_i, gc, pr
                    )
                )

    def _display_value_for_get(self, get_cmd: str, params: str) -> str:
        """Konvertiert Hardware-Werte für Anzeige (mV→mA bei Strom, ms→s bei Timeout)."""
        set_cmd = None
        for _, sc, gc in _BLOCK1() + _BLOCK2():
            if gc == get_cmd:
                set_cmd = sc
                break
        if set_cmd in ("SETIWARN", "SETIMAX"):
            try:
                mv = int(float(str(params).strip()))
                ma = round(mv * 10000.0 / 1300.0)
                return str(ma)
            except (ValueError, TypeError):
                pass
        if set_cmd in ("SETPOSTIMEOUT", "SETHOMETIMEOUT"):
            try:
                ms = int(float(str(params).strip()))
                return str(ms // 1000)
            except (ValueError, TypeError):
                pass
        # Prozent-PWM: nur ganze Zahlen anzeigen (Firmware kann z. B. "45,5" liefern)
        if set_cmd in _INTEGER_PERCENT_SET_CMDS:
            try:
                x = float(str(params).strip().replace(",", "."))
                return str(int(round(x)))
            except (ValueError, TypeError):
                pass
        if set_cmd in _FLOAT_01_SET_CMDS or set_cmd in _FLOAT_ANGLE_SET_CMDS:
            try:
                x = float(str(params).strip().replace(",", "."))
                if set_cmd in _FLOAT_ANGLE_SET_CMDS:
                    return f"{x:.1f}".rstrip("0").rstrip(".").replace(".", ",") or "0"
                s = f"{x:.6f}".rstrip("0").rstrip(".")
                return s if s else "0"
            except (ValueError, TypeError):
                pass
        return params.strip()

    def _cmd_matches_result(self, cmd: str) -> bool:
        """True wenn das aktuell gewählte Kommando zu diesem GET-Ergebnis gehört.

        Deckt beide Fälle ab:
        - GET direkt ausgewählt (cmd == current)
        - SET ausgewählt, dessen korrespondierendes GET cmd ist (auto-query)
        """
        current = self._current_cmd()
        if current == cmd:
            return True
        return self._get_query_cmd_for_selection(current) == cmd

    @Slot(str, str, str)
    def _apply_get_result(self, cmd: str, params: str, err: str) -> None:
        if err:
            if cmd in self._param_rows:
                ed, _ = self._param_rows[cmd]
                # Robust: alten Wert NICHT löschen, sonst "verschwindet" er bei Timing/Timeout.
                self._param_widget_mark_empty(ed)
            if self._cmd_matches_result(cmd):
                self._block_auto_send = True
                try:
                    self.ed_params.setText("—")
                finally:
                    self._block_auto_send = False
                self.lbl_hint.setText(t("cmd.hint_no_response", cmd=cmd, err=err))
            self._update_frame()
            return
        display_val = self._display_value_for_get(cmd, params)
        self._block_auto_send = True
        try:
            if cmd in self._param_rows:
                ed, _ = self._param_rows[cmd]
                self._param_widget_set_display(ed, display_val)
            if self._cmd_matches_result(cmd):
                self.ed_params.setText(display_val)
                self.lbl_hint.setText(t("cmd.hint_enter"))
        finally:
            self._block_auto_send = False
        if cmd == "GETARRTOL" and hasattr(self.ctrl, "remember_arrtol_deg"):
            try:
                v = float(str(params).strip().replace(",", ".").split(";")[0])
                dst = int(self._current_dst())
                ax = None
                if dst == int(getattr(self.ctrl, "slave_az", -1)):
                    ax = getattr(self.ctrl, "az", None)
                elif dst == int(getattr(self.ctrl, "slave_el", -1)):
                    ax = getattr(self.ctrl, "el", None)
                if ax is not None:
                    self.ctrl.remember_arrtol_deg(ax, v)
            except Exception:
                pass
        if cmd == "GETENCTYPE":
            self._update_inclinometer_btn()
        self._update_frame()

    def _rotor_angle_from_ui(self) -> float | None:
        """Aktueller Rotorwinkel (SETMAXDG/GETMAXDG) aus dem Parameterfeld, falls lesbar."""
        ed, _ = self._param_rows.get("GETMAXDG", (None, None))
        if ed is None:
            return None
        raw = self._param_widget_raw(ed)
        if not raw or raw in ("—", "–", "-"):
            return None
        try:
            return float(raw.replace(",", "."))
        except (ValueError, TypeError):
            return None

    def _warn_if_az_target_above_max(self, params: str) -> str | None:
        """Warnung wenn SETPOSDG/SETPOSCC über GETMAXDG bzw. Bridge-Cache liegt."""
        try:
            raw = str(params or "").strip().replace(" ", "").split(";")[0]
            tgt = float(raw.replace(",", "."))
        except (ValueError, TypeError):
            return None
        max_rotor = self._rotor_angle_from_ui()
        if max_rotor is None:
            try:
                from ..angle_utils import az_max_d10_from_axis

                max_rotor = float(az_max_d10_from_axis(getattr(self.ctrl, "az", None))) / 10.0
            except Exception:
                max_rotor = None
        if max_rotor is None:
            return None
        if tgt > float(max_rotor) + 1e-9:
            return (
                f"Ziel {tgt:g}° liegt über dem Max-Winkel ({max_rotor:g}°). "
                "Bitte SETMAXDG erhöhen oder kleineren Winkel wählen."
            )
        return None

    def _validate_and_convert_param(self, cmd: str, raw: str) -> tuple[str | None, str | None]:
        """Prüft den Wert; konvertiert mA→mV (Strom) bzw. s→ms (Timeout).
        Returns (params_to_send, error_msg); bei Ok ist error_msg None."""
        spec = _PARAM_SPEC.get(cmd)
        if not spec:
            return (raw, None)
        min_v, max_v, unit, is_current_mA, is_timeout_s = spec
        try:
            xf = float(str(raw).strip().replace(",", "."))
        except (ValueError, TypeError):
            return (None, f"Ungültige Zahl: {raw}")
        if (
            cmd in _FLOAT_01_SET_CMDS
            or cmd in _FLOAT_ANGLE_SET_CMDS
            or cmd in _FLOAT_PREC2_SET_CMDS
        ):
            lo = float(min_v) if min_v is not None else (-360.0 if cmd in _FLOAT_ANGLE_SET_CMDS else 0.0)
            hi = float(max_v) if max_v is not None else (360.0 if cmd in _FLOAT_ANGLE_SET_CMDS else 1.0)
            if xf < lo - 1e-9 or xf > hi + 1e-9:
                return (None, f"Wert außerhalb {lo}–{hi}")
            if cmd == "SETHOMEPOS":
                max_rotor = self._rotor_angle_from_ui()
                if max_rotor is not None and xf > max_rotor + 1e-9:
                    return (
                        None,
                        t(
                            "cmd.err_home_pos_gt_rotor",
                            home=f"{xf:g}".replace(".", ","),
                            rotor=f"{max_rotor:g}".replace(".", ","),
                        ),
                    )
            if cmd in _FLOAT_ANGLE_SET_CMDS:
                txt = f"{xf:.1f}".rstrip("0").rstrip(".")
                if not txt or txt == "-0":
                    txt = "0"
                return (txt.replace(".", ","), None)
            if cmd in _FLOAT_PREC2_SET_CMDS:
                txt = f"{xf:.2f}".rstrip("0").rstrip(".")
                if not txt or txt == "-0":
                    txt = "0"
                return (txt.replace(".", ","), None)
            txt = f"{xf:.6f}".rstrip("0").rstrip(".")
            if not txt or txt == "-0":
                txt = "0"
            return (txt, None)
        if cmd in _INTEGER_PERCENT_SET_CMDS:
            if abs(xf - round(xf)) > 1e-6:
                return (None, "Nur Ganzzahlen erlaubt (ohne Nachkommastellen).")
            val = int(round(xf))
        else:
            val = int(xf)
        if is_current_mA:
            if val < min_v or val > max_v:
                return (None, f"Strom {val} mA außerhalb {min_v}–{max_v} mA")
            mv = round(val * _MV_PER_A / 1000.0)
            return (str(mv), None)
        if is_timeout_s:
            if val < min_v or val > max_v:
                return (None, f"Timeout {val} s außerhalb {min_v}–{max_v} s")
            return (str(val * 1000), None)
        if min_v is not None and val < min_v:
            return (None, f"Wert {val} unter Minimum {min_v}")
        if max_v is not None and val > max_v:
            return (None, f"Wert {val} über Maximum {max_v}")
        return (str(val), None)

    def _axis_enabled(self, axis: str) -> bool:
        """AZ/EL aktiv? Controller-Flag hat Vorrang vor cfg."""
        rb = self.cfg.get("rotor_bus", {}) if isinstance(self.cfg.get("rotor_bus"), dict) else {}
        if axis == "az":
            cfg_default = True
            attr = "enable_az"
        else:
            cfg_default = False
            attr = "enable_el"
        cfg_val = bool(rb.get(attr, cfg_default))
        ctrl = getattr(self, "ctrl", None)
        if ctrl is not None and hasattr(ctrl, attr):
            return bool(getattr(ctrl, attr))
        return cfg_val

    def _cal_active_dsts(self) -> list[int]:
        """Slave-IDs nur der aktivierten Achsen (AZ/EL)."""
        rb = self.cfg.get("rotor_bus", {})
        dsts: list[int] = []
        if self._axis_enabled("az"):
            try:
                v = int(rb.get("slave_az", 0))
                if v not in dsts:
                    dsts.append(v)
            except Exception:
                pass
        if self._axis_enabled("el"):
            try:
                v = int(rb.get("slave_el", 0))
                if v not in dsts:
                    dsts.append(v)
            except Exception:
                pass
        return dsts or [0]

    def _send_set(self, cmd: str, params: str, ed: QLineEdit) -> None:
        if not params:
            QMessageBox.warning(self, t("cmd.btn_send"), t("cmd.msgbox_set_empty"))
            return
        converted, err = self._validate_and_convert_param(cmd, params)
        if err or converted is None:
            QMessageBox.warning(self, t("cmd.btn_send"), err or t("cmd.msgbox_set_empty"))
            return
        params = converted
        dst = self._current_dst()
        key = (dst, cmd)
        if key in self._send_set_inflight:
            return
        self._send_set_inflight.add(key)

        if cmd == "SETID":
            self._id_change_combo_index = max(0, self.cb_dst.currentIndex())
            self._slave_renumber_old_snap = int(dst)

        def done(tel, err):
            self._send_set_inflight.discard(key)
            if err:
                self.sig_send_result.emit(cmd, "", "", str(err))
                return
            if tel is None:
                self.sig_send_result.emit(cmd, "", "", "")
                return
            if cmd == "SETWINDENABLE" and hasattr(self.ctrl, "set_wind_enabled_from_value"):
                val = getattr(tel, "params", "") or params
                self.ctrl.set_wind_enabled_from_value(val)
            if cmd == "SETROTORTYPE" and hasattr(self.ctrl, "apply_el_rotor_type_from_value"):
                # ACK_SETROTORTYPE geht bei pending nur an on_done — EL-GUI hier aktualisieren
                val = getattr(tel, "params", "") or params
                try:
                    self.ctrl.apply_el_rotor_type_from_value(val, dst=int(dst), reread=True)
                except Exception:
                    pass
            if cmd == "SETMAXDG" and hasattr(self.ctrl, "request_max_deg"):
                # Nach Set: Bridge-Cache + Overlap-UI (Kürzerer Weg) aktualisieren
                try:
                    self.ctrl.request_max_deg()
                except Exception:
                    pass
            self.sig_send_result.emit(
                cmd,
                str(getattr(tel, "cmd", "") or ""),
                str(getattr(tel, "params", "") or ""),
                "",
            )
            if cmd == "SETID":
                try:
                    nid = int(float(str(params).replace(",", ".")))
                except (ValueError, TypeError):
                    nid = None
                if nid is not None:
                    od = int(dst)
                    self.sig_slave_id_renumbered.emit(int(od), int(nid))
            if cmd == "SETRAMP":
                cal_key = (dst, "SETCALIGNDG")
                if cal_key in self._send_set_inflight:
                    return
                self._send_set_inflight.add(cal_key)

                def done_cal(tel2, err2):
                    self._send_set_inflight.discard(cal_key)
                    if err2 or tel2 is None:
                        self.sig_send_result.emit(
                            "SETCALIGNDG",
                            "",
                            "",
                            str(err2 or "keine Antwort"),
                        )
                    else:
                        self.sig_send_result.emit(
                            "SETCALIGNDG",
                            str(getattr(tel2, "cmd", "") or ""),
                            str(getattr(tel2, "params", "") or ""),
                            "",
                        )

                try:
                    self.ctrl.send_ui_command(
                        dst,
                        "SETCALIGNDG",
                        params,
                        expect_prefix="ACK_SETCALIGNDG",
                        timeout_s=1.0,
                        priority=0,
                        on_done=done_cal,
                        apply_local_state=False,
                    )
                except Exception as e:
                    self._send_set_inflight.discard(cal_key)
                    self.sig_send_result.emit("SETCALIGNDG", "", "", str(e))

        try:
            self.ctrl.send_ui_command(
                dst,
                cmd,
                params,
                expect_prefix=f"ACK_{cmd}",
                timeout_s=1.0,
                priority=0,
                on_done=done,
            )
        except Exception as e:
            self._send_set_inflight.discard(key)
            QMessageBox.warning(self, t("cmd.btn_send"), t("cmd.msgbox_send_failed", err=e))

    @Slot(str, str, str, str)
    def _apply_send_result(self, cmd: str, _ack_cmd: str, params: str, err: str) -> None:
        if err:
            self.lbl_hint.setText(t("cmd.hint_no_response", cmd=cmd, err=err))
        else:
            if params:
                self.lbl_hint.setText(t("cmd.hint_sent_params", cmd=cmd, params=params))
            else:
                self.lbl_hint.setText(t("cmd.hint_sent", cmd=cmd))
            if cmd == "SETENCTYPE":
                self._update_inclinometer_btn()

    def _encoder_type_from_ui(self) -> Optional[int]:
        """Aktuell angezeigter Encoder-Typ aus dem Combo (1…5), sonst None."""
        ed, _ = self._param_rows.get("GETENCTYPE", (None, None))
        if not isinstance(ed, QComboBox):
            return None
        try:
            v = int(ed.currentData())
        except (TypeError, ValueError):
            return None
        return v if v in (1, 2, 3, 4, 5) else None

    def _update_inclinometer_btn(self) -> None:
        """Button „Inclinometer Config“ bei Encoder-Typ 4/5 anzeigen."""
        from ..rotor_setup_steps import is_inclinometer_type

        btn = getattr(self, "btn_inclinometer_config", None)
        if btn is None:
            return
        btn.setVisible(is_inclinometer_type(self._encoder_type_from_ui()))

    def _on_inclinometer_config_clicked(self) -> None:
        from .inclinometer_config_window import InclinometerConfigWindow

        et = self._encoder_type_from_ui() or 4
        win = getattr(self, "_inclinometer_win", None)
        if win is None or int(getattr(win, "encoder_type", 0) or 0) != int(et):
            win = InclinometerConfigWindow(
                self,
                ctrl=self.ctrl,
                get_dst=self._current_dst,
                encoder_type=int(et),
            )
            self._inclinometer_win = win
        else:
            try:
                win.ctrl = self.ctrl
            except Exception:
                pass
        win.show()
        win.raise_()
        win.activateWindow()

    def _on_backup_clicked(self) -> None:
        if self._xfer_in_progress():
            QMessageBox.information(self, t("cmd.btn_backup"), t("cmd.msgbox_backup_running"))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, t("cmd.backup_save_title"), str(backups_dir()), t("cmd.file_filter_xml")
        )
        if not path:
            return
        path = Path(path)
        if path.suffix.lower() != ".xml":
            path = path.with_suffix(".xml")
        enc_type = self._resolve_encoder_type_for_xfer()
        work = build_backup_work(self.cfg, encoder_type=enc_type)
        self._backup_state = {
            "work": work,
            "index": 0,
            "data": [],
            "path": path,
            "retries": 0,
            "failed": 0,
            "failed_items": [],
            "cancelled": False,
        }
        self.btn_backup.setEnabled(False)
        self.btn_restore.setEnabled(False)
        start_txt = t("cmd.hint_backup_start")
        self._open_xfer_progress(t("cmd.btn_backup"), len(work), start_txt)
        self.lbl_hint.setText(start_txt)
        QTimer.singleShot(100, self._run_backup_step)

    def _run_backup_step(self) -> None:
        if not self._backup_state:
            return
        s = self._backup_state
        if self._xfer_was_cancelled(s):
            self._abort_backup()
            return
        work, idx = s["work"], s["index"]
        if idx >= len(work):
            self._finish_backup()
            return
        dst, set_cmd, get_cmd = work[idx]
        total = len(work)
        status = t(
            "cmd.hint_backup_progress",
            idx=idx + 1,
            total=total,
            cmd=get_cmd,
            dst=dst,
        )
        self._update_xfer_progress(idx, total, status)
        spec = self._all_spec_by_name.get(get_cmd)
        params_to_send = get_params_for_get(spec) if spec else "0"

        def done(tel, err):
            ok, params_val, err_s = False, "", ""
            if err or tel is None:
                err_s = str(err or "keine Antwort")
            else:
                cmd_str = str(getattr(tel, "cmd", "") or "")
                if cmd_str.upper().startswith("ACK_"):
                    ok = True
                    params_val = str(getattr(tel, "params", "") or "").strip()
            try:
                self.sig_backup_step_done.emit(ok, params_val, err_s, dst, set_cmd, get_cmd)
            except RuntimeError:
                pass

        try:
            self.ctrl.send_ui_command(
                dst,
                get_cmd,
                params_to_send,
                expect_prefix=f"ACK_{get_cmd}",
                timeout_s=1.2,
                priority=0,
                on_done=done,
            )
        except Exception as e:
            self.sig_backup_step_done.emit(False, "", str(e), dst, set_cmd, get_cmd)

    @Slot(bool, str, str, int, str, str)
    def _on_backup_step_done(
        self, ok: bool, params_val: str, err: str, dst: int, set_cmd: str, get_cmd: str
    ) -> None:
        if not self._backup_state:
            return
        s = self._backup_state
        if self._xfer_was_cancelled(s):
            self._abort_backup()
            return
        total = len(s["work"])
        idx = int(s["index"])
        if ok and params_val is not None:
            s["data"].append({"dst": dst, "cmd": set_cmd, "params": params_val})
            s["retries"] = 0
            idx += 1
        else:
            retries = int(s.get("retries", 0)) + 1
            if retries < int(self._BACKUP_MAX_RETRIES):
                s["retries"] = retries
            else:
                s["retries"] = 0
                s["failed"] = int(s.get("failed", 0)) + 1
                fails = s.setdefault("failed_items", [])
                fails.append(
                    {
                        "dst": int(dst),
                        "cmd": str(get_cmd),
                        "err": str(err or "keine Antwort").strip(),
                    }
                )
                idx += 1
        s["index"] = idx
        status = t(
            "cmd.hint_backup_progress",
            idx=min(idx, total),
            total=total,
            cmd=get_cmd,
            dst=dst,
        )
        self._update_xfer_progress(idx, total, status)
        if idx >= total:
            QTimer.singleShot(self._BACKUP_DELAY_MS, self._finish_backup)
        else:
            QTimer.singleShot(self._BACKUP_DELAY_MS, self._run_backup_step)

    def _abort_backup(self) -> None:
        if not self._backup_state:
            return
        self._backup_state = None
        self._close_xfer_progress()
        self.btn_backup.setEnabled(True)
        self.btn_restore.setEnabled(True)
        self.lbl_hint.setText(t("cmd.hint_transfer_cancelled"))

    def _finish_backup(self) -> None:
        if not self._backup_state:
            return
        if self._xfer_was_cancelled(self._backup_state):
            self._abort_backup()
            return
        s = self._backup_state
        path, data = s["path"], s["data"]
        failed = int(s.get("failed", 0))
        failed_items = list(s.get("failed_items") or [])
        self._backup_state = None
        self._close_xfer_progress()
        self.btn_backup.setEnabled(True)
        self.btn_restore.setEnabled(True)
        fail_detail = self._format_xfer_failures(failed_items)
        try:
            gui_cfg = extract_gui_config_for_backup(self.cfg)
            save_rotor_config_xml(path, data, gui_config=gui_cfg)
            self.lbl_hint.setText(
                t(
                    "cmd.hint_backup_done",
                    count=len(data),
                    name=path.name,
                    failed=failed,
                )
            )
            if failed > 0:
                QMessageBox.warning(
                    self,
                    t("cmd.btn_backup"),
                    t(
                        "cmd.msgbox_backup_done_with_failures",
                        count=len(data),
                        name=path.name,
                        failed=failed,
                        detail=fail_detail,
                    ),
                )
        except Exception as e:
            QMessageBox.warning(self, t("cmd.btn_backup"), t("cmd.msgbox_backup_save_error", err=e))

    def _on_restore_clicked(self) -> None:
        if self._xfer_in_progress():
            QMessageBox.information(self, t("cmd.btn_restore"), t("cmd.msgbox_restore_running"))
            return
        path, _ = QFileDialog.getOpenFileName(
            self, t("cmd.backup_load_title"), str(backups_dir()), t("cmd.file_filter_xml")
        )
        if not path:
            return
        try:
            entries, gui_config = load_rotor_config_xml(Path(path))
        except Exception as e:
            QMessageBox.warning(
                self, t("cmd.btn_restore"), t("cmd.msgbox_restore_read_error", err=e)
            )
            return
        if not entries and not gui_config:
            QMessageBox.information(self, t("cmd.btn_restore"), t("cmd.msgbox_restore_empty"))
            return
        live_et = self._resolve_encoder_type_for_xfer()
        bak_et = encoder_type_from_backup_entries(entries or [])
        # Typ 3/4/5 live oder im Backup → Wind-/Anemo-SETs nicht wiederherstellen
        enc_type = (
            3
            if (live_et in (3, 4, 5) or bak_et in (3, 4, 5))
            else (live_et if live_et is not None else bak_et)
        )
        filtered = filter_restore_entries_for_encoder(
            entries or [],
            encoder_type=enc_type,
            include_controller=controller_hw_enabled(self.cfg),
        )
        self._restore_state = {
            "entries": filtered,
            "gui_config": gui_config,
            "index": 0,
            "retries": 0,
            "failed": 0,
            "failed_items": [],
            "cancelled": False,
        }
        self.btn_backup.setEnabled(False)
        self.btn_restore.setEnabled(False)
        start_txt = t("cmd.hint_restore_start")
        self._open_xfer_progress(
            t("cmd.btn_restore"), len(filtered), start_txt
        )
        self.lbl_hint.setText(start_txt)
        QTimer.singleShot(100, self._run_restore_step)

    def _run_restore_step(self) -> None:
        if not self._restore_state:
            return
        s = self._restore_state
        if self._xfer_was_cancelled(s):
            self._abort_restore()
            return
        entries, idx = s["entries"], s["index"]
        if idx >= len(entries):
            self._finish_restore()
            return
        e = entries[idx]
        dst = int(e["dst"])
        cmd = str(e["cmd"])
        params = str(e.get("params", "")).strip()
        total = len(entries)
        status = t(
            "cmd.hint_restore_progress",
            idx=idx + 1,
            total=total,
            cmd=cmd,
            dst=dst,
        )
        self._update_xfer_progress(idx, total, status)

        cmd_u = str(cmd).strip().upper()

        def done(tel, err):
            if cmd_u == "SETPOSCC":
                ok = err is None
            else:
                ok = (
                    err is None
                    and tel is not None
                    and str(getattr(tel, "cmd", "") or "").startswith("ACK_")
                )
            err_s = "" if ok else (str(err or "keine Antwort") if err else "NAK")
            self.sig_restore_step_done.emit(ok, err_s, dst, cmd, params)

        try:
            self.ctrl.send_ui_command(
                dst,
                cmd,
                params,
                expect_prefix=f"ACK_{cmd}",
                timeout_s=1.0,
                priority=0,
                on_done=done,
            )
        except Exception as ex:
            self.sig_restore_step_done.emit(False, str(ex), dst, cmd, params)

    @Slot(bool, str, int, str, str)
    def _on_restore_step_done(self, ok: bool, err: str, dst: int, cmd: str, params: str) -> None:
        if not self._restore_state:
            return
        s = self._restore_state
        if self._xfer_was_cancelled(s):
            self._abort_restore()
            return
        total = len(s["entries"])
        idx = int(s["index"])
        if ok:
            s["retries"] = 0
            idx += 1
        else:
            retries = int(s.get("retries", 0)) + 1
            if retries < int(self._RESTORE_MAX_RETRIES):
                s["retries"] = retries
            else:
                s["retries"] = 0
                s["failed"] = int(s.get("failed", 0)) + 1
                fails = s.setdefault("failed_items", [])
                fails.append(
                    {
                        "dst": int(dst),
                        "cmd": str(cmd),
                        "err": str(err or "keine Antwort").strip(),
                    }
                )
                idx += 1
        s["index"] = idx
        status = t(
            "cmd.hint_restore_progress",
            idx=min(idx, total),
            total=total,
            cmd=cmd,
            dst=dst,
        )
        self._update_xfer_progress(idx, total, status)
        if idx >= total:
            QTimer.singleShot(self._RESTORE_DELAY_MS, self._finish_restore)
        else:
            QTimer.singleShot(self._RESTORE_DELAY_MS, self._run_restore_step)

    def _abort_restore(self) -> None:
        if not self._restore_state:
            return
        self._restore_state = None
        self._close_xfer_progress()
        self.btn_backup.setEnabled(True)
        self.btn_restore.setEnabled(True)
        self.lbl_hint.setText(t("cmd.hint_transfer_cancelled"))

    def _finish_restore(self) -> None:
        if not self._restore_state:
            return
        if self._xfer_was_cancelled(self._restore_state):
            self._abort_restore()
            return
        s = self._restore_state
        total = len(s["entries"])
        failed = int(s.get("failed", 0))
        failed_items = list(s.get("failed_items") or [])
        gui_config = s.get("gui_config")
        self._restore_state = None
        self._close_xfer_progress()
        self.btn_backup.setEnabled(True)
        self.btn_restore.setEnabled(True)
        if gui_config:
            try:
                apply_gui_config_from_backup(self.cfg, gui_config)
                self.save_cfg_cb(self.cfg)
                apply_live_ids_from_cfg(self.ctrl, self.cfg)
                cb = self._after_slave_ids_changed_cb
                if callable(cb):
                    try:
                        cb()
                    except Exception:
                        pass
            except Exception as e:
                QMessageBox.warning(
                    self, t("cmd.btn_restore"), t("cmd.msgbox_restore_gui_error", err=e)
                )
        try:
            self._refresh_dst_dropdown()
            self._read_all_params()
            if hasattr(self.ctrl, "request_antenna_offsets"):
                self.ctrl.request_antenna_offsets()
        except Exception:
            pass
        fail_detail = self._format_xfer_failures(failed_items)
        done_txt = t("cmd.hint_restore_done", total=total, failed=failed)
        if fail_detail:
            done_txt = f"{done_txt}\n{fail_detail}"
        self.lbl_hint.setText(done_txt)
        if failed > 0:
            QMessageBox.warning(
                self,
                t("cmd.btn_restore"),
                t(
                    "cmd.msgbox_restore_done_with_failures",
                    total=total,
                    failed=failed,
                    detail=fail_detail,
                ),
            )
        else:
            QMessageBox.information(
                self,
                t("cmd.btn_restore"),
                t("cmd.msgbox_restore_done", total=total, failed=failed),
            )
