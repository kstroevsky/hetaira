"""Telegram Bot API client: long polling, retries, and token redaction."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from typing import Any

import httpx

API_BASE = "https://api.telegram.org"
ALLOWED_UPDATES = ["message", "edited_message", "callback_query", "my_chat_member"]
POLL_TIMEOUT = 50
UPDATES_PAGE = 100  # Telegram's default limit for one getUpdates answer
CONFLICT_RETRY_SECONDS = 60
MAX_BACKOFF_SECONDS = 60
SEND_BUDGET_SECONDS = 15.0


class TelegramError(Exception):
    """A Bot API call failed. The message never contains the token."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        error_code: int | None = None,
        retry_after: float | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.error_code = error_code
        self.retry_after = retry_after
        self.retryable = retryable


class TelegramStop(TelegramError):
    """The process must stop: bad token, missing method, or a lasting conflict."""


class TelegramUncertain(TelegramError):
    """The request may already have been delivered. Do not send it again."""


def redact(text: str, token: str) -> str:
    if not token:
        return text
    return text.replace(token, "***")


class _RedactToken(logging.Filter):
    def __init__(self, token: str) -> None:
        super().__init__()
        self._token = token

    def filter(self, record: logging.LogRecord) -> bool:
        if not self._token:
            return True
        try:
            message = record.getMessage()
        except Exception:
            message = str(record.msg)
        if self._token in message or self._token in str(record.msg):
            record.msg = redact(message, self._token)
            record.args = None
        return True


def silence_http_loggers(token: str = "") -> None:
    for name in ("httpx", "httpcore"):
        logger = logging.getLogger(name)
        logger.setLevel(logging.WARNING)
        if token and not any(isinstance(item, _RedactToken) for item in logger.filters):
            logger.addFilter(_RedactToken(token))


class TelegramClient:
    """Synchronous Bot API client. Tests inject ``transport`` and ``sleep``."""

    def __init__(
        self,
        token: str,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] | None = None,
        monotonic: Callable[[], float] | None = None,
        timeout: float = 60.0,
    ) -> None:
        silence_http_loggers(token)
        self._token = token
        self._sleep = sleep or time.sleep
        self._monotonic = monotonic or time.monotonic
        self._transport = transport
        self._timeout = timeout
        self._chat_limited_until: dict[int, float] = {}
        self._conflict_started: float | None = None
        self._last_conflict_at: float | None = None
        self._poll_aborted = False
        self._http = self._make_http()

    def _make_http(self) -> httpx.Client:
        return httpx.Client(
            base_url=API_BASE,
            follow_redirects=False,
            timeout=httpx.Timeout(self._timeout),
            transport=self._transport,
            trust_env=False,
        )

    def abort(self) -> None:
        """Drop the in-flight long poll so a stop signal can finish quickly."""
        self._poll_aborted = True
        old = self._http
        self._http = self._make_http()
        old.close()

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> TelegramClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def call(
        self,
        method: str,
        payload: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
        retry_if: Callable[[], bool] | None = None,
    ) -> Any:
        body = dict(payload or {})
        request_timeout: Any = httpx.USE_CLIENT_DEFAULT if timeout is None else timeout
        backoff = 1.0
        send_deadline: float | None = None
        if method == "sendMessage":
            send_deadline = self._monotonic() + SEND_BUDGET_SECONDS
            self._refuse_if_chat_limited(body)
        while True:
            try:
                return self._once(method, body, timeout=request_timeout)
            except TelegramStop:
                raise
            except TelegramUncertain:
                raise
            except TelegramError as error:
                if retry_if is not None and not retry_if():
                    raise
                if error.error_code == 429 or error.status == 429:
                    wait = error.retry_after if error.retry_after is not None else backoff
                    if method == "sendMessage":
                        self._remember_chat_limit(body, wait)
                        raise
                    self._sleep(max(wait, 0.0))
                    if retry_if is not None and not retry_if():
                        raise
                    continue
                if error.status == 409 or error.error_code == 409:
                    now = self._monotonic()
                    if (
                        self._conflict_started is None
                        or (
                            self._last_conflict_at is not None
                            and now - self._last_conflict_at > CONFLICT_RETRY_SECONDS
                        )
                    ):
                        self._conflict_started = now
                    self._last_conflict_at = now
                    if now - self._conflict_started >= CONFLICT_RETRY_SECONDS:
                        raise TelegramStop(
                            "another copy is running or the old connection is still open",
                            status=409,
                            error_code=409,
                        ) from None
                    remaining = CONFLICT_RETRY_SECONDS - (now - self._conflict_started)
                    self._sleep(min(backoff, max(remaining, 0.0)))
                    if retry_if is not None and not retry_if():
                        raise
                    backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)
                    continue
                if error.retryable or (error.status is not None and error.status >= 500):
                    if method == "sendMessage" and send_deadline is not None:
                        remaining = send_deadline - self._monotonic()
                        if remaining <= 0:
                            raise
                        self._sleep(min(backoff, remaining))
                    else:
                        self._sleep(backoff)
                    if retry_if is not None and not retry_if():
                        raise
                    backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)
                    if (
                        method == "sendMessage"
                        and send_deadline is not None
                        and self._monotonic() >= send_deadline
                    ):
                        raise
                    continue
                raise

    def get_updates(
        self, offset: int | None, *, poll_timeout: int = POLL_TIMEOUT
    ) -> list[dict[str, Any]]:
        self._poll_aborted = False
        payload: dict[str, Any] = {
            "timeout": poll_timeout,
            "allowed_updates": ALLOWED_UPDATES,
        }
        if offset is not None:
            payload["offset"] = offset
        result = self.call(
            "getUpdates",
            payload,
            timeout=poll_timeout + 10,
            retry_if=lambda: not self._poll_aborted,
        )
        if not isinstance(result, list):
            raise TelegramError("getUpdates did not return a list")
        return [item for item in result if isinstance(item, dict)]

    def _refuse_if_chat_limited(self, payload: Mapping[str, Any]) -> None:
        chat_id = payload.get("chat_id")
        if not isinstance(chat_id, int):
            return
        until = self._chat_limited_until.get(chat_id)
        if until is None:
            return
        now = self._monotonic()
        if now < until:
            raise TelegramError(
                "chat is rate limited",
                error_code=429,
                retry_after=until - now,
            )

    def _remember_chat_limit(self, payload: Mapping[str, Any], wait: float) -> None:
        chat_id = payload.get("chat_id")
        if isinstance(chat_id, int):
            self._chat_limited_until[chat_id] = self._monotonic() + max(wait, 0.0)

    def _once(
        self,
        method: str,
        payload: Mapping[str, Any],
        *,
        timeout: Any,
    ) -> Any:
        path = f"/bot{self._token}/{method}"
        try:
            response = self._http.post(path, json=dict(payload), timeout=timeout)
        except httpx.ReadTimeout:
            if method == "sendMessage":
                raise TelegramUncertain("ReadTimeout") from None
            raise TelegramError("ReadTimeout", retryable=True) from None
        except (
            httpx.WriteTimeout,
            httpx.ReadError,
            httpx.WriteError,
            httpx.RemoteProtocolError,
        ) as error:
            if method == "sendMessage":
                raise TelegramUncertain(type(error).__name__) from None
            raise TelegramError(
                redact(type(error).__name__, self._token),
                retryable=True,
            ) from None
        except httpx.HTTPError as error:
            raise TelegramError(
                redact(type(error).__name__, self._token),
                retryable=True,
            ) from None
        return self._parse(response)

    def _parse(self, response: httpx.Response) -> Any:
        status = response.status_code
        if status in (401, 404):
            raise TelegramStop(
                "Telegram refused the token or the method",
                status=status,
                error_code=status,
            )
        data: Any
        try:
            data = response.json()
        except ValueError:
            data = None
        retry_after = None
        error_code = None
        description = f"HTTP {status}"
        if isinstance(data, dict):
            error_code = data.get("error_code") if isinstance(data.get("error_code"), int) else None
            raw_description = data.get("description")
            if isinstance(raw_description, str):
                description = redact(raw_description, self._token)
            parameters = data.get("parameters")
            if isinstance(parameters, dict) and isinstance(
                parameters.get("retry_after"), (int, float)
            ):
                retry_after = float(parameters["retry_after"])
        if status == 429 or error_code == 429:
            raise TelegramError(
                description,
                status=status,
                error_code=429,
                retry_after=retry_after,
            )
        if status == 409 or error_code == 409:
            raise TelegramError(description, status=status, error_code=409)
        if 300 <= status < 400:
            raise TelegramError("Telegram returned a redirect", status=status, error_code=status)
        if status >= 500 or (isinstance(error_code, int) and error_code >= 500):
            raise TelegramError(
                description,
                status=status or error_code,
                error_code=error_code,
                retryable=True,
            )
        if status >= 400 or (isinstance(data, dict) and data.get("ok") is False):
            raise TelegramError(
                description,
                status=status,
                error_code=error_code or status,
            )
        if not isinstance(data, dict) or "result" not in data:
            raise TelegramError("Telegram returned a body without result")
        return data["result"]
