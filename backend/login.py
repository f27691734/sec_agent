"""Browser authorization for a private, single-owner installation."""
import os
import re
import secrets
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response

from . import review
from .codeagent import CodeAgent
from .skill import ReviewError

router = APIRouter()
PREFIX = "/api/codeagent/login"
COOKIE = "secagent-login"
STATES = {"idle", "previous", "busy", "starting", "waiting", "cancelling", "completed", "failed", "untrusted",
          "expired", "cancelled", "required", "disabled"}


def check_origin(request: Request):
    # A remote installation must set a canonical HTTPS origin and authenticate
    # its owner at the reverse proxy. Never trust forwarded host headers here.
    origin = request.headers.get("origin", "")
    expected = os.getenv("SEC_AGENT_WEB_ORIGIN", "").rstrip("/")
    host = request.headers.get("host", "")
    local = re.fullmatch(r"(?:127\.0\.0\.1|localhost|\[::1\])(?::[0-9]{1,5})?", host)
    allowed = (origin == expected and origin.startswith("https://") and origin == "https://" + host
               if expected else local and origin in {"http://" + host, "https://" + host})
    if not allowed or request.headers.get("x-sec-agent") != "login":
        raise HTTPException(403, "请使用本机地址或已配置的个人 HTTPS 入口登录。")
    return origin.startswith("https://")


@router.post(PREFIX + "/{action}")
def browser_login(action: str, request: Request, response: Response):
    if action not in {"start", "status", "cancel"}:
        raise HTTPException(404, "未知登录操作。")
    secure = check_origin(request)
    if review.RUNTIME != "codeagent":
        return {"state": "disabled"}
    owner = request.cookies.get(COOKIE, "")
    if not re.fullmatch("[0-9a-f]{64}", owner):
        owner = secrets.token_hex(32)
    try:
        reply = CodeAgent().request("POST", "/auth/" + action, {"owner": owner})
        state = reply.get("state")
        if not isinstance(state, str) or state not in STATES:
            raise ValueError
        result = {"state": state}
        if state == "waiting" and action != "cancel":
            url = reply.get("url")
            if not isinstance(url, str) or not url.isascii() or len(url) > 8192 or "\\" in url:
                raise ValueError
            parsed = urlsplit(url)
            if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None:
                raise ValueError
            result["url"] = url
    except (ReviewError, ValueError):
        raise HTTPException(503, "登录服务暂不可用，请检查 CodeAgent 桥接版本。") from None
    if action == "start" and state in {"starting", "waiting"}:
        response.set_cookie(COOKIE, owner, max_age=600, httponly=True, secure=secure,
                            samesite="strict", path=PREFIX)
    response.headers["Referrer-Policy"] = "no-referrer"
    return result
