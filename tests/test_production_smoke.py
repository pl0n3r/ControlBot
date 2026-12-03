"""#1365/#1524: local TLS smoke with a synthetic signed receipt and real PHP handler."""
from __future__ import annotations

import base64
import hashlib
import hmac
from http.client import HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
from pathlib import Path
import shutil
import ssl
import subprocess
import tempfile
import threading
import unittest
from urllib.parse import parse_qs

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "production-smoke.sh"
SHA = "a" * 40
VERSION = json.loads((ROOT / "config/version.json").read_text(encoding="utf-8"))["version"]
CSRF = secrets.token_urlsafe(24)
USER = "smoke-fixture-owner"
FIXTURE_TOKEN = secrets.token_urlsafe(32)
HEALTH_USER = "smoke-fixture-health"
HEALTH_TOKEN = secrets.token_urlsafe(32)
ATTESTATION_KEY = secrets.token_bytes(32)
PHP_DRIVER = r"""<?php
require $argv[1];
$input = json_decode(stream_get_contents(STDIN), true, 6, JSON_THROW_ON_ERROR);
echo json_encode(\ControlBot\Health\HealthIdentityHttpEndpoint::handle(
    $input['server'], $input['configuration']), JSON_THROW_ON_ERROR);
"""


def basic(user: str, password: str) -> str:
    return "Basic " + base64.b64encode((user + ":" + password).encode()).decode("ascii")


def write_receipt(path: Path, sha: str) -> None:
    signed = f"controlbot-release-v1\n{VERSION}\n{sha}".encode("ascii")
    signature = hmac.new(ATTESTATION_KEY, signed, hashlib.sha256).hexdigest()
    with path.open("x", encoding="utf-8") as handle:
        path.chmod(0o600)
        json.dump({"version": VERSION, "release_sha": sha, "signature": signature},
                  handle, separators=(",", ":"))


class LocalFixture(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        return

    def send(self, status: int, body: bytes = b"", **headers):
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k.replace("_", "-"), v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def record(self):
        # Store only header presence, never its contents.
        self.server.requests.append((self.command, self.path,
                                     "Authorization" in self.headers,
                                     any(name.lower().startswith("x-forwarded-") or name.lower() == "x-release-sha"
                                         for name in self.headers)))

    def health(self):
        mode = self.server.mode
        auth = self.headers.get("Authorization")
        health_user = self.server.health_user
        if mode != "public_health" and auth != self.server.health_auth:
            self.send(403 if auth else 401)
            return
        if mode == "health_401":
            self.send(401)
            return
        if mode == "health_redirect":
            self.send(302, Location="/login")
            return

        # Model the server-authenticated identity at the TLS boundary. Never
        # source REMOTE_USER/HTTPS from a forwarded request header.
        server = {"REQUEST_METHOD": "GET", "HTTPS": "on", "AUTH_TYPE": "Basic",
                  "REMOTE_USER": "intruder" if mode == "health_403" else health_user,
                  "DOCUMENT_ROOT": str(self.server.public)}
        config = {"owner_login": health_user,
                  "release_manifest_path": str(self.server.mismatch_receipt if mode == "sha_mismatch"
                                               else self.server.receipt),
                  "attestation_key": base64.b64encode(
                      b"!" * 32 if mode == "health_error" else ATTESTATION_KEY).decode("ascii")}
        result = subprocess.run(
            ["php", str(self.server.driver), str(ROOT / "src/HealthIdentityHttpEndpoint.php")],
            input=json.dumps({"server": server, "configuration": config}),
            capture_output=True, text=True, timeout=5, check=True,
        )
        response = json.loads(result.stdout)
        status = response["status"]
        headers = {k.replace("-", "_"): v for k, v in response["headers"].items()}
        body = response["body"].encode()
        if status == 200:
            payload = json.loads(body)
            if mode == "sha_missing":
                del payload["release_sha"]
            elif mode == "version_mismatch":
                payload["version"] = "9.9.9" if VERSION != "9.9.9" else "9.9.8"
            elif mode == "status_unknown":
                payload["status"] = "unknown"
            elif mode == "extra_field":
                payload["source"] = "unverified"
            if mode in ("sha_missing", "version_mismatch", "status_unknown", "extra_field"):
                body = json.dumps(payload).encode()
            elif mode == "bad_json":
                body = b"{not-json}"
            elif mode == "duplicate_member":
                body = body.rstrip()[:-1] + b',"status":"ok"}'
            elif mode == "wrong_content_type":
                headers["Content_Type"] = "application/jsonp"
            elif mode == "missing_cache":
                headers.pop("Cache_Control")
            elif mode == "missing_pragma":
                headers.pop("Pragma")
            elif mode == "health_cookie":
                headers["Set_Cookie"] = "sid=synthetic; Secure; HttpOnly; Path=/"
        self.send(status, body, **headers)

    def do_GET(self):
        self.record()
        mode = self.server.mode
        if self.path == "/health.php":
            self.health()
        elif self.path == "/overview":
            if mode == "private_exposed":
                self.send(200, b"synthetic protected response")
            elif "sid=synthetic" in self.headers.get("Cookie", "") and mode != "session_invalid":
                self.send(200, b"synthetic authenticated response")
            else:
                self.send(302, Location="/login")
        elif self.path == "/login":
            if mode == "csrf_missing":
                self.send(200, b"<form></form>", Content_Type="text/html")
            else:
                self.send(200, (f'<form><input type="hidden" name="csrf" value="{CSRF}"></form>').encode(), Content_Type="text/html")
        else:
            self.send(404)

    def do_POST(self):
        self.record()
        if self.path != "/login":
            self.send(404)
            return
        size = int(self.headers.get("Content-Length", "0"))
        form = parse_qs(self.rfile.read(min(size, 8192)).decode("utf-8"))
        if self.server.mode == "login_rejected" or any(form.get(k) != [v] for k, v in
                (("csrf", CSRF), ("username", USER), ("password", FIXTURE_TOKEN))):
            self.send(401)
            return
        self.send(303, Location="/overview", Set_Cookie="sid=synthetic; Secure; HttpOnly; SameSite=Strict")


class ProductionSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not all(shutil.which(tool) for tool in ("openssl", "bash", "php")):
            raise AssertionError("Local OpenSSL/bash/PHP are required for synthetic TLS smoke")
        cls.temporary = tempfile.TemporaryDirectory(prefix="controlbot-1365-")
        cls.addClassCleanup(cls.temporary.cleanup)
        private = Path(cls.temporary.name).resolve()
        cls.cert = private / "ca.pem"
        cls.key = private / "key.pem"
        proc = subprocess.run([
            "openssl", "req", "-x509", "-nodes", "-newkey", "rsa:2048",
            "-keyout", str(cls.key), "-out", str(cls.cert), "-days", "1",
            "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
        ], capture_output=True, text=True, timeout=15)
        if proc.returncode:
            raise AssertionError("Unable to create local synthetic TLS certificate")
        cls.cert.chmod(0o600)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), LocalFixture)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(certfile=str(cls.cert), keyfile=str(cls.key))
        cls.server.socket = context.wrap_socket(cls.server.socket, server_side=True)
        cls.server.mode = "good"
        # Monitor integration reuses setUpClass directly, without this class's setUp.
        cls.server.health_user = USER
        cls.server.health_auth = basic(USER, FIXTURE_TOKEN)
        cls.server.requests = []
        cls.server.public = private / "public"
        cls.server.public.mkdir()
        cls.server.receipt = private / "receipt.json"
        cls.server.mismatch_receipt = private / "mismatch.json"
        write_receipt(cls.server.receipt, SHA)
        write_receipt(cls.server.mismatch_receipt, "b" * 40)
        cls.server.driver = private / "driver.php"
        cls.server.driver.write_text(PHP_DRIVER, encoding="utf-8")
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)
        cls.owner_file = private / "owner.name"
        cls.fixture_file = private / "fixture-auth-token"
        cls.health_owner_file = private / "health.name"
        cls.health_token_file = private / "health-token"
        for path, value in ((cls.owner_file, USER), (cls.fixture_file, FIXTURE_TOKEN),
                            (cls.health_owner_file, HEALTH_USER), (cls.health_token_file, HEALTH_TOKEN)):
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(value)

    def setUp(self):
        self.server.mode = "good"
        self.server.health_user = USER
        self.server.health_auth = basic(USER, FIXTURE_TOKEN)
        self.server.requests = []

    def run_smoke(self, **updates):
        self.server.requests = []
        env = {
            **{key: value for key, value in os.environ.items() if not key.startswith("SMOKE_")},
            "NO_PROXY": "127.0.0.1,localhost",
            "no_proxy": "127.0.0.1,localhost",
            "SMOKE_BASE_URL": f"https://127.0.0.1:{self.server.server_port}",
            "SMOKE_EXPECTED_SHA": SHA,
            "SMOKE_EXPECTED_VERSION": VERSION,
            "SMOKE_USERNAME_FILE": str(self.owner_file),
            "SMOKE_PASSWORD_FILE": str(self.fixture_file),
            "SMOKE_CA_FILE": str(self.cert),
        }
        env.update(updates)
        return subprocess.run(["bash", str(SCRIPT)], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=15)

    def assert_no_secrets(self, result):
        output = result.stdout + result.stderr
        for value in (USER, FIXTURE_TOKEN, HEALTH_USER, HEALTH_TOKEN, SHA,
                      basic(USER, FIXTURE_TOKEN).split()[1], basic(HEALTH_USER, HEALTH_TOKEN).split()[1]):
            self.assertNotIn(value, output)

    def assert_no_go(self, result):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("NO-GO", result.stderr)
        self.assert_no_secrets(result)

    def local_health(self, path, headers):
        conn = HTTPSConnection("127.0.0.1", self.server.server_port,
                               context=ssl.create_default_context(cafile=str(self.cert)), timeout=5)
        try:
            conn.request("GET", path, headers=headers)
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_smoke_contract(self):
        """AC-01: canonical HTTPS route, signed identity and independent login."""
        result = self.run_smoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("GO: verified HTTPS", result.stdout)
        self.assert_no_secrets(result)
        self.assertEqual(self.server.requests, [
            ("GET", "/health.php", False, False),
            ("GET", "/health.php", True, False),
            ("GET", "/overview", False, False),
            ("GET", "/login", False, False),
            ("POST", "/login", False, False),
            ("GET", "/overview", False, False),
        ])
        status, body = self.local_health("/health", {"Authorization": self.server.health_auth})
        self.assertEqual(status, 404)
        self.assertNotIn(SHA.encode(), body)
        status, body = self.local_health("/health.php", {
            "X-Forwarded-User": USER, "X-Forwarded-Proto": "https", "X-Release-Sha": SHA,
        })
        self.assertIn(status, (401, 403))
        self.assertNotIn(SHA.encode(), body)

    def test_separate_health_credentials_and_cookie_isolation(self):
        self.server.health_user = HEALTH_USER
        self.server.health_auth = basic(HEALTH_USER, HEALTH_TOKEN)
        self.server.mode = "health_cookie"
        result = self.run_smoke(SMOKE_HEALTH_USERNAME_FILE=str(self.health_owner_file),
                                SMOKE_HEALTH_PASSWORD_FILE=str(self.health_token_file))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_no_secrets(result)
        self.assertEqual([path for _, path, auth, _ in self.server.requests if auth], ["/health.php"])

    def test_missing_or_mismatched_release_blocks(self):
        for mode in ("sha_mismatch", "sha_missing", "version_mismatch", "status_unknown", "extra_field",
                     "bad_json", "duplicate_member", "wrong_content_type", "missing_cache", "missing_pragma",
                     "health_401", "health_403", "health_error", "health_redirect", "public_health"):
            with self.subTest(mode=mode):
                self.server.mode = mode
                self.assert_no_go(self.run_smoke())
                self.assertTrue(all(path == "/health.php" for _, path, _, _ in self.server.requests),
                                "Failed or redirected health must not reach application routes")

    def test_login_and_authorization_fail_closed(self):
        for mode in ("private_exposed", "csrf_missing", "login_rejected", "session_invalid"):
            with self.subTest(mode=mode):
                self.server.mode = mode
                self.assert_no_go(self.run_smoke())

    def test_requires_https_and_valid_server_certificate(self):
        self.assert_no_go(self.run_smoke(SMOKE_BASE_URL=f"http://127.0.0.1:{self.server.server_port}"))
        self.assert_no_go(self.run_smoke(SMOKE_CA_FILE=""))
        self.assert_no_go(self.run_smoke(SMOKE_EXPECTED_SHA=""))

    def test_requires_private_credentials_and_no_inline_secrets(self):
        self.assert_no_go(self.run_smoke(SMOKE_USERNAME_FILE=""))
        self.assert_no_go(self.run_smoke(SMOKE_PASSWORD_FILE=""))
        other = Path(self.temporary.name) / "public-user.txt"
        other.write_text(USER, encoding="utf-8")
        other.chmod(0o644)
        self.assert_no_go(self.run_smoke(SMOKE_USERNAME_FILE=str(other)))
        symlink = Path(self.temporary.name) / "linked-pass"
        symlink.symlink_to(self.fixture_file)
        self.assert_no_go(self.run_smoke(SMOKE_PASSWORD_FILE=str(symlink)))
        self.assert_no_go(self.run_smoke(SMOKE_HEALTH_USERNAME_FILE=str(other)))
        self.assert_no_go(self.run_smoke(SMOKE_HEALTH_PASSWORD_FILE=str(symlink)))
        self.assert_no_go(self.run_smoke(SMOKE_HEALTH_PASSWORD_FILE=str(self.health_token_file)))

    def test_no_live_targets_or_secrets_in_source(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("SMOKE_USERNAME_FILE", source)
        self.assertIn("SMOKE_PASSWORD_FILE", source)
        self.assertIn("SMOKE_EXPECTED_SHA", source)
        self.assertIn('origin + "/health.php"', source)
        self.assertNotIn('origin + "/health"', source)
        self.assertNotIn("X-Forwarded-", source)
        self.assertIn("https", source)
        self.assertNotIn("control.condorapp.com.co", source)
        self.assertNotIn("--insecure", source)
        self.assertNotIn("CERT_NONE", source)


if __name__ == "__main__":
    unittest.main()
