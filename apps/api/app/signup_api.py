"""Sign-up without a confirmation email: the account is created already confirmed, and the dashboard logs the person in at once.

Why it is done here and not by the browser asking Supabase to sign the person up: with "Confirm email" on, Supabase has to SEND an email
before it answers, and when its email sending is not set up (or its small hourly limit is used up) the sign-up fails with a 500 error.
Creating the user through the admin API with `email_confirm` needs no email at all, whatever that setting is.

The price: nobody proves that an address is theirs. An account made with someone else's address is empty and useless to the person
who made it (they cannot read that person's mail), but it does stop the real owner from signing up with that address. So the
endpoint is limited per address of the caller and for the whole server, and per-account limits (sites, people, questions) still apply.
"""

import logging
import re
import time
from collections import defaultdict, deque
from collections.abc import Callable

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.db.client import get_supabase

log = logging.getLogger("watchdog.signup")

router = APIRouter(prefix="/auth", tags=["auth"])

EMAIL = re.compile(r"^[^\s@]{1,64}@[^\s@]{1,255}\.[^\s@]{2,63}$")
MIN_PASSWORD = 8
MAX_PASSWORD = 72  # longer ones are cut by bcrypt, so they would not mean what the person typed
PER_CALLER_PER_HOUR = 5
ALL_PER_HOUR = 200
HOUR_S = 3600.0


class SignupLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._caller: dict[str, deque[float]] = defaultdict(deque)
        self._all: deque[float] = deque()

    def allow(self, caller: str) -> bool:
        now = self._clock()
        recent = self._caller[caller]
        for queue in (recent, self._all):
            while queue and now - queue[0] >= HOUR_S:
                queue.popleft()
        if len(recent) >= PER_CALLER_PER_HOUR or len(self._all) >= ALL_PER_HOUR:
            return False
        recent.append(now)
        self._all.append(now)
        return True


limiter = SignupLimiter()


class SignupIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        value = value.strip().lower()
        if not EMAIL.fullmatch(value):
            raise ValueError("Enter a valid email address.")
        return value

    @field_validator("password")
    @classmethod
    def valid_password(cls, value: str) -> str:
        if len(value) < MIN_PASSWORD:
            raise ValueError(f"The password needs at least {MIN_PASSWORD} characters.")
        if len(value) > MAX_PASSWORD:
            raise ValueError(f"The password can have at most {MAX_PASSWORD} characters.")
        if not value.strip():
            raise ValueError("The password cannot be only spaces.")
        return value


@router.post("/signup", status_code=status.HTTP_201_CREATED)
def signup(body: SignupIn, request: Request) -> dict[str, bool]:
    caller = request.client.host if request.client else "unknown"
    if not limiter.allow(caller):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Too many accounts were created from here. Try again in an hour.", headers={"Retry-After": "3600"})
    if body.password.lower() == body.email:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="The password cannot be the same as the email address.")
    try:
        get_supabase().auth.admin.create_user({"email": body.email, "password": body.password, "email_confirm": True})
    except Exception as exc:  # noqa: BLE001 - the library raises its own error types; the words decide
        text = str(exc).lower()
        if "already" in text or "registered" in text or "exists" in text:
            # Said plainly: the person is about to log in with it, and a hidden failure would only confuse them.
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This email already has an account. Log in instead.") from exc
        if "password" in text and ("weak" in text or "short" in text or "least" in text):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="That password is too weak. Use at least 8 characters, with letters and numbers.") from exc
        log.exception("could not create an account")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="The account could not be created just now. Please try again in a moment.") from exc
    return {"created": True}
