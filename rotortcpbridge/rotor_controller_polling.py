"""Polling, Telemetrie/Wind und Bins-Fetch für RotorController."""

from __future__ import annotations

import time
from typing import Any, Callable, Optional

from .angle_utils import shortest_delta_deg
from .rs485_protocol import build, Telegram
from .hardware_client import HardwareClient, HwRequest
from .rotor_model import AxisState
from .rotor_parse_utils import parse_int

# GETPOSDG während Fahrt: Roundtrip oft ~200 ms — nächste Abfrage erst nach ACK + Puffer.
_POS_POLL_MOTION_MIN_CYCLE_S = 0.25
_POS_POLL_DEFAULT_RTT_S = 0.20
_POS_POLL_POST_ACK_GAP_S = 0.05
# Nach Ankunft: noch einmal GETPOSDG, wenn der Rotor wirklich steht.
_POS_SETTLE_POLL_DELAY_S = 0.20


def bins_block_looks_complete(vals: list[int]) -> bool:
    """12 Strom-Werte je Block: bei Buslast liefert die Firmware oft Null-Padding (siehe Log).

    Ohne diese Prüfung landen Nullen in der Heatmap und die Auto-Farbskala wird unbrauchbar.
    """
    if len(vals) != 12:
        return False
    hi = max(vals)
    if hi == 0:
        return True
    leading = 0
    for v in vals:
        if v == 0:
            leading += 1
        else:
            break
    if leading >= 6 and hi > 50:
        return False
    trailing = 0
    for v in reversed(vals):
        if v == 0:
            trailing += 1
        else:
            break
    if trailing >= 3 and hi > 50:
        return False
    for i in range(1, 11):
        if vals[i] == 0 and vals[i - 1] > 50 and vals[i + 1] > 50:
            return False
    if sum(1 for v in vals if v == 0) >= 6 and hi > 50:
        return False
    return True


def merge_strom_bin_block(
    bins: list[int],
    parts: list[str],
    start_val: int,
    count_val: int,
    *,
    values_off: int = 3,
) -> tuple[bool, bool]:
    """Schreibt Rohwerte in ``bins`` [0..71].

    ``values_off``: Index des ersten Bin-Werts in ``parts``
    (LIVE/ACC: 3 = DIR;START;COUNT;…, CAL neu: 4 = STAGE;DIR;START;COUNT;…).

    Rückgabe ``(success, plausible)``: success=False nur bei Parse-Fehler.
    plausible=False = Null-Padding/Lücken (trotzdem geschrieben, UI soll Daten sehen).
    """
    off = max(0, int(values_off))
    if count_val < 1 or count_val > 12 or len(parts) < off + count_val:
        return False, False
    vals: list[int] = []
    for i in range(count_val):
        v = parse_int(parts[off + i])
        if v is None:
            return False, False
        vals.append(int(v))
    plausible = bins_block_looks_complete(vals)
    for i, v in enumerate(vals):
        j = start_val + i
        if 0 <= j < 72:
            bins[j] = v
    return True, plausible


_CAL_BIN_STARTS = (0, 12, 24, 36, 48, 60)
# DIR/START-Raster für CAL/LIVE/ACC (12 Blöcke à 12 Werte)
_CAL_LIVE_BLOCKS_MOD = [
    (1, 0),
    (1, 12),
    (1, 24),
    (1, 36),
    (1, 48),
    (1, 60),
    (2, 0),
    (2, 12),
    (2, 24),
    (2, 36),
    (2, 48),
    (2, 60),
]
# GETCALBINS: STAGE 1–3 × DIR/START (36 Requests)
_CAL_STAGE_BLOCKS_MOD = [
    (stage, d, s) for stage in (1, 2, 3) for (d, s) in _CAL_LIVE_BLOCKS_MOD
]


def parse_cal_bins_ack(
    parts: list[str],
) -> tuple[int, int, int, int, int] | None:
    """GETCALBINS-ACK: ``(stage, dir, start, count, values_off)``.

    Neu: ``STAGE;DIR;START;COUNT;…`` (stage 1–3, values_off=4).
    Alt: ``DIR;START;COUNT;…`` → stage=1, values_off=3 (Fallback).
    """
    if len(parts) < 4:
        return None
    a0 = parse_int(parts[0])
    a1 = parse_int(parts[1])
    a2 = parse_int(parts[2])
    if a0 is None or a1 is None or a2 is None:
        return None
    # Neu: STAGE;DIR;START;COUNT
    if a0 in (1, 2, 3) and a1 in (1, 2) and a2 in _CAL_BIN_STARTS:
        a3 = parse_int(parts[3])
        if a3 is not None and 1 <= int(a3) <= 12:
            return int(a0), int(a1), int(a2), int(a3), 4
    # Legacy: DIR;START;COUNT
    if a0 in (1, 2) and a1 in _CAL_BIN_STARTS and 1 <= int(a2) <= 12:
        return 1, int(a0), int(a1), int(a2), 3
    return None


def clear_cal_bins(axis_state: AxisState) -> None:
    """Alle drei CAL-Stufen und Alias-Listen verwerfen."""
    axis_state.cal_bins_stage_cw = [None, None, None]
    axis_state.cal_bins_stage_ccw = [None, None, None]
    axis_state.cal_bins_cw = None
    axis_state.cal_bins_ccw = None


def cal_bins_all_stages_present(axis_state: AxisState) -> bool:
    cw = getattr(axis_state, "cal_bins_stage_cw", None) or []
    ccw = getattr(axis_state, "cal_bins_stage_ccw", None) or []
    if len(cw) < 3 or len(ccw) < 3:
        return False
    return all(cw[i] is not None and ccw[i] is not None for i in range(3))


def publish_cal_bins_stages(
    axis_state: AxisState,
    stages_cw: list[list[int]],
    stages_ccw: list[list[int]],
) -> None:
    """Temp-Stufen (3×72) in AxisState übernehmen; Alias = STAGE 3."""
    out_cw: list = [None, None, None]
    out_ccw: list = [None, None, None]
    for i in range(3):
        if i < len(stages_cw) and stages_cw[i] is not None:
            out_cw[i] = list(stages_cw[i])
        if i < len(stages_ccw) and stages_ccw[i] is not None:
            out_ccw[i] = list(stages_ccw[i])
    axis_state.cal_bins_stage_cw = out_cw
    axis_state.cal_bins_stage_ccw = out_ccw
    axis_state.cal_bins_cw = list(out_cw[2]) if out_cw[2] is not None else None
    axis_state.cal_bins_ccw = list(out_ccw[2]) if out_ccw[2] is not None else None


# Mindestabstand zwischen GETACCBINS-Rundenstarts (s), solange noch „komplett werden“ nötig ist.
_ACC_BINS_REFETCH_GAP_S = 0.12


class _RotorPollingHost:
    """Nur Typannotationen: Instanzattribute setzt ``RotorController.__init__`` (Mixin-Kombination)."""

    hw: HardwareClient
    az: AxisState
    el: AxisState
    master_id: int
    slave_az: int
    slave_el: int
    enable_az: bool
    enable_el: bool
    log: Any
    wind_enabled: bool
    wind_enabled_known: bool
    _cfg_poll: dict[str, int]
    _statistics_window_open: bool
    _settings_window_open: bool
    _settings_strom_tab_open: bool
    _inclinometer_window_open: bool
    _compass_window_open: bool
    _compass_strom_heatmap_az: bool
    _compass_strom_heatmap_el: bool
    _stats_cooldown_until: float
    _acc_bins_compass_initial_az: bool
    _acc_bins_compass_initial_el: bool
    _acc_bins_compass_arm_after_move_az: bool
    _acc_bins_compass_arm_after_move_el: bool
    _acc_bins_stats_initial_az: bool
    _acc_bins_stats_initial_el: bool
    _acc_bins_stats_arm_after_setpos_az: bool
    _acc_bins_stats_arm_after_setpos_el: bool
    _hw_prev_connected: bool
    _startup_burst_until: float
    _startup_secondary_due_ts: float
    _last_poll: float
    _last_warn: float
    _last_tel: float
    _last_wind: float
    _last_wind_dir: float
    _last_wind_beaufort: float
    _wind_dir_due_ts: float
    _wind_beaufort_due_ts: float
    _wind_speed_inflight: bool
    _wind_speed_sent_ts: float
    _wind_dir_inflight: bool
    _wind_dir_sent_ts: float
    _wind_beaufort_inflight: bool
    _wind_beaufort_sent_ts: float
    _last_pwm: float
    _last_minpwm: float
    _last_ref_idle: float
    _last_ref_active_az: float
    _last_ref_active_el: float
    _last_cal_state_az: float
    _last_cal_state_el: float
    _cal_bins_inflight_az: bool
    _cal_bins_fetched_az: bool
    _cal_bins_received_az: int
    _last_live_bins_az: float
    _live_bins_inflight_az: bool
    _live_bins_received_az: int
    _cal_bins_temp_cw: list[Any] | None
    _cal_bins_temp_ccw: list[Any] | None
    _live_bins_temp_cw: list[Any] | None
    _live_bins_temp_ccw: list[Any] | None
    _last_acc_bins_az: float
    _acc_bins_inflight_az: bool
    _acc_bins_temp_cw: list[Any] | None
    _acc_bins_temp_ccw: list[Any] | None
    _cal_bins_inflight_el: bool
    _cal_bins_fetched_el: bool
    _cal_bins_temp_cw_el: list[Any] | None
    _cal_bins_temp_ccw_el: list[Any] | None
    _last_live_bins_el: float
    _live_bins_inflight_el: bool
    _live_bins_temp_cw_el: list[Any] | None
    _live_bins_temp_ccw_el: list[Any] | None
    _last_acc_bins_el: float
    _acc_bins_inflight_el: bool
    _acc_bins_temp_cw_el: list[Any] | None
    _acc_bins_temp_ccw_el: list[Any] | None
    _last_wind_enable_poll: float
    _wind_enable_inflight: bool
    _wind_enable_sent_ts: float
    _cal_bins_priority_az: int
    _cal_bins_priority_el: int
    _live_bins_priority_az: int
    _live_bins_priority_el: int
    _acc_bins_priority_az: int
    _acc_bins_priority_el: int
    _acc_bins_block_mask_az: list[bool] | None
    _acc_bins_block_mask_el: list[bool] | None
    _acc_bins_last_tx_ts_az: float
    _acc_bins_last_tx_ts_el: float
    _acc_bins_finalize_pending_az: bool
    _acc_bins_finalize_pending_el: bool
    _acc_bins_finalize_until_az: float
    _acc_bins_finalize_until_el: float
    _antenna_bootstrap_requested: bool
    _antenna_selection_bootstrap_requested: bool
    request_antenna_offsets: Callable[[], None]
    request_antenna_angles: Callable[[], None]
    request_antenna_ranges: Callable[[], None]
    request_antenna_names: Callable[[], None]
    request_antenna_dipoles: Callable[[], None]
    request_antenna_selection: Callable[[], None]
    # Von ``RotorController`` / Polling-Mixin; für ``RotorControllerAsyncMixin`` (gleicher Host-Stub)
    _apply_local_state_for_ui_command: Callable[..., None]
    set_az_from_spid: Callable[[int], None]
    set_el_from_spid: Callable[[int], None]
    note_setposcc_bus_activity: Callable[[], None]
    note_setposdg_poll_restrict: Callable[[], None]
    note_foreign_master_activity: Callable[..., None]
    clear_foreign_master_follow: Callable[..., None]
    foreign_master_yield_active: Callable[..., bool]
    _tick_foreign_follow_clear: Callable[[float], None]
    cc_poll_hold_active: Callable[[float], bool]
    _setposdg_poll_grace_until_ts: float
    _setposcc_poll_hold: bool
    _setposcc_hold_until: float
    _foreign_poll_seen_until: float
    _acc_bins_chain_in_progress: Callable[[], bool]
    _fetch_cal_bins: Callable[..., None]
    _fetch_live_bins: Callable[..., None]
    _fetch_cal_bins_el: Callable[..., None]
    _fetch_live_bins_el: Callable[..., None]
    _async_reconcile_cal_bins_ack_az: Callable[..., None]
    _async_reconcile_cal_bins_ack_el: Callable[..., None]
    _async_reconcile_live_bins_ack_az: Callable[..., None]
    _async_reconcile_live_bins_ack_el: Callable[..., None]
    _async_merge_acc_bins_ack_az: Callable[..., None]
    _async_merge_acc_bins_ack_el: Callable[..., None]


class RotorControllerPollingMixin(_RotorPollingHost):
    """Polling-Logik: ``tick_polling``, ``_poll_*``, sequentielle Bins-Abfragen."""

    def _acc_bins_chain_in_progress(self) -> bool:
        """True, solange eine GETACCBINS-Kette (12 Blöcke) für AZ und/oder EL läuft.

        Keine weiteren Polls einreihen: Die TX-Queue würde sonst voll, und z. B. GETREF
        (prio 2) kann vor dem nächsten ACC-Block (prio 6) senden — verspätete ACC-ACKs
        wirken wie Timeouts.

        Nur laufende Blöcke (inflight), nicht die kurze Abschluss-Wartezeit: sonst fehlen
        Wind-Telegramme zu lange und der Kompass blendet den Windpfeil aus.
        """
        try:
            return bool(
                getattr(self, "_acc_bins_inflight_az", False)
                or getattr(self, "_acc_bins_inflight_el", False)
            )
        except Exception:
            return False

    def _acc_bins_poll_enabled(self) -> bool:
        """True, wenn GETACCBINS grundsätzlich erlaubt ist (UI-Kontext).

        Der eigentliche Abrufrhythmus steuert ``tick_polling`` (einmal komplett, dann nur nach SETPOSDG).
        Einstellungen allein lösen kein ACC-Polling aus (Deadman bei Fahrt).
        """
        if bool(getattr(self, "_statistics_window_open", False)):
            return True
        if bool(getattr(self, "_compass_window_open", False)) and (
            bool(getattr(self, "_compass_strom_heatmap_az", False))
            or bool(getattr(self, "_compass_strom_heatmap_el", False))
        ):
            return True
        return False

    def _acc_bins_strom_live(self) -> bool:
        """Kompass offen und Strom-Heatmap aktiv (Haken). Hinweis: GETACCBINS-Takt steuert ``tick_polling``."""
        return bool(getattr(self, "_compass_window_open", False)) and (
            bool(getattr(self, "_compass_strom_heatmap_az", False))
            or bool(getattr(self, "_compass_strom_heatmap_el", False))
        )

    def _axis_motion_by_target_gap(self, axis_state: AxisState, now: float) -> bool:
        """Zusätzliche Bewegungserkennung über Soll-Ist-Abstand.

        Solange ein Motorziel gesetzt ist und Soll≠Ist: nur GETPOSDG (alle Encoder,
        auch lange Schleichfahrten). Ohne ``last_set_sent_target_d10`` kein Dauer-Fast-Poll
        nach Reconnect mit altem Zielversatz.
        """
        _ = now
        try:
            if getattr(axis_state, "last_set_sent_target_d10", None) is None:
                return False
            return bool(self._axis_target_pending(axis_state))
        except Exception:
            return False

    def _motion_poll_restrict_active(self, now: float, pos_fast_s: float) -> bool:
        """True, solange nur GETPOSDG(+GETMOVE) erlaubt sein soll (Fahrt/Homing/SETPOSDG-Grace)."""
        if self.cc_poll_hold_active(now):
            return True
        try:
            grace_u = float(getattr(self, "_setposdg_poll_grace_until_ts", 0.0) or 0.0)
        except Exception:
            grace_u = 0.0
        try:
            motion_recent_s = max(float(pos_fast_s) * 5.0, 1.5)
            az_motion_recent = (now - float(getattr(self.az, "last_motion_ts", 0.0) or 0.0)) < motion_recent_s
            el_motion_recent = (now - float(getattr(self.el, "last_motion_ts", 0.0) or 0.0)) < motion_recent_s
        except Exception:
            az_motion_recent = False
            el_motion_recent = False
        moving_flags = bool(
            getattr(self.az, "moving", False)
            or getattr(self.el, "moving", False)
            or getattr(self.az, "ref_poll_active", False)
            or getattr(self.el, "ref_poll_active", False)
        )
        target_gap_motion = bool(
            self._axis_motion_by_target_gap(self.az, now)
            or self._axis_motion_by_target_gap(self.el, now)
        )
        return bool(moving_flags or az_motion_recent or el_motion_recent or target_gap_motion or (now < grace_u))

    # -------------------- Polling --------------------
    def tick_polling(self: RotorControllerPollingMixin) -> None:
        now = time.time()
        pos_fast_s = self._cfg_poll["pos_fast"] / 1000.0
        hw_on = False
        try:
            hw_on = bool(self.hw.is_connected())
        except Exception:
            hw_on = False
        el_on = hw_on
        el_hw = getattr(self, "el_hw", None)
        if el_hw is not None:
            try:
                el_on = bool(el_hw.is_connected())
            except Exception:
                el_on = False
        # Dual-IP: Polling laufen lassen, solange mindestens ein Achsen-Link steht
        link_on = bool(hw_on or (self.enable_el and el_on))

        if link_on:
            try:
                self._tick_jog_hold(now)  # type: ignore[attr-defined]
            except Exception:
                pass

        # Wenn die Hardware-Verbindung gerade (wieder) da ist: Timer zurücksetzen,
        # damit beim ersten Mal alle Werte sofort abgefragt werden (Startup/Recover).
        if link_on and (not self._hw_prev_connected):
            try:
                self._discard_stale_drive_on_reconnect()
            except Exception:
                pass
            self._startup_burst_until = float(now) + 4.0
            # Antennen/Config erst nach Main-GUI-Erstabfrage (AZ→EL)
            self._startup_secondary_due_ts = float(now) + 1.6
            self._last_poll = 0.0
            self._last_warn = 0.0
            self._last_tel = 0.0
            self._last_wind = 0.0
            self._last_wind_dir = 0.0
            self._last_wind_beaufort = 0.0
            self._wind_dir_due_ts = 0.0
            self._wind_beaufort_due_ts = 0.0
            self._wind_speed_inflight = False
            self._wind_speed_sent_ts = 0.0
            self._wind_dir_inflight = False
            self._wind_dir_sent_ts = 0.0
            self._wind_beaufort_inflight = False
            self._wind_beaufort_sent_ts = 0.0
            self._last_pwm = 0.0
            self._last_minpwm = 0.0
            self._last_ref_idle = 0.0
            self._last_cal_state_az = 0.0
            self._last_live_bins_az = 0.0
            self._cal_bins_inflight_az = False
            self._live_bins_inflight_az = False
            self._last_wind_enable_poll = 0.0
            self.wind_enabled_known = False
            self._wind_enable_inflight = False
            self._wind_enable_sent_ts = 0.0
            try:
                self._queue_startup_main_gui(
                    now, pos_fast_s, hw_on=hw_on, el_on=el_on
                )
            except Exception:
                pass
        if (not link_on) and self._hw_prev_connected:
            self.encoder_type = None
            self.encoder_type_known = False
            self._encoder_type_requested = False
            self.encoder_type_el = None
            self.encoder_type_el_known = False
            self._inclinometer_present = False
            self._inc_shker_absent_el = False
            self._inc_shker_absent_az = False
            self._last_inc_shker = 0.0
            self._endstc_requested = False
            self._max_deg_requested = False
            self._arrtol_requested = False
            self._home_pos_requested = False
            self._park_pending_az = False
            self._park_pending_el = False
            self.el_rotor_type = None
            self.el_rotor_type_known = False
            self._el_rotor_type_requested = False
            try:
                self.az.pos_max_d10 = 3600
                self.az.position_wrap_360 = True
                self.az.arrtol_deg = None
                self.el.arrtol_deg = None
                self.az.home_pos_d10 = None
                self.az.endstc = None
                self.az.endstc_known = False
                self.az.inc_shock = False
                from .rotor_model import WARN_ID_INC_SHOCK as _WID_INC

                self.az.warnings.discard(int(_WID_INC))
                self.el.endstc = None
                self.el.endstc_known = False
                self.el.inc_shock = False
                self.el.warnings.discard(int(_WID_INC))
            except Exception:
                pass
            try:
                self.el.pos_max_d10 = 3600
                self.el.home_pos_d10 = None
            except Exception:
                pass
            self._antenna_selection_bootstrap_requested = False
            self._startup_secondary_due_ts = 0.0
            self._setposcc_poll_hold = False
            self._setposcc_hold_until = 0.0
            cb = getattr(self, "on_encoder_type_changed", None)
            if callable(cb):
                try:
                    cb()
                except Exception:
                    pass
            cb_es = getattr(self, "on_endstc_changed", None)
            if callable(cb_es):
                try:
                    cb_es()
                except Exception:
                    pass
            cb_rt = getattr(self, "on_rotor_type_changed", None)
            if callable(cb_rt):
                try:
                    cb_rt()
                except Exception:
                    pass
        self._hw_prev_connected = link_on

        # Sekundär-Bootstrap (Antennen/Config): erst nach Main-GUI-Erstabfrage.
        try:
            self._tick_startup_secondary_bootstrap(now, hw_on=hw_on, el_on=el_on)
        except Exception:
            pass

        pos_slow_s = self._cfg_poll["pos_slow"] / 1000.0
        warn_s = self._cfg_poll["warn"] / 1000.0
        pwm_s = self._cfg_poll["pwm"] / 1000.0
        minpwm_s = self._cfg_poll["minpwm"] / 1000.0
        tel_s = self._cfg_poll["telemetry"] / 1000.0
        ref_s = self._cfg_poll["ref"] / 1000.0
        ref_idle_s = self._cfg_poll["ref_idle"] / 1000.0
        windenable_s = self._cfg_poll["windenable"] / 1000.0
        offline_timeout_s = self._cfg_poll["offline_timeout"] / 1000.0

        # Dynamisches Polling:
        # - Fahrt  : nur GETPOSDG (pos_fast, Standard 5 Hz) → Bus frei für Position
        # - Idle   : GETPOSDG (10 s) + WARN/PWM/TEMP/MINPWM (10 s)
        #            + GETREF/GETWINDENABLE (5–10 s, GETREF aus bei Encoder-Typ 3) + Wind (2 s)
        moving = bool(
            self.az.moving or self.el.moving or self.az.ref_poll_active or self.el.ref_poll_active
        )
        # Wie „Fahrt“: nur GETPOSDG, solange Achse fährt/referenziert/nahe SET-Ziel in Bewegung
        # oder kurz nach SETPOSDG-Mitschnitt.
        try:
            self.drive_ready()
        except Exception:
            pass
        poll_restrict = self._motion_poll_restrict_active(now, pos_fast_s)
        inc_live = bool(getattr(self, "_inclinometer_window_open", False))
        cc_hold = self.cc_poll_hold_active(now)
        try:
            foreign_yield = bool(self.foreign_master_yield_active(now))
        except Exception:
            foreign_yield = False
        try:
            self._tick_foreign_follow_clear(now)
        except Exception:
            pass

        # GETACCBINS: Abschlussprüfung auch ohne hw_on (sonst hängt Inflight bei Disconnect).
        self._tick_acc_bins_finalize_rounds(now)
        if (poll_restrict or foreign_yield or inc_live) and not cc_hold:
            # Harte Vorgabe: während Fahrt / Mitlauf / Inklinometer-Live nur Positions-/Fehlerpfad;
            # Strom-/Statistikketten sofort stoppen.
            self._abort_acc_bins_fetch_only()

        if link_on and (not cc_hold) and (not foreign_yield):
            # Inflight-Sperren nach Request-Timeout freigeben (verhindert dauerhaftes Blockieren).
            if self._wind_enable_inflight and (
                (now - self._wind_enable_sent_ts) > 1.5
            ):  # now = time.time()
                self._wind_enable_inflight = False
            if self._wind_speed_inflight and ((now - float(self._wind_speed_sent_ts or 0.0)) > 0.9):
                self._wind_speed_inflight = False
            if self._wind_dir_inflight and ((now - float(self._wind_dir_sent_ts or 0.0)) > 0.9):
                self._wind_dir_inflight = False
            if self._wind_beaufort_inflight and (
                (now - float(self._wind_beaufort_sent_ts or 0.0)) > 0.9
            ):
                self._wind_beaufort_inflight = False

            pos_period = pos_fast_s if poll_restrict else pos_slow_s
            if poll_restrict:
                pos_period = max(float(pos_period), _POS_POLL_MOTION_MIN_CYCLE_S)
                # JOG: Position deutlich schneller abfragen, sonst bleibt die Anzeige bei
                # kurzen Klicks stehen, obwohl der Rotor sich bewegt.
                try:
                    if self._jog_fast_poll_any(now):
                        pos_period = float(self._JOG_FAST_POLL_S)
                except Exception:
                    pass
            # In den ersten Sekunden nach Connect einmal schneller pollen, damit Werte "schnappen"
            if (not poll_restrict) and now < float(self._startup_burst_until or 0.0):
                pos_period = min(pos_period, pos_fast_s)
            # Während aktivem Homing (GETREF-Polling) keine GETPOSDG-Flut:
            # nur Referenzstatus pollen; Positionsabfrage erst nach Homing-Ende einmalig.
            homing_active = bool(self.az.ref_poll_active or self.el.ref_poll_active)
            # Während SETPOSCC-Strom (Encoder-Drehen, Stillstand) kein GETPOSDG — Bus frei bis SETPOSDG.
            # ABER: sobald gefahren wird (poll_restrict: SETPOSDG-Grace / moving), muss GETPOSDG
            # schnell laufen. Das Idle-Defer-Fenster darf die Positionsabfrage dann NICHT bremsen.
            _defer_u = float(getattr(self, "_idle_poll_defer_until", 0.0) or 0.0)
            skip_pos_for_cc = (not poll_restrict) and (now < _defer_u)
            # Inklinometer-Config: Bus für GETINCDG freimachen (wie Idle-Extras bei Fahrt),
            # echte Bewegung behält schnelles GETPOSDG.
            skip_pos_for_inc = bool(inc_live) and (not poll_restrict)
            acc_chain = self._acc_bins_chain_in_progress()
            # Während Fahrt: GETACCBINS darf GETPOSDG nie verdrängen (Zeiger-Ruckeln).
            block_pos_for_acc = bool(acc_chain) and (not poll_restrict)
            # Nach Ankunft: Settle-GETPOSDG (~200 ms), auch wenn Idle-Intervall noch lange wäre.
            if (
                (not homing_active)
                and (not skip_pos_for_cc)
                and (not skip_pos_for_inc)
                and (not block_pos_for_acc)
            ):
                self._tick_pos_settle_polls(now)
            if (
                (not homing_active)
                and (not skip_pos_for_cc)
                and (not skip_pos_for_inc)
                and (now - self._last_poll >= pos_period)
                and (not block_pos_for_acc)
            ):
                sent_any = False
                if self.enable_az:
                    sent_any = (
                        self._poll_pos(
                            self.slave_az,
                            self.az,
                            "AZ",
                            now,
                            expected_period_s=pos_period,
                            high_priority=poll_restrict,
                        )
                        or sent_any
                    )
                if self.enable_el:
                    sent_any = (
                        self._poll_pos(
                            self.slave_el,
                            self.el,
                            "EL",
                            now,
                            expected_period_s=pos_period,
                            high_priority=poll_restrict,
                        )
                        or sent_any
                    )
                # Nur wenn wirklich gesendet wurde, Zeitstempel fortschreiben.
                if sent_any:
                    self._last_poll = now

            # Während Bewegung: NUR Position (schnell). Kein WARN, keine Telemetrie, kein Wind, kein PWM.
            # Idle-Zusatzabfragen bei SETPOSCC-Strom kurz aussetzen (Bus frei für Encoder/GETPOSDG).
            # Während GETACCBINS-Kette ebenfalls aussetzen (sonst stauen andere Telegramme und
            # überholen per Priorität den nächsten ACC-Block → falsche Timeouts).
            # `_ui_cmd_idle_defer_until`: sync_ui (Versionscheck) — GETPOSDG läuft weiter.
            _idle_extra_ok = now >= max(
                float(getattr(self, "_idle_poll_defer_until", 0.0) or 0.0),
                float(getattr(self, "_ui_cmd_idle_defer_until", 0.0) or 0.0),
            )
            if (
                not poll_restrict
                and (not inc_live)
                and _idle_extra_ok
                and (not acc_chain)
            ):
                # Idle: alle Zusatzabfragen – während Fahrt / Inklinometer-Live / SETPOSDG-Grace nur Position bzw. GETINCDG.

                # GETPWM: 2 s
                if now - self._last_pwm >= pwm_s:
                    self._last_pwm = now
                    if self.enable_az:
                        self._poll_pwm(self.slave_az, self.az, "AZ")
                    if self.enable_el:
                        self._poll_pwm(self.slave_el, self.el, "EL")

                # GETMINPWM: 10 s (ändert sich kaum)
                if now - self._last_minpwm >= minpwm_s:
                    self._last_minpwm = now
                    if self.enable_az:
                        self._poll_minpwm(self.slave_az, self.az, "AZ")
                    if self.enable_el:
                        self._poll_minpwm(self.slave_el, self.el, "EL")

                # GETWINDENABLE: Startphase alle 3 s, danach alle 10 s (Sensor an/ab)
                # Absolut-Encoder (Typ 3): kein Wind — Sensor nicht vorhanden.
                if self.enable_az and (not self.abs_encoder_no_homing()):
                    wind_unknown_retry = not self.wind_enabled_known and (
                        now - self._last_wind_enable_poll >= 3.0
                    )
                    wind_known_repoll = self.wind_enabled_known and (
                        now - self._last_wind_enable_poll >= windenable_s
                    )
                    if wind_unknown_retry or wind_known_repoll:
                        self._poll_wind_enable(self.slave_az, self.az, "AZ")

                # GETCALSTATE wenn Statistik oder Einstellungen-Stromwerte-Tab
                if self._cal_data_ui_active():
                    if self.enable_az and (now - self._last_cal_state_az >= 10.0):
                        self._last_cal_state_az = now
                        self._poll_cal_state(self.slave_az, self.az)
                    if self.enable_el and (now - self._last_cal_state_el >= 10.0):
                        self._last_cal_state_el = now
                        self._poll_cal_state(self.slave_el, self.el)

                # GETLIVEBINS nur Statistik-Fenster (Heatmap-Anzeige), nicht Einstellungen
                if self._statistics_window_open:
                    live_interval = 2.0 if (self.az.live_bins_cw is None) else 30.0
                    if self.enable_az and (now - self._last_live_bins_az >= live_interval):
                        self._last_live_bins_az = now
                        self._fetch_live_bins(self.slave_az, self.az, "AZ")
                    live_interval_el = 2.0 if (self.el.live_bins_cw is None) else 30.0
                    if self.enable_el and (now - self._last_live_bins_el >= live_interval_el):
                        self._last_live_bins_el = now
                        self._fetch_live_bins_el(self.slave_el, self.el, "EL")

                # GETACCBINS: einmal vollständig bei Statistik/Kompass-Strom, danach nur nach SETPOSDG.
                if now >= self._stats_cooldown_until:
                    gap = float(_ACC_BINS_REFETCH_GAP_S)
                    stats_ui = bool(self._statistics_window_open)
                    comp_az = bool(self._compass_window_open and self._compass_strom_heatmap_az)
                    comp_el = bool(self._compass_window_open and self._compass_strom_heatmap_el)
                    if self.enable_az and (not self._acc_bins_inflight_az):
                        want_az = False
                        if stats_ui and (
                            (not self._acc_bins_stats_initial_az)
                            or self._acc_bins_stats_arm_after_setpos_az
                        ):
                            want_az = True
                        if comp_az and (
                            (not self._acc_bins_compass_initial_az)
                            or self._acc_bins_compass_arm_after_move_az
                        ):
                            want_az = True
                        if want_az and (now - self._last_acc_bins_az >= gap):
                            self._last_acc_bins_az = now
                            self._fetch_acc_bins(self.slave_az, self.az, "AZ")
                    if self.enable_el and (not self._acc_bins_inflight_el):
                        want_el = False
                        if stats_ui and (
                            (not self._acc_bins_stats_initial_el)
                            or self._acc_bins_stats_arm_after_setpos_el
                        ):
                            want_el = True
                        if comp_el and (
                            (not self._acc_bins_compass_initial_el)
                            or self._acc_bins_compass_arm_after_move_el
                        ):
                            want_el = True
                        if want_el and (now - self._last_acc_bins_el >= gap):
                            self._last_acc_bins_el = now
                            self._fetch_acc_bins_el(self.slave_el, self.el, "EL")

                # GETWARN: 2 s
                if now - self._last_warn >= warn_s:
                    self._last_warn = now
                    if self.enable_az:
                        self._poll_warn(self.slave_az, self.az, "AZ")
                    if self.enable_el:
                        self._poll_warn(self.slave_el, self.el, "EL")

                # GETTEMPA/GETTEMPM: 10 s
                if now - self._last_tel >= tel_s:
                    self._last_tel = now
                    if self.enable_az:
                        self._poll_idle_telemetry(self.slave_az, self.az, "AZ")
                    if self.enable_el:
                        self._poll_idle_telemetry(self.slave_el, self.el, "EL")

                # GETREF: 5 s (Rotor könnte zwischendurch neu gestartet worden sein)
                if now - self._last_ref_idle >= ref_idle_s:
                    self._last_ref_idle = now
                    if self.enable_az:
                        self._poll_ref(self.slave_az, self.az, "AZ")
                    if self.enable_el:
                        self._poll_ref(self.slave_el, self.el, "EL")

            # Inklinometer-Ruckfehler (GETINCSHKER): auch bei offenem Config-Fenster.
            # Dual-IP: EL immer proben (AZ kann Typ≠4 sein und trotzdem Wind haben).
            if (
                (not poll_restrict)
                and (not cc_hold)
                and now
                >= max(
                    float(getattr(self, "_idle_poll_defer_until", 0.0) or 0.0),
                    float(getattr(self, "_ui_cmd_idle_defer_until", 0.0) or 0.0),
                )
            ):
                try:
                    last_shker = float(getattr(self, "_last_inc_shker", 0.0) or 0.0)
                    if (now - last_shker) >= float(warn_s):
                        targets = self._inc_shker_poll_targets()
                        if targets:
                            self._last_inc_shker = now
                            for dst, axis_st, axis_nm in targets:
                                self._poll_inc_shker(int(dst), axis_st, str(axis_nm))
                except Exception:
                    pass

            # Wind auch während GETACCBINS: GETANEMO/GETWINDDIR/GETBEAUFORT haben prio 2, kein Pending —
            # blockiert ACC nicht, hält aber Telemetrie für den Kompass (Windpfeil) aktuell.
            if (
                (not poll_restrict)
                and (not inc_live)
                and (not cc_hold)
                and (not self.abs_encoder_no_homing())
                and now
                >= max(
                    float(getattr(self, "_idle_poll_defer_until", 0.0) or 0.0),
                    float(getattr(self, "_ui_cmd_idle_defer_until", 0.0) or 0.0),
                )
            ):
                if self.wind_enabled and (now - self._last_wind >= 2.0):
                    if self.enable_az and (not self._wind_speed_inflight):
                        self._last_wind = now
                        self._poll_idle_wind(self.slave_az, self.az, "AZ")
                        self._wind_dir_due_ts = float(now) + 0.25
                        self._wind_beaufort_due_ts = float(now) + 0.5
                if (
                    self.wind_enabled
                    and self.enable_az
                    and (not self._wind_dir_inflight)
                    and (now >= float(self._wind_dir_due_ts or 0.0))
                    and (now - self._last_wind_dir >= 2.0)
                ):
                    self._last_wind_dir = now
                    self._wind_dir_due_ts = 0.0
                    self._poll_idle_wind_dir(self.slave_az, self.az, "AZ")
                if (
                    self.wind_enabled
                    and self.enable_az
                    and (not self._wind_beaufort_inflight)
                    and (now >= float(self._wind_beaufort_due_ts or 0.0))
                    and (now - self._last_wind_beaufort >= 2.0)
                ):
                    self._last_wind_beaufort = now
                    self._wind_beaufort_due_ts = 0.0
                    self._poll_idle_wind_beaufort(self.slave_az, self.az, "AZ")

            # Referenzfahrt: GETREF unabhängig von Positions-ACKs pollen
            if (
                self.enable_az
                and self.az.ref_poll_active
                and (now - self._last_ref_active_az) >= ref_s
            ):
                self._last_ref_active_az = now
                self._poll_ref(self.slave_az, self.az, "AZ")
            if (
                self.enable_el
                and self.el.ref_poll_active
                and (now - self._last_ref_active_el) >= ref_s
            ):
                self._last_ref_active_el = now
                self._poll_ref(self.slave_el, self.el, "EL")

        # Online/Offline Bewertung: wenn länger als 2s kein ACK/NAK reinkommt -> offline
        def _update_online(axis_state):
            try:
                prev_online = bool(getattr(axis_state, "online", False))
            except Exception:
                prev_online = False
            try:
                last = float(getattr(axis_state, "last_rx_ts", 0.0) or 0.0)
            except Exception:
                last = 0.0
            if last <= 0.0:
                axis_state.online = False
                # User-Wunsch: Beim Übergang nach offline Ziel zurücksetzen
                # (Telemetrie/Referenz behalten — Anzeige nicht leerwischen)
                if prev_online:
                    try:
                        axis_state.target_d10 = 0
                        axis_state.last_set_sent_target_d10 = None
                        axis_state.last_set_sent_ts = 0.0
                        axis_state.moving = False
                    except Exception:
                        pass
                return
            new_online = (now - last) <= float(max(2.0, offline_timeout_s))
            axis_state.online = bool(new_online)
            if prev_online and (not new_online):
                # Nur Fahr-/Zielzustand zurücksetzen — Telemetrie und Referenz behalten,
                # sonst flackert die Main-GUI beim kurzen Bus-Stau (z. B. Versionscheck) leer.
                try:
                    axis_state.target_d10 = 0
                    axis_state.last_set_sent_target_d10 = None
                    axis_state.last_set_sent_ts = 0.0
                    axis_state.moving = False
                except Exception:
                    pass
            elif (not prev_online) and new_online:
                # Wieder online: Absolut-Encoder ohne Homing erneut als referenziert markieren
                try:
                    ax_name = "AZ" if axis_state is self.az else "EL"
                    if self.abs_encoder_no_homing_for_axis(ax_name):
                        axis_state.referenced = True
                except Exception:
                    pass

        try:
            _update_online(self.az)
        except Exception:
            pass
        try:
            _update_online(self.el)
        except Exception:
            pass

    # -------------------- Send helpers --------------------
    def _send_simple(self, dst: int, cmd: str, params: str, expect: str | None, prio: int = 5):
        line = build(self.master_id, dst, cmd, params)

        def done(tel: Optional[Telegram], err: Optional[str]):
            if err:
                self.log.write("WARN", f"{cmd} -> keine Antwort ({err})")
                return
            if tel and not tel.ok:
                self.log.write("WARN", f"{cmd} -> CS falsch: {tel}")

        self._send_hw_request(
            HwRequest(line=line, expect_prefix=expect, timeout_s=0.8, on_done=done, priority=prio)
        )

    def _abort_stats_fetch_and_cooldown(self) -> None:
        """Laufende GETACCBINS-Kette abbrechen; kurzer Cooldown, damit der Worker die Queue leeren kann."""
        self._abort_acc_bins_fetch_only()
        self._stats_cooldown_until = time.time() + 0.25

    def _abort_acc_bins_fetch_only(self) -> None:
        """Laufende GETACCBINS-Kette abbrechen (ohne Cooldown): Haken aus, Kompass zu."""
        self._acc_bins_inflight_az = False
        self._acc_bins_inflight_el = False
        self._acc_bins_temp_cw = None
        self._acc_bins_temp_ccw = None
        self._acc_bins_temp_cw_el = None
        self._acc_bins_temp_ccw_el = None
        self._acc_bins_block_mask_az = None
        self._acc_bins_block_mask_el = None
        self._acc_bins_finalize_pending_az = False
        self._acc_bins_finalize_pending_el = False

    def _arm_acc_bins_after_arrival(self, axis_name: str) -> None:
        """Nach Ankunft: GETACCBINS für Statistik/Kompass-Strom einmal freigeben."""
        axu = str(axis_name or "").strip().upper()
        if axu == "AZ":
            if bool(getattr(self, "_statistics_window_open", False)):
                self._acc_bins_stats_arm_after_setpos_az = True
            if bool(getattr(self, "_compass_window_open", False)) and bool(
                getattr(self, "_compass_strom_heatmap_az", False)
            ):
                self._acc_bins_compass_arm_after_move_az = True
        elif axu == "EL":
            if bool(getattr(self, "_statistics_window_open", False)):
                self._acc_bins_stats_arm_after_setpos_el = True
            if bool(getattr(self, "_compass_window_open", False)) and bool(
                getattr(self, "_compass_strom_heatmap_el", False)
            ):
                self._acc_bins_compass_arm_after_move_el = True

    def _discard_stale_drive_on_reconnect(self) -> None:
        """Nach Offline/Reconnect: keine wartenden SETPOSDG, kein „Fährt“-Latch.

        Offline gesetzte Ziele dürfen den Rotor nicht anfahren; zuerst nur Ist lesen.
        """
        for hw in (getattr(self, "hw", None), getattr(self, "el_hw", None)):
            if hw is None:
                continue
            try:
                n = int(hw.drop_queued_drive_commands())
                if n > 0:
                    self.log.write(
                        "INFO",
                        f"Reconnect: {n} wartende SETPOS-Befehle verworfen",
                    )
            except Exception:
                pass
        for ax in (getattr(self, "az", None), getattr(self, "el", None)):
            if ax is None:
                continue
            try:
                ax.moving = False
                ax.last_set_sent_target_d10 = None
                ax.compass_target_d10 = None
                ax.external_panel_move_active = False
            except Exception:
                pass

    def _send_setpos(self, dst: int, d10: int, axis: str, retry_count: int = 0):
        """SETPOSDG senden. Bei fehlendem ACK nach ~250ms einmal erneut — **nur**, wenn das
        Achsen-Ziel seither nicht überschrieben wurde.

        Ohne diese Prüfung würde ein verspäteter Retry bei schnellen Hotkey-Bursts ein **alt**-
        Ziel nachschieben, nachdem der Nutzer längst einen neueren Wert gesendet hat — der
        Rotor fährt dann „zurück nach 0“ / zum veralteten Ziel. Retry wegen möglicher
        RS485-Kollisionen; Verbindung bleibt bei Timeout erhalten.
        """
        axu0 = str(axis or "").upper() or "?"
        if self._block_drive_until_ready(axu0):
            return
        try:
            if not bool(self._hw_link_up_for_axis(axu0)):
                self.log.write(
                    "WARN",
                    f"{axu0} SETPOSDG nicht gesendet: keine Verbindung",
                )
                return
        except Exception:
            return
        try:
            self.note_setposdg_poll_restrict()
        except Exception:
            pass
        # Wir übernehmen die Führung — Mitlauf hinter fremdem Master beenden.
        try:
            axu0 = str(axis).upper()
            if axu0 == "AZ":
                self.clear_foreign_master_follow(self.az)
            elif axu0 == "EL":
                self.clear_foreign_master_follow(self.el)
        except Exception:
            pass
        self._abort_stats_fetch_and_cooldown()
        # GETACCBINS erst nach Ankunft armieren (nicht hier): sonst startet die
        # Strom-Kette mitten in der Fahrt und blockiert GETPOSDG → Zeiger ruckelt.
        axu = str(axis).upper()
        if axu == "AZ":
            self._acc_bins_compass_arm_after_move_az = False
            self._acc_bins_stats_arm_after_setpos_az = False
        elif axu == "EL":
            self._acc_bins_compass_arm_after_move_el = False
            self._acc_bins_stats_arm_after_setpos_el = False
        deg = d10 / 10.0
        params = f"{deg:.2f}".replace(".", ",")
        line = build(self.master_id, dst, "SETPOSDG", params)

        d10_sent = int(d10)
        axs_target = self.az if axu == "AZ" else self.el

        def _current_axis_target_d10() -> Optional[int]:
            try:
                lst = getattr(axs_target, "last_set_sent_target_d10", None)
                if lst is None:
                    return None
                return int(lst)
            except Exception:
                return None

        def done(tel: Optional[Telegram], err: Optional[str]):
            # Auch ACK/NAK, die vom HardwareClient an den Pending-Callback gehen,
            # müssen die Achse als „online“ halten. Sonst veraltet last_rx_ts bei
            # schnellen Hotkey-Bursts (SETPOSDG-Kette, Polling ist währenddessen
            # unterdrückt) und die Offline-Bewertung setzt target_d10 auf 0.
            # Das führte reproduzierbar zu Sprüngen wie SETPOSDG:25 → SETPOSDG:1.
            if tel is not None:
                try:
                    axs_target.online = True
                    axs_target.last_rx_ts = time.time()
                except Exception:
                    pass
            if err:
                if retry_count < 1:
                    cur = _current_axis_target_d10()
                    if cur is not None and cur != d10_sent:
                        self.log.write(
                            "INFO",
                            f"{axis} SETPOSDG kein ACK ({err}); Retry verworfen, Ziel hat sich auf {cur / 10.0:.2f}° geändert.",
                        )
                        return
                    self.log.write("INFO", f"{axis} SETPOSDG kein ACK ({err}), Retry...")
                    self._send_setpos(dst, d10_sent, axis, retry_count=1)
                else:
                    self.log.write("WARN", f"{axis} SETPOSDG keine Antwort nach Retry ({err})")
                return
            if tel and tel.cmd.startswith("NAK_SETPOSDG"):
                self.log.write("WARN", f"{axis} SETPOSDG NAK: {tel.params}")

        self._send_hw_request(
            HwRequest(
                line=line,
                expect_prefix="ACK_SETPOSDG",
                timeout_s=0.25,
                on_done=done,
                priority=0,
                dont_disconnect_on_timeout=True,
            )
        )
        # Sofort GETPOSDG anstoßen — sonst fehlen Ist-Samples bis zum nächsten Tick
        # (bei Buslast durch Display/Wind ruckelt der Zeiger).
        try:
            axs_target.moving = True
            axs_target.last_motion_ts = time.time()
            axs_target.pos_poll_inflight = False
            axs_target.pos_poll_next_due_ts = 0.0
            self._poll_pos(
                int(dst),
                axs_target,
                str(axis),
                time.time(),
                expected_period_s=0.05,
                high_priority=True,
            )
        except Exception:
            pass

    # -------------------- Poll helpers --------------------
    def _schedule_pos_settle_poll(self, axis_state: AxisState) -> None:
        """Einmaliges GETPOSDG nach Ankunft (Settle), siehe ``_POS_SETTLE_POLL_DELAY_S``."""
        try:
            axis_state.pos_settle_poll_due_ts = time.time() + float(_POS_SETTLE_POLL_DELAY_S)
        except Exception:
            pass

    def _tick_pos_settle_polls(self, now: float) -> None:
        """Fällige Settle-GETPOSDG senden (nach Ankunft, unabhängig vom Idle-Intervall)."""
        try:
            axes: list[tuple[bool, int, AxisState, str]] = []
            if self.enable_az:
                axes.append((True, int(self.slave_az), self.az, "AZ"))
            if self.enable_el:
                axes.append((True, int(self.slave_el), self.el, "EL"))
            for _en, dst, axis_state, name in axes:
                due = float(getattr(axis_state, "pos_settle_poll_due_ts", 0.0) or 0.0)
                if due <= 0.0 or now < due:
                    continue
                # Settle darf das normale Next-Due-Gate überwinden.
                try:
                    axis_state.pos_poll_next_due_ts = 0.0
                except Exception:
                    pass
                if self._poll_pos(
                    dst,
                    axis_state,
                    name,
                    now,
                    expected_period_s=float(_POS_SETTLE_POLL_DELAY_S),
                    high_priority=True,
                ):
                    axis_state.pos_settle_poll_due_ts = 0.0
        except Exception:
            pass

    def _motion_pos_min_interval(
        self, axis_state: AxisState, expected_period_s: float, motion_fast: bool
    ) -> float:
        """Mindestabstand zwischen zwei GETPOSDG (nach ACK) während/normal."""
        base = float(max(0.05, expected_period_s))
        if not motion_fast:
            return base
        try:
            if self._jog_fast_poll_axis(axis_state):
                # JOG: nur gemessene Antwortzeit + kleine Lücke (nicht 0,25 s Mindestzyklus).
                rtt_j = max(
                    float(getattr(axis_state, "pos_poll_last_rtt_s", 0.0) or 0.0),
                    float(getattr(axis_state, "pos_poll_rtt_ema_s", 0.0) or 0.0),
                )
                return max(float(self._JOG_FAST_POLL_S), min(rtt_j, 0.5) + 0.02)
        except Exception:
            pass
        try:
            rtt = float(getattr(axis_state, "pos_poll_last_rtt_s", 0.0) or 0.0)
            ema = float(getattr(axis_state, "pos_poll_rtt_ema_s", 0.0) or 0.0)
            rtt_plan = max(rtt, ema, _POS_POLL_DEFAULT_RTT_S)
            return max(base, _POS_POLL_MOTION_MIN_CYCLE_S, rtt_plan + _POS_POLL_POST_ACK_GAP_S)
        except Exception:
            return max(base, _POS_POLL_MOTION_MIN_CYCLE_S)

    def _pos_poll_ready(
        self,
        axis_state: AxisState,
        now: float,
        expected_period_s: float,
        motion_fast: bool = False,
    ) -> bool:
        """True wenn GETPOSDG gesendet werden darf (Antwort abgewartet, Mindestzyklus)."""
        try:
            next_due = float(getattr(axis_state, "pos_poll_next_due_ts", 0.0) or 0.0)
            if next_due > 0.0 and now < next_due:
                return False

            inflight = bool(getattr(axis_state, "pos_poll_inflight", False))
            last_sent = float(getattr(axis_state, "pos_poll_sent_ts", 0.0) or 0.0)
            last_ack = float(getattr(axis_state, "pos_poll_last_ack_ts", 0.0) or 0.0)
            if inflight and (now - last_sent) < 0.9:
                return False
            # Noch keine Antwort auf letztes GETPOSDG → nicht erneut senden.
            if last_sent > 0.0 and last_ack < (last_sent - 1e-6) and (now - last_sent) < 0.9:
                return False
            return True
        except Exception:
            return True

    def _poll_pos(
        self,
        dst: int,
        axis_state: AxisState,
        axis: str,
        now_ts: float,
        expected_period_s: float,
        high_priority: bool = False,
    ) -> bool:
        """GETPOSDG senden — mit Coalescing und optional erhöhter Priorität.

        Ohne Coalescing werden bei schnellen Hotkey-Bursts (SETPOSDG-Kette) pro
        Tick neue GETPOSDG in die TX-Queue geworfen, obwohl die vorherigen noch
        nicht beantwortet sind. Die SETPOSDG haben Priorität 0 und dominieren
        die PriorityQueue → GETPOSDG (Prio 5) stauen sich und werden erst nach
        dem Burst als Batch gesendet (Ist-Zeiger friert ein).

        Deshalb:
        - ``pos_poll_inflight`` sorgt dafür, dass immer nur EIN GETPOSDG pro
          Achse in Queue/Flight ist. Watchdog 0,9 s verhindert Dauerblockade.
        - ``high_priority=True`` (während SETPOSDG-Grace/Bewegung) hebt die
          Priorität auf 0, damit das Positions-Poll per FIFO zwischen den
          SETPOSDG-Commands eingereiht wird und der Ist-Zeiger mitläuft.
        """
        _ = now_ts
        try:
            axis_state.pos_poll_expected_period_s = float(max(0.05, expected_period_s))
        except Exception:
            axis_state.pos_poll_expected_period_s = 0.2

        now = time.time()
        if not self._pos_poll_ready(
            axis_state, now, float(expected_period_s), motion_fast=bool(high_priority)
        ):
            return False

        prio = 0 if high_priority else 5
        line = build(self.master_id, dst, "GETPOSDG", "0")
        try:
            axis_state.pos_poll_motion_fast = bool(high_priority)
        except Exception:
            pass
        axis_state.pos_poll_inflight = True
        axis_state.pos_poll_sent_ts = now
        self._send_hw_request(
            HwRequest(line=line, expect_prefix=None, timeout_s=0.8, on_done=None, priority=prio)
        )
        # GETMOVE zusammen mit GETPOSDG (Fährt-LED); bei NAK/NOSUP dauerhaft aus.
        try:
            if getattr(axis_state, "getmove_supported", None) is not False:
                self._send_hw_request(
                    HwRequest(
                        line=build(self.master_id, dst, "GETMOVE", "0"),
                        expect_prefix=None,
                        timeout_s=0.8,
                        on_done=None,
                        priority=prio,
                    )
                )
        except Exception:
            pass
        return True

    def _queue_startup_main_gui(
        self,
        now: float,
        pos_fast_s: float,
        *,
        hw_on: bool,
        el_on: bool,
    ) -> None:
        """Connect: nur Main-GUI-Werte, zuerst AZ dann EL (hohe Priorität).

        Reihenfolge pro Achse: REF → POS/MOVE → WARN → PWM/MINPWM → TEMP.
        AZ zusätzlich: WINDENABLE (+ Wind sobald bekannt).
        Antennen-/Encoder-Config folgt später über ``_tick_startup_secondary_bootstrap``.
        """
        gui_prio = 1

        def _one(dst: int, axis_state: AxisState, name: str) -> None:
            self._poll_ref(dst, axis_state, name, priority=gui_prio)
            self._poll_pos(
                dst,
                axis_state,
                name,
                now,
                expected_period_s=pos_fast_s,
                high_priority=True,
            )
            self._poll_warn(dst, axis_state, name, priority=gui_prio)
            self._poll_pwm(dst, axis_state, name, priority=gui_prio)
            self._poll_minpwm(dst, axis_state, name, priority=gui_prio)
            self._poll_idle_telemetry(dst, axis_state, name, priority=gui_prio)

        if self.enable_az and hw_on:
            # Wind-Flag zuerst, damit Anemo/Dir nicht als No-Op enden
            if not self.abs_encoder_no_homing():
                self._poll_wind_enable(self.slave_az, self.az, "AZ")
            _one(self.slave_az, self.az, "AZ")
        if self.enable_el and el_on:
            _one(self.slave_el, self.el, "EL")

    def _tick_startup_secondary_bootstrap(
        self, now: float, *, hw_on: bool, el_on: bool
    ) -> None:
        """Antennen/Config nach Main-GUI-Erstabfrage (niedrige Priorität)."""
        due = float(getattr(self, "_startup_secondary_due_ts", 0.0) or 0.0)
        if due <= 0.0 or now < due:
            # Profilwechsel bei bestehendem Link: Antennen ohne Connect-Kante nachholen,
            # aber nicht vor dem Secondary-Fenster (due==0 und noch nie verbunden → sofort ok).
            if due > 0.0:
                return
        if not (hw_on or el_on):
            return
        if (not bool(getattr(self, "_antenna_bootstrap_requested", False))) and self.enable_az and hw_on:
            self.request_antenna_offsets()
            self.request_antenna_angles()
            self.request_antenna_ranges()
            self.request_antenna_names()
            self.request_antenna_dipoles()
            self._antenna_bootstrap_requested = True
        if (
            not bool(getattr(self, "_antenna_selection_bootstrap_requested", False))
            and self.enable_az
            and hw_on
        ):
            self.request_antenna_selection()
            self._antenna_selection_bootstrap_requested = True
        if (not bool(getattr(self, "_encoder_type_requested", False))) and self.enable_az and hw_on:
            self.request_encoder_type()
            self._encoder_type_requested = True
        if (not bool(getattr(self, "_endstc_requested", False))) and (
            (self.enable_az and hw_on) or (self.enable_el and el_on)
        ):
            self.request_endstc()
            self._endstc_requested = True
        if (not bool(getattr(self, "_max_deg_requested", False))) and self.enable_az and hw_on:
            self.request_max_deg()
            self._max_deg_requested = True
        if not bool(getattr(self, "_arrtol_requested", False)):
            if (self.enable_az and hw_on) or (self.enable_el and el_on):
                self.request_arrtol()
                self._arrtol_requested = True
        if not bool(getattr(self, "_home_pos_requested", False)):
            if (self.enable_az and hw_on) or (self.enable_el and el_on):
                self.request_home_pos()
                self._home_pos_requested = True
        if (
            (not bool(getattr(self, "_el_rotor_type_requested", False)))
            and self.enable_el
            and el_on
        ):
            self.request_el_rotor_type()
            self._el_rotor_type_requested = True

    def _poll_warn(
        self, dst: int, axis_state: AxisState, axis: str, *, priority: int = 5
    ):
        # WICHTIG: Warn-/Error-/Telemetrie-Polls dürfen die Positionsanzeige nicht ausbremsen.
        # Daher: ohne expect_prefix senden (kein "pending"), Antworten kommen asynchron rein
        # und werden in _on_async_tel verarbeitet.
        line = build(self.master_id, dst, "GETWARN", "0")
        self._send_hw_request(
            HwRequest(
                line=line,
                expect_prefix=None,
                timeout_s=0.8,
                on_done=None,
                priority=int(priority),
            )
        )

    def _poll_inc_shker(
        self, dst: int, axis_state: AxisState, axis: str, *, priority: int = 5
    ) -> None:
        """GETINCSHKER (latched Ruck-Fehler) ohne Pending — Antwort in ``_on_async_tel``."""
        _ = axis_state
        _ = axis
        line = build(self.master_id, dst, "GETINCSHKER", "0")
        self._send_hw_request(
            HwRequest(
                line=line,
                expect_prefix=None,
                timeout_s=0.8,
                on_done=None,
                priority=int(priority),
            )
        )

    def _poll_err(self, dst: int, axis_state: AxisState, axis: str):
        # Wie GETWARN: ohne pending; ACK_ERR / ACK_GETERR → _on_async_tel.
        line = build(self.master_id, dst, "GETERR", "0")
        self._send_hw_request(
            HwRequest(line=line, expect_prefix=None, timeout_s=0.8, on_done=None, priority=5)
        )

    def _poll_ref(
        self, dst: int, axis_state: AxisState, axis: str, *, priority: int = 2
    ):
        # Absolut-Encoder (GETENCTYPE=3/4/5): kein periodisches GETREF in Ruhe/Homing.
        if self.abs_encoder_no_homing_for_axis(axis):
            return
        # WICHTIG: GETREF darf die restlichen Polls (Pos/Err/Warn/Telemetrie) nicht blockieren.
        # Daher ohne pending senden; Antwort wird in _on_async_tel verarbeitet.
        line = build(self.master_id, dst, "GETREF", "0")
        self._send_hw_request(
            HwRequest(
                line=line,
                expect_prefix=None,
                timeout_s=0.8,
                on_done=None,
                priority=int(priority),
            )
        )

    def _poll_telemetry(self, dst: int, axis_state: AxisState, axis: str):
        # Telemetrie ist niedrige Priorität; außerdem ohne pending (siehe _poll_warn),
        # Verarbeitung erfolgt in _on_async_tel.
        self._send_hw_request(
            HwRequest(
                line=build(self.master_id, dst, "GETTEMPA", "0"),
                expect_prefix=None,
                timeout_s=0.8,
                on_done=None,
                priority=6,
            )
        )
        self._send_hw_request(
            HwRequest(
                line=build(self.master_id, dst, "GETTEMPM", "0"),
                expect_prefix=None,
                timeout_s=0.8,
                on_done=None,
                priority=6,
            )
        )
        self._poll_idle_wind(dst, axis_state, axis)
        # PWM wird separat über _poll_pwm() abgefragt (max. alle ~2s).

    def _poll_idle_telemetry(
        self, dst: int, axis_state: AxisState, axis: str, *, priority: int = 6
    ):
        """Telemetrie, die im Idle abgefragt werden darf (Temp/Wind).

        Während der Fahrt bewusst NICHT pollen, um die Positionsanzeige nicht auszubremsen.
        """
        prio = int(priority)
        self._send_hw_request(
            HwRequest(
                line=build(self.master_id, dst, "GETTEMPA", "0"),
                expect_prefix=None,
                timeout_s=0.8,
                on_done=None,
                priority=prio,
            )
        )
        self._send_hw_request(
            HwRequest(
                line=build(self.master_id, dst, "GETTEMPM", "0"),
                expect_prefix=None,
                timeout_s=0.8,
                on_done=None,
                priority=prio,
            )
        )
        # Wind wird separat mit eigener Taktung/Prio gepollt (siehe _poll_idle_wind()).

    def _poll_idle_wind(self, dst: int, axis_state: AxisState, axis: str):
        """Windgeschwindigkeit im Idle pollen (AZ)."""
        if self.abs_encoder_no_homing():
            return
        # Winddaten kommen ausschließlich vom AZ-Rotor.
        if int(dst) != int(self.slave_az) or (not self.wind_enabled):
            return
        self._wind_speed_inflight = True
        self._wind_speed_sent_ts = time.time()
        self._send_hw_request(
            HwRequest(
                line=build(self.master_id, dst, "GETANEMO", "0"),
                expect_prefix=None,
                timeout_s=0.8,
                on_done=None,
                priority=2,
                wait_for_reply=False,
            )
        )

    def _poll_idle_wind_dir(self, dst: int, axis_state: AxisState, axis: str):
        """Windrichtung im Idle pollen (AZ), zeitversetzt zu GETANEMO."""
        if self.abs_encoder_no_homing():
            return
        if int(dst) != int(self.slave_az) or (not self.wind_enabled):
            return
        self._wind_dir_inflight = True
        self._wind_dir_sent_ts = time.time()
        self._send_hw_request(
            HwRequest(
                line=build(self.master_id, dst, "GETWINDDIR", "0"),
                expect_prefix=None,
                timeout_s=0.8,
                on_done=None,
                priority=2,
                wait_for_reply=False,
            )
        )

    def _poll_idle_wind_beaufort(self, dst: int, axis_state: AxisState, axis: str):
        """Windstärke in Beaufort (0–12) im Idle pollen (AZ)."""
        if self.abs_encoder_no_homing():
            return
        if int(dst) != int(self.slave_az) or (not self.wind_enabled):
            return
        self._wind_beaufort_inflight = True
        self._wind_beaufort_sent_ts = time.time()
        self._send_hw_request(
            HwRequest(
                line=build(self.master_id, dst, "GETBEAUFORT", "0"),
                expect_prefix=None,
                timeout_s=0.8,
                on_done=None,
                priority=2,
                wait_for_reply=False,
            )
        )

    def _poll_wind_enable(self, dst: int, axis_state: AxisState, axis: str):
        """Abfragen, ob Windsensor vorhanden ist (GETWINDENABLE). Inflight-Guard verhindert Doppelabfrage."""
        if self.abs_encoder_no_homing():
            return
        if int(dst) != int(self.slave_az):
            return
        if self._wind_enable_inflight:
            return
        self._wind_enable_inflight = True
        self._wind_enable_sent_ts = (
            time.time()
        )  # muss time.time() sein – tick nutzt time.time() als 'now'
        self._last_wind_enable_poll = (
            time.time()
        )  # muss time.time() sein – tick nutzt time.time() als 'now'
        self._send_hw_request(
            HwRequest(
                line=build(self.master_id, dst, "GETWINDENABLE", "0"),
                expect_prefix=None,
                timeout_s=0.8,
                on_done=None,
                priority=3,
            )
        )

    def _poll_pwm(
        self, dst: int, axis_state: AxisState, axis: str, *, priority: int = 6
    ):
        """PWM-Status abfragen (immer nur alle ~2s)."""
        self._send_hw_request(
            HwRequest(
                line=build(self.master_id, dst, "GETPWM", "0"),
                expect_prefix=None,
                timeout_s=0.8,
                on_done=None,
                priority=int(priority),
            )
        )

    def _poll_minpwm(
        self, dst: int, axis_state: AxisState, axis: str, *, priority: int = 6
    ):
        """MINPWM abfragen (Untergrenze für PWM)."""
        self._send_hw_request(
            HwRequest(
                line=build(self.master_id, dst, "GETMINPWM", "0"),
                expect_prefix=None,
                timeout_s=0.8,
                on_done=None,
                priority=int(priority),
            )
        )

    def _poll_cal_state(self, dst: int, axis_state: AxisState, priority: int = 5) -> None:
        """GETCALSTATE abfragen (state;progress;stage). state: 0=IDLE,1=RUNNING,2=DONE,3=ABORT."""
        self._send_hw_request(
            HwRequest(
                line=build(self.master_id, dst, "GETCALSTATE", "0"),
                expect_prefix=None,
                timeout_s=0.8,
                on_done=None,
                priority=priority,
            )
        )

    def _bins_block_idx_from_tel(self, tel: Optional[Telegram]) -> Optional[int]:
        """DIR/START aus ACK-Params → Index in _CAL_LIVE_BLOCKS (LIVE/ACC, ohne STAGE)."""
        if tel is None:
            return None
        parts = (tel.params or "").strip().split(";")
        if len(parts) < 2:
            return None
        dir_val = parse_int(parts[0])
        start_val = parse_int(parts[1])
        if dir_val is None or start_val is None:
            return None
        for i, (d, s) in enumerate(self._CAL_LIVE_BLOCKS):
            if d == dir_val and s == start_val:
                return i
        return None

    def _cal_bins_block_idx_from_tel(self, tel: Optional[Telegram]) -> Optional[int]:
        """STAGE/DIR/START → Index in _CAL_STAGE_BLOCKS (0..35)."""
        if tel is None:
            return None
        parsed = parse_cal_bins_ack((tel.params or "").strip().split(";"))
        if parsed is None:
            return None
        stage, dir_val, start_val, _count, _off = parsed
        for i, (st, d, s) in enumerate(self._CAL_STAGE_BLOCKS):
            if st == stage and d == dir_val and s == start_val:
                return i
        return None

    def _tick_acc_bins_finalize_rounds(self, now: float) -> None:
        """Nach letztem GETACCBINS-TX mindestens 1s warten, dann Vollständigkeit per Block-Maske prüfen."""
        if getattr(self, "_acc_bins_finalize_pending_az", False) and now >= float(
            getattr(self, "_acc_bins_finalize_until_az", 0.0) or 0.0
        ):
            self._acc_bins_finalize_pending_az = False
            self._finish_acc_bins_round_az()
        if getattr(self, "_acc_bins_finalize_pending_el", False) and now >= float(
            getattr(self, "_acc_bins_finalize_until_el", 0.0) or 0.0
        ):
            self._acc_bins_finalize_pending_el = False
            self._finish_acc_bins_round_el()

    def _arm_acc_bins_finalize_az(self) -> None:
        t = time.time()
        last_tx = float(getattr(self, "_acc_bins_last_tx_ts_az", 0.0) or 0.0)
        gap = float(getattr(self, "_ACC_BINS_FINALIZE_GAP_S", 1.0) or 1.0)
        self._acc_bins_finalize_until_az = max(t, last_tx + gap)
        self._acc_bins_finalize_pending_az = True

    def _arm_acc_bins_finalize_el(self) -> None:
        t = time.time()
        last_tx = float(getattr(self, "_acc_bins_last_tx_ts_el", 0.0) or 0.0)
        gap = float(getattr(self, "_ACC_BINS_FINALIZE_GAP_S", 1.0) or 1.0)
        self._acc_bins_finalize_until_el = max(t, last_tx + gap)
        self._acc_bins_finalize_pending_el = True

    def _acc_bins_blend_incomplete(
        self,
        axis_state: AxisState,
        temp_cw: list[Any],
        temp_ccw: list[Any],
        mask: Optional[list[bool]],
    ) -> tuple[list[int], list[int]]:
        """Fehlende GETACCBINS-Blöcke: Werte aus vorheriger Runde übernehmen, sonst 0 (Heatmap bleibt konsistent)."""
        prev_cw = getattr(axis_state, "acc_bins_cw", None)
        prev_ccw = getattr(axis_state, "acc_bins_ccw", None)
        out_cw: list[int] = (
            [int(x) for x in prev_cw[:72]] if (prev_cw is not None and len(prev_cw) >= 72) else [0] * 72
        )
        out_ccw: list[int] = (
            [int(x) for x in prev_ccw[:72]]
            if (prev_ccw is not None and len(prev_ccw) >= 72)
            else [0] * 72
        )
        nblk = len(self._CAL_LIVE_BLOCKS)
        m = (
            list(mask)
            if isinstance(mask, list) and len(mask) == nblk
            else [False] * nblk
        )
        for i, (d, s) in enumerate(self._CAL_LIVE_BLOCKS):
            if not m[i]:
                continue
            src = temp_cw if d == 1 else temp_ccw
            dst = out_cw if d == 1 else out_ccw
            for j in range(12):
                idx = s + j
                if 0 <= idx < 72:
                    dst[idx] = int(src[idx])
        return out_cw, out_ccw

    def _finish_acc_bins_round_az(self) -> None:
        if not getattr(self, "_acc_bins_inflight_az", False):
            return
        axis_state = self.az
        mask = getattr(self, "_acc_bins_block_mask_az", None)
        temp_cw, temp_ccw = self._acc_bins_temp_cw, self._acc_bins_temp_ccw
        complete = (
            isinstance(mask, list)
            and len(mask) == len(self._CAL_LIVE_BLOCKS)
            and all(mask)
            and temp_cw is not None
            and temp_ccw is not None
        )
        if complete:
            assert temp_cw is not None and temp_ccw is not None
            axis_state.acc_bins_cw = list(temp_cw)
            axis_state.acc_bins_ccw = list(temp_ccw)
            if bool(getattr(self, "_statistics_window_open", False)):
                self._acc_bins_stats_initial_az = True
                self._acc_bins_stats_arm_after_setpos_az = False
            if bool(getattr(self, "_compass_window_open", False)) and bool(
                getattr(self, "_compass_strom_heatmap_az", False)
            ):
                self._acc_bins_compass_initial_az = True
                self._acc_bins_compass_arm_after_move_az = False
        elif temp_cw is not None and temp_ccw is not None:
            miss: list[int] = []
            if isinstance(mask, list) and len(mask) == len(self._CAL_LIVE_BLOCKS):
                miss = [i + 1 for i, ok in enumerate(mask) if not ok]
            bcw, bcc = self._acc_bins_blend_incomplete(axis_state, temp_cw, temp_ccw, mask)
            axis_state.acc_bins_cw = bcw
            axis_state.acc_bins_ccw = bcc
            if miss:
                self.log.write(
                    "INFO",
                    f"AZ GETACCBINS: unvollständig (fehlende Blöcke {', '.join(str(x) for x in miss)}) — Anzeige mit Alt/0 aufgefüllt",
                )
            else:
                self.log.write(
                    "INFO",
                    "AZ GETACCBINS: unvollständig — Anzeige mit Alt/0 aufgefüllt",
                )
        self._acc_bins_temp_cw = None
        self._acc_bins_temp_ccw = None
        self._acc_bins_block_mask_az = None
        self._acc_bins_inflight_az = False
        self._acc_bins_finalize_pending_az = False

    def _finish_acc_bins_round_el(self) -> None:
        if not getattr(self, "_acc_bins_inflight_el", False):
            return
        axis_state = self.el
        mask = getattr(self, "_acc_bins_block_mask_el", None)
        temp_cw, temp_ccw = self._acc_bins_temp_cw_el, self._acc_bins_temp_ccw_el
        complete = (
            isinstance(mask, list)
            and len(mask) == len(self._CAL_LIVE_BLOCKS)
            and all(mask)
            and temp_cw is not None
            and temp_ccw is not None
        )
        if complete:
            assert temp_cw is not None and temp_ccw is not None
            axis_state.acc_bins_cw = list(temp_cw)
            axis_state.acc_bins_ccw = list(temp_ccw)
            if bool(getattr(self, "_statistics_window_open", False)):
                self._acc_bins_stats_initial_el = True
                self._acc_bins_stats_arm_after_setpos_el = False
            if bool(getattr(self, "_compass_window_open", False)) and bool(
                getattr(self, "_compass_strom_heatmap_el", False)
            ):
                self._acc_bins_compass_initial_el = True
                self._acc_bins_compass_arm_after_move_el = False
        elif temp_cw is not None and temp_ccw is not None:
            miss: list[int] = []
            if isinstance(mask, list) and len(mask) == len(self._CAL_LIVE_BLOCKS):
                miss = [i + 1 for i, ok in enumerate(mask) if not ok]
            bcw, bcc = self._acc_bins_blend_incomplete(axis_state, temp_cw, temp_ccw, mask)
            axis_state.acc_bins_cw = bcw
            axis_state.acc_bins_ccw = bcc
            if miss:
                self.log.write(
                    "INFO",
                    f"EL GETACCBINS: unvollständig (fehlende Blöcke {', '.join(str(x) for x in miss)}) — Anzeige mit Alt/0 aufgefüllt",
                )
            else:
                self.log.write(
                    "INFO",
                    "EL GETACCBINS: unvollständig — Anzeige mit Alt/0 aufgefüllt",
                )
        self._acc_bins_temp_cw_el = None
        self._acc_bins_temp_ccw_el = None
        self._acc_bins_block_mask_el = None
        self._acc_bins_inflight_el = False
        self._acc_bins_finalize_pending_el = False

    def _want_sniff_foreign_acc_bins(self, axis_name: str) -> bool:
        """True: fremde ACK_GETACCBINS in die Anzeige übernehmen (Stromring / Statistik)."""
        name = str(axis_name or "").strip().upper()
        if name == "AZ":
            if bool(getattr(self, "_compass_window_open", False)) and bool(
                getattr(self, "_compass_strom_heatmap_az", False)
            ):
                return True
            if bool(getattr(self, "_statistics_window_open", False)):
                return True
            return False
        if name == "EL":
            if bool(getattr(self, "_compass_window_open", False)) and bool(
                getattr(self, "_compass_strom_heatmap_el", False)
            ):
                return True
            if bool(getattr(self, "_statistics_window_open", False)):
                return True
            return False
        return False

    def _sniff_apply_acc_bins_ack(self, axis_state: AxisState, tel: Optional[Telegram]) -> bool:
        """Bus-Mitschnitt ACK_GETACCBINS (fremder Master): direkt in ``acc_bins_*`` schreiben.

        Im Mitlauf stoppt die Bridge die eigene GETACCBINS-Kette; ohne diesen Pfad bleibt
        der Stromring stehen, obwohl der andere Master dieselben Bins abfragt.
        """
        if tel is None or not tel.params:
            return False
        parts = (tel.params or "").strip().split(";")
        if len(parts) < 4:
            return False
        dir_val = parse_int(parts[0])
        start_val = parse_int(parts[1])
        count_val = parse_int(parts[2])
        if dir_val is None or start_val is None or count_val is None:
            return False
        if not (0 <= int(start_val) < 72 and 1 <= int(count_val) <= 12):
            return False
        if int(dir_val) == 1:
            bins = getattr(axis_state, "acc_bins_cw", None)
            if bins is None or len(bins) < 72:
                bins = [0] * 72
                axis_state.acc_bins_cw = bins
        else:
            bins = getattr(axis_state, "acc_bins_ccw", None)
            if bins is None or len(bins) < 72:
                bins = [0] * 72
                axis_state.acc_bins_ccw = bins
        ok_m, _plausible = merge_strom_bin_block(
            bins, parts, int(start_val), int(count_val)
        )
        return bool(ok_m)

    def _async_merge_acc_bins_ack_az(self, tel: Optional[Telegram], axis_state: AxisState) -> None:
        """Verspäteter ACK_GETACCBINS: nur mergen (Kette läuft über on_done / Abschluss-Maske)."""
        if not getattr(self, "_acc_bins_inflight_az", False):
            return
        idx = self._bins_block_idx_from_tel(tel)
        if idx is None:
            return
        if tel:
            axis_state.last_rx_ts = time.time()
            axis_state.online = True
        temp_cw, temp_ccw = self._acc_bins_temp_cw, self._acc_bins_temp_ccw
        mask = getattr(self, "_acc_bins_block_mask_az", None)
        if tel and tel.params and temp_cw is not None and temp_ccw is not None:
            parts = (tel.params or "").strip().split(";")
            if len(parts) >= 4:
                dir_val = parse_int(parts[0])
                start_val = parse_int(parts[1])
                count_val = parse_int(parts[2])
                if dir_val is not None and start_val is not None and count_val is not None:
                    bins = temp_cw if dir_val == 1 else temp_ccw
                    if bins and 0 <= start_val < 72 and 1 <= count_val <= 12:
                        ok_m, plausible = merge_strom_bin_block(bins, parts, start_val, count_val)
                        if ok_m:
                            if isinstance(mask, list) and 0 <= idx < len(mask):
                                mask[idx] = True
                        elif not plausible:
                            self.log.write(
                                "WARN",
                                f"AZ GETACCBINS Block {idx + 1} (async): verdächtige Nullen/Lücken, Rohwerte übernommen",
                            )

    def _async_merge_acc_bins_ack_el(self, tel: Optional[Telegram], axis_state: AxisState) -> None:
        if not getattr(self, "_acc_bins_inflight_el", False):
            return
        idx = self._bins_block_idx_from_tel(tel)
        if idx is None:
            return
        if tel:
            axis_state.last_rx_ts = time.time()
            axis_state.online = True
        temp_cw, temp_ccw = self._acc_bins_temp_cw_el, self._acc_bins_temp_ccw_el
        mask = getattr(self, "_acc_bins_block_mask_el", None)
        if tel and tel.params and temp_cw is not None and temp_ccw is not None:
            parts = (tel.params or "").strip().split(";")
            if len(parts) >= 4:
                dir_val = parse_int(parts[0])
                start_val = parse_int(parts[1])
                count_val = parse_int(parts[2])
                if dir_val is not None and start_val is not None and count_val is not None:
                    bins = temp_cw if dir_val == 1 else temp_ccw
                    if bins and 0 <= start_val < 72 and 1 <= count_val <= 12:
                        ok_m, plausible = merge_strom_bin_block(bins, parts, start_val, count_val)
                        if ok_m:
                            if isinstance(mask, list) and 0 <= idx < len(mask):
                                mask[idx] = True
                        elif not plausible:
                            self.log.write(
                                "WARN",
                                f"EL GETACCBINS Block {idx + 1} (async): verdächtige Nullen/Lücken, Rohwerte übernommen",
                            )

    def _async_reconcile_cal_bins_ack_az(
        self, tel: Optional[Telegram], axis_state: AxisState
    ) -> None:
        """CAL-Bin-ACK aus Async-Pfad, wenn HW-Pending auf ein anderes ACK wartet (z. B. GETLIVEBINS)."""
        dst = int(self.slave_az)
        idx = self._cal_bins_block_idx_from_tel(tel)
        if idx is None:
            idx = int(getattr(self, "_cal_bins_received_az", 0) or 0)
        if tel:
            axis_state.last_rx_ts = time.time()
            axis_state.online = True
        temp_cw, temp_ccw = self._cal_bins_temp_cw, self._cal_bins_temp_ccw
        if tel and tel.params and temp_cw is not None and temp_ccw is not None:
            self._merge_cal_ack_into_temp(
                (tel.params or "").strip().split(";"),
                temp_cw,
                temp_ccw,
                log_prefix="AZ",
                block_no=idx + 1,
            )
        self._cal_bins_received_az = idx + 1
        self._send_next_cal_block(dst, axis_state, idx + 1)

    def _async_reconcile_cal_bins_ack_el(
        self, tel: Optional[Telegram], axis_state: AxisState, dst: int
    ) -> None:
        idx = self._cal_bins_block_idx_from_tel(tel)
        if idx is None:
            return
        if tel:
            axis_state.last_rx_ts = time.time()
            axis_state.online = True
        temp_cw, temp_ccw = self._cal_bins_temp_cw_el, self._cal_bins_temp_ccw_el
        if tel and tel.params and temp_cw is not None and temp_ccw is not None:
            self._merge_cal_ack_into_temp(
                (tel.params or "").strip().split(";"),
                temp_cw,
                temp_ccw,
                log_prefix="EL",
                block_no=idx + 1,
            )
        self._send_next_cal_block_el(int(dst), axis_state, idx + 1)

    def _async_reconcile_live_bins_ack_az(
        self, tel: Optional[Telegram], axis_state: AxisState
    ) -> None:
        dst = int(self.slave_az)
        idx = self._bins_block_idx_from_tel(tel)
        if idx is None:
            return
        if tel:
            axis_state.last_rx_ts = time.time()
            axis_state.online = True
        temp_cw, temp_ccw = self._live_bins_temp_cw, self._live_bins_temp_ccw
        if tel and tel.params and temp_cw is not None and temp_ccw is not None:
            parts = (tel.params or "").strip().split(";")
            if len(parts) >= 4:
                dir_val = parse_int(parts[0])
                start_val = parse_int(parts[1])
                count_val = parse_int(parts[2])
                if dir_val is not None and start_val is not None and count_val is not None:
                    bins = temp_cw if dir_val == 1 else temp_ccw
                    if bins and 0 <= start_val < 72 and 1 <= count_val <= 12:
                        ok_m, plausible = merge_strom_bin_block(bins, parts, start_val, count_val)
                        if not ok_m:
                            pass
                        elif not plausible:
                            self.log.write(
                                "WARN",
                                f"AZ GETLIVEBINS Block {idx + 1} (async): verdächtige Nullen/Lücken, Rohwerte übernommen",
                            )
        self._send_next_live_block(dst, axis_state, idx + 1)

    def _async_reconcile_live_bins_ack_el(
        self, tel: Optional[Telegram], axis_state: AxisState, dst: int
    ) -> None:
        idx = self._bins_block_idx_from_tel(tel)
        if idx is None:
            return
        if tel:
            axis_state.last_rx_ts = time.time()
            axis_state.online = True
        temp_cw, temp_ccw = self._live_bins_temp_cw_el, self._live_bins_temp_ccw_el
        if tel and tel.params and temp_cw is not None and temp_ccw is not None:
            parts = (tel.params or "").strip().split(";")
            if len(parts) >= 4:
                dir_val = parse_int(parts[0])
                start_val = parse_int(parts[1])
                count_val = parse_int(parts[2])
                if dir_val is not None and start_val is not None and count_val is not None:
                    bins = temp_cw if dir_val == 1 else temp_ccw
                    if bins and 0 <= start_val < 72 and 1 <= count_val <= 12:
                        ok_m, plausible = merge_strom_bin_block(bins, parts, start_val, count_val)
                        if not ok_m:
                            pass
                        elif not plausible:
                            self.log.write(
                                "WARN",
                                f"EL GETLIVEBINS Block {idx + 1} (async): verdächtige Nullen/Lücken, Rohwerte übernommen",
                            )
        self._send_next_live_block_el(int(dst), axis_state, idx + 1)

    # GETLIVEBINS: Pause zwischen aufeinanderfolgenden Blöcken (Bus/Firmware entlasten).
    _LIVE_BINS_INTER_BLOCK_DELAY_S = 0.0075  # 7,5 ms (Zielbereich ca. 5–10 ms)
    # GETACCBINS: längere ACKs / RS485 → großzügigeres HwRequest-Timeout; kurze Pause zwischen Blöcken.
    _ACC_BINS_HW_TIMEOUT_S = 0.2  # kurz: Worker/Pending blockiert sonst die UI; verspätete ACKs → Async-Merge + Maske
    _ACC_BINS_INTER_BLOCK_DELAY_S = 0.012
    _ACC_BINS_FINALIZE_GAP_S = 1.0

    _CAL_LIVE_BLOCKS = _CAL_LIVE_BLOCKS_MOD
    _CAL_STAGE_BLOCKS = _CAL_STAGE_BLOCKS_MOD

    def _merge_cal_ack_into_temp(
        self,
        parts: list[str],
        temp_cw: list[list[int]] | None,
        temp_ccw: list[list[int]] | None,
        *,
        log_prefix: str,
        block_no: int,
    ) -> None:
        parsed = parse_cal_bins_ack(parts)
        if parsed is None or temp_cw is None or temp_ccw is None:
            return
        stage, dir_val, start_val, count_val, values_off = parsed
        si = stage - 1
        if not (0 <= si < 3):
            return
        bins = temp_cw[si] if dir_val == 1 else temp_ccw[si]
        if bins and 0 <= start_val < 72 and 1 <= count_val <= 12:
            ok_m, plausible = merge_strom_bin_block(
                bins, parts, start_val, count_val, values_off=values_off
            )
            if ok_m and not plausible:
                self.log.write(
                    "WARN",
                    f"{log_prefix} GETCALBINS Stage {stage} Block {block_no}: "
                    f"verdächtige Nullen/Lücken, Rohwerte übernommen",
                )

    def _fetch_cal_bins(
        self, dst: int, axis_state: AxisState, axis_name: str, priority: int = 3
    ) -> None:
        """CAL-Bins aller 3 PWM-Stufen sequentiell abfragen (STAGE;DIR;START;COUNT)."""
        if self._cal_bins_inflight_az:
            return
        self._cal_bins_inflight_az = True
        self._cal_bins_received_az = 0
        self._cal_bins_temp_cw = [[0] * 72 for _ in range(3)]
        self._cal_bins_temp_ccw = [[0] * 72 for _ in range(3)]
        self._cal_bins_priority_az = priority
        self._send_next_cal_block(dst, axis_state, 0)

    def _send_next_cal_block(self, dst: int, axis_state: AxisState, idx: int) -> None:
        if not bool(getattr(self, "_cal_bins_inflight_az", False)):
            return
        try:
            dst = int(self.slave_az)
        except Exception:
            pass
        if idx >= len(self._CAL_STAGE_BLOCKS):
            if self._cal_bins_temp_cw and self._cal_bins_temp_ccw:
                publish_cal_bins_stages(
                    axis_state, self._cal_bins_temp_cw, self._cal_bins_temp_ccw
                )
            self._cal_bins_temp_cw = None
            self._cal_bins_temp_ccw = None
            self._cal_bins_inflight_az = False
            self._cal_bins_fetched_az = True
            if not self._live_bins_inflight_az:
                self._fetch_live_bins(dst, axis_state, "AZ")
                self._last_live_bins_az = time.time()
            return
        stage, direction, start = self._CAL_STAGE_BLOCKS[idx]
        params = f"{stage};{direction};{start};12"
        line = build(self.master_id, dst, "GETCALBINS", params)
        ctrl = self
        temp_cw, temp_ccw = self._cal_bins_temp_cw, self._cal_bins_temp_ccw

        def on_done(tel: Optional[Telegram], err: Optional[str]):
            if tel:
                axis_state.last_rx_ts = time.time()
                axis_state.online = True
            if err:
                ctrl.log.write(
                    "WARN",
                    f"AZ GETCALBINS Stage {stage} Block {idx + 1} fehlgeschlagen: {err}",
                )
            if tel and tel.params and temp_cw is not None and temp_ccw is not None:
                ctrl._merge_cal_ack_into_temp(
                    (tel.params or "").strip().split(";"),
                    temp_cw,
                    temp_ccw,
                    log_prefix="AZ",
                    block_no=idx + 1,
                )
            ctrl._cal_bins_received_az = idx + 1
            ctrl._send_next_cal_block(dst, axis_state, idx + 1)

        prio = getattr(self, "_cal_bins_priority_az", 3)
        self._send_hw_request(
            HwRequest(
                line=line,
                expect_prefix="ACK_GETCALBINS",
                timeout_s=1.2,
                on_done=on_done,
                priority=prio,
                dont_disconnect_on_timeout=True,
            )
        )

    def _fetch_cal_bins_el(
        self, dst: int, axis_state: AxisState, axis_name: str, priority: int = 3
    ) -> None:
        if self._cal_bins_inflight_el:
            return
        self._cal_bins_inflight_el = True
        self._cal_bins_temp_cw_el = [[0] * 72 for _ in range(3)]
        self._cal_bins_temp_ccw_el = [[0] * 72 for _ in range(3)]
        self._cal_bins_priority_el = priority
        self._send_next_cal_block_el(dst, axis_state, 0)

    def _send_next_cal_block_el(self, dst: int, axis_state: AxisState, idx: int) -> None:
        if not bool(getattr(self, "_cal_bins_inflight_el", False)):
            return
        try:
            dst = int(self.slave_el)
        except Exception:
            pass
        if idx >= len(self._CAL_STAGE_BLOCKS):
            if self._cal_bins_temp_cw_el and self._cal_bins_temp_ccw_el:
                publish_cal_bins_stages(
                    axis_state, self._cal_bins_temp_cw_el, self._cal_bins_temp_ccw_el
                )
            self._cal_bins_temp_cw_el = None
            self._cal_bins_temp_ccw_el = None
            self._cal_bins_inflight_el = False
            self._cal_bins_fetched_el = True
            if not self._live_bins_inflight_el:
                self._fetch_live_bins_el(dst, axis_state, "EL")
                self._last_live_bins_el = time.time()
            return
        stage, direction, start = self._CAL_STAGE_BLOCKS[idx]
        params = f"{stage};{direction};{start};12"
        line = build(self.master_id, dst, "GETCALBINS", params)
        ctrl = self
        temp_cw, temp_ccw = self._cal_bins_temp_cw_el, self._cal_bins_temp_ccw_el

        def on_done(tel: Optional[Telegram], err: Optional[str]):
            if tel:
                axis_state.last_rx_ts = time.time()
                axis_state.online = True
            if err:
                ctrl.log.write(
                    "WARN",
                    f"EL GETCALBINS Stage {stage} Block {idx + 1} fehlgeschlagen: {err}",
                )
            if tel and tel.params and temp_cw is not None and temp_ccw is not None:
                ctrl._merge_cal_ack_into_temp(
                    (tel.params or "").strip().split(";"),
                    temp_cw,
                    temp_ccw,
                    log_prefix="EL",
                    block_no=idx + 1,
                )
            ctrl._send_next_cal_block_el(dst, axis_state, idx + 1)

        prio = getattr(self, "_cal_bins_priority_el", 3)
        self._send_hw_request(
            HwRequest(
                line=line,
                expect_prefix="ACK_GETCALBINS",
                timeout_s=1.2,
                on_done=on_done,
                priority=prio,
                dont_disconnect_on_timeout=True,
            )
        )

    def _fetch_live_bins(
        self, dst: int, axis_state: AxisState, axis_name: str, priority: int = 3
    ) -> None:
        """LIVE-Bins sequentiell abfragen (1 Block → warten → nächster)."""
        if self._live_bins_inflight_az:
            return
        self._live_bins_inflight_az = True
        self._live_bins_received_az = 0
        self._live_bins_temp_cw = [0] * 72
        self._live_bins_temp_ccw = [0] * 72
        self._live_bins_priority_az = priority
        self._send_next_live_block(dst, axis_state, 0)

    def _send_next_live_block(self, dst: int, axis_state: AxisState, idx: int) -> None:
        if not bool(getattr(self, "_live_bins_inflight_az", False)):
            return
        try:
            dst = int(self.slave_az)
        except Exception:
            pass
        if idx >= len(self._CAL_LIVE_BLOCKS):
            # Alle 12 Blöcke empfangen: Temp in axis_state übernehmen (Langzeit / GETLIVEBINS)
            if self._live_bins_temp_cw and self._live_bins_temp_ccw:
                axis_state.live_bins_cw = list(self._live_bins_temp_cw)
                axis_state.live_bins_ccw = list(self._live_bins_temp_ccw)
            self._live_bins_temp_cw = None
            self._live_bins_temp_ccw = None
            self._live_bins_inflight_az = False
            return
        if idx > 0:
            time.sleep(self._LIVE_BINS_INTER_BLOCK_DELAY_S)
        direction, start = self._CAL_LIVE_BLOCKS[idx]
        params = f"{direction};{start};12"
        line = build(self.master_id, dst, "GETLIVEBINS", params)
        ctrl = self
        temp_cw, temp_ccw = self._live_bins_temp_cw, self._live_bins_temp_ccw

        def on_done(tel: Optional[Telegram], err: Optional[str]):
            if tel:
                axis_state.last_rx_ts = time.time()
                axis_state.online = True
            if err:
                ctrl.log.write("WARN", f"AZ GETLIVEBINS Block {idx + 1} fehlgeschlagen: {err}")
            if tel and tel.params and temp_cw is not None and temp_ccw is not None:
                parts = (tel.params or "").strip().split(";")
                if len(parts) >= 4:
                    dir_val = parse_int(parts[0])
                    start_val = parse_int(parts[1])
                    count_val = parse_int(parts[2])
                    if dir_val is not None and start_val is not None and count_val is not None:
                        bins = temp_cw if dir_val == 1 else temp_ccw
                        if bins and 0 <= start_val < 72 and 1 <= count_val <= 12:
                            ok_m, plausible = merge_strom_bin_block(bins, parts, start_val, count_val)
                            if not ok_m:
                                pass
                            elif not plausible:
                                ctrl.log.write(
                                    "WARN",
                                    f"AZ GETLIVEBINS Block {idx + 1}: verdächtige Nullen/Lücken, Rohwerte übernommen",
                                )
            ctrl._send_next_live_block(dst, axis_state, idx + 1)

        prio = getattr(self, "_live_bins_priority_az", 3)
        self._send_hw_request(
            HwRequest(
                line=line,
                expect_prefix="ACK_GETLIVEBINS",
                timeout_s=1.2,
                on_done=on_done,
                priority=prio,
                dont_disconnect_on_timeout=True,
            )
        )

    def _fetch_live_bins_el(
        self, dst: int, axis_state: AxisState, axis_name: str, priority: int = 3
    ) -> None:
        if self._live_bins_inflight_el:
            return
        self._live_bins_inflight_el = True
        self._live_bins_temp_cw_el = [0] * 72
        self._live_bins_temp_ccw_el = [0] * 72
        self._live_bins_priority_el = priority
        self._send_next_live_block_el(dst, axis_state, 0)

    def _send_next_live_block_el(self, dst: int, axis_state: AxisState, idx: int) -> None:
        if not bool(getattr(self, "_live_bins_inflight_el", False)):
            return
        try:
            dst = int(self.slave_el)
        except Exception:
            pass
        if idx >= len(self._CAL_LIVE_BLOCKS):
            if self._live_bins_temp_cw_el and self._live_bins_temp_ccw_el:
                axis_state.live_bins_cw = list(self._live_bins_temp_cw_el)
                axis_state.live_bins_ccw = list(self._live_bins_temp_ccw_el)
            self._live_bins_temp_cw_el = None
            self._live_bins_temp_ccw_el = None
            self._live_bins_inflight_el = False
            return
        if idx > 0:
            time.sleep(self._LIVE_BINS_INTER_BLOCK_DELAY_S)
        direction, start = self._CAL_LIVE_BLOCKS[idx]
        params = f"{direction};{start};12"
        line = build(self.master_id, dst, "GETLIVEBINS", params)
        ctrl = self
        temp_cw, temp_ccw = self._live_bins_temp_cw_el, self._live_bins_temp_ccw_el

        def on_done(tel: Optional[Telegram], err: Optional[str]):
            if tel:
                axis_state.last_rx_ts = time.time()
                axis_state.online = True
            if err:
                ctrl.log.write("WARN", f"EL GETLIVEBINS Block {idx + 1} fehlgeschlagen: {err}")
            if tel and tel.params and temp_cw is not None and temp_ccw is not None:
                parts = (tel.params or "").strip().split(";")
                if len(parts) >= 4:
                    dir_val = parse_int(parts[0])
                    start_val = parse_int(parts[1])
                    count_val = parse_int(parts[2])
                    if dir_val is not None and start_val is not None and count_val is not None:
                        bins = temp_cw if dir_val == 1 else temp_ccw
                        if bins and 0 <= start_val < 72 and 1 <= count_val <= 12:
                            ok_m, plausible = merge_strom_bin_block(bins, parts, start_val, count_val)
                            if not ok_m:
                                pass
                            elif not plausible:
                                ctrl.log.write(
                                    "WARN",
                                    f"EL GETLIVEBINS Block {idx + 1}: verdächtige Nullen/Lücken, Rohwerte übernommen",
                                )
            ctrl._send_next_live_block_el(dst, axis_state, idx + 1)

        prio = getattr(self, "_live_bins_priority_el", 3)
        self._send_hw_request(
            HwRequest(
                line=line,
                expect_prefix="ACK_GETLIVEBINS",
                timeout_s=1.2,
                on_done=on_done,
                priority=prio,
                dont_disconnect_on_timeout=True,
            )
        )

    def _fetch_acc_bins(
        self, dst: int, axis_state: AxisState, axis_name: str, priority: int = 3
    ) -> None:
        """ACC-Bins sequentiell abfragen (wie LIVE, schnelle aktuelle Last)."""
        if self._acc_bins_inflight_az:
            return
        self._acc_bins_inflight_az = True
        self._acc_bins_temp_cw = [0] * 72
        self._acc_bins_temp_ccw = [0] * 72
        self._acc_bins_block_mask_az = [False] * len(self._CAL_LIVE_BLOCKS)
        self._acc_bins_finalize_pending_az = False
        self._acc_bins_priority_az = priority
        self._send_next_acc_block(dst, axis_state, 0)

    def _send_next_acc_block(self, dst: int, axis_state: AxisState, idx: int) -> None:
        if not bool(getattr(self, "_acc_bins_inflight_az", False)):
            return
        try:
            dst = int(self.slave_az)
        except Exception:
            pass
        if time.time() < self._stats_cooldown_until:
            self._acc_bins_inflight_az = False
            self._acc_bins_temp_cw = None
            self._acc_bins_temp_ccw = None
            self._acc_bins_block_mask_az = None
            self._acc_bins_finalize_pending_az = False
            return
        if idx >= len(self._CAL_LIVE_BLOCKS):
            self._arm_acc_bins_finalize_az()
            return
        if not self._acc_bins_inflight_az:
            return
        if idx > 0:
            time.sleep(float(getattr(self, "_ACC_BINS_INTER_BLOCK_DELAY_S", 0.012) or 0.0))
        direction, start = self._CAL_LIVE_BLOCKS[idx]
        params = f"{direction};{start};12"
        line = build(self.master_id, dst, "GETACCBINS", params)
        ctrl = self
        temp_cw = self._acc_bins_temp_cw
        temp_ccw = self._acc_bins_temp_ccw
        mask = self._acc_bins_block_mask_az
        to = float(getattr(self, "_ACC_BINS_HW_TIMEOUT_S", 0.2) or 0.2)

        def on_done(tel: Optional[Telegram], err: Optional[str]):
            if not ctrl._acc_bins_inflight_az:
                return
            if tel:
                axis_state.last_rx_ts = time.time()
                axis_state.online = True
            # Timeout bricht die Runde nicht ab; verspätete ACKs werden per Async gemerged.
            block_ok = False
            if tel and tel.params and temp_cw is not None and temp_ccw is not None:
                parts = (tel.params or "").strip().split(";")
                if len(parts) >= 4:
                    dir_val = parse_int(parts[0])
                    start_val = parse_int(parts[1])
                    count_val = parse_int(parts[2])
                    if dir_val is not None and start_val is not None and count_val is not None:
                        bins = temp_cw if dir_val == 1 else temp_ccw
                        if bins and 0 <= start_val < 72 and 1 <= count_val <= 12:
                            ok_m, plausible = merge_strom_bin_block(bins, parts, start_val, count_val)
                            if ok_m:
                                block_ok = True
                                bi = ctrl._bins_block_idx_from_tel(tel)
                                if bi is None:
                                    bi = idx
                                if isinstance(mask, list) and 0 <= bi < len(mask):
                                    mask[bi] = True
                            elif not plausible:
                                ctrl.log.write(
                                    "WARN",
                                    f"AZ GETACCBINS Block {idx + 1}: verdächtige Nullen/Lücken, Rohwerte übernommen",
                                )
            if not err and not block_ok:
                ctrl.log.write(
                    "WARN",
                    f"AZ GETACCBINS Block {idx + 1}: unerwartete/leere Antwort (ohne Timeout)",
                )
            ctrl._send_next_acc_block(dst, axis_state, idx + 1)

        # Prio 6: hinter GETREF(2) / viele Polls — weniger „Überholen“ in der TX-Queue während der Kette.
        prio = 6
        self._acc_bins_last_tx_ts_az = time.time()
        self._send_hw_request(
            HwRequest(
                line=line,
                expect_prefix="ACK_GETACCBINS",
                timeout_s=to,
                on_done=on_done,
                priority=prio,
                dont_disconnect_on_timeout=True,
            )
        )

    def _fetch_acc_bins_el(
        self, dst: int, axis_state: AxisState, axis_name: str, priority: int = 3
    ) -> None:
        if self._acc_bins_inflight_el:
            return
        self._acc_bins_inflight_el = True
        self._acc_bins_temp_cw_el = [0] * 72
        self._acc_bins_temp_ccw_el = [0] * 72
        self._acc_bins_block_mask_el = [False] * len(self._CAL_LIVE_BLOCKS)
        self._acc_bins_finalize_pending_el = False
        self._acc_bins_priority_el = priority
        self._send_next_acc_block_el(dst, axis_state, 0)

    def _send_next_acc_block_el(self, dst: int, axis_state: AxisState, idx: int) -> None:
        if not bool(getattr(self, "_acc_bins_inflight_el", False)):
            return
        try:
            dst = int(self.slave_el)
        except Exception:
            pass
        if time.time() < self._stats_cooldown_until:
            self._acc_bins_inflight_el = False
            self._acc_bins_temp_cw_el = None
            self._acc_bins_temp_ccw_el = None
            self._acc_bins_block_mask_el = None
            self._acc_bins_finalize_pending_el = False
            return
        if idx >= len(self._CAL_LIVE_BLOCKS):
            self._arm_acc_bins_finalize_el()
            return
        if not self._acc_bins_inflight_el:
            return
        if idx > 0:
            time.sleep(float(getattr(self, "_ACC_BINS_INTER_BLOCK_DELAY_S", 0.012) or 0.0))
        direction, start = self._CAL_LIVE_BLOCKS[idx]
        params = f"{direction};{start};12"
        line = build(self.master_id, dst, "GETACCBINS", params)
        ctrl = self
        temp_cw, temp_ccw = self._acc_bins_temp_cw_el, self._acc_bins_temp_ccw_el
        mask = self._acc_bins_block_mask_el
        to = float(getattr(self, "_ACC_BINS_HW_TIMEOUT_S", 0.2) or 0.2)

        def on_done(tel: Optional[Telegram], err: Optional[str]):
            if not ctrl._acc_bins_inflight_el:
                return
            if tel:
                axis_state.last_rx_ts = time.time()
                axis_state.online = True
            block_ok = False
            if tel and tel.params and temp_cw is not None and temp_ccw is not None:
                parts = (tel.params or "").strip().split(";")
                if len(parts) >= 4:
                    dir_val = parse_int(parts[0])
                    start_val = parse_int(parts[1])
                    count_val = parse_int(parts[2])
                    if dir_val is not None and start_val is not None and count_val is not None:
                        bins = temp_cw if dir_val == 1 else temp_ccw
                        if bins and 0 <= start_val < 72 and 1 <= count_val <= 12:
                            ok_m, plausible = merge_strom_bin_block(bins, parts, start_val, count_val)
                            if ok_m:
                                block_ok = True
                                bi = ctrl._bins_block_idx_from_tel(tel)
                                if bi is None:
                                    bi = idx
                                if isinstance(mask, list) and 0 <= bi < len(mask):
                                    mask[bi] = True
                            elif not plausible:
                                ctrl.log.write(
                                    "WARN",
                                    f"EL GETACCBINS Block {idx + 1}: verdächtige Nullen/Lücken, Rohwerte übernommen",
                                )
            if not err and not block_ok:
                ctrl.log.write(
                    "WARN",
                    f"EL GETACCBINS Block {idx + 1}: unerwartete/leere Antwort (ohne Timeout)",
                )
            ctrl._send_next_acc_block_el(dst, axis_state, idx + 1)

        prio = 6
        self._acc_bins_last_tx_ts_el = time.time()
        self._send_hw_request(
            HwRequest(
                line=line,
                expect_prefix="ACK_GETACCBINS",
                timeout_s=to,
                on_done=on_done,
                priority=prio,
                dont_disconnect_on_timeout=True,
            )
        )

