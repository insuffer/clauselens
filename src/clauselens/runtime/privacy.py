"""Deterministic PII masking for model-facing Agent tool outputs.

The raw contract stays local (SQLite, reports, evidence registry). Only text
shown to the external model through the Agent read tools is masked. Tokens are
stable within a review run and can be reversed for server-side quote
verification so evidence still points at the original contract text.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from typing import Any

_EMAIL_RE = re.compile(
    r"(?:[A-Za-z0-9._%+-]+|[\u4e00-\u9fff]{1,4}[A-Za-z0-9._%+-]*)\s*[@\uff20]\s*(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}"
    r"|[A-Za-z0-9._%+-]+@\[\d{1,3}(?:\.\d{1,3}){3}\]"
)
_ID_CARD_RE = re.compile(
    r"(?<![0-9A-Za-z])[1-9]\d{5}(?:18|19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?![0-9A-Za-z])"
    r"|(?<![0-9A-Za-z])[1-9]\d{5}\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}(?![0-9A-Za-z])"
)
_BANK_CARD_RE = re.compile(r"(?<![0-9A-Za-z])(?:\d[ -]?){12,18}\d(?![0-9A-Za-z])")
# Mobile: continuous, 3-4-4 grouped, +86/0086 prefixes, parenthesised area style.
_PHONE_RE = re.compile(
    r"(?<![0-9A-Za-z])(?:\+?86[- ]?|0086[- ]?)?1[3-9]\d{9}(?![0-9A-Za-z])"
    r"|(?<![0-9A-Za-z])(?:\+?86[- ]?|0086[- ]?)?1[3-9]\d[- ]\d{4}[- ]\d{4}(?![0-9A-Za-z])"
    r"|(?<![0-9A-Za-z])[\(\uff08]1[3-9]\d[\)\uff09]\d{8}(?![0-9A-Za-z])"
    r"|(?<![0-9A-Za-z])0\d{2,3}[- ]\d{7,8}(?![0-9A-Za-z])"
    r"|(?<![0-9A-Za-z])400[- ]\d{3}[- ]\d{4}(?![0-9A-Za-z])"
)
_FULLWIDTH_TRANSLATE = {
    **{0xFF10 + i: str(i) for i in range(10)},
    0xFF20: "@",
    0xFF08: "(",
    0xFF09: ")",
    0xFF0D: "-",
}
_ADDRESS_RE = re.compile(
    r"((?:住址|住所地?|联系地址|通讯地址|居住地址|户籍地址|地址)\s*(?:[：:]|是)?\s*)([^\n。；;]{5,200})"
)


class PIIMasker:
    """Mask phone/email/ID/bank/address before text is sent to the model."""

    def __init__(self, *, enabled: bool = True) -> None:
        self.enabled = enabled
        # Per-run salt: tokens cannot be reversed by offline enumeration of
        # the phone/ID space; stability only holds within this masker.
        self._salt = secrets.token_bytes(16)
        self._raw_to_token: dict[tuple[str, str], str] = {}
        self._token_to_raw: dict[str, str] = {}

    def _token(self, kind: str, raw: str) -> str:
        key = (kind, raw)
        if key not in self._raw_to_token:
            digest = hmac.new(self._salt, raw.encode("utf-8"), hashlib.sha256).hexdigest()[:6].upper()
            token = f"[{kind}_{digest}]"
            # Avoid collisions that would make unmasking ambiguous.
            suffix = 1
            while token in self._token_to_raw and self._token_to_raw[token] != raw:
                suffix += 1
                token = f"[{kind}_{digest}_{suffix}]"
            self._raw_to_token[key] = token
            self._token_to_raw[token] = raw
        return self._raw_to_token[key]

    def _mask_regex(self, text: str, kind: str, pattern: re.Pattern[str]) -> str:
        return pattern.sub(lambda match: self._token(kind, match.group(0)), text)

    def mask(self, text: str) -> str:
        if not self.enabled or not text:
            return text
        # Narrow normalization: full-width digits/@/parens only, so the
        # rest of the text (punctuation) round-trips byte-identically.
        text = text.translate(_FULLWIDTH_TRANSLATE)
        masked = self._mask_regex(text, "EMAIL", _EMAIL_RE)
        masked = self._mask_regex(masked, "ID", _ID_CARD_RE)
        masked = self._mask_regex(masked, "PHONE", _PHONE_RE)
        masked = self._mask_regex(masked, "BANK", _BANK_CARD_RE)

        def _mask_address(match: re.Match[str]) -> str:
            prefix, value = match.group(1), match.group(2).strip()
            if not value or re.fullmatch(r"\[[A-Z]+_[0-9A-F_]+\]", value):
                return match.group(0)
            return f"{prefix}{self._token('ADDRESS', value)}"

        masked = _ADDRESS_RE.sub(_mask_address, masked)
        return masked

    def unmask(self, text: str) -> str:
        if not self.enabled or not text or not self._token_to_raw:
            return text
        restored = text
        for token in sorted(self._token_to_raw, key=len, reverse=True):
            if token in restored:
                restored = restored.replace(token, self._token_to_raw[token])
        return restored

    def mask_any(self, value: Any) -> Any:
        """Recursively mask string values inside JSON-like structures."""
        if not self.enabled:
            return value
        if isinstance(value, str):
            return self.mask(value)
        if isinstance(value, list):
            return [self.mask_any(item) for item in value]
        if isinstance(value, dict):
            return {self.mask(str(key)): self.mask_any(item) for key, item in value.items()}
        return value

    @property
    def masked_tokens(self) -> int:
        return len(self._token_to_raw)
