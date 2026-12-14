from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from ..auth import SESSION_COOKIE, SESSION_SECONDS, auth_enabled, check_credentials, make_token

router = APIRouter(tags=["auth"])


def _safe_next(value: str | None) -> str:
    if value and value.startswith("/") and not value.startswith("//"):
        return value
    return "/"


@router.get("/login")
def login_form(request: Request, next: str | None = None):
    if not auth_enabled():
        return RedirectResponse(_safe_next(next), status_code=302)
    return request.app.state.templates.TemplateResponse(
        request,
        "login.html",
        {"next": _safe_next(next), "error": None},
    )


@router.post("/login")
def login_submit(
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
    next: str = Form("/"),
):
    target = _safe_next(next)
    if not auth_enabled():
        return RedirectResponse(target, status_code=303)
    if not check_credentials(username, password):
        response = request.app.state.templates.TemplateResponse(
            request,
            "login.html",
            {"next": target, "error": "Invalid username or password."},
            status_code=401,
        )
        return response
    response = RedirectResponse(target, status_code=303)
    response.set_cookie(
        SESSION_COOKIE,
        make_token(),
        max_age=SESSION_SECONDS,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return response


@router.get("/logout")
def logout():
    response = RedirectResponse("/login", status_code=302)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response
