# frag:7a86f112
"""Short-code generation and URL validation."""

import random
import string
from urllib.parse import urlparse

# frag:03de5fc5
ALPHABET = string.ascii_letters + string.digits
DEFAULT_LENGTH = 6


# frag:266d7351
def make_code(length: int = DEFAULT_LENGTH) -> str:
    """Return a random short code made of letters and digits."""
    return "".join(random.choice(ALPHABET) for _ in range(length))


# frag:a2829447
def encode_id(number: int) -> str:
    """Encode a positive integer in base62."""
    if number == 0:
        return ALPHABET[0]
    digits = []
    while number > 0:
        number, rem = divmod(number, len(ALPHABET))
        digits.append(ALPHABET[rem])
    return "".join(reversed(digits))


# frag:ef1ed91a
def decode_id(code: str) -> int:
    """Decode a base62 string produced by encode_id."""
    number = 0
    for char in code:
        number = number * len(ALPHABET) + ALPHABET.index(char)
    return number


# frag:420db3d7
def is_valid_url(url: str) -> bool:
    """Check that the URL looks like something we can redirect to."""
    if not url.startswith("http"):
        return False
    parsed = urlparse(url)
    return bool(parsed.netloc)


# frag:8e86cc43
def normalize_url(url: str) -> str:
    """Lower-case the scheme and host and drop a trailing slash."""
    parsed = urlparse(url.strip())
    netloc = parsed.netloc.lower()
    path = parsed.path.rstrip("/")
    rebuilt = f"{parsed.scheme.lower()}://{netloc}{path}"
    if parsed.query:
        rebuilt += "?" + parsed.query
    return rebuilt
