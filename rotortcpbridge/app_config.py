import json
import os
from pathlib import Path
from typing import Any, Dict, Optional

from .net_utils import ipv4_subnet_broadcast_default

APP_NAME = "RotorTcpBridge"


def appdata_dir() -> Path:
    base = os.getenv("APPDATA") or str(Path.home() / ".config")
    p = Path(base) / APP_NAME
    p.mkdir(parents=True, exist_ok=True)
    return p


def config_path() -> Path:
    """Legacy-Pfad (Migration). Aktive Config liegt unter profiles/."""
    return appdata_dir() / "config.json"


def load_config() -> Dict[str, Any]:
    """Lädt die Config des aktiven Rotor-Profils (volle JSON)."""
    from .profile_store import load_active_config

    return load_active_config()


def save_config(cfg: Dict[str, Any]):
    """Speichert in die Datei des aktiven Rotor-Profils."""
    from .profile_store import save_active_config

    save_active_config(cfg)


DEFAULT_CONFIG: Dict[str, Any] = {
    "pst_server": {
        # SPID BIG-RAS (TCP): Standard aus; UDP-PST-Emulator ist separat (ui.udp_pst_enabled).
        "enabled": False,
        "listen_host": "127.0.0.1",
        "listen_port_az": 4001,
        "listen_port_el": 4002,
        # Bei MAXDG > 360°: False = eingehenden Winkel exakt anfahren (Standard),
        # True = nächstgelegene Repräsentation (kürzerer Weg zum Ist).
        "az_shortest_path": False,
        # Nur mit az_shortest_path: Position an externe Programme als 0…360° melden.
        "az_report_mod360": False,
    },
    # Hamlib-kompatibler rotctld-TCP-Server (fuer gpredict, SatNOGS, Linux-/
    # Satelliten-/Stationssoftware). Standardport 4533. Standard aus.
    "rotctld_server": {
        "enabled": False,
        "listen_host": "127.0.0.1",
        "listen_port": 4533,
        "az_shortest_path": False,
        "az_report_mod360": False,
    },
    # Yaesu GS-232B Emulation (TCP; COM über pst_serial target ``gs232``).
    "gs232_server": {
        "enabled": False,
        "listen_host": "127.0.0.1",
        "listen_port": 4003,
        "az_shortest_path": False,
        "az_report_mod360": False,
    },
    # EasyComm II Emulation (TCP; COM über pst_serial target ``easycomm``).
    "easycomm_server": {
        "enabled": False,
        "listen_host": "127.0.0.1",
        "listen_port": 4535,
        "az_shortest_path": False,
        "az_report_mod360": False,
    },
    # Hy-Gain DCU-1 Emulation (TCP; COM über pst_serial target ``dcu1``).
    "dcu1_server": {
        "enabled": False,
        "listen_host": "127.0.0.1",
        "listen_port": 4004,
        "az_shortest_path": False,
        "az_report_mod360": False,
    },
    # N1MM Logger Rotor-UDP (Empfang 12040, Broadcast 13010). Standard aus
    # (Konflikt mit UcxLog auf Port 12040).
    "n1mm_rotor": {
        "enabled": False,
        "listen_host": "127.0.0.1",
        "listen_port": 12040,
        "broadcast_host": "127.0.0.1",
        "broadcast_port": 13010,
        "rotor_name": "",
        "az_shortest_path": False,
        "az_report_mod360": False,
    },
    # Antennenkarte als HTTP-Webserver im LAN (Anzeige + Steuerung).
    "map_webserver": {
        "enabled": False,
        "listen_host": "0.0.0.0",
        "listen_port": 80,
        # Leer → Laufzeit-Default „rotor“ (siehe MapWebServer).
        "password": "rotor",
        # HTTPS (nötig für Web Serial im LAN; Self-Signed-Zertifikat).
        "ssl_enabled": False,
    },
    # SPID BIG-RAS / CAT über serielle Schnittstelle (z. B. com0com). Jeder
    # Listener bedient entweder den Rotor (ROT2PROG-13-Byte-Frames, AZ+EL in
    # einem Frame) oder ein Funkgeraet (CAT-Protokoll des aktiven Rig-Profils).
    # Das Ziel wird ueber ``target`` festgelegt:
    #   * ``"rotor"``             → SPID-BIG-RAS-Listener
    #   * ``"gs232"`` / ``"easycomm"`` / ``"dcu1"`` → Textprotokoll-Emulation
    #   * ``"rig:<rig_id>"``     → CAT-Listener, simuliert das Profil ``rig_id``
    "pst_serial": {
        "enabled": False,
        # Einträge: {"port": "COM21", "baudrate": 115200, "enabled": true,
        #            "target": "rotor" | "gs232" | "easycomm" | "dcu1" | "rig:<id>"}
        "listeners": [],
    },
    "hardware_link": {
        "mode": "com",
        "tcp_ip": "192.168.0.246",
        "tcp_port": 8886,
        "udp_bind_port": 0,
        "com_port": "COM1",
        "baudrate": 115200,
    },
    # USB-Seriell zum Display-Controller (Controller Remote USB)
    "controller_link": {
        "mode": "com",
        "tcp_ip": "",
        "tcp_port": 8886,
        "udp_bind_port": 0,
        "com_port": "",
        "baudrate": 115200,
        # Controller darf während Software-Homing/Polling schweigen — COM nicht wegen
        # 30s-Stille trennen (sonst DTR-Reset → Display-Neustart alle ~Minute).
        "no_rx_timeout_s": 0,
    },
    # RS485-Netzwerk-Konverter (Ebyte NE2/NA11x, DK8DE WLAN/LAN RS485, …).
    # Einträge: name, vendor (ne2|na11x|dk8de_wlan|dk8de_lan|generic), host, at_port,
    # web_port, role (server|client|bus_gateway), netat_header.
    "network_modules": [],
    "network_scan": {
        "subnet_cidr": "",
        "ports": [8886, 80],
        "enabled": True,
        # IPv4 des Adapters für die Modul-Suche; leer = alle Interfaces
        "bind_ip": "",
    },
    # Selbstmeldungen neuer DK8DE-Module (UDP 8889 Broadcast alle ~12 s)
    "network_announce": {
        "enabled": True,
        # UIDs, die der Nutzer abgelehnt hat (keine erneute Meldung)
        "dismissed_uids": [],
    },
    # Start-Warnung Firmware-Mismatch: Key → ignorierte gelesene Version
    # (erneut melden, wenn die gelesene Firmware höher ist als dieser Stand)
    "firmware_mismatch_ignore": {},
    "rotor_bus": {
        "master_id": 0,
        "slave_az": 20,
        "slave_el": 21,
        "enable_az": True,
        "enable_el": False,
        # EL-Slave SETROTORTYPE: 1=360/720°, 2=90°, 3=180° (Anzeige Kompass/Karte)
        "el_rotor_type": 2,
        # SETPOSCC vom Bus: Master-IDs ignorieren (z. B. [2] wenn Stör-Telegramme den Soll verfälschen)
        "setposcc_ignore_src_master_ids": [],
    },
    # Hardware-Controller (RS485): Tab „Controller“ — Standard aktiv, Bus-ID 2
    "controller_hw": {
        "enabled": True,
        "cont_id": 2,
        # Rotor-IDs am Display-Controller (SETCONTAZID / SETCONTELID); 0 = Achse aus
        "az_rotor_id": 20,
        "el_rotor_id": 0,
        # Antenne beim Wechsel nachdrehen (SETCONCHA) — Standard aus
        "antenna_realign_on_switch": False,
        # Controller Remote USB: alles über USB-Serial statt RS485 am Controller
        "usb_remote": False,
        # Anbindung des Controllers: 0 = RS485, 1 = PC-USB (Remote USB), 2 = WEB (Browser/Web Serial)
        "link_mode": 0,
    },
    "spid": {"ph": 10, "pv": 10},
    "polling_ms": {
        "pos_fast": 200,
        "pos_slow": 2000,
        # User-Anforderung: diese Werte sollen laufend (~1s) aktualisiert werden
        "err": 1000,
        "warn": 1000,
        "telemetry": 1000,
        "ref": 300,
    },
    "pwm": {"set_on_connect": False, "value_pct": 100.0},
    "behavior": {"auto_reference_on_connect": False},
    # Rig-Bridge: mehrere Profile, eines ist aktiv. Das aktive Profil steuert
    # die echte CAT-Verbindung und ist Ziel der Rig-CAT-Listener auf der
    # virtuellen seriellen Schnittstelle (com0com).
    "rig_bridge": {
        "enabled": False,
        "active_rig_id": "default",
        # Flrig/Hamlib-NET sind TCP-Protokolle, die *eine* aktive Funkgeraete-
        # verbindung nach aussen bereitstellen. Sie gelten deshalb global und
        # nicht pro Rig-Profil — beim Profilwechsel wechselt nur das dahinter
        # angesprochene Funkgeraet; Host/Port/Autostart bleiben gleich.
        "flrig": {
            "enabled": False,
            "host": "127.0.0.1",
            "port": 12345,
            "autostart": False,
        },
        "hamlib": {
            "enabled": False,
            "host": "127.0.0.1",
            "listeners": [{"port": 4532, "name": ""}],
            "autostart": False,
            "debug_traffic": False,
        },
        "rigs": [
            {
                "id": "default",
                "name": "Rig 1",
                "enabled": True,
                "selected_rig": "Generic CAT",
                "rig_brand": "Generisch",
                "rig_model": "CAT (generisch)",
                "hamlib_rig_id": 0,
                "com_port": "COM1",
                "baudrate": 9600,
                "databits": 8,
                "stopbits": 1,
                "parity": "N",
                "timeout_s": 0.2,
                "polling_interval_ms": 30,
                "auto_connect": False,
                "auto_reconnect": True,
                "log_serial_traffic": True,
                "cat_post_write_drain_ms": 50,
                "setfreq_gap_ms": 10,
            }
        ],
    },
    "ui": {
        # Anzeige der Windrichtung im Kompass:
        # - "from": woher der Wind kommt (meteorologisch)
        # - "to": wohin der Wind weht
        "wind_dir_display": "to",
        # Wenn True: Darkmode immer erzwingen (unabhängig von Windows).
        # Wenn False: System-/Windows-Theme verwenden.
        "force_dark_mode": True,
        # Wenn True: Hauptfenster beim Minimieren ausblenden (Infobereich/Tray nötig).
        "minimize_to_tray": False,
        # Wenn True: beim Beenden nachfragen, ob der Rotor in Parkposition ist.
        "ask_park_on_exit": False,
        # Wenn True: ACCBINS-Heatmap (Strom/Last) als 5px-Ring um den Kompass anzeigen.
        "compass_strom_az": False,
        "compass_strom_el": False,
        # Kompass-Ring: "off" | "strom" | "om_radar" (AZ); EL nur "off" | "strom".
        "compass_heatmap_az": "off",
        "compass_heatmap_el": "off",
        # OM-Radar: Anzahl Richtungs-Sektoren (10 = grob, 100 = fein; Standard 20).
        "compass_om_radar_sectors": 20,
        # Standzeit-Ring (AZ): Sektoren 10–100; volle Skala (rot) nach X Minuten Gesamtstillstand im Sektor.
        "compass_dwell_sectors": 20,
        "compass_dwell_full_minutes": 5.0,
        # AZ-Kompass: Öffnungswinkel-Sektor wie Karten-Beam (Antennenoverlay)
        "compass_antenna_overlay": True,
        # AZ-Kompass: bis zu zwei Ringe gleichzeitig: "strom" / "om_radar" / "dwell"
        "compass_heatmap_az_modes": [],
        # Last-Heatmap: optional feste Skala (Kompass + Statistik-Fenster, Langzeit=Aktuell gleich).
        # thr_blue ≤ norm_min ≤ norm_max ≤ thr_red (mV); nur wenn heatmap_custom_* True.
        "heatmap_custom_az": False,
        "heatmap_thr_blue_az": 0,
        "heatmap_norm_min_az": 0,
        "heatmap_norm_max_az": 0,
        "heatmap_thr_red_az": 0,
        "heatmap_custom_el": False,
        "heatmap_thr_blue_el": 0,
        "heatmap_norm_min_el": 0,
        "heatmap_norm_max_el": 0,
        "heatmap_thr_red_el": 0,
        # Gewählte Antenne im Kompass (0/1/2 = Antenne 1/2/3), wird beim Start geladen.
        "compass_antenna": 0,
        # AZ-Antennenversätze (Fallback wenn Rotor noch nicht geantwortet hat): [Ant1, Ant2, Ant3] in Grad
        "antenna_offsets_az": [0.0, 0.0, 0.0],
        "antenna_angles_az": [0.0, 0.0, 0.0],
        "antenna_ranges_az": [100.0, 100.0, 100.0],
        "antenna_dipoles_az": [False, False, False],
        # Lokal gespeicherte Antennen-Namen (3 Stück) für Einstellungen.
        "antenna_names": ["Antenne 1", "Antenne 2", "Antenne 3"],
        # Sprache der Benutzeroberfläche: "de" oder "en"
        "language": "de",
        # Standortkoordinaten (Breite/Länge in Grad dezimal)
        "location_lat": 49.502651,
        "location_lon": 8.375019,
        "location_locator": "",
        # Masthöhe über Boden (m) — Cache für Karte/Höhenprofil; Quelle: Rotor GETMASTHEIGHT
        "antenna_height_m": 0.0,
        # Offline-Karte: True = lokale Tiles aus KartenLight-/KartenDark-Ordner verwenden
        "map_offline": False,
        # Amateurfunk-Locator: True = Maidenhead-Grid als Overlay einblenden
        "map_locator_overlay": False,
        # Maus-Vorschau auf der Karte: True = roter Peilstrich folgt der Maus und
        # Locator/Winkel werden live aktualisiert. False = beides abgeschaltet.
        "map_hover_preview": True,
        # UDP UcxLog: Lauscht auf udp_ucxlog_listen_host:udp_ucxlog_port (Standard aus, 127.0.0.1:12040).
        # XML von UcxLog (<Rotor><Azimut>…</Azimut></Rotor>).
        "udp_ucxlog_enabled": False,
        "udp_ucxlog_port": 12040,
        "udp_ucxlog_listen_host": "127.0.0.1",
        # UDP PST-Rotator-Emulation: PstRotatorAz (AZ) + ELEVATION wenn EL aktiv.
        # Hört auf udp_pst_port, sendet Positionsmeldungen an udp_pst_port + 1.
        # Ziel für AZ:/TGA:-Antworten. Leer = automatisch Subnetz-Broadcast (x.y.z.255);
        # 127.0.0.1 = nur dieser PC; 255.255.255.255 = globaler Broadcast; sonst konkrete IPv4.
        # Standard aus (wie SPID-TCP); Nutzer schaltet bei Bedarf ein.
        "udp_pst_enabled": False,
        "udp_pst_port": 12000,
        # Globaler „Kürzerer Weg“ (UI); wird auf alle Emulationsprotokolle gespiegelt.
        "az_shortest_path": False,
        # Wie pst_server.az_shortest_path: Standard aus = exakter eingehender Winkel.
        "udp_pst_az_shortest_path": False,
        "udp_pst_az_report_mod360": False,
        # Standardmaessig nur Loopback: Windows filtert Pakete per bind() schon nach
        # Ziel-IP; so koennen parallele Rotor-Setups im LAN uns nicht versehentlich
        # ansteuern. Wer von einem anderen Rechner im Netz steuern will, traegt hier
        # die eigene LAN-IP ein (nicht 0.0.0.0).
        "udp_pst_listen_host": "127.0.0.1",
        # Neuinstallation: in load_config beim ersten Speichern als Subnetz-Broadcast (x.y.z.255) gesetzt.
        # Leer = zur Laufzeit automatisch ipv4_subnet_broadcast_default()
        "udp_pst_send_host": "",
        # Ausgehender Ziel-Push an PstRotator: sendet das hier gesetzte Soll (AZ/EL)
        # als <PST><AZIMUTH>/<ELEVATION> an PstRotators UDP-Control-Port, damit dort
        # der Soll-Zeiger gesetzt wird. Laeuft parallel zum SPID-TCP-Server.
        "pst_target_push_enabled": False,
        "pst_target_push_host": "127.0.0.1",
        "pst_target_push_port": 12000,
        # AirScout/KST: ASWATCHLIST/ASSETPATH auf aswatch_udp_listen_host:aswatch_udp_port (Standard aus, 127.0.0.1)
        "aswatch_udp_enabled": False,
        "aswatch_udp_port": 9872,
        "aswatch_udp_listen_host": "127.0.0.1",
        # ASNEAREST (Flugzeuge): wenn False, keine Verarbeitung/Anzeige (Karte ohne Flugzeuge/Linien)
        "aswatch_aircraft_enabled": True,
        # ASNEAREST (Flugzeuge): Rohdaten nach %APPDATA%/RotorTcpBridge/asnearest.jsonl
        "asnearest_jsonl_log": True,
        # Linie Flugzeug → Gegenstation wenn Potenzial ≥ und Restzeit ≤ (Minuten)
        "asnearest_line_potential_min": 50,
        "asnearest_line_duration_max_min": 120,
        # ASNEAREST: kombinierter Score 0–100 (Potenzial + Zeit, vgl. KST); Anzeige nur ab diesem Wert
        "asnearest_min_score": 45,
        # Karten-Infotabelle ASNEAREST: nur Einträge mit Restzeit (min) ≤ diesem Wert; 0 = kein Limit
        "asnearest_list_max_minutes": 0,
        # Max. Zeilen in der ASNEAREST-Tabelle auf der Karte
        "asnearest_list_max_rows": 20,
        # Mitte-Faktor g = 4*t*(1-t); Linie nur wenn g ≥ (0 = aus, typ. 0.12–0.25)
        "asnearest_geom_factor_min": 0.20,
        # Keine Höhe in UDP: H/M/S-Faktor stärker bei langer QTH↔DX-Strecke (siehe udp_aswatchlist)
        "asnearest_use_category_path": True,
        # Gleiches Flugzeug pro DX beibehalten (sonst springt Restzeit beim Wechsel des „Besten“)
        "asnearest_sticky_flight": True,
        # Karte: nur Stationen mit dest_key aus der ASNEAREST-Tabelle „Nächste Verbindungen“
        "map_aswatch_only_asnearest_list": False,
        # Karte: Leaflet MarkerCluster für ASWATCH-User (aus = einzelne Marker)
        "map_aswatch_cluster_enabled": True,
        # Globale Tastenkürzel (Windows RegisterHotKey; siehe Einstellungen → Shortcuts)
        "global_shortcuts": {
            "enabled": True,
            "modifier_1": "control",
            "modifier_2": "shift",
            "antenna_deg_w": 0.0,
            "antenna_deg_d": 90.0,
            "antenna_deg_s": 180.0,
            "antenna_deg_a": 270.0,
            "key_win_alt_w": "UP",
            "key_win_alt_d": "RIGHT",
            "key_win_alt_s": "DOWN",
            "key_win_alt_a": "LEFT",
            "key_win_alt_compass": "K",
            "key_win_alt_map": "M",
            "key_win_alt_elevation": "H",
            "key_ctrl_alt_plus": "PRIOR",
            "key_ctrl_alt_minus": "NEXT",
            "target_step_deg": 3.0,
            "el_target_step_deg": 5.0,
            "jog_repeat_delay_ms": 350,
            "key_el_target_plus": "PRIOR",
            "key_el_target_minus": "NEXT",
            "key_antenna_1": "1",
            "key_antenna_2": "2",
            "key_antenna_3": "3",
        },
    },
}


def _merge(dst: Dict[str, Any], src: Dict[str, Any]):
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _merge(dst[k], v)
        else:
            dst[k] = v


def _apply_compass_strom_analysis_defaults(ui: Dict[str, Any]) -> None:
    """Fehlende Schlüssel mit „Stromanalyse aus“ füllen (Erststart / minimale Installer-config).

    Bestehende Nutzerwahl (z. B. Strom an) wird nicht überschrieben.
    """
    ui.setdefault("compass_strom_az", False)
    ui.setdefault("compass_strom_el", False)
    ui.setdefault("compass_heatmap_az", "off")
    ui.setdefault("compass_heatmap_el", "off")
    ui.setdefault("compass_antenna_overlay", True)
    if not isinstance(ui.get("compass_heatmap_az_modes"), list):
        ui["compass_heatmap_az_modes"] = []


def normalized_antenna_names(
    cfg: Optional[Dict[str, Any]] = None,
    *,
    defaults: Optional[list[str]] = None,
) -> list[str]:
    """Drei Antennen-Anzeigenamen: Config → Defaults.

    Ohne AZ-Rotor (nur EL) gibt es kein GETANTNAME — dann immer diese Quelle nutzen.
    Leere/fehlende Einträge werden durch Defaults ersetzt (``Antenne 1`` …).
    """
    fb = list(defaults) if defaults is not None else list(
        DEFAULT_CONFIG.get("ui", {}).get(
            "antenna_names", ["Antenne 1", "Antenne 2", "Antenne 3"]
        )
    )
    while len(fb) < 3:
        fb.append(f"Antenne {len(fb) + 1}")
    fb = fb[:3]
    names_raw: list[Any] = []
    try:
        if cfg is not None:
            names_raw = list((cfg.get("ui") or {}).get("antenna_names") or [])
    except Exception:
        names_raw = []
    out: list[str] = []
    for i in range(3):
        n = ""
        try:
            if i < len(names_raw) and names_raw[i] is not None:
                n = str(names_raw[i]).strip()
        except Exception:
            n = ""
        out.append(n if n else str(fb[i]))
    return out


def free_axis_id(taken: int) -> int:
    """Bus-ID für eine abgeschaltete Achse, die nicht mit ``taken`` kollidiert."""
    for cand in (21, 20, 22):
        if cand != int(taken):
            return cand
    return 22


def dedupe_disabled_axis_id(rb: Dict[str, Any]) -> bool:
    """Abgeschaltete Achse darf nicht dieselbe Bus-ID wie die aktive Achse haben.

    Sonst ordnet die App Antworten von dieser ID der (abgeschalteten) Achse zu und die
    aktive Achse bleibt ohne Daten. Rückgabe True, wenn ``rb`` geändert wurde.
    """
    try:
        az = int(rb.get("slave_az", 20))
        el = int(rb.get("slave_el", 21))
    except (TypeError, ValueError):
        return False
    en_az = bool(rb.get("enable_az", True))
    en_el = bool(rb.get("enable_el", True))
    if az != el or en_az == en_el:
        return False
    if not en_az:
        rb["slave_az"] = free_axis_id(el)
    else:
        rb["slave_el"] = free_axis_id(az)
    return True


def migrate_and_merge_config(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Migrationen + Merge mit DEFAULT_CONFIG. ``cfg``=None → frische Defaults (Erstinstallation)."""
    if cfg is None:
        initial = json.loads(json.dumps(DEFAULT_CONFIG))
        ui = initial.setdefault("ui", {})
        # Erste Installation: UcxLog/AirScout/PST lauschen standardmaessig nur lokal
        # (Loopback). bind("127.0.0.1") laesst Windows alle Pakete verwerfen, die
        # nicht an diesen Rechner adressiert sind — schuetzt vor Fremd-Setups im LAN.
        # PST-Ziel bleibt Subnetz-Broadcast, damit PstRotator-Clients uns weiter finden.
        ui["udp_ucxlog_listen_host"] = "127.0.0.1"
        ui["udp_pst_listen_host"] = "127.0.0.1"
        ui["aswatch_udp_listen_host"] = "127.0.0.1"
        ui["udp_pst_send_host"] = ipv4_subnet_broadcast_default()
        _apply_compass_strom_analysis_defaults(ui)
        return initial

    # Migration: alte Konfiguration hatte evtl. nur "listen_port"
    if "pst_server" in cfg and isinstance(cfg["pst_server"], dict):
        ps = cfg["pst_server"]
        if "listen_port" in ps and ("listen_port_az" not in ps or "listen_port_el" not in ps):
            raw_port = ps.get("listen_port")
            if raw_port is None:
                base_port = 4001
            else:
                try:
                    base_port = int(raw_port)
                except (TypeError, ValueError):
                    base_port = 4001
            ps.setdefault("listen_port_az", base_port)
            ps.setdefault("listen_port_el", base_port + 1)
            ps.pop("listen_port", None)
        ps.setdefault("az_shortest_path", False)
        ps.setdefault("az_report_mod360", False)

    if "rotctld_server" in cfg and isinstance(cfg["rotctld_server"], dict):
        cfg["rotctld_server"].setdefault("az_shortest_path", False)
        cfg["rotctld_server"].setdefault("az_report_mod360", False)

    for _proto_key in ("gs232_server", "easycomm_server", "dcu1_server"):
        if _proto_key in cfg and isinstance(cfg[_proto_key], dict):
            cfg[_proto_key].setdefault("enabled", False)
            cfg[_proto_key].setdefault("listen_host", "127.0.0.1")
            cfg[_proto_key].setdefault("az_shortest_path", False)
            cfg[_proto_key].setdefault("az_report_mod360", False)
    if "gs232_server" in cfg and isinstance(cfg["gs232_server"], dict):
        cfg["gs232_server"].setdefault("listen_port", 4003)
    if "easycomm_server" in cfg and isinstance(cfg["easycomm_server"], dict):
        cfg["easycomm_server"].setdefault("listen_port", 4535)
    if "dcu1_server" in cfg and isinstance(cfg["dcu1_server"], dict):
        cfg["dcu1_server"].setdefault("listen_port", 4004)

    if "n1mm_rotor" in cfg and isinstance(cfg["n1mm_rotor"], dict):
        nr = cfg["n1mm_rotor"]
        nr.setdefault("enabled", False)
        nr.setdefault("listen_host", "127.0.0.1")
        nr.setdefault("listen_port", 12040)
        nr.setdefault("broadcast_host", "127.0.0.1")
        nr.setdefault("broadcast_port", 13010)
        nr.setdefault("rotor_name", "")
        nr.setdefault("az_shortest_path", False)
        nr.setdefault("az_report_mod360", False)

    if "map_webserver" in cfg and isinstance(cfg["map_webserver"], dict):
        mws = cfg["map_webserver"]
        mws.setdefault("enabled", False)
        mws.setdefault("listen_host", "0.0.0.0")
        mws.setdefault("listen_port", 80)
        mws.setdefault("password", "rotor")
        mws.setdefault("ssl_enabled", False)
    else:
        cfg.setdefault(
            "map_webserver",
            {
                "enabled": False,
                "listen_host": "0.0.0.0",
                "listen_port": 80,
                "password": "rotor",
                "ssl_enabled": False,
            },
        )

    ui_m = cfg.setdefault("ui", {})
    if not isinstance(ui_m, dict):
        ui_m = {}
        cfg["ui"] = ui_m
    ui_m.setdefault("udp_pst_az_shortest_path", False)
    ui_m.setdefault("udp_pst_az_report_mod360", False)
    # Globaler „Kürzerer Weg“: einmalig aus bestehenden Protokoll-Flags ableiten,
    # danach auf alle Emulationsprotokolle spiegeln.
    _proto_short_keys = (
        "pst_server",
        "rotctld_server",
        "gs232_server",
        "easycomm_server",
        "dcu1_server",
        "n1mm_rotor",
    )
    if "az_shortest_path" not in ui_m:
        _short_any = bool(ui_m.get("udp_pst_az_shortest_path", False))
        for _sec_name in _proto_short_keys:
            _sec = cfg.get(_sec_name)
            if isinstance(_sec, dict) and bool(_sec.get("az_shortest_path", False)):
                _short_any = True
                break
        ui_m["az_shortest_path"] = _short_any
    else:
        ui_m["az_shortest_path"] = bool(ui_m.get("az_shortest_path", False))
    _g_short = bool(ui_m["az_shortest_path"])
    ui_m["udp_pst_az_shortest_path"] = _g_short
    for _sec_name in _proto_short_keys:
        _sec = cfg.get(_sec_name)
        if isinstance(_sec, dict):
            _sec["az_shortest_path"] = _g_short

    # Migration: enable flags defaults
    if "rotor_bus" in cfg and isinstance(cfg["rotor_bus"], dict):
        rb = cfg["rotor_bus"]
        rb.setdefault("enable_az", True)
        rb.setdefault("enable_el", False)
        rb.setdefault("el_rotor_type", 2)
        dedupe_disabled_axis_id(rb)

    # Migration: Controller AZ/EL-Rotor-IDs (SETCONTAZID / SETCONTELID)
    if isinstance(cfg.get("controller_hw"), dict) or isinstance(cfg.get("rotor_bus"), dict):
        chw_m = cfg.setdefault("controller_hw", {})
        if not isinstance(chw_m, dict):
            chw_m = {}
            cfg["controller_hw"] = chw_m
        _rb = cfg.get("rotor_bus")
        rb_m: dict = _rb if isinstance(_rb, dict) else {}
        if "az_rotor_id" not in chw_m:
            try:
                saz = int(rb_m.get("slave_az", 20))
            except (TypeError, ValueError):
                saz = 20
            if not bool(rb_m.get("enable_az", True)):
                saz = 0
            chw_m["az_rotor_id"] = max(0, min(254, saz))
        if "el_rotor_id" not in chw_m:
            try:
                sel = int(rb_m.get("slave_el", 21))
            except (TypeError, ValueError):
                sel = 21
            if not bool(rb_m.get("enable_el", False)):
                sel = 0
            chw_m["el_rotor_id"] = max(0, min(254, sel))
        chw_m.setdefault("antenna_realign_on_switch", False)
        chw_m.setdefault("usb_remote", False)
        try:
            _lm = int(chw_m.get("link_mode", -1))
        except (TypeError, ValueError):
            _lm = -1
        if _lm == 2:
            chw_m["usb_remote"] = False  # WEB: kein lokaler COM-Proxy
        elif bool(chw_m.get("usb_remote", False)):
            _lm = 1
        else:
            _lm = 0
        chw_m["link_mode"] = _lm
    # Migration: USB-Link zum Display-Controller (Controller Remote USB)
    if "controller_link" not in cfg or not isinstance(cfg.get("controller_link"), dict):
        cfg["controller_link"] = {
            "mode": "com",
            "tcp_ip": "",
            "tcp_port": 8886,
            "udp_bind_port": 0,
            "com_port": "",
            "baudrate": 115200,
            "no_rx_timeout_s": 0,
        }
    else:
        cl = cfg["controller_link"]
        cl.setdefault("mode", "com")
        cl.setdefault("tcp_ip", "")
        cl.setdefault("tcp_port", 8886)
        cl.setdefault("udp_bind_port", 0)
        cl.setdefault("com_port", "")
        cl.setdefault("baudrate", 115200)
        cl.setdefault("no_rx_timeout_s", 0)

    # Antennen-Namen: immer 3 Einträge (ohne AZ nur Config/Defaults, kein GETANTNAME).
    if "ui" in cfg and isinstance(cfg["ui"], dict):
        cfg["ui"]["antenna_names"] = normalized_antenna_names(cfg)

    # AZ/EL-TCP-Endpunkte aus hardware_link ableiten (falls noch nicht gesetzt).
    try:
        from .axis_link import ensure_setup_axis_endpoints

        ensure_setup_axis_endpoints(cfg)
    except Exception:
        pass

    # Migration: rig_bridge flach → {rigs: [...], active_rig_id}.
    # Alte Konfigurationen hatten com_port/rig_brand/... direkt unterhalb
    # "rig_bridge". Neu lebt das pro Profil in ``rigs[]``; das aktive Profil
    # referenziert ``active_rig_id``.
    if "rig_bridge" in cfg and isinstance(cfg["rig_bridge"], dict):
        rb = cfg["rig_bridge"]
        if "rigs" not in rb or not isinstance(rb.get("rigs"), list) or not rb.get("rigs"):
            # Flach → ein Profil. flrig/hamlib bleiben aber GLOBAL — die
            # alten flachen Keys flrig/hamlib wandern daher nicht ins Profil
            # (vergleiche naechster Migrationsblock).
            flat = {
                k: v
                for k, v in rb.items()
                if k not in ("rigs", "active_rig_id", "flrig", "hamlib")
            }
            # Ein Profil aus der alten flachen Struktur bauen.
            selected_rig = str(flat.get("selected_rig", "") or "").strip() or "Rig 1"
            profile = dict(flat)
            profile.setdefault("id", "default")
            profile.setdefault("name", selected_rig)
            # Globales "enabled" war frueher identisch mit "Rig-Bridge an".
            # Wir speichern pro Profil zusaetzlich ein "enabled" (Standard True),
            # damit einzelne Profile deaktiviert werden koennen, ohne das
            # Dropdown leer zu machen.
            profile.setdefault("enabled", True)
            new_rb: Dict[str, Any] = {
                "enabled": bool(flat.get("enabled", False)),
                "active_rig_id": str(profile["id"]),
                "rigs": [profile],
            }
            # Eventuell vorhandenes flaches flrig/hamlib bleibt auf der
            # obersten Rig-Bridge-Ebene liegen (globale Protokoll-Einstellungen).
            if isinstance(rb.get("flrig"), dict):
                new_rb["flrig"] = dict(rb["flrig"])
            if isinstance(rb.get("hamlib"), dict):
                new_rb["hamlib"] = dict(rb["hamlib"])
            cfg["rig_bridge"] = new_rb
        else:
            # Neue Form — nur Defaults absichern.
            rb.setdefault("active_rig_id", "")
            rb.setdefault("enabled", False)
            for pr in rb["rigs"]:
                if isinstance(pr, dict):
                    pr.setdefault("enabled", True)
                    pr.setdefault("name", str(pr.get("selected_rig", "") or pr.get("id", "Rig")))
            if not rb["active_rig_id"] and rb["rigs"]:
                first = rb["rigs"][0]
                if isinstance(first, dict):
                    rb["active_rig_id"] = str(first.get("id", "default"))

    # Migration: Flrig/Hamlib sind globale Settings (ein TCP-Server fuer alle
    # Rigs). Aeltere Configs hielten sie pro Profil. Hebt sie aus dem aktiven
    # (oder ersten) Profil auf die oberste Rig-Bridge-Ebene und entfernt sie
    # anschliessend aus allen Profilen.
    if "rig_bridge" in cfg and isinstance(cfg["rig_bridge"], dict):
        rb = cfg["rig_bridge"]
        rigs_list = rb.get("rigs") if isinstance(rb.get("rigs"), list) else []
        if rigs_list:
            src_prof: Dict[str, Any] | None = None
            aid = str(rb.get("active_rig_id", "") or "")
            for pr in rigs_list:
                if isinstance(pr, dict) and str(pr.get("id", "")) == aid:
                    src_prof = pr
                    break
            if src_prof is None:
                for pr in rigs_list:
                    if isinstance(pr, dict):
                        src_prof = pr
                        break
            if isinstance(src_prof, dict):
                if "flrig" not in rb and isinstance(src_prof.get("flrig"), dict):
                    rb["flrig"] = dict(src_prof["flrig"])
                if "hamlib" not in rb and isinstance(src_prof.get("hamlib"), dict):
                    rb["hamlib"] = dict(src_prof["hamlib"])
            for pr in rigs_list:
                if isinstance(pr, dict):
                    pr.pop("flrig", None)
                    pr.pop("hamlib", None)

    # Rig-Profil-Anzeigenamen auf max. Länge begrenzen (ältere Configs).
    if "rig_bridge" in cfg and isinstance(cfg["rig_bridge"], dict):
        from .rig_bridge.config import clamp_rig_profile_display_name

        rb = cfg["rig_bridge"]
        rigs_list = rb.get("rigs")
        if isinstance(rigs_list, list):
            for pr in rigs_list:
                if isinstance(pr, dict):
                    pr["name"] = clamp_rig_profile_display_name(
                        pr.get("name", pr.get("id", ""))
                    )

    # Migration: udp_pst_send_host "0.0.0.0" → leer (Windows: sendto ungültig, WinError 10049).
    if "ui" in cfg and isinstance(cfg["ui"], dict):
        ui_m = cfg["ui"]
        if str(ui_m.get("udp_pst_send_host", "")).strip() == "0.0.0.0":
            ui_m["udp_pst_send_host"] = ""

    # Migration: sehr alte Konfigurationen hatten ``polling_ms.pos_slow`` auf 300 ms.
    # Das erzeugt auch im Stillstand dauerhaft schnelle GETPOSDG-Abfragen.
    # Idle-Standard ist 2 s; nur Fahrt soll schneller pollen.
    if "polling_ms" in cfg and isinstance(cfg["polling_ms"], dict):
        pm = cfg["polling_ms"]
        try:
            ps = int(pm.get("pos_slow", 2000))
        except Exception:
            ps = 2000
        if ps <= 500:
            pm["pos_slow"] = 2000

    # Migration: pst_serial Listener um ``target`` erweitern.
    if "pst_serial" in cfg and isinstance(cfg["pst_serial"], dict):
        ps = cfg["pst_serial"]
        lst = ps.get("listeners")
        if isinstance(lst, list):
            for item in lst:
                if isinstance(item, dict):
                    item.setdefault("target", "rotor")

    # Merge defaults (für neue Felder bei Updates)
    merged = json.loads(json.dumps(DEFAULT_CONFIG))
    _merge(merged, cfg)
    ui = merged.setdefault("ui", {})
    _apply_compass_strom_analysis_defaults(ui)
    # Globalen „Kürzeren Weg“ nach dem Merge auf alle Protokoll-Defaults spiegeln
    # (fehlende Sektionen kommen aus DEFAULT_CONFIG mit False und würden sonst abweichen).
    _g_short = bool(ui.get("az_shortest_path", False))
    ui["az_shortest_path"] = _g_short
    ui["udp_pst_az_shortest_path"] = _g_short
    for _sec_name in (
        "pst_server",
        "rotctld_server",
        "gs232_server",
        "easycomm_server",
        "dcu1_server",
        "n1mm_rotor",
    ):
        _sec = merged.get(_sec_name)
        if isinstance(_sec, dict):
            _sec["az_shortest_path"] = _g_short
    # Entfernt: Schnell-Buttons (GUI gibt es nicht mehr); alte Keys aus früheren Versionen verwerfen.
    ui.pop("quick_buttons", None)
    try:
        from .network_modules import modules_from_cfg, modules_to_cfg

        merged["network_modules"] = modules_to_cfg(modules_from_cfg(merged))
    except Exception:
        pass
    return merged
