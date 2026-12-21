from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import shutil
import tempfile
import urllib.error
import urllib.request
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
from wallapop_mcp.session import SessionError, build_client, session_info

STATIC_DIR = Path(__file__).parent / "static"
APP_PASSWORD = os.environ.get("APP_PASSWORD", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
HA_ADDON = os.environ.get("HA_ADDON", "0") == "1"
AUTH_COOKIE_NAME = "wp_mgr_auth"
_SIGNING_SECRET = (APP_PASSWORD or secrets.token_hex(32)).encode("utf-8")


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
            or path in ("/manifest.json", "/api/auth/status", "/api/auth/login", "/api/auth/logout")
        ):
            return await call_next(request)
        if not _is_authenticated(request):
            return JSONResponse({"ok": False, "error": "No autorizado. Inicia sesión en la app."}, status_code=401)
        return await call_next(request)


def _get_client() -> Wallapop:
    client, _ = build_client(required=True)
    return client


def _json_from_resp(resp: Any) -> dict[str, Any]:
    ok = bool(getattr(resp, "ok", False))
    status = int(getattr(resp, "status", 200 if ok else 400))
    data = getattr(resp, "data", None)
    err = getattr(resp, "error_reason", "") or ("" if ok else f"Error de Wallapop (HTTP {status})")
    res = {"ok": ok, "status": status, "data": data}
    if not ok:
        res["error"] = err
    return res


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


# --- Static / PWA ---

async def index_page(request: Request) -> Response:
    return FileResponse(STATIC_DIR / "index.html")


async def manifest_json(request: Request) -> Response:
    return FileResponse(STATIC_DIR / "manifest.json", media_type="application/manifest+json")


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


# --- Wallapop Status & Session ---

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
            "logged_in": bool(info.get("logged_in")),
            "verified": verified,
            "source": info.get("source"),
            "expiry": info.get("expiry"),
            "unread_count": unread,
            "user_hash": user_hash,
            "ai_enabled": bool(GEMINI_API_KEY),
        }

    return JSONResponse(await anyio.to_thread.run_sync(_run))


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


# --- Inbox & Chats ---

async def api_inbox(request: Request) -> JSONResponse:
    def _run():
        try:
            client = _get_client()
            resp = client.inbox()
            if not resp.ok or not isinstance(resp.data, dict):
                return {"ok": False, "error": resp.error_reason or f"Wallapop devolvió HTTP {resp.status}"}, 400
            data = resp.data
            convs = []
            for c in data.get("conversations", []):
                msgs = (c.get("messages") or {}).get("messages") or []
                last = msgs[0] if msgs else {}
                item = c.get("item") or {}
                user = c.get("with_user") or {}
                price = item.get("price") or {}
                convs.append(
                    {
                        "id": c.get("hash"),
                        "unread": c.get("unread_messages", 0),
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
                            "text": last.get("text", ""),
                            "from_self": bool(last.get("from_self", False)),
                            "timestamp": last.get("timestamp", 0),
                            "type": last.get("type", "text"),
                        },
                    }
                )
            return {
                "ok": True,
                "unread_total": data.get("unread_messages", 0),
                "conversations": convs,
            }, 200
        except SessionError as exc:
            return {"ok": False, "error": str(exc)}, 401
        except Exception as exc:
            return {"ok": False, "error": str(exc)}, 500

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_conversation(request: Request) -> JSONResponse:
    conv_id = request.path_params["conv_id"]

    def _run():
        try:
            client = _get_client()
            resp = client.conversation_thread(conv_id)
            if not resp.ok:
                return {"ok": False, "error": resp.error_reason or f"HTTP {resp.status}"}, 400
            data = resp.data
            raw_msgs = data.get("messages", []) if isinstance(data, dict) else data
            if isinstance(raw_msgs, dict):
                raw_msgs = raw_msgs.get("messages", [])
            msgs = [
                {
                    "id": m.get("id"),
                    "text": m.get("text", ""),
                    "from_self": bool(m.get("from_self", False)),
                    "timestamp": m.get("timestamp", 0),
                    "type": m.get("type", "text"),
                }
                for m in raw_msgs
            ]
            msgs.sort(key=lambda x: x["timestamp"])
            return {"ok": True, "messages": msgs}, 200
        except Exception as exc:
            return {"ok": False, "error": str(exc)}, 500

    payload, status = await anyio.to_thread.run_sync(_run)
    return JSONResponse(payload, status_code=status)


async def api_reply(request: Request) -> JSONResponse:
    conv_id = request.path_params["conv_id"]
    body = await request.json()
    text = str(body.get("message", "")).strip()
    if not text:
        return JSONResponse({"ok": False, "error": "El mensaje no puede estar vacío."}, status_code=400)

    def _run():
        try:
            client = _get_client()
            report: dict[str, Any] = {}
            resp = client.reply_to_conversation(conv_id, text, report=report)
            ok = bool(resp.ok)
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


async def api_ai_suggest(request: Request) -> JSONResponse:
    if not GEMINI_API_KEY:
        return JSONResponse(
            {"ok": False, "error": "Añade tu gemini_api_key en las opciones del add-on para usar sugerencias IA."},
            status_code=400,
        )
    body = await request.json()
    item_title = str(body.get("item_title", "el artículo"))
    item_price = body.get("item_price", "")
    buyer_name = str(body.get("buyer_name", "el comprador"))
    instruction = str(body.get("instruction", "")).strip()
    messages = body.get("messages", [])[-10:]

    transcript = "\n".join(
        f"{'Yo' if m.get('from_self') else buyer_name}: {m.get('text', '')}"
        for m in messages
        if m.get("text")
    )
    prompt = (
        f"Eres el vendedor de '{item_title}' ({item_price} €) en Wallapop (España). "
        "Redacta una respuesta corta, natural, amable y directa en español (castellano), "
        "sin comillas ni explicaciones, lista para enviar por el chat.\n"
    )
    if instruction:
        prompt += f"Instrucción del vendedor: {instruction}\n"
    prompt += f"\nÚltimos mensajes del chat:\n{transcript}\n\nRespuesta:"

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
    )

    def _call_gemini():
        req_body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
        req = urllib.request.Request(
            url, data=req_body, headers={"Content-Type": "application/json"}, method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                suggestion = (
                    data.get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [{}])[0]
                    .get("text", "")
                    .strip()
                )
                return {"ok": True, "suggestion": suggestion}, 200
        except urllib.error.HTTPError as he:
            return {"ok": False, "error": f"Error de Gemini (HTTP {he.code})"}, 502
        except Exception as exc:
            return {"ok": False, "error": str(exc)}, 500

    payload, status = await anyio.to_thread.run_sync(_call_gemini)
    return JSONResponse(payload, status_code=status)


# --- My Items (Listings) ---

async def api_items(request: Request) -> JSONResponse:
    def _run():
        try:
            client = _get_client()
            user_hash = _extract_user_hash(client)
            items_out = []
            if user_hash:
                raw_items = client.seller_items(user_hash, pages=2, max_items=60)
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
                    items_out.append(
                        {
                            "id": getattr(it, "id", None) or getattr(it, "item_id", ""),
                            "title": getattr(it, "title", ""),
                            "description": getattr(it, "description", ""),
                            "price": getattr(it, "price", 0),
                            "currency": getattr(it, "currency", "EUR"),
                            "reserved": bool(getattr(it, "reserved", False)),
                            "sold": bool(getattr(it, "sold", False)),
                            "image_url": img_url,
                            "url": getattr(it, "url", ""),
                            "category_id": getattr(it, "category_id", None),
                            "condition": getattr(it, "condition", ""),
                        }
                    )
            return {"ok": True, "items": items_out}, 200
        except SessionError as exc:
            return {"ok": False, "error": str(exc)}, 401
        except Exception as exc:
            return {"ok": False, "error": str(exc)}, 500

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
                kwargs["title"] = str(body["title"]).strip()
            if body.get("description") is not None:
                kwargs["description"] = str(body["description"]).strip()
            if body.get("price") is not None and str(body["price"]).strip() != "":
                kwargs["price"] = float(body["price"])
            if body.get("condition"):
                kwargs["condition"] = str(body["condition"])
            resp = client.edit_item(item_id, **kwargs)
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


async def api_categories(request: Request) -> JSONResponse:
    def _run():
        try:
            client = _get_client()
            cats = client.categories()
            return {"ok": True, "categories": cats}, 200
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
    max_weight_kg = int(str(form.get("max_weight_kg", "2") or "2"))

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

        def _run():
            try:
                client = _get_client()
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
                return _json_from_resp(resp), (200 if resp.ok else 400)
            except Exception as exc:
                return {"ok": False, "error": str(exc)}, 500

        payload, status = await anyio.to_thread.run_sync(_run)
        return JSONResponse(payload, status_code=status)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


routes = [
    Route("/", index_page),
    Route("/manifest.json", manifest_json),
    Route("/api/auth/status", api_auth_status),
    Route("/api/auth/login", api_auth_login, methods=["POST"]),
    Route("/api/auth/logout", api_auth_logout, methods=["POST"]),
    Route("/api/status", api_status),
    Route("/api/session/cookies", api_session_cookies, methods=["POST"]),
    Route("/api/session/login", api_session_login, methods=["POST"]),
    Route("/api/session/logout", api_session_logout, methods=["POST"]),
    Route("/api/inbox", api_inbox),
    Route("/api/conversations/{conv_id}", api_conversation),
    Route("/api/conversations/{conv_id}/reply", api_reply, methods=["POST"]),
    Route("/api/conversations/{conv_id}/ai-suggest", api_ai_suggest, methods=["POST"]),
    Route("/api/items", api_items),
    Route("/api/items/publish", api_publish_item, methods=["POST"]),
    Route("/api/items/{item_id}", api_edit_item, methods=["PUT"]),
    Route("/api/items/{item_id}/action", api_item_action, methods=["POST"]),
    Route("/api/categories", api_categories),
    Mount("/static", app=StaticFiles(directory=str(STATIC_DIR)), name="static"),
]

app = Starlette(routes=routes)
app.add_middleware(AuthMiddleware)
