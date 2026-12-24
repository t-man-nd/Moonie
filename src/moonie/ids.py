"""Intent ids (ULID) and the MT5 order comment format (plan §2.3)."""

import secrets
from datetime import datetime

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
COMMENT_PREFIX = "mn:"
COMMENT_ID_CHARS = 12
MAX_COMMENT_LEN = 16


def new_ulid(now: datetime) -> str:
    """26-char ULID: 48-bit ms timestamp + 80 random bits, Crockford base32."""
    millis = int(now.timestamp() * 1000)
    if not 0 <= millis < 2**48:
        raise ValueError("timestamp out of ULID range")
    value = (millis << 80) | secrets.randbits(80)
    chars = []
    for _ in range(26):
        chars.append(_CROCKFORD[value & 31])
        value >>= 5
    return "".join(reversed(chars))


def comment_for(intent_id: str) -> str:
    """`mn:` + first 12 chars of the intent id (≤ 16 chars, under MT5's limit)."""
    comment = COMMENT_PREFIX + intent_id[:COMMENT_ID_CHARS]
    if len(comment) > MAX_COMMENT_LEN:  # pragma: no cover - guarded by constants
        raise ValueError("comment too long")
    return comment
