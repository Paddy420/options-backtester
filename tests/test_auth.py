import unittest
import base64
from server.auth import (
    verify_credentials,
    verify_auth_token,
    get_auth_token,
    parse_basic_auth_header,
    parse_cookie_header,
    BASIC_AUTH_USER,
    BASIC_AUTH_PASSWORD,
    COOKIE_NAME,
)


class TestAuthUtilities(unittest.TestCase):

    def test_verify_credentials(self):
        self.assertTrue(verify_credentials(BASIC_AUTH_USER, BASIC_AUTH_PASSWORD))
        self.assertFalse(verify_credentials(BASIC_AUTH_USER, "wrong_password"))
        self.assertFalse(verify_credentials("wrong_user", BASIC_AUTH_PASSWORD))

    def test_verify_auth_token(self):
        token = get_auth_token()
        self.assertTrue(verify_auth_token(token))
        self.assertFalse(verify_auth_token("invalid_token_123"))
        self.assertFalse(verify_auth_token(None))
        self.assertFalse(verify_auth_token(""))

    def test_parse_basic_auth_header(self):
        raw = f"{BASIC_AUTH_USER}:{BASIC_AUTH_PASSWORD}"
        encoded = base64.b64encode(raw.encode()).decode()
        header = f"Basic {encoded}"
        result = parse_basic_auth_header(header)
        self.assertIsNotNone(result)
        self.assertEqual(result[0], BASIC_AUTH_USER)
        self.assertEqual(result[1], BASIC_AUTH_PASSWORD)

        # Invalid formats
        self.assertIsNone(parse_basic_auth_header(None))
        self.assertIsNone(parse_basic_auth_header("Bearer some_token"))
        self.assertIsNone(parse_basic_auth_header("Basic invalid_base64!!!"))

    def test_parse_cookie_header(self):
        header = f"foo=bar; {COOKIE_NAME}=token123; user=test"
        cookies = parse_cookie_header(header)
        self.assertEqual(cookies.get("foo"), "bar")
        self.assertEqual(cookies.get(COOKIE_NAME), "token123")
        self.assertEqual(cookies.get("user"), "test")
        self.assertEqual(parse_cookie_header(None), {})
        self.assertEqual(parse_cookie_header(""), {})


if __name__ == "__main__":
    unittest.main()
