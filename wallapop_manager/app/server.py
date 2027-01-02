from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import anyio
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from wallapop_mcp.client import Wallapop
from wallapop_mcp.config import (
    WALLAPOP_COOKIE_KEYS,
    clear_credentials,
    clear_session,
    parse_cookie_string,
    save_credentials,
    save_session,
)
from wallapop_mcp.models import median_price, parse_sdui_transactions
from wallapop_mcp.session import SessionError, build_client, session_info

STATIC_DIR = Path(__file__).parent / "static"
DATA_DIR = Path(os.environ.get("DATA_DIR") or (Path.home() / ".config" / "wallapop-manager"))
SETTINGS_PATH = DATA_DIR / "app_settings.json"
AUTOREPLY_STATE_PATH = DATA_DIR / "auto_reply_state.json"
WEBPUSH_PATH = DATA_DIR / "webpush.json"
SCHEDULED_DIR = DATA_DIR / "scheduled"
SCHEDULED_INDEX_PATH = SCHEDULED_DIR / "jobs.json"
ORDERS_3D_PATH = DATA_DIR / "orders_3d.json"
READ_CHATS_PATH = DATA_DIR / "read_chats.json"
ITEM_METRICS_CACHE_PATH = DATA_DIR / "item_metrics_cache.json"
AI_USAGE_PATH = DATA_DIR / "ai_usage.json"

DEFAULT_3D_RATES = {
    "filament_eur_kg": 11.0,
    "electricity_eur_h": 0.06,
    "wear_eur_h": 0.15,
    "labor_eur_h": 10.0,
    "packaging_eur": 0.50,
}

try:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from pywebpush import WebPushException, webpush
    _WEBPUSH_LIB_OK = True
except Exception:
    _WEBPUSH_LIB_OK = False
APP_PASSWORD = os.environ.get("APP_PASSWORD", "").strip()
ENV_GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
ENV_NOTIFY_SERVICE = os.environ.get("NOTIFY_SERVICE", "").strip()
ENV_POLL_MINUTES = int(os.environ.get("POLL_INTERVAL_MINUTES", "0") or "0")
SUPERVISOR_TOKEN = os.environ.get("SUPERVISOR_TOKEN", "").strip()
HA_ADDON = os.environ.get("HA_ADDON", "0") == "1"
AUTH_COOKIE_NAME = "wp_mgr_auth"
_SIGNING_SECRET = (APP_PASSWORD or secrets.token_hex(32)).encode("utf-8")


# --- Persistent runtime settings (saved in /data/app_settings.json) ---

def _load_settings() -> dict[str, Any]:
    try:
        if SETTINGS_PATH.exists():
            return json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _save_settings(updates: dict[str, Any]) -> dict[str, Any]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    current = _load_settings()
    current.update(updates)
    SETTINGS_PATH.write_text(json.dumps(current, indent=2), encoding="utf-8")
    try:
        os.chmod(SETTINGS_PATH, 0o600)
    except Exception:
        pass
    return current


def _gemini_key() -> str:
    return (_load_settings().get("gemini_api_key") or ENV_GEMINI_KEY or "").strip()


def _ai_active() -> bool:
    if not _gemini_key():
        return False
    return bool(_load_settings().get("ai_active", True))


def _alexa_mode() -> str:
    mode = str(_load_settings().get("alexa_mode") or "sales_only").strip()
    return mode if mode in ("sales_only", "all") else "sales_only"


READ_CHATS_TS_PATH = DATA_DIR / "read_chats_ts.json"
CHAT_FLAGS_PATH = DATA_DIR / "chat_flags.json"
WHATSAPP_HANDOFF_RE = re.compile(r"(641\s*112\s*426|641112426|whatsapp|wasap|guasa)", re.IGNORECASE)


def _load_read_chats() -> dict[str, str]:
    try:
        if READ_CHATS_PATH.exists():
            return json.loads(READ_CHATS_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _load_read_chats_ts() -> dict[str, int]:
    try:
        if READ_CHATS_TS_PATH.exists():
            raw = json.loads(READ_CHATS_TS_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {str(k): int(v) for k, v in raw.items() if isinstance(v, (int, float))}
    except Exception:
        pass
    return {}


def _mark_chat_read(conv_id: str, last_msg_id: str) -> None:
    if not conv_id:
        return
    cid = str(conv_id)
    data = _load_read_chats()
    data[cid] = str(last_msg_id or "read")
    ts_data = _load_read_chats_ts()
    ts_data[cid] = int(time.time() * 1000)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    READ_CHATS_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    READ_CHATS_TS_PATH.write_text(json.dumps(ts_data, indent=2), encoding="utf-8")


def _load_chat_flags() -> dict[str, dict[str, Any]]:
    try:
        if CHAT_FLAGS_PATH.exists():
            raw = json.loads(CHAT_FLAGS_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
    except Exception:
        pass
    return {}


def _save_chat_flags(flags: dict[str, dict[str, Any]]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CHAT_FLAGS_PATH.write_text(json.dumps(flags, indent=2, ensure_ascii=False), encoding="utf-8")


def _set_chat_ai_mute(conv_id: str, muted: bool, reason: str = "manual") -> dict[str, Any]:
    cid = str(conv_id or "").strip()
    if not cid:
        return {"ai_muted": False, "reason": ""}
    flags = _load_chat_flags()
    entry = {
        "ai_muted": bool(muted),
        "reason": str(reason or ("manual" if muted else "unmuted")).strip(),
        "updated_at": int(time.time() * 1000),
    }
    flags[cid] = entry
    _save_chat_flags(flags)
    if muted and entry["reason"] == "discarded":
        cur = _dismissed_cold()
        if cid not in cur:
            cur.append(cid)
            _save_settings({"dismissed_cold": cur[-300:]})
    return entry


def _has_whatsapp_handoff(msgs: list[dict[str, Any]] | None) -> bool:
    if not msgs:
        return False
    for m in msgs:
        if not isinstance(m, dict):
            continue
        if not m.get("from_self", False):
            continue
        txt = str(m.get("text") or "")
        if txt and WHATSAPP_HANDOFF_RE.search(txt):
            return True
    return False


def _chat_ai_mute_status(conv_id: str, msgs: list[dict[str, Any]] | None = None, flags: dict[str, dict[str, Any]] | None = None) -> tuple[bool, str]:
    cid = str(conv_id or "").strip()
    if not cid:
        return False, ""
    all_flags = flags if flags is not None else _load_chat_flags()
    f = all_flags.get(cid) or {}
    if f.get("ai_muted") is True:
        return True, str(f.get("reason") or "manual")
    if f.get("ai_muted") is False and f.get("reason") == "unmuted":
        return False, ""
    if _has_whatsapp_handoff(msgs):
        return True, "whatsapp"
    return False, ""


def _dismissed_cold() -> list[str]:
    return list(_load_settings().get("dismissed_cold") or [])


def _notify_service() -> str:
    return (_load_settings().get("notify_service") or ENV_NOTIFY_SERVICE or "").strip()


def _poll_minutes() -> int:
    val = _load_settings().get("poll_interval_minutes")
    if val is not None:
        try:
            return max(0, min(120, int(val)))
        except Exception:
            pass
    return max(0, min(120, ENV_POLL_MINUTES))


def _auto_reply_enabled() -> bool:
    return bool(_load_settings().get("auto_reply_enabled", False))


def _auto_reply_uncertain_mode() -> str:
    mode = str(_load_settings().get("auto_reply_uncertain_mode") or "check_and_confirm").strip()
    return mode if mode in ("check_and_confirm", "silent") else "check_and_confirm"


def _seller_rules() -> str:
    default_rules = (
        "Recogida en mano en Santa Perpètua de Mogoda y también hago envíos por Wallapop. "
        "Precios bastante ajustados: no aceptar rebajas fuertes sin consultarme. "
        "Si piden mi WhatsApp o teléfono, facilítales el 641112426."
    )
    return str(_load_settings().get("seller_rules") or default_rules).strip()


def _weekly_summary_enabled() -> bool:
    return bool(_load_settings().get("weekly_summary_enabled", True))


def _alexa_services() -> list[str]:
    st = _load_settings()
    raw = st.get("alexa_services")
    if isinstance(raw, list):
        svcs = [str(s).strip() for s in raw if str(s).strip()]
        if svcs:
            return list(dict.fromkeys(svcs))
    single = str(st.get("alexa_service") or "").strip()
    return [single] if single else []


def _alexa_service() -> str:
    svcs = _alexa_services()
    return svcs[0] if svcs else ""


def _alexa_hours() -> tuple[int, int]:
    st = _load_settings()
    try:
        start_h = max(0, min(23, int(st.get("alexa_start_hour", 9))))
        end_h = max(0, min(23, int(st.get("alexa_end_hour", 21))))
        return start_h, end_h
    except Exception:
        return 9, 21


def _load_autoreply_state() -> dict[str, Any]:
    try:
        if AUTOREPLY_STATE_PATH.exists():
            d = json.loads(AUTOREPLY_STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                d.setdefault("drafts", {})
                d.setdefault("followed_up_convs", [])
                return d
    except Exception:
        pass
    return {"initialized": False, "processed_ids": [], "logs": [], "drafts": {}, "followed_up_convs": []}


def _save_autoreply_state(st: dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    st["processed_ids"] = list(dict.fromkeys(st.get("processed_ids") or []))[-500:]
    st["followed_up_convs"] = list(dict.fromkeys(st.get("followed_up_convs") or []))[-500:]
    st["logs"] = (st.get("logs") or [])[:40]
    drafts = st.get("drafts") if isinstance(st.get("drafts"), dict) else {}
    if len(drafts) > 40:
        items_sorted = sorted(drafts.items(), key=lambda kv: (kv[1] or {}).get("ts", 0), reverse=True)[:40]
        drafts = dict(items_sorted)
    st["drafts"] = drafts
    AUTOREPLY_STATE_PATH.write_text(json.dumps(st, indent=2, ensure_ascii=False), encoding="utf-8")


# --- Native Web Push (VAPID) ---

def _load_or_create_webpush() -> dict[str, Any]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if WEBPUSH_PATH.exists():
        try:
            data = json.loads(WEBPUSH_PATH.read_text(encoding="utf-8"))
            if data.get("private_pem") and data.get("public_key"):
                data.setdefault("subscriptions", [])
                return data
        except Exception:
            pass
    if not _WEBPUSH_LIB_OK:
        return {"private_pem": "", "public_key": "", "subscriptions": []}
    priv = ec.generate_private_key(ec.SECP256R1())
    priv_pem = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")
    pub_bytes = priv.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    pub_b64 = base64.urlsafe_b64encode(pub_bytes).rstrip(b"=").decode("ascii")
    data = {"private_pem": priv_pem, "public_key": pub_b64, "subscriptions": []}
    WEBPUSH_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.chmod(WEBPUSH_PATH, 0o600)
    except Exception:
        pass
    return data


def _save_webpush(data: dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    WEBPUSH_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _vapid_private_b64(wp: dict[str, Any]) -> str:
    if wp.get("private_b64"):
        return str(wp["private_b64"])
    pem = wp.get("private_pem") or ""
    if not pem:
        return ""
    priv = serialization.load_pem_private_key(pem.encode("ascii"), password=None)
    raw32 = priv.private_numbers().private_value.to_bytes(32, "big")
    b64 = base64.urlsafe_b64encode(raw32).rstrip(b"=").decode("ascii")
    wp["private_b64"] = b64
    _save_webpush(wp)
    return b64


def _send_webpush_sync(
    title: str,
    body: str,
    conv_id: str = "",
    badge_count: int | None = None,
    msg_id: str = "",
) -> tuple[int, str]:
    if not _WEBPUSH_LIB_OK:
        return 0, "pywebpush no disponible"
    wp = _load_or_create_webpush()
    subs = wp.get("subscriptions") or []
    priv_b64 = _vapid_private_b64(wp)
    if not subs or not priv_b64:
        return 0, "No hay ningún móvil suscrito todavía."
    url = f"./?conv={conv_id}" if conv_id else "./"
    payload = json.dumps(
        {
            "title": title,
            "body": body,
            "url": url,
            "conv_id": conv_id,
            "badge_count": badge_count,
            "msg_id": str(msg_id or ""),
            "ts": int(time.time() * 1000),
        }
    )
    sent = 0
    kept: list[dict[str, Any]] = []
    last_err = ""
    for sub in subs:
        try:
            webpush(
                subscription_info=sub,
                data=payload,
                vapid_private_key=priv_b64,
                vapid_claims={"sub": "mailto:wallapop@crgstudio.es"},
                ttl=86400,
                headers={"Urgency": "high"},
            )
            sent += 1
            kept.append(sub)
        except WebPushException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", 0)
            last_err = str(exc)
            if status not in (404, 410):
                kept.append(sub)
        except Exception as exc:
            last_err = str(exc)
            kept.append(sub)
    if len(kept) != len(subs):
        wp["subscriptions"] = kept
        _save_webpush(wp)
    return sent, (f"Enviado a {sent} dispositivo(s)" if sent else (last_err or "Error enviando push"))


def _send_alexa_tts_sync(message: str, ignore_hours: bool = False) -> tuple[bool, str]:
    svcs = _alexa_services()
    if not SUPERVISOR_TOKEN or not svcs:
        return False, "Alexa no configurada."
    if not ignore_hours:
        now_h = datetime.now().hour
        start_h, end_h = _alexa_hours()
        if start_h <= end_h:
            if not (start_h <= now_h < end_h):
                return False, "Fuera de horario diurno de Alexa."
        else:
            if not (now_h >= start_h or now_h < end_h):
                return False, "Fuera de horario diurno de Alexa."
    sent_count = 0
    last_err = ""
    body = json.dumps({"message": message, "data": {"type": "tts"}}).encode("utf-8")
    for svc in svcs:
        svc_clean = svc.replace("notify.", "", 1) if svc.startswith("notify.") else svc
        url = f"http://supervisor/core/api/services/notify/{svc_clean}"
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "Authorization": f"Bearer {SUPERVISOR_TOKEN}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                if 200 <= r.status < 300:
                    sent_count += 1
        except Exception as exc:
            last_err = str(exc)
    if sent_count > 0:
        return True, f"Aviso enviado a {sent_count} altavoz(es) Alexa"
    return False, (last_err or "Error enviando a Alexa")


def _notify_all_sync(
    title: str,
    message: str,
    alexa_text: str = "",
    conv_id: str = "",
    is_sale: bool = False,
    badge_count: int | None = None,
    msg_id: str = "",
) -> None:
    try:
        _send_webpush_sync(title, message, conv_id=conv_id, badge_count=badge_count, msg_id=msg_id)
    except Exception:
        pass
    if _notify_service() and SUPERVISOR_TOKEN:
        try:
            _send_ha_notification_sync(title, message)
        except Exception:
            pass
    if alexa_text and _alexa_service() and SUPERVISOR_TOKEN:
        if is_sale or _alexa_mode() == "all":
            _send_alexa_tts_sync(alexa_text)


# --- Auth ---

def _auth_token() -> str:
    return hmac.new(_SIGNING_SECRET, b"wallapop-manager-auth-v1", hashlib.sha256).hexdigest()


def _is_ingress_request(request: Request) -> bool:
    if not HA_ADDON:
        return False
    client_host = request.client.host if request.client else ""
    has_ingress_header = bool(request.headers.get("x-ingress-path"))
    return has_ingress_header and client_host in ("172.30.32.2", "127.0.0.1", "::1")


def _is_authenticated(request: Request) -> bool:
    if not APP_PASSWORD:
        return True
    if _is_ingress_request(request):
        return True
    cookie_val = request.cookies.get(AUTH_COOKIE_NAME, "")
    return hmac.compare_digest(cookie_val, _auth_token())


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if (
            path == "/"
            or path.startswith("/static/")
            or path.startswith("/public/ig/")
            or path in ("/manifest.json", "/sw.js", "/api/auth/status", "/api/auth/login", "/api/auth/logout", "/api/push/should-show")
        ):
            return await call_next(request)
        if not _is_authenticated(request):
            return JSONResponse({"ok": False, "error": "No autorizado. Inicia sesión en la app."}, status_code=401)
        return await call_next(request)


# --- Wallapop Multi-Profile helpers ---

WP_PROFILES_PATH = DATA_DIR / "wp_profiles.json"
_PROFILE_CLIENT_LOCK = threading.RLock()
_PROFILE_CLIENT_CACHE: dict[str, tuple[float, Wallapop]] = {}
_PROFILE_COLORS = ["#13c1ac", "#9b7bff", "#ff8c24", "#38bdf8", "#f472b6", "#34d399"]


def _load_wp_profiles_raw() -> list[dict[str, Any]]:
    try:
        if WP_PROFILES_PATH.exists():
            data = json.loads(WP_PROFILES_PATH.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
    except Exception:
        pass
    return []


def _save_wp_profiles_raw(profiles: list[dict[str, Any]]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    WP_PROFILES_PATH.write_text(json.dumps(profiles, indent=2, ensure_ascii=False), encoding="utf-8")
    try:
        os.chmod(WP_PROFILES_PATH, 0o600)
    except Exception:
        pass


def _get_profiles() -> list[dict[str, Any]]:
    saved = _load_wp_profiles_raw()
    has_primary = any(p.get("id") == "primary" for p in saved)
    if not has_primary:
        saved.insert(
            0,
            {
                "id": "primary",
                "name": "Principal",
                "color": _PROFILE_COLORS[0],
                "enabled": True,
                "is_primary": True,
            },
        )
    return saved


def _active_profiles() -> list[dict[str, Any]]:
    profs = [p for p in _get_profiles() if p.get("enabled", True)]
    return profs or _get_profiles()[:1]


def _invalidate_profile_client(profile_id: str | None = None) -> None:
    if profile_id:
        _PROFILE_CLIENT_CACHE.pop(profile_id, None)
    else:
        _PROFILE_CLIENT_CACHE.clear()


def _snapshot_default_wp_files() -> dict[str, bytes | None]:
    cfg_dir = Path.home() / ".config" / "wallapop-mcp"
    snap: dict[str, bytes | None] = {}
    for fname in ("session.json", "credentials.json"):
        p = cfg_dir / fname
        snap[fname] = p.read_bytes() if p.exists() else None
    return snap


def _restore_default_wp_files(snap: dict[str, bytes | None]) -> None:
    cfg_dir = Path.home() / ".config" / "wallapop-mcp"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    for fname, raw in snap.items():
        p = cfg_dir / fname
        if raw is None:
            p.unlink(missing_ok=True)
        else:
            p.write_bytes(raw)


def _get_client(profile_id: str | None = None) -> Wallapop:
    pid = str(profile_id or "primary").strip() or "primary"
    now = time.time()
    cached = _PROFILE_CLIENT_CACHE.get(pid)
    if cached and (now - cached[0]) < 240:
        return cached[1]
    with _PROFILE_CLIENT_LOCK:
        cached = _PROFILE_CLIENT_CACHE.get(pid)
        if cached and (now - cached[0]) < 240:
            return cached[1]
        if pid == "primary":
            client, _ = build_client(required=True)
            _PROFILE_CLIENT_CACHE[pid] = (now, client)
            return client
        prof = next((p for p in _get_profiles() if p.get("id") == pid), None)
        if not prof:
            raise SessionError(f"Perfil '{pid}' no encontrado")
        snap = _snapshot_default_wp_files()
        try:
            clear_session()
            clear_credentials()
            if prof.get("auth_type") == "cookies" and isinstance(prof.get("cookies"), dict):
                save_session(prof["cookies"])
            elif prof.get("auth_type") == "credentials" and isinstance(prof.get("credentials"), dict):
                save_credentials(prof["credentials"])
            else:
                raise SessionError(f"El perfil '{prof.get('name', pid)}' no tiene sesión guardada")
            client, _ = build_client(required=True)
            _PROFILE_CLIENT_CACHE[pid] = (now, client)
            return client
        finally:
            _restore_default_wp_files(snap)


def _json_from_resp(resp: Any) -> dict[str, Any]:
    ok = bool(getattr(resp, "ok", False))
    status = int(getattr(resp, "status", 200 if ok else 400))
    data = getattr(resp, "data", None)
    err = getattr(resp, "error_reason", "") or ""
    if not ok and not err:
        detail = ""
        if isinstance(data, dict):
            detail = (
                str(data.get("error_message") or data.get("message") or data.get("detail") or "").strip()
            )
            if not detail and isinstance(data.get("errors"), list) and data["errors"]:
                detail = "; ".join(str(e) for e in data["errors"][:3])
            if not detail and data:
                detail = str(data)[:180]
        elif isinstance(data, list) and data:
            parts = []
            for e in data[:3]:
                if isinstance(e, dict):
                    parts.append(str(e.get("message") or e.get("error_message") or e.get("error_code") or e))
                else:
                    parts.append(str(e))
            detail = "; ".join(parts)[:180]
        elif data:
            detail = str(data)[:180]
        err = f"Error de Wallapop (HTTP {status})" + (f": {detail}" if detail else "")
    res = {"ok": ok, "status": status, "data": data}
    if not ok:
        res["error"] = err
    return res


def _edit_item_safe_sync(
    client: Wallapop,
    item_id: str,
    title: str | None = None,
    description: str | None = None,
    price: float | None = None,
    condition: str | None = None,
    picture_ids: list[str] | None = None,
) -> Any:
    """Edit a Wallapop listing safely without sending unsupported empty brand/model/color attributes."""
    current = client._authed("GET", f"/items/{item_id}")
    if not current.ok:
        return current
    raw = current.data if isinstance(current.data, dict) else {}

    def _txt(v: Any) -> str:
        if isinstance(v, dict):
            return str(v.get("original") or v.get("value") or "")
        return str(v or "")

    type_attrs = raw.get("type_attributes") if isinstance(raw.get("type_attributes"), dict) else {}

    def _attr(key: str) -> str:
        top = _txt(raw.get(key))
        if top:
            return top
        node = type_attrs.get(key)
        if isinstance(node, dict):
            return str(node.get("value") or "")
        return _txt(node)

    price_raw = raw.get("price") or {}
    if isinstance(price_raw, dict) and "cash" in price_raw:
        price_raw = price_raw.get("cash") or {}
    cur_amount = price_raw.get("amount") if isinstance(price_raw, dict) else None
    final_price_f = round(float(price if price is not None else (cur_amount or 0)), 2)
    final_price: int | float = int(final_price_f) if final_price_f == int(final_price_f) else final_price_f

    leaf = _txt(raw.get("category_leaf_id"))
    if not leaf:
        taxonomy = raw.get("taxonomy")
        if isinstance(taxonomy, list) and taxonomy and isinstance(taxonomy[-1], dict):
            leaf = str(taxonomy[-1].get("id") or "")

    cond = str(condition).strip() if condition else _attr("condition")
    shipping = raw.get("shipping") if isinstance(raw.get("shipping"), dict) else {}
    allowed_by_user = bool(shipping.get("user_allows_shipping", shipping.get("allowed_by_user", False)))

    weight_raw = shipping.get("max_weight_kg")
    if weight_raw is None:
        up = type_attrs.get("up_to_kg")
        weight_raw = up.get("value") if isinstance(up, dict) else up
    weight_int: int | None = None
    if weight_raw is not None:
        try:
            weight_int = max(1, int(round(float(weight_raw))))
        except Exception:
            weight_int = 1

    cost_cfg = None
    if allowed_by_user:
        cost_cfg = shipping.get("cost_configuration_id") or client._cost_configuration_id()

    loc = raw.get("location") if isinstance(raw.get("location"), dict) else {}
    latitude = loc.get("latitude", loc.get("lat"))
    longitude = loc.get("longitude", loc.get("lon"))
    approximated = bool(loc.get("approximated", False))

    attributes: dict[str, Any] = {
        "title": (str(title).strip() if title is not None else _txt(raw.get("title")))[:50],
        "description": (str(description).strip() if description is not None else _txt(raw.get("description")))[:640],
        "condition": cond or "good",
        "price_amount": final_price,
    }
    # Only include optional attributes if the listing actually has them (empty values cause 400 INVALID_ATTRIBUTE)
    for opt_k in ("brand", "model", "color"):
        val = _attr(opt_k).strip()
        if val:
            attributes[opt_k] = val

    images = raw.get("images") or []
    if picture_ids is not None and len(picture_ids) > 0:
        pictures = [{"id": str(pid), "order": i} for i, pid in enumerate(picture_ids) if str(pid).strip()]
    else:
        pictures = [{"id": img["id"], "order": i} for i, img in enumerate(images) if isinstance(img, dict) and img.get("id")]

    delivery: dict[str, Any] = {"allowed_by_user": allowed_by_user}
    if allowed_by_user:
        delivery["max_weight_kg"] = weight_int or 1
        if cost_cfg:
            delivery["cost_configuration_id"] = cost_cfg

    payload = {
        "attributes": attributes,
        "category_leaf_id": leaf or "10088",
        "apply_discount": False,
        "location": {
            "latitude": latitude,
            "longitude": longitude,
            "approximated": approximated,
        },
        "delivery": delivery,
        "pictures": pictures,
    }
    headers = {
        "Accept": "application/vnd.upload-v2+json",
        "Content-Type": "application/json",
        "X-AppVersion": "826800",
    }
    return client._authed("PUT", f"/items/{item_id}", body=payload, extra_headers=headers)


_ITEM_METRICS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_ITEM_METRICS_TTL = 900.0  # 15 min cache
_ITEMS_LIST_CACHE: tuple[float, list[dict[str, Any]]] = (0.0, [])
_ITEMS_LIST_TTL = 60.0  # 60s in-memory list cache
_METRICS_REFRESHING = False
_METRICS_LOCK = threading.Lock()


def _load_metrics_cache_from_disk() -> None:
    if not ITEM_METRICS_CACHE_PATH.exists():
        return
    try:
        raw = json.loads(ITEM_METRICS_CACHE_PATH.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for k, v in raw.items():
                if isinstance(v, dict) and "ts" in v and "data" in v:
                    _ITEM_METRICS_CACHE[str(k)] = (float(v["ts"]), dict(v["data"]))
    except Exception:
        pass


def _save_metrics_cache_to_disk() -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        out = {k: {"ts": ts, "data": d} for k, (ts, d) in list(_ITEM_METRICS_CACHE.items())[-300:]}
        ITEM_METRICS_CACHE_PATH.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _invalidate_items_cache(item_id: str | None = None) -> None:
    global _ITEMS_LIST_CACHE
    _ITEMS_LIST_CACHE = (0.0, [])
    if item_id:
        _ITEM_METRICS_CACHE.pop(item_id, None)


def _fetch_item_metrics_sync(client: Wallapop, item_id: str) -> dict[str, Any]:
    now = time.time()
    cached = _ITEM_METRICS_CACHE.get(item_id)
    if cached and (now - cached[0]) < _ITEM_METRICS_TTL:
        return cached[1]
    out = {"views": 0, "favorites": 0, "conversations": 0, "created_at_ms": 0, "age_days": None}
    try:
        resp = client._request("GET", f"/items/{item_id}")
        if resp.ok and isinstance(resp.data, dict):
            d = resp.data
            counters = d.get("counters") or {}
            if isinstance(counters, dict):
                out["views"] = int(counters.get("views") or 0)
                out["favorites"] = int(counters.get("favorites") or 0)
                out["conversations"] = int(counters.get("conversations") or 0)
            raw_date = d.get("modified_date") or d.get("created_at") or 0
            ms, age_days = _parse_created_at_ms(raw_date)
            out["created_at_ms"] = ms
            out["age_days"] = age_days
            _ITEM_METRICS_CACHE[item_id] = (now, out)
    except Exception:
        pass
    return out


def _kick_metrics_refresh(item_ids: list[str]) -> None:
    global _METRICS_REFRESHING
    if not item_ids:
        return
    with _METRICS_LOCK:
        if _METRICS_REFRESHING:
            return
        _METRICS_REFRESHING = True

    def _worker() -> None:
        global _METRICS_REFRESHING
        try:
            client = _get_client()
            with ThreadPoolExecutor(max_workers=6) as pool:
                list(pool.map(lambda iid: _fetch_item_metrics_sync(client, iid), item_ids[:80]))
            _save_metrics_cache_to_disk()
        except Exception:
            pass
        finally:
            with _METRICS_LOCK:
                _METRICS_REFRESHING = False

    threading.Thread(target=_worker, daemon=True).start()


def _prewarm_items_metrics_sync() -> None:
    try:
        info = session_info()
        if not info.get("logged_in"):
            return
        client = _get_client()
        user_hash = _extract_user_hash(client)
        if not user_hash:
            return
        raw_items = client.seller_items(user_hash, pages=3, max_items=100)
        ids = [
            str(getattr(it, "id", None) or getattr(it, "item_id", ""))
            for it in raw_items
            if not getattr(it, "sold", False)
        ]
        ids = [i for i in ids if i]
        if ids:
            _kick_metrics_refresh(ids)
    except Exception:
        pass


_load_metrics_cache_from_disk()


def _extract_user_hash(client: Wallapop) -> str | None:
    if isinstance(client.user, dict):
        for key in ("id", "hash", "micro_name"):
            if client.user.get(key):
                return str(client.user[key])
    try:
        resp = client.inbox()
        if resp.ok and isinstance(resp.data, dict):
            uh = resp.data.get("user_hash")
            if uh:
                return str(uh)
    except Exception:
        pass
    return None


# --- Gemini helper ---

_GEMINI_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
]


def _load_ai_usage() -> dict[str, Any]:
    if AI_USAGE_PATH.exists():
        try:
            d = json.loads(AI_USAGE_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                d.setdefault("budget_eur", 5.0)
                d.setdefault("months", {})
                return d
        except Exception:
            pass
    return {"budget_eur": 5.0, "months": {}}


def _save_ai_usage(d: dict[str, Any]) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        AI_USAGE_PATH.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _record_ai_usage(kind: str) -> None:
    try:
        d = _load_ai_usage()
        ym = datetime.now().strftime("%Y-%m")
        m = d.setdefault("months", {}).setdefault(ym, {"text_calls": 0, "image_calls": 0, "estimated_eur": 0.0})
        if kind == "image":
            m["image_calls"] = int(m.get("image_calls") or 0) + 1
            m["estimated_eur"] = round(float(m.get("estimated_eur") or 0.0) + 0.035, 4)
        else:
            m["text_calls"] = int(m.get("text_calls") or 0) + 1
            m["estimated_eur"] = round(float(m.get("estimated_eur") or 0.0) + 0.0005, 4)
        _save_ai_usage(d)
    except Exception:
        pass


def _current_ai_usage_summary() -> dict[str, Any]:
    d = _load_ai_usage()
    ym = datetime.now().strftime("%Y-%m")
    m = (d.get("months") or {}).get(ym) or {"text_calls": 0, "image_calls": 0, "estimated_eur": 0.0}
    return {
        "month": ym,
        "budget_eur": round(float(d.get("budget_eur") or 5.0), 2),
        "text_calls": int(m.get("text_calls") or 0),
        "image_calls": int(m.get("image_calls") or 0),
        "estimated_eur": round(float(m.get("estimated_eur") or 0.0), 2),
    }


def _apply_watermark_bytes(raw_bytes: bytes) -> bytes:
    """Stamp a clean, discrete SBFORMA logo pill in the bottom-right corner."""
    try:
        from PIL import Image, ImageDraw, ImageFont

        base = Image.open(io.BytesIO(raw_bytes)).convert("RGBA")
        w, h = base.size
        icon_size = max(32, min(68, int(min(w, h) * 0.065)))
        font_size = max(14, int(icon_size * 0.48))
        try:
            font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", font_size)
        except Exception:
            font = ImageFont.load_default()

        label = "SBFORMA"
        tmp_draw = ImageDraw.Draw(base)
        bbox = tmp_draw.textbbox((0, 0), label, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]

        pad_x = max(10, int(icon_size * 0.3))
        pad_y = max(6, int(icon_size * 0.18))
        gap = max(6, int(icon_size * 0.22))
        pill_w = pad_x * 2 + icon_size + gap + tw
        pill_h = max(icon_size, th) + pad_y * 2
        margin = max(14, int(min(w, h) * 0.025))
        x0 = w - pill_w - margin
        y0 = h - pill_h - margin

        overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        draw.rounded_rectangle(
            [x0, y0, x0 + pill_w, y0 + pill_h],
            radius=pill_h // 2,
            fill=(11, 17, 22, 185),
            outline=(19, 193, 172, 210),
            width=max(1, icon_size // 24),
        )

        icon_path = STATIC_DIR / "app-icon.png"
        if icon_path.exists():
            icon = Image.open(icon_path).convert("RGBA").resize((icon_size, icon_size), Image.LANCZOS)
            mask = Image.new("L", (icon_size, icon_size), 0)
            ImageDraw.Draw(mask).ellipse([0, 0, icon_size, icon_size], fill=255)
            overlay.paste(icon, (x0 + pad_x, y0 + (pill_h - icon_size) // 2), mask)

        tx = x0 + pad_x + icon_size + gap
        ty = y0 + (pill_h - th) // 2 - bbox[1]
        draw.text((tx, ty), label, font=font, fill=(245, 250, 252, 245))

        merged = Image.alpha_composite(base, overlay).convert("RGB")
        buf = io.BytesIO()
        merged.save(buf, format="JPEG", quality=92)
        return buf.getvalue()
    except Exception:
        return raw_bytes


def _call_gemini_sync(parts: list[dict[str, Any]], expect_json: bool = False) -> tuple[dict[str, Any], int]:
    key = _gemini_key()
    if not key:
        return {
            "ok": False,
            "error": "Configura tu clave de Gemini en la pestaña Ajustes → Inteligencia Artificial.",
        }, 400
    if not _ai_active():
        return {
            "ok": False,
            "error": "La IA está desactivada (pulsa el botón ✨ IA arriba para activarla).",
        }, 400
    payload: dict[str, Any] = {"contents": [{"parts": parts}]}
    if expect_json:
        payload["generationConfig"] = {"responseMimeType": "application/json"}
    req_body = json.dumps(payload).encode("utf-8")

    last_err: tuple[dict[str, Any], int] = ({"ok": False, "error": "No se pudo contactar con Gemini"}, 502)
    for model in _GEMINI_MODELS:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={key}"
        )
        req = urllib.request.Request(
            url, data=req_body, headers={"Content-Type": "application/json"}, method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                text = (
                    data.get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [{}])[0]
                    .get("text", "")
                    .strip()
                )
                if expect_json:
                    clean = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.I)
                    parsed = json.loads(clean)
                    _record_ai_usage("text")
                    return {"ok": True, "result": parsed, "model": model}, 200
                _record_ai_usage("text")
                return {"ok": True, "text": text, "model": model}, 200
        except urllib.error.HTTPError as he:
            detail = ""
            try:
                detail = he.read().decode("utf-8", "replace")[:200]
            except Exception:
                pass
            last_err = ({"ok": False, "error": f"Error de Gemini ({model}, HTTP {he.code}): {detail or he.reason}"}, 502)
            if he.code in (404, 429, 500, 502, 503, 504):
                if he.code in (429, 503):
                    time.sleep(1.0)
                continue
            return last_err
        except Exception as exc:
            return {"ok": False, "error": f"Error de IA: {exc}"}, 500
    return last_err


_GEMINI_IMAGE_MODELS = [
    "gemini-3.1-flash-image-preview",
    "gemini-2.5-flash-image",
    "gemini-3-pro-image-preview",
]


def _discover_gemini_image_models_sync(key: str) -> list[str]:
    out = list(_GEMINI_IMAGE_MODELS)
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models?key={key}"
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            for m in data.get("models") or []:
                name = str(m.get("name") or "").replace("models/", "")
                methods = m.get("supportedGenerationMethods") or []
                if "generateContent" in methods and "image" in name.lower() and name not in out:
                    out.append(name)
    except Exception:
        pass
    return out

_NANO_BANANA_PROMPTS = {
    "studio": (
        "Edita esta foto para crear una fotografía de producto profesional de estudio para Wallapop. "
        "MANTÉN EXACTAMENTE el mismo producto real de la imagen (misma forma, colores, materiales y detalles, sin inventar ni deformar nada). "
        "Sustituye el fondo por un fondo minimalista limpio de estudio (gris claro/blanco suave) con luz profesional difusa y sombra natural debajo del objeto."
    ),
    "lifestyle": (
        "Crea una fotografía realista de estilo lifestyle para Wallapop colocando EXACTAMENTE el mismo objeto real de la imagen "
        "(sin alterar su forma, color, textura ni detalles) en un entorno doméstico moderno, limpio y acorde al producto "
        "(escritorio, estantería, salón o rincón decorado con luz natural cálida). Que parezca una foto real de catálogo."
    ),
    "enhance": (
        "Mejora profesionalmente esta foto de producto para portada de Wallapop: corrige iluminación, nitidez, contraste y balance de blancos "
        "para que el producto destaque y se vea súper limpio y profesional, manteniendo exactamente el objeto real sin inventar ni cambiar piezas."
    ),
}


def _call_gemini_image_sync(raw_bytes: bytes, mime: str, style: str) -> tuple[dict[str, Any], int]:
    key = _gemini_key()
    if not key:
        return {"ok": False, "error": "Configura tu clave API de Gemini en Ajustes para usar Nano Banana."}, 400
    if not _ai_active():
        return {"ok": False, "error": "La IA está desactivada. Actívala en el botón ✨ IA arriba."}, 400

    prompt = _NANO_BANANA_PROMPTS.get(style, _NANO_BANANA_PROMPTS["studio"])
    b64_in = base64.b64encode(raw_bytes).decode("ascii")
    body = json.dumps(
        {
            "contents": [
                {
                    "parts": [
                        {"text": prompt},
                        {"inlineData": {"mimeType": mime, "data": b64_in}},
                    ]
                }
            ],
            "generationConfig": {"responseModalities": ["IMAGE", "TEXT"]},
        }
    ).encode("utf-8")

    models_to_try = _discover_gemini_image_models_sync(key)
    saw_quota_429 = False
    tried_errors: list[str] = []
    for model in models_to_try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                for p in parts:
                    inline = p.get("inlineData") or p.get("inline_data")
                    if isinstance(inline, dict) and inline.get("data"):
                        out_mime = inline.get("mimeType") or inline.get("mime_type") or "image/png"
                        _record_ai_usage("image")
                        return {
                            "ok": True,
                            "image_b64": inline["data"],
                            "mime_type": out_mime,
                            "model": model,
                        }, 200
                tried_errors.append(f"{model}: sin imagen")
        except urllib.error.HTTPError as he:
            if he.code == 429:
                saw_quota_429 = True
                tried_errors.append(f"{model}: 429 cuota")
                continue
            tried_errors.append(f"{model}: HTTP {he.code}")
            if he.code in (400, 404, 500, 502, 503, 504):
                continue
            return {"ok": False, "error": f"Error Nano Banana ({model}, HTTP {he.code})"}, 502
        except Exception as exc:
            return {"ok": False, "error": f"Error Nano Banana: {exc}"}, 500

    if saw_quota_429:
        return {
            "ok": False,
            "error": "Nano Banana necesita cuota de imágenes activa en tu clave de Google AI Studio (la capa gratuita tiene cuota 0 para imágenes). Activa facturación en aistudio.google.com para desbloquearlo.",
        }, 429
    return {"ok": False, "error": f"No hay modelo Nano Banana disponible ({', '.join(tried_errors[:4])})."}, 502


# --- Home Assistant Notification helper + Background Unread Watcher ---

def _send_ha_notification_sync(title: str, message: str) -> tuple[bool, str]:
    svc = _notify_service()
    if not SUPERVISOR_TOKEN or not svc:
        return False, "Notificaciones de Home Assistant no configuradas."
    svc_clean = svc.replace("notify.", "", 1) if svc.startswith("notify.") else svc
    url = f"http://supervisor/core/api/services/notify/{svc_clean}"
    body = json.dumps(
        {
            "title": title,
            "message": message,
            "data": {
                "clickAction": "/7bc1c79c_wallapop_manager",
                "url": "/7bc1c79c_wallapop_manager",
                "ttl": 0,
                "priority": "high",
                "push": {"interruption-level": "time-sensitive"},
            },
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {SUPERVISOR_TOKEN}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return 200 <= r.status < 300, "Notificación enviada"
    except Exception as exc:
        return False, str(exc)


def _list_ha_notify_services_sync() -> list[str]:
    if not SUPERVISOR_TOKEN:
        return []
    req = urllib.request.Request(
        "http://supervisor/core/api/services",
        headers={"Authorization": f"Bearer {SUPERVISOR_TOKEN}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            services = json.loads(r.read().decode("utf-8"))
            for dom in services:
                if dom.get("domain") == "notify":
                    return sorted(
                        f"notify.{name}"
                        for name in (dom.get("services") or {}).keys()
                        if name not in ("persistent_notification", "send_message")
                    )
    except Exception:
        pass
    return []


def _decide_auto_reply_sync(
    item_title: str,
    item_price: Any,
    item_description: str,
    buyer_name: str,
    messages: list[dict[str, Any]],
) -> dict[str, Any]:
    transcript = "\n".join(
        f"{'Yo (vendedor)' if m.get('from_self') else buyer_name}: {m.get('text', '')}"
        for m in messages[-8:]
        if m.get("text")
    )
    rules = _seller_rules()
    st_cfg = _load_settings()
    ams_colors = _bambu_ams_colors_summary_sync()
    stock_colors = _filament_stock_colors_summary_sync()
    ams_block = f"Colores/filamentos cargados ahora mismo en la impresora 3D (AMS): {ams_colors}\n" if ams_colors else ""
    stock_block = f"Otros colores/filamentos disponibles en stock para imprimir bajo pedido: {stock_colors}\n" if stock_colors else ""
    pack_on = st_cfg.get("pack_discount_enabled", True)
    p2 = int(st_cfg.get("pack_2_pct") if st_cfg.get("pack_2_pct") is not None else 10)
    p3 = int(st_cfg.get("pack_3_pct") if st_cfg.get("pack_3_pct") is not None else 15)
    pack_rule = (
        f"Descuentos por cantidad en piezas 3D: {p2}% de descuento llevando 2 unidades y {p3}% llevando 3 o más unidades. "
        "Si el comprador pregunta por varias unidades, precio por cantidad o es un producto 3D donde encaje de forma natural, ofrécele este descuento y dile que le preparas el pack.\n"
        if pack_on
        else ""
    )
    prompt = (
        "Eres el asistente de un vendedor particular en Wallapop España. "
        "Analiza el último mensaje del comprador y decide qué hacer.\n\n"
        f"Artículo: {item_title} ({item_price} €)\n"
        f"Descripción del anuncio: {item_description or '(no disponible)'}\n"
        f"Reglas del vendedor: {rules}\n"
        f"{ams_block}"
        f"{stock_block}"
        f"{pack_rule}\n"
        f"Conversación reciente:\n{transcript}\n\n"
        "Clasifica en EXACTAMENTE uno de estos 3 valores para 'decision':\n"
        "1. 'reply': SOLO si estás 100% seguro de la respuesta según el anuncio, los colores disponibles o las reglas del vendedor "
        "(por ejemplo: sigue disponible, sí hago envíos, se recoge en la ciudad indicada, colores disponibles, o un dato que aparece explícitamente en la descripción). "
        "Si el comprador pide tu número de teléfono o WhatsApp para hablar o enviarte detalles/fotos, respóndele amablemente facilitándole tu WhatsApp/teléfono: 641112426. "
        + (
            f"Si el comprador regatea y su oferta está dentro de un descuento máximo del {int(st_cfg.get('negotiation_max_pct') or 0)}% sobre {item_price} €, puedes responder amablemente aceptando o proponiendo cerrar el trato por Wallapop. "
            if int(st_cfg.get("negotiation_max_pct") or 0) > 0
            else ""
        )
        + "\n2. 'check_and_confirm': Si el comprador pregunta un detalle físico, de estado, medidas, piezas o accesorios concretos "
        "(como si incluye monedas, cables, caja, medidas exactas, etc.) que NO está seguro en la descripción y requiere que el vendedor lo revise en casa.\n"
        "3. 'escalate': Si es una oferta/regateo fuerte fuera de margen, queja, petición de pago externo sospechoso, conversación ambigua o cualquier cosa delicada.\n\n"
        "Devuelve EXCLUSIVAMENTE un JSON con:\n"
        "- decision: 'reply' | 'check_and_confirm' | 'escalate'\n"
        "- reply_text: texto corto, natural y cercano en español de España (1-2 frases, sin comillas). "
        "Para 'check_and_confirm', di algo natural como '¡Hola! Déjame que lo mire bien en casa y te confirmo enseguida 😊'. "
        "Para 'escalate', deja cadena vacía.\n"
        "- suggested_reply: SIEMPRE rellena este campo con la mejor respuesta sugerida en español (1-2 frases) lista para que el vendedor la envíe o edite si se escala o queda pendiente.\n"
        "- summary: resumen de 1 frase en español de qué pregunta el comprador.\n"
    )
    payload, _ = _call_gemini_sync([{"text": prompt}], expect_json=True)
    if payload.get("ok") and isinstance(payload.get("result"), dict):
        return payload["result"]
    return {"decision": "escalate", "reply_text": "", "suggested_reply": "", "summary": payload.get("error", "Error IA")}


def _poll_once_sync(force_check: bool = False) -> dict[str, Any]:
    auto_on = _auto_reply_enabled() and _ai_active()
    webpush_subs = len((_load_or_create_webpush().get("subscriptions") or [])) if _WEBPUSH_LIB_OK else 0
    alexa_on = bool(_alexa_service() and SUPERVISOR_TOKEN)
    ha_notify_on = bool(_notify_service() and SUPERVISOR_TOKEN)
    notify_on = webpush_subs > 0 or alexa_on or ha_notify_on
    if not auto_on and not notify_on and not force_check:
        return {"ok": True, "checked": 0, "actions": []}
    info = session_info()
    if not info.get("logged_in"):
        return {"ok": False, "error": "Sin sesión de Wallapop"}

    st = _load_autoreply_state()
    processed = set(st.get("processed_ids") or [])
    initialized = bool(st.get("initialized"))
    actions: list[dict[str, Any]] = []

    try:
        client = _get_client()
        resp = client.inbox()
        if not resp.ok or not isinstance(resp.data, dict):
            return {"ok": False, "error": resp.error_reason or f"HTTP {resp.status}"}
        convs = resp.data.get("conversations", [])

        # First run seeds existing messages so we never spam old chats
        if not initialized:
            for c in convs[:30]:
                msgs = (c.get("messages") or {}).get("messages") or []
                if msgs and msgs[0].get("id"):
                    processed.add(str(msgs[0]["id"]))
            st["initialized"] = True
            st["processed_ids"] = list(processed)
            _save_autoreply_state(st)
            return {"ok": True, "checked": len(convs[:30]), "seeded": True, "actions": []}

        uncertain_mode = _auto_reply_uncertain_mode()

        for c in convs[:20]:
            msgs = (c.get("messages") or {}).get("messages") or []
            if not msgs:
                continue
            last = msgs[0]
            mid = str(last.get("id") or "")
            if not mid or mid in processed:
                continue
            processed.add(mid)

            # Detect new sales (system delivery messages)
            msg_text = str(last.get("text") or "").strip()
            msg_type = str(last.get("type") or "text")
            item = c.get("item") or {}
            conv_id = str(c.get("hash") or "")
            buyer = (c.get("with_user") or {}).get("name", "Comprador")
            item_title = item.get("title", "Artículo")
            item_price = (item.get("price") or {}).get("amount", "")

            if msg_type != "text" and ("has hecho una venta" in msg_text.lower() or "nueva venta" in msg_text.lower()):
                if notify_on:
                    _notify_all_sync(
                        f"🎉 ¡Nueva venta! · {item_title}",
                        f"{buyer} ha comprado {item_title} ({item_price} €).",
                        alexa_text=f"Enhorabuena. Has hecho una nueva venta en Wallapop de {item_title} por {item_price} euros.",
                        conv_id=conv_id,
                        is_sale=True,
                        badge_count=1,
                    )
                continue

            # If our own message arrived (e.g. replied from Wallapop mobile app), mark chat read so PC won't show stale pushes
            if last.get("from_self", False):
                if conv_id:
                    _mark_chat_read(conv_id, "self_replied")
                continue

            if msg_type != "text":
                continue

            if not item.get("is_mine") or item.get("status") not in ("published", "reserved"):
                continue

            incoming_text = msg_text

            # Check per-chat AI mute & automatic WhatsApp handoff protection
            chat_flags = _load_chat_flags()
            ai_muted, mute_reason = _chat_ai_mute_status(conv_id, msgs, chat_flags)
            if not ai_muted and auto_on and _ai_active():
                # Double-check full recent thread in case WhatsApp number was sent a few messages earlier
                try:
                    th_resp = client.conversation_thread(conv_id)
                    if th_resp.ok:
                        th_raw = th_resp.data.get("messages", []) if isinstance(th_resp.data, dict) else th_resp.data
                        if isinstance(th_raw, dict):
                            th_raw = th_raw.get("messages", [])
                        if _has_whatsapp_handoff(th_raw):
                            ai_muted, mute_reason = True, "whatsapp"
                except Exception:
                    pass
            if ai_muted and mute_reason == "whatsapp" and not (chat_flags.get(conv_id) or {}).get("ai_muted"):
                _set_chat_ai_mute(conv_id, True, "whatsapp")

            if ai_muted:
                if notify_on:
                    tag_lbl = "WhatsApp" if mute_reason == "whatsapp" else ("Descartado" if mute_reason == "discarded" else "IA pausada")
                    _notify_all_sync(
                        f"💬 Wallapop ({tag_lbl}) · {buyer}",
                        f"{item_title}: {incoming_text[:140]}",
                        alexa_text=f"Nuevo mensaje en Wallapop de {buyer} sobre {item_title}.",
                        conv_id=conv_id,
                        is_sale=False,
                        badge_count=1,
                        msg_id=mid,
                    )
                continue

            if auto_on and _ai_active():
                item_desc = ""
                try:
                    it_obj = client.item(str(item.get("hash") or ""), authed=False)
                    item_desc = getattr(it_obj, "description", "") or ""
                except Exception:
                    pass

                ordered_msgs = list(reversed(msgs[:8]))
                dec = _decide_auto_reply_sync(item_title, item_price, item_desc, buyer, ordered_msgs)
                decision = str(dec.get("decision") or "escalate").strip().lower()
                reply_text = str(dec.get("reply_text") or "").strip()
                suggested_reply = str(dec.get("suggested_reply") or "").strip()
                summary = str(dec.get("summary") or incoming_text[:100]).strip()
                sent_text = ""

                if decision == "reply" and reply_text:
                    r = client.reply_to_conversation(conv_id, reply_text)
                    if r.ok:
                        sent_text = reply_text
                        st.setdefault("drafts", {}).pop(conv_id, None)
                        _mark_chat_read(conv_id, mid)
                        if notify_on:
                            _notify_all_sync(
                                f"🤖 IA respondió a {buyer}",
                                f"{item_title}: «{reply_text[:120]}»",
                                alexa_text=f"Wallapop. La IA ha respondido a {buyer} sobre {item_title}.",
                                conv_id=conv_id,
                                is_sale=False,
                                msg_id=mid,
                            )
                elif decision == "check_and_confirm":
                    if uncertain_mode == "check_and_confirm" and reply_text:
                        r = client.reply_to_conversation(conv_id, reply_text)
                        if r.ok:
                            sent_text = reply_text
                    if suggested_reply:
                        st.setdefault("drafts", {})[conv_id] = {
                            "text": suggested_reply,
                            "summary": summary,
                            "ts": int(time.time() * 1000),
                        }
                    if notify_on:
                        _notify_all_sync(
                            f"⚠️ Pendiente de confirmar · {buyer}",
                            f"{item_title}: {summary[:140]}",
                            alexa_text=f"Atención en Wallapop. {buyer} pregunta algo sobre {item_title} que tienes que confirmar.",
                            conv_id=conv_id,
                            is_sale=False,
                            badge_count=1,
                            msg_id=mid,
                        )
                else:
                    if suggested_reply:
                        st.setdefault("drafts", {})[conv_id] = {
                            "text": suggested_reply,
                            "summary": summary,
                            "ts": int(time.time() * 1000),
                        }
                    if notify_on:
                        _notify_all_sync(
                            f"💬 Wallapop (requiere tu respuesta) · {buyer}",
                            f"{item_title}: {incoming_text[:140]}",
                            alexa_text=f"Tienes un mensaje importante de {buyer} en Wallapop sobre {item_title}.",
                            conv_id=conv_id,
                            is_sale=False,
                            badge_count=1,
                            msg_id=mid,
                        )

                entry = {
                    "ts": int(time.time() * 1000),
                    "buyer": buyer,
                    "item": item_title,
                    "incoming": incoming_text[:140],
                    "decision": decision,
                    "reply_sent": sent_text,
                    "summary": summary,
                }
                st["logs"].insert(0, entry)
                actions.append(entry)
            elif notify_on:
                _notify_all_sync(
                    f"💬 Wallapop · {buyer}",
                    f"{item_title}: {incoming_text[:140]}",
                    alexa_text=f"Nuevo mensaje en Wallapop de {buyer} sobre {item_title}.",
                    conv_id=conv_id,
                    is_sale=False,
                    badge_count=1,
                    msg_id=mid,
                )

        st["processed_ids"] = list(processed)
        _save_autoreply_state(st)
        return {"ok": True, "checked": len(convs[:20]), "actions": actions}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


# --- Scheduled Publishes ---

def _load_scheduled_jobs() -> list[dict[str, Any]]:
    try:
        if SCHEDULED_INDEX_PATH.exists():
            return json.loads(SCHEDULED_INDEX_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return []


def _save_scheduled_jobs(jobs: list[dict[str, Any]]) -> None:
    SCHEDULED_DIR.mkdir(parents=True, exist_ok=True)
    SCHEDULED_INDEX_PATH.write_text(json.dumps(jobs, indent=2, ensure_ascii=False), encoding="utf-8")


def _execute_scheduled_job_sync(job: dict[str, Any]) -> tuple[bool, str]:
    tmp_dir: Path | None = None
    try:
        # Support lazy cloning from another profile (scheduled hourly cloner)
        clone_src_pid = str(job.get("clone_source_profile_id") or "").strip()
        clone_item_id = str(job.get("clone_source_item_id") or "").strip()
        title = str(job.get("title", ""))[:50]
        price_val = float(job.get("price", 0))
        category_leaf_id = str(job.get("category_leaf_id", "10088"))
        condition = str(job.get("condition", "good")) or "good"
        description = str(job.get("description", ""))[:640]
        max_weight_kg = int(job.get("max_weight_kg", 1))
        shipping_allowed = bool(job.get("shipping_allowed", True))

        photo_paths = [p for p in (job.get("photo_paths") or []) if Path(p).exists()]
        if not photo_paths and clone_src_pid and clone_item_id:
            src_client = _get_client(clone_src_pid)
            it = src_client.item(clone_item_id, authed=True)
            title = (title or str(getattr(it, "title", "") or ""))[:50]
            description = (description or str(getattr(it, "description", "") or ""))[:640]
            if not price_val:
                price_val = float(getattr(it, "price", 0) or 0)
            cat_from_it = getattr(it, "category", None) or getattr(it, "category_id", None)
            if cat_from_it:
                category_leaf_id = str(cat_from_it)
            cond_from_it = getattr(it, "condition", None)
            if cond_from_it:
                condition = str(cond_from_it)
            shipping_allowed = bool(getattr(it, "shippable", True))

            img_urls: list[str] = []
            for img in (getattr(it, "images", None) or [])[:10]:
                if isinstance(img, str) and img.startswith("http"):
                    img_urls.append(img)
                elif isinstance(img, dict):
                    urls_dict = img.get("urls") if isinstance(img.get("urls"), dict) else img
                    u = urls_dict.get("original") or urls_dict.get("xlarge") or urls_dict.get("large") or urls_dict.get("medium") or ""
                    if u:
                        img_urls.append(str(u))
            if not img_urls:
                return False, "El anuncio origen no tiene fotos descargables."
            tmp_dir = Path(tempfile.mkdtemp(prefix="wp_clone_"))
            for idx, u in enumerate(img_urls):
                req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=20) as resp:
                    raw_img = resp.read()
                if raw_img:
                    dest = tmp_dir / f"clone_{idx}.jpg"
                    dest.write_bytes(raw_img)
                    photo_paths.append(str(dest))

        if not photo_paths:
            return False, "No se encontraron las fotos guardadas del anuncio."

        target_pids = job.get("target_profiles") or []
        if isinstance(target_pids, str):
            target_pids = [p["id"] for p in _active_profiles()] if target_pids == "all" else [x.strip() for x in target_pids.split(",") if x.strip()]
        if not target_pids:
            target_pids = [str(job.get("target_profile_id") or "primary")]

        ok_count = 0
        errs: list[str] = []
        for pid in target_pids:
            try:
                client = _get_client(pid)
                resp = client.publish(
                    photo_paths=photo_paths,
                    title=title,
                    price=price_val,
                    category_leaf_id=category_leaf_id,
                    condition=condition,
                    description=description,
                    max_weight_kg=max_weight_kg,
                    shipping_allowed=shipping_allowed,
                )
                if resp.ok:
                    ok_count += 1
                else:
                    errs.append(f"{pid}: {resp.error_reason or f'HTTP {resp.status}'}")
            except Exception as exc:
                errs.append(f"{pid}: {exc}")

        if ok_count > 0:
            _invalidate_items_cache()
            msg = f"Publicado en {ok_count}/{len(target_pids)} perfil(es)"
            if errs:
                msg += f" (avisos: {'; '.join(errs)[:120]})"
            return True, msg
        return False, "; ".join(errs)[:200] or "Error publicando"
    except Exception as exc:
        return False, str(exc)
    finally:
        if tmp_dir:
            shutil.rmtree(tmp_dir, ignore_errors=True)


def _check_scheduled_jobs_sync() -> None:
    jobs = _load_scheduled_jobs()
    if not jobs:
        return
    now_ts = time.time()
    changed = False
    for job in jobs:
        if job.get("status") != "pending":
            continue
        if float(job.get("publish_at_ts") or 0) <= now_ts:
            ok, msg = _execute_scheduled_job_sync(job)
            job["status"] = "published" if ok else "failed"
            job["result_message"] = msg
            job["executed_at"] = int(time.time() * 1000)
            changed = True
            if ok:
                shutil.rmtree(SCHEDULED_DIR / job["id"], ignore_errors=True)
            else:
                _notify_all_sync(
                    "⚠️ Error en publicación programada",
                    f"{job.get('title', 'Artículo')}: {msg[:120]}",
                )
    if changed:
        _save_scheduled_jobs(jobs[-120:])


def _build_weekly_summary_sync() -> tuple[str, str]:
    data = _load_orders_3d()
    rates = data["rates"]
    enriched = [_compute_order_metrics(o, rates) for o in data["orders"]]
    week_ago_ms = int((time.time() - 7 * 86400) * 1000)

    deliv_week = [
        o for o in enriched
        if o.get("status") == "delivered" and int(o.get("updated_at") or o.get("created_at") or 0) >= week_ago_ms
    ]
    profit_week = round(sum(o["profit"] for o in deliv_week), 2)
    unpaid_total = round(
        sum(float(o.get("price") or 0) for o in enriched if o.get("status") != "cancelled" and not o.get("paid", False)),
        2,
    )
    in_prog = sum(1 for o in enriched if o.get("status") in ("queued", "printing", "ready_to_ship", "shipped", "in_progress"))
    ar_logs = _load_autoreply_state().get("logs") or []
    ai_week = sum(1 for l in ar_logs if int(l.get("ts") or 0) >= week_ago_ms and l.get("reply_sent"))

    wp_ongoing_count = 0
    wp_ongoing_eur = 0.0
    for prof in _active_profiles():
        try:
            client = _get_client(prof["id"])
            r_on = client.selling("ongoing")
            if r_on.ok:
                ongoing = _parse_rich_sdui_sales(r_on.data, prof["id"], prof.get("name") or prof["id"])
                wp_ongoing_count += len(ongoing)
                for s in ongoing:
                    try:
                        p_str = str(s.get("price") or "0").replace("€", "").replace(",", ".").strip()
                        wp_ongoing_eur += float(re.sub(r"[^0-9.]", "", p_str) or 0)
                    except Exception:
                        pass
        except Exception:
            continue

    title = "📊 Resumen semanal · SBFORMA"
    parts = [
        f"Entregados: {len(deliv_week)} (+{profit_week:.2f} € beneficio)",
        f"Ventas en curso: {wp_ongoing_count} ({wp_ongoing_eur:.2f} €)" if wp_ongoing_count else f"En curso: {in_prog}",
    ]
    if wp_ongoing_count and in_prog:
        parts.append(f"Pedidos 3D en curso: {in_prog}")
    if unpaid_total > 0:
        parts.append(f"Sin cobrar: {unpaid_total:.2f} €")
    parts.append(f"Chats IA: {ai_week}")
    body = " · ".join(parts)
    return title, body


def _parse_created_at_ms(raw_val: Any) -> tuple[int, int | None]:
    if not raw_val:
        return 0, None
    try:
        if isinstance(raw_val, (int, float)):
            ms = int(raw_val if raw_val > 1e11 else raw_val * 1000)
        else:
            s = str(raw_val).strip()
            if s.isdigit():
                v = int(s)
                ms = v if v > 1e11 else v * 1000
            else:
                dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
                ms = int(dt.timestamp() * 1000)
        age_days = max(0, int((time.time() * 1000 - ms) // 86400000))
        return ms, age_days
    except Exception:
        return 0, None


REPUBLISH_STATE_PATH = DATA_DIR / "republish_state.json"


def _auto_republish_cfg() -> dict[str, Any]:
    s = _load_settings()
    days = int(s.get("auto_republish_days") or 20)
    per_day = int(s.get("auto_republish_per_day") or 1)
    return {
        "enabled": bool(s.get("auto_republish_enabled", False)),
        "days": max(5, min(90, days)),
        "per_day": 2 if per_day >= 2 else 1,
        "use_ai": bool(s.get("auto_republish_use_ai", True)),
    }


def _load_republish_state() -> dict[str, Any]:
    if REPUBLISH_STATE_PATH.exists():
        try:
            d = json.loads(REPUBLISH_STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    return {"date": "", "slots_done": [], "logs": []}


def _save_republish_state(st: dict[str, Any]) -> None:
    st["logs"] = (st.get("logs") or [])[:25]
    REPUBLISH_STATE_PATH.write_text(json.dumps(st, indent=2, ensure_ascii=False), encoding="utf-8")


def _republish_item_sync(
    item_id: str,
    title_override: str | None = None,
    desc_override: str | None = None,
    price_override: Any = None,
    use_ai: bool = False,
) -> tuple[dict[str, Any], int]:
    tmp_dir = Path(tempfile.mkdtemp(prefix="wp_repub_"))
    try:
        client = _get_client()
        it = client.item(item_id, authed=True)
        title = str(title_override if title_override not in (None, "") else (getattr(it, "title", "") or "")).strip()[:50]
        description = str(desc_override if desc_override is not None else (getattr(it, "description", "") or "")).strip()
        price_val = float(price_override if price_override not in (None, "") else (getattr(it, "price", 0) or 0))
        cat_id = str(getattr(it, "category", None) or getattr(it, "category_id", None) or "10088")
        condition = str(getattr(it, "condition", None) or "good") or "good"
        shipping_allowed = bool(getattr(it, "shippable", True))

        ai_improved = False
        if use_ai and _ai_active():
            prompt = (
                "Optimiza el SEO y el atractivo comercial de este anuncio de Wallapop España para resubirlo arriba del todo y multiplicar visitas y ventas.\n"
                "REGLAS SEO WALLAPOP:\n"
                "- Pon las palabras clave que realmente buscan los compradores al principio del título (MÁXIMO 48 caracteres).\n"
                "- Usa estructura limpia con saltos de línea e iconos con buen gusto (✨, ✅, 📦, 💬), sin inventar datos falsos.\n"
                "- Incluye sinónimos naturales de búsqueda en la descripción, un cierre cercano indicando envío rápido o recogida en mano y una última línea con 5 a 8 #hashtags relevantes en español (ej. #impresion3d #organizador #hogar #regalo).\n"
                "Devuelve EXCLUSIVAMENTE JSON con:\n"
                "- title: título SEO optimizado en español (MÁXIMO 48 caracteres)\n"
                "- description: descripción mejorada y persuasiva en español incluyendo los #hashtags al final (MÁXIMO 580 caracteres en total)\n\n"
                f"Título actual: {title}\n"
                f"Precio actual: {price_val} €\n"
                f"Descripción actual: {description}\n"
            )
            ai_res, _ = _call_gemini_sync([{"text": prompt}], True)
            if ai_res.get("ok") and isinstance(ai_res.get("result"), dict):
                r = ai_res["result"]
                if r.get("title"):
                    title = str(r["title"]).strip()[:50]
                if r.get("description"):
                    description = str(r["description"]).strip()
                ai_improved = True

        img_urls: list[str] = []
        for img in (getattr(it, "images", None) or [])[:10]:
            if isinstance(img, str) and img.startswith("http"):
                img_urls.append(img)
            elif isinstance(img, dict):
                urls_dict = img.get("urls") if isinstance(img.get("urls"), dict) else img
                u = (
                    urls_dict.get("original")
                    or urls_dict.get("xlarge")
                    or urls_dict.get("large")
                    or urls_dict.get("medium")
                    or ""
                )
                if u:
                    img_urls.append(str(u))

        if not img_urls:
            return {"ok": False, "error": "No se encontraron fotos en el anuncio original."}, 400

        photo_paths: list[str] = []
        for idx, u in enumerate(img_urls):
            req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw_img = resp.read()
            if raw_img:
                dest = tmp_dir / f"repub_{idx}.jpg"
                dest.write_bytes(raw_img)
                photo_paths.append(str(dest))

        if not photo_paths:
            return {"ok": False, "error": "No se pudieron descargar las fotos para resubir."}, 400

        pub_resp = client.publish(
            photo_paths=photo_paths,
            title=title[:50],
            price=price_val,
            category_leaf_id=cat_id,
            condition=condition,
            description=description[:640],
            max_weight_kg=1,
            shipping_allowed=shipping_allowed,
        )
        if not pub_resp.ok:
            return {
                "ok": False,
                "error": f"No se pudo crear el anuncio nuevo (el antiguo NO se ha borrado): {pub_resp.error_reason or pub_resp.status}",
            }, 400

        _invalidate_items_cache(item_id)
        del_resp = client.delete_item(item_id)
        return {
            "ok": True,
            "title": title,
            "ai_improved": ai_improved,
            "old_deleted": bool(del_resp.ok),
            "message": (
                "¡Anuncio mejorado con IA y resubido arriba! 🚀✨"
                if ai_improved and del_resp.ok
                else "¡Anuncio resubido arriba del todo! 🚀"
                if del_resp.ok
                else "Anuncio nuevo publicado (borra el antiguo manualmente si sigue apareciendo)."
            ),
        }, 200
    except Exception as exc:
        return {"ok": False, "error": f"Error resubiendo anuncio: {exc}"}, 500
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _run_auto_republish_once_sync(force: bool = False) -> dict[str, Any]:
    cfg = _auto_republish_cfg()
    if not force and not cfg["enabled"]:
        return {"ok": True, "skipped": True}
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    st = _load_republish_state()
    if st.get("date") != today:
        st["date"] = today
        st["slots_done"] = []

    slot = "manual"
    if not force:
        slots_cfg = [(13, 0, "13"), (19, 30, "19")] if cfg["per_day"] >= 2 else [(19, 30, "19")]
        due_slot = None
        for h, m, sid in slots_cfg:
            if sid not in st["slots_done"] and (now.hour > h or (now.hour == h and now.minute >= m)):
                due_slot = sid
                break
        if not due_slot:
            return {"ok": True, "skipped": True}
        slot = due_slot

    try:
        client = _get_client()
        user_hash = _extract_user_hash(client)
        if not user_hash:
            return {"ok": False, "error": "Sin sesión de Wallapop"}
        raw_items = client.seller_items(user_hash, pages=3, max_items=100)
        candidates = []
        for it in raw_items:
            if getattr(it, "sold", False) or getattr(it, "reserved", False):
                continue
            ms, age_days = _parse_created_at_ms(getattr(it, "created_at", ""))
            if age_days is None:
                m = _fetch_item_metrics_sync(client, str(getattr(it, "id", None) or getattr(it, "item_id", "")))
                ms, age_days = m.get("created_at_ms", 0), m.get("age_days")
            if age_days is not None and age_days >= cfg["days"]:
                candidates.append((age_days, ms, it))
        if not candidates:
            if not force:
                st["slots_done"].append(slot)
                _save_republish_state(st)
            return {"ok": True, "republished": False, "message": f"No hay anuncios activos con más de {cfg['days']} días."}

        # Pick the oldest listing
        candidates.sort(key=lambda x: (-x[0], x[1]))
        age_days, _, target = candidates[0]
        tid = str(getattr(target, "id", None) or getattr(target, "item_id", ""))
        orig_title = str(getattr(target, "title", "") or "")

        res, _ = _republish_item_sync(tid, use_ai=cfg["use_ai"])
        if not force:
            st["slots_done"].append(slot)
        st.setdefault("logs", []).insert(
            0,
            {
                "ts": int(time.time() * 1000),
                "title": res.get("title") or orig_title,
                "age_days": age_days,
                "ok": bool(res.get("ok")),
                "ai_improved": bool(res.get("ai_improved")),
                "message": res.get("message") or res.get("error") or "",
            },
        )
        _save_republish_state(st)
        return res
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _check_weekly_summary_sync() -> None:
    if not _weekly_summary_enabled():
        return
    now = datetime.now()
    # Sunday (weekday == 6) at 21:00 or later
    if now.weekday() != 6 or now.hour < 21:
        return
    iso_week = f"{now.isocalendar().year}-W{now.isocalendar().week:02d}"
    st = _load_settings()
    if st.get("last_weekly_summary_week") == iso_week:
        return
    title, body = _build_weekly_summary_sync()
    _notify_all_sync(title, body)
    _save_settings({"last_weekly_summary_week": iso_week})


def _fetch_uptime_monitors_sync() -> list[dict[str, Any]]:
    """Reads all Uptime Kuma monitors automatically from Home Assistant Supervisor API."""
    if not SUPERVISOR_TOKEN:
        return []
    try:
        r = httpx.get(
            "http://supervisor/core/api/states",
            headers={"Authorization": f"Bearer {SUPERVISOR_TOKEN}"},
            timeout=6.0,
        )
        if r.status_code != 200:
            return []
        states = r.json()
        if not isinstance(states, list):
            return []
    except Exception:
        return []

    by_id = {str(s.get("entity_id") or ""): s for s in states if isinstance(s, dict)}
    monitors: list[dict[str, Any]] = []
    for eid, st in by_id.items():
        if not eid.startswith("sensor."):
            continue
        attrs = st.get("attributes") or {}
        opts = attrs.get("options")
        if not isinstance(opts, list):
            continue
        opt_set = {str(o).lower() for o in opts}
        if not {"up", "down", "maintenance"}.issubset(opt_set):
            continue

        prefix = eid
        for suffix in ("_estado", "_status"):
            if prefix.endswith(suffix):
                prefix = prefix[: -len(suffix)]
                break

        friendly = str(attrs.get("friendly_name") or eid).strip()
        for tail in (" Estado", " estado", " Status", " status"):
            if friendly.endswith(tail):
                friendly = friendly[: -len(tail)].strip()
                break

        def _sibling_val(*suffixes: str) -> str:
            for suf in suffixes:
                s = by_id.get(prefix + suf)
                if s is not None:
                    v = str(s.get("state") or "").strip()
                    if v and v not in ("unknown", "unavailable", "None"):
                        return v
            return ""

        resp_raw = _sibling_val("_tiempo_de_respuesta", "_response_time")
        cert_raw = _sibling_val("_caducidad_del_certificado", "_certificate_expiry")
        url_val = _sibling_val("_url_monitorizada", "_monitored_url")
        try:
            resp_ms = int(round(float(resp_raw))) if resp_raw else None
        except Exception:
            resp_ms = None
        try:
            cert_days = int(round(float(cert_raw))) if cert_raw else None
        except Exception:
            cert_days = None

        raw_state = str(st.get("state") or "unknown").lower()
        monitors.append(
            {
                "id": eid,
                "name": friendly,
                "status": raw_state,
                "response_ms": resp_ms,
                "cert_days": cert_days,
                "url": url_val,
                "last_changed": st.get("last_changed") or "",
            }
        )

    monitors.sort(key=lambda m: (0 if m["status"] == "down" else 1, m["name"].lower()))
    return monitors


def _check_uptime_alerts_sync() -> None:
    monitors = _fetch_uptime_monitors_sync()
    if not monitors:
        return
    state_path = DATA_DIR / "uptime_state.json"
    prev: dict[str, str] = {}
    try:
        if state_path.exists():
            prev = json.loads(state_path.read_text(encoding="utf-8")).get("statuses") or {}
    except Exception:
        prev = {}

    curr: dict[str, str] = {}
    for m in monitors:
        mid = m["id"]
        st = m["status"]
        curr[mid] = st
        old = prev.get(mid)
        if not old or old == st:
            continue
        if st == "down":
            _notify_all_sync(
                f"🔴 ¡Web caída! {m['name']}",
                f"{m['name']} ha dejado de responder. Revisa Uptime Kuma.",
                alexa_text=f"Atención, la web {m['name']} se ha caído.",
            )
        elif old == "down" and st == "up":
            ms_txt = f" ({m['response_ms']} ms)" if m.get("response_ms") is not None else ""
            _notify_all_sync(
                f"🟢 Web recuperada: {m['name']}",
                f"{m['name']} vuelve a estar online{ms_txt}.",
            )

    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps({"statuses": curr}, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


_HA_STATES_CACHE: tuple[float, list[dict[str, Any]]] = (0.0, [])
_AMS_SUMMARY_CACHE: tuple[float, str] = (0.0, "")


def _fetch_ha_states_sync(max_age: float = 10.0) -> list[dict[str, Any]]:
    global _HA_STATES_CACHE
    if not SUPERVISOR_TOKEN:
        return []
    now = time.time()
    if _HA_STATES_CACHE[1] and (now - _HA_STATES_CACHE[0]) < max_age:
        return _HA_STATES_CACHE[1]
    try:
        req = urllib.request.Request(
            "http://supervisor/core/api/states",
            headers={"Authorization": f"Bearer {SUPERVISOR_TOKEN}"},
        )
        with urllib.request.urlopen(req, timeout=8) as r:
            if r.status == 200:
                states = json.loads(r.read().decode("utf-8"))
                if isinstance(states, list):
                    _HA_STATES_CACHE = (now, states)
                    return states
    except Exception:
        pass
    return _HA_STATES_CACHE[1] if _HA_STATES_CACHE[1] else []


def _fetch_bambu_status_sync(max_age: float = 10.0) -> dict[str, Any]:
    states = _fetch_ha_states_sync(max_age=max_age)
    if not states:
        return {"available": False}
    by_id = {str(s.get("entity_id") or ""): s for s in states if isinstance(s, dict)}

    prefix = ""
    for eid in by_id:
        if eid.startswith("sensor.") and (eid.endswith("_progreso_de_la_impresion") or eid.endswith("_print_progress")):
            prefix = eid.split(".", 1)[1]
            for suf in ("_progreso_de_la_impresion", "_print_progress"):
                if prefix.endswith(suf):
                    prefix = prefix[: -len(suf)]
                    break
            break
    if not prefix:
        return {"available": False}

    def _get(dom: str, *sufs: str) -> dict[str, Any] | None:
        for suf in sufs:
            st = by_id.get(f"{dom}.{prefix}_{suf}")
            if st is not None:
                return st
        return None

    def _val(dom: str, *sufs: str, default: str = "") -> str:
        st = _get(dom, *sufs)
        if not st:
            return default
        v = str(st.get("state") or "").strip()
        return default if v in ("unknown", "unavailable", "None", "") else v

    def _num(dom: str, *sufs: str) -> float | None:
        v = _val(dom, *sufs)
        try:
            return round(float(v), 2) if v != "" else None
        except Exception:
            return None

    trays: list[dict[str, Any]] = []
    for slot in range(1, 5):
        st = _get("sensor", f"ams_1_bandeja_{slot}", f"ams_1_tray_{slot}")
        if not st:
            continue
        attrs = st.get("attributes") or {}
        raw_col = str(attrs.get("color") or "").strip()
        hex_col = f"#{raw_col.lstrip('#')[:6]}" if len(raw_col.lstrip("#")) >= 6 else "#4b5563"
        empty = bool(attrs.get("empty", False)) or str(st.get("state") or "").lower() == "empty"
        trays.append(
            {
                "slot": slot,
                "name": str(attrs.get("name") or st.get("state") or "Vacía"),
                "type": str(attrs.get("type") or ""),
                "color": hex_col,
                "color_name": str(attrs.get("color_name") or ""),
                "active": bool(attrs.get("active", False) or attrs.get("in_extruder", False)),
                "empty": empty,
                "remain": attrs.get("remain"),
            }
        )

    cover_eid = f"image.{prefix}_imagen_de_portada" if f"image.{prefix}_imagen_de_portada" in by_id else ""
    cam_eid = f"camera.{prefix}_camara" if f"camera.{prefix}_camara" in by_id else ""
    if not cam_eid and f"camera.{prefix}_camera" in by_id:
        cam_eid = f"camera.{prefix}_camera"

    elapsed_h = _num("sensor", "imprimir_tiempo_transcurrido", "elapsed_time") or 0.0
    rem_h = _num("sensor", "tiempo_restante", "remaining_time") or 0.0
    prog = _num("sensor", "progreso_de_la_impresion", "print_progress")

    return {
        "available": True,
        "prefix": prefix,
        "name": _val("sensor", "nombre_de_la_impresora", "printer_name", default="Bambulina A1"),
        "online": _val("binary_sensor", "en_linea", "online", default="off") == "on",
        "state": _val("sensor", "estado_actual", "current_stage", default="idle").lower(),
        "print_status": _val("sensor", "estado_de_la_impresion", "print_status", default="idle").lower(),
        "task_name": _val("sensor", "nombre_de_la_tarea", "task_name", default=""),
        "progress": int(round(prog)) if prog is not None else 0,
        "layer_current": int(round(_num("sensor", "capa_actual", "current_layer") or 0)),
        "layer_total": int(round(_num("sensor", "cantidad_total_de_capas", "total_layer_count") or 0)),
        "weight_g": _num("sensor", "peso_de_la_impresion", "print_weight") or 0.0,
        "elapsed_h": round(elapsed_h, 2),
        "remaining_h": round(rem_h, 2),
        "total_hours": round(elapsed_h + rem_h, 2),
        "finish_time": _val("sensor", "tiempo_de_finalizacion", "end_time", default=""),
        "nozzle_temp": _num("sensor", "temperatura_de_la_boquilla", "nozzle_temperature"),
        "bed_temp": _num("sensor", "temperatura_de_la_cama", "bed_temperature"),
        "print_error": _val("binary_sensor", "error_de_la_impresion", "print_error", default="off") == "on",
        "hms_error": _val("binary_sensor", "errores_hms", "hms_errors", default="off") == "on",
        "ams_trays": trays,
        "cover_entity": cover_eid,
        "camera_entity": cam_eid,
    }


def _bambu_ams_colors_summary_sync() -> str:
    global _AMS_SUMMARY_CACHE
    now = time.time()
    if _AMS_SUMMARY_CACHE[1] and (now - _AMS_SUMMARY_CACHE[0]) < 300:
        return _AMS_SUMMARY_CACHE[1]
    try:
        b = _fetch_bambu_status_sync(max_age=60.0)
        trays = b.get("ams_trays") or []
        parts = []
        for t in trays:
            if t.get("empty"):
                continue
            cname = t.get("color_name") or ""
            mat = t.get("name") or t.get("type") or "PLA"
            parts.append(f"Bandeja {t['slot']}: {mat}" + (f" ({cname})" if cname else ""))
        summary = ", ".join(parts)
        _AMS_SUMMARY_CACHE = (now, summary)
        return summary
    except Exception:
        return ""


def _filament_stock_colors_summary_sync() -> str:
    try:
        data = _load_orders_3d()
        expenses = data.get("expenses") or []
        seen: list[str] = []
        for e in expenses:
            in_stock = e.get("in_stock")
            color = str(e.get("color") or "").strip()
            code = str(e.get("bambu_code") or "").strip()
            title = str(e.get("title") or "").strip()
            if in_stock is False:
                continue
            if not color and not code:
                # Si es una bobina escaneada/guardada con PLA/PETG/TPU/ABS en el título
                if any(k in title.upper() for k in ("PLA", "PETG", "TPU", "ABS", "ASA")):
                    color = title
            if not color:
                continue
            label = f"{color} ({code})" if code and code not in color else color
            if label not in seen:
                seen.append(label)
        return ", ".join(seen[:20])
    except Exception:
        return ""


def _run_cold_followup_once_sync() -> int:
    st_cfg = _load_settings()
    if not st_cfg.get("cold_followup_enabled", False) or not _ai_active():
        return 0
    now_dt = datetime.now()
    if not (10 <= now_dt.hour < 21 or (now_dt.hour == 21 and now_dt.minute < 30)):
        return 0
    hours = max(12, min(72, int(st_cfg.get("cold_followup_hours") or 24)))
    min_age_ms = hours * 3600 * 1000
    max_age_ms = 72 * 3600 * 1000
    now_ms = int(time.time() * 1000)

    ar_st = _load_autoreply_state()
    done_convs = set(ar_st.get("followed_up_convs") or [])
    dismissed_set = set(_dismissed_cold())
    chat_flags = _load_chat_flags()
    sent_count = 0

    for prof in _active_profiles():
        pid = prof.get("id", "primary")
        try:
            client = _get_client(pid)
            resp = client.inbox()
            if not resp.ok or not isinstance(resp.data, dict):
                continue
            convs = resp.data.get("conversations", [])
            for c in convs[:25]:
                conv_id = str(c.get("hash") or "")
                if not conv_id or conv_id in done_convs or conv_id in dismissed_set:
                    continue
                item = c.get("item") or {}
                if not item.get("is_mine") or item.get("status") != "published":
                    continue
                msgs = (c.get("messages") or {}).get("messages") or []
                if not msgs:
                    continue
                ai_muted, _ = _chat_ai_mute_status(conv_id, msgs, chat_flags)
                if ai_muted:
                    done_convs.add(conv_id)
                    ar_st.setdefault("followed_up_convs", []).append(conv_id)
                    continue
                last = msgs[0]
                if str(last.get("type") or "text") != "text":
                    continue
                last_ts = int(last.get("timestamp") or 0)
                if not last_ts:
                    continue
                age_ms = now_ms - last_ts
                if age_ms < min_age_ms or age_ms > max_age_ms:
                    continue

                # Check full thread for WhatsApp handoff before sending any 24h follow-up
                try:
                    th_resp = client.conversation_thread(conv_id)
                    if th_resp.ok:
                        th_raw = th_resp.data.get("messages", []) if isinstance(th_resp.data, dict) else th_resp.data
                        if isinstance(th_raw, dict):
                            th_raw = th_raw.get("messages", [])
                        th_muted, th_reason = _chat_ai_mute_status(conv_id, th_raw, chat_flags)
                        if th_muted:
                            if th_reason == "whatsapp":
                                _set_chat_ai_mute(conv_id, True, "whatsapp")
                            done_convs.add(conv_id)
                            ar_st.setdefault("followed_up_convs", []).append(conv_id)
                            continue
                except Exception:
                    pass

                buyer = (c.get("with_user") or {}).get("name", "Comprador")
                item_title = item.get("title", "Artículo")
                # Marcar como procesado ANTES de enviar para garantizar 1 sola vez aunque no conteste
                done_convs.add(conv_id)
                ar_st.setdefault("followed_up_convs", []).append(conv_id)

                prompt = (
                    f"Eres un vendedor particular en Wallapop España. El comprador {buyer} preguntó por '{item_title}' "
                    f"hace más de {hours} horas y el chat se quedó parado sin comprar.\n"
                    "Escribe un único mensaje muy breve, amable y cero agresivo (1-2 frases) preguntándole si sigue interesado/a "
                    "y recordando que sigue disponible y se puede enviar rápido. Sin comillas."
                )
                payload, _ = _call_gemini_sync([{"text": prompt}], expect_json=False)
                msg_out = ""
                if payload.get("ok") and isinstance(payload.get("text"), str):
                    msg_out = payload["text"].strip().strip('"')
                if not msg_out:
                    msg_out = f"¡Hola {buyer}! ¿Sigues interesado/a en {item_title}? Sigue disponible, si lo quieres te lo puedo preparar para envío rápido 😊"
                r = client.reply_to_conversation(conv_id, msg_out)
                if r.ok:
                    sent_count += 1
                    ar_st.setdefault("logs", []).insert(0, {
                        "ts": now_ms,
                        "buyer": buyer,
                        "item": item_title,
                        "incoming": f"(Chat frío >{hours}h)",
                        "decision": "followup",
                        "reply_sent": msg_out,
                        "summary": f"Seguimiento automático 24h enviado (1ª y única vez)",
                    })
                    break  # máximo 1 por ciclo para no hacer spam
        except Exception:
            continue

    if sent_count or len(done_convs) != len(ar_st.get("followed_up_convs") or []):
        _save_autoreply_state(ar_st)
    else:
        _save_autoreply_state(ar_st)
    return sent_count


BAMBU_BUYER_QUEUE_PATH = DATA_DIR / "bambu_buyer_notify_queue.json"


def _load_bambu_buyer_queue() -> list[dict[str, Any]]:
    try:
        if BAMBU_BUYER_QUEUE_PATH.exists():
            d = json.loads(BAMBU_BUYER_QUEUE_PATH.read_text(encoding="utf-8"))
            if isinstance(d, list):
                return d
    except Exception:
        pass
    return []


def _save_bambu_buyer_queue(q: list[dict[str, Any]]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    BAMBU_BUYER_QUEUE_PATH.write_text(json.dumps(q[-40:], indent=2, ensure_ascii=False), encoding="utf-8")


def _send_buyer_print_done_msg_sync(client_name: str, order_title: str) -> tuple[bool, str]:
    c_low = str(client_name or "").lower().strip()
    t_low = str(order_title or "").lower().strip()
    first_name = client_name.split()[0] if client_name else ""
    msg = (
        f"¡Hola{f' {first_name}' if first_name else ''}! "
        "Ya tengo tu pieza recién impresa, la preparo y te la envío enseguida 📦😊"
    )
    for prof in _active_profiles():
        try:
            client = _get_client(prof["id"])
            resp = client.inbox()
            if not resp.ok or not isinstance(resp.data, dict):
                continue
            for c in resp.data.get("conversations", []):
                buyer = str((c.get("with_user") or {}).get("name") or "").lower()
                item_t = str((c.get("item") or {}).get("title") or "").lower()
                if (c_low and c_low.split()[0] in buyer) or (t_low and (t_low in item_t or item_t in t_low)):
                    cid = str(c.get("hash") or "")
                    if cid:
                        r = client.reply_to_conversation(cid, msg)
                        if r.ok:
                            _mark_chat_read(cid, "self_replied")
                            return True, f"Enviado a {buyer or client_name}"
        except Exception:
            continue
    return False, "No se encontró el chat del comprador"


def _schedule_or_send_buyer_print_done_sync(linked: dict[str, Any], task_name: str) -> None:
    client_name = str(linked.get("client") or "").strip()
    order_title = str(linked.get("title") or task_name).strip()
    if not client_name and not order_title:
        return
    now = datetime.now()
    # Quiet hours: 21:30 - 09:59 -> send at 10:00
    is_quiet = (now.hour < 10) or (now.hour > 21) or (now.hour == 21 and now.minute >= 30)
    if not is_quiet:
        ok, info = _send_buyer_print_done_msg_sync(client_name, order_title)
        if ok:
            _notify_all_sync(
                f"📲 Comprador avisado · {client_name or order_title}",
                f"Se ha enviado automáticamente a {client_name or 'su chat'} que la pieza ya está impresa.",
            )
        return

    # Schedule for 10:00 (today if 00:00-09:59, tomorrow if 21:30-23:59)
    target_dt = now.replace(hour=10, minute=0, second=0, microsecond=0)
    if now.hour >= 10:
        target_dt = target_dt + timedelta(days=1)
    q = _load_bambu_buyer_queue()
    oid = str(linked.get("id") or task_name)
    if any(x.get("order_id") == oid and x.get("status") == "pending" for x in q):
        return
    q.append(
        {
            "id": secrets.token_hex(5),
            "order_id": oid,
            "client": client_name,
            "title": order_title,
            "send_at_ts": target_dt.timestamp(),
            "send_at": target_dt.strftime("%Y-%m-%d %H:%M"),
            "status": "pending",
        }
    )
    _save_bambu_buyer_queue(q)
    _notify_all_sync(
        f"🌙 Pieza terminada de noche · {client_name or order_title}",
        f"El aviso automático al comprador queda programado para las 10:00 ({target_dt.strftime('%d/%m')}).",
    )


def _process_pending_buyer_notifies_sync() -> None:
    q = _load_bambu_buyer_queue()
    if not q:
        return
    now_ts = time.time()
    changed = False
    for job in q:
        if job.get("status") != "pending":
            continue
        if float(job.get("send_at_ts") or 0) <= now_ts:
            ok, msg = _send_buyer_print_done_msg_sync(str(job.get("client") or ""), str(job.get("title") or ""))
            job["status"] = "sent" if ok else "failed"
            job["result"] = msg
            changed = True
            if ok:
                _notify_all_sync(
                    f"📲 Comprador avisado (10:00) · {job.get('client') or job.get('title')}",
                    "Enviado automáticamente el mensaje de pieza impresa al abrir el horario diurno.",
                )
    if changed:
        _save_bambu_buyer_queue(q)


def _check_bambu_alerts_sync() -> None:
    b = _fetch_bambu_status_sync(max_age=15.0)
    if not b.get("available"):
        return
    state_path = DATA_DIR / "bambu_state.json"
    prev: dict[str, Any] = {}
    try:
        if state_path.exists():
            prev = json.loads(state_path.read_text(encoding="utf-8"))
    except Exception:
        prev = {}

    cur_status = str(b.get("print_status") or b.get("state") or "idle").lower()
    cur_err = bool(b.get("print_error") or b.get("hms_error"))
    task_name = str(b.get("task_name") or "Impresión 3D")

    if prev:
        prev_status = str(prev.get("print_status") or "").lower()
        prev_err = bool(prev.get("error", False))
        if cur_err and not prev_err:
            _notify_all_sync(
                "🚨 Error en Bambulina A1",
                f"Revisa la impresión «{task_name}» (error HMS o de impresión detectado).",
                alexa_text=f"Atención, Bambulina ha detectado un error imprimiendo {task_name}.",
            )
        if prev_status in ("running", "printing", "prepare") and cur_status in ("finish", "finished", "idle") and int(b.get("progress") or 0) >= 99:
            w = b.get("weight_g") or 0
            linked = _get_bambu_linked_order_sync(task_name)
            if linked:
                # Auto-avanzar estado del pedido a "ready_to_ship" (Pdte. entrega/envío)
                try:
                    odata = _load_orders_3d()
                    for o in odata.get("orders") or []:
                        if o.get("id") == linked.get("id") and o.get("status") in ("queued", "printing", "in_progress"):
                            o["status"] = "ready_to_ship"
                            o["updated_at"] = int(time.time() * 1000)
                            _save_orders_3d(odata)
                            break
                except Exception:
                    pass
                c_name = linked.get("client") or "Cliente"
                _notify_all_sync(
                    f"✅ ¡Pedido listo para {c_name}! · {task_name}",
                    f"Bambulina terminó «{task_name}» ({w:.0f} g) · Venta: {linked.get('price', 0):.2f} € · Coste: {linked.get('total_cost', 0):.2f} € · Beneficio: +{linked.get('profit', 0):.2f} €.",
                    alexa_text=f"Bambulina ha terminado el pedido de {c_name}, {task_name}.",
                )
                _schedule_or_send_buyer_print_done_sync(linked, task_name)
            else:
                _notify_all_sync(
                    f"✅ ¡Impresión terminada! · {task_name}",
                    f"Bambulina ha terminado «{task_name}» ({w:.0f} g). Ya puedes avisar al cliente o pasarla a Pedido 3D.",
                    alexa_text=f"Bambulina ha terminado de imprimir {task_name}.",
                )

    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        state_path.write_text(
            json.dumps({"print_status": cur_status, "error": cur_err, "task_name": task_name}, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    except Exception:
        pass

    _record_bambu_catalog_item_sync(b)


BAMBU_CATALOG_PATH = DATA_DIR / "bambu_catalog.json"
BAMBU_CATALOG_IMG_DIR = DATA_DIR / "bambu_catalog_imgs"
BAMBU_LINKS_PATH = DATA_DIR / "bambu_print_links.json"


def _norm_task_key(task_name: str) -> str:
    clean = re.sub(r"\.(gcode\.3mf|3mf|gcode)$", "", str(task_name or ""), flags=re.I).replace("_", " ").strip()
    return re.sub(r"\s+", " ", clean.lower())


def _load_bambu_links() -> dict[str, str]:
    try:
        if BAMBU_LINKS_PATH.exists():
            d = json.loads(BAMBU_LINKS_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
    except Exception:
        pass
    return {}


def _save_bambu_links(links: dict[str, str]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    BAMBU_LINKS_PATH.write_text(json.dumps(links, indent=2, ensure_ascii=False), encoding="utf-8")


def _get_bambu_linked_order_sync(task_name: str) -> dict[str, Any] | None:
    key = _norm_task_key(task_name)
    if not key:
        return None
    links = _load_bambu_links()
    oid = links.get(key)
    if not oid:
        return None
    data = _load_orders_3d()
    rates = data["rates"]
    for o in data["orders"]:
        if o.get("id") == oid:
            return _compute_order_metrics(o, rates)
    return None


def _load_bambu_catalog() -> list[dict[str, Any]]:
    try:
        if BAMBU_CATALOG_PATH.exists():
            data = json.loads(BAMBU_CATALOG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
    except Exception:
        pass
    return []


def _save_bambu_catalog(items: list[dict[str, Any]]) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        BAMBU_CATALOG_PATH.write_text(json.dumps(items[:80], indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _record_bambu_catalog_item_sync(b: dict[str, Any]) -> None:
    if not b.get("available"):
        return
    raw_name = str(b.get("task_name") or "").strip()
    grams = round(float(b.get("weight_g") or 0), 1)
    if not raw_name or grams <= 0:
        return
    clean_title = re.sub(r"\.(gcode\.3mf|3mf|gcode)$", "", raw_name, flags=re.I).replace("_", " ").strip()
    norm_key = re.sub(r"\s+", " ", clean_title.lower())
    item_id = hashlib.md5(norm_key.encode("utf-8")).hexdigest()[:10]
    hours = round(float(b.get("total_hours") or b.get("elapsed_h") or 0), 2)
    trays = [t for t in (b.get("ams_trays") or []) if not t.get("empty")]
    colors = [
        {"color": t.get("color", "#4b5563"), "name": t.get("color_name") or t.get("name") or "PLA"}
        for t in trays
    ]

    has_img = (BAMBU_CATALOG_IMG_DIR / f"{item_id}.jpg").exists()
    if not has_img and SUPERVISOR_TOKEN and b.get("cover_entity"):
        try:
            url = f"http://supervisor/core/api/image_proxy/{b['cover_entity']}"
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {SUPERVISOR_TOKEN}"})
            with urllib.request.urlopen(req, timeout=8) as r:
                img_bytes = r.read()
            if img_bytes and len(img_bytes) > 500:
                BAMBU_CATALOG_IMG_DIR.mkdir(parents=True, exist_ok=True)
                (BAMBU_CATALOG_IMG_DIR / f"{item_id}.jpg").write_bytes(img_bytes)
                has_img = True
        except Exception:
            pass

    items = _load_bambu_catalog()
    now_ms = int(time.time() * 1000)
    existing = next((x for x in items if x.get("id") == item_id), None)
    if existing:
        existing["title"] = clean_title
        existing["grams"] = grams
        if hours > 0:
            existing["hours"] = hours
        if colors:
            existing["colors"] = colors
        existing["has_image"] = has_img
        existing["last_seen_at"] = now_ms
        items = [existing] + [x for x in items if x.get("id") != item_id]
    else:
        items.insert(
            0,
            {
                "id": item_id,
                "title": clean_title,
                "raw_task": raw_name,
                "grams": grams,
                "hours": hours,
                "colors": colors,
                "has_image": has_img,
                "created_at": now_ms,
                "last_seen_at": now_ms,
            },
        )
    _save_bambu_catalog(items)


def _thumb_bytes_to_b64(raw: bytes) -> str:
    try:
        from PIL import Image

        im = Image.open(io.BytesIO(raw)).convert("RGB")
        im.thumbnail((640, 640), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=86)
        return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return base64.b64encode(raw).decode("ascii")


def _parse_3mf_bytes_sync(raw_bytes: bytes, filename: str) -> tuple[dict[str, Any], int]:
    clean_name = re.sub(r"\.(gcode\.3mf|3mf)$", "", Path(filename or "modelo.3mf").name, flags=re.I)
    clean_name = clean_name.replace("_", " ").replace("-", " ").strip() or "Modelo 3D"
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes))
    except Exception:
        return {"ok": False, "error": "El archivo no es un .3mf válido (ZIP)."}, 400

    names = zf.namelist()
    names_low = {n.lower(): n for n in names}
    plates: list[dict[str, Any]] = []
    sliced = False

    def _plate_img_b64(idx: int) -> str:
        candidates = [
            f"metadata/plate_{idx}.png",
            f"metadata/plate_{idx}_small.png",
            "metadata/thumbnail_middle.png",
            "metadata/thumbnail_300x300.png",
            "auxiliaries/.thumbnails/thumbnail_300x300.png",
        ]
        for c in candidates:
            actual = names_low.get(c)
            if actual:
                try:
                    return _thumb_bytes_to_b64(zf.read(actual))
                except Exception:
                    pass
        for n in names:
            nl = n.lower()
            if nl.endswith(".png") and ("plate_" in nl or "thumbnail" in nl):
                try:
                    return _thumb_bytes_to_b64(zf.read(n))
                except Exception:
                    pass
        return ""

    slice_cfg = names_low.get("metadata/slice_info.config")
    if slice_cfg:
        try:
            root = ET.fromstring(zf.read(slice_cfg))
            for p_idx, plate_el in enumerate(root.findall(".//plate"), start=1):
                meta = {m.attrib.get("key", ""): m.attrib.get("value", "") for m in plate_el.findall("metadata")}
                idx_num = int(meta.get("index") or p_idx)
                pred_sec = float(meta.get("prediction") or 0)
                weight_g = float(meta.get("weight") or 0)
                plate_name = str(meta.get("plate_name") or "").strip()
                objs = [
                    str(o.attrib.get("name") or "").strip()
                    for o in plate_el.findall("object")
                    if str(o.attrib.get("name") or "").strip()
                ]
                fils = []
                fil_sum = 0.0
                for f_el in plate_el.findall("filament"):
                    ug = float(f_el.attrib.get("used_g") or 0)
                    fil_sum += ug
                    if ug > 0:
                        fils.append(
                            {
                                "type": str(f_el.attrib.get("type") or "PLA"),
                                "color": str(f_el.attrib.get("color") or "#13c1ac"),
                                "grams": round(ug, 1),
                            }
                        )
                if weight_g <= 0 and fil_sum > 0:
                    weight_g = fil_sum
                if weight_g > 0 or pred_sec > 0:
                    sliced = True
                display_name = plate_name or (objs[0] if objs else f"{clean_name} · Plato {idx_num}")
                plates.append(
                    {
                        "index": idx_num,
                        "name": display_name[:70],
                        "grams": round(weight_g, 1),
                        "hours": round(pred_sec / 3600.0, 2) if pred_sec > 0 else 0.0,
                        "filaments": fils,
                        "image_b64": _plate_img_b64(idx_num),
                    }
                )
        except Exception:
            pass

    if not plates:
        # Un-sliced .3mf fallback: extract object names & preview thumbnail
        obj_names: list[str] = []
        ms_cfg = names_low.get("metadata/model_settings.config")
        if ms_cfg:
            try:
                mroot = ET.fromstring(zf.read(ms_cfg))
                for m in mroot.findall(".//object/metadata"):
                    if m.attrib.get("key") == "name" and m.attrib.get("value"):
                        obj_names.append(str(m.attrib["value"]).strip())
            except Exception:
                pass
        plates.append(
            {
                "index": 1,
                "name": (obj_names[0] if obj_names else clean_name)[:70],
                "grams": 0.0,
                "hours": 0.0,
                "filaments": [],
                "image_b64": _plate_img_b64(1),
            }
        )

    total_g = round(sum(float(p["grams"] or 0) for p in plates), 1)
    total_h = round(sum(float(p["hours"] or 0) for p in plates), 2)
    return {
        "ok": True,
        "filename": Path(filename or "modelo.3mf").name,
        "title": clean_name,
        "sliced": sliced,
        "total_grams": total_g,
        "total_hours": total_h,
        "plates": plates,
    }, 200


def _fetch_ha_system_health_sync() -> dict[str, Any]:
    states = _fetch_ha_states_sync(max_age=30.0)
    if not states:
        return {"available": False}
    by_id = {str(s.get("entity_id") or ""): s for s in states if isinstance(s, dict)}

    # 1) Google Drive Backup / HA Backup
    backup_info: dict[str, Any] | None = None
    b_st = by_id.get("sensor.backup_state")
    b_stale = by_id.get("binary_sensor.backups_stale")
    if b_st:
        attrs = b_st.get("attributes") or {}
        backup_info = {
            "state": str(b_st.get("state") or "unknown"),
            "stale": bool(b_stale and str(b_stale.get("state") or "").lower() == "on"),
            "last_backup": str(attrs.get("last_backup") or ""),
            "backups_drive": attrs.get("backups_in_google_drive"),
            "size_drive": str(attrs.get("size_in_google_drive") or ""),
            "free_drive": str(attrs.get("free_space_in_google_drive") or ""),
        }

    # 2) Enchufe Bambulina (live W + daily/weekly/monthly kWh & cost at 0.12 €/kWh)
    def _fval(eid: str) -> float:
        st = by_id.get(eid)
        if not st:
            return 0.0
        try:
            v = str(st.get("state") or "").strip()
            return 0.0 if v in ("unknown", "unavailable", "None", "") else round(float(v), 4)
        except Exception:
            return 0.0

    kwh_price = 0.12
    bambu_power: dict[str, Any] | None = None
    if "sensor.cocina_fuente_potencia" in by_id or "sensor.cocina_fuente_energia" in by_id:
        day_kwh = _fval("sensor.cocina_enchufe_bambulina_consumo_bambulina_dia")
        week_kwh = _fval("sensor.cocina_enchufe_bambulina_consumo_bambulina_semana")
        month_kwh = _fval("sensor.cocina_enchufe_bambulina_consumo_bambulina_mes")
        total_kwh = _fval("sensor.cocina_fuente_energia")
        watts = round(_fval("sensor.cocina_fuente_potencia"), 1)
        bambu_power = {
            "name": "Enchufe Bambulina",
            "watts": watts,
            "kwh_price": kwh_price,
            "total_kwh": round(total_kwh, 3),
            "day": {"kwh": round(day_kwh, 3), "eur": round(day_kwh * kwh_price, 2)},
            "week": {"kwh": round(week_kwh, 3), "eur": round(week_kwh * kwh_price, 2)},
            "month": {"kwh": round(month_kwh, 3), "eur": round(month_kwh * kwh_price, 2)},
        }

    return {
        "available": bool(backup_info or bambu_power),
        "backup": backup_info,
        "bambu_power": bambu_power,
    }


def _create_ha_calendar_event_sync(
    summary: str,
    start_dt: str,
    end_dt: str,
    description: str = "",
    location: str = "",
    calendar_id: str = "",
) -> tuple[bool, str]:
    if not SUPERVISOR_TOKEN:
        return False, "Home Assistant Supervisor no disponible."
    cal_entity = calendar_id.strip()
    if not cal_entity:
        states = _fetch_ha_states_sync(max_age=60.0)
        for s in states:
            eid = str(s.get("entity_id") or "")
            if eid == "calendar.sergibeltran91_gmail_com":
                cal_entity = eid
                break
        if not cal_entity:
            for s in states:
                eid = str(s.get("entity_id") or "")
                feats = int((s.get("attributes") or {}).get("supported_features") or 0)
                if eid.startswith("calendar.") and (feats & 1):
                    cal_entity = eid
                    break
    if not cal_entity:
        return False, "No se encontró ningún calendario editable en Home Assistant."

    payload = {
        "entity_id": cal_entity,
        "summary": summary,
        "start_date_time": start_dt,
        "end_date_time": end_dt,
    }
    if description:
        payload["description"] = description
    if location:
        payload["location"] = location

    req = urllib.request.Request(
        "http://supervisor/core/api/services/calendar/create_event",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {SUPERVISOR_TOKEN}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as r:
            if 200 <= r.status < 300:
                return True, f"Evento guardado en {cal_entity}"
            return False, f"Home Assistant devolvió HTTP {r.status}"
    except Exception as exc:
        return False, str(exc)


async def _background_watcher() -> None:
    last_chat_poll = 0.0
    last_metrics_warm = 0.0
    last_uptime_check = 0.0
    last_sales_check = 0.0
    last_cold_followup = 0.0
    while True:
        await anyio.to_thread.run_sync(_check_scheduled_jobs_sync)
        await anyio.to_thread.run_sync(_check_ig_scheduled_jobs_sync)
        await anyio.to_thread.run_sync(_check_weekly_summary_sync)
        await anyio.to_thread.run_sync(_run_auto_republish_once_sync, False)
        if time.time() - last_uptime_check >= 60:
            await anyio.to_thread.run_sync(_check_uptime_alerts_sync)
            await anyio.to_thread.run_sync(_check_bambu_alerts_sync)
            await anyio.to_thread.run_sync(_process_pending_buyer_notifies_sync)
            last_uptime_check = time.time()
        if time.time() - last_sales_check >= 180:
            await anyio.to_thread.run_sync(_check_sales_shipping_sync)
            last_sales_check = time.time()
        if time.time() - last_cold_followup >= 1800:
            await anyio.to_thread.run_sync(_run_cold_followup_once_sync)
            last_cold_followup = time.time()
        if time.time() - last_metrics_warm >= 900:
            await anyio.to_thread.run_sync(_prewarm_items_metrics_sync)
            last_metrics_warm = time.time()
        mins = _poll_minutes()
        has_push = bool(_WEBPUSH_LIB_OK and (_load_or_create_webpush().get("subscriptions") or []))
        if mins > 0 or _auto_reply_enabled() or has_push or bool(_alexa_service()) or bool(_notify_service()):
            interval = max(60, (mins if mins > 0 else 2) * 60)
            if time.time() - last_chat_poll >= interval:
                await anyio.to_thread.run_sync(_poll_once_sync, False)
                last_chat_poll = time.time()
        await asyncio.sleep(30)


@asynccontextmanager
async def lifespan(app: Starlette):
    task = asyncio.create_task(_background_watcher())
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


# --- Static / PWA ---

async def index_page(request: Request) -> Response:
    return FileResponse(
        STATIC_DIR / "index.html",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


async def manifest_json(request: Request) -> Response:
    return FileResponse(
        STATIC_DIR / "manifest.json",
        media_type="application/manifest+json",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


async def sw_js(request: Request) -> Response:
    return FileResponse(
        STATIC_DIR / "sw.js",
        media_type="application/javascript",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


# --- App Auth (for standalone PWA) ---

async def api_auth_status(request: Request) -> JSONResponse:
    return JSONResponse(
        {
            "ok": True,
            "password_required": bool(APP_PASSWORD) and not _is_ingress_request(request),
            "authenticated": _is_authenticated(request),
            "is_ingress": _is_ingress_request(request),
        }
    )


async def api_auth_login(request: Request) -> JSONResponse:
    if not APP_PASSWORD:
        return JSONResponse({"ok": True})
    body = await request.json()
    pwd = str(body.get("password", ""))
    if not hmac.compare_digest(pwd, APP_PASSWORD):
        return JSONResponse({"ok": False, "error": "Contraseña incorrecta"}, status_code=401)
    resp = JSONResponse({"ok": True})
    resp.set_cookie(
        AUTH_COOKIE_NAME,
        _auth_token(),
        httponly=True,
        samesite="lax",
        max_age=60 * 60 * 24 * 30,
    )
    return resp


async def api_auth_logout(request: Request) -> JSONResponse:
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(AUTH_COOKIE_NAME)
    return resp


# --- Wallapop Status, Settings & Session ---

async def api_changelog(request: Request) -> JSONResponse:
    candidates = [
        Path("/app/CHANGELOG.md"),
        Path(__file__).resolve().parent.parent / "CHANGELOG.md",
    ]
    for p in candidates:
        if p.exists():
            return JSONResponse({"ok": True, "markdown": p.read_text(encoding="utf-8")})
    return JSONResponse({"ok": True, "markdown": "## 2.0.0\n- Última versión activa."})


async def api_status(request: Request) -> JSONResponse:
    def _run():
        info = session_info()
        unread = None
        verified = False
        user_hash = None
        if info.get("logged_in"):
            try:
                client = _get_client()
                r = client.unread_count()
                if r.ok and isinstance(r.data, dict):
                    verified = True
                    unread = r.data.get("unread_counter", 0)
                user_hash = _extract_user_hash(client)
            except Exception:
                verified = False
        return {
            "ok": True,
            "version": "2.19.0",
            "logged_in": bool(info.get("logged_in")),
            "verified": verified,
            "source": info.get("source"),
            "expiry": info.get("expiry"),
            "unread_count": unread,
            "user_hash": user_hash,
            "ai_configured": bool(_gemini_key()),
            "ai_enabled": _ai_active(),
            "auto_reply_enabled": _auto_reply_enabled(),
            "ha_notify_available": bool(SUPERVISOR_TOKEN),
            "poll_interval_minutes": _poll_minutes(),
        }

    return JSONResponse(await anyio.to_thread.run_sync(_run))


async def api_settings_get(request: Request) -> JSONResponse:
    def _run():
        st = _load_autoreply_state()
        rep_st = _load_republish_state()
        rep_cfg = _auto_republish_cfg()
        all_svcs = _list_ha_notify_services_sync()
        start_h, end_h = _alexa_hours()
        key_val = _gemini_key()
        st_all = _load_settings()
        ig_tok = str(st_all.get("ig_access_token") or "").strip()
        return {
            "ok": True,
            "ai_configured": bool(key_val),
            "gemini_key_last4": key_val[-4:] if len(key_val) >= 4 else "",
            "ai_usage": _current_ai_usage_summary(),
            "ai_enabled": _ai_active(),
            "ig_configured": bool(ig_tok and st_all.get("ig_account_id")),
            "ig_account_id": str(st_all.get("ig_account_id") or ""),
            "ig_username": str(st_all.get("ig_username") or ""),
            "ig_public_base_url": str(st_all.get("ig_public_base_url") or "https://wallapop.crgstudio.es"),
            "auto_reply_enabled": _auto_reply_enabled(),
            "auto_reply_uncertain_mode": _auto_reply_uncertain_mode(),
            "negotiation_max_pct": int(_load_settings().get("negotiation_max_pct") or 0),
            "pack_discount_enabled": bool(st_all.get("pack_discount_enabled", True)),
            "pack_2_pct": int(st_cfg := st_all.get("pack_2_pct") if st_all.get("pack_2_pct") is not None else 10),
            "pack_3_pct": int(st_all.get("pack_3_pct") if st_all.get("pack_3_pct") is not None else 15),
            "cold_followup_enabled": bool(st_all.get("cold_followup_enabled", False)),
            "cold_followup_hours": int(st_all.get("cold_followup_hours") or 24),
            "auto_review_msg_enabled": bool(st_all.get("auto_review_msg_enabled", True)),
            "seller_rules": _seller_rules(),
            "weekly_summary_enabled": _weekly_summary_enabled(),
            "auto_reply_logs": (st.get("logs") or [])[:15],
            "auto_republish_enabled": rep_cfg["enabled"],
            "auto_republish_days": rep_cfg["days"],
            "auto_republish_per_day": rep_cfg["per_day"],
            "auto_republish_use_ai": rep_cfg["use_ai"],
            "auto_republish_logs": (rep_st.get("logs") or [])[:10],
            "poll_interval_minutes": _poll_minutes(),
            "notify_service": _notify_service(),
            "alexa_service": _alexa_service(),
            "selected_alexa_services": _alexa_services(),
            "alexa_mode": _alexa_mode(),
            "alexa_start_hour": start_h,
            "alexa_end_hour": end_h,
            "alexa_services": [s for s in all_svcs if "alexa_media" in s],
        }

    return JSONResponse(await anyio.to_thread.run_sync(_run))


async def api_settings_save(request: Request) -> JSONResponse:
    body = await request.json()
    updates: dict[str, Any] = {}
    if "gemini_api_key" in body:
        val = str(body["gemini_api_key"] or "").strip()
        if val != "********":
            updates["gemini_api_key"] = val
    if "ai_active" in body:
        updates["ai_active"] = bool(body["ai_active"])
    if "auto_reply_enabled" in body:
        updates["auto_reply_enabled"] = bool(body["auto_reply_enabled"])
    if "auto_reply_uncertain_mode" in body:
        mode = str(body["auto_reply_uncertain_mode"] or "check_and_confirm").strip()
        if mode in ("check_and_confirm", "silent"):
            updates["auto_reply_uncertain_mode"] = mode
    if "seller_rules" in body:
        updates["seller_rules"] = str(body["seller_rules"] or "").strip()
    if "negotiation_max_pct" in body:
        updates["negotiation_max_pct"] = max(0, min(30, int(body["negotiation_max_pct"] or 0)))
    if "pack_discount_enabled" in body:
        updates["pack_discount_enabled"] = bool(body["pack_discount_enabled"])
    if "pack_2_pct" in body:
        updates["pack_2_pct"] = max(0, min(50, int(body["pack_2_pct"] or 0)))
    if "pack_3_pct" in body:
        updates["pack_3_pct"] = max(0, min(50, int(body["pack_3_pct"] or 0)))
    if "cold_followup_enabled" in body:
        updates["cold_followup_enabled"] = bool(body["cold_followup_enabled"])
    if "cold_followup_hours" in body:
        updates["cold_followup_hours"] = max(12, min(72, int(body["cold_followup_hours"] or 24)))
    if "auto_review_msg_enabled" in body:
        updates["auto_review_msg_enabled"] = bool(body["auto_review_msg_enabled"])
    if "ai_budget_eur" in body:
        try:
            u = _load_ai_usage()
            u["budget_eur"] = max(0.5, round(float(body["ai_budget_eur"] or 5.0), 2))
            _save_ai_usage(u)
        except Exception:
            pass
    if "ig_access_token" in body:
        val = str(body["ig_access_token"] or "").strip()
        if val != "********":
            updates["ig_access_token"] = val
    if "ig_account_id" in body:
        updates["ig_account_id"] = str(body["ig_account_id"] or "").strip()
    if "ig_username" in body:
        updates["ig_username"] = str(body["ig_username"] or "").strip()
    if "ig_public_base_url" in body:
        u_base = str(body["ig_public_base_url"] or "").strip().rstrip("/")
        if u_base:
            updates["ig_public_base_url"] = u_base
    if "weekly_summary_enabled" in body:
        updates["weekly_summary_enabled"] = bool(body["weekly_summary_enabled"])
    if "auto_republish_enabled" in body:
        updates["auto_republish_enabled"] = bool(body["auto_republish_enabled"])
    if "auto_republish_days" in body:
        updates["auto_republish_days"] = max(5, min(90, int(body["auto_republish_days"] or 20)))
    if "auto_republish_per_day" in body:
        updates["auto_republish_per_day"] = 2 if int(body["auto_republish_per_day"] or 1) >= 2 else 1
    if "auto_republish_use_ai" in body:
        updates["auto_republish_use_ai"] = bool(body["auto_republish_use_ai"])
    if "selected_alexa_services" in body and isinstance(body["selected_alexa_services"], list):
        svcs = [str(s).strip() for s in body["selected_alexa_services"] if str(s).strip()]
        updates["alexa_services"] = list(dict.fromkeys(svcs))
        updates["alexa_service"] = svcs[0] if svcs else ""
    elif "alexa_service" in body:
        val = str(body["alexa_service"] or "").strip()
        updates["alexa_service"] = val
        updates["alexa_services"] = [val] if val else []
    if "alexa_mode" in body:
        am = str(body["alexa_mode"] or "sales_only").strip()
        if am in ("sales_only", "all"):
            updates["alexa_mode"] = am
    if "alexa_start_hour" in body:
        updates["alexa_start_hour"] = max(0, min(23, int(body["alexa_start_hour"] or 9)))
    if "alexa_end_hour" in body:
        updates["alexa_end_hour"] = max(0, min(23, int(body["alexa_end_hour"] or 21)))
    if "poll_interval_minutes" in body:
        try:
            updates["poll_interval_minutes"] = max(0, min(120, int(body["poll_interval_minutes"] or 0)))
        except Exception:
            updates["poll_interval_minutes"] = 0

    await anyio.to_thread.run_sync(_save_settings, updates)
    return JSONResponse(
        {
            "ok": True,
            "ai_configured": bool(_gemini_key()),
            "ai_enabled": _ai_active(),
            "auto_reply_enabled": _auto_reply_enabled(),
            "poll_interval_minutes": _poll_minutes(),
        }
    )


async def api_weekly_summary_test(request: Request) -> JSONResponse:
    def _run():
        title, body = _build_weekly_summary_sync()
        _notify_all_sync(title, body)
        return {"ok": True, "title": title, "body": body}

    return JSONResponse(await anyio.to_thread.run_sync(_run))


async def api_alexa_test(request: Request) -> JSONResponse:
    ok, msg = await anyio.to_thread.run_sync(
        _send_alexa_tts_sync,
        "Prueba de SBFORMA en Wallapop. Los avisos por voz están funcionando correctamente.",
        True,
    )
    return JSONResponse({"ok": ok, "message": msg}, status_code=(200 if ok else 400))


async def api_autoreply_run_now(request: Request) -> JSONResponse:
    res = await anyio.to_thread.run_sync(_poll_once_sync, True)
    return JSONResponse(res, status_code=(200 if res.get("ok") else 400))


async def api_republish_run_now(request: Request) -> JSONResponse:
    res = await anyio.to_thread.run_sync(_run_auto_republish_once_sync, True)
    return JSONResponse(res, status_code=(200 if res.get("ok") else 400))


async def api_notify_test(request: Request) -> JSONResponse:
    ok, msg = await anyio.to_thread.run_sync(
        _send_ha_notification_sync,
        "Wallapop Manager",
        "¡Prueba completada! Recibirás aquí los avisos de nuevos mensajes de Wallapop.",
    )
    return JSONResponse({"ok": ok, "message": msg}, status_code=(200 if ok else 400))


async def api_push_vapid(request: Request) -> JSONResponse:
    def _run():
        if not _WEBPUSH_LIB_OK:
            return {"ok": False, "available": False, "error": "Web Push no disponible"}
        wp = _load_or_create_webpush()
        return {
            "ok": True,
            "available": True,
            "public_key": wp.get("public_key", ""),
            "subscriptions_count": len(wp.get("subscriptions") or []),
        }

    return JSONResponse(await anyio.to_thread.run_sync(_run))


async def api_push_subscribe(request: Request) -> JSONResponse:
    sub = await request.json()
    if not isinstance(sub, dict) or not sub.get("endpoint"):
        return JSONResponse({"ok": False, "error": "Suscripción inválida"}, status_code=400)

    def _run():
        wp = _load_or_create_webpush()
        subs = [s for s in (wp.get("subscriptions") or []) if s.get("endpoint") != sub["endpoint"]]
        subs.append(sub)
        wp["subscriptions"] = subs[-10:]
        _save_webpush(wp)
        return {"ok": True, "subscriptions_count": len(wp["subscriptions"])}

    return JSONResponse(await anyio.to_thread.run_sync(_run))


async def api_push_unsubscribe(request: Request) -> JSONResponse:
    body = await request.json()
    ep = str(body.get("endpoint") or "")

    def _run():
        wp = _load_or_create_webpush()
        wp["subscriptions"] = [s for s in (wp.get("subscriptions") or []) if s.get("endpoint") != ep]
        _save_webpush(wp)
        return {"ok": True, "subscriptions_count": len(wp["subscriptions"])}

    return JSONResponse(await anyio.to_thread.run_sync(_run))


async def api_push_test(request: Request) -> JSONResponse:
    sent, msg = await anyio.to_thread.run_sync(
        _send_webpush_sync,
        "Wallapop Manager",
        "¡Notificaciones activas! Te avisaré aquí cuando te escriban por Wallapop 😊",
    )
    return JSONResponse({"ok": sent > 0, "sent": sent, "message": msg}, status_code=(200 if sent > 0 else 400))


async def api_push_should_show(request: Request) -> JSONResponse:
    conv_id = str(request.query_params.get("conv_id") or "").strip()
    msg_id = str(request.query_params.get("msg_id") or "").strip()
    ts_raw = str(request.query_params.get("ts") or "0").strip()
    try:
        ts_int = int(ts_raw)
    except Exception:
        ts_int = 0

    def _run() -> dict[str, Any]:
        if not conv_id:
            return {"show": True}
        read_map = _load_read_chats()
        read_ts = _load_read_chats_ts()
        read_val = str(read_map.get(conv_id) or "")
        last_read_ts = int(read_ts.get(conv_id) or 0)

        if msg_id and read_val == msg_id:
            return {"show": False}
        if ts_int > 0 and last_read_ts >= ts_int:
            return {"show": False}
        if ts_int == 0 and read_val == "self_replied":
            return {"show": False}
        return {"show": True}

    res = await anyio.to_thread.run_sync(_run)
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


async def api_session_cookies(request: Request) -> JSONResponse:
    body = await request.json()
    cookie_str = str(body.get("cookies", "")).strip()
    if not cookie_str:
        return JSONResponse({"ok": False, "error": "Pega la cadena de cookies."}, status_code=400)

    def _run():
        parsed = parse_cookie_string(cookie_str)
        missing = [k for k in WALLAPOP_COOKIE_KEYS if not parsed.get(k)]
        if missing:
            return {
                "ok": False,
                "error": f"Faltan cookies obligatorias: {', '.join(missing)}",
            }, 400
        save_session(parsed)
        try:
            client = _get_client()
            r = client.unread_count()
            if not r.ok:
                return {"ok": False, "error": f"Cookies guardadas pero Wallapop devolvió HTTP {r.status}."}, 400
        except Exception as exc:
            return {"ok": False, "error": f"Error verificando sesión: {exc}"}, 400
        return {"ok": True, "message": "Sesión de Wallapop guardada y verificada."}, 200

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_session_login(request: Request) -> JSONResponse:
    body = await request.json()
    email = str(body.get("email", "")).strip()
    password = str(body.get("password", "")).strip()
    if not email or not password:
        return JSONResponse({"ok": False, "error": "Introduce email y contraseña."}, status_code=400)

    def _run():
        try:
            client = Wallapop()
            token, refresh = client.login(email, password)
            save_credentials(
                {
                    "email": email,
                    "access_token": token,
                    "refresh_token": refresh,
                    "user": client.user or {},
                }
            )
            return {"ok": True, "message": "Sesión iniciada correctamente."}, 200
        except Exception as exc:
            return {"ok": False, "error": f"No se pudo iniciar sesión: {exc}"}, 400

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_session_logout(request: Request) -> JSONResponse:
    def _run():
        clear_session()
        clear_credentials()

    await anyio.to_thread.run_sync(_run)
    return JSONResponse({"ok": True, "message": "Sesión cerrada."})


# --- Inbox, Chats & Bulk Follow-Up ---

async def api_inbox(request: Request) -> JSONResponse:
    def _run():
        try:
            read_map = _load_read_chats()
            dismissed = set(_dismissed_cold())
            chat_flags = _load_chat_flags()
            convs: list[dict[str, Any]] = []
            unread_total = 0
            profiles = _active_profiles()
            errors: list[str] = []

            for prof in profiles:
                pid = str(prof["id"])
                pname = str(prof.get("name") or pid)
                pcolor = str(prof.get("color") or "#13c1ac")
                try:
                    client = _get_client(pid)
                    resp = client.inbox()
                    if not resp.ok or not isinstance(resp.data, dict):
                        errors.append(f"{pname}: {resp.error_reason or f'HTTP {resp.status}'}")
                        continue
                    data = resp.data
                except Exception as exc:
                    errors.append(f"{pname}: {exc}")
                    continue

                for c in data.get("conversations", []):
                    msgs = (c.get("messages") or {}).get("messages") or []
                    last = msgs[0] if msgs else {}
                    item = c.get("item") or {}
                    user = c.get("with_user") or {}
                    price = item.get("price") or {}
                    cid = str(c.get("hash") or "")
                    last_id = str(last.get("id") or "")
                    from_self = bool(last.get("from_self", False))
                    raw_unread = int(c.get("unread_messages", 0) or 0)
                    if from_self or (last_id and read_map.get(cid) == last_id) or read_map.get(cid) == "self_replied":
                        eff_unread = 0
                    else:
                        eff_unread = raw_unread
                    unread_total += eff_unread
                    last_txt_low = str(last.get("text", "") or "").lower()
                    is_hot = (not from_self) and bool(
                        re.search(
                            r"\b(hoy|ahora|env[ií]o|comprar|compro|quedar|quedo|me lo quedo|recoger|bizum|oferta|cu[aá]ndo|direcci[oó]n|trato|paso a por|lo quiero)\b",
                            last_txt_low,
                        )
                    )
                    ai_muted, ai_mute_reason = _chat_ai_mute_status(cid, msgs, chat_flags)
                    convs.append(
                        {
                            "id": cid,
                            "profile_id": pid,
                            "profile_name": pname,
                            "profile_color": pcolor,
                            "unread": eff_unread,
                            "hot_lead": is_hot,
                            "dismissed_cold": cid in dismissed,
                            "ai_muted": ai_muted,
                            "ai_mute_reason": ai_mute_reason,
                            "with_user": {
                                "name": user.get("name", "Usuario"),
                                "image_url": user.get("image_url", ""),
                                "rating": user.get("rating_average"),
                            },
                            "item": {
                                "id": item.get("hash"),
                                "title": item.get("title", "Artículo"),
                                "price": price.get("amount"),
                                "currency": price.get("currency", "EUR"),
                                "status": item.get("status"),
                                "image_url": item.get("image_url", ""),
                                "is_mine": item.get("is_mine", False),
                            },
                            "last_message": {
                                "id": last_id,
                                "text": last.get("text", ""),
                                "from_self": from_self,
                                "timestamp": last.get("timestamp", 0),
                                "type": last.get("type", "text"),
                                "status": str(last.get("status") or last.get("state") or "").lower(),
                            },
                        }
                    )

            convs.sort(key=lambda x: int((x.get("last_message") or {}).get("timestamp") or 0), reverse=True)
            if not convs and errors and len(errors) >= len(profiles):
                return {"ok": False, "error": "; ".join(errors[:2])}, 400
            return {
                "ok": True,
                "unread_total": unread_total,
                "conversations": convs,
                "profiles_count": len(profiles),
            }, 200
        except SessionError as exc:
            return {"ok": False, "error": str(exc)}, 401
        except Exception as exc:
            return {"ok": False, "error": str(exc)}, 500

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_conversation(request: Request) -> JSONResponse:
    conv_id = request.path_params["conv_id"]
    profile_id = str(request.query_params.get("profile_id") or "primary").strip()

    def _run():
        try:
            client = _get_client(profile_id)
            resp = client.conversation_thread(conv_id)
            if not resp.ok:
                return {"ok": False, "error": resp.error_reason or f"HTTP {resp.status}"}, 400
            data = resp.data
            raw_msgs = data.get("messages", []) if isinstance(data, dict) else data
            if isinstance(raw_msgs, dict):
                raw_msgs = raw_msgs.get("messages", [])
            msgs = []
            for m in raw_msgs:
                offer_id = None
                payload_str = str(m.get("payload") or "")
                if "/offer/" in payload_str:
                    match = re.search(r"/offer/([0-9a-fA-F-]+)", payload_str)
                    if match:
                        offer_id = match.group(1)
                msgs.append(
                    {
                        "id": m.get("id"),
                        "text": m.get("text", ""),
                        "from_self": bool(m.get("from_self", False)),
                        "timestamp": m.get("timestamp", 0),
                        "type": m.get("type", "text"),
                        "status": str(m.get("status") or m.get("state") or "").lower(),
                        "offer_id": offer_id,
                    }
                )
            msgs.sort(key=lambda x: x["timestamp"])
            if msgs and msgs[-1].get("id"):
                _mark_chat_read(conv_id, str(msgs[-1]["id"]))
            ar_st = _load_autoreply_state()
            ai_draft = (ar_st.get("drafts") or {}).get(conv_id)
            ai_muted, ai_mute_reason = _chat_ai_mute_status(conv_id, msgs)
            return {
                "ok": True,
                "messages": msgs,
                "ai_draft": ai_draft,
                "ai_muted": ai_muted,
                "ai_mute_reason": ai_mute_reason,
            }, 200
        except Exception as exc:
            return {"ok": False, "error": str(exc)}, 500

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_chat_ai_mute(request: Request) -> JSONResponse:
    conv_id = str(request.path_params.get("conv_id") or "").strip()
    body = await request.json()
    muted = bool(body.get("muted", True))
    reason = str(body.get("reason") or ("manual" if muted else "unmuted")).strip()
    if not conv_id:
        return JSONResponse({"ok": False, "error": "Falta conv_id"}, status_code=400)
    entry = await anyio.to_thread.run_sync(_set_chat_ai_mute, conv_id, muted, reason)
    return JSONResponse(
        {
            "ok": True,
            "conv_id": conv_id,
            "ai_muted": bool(entry.get("ai_muted")),
            "ai_mute_reason": str(entry.get("reason") or ""),
        }
    )


async def api_reply(request: Request) -> JSONResponse:
    conv_id = request.path_params["conv_id"]
    body = await request.json()
    text = str(body.get("message", "")).strip()
    profile_id = str(body.get("profile_id") or "primary").strip()
    if not text:
        return JSONResponse({"ok": False, "error": "El mensaje no puede estar vacío."}, status_code=400)

    def _run():
        try:
            client = _get_client(profile_id)
            report: dict[str, Any] = {}
            resp = client.reply_to_conversation(conv_id, text, report=report)
            ok = bool(resp.ok)
            if ok:
                _mark_chat_read(conv_id, "self_replied")
                ar_st = _load_autoreply_state()
                if conv_id in (ar_st.get("drafts") or {}):
                    ar_st["drafts"].pop(conv_id, None)
                    _save_autoreply_state(ar_st)
            return {
                "ok": ok,
                "delivery": report.get("delivery", "sent"),
                "message": text,
                "error": "" if ok else (resp.error_reason or f"HTTP {resp.status}"),
            }, (200 if ok else 400)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}, 500

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_offer_respond(request: Request) -> JSONResponse:
    offer_id = request.path_params["offer_id"]
    body = await request.json()
    action = str(body.get("action") or "").strip().lower()
    profile_id = str(body.get("profile_id") or "primary").strip()
    if action not in ("accept", "decline"):
        return JSONResponse({"ok": False, "error": "Acción inválida (accept/decline)"}, status_code=400)

    def _run():
        try:
            client = _get_client(profile_id)
            resp = client.offer_response(offer_id, action)
            return _json_from_resp(resp), (200 if resp.ok else 400)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}, 500

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_offer_counter(request: Request) -> JSONResponse:
    offer_id = request.path_params["offer_id"]
    body = await request.json()
    profile_id = str(body.get("profile_id") or "primary").strip()
    try:
        amount = float(body.get("amount"))
    except Exception:
        return JSONResponse({"ok": False, "error": "Importe inválido"}, status_code=400)

    def _run():
        try:
            client = _get_client(profile_id)
            resp = client.counter_offer(offer_id, amount)
            return _json_from_resp(resp), (200 if resp.ok else 400)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}, 500

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_ai_extract_order(request: Request) -> JSONResponse:
    body = await request.json()
    item_title = str(body.get("item_title") or "").strip()
    item_price = body.get("item_price") or 0
    buyer_name = str(body.get("buyer_name") or "").strip()
    messages = body.get("messages") or []

    if not _gemini_key():
        return JSONResponse(
            {
                "ok": True,
                "result": {
                    "title": item_title or "Encargo 3D",
                    "client": buyer_name,
                    "price": float(item_price or 0),
                    "notes": "",
                },
            }
        )

    transcript = "\n".join(
        f"{'Vendedor' if m.get('from_self') else buyer_name}: {m.get('text', '')}"
        for m in messages[-15:]
        if m.get("text")
    )
    prompt = (
        "Extrae los datos de un pedido de impresión 3D a partir de este chat de Wallapop.\n"
        f"Anuncio: {item_title} ({item_price} €)\n"
        f"Comprador: {buyer_name}\n"
        f"Chat:\n{transcript}\n\n"
        "Devuelve EXCLUSIVAMENTE un JSON con:\n"
        "- title: nombre concreto de la pieza o encargo en español\n"
        "- client: nombre del comprador\n"
        "- price: precio acordado en euros (número; si no se pactó otro, usa el del anuncio)\n"
        "- notes: resumen breve de color, medidas, fecha límite o detalles pedidos por el cliente\n"
    )
    payload, status = await anyio.to_thread.run_sync(_call_gemini_sync, [{"text": prompt}], True)
    return JSONResponse(payload, status_code=status)


async def api_ai_enhance_photo(request: Request) -> JSONResponse:
    form = await request.form()
    upload = form.get("photo")
    style = str(form.get("style") or "studio").strip().lower()
    watermark = str(form.get("watermark", "false")).lower() in ("1", "true", "yes", "on")
    if not upload or not hasattr(upload, "read"):
        return JSONResponse({"ok": False, "error": "Sube primero al menos una foto del producto."}, status_code=400)
    raw = await upload.read()
    if not raw:
        return JSONResponse({"ok": False, "error": "La imagen está vacía."}, status_code=400)
    mime = getattr(upload, "content_type", None) or "image/jpeg"

    def _run():
        payload, status = _call_gemini_image_sync(raw, mime, style)
        if watermark and payload.get("ok") and payload.get("image_b64"):
            stamped = _apply_watermark_bytes(base64.b64decode(payload["image_b64"]))
            payload["image_b64"] = base64.b64encode(stamped).decode("ascii")
            payload["mime_type"] = "image/jpeg"
        return payload, status

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_ai_usage_reset(request: Request) -> JSONResponse:
    def _run():
        d = _load_ai_usage()
        ym = datetime.now().strftime("%Y-%m")
        d.setdefault("months", {})[ym] = {"text_calls": 0, "image_calls": 0, "estimated_eur": 0.0}
        _save_ai_usage(d)
        return {"ok": True, "ai_usage": _current_ai_usage_summary()}

    return JSONResponse(await anyio.to_thread.run_sync(_run))


async def api_ai_instagram_post(request: Request) -> JSONResponse:
    body = await request.json()
    title = str(body.get("title") or "").strip()
    price = body.get("price") or ""
    description = str(body.get("description") or "").strip()
    image_url = str(body.get("image_url") or "").strip()
    fmt = str(body.get("format") or "feed").strip().lower()
    watermark = bool(body.get("watermark", True))

    def _run():
        prompt = (
            f"Redacta un texto corto, atractivo y profesional para publicar en Instagram ({'Historia/Story' if fmt == 'story' else 'Post de Feed'}) "
            "de la marca 'SBFORMA' en España.\n"
            f"Producto: {title} ({price} €)\n"
            f"Detalles: {description[:400]}\n\n"
            "Incluye:\n"
            "- Un gancho llamativo con 1-2 emojis.\n"
            "- 2-3 puntos clave breves.\n"
            "- Llamada a la acción: '📩 Escríbeme por DM o encuéntralo en mi perfil de Wallapop (link en bio). ¡También hago encargos 3D a medida!'\n"
            "- Al final, 10 hashtags virales de impresión 3D y ventas en España (#SBFORMA #Impresion3D #BambuLab #RegalosOriginales ...).\n"
            "Devuelve SOLO el texto listo para copiar y pegar."
        )
        txt_res, _ = _call_gemini_sync([{"text": prompt}], False)
        caption = txt_res.get("text") if txt_res.get("ok") else f"✨ {title} ({price} €)\n\n📩 Escríbeme por DM o encuéntralo en mi perfil de Wallapop.\n#SBFORMA #Impresion3D #Wallapop"

        img_b64 = ""
        mime_type = "image/jpeg"
        if image_url:
            try:
                req = urllib.request.Request(image_url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=20) as resp:
                    src_bytes = resp.read()
                style = "lifestyle" if fmt == "story" else "studio"
                gen_res, _ = _call_gemini_image_sync(src_bytes, "image/jpeg", style)
                if gen_res.get("ok") and gen_res.get("image_b64"):
                    out_bytes = base64.b64decode(gen_res["image_b64"])
                    if watermark:
                        out_bytes = _apply_watermark_bytes(out_bytes)
                    img_b64 = base64.b64encode(out_bytes).decode("ascii")
                else:
                    if watermark:
                        src_bytes = _apply_watermark_bytes(src_bytes)
                    img_b64 = base64.b64encode(src_bytes).decode("ascii")
            except Exception:
                pass
        return {"ok": True, "caption": caption, "image_b64": img_b64, "mime_type": mime_type}, 200

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_ai_quote_message(request: Request) -> JSONResponse:
    body = await request.json()
    title = str(body.get("title") or "la pieza").strip()
    price = body.get("price") or 0
    hours = body.get("print_hours") or 0
    material = str(body.get("material") or "PLA").strip()

    if not _gemini_key():
        return JSONResponse(
            {
                "ok": True,
                "text": f"¡Hola! El presupuesto para {title} impreso en {material} sería de {price} €. En 24-48h lo tendrías listo, dime si te encaja 😊",
            }
        )

    prompt = (
        f"Redacta un mensaje corto, cercano y profesional para Wallapop España dando presupuesto de impresión 3D:\n"
        f"- Pieza: {title}\n"
        f"- Precio: {price} €\n"
        f"- Material: {material}\n"
        f"- Tiempo de impresión aprox.: {hours} h\n"
        "Devuelve solo el mensaje listo para enviar (1-3 frases, con 1 emoji como mucho, sin comillas)."
    )
    payload, status = await anyio.to_thread.run_sync(_call_gemini_sync, [{"text": prompt}], False)
    return JSONResponse(payload, status_code=status)


async def api_dismiss_cold(request: Request) -> JSONResponse:
    conv_id = request.path_params["conv_id"]

    def _run():
        cur = _dismissed_cold()
        if conv_id not in cur:
            cur.append(conv_id)
        _save_settings({"dismissed_cold": cur[-300:]})
        return {"ok": True}

    return JSONResponse(await anyio.to_thread.run_sync(_run))


async def api_bulk_reply(request: Request) -> JSONResponse:
    body = await request.json()
    conv_ids = body.get("conversation_ids") or []
    message = str(body.get("message", "")).strip()
    if not conv_ids or not message:
        return JSONResponse({"ok": False, "error": "Selecciona al menos un chat y escribe un mensaje."}, status_code=400)

    def _run():
        client = _get_client()
        sent = 0
        failed = []
        for cid in conv_ids[:15]:
            try:
                resp = client.reply_to_conversation(str(cid), message)
                if resp.ok:
                    sent += 1
                else:
                    failed.append({"id": cid, "error": resp.error_reason or f"HTTP {resp.status}"})
            except Exception as exc:
                failed.append({"id": cid, "error": str(exc)})
        return {"ok": sent > 0, "sent": sent, "failed": failed}, 200

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


# --- AI Endpoints ---

_TONE_PROMPTS = {
    "amable": "Tono cercano, amable y natural.",
    "seguimiento": "Haz un seguimiento corto y educado preguntando si sigue interesado/a en el artículo.",
    "firme": "Rechaza rebajas excesivas con educación, defendiendo que el precio ya está muy ajustado.",
    "quedada": "Propón quedar en persona o hacer envío por Wallapop de forma práctica y rápida.",
}

_LOCAL_FALLBACKS = {
    "amable": "¡Hola! Sí, sigue disponible. Cualquier duda me dices 😊",
    "seguimiento": "¡Hola! Qué tal, ¿al final sigues interesado/a en {item}? Sigue disponible, cualquier cosa me dices 😊",
    "firme": "¡Hola! Lo siento pero el precio ya está muy ajustado y no puedo bajarlo tanto. Si te encaja así me dices 😊",
    "quedada": "¡Perfecto! Podemos quedar en persona o si prefieres te lo puedo enviar por Wallapop. ¿Cómo te viene mejor? 👌",
}


async def api_ai_suggest(request: Request) -> JSONResponse:
    body = await request.json()
    item_title = str(body.get("item_title", "el artículo"))
    item_price = body.get("item_price", "")
    buyer_name = str(body.get("buyer_name", "el comprador"))
    tone = str(body.get("tone", "amable")).strip().lower()
    instruction = str(body.get("instruction", "")).strip()
    messages = body.get("messages", [])[-10:]

    if not _ai_active():
        tpl = _LOCAL_FALLBACKS.get(tone, _LOCAL_FALLBACKS["amable"])
        return JSONResponse(
            {
                "ok": True,
                "suggestion": tpl.format(item=item_title),
                "mode": "template",
            }
        )

    transcript = "\n".join(
        f"{'Yo' if m.get('from_self') else buyer_name}: {m.get('text', '')}"
        for m in messages
        if m.get("text")
    )
    tone_desc = _TONE_PROMPTS.get(tone, _TONE_PROMPTS["amable"])
    ams_colors = await anyio.to_thread.run_sync(_bambu_ams_colors_summary_sync)
    ams_hint = f"Colores/filamentos disponibles ahora en la impresora 3D: {ams_colors}. " if ams_colors else ""
    prompt = (
        f"Eres el vendedor de '{item_title}' ({item_price} €) en Wallapop (España). "
        f"{tone_desc} "
        f"{ams_hint}"
        "Si el comprador pide tu WhatsApp o número de teléfono, puedes facilitarle el 641112426. "
        "Redacta una respuesta corta (1-2 frases), natural y lista para enviar en español de España, "
        "sin comillas ni explicaciones.\n"
    )
    if instruction:
        prompt += f"Instrucción adicional: {instruction}\n"
    prompt += f"\nÚltimos mensajes:\n{transcript}\n\nRespuesta:"

    payload, status = await anyio.to_thread.run_sync(_call_gemini_sync, [{"text": prompt}], False)
    if payload.get("ok"):
        return JSONResponse({"ok": True, "suggestion": payload["text"], "mode": "ai"})
    return JSONResponse(payload, status_code=status)


_LEAF_CATEGORIES_CACHE: list[dict[str, str]] = []


def _get_leaf_categories_sync() -> list[dict[str, str]]:
    global _LEAF_CATEGORIES_CACHE
    if _LEAF_CATEGORIES_CACHE:
        return _LEAF_CATEGORIES_CACHE
    client = _get_client()
    cats = client.categories()
    leaves: list[dict[str, str]] = []

    def walk(node: dict[str, Any], path: list[str]) -> None:
        name = str(node.get("name") or "").strip()
        p = path + ([name] if name else [])
        subs = node.get("subcategories") or []
        if not subs:
            cid = str(node.get("id") or "").strip()
            if cid and p:
                leaves.append({"id": cid, "path": " › ".join(p)})
        else:
            for s in subs:
                if isinstance(s, dict):
                    walk(s, p)

    for cat in cats:
        if isinstance(cat, dict):
            walk(cat, [])
    if leaves:
        _LEAF_CATEGORIES_CACHE = leaves
    return leaves


async def api_ai_describe_photo(request: Request) -> JSONResponse:
    form = await request.form()
    upload = form.get("photo")
    hint = str(form.get("hint", "")).strip()
    grams_raw = str(form.get("grams", "")).strip().replace(",", ".")
    grams: float | None = None
    if grams_raw:
        try:
            g_val = float(grams_raw)
            if g_val > 0:
                grams = round(g_val, 1)
        except Exception:
            grams = None
    if not upload or not hasattr(upload, "read"):
        return JSONResponse({"ok": False, "error": "Adjunta primero una foto."}, status_code=400)
    raw = await upload.read()
    if not raw:
        return JSONResponse({"ok": False, "error": "La imagen está vacía."}, status_code=400)
    mime = getattr(upload, "content_type", None) or "image/jpeg"
    b64 = base64.b64encode(raw).decode("ascii")

    try:
        leaves = await anyio.to_thread.run_sync(_get_leaf_categories_sync)
    except Exception:
        leaves = []

    leaf_map = {c["id"]: c["path"] for c in leaves}
    taxonomy_text = "\n".join(f"{c['id']}: {c['path']}" for c in leaves)

    cost_info: dict[str, Any] | None = None
    if grams is not None:
        rates = await anyio.to_thread.run_sync(lambda: _load_orders_3d()["rates"])
        fil_eur_kg = float(rates.get("filament_eur_kg", 11.0))
        elec_eur_h = float(rates.get("electricity_eur_h", 0.06))
        wear_eur_h = float(rates.get("wear_eur_h", 0.15))
        labor_eur_h = float(rates.get("labor_eur_h", 10.0))
        pack_eur = float(rates.get("packaging_eur", 0.50))

        c_fil = round((grams / 1000.0) * fil_eur_kg, 2)
        est_hours = max(0.3, round(grams / 30.0, 1))
        c_machine = round(est_hours * (elec_eur_h + wear_eur_h), 2)
        c_labor = round((10.0 / 60.0) * labor_eur_h, 2)
        total_cost = round(c_fil + c_machine + c_labor + pack_eur, 2)
        cost_info = {
            "grams": grams,
            "filament_eur_kg": fil_eur_kg,
            "filament_cost": c_fil,
            "est_hours": est_hours,
            "machine_cost": c_machine,
            "labor_cost": c_labor,
            "packaging_cost": round(pack_eur, 2),
            "total_cost": total_cost,
        }

    price_instruction = (
        "- price: número entero sugerido en euros para venta en Wallapop España de esta pieza impresa en 3D "
        "(calculado teniendo en cuenta los gramos de filamento y el coste real de producción indicados abajo, "
        "añadiendo un margen comercial rentable y competitivo para impresión 3D)\n"
        if cost_info is not None
        else "- price: número entero sugerido en euros (precio realista de segunda mano en España)\n"
    )

    prompt = (
        "Analiza esta foto de un artículo que quiero vender en Wallapop España. "
        "Elige la subcategoría hoja MÁS EXACTA de la lista oficial de categorías de Wallapop que aparece abajo "
        "(usa EXCLUSIVAMENTE IDs numéricos de esa lista).\n"
        "Devuelve EXCLUSIVAMENTE un objeto JSON con estas claves exactas:\n"
        "- title: título atractivo y claro en español (MÁXIMO 48 caracteres)\n"
        "- description: descripción completa, cuidada y muy vendedora para Wallapop España (MÁXIMO 580 caracteres en total), usando saltos de línea e iconos/emojis de forma limpia y ordenada (sin exagerar). Estructura recomendada:\n"
        "  1) Frase inicial llamativa describiendo el producto.\n"
        "  2) Lista con iconos (✨, 🎨, ✅, 📦) con detalles visibles (diseño, materiales/colores, usos ideales, estado).\n"
        "  3) Cierre cercano indicando envío rápido o recogida en mano y 'Cualquier duda pregúntame sin compromiso 😊'.\n"
        "  4) Última línea con 5 a 8 #hashtags relevantes en español en minúsculas para mejorar búsquedas en Wallapop (ej. #impresion3d #organizador #hogar #regalo).\n"
        "  No inventes medidas ni marcas que no se vean en la foto.\n"
        + price_instruction
        + "- condition: uno de ['new', 'as_good_as_new', 'good', 'fair', 'has_given_it_all']\n"
        "- category_leaf_id: string con el ID numérico exacto de la categoría hoja más precisa\n"
        "- category_alternatives: array de hasta 3 IDs numéricos exactos (strings) de las mejores categorías hoja ordenadas de mejor a peor\n"
        "- max_weight_kg: entero entre [1, 2, 5, 10, 20, 30] con el tramo de envío más pequeño/barato donde quepa el objeto (1 = paquete pequeño 0-1kg, 2 = 1-2kg, 5 = mediano 2-5kg, 10 = grande 5-10kg, 20/30 = voluminoso)\n"
    )
    if cost_info is not None:
        g_str = str(int(cost_info["grams"])) if cost_info["grams"] == int(cost_info["grams"]) else str(cost_info["grams"])
        prompt += (
            f"\nDatos de fabricación 3D del vendedor (ÚSALOS para calcular un precio mucho más preciso):\n"
            f"- Es una pieza fabricada mediante impresión 3D por el vendedor (usa condition='new' salvo que se indique lo contrario).\n"
            f"- Consumo real de material: {g_str} g de filamento ({cost_info['filament_eur_kg']:.2f} €/kg → {cost_info['filament_cost']:.2f} €).\n"
            f"- Coste total estimado de producción: {cost_info['total_cost']:.2f} € "
            f"(filamento {cost_info['filament_cost']:.2f} € + luz/desgaste ~{cost_info['est_hours']} h: {cost_info['machine_cost']:.2f} € "
            f"+ ~10 min acabado/gestión: {cost_info['labor_cost']:.2f} € + embalaje {cost_info['packaging_cost']:.2f} €).\n"
            f"- El precio 'price' (entero en €) debe cubrir cómodamente ese coste real de {cost_info['total_cost']:.2f} € y dejar "
            f"un beneficio comercial razonable y competitivo en Wallapop España según los {g_str} g, el tamaño, detalle/multicolor visible en la foto y el valor del producto.\n"
            f"- Ten también en cuenta los {g_str} g para elegir max_weight_kg (si pesa menos de 800 g y es compacto, elige 1).\n"
        )
    if hint:
        prompt += f"\nNota del vendedor: {hint}\n"
    if taxonomy_text:
        prompt += f"\nLista oficial de categorías hoja de Wallapop (ID: Ruta):\n{taxonomy_text}\n"

    parts = [
        {"text": prompt},
        {"inlineData": {"mimeType": mime, "data": b64}},
    ]
    payload, status = await anyio.to_thread.run_sync(_call_gemini_sync, parts, True)
    if payload.get("ok") and isinstance(payload.get("result"), dict):
        res = payload["result"]
        if cost_info is not None:
            res["cost_info"] = cost_info
        cid = str(res.get("category_leaf_id") or "").strip()
        alts_raw = res.get("category_alternatives") or []
        alts: list[dict[str, str]] = []
        seen: set[str] = set()
        for raw_id in [cid, *alts_raw]:
            sid = str(raw_id or "").strip()
            if sid in leaf_map and sid not in seen:
                seen.add(sid)
                alts.append({"id": sid, "path": leaf_map[sid]})
        if alts:
            res["category_leaf_id"] = alts[0]["id"]
            res["category_path"] = alts[0]["path"]
            res["category_suggestions"] = alts[:3]
    return JSONResponse(payload, status_code=status)


# --- 3D Printing Orders & Cost Rates ---

def _load_orders_3d() -> dict[str, Any]:
    try:
        if ORDERS_3D_PATH.exists():
            data = json.loads(ORDERS_3D_PATH.read_text(encoding="utf-8"))
            rates = {**DEFAULT_3D_RATES, **(data.get("rates") or {})}
            return {
                "rates": rates,
                "orders": data.get("orders") or [],
                "expenses": data.get("expenses") or [],
            }
    except Exception:
        pass
    return {"rates": dict(DEFAULT_3D_RATES), "orders": [], "expenses": []}


def _save_orders_3d(data: dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ORDERS_3D_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _compute_order_metrics(order: dict[str, Any], rates: dict[str, float]) -> dict[str, Any]:
    cat = str(order.get("category") or "3d").lower()
    if cat not in ("3d", "web"):
        cat = "3d"
    grams = max(0.0, float(order.get("grams") or 0))
    print_h = max(0.0, float(order.get("print_hours") or 0))
    labor_min = max(0.0, float(order.get("labor_minutes") or 0))
    extra = max(0.0, float(order.get("extra_cost") or 0))
    price = max(0.0, float(order.get("price") or 0))

    if cat == "web":
        c_fil = 0.0
        c_elec = 0.0
        c_wear = 0.0
        c_labor = 0.0
    else:
        fil_rate = float(order.get("filament_eur_kg") or rates.get("filament_eur_kg", 11.0))
        c_fil = (grams / 1000.0) * fil_rate
        c_elec = print_h * float(rates.get("electricity_eur_h", 0.06))
        c_wear = print_h * float(rates.get("wear_eur_h", 0.15))
        c_labor = (labor_min / 60.0) * float(rates.get("labor_eur_h", 10.0))
    total_cost = round(c_fil + c_elec + c_wear + c_labor + extra, 2)
    profit = round(price - total_cost, 2)
    return {
        **order,
        "category": cat,
        "cost_breakdown": {
            "filament": round(c_fil, 2),
            "electricity": round(c_elec, 2),
            "wear": round(c_wear, 2),
            "labor": round(c_labor, 2),
            "extra": round(extra, 2),
        },
        "total_cost": total_cost,
        "profit": profit,
    }


async def api_orders_3d_list(request: Request) -> JSONResponse:
    def _run():
        data = _load_orders_3d()
        rates = data["rates"]
        enriched = [_compute_order_metrics(o, rates) for o in data["orders"]]
        enriched.sort(key=lambda x: x.get("created_at", 0), reverse=True)
        expenses = sorted(data.get("expenses") or [], key=lambda x: x.get("created_at", 0), reverse=True)

        delivered = [o for o in enriched if o.get("status") == "delivered"]
        active_or_deliv = [o for o in enriched if o.get("status") != "cancelled"]
        unpaid = [o for o in active_or_deliv if not o.get("paid", False)]

        rev_3d = round(sum(float(o.get("price") or 0) for o in delivered if o["category"] == "3d"), 2)
        rev_web = round(sum(float(o.get("price") or 0) for o in delivered if o["category"] == "web"), 2)
        total_rev = round(rev_3d + rev_web, 2)
        order_costs = round(sum(o["total_cost"] for o in delivered), 2)
        exp_total = round(sum(float(e.get("amount") or 0) for e in expenses), 2)
        total_costs = round(order_costs + exp_total, 2)
        net_profit = round(total_rev - total_costs, 2)

        summary = {
            "delivered_profit": net_profit,
            "revenue": total_rev,
            "revenue_3d": rev_3d,
            "revenue_web": rev_web,
            "order_costs": order_costs,
            "expenses_total": exp_total,
            "costs": total_costs,
            "unpaid": round(sum(float(o.get("price") or 0) for o in unpaid), 2),
            "counts": {
                "all": len(enriched),
                "3d": sum(1 for o in enriched if o["category"] == "3d"),
                "web": sum(1 for o in enriched if o["category"] == "web"),
                "expenses": len(expenses),
                "in_progress": sum(1 for o in enriched if o.get("status") in ("queued", "printing", "ready_to_ship", "shipped", "in_progress")),
                "delivered": len(delivered),
                "unpaid": len(unpaid),
                "cancelled": sum(1 for o in enriched if o.get("status") == "cancelled"),
            },
        }
        return {"ok": True, "rates": rates, "summary": summary, "orders": enriched, "expenses": expenses}

    return JSONResponse(await anyio.to_thread.run_sync(_run))


async def api_expense_save(request: Request) -> JSONResponse:
    body = await request.json()
    exp_id = request.path_params.get("exp_id")
    title = str(body.get("title") or "").strip()
    if not title:
        return JSONResponse({"ok": False, "error": "Describe el gasto (ej. Bobina PLA negro 1kg)."}, status_code=400)

    def _run():
        data = _load_orders_3d()
        now_ms = int(time.time() * 1000)
        exp = {
            "id": exp_id or secrets.token_hex(6),
            "title": title,
            "amount": round(max(0.0, float(body.get("amount") or 0)), 2),
            "grams": max(0.0, float(body.get("grams") or 0)),
            "color": str(body.get("color") or "").strip(),
            "bambu_code": str(body.get("bambu_code") or "").strip(),
            "in_stock": bool(body.get("in_stock", True)),
            "notes": str(body.get("notes") or "").strip(),
            "updated_at": now_ms,
        }
        expenses = data.setdefault("expenses", [])
        found = False
        for i, existing in enumerate(expenses):
            if existing.get("id") == exp["id"]:
                exp["created_at"] = existing.get("created_at", now_ms)
                expenses[i] = exp
                found = True
                break
        if not found:
            exp["created_at"] = now_ms
            expenses.append(exp)
        _save_orders_3d(data)
        return {"ok": True, "expense": exp}

    return JSONResponse(await anyio.to_thread.run_sync(_run))


async def api_expense_delete(request: Request) -> JSONResponse:
    exp_id = request.path_params["exp_id"]

    def _run():
        data = _load_orders_3d()
        data["expenses"] = [e for e in (data.get("expenses") or []) if e.get("id") != exp_id]
        _save_orders_3d(data)

    await anyio.to_thread.run_sync(_run)
    return JSONResponse({"ok": True})


async def api_expense_batch(request: Request) -> JSONResponse:
    body = await request.json()
    items = body.get("items") or []
    if not isinstance(items, list) or not items:
        return JSONResponse({"ok": False, "error": "No hay gastos para guardar."}, status_code=400)

    def _run():
        data = _load_orders_3d()
        now_ms = int(time.time() * 1000)
        expenses = data.setdefault("expenses", [])
        added = 0
        for idx, it in enumerate(items[:50]):
            title = str(it.get("title") or "").strip()
            if not title:
                continue
            expenses.append(
                {
                    "id": secrets.token_hex(6),
                    "title": title,
                    "amount": round(max(0.0, float(it.get("amount") or 0)), 2),
                    "grams": max(0.0, float(it.get("grams") or 0)),
                    "color": str(it.get("color") or "").strip(),
                    "bambu_code": str(it.get("bambu_code") or "").strip(),
                    "in_stock": bool(it.get("in_stock", True)),
                    "notes": str(it.get("notes") or "").strip(),
                    "created_at": now_ms + idx,
                    "updated_at": now_ms + idx,
                }
            )
            added += 1
        _save_orders_3d(data)
        return {"ok": True, "added": added}

    return JSONResponse(await anyio.to_thread.run_sync(_run))


async def api_ai_scan_expenses(request: Request) -> JSONResponse:
    form = await request.form()
    upload = form.get("photo")
    if not upload or not hasattr(upload, "read"):
        return JSONResponse({"ok": False, "error": "Adjunta una captura o foto de factura."}, status_code=400)
    raw = await upload.read()
    if not raw:
        return JSONResponse({"ok": False, "error": "La imagen está vacía."}, status_code=400)
    mime = getattr(upload, "content_type", None) or "image/jpeg"
    b64 = base64.b64encode(raw).decode("ascii")

    prompt = (
        "Analiza esta captura de pedido, ticket o factura (por ejemplo de Bambu Lab, Amazon o tienda de impresión 3D).\n"
        "Extrae CADA producto o gasto que aparezca en la imagen.\n"
        "REGLAS IMPORTANTES:\n"
        "- Usa SIEMPRE el precio FINAL pagado (el precio rebajado / oferta combinada, por ejemplo 10.77), NUNCA el precio tachado original.\n"
        "- Si hay cantidad > 1 (ej. x2), incluye '(x2)' en el título y multiplica el importe y los gramos por esa cantidad.\n"
        "- Para filamentos, combina tipo + color + código si sale, ej: 'PLA Basic Marrón cacao (10802)' o 'PLA Matte Azul Marino (11600)'.\n"
        "- Convierte 1 kg a 1000 en 'grams' (si no aplica peso en gramos, pon 0).\n"
        "- En 'notes' pon la marca/tienda si se deduce (ej. 'Bambu Lab', 'Amazon', 'Sunlu') o vacío.\n\n"
        "Devuelve EXCLUSIVAMENTE un objeto JSON con la clave 'items', que sea una lista de objetos con:\n"
        "- title: string\n"
        "- amount: number (con 2 decimales, ej. 10.77)\n"
        "- grams: number (entero en gramos, ej. 1000)\n"
        "- color: string (ej. 'PLA Basic Marrón cacao', o vacío si no es filamento)\n"
        "- bambu_code: string (código numérico de Bambu Lab ej. '10802', o vacío)\n"
        "- notes: string\n"
    )
    parts = [
        {"inline_data": {"mime_type": mime, "data": b64}},
        {"text": prompt},
    ]
    payload, status = await anyio.to_thread.run_sync(_call_gemini_sync, parts, True)
    return JSONResponse(payload, status_code=status)


async def api_orders_3d_rates(request: Request) -> JSONResponse:
    body = await request.json()

    def _run():
        data = _load_orders_3d()
        for k in DEFAULT_3D_RATES:
            if k in body and body[k] is not None and str(body[k]).strip() != "":
                data["rates"][k] = max(0.0, float(body[k]))
        _save_orders_3d(data)
        return {"ok": True, "rates": data["rates"]}

    return JSONResponse(await anyio.to_thread.run_sync(_run))


async def api_orders_3d_save(request: Request) -> JSONResponse:
    body = await request.json()
    order_id = request.path_params.get("order_id")
    title = str(body.get("title") or "").strip()
    if not title:
        return JSONResponse({"ok": False, "error": "Escribe el nombre del pedido."}, status_code=400)

    def _run():
        data = _load_orders_3d()
        now_ms = int(time.time() * 1000)
        status_val = str(body.get("status") or "queued")
        if status_val not in ("queued", "printing", "ready_to_ship", "shipped", "in_progress", "delivered", "cancelled"):
            status_val = "queued"
        cat_val = str(body.get("category") or "3d").lower()
        if cat_val not in ("3d", "web"):
            cat_val = "3d"
        record = {
            "id": order_id or secrets.token_hex(6),
            "category": cat_val,
            "title": title,
            "client": str(body.get("client") or "").strip(),
            "notes": str(body.get("notes") or "").strip(),
            "price": max(0.0, float(body.get("price") or 0)),
            "grams": max(0.0, float(body.get("grams") or 0)),
            "print_hours": max(0.0, float(body.get("print_hours") or 0)),
            "filament_type": str(body.get("filament_type") or "").strip(),
            "filament_eur_kg": float(body["filament_eur_kg"]) if body.get("filament_eur_kg") not in (None, "", 0, "0") else None,
            "labor_minutes": max(0.0, float(body.get("labor_minutes") or 0)),
            "extra_cost": max(0.0, float(body.get("extra_cost") or 0)),
            "status": status_val,
            "paid": bool(body.get("paid", False)),
            "updated_at": now_ms,
        }
        orders = data["orders"]
        found = False
        for i, existing in enumerate(orders):
            if existing.get("id") == record["id"]:
                record["created_at"] = existing.get("created_at", now_ms)
                if existing.get("linked_prints"):
                    record["linked_prints"] = existing["linked_prints"]
                if existing.get("sale_id"):
                    record["sale_id"] = existing["sale_id"]
                orders[i] = record
                found = True
                break
        if not found:
            record["created_at"] = now_ms
            orders.append(record)
        _save_orders_3d(data)
        return {"ok": True, "order": _compute_order_metrics(record, data["rates"])}

    return JSONResponse(await anyio.to_thread.run_sync(_run))


async def api_orders_3d_delete(request: Request) -> JSONResponse:
    order_id = request.path_params["order_id"]

    def _run():
        data = _load_orders_3d()
        data["orders"] = [o for o in data["orders"] if o.get("id") != order_id]
        _save_orders_3d(data)

    await anyio.to_thread.run_sync(_run)
    return JSONResponse({"ok": True})


async def api_ai_best_time(request: Request) -> JSONResponse:
    body = await request.json()
    title = str(body.get("title", "")).strip()
    category = str(body.get("category_path", "")).strip()
    price = body.get("price", "")
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M (%A)")
    prompt = (
        f"Fecha y hora actual en España: {now_str}.\n"
        f"Quiero programar la publicación en Wallapop España de: '{title or 'artículo'}' "
        f"(categoría: {category or 'general'}, precio: {price or '?'} €).\n"
        "Recomienda la MEJOR fecha y hora futura (en los próximos 1-4 días, en horario de España) "
        "cuando más compradores de este tipo de artículo navegan por Wallapop.\n"
        "Devuelve EXCLUSIVAMENTE un JSON con:\n"
        "- publish_at: string en formato exacto 'YYYY-MM-DDTHH:MM' (debe ser posterior a la hora actual)\n"
        "- reason: explicación breve en español (1 frase) de por qué es buena hora.\n"
    )
    payload, status = await anyio.to_thread.run_sync(_call_gemini_sync, [{"text": prompt}], True)
    return JSONResponse(payload, status_code=status)


async def api_ai_enhance_photo(request: Request) -> JSONResponse:
    form = await request.form()
    upload = form.get("photo")
    style = str(form.get("style") or "studio").strip().lower()
    watermark = str(form.get("watermark", "false")).lower() in ("1", "true", "yes", "on")
    if not upload or not hasattr(upload, "read"):
        return JSONResponse({"ok": False, "error": "Sube primero al menos una foto del producto."}, status_code=400)
    raw = await upload.read()
    if not raw:
        return JSONResponse({"ok": False, "error": "La imagen está vacía."}, status_code=400)
    mime = getattr(upload, "content_type", None) or "image/jpeg"

    def _run():
        payload, status = _call_gemini_image_sync(raw, mime, style)
        if watermark and payload.get("ok") and payload.get("image_b64"):
            stamped = _apply_watermark_bytes(base64.b64decode(payload["image_b64"]))
            payload["image_b64"] = base64.b64encode(stamped).decode("ascii")
            payload["mime_type"] = "image/jpeg"
        return payload, status

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_ai_usage_reset(request: Request) -> JSONResponse:
    def _run():
        d = _load_ai_usage()
        ym = datetime.now().strftime("%Y-%m")
        d.setdefault("months", {})[ym] = {"text_calls": 0, "image_calls": 0, "estimated_eur": 0.0}
        _save_ai_usage(d)
        return {"ok": True, "ai_usage": _current_ai_usage_summary()}

    return JSONResponse(await anyio.to_thread.run_sync(_run))


async def api_ai_instagram_post(request: Request) -> JSONResponse:
    body = await request.json()
    title = str(body.get("title") or "").strip()
    price = body.get("price") or ""
    description = str(body.get("description") or "").strip()
    image_url = str(body.get("image_url") or "").strip()
    fmt = str(body.get("format") or "feed").strip().lower()
    watermark = bool(body.get("watermark", True))

    def _run():
        prompt = (
            f"Redacta un texto corto, atractivo y profesional para publicar en Instagram ({'Historia/Story' if fmt == 'story' else 'Post de Feed'}) "
            "de la marca 'SBFORMA' en España.\n"
            f"Producto: {title} ({price} €)\n"
            f"Detalles: {description[:400]}\n\n"
            "Incluye:\n"
            "- Un gancho llamativo con 1-2 emojis.\n"
            "- 2-3 puntos clave breves.\n"
            "- Llamada a la acción: '📩 Escríbeme por DM o encuéntralo en mi perfil de Wallapop (link en bio). ¡También hago encargos 3D a medida!'\n"
            "- Al final, 10 hashtags virales de impresión 3D y ventas en España (#SBFORMA #Impresion3D #BambuLab #RegalosOriginales ...).\n"
            "Devuelve SOLO el texto listo para copiar y pegar."
        )
        txt_res, _ = _call_gemini_sync([{"text": prompt}], False)
        caption = txt_res.get("text") if txt_res.get("ok") else f"✨ {title} ({price} €)\n\n📩 Escríbeme por DM o encuéntralo en mi perfil de Wallapop.\n#SBFORMA #Impresion3D #Wallapop"

        img_b64 = ""
        mime_type = "image/jpeg"
        if image_url:
            try:
                req = urllib.request.Request(image_url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=20) as resp:
                    src_bytes = resp.read()
                style = "lifestyle" if fmt == "story" else "studio"
                gen_res, _ = _call_gemini_image_sync(src_bytes, "image/jpeg", style)
                if gen_res.get("ok") and gen_res.get("image_b64"):
                    out_bytes = base64.b64decode(gen_res["image_b64"])
                    if watermark:
                        out_bytes = _apply_watermark_bytes(out_bytes)
                    img_b64 = base64.b64encode(out_bytes).decode("ascii")
                else:
                    if watermark:
                        src_bytes = _apply_watermark_bytes(src_bytes)
                    img_b64 = base64.b64encode(src_bytes).decode("ascii")
            except Exception:
                pass
        return {"ok": True, "caption": caption, "image_b64": img_b64, "mime_type": mime_type}, 200

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_scheduled_list(request: Request) -> JSONResponse:
    jobs = await anyio.to_thread.run_sync(_load_scheduled_jobs)
    out = [
        {k: v for k, v in j.items() if k != "photo_paths"}
        for j in reversed(jobs)
    ]
    return JSONResponse({"ok": True, "jobs": out})


async def api_scheduled_create(request: Request) -> JSONResponse:
    form = await request.form()
    title = str(form.get("title", "")).strip()
    description = str(form.get("description", "")).strip()
    price_raw = str(form.get("price", "")).strip()
    condition = str(form.get("condition", "good")).strip() or "good"
    category_leaf_id = str(form.get("category_leaf_id", "10088")).strip() or "10088"
    category_path = str(form.get("category_path", "")).strip()
    shipping_allowed = str(form.get("shipping_allowed", "true")).lower() in ("true", "1", "yes", "on")
    max_weight_kg = int(str(form.get("max_weight_kg", "1") or "1"))
    publish_at = str(form.get("publish_at", "")).strip()
    target_profiles = str(form.get("target_profiles", "all") or "all").strip()

    if not title or not price_raw or not publish_at:
        return JSONResponse({"ok": False, "error": "Título, precio y fecha/hora son obligatorios."}, status_code=400)
    try:
        dt = datetime.fromisoformat(publish_at)
        publish_ts = dt.timestamp()
    except Exception:
        return JSONResponse({"ok": False, "error": "Formato de fecha/hora inválido."}, status_code=400)

    photos = form.getlist("photos")
    if not photos:
        return JSONResponse({"ok": False, "error": "Sube al menos una foto del artículo."}, status_code=400)

    job_id = secrets.token_hex(6)
    job_dir = SCHEDULED_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    photo_paths: list[str] = []
    for idx, upload in enumerate(photos):
        if not hasattr(upload, "read"):
            continue
        raw_bytes = await upload.read()
        if not raw_bytes:
            continue
        ext = Path(getattr(upload, "filename", "photo.jpg") or "photo.jpg").suffix.lower()
        if ext not in (".jpg", ".jpeg", ".png", ".webp"):
            ext = ".jpg"
        dest = job_dir / f"photo_{idx}{ext}"
        dest.write_bytes(raw_bytes)
        photo_paths.append(str(dest))

    if not photo_paths:
        shutil.rmtree(job_dir, ignore_errors=True)
        return JSONResponse({"ok": False, "error": "No se recibieron imágenes válidas."}, status_code=400)

    job = {
        "id": job_id,
        "title": title,
        "description": description,
        "price": float(price_raw),
        "condition": condition,
        "category_leaf_id": category_leaf_id,
        "category_path": category_path,
        "shipping_allowed": shipping_allowed,
        "max_weight_kg": max_weight_kg,
        "publish_at": publish_at,
        "publish_at_ts": publish_ts,
        "photos_count": len(photo_paths),
        "photo_paths": photo_paths,
        "target_profiles": target_profiles,
        "status": "pending",
        "created_at": int(time.time() * 1000),
    }

    def _save():
        jobs = _load_scheduled_jobs()
        jobs.append(job)
        _save_scheduled_jobs(jobs)

    await anyio.to_thread.run_sync(_save)
    return JSONResponse({"ok": True, "id": job_id, "publish_at": publish_at})


async def api_scheduled_delete(request: Request) -> JSONResponse:
    job_id = request.path_params["job_id"]

    def _run():
        jobs = _load_scheduled_jobs()
        kept = [j for j in jobs if j.get("id") != job_id]
        _save_scheduled_jobs(kept)
        shutil.rmtree(SCHEDULED_DIR / job_id, ignore_errors=True)

    await anyio.to_thread.run_sync(_run)
    return JSONResponse({"ok": True})


async def api_scheduled_run_now(request: Request) -> JSONResponse:
    job_id = request.path_params["job_id"]

    def _run():
        jobs = _load_scheduled_jobs()
        for job in jobs:
            if job.get("id") == job_id:
                ok, msg = _execute_scheduled_job_sync(job)
                job["status"] = "published" if ok else "failed"
                job["result_message"] = msg
                job["executed_at"] = int(time.time() * 1000)
                if ok:
                    shutil.rmtree(SCHEDULED_DIR / job_id, ignore_errors=True)
                _save_scheduled_jobs(jobs)
                return {"ok": ok, "message": msg}, (200 if ok else 400)
        return {"ok": False, "error": "Anuncio programado no encontrado"}, 404

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_ai_improve_item(request: Request) -> JSONResponse:
    body = await request.json()
    title = str(body.get("title", "")).strip()
    description = str(body.get("description", "")).strip()
    price = body.get("price", "")

    prompt = (
        "Optimiza el SEO y el atractivo comercial de este anuncio de Wallapop España para multiplicar visitas y ventas.\n"
        "REGLAS SEO WALLAPOP:\n"
        "- Pon las palabras clave más buscadas al principio del título (MÁXIMO 48 caracteres).\n"
        "- Estructura visual limpia con saltos de línea e iconos con buen gusto (✨, ✅, 📦, 💬), sin inventar datos falsos.\n"
        "- Incluye sinónimos naturales de búsqueda en la descripción, cierre cercano indicando envío rápido o recogida en mano y una última línea con 5 a 8 #hashtags relevantes en español (ej. #impresion3d #organizador #hogar #regalo).\n"
        "Devuelve EXCLUSIVAMENTE JSON con:\n"
        "- title: título SEO optimizado en español (MÁXIMO 48 caracteres)\n"
        "- description: descripción mejorada y persuasiva en español con #hashtags al final (MÁXIMO 580 caracteres en total)\n\n"
        f"Título actual: {title}\n"
        f"Precio actual: {price} €\n"
        f"Descripción actual: {description}\n"
    )
    payload, status = await anyio.to_thread.run_sync(_call_gemini_sync, [{"text": prompt}], True)
    return JSONResponse(payload, status_code=status)


async def api_ai_enhance_photo(request: Request) -> JSONResponse:
    form = await request.form()
    upload = form.get("photo")
    style = str(form.get("style") or "studio").strip().lower()
    watermark = str(form.get("watermark", "false")).lower() in ("1", "true", "yes", "on")
    if not upload or not hasattr(upload, "read"):
        return JSONResponse({"ok": False, "error": "Sube primero al menos una foto del producto."}, status_code=400)
    raw = await upload.read()
    if not raw:
        return JSONResponse({"ok": False, "error": "La imagen está vacía."}, status_code=400)
    mime = getattr(upload, "content_type", None) or "image/jpeg"

    def _run():
        payload, status = _call_gemini_image_sync(raw, mime, style)
        if watermark and payload.get("ok") and payload.get("image_b64"):
            stamped = _apply_watermark_bytes(base64.b64decode(payload["image_b64"]))
            payload["image_b64"] = base64.b64encode(stamped).decode("ascii")
            payload["mime_type"] = "image/jpeg"
        return payload, status

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_ai_usage_reset(request: Request) -> JSONResponse:
    def _run():
        d = _load_ai_usage()
        ym = datetime.now().strftime("%Y-%m")
        d.setdefault("months", {})[ym] = {"text_calls": 0, "image_calls": 0, "estimated_eur": 0.0}
        _save_ai_usage(d)
        return {"ok": True, "ai_usage": _current_ai_usage_summary()}

    return JSONResponse(await anyio.to_thread.run_sync(_run))


async def api_ai_instagram_post(request: Request) -> JSONResponse:
    body = await request.json()
    title = str(body.get("title") or "").strip()
    price = body.get("price") or ""
    description = str(body.get("description") or "").strip()
    image_url = str(body.get("image_url") or "").strip()
    fmt = str(body.get("format") or "feed").strip().lower()
    watermark = bool(body.get("watermark", True))

    def _run():
        prompt = (
            f"Redacta un texto corto, atractivo y profesional para publicar en Instagram ({'Historia/Story' if fmt == 'story' else 'Post de Feed'}) "
            "de la marca 'SBFORMA' en España.\n"
            f"Producto: {title} ({price} €)\n"
            f"Detalles: {description[:400]}\n\n"
            "Incluye:\n"
            "- Un gancho llamativo con 1-2 emojis.\n"
            "- 2-3 puntos clave breves.\n"
            "- Llamada a la acción: '📩 Escríbeme por DM o encuéntralo en mi perfil de Wallapop (link en bio). ¡También hago encargos 3D a medida!'\n"
            "- Al final, 10 hashtags virales de impresión 3D y ventas en España (#SBFORMA #Impresion3D #BambuLab #RegalosOriginales ...).\n"
            "Devuelve SOLO el texto listo para copiar y pegar."
        )
        txt_res, _ = _call_gemini_sync([{"text": prompt}], False)
        caption = txt_res.get("text") if txt_res.get("ok") else f"✨ {title} ({price} €)\n\n📩 Escríbeme por DM o encuéntralo en mi perfil de Wallapop.\n#SBFORMA #Impresion3D #Wallapop"

        img_b64 = ""
        mime_type = "image/jpeg"
        if image_url:
            try:
                req = urllib.request.Request(image_url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=20) as resp:
                    src_bytes = resp.read()
                style = "lifestyle" if fmt == "story" else "studio"
                gen_res, _ = _call_gemini_image_sync(src_bytes, "image/jpeg", style)
                if gen_res.get("ok") and gen_res.get("image_b64"):
                    out_bytes = base64.b64decode(gen_res["image_b64"])
                    if watermark:
                        out_bytes = _apply_watermark_bytes(out_bytes)
                    img_b64 = base64.b64encode(out_bytes).decode("ascii")
                else:
                    if watermark:
                        src_bytes = _apply_watermark_bytes(src_bytes)
                    img_b64 = base64.b64encode(src_bytes).decode("ascii")
            except Exception:
                pass
        return {"ok": True, "caption": caption, "image_b64": img_b64, "mime_type": mime_type}, 200

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


# --- My Items (Listings) ---

async def api_items(request: Request) -> JSONResponse:
    force = str(request.query_params.get("force") or "").lower() in ("1", "true", "yes")

    def _run():
        global _ITEMS_LIST_CACHE
        try:
            now = time.time()
            cached_ts, cached_list = _ITEMS_LIST_CACHE
            if not force and cached_list and (now - cached_ts) < _ITEMS_LIST_TTL:
                items_out = [dict(x) for x in cached_list]
            else:
                client = _get_client()
                user_hash = _extract_user_hash(client)
                items_out = []
                if user_hash:
                    raw_items = client.seller_items(user_hash, pages=3, max_items=100)
                    for it in raw_items:
                        imgs = getattr(it, "images", None) or []
                        img_url = ""
                        if imgs:
                            first = imgs[0]
                            img_url = first if isinstance(first, str) else (
                                first.get("urls", {}).get("medium")
                                or first.get("medium")
                                or first.get("original")
                                or ""
                            )
                        created_ms, age_days = _parse_created_at_ms(getattr(it, "created_at", ""))
                        item_url = str(getattr(it, "url", "") or "").strip()
                        web_slug = str(getattr(it, "web_slug", "") or "").strip()
                        if not item_url and web_slug:
                            item_url = f"https://es.wallapop.com/item/{web_slug}"
                        items_out.append(
                            {
                                "id": getattr(it, "id", None) or getattr(it, "item_id", ""),
                                "title": getattr(it, "title", ""),
                                "description": getattr(it, "description", ""),
                                "price": float(getattr(it, "price", 0) or 0),
                                "currency": getattr(it, "currency", "EUR"),
                                "reserved": bool(getattr(it, "reserved", False)),
                                "sold": bool(getattr(it, "sold", False)),
                                "image_url": img_url,
                                "url": item_url,
                                "category_id": getattr(it, "category", None) or getattr(it, "category_id", None),
                                "condition": getattr(it, "condition", ""),
                                "created_at": str(getattr(it, "created_at", "") or ""),
                                "created_at_ms": created_ms,
                                "age_days": age_days,
                                "views": int(getattr(it, "views", 0) or 0),
                                "favorites": int(getattr(it, "favorites", 0) or 0),
                            }
                        )
                _ITEMS_LIST_CACHE = (now, [dict(x) for x in items_out])

            # Apply cached metrics instantaneously; refresh stale/missing ones in background!
            missing_ids: list[str] = []
            for item_dict in items_out:
                if item_dict["sold"] or not item_dict["id"]:
                    continue
                iid = str(item_dict["id"])
                entry = _ITEM_METRICS_CACHE.get(iid)
                if entry:
                    ts, m = entry
                    item_dict["views"] = m["views"]
                    item_dict["favorites"] = m["favorites"]
                    if m["created_at_ms"]:
                        item_dict["created_at_ms"] = m["created_at_ms"]
                        item_dict["age_days"] = m["age_days"]
                    if force or (now - ts) >= _ITEM_METRICS_TTL:
                        missing_ids.append(iid)
                else:
                    missing_ids.append(iid)

            if missing_ids:
                _kick_metrics_refresh(missing_ids)

            rep_cfg = _auto_republish_cfg()
            diag_count = 0
            for i in items_out:
                if i["sold"] or i["reserved"]:
                    i["diag"] = ""
                    continue
                age = i["age_days"] or 0
                views = i["views"] or 0
                favs = i["favorites"] or 0
                if favs >= 4:
                    diag = "hot_favs"
                elif age >= 7 and views < 20:
                    diag = "low_seo"
                elif views >= 40 and favs <= 1:
                    diag = "low_conv"
                elif age >= rep_cfg["days"]:
                    diag = "stale"
                else:
                    diag = "star"
                i["diag"] = diag
                if diag != "star":
                    diag_count += 1
            active = [i for i in items_out if not i["sold"] and not i["reserved"]]
            reserved = [i for i in items_out if i["reserved"] and not i["sold"]]
            sold = [i for i in items_out if i["sold"]]
            stale = [i for i in active if i["age_days"] is not None and i["age_days"] >= rep_cfg["days"]]
            total_value = round(sum(i["price"] for i in active) + sum(i["price"] for i in reserved), 2)
            return {
                "ok": True,
                "items": items_out,
                "republish_days": rep_cfg["days"],
                "metrics_pending": bool(missing_ids),
                "stats": {
                    "total": len(items_out),
                    "active": len(active),
                    "reserved": len(reserved),
                    "sold": len(sold),
                    "stale": len(stale),
                    "diag_count": diag_count,
                    "total_value": total_value,
                },
            }, 200
        except SessionError as exc:
            return {"ok": False, "error": str(exc)}, 401
        except Exception as exc:
            return {"ok": False, "error": str(exc)}, 500

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_items_apply_pack_discount(request: Request) -> JSONResponse:
    def _run():
        st_cfg = _load_settings()
        p2 = int(st_cfg.get("pack_2_pct") if st_cfg.get("pack_2_pct") is not None else 10)
        p3 = int(st_cfg.get("pack_3_pct") if st_cfg.get("pack_3_pct") is not None else 15)
        snippet = f"📦 Descuento por cantidad: 2 uds (-{p2}%) · 3 o más uds (-{p3}%). ¡Escríbeme y te preparo el pack!"
        updated = 0
        skipped = 0
        failed = 0
        last_err = ""
        for prof in _active_profiles():
            pid = prof.get("id", "primary")
            try:
                client = _get_client(pid)
                user_hash = _extract_user_hash(client)
                if not user_hash:
                    failed += 1
                    last_err = f"Sin user_hash en {prof.get('name', pid)}"
                    continue
                items = client.seller_items(user_hash, pages=3, max_items=100)
                for it in items:
                    st = str(getattr(it, "status", "") or "").lower()
                    if getattr(it, "sold", False) or st in ("sold", "inactive", "paused"):
                        continue
                    iid = str(getattr(it, "id", None) or getattr(it, "item_id", "") or "")
                    if not iid:
                        continue
                    desc = str(getattr(it, "description", "") or "").strip()
                    if not desc:
                        try:
                            full_it = client.item(iid, authed=False)
                            desc = str(getattr(full_it, "description", "") or "").strip()
                        except Exception:
                            pass
                    if "descuento por cantidad" in desc.lower():
                        skipped += 1
                        continue
                    sep = "\n\n" if desc else ""
                    max_base = 640 - len(sep) - len(snippet)
                    if max_base < 0:
                        continue
                    base_desc = desc[:max_base].rstrip()
                    new_desc = f"{base_desc}{sep}{snippet}" if base_desc else snippet
                    resp = _edit_item_safe_sync(client, iid, description=new_desc)
                    if resp.ok:
                        updated += 1
                    else:
                        failed += 1
                        last_err = resp.error_reason or f"HTTP {resp.status}"
                    time.sleep(0.5)
            except Exception as exc:
                failed += 1
                last_err = str(exc)
        _invalidate_items_cache()
        return {
            "ok": True,
            "updated": updated,
            "skipped": skipped,
            "failed": failed,
            "message": f"📦 Añadido a {updated} anuncio(s)" + (f" · {skipped} ya lo tenían" if skipped else "") + (f" · {failed} error(es): {last_err}" if failed else ""),
        }, 200

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_edit_item(request: Request) -> JSONResponse:
    item_id = request.path_params["item_id"]
    body = await request.json()

    def _run():
        try:
            client = _get_client()
            kwargs: dict[str, Any] = {}
            if body.get("title") is not None:
                kwargs["title"] = str(body["title"]).strip()[:50]
            if body.get("description") is not None:
                kwargs["description"] = str(body["description"]).strip()[:640]
            if body.get("price") is not None and str(body["price"]).strip() != "":
                kwargs["price"] = float(body["price"])
            if body.get("condition"):
                kwargs["condition"] = str(body["condition"])
            resp = _edit_item_safe_sync(client, item_id, **kwargs)
            if resp.ok:
                _invalidate_items_cache(item_id)
            return _json_from_resp(resp), (200 if resp.ok else 400)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}, 500

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_item_action(request: Request) -> JSONResponse:
    item_id = request.path_params["item_id"]
    body = await request.json()
    action = str(body.get("action", "")).strip().lower()

    def _run():
        try:
            client = _get_client()
            if action == "reserve":
                resp = client.reserve(item_id, reserved=True)
            elif action == "unreserve":
                resp = client.reserve(item_id, reserved=False)
            elif action == "sold":
                resp = client.mark_sold(item_id, sold=True)
            elif action == "unsold":
                resp = client.mark_sold(item_id, sold=False)
            elif action == "pause":
                resp = client.inactivate_item(item_id)
            elif action == "delete":
                resp = client.delete_item(item_id)
            else:
                return {"ok": False, "error": f"Acción no soportada: {action}"}, 400
            return _json_from_resp(resp), (200 if resp.ok else 400)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}, 500

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_republish_item(request: Request) -> JSONResponse:
    item_id = request.path_params["item_id"]
    try:
        body = await request.json()
    except Exception:
        body = {}

    payload, status = await anyio.to_thread.run_sync(
        _republish_item_sync,
        item_id,
        body.get("title"),
        body.get("description"),
        body.get("price"),
        bool(body.get("use_ai", False)),
    )
    return JSONResponse(payload, status_code=status)


def _extract_item_photos_list(raw: dict[str, Any]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for img in raw.get("images") or []:
        if not isinstance(img, dict) or not img.get("id"):
            continue
        urls = img.get("urls") if isinstance(img.get("urls"), dict) else img
        thumb = str(urls.get("medium") or urls.get("small") or urls.get("big") or urls.get("original") or "")
        big = str(urls.get("original") or urls.get("xlarge") or urls.get("big") or urls.get("large") or thumb)
        out.append({"id": str(img["id"]), "url": thumb, "big_url": big})
    return out


async def api_item_photos(request: Request) -> JSONResponse:
    item_id = request.path_params["item_id"]

    def _run():
        try:
            client = _get_client()
            resp = client._authed("GET", f"/items/{item_id}")
            if not resp.ok or not isinstance(resp.data, dict):
                return _json_from_resp(resp), 400
            return {"ok": True, "photos": _extract_item_photos_list(resp.data)}, 200
        except Exception as exc:
            return {"ok": False, "error": str(exc)}, 500

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_item_photos_order(request: Request) -> JSONResponse:
    item_id = request.path_params["item_id"]
    body = await request.json()
    picture_ids = [str(x).strip() for x in (body.get("picture_ids") or []) if str(x).strip()]
    if not picture_ids:
        return JSONResponse({"ok": False, "error": "El anuncio debe tener al menos 1 foto."}, status_code=400)

    def _run():
        try:
            client = _get_client()
            resp = _edit_item_safe_sync(client, item_id, picture_ids=picture_ids)
            if not resp.ok:
                return _json_from_resp(resp), 400
            _invalidate_items_cache(item_id)
            cur = client._authed("GET", f"/items/{item_id}")
            photos = _extract_item_photos_list(cur.data) if cur.ok and isinstance(cur.data, dict) else []
            return {"ok": True, "photos": photos}, 200
        except Exception as exc:
            return {"ok": False, "error": str(exc)}, 500

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


def _upload_bytes_to_item_sync(client: Wallapop, item_id: str, raw_bytes: bytes, set_as_cover: bool = True) -> tuple[dict[str, Any], int]:
    tmp_dir = Path(tempfile.mkdtemp(prefix="wp_pic_"))
    try:
        cur = client._authed("GET", f"/items/{item_id}")
        if not cur.ok or not isinstance(cur.data, dict):
            return _json_from_resp(cur), 400
        existing_photos = _extract_item_photos_list(cur.data)
        existing_ids = [p["id"] for p in existing_photos]

        dest = tmp_dir / "photo.jpg"
        dest.write_bytes(raw_bytes)
        order = len(existing_ids) + 1
        add_resp = client._add_picture(item_id, str(dest), order=order)
        if not add_resp.ok:
            return _json_from_resp(add_resp), 400

        new_id = ""
        if isinstance(add_resp.data, dict):
            new_id = str(add_resp.data.get("id") or add_resp.data.get("picture_id") or "")
        elif isinstance(add_resp.data, str):
            new_id = add_resp.data.strip().strip('"')

        cur2 = client._authed("GET", f"/items/{item_id}")
        photos_after = _extract_item_photos_list(cur2.data) if cur2.ok and isinstance(cur2.data, dict) else []
        if not new_id:
            for p in photos_after:
                if p["id"] not in existing_ids:
                    new_id = p["id"]
                    break

        if set_as_cover and new_id:
            new_order = [new_id] + [pid for pid in existing_ids if pid != new_id]
            _edit_item_safe_sync(client, item_id, picture_ids=new_order)
            cur3 = client._authed("GET", f"/items/{item_id}")
            if cur3.ok and isinstance(cur3.data, dict):
                photos_after = _extract_item_photos_list(cur3.data)

        _invalidate_items_cache(item_id)
        return {"ok": True, "new_photo_id": new_id, "photos": photos_after}, 200
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


async def api_item_photo_upload(request: Request) -> JSONResponse:
    item_id = request.path_params["item_id"]
    form = await request.form()
    upload = form.get("photo")
    set_cover = str(form.get("set_as_cover", "false")).lower() in ("1", "true", "yes")
    if not upload or not hasattr(upload, "read"):
        return JSONResponse({"ok": False, "error": "Adjunta una foto."}, status_code=400)
    raw = await upload.read()
    if not raw:
        return JSONResponse({"ok": False, "error": "La imagen está vacía."}, status_code=400)

    def _run():
        try:
            client = _get_client()
            return _upload_bytes_to_item_sync(client, item_id, raw, set_as_cover=set_cover)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}, 500

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_item_photo_nano_banana(request: Request) -> JSONResponse:
    item_id = request.path_params["item_id"]
    body = await request.json()
    image_url = str(body.get("image_url") or "").strip()
    style = str(body.get("style") or "studio").strip().lower()
    set_cover = bool(body.get("set_as_cover", True))
    watermark = bool(body.get("watermark", False))

    def _run():
        try:
            client = _get_client()
            src_url = image_url
            if not src_url:
                cur = client._authed("GET", f"/items/{item_id}")
                if cur.ok and isinstance(cur.data, dict):
                    plist = _extract_item_photos_list(cur.data)
                    if plist:
                        src_url = plist[0]["big_url"]
            if not src_url:
                return {"ok": False, "error": "No se encontró foto en el anuncio."}, 400

            req = urllib.request.Request(src_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                src_bytes = resp.read()
            if not src_bytes:
                return {"ok": False, "error": "No se pudo descargar la foto del anuncio."}, 400

            gen_res, gen_st = _call_gemini_image_sync(src_bytes, "image/jpeg", style)
            if not gen_res.get("ok") or not gen_res.get("image_b64"):
                return gen_res, gen_st

            out_bytes = base64.b64decode(gen_res["image_b64"])
            if watermark:
                out_bytes = _apply_watermark_bytes(out_bytes)
            return _upload_bytes_to_item_sync(client, item_id, out_bytes, set_as_cover=set_cover)
        except Exception as exc:
            return {"ok": False, "error": f"Error Nano Banana: {exc}"}, 500

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


SALES_TRACKING_PATH = DATA_DIR / "sales_tracking_state.json"
SALE_LABELS_PATH = DATA_DIR / "sale_labels.json"
SALE_LABELS_IMG_DIR = DATA_DIR / "sale_label_imgs"


def _load_sale_labels() -> dict[str, str]:
    try:
        if SALE_LABELS_PATH.exists():
            d = json.loads(SALE_LABELS_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
    except Exception:
        pass
    return {}


def _save_sale_label(req_id: str, label_url: str) -> None:
    if not req_id:
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    d = _load_sale_labels()
    if label_url:
        d[req_id] = label_url
    else:
        d.pop(req_id, None)
    SALE_LABELS_PATH.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")


def _profile_cookies_and_token(profile_id: str, client: Any = None) -> tuple[dict[str, str], str]:
    pid = str(profile_id or "primary").strip() or "primary"
    cookies: dict[str, str] = {}
    if pid == "primary":
        sess_path = Path.home() / ".config" / "wallapop-mcp" / "session.json"
        try:
            if sess_path.exists():
                raw = json.loads(sess_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for k, v in raw.items():
                        if k and v is not None and str(v) != "":
                            cookies[str(k)] = str(v)
        except Exception:
            pass
    else:
        prof = next((p for p in _get_profiles() if p.get("id") == pid), None)
        if prof and isinstance(prof.get("cookies"), dict):
            for k, v in prof["cookies"].items():
                if k and v is not None and str(v) != "":
                    cookies[str(k)] = str(v)
    token = cookies.get("accessToken", "") or cookies.get("access_token", "")
    if not token and client is not None:
        for attr in ("_access_token", "access_token", "_token", "token"):
            val = getattr(client, attr, None)
            if isinstance(val, str) and val.strip():
                token = val.strip()
                break
    if token and "accessToken" not in cookies:
        cookies["accessToken"] = token
    return cookies, token


def _discover_wallapop_label_url_sync(profile_id: str, request_id: str) -> str:
    saved = _load_sale_labels().get(request_id, "")
    if saved and saved.startswith("https://wallapop-delivery-labels.wallapop.com/"):
        return saved
    if not request_id:
        return ""

    label_re = re.compile(
        r"https://wallapop-delivery-labels\.wallapop\.com/[A-Za-z0-9_.-]+\.(?:png|jpg|jpeg|webp|pdf)"
    )

    def _extract_label(text: str) -> str:
        if not text:
            return ""
        clean = (
            text.replace("\\/", "/")
            .replace("\\u002F", "/")
            .replace("\\u002f", "/")
        )
        m = label_re.search(clean)
        return m.group(0) if m else ""

    try:
        client = _get_client(profile_id)
        cookies, token = _profile_cookies_and_token(profile_id, client)
        cookie_hdr = "; ".join(f"{k}={v}" for k, v in cookies.items() if k and v)

        # 1) Intentar primero las páginas web SSR/Next.js de Wallapop (Correos, InPost, Seur...)
        for web_url in (
            f"https://es.wallapop.com/app/delivery/tracking/{request_id}/shipping-label",
            f"https://es.wallapop.com/app/delivery/tracking/{request_id}",
        ):
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "es-ES,es;q=0.9",
                "Referer": f"https://es.wallapop.com/app/delivery/tracking/{request_id}",
            }
            if cookie_hdr:
                headers["Cookie"] = cookie_hdr
            if token:
                headers["Authorization"] = f"Bearer {token}"
            req = urllib.request.Request(web_url, headers=headers, method="GET")
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    final_url = resp.geturl() or ""
                    if label_re.match(final_url):
                        _save_sale_label(request_id, final_url)
                        return final_url
                    body = resp.read().decode("utf-8", errors="ignore")
                    found = _extract_label(body)
                    if found:
                        _save_sale_label(request_id, found)
                        return found
            except urllib.error.HTTPError as exc:
                loc = exc.headers.get("Location", "") if exc.headers else ""
                found = _extract_label(loc)
                if not found:
                    try:
                        found = _extract_label(exc.read().decode("utf-8", errors="ignore"))
                    except Exception:
                        found = ""
                if found:
                    _save_sale_label(request_id, found)
                    return found
            except Exception:
                continue

        # 2) Respaldo: endpoints de api.wallapop.com
        for path in (
            f"/delivery/requests/{request_id}",
            f"/delivery/requests/{request_id}/label",
            f"/delivery/requests/{request_id}/shipping-label",
            f"/delivery/tracking/{request_id}",
            f"/sdui/delivery/tracking/{request_id}",
            f"/transactions/{request_id}",
        ):
            try:
                r = client._authed("GET", path)
                if r.ok and r.data:
                    found = _extract_label(json.dumps(r.data))
                    if found:
                        _save_sale_label(request_id, found)
                        return found
            except Exception:
                continue
    except Exception:
        pass
    return ""


def _parse_rich_sdui_sales(raw_data: Any, profile_id: str = "primary", profile_name: str = "Principal") -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(raw_data, dict):
        return out

    def _walk(node: Any) -> None:
        if isinstance(node, list):
            for el in node:
                _walk(el)
            return
        if not isinstance(node, dict):
            return
        if node.get("type") == "action_card" and isinstance(node.get("data"), dict):
            d = node["data"]
            tx_id = str(node.get("id") or "")
            status_txt = str(((d.get("title") or {}).get("data") or {}).get("content") or "").strip()
            item_title = str(((d.get("item_title") or {}).get("data") or {}).get("content") or "").strip()
            item_price = str(((d.get("item_price") or {}).get("data") or {}).get("content") or "").strip()
            counter_txt = str((((d.get("counter") or {}).get("label") or {}).get("data") or {}).get("content") or "").strip()
            img_url = str(((d.get("avatar") or {}).get("data") or {}).get("main_image_url") or "").strip()

            buyer = ""
            shipping_code = ""
            details_list: list[dict[str, str]] = []
            for det in (d.get("details") or []):
                if not isinstance(det, dict):
                    continue
                dd = det.get("data") or {}
                if det.get("type") == "action_card_contact_detail":
                    buyer = str(((dd.get("label") or {}).get("data") or {}).get("content") or "").strip()
                else:
                    dt = str(((dd.get("title") or {}).get("data") or {}).get("content") or "").strip()
                    ds = str(((dd.get("description") or {}).get("data") or {}).get("content") or "").strip()
                    if dt or ds:
                        details_list.append({"title": dt, "description": ds})
                        if "código" in dt.lower() or "codigo" in dt.lower():
                            shipping_code = ds

            tracking_url = ""
            request_id = ""
            delivery_status = ""
            tx_status = ""
            ev_click = ((node.get("events") or {}).get("on_click") or {})
            if isinstance(ev_click, dict):
                raw_url = str((ev_click.get("data") or {}).get("url") or "").strip()
                if raw_url:
                    tracking_url = raw_url.replace("https://wallapop.com/", "https://es.wallapop.com/")
                params = ((((ev_click.get("callbacks") or {}).get("on_success") or {}).get("data") or {}).get("parameters") or {})
                request_id = str(params.get("requestId") or "").strip()
                delivery_status = str(params.get("deliveryStatus") or "").strip()
                tx_status = str(params.get("transactionStatus") or "").strip()

            if not tracking_url:
                for btn in (d.get("buttons") or []):
                    b_ev = ((btn.get("events") or {}).get("on_click") or {})
                    raw_url = str((b_ev.get("data") or {}).get("url") or "").strip()
                    if raw_url:
                        tracking_url = raw_url.replace("https://wallapop.com/", "https://es.wallapop.com/")
                        params = ((((b_ev.get("callbacks") or {}).get("on_success") or {}).get("data") or {}).get("parameters") or {})
                        request_id = request_id or str(params.get("requestId") or "").strip()
                        delivery_status = delivery_status or str(params.get("deliveryStatus") or "").strip()
                        tx_status = tx_status or str(params.get("transactionStatus") or "").strip()
                        break

            out.append(
                {
                    "id": tx_id or request_id,
                    "request_id": request_id,
                    "title": item_title or status_txt or "Venta",
                    "price": item_price,
                    "detail": status_txt,
                    "counter": counter_txt,
                    "buyer": buyer,
                    "shipping_code": shipping_code,
                    "image_url": img_url,
                    "tracking_url": tracking_url,
                    "delivery_status": delivery_status,
                    "transaction_status": tx_status,
                    "details": details_list,
                    "profile_id": profile_id,
                    "profile_name": profile_name,
                }
            )
            return
        for v in node.values():
            _walk(v)

    _walk(raw_data)
    if not out:
        for t in parse_sdui_transactions(raw_data):
            out.append({**t, "profile_id": profile_id, "profile_name": profile_name})
    return out


def _auto_mark_order_shipped_sync(sale_title: str, buyer_name: str) -> bool:
    norm_sale = re.sub(r"\s+", " ", str(sale_title or "").strip().lower())
    norm_buyer = re.sub(r"\s+", " ", str(buyer_name or "").strip().lower())
    if not norm_sale:
        return False
    data = _load_orders_3d()
    changed = False
    now_ms = int(time.time() * 1000)
    for o in data.get("orders") or []:
        if o.get("status") in ("shipped", "delivered", "cancelled"):
            continue
        ot = re.sub(r"\s+", " ", str(o.get("title") or "").strip().lower())
        oc = re.sub(r"\s+", " ", str(o.get("client") or "").strip().lower())
        title_match = ot and (ot in norm_sale or norm_sale in ot)
        buyer_match = not norm_buyer or not oc or (oc in norm_buyer or norm_buyer in oc)
        if title_match and buyer_match:
            o["status"] = "shipped"
            o["updated_at"] = now_ms
            changed = True
            break
    if changed:
        _save_orders_3d(data)
    return changed


def _auto_mark_order_delivered_sync(sale_title: str, buyer_name: str = "") -> bool:
    norm_sale = re.sub(r"\s+", " ", str(sale_title or "").strip().lower())
    norm_buyer = re.sub(r"\s+", " ", str(buyer_name or "").strip().lower())
    if not norm_sale:
        return False
    data = _load_orders_3d()
    changed = False
    now_ms = int(time.time() * 1000)
    for o in data.get("orders") or []:
        if o.get("status") in ("delivered", "cancelled"):
            continue
        ot = re.sub(r"\s+", " ", str(o.get("title") or "").strip().lower())
        oc = re.sub(r"\s+", " ", str(o.get("client") or "").strip().lower())
        title_match = ot and (ot in norm_sale or norm_sale in ot)
        buyer_match = not norm_buyer or not oc or (oc in norm_buyer or norm_buyer in oc)
        if title_match and buyer_match:
            o["status"] = "delivered"
            o["paid"] = True
            o["updated_at"] = now_ms
            changed = True
            break
    if changed:
        _save_orders_3d(data)
    return changed


def _auto_create_order_for_sale_sync(sale: dict[str, Any]) -> bool:
    sid = str(sale.get("request_id") or sale.get("id") or "").strip()
    title = str(sale.get("title") or "").strip()
    buyer = str(sale.get("buyer") or "").strip()
    if not sid or not title:
        return False
    m_price = re.search(r"[\d.]+", str(sale.get("price") or "").replace(",", "."))
    price_val = round(float(m_price.group(0)), 2) if m_price else 0.0
    data = _load_orders_3d()
    auto_seen = set(data.get("auto_created_sales") or [])
    if sid in auto_seen:
        return False
    norm_t = re.sub(r"\s+", " ", title.lower())
    norm_b = re.sub(r"\s+", " ", buyer.lower())
    for o in data.get("orders") or []:
        if o.get("sale_id") == sid:
            data.setdefault("auto_created_sales", []).append(sid)
            _save_orders_3d(data)
            return False
        if o.get("status") != "cancelled":
            ot = re.sub(r"\s+", " ", str(o.get("title") or "").strip().lower())
            oc = re.sub(r"\s+", " ", str(o.get("client") or "").strip().lower())
            if ot == norm_t and (not norm_b or not oc or oc == norm_b):
                o["sale_id"] = sid
                data.setdefault("auto_created_sales", []).append(sid)
                _save_orders_3d(data)
                return False
    now_ms = int(time.time() * 1000)
    data.setdefault("auto_created_sales", []).append(sid)
    data["auto_created_sales"] = list(dict.fromkeys(data["auto_created_sales"]))[-200:]
    data.setdefault("orders", []).append(
        {
            "id": secrets.token_hex(6),
            "sale_id": sid,
            "category": "3d",
            "title": title,
            "client": buyer,
            "notes": f"Venta automática Wallapop ({sale.get('profile_name') or 'Principal'})",
            "price": price_val,
            "grams": 0,
            "print_hours": 0,
            "labor_minutes": 10,
            "extra_cost": float(data["rates"].get("packaging_eur", 0.5)),
            "status": "queued",
            "paid": False,
            "created_at": now_ms,
            "updated_at": now_ms,
        }
    )
    _save_orders_3d(data)
    return True


def _send_delivered_review_msg_sync(client: Any, sale_title: str, buyer_name: str) -> bool:
    if not _load_settings().get("auto_review_msg_enabled", True):
        return False
    norm_sale = re.sub(r"\s+", " ", str(sale_title or "").strip().lower())
    norm_buyer = re.sub(r"\s+", " ", str(buyer_name or "").strip().lower())
    if not norm_sale:
        return False
    try:
        resp = client.inbox()
        if not resp.ok or not isinstance(resp.data, dict):
            return False
        for c in resp.data.get("conversations", [])[:40]:
            conv_id = str(c.get("hash") or "")
            if not conv_id:
                continue
            it_title = re.sub(r"\s+", " ", str((c.get("item") or {}).get("title") or "").strip().lower())
            b_name = re.sub(r"\s+", " ", str((c.get("with_user") or {}).get("name") or "").strip().lower())
            title_ok = it_title and (it_title in norm_sale or norm_sale in it_title)
            buyer_ok = not norm_buyer or not b_name or (b_name in norm_buyer or norm_buyer in b_name)
            if title_ok and buyer_ok:
                msg = (
                    "¡Me alegro mucho de que ya tengas el pedido en tus manos! 😊 "
                    "Cuando lo revises y confirmes, me ayudarías muchísimo dejándome una valoración. "
                    "Por cierto, si vuelves a comprar o recomiendas a alguien, dime que eres tú y te aplico un 10% de descuento. "
                    "¡Gracias por apoyarme! 🙌"
                )
                r = client.reply_to_conversation(conv_id, msg)
                return bool(r.ok)
    except Exception:
        pass
    return False


def _check_sales_shipping_sync() -> None:
    try:
        prev: dict[str, Any] = {}
        if SALES_TRACKING_PATH.exists():
            prev = json.loads(SALES_TRACKING_PATH.read_text(encoding="utf-8"))
        seeded = bool(prev.get("seeded", False))
        known: dict[str, Any] = dict(prev.get("sales") or {})
        curr: dict[str, Any] = dict(known)

        for prof in _active_profiles():
            pid = prof["id"]
            pname = prof.get("name") or pid
            try:
                client = _get_client(pid)
                r_on = client.selling("ongoing")
                r_co = client.selling("completed")
            except Exception:
                continue

            ongoing = _parse_rich_sdui_sales(r_on.data, pid, pname) if r_on.ok else []
            completed = _parse_rich_sdui_sales(r_co.data, pid, pname) if r_co.ok else []

            for s in ongoing:
                sid = str(s.get("id") or s.get("title") or "")
                if not sid:
                    continue
                sig = f"ongoing|{s.get('delivery_status') or ''}|{s.get('detail') or ''}"
                old = known.get(sid)
                curr[sid] = {"sig": sig, "done": False}
                if seeded and (not old or old.get("sig") != sig):
                    created_ord = _auto_create_order_for_sale_sync(s) if not old else False
                    detail_low = f"{s.get('delivery_status') or ''} {s.get('detail') or ''}".lower()
                    if any(k in detail_low for k in ("en camino", "enviado", "entregado a la empresa", "recogido", "transit", "shipped", "dropped")):
                        _auto_mark_order_shipped_sync(str(s.get("title") or ""), str(s.get("buyer") or ""))
                    _notify_all_sync(
                        f"📦 Venta en curso · {s.get('title')}",
                        f"{s.get('detail') or 'Actualización de envío'}"
                        + (f" · Comprador: {s['buyer']}" if s.get("buyer") else "")
                        + (" · Pedido 3D creado ✓" if created_ord else ""),
                    )

            for s in completed[:25]:
                sid = str(s.get("id") or s.get("title") or "")
                if not sid:
                    continue
                old = known.get(sid)
                curr[sid] = {"sig": "completed", "done": True}
                if seeded and old and not old.get("done"):
                    marked = _auto_mark_order_delivered_sync(str(s.get("title") or ""), str(s.get("buyer") or ""))
                    sent_rev = _send_delivered_review_msg_sync(client, str(s.get("title") or ""), str(s.get("buyer") or ""))
                    _notify_all_sync(
                        f"✅ ¡Venta entregada! · {s.get('title')}",
                        f"Envío completado ({s.get('price') or ''})"
                        + (" · Pedido 3D marcado como Entregado ✓" if marked else "")
                        + (" · Mensaje reseña/10% enviado ✓" if sent_rev else ""),
                        is_sale=True,
                    )

        DATA_DIR.mkdir(parents=True, exist_ok=True)
        SALES_TRACKING_PATH.write_text(
            json.dumps({"seeded": True, "sales": dict(list(curr.items())[-120:])}, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    except Exception:
        pass


async def api_sales(request: Request) -> JSONResponse:
    def _run():
        try:
            labels = _load_sale_labels()
            ongoing_all: list[dict[str, Any]] = []
            completed_all: list[dict[str, Any]] = []
            for prof in _active_profiles():
                pid = prof["id"]
                pname = prof.get("name") or pid
                try:
                    client = _get_client(pid)
                    r_on = client.selling("ongoing")
                    r_co = client.selling("completed")
                    if r_on.ok:
                        for s in _parse_rich_sdui_sales(r_on.data, pid, pname):
                            rid = str(s.get("request_id") or s.get("id") or "")
                            if rid and labels.get(rid):
                                s["label_url"] = labels[rid]
                            try:
                                _auto_create_order_for_sale_sync(s)
                            except Exception:
                                pass
                            ongoing_all.append(s)
                    if r_co.ok:
                        completed_all.extend(_parse_rich_sdui_sales(r_co.data, pid, pname))
                except Exception:
                    continue
            return {"ok": True, "ongoing": ongoing_all, "completed": completed_all}, 200
        except SessionError as exc:
            return {"ok": False, "error": str(exc)}, 401
        except Exception as exc:
            return {"ok": False, "error": str(exc)}, 500

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_sale_label_get(request: Request) -> JSONResponse:
    req_id = str(request.path_params["request_id"]).strip()
    pid = str(request.query_params.get("profile_id") or "primary").strip()
    url = await anyio.to_thread.run_sync(_discover_wallapop_label_url_sync, pid, req_id)
    return JSONResponse({"ok": True, "request_id": req_id, "label_url": url})


async def api_sale_label_save(request: Request) -> JSONResponse:
    req_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(request.path_params["request_id"]).strip())
    body = await request.json()
    label_url = str(body.get("label_url") or "").strip()
    if label_url and ("/shipping-label" in label_url or "/delivery/tracking/" in label_url) and not re.search(r"\.(png|jpg|jpeg|webp)(\?|$)", label_url, re.I):
        return JSONResponse(
            {"ok": False, "error": "Ese enlace es la página web, no la imagen del QR. Copia el enlace de la imagen .png o sube una captura."},
            status_code=400,
        )
    await anyio.to_thread.run_sync(_save_sale_label, req_id, label_url)
    return JSONResponse({"ok": True, "request_id": req_id, "label_url": label_url})


async def api_sale_label_upload(request: Request) -> JSONResponse:
    req_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(request.path_params["request_id"]).strip())
    form = await request.form()
    upload = form.get("photo")
    if not req_id or not upload or not hasattr(upload, "read"):
        return JSONResponse({"ok": False, "error": "Sube una captura o imagen del QR."}, status_code=400)
    raw = await upload.read()
    if not raw:
        return JSONResponse({"ok": False, "error": "La imagen está vacía."}, status_code=400)

    def _run():
        SALE_LABELS_IMG_DIR.mkdir(parents=True, exist_ok=True)
        dest = SALE_LABELS_IMG_DIR / f"{req_id}.jpg"
        try:
            from PIL import Image

            im = Image.open(io.BytesIO(raw)).convert("RGB")
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=92)
            dest.write_bytes(buf.getvalue())
        except Exception:
            dest.write_bytes(raw)
        url = f"./api/sales/{req_id}/label-image?t={int(time.time())}"
        _save_sale_label(req_id, url)
        return url

    url = await anyio.to_thread.run_sync(_run)
    return JSONResponse({"ok": True, "request_id": req_id, "label_url": url})


async def api_sale_label_image(request: Request) -> Response:
    req_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(request.path_params["request_id"]).strip())
    p = SALE_LABELS_IMG_DIR / f"{req_id}.jpg"
    if not p.exists():
        return Response(status_code=404)
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


async def api_market_price(request: Request) -> JSONResponse:
    q = str(request.query_params.get("q") or "").strip()
    if not q:
        return JSONResponse({"ok": False, "error": "Indica un término de búsqueda."}, status_code=400)

    def _run():
        try:
            client = _get_client()
            items = client.search(keywords=q, pages=1)
            prices = [float(it.price) for it in items if float(getattr(it, "price", 0) or 0) > 0]
            if not prices:
                return {"ok": True, "query": q, "count": 0, "competitors": []}, 200
            competitors = [
                {
                    "title": getattr(it, "title", ""),
                    "price": round(float(getattr(it, "price", 0) or 0), 2),
                    "city": getattr(it, "city", ""),
                    "url": getattr(it, "url", ""),
                }
                for it in items
                if float(getattr(it, "price", 0) or 0) > 0
            ][:6]
            return {
                "ok": True,
                "query": q,
                "count": len(prices),
                "min_price": round(min(prices), 2),
                "median_price": round(median_price(prices), 2),
                "max_price": round(max(prices), 2),
                "competitors": competitors,
            }, 200
        except Exception as exc:
            return {"ok": False, "error": str(exc)}, 500

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_reputation(request: Request) -> JSONResponse:
    def _run():
        try:
            client = _get_client()
            user_hash = _extract_user_hash(client)
            if not user_hash:
                return {"ok": False, "error": "Sin sesión de Wallapop"}, 401
            stats = {}
            reviews_raw: list[dict[str, Any]] = []
            try:
                stats = client.seller_stats(user_hash) or {}
            except Exception:
                stats = {}
            try:
                reviews_raw = client.seller_reviews(user_hash) or []
            except Exception:
                reviews_raw = []

            rating_avg = stats.get("rating_average")
            if rating_avg is None and isinstance(stats.get("ratings"), list):
                for entry in stats["ratings"]:
                    if isinstance(entry, dict) and entry.get("type") == "reviews":
                        rating_avg = entry.get("value")
                        break
            if isinstance(rating_avg, (int, float)):
                rating_avg = round(float(rating_avg), 2)

            counters: dict[str, int] = {}
            for c in stats.get("counters") or []:
                if isinstance(c, dict) and c.get("type"):
                    try:
                        counters[str(c["type"])] = int(c.get("value") or 0)
                    except Exception:
                        pass

            reviews_out = []
            for rv in reviews_raw[:10]:
                if not isinstance(rv, dict):
                    continue
                review_data = rv.get("review") if isinstance(rv.get("review"), dict) else rv
                user_obj = rv.get("user") if isinstance(rv.get("user"), dict) else {}
                item_obj = rv.get("item") if isinstance(rv.get("item"), dict) else {}
                reviews_out.append(
                    {
                        "rating": review_data.get("scoring") or review_data.get("rating") or 5,
                        "comments": str(review_data.get("comments") or review_data.get("text") or "").strip(),
                        "user_name": str(user_obj.get("micro_name") or user_obj.get("name") or "Usuario"),
                        "item_title": str(item_obj.get("title") or ""),
                        "date": review_data.get("date") or rv.get("date") or "",
                    }
                )
            return {
                "ok": True,
                "rating_average": rating_avg,
                "reviews_count": counters.get("reviews", len(reviews_raw)),
                "sales_count": counters.get("sells", counters.get("sales", 0)),
                "purchases_count": counters.get("buys", counters.get("purchases", 0)),
                "reviews": reviews_out,
            }, 200
        except Exception as exc:
            return {"ok": False, "error": str(exc)}, 500

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_drop_price(request: Request) -> JSONResponse:
    item_id = request.path_params["item_id"]
    try:
        body = await request.json()
    except Exception:
        body = {}

    def _run():
        try:
            client = _get_client()
            if body.get("new_price") not in (None, ""):
                new_price = max(1.0, round(float(body["new_price"]), 2))
            else:
                delta = float(body.get("delta") or 1.0)
                it = client.item(item_id, authed=True)
                cur = float(getattr(it, "price", 0) or 0)
                new_price = max(1.0, round(cur - delta, 2))
            resp = _edit_item_safe_sync(client, item_id, price=new_price)
            if resp.ok:
                _invalidate_items_cache(item_id)
                return {"ok": True, "new_price": new_price, "message": f"Precio bajado a {new_price:.2f} € (Wallapop avisará a favoritos ❤️)"}, 200
            return _json_from_resp(resp), 400
        except Exception as exc:
            return {"ok": False, "error": str(exc)}, 500

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_categories(request: Request) -> JSONResponse:
    def _run():
        try:
            leaves = _get_leaf_categories_sync()
            return {"ok": True, "categories": leaves}, 200
        except Exception as exc:
            return {"ok": False, "error": str(exc)}, 500

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_publish_item(request: Request) -> JSONResponse:
    form = await request.form()
    title = str(form.get("title", "")).strip()
    description = str(form.get("description", "")).strip()
    price_raw = str(form.get("price", "")).strip()
    condition = str(form.get("condition", "good")).strip() or "good"
    category_leaf_id = str(form.get("category_leaf_id", "10088")).strip() or "10088"
    shipping_allowed = str(form.get("shipping_allowed", "true")).lower() in ("true", "1", "yes", "on")
    max_weight_kg = int(str(form.get("max_weight_kg", "1") or "1"))

    if not title or not price_raw:
        return JSONResponse({"ok": False, "error": "Título y precio son obligatorios."}, status_code=400)

    photos = form.getlist("photos")
    if not photos:
        return JSONResponse({"ok": False, "error": "Sube al menos una foto del artículo."}, status_code=400)

    tmp_dir = Path(tempfile.mkdtemp(prefix="wp_pub_"))
    photo_paths: list[str] = []
    try:
        for idx, upload in enumerate(photos):
            if not hasattr(upload, "read"):
                continue
            raw_bytes = await upload.read()
            if not raw_bytes:
                continue
            ext = Path(getattr(upload, "filename", "photo.jpg") or "photo.jpg").suffix.lower()
            if ext not in (".jpg", ".jpeg", ".png", ".webp"):
                ext = ".jpg"
            dest = tmp_dir / f"photo_{idx}{ext}"
            dest.write_bytes(raw_bytes)
            photo_paths.append(str(dest))

        if not photo_paths:
            return JSONResponse({"ok": False, "error": "No se recibieron imágenes válidas."}, status_code=400)

        price_val = float(price_raw)
        target_raw = str(form.get("target_profiles", "all") or "all").strip()

        def _run():
            try:
                if target_raw == "all":
                    targets = _active_profiles()
                else:
                    wanted = {x.strip() for x in target_raw.split(",") if x.strip()}
                    targets = [p for p in _get_profiles() if p["id"] in wanted] or _active_profiles()
                ok_profs: list[str] = []
                errs: list[str] = []
                last_resp = None
                for prof in targets:
                    try:
                        client = _get_client(prof["id"])
                        resp = client.publish(
                            photo_paths=photo_paths,
                            title=title,
                            price=price_val,
                            category_leaf_id=category_leaf_id,
                            condition=condition,
                            description=description,
                            max_weight_kg=max_weight_kg,
                            shipping_allowed=shipping_allowed,
                        )
                        last_resp = resp
                        if resp.ok:
                            ok_profs.append(prof.get("name") or prof["id"])
                        else:
                            errs.append(f"{prof.get('name') or prof['id']}: {resp.error_reason or f'HTTP {resp.status}'}")
                    except Exception as exc:
                        errs.append(f"{prof.get('name') or prof['id']}: {exc}")
                if ok_profs:
                    _invalidate_items_cache()
                    msg = f"Publicado en {', '.join(ok_profs)} 🎉" if len(targets) > 1 else "¡Artículo publicado en Wallapop! 🎉"
                    if errs:
                        msg += f" (falló en: {'; '.join(errs)[:120]})"
                    return {"ok": True, "published_profiles": ok_profs, "errors": errs, "message": msg}, 200
                if last_resp is not None:
                    return _json_from_resp(last_resp), 400
                return {"ok": False, "error": "; ".join(errs)[:200] or "Error publicando"}, 400
            except Exception as exc:
                return {"ok": False, "error": str(exc)}, 500

        payload, status = await anyio.to_thread.run_sync(_run)
        return JSONResponse(payload, status_code=status)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


# --- Instagram Graph API Auto-Publishing ---

IG_TMP_DIR = Path(tempfile.gettempdir()) / "wp_ig_pub"
IG_TMP_DIR.mkdir(parents=True, exist_ok=True)
IG_SCHEDULED_DIR = DATA_DIR / "ig_scheduled"
IG_SCHEDULED_INDEX = IG_SCHEDULED_DIR / "jobs.json"


def _load_ig_scheduled() -> list[dict[str, Any]]:
    try:
        if IG_SCHEDULED_INDEX.exists():
            d = json.loads(IG_SCHEDULED_INDEX.read_text(encoding="utf-8"))
            if isinstance(d, list):
                return d
    except Exception:
        pass
    return []


def _save_ig_scheduled(jobs: list[dict[str, Any]]) -> None:
    IG_SCHEDULED_DIR.mkdir(parents=True, exist_ok=True)
    IG_SCHEDULED_INDEX.write_text(json.dumps(jobs[-40:], indent=2, ensure_ascii=False), encoding="utf-8")


def _publish_ig_bytes_sync(raw_bytes: bytes, caption: str, fmt: str = "feed") -> tuple[dict[str, Any], int]:
    st = _load_settings()
    tok = str(st.get("ig_access_token") or "").strip()
    ig_id = str(st.get("ig_account_id") or "").strip()
    base_url = str(st.get("ig_public_base_url") or "https://wallapop.crgstudio.es").rstrip("/")
    if not tok or not ig_id:
        return {
            "ok": False,
            "error": "Configura primero tu Token de Meta e ID de Instagram en Ajustes → 📱 Instagram automático.",
        }, 400

    _cleanup_old_ig_tmp()
    token = secrets.token_hex(16)
    img_path = IG_TMP_DIR / f"{token}.jpg"
    try:
        try:
            from PIL import Image

            im = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=92)
            raw_bytes = buf.getvalue()
        except Exception:
            pass
        img_path.write_bytes(raw_bytes)
        image_url = f"{base_url}/public/ig/{token}.jpg"

        form: dict[str, str] = {"image_url": image_url, "access_token": tok}
        if fmt == "story":
            form["media_type"] = "STORIES"
        else:
            form["caption"] = caption
        ok1, d1, err1 = _meta_graph_req(f"https://graph.facebook.com/v21.0/{ig_id}/media", form)
        if not ok1 or not d1.get("id"):
            return {"ok": False, "error": err1 or "Meta no devolvió creation_id."}, 400
        creation_id = str(d1["id"])

        for _ in range(6):
            time.sleep(2.0)
            q_st = urllib.parse.urlencode({"fields": "status_code", "access_token": tok})
            ok_s, ds, _ = _meta_graph_req(f"https://graph.facebook.com/v21.0/{creation_id}?{q_st}")
            sc = str(ds.get("status_code") or "").upper() if ok_s else ""
            if sc == "FINISHED":
                break
            if sc == "ERROR":
                return {"ok": False, "error": "Meta devolvió ERROR al procesar la imagen."}, 400

        ok2, d2, err2 = _meta_graph_req(
            f"https://graph.facebook.com/v21.0/{ig_id}/media_publish",
            {"creation_id": creation_id, "access_token": tok},
        )
        if not ok2 or not d2.get("id"):
            return {"ok": False, "error": err2 or "No se pudo publicar en Instagram."}, 400
        return {
            "ok": True,
            "media_id": str(d2["id"]),
            "message": "¡Publicado automáticamente en tu Instagram! 🚀📱",
        }, 200
    finally:
        try:
            img_path.unlink(missing_ok=True)
        except Exception:
            pass


def _check_ig_scheduled_jobs_sync() -> None:
    jobs = _load_ig_scheduled()
    if not jobs:
        return
    now_iso = datetime.now().strftime("%Y-%m-%dT%H:%M")
    changed = False
    for job in jobs:
        if job.get("status") != "pending":
            continue
        pub_at = str(job.get("publish_at") or "")
        if not pub_at or pub_at > now_iso:
            continue
        img_file = IG_SCHEDULED_DIR / f"{job['id']}.jpg"
        if not img_file.exists():
            job["status"] = "failed"
            job["result_message"] = "Archivo de imagen no encontrado"
            changed = True
            continue
        res, _ = _publish_ig_bytes_sync(
            img_file.read_bytes(),
            str(job.get("caption") or ""),
            str(job.get("format") or "feed"),
        )
        ok = bool(res.get("ok"))
        job["status"] = "published" if ok else "failed"
        job["result_message"] = res.get("message") or res.get("error") or ""
        job["executed_at"] = int(time.time() * 1000)
        if ok:
            img_file.unlink(missing_ok=True)
        changed = True
    if changed:
        _save_ig_scheduled(jobs)


def _cleanup_old_ig_tmp() -> None:
    now = time.time()
    try:
        for f in IG_TMP_DIR.glob("*.jpg"):
            if now - f.stat().st_mtime > 600:
                f.unlink(missing_ok=True)
    except Exception:
        pass


async def public_ig_image(request: Request) -> Response:
    token = re.sub(r"[^a-f0-9]", "", str(request.path_params.get("token") or ""))
    if len(token) < 16:
        return Response(status_code=404)
    path = IG_TMP_DIR / f"{token}.jpg"
    if not path.exists():
        return Response(status_code=404)
    return FileResponse(path, media_type="image/jpeg")


def _meta_graph_req(url: str, form_data: dict[str, str] | None = None) -> tuple[bool, dict[str, Any], str]:
    try:
        if form_data is not None:
            encoded = urllib.parse.urlencode(form_data).encode("utf-8")
            req = urllib.request.Request(url, data=encoded, method="POST")
        else:
            req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return True, data, ""
    except urllib.error.HTTPError as he:
        detail = ""
        try:
            raw = json.loads(he.read().decode("utf-8", "replace"))
            detail = (raw.get("error") or {}).get("message") or str(raw)[:220]
        except Exception:
            detail = he.reason or f"HTTP {he.code}"
        return False, {}, f"Error Meta ({he.code}): {detail}"
    except Exception as exc:
        return False, {}, f"Error conectando con Meta: {exc}"


async def api_instagram_detect(request: Request) -> JSONResponse:
    body = await request.json()
    raw_tok = str(body.get("access_token") or "").strip()

    def _run():
        tok = raw_tok
        if not tok or tok == "********":
            tok = str(_load_settings().get("ig_access_token") or "").strip()
        if not tok:
            return {"ok": False, "error": "Pega primero tu Token de acceso de Meta."}, 400
        q = urllib.parse.urlencode(
            {
                "fields": "name,instagram_business_account{id,username}",
                "access_token": tok,
            }
        )
        ok, data, err = _meta_graph_req(f"https://graph.facebook.com/v21.0/me/accounts?{q}")
        if not ok:
            return {"ok": False, "error": err}, 400
        accounts = []
        for page in data.get("data") or []:
            ig = page.get("instagram_business_account")
            if isinstance(ig, dict) and ig.get("id"):
                accounts.append(
                    {
                        "ig_account_id": str(ig["id"]),
                        "username": str(ig.get("username") or ""),
                        "page_name": str(page.get("name") or ""),
                    }
                )
        if not accounts:
            return {
                "ok": False,
                "error": "No se encontró ninguna cuenta Profesional de Instagram vinculada a tus páginas de Facebook con este token. Marca los permisos 'instagram_basic', 'instagram_content_publish' y 'pages_show_list'.",
            }, 400
        first = accounts[0]
        _save_settings(
            {
                "ig_access_token": tok,
                "ig_account_id": first["ig_account_id"],
                "ig_username": first["username"],
            }
        )
        return {"ok": True, "account": first, "accounts": accounts}, 200

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_instagram_publish(request: Request) -> JSONResponse:
    body = await request.json()
    image_b64 = str(body.get("image_b64") or "").strip()
    caption = str(body.get("caption") or "").strip()
    fmt = str(body.get("format") or "feed").strip().lower()
    if not image_b64:
        return JSONResponse({"ok": False, "error": "Genera primero una foto para publicar."}, status_code=400)

    def _run():
        return _publish_ig_bytes_sync(base64.b64decode(image_b64), caption, fmt)

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_instagram_best_time(request: Request) -> JSONResponse:
    body = await request.json()
    title = str(body.get("title") or "producto 3D").strip()
    fmt = str(body.get("format") or "feed").strip().lower()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M (%A)")
    prompt = (
        f"Fecha y hora actual en España: {now_str}.\n"
        f"Quiero programar un {'Story' if fmt == 'story' else 'Post de Feed'} en Instagram España (@fabricadoen3d.es) sobre: '{title}'.\n"
        "Recomienda la MEJOR fecha y hora futura (en las próximas 2 a 48 horas, en horario de España) "
        "cuando mayor alcance e interacción tiene contenido de impresión 3D, decoración y regalos originales en Instagram.\n"
        "Devuelve EXCLUSIVAMENTE un JSON con:\n"
        "- publish_at: string en formato exacto 'YYYY-MM-DDTHH:MM' (debe ser posterior a la hora actual)\n"
        "- reason: explicación breve en español (1 frase) de por qué es la mejor hora.\n"
    )
    payload, status = await anyio.to_thread.run_sync(_call_gemini_sync, [{"text": prompt}], True)
    return JSONResponse(payload, status_code=status)


async def api_instagram_scheduled_list(request: Request) -> JSONResponse:
    jobs = await anyio.to_thread.run_sync(_load_ig_scheduled)
    return JSONResponse({"ok": True, "jobs": list(reversed(jobs))})


async def api_instagram_scheduled_create(request: Request) -> JSONResponse:
    body = await request.json()
    image_b64 = str(body.get("image_b64") or "").strip()
    caption = str(body.get("caption") or "").strip()
    fmt = str(body.get("format") or "feed").strip().lower()
    title = str(body.get("title") or "Post Instagram").strip()
    publish_at = str(body.get("publish_at") or "").strip()[:16]
    if not image_b64 or not publish_at:
        return JSONResponse({"ok": False, "error": "Falta la foto o la fecha/hora de publicación."}, status_code=400)

    def _run():
        IG_SCHEDULED_DIR.mkdir(parents=True, exist_ok=True)
        jid = secrets.token_hex(6)
        raw_bytes = base64.b64decode(image_b64)
        (IG_SCHEDULED_DIR / f"{jid}.jpg").write_bytes(raw_bytes)
        jobs = _load_ig_scheduled()
        job = {
            "id": jid,
            "title": title,
            "format": fmt,
            "caption": caption,
            "publish_at": publish_at,
            "status": "pending",
            "created_at": int(time.time() * 1000),
        }
        jobs.append(job)
        _save_ig_scheduled(jobs)
        return {"ok": True, "job": job, "publish_at": publish_at}

    return JSONResponse(await anyio.to_thread.run_sync(_run))


async def api_instagram_scheduled_delete(request: Request) -> JSONResponse:
    jid = request.path_params["job_id"]

    def _run():
        jobs = [j for j in _load_ig_scheduled() if j.get("id") != jid]
        _save_ig_scheduled(jobs)
        (IG_SCHEDULED_DIR / f"{jid}.jpg").unlink(missing_ok=True)

    await anyio.to_thread.run_sync(_run)
    return JSONResponse({"ok": True})


async def api_instagram_scheduled_run(request: Request) -> JSONResponse:
    jid = request.path_params["job_id"]

    def _run():
        jobs = _load_ig_scheduled()
        for job in jobs:
            if job.get("id") == jid:
                img_file = IG_SCHEDULED_DIR / f"{jid}.jpg"
                if not img_file.exists():
                    return {"ok": False, "error": "Imagen no encontrada"}, 404
                res, st = _publish_ig_bytes_sync(
                    img_file.read_bytes(),
                    str(job.get("caption") or ""),
                    str(job.get("format") or "feed"),
                )
                ok = bool(res.get("ok"))
                job["status"] = "published" if ok else "failed"
                job["result_message"] = res.get("message") or res.get("error") or ""
                job["executed_at"] = int(time.time() * 1000)
                if ok:
                    img_file.unlink(missing_ok=True)
                _save_ig_scheduled(jobs)
                return res, st
        return {"ok": False, "error": "Publicación programada no encontrada"}, 404

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_uptime(request: Request) -> JSONResponse:
    def _run():
        monitors = _fetch_uptime_monitors_sync()
        up_count = sum(1 for m in monitors if m["status"] == "up")
        down_count = sum(1 for m in monitors if m["status"] == "down")
        return {
            "ok": True,
            "monitors": monitors,
            "total": len(monitors),
            "up_count": up_count,
            "down_count": down_count,
            "all_up": down_count == 0 and len(monitors) > 0,
        }

    return JSONResponse(await anyio.to_thread.run_sync(_run))


async def api_bambu(request: Request) -> JSONResponse:
    force = request.query_params.get("force") == "1"

    def _run():
        data = _fetch_bambu_status_sync(0.0 if force else 8.0)
        if data.get("available"):
            _record_bambu_catalog_item_sync(data)
            data["linked_order"] = _get_bambu_linked_order_sync(str(data.get("task_name") or ""))
        return data

    data = await anyio.to_thread.run_sync(_run)
    return JSONResponse({"ok": True, **data})


async def api_bambu_link_order(request: Request) -> JSONResponse:
    body = await request.json()
    task_name = str(body.get("task_name") or "").strip()
    order_id = str(body.get("order_id") or "").strip()
    if not task_name:
        return JSONResponse({"ok": False, "error": "No hay ninguna impresión activa para asignar."}, status_code=400)

    def _run():
        key = _norm_task_key(task_name)
        data = _load_orders_3d()
        rates = data["rates"]
        now_ms = int(time.time() * 1000)
        grams = max(0.0, float(body.get("grams") or 0))
        hours = max(0.0, float(body.get("print_hours") or 0))

        target_order: dict[str, Any] | None = None
        if order_id:
            for o in data["orders"]:
                if o.get("id") == order_id:
                    prints = list(o.get("linked_prints") or [])
                    if not prints and (float(o.get("grams") or 0) > 0 or float(o.get("print_hours") or 0) > 0):
                        # Preserve any pre-existing manual grams/hours as Part 1
                        prints.append(
                            {
                                "key": f"manual_{o.get('id')}",
                                "task_name": str(o.get("title") or "Parte 1"),
                                "grams": round(float(o.get("grams") or 0), 1),
                                "hours": round(float(o.get("print_hours") or 0), 2),
                            }
                        )
                    existing_p = next((p for p in prints if p.get("key") == key), None)
                    if existing_p:
                        if grams > 0:
                            existing_p["grams"] = round(grams, 1)
                        if hours > 0:
                            existing_p["hours"] = round(hours, 2)
                    else:
                        prints.append(
                            {
                                "key": key,
                                "task_name": task_name,
                                "grams": round(grams, 1),
                                "hours": round(hours, 2),
                            }
                        )
                    o["linked_prints"] = prints
                    o["grams"] = round(sum(float(p.get("grams") or 0) for p in prints), 1)
                    o["print_hours"] = round(sum(float(p.get("hours") or 0) for p in prints), 2)
                    if o.get("status") in ("queued", "in_progress"):
                        o["status"] = "printing"
                    o["updated_at"] = now_ms
                    target_order = o
                    break
            if not target_order:
                return {"ok": False, "error": "Pedido no encontrado."}, 404
        else:
            client_name = str(body.get("client") or "").strip()
            if not client_name:
                return {"ok": False, "error": "Indica el nombre del cliente o elige un pedido existente."}, 400
            title = str(body.get("title") or "").strip() or re.sub(r"\.(gcode\.3mf|3mf|gcode)$", "", task_name, flags=re.I).replace("_", " ").strip()
            price = max(0.0, float(body.get("price") or 0))
            notes = str(body.get("notes") or "").strip()
            target_order = {
                "id": secrets.token_hex(6),
                "category": "3d",
                "title": title,
                "client": client_name,
                "notes": notes or f"Ligado a Bambulina ({task_name})",
                "price": price,
                "grams": round(grams, 1),
                "print_hours": round(hours, 2),
                "linked_prints": [
                    {
                        "key": key,
                        "task_name": task_name,
                        "grams": round(grams, 1),
                        "hours": round(hours, 2),
                    }
                ],
                "labor_minutes": max(0.0, float(body.get("labor_minutes") or 10)),
                "extra_cost": max(0.0, float(body.get("extra_cost") if body.get("extra_cost") is not None else rates.get("packaging_eur", 0.5))),
                "status": "printing",
                "paid": bool(body.get("paid", False)),
                "created_at": now_ms,
                "updated_at": now_ms,
            }
            data["orders"].append(target_order)

        _save_orders_3d(data)
        links = _load_bambu_links()
        links[key] = target_order["id"]
        _save_bambu_links(links)
        return {"ok": True, "order": _compute_order_metrics(target_order, rates)}, 200

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_bambu_unlink_order(request: Request) -> JSONResponse:
    task_name = str(request.query_params.get("task_name") or "").strip()

    def _run():
        key = _norm_task_key(task_name)
        links = _load_bambu_links()
        if key in links:
            links.pop(key, None)
            _save_bambu_links(links)

    await anyio.to_thread.run_sync(_run)
    return JSONResponse({"ok": True})


async def api_order_remove_print(request: Request) -> JSONResponse:
    order_id = request.path_params["order_id"]
    body = await request.json()
    pkey = str(body.get("key") or "").strip()

    def _run():
        data = _load_orders_3d()
        rates = data["rates"]
        for o in data["orders"]:
            if o.get("id") == order_id:
                prints = [p for p in (o.get("linked_prints") or []) if p.get("key") != pkey]
                o["linked_prints"] = prints
                o["grams"] = round(sum(float(p.get("grams") or 0) for p in prints), 1)
                o["print_hours"] = round(sum(float(p.get("hours") or 0) for p in prints), 2)
                o["updated_at"] = int(time.time() * 1000)
                _save_orders_3d(data)
                links = _load_bambu_links()
                if pkey in links and links[pkey] == order_id:
                    links.pop(pkey, None)
                    _save_bambu_links(links)
                return {"ok": True, "order": _compute_order_metrics(o, rates)}, 200
        return {"ok": False, "error": "Pedido no encontrado"}, 404

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


# --- Multi-Profile Wallapop API & Hourly Cloner ---

async def api_profiles_list(request: Request) -> JSONResponse:
    def _run():
        out = []
        for p in _get_profiles():
            pid = p["id"]
            logged = False
            if pid == "primary":
                logged = bool(session_info().get("logged_in"))
            else:
                logged = bool(p.get("cookies") or p.get("credentials"))
            out.append(
                {
                    "id": pid,
                    "name": p.get("name") or pid,
                    "color": p.get("color") or "#13c1ac",
                    "enabled": bool(p.get("enabled", True)),
                    "is_primary": pid == "primary",
                    "logged_in": logged,
                    "user_hash": p.get("user_hash") or "",
                }
            )
        return {"ok": True, "profiles": out}

    return JSONResponse(await anyio.to_thread.run_sync(_run))


async def api_profiles_add(request: Request) -> JSONResponse:
    body = await request.json()
    name = str(body.get("name") or "").strip()
    cookie_str = str(body.get("cookies") or "").strip()
    email = str(body.get("email") or "").strip()
    password = str(body.get("password") or "").strip()
    if not name:
        return JSONResponse({"ok": False, "error": "Pon un nombre al perfil (ej. Perfil 2)."}, status_code=400)
    if not cookie_str and not (email and password):
        return JSONResponse({"ok": False, "error": "Introduce cookies o email y contraseña del nuevo perfil."}, status_code=400)

    def _run():
        profiles = _get_profiles()
        pid = f"p_{secrets.token_hex(4)}"
        color = _PROFILE_COLORS[len(profiles) % len(_PROFILE_COLORS)]
        new_prof: dict[str, Any] = {
            "id": pid,
            "name": name,
            "color": color,
            "enabled": True,
            "is_primary": False,
        }
        if cookie_str:
            parsed = parse_cookie_string(cookie_str)
            missing = [k for k in WALLAPOP_COOKIE_KEYS if not parsed.get(k)]
            if missing:
                return {"ok": False, "error": f"Faltan cookies obligatorias: {', '.join(missing)}"}, 400
            new_prof["auth_type"] = "cookies"
            new_prof["cookies"] = parsed
        else:
            try:
                tmp_client = Wallapop()
                token, refresh = tmp_client.login(email, password)
                new_prof["auth_type"] = "credentials"
                new_prof["credentials"] = {
                    "email": email,
                    "access_token": token,
                    "refresh_token": refresh,
                    "user": tmp_client.user or {},
                }
            except Exception as exc:
                return {"ok": False, "error": f"Error iniciando sesión: {exc}"}, 400

        profiles.append(new_prof)
        _save_wp_profiles_raw(profiles)
        _invalidate_profile_client(pid)
        try:
            c = _get_client(pid)
            r = c.unread_count()
            if not r.ok:
                profiles = [p for p in profiles if p["id"] != pid]
                _save_wp_profiles_raw(profiles)
                return {"ok": False, "error": f"Wallapop rechazó la sesión (HTTP {r.status})."}, 400
            uh = _extract_user_hash(c) or ""
            new_prof["user_hash"] = uh
            _save_wp_profiles_raw(profiles)
        except Exception as exc:
            profiles = [p for p in profiles if p["id"] != pid]
            _save_wp_profiles_raw(profiles)
            return {"ok": False, "error": f"Error verificando el perfil: {exc}"}, 400

        return {"ok": True, "profile": {"id": pid, "name": name, "color": color, "enabled": True}}, 200

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_profiles_update(request: Request) -> JSONResponse:
    pid = request.path_params["profile_id"]
    body = await request.json()

    def _run():
        profiles = _get_profiles()
        target = next((p for p in profiles if p["id"] == pid), None)
        if not target:
            return {"ok": False, "error": "Perfil no encontrado"}, 404
        if "name" in body and str(body["name"]).strip():
            target["name"] = str(body["name"]).strip()
        if "enabled" in body:
            target["enabled"] = bool(body["enabled"])
        if "cookies" in body and str(body["cookies"]).strip() and pid != "primary":
            parsed = parse_cookie_string(str(body["cookies"]).strip())
            target["auth_type"] = "cookies"
            target["cookies"] = parsed
        _save_wp_profiles_raw(profiles)
        _invalidate_profile_client(pid)
        return {"ok": True}, 200

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_profiles_delete(request: Request) -> JSONResponse:
    pid = request.path_params["profile_id"]
    if pid == "primary":
        return JSONResponse({"ok": False, "error": "No se puede eliminar el perfil principal."}, status_code=400)

    def _run():
        profiles = [p for p in _get_profiles() if p["id"] != pid]
        _save_wp_profiles_raw(profiles)
        _invalidate_profile_client(pid)

    await anyio.to_thread.run_sync(_run)
    return JSONResponse({"ok": True})


async def api_profiles_clone_schedule(request: Request) -> JSONResponse:
    body = await request.json()
    src_pid = str(body.get("source_profile_id") or "primary").strip()
    dst_pid = str(body.get("target_profile_id") or "").strip()
    interval_h = max(0.5, min(72.0, float(body.get("interval_hours") or 2)))
    skip_existing = bool(body.get("skip_existing", True))
    if not dst_pid or dst_pid == src_pid:
        return JSONResponse({"ok": False, "error": "Elige un perfil origen y un perfil destino distintos."}, status_code=400)

    def _run():
        src_client = _get_client(src_pid)
        src_uh = _extract_user_hash(src_client)
        if not src_uh:
            return {"ok": False, "error": "No se pudo leer el usuario del perfil origen."}, 400
        src_items = [
            it for it in src_client.seller_items(src_uh, pages=4, max_items=120)
            if not getattr(it, "sold", False)
        ]
        if not src_items:
            return {"ok": False, "error": "El perfil origen no tiene anuncios activos para duplicar."}, 400

        existing_titles: set[str] = set()
        if skip_existing:
            try:
                dst_client = _get_client(dst_pid)
                dst_uh = _extract_user_hash(dst_client)
                if dst_uh:
                    for it in dst_client.seller_items(dst_uh, pages=4, max_items=120):
                        if not getattr(it, "sold", False):
                            t = re.sub(r"\s+", " ", str(getattr(it, "title", "") or "").strip().lower())
                            if t:
                                existing_titles.add(t)
            except Exception:
                pass
            for j in _load_scheduled_jobs():
                if j.get("status") == "pending" and (
                    dst_pid in (j.get("target_profiles") or []) or j.get("target_profile_id") == dst_pid
                ):
                    t = re.sub(r"\s+", " ", str(j.get("title") or "").strip().lower())
                    if t:
                        existing_titles.add(t)

        jobs = _load_scheduled_jobs()
        now_ts = time.time() + 120  # First upload in 2 minutes
        added = 0
        skipped = 0
        profs = {p["id"]: p.get("name") or p["id"] for p in _get_profiles()}
        dst_name = profs.get(dst_pid, dst_pid)

        for it in src_items:
            iid = str(getattr(it, "id", None) or getattr(it, "item_id", "") or "")
            title = str(getattr(it, "title", "") or "").strip()[:50]
            if not iid or not title:
                continue
            norm_t = re.sub(r"\s+", " ", title.lower())
            if skip_existing and norm_t in existing_titles:
                skipped += 1
                continue
            existing_titles.add(norm_t)
            pub_ts = now_ts + added * interval_h * 3600.0
            pub_iso = datetime.fromtimestamp(pub_ts).strftime("%Y-%m-%dT%H:%M")
            jobs.append(
                {
                    "id": secrets.token_hex(6),
                    "title": title,
                    "description": str(getattr(it, "description", "") or "")[:640],
                    "price": float(getattr(it, "price", 0) or 0),
                    "condition": str(getattr(it, "condition", "") or "good"),
                    "category_leaf_id": str(getattr(it, "category", None) or getattr(it, "category_id", None) or "10088"),
                    "shipping_allowed": bool(getattr(it, "shippable", True)),
                    "max_weight_kg": 1,
                    "publish_at": pub_iso,
                    "publish_at_ts": pub_ts,
                    "photos_count": len(getattr(it, "images", None) or []) or 1,
                    "photo_paths": [],
                    "clone_source_profile_id": src_pid,
                    "clone_source_item_id": iid,
                    "target_profile_id": dst_pid,
                    "target_profiles": [dst_pid],
                    "target_profile_name": dst_name,
                    "status": "pending",
                    "created_at": int(time.time() * 1000),
                }
            )
            added += 1

        _save_scheduled_jobs(jobs)
        return {
            "ok": True,
            "scheduled": added,
            "skipped": skipped,
            "interval_hours": interval_h,
            "target_name": dst_name,
            "message": f"🚀 {added} anuncio(s) programados cada {interval_h:g}h en {dst_name}" + (f" ({skipped} omitidos por existir ya)" if skipped else ""),
        }, 200

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_bambu_parse_3mf(request: Request) -> JSONResponse:
    form = await request.form()
    upload = form.get("file")
    if not upload or not hasattr(upload, "read"):
        return JSONResponse({"ok": False, "error": "Adjunta un archivo .3mf de Bambu Studio o MakerWorld."}, status_code=400)
    raw = await upload.read()
    if not raw:
        return JSONResponse({"ok": False, "error": "El archivo .3mf está vacío."}, status_code=400)
    fname = str(getattr(upload, "filename", "modelo.3mf") or "modelo.3mf")
    payload, status = await anyio.to_thread.run_sync(_parse_3mf_bytes_sync, raw, fname)
    return JSONResponse(payload, status_code=status)


async def api_bambu_scan_screenshot(request: Request) -> JSONResponse:
    form = await request.form()
    upload = form.get("photo")
    if not upload or not hasattr(upload, "read"):
        return JSONResponse({"ok": False, "error": "Adjunta una captura de MakerWorld o Bambu Handy."}, status_code=400)
    raw = await upload.read()
    if not raw:
        return JSONResponse({"ok": False, "error": "La imagen está vacía."}, status_code=400)
    mime = getattr(upload, "content_type", None) or "image/jpeg"
    b64 = base64.b64encode(raw).decode("ascii")

    prompt = (
        "Analiza esta captura de pantalla de MakerWorld, Bambu Handy o Bambu Studio.\n"
        "Extrae el nombre del modelo 3D y TODOS los perfiles de impresión o platos visibles con su consumo de filamento (en gramos) y tiempo de impresión (en horas decimales, por ejemplo 4h 30m -> 4.5, 45m -> 0.75).\n"
        "Devuelve EXCLUSIVAMENTE un JSON con:\n"
        "- title: título limpio y comercial en español del modelo 3D (máx. 50 caracteres)\n"
        "- notes: breve descripción de 1 frase de qué es el modelo\n"
        "- profiles: lista de objetos con:\n"
        "    - name: nombre del perfil o plato (ej. 'Perfil estándar A1', 'Versión grande', etc.)\n"
        "    - grams: número con los gramos totales de filamento (ej. 145.5; si no aparece pon 0)\n"
        "    - hours: número con las horas totales de impresión en decimal (ej. 3.5; si no aparece pon 0)\n"
        "    - material: tipo de filamento si sale (ej. 'PLA', 'PETG', o 'PLA')\n"
        "    - colors: texto corto si se ven colores o número de colores (ej. '3 colores', 'Negro', o '')\n"
    )
    parts = [
        {"inlineData": {"mimeType": mime, "data": b64}},
        {"text": prompt},
    ]
    payload, status = await anyio.to_thread.run_sync(_call_gemini_sync, parts, True)
    return JSONResponse(payload, status_code=status)


async def api_bambu_catalog_list(request: Request) -> JSONResponse:
    items = await anyio.to_thread.run_sync(_load_bambu_catalog)
    return JSONResponse({"ok": True, "items": items})


async def api_bambu_catalog_image(request: Request) -> Response:
    item_id = re.sub(r"[^a-zA-Z0-9_-]", "", request.path_params["item_id"])
    p = BAMBU_CATALOG_IMG_DIR / f"{item_id}.jpg"
    if not p.exists():
        return Response(status_code=404)
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=3600"})


async def api_bambu_catalog_delete(request: Request) -> JSONResponse:
    item_id = request.path_params["item_id"]

    def _run():
        items = [x for x in _load_bambu_catalog() if x.get("id") != item_id]
        _save_bambu_catalog(items)
        (BAMBU_CATALOG_IMG_DIR / f"{item_id}.jpg").unlink(missing_ok=True)

    await anyio.to_thread.run_sync(_run)
    return JSONResponse({"ok": True})


async def api_bambu_image(request: Request) -> Response:
    kind = str(request.query_params.get("kind") or "cover").strip().lower()

    def _run() -> tuple[bytes, str] | None:
        if not SUPERVISOR_TOKEN:
            return None
        b = _fetch_bambu_status_sync(max_age=30.0)
        if not b.get("available"):
            return None
        if kind == "camera" and b.get("camera_entity"):
            url = f"http://supervisor/core/api/camera_proxy/{b['camera_entity']}"
        elif b.get("cover_entity"):
            url = f"http://supervisor/core/api/image_proxy/{b['cover_entity']}"
        else:
            return None
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {SUPERVISOR_TOKEN}"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                ctype = r.headers.get("Content-Type") or "image/jpeg"
                return r.read(), ctype
        except Exception:
            return None

    res = await anyio.to_thread.run_sync(_run)
    if not res:
        return Response(status_code=404)
    return Response(res[0], media_type=res[1], headers={"Cache-Control": "no-store"})


async def api_ha_system_health(request: Request) -> JSONResponse:
    data = await anyio.to_thread.run_sync(_fetch_ha_system_health_sync)
    return JSONResponse({"ok": True, **data})


async def api_ha_calendar_event(request: Request) -> JSONResponse:
    body = await request.json()
    summary = str(body.get("summary") or "").strip()
    start_raw = str(body.get("start_at") or "").strip()
    duration_min = max(15, min(240, int(body.get("duration_min") or 30)))
    description = str(body.get("description") or "").strip()
    location = str(body.get("location") or "").strip()
    if not summary or not start_raw:
        return JSONResponse({"ok": False, "error": "Indica título y fecha/hora de la entrega."}, status_code=400)
    try:
        dt_start = datetime.fromisoformat(start_raw)
        dt_end = dt_start + timedelta(minutes=duration_min)
        start_str = dt_start.strftime("%Y-%m-%d %H:%M:%S")
        end_str = dt_end.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return JSONResponse({"ok": False, "error": "Formato de fecha/hora inválido."}, status_code=400)

    ok, msg = await anyio.to_thread.run_sync(
        _create_ha_calendar_event_sync, summary, start_str, end_str, description, location, ""
    )
    return JSONResponse({"ok": ok, "message": msg}, status_code=(200 if ok else 400))


routes = [
    Route("/", index_page),
    Route("/manifest.json", manifest_json),
    Route("/sw.js", sw_js),
    Route("/public/ig/{token}.jpg", public_ig_image),
    Route("/api/auth/status", api_auth_status),
    Route("/api/auth/login", api_auth_login, methods=["POST"]),
    Route("/api/auth/logout", api_auth_logout, methods=["POST"]),
    Route("/api/status", api_status),
    Route("/api/uptime", api_uptime),
    Route("/api/bambu", api_bambu),
    Route("/api/bambu/image", api_bambu_image),
    Route("/api/bambu/link-order", api_bambu_link_order, methods=["POST"]),
    Route("/api/bambu/link-order", api_bambu_unlink_order, methods=["DELETE"]),
    Route("/api/bambu/parse-3mf", api_bambu_parse_3mf, methods=["POST"]),
    Route("/api/bambu/scan-screenshot", api_bambu_scan_screenshot, methods=["POST"]),
    Route("/api/bambu/catalog", api_bambu_catalog_list),
    Route("/api/bambu/catalog/{item_id}/image", api_bambu_catalog_image),
    Route("/api/bambu/catalog/{item_id}", api_bambu_catalog_delete, methods=["DELETE"]),
    Route("/api/profiles", api_profiles_list),
    Route("/api/profiles", api_profiles_add, methods=["POST"]),
    Route("/api/profiles/clone-schedule", api_profiles_clone_schedule, methods=["POST"]),
    Route("/api/profiles/{profile_id}", api_profiles_update, methods=["PUT"]),
    Route("/api/profiles/{profile_id}", api_profiles_delete, methods=["DELETE"]),
    Route("/api/ha/system-health", api_ha_system_health),
    Route("/api/ha/calendar/event", api_ha_calendar_event, methods=["POST"]),
    Route("/api/changelog", api_changelog),
    Route("/api/settings", api_settings_get),
    Route("/api/settings", api_settings_save, methods=["POST"]),
    Route("/api/autoreply/run", api_autoreply_run_now, methods=["POST"]),
    Route("/api/republish/run", api_republish_run_now, methods=["POST"]),
    Route("/api/weekly-summary/test", api_weekly_summary_test, methods=["POST"]),
    Route("/api/alexa/test", api_alexa_test, methods=["POST"]),
    Route("/api/notify/test", api_notify_test, methods=["POST"]),
    Route("/api/push/vapid-public-key", api_push_vapid),
    Route("/api/push/subscribe", api_push_subscribe, methods=["POST"]),
    Route("/api/push/unsubscribe", api_push_unsubscribe, methods=["POST"]),
    Route("/api/push/test", api_push_test, methods=["POST"]),
    Route("/api/push/should-show", api_push_should_show),
    Route("/api/session/cookies", api_session_cookies, methods=["POST"]),
    Route("/api/session/login", api_session_login, methods=["POST"]),
    Route("/api/session/logout", api_session_logout, methods=["POST"]),
    Route("/api/inbox", api_inbox),
    Route("/api/conversations/{conv_id}", api_conversation),
    Route("/api/conversations/{conv_id}/reply", api_reply, methods=["POST"]),
    Route("/api/conversations/{conv_id}/ai-mute", api_chat_ai_mute, methods=["POST"]),
    Route("/api/conversations/{conv_id}/ai-suggest", api_ai_suggest, methods=["POST"]),
    Route("/api/offers/{offer_id}/respond", api_offer_respond, methods=["POST"]),
    Route("/api/offers/{offer_id}/counter", api_offer_counter, methods=["POST"]),
    Route("/api/ai/extract-order", api_ai_extract_order, methods=["POST"]),
    Route("/api/ai/quote-message", api_ai_quote_message, methods=["POST"]),
    Route("/api/inbox/bulk-reply", api_bulk_reply, methods=["POST"]),
    Route("/api/chats/{conv_id}/dismiss-cold", api_dismiss_cold, methods=["POST"]),
    Route("/api/orders3d", api_orders_3d_list),
    Route("/api/orders3d", api_orders_3d_save, methods=["POST"]),
    Route("/api/orders3d/rates", api_orders_3d_rates, methods=["POST"]),
    Route("/api/orders3d/{order_id}", api_orders_3d_save, methods=["PUT"]),
    Route("/api/orders3d/{order_id}", api_orders_3d_delete, methods=["DELETE"]),
    Route("/api/orders3d/{order_id}/remove-print", api_order_remove_print, methods=["POST"]),
    Route("/api/expenses", api_expense_save, methods=["POST"]),
    Route("/api/expenses/batch", api_expense_batch, methods=["POST"]),
    Route("/api/expenses/{exp_id}", api_expense_save, methods=["PUT"]),
    Route("/api/expenses/{exp_id}", api_expense_delete, methods=["DELETE"]),
    Route("/api/ai/scan-expenses", api_ai_scan_expenses, methods=["POST"]),
    Route("/api/ai/describe-photo", api_ai_describe_photo, methods=["POST"]),
    Route("/api/ai/enhance-photo", api_ai_enhance_photo, methods=["POST"]),
    Route("/api/ai/instagram-post", api_ai_instagram_post, methods=["POST"]),
    Route("/api/instagram/detect", api_instagram_detect, methods=["POST"]),
    Route("/api/instagram/publish", api_instagram_publish, methods=["POST"]),
    Route("/api/instagram/best-time", api_instagram_best_time, methods=["POST"]),
    Route("/api/instagram/scheduled", api_instagram_scheduled_list),
    Route("/api/instagram/scheduled", api_instagram_scheduled_create, methods=["POST"]),
    Route("/api/instagram/scheduled/{job_id}", api_instagram_scheduled_delete, methods=["DELETE"]),
    Route("/api/instagram/scheduled/{job_id}/run", api_instagram_scheduled_run, methods=["POST"]),
    Route("/api/ai/usage/reset", api_ai_usage_reset, methods=["POST"]),
    Route("/api/ai/improve-item", api_ai_improve_item, methods=["POST"]),
    Route("/api/ai/best-time", api_ai_best_time, methods=["POST"]),
    Route("/api/scheduled", api_scheduled_list),
    Route("/api/scheduled", api_scheduled_create, methods=["POST"]),
    Route("/api/scheduled/{job_id}", api_scheduled_delete, methods=["DELETE"]),
    Route("/api/scheduled/{job_id}/run", api_scheduled_run_now, methods=["POST"]),
    Route("/api/items", api_items),
    Route("/api/items/apply-pack-discount", api_items_apply_pack_discount, methods=["POST"]),
    Route("/api/items/publish", api_publish_item, methods=["POST"]),
    Route("/api/items/{item_id}", api_edit_item, methods=["PUT"]),
    Route("/api/items/{item_id}/photos", api_item_photos),
    Route("/api/items/{item_id}/photos", api_item_photos_order, methods=["PUT"]),
    Route("/api/items/{item_id}/photos/upload", api_item_photo_upload, methods=["POST"]),
    Route("/api/items/{item_id}/photos/nano-banana", api_item_photo_nano_banana, methods=["POST"]),
    Route("/api/items/{item_id}/action", api_item_action, methods=["POST"]),
    Route("/api/items/{item_id}/republish", api_republish_item, methods=["POST"]),
    Route("/api/items/{item_id}/drop-price", api_drop_price, methods=["POST"]),
    Route("/api/sales", api_sales),
    Route("/api/sales/{request_id}/label", api_sale_label_get),
    Route("/api/sales/{request_id}/label", api_sale_label_save, methods=["POST"]),
    Route("/api/sales/{request_id}/label-upload", api_sale_label_upload, methods=["POST"]),
    Route("/api/sales/{request_id}/label-image", api_sale_label_image),
    Route("/api/market-price", api_market_price),
    Route("/api/reputation", api_reputation),
    Route("/api/categories", api_categories),
    Mount("/static", app=StaticFiles(directory=str(STATIC_DIR)), name="static"),
]

app = Starlette(routes=routes, lifespan=lifespan)
app.add_middleware(AuthMiddleware)
