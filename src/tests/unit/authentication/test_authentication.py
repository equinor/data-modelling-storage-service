import base64
import hashlib
import hmac
import json
import time
import unittest
from unittest import mock

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.exceptions import HTTPException

from authentication import authentication
from config import config


def _base64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class AuthWithJwtTestCase(unittest.TestCase):
    keys: dict[str, rsa.RSAPrivateKey]
    unknown_key: rsa.RSAPrivateKey
    jwks: list[dict]

    @classmethod
    def setUpClass(cls) -> None:
        cls.keys = {key_id: rsa.generate_private_key(public_exponent=65537, key_size=2048) for key_id in ("a", "b")}
        cls.unknown_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        # Like the key set of Azure AD: several keys, and no 'alg' attribute
        cls.jwks = []
        for key_id, key in cls.keys.items():
            jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
            jwk.pop("alg", None)
            cls.jwks.append({**jwk, "kid": key_id, "use": "sig"})

    def setUp(self) -> None:
        self.original_config = config.copy()
        config.AUTH_ENABLED = True
        config.TEST_TOKEN = False
        patcher = mock.patch.object(authentication, "fetch_openid_configuration", return_value={"jwks": self.jwks})
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        config.AUTH_ENABLED = self.original_config.AUTH_ENABLED
        config.TEST_TOKEN = self.original_config.TEST_TOKEN

    def claims(self, **overrides) -> dict:
        now = int(time.time())
        return {
            "iss": "https://login.microsoftonline.com/tenant/v2.0",
            "oid": "user-oid",
            "aud": config.AUTH_AUDIENCE,
            "exp": now + 600,
            "nbf": now - 60,
            "iat": now - 60,
            "roles": ["reader"],
            **overrides,
        }

    def token(self, key_id: str = "a", key=None, **claim_overrides) -> str:
        return jwt.encode(
            self.claims(**claim_overrides), key or self.keys[key_id], algorithm="RS256", headers={"kid": key_id}
        )

    def assert_rejected(self, token: str) -> None:
        with self.assertRaises(HTTPException) as error:
            authentication.auth_with_jwt(token)
        self.assertEqual(error.exception.status_code, 401)

    def test_accepts_token_signed_with_any_key_in_the_key_set(self):
        for key_id in self.keys:
            user = authentication.auth_with_jwt(self.token(key_id))
            self.assertEqual(user.user_id, "user-oid")
            self.assertEqual(user.roles, ["reader"])

    def test_accepts_token_issued_slightly_ahead_of_our_clock(self):
        user = authentication.auth_with_jwt(self.token(iat=int(time.time()) + 30))
        self.assertEqual(user.user_id, "user-oid")

    def test_rejects_token_with_malformed_issued_at(self):
        for issued_at in ("not-a-time", None, [1]):
            self.assert_rejected(self.token(iat=issued_at))

    def test_rejects_token_signed_with_unknown_key(self):
        self.assert_rejected(self.token(key=self.unknown_key))

    def test_rejects_token_for_another_audience(self):
        self.assert_rejected(self.token(aud="another-api"))

    def test_rejects_expired_token(self):
        self.assert_rejected(self.token(exp=int(time.time()) - 1))

    def test_rejects_hmac_token_signed_with_a_public_key(self):
        public_key = self.keys["a"].public_key()
        header = _base64url(json.dumps({"alg": "HS256", "typ": "JWT", "kid": "a"}).encode())
        payload = _base64url(json.dumps(self.claims()).encode())
        for encoding in (serialization.Encoding.PEM, serialization.Encoding.DER):
            secret = public_key.public_bytes(encoding, serialization.PublicFormat.SubjectPublicKeyInfo)
            signature = hmac.new(secret, f"{header}.{payload}".encode(), hashlib.sha256).digest()
            self.assert_rejected(f"{header}.{payload}.{_base64url(signature)}")
