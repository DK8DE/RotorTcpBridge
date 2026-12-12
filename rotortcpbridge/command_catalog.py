from __future__ import annotations

"""
Befehlskatalog (CMD) inkl. Kurzinfos/Tooltips.
"""

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class CommandSpec:
    """Metadaten eines Rotor-CMDs."""

    name: str
    kind: str = "none"
    params_literal: Optional[str] = None
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    decimals: Optional[int] = None
    step: Optional[float] = None
    default: Optional[float] = None
    help_text: str = ""
    help_text_en: str = ""


SPECS_DATA: list[dict] = [
    {
        "name": "TEST",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Verbindungstest (Ping).",
        "help_text_en": "Connection test (Ping).",
    },
    {
        "name": "STOP",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Weicher Stop (normales Abbremsen). Beendet eine Positionsfahrt. Fehler werden NICHT gelöscht.",
        "help_text_en": "Soft stop (normal braking). Ends a position move. Errors are NOT cleared.",
    },
    {
        "name": "NSTOP",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Not-Stop über RS485. Setzt sofort Fehler SE_NSTOP_CMD und stoppt.",
        "help_text_en": "Emergency stop via RS485. Immediately sets error SE_NSTOP_CMD and stops.",
    },
    {
        "name": "GETREF",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Abfragen, ob Referenz (Homing) vorhanden ist. Antwort: 0 = nicht referenziert, 1 = referenziert.",
        "help_text_en": "Query whether reference (homing) is available. Response: 0 = not homed, 1 = homed.",
    },
    {
        "name": "GETHOMING",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Abfragen, ob gerade ein Homing läuft (1/0). Bei Absolutencodern (SSI/Inklinometer) immer 0.",
        "help_text_en": "Query whether homing is currently running (1/0). Absolute encoders (SSI/inclinometer): always 0.",
    },
    {
        "name": "GETPOSDG",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Aktuelle Position in Grad (0,01°). Rückgabe ist immer die Offset-korrigierte Position.",
        "help_text_en": "Current position in degrees (0.01°). Return value is always the offset-corrected position.",
    },
    {
        "name": "GETMOVE",
        "kind": "none",
        "params_literal": "0",
        "help_text": (
            "Bewegungsstatus lesen. 1 = Positionsfahrt, JOG oder Homing aktiv; "
            "0 = Stillstand. Unabhängig von GETHOMING (nur Homing). "
            "In der Bridge zusammen mit GETPOSDG gepollt (Fährt-LED)."
        ),
        "help_text_en": (
            "Read motion status. 1 = position move, JOG or homing active; "
            "0 = standstill. Independent of GETHOMING (homing only). "
            "Polled with GETPOSDG in the bridge (moving LED)."
        ),
    },
    {
        "name": "GETIS",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Aktueller Strommesswert (mV) nach Offset-Abzug. Wird passend zur Bewegungsrichtung aus IS1/IS2 gewählt.",
        "help_text_en": "Current measurement value (mV) after offset subtraction. Selected from IS1/IS2 based on direction of movement.",
    },
    {
        "name": "GETTEMPA",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Umgebungstemperatur in °C. DS18B20, 2 Nachkommastellen.",
        "help_text_en": "Ambient temperature in °C. DS18B20, 2 decimal places.",
    },
    {
        "name": "GETTEMPM",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Motortemperatur in °C. Wenn Motor-Sensor deaktiviert: immer 0.",
        "help_text_en": "Motor temperature in °C. If motor sensor disabled: always 0.",
    },
    {
        "name": "SETANEMOOF",
        "kind": "float",
        "min_value": -200.0,
        "max_value": 200.0,
        "decimals": 1,
        "step": 0.1,
        "default": 0.0,
        "help_text": "Offset für Windmesser (km/h) setzen. Empfehlung: -5 bis +5. Hilfreich wenn Sensor bei Windstille nicht 0 zeigt.",
        "help_text_en": "Set wind meter offset (km/h). Recommended: -5 to +5. Helpful if sensor does not show 0 at calm wind.",
    },
    {
        "name": "GETANEMOOF",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Offset der Windgeschwindigkeit (km/h) lesen (1 Nachkommastelle, z.B. -1,5). Wert stammt aus NVS/Preferences Key ano.",
        "help_text_en": "Read wind speed offset (km/h) (1 decimal place, e.g. -1.5). Value from NVS/Preferences key ano.",
    },
    {
        "name": "SETWINDENABLE",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": "Windauswertung aktivieren (1) / deaktivieren (0). 0 = aus, 1 = ein. Wird gespeichert.",
        "help_text_en": "Enable (1) / disable (0) wind evaluation. 0 = off, 1 = on. Saved.",
    },
    {
        "name": "GETWINDENABLE",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Aktivstatus Windauswertung lesen. 0 = aus, 1 = ein.",
        "help_text_en": "Read wind evaluation active status. 0 = off, 1 = on.",
    },
    {
        "name": "GETANEMO",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Windgeschwindigkeit vom Windmesser in km/h. 0..200 km/h, 1 Nachkommastelle, inkl. Offset.",
        "help_text_en": "Wind speed from anemometer in km/h. 0..200 km/h, 1 decimal place, including offset.",
    },
    {
        "name": "GETBEAUFORT",
        "kind": "none",
        "params_literal": "0",
        "help_text": (
            "Windstärke als Beaufortwert (0–12). Liest die aktuelle Windstärke vom RS485-Wind-/Richtungssensor. "
            "0 = Windstille oder deaktivierter Sensor. Bei deaktiviertem Sensor oder ohne Hardware: NAK (NOWIND/NOHW). "
            'Ideal für Anzeige wie „ruhig", „frisch" oder „stark" ohne km/h-Umrechnung.'
        ),
        "help_text_en": (
            "Wind strength as Beaufort value (0–12). Reads current wind strength from RS485 wind/direction sensor. "
            "0 = calm or disabled sensor. Without hardware or disabled: NAK (NOWIND/NOHW). "
            'Ideal for display like "calm", "fresh" or "strong" without km/h conversion.'
        ),
    },
    {
        "name": "SETWINDDIROF",
        "kind": "float",
        "min_value": -360.0,
        "max_value": 360.0,
        "decimals": 1,
        "step": 0.1,
        "default": 0.0,
        "help_text": "Windrichtungs-Offset (Grad) setzen. Wird gespeichert und sofort angewendet.",
        "help_text_en": "Set wind direction offset (degrees). Saved and applied immediately.",
    },
    {
        "name": "GETWINDDIROF",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Richtungs-Offset in Grad lesen (1 Nachkommastelle, z.B. -12,3). Wert stammt aus NVS/Preferences Key wdo.",
        "help_text_en": "Read direction offset in degrees (1 decimal place, e.g. -12.3). Value from NVS/Preferences key wdo.",
    },
    {
        "name": "GETWINDDIR",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Errechnete Windrichtung in Grad lesen (0..359,9). Aus Lastprofil-Auswertung.",
        "help_text_en": "Read calculated wind direction in degrees (0..359.9). From load profile evaluation.",
    },
    {
        "name": "SETTEMPA",
        "kind": "int",
        "min_value": -40.0,
        "max_value": 125.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": "Warnschwelle Umgebungstemperatur setzen. Wert in °C. <=0 deaktiviert Warnung.",
        "help_text_en": "Set ambient temperature warning threshold. Value in °C. <=0 disables warning.",
    },
    {
        "name": "SETTEMPM",
        "kind": "int",
        "min_value": -40.0,
        "max_value": 125.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": "Warnschwelle Motortemperatur setzen. Wert in °C. <=0 deaktiviert Warnung.",
        "help_text_en": "Set motor temperature warning threshold. Value in °C. <=0 disables warning.",
    },
    {
        "name": "GETTEMPAW",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Warnschwelle Umgebungstemperatur (°C) lesen. <=0 deaktiviert die Warnung.",
        "help_text_en": "Read ambient temperature warning threshold (°C). <=0 disables the warning.",
    },
    {
        "name": "GETTEMPMW",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Warnschwelle Motortemperatur (°C) lesen. <=0 deaktiviert die Warnung.",
        "help_text_en": "Read motor temperature warning threshold (°C). <=0 disables the warning.",
    },
    {
        "name": "GETSWAPTMP",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Zuordnung Temperaturfühler lesen. 0 = normal, 1 = vertauscht.",
        "help_text_en": "Read temperature sensor assignment. 0 = normal, 1 = swapped.",
    },
    {
        "name": "SETSWAPTEMP",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": "Zuordnung Temperaturfühler setzen. 0 = normal, 1 = vertauscht. Wird gespeichert.",
        "help_text_en": "Set temperature sensor assignment. 0 = normal, 1 = swapped. Saved.",
    },
    {
        "name": "SETCOLDT",
        "kind": "int",
        "min_value": -40.0,
        "max_value": 50.0,
        "decimals": 0,
        "step": 1.0,
        "default": 5.0,
        "help_text": "Kälte-Schwelle (°C) setzen. Unterhalb: Extra-Reibung erlaubt.",
        "help_text_en": "Set cold threshold (°C). Below this: extra friction allowed.",
    },
    {
        "name": "GETCOLDT",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Kälte-Schwelle (°C) lesen. Unterhalb: Extra-Reibung erlaubt.",
        "help_text_en": "Read cold threshold (°C). Below this: extra friction allowed.",
    },
    {
        "name": "SETCOLDP",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 100.0,
        "decimals": 0,
        "step": 1.0,
        "default": 10.0,
        "help_text": "Extra-Reibung bei Kälte (%) setzen. Empf.: 10..25.",
        "help_text_en": "Set extra friction at cold (%). Rec.: 10..25.",
    },
    {
        "name": "GETCOLDP",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Extra-Reibung bei Kälte (%) lesen. Erlaubter Zuschlag.",
        "help_text_en": "Read extra friction at cold (%). Allowed addition.",
    },
    {
        "name": "SETCALIGNDG",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 90.0,
        "decimals": 0,
        "step": 1.0,
        "default": 10.0,
        "help_text": "Kalibrierung: Rampenbereich (Grad) setzen, der ignoriert wird. Empf.: 10 (Test) oder 30 (robust).",
        "help_text_en": "Calibration: set ramp range (degrees) to ignore. Rec.: 10 (test) or 30 (robust).",
    },
    {
        "name": "GETCALIGNDG",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Kalibrierung: Rampenbereich (Grad) lesen, der ignoriert wird.",
        "help_text_en": "Calibration: read ramp range (degrees) to ignore.",
    },
    {
        "name": "SETSTATMINDG",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 360.0,
        "decimals": 0,
        "step": 1.0,
        "default": 60.0,
        "help_text": "Statistik: Mindestbewegung (°) setzen. Nur Bewegungen > Wert zählen. Empf.: 30..90.",
        "help_text_en": "Statistics: set minimum movement (°). Only movements > value count. Rec.: 30..90.",
    },
    {
        "name": "GETSTATMINDG",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Statistik: Mindestbewegung (°) lesen. Nur große Fahrten zählen.",
        "help_text_en": "Statistics: read minimum movement (°). Only large moves count.",
    },
    {
        "name": "SETDRAG",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 200.0,
        "decimals": 0,
        "step": 1.0,
        "default": 25.0,
        "help_text": 'Schwellwert „mehr Reibung" (%) setzen. Mittelwert für Lastprofil. Empf.: 15..30.',
        "help_text_en": 'Set "more friction" threshold (%). Mean for load profile. Rec.: 15..30.',
    },
    {
        "name": "GETDRAG",
        "kind": "none",
        "params_literal": "0",
        "help_text": 'Schwellwert „mehr Reibung" (%) lesen. Mittelwert-Schwellwert.',
        "help_text_en": 'Read "more friction" threshold (%). Mean value threshold.',
    },
    {
        "name": "SETRAPDG",
        "kind": "float",
        "min_value": 0.0,
        "max_value": 360.0,
        "decimals": 2,
        "step": 0.1,
        "default": 5.0,
        "help_text": (
            "Ignore-Länge (Grad) für Acc-Bins / GETACCBINS setzen. Unabhängig von der Fahr-Rampe "
            "(SETRAMP/SETCALIGNDG). Default 5,00°. NVS rap."
        ),
        "help_text_en": (
            "Set ignore length (degrees) for Acc bins / GETACCBINS. Independent of drive ramp "
            "(SETRAMP/SETCALIGNDG). Default 5.00°. NVS rap."
        ),
    },
    {
        "name": "GETRAPDG",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Ignore-Länge (Grad) für Acc-Bins / GETACCBINS lesen (NVS rap, Default 5,00).",
        "help_text_en": "Read ignore length (degrees) for Acc bins / GETACCBINS (NVS rap, default 5.00).",
    },
    {
        "name": "SETDRAGBINS",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 100.0,
        "decimals": 0,
        "step": 1.0,
        "default": 30.0,
        "help_text": "Anteil Bins über Schwellwert (%) setzen. Empf.: 30..70.",
        "help_text_en": "Set proportion of bins above threshold (%). Rec.: 30..70.",
    },
    {
        "name": "GETDRAGBINS",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Anteil Bins über Schwellwert (%) lesen. Wie viele Winkel-Bins müssen drüber sein.",
        "help_text_en": "Read proportion of bins above threshold (%). How many angle bins must be above.",
    },
    {
        "name": "SETDRAGPERSIST",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 50.0,
        "decimals": 0,
        "step": 1.0,
        "default": 3.0,
        "help_text": "Persistenz (Anzahl Fahrten) setzen. Wie oft hintereinander. Empf.: 3..5.",
        "help_text_en": "Set persistence (number of moves). How many times in a row. Rec.: 3..5.",
    },
    {
        "name": "GETDRAGPERSIST",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Persistenz (Anzahl Fahrten) lesen. Wie viele große Fahrten hintereinander nötig.",
        "help_text_en": "Read persistence (number of moves). How many large moves in a row needed.",
    },
    {
        "name": "SETWINDPEAK",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 200.0,
        "decimals": 0,
        "step": 1.0,
        "default": 60.0,
        "help_text": "Wind: Peak-Schwellwert (%) setzen. Für Böen. Empf.: 25..60.",
        "help_text_en": "Wind: set peak threshold (%). For gusts. Rec.: 25..60.",
    },
    {
        "name": "GETWINDPEAK",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Wind: Peak-Schwellwert (%) lesen. Für Böen/kurzzeitig hohe Last.",
        "help_text_en": "Wind: read peak threshold (%). For gusts/short high load.",
    },
    {
        "name": "SETWINDCOH",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 100.0,
        "decimals": 0,
        "step": 1.0,
        "default": 55.0,
        "help_text": 'Wind: Mindest-Kohärenz (%) setzen. Wie „gerichtet" die Last sein muss. Empf.: 50..70.',
        "help_text_en": 'Wind: set minimum coherence (%). How "directed" the load must be. Rec.: 50..70.',
    },
    {
        "name": "GETWINDCOH",
        "kind": "none",
        "params_literal": "0",
        "help_text": 'Wind: Mindest-Kohärenz (%) lesen. Wie „gerichtet" die Last sein muss.',
        "help_text_en": 'Wind: read minimum coherence (%). How "directed" the load must be.',
    },
    {
        "name": "GETCALVALID",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Gültige Kalibrierung gespeichert? 0 = nein, 1 = ja.",
        "help_text_en": "Valid calibration saved? 0 = no, 1 = yes.",
    },
    {
        "name": "SETCAL",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Kalibrierfahrt starten: 3 Stufen bei SETCALPWM1/2/3 (Default 40/70/100 % PWM, je CW/CCW), Stromprofil lernen. Nur wenn referenziert (REFF).",
        "help_text_en": "Start calibration run: 3 stages at SETCALPWM1/2/3 (default 40/70/100% PWM, CW/CCW each), learn current profile. Only when homed (REFF).",
    },
    {
        "name": "ABORTCAL",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Kalibrierfahrt abbrechen. Stoppt Kalibrierung, Daten bleiben.",
        "help_text_en": "Abort calibration run. Stops calibration, data remains.",
    },
    {
        "name": "DELCAL",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Gespeicherte Kalibrierung löschen. Danach GETCALVALID=0.",
        "help_text_en": "Delete saved calibration. After this GETCALVALID=0.",
    },
    {
        "name": "CLRSTAT",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Live-Statistik löschen. Gut vor Tests, damit nur aktuelle Fahrten zählen.",
        "help_text_en": "Clear live statistics. Good before tests so only current moves count.",
    },
    {
        "name": "GETCALSTATE",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Status Kalibrierfahrt. Antwort: state;progress;stage. state: 0=IDLE,1=RUNNING,2=DONE,3=ABORT. stage: 0=inaktiv, 1–3=PWM-Stufe. Progress über alle 3 Stufen (je ⅓).",
        "help_text_en": "Calibration run status. Response: state;progress;stage. state: 0=IDLE,1=RUNNING,2=DONE,3=ABORT. stage: 0=inactive, 1–3=PWM stage. Progress spans all 3 stages (⅓ each).",
    },
    {
        "name": "SETCALPWM1",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 100.0,
        "decimals": 0,
        "step": 1.0,
        "default": 40.0,
        "help_text": "Kalibrier-Stufe 1: PWM (%) setzen. Default 40. Muss unter SETCALPWM2 liegen.",
        "help_text_en": "Calibration stage 1: set PWM (%). Default 40. Must be below SETCALPWM2.",
    },
    {
        "name": "GETCALPWM1",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Kalibrier-Stufe 1: PWM (%) lesen. Default 40.",
        "help_text_en": "Calibration stage 1: read PWM (%). Default 40.",
    },
    {
        "name": "SETCALPWM2",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 100.0,
        "decimals": 0,
        "step": 1.0,
        "default": 70.0,
        "help_text": "Kalibrier-Stufe 2: PWM (%) setzen. Default 70. Zwischen Stufe 1 und 3.",
        "help_text_en": "Calibration stage 2: set PWM (%). Default 70. Between stage 1 and 3.",
    },
    {
        "name": "GETCALPWM2",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Kalibrier-Stufe 2: PWM (%) lesen. Default 70.",
        "help_text_en": "Calibration stage 2: read PWM (%). Default 70.",
    },
    {
        "name": "SETCALPWM3",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 100.0,
        "decimals": 0,
        "step": 1.0,
        "default": 100.0,
        "help_text": "Kalibrier-Stufe 3: PWM (%) setzen. Default 100. Oberste Stufe der Kalibrierfahrt.",
        "help_text_en": "Calibration stage 3: set PWM (%). Default 100. Top stage of the calibration run.",
    },
    {
        "name": "GETCALPWM3",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Kalibrier-Stufe 3: PWM (%) lesen. Default 100.",
        "help_text_en": "Calibration stage 3: read PWM (%). Default 100.",
    },
    {
        "name": "GETLOADSTAT",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Last-Statistik. Antwort: mean%;peak%;coh%;moves. Delta zur Kalibrierung.",
        "help_text_en": "Load statistics. Response: mean%;peak%;coh%;moves. Delta from calibration.",
    },
    {
        "name": "GETWIND",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Wind-Schätzung aus Motorlastprofil. Antwort: peak%;coh%;dirDeg;peakDeg.",
        "help_text_en": "Wind estimate from motor load profile. Response: peak%;coh%;dirDeg;peakDeg.",
    },
    {
        "name": "GETCALBINS",
        "kind": "none",
        "params_literal": "1;1;0;12",
        "help_text": "Kalibrier-Bins lesen (72 Bins je Richtung). Params: stage;dir;start;count. stage 1–3 = PWM-Stufen (SETCALPWM1/2/3, Default 40/70/100 %).",
        "help_text_en": "Read calibration bins (72 bins per direction). Params: stage;dir;start;count. stage 1–3 = PWM stages (SETCALPWM1/2/3, default 40/70/100%).",
    },
    {
        "name": "GETLIVEBINS",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Live-Bins lesen (72 Bins). Wie GETCALBINS, aktuelle Betriebsdaten.",
        "help_text_en": "Read live bins (72 bins). Like GETCALBINS, current operating data.",
    },
    {
        "name": "GETACCBINS",
        "kind": "none",
        "params_literal": "1;0;12",
        "help_text": "Schnelle aktuelle Last-Statistik (72 Bins). Params: DIR;START;COUNT. Reagiert schneller als GETLIVEBINS. Funktioniert auch ohne Kalibrierung.",
        "help_text_en": "Fast current load statistics (72 bins). Params: DIR;START;COUNT. Responds faster than GETLIVEBINS. Works without calibration.",
    },
    {
        "name": "SETACCBINSRST",
        "kind": "none",
        "params_literal": "1",
        "help_text": "ACC-Bin-Statistik zurücksetzen. Nur die schnelle ACC-Statistik wird gelöscht, nicht LIVE oder Kalibrierung.",
        "help_text_en": "Reset ACC bin statistics. Only the fast ACC statistics are cleared, not LIVE or calibration.",
    },
    {
        "name": "GETDELTABINS",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Delta-Bins in % lesen (PWM-interpoliert gegen die 3 CAL-Stufen; wie Warnlogik). Werte können negativ sein.",
        "help_text_en": "Read delta bins in % (PWM-interpolated against the 3 CAL stages; same as warn logic). Values can be negative.",
    },
    {
        "name": "GETWARN",
        "kind": "none",
        "params_literal": "0",
        "help_text": 'Warnungen abfragen. Antwort: "0" oder "id;id;..." (mehrere möglich).',
        "help_text_en": 'Query warnings. Response: "0" or "id;id;..." (multiple possible).',
    },
    {
        "name": "DELWARN",
        "kind": "none",
        "params_literal": "1",
        "help_text": "Warnungen löschen. Antwort ACK_DELWARN:1",
        "help_text_en": "Delete warnings. Response ACK_DELWARN:1",
    },
    {
        "name": "GETERR",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Aktuellen Fehlercode abfragen. Antwort ACK_ERR mit Code oder 0.",
        "help_text_en": "Query current error code. Response ACK_ERR with code or 0.",
    },
    {
        "name": "SETREF",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": "Homing (1) oder Fehler quittieren (0). Während die GUI einen Fehler zeigt, reicht SETREF oft nicht – Rotor prüfen, Meldung schließen, App neu starten. Warnungen: DELWARN.",
        "help_text_en": "Homing (1) or acknowledge fault (0). While the app shows an error, SETREF often is not enough – check rotor, close message, restart app. Warnings: DELWARN.",
    },
    {
        "name": "JOG",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 2.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": (
            "Manuelles Verfahren: 1 = Richtung Amin („minus“), 2 = Richtung Amax, "
            "0 = Stopp mit Rampe. Unter Amin / über Amax nur im Setup-Modus (SETSETUP:1)."
        ),
        "help_text_en": (
            "Manual movement: 1 = towards Amin (\"minus\"), 2 = towards Amax, "
            "0 = ramped stop. Below Amin / above Amax only in setup mode (SETSETUP:1)."
        ),
    },
    {
        "name": "SETJOGTOUT",
        "kind": "int",
        "min_value": 100.0,
        "max_value": 5000.0,
        "decimals": 0,
        "step": 1.0,
        "default": 500.0,
        "help_text": (
            "JOG-Watchdog-Timeout (ms) setzen. Ohne neuen JOG:1/2 in dieser Zeit stoppt der Rotor weich. "
            "Zulässig 100…5000 ms (NVS jogt)."
        ),
        "help_text_en": (
            "Set JOG watchdog timeout (ms). Without a new JOG:1/2 within this time the rotor soft-stops. "
            "Allowed 100…5000 ms (NVS jogt)."
        ),
    },
    {
        "name": "GETJOGTOUT",
        "kind": "none",
        "params_literal": "0",
        "help_text": "JOG-Watchdog-Timeout (ms) lesen. Default oft 500 ms.",
        "help_text_en": "Read JOG watchdog timeout (ms). Default often 500 ms.",
    },
    {
        "name": "SETSETUP",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 1.0,
        "help_text": (
            "Setup-Modus: 1 = an (JOG ohne Amin/Amax, auch negativ/über Max, ohne Referenz, "
            "Stall aus; GETPOSDG = Rohwinkel), 0 = aus (JOG-Stopp, Achsgrenzen und Stall wieder aktiv)."
        ),
        "help_text_en": (
            "Setup mode: 1 = on (JOG without Amin/Amax, also negative/above max, without reference, "
            "stall off; GETPOSDG = raw angle), 0 = off (JOG stops, axis limits and stall active again)."
        ),
    },
    {
        "name": "GETSETUP",
        "kind": "none",
        "params_literal": "0",
        "help_text": (
            "Setup-Modus lesen. 0 = aus (Grenzen aktiv), 1 = an (freie Fahrt). "
            "Grenzen sind wieder aktiv, sobald GETSETUP = 0 (nach SETSETUP:0, Reboot oder SoftAP-Ende)."
        ),
        "help_text_en": (
            "Read setup mode. 0 = off (limits active), 1 = on (free movement). "
            "Limits are active again as soon as GETSETUP = 0 (after SETSETUP:0, reboot or SoftAP end)."
        ),
    },
    {
        "name": "SETSRVJOG",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 2.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": (
            "Service-JOG nur bei unreferenziert/Stall, ohne freie Grenzen. "
            "Zum Einmessen unter/über Amin/Amax immer SETSETUP verwenden."
        ),
        "help_text_en": (
            "Service JOG only when unreferenced/stalled, without free limits. "
            "For calibrating below/above Amin/Amax always use SETSETUP."
        ),
    },
    {
        "name": "GETSRVJOG",
        "kind": "none",
        "params_literal": "0",
        "help_text": (
            "Service-JOG-Status lesen (0/1). Nicht persistent (nach Reboot/SoftAP-Ende aus)."
        ),
        "help_text_en": (
            "Read service-JOG status (0/1). Not persistent (off after reboot/SoftAP end)."
        ),
    },
    {
        "name": "SETPOSHERE",
        "kind": "float",
        "min_value": -720.0,
        "max_value": 720.0,
        "decimals": 2,
        "step": 0.01,
        "default": 0.0,
        "help_text": (
            "Aktuelle Position als Winkel setzen (ohne Fahrt), z. B. SETPOSHERE:0,00 an der "
            "mechanischen Null. Ersatz: SETENCCOUNT:0. Danach GETPOSDG ≈ Soll."
        ),
        "help_text_en": (
            "Set the current position as the given angle (no movement), e.g. SETPOSHERE:0,00 at the "
            "mechanical zero. Alternative: SETENCCOUNT:0. Then GETPOSDG ≈ target."
        ),
    },
    {
        "name": "SETENCCOUNT",
        "kind": "int",
        "min_value": -1000000000.0,
        "max_value": 1000000000.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": (
            "Encoder-Zählerstand (Counts) live auf einen beliebigen Wert setzen und in FRAM-POS "
            "speichern (Typ 1/2; Typ 3: Turn+Pos, max. 2×CPR; Typ 4: NAK). "
            "ACK liefert den gesetzten Wert."
        ),
        "help_text_en": (
            "Set the encoder count live to any value and store it in FRAM-POS "
            "(type 1/2; type 3: turn+pos, max. 2×CPR; type 4: NAK). "
            "The ACK returns the value that was set."
        ),
    },
    {
        "name": "GETENCCOUNT",
        "kind": "none",
        "params_literal": "0",
        "help_text": (
            "Aktuellen Encoder-Zählerstand (Counts) lesen. Zum Einmessen (SETENCCAX / SETENCCRI): "
            "Counts an der mechanischen Max-Stellung (Null = 0) = Wert für den Bereich 0° … SETMAXDG."
        ),
        "help_text_en": (
            "Read current encoder count. For calibration (SETENCCAX / SETENCCRI): "
            "count at the mechanical max position (zero = 0) = value for the range 0° … SETMAXDG."
        ),
    },
    {
        "name": "SETPOSDG",
        "kind": "float",
        "min_value": 0.0,
        "max_value": 720.0,
        "decimals": 2,
        "step": 0.01,
        "default": 0.0,
        "help_text": "Positionsfahrt in Grad starten. Ziel 0…MAXDG (bei MAXDG>360 z. B. Overlap 370° bis 720°). Bei kleinen Schritten ARRTOL evtl. größer wählen.",
        "help_text_en": "Start position move in degrees. Target 0…MAXDG (with MAXDG>360 e.g. overlap 370° up to 720°). For small steps increase ARRTOL if needed.",
    },
    {
        "name": "SETPOSCC",
        "kind": "float",
        "min_value": 0.0,
        "max_value": 720.0,
        "decimals": 2,
        "step": 0.01,
        "default": 0.0,
        "help_text": "Kompass-Soll in Grad (Anzeige), keine Positionsfahrt. Ziel 0…MAXDG. Optional ``Winkel;Rotor-ID`` (z.B. 151,30;20) für AZ/EL-Zuordnung bei Ziel PC-Master.",
        "help_text_en": "Compass target in degrees (display only), no position move. Target 0…MAXDG. Optional ``angle;rotor_id`` (e.g. 151,30;20) to pick AZ vs EL when destination is the PC master.",
    },
    {
        "name": "SETID",
        "kind": "int",
        "min_value": 1.0,
        "max_value": 254.0,
        "decimals": 0,
        "step": 1.0,
        "default": 20.0,
        "help_text": "Slave-Adresse setzen und speichern. Achtung: danach neue Adresse verwenden.",
        "help_text_en": "Set and save slave address. Note: use new address afterwards.",
    },
    {
        "name": "GETID",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Slave-Adresse lesen. Rückgabe 0..255.",
        "help_text_en": "Read slave address. Return value 0..255.",
    },
    {
        "name": "GETVERSION",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Firmware-Version des Rotors lesen.",
        "help_text_en": "Read rotor firmware version.",
    },
    {
        "name": "SETROTORID",
        "kind": "int",
        "min_value": 1.0,
        "max_value": 254.0,
        "decimals": 0,
        "step": 1.0,
        "default": 20.0,
        "help_text": "Neue Slave-Adresse per Broadcast (DST 255) an alle Teilnehmer senden. Nur anwenden, wenn genau ein Rotor am Bus hängt.",
        "help_text_en": "Send new slave address via broadcast (DST 255). Use only when exactly one rotor is on the bus.",
    },
    {
        "name": "SETROTORTYPE",
        "kind": "int",
        "min_value": 1.0,
        "max_value": 3.0,
        "decimals": 0,
        "step": 1.0,
        "default": 1.0,
        "help_text": "Rotortyp setzen und speichern. 1 = Rotation (Azimut), 2 = Elevation 90°, 3 = Elevation 180°.",
        "help_text_en": "Set and save rotor type. 1 = rotation (azimuth), 2 = elevation 90°, 3 = elevation 180°.",
    },
    {
        "name": "GETROTORTYPE",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Rotortyp lesen. 1 = Rotation (Azimut), 2 = Elevation 90°, 3 = Elevation 180°.",
        "help_text_en": "Read rotor type. 1 = rotation (azimuth), 2 = elevation 90°, 3 = elevation 180°.",
    },
    {
        "name": "SETBEGINDG",
        "kind": "float",
        "min_value": 0.0,
        "max_value": 360.0,
        "decimals": 2,
        "step": 0.01,
        "default": 0.0,
        "help_text": "Min-Winkel (Achsenanfang) setzen. Typisch 0,00.",
        "help_text_en": "Set minimum angle (axis start). Typically 0.00.",
    },
    {
        "name": "GETBEGINDG",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Min-Winkel (Achsenanfang) lesen. In 0,01°.",
        "help_text_en": "Read minimum angle (axis start). In 0.01°.",
    },
    {
        "name": "SETMAXDG",
        "kind": "float",
        "min_value": 0.0,
        "max_value": 720.0,
        "decimals": 2,
        "step": 0.01,
        "default": 360.0,
        "help_text": "Max-Winkel setzen. Typisch 360,00; Encoder Typ 1/2/3 bis 720° (Overlap, z. B. 420). Typ 4/5 (Inklinometer): typisch 90 oder 180.",
        "help_text_en": "Set maximum angle. Typically 360.00; encoder types 1/2/3 up to 720° (overlap, e.g. 420). Types 4/5 (inclinometer): typically 90 or 180.",
    },
    {
        "name": "GETMAXDG",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Max-Winkel lesen. In 0,01°.",
        "help_text_en": "Read maximum angle. In 0.01°.",
    },
    {
        "name": "SETDGOFFSET",
        "kind": "float",
        "min_value": 0.0,
        "max_value": 30.0,
        "decimals": 2,
        "step": 0.01,
        "default": 2.5,
        "help_text": "Offset (Grad) setzen. Wird bei Ausgabe/Regelung abgezogen. Typisch 2,25 oder 2,50.",
        "help_text_en": "Set offset (degrees). Subtracted during output/control. Typically 2.25 or 2.50.",
    },
    {
        "name": "GETDGOFFSET",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Offset (Grad) lesen. Wird bei Positionsausgabe abgezogen.",
        "help_text_en": "Read offset (degrees). Subtracted during position output.",
    },
    {
        "name": "SETDGCAL",
        "kind": "float",
        "min_value": -360.0,
        "max_value": 360.0,
        "decimals": 1,
        "step": 0.1,
        "default": 0.0,
        "help_text": "Korrekturwinkel setzen (−360…360°). Wird zur Ist-Position addiert/subtrahiert; der Rotor liefert den korrigierten Winkel.",
        "help_text_en": "Set calibration angle (−360…360°). Added/subtracted from the current position; the rotor reports the corrected angle.",
    },
    {
        "name": "GETDGCAL",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Korrekturwinkel lesen (−360…360°).",
        "help_text_en": "Read calibration angle (−360…360°).",
    },
    {
        "name": "SETANTOFF1",
        "kind": "float",
        "min_value": 0.0,
        "max_value": 360.0,
        "decimals": 1,
        "step": 1.0,
        "default": 0.0,
        "help_text": "Antennen-Versatz 1 setzen (0–360°). Pro Achse (AZ/EL) separat.",
        "help_text_en": "Set antenna offset 1 (0–360°). Separate per axis (AZ/EL).",
    },
    {
        "name": "GETANTOFF1",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Antennen-Versatz 1 lesen (Grad).",
        "help_text_en": "Read antenna offset 1 (degrees).",
    },
    {
        "name": "SETANTOFF2",
        "kind": "float",
        "min_value": 0.0,
        "max_value": 360.0,
        "decimals": 1,
        "step": 1.0,
        "default": 0.0,
        "help_text": "Antennen-Versatz 2 setzen (0–360°). Pro Achse (AZ/EL) separat.",
        "help_text_en": "Set antenna offset 2 (0–360°). Separate per axis (AZ/EL).",
    },
    {
        "name": "GETANTOFF2",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Antennen-Versatz 2 lesen (Grad).",
        "help_text_en": "Read antenna offset 2 (degrees).",
    },
    {
        "name": "SETANTOFF3",
        "kind": "float",
        "min_value": 0.0,
        "max_value": 360.0,
        "decimals": 1,
        "step": 1.0,
        "default": 0.0,
        "help_text": "Antennen-Versatz 3 setzen (0–360°). Pro Achse (AZ/EL) separat.",
        "help_text_en": "Set antenna offset 3 (0–360°). Separate per axis (AZ/EL).",
    },
    {
        "name": "GETANTOFF3",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Antennen-Versatz 3 lesen (Grad).",
        "help_text_en": "Read antenna offset 3 (degrees).",
    },
    {
        "name": "SETANGLE1",
        "kind": "float",
        "min_value": 0.0,
        "max_value": 360.0,
        "decimals": 1,
        "step": 1.0,
        "default": 0.0,
        "help_text": "Antennen-Öffnungswinkel 1 setzen (0–360°). Wird im Rotor gespeichert.",
        "help_text_en": "Set antenna beam width 1 (0–360°). Saved in rotor.",
    },
    {
        "name": "GETANGLE1",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Antennen-Öffnungswinkel 1 lesen (Grad).",
        "help_text_en": "Read antenna beam width 1 (degrees).",
    },
    {
        "name": "SETANGLE2",
        "kind": "float",
        "min_value": 0.0,
        "max_value": 360.0,
        "decimals": 1,
        "step": 1.0,
        "default": 0.0,
        "help_text": "Antennen-Öffnungswinkel 2 setzen (0–360°). Wird im Rotor gespeichert.",
        "help_text_en": "Set antenna beam width 2 (0–360°). Saved in rotor.",
    },
    {
        "name": "GETANGLE2",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Antennen-Öffnungswinkel 2 lesen (Grad).",
        "help_text_en": "Read antenna beam width 2 (degrees).",
    },
    {
        "name": "SETANGLE3",
        "kind": "float",
        "min_value": 0.0,
        "max_value": 360.0,
        "decimals": 1,
        "step": 1.0,
        "default": 0.0,
        "help_text": "Antennen-Öffnungswinkel 3 setzen (0–360°). Wird im Rotor gespeichert.",
        "help_text_en": "Set antenna beam width 3 (0–360°). Saved in rotor.",
    },
    {
        "name": "GETANGLE3",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Antennen-Öffnungswinkel 3 lesen (Grad).",
        "help_text_en": "Read antenna beam width 3 (degrees).",
    },
    {
        "name": "SETANTDIS1",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 99999.0,
        "decimals": 0,
        "step": 1.0,
        "default": 100.0,
        "help_text": "Antennen-Reichweite 1 setzen (0–99999 km). Wird im Rotor gespeichert.",
        "help_text_en": "Set antenna range 1 (0–99999 km). Saved in rotor.",
    },
    {
        "name": "GETANTDIS1",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Antennen-Reichweite 1 lesen (km).",
        "help_text_en": "Read antenna range 1 (km).",
    },
    {
        "name": "SETANTDIS2",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 99999.0,
        "decimals": 0,
        "step": 1.0,
        "default": 100.0,
        "help_text": "Antennen-Reichweite 2 setzen (0–99999 km). Wird im Rotor gespeichert.",
        "help_text_en": "Set antenna range 2 (0–99999 km). Saved in rotor.",
    },
    {
        "name": "GETANTDIS2",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Antennen-Reichweite 2 lesen (km).",
        "help_text_en": "Read antenna range 2 (km).",
    },
    {
        "name": "SETANTDIS3",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 99999.0,
        "decimals": 0,
        "step": 1.0,
        "default": 100.0,
        "help_text": "Antennen-Reichweite 3 setzen (0–99999 km). Wird im Rotor gespeichert.",
        "help_text_en": "Set antenna range 3 (0–99999 km). Saved in rotor.",
    },
    {
        "name": "GETANTDIS3",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Antennen-Reichweite 3 lesen (km).",
        "help_text_en": "Read antenna range 3 (km).",
    },
    {
        "name": "SETANTNAME1",
        "kind": "none",
        "params_literal": "NAME",
        "help_text": "Anzeigename Antenne 1 im Rotor setzen (max. 9 Zeichen, ohne : # $).",
        "help_text_en": "Set antenna 1 display name in the rotor (max 9 chars, no : # $).",
    },
    {
        "name": "GETANTNAME1",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Anzeigename Antenne 1 vom Rotor lesen.",
        "help_text_en": "Read antenna 1 display name from the rotor.",
    },
    {
        "name": "SETANTNAME2",
        "kind": "none",
        "params_literal": "NAME",
        "help_text": "Anzeigename Antenne 2 im Rotor setzen (max. 9 Zeichen, ohne : # $).",
        "help_text_en": "Set antenna 2 display name in the rotor (max 9 chars, no : # $).",
    },
    {
        "name": "GETANTNAME2",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Anzeigename Antenne 2 vom Rotor lesen.",
        "help_text_en": "Read antenna 2 display name from the rotor.",
    },
    {
        "name": "SETANTNAME3",
        "kind": "none",
        "params_literal": "NAME",
        "help_text": "Anzeigename Antenne 3 im Rotor setzen (max. 9 Zeichen, ohne : # $).",
        "help_text_en": "Set antenna 3 display name in the rotor (max 9 chars, no : # $).",
    },
    {
        "name": "GETANTNAME3",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Anzeigename Antenne 3 vom Rotor lesen.",
        "help_text_en": "Read antenna 3 display name from the rotor.",
    },
    {
        "name": "SETMASTHEIGHT",
        "kind": "float",
        "min_value": 0.0,
        "max_value": 9999.0,
        "decimals": 1,
        "step": 0.5,
        "default": 0.0,
        "help_text": "Masthöhe in Metern im Rotor speichern (0…9999, NVS).",
        "help_text_en": "Store mast height in meters in the rotor (0…9999, NVS).",
    },
    {
        "name": "GETMASTHEIGHT",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Masthöhe in Metern vom Rotor lesen (0…9999).",
        "help_text_en": "Read mast height in meters from the rotor (0…9999).",
    },
    {
        "name": "SETANTDP1",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": "setzt im rotor das flag ob die antenne ein dipol ist (Antenne 1).",
        "help_text_en": "Set dipole flag in rotor for antenna 1 (0/1).",
    },
    {
        "name": "GETANTDP1",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Dipol-Flag von Antenne 1 lesen (0/1).",
        "help_text_en": "Read dipole flag of antenna 1 (0/1).",
    },
    {
        "name": "SETANTDP2",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": "setzt im rotor das flag ob die antenne ein dipol ist (Antenne 2).",
        "help_text_en": "Set dipole flag in rotor for antenna 2 (0/1).",
    },
    {
        "name": "GETANTDP2",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Dipol-Flag von Antenne 2 lesen (0/1).",
        "help_text_en": "Read dipole flag of antenna 2 (0/1).",
    },
    {
        "name": "SETANTDP3",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": "setzt im rotor das flag ob die antenne ein dipol ist (Antenne 3).",
        "help_text_en": "Set dipole flag in rotor for antenna 3 (0/1).",
    },
    {
        "name": "GETANTDP3",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Dipol-Flag von Antenne 3 lesen (0/1).",
        "help_text_en": "Read dipole flag of antenna 3 (0/1).",
    },
    {
        "name": "SETHOMEPWM",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 100.0,
        "decimals": 0,
        "step": 1.0,
        "default": 100.0,
        "help_text": "Homing: Max-PWM (%) setzen. Schnelle Homing-PWM. Empf.: 60..100.",
        "help_text_en": "Homing: set max PWM (%). Fast homing PWM. Rec.: 60..100.",
    },
    {
        "name": "GETHOMEPWM",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Homing: Max-PWM (%) lesen. Schnelle Homing-PWM.",
        "help_text_en": "Homing: read max PWM (%). Fast homing PWM.",
    },
    {
        "name": "SETHOMEPOS",
        "kind": "float",
        "min_value": 0.0,
        "max_value": 720.0,
        "decimals": 1,
        "step": 0.1,
        "default": 0.0,
        "help_text": "Hom-Winkel / Parkposition setzen (Grad). Darf nicht größer als der Rotorwinkel (SETMAXDG) sein. Parken fährt per SETPOSDG an.",
        "help_text_en": "Set home/park angle (degrees). Must not exceed rotor angle (SETMAXDG). Park drives via SETPOSDG.",
    },
    {
        "name": "GETHOMEPOS",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Hom-Winkel / Parkposition lesen (Grad).",
        "help_text_en": "Read home/park angle (degrees).",
    },
    {
        "name": "HOME",
        "kind": "none",
        "params_literal": "0",
        "help_text": (
            "Zur gespeicherten Home-/Parkposition fahren (SETHOMEPOS). "
            "Erfordert Referenz (GETREF=1), sonst NAK NOREF."
        ),
        "help_text_en": (
            "Drive to stored home/park position (SETHOMEPOS). "
            "Requires reference (GETREF=1), otherwise NAK NOREF."
        ),
    },
    {
        "name": "SETHOMEBACKOFF",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 100.0,
        "decimals": 0,
        "step": 1.0,
        "default": 30.0,
        "help_text": "Homing: PWM (%) zum Herausfahren aus dem Endschalter. Mit dieser PWM verlässt der Motor den Endschalter.",
        "help_text_en": "Homing: PWM (%) for leaving the limit switch. Motor backs out of the switch at this PWM.",
    },
    {
        "name": "GETHOMEBACKOFF",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Homing: PWM (%) zum Herausfahren aus dem Endschalter lesen.",
        "help_text_en": "Homing: read PWM (%) used to leave the limit switch.",
    },
    {
        "name": "SETHOMEBLSCALE",
        "kind": "float",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 2,
        "step": 0.05,
        "default": 0.5,
        "help_text": "Homing: Faktor für die Backlash-Berechnung (0–1). Standard 0,5. Beim Umkehren wirkt zu viel „weg“: Wert vergrößern.",
        "help_text_en": "Homing: backlash calculation scale factor (0–1). Default 0.5. If reversing removes too much travel: increase.",
    },
    {
        "name": "GETHOMEBLSCALE",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Homing: Backlash-Skalierung (0–1) lesen. Faktor für die Backlash-Berechnung.",
        "help_text_en": "Homing: read backlash scale factor (0–1).",
    },
    {
        "name": "SETHOMERETURN",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 1.0,
        "help_text": "Rückfahrt auf 0 nach Homing setzen. 1=ja, 0=nein. Meist 1.",
        "help_text_en": "Set return to 0 after homing. 1=yes, 0=no. Usually 1.",
    },
    {
        "name": "GETHOMRETURN",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Rückfahrt auf 0 nach Homing lesen. 1=ja, 0=nein.",
        "help_text_en": "Read return to 0 after homing. 1=yes, 0=no.",
    },
    {
        "name": "SETHOMETIMEOUT",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 600000.0,
        "decimals": 0,
        "step": 100.0,
        "default": 120000.0,
        "help_text": "Homing: Timeout (ms) setzen. Wenn Homing abbricht: erhöhen. Empf.: 60000..120000.",
        "help_text_en": "Homing: set timeout (ms). If homing aborts: increase. Rec.: 60000..120000.",
    },
    {
        "name": "GETHOMETIMEOUT",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Homing: Timeout (ms) lesen. Empf.: 60000..120000.",
        "help_text_en": "Homing: read timeout (ms). Rec.: 60000..120000.",
    },
    {
        "name": "SETPOSTIMEOUT",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 600000.0,
        "decimals": 0,
        "step": 100.0,
        "default": 60000.0,
        "help_text": "Positions-Timeout (ms) setzen. Max. Zeit für Positionsfahrt. Empf.: 30000..90000.",
        "help_text_en": "Set position timeout (ms). Max. time for position move. Rec.: 30000..90000.",
    },
    {
        "name": "GETPOSTIMEOUT",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Positions-Timeout (ms) lesen. Max. Zeit für eine Positionsfahrt.",
        "help_text_en": "Read position timeout (ms). Max. time for a position move.",
    },
    {
        "name": "SETHANDSPEED",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 100.0,
        "decimals": 0,
        "step": 1.0,
        "default": 25.0,
        "help_text": "Handspeed (%) setzen. Sicher langsames Verfahren. Empf.: 10..40.",
        "help_text_en": "Set hand speed (%). Safe slow movement. Rec.: 10..40.",
    },
    {
        "name": "GETHANDSPEED",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Handspeed (%) lesen. Sicher langsames Verfahren (lokal/Service).",
        "help_text_en": "Read hand speed (%). Safe slow movement (local/service).",
    },
    {
        "name": "SETDEADMAN",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 2147483647.0,
        "decimals": 0,
        "step": 1000.0,
        "default": 0.0,
        "help_text": "Deadman/Keepalive Timeout (ms) setzen. 0=aus. Empf.: 2000..5000 wenn Master regelmäßig sendet.",
        "help_text_en": "Set deadman/keepalive timeout (ms). 0=off. Rec.: 2000..5000 if master sends regularly.",
    },
    {
        "name": "GETDEADMAN",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Deadman/Keepalive Timeout (ms) lesen. 0 = aus.",
        "help_text_en": "Read deadman/keepalive timeout (ms). 0 = off.",
    },
    {
        "name": "SETIWARN",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 2147483647.0,
        "decimals": 0,
        "step": 1000.0,
        "default": 250.0,
        "help_text": "Strom-Warnschwelle (mV) setzen. Nur Warnung, kein Stop. Empf.: 200..350.",
        "help_text_en": "Set current warning threshold (mV). Warning only, no stop. Rec.: 200..350.",
    },
    {
        "name": "GETIWARN",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Strom-Warnschwelle (mV) lesen. Nur Warnung, kein Stop.",
        "help_text_en": "Read current warning threshold (mV). Warning only, no stop.",
    },
    {
        "name": "SETIMAX",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 2147483647.0,
        "decimals": 0,
        "step": 1000.0,
        "default": 350.0,
        "help_text": "Strom-Abschaltschwelle (mV) setzen. Führt zu Stop + Fehler. Empf.: 300..600.",
        "help_text_en": "Set current shutdown threshold (mV). Leads to stop + error. Rec.: 300..600.",
    },
    {
        "name": "GETIMAX",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Strom-Abschaltschwelle (mV) lesen. Führt zu Stop + Fehler.",
        "help_text_en": "Read current shutdown threshold (mV). Leads to stop + error.",
    },
    {
        "name": "SETARRTOL",
        "kind": "float",
        "min_value": 0.0,
        "max_value": 5.0,
        "decimals": 2,
        "step": 0.01,
        "default": 0.02,
        "help_text": "Ankunftstoleranz (Grad) setzen. Wie nah ans Ziel. Empf.: 0,02..0,20.",
        "help_text_en": "Set arrival tolerance (degrees). How close to target. Rec.: 0.02..0.20.",
    },
    {
        "name": "GETARRTOL",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Ankunftstoleranz (Grad) lesen. Wie nah ans Ziel.",
        "help_text_en": "Read arrival tolerance (degrees). How close to target.",
    },
    {
        "name": "SETRAMP",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 180.0,
        "decimals": 0,
        "step": 1.0,
        "default": 30.0,
        "help_text": "Rampenlänge (Grad) setzen. Beschleunigen/Abbremsen über diesen Winkel. Empf.: 10..40.",
        "help_text_en": "Set ramp length (degrees). Accelerate/decelerate over this angle. Rec.: 10..40.",
    },
    {
        "name": "GETRAMP",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Rampenlänge (Grad) lesen. Beschleunigen/Abbremsen über diesen Winkel.",
        "help_text_en": "Read ramp length (degrees). Accelerate/decelerate over this angle.",
    },
    {
        "name": "SETMINPWM",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 100.0,
        "decimals": 0,
        "step": 1.0,
        "default": 25.0,
        "help_text": "Min-PWM (%) setzen. Untergrenze für Bewegung. Empf.: 20..35. Bei Stand: MINPWM hoch.",
        "help_text_en": "Set min PWM (%). Lower limit for movement. Rec.: 20..35. If stalling: increase MINPWM.",
    },
    {
        "name": "GETMINPWM",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Min-PWM (%) lesen. Untergrenze für Bewegung.",
        "help_text_en": "Read min PWM (%). Lower limit for movement.",
    },
    {
        "name": "SETSTALLTIMEOUT",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 10000.0,
        "decimals": 0,
        "step": 10.0,
        "default": 2000.0,
        "help_text": "Stall-Timeout (ms) setzen. Zeit bis SE_STALL. Empf.: 1500..4000. Bei ERR16: erhöhen.",
        "help_text_en": "Set stall timeout (ms). Time until SE_STALL. Rec.: 1500..4000. If ERR16: increase.",
    },
    {
        "name": "GETSTALLTIMEOUT",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Stall-Timeout (ms) lesen. Zeit, bis SE_STALL auslöst.",
        "help_text_en": "Read stall timeout (ms). Time until SE_STALL triggers.",
    },
    {
        "name": "SETMAXPWM",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 100.0,
        "decimals": 0,
        "step": 1.0,
        "default": 100.0,
        "help_text": "Max-PWM (%) dauerhaft setzen. Globales Limit für Positionsfahrt. Empf.: 60..100.",
        "help_text_en": "Set max PWM (%) permanently. Global limit for position move. Rec.: 60..100.",
    },
    {
        "name": "GETMAXPWM",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Max-PWM (%) lesen. Globales Limit für Positionsfahrt.",
        "help_text_en": "Read max PWM (%). Global limit for position move.",
    },
    {
        "name": "SETPWM",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 100.0,
        "decimals": 0,
        "step": 1.0,
        "default": 100.0,
        "help_text": "PWM-Limit (%) zur Laufzeit setzen. Ohne Speichern. Gut für Tests/Debug.",
        "help_text_en": "Set PWM limit (%) at runtime. Without saving. Good for tests/debug.",
    },
    {
        "name": "GETPWM",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Aktuell freigegebenes PWM-Limit (%) lesen. Kann durch SETMAXPWM/SETPWM beeinflusst sein.",
        "help_text_en": "Read currently enabled PWM limit (%). Can be influenced by SETMAXPWM/SETPWM.",
    },
    {
        "name": "RESET",
        "kind": "none",
        "params_literal": "1",
        "help_text": "Alles auf Auslieferungszustand zurücksetzen (Factory-Reset) und neu starten. Alle Einstellungen gehen verloren.",
        "help_text_en": "Reset everything to factory defaults and restart. All settings will be lost.",
    },
    {
        "name": "SETSTALLEN",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 1.0,
        "help_text": "Stall-Erkennung aktivieren (1) oder deaktivieren (0). 0 = aus, 1 = ein.",
        "help_text_en": "Enable (1) or disable (0) stall detection. 0 = off, 1 = on.",
    },
    {
        "name": "GETSTALLEN",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Stall-Erkennung lesen. 0 = aus, 1 = ein.",
        "help_text_en": "Read stall detection. 0 = off, 1 = on.",
    },
    {
        "name": "SETMINSTALLPWM",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 100.0,
        "decimals": 0,
        "step": 1.0,
        "default": 25.0,
        "help_text": "Mindest-PWM für Stall-Erkennung setzen. Verhindert Stall bei sehr kleiner PWM.",
        "help_text_en": "Set minimum PWM for stall detection. Prevents stall at very low PWM.",
    },
    {
        "name": "GETMINSTALLPWM",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Mindest-PWM für Stall-Erkennung lesen. Ab dieser PWM wird Stall geprüft.",
        "help_text_en": "Read minimum PWM for stall detection. Stall is checked from this PWM.",
    },
    {
        "name": "SETSTALLMINCOUNTS",
        "kind": "int",
        "min_value": 1.0,
        "max_value": 2147483647.0,
        "decimals": 0,
        "step": 1000.0,
        "default": 10.0,
        "help_text": "Mindestanzahl Encoder-Counts im Stall-Zeitfenster setzen. Plausibilität: PWM an, kaum Bewegung.",
        "help_text_en": "Set minimum encoder counts in stall time window. Plausibility: PWM on, little movement.",
    },
    {
        "name": "GETSTALLMINCOUNTS",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Mindestanzahl Encoder-Counts im Stall-Zeitfenster lesen.",
        "help_text_en": "Read minimum encoder counts in stall time window.",
    },
    {
        "name": "SETISFILTERLEN",
        "kind": "int",
        "min_value": 1.0,
        "max_value": 32.0,
        "decimals": 0,
        "step": 1.0,
        "default": 16.0,
        "help_text": "Strom-Mittelwertfilter Länge setzen. Größer = ruhiger, langsamer. Empf.: 1..32.",
        "help_text_en": "Set current averaging filter length. Larger = smoother, slower. Rec.: 1..32.",
    },
    {
        "name": "GETFILTERLEN",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Länge Strom-Mittelwertfilter lesen. Gehört zu SETISFILTERLEN.",
        "help_text_en": "Read current averaging filter length. Belongs to SETISFILTERLEN.",
    },
    {
        "name": "SETISHOLDMS",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 60000.0,
        "decimals": 0,
        "step": 10.0,
        "default": 60.0,
        "help_text": "Hold-Zeit Strom-Hardlimit (ms) setzen. HardStop muss so lange überschritten sein.",
        "help_text_en": "Set current hard limit hold time (ms). Hard stop must be exceeded for this long.",
    },
    {
        "name": "GETISHOLDMS",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Hold-Zeit Strom-Hardlimit (ms) lesen. Gehört zu SETISHOLDMS.",
        "help_text_en": "Read current hard limit hold time (ms). Belongs to SETISHOLDMS.",
    },
    {
        "name": "SETISGRACEMS",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 60000.0,
        "decimals": 0,
        "step": 10.0,
        "default": 200.0,
        "help_text": "Grace-Zeit Stromschutz (ms) setzen. Schonzeit nach Start/Umkehr: HardStop ignoriert.",
        "help_text_en": "Set current protection grace time (ms). Grace period after start/reverse: hard stop ignored.",
    },
    {
        "name": "GETGRACEMS",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Grace-Zeit Stromschutz (ms) lesen. Gehört zu SETISGRACEMS.",
        "help_text_en": "Read current protection grace time (ms). Belongs to SETISGRACEMS.",
    },
    {
        "name": "SETHOMESEEKPPWM",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 100.0,
        "decimals": 0,
        "step": 1.0,
        "default": 60.0,
        "help_text": "Zusätzliche Such-PWM für Homing-Suchphase setzen. Ergänzt Homing-PWM in Suchphase.",
        "help_text_en": "Set additional search PWM for homing search phase. Supplements homing PWM in search phase.",
    },
    {
        "name": "GETHOMESEEKPPWM",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Zusätzliche Such-PWM für Homing-Suchphase lesen.",
        "help_text_en": "Read additional search PWM for homing search phase.",
    },
    {
        "name": "SETENCCRI",
        "kind": "int",
        "min_value": 1.0,
        "max_value": 2147483647.0,
        "decimals": 0,
        "step": 1000.0,
        "default": 160000.0,
        "help_text": "Counts pro 360° Ring-Encoder setzen. Standardwert: 160000. Wird gespeichert.",
        "help_text_en": "Set counts per 360° ring encoder. Default value: 160000. Saved.",
    },
    {
        "name": "GETENCCRI",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Counts pro 360° Ring-Encoder lesen. Integer für Skalierung.",
        "help_text_en": "Read counts per 360° ring encoder. Integer for scaling.",
    },
    {
        "name": "SETENCCAX",
        "kind": "int",
        "min_value": 1.0,
        "max_value": 2147483647.0,
        "decimals": 0,
        "step": 1000.0,
        "default": 28600.0,
        "help_text": "Counts pro 360° Achsen-/Motor-Encoder setzen. Standardwert Motorachse: 28600. Standardwert mit separatem Encoder: 265000. Wird gespeichert.",
        "help_text_en": "Set counts per 360° axis/motor encoder. Default motor axis: 28600. Default with separate encoder: 265000. Saved.",
    },
    {
        "name": "GETENCCAX",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Counts pro 360° Axis/Motor-Encoder lesen. Integer für Skalierung.",
        "help_text_en": "Read counts per 360° axis/motor encoder. Integer for scaling.",
    },
    {
        "name": "SETENCTYPE",
        "kind": "int",
        "min_value": 1.0,
        "max_value": 5.0,
        "decimals": 0,
        "step": 1.0,
        "default": 1.0,
        "help_text": (
            "Encoder-/Winkelsensor-Variante setzen. 1 = Axis/Motor, 2 = Ring Encoder, "
            "3 = Absolutwert Encoder R&S, 4 = Inklinometer IIS2 (meist Elevation, 90°/180°), "
            "5 = Inklinometer HH12 absolut (bis 360°, Bewegung 90°/180° über SETROTORTYPE/SETMAXDG). "
            "Nach Wechsel Counts/Homing prüfen."
        ),
        "help_text_en": (
            "Set encoder/angle sensor variant. 1 = Axis/Motor, 2 = Ring Encoder, "
            "3 = Absolute Encoder R&S, 4 = inclinometer IIS2 (mostly elevation, 90°/180°), "
            "5 = inclinometer HH12 absolute (up to 360°, travel 90°/180° via SETROTORTYPE/SETMAXDG). "
            "Check counts/homing after change."
        ),
    },
    {
        "name": "GETENCTYPE",
        "kind": "none",
        "params_literal": "0",
        "help_text": (
            "Encoder-/Winkelsensor-Variante lesen. 1 = Axis/Motor, 2 = Ring Encoder, "
            "3 = Absolutwert Encoder R&S, 4 = Inklinometer IIS2 (meist Elevation, 90°/180°), "
            "5 = Inklinometer HH12 absolut (90°/180°)."
        ),
        "help_text_en": (
            "Read encoder/angle sensor variant. 1 = Axis/Motor, 2 = Ring Encoder, "
            "3 = Absolute Encoder R&S, 4 = inclinometer IIS2 (mostly elevation, 90°/180°), "
            "5 = inclinometer HH12 absolute (90°/180°)."
        ),
    },
    {
        "name": "SETENCZERO",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 1.0,
        "help_text": (
            "Encoder/Sensor in der aktuellen Position auf 0 setzen "
            "(Absolut-Encoder Typ 3 / HH12 Typ 5 Soft-Zero). Parameter 1 = ausführen."
        ),
        "help_text_en": (
            "Set encoder/sensor zero at current position "
            "(absolute encoder type 3 / HH12 type 5 soft-zero). Parameter 1 = execute."
        ),
    },
    {
        "name": "SETENCTURN",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": (
            "SSI Soft-Turn setzen (0/1) für Bereich >360°. Nur Encoder-Typ 3, sonst NAK NOTSSI. "
            "Wird mit Position in FRAM gespeichert."
        ),
        "help_text_en": (
            "Set SSI soft-turn (0/1) for range >360°. Encoder type 3 only, else NAK NOTSSI. "
            "Stored with position in FRAM."
        ),
    },
    {
        "name": "GETENCTURN",
        "kind": "none",
        "params_literal": "0",
        "help_text": "SSI Soft-Turn lesen (0/1). Nur Encoder-Typ 3, sonst NAK NOTSSI.",
        "help_text_en": "Read SSI soft-turn (0/1). Encoder type 3 only, else NAK NOTSSI.",
    },
    # Controller-Oberfläche (HW-Display / Tasten)
    {
        "name": "SETCONTID",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 245.0,
        "decimals": 0,
        "step": 1.0,
        "default": 1.0,
        "help_text": "Controller-ID (0–245) auf dem Gerät setzen. Darf nicht die RS485-Master-ID dieser Bridge sein.",
        "help_text_en": "Set controller ID (0–245) on the device. Must not equal this bridge's RS485 master ID.",
    },
    {
        "name": "GETCONTID",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Controller-ID vom Gerät lesen.",
        "help_text_en": "Read controller ID from the device.",
    },
    {
        "name": "SETCONTAZID",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 254.0,
        "decimals": 0,
        "step": 1.0,
        "default": 20.0,
        "help_text": "AZ-Rotor-Slave-ID am Controller setzen (0…254). 0 = AZ-Achse am Controller aus.",
        "help_text_en": "Set AZ rotor slave ID on the controller (0…254). 0 = AZ axis off on the controller.",
    },
    {
        "name": "GETCONTAZID",
        "kind": "none",
        "params_literal": "0",
        "help_text": "AZ-Rotor-Slave-ID vom Controller lesen (0…254; 0 = Achse aus).",
        "help_text_en": "Read AZ rotor slave ID from the controller (0…254; 0 = axis off).",
    },
    {
        "name": "SETCONTELID",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 254.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": "EL-Rotor-Slave-ID am Controller setzen (0…254). 0 = EL-Achse am Controller aus.",
        "help_text_en": "Set EL rotor slave ID on the controller (0…254). 0 = EL axis off on the controller.",
    },
    {
        "name": "GETCONTELID",
        "kind": "none",
        "params_literal": "0",
        "help_text": "EL-Rotor-Slave-ID vom Controller lesen (0…254; 0 = Achse aus).",
        "help_text_en": "Read EL rotor slave ID from the controller (0…254; 0 = axis off).",
    },
    {
        "name": "GETCOVERSION",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Firmware-Version des Display-Controllers lesen (Ziel: Controller-ID).",
        "help_text_en": "Read display-controller firmware version (destination: controller ID).",
    },
    {
        "name": "SETCONIDF",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 245.0,
        "decimals": 0,
        "step": 1.0,
        "default": 1.0,
        "help_text": "Broadcast (Ziel 255): neue Controller-ID setzen. Nur verwenden, wenn genau ein Controller am Bus hängt.",
        "help_text_en": "Broadcast (destination 255): set new controller ID. Use only when exactly one controller is on the bus.",
    },
    {
        "name": "SETCONSPWM",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 100.0,
        "decimals": 0,
        "step": 1.0,
        "default": 30.0,
        "help_text": "PWM für Taste „Slow“ auf dem Controller setzen (0–100 %).",
        "help_text_en": "Set PWM for the Slow button on the controller (0–100 %).",
    },
    {
        "name": "GETCONSPWM",
        "kind": "none",
        "params_literal": "0",
        "help_text": "PWM für Taste „Slow“ vom Controller lesen.",
        "help_text_en": "Read PWM for the Slow button from the controller.",
    },
    {
        "name": "SETCONFPWM",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 100.0,
        "decimals": 0,
        "step": 1.0,
        "default": 80.0,
        "help_text": "PWM für Taste „Fast“ auf dem Controller setzen (0–100 %).",
        "help_text_en": "Set PWM for the Fast button on the controller (0–100 %).",
    },
    {
        "name": "GETCONFPWM",
        "kind": "none",
        "params_literal": "0",
        "help_text": "PWM für Taste „Fast“ vom Controller lesen.",
        "help_text_en": "Read PWM for the Fast button from the controller.",
    },
    {
        "name": "SETCONFRQ",
        "kind": "int",
        "min_value": 200.0,
        "max_value": 4000.0,
        "decimals": 0,
        "step": 1.0,
        "default": 1100.0,
        "help_text": "Piep-Tonhöhe (Frequenz in Hz) für den Lautsprecher am Controller (200–4000).",
        "help_text_en": "Beeper pitch (frequency in Hz) on the controller speaker (200–4000).",
    },
    {
        "name": "GETCONFRQ",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Piep-Frequenz (Hz) vom Controller lesen.",
        "help_text_en": "Read beep frequency (Hz) from the controller.",
    },
    {
        "name": "SETLSL",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 50.0,
        "decimals": 0,
        "step": 1.0,
        "default": 25.0,
        "help_text": "Lautstärke des Piepens am Lautsprecher (0–50).",
        "help_text_en": "Beeper volume on the controller speaker (0–50).",
    },
    {
        "name": "GETLSL",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Piep-Lautstärke vom Controller lesen.",
        "help_text_en": "Read beep volume from the controller.",
    },
    {
        "name": "SETCONLEDP",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 100.0,
        "decimals": 0,
        "step": 1.0,
        "default": 100.0,
        "help_text": "LED-Ring-Helligkeit am Controller in Prozent (0–100).",
        "help_text_en": "Controller LED ring brightness in percent (0–100).",
    },
    {
        "name": "GETCONLEDP",
        "kind": "none",
        "params_literal": "0",
        "help_text": "LED-Ring-Helligkeit (0–100 %) vom Controller lesen.",
        "help_text_en": "Read LED ring brightness (0–100 %) from the controller.",
    },
    {
        "name": "SETCONANO",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": "Windmesser am Controller ein (1) oder aus (0).",
        "help_text_en": "Enable (1) or disable (0) anemometer on the controller.",
    },
    {
        "name": "GETCONANO",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Windmesser-Status (0/1) vom Controller lesen.",
        "help_text_en": "Read anemometer enable state (0/1) from the controller.",
    },
    {
        "name": "SETCONDELTA",
        "kind": "int",
        "min_value": 1.0,
        "max_value": 10.0,
        "decimals": 0,
        "step": 1.0,
        "default": 10.0,
        "help_text": "Encoder-Schrittweite: 1 = 0,1°, 10 = 1°.",
        "help_text_en": "Encoder step: 1 = 0.1°, 10 = 1°.",
    },
    {
        "name": "GETCONDELTA",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Encoder-Schrittweite (1 oder 10) vom Controller lesen.",
        "help_text_en": "Read encoder step (1 or 10) from the controller.",
    },
    {
        "name": "SETCONCHA",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": "Beim Antennenwechsel: neue Antenne zur gleichen Peilung wie die vorherige fahren (1 = ein, 0 = aus).",
        "help_text_en": "On antenna change: move new antenna to same bearing as the previous (1 = on, 0 = off).",
    },
    {
        "name": "GETCONCHA",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Nachdrehen beim Antennenwechsel (0/1) vom Controller lesen.",
        "help_text_en": "Read antenna realign-on-switch state (0/1) from the controller.",
    },
    {
        "name": "SETASELECT",
        "kind": "int",
        "min_value": 1.0,
        "max_value": 3.0,
        "decimals": 0,
        "step": 1.0,
        "default": 1.0,
        "help_text": "Gewählte Antenne 1–3 am AZ-Rotor speichern (NVS). Ziel: AZ-Slave-ID.",
        "help_text_en": "Store selected antenna 1–3 in the AZ rotor (NVS). Destination: AZ slave ID.",
    },
    {
        "name": "GETASELECT",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Aktuell gewählte Antenne (1–3) vom AZ-Rotor lesen.",
        "help_text_en": "Read currently selected antenna (1–3) from the AZ rotor.",
    },
    {
        "name": "SETWLAN",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": (
            "SoftAP für Web-OTA: 1 = ein, 0 = aus. Nur SoftAP (kein STA). "
            "SSID Rotor_<UID> (MAC SoftAP Bytes 3–5), Passwort Rotorconfig. "
            "Nicht persistent — nach Reboot immer aus. Web: http://192.168.4.1 "
            "(HTTP Basic admin / Rotorconfig)."
        ),
        "help_text_en": (
            "SoftAP for web OTA: 1 = on, 0 = off. SoftAP only (no STA). "
            "SSID Rotor_<UID> (SoftAP MAC bytes 3–5), password Rotorconfig. "
            "Not persistent — always off after reboot. Web: http://192.168.4.1 "
            "(HTTP Basic admin / Rotorconfig)."
        ),
    },
    {
        "name": "GETWLAN",
        "kind": "none",
        "params_literal": "0",
        "help_text": "SoftAP-Status lesen. 0 = aus, 1 = ein.",
        "help_text_en": "Read SoftAP status. 0 = off, 1 = on.",
    },
    {
        "name": "SETENDSTC",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 2.0,
        "decimals": 0,
        "step": 1.0,
        "default": 1.0,
        "help_text": (
            "Anzahl Endschalter setzen. 0 = keiner, 1 = ein Endschalter, "
            "2 = zwei Endschalter."
        ),
        "help_text_en": (
            "Set number of end switches. 0 = none, 1 = one end switch, "
            "2 = two end switches."
        ),
    },
    {
        "name": "GETENDSTC",
        "kind": "none",
        "params_literal": "0",
        "help_text": (
            "Anzahl Endschalter lesen. 0 = keiner, 1 = ein Endschalter, "
            "2 = zwei Endschalter."
        ),
        "help_text_en": (
            "Read number of end switches. 0 = none, 1 = one end switch, "
            "2 = two end switches."
        ),
    },
    {
        "name": "SETENCINV",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": (
            "Encoder-Auswertung invertieren (0/1). Nur Encoder-Typ 1/2/3; "
            "bei Typ 4 → NAK ENCTYPE (dort SETINCINVROT / SETINCINVSEN etc.)."
        ),
        "help_text_en": (
            "Invert encoder evaluation (0/1). Encoder types 1/2/3 only; "
            "type 4 → NAK ENCTYPE (use SETINCINVROT / SETINCINVSEN etc.)."
        ),
    },
    {
        "name": "GETENCINV",
        "kind": "none",
        "params_literal": "0",
        "help_text": (
            "Encoder-Invertierung lesen (0/1). Nur Typ 1/2/3; Typ 4 → NAK ENCTYPE."
        ),
        "help_text_en": (
            "Read encoder invert (0/1). Types 1/2/3 only; type 4 → NAK ENCTYPE."
        ),
    },
    {
        "name": "SETMOTINV",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": (
            "Motor-PWM-Polarität invertieren (0/1). Gilt für alle Encoder-Typen."
        ),
        "help_text_en": (
            "Invert motor PWM polarity (0/1). Applies to all encoder types."
        ),
    },
    {
        "name": "GETMOTINV",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Motor-PWM-Invertierung lesen (0/1). Alle Encoder-Typen.",
        "help_text_en": "Read motor PWM invert (0/1). All encoder types.",
    },
    {
        "name": "SETENDSWAP",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": (
            "Endschalter logisch L↔R tauschen (0 = normal, 1 = getauscht)."
        ),
        "help_text_en": (
            "Swap end switches logically L↔R (0 = normal, 1 = swapped)."
        ),
    },
    {
        "name": "GETENDSWAP",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Endschalter-Tausch lesen (0 = normal, 1 = L↔R getauscht).",
        "help_text_en": "Read end-switch swap (0 = normal, 1 = L↔R swapped).",
    },
    {
        "name": "SETENDINV",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": (
            "Endschalter-Pegel: 0 = aktiv LOW (Default, gedrückt = LOW), "
            "1 = aktiv HIGH (gedrückt = HIGH)."
        ),
        "help_text_en": (
            "End-switch polarity: 0 = active LOW (default, pressed = LOW), "
            "1 = active HIGH (pressed = HIGH)."
        ),
    },
    {
        "name": "GETENDINV",
        "kind": "none",
        "params_literal": "0",
        "help_text": (
            "Endschalter-Pegel lesen: 0 = aktiv LOW, 1 = aktiv HIGH."
        ),
        "help_text_en": (
            "Read end-switch polarity: 0 = active LOW, 1 = active HIGH."
        ),
    },
    {
        "name": "GETENDSTAT",
        "kind": "none",
        "params_literal": "0",
        "help_text": (
            "Live-Endschalterstatus lesen: L;R als 0/1 (nach Swap logisch). "
            "1 = gedrückt."
        ),
        "help_text_en": (
            "Read live end-switch status: L;R as 0/1 (logical after swap). "
            "1 = pressed."
        ),
    },
    # --- Inklinometer (SETENCTYPE:4 alle; Typ 5: DG/INVROT/MOUNT/LIM180/CAL) ---
    {
        "name": "GETINCVER",
        "kind": "none",
        "params_literal": "0",
        "help_text": (
            "Inklinometer: Firmware-Version des Sensors (SemVer, z. B. 1.3.5). "
            "Nur bei Encoder-Typ 4."
        ),
        "help_text_en": (
            "Inclinometer: sensor firmware version (SemVer, e.g. 1.3.5). "
            "Only with encoder type 4."
        ),
    },
    {
        "name": "GETINCUID",
        "kind": "none",
        "params_literal": "0",
        "help_text": (
            "Inklinometer: Geräte-UID (6 Hex-Zeichen). SoftAP-SSID: INKLINO-<UID>. "
            "Nur bei Encoder-Typ 4."
        ),
        "help_text_en": (
            "Inclinometer: device UID (6 hex digits). SoftAP SSID: INKLINO-<UID>. "
            "Only with encoder type 4."
        ),
    },
    {
        "name": "GETINCDG",
        "kind": "none",
        "params_literal": "0",
        "help_text": (
            "Inklinometer: gefilterter Elevationswinkel direkt vom Sensor (°). "
            "Normalbetrieb weiter über GETPOSDG. Nur bei Encoder-Typ 4/5."
        ),
        "help_text_en": (
            "Inclinometer: filtered elevation angle directly from the sensor (°). "
            "Normal operation still uses GETPOSDG. Only with encoder type 4/5."
        ),
    },
    {
        "name": "SETINCSWAPXY",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": (
            "Inklinometer: Achsen X/Y tauschen (0/1). Nur bei Encoder-Typ 4. "
            "Persistiert im Inklinometer-NVS."
        ),
        "help_text_en": (
            "Inclinometer: swap X/Y axes (0/1). Only with encoder type 4. "
            "Stored in inclinometer NVS."
        ),
    },
    {
        "name": "GETINCSWAPXY",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Inklinometer: Achsen-Tausch X/Y lesen (0/1). Nur bei Encoder-Typ 4.",
        "help_text_en": "Inclinometer: read X/Y axis swap (0/1). Only with encoder type 4.",
    },
    {
        "name": "SETINCINVREF",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": (
            "Inklinometer: Referenzachse invertieren (0/1). Nur bei Encoder-Typ 4."
        ),
        "help_text_en": (
            "Inclinometer: invert reference axis (0/1). Only with encoder type 4."
        ),
    },
    {
        "name": "GETINCINVREF",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Inklinometer: Referenzachsen-Inversion lesen (0/1). Nur bei Encoder-Typ 4.",
        "help_text_en": "Inclinometer: read reference-axis inversion (0/1). Only with encoder type 4.",
    },
    {
        "name": "SETINCINVSEN",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": (
            "Inklinometer: Sense-Achse invertieren (0/1). Nur bei Encoder-Typ 4."
        ),
        "help_text_en": (
            "Inclinometer: invert sense axis (0/1). Only with encoder type 4."
        ),
    },
    {
        "name": "GETINCINVSEN",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Inklinometer: Sense-Achsen-Inversion lesen (0/1). Nur bei Encoder-Typ 4.",
        "help_text_en": "Inclinometer: read sense-axis inversion (0/1). Only with encoder type 4.",
    },
    {
        "name": "SETINCINVROT",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": (
            "Inklinometer: Drehrichtung umkehren (0 = Uhrzeigersinn, 1 = gegen). "
            "Nur bei Encoder-Typ 4/5."
        ),
        "help_text_en": (
            "Inclinometer: reverse rotation sense (0 = clockwise, 1 = counter-clockwise). "
            "Only with encoder type 4/5."
        ),
    },
    {
        "name": "GETINCINVROT",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Inklinometer: Drehrichtungs-Inversion lesen (0/1). Nur bei Encoder-Typ 4/5.",
        "help_text_en": "Inclinometer: read rotation inversion (0/1). Only with encoder type 4/5.",
    },
    {
        "name": "SETINCMOUNT",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 270.0,
        "decimals": 0,
        "step": 90.0,
        "default": 0.0,
        "help_text": (
            "Inklinometer: Montage-Drehung der 0°-Seite (0/90/180/270°). "
            "Nur bei Encoder-Typ 4/5."
        ),
        "help_text_en": (
            "Inclinometer: mount rotation of the 0° side (0/90/180/270°). "
            "Only with encoder type 4/5."
        ),
    },
    {
        "name": "GETINCMOUNT",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Inklinometer: Montage-Drehung lesen (0/90/180/270°). Nur bei Encoder-Typ 4/5.",
        "help_text_en": "Inclinometer: read mount rotation (0/90/180/270°). Only with encoder type 4/5.",
    },
    {
        "name": "SETINCLIM180",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": (
            "Inklinometer: Soft-Limit Ausgabe 0…180° (0 = aus, 1 = ein). Nur bei Encoder-Typ 4/5."
        ),
        "help_text_en": (
            "Inclinometer: soft-limit output 0…180° (0 = off, 1 = on). Only with encoder type 4/5."
        ),
    },
    {
        "name": "GETINCLIM180",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Inklinometer: Soft-Limit 0…180° lesen (0/1). Nur bei Encoder-Typ 4/5.",
        "help_text_en": "Inclinometer: read soft limit 0…180° (0/1). Only with encoder type 4/5.",
    },
    {
        "name": "SETINCCAL",
        "kind": "float",
        "min_value": -180.0,
        "max_value": 180.0,
        "decimals": 2,
        "step": 0.1,
        "default": 0.0,
        "help_text": (
            "Inklinometer: Kalibrier-Offset in Grad (−180…+180). "
            "Persistiert im Sensor-NVS/FRAM. Nur bei Encoder-Typ 4/5."
        ),
        "help_text_en": (
            "Inclinometer: calibration offset in degrees (−180…+180). "
            "Stored in sensor NVS/FRAM. Only with encoder type 4/5."
        ),
    },
    {
        "name": "GETINCCAL",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Inklinometer: Kalibrier-Offset lesen (°). Nur bei Encoder-Typ 4/5.",
        "help_text_en": "Inclinometer: read calibration offset (°). Only with encoder type 4/5.",
    },
    {
        "name": "SETINCFS1G",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 1.0,
        "help_text": (
            "Inklinometer: Full-Scale IIS2ICLX (1 = ±1 g, 0 = ±2 g). Nur bei Encoder-Typ 4."
        ),
        "help_text_en": (
            "Inclinometer: IIS2ICLX full-scale (1 = ±1 g, 0 = ±2 g). Only with encoder type 4."
        ),
    },
    {
        "name": "GETINCFS1G",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Inklinometer: Full-Scale lesen (1 = ±1 g, 0 = ±2 g). Nur bei Encoder-Typ 4.",
        "help_text_en": "Inclinometer: read full-scale (1 = ±1 g, 0 = ±2 g). Only with encoder type 4.",
    },
    {
        "name": "SETINCDEC",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 2.0,
        "decimals": 0,
        "step": 1.0,
        "default": 2.0,
        "help_text": (
            "Inklinometer: Nachkommastellen der Elevation am Sensor (0/1/2). "
            "Nur bei Encoder-Typ 4."
        ),
        "help_text_en": (
            "Inclinometer: decimal places for elevation at the sensor (0/1/2). "
            "Only with encoder type 4."
        ),
    },
    {
        "name": "GETINCDEC",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Inklinometer: Nachkommastellen lesen (0/1/2). Nur bei Encoder-Typ 4.",
        "help_text_en": "Inclinometer: read decimal places (0/1/2). Only with encoder type 4.",
    },
    {
        "name": "SETINCFILT",
        "kind": "float",
        "min_value": 0.01,
        "max_value": 1.0,
        "decimals": 2,
        "step": 0.01,
        "default": 0.35,
        "help_text": (
            "Inklinometer: EMA-Filter-Alpha (0,01…1,0; größer = schneller). "
            "Nur bei Encoder-Typ 4."
        ),
        "help_text_en": (
            "Inclinometer: EMA filter alpha (0.01…1.0; larger = faster). "
            "Only with encoder type 4."
        ),
    },
    {
        "name": "GETINCFILT",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Inklinometer: EMA-Filter-Alpha lesen. Nur bei Encoder-Typ 4.",
        "help_text_en": "Inclinometer: read EMA filter alpha. Only with encoder type 4.",
    },
    {
        "name": "SETINCSHKTH",
        "kind": "int",
        "min_value": 1.0,
        "max_value": 63.0,
        "decimals": 0,
        "step": 1.0,
        "default": 8.0,
        "help_text": (
            "Inklinometer: Stoßschwelle 1…63. Nur bei Encoder-Typ 4."
        ),
        "help_text_en": (
            "Inclinometer: shock threshold 1…63. Only with encoder type 4."
        ),
    },
    {
        "name": "GETINCSHKTH",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Inklinometer: Stoßschwelle lesen (1…63). Nur bei Encoder-Typ 4.",
        "help_text_en": "Inclinometer: read shock threshold (1…63). Only with encoder type 4.",
    },
    {
        "name": "SETINCSHKWN",
        "kind": "int",
        "min_value": 1.0,
        "max_value": 3600.0,
        "decimals": 0,
        "step": 1.0,
        "default": 60.0,
        "help_text": (
            "Inklinometer: Ruck-Zeitfenster in Sekunden (1…3600). Nur bei Encoder-Typ 4."
        ),
        "help_text_en": (
            "Inclinometer: shock time window in seconds (1…3600). Only with encoder type 4."
        ),
    },
    {
        "name": "GETINCSHKWN",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Inklinometer: Ruck-Zeitfenster lesen (s). Nur bei Encoder-Typ 4.",
        "help_text_en": "Inclinometer: read shock time window (s). Only with encoder type 4.",
    },
    {
        "name": "SETINCSHKLM",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 60.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": (
            "Inklinometer: Rucke bis Fehler 0…60 (0 = aus). Nur bei Encoder-Typ 4."
        ),
        "help_text_en": (
            "Inclinometer: shocks until fault 0…60 (0 = off). Only with encoder type 4."
        ),
    },
    {
        "name": "GETINCSHKLM",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Inklinometer: Rucke-bis-Fehler lesen (0…60). Nur bei Encoder-Typ 4.",
        "help_text_en": "Inclinometer: read shocks-until-fault (0…60). Only with encoder type 4.",
    },
    {
        "name": "GETINCSHKCT",
        "kind": "none",
        "params_literal": "0",
        "help_text": (
            "Inklinometer: aktuelle Ruck-Anzahl im Zeitfenster (nur GET). "
            "Nur bei Encoder-Typ 4."
        ),
        "help_text_en": (
            "Inclinometer: current shock count in the window (GET only). "
            "Only with encoder type 4."
        ),
    },
    {
        "name": "SETINCSHKER",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 0.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": (
            "Inklinometer: Ruck-Fehler löschen (nur SET:0). Nur bei Encoder-Typ 4."
        ),
        "help_text_en": (
            "Inclinometer: clear shock fault (SET:0 only). Only with encoder type 4."
        ),
    },
    {
        "name": "GETINCSHKER",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Inklinometer: Ruck-Fehler lesen (0/1). Nur bei Encoder-Typ 4.",
        "help_text_en": "Inclinometer: read shock fault (0/1). Only with encoder type 4.",
    },
    {
        "name": "GETINCSTL",
        "kind": "none",
        "params_literal": "0",
        "help_text": (
            "Inklinometer: Mechanik stabil (1) / nicht stabil (0). Nur GET. "
            "Nur bei Encoder-Typ 4."
        ),
        "help_text_en": (
            "Inclinometer: mechanics settled (1) / not settled (0). GET only. "
            "Only with encoder type 4."
        ),
    },
    {
        "name": "GETINCSHK",
        "kind": "none",
        "params_literal": "0",
        "help_text": (
            "Inklinometer: Stoß/Ruck erkannt (1) / kein Stoß (0). Nur GET. "
            "Nur bei Encoder-Typ 4."
        ),
        "help_text_en": (
            "Inclinometer: shock/jerk detected (1) / none (0). GET only. "
            "Only with encoder type 4."
        ),
    },
    {
        "name": "SETINCWLAN",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": (
            "Inklinometer: SoftAP-Web-UI ein/aus (0/1). Nicht im Sensor-NVS; "
            "nach Sensor-Neustart aus. Unabhängig von Rotor-SETWLAN. Nur bei Encoder-Typ 4."
        ),
        "help_text_en": (
            "Inclinometer: SoftAP web UI on/off (0/1). Not in sensor NVS; "
            "off after sensor reboot. Independent of rotor SETWLAN. Only with encoder type 4."
        ),
    },
    {
        "name": "GETINCWLAN",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Inklinometer: SoftAP-Status lesen (0/1). Nur bei Encoder-Typ 4.",
        "help_text_en": "Inclinometer: read SoftAP status (0/1). Only with encoder type 4.",
    },
    {
        "name": "SETINCDBG",
        "kind": "int",
        "min_value": 0.0,
        "max_value": 1.0,
        "decimals": 0,
        "step": 1.0,
        "default": 0.0,
        "help_text": (
            "Inklinometer: USB-Debug-Ausgabe am Sensor ein/aus (0/1). Nur bei Encoder-Typ 4."
        ),
        "help_text_en": (
            "Inclinometer: USB debug output on the sensor on/off (0/1). Only with encoder type 4."
        ),
    },
    {
        "name": "GETINCDBG",
        "kind": "none",
        "params_literal": "0",
        "help_text": "Inklinometer: USB-Debug-Status lesen (0/1). Nur bei Encoder-Typ 4.",
        "help_text_en": "Inclinometer: read USB debug status (0/1). Only with encoder type 4.",
    },
]


def command_specs() -> list[CommandSpec]:
    """Gibt die Liste der bekannten Commands sortiert (A–Z, SET vor GET) zurück."""
    specs: list[CommandSpec] = [CommandSpec(**d) for d in SPECS_DATA]

    def _split_base_and_kind(cmd_name: str) -> tuple[str, str]:
        if cmd_name.startswith("SET") and len(cmd_name) > 3:
            return cmd_name[3:], "SET"
        if cmd_name.startswith("GET") and len(cmd_name) > 3:
            return cmd_name[3:], "GET"
        if cmd_name.startswith("ABORT") and len(cmd_name) > 5:
            return cmd_name[5:], "ABORT"
        return cmd_name, "OTHER"

    def _order_in_group(kind: str) -> int:
        if kind == "SET":
            return 0
        if kind == "ABORT":
            return 1
        if kind == "GET":
            return 2
        return 3

    def _sort_key(spec: CommandSpec) -> tuple[str, int, str]:
        base, kind = _split_base_and_kind(spec.name)
        return (base.casefold(), _order_in_group(kind), spec.name.casefold())

    specs.sort(key=_sort_key)
    return specs


def format_cmd_tooltip(spec: CommandSpec) -> str:
    """Erzeugt einen Tooltip-Text (mehrzeilig) für einen CMD-Eintrag – sprachabhängig via i18n."""
    from .i18n import LANG_CODE, format_tooltip, t

    use_en = LANG_CODE == "en"
    i18n_key = f"catalog.help.{spec.name}"
    fallback = spec.help_text_en if use_en and spec.help_text_en else spec.help_text
    help_str = t(i18n_key, fallback=fallback)

    lines: list[str] = [spec.name]
    if help_str:
        lines.append(help_str)

    if spec.kind in ("int", "float"):
        if spec.min_value is not None and spec.max_value is not None:
            lines.append(f"{t('catalog.range')}: {spec.min_value} .. {spec.max_value}")
        if spec.default is not None:
            lines.append(f"{t('catalog.default')}: {spec.default}")
        if spec.step is not None:
            lines.append(f"{t('catalog.step')}: {spec.step}")
        if spec.kind == "float" and spec.decimals is not None:
            lines.append(f"{t('catalog.decimals')}: {spec.decimals}")

    return format_tooltip("\n".join(lines))
