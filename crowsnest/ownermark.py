"""The owner's mark: a signature that says an intent came by its source's own path (#486).

A document is the owner's when its ``source`` is in ``[courier] owner_sources``, and any
local process can write that field. With ``[courier] owner_keys`` naming a source's
public key, the field is not enough: the document must also carry a ``mark``, an Ed25519
signature over its own fields made by the writer that holds the private key (the
connector's process), which the courier checks. The courier holds only the public key,
so no crowsnest command on its machine can make a mark; a forger has to take the private
key from the writer.

A mark is one line, ``1.<at>.<nonce>.<signature>``: the version, when it was made
(``YYYYMMDDTHHMMSSZ``), 16 random bytes as hex, and the signature as unpadded base64url
over :func:`payload`, which covers ``kind``, ``session``, ``home``, ``text`` and
``source`` as :func:`crowsnest.intents.put` stores them, with the time and the nonce. The
courier takes a mark at most :data:`MAX_AGE` old when it first sees it, and each nonce
once (:func:`check` reports the nonce; the courier keeps the ones it took).

A mark may also name the courier it is for (``dest``, #510): the name
goes into the signed bytes, never into the mark's text, so the mark's shape is the same.
A courier with ``[courier] mark_destination`` checks every mark over its own name, so a
mark made for another courier holding the same public key, or for none, does not check
there; one with no destination checks as before, and refuses a mark made for a name.
With no destination, :func:`payload` is byte for byte what it always was.

Keys are 32 raw bytes, written as standard base64: :func:`new_key` makes a pair. The
signing needs the ``cryptography`` package (``pip install crowsnest[marks]``); without
it :func:`check` answers why, so an unchecked mark is never taken for a good one.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import secrets
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone

__all__ = [
    "DEST",
    "MAX_AGE",
    "SKEW",
    "VERSION",
    "Checked",
    "check",
    "destination",
    "key_bytes",
    "new_key",
    "nonce_of",
    "payload",
    "public_key_of",
    "sign",
]

#: The mark's format; a mark of another version never checks.
VERSION = "1"

#: How old a mark may be when the courier first sees it: long enough for a machine that
#: slept overnight, short enough that the nonces it keeps cover every mark it can take.
MAX_AGE = timedelta(hours=24)

#: How far in the future a mark's time may be, for clocks that differ a little.
SKEW = timedelta(minutes=5)

_MARK = re.compile(r"^1\.(\d{8}T\d{6}Z)\.([0-9a-f]{32})\.([A-Za-z0-9_-]{86})\Z")
_STAMP = "%Y%m%dT%H%M%SZ"
_FIELDS = ("kind", "session", "home", "text", "source")
#: A destination's name: what ``[courier] mark_destination`` and a signer's ``dest`` hold.
DEST = re.compile(r"[a-z0-9][a-z0-9_.@-]{0,63}\Z")


def destination(name: object) -> str:
    """``name`` as a destination (``""``: none), or a ValueError saying what one is.

    >>> destination("mac"), destination("")
    ('mac', '')
    """
    if name in (None, ""):
        return ""
    if not isinstance(name, str) or not DEST.match(name):
        raise ValueError(
            f"a mark's destination is a plain name ([a-z0-9][a-z0-9_.@-]*, at most 64), "
            f"not {name!r:.40}"
        )
    return name


def payload(doc: Mapping, *, at: str, nonce: str, dest: str = "") -> bytes:
    """The bytes a mark signs: the intent's fields that say what it asks of whom, and from
    which source, with the mark's time and nonce, as one canonical JSON line.

    >>> payload({'kind': 'tell', 'session': 'cn', 'text': 'hi'}, at='t', nonce='n')
    b'{"at":"t","home":"","kind":"tell","nonce":"n","session":"cn","source":"","text":"hi","v":"1"}'
    >>> b'"of":"i1"' in payload({'kind': 'approve', 'of': 'i1'}, at='t', nonce='n')
    True
    >>> b'"dest":"mac"' in payload({'kind': 'tell'}, at='t', nonce='n', dest='mac')
    True
    """
    body = {name: str(doc.get(name) or "") for name in _FIELDS}
    if doc.get(
        "of"
    ):  # a decision names the intent it decides (#494); no other kind has it
        body["of"] = str(doc["of"])
    if dest:  # the courier it is for (#25); absent, the bytes are what they always were
        body["dest"] = destination(dest)
    body.update(v=VERSION, at=at, nonce=nonce)
    return json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def _ed25519():
    try:
        from cryptography.hazmat.primitives.asymmetric import ed25519
    except ImportError as exc:  # pragma: no cover -- the marks extra is missing
        raise ImportError(
            "checking an owner mark needs the cryptography package: "
            "pip install 'crowsnest[marks]'"
        ) from exc
    return ed25519


def key_bytes(text: str, what: str) -> bytes:
    try:
        raw = base64.b64decode(str(text).strip(), validate=True)
    except (binascii.Error, ValueError):
        raw = b""
    if len(raw) != 32:
        raise ValueError(f"{what} is 32 bytes in standard base64, not {text!r:.20}")
    return raw


def new_key() -> tuple[str, str]:
    """A new key pair, ``(private, public)``, each 32 bytes in standard base64."""
    from cryptography.hazmat.primitives import serialization

    key = _ed25519().Ed25519PrivateKey.generate()
    private = key.private_bytes(
        serialization.Encoding.Raw,
        serialization.PrivateFormat.Raw,
        serialization.NoEncryption(),
    )
    return base64.b64encode(private).decode(), public_key_of(
        base64.b64encode(private).decode()
    )


def public_key_of(private: str) -> str:
    """The public key that checks what ``private`` signs."""
    from cryptography.hazmat.primitives import serialization

    key = _ed25519().Ed25519PrivateKey.from_private_bytes(
        key_bytes(private, "a private key")
    )
    public = key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    return base64.b64encode(public).decode()


def sign(
    doc: Mapping, private: str, *, now: datetime | None = None, dest: str = ""
) -> str:
    """The mark for ``doc`` (its fields as :func:`crowsnest.intents.put` stores them),
    made with ``private``: what the source's own writer adds, never the courier.
    ``dest`` names the courier it is for (``[courier] mark_destination``)."""
    dest = destination(dest)
    moment = datetime.now(timezone.utc) if now is None else now
    at = moment.astimezone(timezone.utc).strftime(_STAMP)
    nonce = secrets.token_hex(16)
    key = _ed25519().Ed25519PrivateKey.from_private_bytes(
        key_bytes(private, "a private key")
    )
    signature = key.sign(payload(doc, at=at, nonce=nonce, dest=dest))
    return f"{VERSION}.{at}.{nonce}.{base64.urlsafe_b64encode(signature).decode().rstrip('=')}"


def nonce_of(mark: object) -> str:
    """The nonce of a mark in this module's shape, else ``""``.

    >>> nonce_of('1.20260101T000000Z.' + 'a' * 32 + '.' + 'A' * 86) == 'a' * 32
    True
    """
    got = _MARK.match(mark) if isinstance(mark, str) else None
    return got.group(2) if got else ""


class Checked(tuple):
    """What :func:`check` found: ``(nonce, why)``. ``why`` is empty when the mark holds."""

    __slots__ = ()

    def __new__(cls, nonce: str = "", why: str = ""):
        return super().__new__(cls, (nonce, why))

    @property
    def nonce(self) -> str:
        return self[0]

    @property
    def why(self) -> str:
        return self[1]

    def __bool__(self) -> bool:
        return bool(self.nonce) and not self.why


def check(
    doc: Mapping, public: str, *, now: datetime | None = None, dest: str = ""
) -> Checked:
    """Whether ``doc``'s ``mark`` was made for exactly these fields with the private key
    of ``public``, at most :data:`MAX_AGE` before ``now``, for the courier ``dest`` names
    (``""``: a mark made for none): a :class:`Checked`, true when it holds. Never raises;
    every reason it refuses is a short phrase.

    >>> check({'kind': 'tell', 'session': 'cn', 'text': 'hi'}, 'AAAA').why
    'no owner mark'
    """
    try:
        dest = destination(dest)
    except ValueError:
        return Checked(why="a destination this courier cannot use")
    mark = doc.get("mark")
    if not mark:
        return Checked(why="no owner mark")
    got = _MARK.match(str(mark))
    if got is None:
        return Checked(why="an owner mark this courier cannot read")
    at, nonce, signature = got.groups()
    try:
        made = datetime.strptime(at, _STAMP).replace(tzinfo=timezone.utc)
    except ValueError:
        return Checked(why="an owner mark this courier cannot read")
    moment = datetime.now(timezone.utc) if now is None else now
    if made > moment + SKEW:
        return Checked(nonce, "an owner mark made in the future")
    if moment - made > MAX_AGE:
        return Checked(nonce, "an owner mark too old to take")
    try:
        ed25519 = _ed25519()
        from cryptography.exceptions import InvalidSignature

        key = ed25519.Ed25519PublicKey.from_public_bytes(
            key_bytes(public, "a public key")
        )
        raw = base64.urlsafe_b64decode(signature + "==")
        key.verify(raw, payload(doc, at=at, nonce=nonce, dest=dest))
    except ImportError:
        return Checked(nonce, "owner marks cannot be checked here (crowsnest[marks])")
    except InvalidSignature:
        if dest and _verifies(key, raw, payload(doc, at=at, nonce=nonce)):
            return Checked(nonce, "an owner mark that names no destination")
        why = "an owner mark that does not match this message"
        return Checked(nonce, f"{why} or this courier" if dest else why)
    except (ValueError, binascii.Error):
        return Checked(nonce, "an owner key this courier cannot read")
    return Checked(nonce)


def _verifies(key, raw: bytes, data: bytes) -> bool:
    """Whether ``raw`` is ``key``'s signature over ``data`` (only to say why one is not)."""
    from cryptography.exceptions import InvalidSignature

    try:
        key.verify(raw, data)
    except InvalidSignature:
        return False
    return True
