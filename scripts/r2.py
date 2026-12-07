#!/usr/bin/env python3
"""The nightly DB backup sets in a Cloudflare R2 bucket, with their rotation (S3 API, standard library only).

  r2.py offsite <set dir>        upload the set, then rotate (backup-db.sh runs this every night)
  r2.py put-set <set dir>        upload the set only
  r2.py prune [--dry-run]        rotate: delete the sets the retention below no longer keeps
  r2.py list                     the complete sets in R2, oldest first, with the rule that keeps each
  r2.py get-set <stamp|latest> <dir>   download a set into <dir>/<stamp> and check its SHA256SUMS
  r2.py check                    test the credentials (lists the bucket)

Objects are engineerfamily-db/<YYYY-MM-DD_HHMMZ>/<file>. SHA256SUMS goes up last, so a set without it is incomplete
and ignored (and deleted once a day old). Retention, like restic's --keep-*: the newest set of each of the last
KEEP_DAILY days, KEEP_WEEKLY ISO weeks and KEEP_MONTHLY months that have a set (about 7 days, 5 weeks and 3 months:
13 sets or so). A gap in backups never deletes the last sets: the counts are of periods with a set, not of the calendar.
A short R2 bucket lock (6 days) may protect the newest sets from a stolen token; a set it still holds is skipped.
Credentials come from R2_ENV_FILE (default ~/.config/engineerfamily/r2.env, mode 0600): R2_ACCOUNT_ID,
R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_BUCKET; R2_ENDPOINT overrides the endpoint (tests). Never prints them.
"""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import os
from pathlib import Path
import re
import stat
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

PREFIX = "engineerfamily-db/"
SET_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{4}Z$")
KEEP_DAILY, KEEP_WEEKLY, KEEP_MONTHLY = 7, 5, 3
INCOMPLETE_AFTER = timedelta(days=1)  # a set without SHA256SUMS this old is a failed upload
REGION = "auto"
NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


class R2Error(Exception):
    pass


def _quote(s: str, safe: str = "-_.~") -> str:
    return urllib.parse.quote(s, safe=safe)


def sign(method: str, url: str, headers: dict[str, str], payload_sha256: str, key_id: str, secret: str,
         region: str, now: datetime) -> dict[str, str]:
    """AWS Signature V4 for S3: returns headers plus x-amz-date, x-amz-content-sha256 and Authorization."""
    parts = urllib.parse.urlsplit(url)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    day = amz_date[:8]
    out = {k.lower(): v for k, v in headers.items()}
    out["host"] = parts.netloc
    out["x-amz-date"] = amz_date
    out["x-amz-content-sha256"] = payload_sha256
    names = sorted(out)
    canonical_headers = "".join(f"{n}:{' '.join(out[n].split())}\n" for n in names)
    signed = ";".join(names)
    query = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    canonical_query = "&".join(f"{_quote(k)}={_quote(v)}" for k, v in sorted(query))
    canonical = "\n".join([method, _quote(urllib.parse.unquote(parts.path or "/"), safe="/-_.~"), canonical_query,
                           canonical_headers, signed, payload_sha256])
    scope = f"{day}/{region}/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    key = ("AWS4" + secret).encode()
    for part in (day, region, "s3", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    out["authorization"] = (f"AWS4-HMAC-SHA256 Credential={key_id}/{scope}, SignedHeaders={signed}, "
                            f"Signature={signature}")
    return out


class Bucket:
    def __init__(self, env: dict[str, str]):
        missing = [k for k in ("R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET") if not env.get(k)]
        if not env.get("R2_ENDPOINT") and not env.get("R2_ACCOUNT_ID"):
            missing.append("R2_ACCOUNT_ID")
        if missing:
            raise R2Error(f"missing in the R2 env file: {', '.join(missing)}")
        self.endpoint = (env.get("R2_ENDPOINT") or f"https://{env['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com").rstrip("/")
        self.bucket = env["R2_BUCKET"]
        self._key_id = env["R2_ACCESS_KEY_ID"]
        self._secret = env["R2_SECRET_ACCESS_KEY"]

    def _request(self, method: str, key: str = "", query: dict[str, str] | None = None, body: bytes = b"",
                 headers: dict[str, str] | None = None) -> bytes:
        url = f"{self.endpoint}/{_quote(self.bucket)}" + (f"/{_quote(key, safe='/-_.~')}" if key else "")
        if query:
            url += "?" + "&".join(f"{_quote(k)}={_quote(v)}" for k, v in sorted(query.items()))
        signed = sign(method, url, headers or {}, hashlib.sha256(body).hexdigest(), self._key_id, self._secret,
                      REGION, datetime.now(timezone.utc))
        req = urllib.request.Request(url, data=body if method == "PUT" else None, method=method, headers=signed)
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:300].decode(errors="replace")
            code = re.search(r"<Code>([^<]+)</Code>", detail)
            raise R2Error(f"{method} {key or self.bucket}: HTTP {exc.code} {code.group(1) if code else ''}".rstrip()) from None
        except urllib.error.URLError as exc:
            raise R2Error(f"{method} {key or self.bucket}: {exc.reason}") from None

    def put(self, key: str, data: bytes) -> None:
        md5 = base64.b64encode(hashlib.md5(data).digest()).decode()  # R2 rejects a body that doesn't match
        self._request("PUT", key, body=data, headers={"content-md5": md5,
                                                       "content-type": "application/octet-stream"})

    def get(self, key: str) -> bytes:
        return self._request("GET", key)

    def delete(self, key: str) -> None:
        self._request("DELETE", key)

    def keys(self, prefix: str) -> list[str]:
        found, token = [], None
        while True:
            query = {"list-type": "2", "prefix": prefix}
            if token:
                query["continuation-token"] = token
            root = ET.fromstring(self._request("GET", query=query))
            found += [el.findtext(f"{NS}Key") for el in root.iter(f"{NS}Contents")]
            token = root.findtext(f"{NS}NextContinuationToken")
            if root.findtext(f"{NS}IsTruncated") != "true" or not token:
                return found


def stamp(name: str) -> datetime:
    return datetime.strptime(name, "%Y-%m-%d_%H%MZ").replace(tzinfo=timezone.utc)


def load_env(path: Path) -> dict[str, str]:
    if not path.is_file():
        raise FileNotFoundError(path)
    if os.name == "posix" and stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise R2Error(f"{path} must be readable by its owner only (chmod 600)")
    env = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip("'\"")
    return env


def read_sums(text: str) -> list[tuple[str, str]]:
    pairs = []
    for line in text.splitlines():
        if line.strip():
            digest, name = line.split(None, 1)
            name = name.strip().lstrip("*")
            if "/" in name or "\\" in name or name.startswith("."):
                raise R2Error(f"bad file name in SHA256SUMS: {name}")
            pairs.append((digest, name))
    return pairs


def scan(bucket: Bucket) -> dict[str, list[str]]:
    """Every set in R2: name -> its object keys."""
    sets: dict[str, list[str]] = {}
    for key in bucket.keys(PREFIX):
        rest = key[len(PREFIX):].split("/")
        if len(rest) == 2 and SET_RE.match(rest[0]):
            sets.setdefault(rest[0], []).append(key)
    return sets


def complete(sets: dict[str, list[str]]) -> list[str]:
    return sorted(n for n, keys in sets.items() if f"{PREFIX}{n}/SHA256SUMS" in keys)


def remote_sets(bucket: Bucket) -> list[str]:
    """Complete sets (SHA256SUMS present), oldest first."""
    return complete(scan(bucket))


def retention(names: list[str]) -> dict[str, list[str]]:
    """The sets to keep -> the rules keeping them (newest set per day, ISO week and month, over the last N of each)."""
    rules = (("daily", KEEP_DAILY, lambda t: t.date()),
             ("weekly", KEEP_WEEKLY, lambda t: t.isocalendar()[:2]),
             ("monthly", KEEP_MONTHLY, lambda t: (t.year, t.month)))
    keep: dict[str, list[str]] = {}
    for label, count, period in rules:
        seen = []
        for name in sorted(names, reverse=True):
            p = period(stamp(name))
            if p in seen:
                continue
            if len(seen) == count:
                break
            seen.append(p)
            keep.setdefault(name, []).append(label)
    return keep


def prune(bucket: Bucket, now: datetime, dry_run: bool = False, protect: str = "") -> list[str]:
    """Delete the complete sets retention() drops and stale incomplete ones; one line per set."""
    sets = scan(bucket)
    names = complete(sets)
    keep = retention(names)
    doomed = [n for n in names if n not in keep]
    doomed += [n for n in sets if n not in names and n != protect and now - stamp(n) > INCOMPLETE_AFTER]
    lines = []
    for name in sorted(doomed):
        if dry_run:
            lines.append(f"would delete {name}")
            continue
        # SHA256SUMS first: a half-deleted set then reads as incomplete and the next run finishes it.
        keys = sorted(sets[name], key=lambda k: not k.endswith("/SHA256SUMS"))
        try:
            for key in keys:
                bucket.delete(key)
            lines.append(f"deleted {name}")
        except R2Error as exc:
            lines.append(f"warning: kept {name}: {exc} (a bucket lock longer than the daily window?)")
    return lines


def put_set(bucket: Bucket, set_dir: Path) -> str:
    name = set_dir.name
    if not SET_RE.match(name):
        raise R2Error(f"not a backup set: {set_dir}")
    sums = (set_dir / "SHA256SUMS").read_text(encoding="utf-8")
    total = 0
    for digest, fname in read_sums(sums):
        data = (set_dir / fname).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise R2Error(f"{name}/{fname} does not match its SHA256SUMS; not uploading")
        bucket.put(f"{PREFIX}{name}/{fname}", data)
        total += len(data)
    bucket.put(f"{PREFIX}{name}/SHA256SUMS", sums.encode())
    return f"R2: uploaded {name} ({total // 1024} KiB) to {bucket.bucket}"


def offsite(bucket: Bucket, set_dir: Path, now: datetime | None = None) -> str:
    """Upload tonight's set (unless R2 has it already), then rotate."""
    now = now or datetime.now(timezone.utc)
    if set_dir.name in remote_sets(bucket):
        lines = [f"R2: {set_dir.name} is already in {bucket.bucket}"]
    else:
        lines = [put_set(bucket, set_dir)]
    lines += [f"R2: {line}" for line in prune(bucket, now, protect=set_dir.name)]
    names = remote_sets(bucket)
    lines.append(f"R2: {len(names)} sets kept, {names[0]} to {names[-1]}" if names else "R2: no sets")
    return "\n".join(lines)


def get_set(bucket: Bucket, which: str, dest: Path) -> Path:
    sets = remote_sets(bucket)
    if not sets:
        raise R2Error(f"no complete sets in {bucket.bucket}")
    name = sets[-1] if which == "latest" else which
    if name not in sets:
        raise R2Error(f"no complete set {name} in {bucket.bucket}")
    out = dest / name
    out.mkdir(parents=True, exist_ok=False)
    sums = bucket.get(f"{PREFIX}{name}/SHA256SUMS").decode()
    for digest, fname in read_sums(sums):
        data = bucket.get(f"{PREFIX}{name}/{fname}")
        if hashlib.sha256(data).hexdigest() != digest:
            raise R2Error(f"{name}/{fname}: checksum mismatch after download")
        (out / fname).write_bytes(data)
    (out / "SHA256SUMS").write_text(sums, encoding="utf-8")
    return out


USAGE = __doc__.split("\n\n")[0] + "\n" + __doc__.split("\n\n")[1]


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd, args = argv[0], argv[1:]
    arity = {"offsite": 1, "put-set": 1, "prune": len(args) if args in ([], ["--dry-run"]) else -1,
             "list": 0, "get-set": 2, "check": 0}
    if arity.get(cmd) != len(args):
        print(USAGE, file=sys.stderr)
        return 2
    path = Path(os.environ.get("R2_ENV_FILE") or Path.home() / ".config/engineerfamily/r2.env")
    try:
        try:
            env = load_env(path)
        except FileNotFoundError:
            if cmd == "offsite":
                print(f"R2: off-site copy not configured ({path} missing); local backup only")
                return 0
            raise R2Error(f"{path} missing (see scripts/vps/README.md, Database backups)")
        bucket = Bucket(env)
        if cmd == "offsite":
            print(offsite(bucket, Path(args[0])))
        elif cmd == "put-set":
            print(put_set(bucket, Path(args[0])))
        elif cmd == "prune":
            print("\n".join(prune(bucket, datetime.now(timezone.utc), dry_run=bool(args))) or "nothing to delete")
        elif cmd == "list":
            names = remote_sets(bucket)
            keep = retention(names)
            print("\n".join(f"{n}  {', '.join(keep.get(n, ['(next prune deletes)']))}" for n in names) or "(no sets)")
        elif cmd == "get-set":
            print(get_set(bucket, args[0], Path(args[1])))
        else:
            sets = remote_sets(bucket)
            print(f"R2 ok: bucket {bucket.bucket}, {len(sets)} sets" + (f", newest {sets[-1]}" if sets else ""))
    except (R2Error, OSError, ValueError, ET.ParseError) as exc:
        print(f"r2: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
