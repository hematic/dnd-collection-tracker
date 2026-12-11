"""Verify a JWT's signature (JWS compact form) with the standard library only.

Used for OIDC ID tokens. Verification touches public keys only, so plain integer
arithmetic is fine here: there is no secret whose timing could leak.

Supported: RS256/384/512, PS256/384/512, ES256/384/512, and HS256/384/512 (keyed with
the OIDC client secret). "none" and anything else are rejected.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any, NamedTuple


class SignatureError(ValueError):
    """The token is malformed or its signature does not verify."""


class UnsupportedAlgorithm(SignatureError):
    """The token is signed with an algorithm this module does not implement."""


class KeyNotFound(SignatureError):
    """No provided key matches the token; the caller may refresh its key set and retry."""


class _Curve(NamedTuple):
    name: str
    size: int  # bytes per coordinate, and per half of the signature
    p: int
    b: int  # a is always p - 3 for the NIST curves
    gx: int
    gy: int
    n: int


_HASHES = {"256": hashlib.sha256, "384": hashlib.sha384, "512": hashlib.sha512}
# DER DigestInfo prefixes for EMSA-PKCS1-v1_5 (RFC 8017, section 9.2).
_DIGEST_INFO = {
    "256": bytes.fromhex("3031300d060960864801650304020105000420"),
    "384": bytes.fromhex("3041300d060960864801650304020205000430"),
    "512": bytes.fromhex("3051300d060960864801650304020305000440"),
}
_CURVES = {
    "ES256": _Curve(
        "P-256", 32,
        0xffffffff00000001000000000000000000000000ffffffffffffffffffffffff,
        0x5ac635d8aa3a93e7b3ebbd55769886bc651d06b0cc53b0f63bce3c3e27d2604b,
        0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296,
        0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5,
        0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551,
    ),
    "ES384": _Curve(
        "P-384", 48,
        0xfffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffeffffffff0000000000000000ffffffff,
        0xb3312fa7e23ee7e4988e056be3f82d19181d9c6efe8141120314088f5013875ac656398d8a2ed19d2a85c8edd3ec2aef,
        0xaa87ca22be8b05378eb1c71ef320ad746e1d3b628ba79b9859f741e082542a385502f25dbf55296c3a545e3872760ab7,
        0x3617de4a96262c6f5d9e98bf9292dc29f8f41dbd289a147ce9da3113b5f0b8c00a60b1ce1d7e819d7a431d7c90ea0e5f,
        0xffffffffffffffffffffffffffffffffffffffffffffffffc7634d81f4372ddf581a0db248b0a77aecec196accc52973,
    ),
    "ES512": _Curve(
        "P-521", 66,
        0x1ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff,
        0x51953eb9618e1c9a1f929a21a0b68540eea2da725b99b315f3b8b489918ef109e156193951ec7e937b1652c0bd3bb1bf073573df883d2c34f1ef451fd46b503f00,
        0xc6858e06b70404e9cd9e3ecb662395b4429c648139053fb521f828af606b4d3dbaa14b5e77efe75928fe1dc127a2ffa8de3348b3c1856a429bf97e7e31c2e5bd66,
        0x11839296a789a3bc0045c8a5fb42c7d1bd998f54449579b446817afbd17273e662c97ee72995ef42640c550b9013fad0761353c7086a272c24088be94769fd16650,
        0x1fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffa51868783bf2f966b7fcc0148f709a5d03bb5c9b8899c47aebb6fb71e91386409,
    ),
}
_MIN_RSA_BITS = 2048
_MAX_CANDIDATE_KEYS = 8


def _b64url(data: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(data.encode("ascii") + b"=" * (-len(data) % 4))
    except (ValueError, UnicodeEncodeError) as exc:
        raise SignatureError("Token is not valid base64url.") from exc


def _jwk_int(key: dict[str, Any], name: str) -> int:
    value = key.get(name)
    if not isinstance(value, str) or not value:
        raise SignatureError(f"Signing key is missing {name!r}.")
    return int.from_bytes(_b64url(value), "big")


def _rsa_public_op(key: dict[str, Any], signature: bytes) -> tuple[int, int]:
    """Return (signature^e mod n, n) after the length and range checks of RFC 8017."""
    n, e = _jwk_int(key, "n"), _jwk_int(key, "e")
    if n.bit_length() < _MIN_RSA_BITS or e < 3 or e % 2 == 0:
        raise SignatureError("Signing key is too weak.")
    s = int.from_bytes(signature, "big")
    if len(signature) != (n.bit_length() + 7) // 8 or s >= n:
        raise SignatureError("Signature has the wrong length.")
    return pow(s, e, n), n


def _verify_rsa_pkcs1(key: dict[str, Any], bits: str, message: bytes, signature: bytes) -> bool:
    m, n = _rsa_public_op(key, signature)
    k = (n.bit_length() + 7) // 8
    tail = _DIGEST_INFO[bits] + _HASHES[bits](message).digest()
    expected = b"\x00\x01" + b"\xff" * (k - len(tail) - 3) + b"\x00" + tail
    return hmac.compare_digest(m.to_bytes(k, "big"), expected)


def _mgf1(seed: bytes, length: int, hash_fn) -> bytes:
    out = b""
    counter = 0
    while len(out) < length:
        out += hash_fn(seed + counter.to_bytes(4, "big")).digest()
        counter += 1
    return out[:length]


def _verify_rsa_pss(key: dict[str, Any], bits: str, message: bytes, signature: bytes) -> bool:
    """EMSA-PSS-VERIFY (RFC 8017, section 9.1.2) with the salt as long as the hash, as JWS requires."""
    m, n = _rsa_public_op(key, signature)
    hash_fn = _HASHES[bits]
    h_len = hash_fn().digest_size
    em_bits = n.bit_length() - 1
    em_len = (em_bits + 7) // 8
    if m.bit_length() > em_len * 8 or em_len < 2 * h_len + 2:
        return False
    em = m.to_bytes(em_len, "big")
    if em[-1] != 0xBC:
        return False
    masked_db, h = em[: em_len - h_len - 1], em[em_len - h_len - 1 : -1]
    unused_bits = 8 * em_len - em_bits
    if unused_bits and masked_db[0] >> (8 - unused_bits):
        return False
    db = bytearray(a ^ b for a, b in zip(masked_db, _mgf1(h, len(masked_db), hash_fn)))
    db[0] &= 0xFF >> unused_bits
    pad_len = em_len - 2 * h_len - 2
    if any(db[:pad_len]) or db[pad_len] != 0x01:
        return False
    salt = bytes(db[-h_len:])
    return hmac.compare_digest(hash_fn(b"\x00" * 8 + hash_fn(message).digest() + salt).digest(), h)


def _ec_add(p1: tuple[int, int] | None, p2: tuple[int, int] | None, p: int) -> tuple[int, int] | None:
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2:
        if (y1 + y2) % p == 0:
            return None
        slope = (3 * x1 * x1 - 3) * pow(2 * y1, -1, p) % p
    else:
        slope = (y2 - y1) * pow(x2 - x1, -1, p) % p
    x3 = (slope * slope - x1 - x2) % p
    return x3, (slope * (x1 - x3) - y1) % p


def _ec_mul(k: int, point: tuple[int, int], p: int) -> tuple[int, int] | None:
    result = None
    addend: tuple[int, int] | None = point
    while k:
        if k & 1:
            result = _ec_add(result, addend, p)
        addend = _ec_add(addend, addend, p)
        k >>= 1
    return result


def _verify_ecdsa(key: dict[str, Any], alg: str, message: bytes, signature: bytes) -> bool:
    curve = _CURVES[alg]
    if key.get("crv") != curve.name:
        return False
    if len(signature) != 2 * curve.size:
        raise SignatureError("Signature has the wrong length.")
    qx, qy = _jwk_int(key, "x"), _jwk_int(key, "y")
    p, n = curve.p, curve.n
    if not (0 <= qx < p and 0 <= qy < p) or (qy * qy - (qx * qx * qx - 3 * qx + curve.b)) % p:
        raise SignatureError("Signing key is not a point on its curve.")
    r = int.from_bytes(signature[: curve.size], "big")
    s = int.from_bytes(signature[curve.size :], "big")
    if not (1 <= r < n and 1 <= s < n):
        return False
    digest = _HASHES[alg[2:]](message).digest()
    z = int.from_bytes(digest, "big")
    if len(digest) * 8 > n.bit_length():
        z >>= len(digest) * 8 - n.bit_length()
    w = pow(s, -1, n)
    point = _ec_add(
        _ec_mul(z * w % n, (curve.gx, curve.gy), p),
        _ec_mul(r * w % n, (qx, qy), p),
        p,
    )
    return point is not None and point[0] % n == r


def needs_keys(token: str) -> bool:
    """Whether verifying ``token`` needs the provider's published keys (not just the client secret)."""
    return not str(_header(token).get("alg", "")).startswith("HS")


def _header(token: str) -> dict[str, Any]:
    parts = token.split(".")
    if len(parts) != 3:
        raise SignatureError("Token is not a signed JWT.")
    try:
        header = json.loads(_b64url(parts[0]))
    except ValueError as exc:
        raise SignatureError("Token header is not valid JSON.") from exc
    if not isinstance(header, dict):
        raise SignatureError("Token header is not a JSON object.")
    return header


def verify(token: str, keys: list[dict[str, Any]], *, hmac_secret: str = "") -> None:
    """Raise SignatureError unless ``token`` is signed by one of ``keys`` (or ``hmac_secret``)."""
    header = _header(token)
    head, body, sig = token.split(".")
    alg = header.get("alg")
    if not isinstance(alg, str) or alg[2:] not in _HASHES or alg[:2] not in ("RS", "PS", "ES", "HS"):
        raise UnsupportedAlgorithm(f"Unsupported signing algorithm {alg!r}.")
    message = f"{head}.{body}".encode("ascii")
    signature = _b64url(sig)
    bits = alg[2:]

    if alg.startswith("HS"):
        if not hmac_secret:
            raise SignatureError(f"{alg} tokens need an OIDC client secret to verify.")
        expected = hmac.new(hmac_secret.encode("utf-8"), message, _HASHES[bits]).digest()
        if not hmac.compare_digest(expected, signature):
            raise SignatureError("Token signature is invalid.")
        return

    kty = "EC" if alg.startswith("ES") else "RSA"
    kid = header.get("kid")
    candidates = [
        key for key in keys
        if isinstance(key, dict)
        and key.get("kty") == kty
        and (kid is None or key.get("kid") == kid)
        and key.get("use", "sig") == "sig"
        and key.get("alg", alg) == alg
    ]
    if not candidates:
        raise KeyNotFound("No published signing key matches this token.")
    for key in candidates[:_MAX_CANDIDATE_KEYS]:
        try:
            if alg.startswith("RS"):
                ok = _verify_rsa_pkcs1(key, bits, message, signature)
            elif alg.startswith("PS"):
                ok = _verify_rsa_pss(key, bits, message, signature)
            else:
                ok = _verify_ecdsa(key, alg, message, signature)
        except SignatureError:
            ok = False  # an unusable key; another candidate may still match
        if ok:
            return
    raise SignatureError("Token signature is invalid.")
