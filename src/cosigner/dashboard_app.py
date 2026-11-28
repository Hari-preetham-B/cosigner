"""Authenticated owner API for the Cosigner dashboard."""

import hmac
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.sessions import SessionMiddleware

from cosigner.approvals.approval_store import ApprovalError
from cosigner.dashboard_auth import (
    DashboardAuthError,
    get_session_secret,
    verify_owner_token,
)
from cosigner.effects.effect_ledger import get_effect, list_effects
from cosigner.gateway.tool_gateway import GatewayError, ToolGateway
from cosigner.ledger.payee_ledger import list_trusted_payees
from cosigner.payments.client import PaymentClient
from cosigner.safety.kill_switch import (
    KillSwitchError,
    get_kill_switch_status,
    halt,
    reset_kill_switch,
)
from cosigner.storage.database import list_items


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginRequest(StrictRequest):
    owner_token: str = Field(min_length=1, max_length=512)


class PreparePaymentRequest(StrictRequest):
    pass


class ApprovePaymentRequest(StrictRequest):
    confirmation: str = Field(min_length=1, max_length=100)
    request_hash: str = Field(pattern=r"^[a-f0-9]{64}$")


class HaltRequest(StrictRequest):
    reason: str = Field(min_length=1, max_length=500)


class ResetKillSwitchRequest(StrictRequest):
    confirmation: str = Field(min_length=1, max_length=100)


def _require_authenticated(request: Request) -> None:
    if request.session.get("authenticated") is not True:
        raise HTTPException(status_code=401, detail="Authentication required.")


def _require_csrf(request: Request) -> None:
    _require_authenticated(request)

    expected = request.session.get("csrf_token")
    supplied = request.headers.get("X-CSRF-Token", "")

    if (
        not isinstance(expected, str)
        or not expected
        or not supplied
        or not hmac.compare_digest(expected, supplied)
    ):
        raise HTTPException(status_code=403, detail="CSRF validation failed.")


def _safe_item(item: dict) -> dict:
    """Return dashboard-safe bill metadata only."""

    return {
        "item_id": item["item_id"],
        "creditor_name": item["creditor_name"],
        "amount_minor": item["amount_minor"],
        "currency": item["currency"],
        "due_date": item["due_date"],
        "validation_outcome": item["validation_outcome"],
        "policy_decision": item["policy_decision"],
        "sender_auth_level": item["sender_auth_level"],
        "state": item["state"],
        "created_at": item["created_at"],
    }


def _safe_effect(effect: dict) -> dict:
    """Expose the integrity hash, but withhold idempotency and provider secrets."""

    return {
        "effect_id": effect["effect_id"],
        "item_id": effect["item_id"],
        "payee_id": effect["payee_id"],
        "payee_version": effect["payee_version"],
        "amount_minor": effect["amount_minor"],
        "currency": effect["currency"],
        "reference": effect["reference"],
        "request_hash": effect["request_hash"],
        "state": effect["state"],
        "provider_payment_id": effect["provider_payment_id"],
        "error_code": effect["error_code"],
        "created_at": effect["created_at"],
        "updated_at": effect["updated_at"],
    }


def create_app(
    db_path: str | Path,
    payment_base_url: str = "http://127.0.0.1:8765",
) -> FastAPI:
    """Create the authenticated local owner dashboard API."""

    db_path = Path(db_path)

    try:
        session_secret = get_session_secret(db_path)
    except DashboardAuthError:
        raise

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            yield
        finally:
            client = getattr(app.state, "payment_client", None)
            if client is not None:
                client.close()

    app = FastAPI(
        title="Cosigner Owner Dashboard",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    app.add_middleware(
        SessionMiddleware,
        secret_key=session_secret,
        session_cookie="cosigner_session",
        max_age=3600,
        same_site="strict",
        https_only=False,
    )

    payment_client = PaymentClient(base_url=payment_base_url)
    gateway = ToolGateway(db_path, payment_client)

    app.state.db_path = db_path
    app.state.payment_client = payment_client
    app.state.gateway = gateway

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self'; "
            "connect-src 'self'; "
            "img-src 'self' data:; "
            "object-src 'none'; "
            "base-uri 'none'; "
            "frame-ancestors 'none'; "
            "form-action 'self'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = (
            "camera=(), microphone=(), geolocation=()"
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/health")
    def health():
        return {"status": "ok", "service": "cosigner-dashboard"}

    @app.post("/api/login")
    def login(payload: LoginRequest, request: Request):
        if not verify_owner_token(db_path, payload.owner_token):
            raise HTTPException(
                status_code=401,
                detail="Invalid owner token.",
            )

        request.session.clear()
        import secrets

        request.session["authenticated"] = True
        request.session["csrf_token"] = secrets.token_urlsafe(32)

        return {
            "authenticated": True,
            "csrf_token": request.session["csrf_token"],
        }

    @app.post("/api/logout")
    def logout(request: Request):
        _require_csrf(request)
        request.session.clear()
        return {"authenticated": False}

    @app.get("/api/session")
    def session_status(request: Request):
        authenticated = request.session.get("authenticated") is True

        return {
            "authenticated": authenticated,
            "csrf_token": (
                request.session.get("csrf_token")
                if authenticated
                else None
            ),
        }

    @app.get("/api/status")
    def dashboard_status(request: Request):
        _require_authenticated(request)

        try:
            kill_switch = get_kill_switch_status(db_path)
            kill_switch_available = True
        except KillSwitchError:
            kill_switch = {
                "state": "UNAVAILABLE",
                "reason": "Kill-switch state could not be verified.",
                "halted_at": None,
                "updated_at": None,
            }
            kill_switch_available = False

        items = list_items(db_path)
        effects = list_effects(db_path)
        payees = list_trusted_payees(db_path)

        return {
            "items": [_safe_item(item) for item in items],
            "effects": [_safe_effect(effect) for effect in effects],
            "payees": payees,
            "kill_switch": kill_switch,
            "dispatch_allowed": (
                kill_switch_available
                and kill_switch["state"] == "RUNNING"
            ),
        }

    @app.post("/api/items/{item_id}/prepare")
    def prepare_payment(
        item_id: str,
        request: Request,
        payload: PreparePaymentRequest,
    ):
        _require_csrf(request)

        try:
            preview = gateway.prepare_payment(item_id)
        except GatewayError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(
                status_code=409,
                detail="Payment preparation failed.",
            ) from exc

        effect = get_effect(db_path, preview["effect_id"])
        if effect is None:
            raise HTTPException(
                status_code=500,
                detail="Prepared payment intent could not be retrieved.",
            )
        preview["request_hash"] = effect["request_hash"]
        return {"preview": preview}

    @app.post("/api/effects/{effect_id}/approve")
    def approve_payment(
        effect_id: str,
        request: Request,
        payload: ApprovePaymentRequest,
    ):
        _require_csrf(request)

        if payload.confirmation != "APPROVE PAYMENT":
            raise HTTPException(
                status_code=400,
                detail="Explicit payment confirmation is required.",
            )

        effect = get_effect(db_path, effect_id)

        if effect is None:
            raise HTTPException(
                status_code=404,
                detail="Payment intent does not exist.",
            )

        if not hmac.compare_digest(
            effect["request_hash"],
            payload.request_hash,
        ):
            raise HTTPException(
                status_code=409,
                detail="Payment details changed. Review the current intent.",
            )

        try:
            approval = gateway.issue_approval(effect_id)
            result = gateway.submit_approved_payment(
                effect_id,
                approval["token"],
            )
        except (GatewayError, ApprovalError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Payment outcome requires review. "
                    "Check the effect status before taking further action."
                ),
            ) from exc

        return {"effect": _safe_effect(result)}

    @app.post("/api/effects/{effect_id}/reconcile")
    def reconcile_payment(effect_id: str, request: Request):
        _require_csrf(request)

        try:
            result = gateway.reconcile_unknown_payment(effect_id)
        except GatewayError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        return {"effect": _safe_effect(result)}

    @app.post("/api/kill-switch/halt")
    def halt_dispatch(payload: HaltRequest, request: Request):
        _require_csrf(request)

        try:
            status = halt(db_path, payload.reason)
        except (KillSwitchError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        return {"kill_switch": status}

    @app.post("/api/kill-switch/reset")
    def reset_dispatch(payload: ResetKillSwitchRequest, request: Request):
        _require_csrf(request)

        if payload.confirmation != "RESET KILL SWITCH":
            raise HTTPException(
                status_code=400,
                detail="Explicit kill-switch reset confirmation is required.",
            )

        try:
            status = reset_kill_switch(
                db_path,
                owner_confirmed=True,
            )
        except KillSwitchError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        return {"kill_switch": status}

    static_dir = Path(__file__).parent / "dashboard_static"
    app.mount(
        "/static",
        StaticFiles(directory=static_dir),
        name="dashboard-static",
    )

    @app.get("/", include_in_schema=False)
    def dashboard_home():
        return FileResponse(static_dir / "index.html")

    return app
