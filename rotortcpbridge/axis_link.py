"""Hardware-Link pro Achse (AZ/EL) — getrennte TCP/COM-Endpunkte im gleichen Profil."""

from __future__ import annotations

import time
from typing import Any, Callable, Optional, Tuple


def _ui_endpoints(cfg: Optional[dict]) -> dict:
    cfg = cfg if isinstance(cfg, dict) else {}
    _ui = cfg.get("ui")
    ui: dict = _ui if isinstance(_ui, dict) else {}
    _eps = ui.get("setup_axis_endpoints")
    return _eps if isinstance(_eps, dict) else {}


def _ensure_axis_ep_dict(cfg: dict, axis: str) -> dict:
    """Liefert (und legt an) das Endpoint-Dict für eine Achse ohne andere Keys zu löschen."""
    axis = str(axis or "az").strip().lower()
    if axis not in ("az", "el"):
        axis = "az"
    ui = cfg.setdefault("ui", {})
    if not isinstance(ui, dict):
        cfg["ui"] = {}
        ui = cfg["ui"]
    eps = ui.setdefault("setup_axis_endpoints", {})
    if not isinstance(eps, dict):
        eps = {}
        ui["setup_axis_endpoints"] = eps
    ep = eps.get(axis)
    if not isinstance(ep, dict):
        ep = {}
        eps[axis] = ep
    return ep


def _norm_mode(mode: object) -> str:
    m = str(mode or "tcp").strip().lower()
    return m if m in ("tcp", "udp", "com") else "tcp"


def axis_endpoint_from_cfg(cfg: Optional[dict], axis: str) -> Tuple[str, int]:
    """Host/Port aus ui.setup_axis_endpoints[axis], sonst hardware_link."""
    cfg = cfg if isinstance(cfg, dict) else {}
    axis = str(axis or "az").strip().lower()
    eps = _ui_endpoints(cfg)
    _ep = eps.get(axis)
    ep: dict = _ep if isinstance(_ep, dict) else {}
    host = str(ep.get("host") or "").strip()
    try:
        port = int(ep.get("port") or 8886)
    except Exception:
        port = 8886
    if not host:
        _hl = cfg.get("hardware_link")
        hl: dict = _hl if isinstance(_hl, dict) else {}
        host = str(hl.get("tcp_ip") or "").strip()
        try:
            port = int(hl.get("tcp_port") or 8886)
        except Exception:
            port = 8886
    return host, max(1, min(65535, int(port)))


def store_axis_endpoint(cfg: dict, axis: str, host: str, port: int) -> None:
    """Persistiert Host/Port für eine Achse (com_port/mode bleiben erhalten)."""
    ep = _ensure_axis_ep_dict(cfg, axis)
    try:
        port_i = max(1, min(65535, int(port)))
    except Exception:
        port_i = 8886
    ep["host"] = str(host or "").strip()
    ep["port"] = port_i


def axis_com_port_from_cfg(cfg: Optional[dict], axis: str) -> str:
    """COM-Port aus Endpoint, sonst hardware_link.com_port."""
    cfg = cfg if isinstance(cfg, dict) else {}
    axis = str(axis or "az").strip().lower()
    eps = _ui_endpoints(cfg)
    _ep = eps.get(axis)
    ep: dict = _ep if isinstance(_ep, dict) else {}
    com = str(ep.get("com_port") or "").strip()
    if com:
        return com
    _hl = cfg.get("hardware_link")
    hl: dict = _hl if isinstance(_hl, dict) else {}
    return str(hl.get("com_port") or "").strip()


def store_axis_com_port(cfg: dict, axis: str, com: str) -> None:
    """Persistiert com_port für eine Achse (host/port/mode bleiben erhalten)."""
    ep = _ensure_axis_ep_dict(cfg, axis)
    ep["com_port"] = str(com or "").strip()


def axis_link_mode_from_cfg(cfg: Optional[dict], axis: str) -> str:
    """Mode der Achse aus Endpoint, sonst hardware_link.mode."""
    cfg = cfg if isinstance(cfg, dict) else {}
    axis = str(axis or "az").strip().lower()
    eps = _ui_endpoints(cfg)
    _ep = eps.get(axis)
    ep: dict = _ep if isinstance(_ep, dict) else {}
    raw = ep.get("mode")
    if raw is not None and str(raw).strip():
        return _norm_mode(raw)
    _hl = cfg.get("hardware_link")
    hl: dict = _hl if isinstance(_hl, dict) else {}
    return _norm_mode(hl.get("mode"))


def store_axis_link_mode(cfg: dict, axis: str, mode: str) -> None:
    """Persistiert Mode für eine Achse."""
    ep = _ensure_axis_ep_dict(cfg, axis)
    ep["mode"] = _norm_mode(mode)


def _axis_link_valid(cfg: Optional[dict], axis: str) -> bool:
    """True wenn die Achse einen nutzbaren Link hat."""
    mode = axis_link_mode_from_cfg(cfg, axis)
    if mode == "com":
        return bool(axis_com_port_from_cfg(cfg, axis))
    host, _port = axis_endpoint_from_cfg(cfg, axis)
    return bool(host)


def _axis_link_key(cfg: Optional[dict], axis: str) -> Tuple[str, str, int]:
    """Vergleichsschlüssel für Dual-Erkennung."""
    mode = axis_link_mode_from_cfg(cfg, axis)
    if mode == "com":
        return ("com", axis_com_port_from_cfg(cfg, axis), 0)
    host, port = axis_endpoint_from_cfg(cfg, axis)
    return (mode, host, int(port))


def sync_hardware_link_from_az(cfg: dict) -> None:
    """hardware_link aus AZ-Endpunkt (Primärlink / Anzeige)."""
    hl = cfg.setdefault("hardware_link", {})
    if not isinstance(hl, dict):
        cfg["hardware_link"] = {}
        hl = cfg["hardware_link"]
    az_mode = axis_link_mode_from_cfg(cfg, "az")
    hl["mode"] = az_mode
    if az_mode == "com":
        com = axis_com_port_from_cfg(cfg, "az")
        if com:
            hl["com_port"] = com
        return
    host, port = axis_endpoint_from_cfg(cfg, "az")
    if host:
        hl["tcp_ip"] = host
        hl["tcp_port"] = int(port)


def dual_axis_tcp_active(cfg: Optional[dict]) -> bool:
    """True wenn AZ und EL unterschiedliche TCP/UDP-Endpunkte haben und EL aktiv ist."""
    cfg = cfg if isinstance(cfg, dict) else {}
    rb = cfg.get("rotor_bus") if isinstance(cfg.get("rotor_bus"), dict) else {}
    if not bool(rb.get("enable_el", False)):
        return False
    az_mode = axis_link_mode_from_cfg(cfg, "az")
    el_mode = axis_link_mode_from_cfg(cfg, "el")
    if az_mode not in ("tcp", "udp") or el_mode not in ("tcp", "udp"):
        return False
    az_h, az_p = axis_endpoint_from_cfg(cfg, "az")
    el_h, el_p = axis_endpoint_from_cfg(cfg, "el")
    if not az_h or not el_h:
        return False
    return (az_mode, az_h, int(az_p)) != (el_mode, el_h, int(el_p))


def dual_axis_com_active(cfg: Optional[dict]) -> bool:
    """True wenn AZ und EL unterschiedliche COM-Ports haben und EL aktiv ist."""
    cfg = cfg if isinstance(cfg, dict) else {}
    rb = cfg.get("rotor_bus") if isinstance(cfg.get("rotor_bus"), dict) else {}
    if not bool(rb.get("enable_el", False)):
        return False
    if axis_link_mode_from_cfg(cfg, "az") != "com":
        return False
    if axis_link_mode_from_cfg(cfg, "el") != "com":
        return False
    az_com = axis_com_port_from_cfg(cfg, "az")
    el_com = axis_com_port_from_cfg(cfg, "el")
    if not az_com or not el_com:
        return False
    return az_com != el_com


def dual_axis_mixed_active(cfg: Optional[dict]) -> bool:
    """True wenn AZ und EL unterschiedliche Modes haben und beide Links gültig sind."""
    cfg = cfg if isinstance(cfg, dict) else {}
    rb = cfg.get("rotor_bus") if isinstance(cfg.get("rotor_bus"), dict) else {}
    if not bool(rb.get("enable_el", False)):
        return False
    az_mode = axis_link_mode_from_cfg(cfg, "az")
    el_mode = axis_link_mode_from_cfg(cfg, "el")
    if az_mode == el_mode:
        return False
    return _axis_link_valid(cfg, "az") and _axis_link_valid(cfg, "el")


def dual_axis_link_active(cfg: Optional[dict]) -> bool:
    """True wenn ein zweiter HardwareClient (el_hw) nötig ist: Dual-TCP/COM oder Mixed."""
    return (
        dual_axis_tcp_active(cfg)
        or dual_axis_com_active(cfg)
        or dual_axis_mixed_active(cfg)
    )


def link_cfg_for_axis(cfg: Optional[dict], axis: str) -> dict:
    """HardwareClient-Config für eine Achse (Mode/COM/IP aus Endpoint)."""
    cfg = cfg if isinstance(cfg, dict) else {}
    _hl = cfg.get("hardware_link")
    hl: dict = dict(_hl) if isinstance(_hl, dict) else {}
    mode = axis_link_mode_from_cfg(cfg, axis)
    out = dict(hl)
    out["mode"] = mode
    if mode == "com":
        com = axis_com_port_from_cfg(cfg, axis)
        if com:
            out["com_port"] = com
        return out
    host, port = axis_endpoint_from_cfg(cfg, axis)
    if host:
        out["tcp_ip"] = host
        out["tcp_port"] = int(port)
    return out


def ensure_setup_axis_endpoints(cfg: dict) -> None:
    """Migration: fehlende Achsen-Endpunkte/Mode/COM aus hardware_link ableiten."""
    if not isinstance(cfg, dict):
        return
    hl = cfg.get("hardware_link") if isinstance(cfg.get("hardware_link"), dict) else {}
    host = str(hl.get("tcp_ip") or "").strip()
    try:
        port = int(hl.get("tcp_port") or 8886)
    except Exception:
        port = 8886
    com = str(hl.get("com_port") or "").strip()
    mode = _norm_mode(hl.get("mode"))
    for axis in ("az", "el"):
        ep = _ensure_axis_ep_dict(cfg, axis)
        if not str(ep.get("host") or "").strip() and host:
            store_axis_endpoint(cfg, axis, host, port)
        if not str(ep.get("com_port") or "").strip() and com:
            store_axis_com_port(cfg, axis, com)
        if not str(ep.get("mode") or "").strip():
            store_axis_link_mode(cfg, axis, mode)


def wait_hw_ready(hw: Any, *, timeout_s: float = 4.0) -> bool:
    """Safe-Reconnect abwarten und is_connected()."""
    if hw is None:
        return False
    deadline = time.time() + max(0.5, float(timeout_s))
    app = None
    try:
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
    except Exception:
        app = None
    while time.time() < deadline:
        try:
            in_safe = bool(getattr(hw, "_in_safe_reconnect_mode", lambda: False)())
        except Exception:
            in_safe = False
        try:
            online = bool(hw.is_connected())
        except Exception:
            online = False
        if online and not in_safe:
            return True
        if app is not None:
            try:
                app.processEvents()
            except Exception:
                pass
        time.sleep(0.05)
    try:
        return bool(hw.is_connected()) and not bool(
            getattr(hw, "_in_safe_reconnect_mode", lambda: False)()
        )
    except Exception:
        return False


def ensure_axis_tcp_link(
    ctrl: Any,
    cfg: dict,
    axis: str,
    *,
    save_cfg_cb: Optional[Callable[[dict], None]] = None,
    timeout_s: float = 5.0,
) -> Tuple[bool, str]:
    """Achsen-Link herstellen (TCP/UDP/COM, Dual und Mixed).

    Dual: passenden Client (hw / el_hw) reconnecten, ohne den anderen zu überschreiben.
    Single: hardware_link / einen Client nutzen.
    """
    axis = str(axis or "az").strip().lower()
    dual = dual_axis_link_active(cfg)
    hl = cfg.setdefault("hardware_link", {})
    if not isinstance(hl, dict):
        cfg["hardware_link"] = {}
        hl = cfg["hardware_link"]
    mode = axis_link_mode_from_cfg(cfg, axis)
    host, port = axis_endpoint_from_cfg(cfg, axis)
    com = axis_com_port_from_cfg(cfg, axis)

    if dual and ctrl is not None:
        # Zuerst Speichern → Caller kann el_hw anlegen.
        if axis == "az":
            sync_hardware_link_from_az(cfg)
        if callable(save_cfg_cb):
            try:
                save_cfg_cb(cfg)
            except Exception:
                pass
        if axis == "el":
            hw = getattr(ctrl, "el_hw", None)
            if hw is None:
                return False, "no el_hw"
        else:
            hw = getattr(ctrl, "hw", None)
        link_cfg = link_cfg_for_axis(cfg, axis)
        if hw is None:
            return False, "no hw"
        if mode == "com":
            if not com:
                return False, "no com port"
            try:
                hw.update_cfg(dict(link_cfg))
            except Exception as e:
                return False, str(e)
            if not wait_hw_ready(hw, timeout_s=timeout_s):
                return False, "offline"
            time.sleep(0.15)
            return True, f"COM:{com}"
        if not host:
            return False, "no axis endpoint"
        try:
            hw.update_cfg(dict(link_cfg))
        except Exception as e:
            return False, str(e)
        if not wait_hw_ready(hw, timeout_s=timeout_s):
            return False, f"no link {host}:{int(port)}"
        time.sleep(0.15)
        return True, f"{host}:{int(port)}"

    # Single-Link
    cur_mode = axis_link_mode_from_cfg(cfg, "az") if axis == "az" else mode
    # Primär aus hardware_link, falls Single ohne Endpoint-Mode
    if not dual:
        cur_mode = _norm_mode(hl.get("mode", cur_mode))
    hw = getattr(ctrl, "hw", None) if ctrl is not None else None

    if cur_mode == "com" or mode == "com":
        if hw is None:
            return False, "no hw"
        use_com = com or str(hl.get("com_port") or "").strip()
        if not use_com:
            return False, "no com port"
        link = dict(hl)
        link["mode"] = "com"
        link["com_port"] = use_com
        need_reconnect = True
        try:
            if bool(hw.is_connected()):
                need_reconnect = False
        except Exception:
            need_reconnect = True
        if need_reconnect:
            try:
                hw.update_cfg(link)
            except Exception as e:
                return False, str(e)
            if not wait_hw_ready(hw, timeout_s=timeout_s):
                return False, "offline"
            time.sleep(0.15)
        elif not wait_hw_ready(hw, timeout_s=min(2.0, timeout_s)):
            return False, "offline"
        return True, f"COM:{use_com}"

    use_mode = mode if mode in ("tcp", "udp") else cur_mode
    if host and use_mode in ("tcp", "udp"):
        changed = (
            str(hl.get("tcp_ip") or "").strip() != host
            or int(hl.get("tcp_port") or 0) != int(port)
            or str(hl.get("mode") or "").strip().lower() != use_mode
        )
        hl["mode"] = use_mode
        hl["tcp_ip"] = host
        hl["tcp_port"] = int(port)
        store_axis_endpoint(cfg, axis, host, port)
        store_axis_link_mode(cfg, axis, use_mode)
        if callable(save_cfg_cb):
            try:
                save_cfg_cb(cfg)
            except Exception:
                pass
        if hw is None:
            return False, "no hw"
        need_reconnect = changed
        try:
            if not bool(hw.is_connected()):
                need_reconnect = True
        except Exception:
            need_reconnect = True
        if need_reconnect:
            try:
                hw.update_cfg(dict(hl))
            except Exception as e:
                return False, str(e)
            if not wait_hw_ready(hw, timeout_s=timeout_s):
                return False, f"no link {host}:{int(port)}"
            time.sleep(0.15)
        return True, f"{host}:{int(port)}"

    return False, "no axis endpoint"
