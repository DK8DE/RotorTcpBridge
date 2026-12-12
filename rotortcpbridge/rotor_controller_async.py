"""Asynchrone Telegramm-Verarbeitung (Antworten ohne pending Request)."""

from __future__ import annotations

import time

from .angle_utils import shortest_delta_deg
from .rs485_protocol import BROADCAST_DST, Telegram
from .rotor_model import WARN_ID_INC_SHOCK, AxisState
from .rotor_controller_polling import _RotorPollingHost
from .rotor_parse_utils import (
    parse_float,
    parse_float_any,
    parse_getposdg_ist_deg,
    parse_getposdg_ist_d10,
    parse_int,
    parse_setposcc_params,
)

# GETPOSDG wird ohne Inflight oft hintereinander gesendet; veraltete ACKs würden sonst die Ist-Position
# „teleportieren“ (z. B. kurz 0°) und Soll/UI durcheinanderbringen.
_GETPOSDG_MAX_ONE_SHOT_DELTA_DEG_AZ = 75.0
_GETPOSDG_MAX_ONE_SHOT_DELTA_D10_EL = 750  # 75° linear, EL-Bereich 0..90°


class RotorControllerAsyncMixin(_RotorPollingHost):
    """Dispatch für eingehende ACK/NAK ohne zugeordneten HwRequest."""

    def _hw_pending_expect_upper(self) -> str:
        """Erwartetes ACK-Präfix des aktuellen HwRequest (für Async vs. Pending-Zuordnung)."""
        hw = getattr(self, "hw", None)
        if hw is None:
            return ""
        try:
            with hw._lock:
                p = hw._pending
        except Exception:
            return ""
        return (getattr(p, "expect_prefix", None) or "").strip().upper()

    def _tel_dst_allowed(self, tel: Telegram) -> bool:
        """Eigene Antworten (dst = unsere Master-ID) oder Antworten der konfigurierten Slaves an einen fremden Master."""
        try:
            d = int(tel.dst)
            s = int(tel.src)
            mid = int(self.master_id)
            cmd_u = str(tel.cmd or "").strip().upper()
            # SETPOSCC kann je nach Setup an unterschiedliche DST laufen (z. B. Controller-/PC-Master).
            # Die eigentliche Achszuordnung erfolgt später in _on_async_tel über dst/rotor_id-Parameter.
            # Deshalb hier nicht hart auf DST filtern, sonst gehen valide TCP-Mitschnitte verloren.
            if cmd_u == "SETPOSCC":
                return True
            # SETASELECT: SRC beliebig (jeder Master); DST kann AZ, Broadcast, unsere Master-ID
            # oder eine fremde Master-ID sein — Filter erst im Handler anhand Params 1..3.
            if cmd_u == "SETASELECT" or cmd_u.startswith("ACK_SETASELECT"):
                return True
            if d == mid:
                return True
            saz = int(self.slave_az)
            sel = int(self.slave_el)
            if (s == saz or s == sel) and d != mid:
                return True
            # SETPOSDG an unseren Rotor (Mitschnitt; auch bei gleicher Master-ID wie wir,
            # z. B. zweiter Rechner / Echo auf dem Bus – Ziel muss trotzdem ins UI)
            if cmd_u == "SETPOSDG" and (d == saz or d == sel):
                return True
            # Broadcast-Fehler #SRC:255:ERR:code:CS$ (Firmware meldet ohne GETERR)
            if cmd_u == "ERR" and d == int(BROADCAST_DST) and (s == saz or s == sel):
                return True
            return False
        except Exception:
            return True

    # -------------------- Async telegram handler --------------------
    def _on_async_tel(self, tel: Telegram) -> None:  # pyright: ignore[reportGeneralTypeIssues]
        # Asynchrone ACK/NAK aus Polling (wenn Requests ohne pending gesendet werden).
        if not self._tel_dst_allowed(tel):
            return
        cmd_u = str(tel.cmd or "").strip().upper()

        def _aselect_slot_from_params(raw: object) -> int | None:
            """Antenne 1..3 aus PARAMS; SRC/DST egal (jeder Master)."""
            try:
                # Erster Zahlenwert (auch „2,00“ / „2;20“)
                n = parse_int(str(raw or "").strip().split(";")[0])
            except Exception:
                n = None
            if n is None:
                try:
                    n = parse_int(str(raw or "").strip().split(":")[0])
                except Exception:
                    n = None
            if n is not None and 1 <= int(n) <= 3:
                return int(n)
            return None

        # SETASELECT von beliebigem Master → UI (DST: AZ, Broadcast, unsere ID, fremde Master-ID, …)
        if cmd_u == "SETASELECT":
            try:
                if not self.enable_az:
                    return
                n = _aselect_slot_from_params(tel.params)
                if n is not None:
                    fn = getattr(self, "on_setaselect_from_bus", None)
                    if callable(fn):
                        fn(int(n))
            except Exception:
                pass
            return
        # Connect-Sync: aktuelle Auswahl vom AZ-Rotor (GETASELECT → ACK)
        if cmd_u.startswith("ACK_GETASELECT"):
            try:
                if not self.enable_az:
                    return
                # Antwort vom AZ-Slave (an uns oder an fremden Master — Mitschnitt)
                try:
                    src_ok = int(tel.src) == int(self.slave_az)
                except Exception:
                    src_ok = False
                if not src_ok:
                    return
                n = _aselect_slot_from_params(tel.params)
                if n is not None:
                    self._aselect_known = True
                    fn = getattr(self, "on_aselect_query_result", None)
                    if callable(fn):
                        fn(int(n))
                    else:
                        fn2 = getattr(self, "on_setaselect_from_bus", None)
                        if callable(fn2):
                            fn2(int(n))
            except Exception:
                pass
            return
        # ACK_SETASELECT vom AZ (Antwort an uns oder fremden Master): Auswahl übernehmen
        if cmd_u.startswith("ACK_SETASELECT"):
            try:
                if not self.enable_az:
                    return
                try:
                    src_ok = int(tel.src) == int(self.slave_az)
                except Exception:
                    src_ok = False
                if not src_ok:
                    return
                n = _aselect_slot_from_params(tel.params)
                if n is not None:
                    fn = getattr(self, "on_setaselect_from_bus", None)
                    if callable(fn):
                        fn(int(n))
            except Exception:
                pass
            return
        # SETPOSDG an unsere Slave-ID: Zielwinkel steht in params (nicht in ACK).
        # Kein Filter src!=master_id: Auf dem Bus kann dieselbe Master-ID wie unsere
        # konfigurierte vorkommen (anderes Gerät); sonst würde der Soll nie gesetzt.
        if cmd_u == "SETPOSDG":
            try:
                dst = int(tel.dst)
                saz = int(self.slave_az)
                sel = int(self.slave_el)
                if dst == saz or dst == sel:
                    should_restrict = False
                    try:
                        p = str(tel.params or "").strip()
                        if ";" in p:
                            p = p.split(";")[-1]
                        # Serial-Mitschnitt kann zusätzliche Felder nach ":" enthalten.
                        # Für SETPOSDG nur den ersten Winkelteil verwenden.
                        if ":" in p:
                            p = p.split(":", 1)[0]
                        p = p.replace(" ", "")
                        v = float(p.replace(",", "."))
                        d10 = int(round(v * 10.0))
                        axs = self.az if dst == saz else self.el
                        cur_tgt = int(getattr(axs, "target_d10", 0))
                        cur_pos = int(getattr(axs, "pos_d10", 0))
                        should_restrict = True
                        if bool(getattr(axs, "position_wrap_360", True)):
                            err_tgt = abs(shortest_delta_deg(cur_tgt / 10.0, d10 / 10.0))
                            err_pos = abs(shortest_delta_deg(cur_pos / 10.0, d10 / 10.0))
                            if (err_tgt <= 0.2) and (err_pos <= 0.2):
                                should_restrict = False
                        else:
                            if (abs(cur_tgt - d10) <= 2) and (abs(cur_pos - d10) <= 2):
                                should_restrict = False
                    except Exception:
                        pass
                    if should_restrict:
                        try:
                            if int(tel.src) != int(self.master_id):
                                self.note_foreign_master_activity(
                                    self.az if dst == saz else self.el,
                                    set_target=True,
                                    foreign_master_id=int(tel.src),
                                )
                            else:
                                self.note_setposdg_poll_restrict()
                        except Exception:
                            try:
                                self.note_setposdg_poll_restrict()
                            except Exception:
                                pass
                    elif int(tel.src) != int(self.master_id):
                        try:
                            self.note_foreign_master_activity(
                                self.az if dst == saz else self.el,
                                set_target=True,
                                foreign_master_id=int(tel.src),
                            )
                        except Exception:
                            pass
                    self._apply_local_state_for_ui_command(
                        dst, "SETPOSDG", tel.params, from_bus_sniff=True, bus_src=int(tel.src)
                    )
                    ax = self.az if dst == saz else self.el
                    ax.online = True
                    ax.last_rx_ts = time.time()
            except Exception:
                pass
            return
        if cmd_u == "SETPOSCC":
            try:
                dst = int(tel.dst)
                saz = int(self.slave_az)
                sel = int(self.slave_el)
                mid = int(self.master_id)
                # Encoder/Controller: SETPOSCC oft direkt an Slave-Adresse (AZ/EL) — dann ist
                # ``dst`` maßgeblich für den Zeiger, nicht ``;rotor_id`` (kann CS-Teil / anderes Gerät sein).
                # Nur wenn ``dst`` nicht unser AZ/EL-Slave ist: Achse aus ``Winkel;Rotor-ID`` oder Bridge (master_id).
                axis_dst: int | None = None
                axis_from_payload_rid = False
                if dst == saz:
                    axis_dst = saz
                elif dst == sel:
                    axis_dst = sel
                else:
                    try:
                        _, rid = parse_setposcc_params(str(tel.params or ""))
                    except Exception:
                        rid = None
                    if rid is not None:
                        if rid == saz and self.enable_az:
                            axis_dst = saz
                            axis_from_payload_rid = True
                        elif rid == sel and self.enable_el:
                            axis_dst = sel
                            axis_from_payload_rid = True
                        else:
                            return
                    if axis_dst is None and dst == mid:
                        if self.enable_az:
                            axis_dst = saz
                        elif self.enable_el:
                            axis_dst = sel
                if axis_dst is not None:
                    try:
                        csrc = int(
                            getattr(self, "setposcc_controller_src_id", 0) or 0
                        )
                    except Exception:
                        csrc = 0
                    # Direkt an AZ/EL-Slave (#1:20:…): ``dst`` eindeutig.
                    # Software-ID (#1:0:…;20): Achse aus ``;rotor_id`` — SRC oft Master, nicht cont_id.
                    # Nur Bridge ohne ``;rotor_id`` (#2:1:SETPOSCC:…) → cont_id-Filter.
                    direct_to_slave = int(dst) in (saz, sel)
                    if (
                        csrc > 0
                        and int(tel.src) != csrc
                        and not direct_to_slave
                        and not axis_from_payload_rid
                    ):
                        return
                    try:
                        self.note_setposcc_bus_activity()
                    except Exception:
                        pass
                    skip = False
                    try:
                        ign = getattr(
                            self, "setposcc_ignore_src_master_ids", None
                        ) or []
                        if ign and int(tel.src) in [int(x) for x in ign]:
                            skip = True
                    except Exception:
                        pass
                    if not skip:
                        self._apply_local_state_for_ui_command(
                            int(axis_dst),
                            "SETPOSCC",
                            tel.params,
                            from_bus_sniff=True,
                            bus_src=int(tel.src) if tel.src is not None else None,
                        )
                    ax = self.az if int(axis_dst) == saz else self.el
                    ax.online = True
                    ax.last_rx_ts = time.time()
            except Exception:
                pass
            return
        # ERR asynchron (z. B. Broadcast #20:255:ERR:code:…$) — gleiche Achslogik wie ACK_ERR
        if cmd_u == "ERR":
            try:
                code = parse_int(str(tel.params or "").strip())
            except Exception:
                code = None
            if code is None:
                return
            try:
                if int(tel.src) == int(self.slave_az):
                    self.az.error_code = int(code)
                    self.az.moving = False
                    self.az.online = True
                    self.az.last_rx_ts = time.time()
                    try:
                        self.az.pos_poll_inflight = False
                        self.az.pos_poll_next_due_ts = 0.0
                    except Exception:
                        pass
                    self.log.write("ERROR", f"ERR vom Slave {tel.src}: {code}")
                    return
                if int(tel.src) == int(self.slave_el):
                    self.el.error_code = int(code)
                    self.el.moving = False
                    self.el.online = True
                    self.el.last_rx_ts = time.time()
                    try:
                        self.el.pos_poll_inflight = False
                        self.el.pos_poll_next_due_ts = 0.0
                    except Exception:
                        pass
                    self.log.write("ERROR", f"ERR vom Slave {tel.src}: {code}")
                    return
            except Exception:
                return
        try:
            axis_state: AxisState | None = None
            axis_name = None
            if tel.src == self.slave_az and (
                tel.src != self.slave_el or bool(getattr(self, "enable_az", True))
            ):
                axis_state = self.az
                axis_name = "AZ"
            elif tel.src == self.slave_el:
                axis_state = self.el
                axis_name = "EL"

            if axis_state is not None:
                # Jede gültige Antwort vom Slave zählt als "online"
                axis_state.online = True
                axis_state.last_rx_ts = time.time()

                # Position (GETPOSDG ohne pending im Client — mehrere TX möglich, ACKs asynchron)
                if tel.cmd.startswith("ACK_GETPOSDG") or tel.cmd.startswith("ACK_POSDG"):
                    axis_state.online = True
                    axis_state.last_rx_ts = time.time()
                    # Eigenes ACK (DST=unsere Master-ID): Poll-Coalescing / erstes ACK pro Zyklus.
                    # Fremdes ACK (#20:7:…): anderer Master spricht denselben Rotor — Ist mitübernehmen,
                    # aber unsere Poll-Flags/RTT nicht anfassen (sonst blockiert sein ACK unseres).
                    is_own_pos_ack = True
                    try:
                        is_own_pos_ack = int(tel.dst) == int(self.master_id)
                    except Exception:
                        is_own_pos_ack = True
                    if is_own_pos_ack:
                        try:
                            sent_ts = float(
                                getattr(axis_state, "pos_poll_sent_ts", 0.0) or 0.0
                            )
                            last_ack = float(
                                getattr(axis_state, "pos_poll_last_ack_ts", 0.0) or 0.0
                            )
                            if sent_ts > 0.0 and last_ack >= (sent_ts - 1e-6):
                                return
                        except Exception:
                            pass
                        try:
                            ack_ts = time.time()
                            sent_ts = float(
                                getattr(axis_state, "pos_poll_sent_ts", 0.0) or 0.0
                            )
                            if sent_ts > 0.0:
                                rtt = max(0.05, float(ack_ts - sent_ts))
                                axis_state.pos_poll_last_rtt_s = rtt
                                try:
                                    ema = float(
                                        getattr(axis_state, "pos_poll_rtt_ema_s", 0.0)
                                        or 0.0
                                    )
                                    axis_state.pos_poll_rtt_ema_s = (
                                        rtt
                                        if ema <= 0.0
                                        else (ema * 0.75 + rtt * 0.25)
                                    )
                                except Exception:
                                    axis_state.pos_poll_rtt_ema_s = rtt
                            axis_state.pos_poll_last_ack_ts = ack_ts
                            try:
                                exp = float(
                                    getattr(axis_state, "pos_poll_expected_period_s", 0.2)
                                    or 0.2
                                )
                                motion_fast = bool(
                                    getattr(axis_state, "pos_poll_motion_fast", False)
                                )
                                min_iv = self._motion_pos_min_interval(
                                    axis_state, exp, motion_fast
                                )
                                axis_state.pos_poll_next_due_ts = float(ack_ts + min_iv)
                            except Exception:
                                pass
                            axis_state.pos_poll_inflight = False
                        except Exception:
                            pass
                    else:
                        # Fremder Master pollt denselben Rotor → unser Polling pausieren.
                        try:
                            self.note_foreign_master_activity(
                                axis_state,
                                set_target=False,
                                foreign_master_id=int(tel.dst),
                            )
                        except Exception:
                            pass
                    d10 = parse_getposdg_ist_d10(tel.params)
                    if d10 is None:
                        v = parse_getposdg_ist_deg(tel.params)
                        if v is not None:
                            from .angle_utils import deg_to_d10

                            d10 = deg_to_d10(v)
                    if d10 is not None:
                        prev_pos = int(axis_state.pos_d10)
                        prev_moving = bool(axis_state.moving)
                        # Beim allerersten Sample nach Programmstart ist prev_pos nur Default (meist 0)
                        # und darf nicht als echte Bewegung interpretiert werden.
                        try:
                            had_prev_sample = (
                                float(getattr(axis_state, "_last_sample_ts", 0.0) or 0.0) > 0.0
                            )
                        except Exception:
                            had_prev_sample = False

                        resync = bool(getattr(axis_state, "pos_resync_pending", False))
                        if had_prev_sample and bool(
                            getattr(axis_state, "referenced", False)
                        ) and not resync:
                            try:
                                refp = bool(
                                    getattr(axis_state, "ref_poll_active", False)
                                )
                            except Exception:
                                refp = False
                            if not refp:
                                if axis_name == "AZ" and bool(
                                    getattr(axis_state, "position_wrap_360", True)
                                ):
                                    delta_deg = abs(
                                        float(
                                            shortest_delta_deg(
                                                float(prev_pos) / 10.0,
                                                float(d10) / 10.0,
                                            )
                                        )
                                    )
                                    if (
                                        delta_deg
                                        > _GETPOSDG_MAX_ONE_SHOT_DELTA_DEG_AZ
                                    ):
                                        if axis_state.note_getposdg_jump_reject(d10):
                                            try:
                                                self.log.write(
                                                    "INFO",
                                                    f"{axis_name}: GETPOSDG Resync nach kohärenter Serie "
                                                    f"({float(prev_pos) / 10.0:.1f}° → {float(d10) / 10.0:.1f}°), "
                                                    f"params={tel.params!r}",
                                                )
                                            except Exception:
                                                pass
                                            resync = True
                                        else:
                                            try:
                                                self.log.write(
                                                    "WARN",
                                                    f"{axis_name}: GETPOSDG-Ist verworfen (|Δ|={delta_deg:.1f}°, "
                                                    f"prev={float(prev_pos) / 10.0:.1f}°), vermutlich veraltetes ACK "
                                                    f"— params={tel.params!r}",
                                                )
                                            except Exception:
                                                pass
                                            return
                                elif axis_name == "EL":
                                    djump = abs(int(d10) - int(prev_pos))
                                    if (
                                        djump
                                        > _GETPOSDG_MAX_ONE_SHOT_DELTA_D10_EL
                                    ):
                                        if axis_state.note_getposdg_jump_reject(d10):
                                            try:
                                                self.log.write(
                                                    "INFO",
                                                    f"{axis_name}: GETPOSDG Resync nach kohärenter Serie "
                                                    f"({float(prev_pos) / 10.0:.1f}° → {float(d10) / 10.0:.1f}°), "
                                                    f"params={tel.params!r}",
                                                )
                                            except Exception:
                                                pass
                                            resync = True
                                        else:
                                            try:
                                                self.log.write(
                                                    "WARN",
                                                    f"{axis_name}: GETPOSDG-Ist verworfen (|Δ|={djump / 10.0:.1f}°, "
                                                    f"prev={float(prev_pos) / 10.0:.1f}°), params={tel.params!r}",
                                                )
                                            except Exception:
                                                pass
                                            return

                        try:
                            exp = float(
                                getattr(axis_state, "pos_poll_expected_period_s", 0.2) or 0.2
                            )
                        except Exception:
                            exp = 0.2
                        sample_ts = time.time()
                        if resync:
                            axis_state.apply_position_resync(d10, sample_ts=sample_ts)
                        else:
                            axis_state.update_position_sample(
                                d10, sample_ts=sample_ts, expected_period_s=exp
                            )

                        # Erstes gültiges Ist nach Start: lokales Motor-Soll = Ist, sonst bleibt
                        # target_d10 (Default 0) und UI/Kompass zeigen Soll 0° obwohl der Rotor steht.
                        # Vor dem ref_poll_active-Return, damit es auch beim ersten Sample während Homing greift.
                        # Kein Überschreiben, wenn schon ein abweichendes Soll gesetzt wurde (z. B. Hotkey vor
                        # erstem GETPOSDG) — sonst springt die relative Tasten-Kette auf die Ist-Position zurück.
                        if not had_prev_sample and getattr(
                            axis_state, "compass_target_d10", None
                        ) is None:
                            try:
                                d10_i = int(d10)
                                lst = getattr(
                                    axis_state, "last_set_sent_target_d10", None
                                )
                                skip_sync = False
                                if lst is not None:
                                    try:
                                        if abs(int(lst) - d10_i) > 3:
                                            skip_sync = True
                                    except Exception:
                                        pass
                                if not skip_sync:
                                    axis_state.target_d10 = d10_i
                                    axis_state.last_set_sent_target_d10 = d10_i
                                    axis_state.last_set_sent_ts = time.time()
                            except Exception:
                                pass

                        dpos = abs(int(d10) - int(prev_pos)) if had_prev_sample else 0
                        if had_prev_sample and axis_name == "AZ" and bool(
                            getattr(axis_state, "position_wrap_360", True)
                        ):
                            dpos = abs(
                                int(
                                    round(
                                        shortest_delta_deg(
                                            float(prev_pos) / 10.0,
                                            float(d10) / 10.0,
                                        )
                                        * 10.0
                                    )
                                )
                            )

                        # Firmware-GETMOVE steuert die Fährt-LED; GETPOSDG nur noch Position
                        # (+ last_motion_ts für Poll-Tempo). Heuristik nur ohne GETMOVE.
                        use_getmove = bool(
                            getattr(axis_state, "getmove_supported", False)
                        )
                        if use_getmove:
                            sample_ts = time.time()
                            if had_prev_sample and dpos > 0:
                                axis_state.last_motion_ts = sample_ts
                            elif bool(getattr(axis_state, "moving", False)) and float(
                                getattr(axis_state, "last_motion_ts", 0.0) or 0.0
                            ) <= 0.0:
                                axis_state.last_motion_ts = sample_ts
                            return

                        # Während aktiver Referenzfahrt darf "moving" NICHT auf False fallen,
                        # auch wenn temporär keine sauberen Positions-Samples ankommen.
                        # Sonst blinkt die Anzeige "Fährt" zwischen ja/nein.
                        try:
                            if bool(getattr(axis_state, "ref_poll_active", False)):
                                axis_state.moving = True
                                axis_state.stop_confirm_samples = 0
                                return
                        except Exception:
                            pass

                        # Mit aktivem Motor-Soll: Fahrt solange Ziel≠Ist (alle Encoder).
                        # stop_confirm scheitert bei Schleichfahrt (<0,1°/Sample) → sonst Idle-Polls.
                        try:
                            if getattr(axis_state, "last_set_sent_target_d10", None) is not None:
                                sample_ts = time.time()
                                if self._axis_target_pending(axis_state):
                                    axis_state.moving = True
                                    axis_state.stop_confirm_samples = 0
                                    try:
                                        axis_state.pos_settle_poll_due_ts = 0.0
                                    except Exception:
                                        pass
                                    if had_prev_sample and dpos > 0:
                                        axis_state.last_motion_ts = sample_ts
                                    elif float(
                                        getattr(axis_state, "last_motion_ts", 0.0) or 0.0
                                    ) <= 0.0:
                                        axis_state.last_motion_ts = sample_ts
                                    return
                                # Ankunft: nach kurzer Pause noch einmal GETPOSDG (Settle).
                                if prev_moving:
                                    self._schedule_pos_settle_poll(axis_state)
                                    try:
                                        self._arm_acc_bins_after_arrival(axis_name)
                                    except Exception:
                                        pass
                                axis_state.moving = False
                                axis_state.stop_confirm_samples = 0
                                return
                        except Exception:
                            pass

                        # Bewegung/Stillstand robust bestimmen:
                        # - Nicht sofort "moving=False" sobald wir nahe am Ziel sind, weil der Rotor
                        #   beim Überschleifen noch weiterläuft. Das führte zu langsamem Polling und
                        #   zu einem kurzen "Stocken" im grünen Zeiger.
                        # - Stattdessen: "steht" erst nach mehreren stabilen Samples.
                        #
                        # WICHTIG (Bugfix):
                        # - Beim Programmstart oder nach einem externen SET (z.B. PST) kann `moving=True`
                        #   gesetzt sein, obwohl der Rotor faktisch steht (Ziel == Position).
                        # - Außerdem kann die Zielabweichung >0,2° sein, obwohl der Motor steht.
                        #   Daher basiert "steht" primär auf *Positionsstabilität*.
                        stable = (not had_prev_sample) or (dpos <= 1)

                        if stable:
                            try:
                                axis_state.stop_confirm_samples = (
                                    int(getattr(axis_state, "stop_confirm_samples", 0)) + 1
                                )
                            except Exception:
                                axis_state.stop_confirm_samples = 1
                        else:
                            axis_state.stop_confirm_samples = 0

                        if axis_state.stop_confirm_samples >= 4:
                            if prev_moving:
                                self._schedule_pos_settle_poll(axis_state)
                                try:
                                    self._arm_acc_bins_after_arrival(axis_name)
                                except Exception:
                                    pass
                            axis_state.moving = False
                        else:
                            # Wenn wir eine nennenswerte Positionsänderung sehen, sind wir sicher in Bewegung.
                            if dpos > 1:
                                axis_state.last_motion_ts = time.time()
                                axis_state.moving = True
                                try:
                                    axis_state.pos_settle_poll_due_ts = 0.0
                                except Exception:
                                    pass
                            else:
                                axis_state.moving = prev_moving
                    return
                # Bewegungsstatus (GETMOVE, parallel zu GETPOSDG)
                if tel.cmd.startswith("ACK_GETMOVE"):
                    axis_state.online = True
                    axis_state.last_rx_ts = time.time()
                    try:
                        axis_state.getmove_supported = True
                    except Exception:
                        pass
                    v = parse_int(str(tel.params or "").strip().split(";")[0])
                    if v is None:
                        return
                    was_moving = bool(getattr(axis_state, "moving", False))
                    now_moving = int(v) != 0
                    axis_state.moving = now_moving
                    if now_moving:
                        axis_state.stop_confirm_samples = 0
                        axis_state.last_motion_ts = time.time()
                        try:
                            axis_state.pos_settle_poll_due_ts = 0.0
                        except Exception:
                            pass
                    else:
                        if was_moving:
                            try:
                                self._schedule_pos_settle_poll(axis_state)
                            except Exception:
                                pass
                            try:
                                self._arm_acc_bins_after_arrival(axis_name)
                            except Exception:
                                pass
                        axis_state.stop_confirm_samples = 0
                    return
                if tel.cmd.startswith("NAK_GETMOVE"):
                    axis_state.online = True
                    axis_state.last_rx_ts = time.time()
                    reason = str(tel.params or "").strip().upper()
                    if any(
                        tok in reason
                        for tok in ("NOSUP", "NOTIMPL", "UNKNOWN", "BADCMD", "NOCMD")
                    ):
                        try:
                            axis_state.getmove_supported = False
                        except Exception:
                            pass
                    return
                # SETPOSDG-Bestätigung an beliebigen Master (SRC = unser Rotor).
                # Firmware liefert oft den Zielwinkel (#20:7:ACK_SETPOSDG:323,28:…$) —
                # dann Soll übernehmen und mitlaufen, auch wenn das SETPOSDG selbst
                # nicht mitgeschnitten wurde. Master-ID (hier DST) ist egal.
                if tel.cmd.startswith("ACK_SETPOSDG"):
                    try:
                        raw = str(tel.params or "").strip()
                        p0 = raw.split(";")[0].split(":")[0].strip()
                        angle_deg: float | None
                        try:
                            angle_deg = float(p0.replace(",", ".").replace(" ", ""))
                        except Exception:
                            angle_deg = None
                        # "0"/"1" = reines OK-Flag; Winkel typisch mit Dezimal oder >1,5°
                        looks_like_angle = bool(
                            angle_deg is not None
                            and (
                                ("," in p0 or "." in p0)
                                or abs(float(angle_deg)) > 1.5
                            )
                        )
                        if looks_like_angle and angle_deg is not None:
                            try:
                                if int(tel.dst) != int(self.master_id):
                                    self.note_foreign_master_activity(
                                        axis_state,
                                        set_target=True,
                                        foreign_master_id=int(tel.dst),
                                    )
                            except Exception:
                                pass
                            # bus_src = fremder Master (DST des ACK)
                            self._apply_local_state_for_ui_command(
                                int(tel.src),
                                "SETPOSDG",
                                p0,
                                from_bus_sniff=True,
                                bus_src=int(tel.dst),
                            )
                        else:
                            try:
                                ok = (
                                    int(float(p0.replace(",", "."))) != 0
                                    if p0
                                    else True
                                )
                            except Exception:
                                ok = True
                            if ok:
                                try:
                                    if int(tel.dst) != int(self.master_id):
                                        self.note_foreign_master_activity(
                                            axis_state,
                                            set_target=True,
                                            foreign_master_id=int(tel.dst),
                                        )
                                except Exception:
                                    pass
                                # ACK_SETPOSDG:1 = Befehl angenommen (Fahrt startet) —
                                # nicht als „noch aktiv“ werten, wenn Ist schon im ARRTOL-Fenster.
                                try:
                                    still_pending = bool(
                                        self._axis_target_pending(axis_state)
                                    )
                                except Exception:
                                    still_pending = True
                                if still_pending:
                                    axis_state.moving = True
                                    try:
                                        axis_state.pos_settle_poll_due_ts = 0.0
                                    except Exception:
                                        pass
                                else:
                                    axis_state.moving = False
                                    axis_state.stop_confirm_samples = 0
                    except Exception:
                        pass
                    axis_state.last_rx_ts = time.time()
                    return
                if tel.cmd.startswith("NAK_GETPOSDG") or tel.cmd.startswith("NAK_POSDG"):
                    axis_state.online = True
                    axis_state.last_rx_ts = time.time()
                    try:
                        axis_state.pos_poll_inflight = False
                        axis_state.pos_poll_next_due_ts = time.time() + 0.25
                    except Exception:
                        pass
                    self.log.write("WARN", f"{axis_name} GETPOSDG NAK: {tel.params}")
                    return

                # SETREF-Antwort vom Slave (Mitschnitt vom Bus, z. B. SETREF über USB-Serial vom PC)
                if tel.cmd.startswith("ACK_SETREF"):
                    axis_state.last_rx_ts = time.time()
                    p0 = str(tel.params).strip().split(";")[0]
                    try:
                        start_homing = int(float(p0.replace(",", "."))) != 0
                    except Exception:
                        start_homing = True
                    axis_state.ref_poll_active = True
                    if start_homing:
                        axis_state.moving = True
                    return

                # Referenz-Status (GETREF Polling ohne pending)
                if tel.cmd.startswith("ACK_GETREF") or tel.cmd.startswith("ACK_REF"):
                    axis_state.last_rx_ts = time.time()
                    try:
                        axis_state.ref_status_known = True
                    except Exception:
                        pass
                    # Absolut-Encoder (Typ 3/4): GETREF ist irrelevant — nicht auf 0 zurückfallen.
                    try:
                        if self.abs_encoder_no_homing_for_axis(axis_name):
                            axis_state.referenced = True
                            axis_state.ref_poll_active = False
                            return
                    except Exception:
                        pass
                    try:
                        if int(tel.dst) != int(self.master_id):
                            axis_state.last_external_getref_ts = time.time()
                    except Exception:
                        pass
                    v = parse_int(tel.params.strip())
                    was_ref_active = bool(getattr(axis_state, "ref_poll_active", False))
                    was_referenced = bool(getattr(axis_state, "referenced", False))
                    if v == 1:
                        axis_state.referenced = True
                        axis_state.ref_poll_active = False
                        # Homing beendet (oder war bereits fertig).
                        # Mit GETMOVE steuert die Firmware die Fährt-LED.
                        if not bool(getattr(axis_state, "getmove_supported", False)):
                            axis_state.moving = False
                        # Nach Homing-Ende genau einmal Position nachziehen.
                        if was_ref_active or (not was_referenced):
                            try:
                                axis_state.pos_resync_pending = True
                                axis_state.pos_poll_inflight = False
                                dst = int(self.slave_az) if axis_name == "AZ" else int(self.slave_el)
                                self._poll_pos(
                                    dst,
                                    axis_state,
                                    axis_name,
                                    time.time(),
                                    expected_period_s=0.2,
                                    high_priority=True,
                                )
                            except Exception:
                                pass
                            self.log.write("INFO", f"{axis_name} referenziert")
                        # Falls Ziel bereits gesetzt ist, erneut anstoßen.
                        # AZ: shortest_path=True bei MAXDG>360 — sonst wickelt
                        # resolve_external_az_d10 Overlap-Ziele (z. B. 367°) auf 0…360 (7°)
                        # und löst nach erfolgreicher Kurzfahrt den langen Rückweg aus.
                        if abs(axis_state.target_d10) > 0:
                            if axis_name == "AZ":
                                try:
                                    from .angle_utils import az_extended_range_active

                                    use_short = bool(az_extended_range_active(axis_state))
                                except Exception:
                                    use_short = False
                                self.set_az_from_spid(
                                    axis_state.target_d10, shortest_path=use_short
                                )
                            else:
                                self.set_el_from_spid(axis_state.target_d10)
                    else:
                        # Noch nicht referenziert -> Homing läuft weiter
                        axis_state.referenced = False
                        # Nur während aktiver Referenzfahrt "Fährt" setzen (ohne GETMOVE)
                        if axis_state.ref_poll_active and not bool(
                            getattr(axis_state, "getmove_supported", False)
                        ):
                            axis_state.moving = True
                    return
                if tel.cmd.startswith("NAK_GETREF") or tel.cmd.startswith("NAK_REF"):
                    axis_state.last_rx_ts = time.time()
                    try:
                        if int(tel.dst) != int(self.master_id):
                            axis_state.last_external_getref_ts = time.time()
                    except Exception:
                        pass
                    self.log.write("WARN", f"{axis_name} GETREF NAK: {tel.params}")
                    return

                # Warnungen
                if tel.cmd.startswith("ACK_GETWARN"):
                    p = tel.params.strip()
                    axis_state.warnings.clear()
                    if p and p != "0":
                        for part in p.split(";"):
                            n = parse_int(part)
                            if n is not None:
                                axis_state.warnings.add(n)
                    # Bridge-Warnung Inklinometer-Ruck nicht von Rotor-GETWARN überschreiben
                    if bool(getattr(axis_state, "inc_shock", False)):
                        axis_state.warnings.add(int(WARN_ID_INC_SHOCK))
                    return
                if tel.cmd.startswith("NAK_GETWARN"):
                    self.log.write("WARN", f"{axis_name} GETWARN NAK: {tel.params}")
                    return

                # Inklinometer: latched Ruck-Fehler (GETINCSHKER) → Soft-Warnung + Log
                # Wichtig: ACK_GETINCSHKER vor generischem ACK_GETINCSHK* prüfen.
                _inc_cmd = str(tel.cmd or "").strip().upper()
                if _inc_cmd.startswith("ACK_GETINCSHKER"):
                    try:
                        self._note_inclinometer_present()
                    except Exception:
                        pass
                    if axis_name == "EL":
                        self._inc_shker_absent_el = False
                    elif axis_name == "AZ":
                        self._inc_shker_absent_az = False
                    v = parse_int(tel.params.strip())
                    active = bool(v is not None and int(v) != 0)
                    was = bool(getattr(axis_state, "inc_shock", False))
                    axis_state.inc_shock = active
                    if active:
                        axis_state.warnings.add(int(WARN_ID_INC_SHOCK))
                        if not was:
                            self.log.write(
                                "WARN",
                                f"{axis_name} Inklinometer-Ruckfehler (GETINCSHKER)",
                            )
                    else:
                        axis_state.warnings.discard(int(WARN_ID_INC_SHOCK))
                    return
                if _inc_cmd.startswith("NAK_GETINCSHKER"):
                    # Kein Inklinometer auf dieser Achse → Idle-Probe stoppen
                    if axis_name == "EL":
                        self._inc_shker_absent_el = True
                    elif axis_name == "AZ":
                        self._inc_shker_absent_az = True
                    return
                if _inc_cmd.startswith("ACK_GETINC"):
                    # Präsenz merken; Warnung nur über GETINCSHKER (oben)
                    try:
                        self._note_inclinometer_present()
                    except Exception:
                        pass
                    return
                if _inc_cmd.startswith("NAK_GETINC"):
                    return

                # Fehlercode
                if tel.cmd.startswith("ACK_GETERR") or tel.cmd.startswith("ACK_ERR"):
                    code = parse_int(tel.params.strip())
                    if code is not None:
                        axis_state.error_code = int(code)
                        if axis_state.error_code != 0:
                            axis_state.moving = False
                    return
                if tel.cmd.startswith("NAK_GETERR") or tel.cmd.startswith("NAK_ERR"):
                    self.log.write("WARN", f"{axis_name} GETERR NAK: {tel.params}")
                    return

                # Telemetrie
                if tel.cmd.startswith("ACK_GETTEMPA"):
                    v = parse_float(tel.params.strip())
                    if v is not None:
                        axis_state.telemetry.temp_ambient_c = v
                    return
                if tel.cmd.startswith("ACK_GETTEMPM"):
                    v = parse_float(tel.params.strip())
                    if v is not None:
                        axis_state.telemetry.temp_motor_c = v
                    return

                # Encoder-Typ (GETENCTYPE): AZ global; EL separat (Inklinometer oft nur EL)
                if tel.cmd.startswith("ACK_GETENCTYPE"):
                    v = parse_int(tel.params.strip())
                    if v is not None:
                        new_type = int(v)
                        if axis_name == "EL":
                            self.encoder_type_el = new_type
                            self.encoder_type_el_known = True
                            if new_type in (3, 4, 5):
                                try:
                                    self._apply_abs_encoder_referenced("EL")
                                except Exception:
                                    pass
                            if new_type == 4:
                                try:
                                    self._note_inclinometer_present()
                                except Exception:
                                    pass
                                try:
                                    self._inc_shker_absent_el = False
                                except Exception:
                                    pass
                            return
                        changed = (not self.encoder_type_known) or (
                            int(self.encoder_type or -1) != new_type
                        )
                        self.encoder_type = new_type
                        self.encoder_type_known = True
                        try:
                            self.drive_ready()
                        except Exception:
                            pass
                        if new_type in (3, 4, 5):
                            try:
                                self._apply_abs_encoder_referenced("AZ")
                            except Exception:
                                pass
                            try:
                                self.wind_enabled = False
                                self.wind_enabled_known = True
                            except Exception:
                                pass
                            if new_type == 4:
                                try:
                                    self._note_inclinometer_present()
                                except Exception:
                                    pass
                        if changed and callable(self.on_encoder_type_changed):
                            try:
                                self.on_encoder_type_changed()
                            except Exception:
                                pass
                    return
                # Endschalter (GETENDSTC) — Homing-UI nur bei >0
                if tel.cmd.startswith("ACK_GETENDSTC"):
                    v = parse_int(tel.params.strip())
                    if v is not None:
                        new_v = max(0, min(2, int(v)))
                        changed = (not bool(getattr(axis_state, "endstc_known", False))) or (
                            int(getattr(axis_state, "endstc", -1) or -1) != new_v
                        )
                        axis_state.endstc = new_v
                        axis_state.endstc_known = True
                        if changed and callable(getattr(self, "on_endstc_changed", None)):
                            try:
                                self.on_endstc_changed()
                            except Exception:
                                pass
                    return
                # Rotortyp (GETROTORTYPE am EL-Slave): 2=90°, 3=180°
                if axis_name == "EL" and tel.cmd.startswith("ACK_GETROTORTYPE"):
                    v = parse_int(tel.params.strip())
                    if v is not None:
                        new_type = int(v)
                        if new_type not in (1, 2, 3):
                            return
                        changed = (not self.el_rotor_type_known) or (
                            int(self.el_rotor_type or -1) != new_type
                        )
                        self.el_rotor_type = new_type
                        self.el_rotor_type_known = True
                        try:
                            from .angle_utils import el_pos_max_d10_from_rotor_type

                            # Soft-Clamp / Glättung: 90°/180°/360° in 0,1°-Einheiten
                            self.el.pos_max_d10 = el_pos_max_d10_from_rotor_type(new_type)
                        except Exception:
                            pass
                        if changed and callable(self.on_rotor_type_changed):
                            try:
                                self.on_rotor_type_changed()
                            except Exception:
                                pass
                    return
                if axis_name == "EL" and tel.cmd.startswith("ACK_SETROTORTYPE"):
                    # ACK bestätigt Speichern; Typ sofort übernehmen + per GET bestätigen.
                    try:
                        self.apply_el_rotor_type_from_value(
                            str(tel.params or "").strip(),
                            dst=int(tel.src),
                            reread=True,
                        )
                    except Exception:
                        try:
                            self._el_rotor_type_requested = False
                            self.request_el_rotor_type()
                            self._el_rotor_type_requested = True
                        except Exception:
                            pass
                    return
                # Max-Winkel (GETMAXDG) — Wire: Grad mit Komma; intern 0,1°-Einheiten
                if axis_name == "AZ" and tel.cmd.startswith("ACK_GETMAXDG"):
                    v = parse_float(tel.params.strip())
                    if v is not None:
                        try:
                            from .angle_utils import deg_to_d10

                            max_d10 = int(deg_to_d10(float(v)))
                        except Exception:
                            max_d10 = int(round(float(v) * 10.0))
                        if max_d10 <= 0:
                            max_d10 = 3600
                        try:
                            prev_max = int(getattr(axis_state, "pos_max_d10", 3600) or 3600)
                        except Exception:
                            prev_max = 3600
                        was_known = bool(getattr(self, "_max_deg_known", False))
                        axis_state.pos_max_d10 = max_d10
                        # Erweiterter Bereich (>360°): lineare Positionsrechnung, kein Kreis-Wrap
                        axis_state.position_wrap_360 = max_d10 <= 3600
                        self._max_deg_known = True
                        try:
                            self.drive_ready()
                        except Exception:
                            pass
                        if (not was_known) or prev_max != max_d10:
                            cb = getattr(self, "on_az_max_deg_changed", None)
                            if callable(cb):
                                try:
                                    cb()
                                except Exception:
                                    pass
                    return
                # Ankunftstoleranz (GETARRTOL / SETARRTOL) — Grad
                if tel.cmd.startswith("ACK_GETARRTOL") or tel.cmd.startswith("ACK_SETARRTOL"):
                    v = parse_float(tel.params.strip())
                    if v is not None:
                        try:
                            self.remember_arrtol_deg(axis_state, float(v))
                        except Exception:
                            pass
                        # Nach Ankunftstoleranz-Update: ggf. „Fährt“ sofort zurücknehmen
                        try:
                            if (
                                getattr(axis_state, "last_set_sent_target_d10", None)
                                is not None
                                and (not self._axis_target_pending(axis_state))
                            ):
                                axis_state.moving = False
                                axis_state.stop_confirm_samples = 0
                        except Exception:
                            pass
                    elif tel.cmd.startswith("ACK_SETARRTOL"):
                        try:
                            self.request_arrtol(
                                az=(axis_name == "AZ"),
                                el=(axis_name == "EL"),
                            )
                        except Exception:
                            pass
                    return
                # Hom-/Parkwinkel (GETHOMEPOS) — Wire: Grad; intern 0,1°
                if tel.cmd.startswith("ACK_GETHOMEPOS"):
                    v = parse_float(tel.params.strip())
                    if v is not None:
                        try:
                            self.remember_home_pos_deg(axis_state, float(v))
                        except Exception:
                            pass
                        # Parken wartete auf Cache → jetzt per SETPOSDG anfahren
                        try:
                            if axis_name == "AZ" and bool(
                                getattr(self, "_park_pending_az", False)
                            ):
                                self._park_pending_az = False
                                self._drive_to_home_pos("AZ")
                            elif axis_name == "EL" and bool(
                                getattr(self, "_park_pending_el", False)
                            ):
                                self._park_pending_el = False
                                self._drive_to_home_pos("EL")
                        except Exception:
                            pass
                    return
                if tel.cmd.startswith("ACK_SETHOMEPOS"):
                    v = parse_float(tel.params.strip())
                    if v is not None:
                        try:
                            self.remember_home_pos_deg(axis_state, float(v))
                        except Exception:
                            pass
                    else:
                        try:
                            self.request_home_pos(
                                az=(axis_name == "AZ"),
                                el=(axis_name == "EL"),
                            )
                        except Exception:
                            pass
                    return
                # Antennen-Versätze (GETANTOFF1–3)
                if tel.cmd.startswith("ACK_GETANTOFF1"):
                    v = parse_float(tel.params.strip())
                    if v is not None:
                        axis_state.antoff1 = max(0.0, min(360.0, v))
                    return
                if tel.cmd.startswith("ACK_GETANTOFF2"):
                    v = parse_float(tel.params.strip())
                    if v is not None:
                        axis_state.antoff2 = max(0.0, min(360.0, v))
                    return
                if tel.cmd.startswith("ACK_GETANTOFF3"):
                    v = parse_float(tel.params.strip())
                    if v is not None:
                        axis_state.antoff3 = max(0.0, min(360.0, v))
                    return
                # Antennen-Öffnungswinkel (GETANGLE1–3)
                if tel.cmd.startswith("ACK_GETANGLE1"):
                    v = parse_float(tel.params.strip())
                    if v is not None:
                        axis_state.angle1 = max(0.0, min(360.0, v))
                    return
                if tel.cmd.startswith("ACK_GETANGLE2"):
                    v = parse_float(tel.params.strip())
                    if v is not None:
                        axis_state.angle2 = max(0.0, min(360.0, v))
                    return
                if tel.cmd.startswith("ACK_GETANGLE3"):
                    v = parse_float(tel.params.strip())
                    if v is not None:
                        axis_state.angle3 = max(0.0, min(360.0, v))
                    return
                # Antennen-Anzeigenamen (GETANTNAME1–3 / ACK_ANTNAME*)
                if tel.cmd.startswith("ACK_GETANTNAME") or tel.cmd.startswith("ACK_ANTNAME"):
                    raw = str(tel.params or "").strip().split(";")[0].strip()
                    bad = "#:$"
                    name = "".join(c for c in raw[:9] if c not in bad)[:9]
                    cmd_u = str(tel.cmd or "").upper()
                    slot = None
                    for s in (3, 2, 1):
                        if cmd_u.endswith(f"ANTNAME{s}"):
                            slot = s
                            break
                    if slot == 1:
                        axis_state.antname1 = name
                    elif slot == 2:
                        axis_state.antname2 = name
                    elif slot == 3:
                        axis_state.antname3 = name
                    if slot is not None:
                        try:
                            cb = getattr(self, "on_antenna_names_changed", None)
                            if callable(cb):
                                cb()
                        except Exception:
                            pass
                    return
                # Antennen-Dipol-Flags (GETANTDP1–3)
                if tel.cmd.startswith("ACK_GETANTDP1"):
                    v = parse_int(tel.params.strip())
                    if v is not None:
                        axis_state.antdp1 = bool(int(v) != 0)
                        fn = getattr(self, "on_antenna_dipoles_changed", None)
                        if callable(fn):
                            fn()
                    return
                if tel.cmd.startswith("ACK_GETANTDP2"):
                    v = parse_int(tel.params.strip())
                    if v is not None:
                        axis_state.antdp2 = bool(int(v) != 0)
                        fn = getattr(self, "on_antenna_dipoles_changed", None)
                        if callable(fn):
                            fn()
                    return
                if tel.cmd.startswith("ACK_GETANTDP3"):
                    v = parse_int(tel.params.strip())
                    if v is not None:
                        axis_state.antdp3 = bool(int(v) != 0)
                        fn = getattr(self, "on_antenna_dipoles_changed", None)
                        if callable(fn):
                            fn()
                    return
                # Antennen-Reichweite (GETANTDIS1–3)
                if tel.cmd.startswith("ACK_GETANTDIS1"):
                    v = parse_int(tel.params.strip())
                    if v is not None:
                        axis_state.antdis1 = max(0, min(99999, int(v)))
                    return
                if tel.cmd.startswith("ACK_GETANTDIS2"):
                    v = parse_int(tel.params.strip())
                    if v is not None:
                        axis_state.antdis2 = max(0, min(99999, int(v)))
                    return
                if tel.cmd.startswith("ACK_GETANTDIS3"):
                    v = parse_int(tel.params.strip())
                    if v is not None:
                        axis_state.antdis3 = max(0, min(99999, int(v)))
                    return
                # Masthöhe (GETMASTHEIGHT) — am AZ-Rotor
                if tel.cmd.startswith("ACK_GETMASTHEIGHT"):
                    v = parse_float(tel.params.strip())
                    if v is not None:
                        axis_state.mast_height_m = max(0.0, min(9999.0, float(v)))
                    return
                if tel.cmd.startswith("ACK_GETANEMO") or tel.cmd.startswith("ACK_ANEMO"):
                    v = parse_float_any(tel.params)
                    self._wind_speed_inflight = False
                    if v is not None:
                        axis_state.telemetry.wind_kmh = v
                    return
                if tel.cmd.startswith("ACK_WINDDIR") or tel.cmd.startswith("ACK_GETWINDDIR"):
                    v = parse_float_any(tel.params)
                    self._wind_dir_inflight = False
                    if v is not None:
                        axis_state.telemetry.wind_dir_deg = v
                    return
                if tel.cmd.startswith("ACK_GETBEAUFORT") or tel.cmd.startswith("ACK_BEAUFORT"):
                    parts = (tel.params or "").strip().split(";")[0].split(":")
                    v = parse_int(parts[0].strip()) if parts else None
                    self._wind_beaufort_inflight = False
                    if v is not None and 0 <= v <= 12:
                        axis_state.telemetry.wind_beaufort = int(v)
                    return
                if (
                    tel.cmd.startswith("ACK_GETWINDENABLE")
                    or tel.cmd.startswith("ACK_WINDENABLE")
                    or tel.cmd.startswith("ACK_SETWINDENABLE")
                ):
                    self._wind_enable_inflight = False
                    v = parse_int(tel.params.strip())
                    if v is not None:
                        self.wind_enabled = bool(int(v) != 0)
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
                    return
                if tel.cmd.startswith("ACK_GETPWM"):
                    v = parse_float(tel.params.strip())
                    if v is not None:
                        axis_state.telemetry.pwm_max_pct = v
                    return
                if tel.cmd.startswith("ACK_SETPWM"):
                    v = parse_float(tel.params.strip())
                    if v is not None:
                        axis_state.telemetry.pwm_max_pct = v
                    axis_state.last_rx_ts = time.time()
                    return
                if tel.cmd.startswith("ACK_GETMINPWM") or tel.cmd.startswith("ACK_MINPWM"):
                    v = parse_float(tel.params.strip())
                    if v is not None:
                        axis_state.telemetry.pwm_min_pct = v
                    return

                # Kalibrier-Status (GETCALSTATE)
                if tel.cmd.startswith("ACK_GETCALSTATE") or tel.cmd.startswith("ACK_CALSTATE"):
                    parts = (tel.params or "").strip().split(";")
                    state = parse_int(parts[0]) if parts else None
                    if state is not None:
                        axis_state.cal_state = int(state)
                        if state == 2:
                            axis_state.cal_progress = 100
                        elif state in (0, 3):
                            axis_state.cal_progress = 0
                        elif len(parts) > 1:
                            pg = parse_int(parts[1].strip())
                            if pg is not None:
                                axis_state.cal_progress = max(0, min(100, int(pg)))
                        if state != 2 and axis_name == "AZ":
                            axis_state.cal_bins_cw = None
                            axis_state.cal_bins_ccw = None
                            self._cal_bins_fetched_az = False
                        elif state != 2 and axis_name == "EL":
                            axis_state.cal_bins_cw = None
                            axis_state.cal_bins_ccw = None
                            self._cal_bins_fetched_el = False
                        elif (
                            state == 2
                            and axis_name == "AZ"
                            and bool(getattr(self, "enable_az", True))
                            and self._cal_data_ui_active()
                            and not self._acc_bins_chain_in_progress()
                        ):
                            if not self._cal_bins_inflight_az and (
                                axis_state.cal_bins_cw is None
                                or axis_state.cal_bins_ccw is None
                                or not self._cal_bins_fetched_az
                            ):
                                self._fetch_cal_bins(int(self.slave_az), axis_state, "AZ")
                            elif (
                                self._statistics_window_open
                                and not self._live_bins_inflight_az
                                and self._cal_bins_fetched_az
                            ):
                                self._fetch_live_bins(int(self.slave_az), axis_state, "AZ")
                                self._last_live_bins_az = time.time()
                        elif (
                            state == 2
                            and axis_name == "EL"
                            and bool(getattr(self, "enable_el", True))
                            and self._cal_data_ui_active()
                            and not self._acc_bins_chain_in_progress()
                        ):
                            dst_el = int(self.slave_el)
                            if not self._cal_bins_inflight_el and (
                                axis_state.cal_bins_cw is None
                                or axis_state.cal_bins_ccw is None
                                or not self._cal_bins_fetched_el
                            ):
                                self._fetch_cal_bins_el(dst_el, axis_state, "EL")
                            elif (
                                self._statistics_window_open
                                and not self._live_bins_inflight_el
                                and self._cal_bins_fetched_el
                            ):
                                self._fetch_live_bins_el(dst_el, axis_state, "EL")
                                self._last_live_bins_el = time.time()
                    return

                # Kalibrier-Bins + Live-Bins (case-insensitiv für Firmware-Varianten)
                cmd_u = (tel.cmd or "").upper()
                if cmd_u.startswith("ACK_GETCALBINS") or cmd_u.startswith("ACK_CALBINS"):
                    # Sequenz läuft: nur auswerten, wenn Pending NICHT selbst auf CAL-Bins wartet
                    # (sonst übernimmt on_done). Andernfalls ACK hier mergen — sonst geht es verloren,
                    # wenn gleichzeitig z. B. GETLIVEBINS pending ist (Statistikfenster sofort + CAL).
                    exp = self._hw_pending_expect_upper()
                    cal_pend = exp.startswith("ACK_GETCALBINS") or exp.startswith("ACK_CALBINS")
                    if axis_name == "AZ" and getattr(self, "_cal_bins_inflight_az", False):
                        if not cal_pend:
                            try:
                                self._async_reconcile_cal_bins_ack_az(tel, axis_state)
                            except Exception:
                                pass
                        return
                    if axis_name == "EL" and getattr(self, "_cal_bins_inflight_el", False):
                        if not cal_pend:
                            try:
                                self._async_reconcile_cal_bins_ack_el(
                                    tel, axis_state, int(self.slave_el)
                                )
                            except Exception:
                                pass
                        return
                    parts = (tel.params or "").strip().split(";")
                    if len(parts) >= 4:
                        dir_val = parse_int(parts[0])
                        start_val = parse_int(parts[1])
                        count_val = parse_int(parts[2])
                        if dir_val is not None and start_val is not None and count_val is not None:
                            bins = (
                                axis_state.cal_bins_cw if dir_val == 1 else axis_state.cal_bins_ccw
                            )
                            if bins is not None and 0 <= start_val < 72 and 1 <= count_val <= 12:
                                for i in range(count_val):
                                    v = parse_int(parts[3 + i]) if (3 + i) < len(parts) else None
                                    if v is not None:
                                        idx = start_val + i
                                        if idx < 72:
                                            bins[idx] = int(v)
                    return

                # Live-Bins (ACK_GETLIVEBINS: dir;start;count;v0;v1;...;vn)
                if cmd_u.startswith("ACK_GETLIVEBINS") or cmd_u.startswith("ACK_LIVEBINS"):
                    exp = self._hw_pending_expect_upper()
                    live_pend = exp.startswith("ACK_GETLIVEBINS") or exp.startswith("ACK_LIVEBINS")
                    if axis_name == "AZ" and getattr(self, "_live_bins_inflight_az", False):
                        if not live_pend:
                            try:
                                self._async_reconcile_live_bins_ack_az(tel, axis_state)
                            except Exception:
                                pass
                        return
                    if axis_name == "EL" and getattr(self, "_live_bins_inflight_el", False):
                        if not live_pend:
                            try:
                                self._async_reconcile_live_bins_ack_el(
                                    tel, axis_state, int(self.slave_el)
                                )
                            except Exception:
                                pass
                        return
                    parts = (tel.params or "").strip().split(";")
                    if len(parts) >= 4:
                        dir_val = parse_int(parts[0])
                        start_val = parse_int(parts[1])
                        count_val = parse_int(parts[2])
                        if dir_val is not None and start_val is not None and count_val is not None:
                            bins = (
                                axis_state.live_bins_cw
                                if dir_val == 1
                                else axis_state.live_bins_ccw
                            )
                            if bins is not None and 0 <= start_val < 72 and 1 <= count_val <= 12:
                                for i in range(count_val):
                                    v = parse_int(parts[3 + i]) if (3 + i) < len(parts) else None
                                    if v is not None:
                                        idx = start_val + i
                                        if idx < 72:
                                            bins[idx] = int(v)
                    return

                # ACC-Bins: verspätete ACK_GETACCBINS (falscher Pending-Block / Bus-Reihenfolge) mergen
                if cmd_u.startswith("ACK_GETACCBINS"):
                    if axis_name == "AZ" and getattr(self, "_acc_bins_inflight_az", False):
                        try:
                            self._async_merge_acc_bins_ack_az(tel, axis_state)
                        except Exception:
                            pass
                        return
                    if axis_name == "EL" and getattr(self, "_acc_bins_inflight_el", False):
                        try:
                            self._async_merge_acc_bins_ack_el(tel, axis_state)
                        except Exception:
                            pass
                        return
                    # Mitlauf / fremder Master: eigene Kette ist gestoppt — ACK mitschneiden,
                    # wenn Stromring (oder Statistik) die Bins braucht.
                    try:
                        foreign_ack = int(tel.dst) != int(self.master_id)
                    except Exception:
                        foreign_ack = False
                    want_sniff = False
                    try:
                        want_sniff = bool(
                            self._want_sniff_foreign_acc_bins(str(axis_name or ""))
                        )
                    except Exception:
                        want_sniff = False
                    if want_sniff:
                        # Eigene ACK nach Ketten-Abbruch und fremde ACK im Mitlauf in den Stromring.
                        if foreign_ack:
                            try:
                                self.note_foreign_master_activity(
                                    axis_state,
                                    set_target=False,
                                    foreign_master_id=int(tel.dst),
                                )
                            except Exception:
                                pass
                        try:
                            self._sniff_apply_acc_bins_ack(axis_state, tel)
                        except Exception:
                            pass
                    return
        except Exception:
            pass
