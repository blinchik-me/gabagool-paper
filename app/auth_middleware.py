"""HTTP Basic Auth для дашборда и API (без пароля на /health)."""

from __future__ import annotations

import base64
import html
import secrets
from typing import Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response


def _need_auth(request: Request) -> Response:
    headers = {"WWW-Authenticate": 'Basic realm="Gabagool paper"'}
    accept = request.headers.get("accept", "")
    if "text/html" in accept.lower():
        base = html.escape(str(request.base_url))
        host = html.escape(request.url.hostname or "")
        port = request.url.port
        port_s = f":{port}" if port else ""
        page = f"""<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Нужен вход</title>
  <style>
    body {{ font-family: system-ui, sans-serif; max-width: 40rem; margin: 2rem auto; padding: 0 1rem; line-height: 1.5; }}
    code {{ background: #f4f4f4; padding: 0.1rem 0.35rem; border-radius: 4px; }}
  </style>
</head>
<body>
  <h1>401 — требуется авторизация</h1>
  <p>Используйте логин и пароль из файла <code>.env</code> на сервере:</p>
  <ul>
    <li><code>DASHBOARD_AUTH_USER</code> — имя пользователя</li>
    <li><code>DASHBOARD_AUTH_PASSWORD</code> — пароль</li>
  </ul>
  <p><strong>В браузере</strong> обычно появляется системное окно «логин / пароль». Обновите страницу (F5) или откройте ссылку в <strong>режиме инкогнито</strong>, если окна не было.</p>
  <p><strong>Через curl:</strong></p>
  <pre>curl -u "ВАШ_ЛОГИН:ВАШ_ПАРОЛЬ" {base}</pre>
  <p>Либо один раз вставьте учётные данные в URL (осторожно: пароль может попасть в историю браузера):</p>
  <pre>http://ЛОГИН:ПАРОЛЬ@{host}{port_s}/</pre>
</body>
</html>"""
        return Response(
            content=page,
            status_code=401,
            headers=headers,
            media_type="text/html; charset=utf-8",
        )
    return Response(
        content="Authentication required",
        status_code=401,
        headers=headers,
        media_type="text/plain",
    )


class BasicAuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: Callable, *, user: str, password: str) -> None:
        super().__init__(app)
        self._user = user
        self._password = password

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        if request.url.path == "/health":
            return await call_next(request)
        if request.method == "OPTIONS":
            return await call_next(request)

        auth = request.headers.get("Authorization") or request.headers.get("authorization")
        if not auth or not auth.lower().startswith("basic "):
            return _need_auth(request)
        try:
            payload = base64.b64decode(auth.split(None, 1)[1].strip(), validate=True).decode("utf-8")
        except (IndexError, ValueError, UnicodeDecodeError):
            return _need_auth(request)
        username, sep, password = payload.partition(":")
        if sep != ":":
            return _need_auth(request)
        u_ok = secrets.compare_digest(username, self._user)
        p_ok = secrets.compare_digest(password, self._password)
        if not (u_ok and p_ok):
            return _need_auth(request)
        return await call_next(request)
