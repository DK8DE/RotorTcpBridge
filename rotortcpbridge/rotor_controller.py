"""RS485-Rotor-Controller: Kommandos, UI, Referenz; Polling/Async in Mixins."""

from __future__ import annotations

import time
from typing import Callable, Optional

from .angle_utils import (
    antenna_dipole_enabled,
    az_d10_equivalent_position,
    az_max_d10_from_axis,
    az_pos_deg_from_d10,
    current_rotor_az_deg,
    deg_to_d10,
    pick_nearest_az_deg,
    raw_rotor_az_deg_from_axis,
    resolve_external_az_d10,
    rotor_az_for_display_bearing,
    shortest_delta_deg,
    wrap_deg,
)
from .rotor_parse_utils import parse_setposcc_params, parse_setposdg_params
from .rs485_protocol import BROADCAST_DST, build, Telegram
from .hardware_client import HardwareClient, HwRequest
from .rotor_model import AxisState
from .rotor_controller_async import RotorControllerAsyncMixin
from .rotor_controller_polling import RotorControllerPollingMixin

# sync_ui_command_response: Firmware-NAK (Checksumme ok) — nicht mit Timeout (None) verwechseln
SYNC_UI_NAK_PREFIX = "__NAK__:"

# Nach SETPOSDG: SETPOSCC vom Encoder nicht sofort anwenden (Reihenfolge auf dem Bus).
_SETPOSCC_SUPPRESS_S = 0.6

# Kürzerer Weg: widersprüchliche Folgebefehle (z. B. 370° dann 360° von PstRotator) kurz ignorieren.
_SHORTEST_TARGET_LOCK_S = 3.0

# SETPOSCC vom Bus: Idle-Polling (inkl. GETPOSDG) aussetzen — nach jedem CC mindestens diese Zeit.
_CC_IDLE_DEFER_S = 1.0

# SETPOSCC-Strom (Encoder-Drehen): Bridge-Polling komplett pausieren, bis ein SETPOSDG kommt.
# Sicherheitsnetz: bleibt kein SETPOSDG aus, wird nach diesem Fenster ohne neues CC wieder gepollt.
_CC_POLL_HOLD_MAX_S = 2.0

# Nach SETPOSDG (Bridge oder Mitschnitt fremder Master): kurz nur Positions-/Fehler-Polling,
# damit kein GETANEMO/GETWARN/… den Bus mit dem Rotor kreuzt. Deckt auch schnelle Hotkey-Bursts
# (mehrere SETPOSDG hintereinander) ab; Idle-Zusatzabfragen werden solange wie bei Fahrt pausiert.
# Nach SETPOSDG: Idle/ACC/Display-Last vom Bus fernhalten, bis Ziel erkennbar oder Timeout.
_SETPOSDG_POLL_GRACE_S = 8.0

# Anderer Master pollt denselben Rotor: eigenes GETPOSDG/Idle pausieren (Anti-Ruckeln).
_FOREIGN_POLL_HOLD_S = 1.5
# Fremde Fahrt übernommen: ohne frische ACKs wieder selbst pollen (Fallback).
_FOREIGN_FOLLOW_STALE_S = 8.0

# Nach Profilwechsel: keine SETPOSDG, bis die wichtigen Rotor-Daten einmal gelesen sind
# (sonst Deadman, weil GETPOSDG hinter dem Bootstrap-Burst hängt).
_DRIVE_SYNC_TIMEOUT_S = 20.0


class RotorController(RotorControllerPollingMixin, RotorControllerAsyncMixin):
    """Fachlogik: übersetzt SPID-Kommandos in RS485-Befehle + Polling + Status.

    Fixes:
    - optionales Deaktivieren der zweiten Achse (z.B. nur Slave 20 vorhanden)
    - UI-Kommandos bekommen hohe Priorität, damit Buttons sofort senden
    """

    def __init__(
        self,
        hw: HardwareClient,
        master_id: int,
        slave_az: int,
        slave_el: int,
        log,
        enable_az: bool = True,
        enable_el: bool = True,
        setposcc_ignore_src_master_ids: Optional[list[int]] = None,
        # controller_hw.cont_id: nur SETPOSCC mit dieser Bus-SRC (z. B. 2→1 an Bridge) ins UI
        setposcc_controller_src_id: int = 0,
    ):
        self.hw = hw
        self.el_hw: Optional[HardwareClient] = None  # zweiter TCP-Link bei getrennter EL-IP
        self.ctrl_hw: Optional[HardwareClient] = None
        self.usb_remote: bool = False
        self._controller_cont_id: int = 0
        try:
            self._controller_cont_id = max(0, min(254, int(setposcc_controller_src_id)))
        except Exception:
            self._controller_cont_id = 0
        self.log = log
        self.master_id = master_id
        # SETPOSCC vom Bus: diese Master-IDs nicht ins UI übernehmen (z. B. [2] bei Stör-Telegrammen)
        self.setposcc_ignore_src_master_ids = self._normalize_master_id_list(
            setposcc_ignore_src_master_ids
        )
        try:
            self.setposcc_controller_src_id = max(
                0, min(254, int(setposcc_controller_src_id))
            )
        except Exception:
            self.setposcc_controller_src_id = 0
        self.slave_az = slave_az
        self.slave_el = slave_el
        self.enable_az = bool(enable_az)
        self.enable_el = bool(enable_el)

        self.az = AxisState(position_wrap_360=True)
        self.el = AxisState(position_wrap_360=False)
        self._idle_poll_defer_until: float = 0.0
        # Nur Idle-Zusatzpolls (nicht GETPOSDG) — sync_ui_command_response / UI-Bus
        self._ui_cmd_idle_defer_until: float = 0.0
        self._setposcc_poll_hold: bool = False
        self._setposcc_hold_until: float = 0.0
        self._setposdg_poll_grace_until_ts: float = 0.0
        # Anderer Master am Bus (beliebige ID): wir pausieren unser Polling und laufen mit.
        self._foreign_poll_seen_until: float = 0.0

        self._last_poll = 0.0
        self._last_warn = 0.0
        self._last_tel = 0.0
        self._last_wind = 0.0
        self._last_pwm = 0.0
        self._last_minpwm = 0.0
        self._last_ref_idle = 0.0
        self._last_ref_active_az = 0.0
        self._last_ref_active_el = 0.0
        self._last_wind_dir = 0.0
        self._last_wind_beaufort = 0.0
        self._wind_beaufort_due_ts = 0.0
        self._wind_speed_inflight = False
        self._wind_speed_sent_ts = 0.0
        self._wind_dir_inflight = False
        self._wind_dir_sent_ts = 0.0
        self._wind_beaufort_inflight = False
        self._wind_beaufort_sent_ts = 0.0
        # Kalibrier-Bins: GETCALSTATE -> wenn DONE, GETCALBINS fetchen
        self._last_cal_state_az: float = 0.0
        self._cal_bins_inflight_az: bool = False
        self._cal_bins_fetched_az: bool = False
        self._cal_bins_received_az: int = 0  # Zähler für 12 Blöcke
        # Live-Bins: GETLIVEBINS alle 30s im Idle (seltener = stabilere Anzeige)
        self._last_live_bins_az: float = 0.0
        self._live_bins_inflight_az: bool = False
        self._live_bins_received_az: int = 0
        # Temp-Buffer während Fetch (nicht in axis_state schreiben bis vollständig)
        self._cal_bins_temp_cw: Optional[list] = None
        self._cal_bins_temp_ccw: Optional[list] = None
        self._live_bins_temp_cw: Optional[list] = None
        self._live_bins_temp_ccw: Optional[list] = None
        # ACC-Bins (GETACCBINS): schnelle aktuelle Last; Abruf siehe tick_polling / request_immediate_stats
        self._last_acc_bins_az: float = 0.0
        self._acc_bins_inflight_az: bool = False
        self._acc_bins_temp_cw: Optional[list] = None
        self._acc_bins_temp_ccw: Optional[list] = None
        self._acc_bins_block_mask_az: Optional[list[bool]] = None
        self._acc_bins_last_tx_ts_az: float = 0.0
        self._acc_bins_finalize_pending_az: bool = False
        self._acc_bins_finalize_until_az: float = 0.0
        # EL: gleiche Statistik wie AZ
        self._last_cal_state_el: float = 0.0
        self._cal_bins_inflight_el: bool = False
        self._cal_bins_fetched_el: bool = False
        self._cal_bins_temp_cw_el: Optional[list] = None
        self._cal_bins_temp_ccw_el: Optional[list] = None
        self._last_live_bins_el: float = 0.0
        self._live_bins_inflight_el: bool = False
        self._live_bins_temp_cw_el: Optional[list] = None
        self._live_bins_temp_ccw_el: Optional[list] = None
        self._last_acc_bins_el: float = 0.0
        self._acc_bins_inflight_el: bool = False
        self._acc_bins_temp_cw_el: Optional[list] = None
        self._acc_bins_temp_ccw_el: Optional[list] = None
        self._acc_bins_block_mask_el: Optional[list[bool]] = None
        self._acc_bins_last_tx_ts_el: float = 0.0
        self._acc_bins_finalize_pending_el: bool = False
        self._acc_bins_finalize_until_el: float = 0.0
        # Statistik-Fenster offen: nur dann CAL/LIVE/ACC pollen (Bus entlasten)
        self._statistics_window_open: bool = False
        # Einstellungen offen (Flag; Polling nicht umstellen — Deadman)
        self._settings_window_open: bool = False
        # Einstellungen → Tab Stromwerte: CAL-Status + GETCALBINS (kein ACC)
        self._settings_strom_tab_open: bool = False
        # Inklinometer-Config offen: GETINCDG live, Idle-Bus (TEMP/WARN/Wind/…) pausieren
        self._inclinometer_window_open: bool = False
        # Mindestens eine erfolgreiche GETINC*-Antwort gesehen (auch wenn AZ-GETENCTYPE ≠ 4)
        self._inclinometer_present: bool = False
        # EL ohne Inklinometer: GETINCSHKER-NAK → Idle-Probe abschalten
        self._inc_shker_absent_el: bool = False
        self._inc_shker_absent_az: bool = False
        self._last_inc_shker: float = 0.0
        # Encoder-Typ der EL-Achse (GETENCTYPE am EL-Slave); unabhängig von AZ
        self.encoder_type_el: Optional[int] = None
        self.encoder_type_el_known: bool = False
        # Kompass-Fenster offen (Anzeige); Strom-Bins nur wenn Heatmap „strom“ aktiv (siehe set_compass_strom_heatmap_active)
        self._compass_window_open: bool = False
        self._compass_open_sources: set[str] = set()
        self._compass_strom_heatmap_az: bool = False
        self._compass_strom_heatmap_el: bool = False
        # Kurzer Cooldown nach SETPOSDG: laufende GETACCBINS-Kette abbrechen, Bus kurz frei.
        self._stats_cooldown_until: float = 0.0
        # GETACCBINS: Kompass-Stromring — einmal vollständig, danach nur nach Bewegung (SETPOSDG).
        self._acc_bins_compass_initial_az: bool = False
        self._acc_bins_compass_initial_el: bool = False
        self._acc_bins_compass_arm_after_move_az: bool = False
        self._acc_bins_compass_arm_after_move_el: bool = False
        # Statistik/Einstellungen: einmal vollständig, danach nur nach SETPOSDG erneut.
        self._acc_bins_stats_initial_az: bool = False
        self._acc_bins_stats_initial_el: bool = False
        self._acc_bins_stats_arm_after_setpos_az: bool = False
        self._acc_bins_stats_arm_after_setpos_el: bool = False
        # Kompass-Manual-Eingabe: PST-SET für 10s ignorieren, damit nicht überschrieben wird
        self._compass_manual_az_ts: float = 0.0
        self._compass_manual_el_ts: float = 0.0
        # Letzter JOG-NAK (Grund, Zeitstempel) und Log-Drosselung
        self._jog_last_nak: Optional[tuple[str, float]] = None
        self._jog_nak_log_ts: float = 0.0
        # Dipol: angezeigte Soll-Peilung (≠ Rotor+Versatz bei Gegenkeule); von Kompass/Shortcuts gesetzt.
        self.az_dipole_display_bearing: Optional[float] = None
        # Dipol: zuletzt angefahrene Rotorstellung (Keulen-Kontinuität bei Hotkeys).
        self.az_dipole_last_rotor_az: Optional[float] = None
        # Callback: wird nach jedem erfolgreichen SETANTOFF-ACK aufgerufen (z.B. Kompassfenster-Refresh)
        self.on_antenna_offsets_changed: Optional[Callable[[], None]] = None
        self.on_antenna_angles_changed: Optional[Callable[[], None]] = None
        self.on_antenna_dipoles_changed: Optional[Callable[[], None]] = None
        self.on_antenna_names_changed: Optional[Callable[[], None]] = None
        self.on_encoder_type_changed: Optional[Callable[[], None]] = None
        self.on_endstc_changed: Optional[Callable[[], None]] = None
        self.on_az_max_deg_changed: Optional[Callable[[], None]] = None
        # GETENCTYPE (1=Motor, 2=Ring, 3=Absolut R&S, 4=Inklinometer) — einmal pro Verbindung
        self.encoder_type: Optional[int] = None
        self.encoder_type_known: bool = False
        self._encoder_type_requested: bool = False
        # GETENDSTC je Achse — einmal pro Verbindung (Homing nur bei Endschaltern)
        self._endstc_requested: bool = False
        self._max_deg_requested: bool = False
        self._arrtol_requested: bool = False
        self._home_pos_requested: bool = False
        # Parken wartet auf GETHOMEPOS, falls Cache noch leer
        self._park_pending_az: bool = False
        self._park_pending_el: bool = False
        # GETROTORTYPE am EL-Slave (2=EL 90°, 3=EL 180°) — Grafik/Clamp
        self.on_rotor_type_changed: Optional[Callable[[], None]] = None
        self.el_rotor_type: Optional[int] = None
        self.el_rotor_type_known: bool = False
        self._el_rotor_type_requested: bool = False
        # Weitere Reads passieren explizit in den Einstellungen.
        self._antenna_bootstrap_requested: bool = False
        # GETASELECT am AZ-Rotor einmal pro Verbindung → UI an NVS-Auswahl
        self._antenna_selection_bootstrap_requested: bool = False
        self._aselect_known: bool = False
        self._max_deg_known: bool = False
        self._drive_sync_hold: bool = False
        self._drive_sync_since_ts: float = 0.0
        self._drive_sync_block_logged: bool = False
        # SETASELECT (AZ-Slave oder Bus-Mitschnitt): arg = Antenne 1–3
        self.on_setaselect_from_bus: Optional[Callable[[int], None]] = None
        # ACK_GETASELECT (Connect-Sync vom AZ): nur UI/Config, kein Nachdrehen
        self.on_aselect_query_result: Optional[Callable[[int], None]] = None
        # Callback: wird aufgerufen, wenn SETREF kein ACK erhält (Timeout/NAK). arg=Achsname "AZ"/"EL".
        # Wichtig: wird aus einem Hintergrund-Thread aufgerufen → UI muss QTimer.singleShot nutzen.
        self.on_ref_start_failed: Optional[Callable[[str], None]] = None

        # Windsensor-Feature-Flag aus GETWINDENABLE (0/1). Off bis Antwort vorliegt.
        self.wind_enabled: bool = False
        self.wind_enabled_known: bool = False
        self._wind_enable_inflight: bool = False
        self._wind_enable_sent_ts: float = 0.0
        self._hw_prev_connected: bool = False
        self._startup_burst_until: float = 0.0
        # Nach Connect: erst Main-GUI (AZ→EL), danach Antennen/Config-Bootstrap
        self._startup_secondary_due_ts: float = 0.0
        self._last_wind_enable_poll: float = 0.0
        # Polling-Intervalle (ms):
        # Fahrt  : nur GETPOSDG (Fehler kommen per Broadcast ERR / ACK_ERR, kein GETERR-Poll)
        # Idle   : alle weiteren Abfragen mit unterschiedlichem Takt
        self._cfg_poll = {
            "pos_fast": 200,  # 5 Hz  (Fahrt; weniger Buslast, oft stabiler)
            "pos_slow": 10000,  # 10 s   (Idle)
            "warn": 10000,  # 10 s   (nur Idle)
            "pwm": 10000,  # 10 s   (nur Idle)
            "minpwm": 10000,  # 10 s   (nur Idle, ändert sich kaum)
            "telemetry": 10000,  # 10 s   (nur Idle: GETTEMPA/GETTEMPM)
            "ref": 300,  # 300 ms (Referenzfahrt: schnell)
            "ref_idle": 5000,  # 5 s    (Idle: Referenzstatus)
            "windenable": 10000,  # 10 s   (Idle: Sensor angesteckt/abgesteckt)
            "offline_timeout": 2000,
        }

        # Async telegram handler
        self.hw.on_async_telegram = self._on_async_tel
        try:
            self.hw.set_expected_response_dst(int(self.master_id))
        except Exception:
            pass

    def set_el_link(self, hw: Optional[HardwareClient]) -> None:
        """Zweiter HardwareClient für EL bei getrennter TCP/UDP-IP."""
        prev = getattr(self, "el_hw", None)
        if prev is not None and prev is not hw:
            try:
                prev.on_async_telegram = None
            except Exception:
                pass
        self.el_hw = hw
        if hw is None:
            return
        try:
            hw.on_async_telegram = self._on_async_tel
        except Exception:
            pass
        try:
            hw.set_expected_response_dst(int(self.master_id))
        except Exception:
            pass

    def _dst_from_hw_line(self, line: str) -> int:
        try:
            from .rs485_protocol import parse as _parse

            t = _parse(str(line or ""))
            if t is not None:
                return int(t.dst)
        except Exception:
            pass
        return int(self.slave_az)

    def _send_hw_request(self, req: HwRequest) -> None:
        """Request an den passenden Link (AZ/EL/Controller) routen."""
        dst = self._dst_from_hw_line(getattr(req, "line", "") or "")
        self._hw_for_dst(dst).send_request(req)

    def _send_hw_line_fire_and_forget(self, line: str) -> None:
        dst = self._dst_from_hw_line(line)
        hw = self._hw_for_dst(dst)
        hw.send_line_fire_and_forget(line)
        # Dual-IP: Bus-Broadcasts auch auf den zweiten Link
        el = getattr(self, "el_hw", None)
        if (
            el is not None
            and el is not hw
            and dst == int(BROADCAST_DST)
            and not (self.usb_remote and self.ctrl_hw is not None)
        ):
            try:
                el.send_line_fire_and_forget(line)
            except Exception:
                pass

    @staticmethod
    def _normalize_master_id_list(ids: Optional[list]) -> list[int]:
        if not ids:
            return []
        out: list[int] = []
        for x in ids:
            try:
                out.append(int(x))
            except Exception:
                pass
        return out

    def update_ids(
        self,
        master_id: int,
        slave_az: int,
        slave_el: int,
        enable_az: bool = True,
        enable_el: bool = True,
    ):
        # Abgeschaltete Achse nie auf dieselbe ID wie die aktive legen (Antworten würden
        # sonst der falschen Achse zugeordnet).
        from .app_config import dedupe_disabled_axis_id

        _rb = {
            "slave_az": slave_az,
            "slave_el": slave_el,
            "enable_az": enable_az,
            "enable_el": enable_el,
        }
        if dedupe_disabled_axis_id(_rb):
            slave_az, slave_el = int(_rb["slave_az"]), int(_rb["slave_el"])
        ids_changed = (
            int(self.master_id) != int(master_id)
            or int(self.slave_az) != int(slave_az)
            or int(self.slave_el) != int(slave_el)
        )
        self.master_id = master_id
        self.slave_az = slave_az
        self.slave_el = slave_el
        self.enable_az = bool(enable_az)
        self.enable_el = bool(enable_el)
        try:
            self.hw.set_expected_response_dst(int(self.master_id))
        except Exception:
            pass
        try:
            el_hw = getattr(self, "el_hw", None)
            if el_hw is not None:
                el_hw.set_expected_response_dst(int(self.master_id))
        except Exception:
            pass
        try:
            if self.ctrl_hw is not None:
                self.ctrl_hw.set_expected_response_dst(int(self.master_id))
        except Exception:
            pass
        if ids_changed:
            try:
                self.reset_statistics_bins_for_rotor_change()
            except Exception:
                pass

    def set_controller_cont_id(self, cont_id: int) -> None:
        try:
            self._controller_cont_id = max(0, min(254, int(cont_id)))
            self.setposcc_controller_src_id = int(self._controller_cont_id)
        except Exception:
            pass

    def set_controller_link(self, hw: Optional[HardwareClient], enabled: bool) -> None:
        """USB-Link zum Display-Controller und Routing-Flag."""
        self.ctrl_hw = hw
        self.usb_remote = bool(enabled) and hw is not None
        try:
            if self.ctrl_hw is not None:
                self.ctrl_hw.set_expected_response_dst(int(self.master_id))
        except Exception:
            pass

    def _hw_for_dst(self, dst: int) -> HardwareClient:
        """Link-Routing: Remote-USB für Controller; Dual-IP → EL an el_hw."""
        try:
            d = int(dst)
        except Exception:
            return self.hw
        if (
            self.usb_remote
            and self.ctrl_hw is not None
            and (
                d == int(self._controller_cont_id)
                or d == int(BROADCAST_DST)
            )
        ):
            return self.ctrl_hw
        el = getattr(self, "el_hw", None)
        if el is not None and self.enable_el:
            try:
                if d == int(self.slave_el):
                    return el
            except Exception:
                pass
        return self.hw

    def on_controller_link_telegram(self, tel: Telegram) -> None:
        """Telegramm vom Display-USB (Proxy): lokale UI-State für Fahrbefehle übernehmen.

        Remote-USB: der Controller ist *nicht* Bus-Master — die Bridge muss selbst pollen.
        Deshalb kein ``note_foreign_master_activity`` (das würde GETPOSDG stoppen).
        """
        if tel is None:
            return
        try:
            cmd_u = str(tel.cmd or "").strip().upper()
        except Exception:
            return
        if cmd_u not in (
            "SETPOSDG",
            "SETPOSCC",
            "STOP",
            "NSTOP",
            "SETREF",
            "SETASELECT",
        ):
            return
        try:
            dst = int(tel.dst)
            cmd_u = str(tel.cmd or "").strip().upper()
            params = str(tel.params or "")
            axis_dst = self._axis_dst_for_ui_command(dst, cmd_u, params)
            if axis_dst is None:
                return
            self._apply_local_state_for_ui_command(
                int(axis_dst),
                cmd_u,
                params,
                from_bus_sniff=True,
                bus_src=int(tel.src) if tel.src is not None else None,
            )
        except Exception:
            pass
        if cmd_u == "SETPOSDG":
            try:
                # Kein Fremd-Master-Yield: Bridge bleibt Soft-Master auf dem Rotor-COM.
                self.clear_foreign_master_follow()
            except Exception:
                pass
            try:
                self.note_setposdg_poll_restrict()
            except Exception:
                pass
            # Falls DST nicht zu slave_az/el passte: trotzdem Moving + Ziel setzen.
            try:
                axis_dst = self._axis_dst_for_ui_command(
                    int(tel.dst), "SETPOSDG", str(tel.params or "")
                )
                ax = None
                if axis_dst == int(self.slave_az):
                    ax = self.az
                elif axis_dst == int(self.slave_el):
                    ax = self.el
                if ax is not None:
                    ax.moving = True
                    ax.last_motion_ts = time.time()
                    ax.external_panel_move_active = True
                    ax.pos_poll_inflight = False
                    ax.pos_poll_next_due_ts = 0.0
            except Exception:
                pass
            # Sofort GETPOSDG — sonst Rotor-Deadman (ERR:10) weil nach SETPOSDG niemand pollt.
            try:
                now = time.time()
                axis_dst = self._axis_dst_for_ui_command(
                    int(tel.dst), "SETPOSDG", str(tel.params or "")
                )
                if axis_dst == int(self.slave_az) and self.enable_az:
                    self._poll_pos(
                        self.slave_az,
                        self.az,
                        "AZ",
                        now,
                        expected_period_s=0.05,
                        high_priority=True,
                    )
                elif axis_dst == int(self.slave_el) and self.enable_el:
                    self._poll_pos(
                        self.slave_el,
                        self.el,
                        "EL",
                        now,
                        expected_period_s=0.05,
                        high_priority=True,
                    )
            except Exception:
                pass
        elif cmd_u == "SETPOSCC":
            try:
                self.note_setposcc_bus_activity()
            except Exception:
                pass
        elif cmd_u in ("STOP", "NSTOP"):
            try:
                self.clear_foreign_master_follow()
            except Exception:
                pass

    def reset_bus_discovery_state(self) -> None:
        """Nach Profilwechsel: Encoder-/Rotor-/Antennen-Caches und Bootstrap-Flags zurücksetzen."""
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
        self._max_deg_known = False
        self._arrtol_requested = False
        self._home_pos_requested = False
        self._park_pending_az = False
        self._park_pending_el = False
        self.el_rotor_type = None
        self.el_rotor_type_known = False
        self._el_rotor_type_requested = False
        self._antenna_bootstrap_requested = False
        self._antenna_selection_bootstrap_requested = False
        self._aselect_known = False
        self.wind_enabled = False
        self.wind_enabled_known = False
        try:
            self.az.dgcal_d10 = None
            self.el.dgcal_d10 = None
            self.az.arrtol_deg = None
            self.el.arrtol_deg = None
            self.az.endstc = None
            self.az.endstc_known = False
            self.el.endstc = None
            self.el.endstc_known = False
            self._dgcal_last_req = {}
        except Exception:
            pass
        try:
            self.az.antoff1 = None
            self.az.antoff2 = None
            self.az.antoff3 = None
            self.az.angle1 = None
            self.az.angle2 = None
            self.az.angle3 = None
            self.az.antdp1 = None
            self.az.antdp2 = None
            self.az.antdp3 = None
            self.az.antname1 = None
            self.az.antname2 = None
            self.az.antname3 = None
            self.az.mast_height_m = None
        except Exception:
            pass
        try:
            self.az.pos_max_d10 = 3600
            self.az.position_wrap_360 = True
            self.az.home_pos_d10 = None
        except Exception:
            pass
        try:
            self.el.pos_max_d10 = 3600
            self.el.home_pos_d10 = None
        except Exception:
            pass
        for ax in (self.az, self.el):
            try:
                ax.referenced = False
                ax.ref_status_known = False
                ax.moving = False
                ax.getmove_supported = None
                ax.online = False
                ax.last_rx_ts = 0.0
                ax._last_sample_ts = 0.0
                ax.pos_poll_last_ack_ts = 0.0
                ax.last_set_sent_target_d10 = None
                ax.last_set_sent_ts = 0.0
                ax.external_panel_move_active = False
            except Exception:
                pass
        try:
            self.begin_drive_sync_hold()
        except Exception:
            pass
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
        try:
            self.reset_statistics_bins_for_rotor_change()
        except Exception:
            pass

    def begin_drive_sync_hold(self) -> None:
        """Steuerung sperren, bis die wichtigen Daten des neuen Rotors gelesen sind."""
        self._drive_sync_hold = True
        self._drive_sync_since_ts = time.time()
        self._drive_sync_block_logged = False
        try:
            self.log.write("INFO", "Steuerung gesperrt: Profildaten werden gelesen")
        except Exception:
            pass

    def _release_drive_sync_hold(self, reason: str) -> None:
        if not bool(getattr(self, "_drive_sync_hold", False)):
            return
        self._drive_sync_hold = False
        self._drive_sync_block_logged = False
        try:
            if reason == "timeout":
                self.log.write(
                    "WARN",
                    "Steuerung wieder frei (Timeout): nicht alle Profildaten gelesen",
                )
            else:
                self.log.write("INFO", "Steuerung frei: Rotor-Daten übernommen")
        except Exception:
            pass

    def _axis_pos_known_since_sync(self, axis_state: AxisState) -> bool:
        try:
            since = float(getattr(self, "_drive_sync_since_ts", 0.0) or 0.0)
            sample_ts = float(getattr(axis_state, "_last_sample_ts", 0.0) or 0.0)
            ack_ts = float(getattr(axis_state, "pos_poll_last_ack_ts", 0.0) or 0.0)
            return (sample_ts >= since > 0.0) or (ack_ts >= since > 0.0)
        except Exception:
            return False

    def _drive_sync_requirements_met(self) -> bool:
        try:
            if not bool(self.hw.is_connected()):
                return False
        except Exception:
            return False
        if self.enable_az:
            if not bool(getattr(self, "encoder_type_known", False)):
                return False
            if not bool(getattr(self, "_max_deg_known", False)):
                return False
            if not bool(getattr(self, "_aselect_known", False)):
                return False
            if any(getattr(self.az, f"antoff{i}", None) is None for i in (1, 2, 3)):
                return False
            if not self._axis_pos_known_since_sync(self.az):
                return False
            if not (
                bool(getattr(self.az, "ref_status_known", False))
                or self.abs_encoder_no_homing_for_axis("AZ")
            ):
                return False
        if self.enable_el:
            if not bool(getattr(self, "el_rotor_type_known", False)):
                return False
            if not self._axis_pos_known_since_sync(self.el):
                return False
            if not (
                bool(getattr(self.el, "ref_status_known", False))
                or self.abs_encoder_no_homing_for_axis("EL")
            ):
                return False
        return True

    def drive_ready(self) -> bool:
        """True wenn Fahren erlaubt ist (kein Profil-Sync oder Daten vollständig / Timeout)."""
        if not bool(getattr(self, "_drive_sync_hold", False)):
            return True
        now = time.time()
        try:
            since = float(getattr(self, "_drive_sync_since_ts", 0.0) or 0.0)
        except Exception:
            since = 0.0
        if since > 0.0 and (now - since) >= float(_DRIVE_SYNC_TIMEOUT_S):
            self._release_drive_sync_hold("timeout")
            return True
        if self._drive_sync_requirements_met():
            self._release_drive_sync_hold("ready")
            return True
        return False

    def drive_sync_hold_active(self) -> bool:
        return not self.drive_ready()

    # --- Korrekturwinkel (GETDGCAL / SETDGCAL) --------------------------------

    _DGCAL_REQ_MIN_S = 3.0

    def _dgcal_axis(self, axis: str):
        is_el = str(axis).strip().lower() == "el"
        ax = self.el if is_el else self.az
        enabled = bool(self.enable_el if is_el else self.enable_az)
        dst = int(self.slave_el if is_el else self.slave_az)
        return ax, enabled, dst

    def request_dgcal(self, axis: str = "az", *, force: bool = False) -> None:
        """GETDGCAL asynchron lesen → ``axis.dgcal_d10`` (gedrosselt, ohne GUI-Abhängigkeit)."""
        ax, enabled, dst = self._dgcal_axis(axis)
        if not enabled:
            return
        now = time.time()
        last = getattr(self, "_dgcal_last_req", None)
        if last is None:
            last = self._dgcal_last_req = {}
        key = "el" if ax is self.el else "az"
        if (not force) and (now - float(last.get(key, 0.0))) < self._DGCAL_REQ_MIN_S:
            return
        last[key] = now

        def done(tel, err):
            if err or tel is None:
                return
            if not str(getattr(tel, "cmd", "") or "").upper().startswith("ACK_GETDGCAL"):
                return
            try:
                raw = str(getattr(tel, "params", "") or "").strip().split(";")[0].replace(",", ".")
                ax.dgcal_d10 = int(round(float(raw) * 10.0))
            except Exception:
                pass

        try:
            self.send_ui_command(
                dst,
                "GETDGCAL",
                "0",
                expect_prefix="ACK_GETDGCAL",
                timeout_s=1.2,
                # Nicht vor Main-GUI-Temperaturen/PWM (Startup)
                priority=5,
                on_done=done,
                apply_local_state=False,
            )
        except Exception:
            pass

    def set_dgcal(self, axis: str, deg: float) -> None:
        """SETDGCAL asynchron senden; bei ACK Wert übernehmen und neu lesen."""
        ax, enabled, dst = self._dgcal_axis(axis)
        if not enabled:
            return
        txt = f"{float(deg):.1f}".rstrip("0").rstrip(".")
        if not txt or txt == "-0":
            txt = "0"
        wire = txt.replace(".", ",")

        def done(tel, err):
            ok = (
                err is None
                and tel is not None
                and str(getattr(tel, "cmd", "") or "").upper().startswith("ACK_SETDGCAL")
            )
            if not ok:
                return
            try:
                ax.dgcal_d10 = int(round(float(deg) * 10.0))
            except Exception:
                pass
            self.request_dgcal(axis, force=True)
            try:
                self.request_immediate_pos()
            except Exception:
                pass

        try:
            self.send_ui_command(
                dst,
                "SETDGCAL",
                wire,
                expect_prefix="ACK_SETDGCAL",
                timeout_s=1.2,
                priority=0,
                on_done=done,
                apply_local_state=False,
            )
        except Exception:
            pass

    def is_any_axis_moving(self) -> bool:
        """True, solange eine aktive Achse fährt oder referenziert (Profilwechsel sperren)."""
        for ax, en in (
            (getattr(self, "az", None), bool(getattr(self, "enable_az", True))),
            (getattr(self, "el", None), bool(getattr(self, "enable_el", False))),
        ):
            if ax is None or not en:
                continue
            if bool(getattr(ax, "moving", False)) or bool(getattr(ax, "ref_poll_active", False)):
                return True
        return False

    def _block_drive_until_ready(self, axis: str) -> bool:
        """True = SETPOSDG unterdrücken. Loggt einmal pro Hold."""
        if self.drive_ready():
            return False
        if not bool(getattr(self, "_drive_sync_block_logged", False)):
            self._drive_sync_block_logged = True
            try:
                self.log.write(
                    "WARN",
                    f"{axis} SETPOSDG ignoriert: Profildaten werden noch gelesen",
                )
            except Exception:
                pass
        return True

    def abs_encoder_no_homing(self) -> bool:
        """Absolut-Sensor ohne Homing auf AZ: Typ 3 (R&S), 4 (Inklinometer), 5 (HH12).

        Für achsenspezifische Entscheidungen (EL-Inklinometer bei Wind/Typ 1–3 auf AZ)
        ``abs_encoder_no_homing_for_axis`` verwenden.
        """
        if not self.encoder_type_known:
            return False
        et = self.encoder_type
        if et is None:
            return False
        try:
            return int(et) in (3, 4, 5)
        except (TypeError, ValueError):
            return False

    def abs_encoder_no_homing_for_axis(self, axis: str) -> bool:
        """Absolut-Sensor ohne Homing für die genannte Achse (Typ 3/4/5 bzw. Inklinometer)."""
        axis_u = str(axis or "").strip().upper()
        if axis_u == "EL":
            try:
                if bool(getattr(self, "encoder_type_el_known", False)):
                    return int(getattr(self, "encoder_type_el", -1)) in (3, 4, 5)
            except (TypeError, ValueError):
                pass
            # Dual-IP: IIS2-Inklinometer typisch auf EL — GETINC* schon erfolgreich.
            if bool(getattr(self, "_inclinometer_present", False)):
                return True
            return False
        return self.abs_encoder_no_homing()

    def inclinometer_connected(self) -> bool:
        """True bei Typ 4 (AZ oder EL) oder wenn GETINC* bereits erfolgreich geantwortet hat.

        Typ 5 (HH12) ist kein separater Sensor — kein SoftAP/SHKER-Polling.
        """
        if bool(getattr(self, "_inclinometer_present", False)):
            return True
        try:
            if self.encoder_type_known and int(self.encoder_type) == 4:
                return True
        except (TypeError, ValueError):
            pass
        try:
            if bool(getattr(self, "encoder_type_el_known", False)) and int(
                getattr(self, "encoder_type_el", -1)
            ) == 4:
                return True
        except (TypeError, ValueError):
            pass
        return False

    def _note_inclinometer_present(self) -> None:
        """Nach erfolgreicher Inklinometer-Antwort: Idle-GETINCSHKER freischalten."""
        self._inclinometer_present = True

    def _inc_shker_poll_targets(self) -> list[tuple[int, object, str]]:
        """Achsen für Idle-GETINCSHKER.

        Dual-IP: AZ oft Wind/Typ 1–3, Inklinometer typisch auf EL — EL immer
        pollen bis NAK. AZ nur ohne EL oder wenn AZ selbst Typ 4 ist.
        Typ 5 (HH12) hat keine Shock-Befehle.
        """
        out: list[tuple[int, object, str]] = []
        if self.enable_el and not bool(getattr(self, "_inc_shker_absent_el", False)):
            out.append((int(self.slave_el), self.el, "EL"))
        if self.enable_az and not bool(getattr(self, "_inc_shker_absent_az", False)):
            try:
                az_type4 = bool(self.encoder_type_known) and int(self.encoder_type) == 4
            except (TypeError, ValueError):
                az_type4 = False
            if (not self.enable_el) or az_type4:
                out.append((int(self.slave_az), self.az, "AZ"))
        return out

    def _axis_has_endstops(self, axis_state: AxisState) -> bool:
        """True wenn Endschalter vorhanden oder noch unbekannt (optimistic bis GETENDSTC)."""
        if not bool(getattr(axis_state, "endstc_known", False)):
            return True
        try:
            return int(getattr(axis_state, "endstc", 0) or 0) > 0
        except (TypeError, ValueError):
            return True

    def homing_button_hidden_for_axis(self, axis: str) -> bool:
        """Homing-Taste ausblenden: Absolut-Encoder oder keine Endanschläge (GETENDSTC=0)."""
        axis_u = str(axis or "").strip().upper()
        if self.abs_encoder_no_homing_for_axis(axis_u):
            return True
        ax = self.az if axis_u == "AZ" else self.el
        return not self._axis_has_endstops(ax)

    def _axis_arrtol_deg(self, axis_state: AxisState) -> float:
        """Ankunftstoleranz der Achse (GETARRTOL); Fallback 0,25° bis gelesen."""
        try:
            v = getattr(axis_state, "arrtol_deg", None)
            if v is not None:
                return max(0.0, float(v))
        except Exception:
            pass
        return 0.25

    def remember_arrtol_deg(self, axis: AxisState, deg: float) -> None:
        """ARRTOL (Grad) im Achsen-Cache merken."""
        try:
            axis.arrtol_deg = max(0.0, min(5.0, float(deg)))
        except Exception:
            pass

    def request_arrtol(self, *, az: bool = True, el: bool = True) -> None:
        """Ankunftstoleranz vom Rotor lesen (GETARRTOL) für aktive Achsen."""
        if az and self.enable_az:
            self._send_hw_request(
                HwRequest(
                    line=build(self.master_id, self.slave_az, "GETARRTOL", "0"),
                    expect_prefix=None,
                    timeout_s=0.5,
                    on_done=None,
                    priority=7,
                )
            )
        if el and self.enable_el:
            self._send_hw_request(
                HwRequest(
                    line=build(self.master_id, self.slave_el, "GETARRTOL", "0"),
                    expect_prefix=None,
                    timeout_s=0.5,
                    on_done=None,
                    priority=7,
                )
            )

    def _axis_target_pending(self, axis_state: AxisState) -> bool:
        """True solange Motor-Soll und Ist noch außerhalb von ARRTOL liegen."""
        try:
            ext_move = bool(getattr(axis_state, "external_panel_move_active", False))
            lst = getattr(axis_state, "last_set_sent_target_d10", None)
            has_goal = lst is not None
            if (
                not bool(getattr(axis_state, "referenced", False))
                and not ext_move
                and not has_goal
            ):
                return False
            pos_d10 = int(getattr(axis_state, "pos_d10", 0))
            # Immer das zuletzt gesendete Motorziel — target_d10 kann kurz auf Ist
            # zurückspringen und die Fahrt-Sperre sonst vorzeitig aufheben.
            if lst is not None:
                tgt_d10 = int(lst)
            else:
                tgt_d10 = int(getattr(axis_state, "target_d10", 0))
            tol = float(self._axis_arrtol_deg(axis_state))
            if bool(getattr(axis_state, "position_wrap_360", True)):
                return abs(float(shortest_delta_deg(pos_d10 / 10.0, tgt_d10 / 10.0))) > tol
            return abs((tgt_d10 - pos_d10) / 10.0) > tol
        except Exception:
            return False

    def _is_external_panel_controller(self, bus_src: Optional[int]) -> bool:
        """True wenn der Bus-Master der konfigurierte Encoder/Controller ist (nicht die Bridge)."""
        if bus_src is None:
            return False
        try:
            s = int(bus_src)
            if s == int(self.master_id):
                return False
            csrc = int(getattr(self, "setposcc_controller_src_id", 0) or 0)
            if csrc > 0:
                return s == csrc
            return True
        except Exception:
            return False

    def _axis_dst_for_ui_command(self, dst: int, cmd: str, params: str) -> Optional[int]:
        """Ziel-Slave für UI-State: Telegramm-DST oder ``Winkel;Rotor-ID`` (USB an Bridge)."""
        try:
            d = int(dst)
            saz = int(self.slave_az)
            sel = int(self.slave_el)
            if d == saz:
                return saz
            if d == sel:
                return sel
            cmd_u = str(cmd or "").strip().upper()
            rid = None
            if cmd_u == "SETPOSCC":
                _, rid = parse_setposcc_params(str(params or ""))
            elif cmd_u == "SETPOSDG":
                _, rid = parse_setposdg_params(str(params or ""))
            if rid is not None:
                if rid == saz and self.enable_az:
                    return saz
                if rid == sel and self.enable_el:
                    return sel
                return None
            if d == int(self.master_id):
                if self.enable_az:
                    return saz
                if self.enable_el:
                    return sel
        except Exception:
            return None
        return None

    def request_encoder_type(self) -> None:
        """Encoder-Variante lesen (GETENCTYPE): AZ und ggf. EL (Dual-IP / Inklinometer)."""
        if self.enable_az:
            self._send_hw_request(
                HwRequest(
                    line=build(self.master_id, self.slave_az, "GETENCTYPE", "0"),
                    expect_prefix=None,
                    timeout_s=0.5,
                    on_done=None,
                    priority=7,
                )
            )
        if self.enable_el:
            self._send_hw_request(
                HwRequest(
                    line=build(self.master_id, self.slave_el, "GETENCTYPE", "0"),
                    expect_prefix=None,
                    timeout_s=0.5,
                    on_done=None,
                    priority=7,
                )
            )

    def request_endstc(self, *, az: bool = True, el: bool = True) -> None:
        """Endschalter-Anzahl je Achse lesen (GETENDSTC) — Homing nur bei >0."""
        if az and self.enable_az:
            self._send_hw_request(
                HwRequest(
                    line=build(self.master_id, self.slave_az, "GETENDSTC", "0"),
                    expect_prefix=None,
                    timeout_s=0.5,
                    on_done=None,
                    priority=7,
                )
            )
        if el and self.enable_el:
            self._send_hw_request(
                HwRequest(
                    line=build(self.master_id, self.slave_el, "GETENDSTC", "0"),
                    expect_prefix=None,
                    timeout_s=0.5,
                    on_done=None,
                    priority=7,
                )
            )

    def request_el_rotor_type(self) -> None:
        """Rotortyp vom EL-Slave lesen (GETROTORTYPE → 90°/180°-Darstellung)."""
        if not self.enable_el:
            return
        self._send_hw_request(
            HwRequest(
                line=build(self.master_id, self.slave_el, "GETROTORTYPE", "0"),
                expect_prefix=None,
                timeout_s=0.5,
                on_done=None,
                priority=7,
            )
        )

    def apply_el_rotor_type_from_value(
        self,
        value: int | str,
        *,
        dst: int | None = None,
        reread: bool = True,
    ) -> None:
        """EL-Rotortyp aus SET/ACK übernehmen und EL-GUI (90°/180°) aktualisieren.

        Wird u. a. aus dem Rotorkonfigurations-Fenster nach erfolgreichem SETROTORTYPE
        aufgerufen — dort landet ACK nur im UI-``on_done``, nicht im Async-Handler.
        """
        if not self.enable_el:
            return
        try:
            if dst is not None and int(dst) == int(self.slave_az) and int(dst) != int(self.slave_el):
                # SET am AZ-Slave betrifft die Elevations-Anzeige nicht
                return
        except Exception:
            pass
        try:
            from .rotor_parse_utils import parse_int

            v = parse_int(str(value).strip())
        except Exception:
            v = None
        if v is None:
            try:
                v = int(float(str(value).strip().replace(",", ".")))
            except Exception:
                return
        new_type = int(v)
        if new_type not in (1, 2, 3):
            return
        self.el_rotor_type = new_type
        self.el_rotor_type_known = True
        try:
            from .angle_utils import el_pos_max_d10_from_rotor_type

            self.el.pos_max_d10 = el_pos_max_d10_from_rotor_type(new_type)
        except Exception:
            pass
        # Nach SET/GET immer UI refreshen (auch wenn Wert gleich), damit Kompass/Karte stimmen
        cb = self.on_rotor_type_changed
        if cb is not None:
            try:
                cb()
            except Exception:
                pass
        if reread:
            try:
                self._el_rotor_type_requested = False
                self.request_el_rotor_type()
                self._el_rotor_type_requested = True
            except Exception:
                pass

    def request_max_deg(self) -> None:
        """Max-Winkel vom Rotor lesen (GETMAXDG, nur AZ-Slave)."""
        if not self.enable_az:
            return
        self._send_hw_request(
            HwRequest(
                line=build(self.master_id, self.slave_az, "GETMAXDG", "0"),
                expect_prefix=None,
                timeout_s=0.5,
                on_done=None,
                priority=7,
            )
        )

    def request_home_pos(self, *, az: bool = True, el: bool = True) -> None:
        """Park-/Hom-Winkel vom Rotor lesen (GETHOMEPOS) für aktive Achsen."""
        if az and self.enable_az:
            self._send_hw_request(
                HwRequest(
                    line=build(self.master_id, self.slave_az, "GETHOMEPOS", "0"),
                    expect_prefix=None,
                    timeout_s=0.5,
                    on_done=None,
                    priority=7,
                )
            )
        if el and self.enable_el:
            self._send_hw_request(
                HwRequest(
                    line=build(self.master_id, self.slave_el, "GETHOMEPOS", "0"),
                    expect_prefix=None,
                    timeout_s=0.5,
                    on_done=None,
                    priority=7,
                )
            )

    def remember_home_pos_deg(self, axis: AxisState, deg: float) -> None:
        """Hom-Winkel (Grad) im Achsen-Cache merken (0,1°-Einheiten)."""
        try:
            d10 = int(deg_to_d10(float(deg)))
        except Exception:
            try:
                d10 = int(round(float(deg) * 10.0))
            except Exception:
                return
        if d10 < 0:
            d10 = 0
        axis.home_pos_d10 = d10

    def _drive_to_home_pos(self, axis_name: str) -> bool:
        """Parken per SETPOSDG auf gecachten Hom-Winkel. True wenn gefahren."""
        if axis_name == "AZ":
            if not self.enable_az:
                return False
            d10 = getattr(self.az, "home_pos_d10", None)
            if d10 is None:
                return False
            self.set_az_deg(float(d10) / 10.0, force=True)
            return True
        if axis_name == "EL":
            if not self.enable_el:
                return False
            d10 = getattr(self.el, "home_pos_d10", None)
            if d10 is None:
                return False
            self.set_el_deg(float(d10) / 10.0, force=True)
            return True
        return False

    def _apply_abs_encoder_referenced(self, axis: str | None = None) -> None:
        """Absolut-Encoder (Typ 3/4/5): als referenziert behandeln, kein GETREF-Polling."""
        axes: list[str]
        if axis is None:
            axes = []
            if self.enable_az:
                axes.append("AZ")
            if self.enable_el:
                axes.append("EL")
        else:
            axes = [str(axis).strip().upper()]
        for ax in axes:
            if not self.abs_encoder_no_homing_for_axis(ax):
                continue
            st = self.az if ax == "AZ" else self.el
            st.referenced = True
            st.ref_status_known = True
            st.ref_poll_active = False
            st.moving = False

    def reset_statistics_bins_for_rotor_change(self) -> None:
        """Nach Profil-/Slave-ID-Wechsel: keine GETCAL/LIVE/ACC mehr an die alte ID."""
        try:
            self._abort_acc_bins_fetch_only()
        except Exception:
            pass
        self._cal_bins_inflight_az = False
        self._cal_bins_inflight_el = False
        self._cal_bins_fetched_az = False
        self._cal_bins_fetched_el = False
        self._live_bins_inflight_az = False
        self._live_bins_inflight_el = False
        self._acc_bins_stats_initial_az = False
        self._acc_bins_stats_initial_el = False
        self._acc_bins_compass_initial_az = False
        self._acc_bins_compass_initial_el = False
        self._last_cal_state_az = 0.0
        self._last_cal_state_el = 0.0
        self._last_live_bins_az = 0.0
        self._last_live_bins_el = 0.0
        self._last_acc_bins_az = 0.0
        self._last_acc_bins_el = 0.0
        for ax in (self.az, self.el):
            try:
                ax.cal_bins_stage_cw = [None, None, None]
                ax.cal_bins_stage_ccw = [None, None, None]
                ax.cal_bins_cw = None
                ax.cal_bins_ccw = None
                ax.live_bins_cw = None
                ax.live_bins_ccw = None
                ax.acc_bins_cw = None
                ax.acc_bins_ccw = None
                ax.cal_state = 0
                ax.cal_progress = 0
                ax.cal_stage = 0
                ax.cal_valid = None
            except Exception:
                pass
        try:
            self.hw.clear_pending("rotor_id_change")
        except Exception:
            pass

    def set_statistics_window_open(self, open: bool) -> None:
        """Statistik-Fenster offen/geschlossen. Nur wenn offen: CAL/LIVE/ACC pollen."""
        self._statistics_window_open = bool(open)
        if bool(open):
            self._acc_bins_stats_initial_az = False
            self._acc_bins_stats_initial_el = False
            self._acc_bins_stats_arm_after_setpos_az = False
            self._acc_bins_stats_arm_after_setpos_el = False

    def set_settings_window_open(self, open: bool) -> None:
        """Einstellungen offen/geschlossen.

        Öffnen allein darf das normale Positions-Polling nicht umstellen
        (sonst Deadman bei Fahrt). CAL-Daten nur über ``set_settings_strom_tab_open``.
        """
        self._settings_window_open = bool(open)
        if not open:
            self._settings_strom_tab_open = False

    def set_inclinometer_window_open(self, open: bool) -> None:
        """Inklinometer-Config offen: Idle-Telemetrie pausieren (wie bei Fahrt), Bus für GETINCDG."""
        self._inclinometer_window_open = bool(open)

    def set_settings_strom_tab_open(self, open: bool) -> None:
        """Einstellungen-Tab „Stromwerte“ aktiv: GETCALSTATE + GETCALBINS (kein ACC/LIVE-Dauerpoll)."""
        self._settings_strom_tab_open = bool(open)

    def _cal_data_ui_active(self) -> bool:
        """True wenn CAL-Status/CAL-Bins vom Bus geholt werden sollen."""
        return bool(self._statistics_window_open) or bool(self._settings_strom_tab_open)

    def set_compass_strom_heatmap_active(self, az: bool, el: bool) -> None:
        """Ob im Kompass die Strom-Heatmap (AZ/EL) eingeschaltet ist — steuert GETACCBINS-Polling."""
        pa = bool(self._compass_strom_heatmap_az)
        pe = bool(self._compass_strom_heatmap_el)
        self._compass_strom_heatmap_az = bool(az)
        self._compass_strom_heatmap_el = bool(el)
        if bool(az) and not pa:
            self._acc_bins_compass_initial_az = False
        if bool(el) and not pe:
            self._acc_bins_compass_initial_el = False

    def set_compass_window_open(self, open: bool, source: str = "") -> None:
        """Kompass-Fenster offen/geschlossen (Desktop und/oder Web).

        ``source``: ``desktop`` / ``web`` — ein Client darf den anderen nicht schließen.
        Ohne Source (Tests): einfaches An/Aus.
        """
        src = str(source or "").strip().lower()
        if src not in ("desktop", "web"):
            src = ""
        sources = getattr(self, "_compass_open_sources", None)
        if not isinstance(sources, set):
            sources = set()
            self._compass_open_sources = sources
        if open:
            sources.add(src or "any")
        elif src:
            sources.discard(src)
        else:
            sources.clear()
        now_open = bool(sources)
        was_open = bool(self._compass_window_open)
        self._compass_window_open = now_open
        if not now_open:
            self._compass_strom_heatmap_az = False
            self._compass_strom_heatmap_el = False
        elif not was_open:
            self._acc_bins_compass_initial_az = False
            self._acc_bins_compass_initial_el = False

    def set_wind_enabled_from_value(self, value: int | str) -> None:
        """Windmesser-Status setzen (z.B. nach SETWINDENABLE im Befehlsfenster)."""
        try:
            v = int(value) if value is not None else 0
        except (TypeError, ValueError):
            v = 0
        self.wind_enabled = bool(v != 0)
        self.wind_enabled_known = True
        if not self.wind_enabled:
            self._wind_speed_inflight = False
            self._wind_dir_inflight = False
            self._wind_beaufort_inflight = False
            try:
                self.az.telemetry.wind_kmh = None
                self.az.telemetry.wind_dir_deg = None
                self.az.telemetry.wind_beaufort = None
                self.el.telemetry.wind_kmh = None
                self.el.telemetry.wind_dir_deg = None
                self.el.telemetry.wind_beaufort = None
            except Exception:
                pass

    def request_immediate_error_poll(self) -> None:
        """GETERR für alle aktiven Achsen (z. B. Fenster Warnungen/Fehler öffnen).

        Laufzeitfehler kommen weiterhin primär per Broadcast ERR; beim Öffnen
        der Diagnose-Ansicht frischen wir den Code gezielt nach.
        """
        if not self.hw.is_connected():
            return
        try:
            if self.enable_az:
                self._poll_err(self.slave_az, self.az, "AZ")
            if self.enable_el:
                self._poll_err(self.slave_el, self.el, "EL")
        except Exception:
            pass

    def request_immediate_pos(self) -> None:
        """Positionsabfrage sofort (Kompass öffnen) — über Coalescing-Pfad."""
        if not self.hw.is_connected():
            return
        try:
            now = time.time()
            pos_fast_s = float(self._cfg_poll.get("pos_fast", 200)) / 1000.0
            poll_restrict = bool(
                self._motion_poll_restrict_active(now, pos_fast_s)
            )
            if self.enable_az:
                self._poll_pos(
                    self.slave_az,
                    self.az,
                    "AZ",
                    now,
                    expected_period_s=pos_fast_s,
                    high_priority=poll_restrict,
                )
            if self.enable_el:
                self._poll_pos(
                    self.slave_el,
                    self.el,
                    "EL",
                    now,
                    expected_period_s=pos_fast_s,
                    high_priority=poll_restrict,
                )
        except Exception:
            pass

    def request_antenna_offsets(self, *, priority: int = 7) -> None:
        """AZ-Antennenversätze vom Rotor lesen (GETANTOFF1–3). EL-Versatz entfällt."""
        if self.enable_az:
            for cmd in ("GETANTOFF1", "GETANTOFF2", "GETANTOFF3"):
                self._send_hw_request(
                    HwRequest(
                        line=build(self.master_id, self.slave_az, cmd, "0"),
                        expect_prefix=None,
                        timeout_s=0.5,
                        on_done=None,
                        priority=int(priority),
                    )
                )

    def request_antenna_angles(self, *, priority: int = 7) -> None:
        """AZ-Antennen-Öffnungswinkel vom Rotor lesen (GETANGLE1–3)."""
        if self.enable_az:
            for cmd in ("GETANGLE1", "GETANGLE2", "GETANGLE3"):
                self._send_hw_request(
                    HwRequest(
                        line=build(self.master_id, self.slave_az, cmd, "0"),
                        expect_prefix=None,
                        timeout_s=0.5,
                        on_done=None,
                        priority=int(priority),
                    )
                )

    def request_antenna_dipoles(self, *, priority: int = 7) -> None:
        """AZ-Antennen-Dipolflags vom Rotor lesen (GETANTDP1–3)."""
        if self.enable_az:
            for cmd in ("GETANTDP1", "GETANTDP2", "GETANTDP3"):
                self._send_hw_request(
                    HwRequest(
                        line=build(self.master_id, self.slave_az, cmd, "0"),
                        expect_prefix=None,
                        timeout_s=0.5,
                        on_done=None,
                        priority=int(priority),
                    )
                )

    def request_antenna_ranges(self, *, priority: int = 7) -> None:
        """AZ-Antennen-Reichweiten vom Rotor lesen (GETANTDIS1–3)."""
        if self.enable_az:
            for cmd in ("GETANTDIS1", "GETANTDIS2", "GETANTDIS3"):
                self._send_hw_request(
                    HwRequest(
                        line=build(self.master_id, self.slave_az, cmd, "0"),
                        expect_prefix=None,
                        timeout_s=0.5,
                        on_done=None,
                        priority=int(priority),
                    )
                )

    def request_antenna_names(self, *, priority: int = 7) -> None:
        """AZ-Antennen-Anzeigenamen vom Rotor lesen (GETANTNAME1–3)."""
        if self.enable_az:
            for cmd in ("GETANTNAME1", "GETANTNAME2", "GETANTNAME3"):
                self._send_hw_request(
                    HwRequest(
                        line=build(self.master_id, self.slave_az, cmd, "0"),
                        expect_prefix=None,
                        timeout_s=0.5,
                        on_done=None,
                        priority=int(priority),
                    )
                )

    def request_mast_height(self) -> None:
        """Masthöhe vom AZ-Rotor lesen (GETMASTHEIGHT)."""
        if not self.enable_az:
            return
        self._send_hw_request(
            HwRequest(
                line=build(self.master_id, self.slave_az, "GETMASTHEIGHT", "0"),
                expect_prefix=None,
                timeout_s=0.5,
                on_done=None,
                priority=4,
            )
        )

    def set_mast_height(
        self,
        value_m: float,
        on_done: Optional[Callable[[bool], None]] = None,
    ) -> None:
        """Masthöhe schreiben (SETMASTHEIGHT). on_done(success) nach ACK/NAK/Timeout."""
        if not self.enable_az:
            if on_done:
                on_done(False)
            return
        try:
            v_f = max(0.0, min(9999.0, float(value_m)))
        except (TypeError, ValueError):
            if on_done:
                on_done(False)
            return
        param = f"{v_f:.1f}".replace(".", ",")
        expect = "ACK_SETMASTHEIGHT"
        line = build(self.master_id, self.slave_az, "SETMASTHEIGHT", param)

        def done(tel: Optional[Telegram], err: Optional[str]):
            ok = False
            if err:
                self.log.write("WARN", f"SETMASTHEIGHT -> keine Antwort ({err})")
            elif tel and str(tel.cmd or "").upper().startswith("ACK_SETMASTHEIGHT"):
                ok = True
                try:
                    self.az.mast_height_m = float(v_f)
                except Exception:
                    pass
            else:
                if tel:
                    self.log.write(
                        "WARN",
                        f"SETMASTHEIGHT -> NAK oder ungültige Antwort: {tel.cmd}",
                    )
                else:
                    self.log.write("WARN", "SETMASTHEIGHT -> keine gültige ACK-Antwort")
            if on_done:
                on_done(ok)

        self._send_hw_request(
            HwRequest(
                line=line,
                expect_prefix=expect,
                timeout_s=1.2,
                on_done=done,
                priority=2,
            )
        )

    def request_antenna_selection(self) -> None:
        """Aktuelle Antennenauswahl vom AZ-Rotor lesen (GETASELECT).

        Antwort ``ACK_GETASELECT:<1..3>`` aktualisiert die UI über
        ``on_aselect_query_result`` (ohne Rotor-Nachdrehen). Nur wenn AZ aktiv.
        """
        if not self.enable_az:
            return
        try:
            dst = int(self.slave_az)
        except Exception:
            return
        if dst < 1 or dst > 254:
            return
        self._send_hw_request(
            HwRequest(
                line=build(int(self.master_id), dst, "GETASELECT", "0"),
                expect_prefix=None,
                timeout_s=0.8,
                on_done=None,
                priority=7,
            )
        )

    def set_antenna_offset(
        self,
        axis: str,
        slot: int,
        value_deg: float,
        on_done: Optional[Callable[[bool], None]] = None,
    ) -> None:
        """Antennen-Versatz schreiben (SETANTOFF1–3). Ruft on_done(success) nach ACK/NAK/Timeout.
        success=True nur bei ACK_SETANTOFFx."""
        if slot not in (1, 2, 3):
            if on_done:
                on_done(False)
            return
        cmd = f"SETANTOFF{slot}"
        v = str(round(max(0.0, min(360.0, value_deg)), 1))
        expect = f"ACK_SETANTOFF{slot}"
        dst = None
        axis_state = None
        if axis.lower() == "az" and self.enable_az:
            dst = self.slave_az
            axis_state = self.az
        elif axis.lower() == "el" and self.enable_el:
            dst = self.slave_el
            axis_state = self.el
        if dst is None or axis_state is None:
            if on_done:
                on_done(False)
            return

        line = build(self.master_id, dst, cmd, v)

        def done(tel: Optional[Telegram], err: Optional[str]):
            ok = False
            if err:
                self.log.write("WARN", f"{cmd} -> keine Antwort ({err})")
            elif tel and tel.cmd.startswith("ACK_SETANTOFF"):
                ok = True
                try:
                    setattr(axis_state, f"antoff{slot}", float(v.replace(",", ".")))
                except Exception:
                    pass
                try:
                    if callable(self.on_antenna_offsets_changed):
                        self.on_antenna_offsets_changed()
                except Exception:
                    pass
            else:
                if tel:
                    self.log.write("WARN", f"{cmd} -> NAK oder ungültige Antwort: {tel.cmd}")
                else:
                    self.log.write("WARN", f"{cmd} -> keine gültige ACK-Antwort")
            if on_done:
                on_done(ok)

        self._send_hw_request(
            HwRequest(
                line=line,
                expect_prefix=expect,
                timeout_s=1.2,
                on_done=done,
                priority=2,
            )
        )

    def set_antenna_dipole(
        self,
        axis: str,
        slot: int,
        value_enabled: bool,
        on_done: Optional[Callable[[bool], None]] = None,
    ) -> None:
        """Antennen-Dipolflag schreiben (SETANTDP1–3). Ruft on_done(success) nach ACK/NAK/Timeout."""
        if slot not in (1, 2, 3):
            if on_done:
                on_done(False)
            return
        cmd = f"SETANTDP{slot}"
        v = "1" if bool(value_enabled) else "0"
        expect = f"ACK_SETANTDP{slot}"
        dst = None
        axis_state = None
        if axis.lower() == "az" and self.enable_az:
            dst = self.slave_az
            axis_state = self.az
        elif axis.lower() == "el" and self.enable_el:
            dst = self.slave_el
            axis_state = self.el
        if dst is None or axis_state is None:
            if on_done:
                on_done(False)
            return

        line = build(self.master_id, dst, cmd, v)

        def done(tel: Optional[Telegram], err: Optional[str]):
            ok = False
            if err:
                self.log.write("WARN", f"{cmd} -> keine Antwort ({err})")
            elif tel and tel.cmd.startswith("ACK_SETANTDP"):
                ok = True
                try:
                    setattr(axis_state, f"antdp{slot}", bool(int(v) != 0))
                except Exception:
                    pass
                try:
                    if callable(self.on_antenna_dipoles_changed):
                        self.on_antenna_dipoles_changed()
                except Exception:
                    pass
            else:
                if tel:
                    self.log.write("WARN", f"{cmd} -> NAK oder ungültige Antwort: {tel.cmd}")
                else:
                    self.log.write("WARN", f"{cmd} -> keine gültige ACK-Antwort")
            if on_done:
                on_done(ok)

        self._send_hw_request(
            HwRequest(
                line=line,
                expect_prefix=expect,
                timeout_s=1.2,
                on_done=done,
                priority=2,
            )
        )

    def set_antenna_angle(
        self,
        axis: str,
        slot: int,
        value_deg: float,
        on_done: Optional[Callable[[bool], None]] = None,
    ) -> None:
        """Antennen-Öffnungswinkel schreiben (SETANGLE1–3). Ruft on_done(success) nach ACK/NAK/Timeout.
        success=True nur bei ACK_SETANGLEx."""
        if slot not in (1, 2, 3):
            if on_done:
                on_done(False)
            return
        cmd = f"SETANGLE{slot}"
        v = str(round(max(0.0, min(360.0, value_deg)), 1))
        expect = f"ACK_SETANGLE{slot}"
        dst = None
        axis_state = None
        if axis.lower() == "az" and self.enable_az:
            dst = self.slave_az
            axis_state = self.az
        elif axis.lower() == "el" and self.enable_el:
            dst = self.slave_el
            axis_state = self.el
        if dst is None or axis_state is None:
            if on_done:
                on_done(False)
            return

        line = build(self.master_id, dst, cmd, v)

        def done(tel: Optional[Telegram], err: Optional[str]):
            ok = False
            if err:
                self.log.write("WARN", f"{cmd} -> keine Antwort ({err})")
            elif tel and tel.cmd.startswith("ACK_SETANGLE"):
                ok = True
                try:
                    setattr(axis_state, f"angle{slot}", float(v.replace(",", ".")))
                except Exception:
                    pass
                try:
                    if callable(self.on_antenna_angles_changed):
                        self.on_antenna_angles_changed()
                except Exception:
                    pass
            else:
                if tel:
                    self.log.write("WARN", f"{cmd} -> NAK oder ungültige Antwort: {tel.cmd}")
                else:
                    self.log.write("WARN", f"{cmd} -> keine gültige ACK-Antwort")
            if on_done:
                on_done(ok)

        self._send_hw_request(
            HwRequest(
                line=line,
                expect_prefix=expect,
                timeout_s=1.2,
                on_done=done,
                priority=2,
            )
        )

    def set_antenna_range(
        self,
        axis: str,
        slot: int,
        value_km: int,
        on_done: Optional[Callable[[bool], None]] = None,
    ) -> None:
        """Antennen-Reichweite schreiben (SETANTDIS1–3). Ruft on_done(success) nach ACK/NAK/Timeout."""
        if slot not in (1, 2, 3):
            if on_done:
                on_done(False)
            return
        cmd = f"SETANTDIS{slot}"
        val_i = int(max(0, min(99999, int(value_km))))
        v = str(val_i)
        expect = f"ACK_SETANTDIS{slot}"
        dst = None
        axis_state = None
        if axis.lower() == "az" and self.enable_az:
            dst = self.slave_az
            axis_state = self.az
        elif axis.lower() == "el" and self.enable_el:
            dst = self.slave_el
            axis_state = self.el
        if dst is None or axis_state is None:
            if on_done:
                on_done(False)
            return

        line = build(self.master_id, dst, cmd, v)

        def done(tel: Optional[Telegram], err: Optional[str]):
            ok = False
            if err:
                self.log.write("WARN", f"{cmd} -> keine Antwort ({err})")
            elif tel and tel.cmd.startswith("ACK_SETANTDIS"):
                ok = True
                try:
                    setattr(axis_state, f"antdis{slot}", int(val_i))
                except Exception:
                    pass
            else:
                if tel:
                    self.log.write("WARN", f"{cmd} -> NAK oder ungültige Antwort: {tel.cmd}")
                else:
                    self.log.write("WARN", f"{cmd} -> keine gültige ACK-Antwort")
            if on_done:
                on_done(ok)

        self._send_hw_request(
            HwRequest(
                line=line,
                expect_prefix=expect,
                timeout_s=1.2,
                on_done=done,
                priority=2,
            )
        )

    def request_immediate_cal_data(self) -> None:
        """CAL-Status sofort abfragen (Stromwerte-Tab). Kein ACC — Deadman-schonend.

        Bei CAL-State=2 startet der Async-Pfad anschließend GETCALBINS.
        """
        try:
            if bool(self._motion_poll_restrict_active(time.time(), self._cfg_poll["pos_fast"] / 1000.0)):
                return
        except Exception:
            pass
        self._last_cal_state_az = 0.0
        self._last_cal_state_el = 0.0
        if not self.hw.is_connected():
            return
        try:
            # Prio 5: unter Fahrt-GETPOSDG (0), über Idle-Zusatzpolls
            prio = 5
            if self.enable_az and not self._cal_bins_inflight_az:
                self._poll_cal_state(self.slave_az, self.az, priority=prio)
            if self.enable_el and not self._cal_bins_inflight_el:
                self._poll_cal_state(self.slave_el, self.el, priority=prio)
        except Exception:
            pass

    def request_immediate_stats(self) -> None:
        """Statistik-Abfrage sofort auslösen (beim Öffnen des Statistik-Fensters). Priorität 0 = vor allem anderen.

        GETLIVEBINS hier nicht parallel starten: sonst blockiert das Pending die CAL-Bin-ACKs,
        und der Async-Pfad verwirft sie fälschlich. LIVE startet nach GETCALBINS (Kettenende) oder per tick_polling.
        """
        # Während Fahrt keine Statistik-Kommandos enqueuen (nur Positions-/Fehlerpfad aktiv lassen).
        try:
            if bool(self._motion_poll_restrict_active(time.time(), self._cfg_poll["pos_fast"] / 1000.0)):
                return
        except Exception:
            pass
        self._last_cal_state_az = 0.0
        self._last_cal_state_el = 0.0
        now = time.time()
        self._last_live_bins_az = now
        self._last_live_bins_el = now
        stats_ui = bool(self._statistics_window_open)
        comp_az = bool(self._compass_window_open and self._compass_strom_heatmap_az)
        comp_el = bool(self._compass_window_open and self._compass_strom_heatmap_el)
        want_acc_az = False
        want_acc_el = False
        if self.enable_az:
            if stats_ui and (
                (not self._acc_bins_stats_initial_az) or self._acc_bins_stats_arm_after_setpos_az
            ):
                want_acc_az = True
            if comp_az and (
                (not self._acc_bins_compass_initial_az)
                or self._acc_bins_compass_arm_after_move_az
            ):
                want_acc_az = True
        if self.enable_el:
            if stats_ui and (
                (not self._acc_bins_stats_initial_el) or self._acc_bins_stats_arm_after_setpos_el
            ):
                want_acc_el = True
            if comp_el and (
                (not self._acc_bins_compass_initial_el)
                or self._acc_bins_compass_arm_after_move_el
            ):
                want_acc_el = True
        if want_acc_az or want_acc_el:
            self._last_acc_bins_az = 0.0
            self._last_acc_bins_el = 0.0
        if self.hw.is_connected():
            try:
                prio = 0  # Höchste Priorität, vor GETPOSDG
                if self.enable_az and not self._cal_bins_inflight_az:
                    self._poll_cal_state(self.slave_az, self.az, priority=prio)
                if self.enable_el and not self._cal_bins_inflight_el:
                    self._poll_cal_state(self.slave_el, self.el, priority=prio)
                if time.time() >= float(self._stats_cooldown_until or 0.0):
                    if want_acc_az and (not self._acc_bins_inflight_az):
                        self._fetch_acc_bins(self.slave_az, self.az, "AZ", priority=prio)
                    if want_acc_el and (not self._acc_bins_inflight_el):
                        self._fetch_acc_bins_el(self.slave_el, self.el, "EL", priority=prio)
            except Exception:
                pass

    def update_polling(self, polling_ms: dict):
        self._cfg_poll.update(polling_ms or {})
        # Positionsabfrage in ms (Intervall): größer = seltener. Sinnvolle Grenzen für RS485.
        try:
            pf = int(self._cfg_poll.get("pos_fast", 200))
            self._cfg_poll["pos_fast"] = int(max(50, min(pf, 2000)))
        except Exception:
            self._cfg_poll["pos_fast"] = 200
        try:
            ps = int(self._cfg_poll.get("pos_slow", 2000))
            # Idle darf nicht im Fast-Bereich landen; verhindert Dauer-GETPOSDG im Stillstand.
            self._cfg_poll["pos_slow"] = int(max(1000, min(ps, 60000)))
        except Exception:
            self._cfg_poll["pos_slow"] = 2000
        # Keine harte Obergrenze mehr erzwingen: je nach Setup sollen Warn/Err/Telemetrie
        # bewusst nur alle ~2s abgefragt werden (und während Fahrt teils gar nicht).
        for k in ("warn", "err", "telemetry", "pwm", "ref_idle", "offline_timeout"):
            try:
                self._cfg_poll[k] = int(self._cfg_poll.get(k, 2000))
            except Exception:
                pass

    # -------------------- UI-Helfer (Direktkommandos) --------------------
    def build_line(self, dst: int, cmd: str, params: str) -> str:
        """RS485-Telegramm mit aktueller Master-ID erzeugen."""
        return build(int(self.master_id), int(dst), str(cmd).strip(), str(params))

    def broadcast_set_aselect(self, antenna_id_1_to_3: int) -> None:
        """Gewählte Antenne 1–3 am AZ-Rotor speichern (SETASELECT an slave_az).

        Name historisch „broadcast“; Speicherung liegt im AZ-Rotor-NVS. Ohne AZ kein Send.
        Andere Master auf dem Bus (SETASELECT an AZ oder früher DST 255) werden mitgeschnitten.
        """
        if not self.enable_az:
            return
        try:
            n = int(antenna_id_1_to_3)
            if n < 1 or n > 3:
                return
        except Exception:
            return
        try:
            dst = int(self.slave_az)
        except Exception:
            return
        if dst < 1 or dst > 254:
            return
        line = build(int(self.master_id), dst, "SETASELECT", str(n))
        # Direkt senden: Worker blockiert die Queue bei ausstehendem Poll-ACK
        self._send_hw_line_fire_and_forget(line)

    def note_setposcc_bus_activity(self) -> None:
        """SETPOSCC auf dem Bus (Encoder-Drehen): Bridge-Polling pausieren bis SETPOSDG.

        Jedes CC verlängert das Sicherheitsfenster (``_setposcc_hold_until``). Bleibt ein
        SETPOSDG aus (Encoder nur kurz bewegt), löst sich der Hold nach ``_CC_POLL_HOLD_MAX_S``
        von selbst, damit das Idle-Polling nicht dauerhaft stehen bleibt.
        """
        now = time.time()
        self._setposcc_poll_hold = True
        self._setposcc_hold_until = now + _CC_POLL_HOLD_MAX_S
        self._idle_poll_defer_until = now + _CC_IDLE_DEFER_S

    def cc_poll_hold_active(self, now: float) -> bool:
        """True solange der SETPOSCC-Hold gilt; räumt abgelaufene Holds selbst auf."""
        if not bool(getattr(self, "_setposcc_poll_hold", False)):
            return False
        try:
            until = float(getattr(self, "_setposcc_hold_until", 0.0) or 0.0)
        except Exception:
            until = 0.0
        if now >= until:
            self._setposcc_poll_hold = False
            return False
        return True

    def note_setposdg_poll_restrict(self) -> None:
        """SETPOSDG an Rotor-Slave (gesendet oder mitgeschnitten): Zusatz-Polling wie bei Fahrt begrenzen.

        Setzt zusätzlich ``_idle_poll_defer_until`` auf dasselbe Fenster, damit während schneller
        Hotkey-Bursts (mehrere SETPOSDG kurz hintereinander) **keine** Idle-Zusatzabfragen
        (``GETWARN``, ``GETTEMPA/M``, ``GETWIND*``, ``GETPWM``, ``GETREF``, ``GETACCBINS`` …)
        zwischen die SETPOSDG/ACK rutschen und den Bus mit dem Rotor kreuzen. Ohne diesen Schutz
        verschwanden z. B. Windanzeigen im Kompass oder der Rotor verlor sein Ziel.
        """
        self._setposcc_poll_hold = False
        self._setposcc_hold_until = 0.0
        now = time.time()
        self._setposdg_poll_grace_until_ts = now + _SETPOSDG_POLL_GRACE_S
        try:
            prev = float(getattr(self, "_idle_poll_defer_until", 0.0) or 0.0)
        except Exception:
            prev = 0.0
        self._idle_poll_defer_until = max(prev, now + _SETPOSDG_POLL_GRACE_S)
        # Feststeckendes Reply-Gate (z. B. Display-GET an anderen Slave) sofort lösen,
        # damit Positions-Polls während der Fahrt nicht hinter Timeouts warten.
        try:
            clearer = getattr(self.hw, "clear_reply_gate", None)
            if callable(clearer):
                clearer()
        except Exception:
            pass

    def note_foreign_master_activity(
        self,
        axis: Optional[AxisState] = None,
        *,
        set_target: bool = False,
        foreign_master_id: Optional[int] = None,
    ) -> None:
        """Anderer Master spricht unseren Rotor an — eigenes Polling pausieren, ACKs mitauswerten.

        - Jedes fremde ``ACK_GETPOSDG`` verlängert das Hold-Fenster (``_FOREIGN_POLL_HOLD_S``).
        - Fremdes ``SETPOSDG`` / Winkel-``ACK_SETPOSDG``: Follow bis Soll≈Ist (oder Stale-Timeout).

        Remote-USB: Controller-ID (USB-only) ignorieren — echte Bus-Master (z. B. App ID 7)
        lösen weiterhin Yield aus, sonst Bus-Kollisionen.
        """
        try:
            fid = int(foreign_master_id) if foreign_master_id is not None else None
        except Exception:
            fid = None
        if fid is not None:
            try:
                if fid == int(self.master_id):
                    return
            except Exception:
                pass
            if bool(getattr(self, "usb_remote", False)):
                try:
                    cont = int(getattr(self, "_controller_cont_id", 0) or 0)
                except Exception:
                    cont = 0
                if cont > 0 and fid == cont:
                    return
        now = time.time()
        try:
            prev = float(getattr(self, "_foreign_poll_seen_until", 0.0) or 0.0)
        except Exception:
            prev = 0.0
        self._foreign_poll_seen_until = max(prev, now + _FOREIGN_POLL_HOLD_S)
        if axis is None:
            return
        try:
            axis.foreign_follow_last_rx_ts = now
            axis.pos_poll_inflight = False
        except Exception:
            pass
        if set_target:
            try:
                axis.foreign_follow_active = True
            except Exception:
                pass

    def clear_foreign_master_follow(self, axis: Optional[AxisState] = None) -> None:
        """Eigenes SETPOSDG / Ankunft: Follow-Modus beenden."""
        self._foreign_poll_seen_until = 0.0
        axes = (
            [axis]
            if axis is not None
            else [a for a in (self.az, self.el) if a is not None]
        )
        for ax in axes:
            try:
                ax.foreign_follow_active = False
            except Exception:
                pass

    def foreign_master_yield_active(self, now: Optional[float] = None) -> bool:
        """True: kein eigenes GETPOSDG/Idle — anderer Master pollt oder führt eine Fahrt."""
        t = float(now if now is not None else time.time())
        try:
            if t < float(getattr(self, "_foreign_poll_seen_until", 0.0) or 0.0):
                return True
        except Exception:
            pass
        try:
            if self.enable_az and bool(getattr(self.az, "foreign_follow_active", False)):
                return True
        except Exception:
            pass
        try:
            if self.enable_el and bool(getattr(self.el, "foreign_follow_active", False)):
                return True
        except Exception:
            pass
        return False

    def _tick_foreign_follow_clear(self, now: float) -> None:
        """Follow beenden wenn Ziel erreicht oder lange keine fremden ACKs mehr kommen."""
        for axis in (self.az, self.el):
            try:
                if not bool(getattr(axis, "foreign_follow_active", False)):
                    continue
            except Exception:
                continue
            try:
                last_rx = float(getattr(axis, "foreign_follow_last_rx_ts", 0.0) or 0.0)
            except Exception:
                last_rx = 0.0
            if last_rx > 0.0 and (now - last_rx) > float(_FOREIGN_FOLLOW_STALE_S):
                axis.foreign_follow_active = False
                continue
            try:
                pending = bool(self._axis_target_pending(axis))
            except Exception:
                pending = False
            if pending:
                continue
            if bool(getattr(axis, "moving", False)):
                continue
            axis.foreign_follow_active = False

    def _az_antenna_offset_deg(self, idx_0_to_2: int, cfg: Optional[dict] = None) -> float:
        """Versatz der Antenne idx (0..2) aus Achsen-State, sonst cfg-Fallback wie Kompass."""
        try:
            slot = int(idx_0_to_2) + 1
            if 1 <= slot <= 3:
                v = getattr(self.az, f"antoff{slot}", None)
                if v is not None:
                    return float(v)
        except Exception:
            pass
        if cfg is not None:
            try:
                offs = (cfg.get("ui") or {}).get("antenna_offsets_az", [0.0, 0.0, 0.0])
                i = max(0, min(2, int(idx_0_to_2)))
                return float(offs[i])
            except (IndexError, TypeError, ValueError):
                pass
        return 0.0

    def snap_az_soll_to_ist_for_antenna_switch(self) -> None:
        """Ohne Nachführen: lokales AZ-Soll = Ist (Rotor), Kompass-SETPOSCC löschen — kein Bus-Befehl."""
        if not self.enable_az:
            return
        try:
            now = time.time()
            cur = az_pos_deg_from_d10(
                int(self.az.pos_d10),
                float(self.az.get_smoothed_pos_d10f(now)),
            )
        except Exception:
            try:
                cur = az_pos_deg_from_d10(int(self.az.pos_d10))
            except Exception:
                return
        d10 = int(round(cur * 10.0))
        self.az.compass_target_d10 = None
        self.az.target_d10 = d10
        self.az.last_set_sent_target_d10 = d10
        self.az.last_set_sent_ts = time.time()
        self.az.moving = False
        # Veraltete Dipol-/Anzeige-Peilung verwerfen — sonst bleibt der Sollzeiger am alten Winkel.
        try:
            self.az_dipole_display_bearing = None
            self.az_dipole_last_rotor_az = None
        except Exception:
            pass

    def align_az_bearing_after_antenna_switch(
        self, old_idx: int, new_idx: int, cfg: Optional[dict] = None
    ) -> None:
        """Mit ``controller_hw.antenna_realign_on_switch``: SETPOSDG, gleiche Luftpeilung wie zuvor.

        Ohne Nachführen: Soll = aktuelle Rotor-Istposition (Anzeige folgt der neu gewählten Antenne).

        Anzeige = Rotor + Versatz → rotor_soll = (rotor_ist + versatz_alt) − versatz_neu (mod 360).
        """
        if not cfg or not bool((cfg.get("controller_hw") or {}).get("antenna_realign_on_switch", False)):
            self.snap_az_soll_to_ist_for_antenna_switch()
            return
        try:
            oi = max(0, min(2, int(old_idx)))
            ni = max(0, min(2, int(new_idx)))
        except Exception:
            return
        if oi == ni:
            return
        if not self.enable_az:
            return
        O_old = self._az_antenna_offset_deg(oi, cfg)
        O_new = self._az_antenna_offset_deg(ni, cfg)
        if abs(O_old - O_new) < 1e-6:
            return
        try:
            cur = raw_rotor_az_deg_from_axis(self.az)
            if cur is None:
                cur = current_rotor_az_deg(self.az)
            if cur is None:
                return
        except Exception:
            return
        D = wrap_deg(cur + O_old)
        dipole = antenna_dipole_enabled(self.az, cfg, ni)
        max_deg = float(az_max_d10_from_axis(self.az)) / 10.0
        rotor_target = rotor_az_for_display_bearing(
            D,
            O_new,
            cur,
            dipole=dipole,
            last_rotor_az=getattr(self, "az_dipole_last_rotor_az", None) if dipole else None,
            max_deg=max_deg,
        )
        if max_deg > 360.0 + 1e-9:
            if abs(float(cur) - float(rotor_target)) < 0.05:
                return
        elif abs(shortest_delta_deg(cur, rotor_target)) < 0.05:
            return
        self.set_az_deg(rotor_target, force=True)

    def broadcast_setconidf(self, new_controller_id: int) -> None:
        """Broadcast (DST 255): Controller-ID per SETCONIDF setzen. Keine Antwort erwartet."""
        try:
            n = int(new_controller_id)
            if n < 0 or n > 245:
                return
        except Exception:
            return
        line = build(int(self.master_id), int(BROADCAST_DST), "SETCONIDF", str(n))
        self._hw_for_dst(int(BROADCAST_DST)).send_line_fire_and_forget(line)

    def send_ui_command(
        self,
        dst: int,
        cmd: str,
        params: str,
        expect_prefix: Optional[str] = None,
        timeout_s: float = 0.8,
        priority: int = 0,
        on_done=None,
        apply_local_state: bool = True,
    ) -> None:
        """Beliebiges RS485-Kommando mit hoher Priorität senden.

        Wird von UI-Fenstern (Kompass/Befehle) genutzt.

        Hinweis:
        - HardwareClient kann immer nur EIN "pending" Request gleichzeitig haben.
          Deshalb ist "expect_prefix" standardmäßig None.
        """

        # ------------------------------------------------------------
        # WICHTIG (GUI-Feedback "Fährt")
        # ------------------------------------------------------------
        # Die "Fährt"-Anzeige im Hauptfenster basiert auf axis_state.moving.
        # Wenn die Bewegung per API/PST ausgelöst wird, setzt die Bridge den
        # Status bereits korrekt (set_az_from_spid()/set_el_from_spid()).
        #
        # Bei UI-Direktkommandos (Kompass / Befehlsfenster) wird jedoch
        # send_ui_command() genutzt. Ohne lokales Update würde "Fährt" erst
        # nach einem Status-/Positions-Polling umspringen oder gar nicht,
        # wenn der Befehl außerhalb der "spid"-Wege gesendet wird.
        #
        # Daher: Für relevante Kommandos (SETPOSDG/SETPOSCC/STOP/SETREF) aktualisieren
        # wir den lokalen State SOFORT.
        if apply_local_state:
            self._apply_local_state_for_ui_command(int(dst), str(cmd).strip().upper(), str(params))

        cmd_u0 = str(cmd).strip().upper()
        if cmd_u0 == "SETPOSDG":
            try:
                d = int(dst)
                if (self.enable_az and d == int(self.slave_az)) or (
                    self.enable_el and d == int(self.slave_el)
                ):
                    self.note_setposdg_poll_restrict()
            except Exception:
                pass

        line = self.build_line(dst, cmd, params)
        # SETPOSCC (Kompass-Soll): Firmware sendet kein ACK — kein Pending, sonst Timeout und
        # eingehende ACKs (z. B. ACK_GET…) können vorübergehend fälschlich dem Request zugeordnet werden.
        if str(cmd).strip().upper() == "SETPOSCC":
            expect_prefix = None
        self._hw_for_dst(int(dst)).send_request(
            HwRequest(
            line=line,
            expect_prefix=expect_prefix,
            timeout_s=float(timeout_s),
            on_done=on_done,
            priority=int(priority),
            )
        )

    @staticmethod
    def _ack_cmd_matches_expect(cmd: str, expect_prefix: str) -> bool:
        c = str(cmd or "").strip().upper()
        e = str(expect_prefix or "").strip().upper()
        if not e:
            return False
        if c.startswith(e):
            return True
        # z. B. ACK_CONTID statt ACK_GETCONTID
        if "GET" in e and e.startswith("ACK_"):
            alt = e.replace("GET", "", 1)
            if c.startswith(alt):
                return True
        if "SET" in e and e.startswith("ACK_"):
            alt = e.replace("SET", "", 1)
            if c.startswith(alt):
                return True
        return False

    def sync_ui_command_response(
        self,
        dst: int,
        cmd: str,
        params: str,
        expect_prefix: str,
        timeout_s: float = 5.0,
    ) -> Optional[str]:
        """Ein RS485-Kommando mit pending; blockiert den Qt-Thread (nur für UI).

        Rückgabe: tel.params bei passendem ACK, sonst None.

        Kein verschachteltes QEventLoop.exec(): on_done läuft im Reader-Thread; ein zweites
        QEventLoop.quit() über Threads hinweg ist in Qt/PySide fehleranfällig. Stattdessen
        pollt der GUI-Thread mit processEvents(), bis on_done das Ergebnis gesetzt hat.

        timeout_s ist mit HwRequest.timeout_s identisch: RS485/TCP kann >1 s pro Telegramm
        brauchen; bei 1,2 s kommt die RX-Zeile oft noch im Log, aber on_done war schon „timeout“.

        Idle-Zusatzpolls kurz hintenanstellen (nicht Positions-Fast-Poll bei Fahrt),
        damit GET/SET aus den Einstellungen den Bus nicht mit Wind/WARN kreuzen.
        """
        from PySide6.QtCore import QEventLoop, QElapsedTimer
        from PySide6.QtWidgets import QApplication

        try:
            now = time.time()
            # Nur Idle-Zusatzpolls (WARN/TEMP/Wind/…) zurückstellen — NICHT GETPOSDG.
            # Früher: `_idle_poll_defer_until` → skip_pos → last_rx altert → Offline → GUI leer.
            prev = float(getattr(self, "_ui_cmd_idle_defer_until", 0.0) or 0.0)
            self._ui_cmd_idle_defer_until = max(
                prev, now + max(0.8, min(2.0, float(timeout_s)))
            )
        except Exception:
            pass

        result: list[Optional[str]] = [None]
        done = [False]
        to = float(max(0.35, timeout_s))

        def on_done(tel: Optional[Telegram], err: Optional[str]) -> None:
            if err:
                pass
            elif str(cmd).strip().upper() == "SETPOSCC" and tel is None:
                # send_ui_command erzwingt kein ACK — sofortiger on_done(None, None) = Erfolg
                result[0] = ""
            elif tel and not err:
                cmd_u = str(tel.cmd or "").strip().upper()
                if cmd_u.startswith("NAK_"):
                    result[0] = SYNC_UI_NAK_PREFIX + str(tel.params)
                elif self._ack_cmd_matches_expect(cmd_u, expect_prefix):
                    result[0] = str(tel.params)
                # Pending-ACKs gehen nicht durch _on_async_tel → last_rx hier pflegen
                try:
                    src = int(getattr(tel, "src", 0) or 0)
                    ax = None
                    if src == int(self.slave_az):
                        ax = self.az
                    elif src == int(self.slave_el):
                        ax = self.el
                    if ax is not None:
                        ax.online = True
                        ax.last_rx_ts = time.time()
                except Exception:
                    pass
            done[0] = True

        self.send_ui_command(
            int(dst),
            cmd,
            params,
            expect_prefix=expect_prefix,
            timeout_s=to,
            priority=0,
            on_done=on_done,
            apply_local_state=False,
        )
        app = QApplication.instance()
        timer = QElapsedTimer()
        timer.start()
        timeout_ms = int(to * 1000.0)
        while not done[0]:
            if timer.elapsed() > timeout_ms:
                break
            time.sleep(0)  # GIL freigeben, damit der Reader-Thread on_done ausführen kann
            if app is not None:
                # Nur Flags übergeben — (flags, 50) ist in PySide6 6.7+ mehrdeutig
                # (maxtime vs. QDeadlineTimer) und kann OverflowError auslösen.
                app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents)
            else:
                time.sleep(0.005)
        return result[0]

    def _apply_local_state_for_ui_command(
        self, dst: int, cmd: str, params: str, *, from_bus_sniff: bool = False, bus_src: Optional[int] = None
    ) -> None:
        """Setzt lokale Statusfelder für UI-Direktkommandos.

        Ziel:
        - "Fährt" im Hauptfenster soll sofort reagieren, wenn über die GUI
          ein Fahrbefehl abgesetzt wird (Kompass/Befehlsfenster).
        - Wir versuchen konservativ nur offensichtliche Fahr-Kommandos zu
          erkennen und den Zustand zu spiegeln.

        Hinweis:
        - Das ersetzt kein echtes Bewegungs-Feedback. Die Polling-Logik
          (GETPOSDG) setzt moving wieder auf False, sobald das Ziel erreicht ist.
        """
        try:
            # Achse anhand der konfigurierten IDs oder ``;Rotor-ID`` (USB an Bridge)
            axis = None
            axis_dst = self._axis_dst_for_ui_command(int(dst), str(cmd), str(params or ""))
            if axis_dst is None:
                return
            if axis_dst == int(self.slave_az):
                axis = self.az
                dst = axis_dst
            elif axis_dst == int(self.slave_el):
                axis = self.el
                dst = axis_dst
            else:
                return

            # -------------------- STOP --------------------
            if cmd == "STOP":
                self._abort_stats_fetch_and_cooldown()
                axis.moving = False
                axis.external_panel_move_active = False
                return

            # -------------------- Hom-Winkel (SETHOMEPOS) --------------------
            if cmd == "SETHOMEPOS":
                try:
                    p = str(params).strip().replace(" ", "").replace(",", ".")
                    self.remember_home_pos_deg(axis, float(p))
                except Exception:
                    pass
                try:
                    self.request_home_pos(
                        az=(axis is self.az),
                        el=(axis is self.el),
                    )
                except Exception:
                    pass
                return

            # -------------------- Referenzfahrt --------------------
            # SETREF (mit start_homing=1) löst typischerweise eine Fahrt aus.
            # Wir markieren "moving" vorsichtig als True, wenn params != "0".
            if cmd == "SETREF":
                try:
                    v = str(params).strip()
                    if v and v != "0":
                        axis.moving = True
                except Exception:
                    pass
                return

            # -------------------- Kompass-Soll (Bus / Encoder-Panel, kein Motor-SET) --------------------
            if cmd == "SETPOSCC":
                # Kurz nach eigenem SETPOSDG: erstes SETPOSCC ignorieren (Bus-Reihenfolge / Echo).
                # Während Fahrt oder Mitlauf (fremd): SETPOSCC immer anwenden — Sollzeiger = Encoder.
                # Ignore gilt nicht im Mitlauf: fremde SETPOSDG/ACK würden das Fenster sonst dauerhaft
                # verlängern und der Sollzeiger bliebe nach Ankunft stehen.
                try:
                    moving = bool(getattr(axis, "moving", False))
                    follow = bool(getattr(axis, "foreign_follow_active", False))
                    if (
                        not moving
                        and not follow
                        and time.time()
                        < float(getattr(axis, "setposcc_ignore_until_ts", 0.0) or 0.0)
                    ):
                        return
                except Exception:
                    pass
                try:
                    v, _rid = parse_setposcc_params(str(params or ""))
                    if v is None:
                        d10 = None
                    else:
                        d10 = int(round(float(v) * 10.0))
                except Exception:
                    d10 = None
                # Mitschnitt: veraltetes SETPOSCC (Encoder) nach Tastatur-SETPOSDG würde
                # compass_target_d10 setzen und den Sollzeiger vorübergehend auf alte Werte ziehen
                # (_effective_* bevorzugt compass_target). Gleiches 10s-Fenster wie bei PST vs. Manuell.
                # Nicht anwenden auf den konfigurierten Hardware-Controller: nach einem
                # Kompass-Klick muss dessen SETPOSCC den Sollzeiger sofort nachziehen.
                if d10 is not None and from_bus_sniff:
                    try:
                        panel = self._is_external_panel_controller(bus_src)
                    except Exception:
                        panel = False
                    if not panel:
                        try:
                            if int(dst) == int(self.slave_az):
                                man_ts = float(getattr(self, "_compass_manual_az_ts", 0.0) or 0.0)
                            elif int(dst) == int(self.slave_el):
                                man_ts = float(getattr(self, "_compass_manual_el_ts", 0.0) or 0.0)
                            else:
                                man_ts = 0.0
                            if (time.time() - man_ts) < 10.0:
                                td = int(getattr(axis, "target_d10", 0))
                                di = int(d10)
                                if bool(getattr(axis, "position_wrap_360", True)):
                                    if abs(shortest_delta_deg(di / 10.0, td / 10.0)) > 0.25:
                                        return
                                else:
                                    if abs(di - td) > 2:
                                        return
                        except Exception:
                            pass
                    else:
                        # Controller übernimmt: Kompass-Manual-Sperre beenden
                        try:
                            if int(dst) == int(self.slave_az):
                                self._compass_manual_az_ts = 0.0
                            elif int(dst) == int(self.slave_el):
                                self._compass_manual_el_ts = 0.0
                        except Exception:
                            pass
                if d10 is not None:
                    axis.compass_target_d10 = d10
                try:
                    self.note_setposcc_bus_activity()
                except Exception:
                    pass
                return

            # -------------------- Max-Winkel (SETMAXDG) --------------------
            if cmd == "SETMAXDG" and axis is self.az:
                try:
                    p = str(params).strip().replace(" ", "").replace(",", ".")
                    v = float(p)
                    max_d10 = int(deg_to_d10(v))
                    if max_d10 <= 0:
                        max_d10 = 3600
                    try:
                        prev_max = int(getattr(axis, "pos_max_d10", 3600) or 3600)
                    except Exception:
                        prev_max = 3600
                    was_known = bool(getattr(self, "_max_deg_known", False))
                    axis.pos_max_d10 = max_d10
                    axis.position_wrap_360 = max_d10 <= 3600
                    self._max_deg_known = True
                    if (not was_known) or prev_max != max_d10:
                        cb = getattr(self, "on_az_max_deg_changed", None)
                        if callable(cb):
                            try:
                                cb()
                            except Exception:
                                pass
                except Exception:
                    pass
                try:
                    self.request_max_deg()
                except Exception:
                    pass
                return

            # -------------------- Ankunftstoleranz (SETARRTOL) --------------------
            if cmd == "SETARRTOL" and axis is not None:
                try:
                    p = str(params).strip().replace(" ", "").replace(",", ".")
                    self.remember_arrtol_deg(axis, float(p))
                except Exception:
                    pass
                try:
                    self.request_arrtol(
                        az=(axis is self.az),
                        el=(axis is self.el),
                    )
                except Exception:
                    pass
                return

            # -------------------- Fahrziel setzen --------------------
            if cmd == "SETPOSDG":
                # params ist i.d.R. Grad als Float mit "," oder ".".
                try:
                    v, _rid = parse_setposdg_params(str(params or ""))
                    d10 = int(round(float(v) * 10.0)) if v is not None else None
                except Exception:
                    d10 = None

                # Bus-Mitschnitt kann SETPOSDG zum aktuellen Motorziel wiederholen (Echo/andere Master).
                # Dann compass_target_d10 (Encoder-Soll) nicht löschen — sonst springt der Sollzeiger zurück.
                # Gilt auch während Fahrt: Wiederhol-Echo trifft ein, während SETPOSCC noch ein neues Soll zeigt —
                # ohne diese Abfrage würde moving==True den Schutz umgehen und der Kompass aufs alte Ziel springen.
                if d10 is not None and from_bus_sniff:
                    try:
                        cc = getattr(axis, "compass_target_d10", None)
                        if (
                            int(axis.target_d10) == int(d10)
                            and cc is not None
                            and int(cc) != int(d10)
                        ):
                            return
                    except Exception:
                        pass

                self._abort_stats_fetch_and_cooldown()
                if d10 is not None:
                    axis.target_d10 = d10
                    ext_panel = bool(
                        from_bus_sniff and self._is_external_panel_controller(bus_src)
                    )
                    foreign_master = False
                    if from_bus_sniff and bus_src is not None:
                        try:
                            foreign_master = int(bus_src) != int(self.master_id)
                        except Exception:
                            foreign_master = True
                    if from_bus_sniff and (ext_panel or foreign_master):
                        # Fremder Master / Encoder CC→DG: Sollzeiger auf Bus-Ziel setzen.
                        # Ohne compass_target behält die Kompass-UI ggf. ein altes _target_az.
                        axis.compass_target_d10 = int(d10)
                        axis.external_panel_move_active = bool(ext_panel)
                    else:
                        axis.compass_target_d10 = None
                        axis.external_panel_move_active = False
                    # Ignore nur bei eigenem SETPOSDG (set_az_deg/_send_setpos). Bus-Mitschnitt
                    # (Mitlauf/Echo) darf das Fenster nicht zyklisch verlängern — sonst bleibt
                    # SETPOSCC nach Ankunft dauerhaft gesperrt und der Sollzeiger hängt.
                    if not from_bus_sniff:
                        try:
                            axis.setposcc_ignore_until_ts = (
                                time.time() + _SETPOSCC_SUPPRESS_S
                            )
                        except Exception:
                            pass
                    axis.last_set_sent_target_d10 = d10
                    axis.last_set_sent_ts = time.time()
                # Bus-Mitschnitt kann SETPOSDG zyklisch wiederholen, obwohl der Rotor
                # bereits am Ziel steht. Dann "moving=True" nicht erneut erzwingen,
                # sonst bleibt Polling unnötig im Schnellmodus.
                if d10 is not None and from_bus_sniff:
                    try:
                        cur_d10 = int(getattr(axis, "pos_d10", 0))
                        if bool(getattr(axis, "position_wrap_360", True)):
                            err_deg = abs(shortest_delta_deg(cur_d10 / 10.0, d10 / 10.0))
                            if err_deg <= 0.2:
                                axis.moving = False
                                return
                        else:
                            if abs(cur_d10 - int(d10)) <= 2:
                                axis.moving = False
                                return
                    except Exception:
                        pass
                # Nur bei plausibel geparstem SETPOSDG als Bewegung markieren.
                # Unklare Serial-Mitschnitt-Frames dürfen moving nicht dauerhaft festhalten.
                if d10 is not None:
                    axis.moving = True
                return

        except Exception:
            # Keine harte Fehlerbehandlung: UI darf nicht wegen Status-Update abbrechen.
            return

    def _hw_link_up_for_axis(self, axis: str) -> bool:
        """True, wenn der Bus-Link für die Achse steht (kein Offline-SETPOS)."""
        axu = str(axis or "").strip().upper()
        try:
            if axu == "EL":
                el_hw = getattr(self, "el_hw", None)
                if el_hw is not None:
                    return bool(el_hw.is_connected())
            return bool(self.hw.is_connected())
        except Exception:
            return False

    def set_az_deg(self, deg: float, force: bool = True) -> bool:
        """AZ-Zielwinkel in Grad setzen.

        - Wenn force=True, wird der Entprell-Mechanismus ("gleiches Ziel") umgangen.
        - Referenz-Check wird beibehalten (wie beim restlichen Bridge-Verhalten).
        - Offline: kein SETPOSDG (sonst Queue-Flush beim Reconnect).
        Returns True wenn ein SETPOSDG wirklich abgesetzt wurde.
        """
        d10 = int(round(float(deg) * 10.0))
        # Manuelle Kompass-Steuerung (force=True) soll immer senden, auch wenn
        # der Referenzstatus nach Reconnect kurzzeitig noch unbekannt ist.
        if force:
            if not self.enable_az:
                return False
            if self._block_drive_until_ready("AZ"):
                return False
            self._jog_hold_pending_map().pop("az", None)
            self.az.compass_target_d10 = None
            self.az.external_panel_move_active = False
            self.az.target_d10 = d10
            self._compass_manual_az_ts = time.time()
            if not self._hw_link_up_for_axis("AZ"):
                try:
                    self.log.write(
                        "WARN",
                        "AZ SETPOSDG verworfen: keine Verbindung (Ziel nur lokal)",
                    )
                except Exception:
                    pass
                self.az.last_set_sent_target_d10 = None
                self.az.moving = False
                return False
            self._send_setpos(self.slave_az, d10, axis="AZ")
            self.az.last_set_sent_target_d10 = d10
            self.az.last_set_sent_ts = time.time()
            self.az.moving = True
            try:
                self.az.setposcc_ignore_until_ts = time.time() + _SETPOSCC_SUPPRESS_S
            except Exception:
                pass
            return True
        self.set_az_from_spid(d10)
        return True

    def set_el_deg(self, deg: float, force: bool = True) -> bool:
        """EL-Zielwinkel in Grad setzen.

        Analog zu :meth:`set_az_deg`.

        - Wenn force=True, wird der Entprell-Mechanismus ("gleiches Ziel") umgangen.
        - Referenz-Check wird beibehalten.
        - Offline: kein SETPOSDG.
        Returns True wenn ein SETPOSDG wirklich abgesetzt wurde.
        """
        d10 = int(round(float(deg) * 10.0))
        if force:
            if not self.enable_el:
                return False
            if self._block_drive_until_ready("EL"):
                return False
            self._jog_hold_pending_map().pop("el", None)
            self.el.compass_target_d10 = None
            self.el.external_panel_move_active = False
            self.el.target_d10 = d10
            self._compass_manual_el_ts = time.time()
            if not self._hw_link_up_for_axis("EL"):
                try:
                    self.log.write(
                        "WARN",
                        "EL SETPOSDG verworfen: keine Verbindung (Ziel nur lokal)",
                    )
                except Exception:
                    pass
                self.el.last_set_sent_target_d10 = None
                self.el.moving = False
                return False
            self._send_setpos(self.slave_el, d10, axis="EL")
            self.el.last_set_sent_target_d10 = d10
            self.el.last_set_sent_ts = time.time()
            self.el.moving = True
            try:
                self.el.setposcc_ignore_until_ts = time.time() + _SETPOSCC_SUPPRESS_S
            except Exception:
                pass
            return True
        self.set_el_from_spid(d10)
        return True

    def check_ref_once(self):
        """Einmalig GETREF absetzen, um festzustellen, ob der Rotor bereits referenziert ist.

        Ziel:
        - Beim Programmstart (oder nach Verbinden) einmal prüfen.
        - Wenn ACK_GETREF:1 -> referenced=True
        - Wenn ACK_GETREF:0 -> referenced=False (User muss ggf. SETREF drücken)
        - Keine Dauerschleife (kein ref_poll_active), nur ein einmaliger Check.
        """
        if self.enable_az:
            if self.abs_encoder_no_homing_for_axis("AZ"):
                self._apply_abs_encoder_referenced("AZ")
            else:
                # Ohne pending senden (darf Startup nicht blockieren)
                self._poll_ref(self.slave_az, self.az, "AZ")

        if self.enable_el:
            if self.abs_encoder_no_homing_for_axis("EL"):
                self._apply_abs_encoder_referenced("EL")
            else:
                self._poll_ref(self.slave_el, self.el, "EL")

    # -------------------- Kommandos von PstRotator (SPID) --------------------
    def set_pos_from_spid(self, az_d10: int, el_d10: int):
        self.set_az_from_spid(az_d10)
        self.set_el_from_spid(el_d10)

    def set_az_from_spid(self, az_d10: int, *, shortest_path: bool = False):
        """Zielposition von PstRotator/rotctld (0,1°) für AZ.

        PstRotator sendet bei manchen Einstellungen SET ständig erneut.
        Wir senden SETPOSDG nur dann, wenn sich das Ziel wirklich geändert hat
        (und wenn wir nicht bereits am Ziel sind).
        Kompass-Manual-Eingabe hat 10s Vorrang (PST-SET wird ignoriert).
        Bei MAXDG > 360°: standardmäßig Kompassrichtung 0…360° (auch wenn der
        Client Overlap 370° sendet); mit ``shortest_path=True`` die
        nächstgelegene Repräsentation zum Ist bzw. explizite Pst-SPID-Ziele
        ≥360° bis MAXDG (0…720°-Betrieb).
        """
        if (time.time() - self._compass_manual_az_ts) < 10.0:
            return
        try:
            max_d10 = az_max_d10_from_axis(self.az)
            cur_d10 = int(getattr(self.az, "pos_d10", 0) or 0)
            az_d10 = resolve_external_az_d10(
                int(az_d10),
                current_d10=cur_d10,
                max_d10=max_d10,
                shortest_path=bool(shortest_path),
            )
        except Exception:
            pass

        # PstRotator sendet nach Overlap-Ziel (370°) oft ein geklemmtes 360° nach —
        # das würde den kurzen Weg abbrechen. Während der Fahrt zum gewählten
        # Overlap-Ziel abweichende Richtungen kurz ignorieren.
        if shortest_path:
            try:
                prev = self.az.last_set_sent_target_d10
                prev_ts = float(getattr(self.az, "last_set_sent_ts", 0.0) or 0.0)
                if (
                    prev is not None
                    and (time.time() - prev_ts) < _SHORTEST_TARGET_LOCK_S
                    and abs(int(self.az.pos_d10) - int(prev)) > 15
                ):
                    old_b = wrap_deg(float(prev) / 10.0)
                    new_b = wrap_deg(float(az_d10) / 10.0)
                    if abs(shortest_delta_deg(old_b, new_b)) > 5.0:
                        return
            except Exception:
                pass

        # Encoder-SETPOSCC-Vorschau nicht durch PST/SPID löschen — sonst springt
        # der Sollzeiger (v. a. Web) zwischen neuem CC und altem SPID-Ziel.
        try:
            if self.cc_poll_hold_active(time.time()):
                cc = getattr(self.az, "compass_target_d10", None)
                if cc is not None and abs(int(cc) - int(az_d10)) > 2:
                    return
        except Exception:
            pass

        self.az.compass_target_d10 = None
        self.az.target_d10 = az_d10

        if not self.enable_az:
            return
        if self._block_drive_until_ready("AZ"):
            return

        # Bereits am Ziel (inkl. 0° ↔ Homing-Marke 360,0°) und nicht fahren → nichts senden.
        # Sonst: nach Homing mit SETHOMERETURN=0 (Ist=360) und PST/SPID-Echo 0° → SETPOSDG:0.
        try:
            at_target = az_d10_equivalent_position(
                int(self.az.pos_d10),
                int(az_d10),
                max_d10=az_max_d10_from_axis(self.az),
                tol_d10=1,
            )
        except Exception:
            at_target = abs(int(self.az.pos_d10) - int(az_d10)) <= 1
        if (not self.az.moving) and at_target:
            return

        # Gleiches Ziel wie zuletzt gesendet? -> nicht erneut senden
        if (
            self.az.last_set_sent_target_d10 is not None
            and az_d10 == self.az.last_set_sent_target_d10
        ):
            return

        if not self.az.referenced:
            # Absolut-Encoder (Typ 3/4/5): Homing entfällt — referenced darf SETPOSDG nicht blockieren
            # (z. B. nach Offline-Reset ohne erneutes GETREF-Polling).
            if self.abs_encoder_no_homing_for_axis("AZ"):
                self.az.referenced = True
            else:
                self.log.write("WARN", "AZ SETPOSDG ignoriert: AZ nicht referenziert (Ziel gemerkt)")
                return

        self._send_setpos(self.slave_az, az_d10, axis="AZ")
        self.az.last_set_sent_target_d10 = az_d10
        self.az.last_set_sent_ts = time.time()
        self.az.moving = True
        try:
            self.az.setposcc_ignore_until_ts = time.time() + _SETPOSCC_SUPPRESS_S
        except Exception:
            pass

    def set_el_from_spid(self, el_d10: int):
        """Zielposition von PstRotator (0,1°) für EL.

        Siehe set_az_from_spid(): wir entprellen doppelte SET-Kommandos.
        Kompass-Manual-Eingabe hat 10s Vorrang.
        """
        if (time.time() - self._compass_manual_el_ts) < 10.0:
            return
        self.el.compass_target_d10 = None
        self.el.target_d10 = el_d10

        if not self.enable_el:
            return
        if self._block_drive_until_ready("EL"):
            return

        if (not self.el.moving) and (abs(self.el.pos_d10 - el_d10) <= 1):
            return

        if (
            self.el.last_set_sent_target_d10 is not None
            and el_d10 == self.el.last_set_sent_target_d10
        ):
            return

        if not self.el.referenced:
            if self.abs_encoder_no_homing_for_axis("EL"):
                self.el.referenced = True
            else:
                self.log.write("WARN", "EL SETPOSDG ignoriert: EL nicht referenziert (Ziel gemerkt)")
                return

        self._send_setpos(self.slave_el, el_d10, axis="EL")
        self.el.last_set_sent_target_d10 = el_d10
        self.el.last_set_sent_ts = time.time()
        self.el.moving = True
        try:
            self.el.setposcc_ignore_until_ts = time.time() + _SETPOSCC_SUPPRESS_S
        except Exception:
            pass

    def stop_all(self):
        self.stop_az()
        self.stop_el()

    def hold_az_at_current_pos(self) -> None:
        """Statt STOP: SETPOSDG auf aktuelle Ist-Position (z. B. PST/HW-Stop), damit Ziel = Ist für Clients."""
        if not self.enable_az:
            return
        self._abort_stats_fetch_and_cooldown()
        try:
            d10 = int(self.az.pos_d10)
        except Exception:
            return
        self.az.compass_target_d10 = d10
        self.az.external_panel_move_active = False
        self.az.target_d10 = d10
        self.az.last_set_sent_target_d10 = d10
        self.az.last_set_sent_ts = time.time()
        if not self.az.referenced:
            return
        self._send_setpos(self.slave_az, d10, axis="AZ")
        self.az.moving = True

    def hold_el_at_current_pos(self) -> None:
        """Wie hold_az_at_current_pos für EL."""
        if not self.enable_el:
            return
        self._abort_stats_fetch_and_cooldown()
        try:
            d10 = int(self.el.pos_d10)
        except Exception:
            return
        self.el.compass_target_d10 = d10
        self.el.external_panel_move_active = False
        self.el.target_d10 = d10
        self.el.last_set_sent_target_d10 = d10
        self.el.last_set_sent_ts = time.time()
        if not self.el.referenced:
            return
        self._send_setpos(self.slave_el, d10, axis="EL")
        self.el.moving = True

    def hold_all_at_current_pos(self) -> None:
        """Beide Achsen: aktuelle Position als SETPOSDG (für PST-Stop von HW/Remote)."""
        self.hold_az_at_current_pos()
        self.hold_el_at_current_pos()

    def stop_az(self):
        if not self.enable_az:
            return
        self._abort_stats_fetch_and_cooldown()
        self._send_simple(self.slave_az, "STOP", "0", expect="ACK_STOP", prio=0)
        self.az.moving = False
        self.az.compass_target_d10 = None

    def stop_el(self):
        if not self.enable_el:
            return
        self._abort_stats_fetch_and_cooldown()
        self._send_simple(self.slave_el, "STOP", "0", expect="ACK_STOP", prio=0)
        self.el.moving = False
        self.el.compass_target_d10 = None

    # -------------------- JOG (Taste halten = Rotor dreht) --------------------
    JOG_REPEAT_S = 0.08  # empfohlenes Wiederholintervall der UI (50–100 ms)
    _JOG_INFLIGHT_MAX_S = 0.35  # ohne Antwort spätestens dann erneut senden (Firmware-Timeout 0,5 s)

    def jog_az(self, direction: int) -> None:
        """AZ-JOG: ``1`` = Richtung 0° (links/CCW), ``2`` = Richtung Achsmaximum (rechts/CW), ``0`` = weich stoppen.

        Die UI ruft bei gehaltener Taste alle ~80 ms ``jog_az(1|2)`` auf; beim Loslassen
        einmal ``jog_az(0)``. Bleibt das Wiederholen aus, stoppt die Firmware selbst
        (``SETJOGTOUT``, Standard 500 ms). Geschwindigkeit über SETPWM, Zielwinkel weiter SETPOSDG.
        Beim Loslassen wird die zuletzt angezeigte Position per SETPOSDG gehalten.
        """
        self._jog_axis("AZ", direction)

    def jog_el(self, direction: int) -> None:
        """EL-JOG: ``1`` = Richtung 0° (nach unten), ``2`` = Richtung Achsmaximum (nach oben), ``0`` = weich stoppen.

        Gleiches Verhalten wie :meth:`jog_az`.
        """
        self._jog_axis("EL", direction)

    def _jog_axis(self, axis: str, direction: int) -> None:
        axu = str(axis).upper()
        is_az = axu == "AZ"
        if not (self.enable_az if is_az else self.enable_el):
            return
        try:
            d = int(direction)
        except (TypeError, ValueError):
            return
        if d not in (0, 1, 2):
            return
        now = time.time()
        ax = self.az if is_az else self.el
        slave = self.slave_az if is_az else self.slave_el
        key = "az" if is_az else "el"
        a_active = f"_jog_{key}_active"
        a_inflight = f"_jog_{key}_inflight_ts"
        a_manual = f"_compass_manual_{key}_ts"
        if d == 0:
            was_active = bool(getattr(self, a_active, False))
            setattr(self, a_active, False)
            setattr(self, a_inflight, 0.0)
            if not was_active:
                return
            self._send_jog(slave, 0, axu)
            # Nach dem Loslassen noch kurz schnell pollen (Ausrollen sichtbar machen).
            setattr(self, f"_jog_{key}_fast_until", now + self._JOG_FAST_POLL_TAIL_S)
            # Der Rotor rollt nach JOG:0 noch aus und wird per SETPOSDG auf die zuletzt
            # angezeigte Ist-Position gehalten. Ist der letzte GETPOSDG-Wert zu alt (kurzer
            # Klick, noch keine Antwort seit dem Drücken), erst eine frische Position abwarten.
            ack = float(getattr(ax, "pos_poll_last_ack_ts", 0.0) or 0.0)
            if (now - ack) <= self._JOG_FRESH_POS_S:
                self._jog_hold_here(axu, now)
            else:
                self._jog_hold_pending_map()[key] = now
                self._jog_force_pos_poll(axu, now)
            return

        self._jog_hold_pending_map().pop(key, None)
        if self._block_drive_until_ready(axu):
            return
        first_run = not bool(getattr(self, a_active, False))
        if first_run:
            self._abort_stats_fetch_and_cooldown()
            try:
                self.clear_foreign_master_follow(ax)
            except Exception:
                pass
        setattr(self, a_active, True)
        setattr(self, a_manual, now)  # manuelle Bedienung hat Vorrang (PST/rotctld 10 s)
        try:
            self.note_setposdg_poll_restrict()
        except Exception:
            pass
        try:
            # Kein festes Ziel: Soll folgt dem Ist, Fahrterkennung läuft über Positionsänderung.
            ax.target_d10 = int(ax.pos_d10)
            ax.last_set_sent_target_d10 = None
            ax.compass_target_d10 = None
            ax.external_panel_move_active = False
            ax.moving = True
            ax.last_motion_ts = now
        except Exception:
            pass
        inflight = float(getattr(self, a_inflight, 0.0) or 0.0)
        if inflight > 0.0 and (now - inflight) < self._JOG_INFLIGHT_MAX_S:
            return  # vorheriges JOG noch unterwegs; nicht den Bus fluten
        setattr(self, a_inflight, now)
        self._send_jog(slave, d, axu)
        if first_run:
            # Sofort eine Position abfragen, damit auch kurze Klicks sichtbar werden.
            self._jog_force_pos_poll(axu, now)

    # Während/kurz nach JOG GETPOSDG deutlich schneller als im normalen Fahrt-Takt (0,25 s).
    _JOG_FAST_POLL_S = 0.08
    _JOG_FAST_POLL_TAIL_S = 1.0
    _JOG_FRESH_POS_S = 0.15  # so jung muss das letzte ACK_GETPOSDG beim Loslassen sein
    _JOG_HOLD_MAX_WAIT_S = 0.6  # frische Position abwarten, dann trotzdem halten

    def _jog_hold_pending_map(self) -> dict:
        m = getattr(self, "_jog_hold_pending", None)
        if m is None:
            m = {}
            self._jog_hold_pending = m
        return m

    def _jog_fast_poll_axis(self, axis_state: AxisState, now: Optional[float] = None) -> bool:
        """True, solange JOG auf dieser Achse läuft (oder gerade losgelassen wurde)."""
        t = time.time() if now is None else float(now)
        for key, ax in (("az", self.az), ("el", self.el)):
            if ax is axis_state:
                if bool(getattr(self, f"_jog_{key}_active", False)):
                    return True
                return t < float(getattr(self, f"_jog_{key}_fast_until", 0.0) or 0.0)
        return False

    def _jog_fast_poll_any(self, now: float) -> bool:
        return self._jog_fast_poll_axis(self.az, now) or self._jog_fast_poll_axis(self.el, now)

    def _jog_force_pos_poll(self, axu: str, now: float) -> None:
        """GETPOSDG sofort einreihen (Next-Due-Gate überspringen)."""
        is_az = axu == "AZ"
        ax = self.az if is_az else self.el
        try:
            ax.pos_poll_next_due_ts = 0.0
            self._poll_pos(
                self.slave_az if is_az else self.slave_el,
                ax,
                axu,
                now,
                expected_period_s=self._JOG_FAST_POLL_S,
                high_priority=True,
            )
        except Exception:
            pass

    def _jog_hold_here(self, axu: str, now: float) -> None:
        """Aktuell angezeigte Ist-Position per SETPOSDG als Ziel halten."""
        is_az = axu == "AZ"
        ax = self.az if is_az else self.el
        slave = self.slave_az if is_az else self.slave_el
        try:
            hold_d10 = int(ax.pos_d10)
        except Exception:
            return
        try:
            ax.compass_target_d10 = None
            ax.external_panel_move_active = False
            ax.target_d10 = hold_d10
            setattr(self, "_compass_manual_az_ts" if is_az else "_compass_manual_el_ts", now)
            self._send_setpos(slave, hold_d10, axis=axu)
            ax.last_set_sent_target_d10 = hold_d10
            ax.last_set_sent_ts = time.time()
            ax.last_motion_ts = now
            ax.moving = True  # Ausrollen/Rückfahrt; Polling setzt moving nach Stillstand zurück
            ax.setposcc_ignore_until_ts = time.time() + _SETPOSCC_SUPPRESS_S
        except Exception:
            pass

    def _tick_jog_hold(self, now: float) -> None:
        """Ausstehendes Halten nach Loslassen: sobald ein GETPOSDG nach dem Loslassen kam."""
        pend = getattr(self, "_jog_hold_pending", None)
        if not pend:
            return
        for key in list(pend.keys()):
            t0 = float(pend.get(key, 0.0) or 0.0)
            ax = self.az if key == "az" else self.el
            ack = float(getattr(ax, "pos_poll_last_ack_ts", 0.0) or 0.0)
            if ack >= t0 or (now - t0) > self._JOG_HOLD_MAX_WAIT_S:
                pend.pop(key, None)
                self._jog_hold_here(key.upper(), now)
            else:
                # Falls noch kein GETPOSDG unterwegs ist, eines anstoßen.
                self._jog_force_pos_poll(key.upper(), now)

    def _send_jog(self, dst: int, direction: int, axis: str = "AZ") -> None:
        line = build(self.master_id, int(dst), "JOG", str(int(direction)))
        is_run = int(direction) in (1, 2)
        is_az = str(axis).upper() == "AZ"
        key = "az" if is_az else "el"
        a_active = f"_jog_{key}_active"
        a_inflight = f"_jog_{key}_inflight_ts"

        def done(tel: Optional[Telegram], err: Optional[str]) -> None:
            if is_run:
                setattr(self, a_inflight, 0.0)
            if err or tel is None:
                return
            cmd_u = str(tel.cmd or "").strip().upper()
            if cmd_u.startswith("NAK_JOG"):
                reason = str(tel.params or "").strip() or "?"
                setattr(self, a_active, False)
                self._jog_last_nak = (reason, time.time())
                try:
                    (self.az if is_az else self.el).moving = False
                except Exception:
                    pass
                now = time.time()
                if (now - float(getattr(self, "_jog_nak_log_ts", 0.0) or 0.0)) > 1.5:
                    self._jog_nak_log_ts = now
                    try:
                        self.log.write("WARN", f"JOG {key.upper()} abgelehnt: {reason}")
                    except Exception:
                        pass

        try:
            self._send_hw_request(
                HwRequest(
                    line=line,
                    expect_prefix="ACK_JOG",
                    timeout_s=0.4,
                    on_done=done,
                    priority=0,
                    dont_disconnect_on_timeout=True,
                )
            )
        except Exception:
            if is_run:
                setattr(self, a_inflight, 0.0)

    def park_all(self) -> None:
        """Parken: jede aktive Achse zur eigenen Parkposition (GETHOMEPOS → SETPOSDG).

        Ein Aufruf bewegt AZ und EL gemeinsam, sofern die Achse aktiviert ist —
        nicht nur die Achse, von deren UI-Button ausgelöst wurde.
        """
        if self.enable_az:
            self.park_az()
        if self.enable_el:
            self.park_el()

    def park_az(self) -> None:
        if not self.enable_az:
            return
        if self._block_drive_until_ready("AZ"):
            return
        self._abort_stats_fetch_and_cooldown()
        if self._drive_to_home_pos("AZ"):
            self._park_pending_az = False
            return
        self._park_pending_az = True
        try:
            self.request_home_pos(az=True, el=False)
        except Exception:
            self._park_pending_az = False

    def park_el(self) -> None:
        if not self.enable_el:
            return
        if self._block_drive_until_ready("EL"):
            return
        self._abort_stats_fetch_and_cooldown()
        if self._drive_to_home_pos("EL"):
            self._park_pending_el = False
            return
        self._park_pending_el = True
        try:
            self.request_home_pos(az=False, el=True)
        except Exception:
            self._park_pending_el = False

    def acknowledge_fault(self, axis: str) -> None:
        """Fehler an einer Achse quittieren (Fehler-Popup).

        Absolut-Encoder (Typ 3/4/5) der *betroffenen Achse*: ``SETREF:0`` (nur Quittierung).
        Encoder Typ 1/2: ``SETREF:1`` (Homing/Quittierung per Homing-Start).
        Ziel ist immer die Slave-Adresse der betroffenen Achse.
        """
        axis_u = str(axis or "").strip().upper()
        if axis_u == "AZ":
            if not self.enable_az:
                return
            dst = int(self.slave_az)
            axis_state = self.az
        elif axis_u == "EL":
            if not self.enable_el:
                return
            dst = int(self.slave_el)
            axis_state = self.el
        else:
            return
        try:
            if not self.hw.is_connected():
                return
        except Exception:
            return

        # EL-Inklinometer bei AZ-Wind: globaler AZ-Typ darf Homing auf EL nicht auslösen.
        start_homing = not self.abs_encoder_no_homing_for_axis(axis_u)
        param = "1" if start_homing else "0"
        try:
            axis_state.compass_target_d10 = None
            axis_state.target_d10 = 0
            axis_state.last_set_sent_target_d10 = None
            axis_state.last_set_sent_ts = 0.0
            axis_state.pos_resync_pending = False
        except Exception:
            pass
        if not start_homing:
            # Optimistisch löschen — sonst öffnet das Popup erneut, solange error_code noch 16 ist.
            try:
                axis_state.error_code = 0
            except Exception:
                pass

        _start_homing = start_homing
        _axis_state = axis_state
        _ctrl = self
        _axis_label = axis_u
        _dst = dst
        line = build(self.master_id, dst, "SETREF", param)

        def _on_done(tel: Optional[Telegram], err: Optional[str]) -> None:
            if err:
                _ctrl.log.write(
                    "WARN", f"{_axis_label} SETREF (Fehler quittieren) -> keine Antwort ({err})"
                )
                _axis_state.ref_poll_active = False
                _axis_state.moving = False
                if _start_homing and callable(_ctrl.on_ref_start_failed):
                    try:
                        _ctrl.on_ref_start_failed(_axis_label)
                    except Exception:
                        pass
                try:
                    _ctrl._poll_err(_dst, _axis_state, _axis_label)
                except Exception:
                    pass
                return
            if tel and (tel.cmd.startswith("ACK_SETREF") or tel.cmd.startswith("ACK_REF")):
                if _start_homing:
                    _axis_state.ref_poll_active = True
                    _axis_state.moving = True
                else:
                    # Absolut: Quittierung — Fehlercode zeitnah nachlesen.
                    _axis_state.ref_poll_active = False
                    _axis_state.moving = False
                    try:
                        _axis_state.error_code = 0
                    except Exception:
                        pass
                    try:
                        _ctrl._poll_err(_dst, _axis_state, _axis_label)
                    except Exception:
                        pass
                return
            _ctrl.log.write(
                "WARN",
                f"{_axis_label} SETREF (Fehler quittieren) -> NAK/unbekannte Antwort: "
                f"{tel.cmd if tel else 'None'}",
            )
            _axis_state.ref_poll_active = False
            _axis_state.moving = False
            if _start_homing and callable(_ctrl.on_ref_start_failed):
                try:
                    _ctrl.on_ref_start_failed(_axis_label)
                except Exception:
                    pass
            try:
                _ctrl._poll_err(_dst, _axis_state, _axis_label)
            except Exception:
                pass

        self._send_hw_request(
            HwRequest(
                line=line,
                expect_prefix="ACK_SETREF",
                timeout_s=1.0,
                on_done=_on_done,
                priority=0,
            )
        )

    def reference_all(self, start_homing: bool = True) -> None:
        """Referenziert alle aktiven Rotoren (AZ und/oder EL laut Config)."""
        if self.enable_az and not self.abs_encoder_no_homing_for_axis("AZ"):
            self.reference_az(start_homing)
        if self.enable_el and not self.abs_encoder_no_homing_for_axis("EL"):
            self.reference_el(start_homing)

    def reference_az(self, start_homing: bool = True) -> None:
        """Referenziert nur AZ.

        moving und ref_poll_active werden erst nach erfolgreichem ACK_SETREF gesetzt.
        Bei Timeout oder NAK wird on_ref_start_failed aufgerufen (aus Hintergrundthread!).
        """
        if self.abs_encoder_no_homing_for_axis("AZ"):
            return
        if start_homing and not self._axis_has_endstops(self.az):
            return
        if not self.enable_az:
            return
        v = "1" if start_homing else "0"
        try:
            self.az.compass_target_d10 = None
            self.az.target_d10 = 0
            self.az.last_set_sent_target_d10 = None
            self.az.last_set_sent_ts = 0.0
            self.az.pos_resync_pending = False
        except Exception:
            pass
        self.az.referenced = False
        # ref_poll_active und moving erst nach ACK setzen (nicht sofort)

        _start_homing = start_homing
        _axis_state = self.az
        _ctrl = self
        line = build(self.master_id, self.slave_az, "SETREF", v)

        def _on_done_az(tel: Optional[Telegram], err: Optional[str]) -> None:
            if err:
                _ctrl.log.write("WARN", f"AZ SETREF -> keine Antwort ({err})")
                _axis_state.ref_poll_active = False
                _axis_state.moving = False
                if callable(_ctrl.on_ref_start_failed):
                    try:
                        _ctrl.on_ref_start_failed("AZ")
                    except Exception:
                        pass
                return
            if tel and (tel.cmd.startswith("ACK_SETREF") or tel.cmd.startswith("ACK_REF")):
                _axis_state.ref_poll_active = True
                if _start_homing:
                    _axis_state.moving = True
            else:
                _ctrl.log.write(
                    "WARN", f"AZ SETREF -> NAK/unbekannte Antwort: {tel.cmd if tel else 'None'}"
                )
                _axis_state.ref_poll_active = False
                _axis_state.moving = False
                if callable(_ctrl.on_ref_start_failed):
                    try:
                        _ctrl.on_ref_start_failed("AZ")
                    except Exception:
                        pass

        self._send_hw_request(
            HwRequest(
                line=line,
                expect_prefix="ACK_SETREF",
                timeout_s=1.0,
                on_done=_on_done_az,
                priority=0,
            )
        )

    def reference_el(self, start_homing: bool = True) -> None:
        """Referenziert nur EL.

        moving und ref_poll_active werden erst nach erfolgreichem ACK_SETREF gesetzt.
        Bei Timeout oder NAK wird on_ref_start_failed aufgerufen (aus Hintergrundthread!).
        """
        if self.abs_encoder_no_homing_for_axis("EL"):
            return
        if start_homing and not self._axis_has_endstops(self.el):
            return
        if not self.enable_el:
            return
        v = "1" if start_homing else "0"
        try:
            self.el.compass_target_d10 = None
            self.el.target_d10 = 0
            self.el.last_set_sent_target_d10 = None
            self.el.last_set_sent_ts = 0.0
            self.el.pos_resync_pending = False
        except Exception:
            pass
        self.el.referenced = False
        # ref_poll_active und moving erst nach ACK setzen (nicht sofort)

        _start_homing = start_homing
        _axis_state = self.el
        _ctrl = self
        line = build(self.master_id, self.slave_el, "SETREF", v)

        def _on_done_el(tel: Optional[Telegram], err: Optional[str]) -> None:
            if err:
                _ctrl.log.write("WARN", f"EL SETREF -> keine Antwort ({err})")
                _axis_state.ref_poll_active = False
                _axis_state.moving = False
                if callable(_ctrl.on_ref_start_failed):
                    try:
                        _ctrl.on_ref_start_failed("EL")
                    except Exception:
                        pass
                return
            if tel and (tel.cmd.startswith("ACK_SETREF") or tel.cmd.startswith("ACK_REF")):
                _axis_state.ref_poll_active = True
                if _start_homing:
                    _axis_state.moving = True
            else:
                _ctrl.log.write(
                    "WARN", f"EL SETREF -> NAK/unbekannte Antwort: {tel.cmd if tel else 'None'}"
                )
                _axis_state.ref_poll_active = False
                _axis_state.moving = False
                if callable(_ctrl.on_ref_start_failed):
                    try:
                        _ctrl.on_ref_start_failed("EL")
                    except Exception:
                        pass

        self._send_hw_request(
            HwRequest(
                line=line,
                expect_prefix="ACK_SETREF",
                timeout_s=1.0,
                on_done=_on_done_el,
                priority=0,
            )
        )

    def set_enc_zero(self, axis: str) -> None:
        """SETENCZERO 1 — Absolut-Encoder in der aktuellen Position auf 0 setzen."""
        axis_u = str(axis or "").strip().upper()
        if not self.abs_encoder_no_homing_for_axis(axis_u):
            return
        if axis_u == "AZ":
            if not self.enable_az:
                return
            dst = int(self.slave_az)
            label = "AZ"
        elif axis_u == "EL":
            if not self.enable_el:
                return
            dst = int(self.slave_el)
            label = "EL"
        else:
            return
        line = build(self.master_id, dst, "SETENCZERO", "1")
        _ctrl = self

        def _on_done(tel: Optional[Telegram], err: Optional[str]) -> None:
            if err:
                _ctrl.log.write("WARN", f"{label} SETENCZERO -> keine Antwort ({err})")
                return
            if tel and tel.cmd.startswith("ACK_SETENCZERO"):
                _ctrl.log.write("INFO", f"{label} Encoder-Nullpunkt gesetzt (SETENCZERO)")
            else:
                _ctrl.log.write(
                    "WARN",
                    f"{label} SETENCZERO -> NAK/unbekannte Antwort: {tel.cmd if tel else 'None'}",
                )

        self._send_hw_request(
            HwRequest(
                line=line,
                expect_prefix="ACK_SETENCZERO",
                timeout_s=1.0,
                on_done=_on_done,
                priority=0,
            )
        )

    def clear_warnings_all(self):
        """Rotor-Warnungen (DELWARN) und ggf. Inklinometer-Ruckfehler (SETINCSHKER:0) löschen."""
        from .rotor_model import WARN_ID_INC_SHOCK

        if self.enable_az:
            self._send_simple(self.slave_az, "DELWARN", "1", expect="ACK_DELWARN", prio=0)
        if self.enable_el:
            self._send_simple(self.slave_el, "DELWARN", "1", expect="ACK_DELWARN", prio=0)

        # Inklinometer-Ruckfehler über Bus quittieren (wie Inklinometer-Config „Löschen“)
        try:
            inc = bool(self.inclinometer_connected())
        except Exception:
            inc = False
        if inc:
            if self.enable_el:
                self._send_simple(
                    self.slave_el, "SETINCSHKER", "0", expect="ACK_SETINCSHKER", prio=0
                )
                try:
                    self.el.inc_shock = False
                    self.el.warnings.discard(int(WARN_ID_INC_SHOCK))
                except Exception:
                    pass
            elif self.enable_az:
                self._send_simple(
                    self.slave_az, "SETINCSHKER", "0", expect="ACK_SETINCSHKER", prio=0
                )
                try:
                    self.az.inc_shock = False
                    self.az.warnings.discard(int(WARN_ID_INC_SHOCK))
                except Exception:
                    pass
        else:
            # Auch ohne Typ-4-Erkennung lokale Bridge-Warnung entfernen, falls gesetzt
            for ax in (self.az, self.el):
                try:
                    if bool(getattr(ax, "inc_shock", False)):
                        ax.inc_shock = False
                        ax.warnings.discard(int(WARN_ID_INC_SHOCK))
                except Exception:
                    pass

    def set_pwm_all(self, pwm_pct: float):
        self.set_pwm_az(pwm_pct)
        self.set_pwm_el(pwm_pct)

    def _set_pwm(self, dst: int, axis_state: AxisState, pwm_pct: float, axis_label: str):
        pwm_pct = max(0.0, min(100.0, float(pwm_pct)))
        v = f"{pwm_pct:.1f}".replace(".", ",")
        self._send_simple(dst, "SETPWM", v, expect="ACK_SETPWM", prio=0)
        # Optimistisches UI-Update: GETPWM kommt nur alle ~2s.
        try:
            axis_state.telemetry.pwm_max_pct = float(pwm_pct)
        except Exception:
            pass

    def set_pwm_az(self, pwm_pct: float):
        if not self.enable_az:
                return
        self._set_pwm(self.slave_az, self.az, pwm_pct, "AZ")

    def set_pwm_el(self, pwm_pct: float):
        if not self.enable_el:
            return
        self._set_pwm(self.slave_el, self.el, pwm_pct, "EL")

