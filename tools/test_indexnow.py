"""Tests for tools/indexnow.py: python3 tools/test_indexnow.py  (no network: requests are faked)"""
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import indexnow  # noqa: E402

KEY = "0123456789abcdef0123456789abcdef"


class Response(io.BytesIO):
    def __init__(self, status, body=b""):
        super().__init__(body)
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def http_error(code, body=b""):
    return urllib.error.HTTPError("https://example.test", code, "status", {}, io.BytesIO(body))


class Fake:
    """Plays back responses (or exceptions) in order and records each request."""

    def __init__(self, *replies):
        self.replies, self.requests = list(replies), []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class FindKeyTest(unittest.TestCase):
    def folder(self, files):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name, body in files.items():
            Path(tmp.name, name).write_text(body, encoding="utf-8")
        return Path(tmp.name)

    def test_repo_has_one_valid_key(self):
        key = indexnow.find_key(indexnow.ROOT)
        self.assertRegex(key, r"^[0-9a-f]{32}$")

    def test_finds_key(self):
        self.assertEqual(indexnow.find_key(self.folder({f"{KEY}.txt": KEY, "robots.txt": "x"})), KEY)

    def test_no_key_file(self):
        with self.assertRaises(indexnow.Problem):
            indexnow.find_key(self.folder({"robots.txt": "x"}))

    def test_two_key_files(self):
        other = "f" * 32
        with self.assertRaises(indexnow.Problem):
            indexnow.find_key(self.folder({f"{KEY}.txt": KEY, f"{other}.txt": other}))

    def test_wrong_content(self):
        with self.assertRaises(indexnow.Problem):
            indexnow.find_key(self.folder({f"{KEY}.txt": "something else"}))


class PayloadTest(unittest.TestCase):
    def test_payload(self):
        self.assertEqual(indexnow.payload(KEY), {
            "host": "santronica.com",
            "key": KEY,
            "keyLocation": f"https://santronica.com/{KEY}.txt",
            "urlList": ["https://santronica.com/"],
        })


class WaitForKeyTest(unittest.TestCase):
    def test_waits_until_the_key_is_served(self):
        fake = Fake(http_error(404), Response(200, b"old-key"), Response(200, KEY.encode()))
        naps = []
        indexnow.wait_for_key(KEY, urlopen=fake, sleep=naps.append, tries=5)
        self.assertEqual(len(fake.requests), 3)
        self.assertEqual(fake.requests[0].full_url, f"https://santronica.com/{KEY}.txt")
        self.assertEqual(len(naps), 2)

    def test_gives_up(self):
        fake = Fake(*[http_error(404)] * 3)
        with self.assertRaises(indexnow.Problem):
            indexnow.wait_for_key(KEY, urlopen=fake, sleep=lambda s: None, tries=3)


class SubmitTest(unittest.TestCase):
    def test_accepted(self):
        for status in (200, 202):
            fake = Fake(Response(status))
            self.assertEqual(indexnow.submit(KEY, urlopen=fake, sleep=lambda s: None), status)
            req = fake.requests[0]
            self.assertEqual(req.full_url, "https://api.indexnow.org/indexnow")
            self.assertEqual(req.get_method(), "POST")
            self.assertEqual(req.get_header("Content-type"), "application/json; charset=utf-8")
            self.assertEqual(json.loads(req.data), indexnow.payload(KEY))

    def test_rate_limited_is_not_a_failure(self):
        fake = Fake(http_error(429))
        self.assertEqual(indexnow.submit(KEY, urlopen=fake, sleep=lambda s: None), 429)

    def test_rejected(self):
        for code in (400, 403, 422):
            with self.assertRaises(indexnow.Problem):
                indexnow.submit(KEY, urlopen=Fake(http_error(code)), sleep=lambda s: None)

    def test_retries_network_errors(self):
        fake = Fake(urllib.error.URLError("down"), http_error(503), Response(202))
        self.assertEqual(indexnow.submit(KEY, urlopen=fake, sleep=lambda s: None), 202)
        self.assertEqual(len(fake.requests), 3)

    def test_gives_up_after_retries(self):
        fake = Fake(*[urllib.error.URLError("down")] * 3)
        with self.assertRaises(indexnow.Problem):
            indexnow.submit(KEY, urlopen=fake, sleep=lambda s: None)


if __name__ == "__main__":
    unittest.main()
