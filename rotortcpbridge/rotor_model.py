from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Set, Optional

from .angle_utils import is_az_pos_at_full_circle_d10, shortest_delta_deg

# Synthetische Bridge-Warnung (nicht aus Rotor-GETWARN); bleibt bei GETWARN-Clear erhalten.
WARN_ID_INC_SHOCK = 100

WARNINGS = {
    0: ("SW_NONE", "Keine Warnung", "-"),
    1: (
        "SW_IS_SOFT",
        "Strom-Warnung (Soft-Limit erreicht)",
        "Limits prüfen / IWARN / Mechanik prüfen",
    ),
    2: (
        "SW_WIND_GUST",
        "Windböe / kurzfristig stark erhöhte Last",
        "Bei Dauer: Schwellwerte oder Mechanik prüfen",
    ),
    3: ("SW_DRAG_INCREASE", "Gleichmäßig mehr Reibung", "Kälte/Schmierstoff/Getriebe prüfen"),
    4: ("SW_DRAG_DECREASE", "Gleichmäßig weniger Reibung", "Kann auf 'Last fehlt' hinweisen"),
    5: ("SW_TEMP_AMBIENT_HIGH", "Umgebung zu warm", "Warnschwelle / Schutz / Belüftung prüfen"),
    6: ("SW_TEMP_MOTOR_HIGH", "Motor zu warm", "Warnschwelle / Pausen / Last reduzieren"),
    7: (
        "SW_DRV_ILIMIT",
        "DRV8701E: interne Strombegrenzung (SNSOUT LOW während Ansteuerung)",
        "Kein Hard-Stop — nur Warnung. Last prüfen, I-Limit am DRV, Spitzenstrom beim Anfahren.",
    ),
    WARN_ID_INC_SHOCK: (
        "SW_INC_SHOCK",
        "Inklinometer: Ruck-Fehler (GETINCSHKER)",
        "Wenn der Sensor zu sensibel eingestellt ist, kann es zu dieser Meldung kommen, "
        "oder die Mechanik hat Probleme, oder sie wurde durch starken Wind verursacht. "
        "Rotor/Antenne prüfen und Einstellungen nach Bedarf anpassen.",
    ),
}


def warning_info(wid: int) -> tuple[str, str, str]:
    """Warnungs-ID -> (Name, Bedeutung, Was tun?)."""
    try:
        w = int(wid)
    except Exception:
        w = 0
    name, meaning, todo = WARNINGS.get(w, ("SW_UNKNOWN", "Unbekannt", "-"))
    if w == int(WARN_ID_INC_SHOCK):
        try:
            from .i18n import t

            m = str(t("warn.inc_shock_meaning", fallback=str(meaning)))
            tip = str(t("warn.inc_shock_tip", fallback=str(todo)))
            return "SW_INC_SHOCK", m, tip
        except Exception:
            pass
    if w == 7:
        try:
            from .i18n import t

            m = str(t("warn.drv_ilimit_meaning", fallback=str(meaning)))
            tip = str(t("warn.drv_ilimit_tip", fallback=str(todo)))
            return "SW_DRV_ILIMIT", m, tip
        except Exception:
            pass
    return str(name), str(meaning), str(todo)


# Fehlercodes: es gibt in der Praxis (leider) mehrere Firmware-/Dokumentationsstände.
# Wir unterstützen daher zwei Tabellen:
# - ERROR_DETAILS_DOC: Codes wie vom User beschrieben (0001, 0002, ...).
# - ERROR_DETAILS_LEGACY: Codes wie im bisherigen Projekt (10/11/12/15/16/17/...).
#
# Format: (name, ursache_typisch, was_tun, wie_loeschen)
ERROR_DETAILS_DOC: dict[int, tuple[str, str, str, str]] = {
    0: ("SE_NONE", "-", "-", "-"),
    1: (
        "ERR_HOME_TIMEOUT",
        "Homing‑Phase überschreitet HOMETIMEOUT.",
        "Endschalter/Counts/HOMETIMEOUT prüfen und ggf. Mechanik prüfen.",
        "SETREF (quittiert)",
    ),
    2: (
        "ERR_MOVE_TIMEOUT",
        "Positionsfahrt überschreitet MOVETIMEOUT.",
        "Mechanik/Last prüfen, MOVETIMEOUT anpassen.",
        "SETREF (quittiert)",
    ),
    3: (
        "ERR_NOT_HOMED",
        "Positionsfahrt angefordert, aber Homing nicht durchgeführt.",
        "Erst referenzieren (Homing starten).",
        "SETREF",
    ),
    12: (
        "ERR_OVERCURRENT",
        "Überstrom erkannt (IMAX überschritten unter Berücksichtigung von OCHOLD/OCIGN).",
        "Mechanik prüfen, IMAX/Grace/Hold/OCHOLD/OCIGN prüfen.",
        "SETREF (quittiert)",
    ),
    13: (
        "ERR_JAM_DETECTED",
        "Blockade: zu geringe Bewegung innerhalb JAM‑Fenster.",
        "Mechanik/Haftreibung prüfen, JAM‑Parameter prüfen/anpassen.",
        "SETREF (quittiert)",
    ),
    14: (
        "ERR_DEADMAN_TIMEOUT",
        "Deadman‑Timeout: keine gültige RS485‑Anfrage innerhalb des Zeitfensters.",
        "Master/Bridge prüfen: Keepalive/Deadman‑Intervall anpassen.",
        "SETREF (quittiert) / Deadman anpassen",
    ),
    17: (
        "ERR_MOTOR_BEGIN_FAILED",
        "PWM/Driver‑(Re)Initialisierung fehlgeschlagen (z. B. nach SETPWMF/SETINVERT).",
        "PWM/Driver-Config prüfen, ggf. neu starten/Spannung prüfen.",
        "SETREF (quittiert)",
    ),
}

ERROR_DETAILS_LEGACY: dict[int, tuple[str, str, str, str]] = {
    0: ("SE_NONE", "Kein Fehler", "-", "-"),
    10: (
        "SE_TIMEOUT",
        "Deadman/Keepalive (Fehlercode 10 aus GETERR — kein App-Bus-Timeout)",
        "Firmware: zu lange keine gültigen Befehle während Bewegung; Log kann trotzdem Telegramme zeigen.",
        "SETREF (quittiert) / Deadman anpassen",
    ),
    11: (
        "SE_ENDSTOP",
        "Endschalter blockiert Fahrtrichtung",
        "Es soll in Richtung eines aktiven Endschalters gefahren werden.",
        "Richtung/Endschalter/Offset prüfen, dann SETREF",
    ),
    12: (
        "SE_NSTOP_CMD",
        "NSTOP (Not-Aus) per RS485",
        "Not-Stop Kommando empfangen.",
        "Ursache im Master, dann SETREF",
    ),
    15: (
        "SE_IS_HARD",
        "Strom-Hardlimit",
        "Zu hoher Motorstrom länger als Hold.",
        "Mechanik prüfen, IMAX/Grace/Hold prüfen, dann SETREF",
    ),
    16: (
        "SE_STALL",
        "Stall: Encoder bewegt sich nicht",
        "PWM an, aber zu wenige Encoder-Counts im Timeout.",
        "Mechanik/Haftreibung, MINPWM/KICK/STALLTIMEOUT anpassen, dann SETREF",
    ),
    17: (
        "SE_HOME_FAIL",
        "Homing fehlgeschlagen",
        "Timeout in Homing-Phase oder Endschalterproblem.",
        "Endschalter, Counts-Parameter, HOMETIMEOUT prüfen, dann SETREF",
    ),
    18: (
        "SE_POS_TIMEOUT",
        "Positionsfahrt Timeout",
        "Ziel nicht innerhalb posTimeoutMs erreicht (z.B. zu wenig PWM, Rampen zu weich, Mechanik blockiert).",
        "SETPOSTIMEOUT erhöhen",
    ),
    19: (
        "ERR_DRV_NFAULT",
        "DRV8701E Hardwarefehler (nFAULT LOW, ~20 ms entprellt). Nur DRV-Platine, nicht BTN8982.",
        "Treiber-Überstrom/-temperatur, Kurzschluss, Versorgung oder Chip-Fault prüfen. "
        "Nicht verwechseln mit Warnung 7 (DRV_ILIMIT/SNSOUT) — die stoppt nicht.",
        "SETREF:0 (nur ERR löschen) oder SETREF:1 (inkl. Homing; Typ 5 Soft-Ref). "
        "Ursache vorher beheben, sonst kommt der Fehler sofort wieder.",
    ),
}

# Backwards compatibility: bisherige Imports erwarten ERRORS.
ERRORS = {k: (v[0], v[1]) for k, v in ERROR_DETAILS_LEGACY.items()}


def error_info(code: int) -> tuple[str, str]:
    """Fehlercode -> (Name, Text) für UI (Popup + Statusfeld). Texte aus de/en-Locales."""
    from .error_popup_text import error_popup_text

    return error_popup_text(code)


# SmoothDamp smoothTime (s): größer = weicher / träger (Unity Mathf.SmoothDamp).
# Idle-Pfad / Fallback; während Fahrt: Segment-Interpolation zwischen GETPOSDG (ohne Overshoot).
_SMOOTH_TIME_DYNAMIC_S = 0.20
_SMOOTH_TIME_IDLE_S = 0.42
# Max. Geschwindigkeit der Anzeige (0,1°/s); verhindert Ruckler bei großen dt.
_SMOOTH_MAX_SPEED_DYNAMIC_D10_S = 3200.0
_SMOOTH_MAX_SPEED_IDLE_D10_S = 900.0
# Sprung größer als dieses Δ (0,1°-Einheiten) → Anzeige + Geschwindigkeit sofort zurücksetzen.
_SMOOTH_SNAP_D10 = 500
# Dauer der Anzeige-Interpolation vom aktuellen Ist zum neuen GETPOSDG-Sample.
_INTERP_DUR_MIN_S = 0.12
_INTERP_DUR_MAX_S = 0.55
_INTERP_SAMPLE_DT_MIN_S = 0.02
_INTERP_SAMPLE_DT_MAX_S = 1.5


def _smooth_delta_d10(wrap_360: bool, smooth_f: float, target: float) -> float:
    """Differenz smooth → target; AZ kürzester Kreisweg (nur bei wrap_360), sonst linear."""
    target_f = float(target)
    if wrap_360:
        # 360,0° (3600) und 0° (0) sind peilungsgleich, aber nach Homing ohne
        # Rückfahrt meldet die Hardware 360,0 — Glättung darf nicht bei smooth≈0 stehen bleiben.
        if is_az_pos_at_full_circle_d10(int(round(target_f))) and smooth_f < 3600.0:
            return target_f - float(smooth_f)
        if smooth_f >= 3600.0 and target_f < 3600.0:
            return target_f - float(smooth_f)
        return shortest_delta_deg(smooth_f * 0.1, target_f * 0.1) * 10.0
    return target_f - float(smooth_f)


def _clamp_smooth_d10f(axis: "AxisState", value: float) -> float:
    """Anzeige-Glättung begrenzen: EL 0..pos_max (90°/180°), AZ erweitert 0..pos_max, sonst unverändert."""
    if bool(getattr(axis, "position_wrap_360", True)):
        return float(value)
    try:
        mx = int(getattr(axis, "pos_max_d10", 3600) or 3600)
    except Exception:
        mx = 3600
    # AZ mit erweitertem Bereich: pos_max_d10 > 3600.
    if mx > 3600:
        return max(0.0, min(float(mx), float(value)))
    # EL / Nicht-Wrap: 900 (90°), 1800 (180°) oder 3600 (360°); sonst Fallback 90°.
    el_limit = float(mx) if 0 < mx <= 3600 else 900.0
    return max(0.0, min(el_limit, float(value)))


def _smooth_damp_scalar(
    current: float,
    target: float,
    current_velocity: float,
    smooth_time: float,
    max_speed: float,
    delta_time: float,
) -> tuple[float, float]:
    """Unity Mathf.SmoothDamp — kritisch gedämpft, ohne Überschwingen über ``target``."""
    st = max(0.0001, float(smooth_time))
    omega = 2.0 / st
    dt = float(delta_time)
    x = omega * dt
    exp = 1.0 / (1.0 + x + 0.48 * x * x + 0.235 * x * x * x)
    change = float(current) - float(target)
    original_to = float(target)
    max_change = float(max_speed) * st
    change = max(-max_change, min(max_change, change))
    target_adj = float(current) - change
    temp = (float(current_velocity) + omega * change) * dt
    new_vel = (float(current_velocity) - omega * temp) * exp
    output = target_adj + (change + temp) * exp
    if ((original_to - float(current)) > 0.0) == (output > original_to):
        output = original_to
        if abs(dt) > 1e-12:
            new_vel = (output - original_to) / dt
        else:
            new_vel = 0.0
    return output, new_vel


@dataclass
class AxisTelemetry:
    temp_ambient_c: Optional[float] = None
    temp_motor_c: Optional[float] = None
    wind_kmh: Optional[float] = None
    wind_dir_deg: Optional[float] = None
    wind_beaufort: Optional[int] = None  # 0–12, von GETBEAUFORT
    pwm_max_pct: Optional[float] = None
    pwm_min_pct: Optional[float] = None


@dataclass
class AxisState:
    pos_d10: int = 0
    # Geglättete Anzeige (Kompass/UI); Rohwert bleibt ``pos_d10``.
    smooth_pos_d10: int = 0
    smooth_pos_d10f: float = 0.0
    # Zeitstempel des letzten GETPOSDG-Samples (u. a. für moving/stop_confirm-Logik).
    _last_sample_ts: float = 0.0
    # Letzter Zeitpunkt mit echter Positionsänderung (>0,1°).
    # Für Polling-Umschaltung: schnell nur bei realer Bewegung, nicht nur bei gesetztem moving-Flag.
    last_motion_ts: float = 0.0
    target_d10: int = 0
    # Kompass-Soll aus Bus (SETPOSCC, z. B. Encoder-Panel): nur Anzeige; SETPOSDG/PST/manuell setzen das zurück.
    compass_target_d10: Optional[int] = None
    # SETPOSDG vom externen Controller (z. B. Bus-Master #2): während Fahrt kein Soll in UI, nur Ist.
    external_panel_move_active: bool = False
    # Anderer PC-/App-Master führt diese Achse: eigenes Polling pausieren bis Ziel erreicht.
    foreign_follow_active: bool = False
    foreign_follow_last_rx_ts: float = 0.0
    referenced: bool = False
    # True sobald ein GETREF-ACK (0 oder 1) vom aktuellen Rotor vorliegt.
    ref_status_known: bool = False
    # GETENDSTC: 0 = keine Endschalter (kein Homing), 1/2 = Endschalter vorhanden.
    endstc: Optional[int] = None
    endstc_known: bool = False
    moving: bool = False
    # GETMOVE: None = noch nicht erkannt, True = Firmware liefert GETMOVE,
    # False = nicht unterstützt (NAK) → Heuristik aus GETPOSDG.
    getmove_supported: Optional[bool] = None
    error_code: int = 0
    warnings: Set[int] = field(default_factory=set)
    # Inklinometer GETINCSHKER=1 (Bridge-Warnung WARN_ID_INC_SHOCK)
    inc_shock: bool = False
    ref_poll_active: bool = False
    # Korrekturwinkel (GETDGCAL/SETDGCAL) in 0,1°; None = noch nicht gelesen
    dgcal_d10: Optional[int] = None
    online: bool = False
    last_rx_ts: float = 0.0
    telemetry: AxisTelemetry = field(default_factory=AxisTelemetry)
    # Letztes gesendetes Ziel (0,1°). Damit wir SETPOSDG nicht dauernd wiederholen.
    last_set_sent_target_d10: Optional[int] = None
    last_set_sent_ts: float = 0.0
    # SETPOSCC vom Bus kurz nach SETPOSDG ignorieren (Encoder-Spam vs. neues Motorziel).
    setposcc_ignore_until_ts: float = 0.0
    # Interne Entprellung für "steht am Ziel": erst nach mehreren stabilen Samples
    # wird moving=False gesetzt (sonst stockt die Anzeige beim Überschleifen).
    stop_confirm_samples: int = 0
    # True = AZ (0..360° kürzester Weg); False = EL (linear) oder AZ mit MAXDG>360.
    position_wrap_360: bool = True
    # GETMAXDG als 0,1°-Einheiten (Default 360,0°). Bei >3600: erweiterter Bereich.
    pos_max_d10: int = 3600
    # GETARRTOL Ankunftstoleranz in Grad. None = noch nicht vom Rotor gelesen.
    arrtol_deg: Optional[float] = None
    # GETHOMEPOS / Parkposition (0,1°). None = noch nicht vom Rotor gelesen.
    home_pos_d10: Optional[int] = None
    _last_smooth_render_ts: float = 0.0
    # Geschwindigkeit der Anzeige (0,1°/s) für SmoothDamp (Idle/Fallback).
    _smooth_vel_f: float = 0.0
    # Segment-Interpolation: aktueller Anzeige-Ist → neues GETPOSDG (nie über das Sample hinaus).
    _interp_from_d10f: float = 0.0
    _interp_to_d10f: float = 0.0
    _interp_start_ts: float = 0.0
    _interp_dur_s: float = 0.0

    # GETPOSDG: Coalescing in _poll_pos verhindert, dass sich GETPOSDG während
    # SETPOSDG-Bursts in der TX-Queue stauen (sonst friert der Ist-Zeiger ein
    # und alle aufgestauten ACKs kommen erst nach Burst-Ende als Batch). Flag
    # wird beim Enqueuen gesetzt und in _on_async_tel bei ACK_GETPOSDG wieder
    # freigegeben; Watchdog über pos_poll_sent_ts (0,9 s) verhindert Hänger.
    pos_poll_inflight: bool = False
    pos_poll_sent_ts: float = 0.0
    pos_poll_last_ack_ts: float = 0.0
    pos_poll_last_rtt_s: float = 0.0
    pos_poll_rtt_ema_s: float = 0.0
    pos_poll_next_due_ts: float = 0.0
    pos_poll_motion_fast: bool = False
    # Nach Homing-Ende: nächstes GETPOSDG ohne Sprung-Filter, Anzeige sofort nachziehen.
    pos_resync_pending: bool = False
    # Sprungfilter verworf mehrere Samples, Hardware meldet aber kohärent neu → Resync.
    pos_reject_streak: int = 0
    pos_reject_last_d10: Optional[int] = None
    pos_poll_expected_period_s: float = 0.2
    # Nach Ankunft am Ziel: einmaliges GETPOSDG nach kurzer Pause (Settle-Wert).
    pos_settle_poll_due_ts: float = 0.0

    # Kalibrier-Bins (GETCALBINS): 72 Stromwerte in mV pro Richtung, je STAGE 1–3
    # (SETCALPWM1/2/3, Default 40/70/100 % PWM). GETCALSTATE: state;progress;stage —
    # state 0=IDLE, 1=RUNNING, 2=DONE, 3=ABORT; stage 0=inaktiv, 1–3=Stufe.
    # Nach erfolgreicher Kalibrierung geht die Firmware oft wieder auf IDLE;
    # gespeicherte CAL bleibt über GETCALVALID=1 gültig — Bins nicht löschen.
    cal_state: int = 0
    cal_progress: int = 0  # GETCALSTATE Fortschritt 0..100 (über alle 3 Stufen)
    cal_stage: int = 0  # GETCALSTATE STAGE 0..3
    cal_valid: Optional[bool] = None  # GETCALVALID: None=unbekannt, True/False
    # Index 0..2 = STAGE 1..3; jedes Element Liste mit 72 Werten oder None
    cal_bins_stage_cw: list = field(default_factory=lambda: [None, None, None])
    cal_bins_stage_ccw: list = field(default_factory=lambda: [None, None, None])
    # Alias STAGE 3 (100 % PWM) — Abwärtskompatibilität Heatmap/ältere UI
    cal_bins_cw: Optional[list] = None  # DIR=1, 72 Werte
    cal_bins_ccw: Optional[list] = None  # DIR=2, 72 Werte
    # Live-Bins (GETLIVEBINS): 72 aktuelle Stromwerte in mV pro Richtung
    live_bins_cw: Optional[list] = None
    live_bins_ccw: Optional[list] = None
    # ACC-Bins (GETACCBINS): 72 schnelle aktuelle Last-Bins (reagiert schneller als LIVE)
    acc_bins_cw: Optional[list] = None
    acc_bins_ccw: Optional[list] = None
    # Antennen-Versätze (GETANTOFF1–3): 0–360° pro Antenne
    antoff1: Optional[float] = None
    antoff2: Optional[float] = None
    antoff3: Optional[float] = None
    # Antennen-Öffnungswinkel (GETANGLE1–3): 0–360° pro Antenne
    angle1: Optional[float] = None
    angle2: Optional[float] = None
    angle3: Optional[float] = None
    # Dipol-Flags (GETANTDP1–3): 0/1 pro Antenne
    antdp1: Optional[bool] = None
    antdp2: Optional[bool] = None
    antdp3: Optional[bool] = None
    # Antennen-Reichweite (GETANTDIS1–3): 0..99999 pro Antenne
    antdis1: Optional[int] = None
    antdis2: Optional[int] = None
    antdis3: Optional[int] = None
    # Antennen-Anzeigenamen (GETANTNAME1–3), max. 9 Zeichen
    antname1: Optional[str] = None
    antname2: Optional[str] = None
    antname3: Optional[str] = None
    # Masthöhe in Metern (GETMASTHEIGHT / SETMASTHEIGHT), 0…9999
    mast_height_m: Optional[float] = None

    def clear_getposdg_jump_reject(self) -> None:
        self.pos_reject_streak = 0
        self.pos_reject_last_d10 = None

    def note_getposdg_jump_reject(self, new_pos_d10: int) -> bool:
        """Sprungfilter-Ablehnung: True wenn Serie kohärent → lokales pos_d10 resyncen."""
        nxt = int(new_pos_d10)
        last = self.pos_reject_last_d10
        max_step_d10 = 150.0  # 15° zwischen verworfenen Samples
        if last is not None:
            if self.position_wrap_360:
                step_d10 = abs(shortest_delta_deg(last / 10.0, nxt / 10.0)) * 10.0
            else:
                step_d10 = abs(float(nxt - int(last)))
            if step_d10 <= max_step_d10:
                self.pos_reject_streak = int(self.pos_reject_streak) + 1
            else:
                self.pos_reject_streak = 1
        else:
            self.pos_reject_streak = 1
        self.pos_reject_last_d10 = nxt
        return int(self.pos_reject_streak) >= 2

    def _clear_interp_segment(self) -> None:
        self._interp_from_d10f = float(int(self.pos_d10))
        self._interp_to_d10f = float(int(self.pos_d10))
        self._interp_start_ts = 0.0
        self._interp_dur_s = 0.0

    def update_position_sample(
        self, new_pos_d10: int, sample_ts: Optional[float] = None, expected_period_s: float = 0.2
    ) -> None:
        """GETPOSDG: Rohposition setzen; UI interpoliert vom aktuellen Ist zum Sample (ohne Overshoot)."""
        try:
            period = float(expected_period_s)
        except Exception:
            period = 0.2
        if period <= 0.0:
            period = 0.2
        self.pos_poll_expected_period_s = period
        self.clear_getposdg_jump_reject()
        prev = int(self.pos_d10)
        prev_ts = float(self._last_sample_ts)
        try:
            ts = float(sample_ts) if sample_ts is not None else 0.0
        except Exception:
            ts = 0.0
        if ts <= 0.0:
            ts = time.time()
        nxt = int(new_pos_d10)
        jump = abs(_smooth_delta_d10(self.position_wrap_360, float(prev), float(nxt)))
        self._last_sample_ts = ts
        self.pos_d10 = nxt
        # Erste Anzeige oder großer Sprung: hart setzen (kein Lerp von 0° über Kurzweg).
        if jump >= float(_SMOOTH_SNAP_D10) or self._last_smooth_render_ts <= 0.0:
            self.smooth_pos_d10f = float(nxt)
            self.smooth_pos_d10 = int(nxt)
            self._smooth_vel_f = 0.0
            self._clear_interp_segment()
            if jump >= float(_SMOOTH_SNAP_D10):
                self._last_smooth_render_ts = 0.0
            return
        # Start = aktuelle Anzeige (kein Zurückspringen); Ende = neues Sample (nie darüber hinaus).
        from_f = float(self.smooth_pos_d10f)
        dur = period
        if prev_ts > 0.0:
            dt_s = float(ts) - prev_ts
            if _INTERP_SAMPLE_DT_MIN_S <= dt_s <= _INTERP_SAMPLE_DT_MAX_S:
                dur = dt_s
        dur = max(float(_INTERP_DUR_MIN_S), min(float(_INTERP_DUR_MAX_S), float(dur)))
        self._interp_from_d10f = from_f
        self._interp_to_d10f = float(nxt)
        self._interp_start_ts = ts
        self._interp_dur_s = dur
        self._smooth_vel_f = 0.0

    def apply_position_resync(self, new_pos_d10: int, sample_ts: Optional[float] = None) -> None:
        """Homing beendet: Ist/Soll ohne Glättung auf die Hardware-Position setzen."""
        d10 = int(new_pos_d10)
        try:
            ts = float(sample_ts) if sample_ts is not None else time.time()
        except Exception:
            ts = time.time()
        self._last_sample_ts = ts
        self.pos_d10 = d10
        self.smooth_pos_d10f = float(d10)
        self.smooth_pos_d10 = d10
        self._last_smooth_render_ts = 0.0
        self._smooth_vel_f = 0.0
        self._clear_interp_segment()
        self.target_d10 = d10
        self.last_set_sent_target_d10 = d10
        self.last_set_sent_ts = ts
        self.pos_resync_pending = False
        self.clear_getposdg_jump_reject()

    def _in_dynamic_smoothing(self) -> bool:
        """Fahrt oder Referenz-Polling: schnelleres Nachführen wie bei Bewegung."""
        try:
            if bool(getattr(self, "moving", False)):
                return True
        except Exception:
            pass
        try:
            if bool(getattr(self, "ref_poll_active", False)):
                return True
        except Exception:
            pass
        return False

    def get_smoothed_pos_d10(self, now_ts: Optional[float] = None) -> int:
        """Geglätteter Istwert (0,1°), für UI/Kompass."""
        v = float(self.get_smoothed_pos_d10f(now_ts))
        vi = int(round(v))
        self.smooth_pos_d10 = vi
        return vi

    def get_smoothed_pos_d10f(self, now_ts: Optional[float] = None) -> float:
        """Anzeige-Ist: Segment-Lerp zwischen GETPOSDG (ohne Overshoot), sonst SmoothDamp.

        AZ: Ziel entlang kürzestem Kreisbogen; EL: linear, Anzeige 0..90° begrenzt.
        """
        now = float(now_ts) if now_ts is not None else time.time()
        tgt_f = float(int(self.pos_d10))

        if self._last_smooth_render_ts <= 0.0 and self._interp_dur_s <= 0.0:
            self._last_smooth_render_ts = now
            self.smooth_pos_d10f = tgt_f
            self._smooth_vel_f = 0.0
            self.smooth_pos_d10 = int(round(self.smooth_pos_d10f))
            return self.smooth_pos_d10f

        # Aktives Interpolations-Segment: nur bis zum letzten Sample, nie darüber hinaus.
        if self._interp_dur_s > 0.0 and self._interp_start_ts > 0.0:
            u = (now - float(self._interp_start_ts)) / float(self._interp_dur_s)
            if u <= 0.0:
                self.smooth_pos_d10f = float(self._interp_from_d10f)
            elif u >= 1.0:
                self.smooth_pos_d10f = float(self._interp_to_d10f)
            else:
                delta = _smooth_delta_d10(
                    self.position_wrap_360,
                    float(self._interp_from_d10f),
                    float(self._interp_to_d10f),
                )
                self.smooth_pos_d10f = float(self._interp_from_d10f) + float(delta) * float(u)
            self._last_smooth_render_ts = now
            self._smooth_vel_f = 0.0
            self.smooth_pos_d10f = _clamp_smooth_d10f(self, float(self.smooth_pos_d10f))
            self.smooth_pos_d10 = int(round(self.smooth_pos_d10f))
            return self.smooth_pos_d10f

        dt_raw = now - self._last_smooth_render_ts
        if dt_raw < 0.0:
            self._last_smooth_render_ts = now
            dt = 0.0
        else:
            dt = min(dt_raw, 0.12)
            self._last_smooth_render_ts = now

        cur = float(self.smooth_pos_d10f)
        err = _smooth_delta_d10(self.position_wrap_360, cur, tgt_f)
        if abs(err) >= float(_SMOOTH_SNAP_D10):
            self.smooth_pos_d10f = tgt_f
            self._smooth_vel_f = 0.0
        else:
            target_lin = cur + float(err)
            dyn = self._in_dynamic_smoothing()
            st = _SMOOTH_TIME_DYNAMIC_S if dyn else _SMOOTH_TIME_IDLE_S
            mx = _SMOOTH_MAX_SPEED_DYNAMIC_D10_S if dyn else _SMOOTH_MAX_SPEED_IDLE_D10_S
            new_x, new_v = _smooth_damp_scalar(cur, target_lin, float(self._smooth_vel_f), st, mx, dt)
            self.smooth_pos_d10f = new_x
            self._smooth_vel_f = float(new_v)

        self.smooth_pos_d10f = _clamp_smooth_d10f(self, float(self.smooth_pos_d10f))

        self.smooth_pos_d10 = int(round(self.smooth_pos_d10f))
        return self.smooth_pos_d10f
