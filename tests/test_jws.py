"""ID token signature checks against vectors signed by OpenSSL (tests/jws_vectors.json)."""
import base64
import hashlib
import hmac
import json
import unittest
from pathlib import Path

from app import jws

VECTORS = json.loads(Path(__file__).with_name("jws_vectors.json").read_text(encoding="utf-8"))


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _flip_last_bit(part: str) -> str:
    raw = bytearray(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    raw[-1] ^= 1
    return _b64(bytes(raw))


class SignatureVerificationTests(unittest.TestCase):
    def test_openssl_signatures_verify_and_any_change_is_rejected(self):
        for alg, vector in VECTORS.items():
            with self.subTest(alg=alg):
                head, body, sig = vector["token"].split(".")
                jws.verify(vector["token"], [vector["jwk"]])
                forged_claims = _b64(json.dumps({"sub": "someone-else"}).encode())
                for changed in (f"{head}.{forged_claims}.{sig}", f"{head}.{body}.{_flip_last_bit(sig)}"):
                    with self.assertRaises(jws.SignatureError):
                        jws.verify(changed, [vector["jwk"]])

    def test_key_must_match_the_token(self):
        token = VECTORS["RS256"]["token"]
        other_kid = {**VECTORS["RS256"]["jwk"], "kid": "rotated"}
        with self.assertRaises(jws.KeyNotFound):
            jws.verify(token, [other_kid, VECTORS["ES256"]["jwk"]])
        # A key published for another algorithm or for encryption is not used.
        for unusable in ({"alg": "PS256"}, {"use": "enc"}):
            with self.assertRaises(jws.KeyNotFound):
                jws.verify(token, [{**VECTORS["RS256"]["jwk"], **unusable}])
        # The right key is found among several.
        jws.verify(token, [other_kid, VECTORS["RS256"]["jwk"]])

    def test_unsigned_and_unknown_algorithms_are_refused(self):
        body = VECTORS["RS256"]["token"].split(".")[1]
        for alg in ("none", "EdDSA", "RS1"):
            token = f"{_b64(json.dumps({'alg': alg}).encode())}.{body}."
            with self.subTest(alg=alg), self.assertRaises(jws.UnsupportedAlgorithm):
                jws.verify(token, [VECTORS["RS256"]["jwk"]])

    def test_hmac_tokens_use_the_client_secret_never_a_public_key(self):
        head = _b64(json.dumps({"alg": "HS256"}).encode())
        body = _b64(b'{"sub":"user-1"}')
        message = f"{head}.{body}".encode()

        def signed_with(secret: bytes) -> str:
            return f"{head}.{body}.{_b64(hmac.new(secret, message, hashlib.sha256).digest())}"

        jws.verify(signed_with(b"client-secret"), [], hmac_secret="client-secret")
        with self.assertRaises(jws.SignatureError):
            jws.verify(signed_with(b"wrong"), [], hmac_secret="client-secret")
        # Key confusion: an HS256 token keyed with the provider's public modulus must not pass.
        modulus = VECTORS["RS256"]["jwk"]["n"].encode()
        with self.assertRaises(jws.SignatureError):
            jws.verify(signed_with(modulus), [VECTORS["RS256"]["jwk"]])
        self.assertFalse(jws.needs_keys(signed_with(b"x")))
        self.assertTrue(jws.needs_keys(VECTORS["ES256"]["token"]))

    def test_weak_rsa_keys_and_off_curve_points_are_rejected(self):
        weak = {**VECTORS["RS256"]["jwk"], "n": _b64((1 << 1023 | 1).to_bytes(128, "big"))}
        with self.assertRaises(jws.SignatureError):
            jws.verify(VECTORS["RS256"]["token"], [weak])
        off_curve = {**VECTORS["ES256"]["jwk"], "y": VECTORS["ES256"]["jwk"]["x"]}
        with self.assertRaises(jws.SignatureError):
            jws.verify(VECTORS["ES256"]["token"], [off_curve])


if __name__ == "__main__":
    unittest.main()
