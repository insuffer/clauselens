"""Pluggable verification-code sender (interface + non-production impls).

No SMS/email provider account exists yet, so nothing here can deliver a
code to a real user. The default is ``null`` (send-code behaviour is
unchanged). ``log`` mode exists to exercise the pipeline end to end in
development: it logs only a masked destination, never the code itself,
so it cannot be used to log in — that is intentional, a plaintext code
in logs/files would be a credential leak. Wire a real provider by
implementing :class:`CodeSender` and selecting it via
``CLAUSELENS_CODE_SENDER``; do not label log mode as production delivery.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Protocol

logger = logging.getLogger("clauselens.code_sender")


@dataclass(frozen=True)
class SendResult:
    delivered: bool
    channel: str
    detail: str = ""


class CodeSender(Protocol):
    channel: str

    def send(self, destination: str, code: str) -> SendResult: ...


def mask_destination(destination: str) -> str:
    dest = destination.strip()
    if "@" in dest:
        local, _, domain = dest.partition("@")
        return f"{local[:1]}***@{domain}"
    if len(dest) >= 7:
        return f"{dest[:3]}****{dest[-2:]}"
    return "***"


class NullCodeSender:
    channel = "null"

    def send(self, destination: str, code: str) -> SendResult:
        return SendResult(delivered=False, channel=self.channel, detail="no provider configured")


class LogCodeSender:
    """Development only: records that a send was attempted, code redacted."""

    channel = "log"

    def send(self, destination: str, code: str) -> SendResult:
        logger.info(
            "verification code send attempted (dev log sender, code redacted) destination=%s",
            mask_destination(destination),
        )
        return SendResult(delivered=False, channel=self.channel, detail="dev log sender; not delivered")


def code_sender_from_env(environ: dict[str, str] | None = None) -> CodeSender:
    env = environ if environ is not None else os.environ
    mode = env.get("CLAUSELENS_CODE_SENDER", "null").strip().lower()
    if mode == "log":
        return LogCodeSender()
    return NullCodeSender()
