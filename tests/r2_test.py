"""scripts/r2.py: AWS's published SigV4 vectors, then a round trip against an in-process fake S3 server that checks
every request's signature, Content-MD5 and payload hash. No network beyond 127.0.0.1. Run: python3 tests/r2_test.py"""

from datetime import datetime, timedelta, timezone
import base64
import contextlib
import hashlib
import http.server
import io
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import unittest.mock
import urllib.parse

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import r2  # noqa: E402

AWS_KEY, AWS_SECRET = "AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
KEY_ID, SECRET = "test-key-id", "test-secret-never-printed"


class Vectors(unittest.TestCase):
    """The examples in AWS's "Signature Calculations for the Authorization Header" (S3 API reference)."""
    when = datetime(2013, 5, 24, tzinfo=timezone.utc)

    def sig(self, url, headers):
        auth = r2.sign("GET", url, headers, r2.EMPTY_SHA256, AWS_KEY, AWS_SECRET, "us-east-1", self.when)["authorization"]
        return auth.rsplit("Signature=", 1)[1]

    def test_get_object(self):
        self.assertEqual(self.sig("https://examplebucket.s3.amazonaws.com/test.txt", {"Range": "bytes=0-9"}),
                         "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41")

    def test_list_objects(self):
        self.assertEqual(self.sig("https://examplebucket.s3.amazonaws.com/?max-keys=2&prefix=J", {}),
                         "34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7")


START = datetime(2026, 9, 26, tzinfo=timezone.utc)


class Retention(unittest.TestCase):
    def test_daily_weekly_monthly(self):
        names = [f"{(START + timedelta(days=i)):%Y-%m-%d}_0330Z" for i in range(75)]  # to Wed 2026-12-09
        keep = r2.retention(names)
        days = [f"2026-12-0{d}_0330Z" for d in range(3, 10)]
        self.assertEqual(sorted(keep), ["2026-10-31_0330Z", "2026-11-15_0330Z", "2026-11-22_0330Z",
                                        "2026-11-29_0330Z", "2026-11-30_0330Z"] + days)
        self.assertEqual(keep["2026-12-09_0330Z"], ["daily", "weekly", "monthly"])
        self.assertEqual(keep["2026-12-06_0330Z"], ["daily", "weekly"])
        self.assertEqual(keep["2026-10-31_0330Z"], ["monthly"])

    def test_two_runs_a_day_keep_the_newest(self):
        keep = r2.retention(["2026-12-08_0330Z", "2026-12-08_1500Z", "2026-12-09_0330Z"])
        self.assertEqual(sorted(keep), ["2026-12-08_1500Z", "2026-12-09_0330Z"])

    def test_a_long_gap_keeps_the_last_sets(self):
        names = ["2026-01-05_0330Z", "2026-01-06_0330Z", "2026-03-01_0330Z"]
        self.assertEqual(sorted(r2.retention(names)), names)


class FakeS3(http.server.BaseHTTPRequestHandler):
    objects: dict = {}
    corrupt: set = set()
    locked: set = set()

    def log_message(self, *args):
        pass

    def _auth_ok(self, body):
        auth = self.headers.get("authorization", "")
        signed = auth.split("SignedHeaders=")[1].split(",")[0].split(";")
        headers = {h: self.headers[h] for h in signed if h != "host"}
        headers.pop("x-amz-date"), headers.pop("x-amz-content-sha256")
        when = datetime.strptime(self.headers["x-amz-date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        url = f"http://{self.headers['host']}{self.path}"
        want = r2.sign(self.command, url, headers, hashlib.sha256(body).hexdigest(), KEY_ID, SECRET, "auto", when)
        return want["authorization"] == auth and self.headers["x-amz-content-sha256"] == hashlib.sha256(body).hexdigest()

    def _send(self, code, body=b""):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _route(self, body=b""):
        if not self._auth_ok(body):
            self._send(403, b"<Error><Code>SignatureDoesNotMatch</Code></Error>")
            return True, None, None
        parts = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(parts.path).split("/", 2)
        return False, path[2] if len(path) > 2 else "", dict(urllib.parse.parse_qsl(parts.query))

    def do_PUT(self):
        body = self.rfile.read(int(self.headers["content-length"]))
        err, key, _ = self._route(body)
        if not err:
            if self.headers["content-md5"] != base64.b64encode(hashlib.md5(body).digest()).decode():
                return self._send(400, b"<Error><Code>BadDigest</Code></Error>")
            self.objects[key] = body
            self._send(200)

    def do_DELETE(self):
        err, key, _ = self._route()
        if err:
            return
        if key in self.locked:
            return self._send(403, b"<Error><Code>AccessDenied</Code></Error>")
        self.objects.pop(key, None)
        self._send(204)

    def do_GET(self):
        err, key, query = self._route()
        if err:
            return
        if key:
            if key not in self.objects:
                return self._send(404, b"<Error><Code>NoSuchKey</Code></Error>")
            data = self.objects[key]
            return self._send(200, b"x" + data if key in self.corrupt else data)
        keys = sorted(k for k in self.objects if k.startswith(query.get("prefix", "")))
        start = int(query.get("continuation-token", 0))
        page, more = keys[start:start + 2], start + 2 < len(keys)  # tiny pages exercise pagination
        xml = ['<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">']
        xml += [f"<Contents><Key>{k}</Key></Contents>" for k in page]
        xml += [f"<IsTruncated>{'true' if more else 'false'}</IsTruncated>"]
        if more:
            xml += [f"<NextContinuationToken>{start + 2}</NextContinuationToken>"]
        self._send(200, ("".join(xml) + "</ListBucketResult>").encode())


def make_set(root: Path, name: str) -> Path:
    d = root / name
    d.mkdir(parents=True)
    files = {"wishlists.dump": os.urandom(3000), "umami.dump": b"umami", "roles.sql": b"CREATE ROLE x;\n"}
    for f, data in files.items():
        (d / f).write_bytes(data)
    (d / "SHA256SUMS").write_text("".join(f"{hashlib.sha256(v).hexdigest()}  {k}\n" for k, v in files.items()))
    return d


class RoundTrip(unittest.TestCase):
    def setUp(self):
        FakeS3.objects, FakeS3.corrupt, FakeS3.locked = {}, set(), set()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeS3)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.env = {"R2_ENDPOINT": f"http://127.0.0.1:{self.server.server_port}", "R2_BUCKET": "ef-backups",
                    "R2_ACCESS_KEY_ID": KEY_ID, "R2_SECRET_ACCESS_KEY": SECRET}
        self.bucket = r2.Bucket(self.env)
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def test_put_list_get(self):
        local = make_set(self.tmp / "local", "2026-12-07_0330Z")
        self.assertIn("uploaded 2026-12-07_0330Z", r2.put_set(self.bucket, local))
        self.assertEqual(list(FakeS3.objects)[-1], "engineerfamily-db/2026-12-07_0330Z/SHA256SUMS")
        FakeS3.objects["engineerfamily-db/2026-12-08_0330Z/wishlists.dump"] = b"partial"  # no SHA256SUMS
        self.assertEqual(r2.remote_sets(self.bucket), ["2026-12-07_0330Z"])
        got = r2.get_set(self.bucket, "latest", self.tmp / "restore")
        for f in ("wishlists.dump", "umami.dump", "roles.sql", "SHA256SUMS"):
            self.assertEqual((got / f).read_bytes(), (local / f).read_bytes())

    def test_nightly_offsite_rotates(self):
        root = self.tmp / "local"
        names = [f"{(START + timedelta(days=i)):%Y-%m-%d}_0330Z" for i in range(75)]
        for name in names:
            out = r2.offsite(self.bucket, make_set(root, name))
            self.assertIn(f"uploaded {name}", out)
        self.assertEqual(r2.remote_sets(self.bucket), sorted(r2.retention(names)))
        self.assertIn("already in", r2.offsite(self.bucket, root / names[-1]))

    def test_prune_removes_stale_incomplete_sets_and_survives_a_lock(self):
        root = self.tmp / "local"
        for name in ("2026-12-01_0330Z", "2026-12-02_0330Z"):
            r2.put_set(self.bucket, make_set(root, name))
        FakeS3.objects["engineerfamily-db/2026-11-01_0330Z/wishlists.dump"] = b"failed upload"
        FakeS3.objects["engineerfamily-db/2026-12-02_0400Z/wishlists.dump"] = b"in progress"
        now = datetime(2026, 12, 2, 4, 30, tzinfo=timezone.utc)
        self.assertEqual(r2.prune(self.bucket, now, dry_run=True), ["would delete 2026-11-01_0330Z"])
        self.assertEqual(r2.prune(self.bucket, now), ["deleted 2026-11-01_0330Z"])
        self.assertIn("engineerfamily-db/2026-12-02_0400Z/wishlists.dump", FakeS3.objects)
        with unittest.mock.patch.object(r2, "KEEP_DAILY", 1), unittest.mock.patch.object(r2, "KEEP_WEEKLY", 0),                 unittest.mock.patch.object(r2, "KEEP_MONTHLY", 0):
            FakeS3.locked.add("engineerfamily-db/2026-12-01_0330Z/SHA256SUMS")
            out = r2.prune(self.bucket, now)
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0].startswith("warning: kept 2026-12-01_0330Z: DELETE"))
        self.assertEqual(r2.remote_sets(self.bucket), ["2026-12-01_0330Z", "2026-12-02_0330Z"])

    def test_wrong_secret_fails_without_printing_it(self):
        bad = r2.Bucket({**self.env, "R2_SECRET_ACCESS_KEY": "wrong-secret"})
        with self.assertRaises(r2.R2Error) as ctx:
            r2.remote_sets(bad)
        self.assertIn("403 SignatureDoesNotMatch", str(ctx.exception))
        self.assertNotIn("wrong-secret", str(ctx.exception))

    def test_refuses_a_set_that_fails_its_checksums(self):
        local = make_set(self.tmp / "local", "2026-12-07_0330Z")
        (local / "umami.dump").write_bytes(b"changed")
        with self.assertRaises(r2.R2Error):
            r2.put_set(self.bucket, local)
        self.assertFalse(any(k.endswith("SHA256SUMS") for k in FakeS3.objects))

    def test_download_checksum_mismatch(self):
        r2.put_set(self.bucket, make_set(self.tmp / "local", "2026-12-07_0330Z"))
        FakeS3.corrupt.add("engineerfamily-db/2026-12-07_0330Z/umami.dump")
        with self.assertRaises(r2.R2Error):
            r2.get_set(self.bucket, "latest", self.tmp / "restore")

    def test_cli_env_file(self):
        missing = self.tmp / "none.env"
        out = io.StringIO()
        with unittest.mock.patch.dict(os.environ, {"R2_ENV_FILE": str(missing)}), contextlib.redirect_stdout(out):
            self.assertEqual(r2.main(["offsite", str(self.tmp)]), 0)
        self.assertIn("not configured", out.getvalue())
        envf = self.tmp / "r2.env"
        envf.write_text("".join(f"{k}={v}\n" for k, v in self.env.items()))
        if os.name == "posix":
            envf.chmod(0o644)
            with unittest.mock.patch.dict(os.environ, {"R2_ENV_FILE": str(envf)}), \
                    contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(r2.main(["check"]), 1)
            envf.chmod(0o600)
        out = io.StringIO()
        with unittest.mock.patch.dict(os.environ, {"R2_ENV_FILE": str(envf)}), contextlib.redirect_stdout(out):
            self.assertEqual(r2.main(["check"]), 0)
        self.assertEqual(out.getvalue().strip(), "R2 ok: bucket ef-backups, 0 sets")
        self.assertNotIn(SECRET, out.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=1)
