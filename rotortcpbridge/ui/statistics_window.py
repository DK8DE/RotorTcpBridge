"""Statistik-Fenster mit Last-Ringen (CAL/Langzeit/Aktuell) für AZ und EL."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, QTimer, Slot
from PySide6.QtGui import QCloseEvent, QHideEvent, QShowEvent
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QFrame,
    QSizePolicy,
    QGroupBox,
)

from ..app_icon import get_app_icon
from ..angle_utils import el_max_deg_from_rotor_type
from ..i18n import t
from ..compass.statistic_compass_widget import StatisticCompassWidget, parse_heatmap_scale


def _make_stat_row(
    cal_w: StatisticCompassWidget, live_w: StatisticCompassWidget, acc_w: StatisticCompassWidget
) -> QHBoxLayout:
    """Erstellt eine Zeile mit 3 Statistik-Kompassen (skalieren mit Fenster)."""
    row = QHBoxLayout()
    row.setSpacing(12)
    for lbl, w in [
        (t("stats.label_cal"), cal_w),
        (t("stats.label_longterm"), live_w),
        (t("stats.label_current"), acc_w),
    ]:
        box = QFrame()
        box.setFrameStyle(QFrame.Shape.StyledPanel)
        box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        l = QVBoxLayout(box)
        l.setContentsMargins(10, 10, 10, 10)
        l.addWidget(QLabel(lbl), alignment=Qt.AlignmentFlag.AlignCenter)
        w.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        # Mindestgröße kommt vom StatisticCompassWidget (EL 180° → ~2:1)
        l.addWidget(w, 1)  # stretch=1, füllt verfügbaren Platz
        row.addWidget(box, 1)
    return row


def _cal_stage_rings(axis) -> list[tuple] | None:
    """Drei CAL-Stufen (SETCALPWM1/2/3, Default 40/70/100 % PWM) als Ringliste, oder None wenn nichts da."""
    cw_s = getattr(axis, "cal_bins_stage_cw", None) or []
    ccw_s = getattr(axis, "cal_bins_stage_ccw", None) or []
    rings = []
    any_data = False
    for i in range(3):
        cw = cw_s[i] if i < len(cw_s) else None
        ccw = ccw_s[i] if i < len(ccw_s) else None
        if cw is not None or ccw is not None:
            any_data = True
        rings.append((cw, ccw))
    return rings if any_data else None


class StatisticsWindow(QDialog):
    """Fenster mit Statistik-Kompassen: AZ (Vollkreis), ggf. EL (Viertelkreis)."""

    def __init__(self, cfg: dict, controller, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.ctrl = controller
        self.setWindowTitle(t("stats.title"))
        self.setWindowFlag(Qt.WindowType.WindowMinimizeButtonHint, True)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.setWindowIcon(get_app_icon())
        self.setMinimumSize(520, 380)
        self.resize(700, 500)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        slave_az = cfg.get("rotor_bus", {}).get("slave_az", "?")
        slave_el = cfg.get("rotor_bus", {}).get("slave_el", "?")

        # AZ-Zeile (Vollkreis)
        self.gb_az = QGroupBox(f"AZ ID:{slave_az}")
        self.gb_az.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.stat_cal = StatisticCompassWidget(elevation=False)
        self.stat_live = StatisticCompassWidget(elevation=False)
        self.stat_placeholder = StatisticCompassWidget(elevation=False)
        az_row = _make_stat_row(self.stat_cal, self.stat_live, self.stat_placeholder)
        self.gb_az.setLayout(az_row)
        root.addWidget(self.gb_az, 1)  # stretch=1, skaliert mit Fenster

        # EL-Zeile (Viertelkreis), sichtbar wenn EL aktiv
        self.gb_el = QGroupBox(f"EL ID:{slave_el}")
        self.gb_el.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.stat_cal_el = StatisticCompassWidget(elevation=True)
        self.stat_live_el = StatisticCompassWidget(elevation=True)
        self.stat_placeholder_el = StatisticCompassWidget(elevation=True)
        el_row = _make_stat_row(self.stat_cal_el, self.stat_live_el, self.stat_placeholder_el)
        self.gb_el.setLayout(el_row)
        root.addWidget(self.gb_el, 1)  # stretch=1, skaliert mit Fenster

        self._update_el_visibility()
        self.refresh_rotor_ids()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        # Timer nur starten wenn Fenster gezeigt wird (showEvent)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        el_on = bool(getattr(self.ctrl, "enable_el", False))
        self.resize(1000, 1080 if el_on else 540)
        if hasattr(self.ctrl, "set_statistics_window_open"):
            self.ctrl.set_statistics_window_open(True)
        self.refresh_rotor_ids()
        if hasattr(self.ctrl, "request_immediate_stats"):
            self.ctrl.request_immediate_stats()  # Priorität 0, unmittelbar vor GETPOSDG
        self._timer.start(200)
        self._tick()

    def hideEvent(self, event: QHideEvent) -> None:
        """Minimieren/Verstecken: Flag zurücksetzen (closeEvent kommt bei Minimize nicht)."""
        self._timer.stop()
        if hasattr(self.ctrl, "set_statistics_window_open"):
            self.ctrl.set_statistics_window_open(False)
        super().hideEvent(event)

    def changeEvent(self, event: QEvent) -> None:
        """Windows: Minimize löst nicht immer hideEvent aus — StateChange abfangen."""
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized():
            self._timer.stop()
            if hasattr(self.ctrl, "set_statistics_window_open"):
                self.ctrl.set_statistics_window_open(False)

    def closeEvent(self, event: QCloseEvent) -> None:
        self._timer.stop()
        if hasattr(self.ctrl, "set_statistics_window_open"):
            self.ctrl.set_statistics_window_open(False)
        super().closeEvent(event)

    def _update_el_visibility(self) -> None:
        """AZ/EL-Zeilen anzeigen/ausblenden je nach enable_az / enable_el."""
        az_on = bool(getattr(self.ctrl, "enable_az", True))
        el_on = bool(getattr(self.ctrl, "enable_el", False))
        self.gb_az.setVisible(az_on)
        self.gb_el.setVisible(el_on)

    def refresh_rotor_ids(self) -> None:
        """Slave-IDs aus dem laufenden Controller (nach Profilwechsel)."""
        try:
            saz = int(getattr(self.ctrl, "slave_az"))
        except Exception:
            saz = (self.cfg.get("rotor_bus") or {}).get("slave_az", "?")
        try:
            sel = int(getattr(self.ctrl, "slave_el"))
        except Exception:
            sel = (self.cfg.get("rotor_bus") or {}).get("slave_el", "?")
        try:
            self.gb_az.setTitle(f"AZ ID:{saz}")
        except Exception:
            pass
        try:
            self.gb_el.setTitle(f"EL ID:{sel}")
        except Exception:
            pass
        self._update_el_visibility()

    def update_el_rotor_type_display(self) -> None:
        """EL-Statistik-Bögen auf 90°/180° laut GETROTORTYPE."""
        mx = el_max_deg_from_rotor_type(getattr(self.ctrl, "el_rotor_type", None))
        for w in (self.stat_cal_el, self.stat_live_el, self.stat_placeholder_el):
            try:
                w.set_el_max_deg(mx)
            except Exception:
                pass

    def _apply_cal_widget(self, widget: StatisticCompassWidget, axis, live_cw, live_ccw) -> None:
        """CAL: 3 Stufen-Ringe (innen Stufe 1, außen Stufe 3); Fallback LIVE / alte Alias-Bins."""
        rings = _cal_stage_rings(axis)
        if rings is not None:
            widget.set_multi_bins(rings)
            return
        cal_cw = getattr(axis, "cal_bins_cw", None)
        cal_ccw = getattr(axis, "cal_bins_ccw", None)
        cal_state = getattr(axis, "cal_state", 0)
        if cal_cw is not None or cal_ccw is not None or cal_state == 2:
            widget.set_bins(cal_cw, cal_ccw)
        else:
            widget.set_bins(live_cw, live_ccw)

    @Slot()
    def _tick(self) -> None:
        try:
            self.refresh_rotor_ids()
            self.update_el_rotor_type_display()
            ui0 = self.cfg.get("ui", {})
            az_sc = parse_heatmap_scale(ui0, "az")
            el_sc = parse_heatmap_scale(ui0, "el")
            for w in (self.stat_cal, self.stat_live, self.stat_placeholder):
                w.set_heatmap_scale(az_sc)
            for w in (self.stat_cal_el, self.stat_live_el, self.stat_placeholder_el):
                w.set_heatmap_scale(el_sc)

            az = self.ctrl.az
            live_cw = getattr(az, "live_bins_cw", None)
            live_ccw = getattr(az, "live_bins_ccw", None)

            self._apply_cal_widget(self.stat_cal, az, live_cw, live_ccw)
            self.stat_live.set_bins(live_cw, live_ccw)
            acc_cw = getattr(az, "acc_bins_cw", None)
            acc_ccw = getattr(az, "acc_bins_ccw", None)
            self.stat_placeholder.set_bins(acc_cw, acc_ccw)

            # EL-Daten wenn aktiv
            el_on = bool(getattr(self.ctrl, "enable_el", False))
            if el_on:
                el = getattr(self.ctrl, "el", None)
                if el is not None:
                    el_live_cw = getattr(el, "live_bins_cw", None)
                    el_live_ccw = getattr(el, "live_bins_ccw", None)
                    self._apply_cal_widget(self.stat_cal_el, el, el_live_cw, el_live_ccw)
                    self.stat_live_el.set_bins(el_live_cw, el_live_ccw)
                    self.stat_placeholder_el.set_bins(
                        getattr(el, "acc_bins_cw", None),
                        getattr(el, "acc_bins_ccw", None),
                    )
        except Exception:
            pass
