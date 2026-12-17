#!/usr/bin/env python3
"""VPS health: measure disk, memory, swap and load; free disk with fixed cleanup rules; keep one GitHub issue per problem.

Usage: python3 scripts/vps/health.py check                         (JSON metrics and problems; exit 1 when there are problems)
       python3 scripts/vps/health.py clean [--dry-run] [--pressure] (one line per rule: what it would free, or freed)
       python3 scripts/vps/health.py tick                          (engineerfamily-health.timer, every 15 min)
       python3 scripts/vps/health.py sessions                      (open Claude desktop sessions: memory and idle time)
       python3 scripts/vps/health.py diagnose [--force]            (the Codex diagnosis now; --force ignores the 6 h spacing)
       python3 scripts/vps/health.py report                        (the newest saved Codex diagnosis)

A tick runs the routine rules once a day and the pressure rules, in order, only while disk is over disk_clean_pct. Then
it measures again and opens an issue labelled `vps-health` in $HEALTH_REPO for each new problem, comments once a day
while it lasts, and closes it on recovery. Ported from agent-runner's `health tick` (2026-12-16) without its runner
rules or its backups rules (scripts/backup-db.sh rotates its own sets). Its Claude diagnosis is now a Codex one: when a
new problem opens, at most every 6 h, `codex exec` with full access (dev's ChatGPT login) finds what uses the space or
memory, and may run safe cleanup (scripts/vps/health-diagnose.md lists what it must never touch). Its reply can name
processes and paths, and the issues are public, so it is saved privately (STATE_DIR/diagnoses, mode 0600, newest 20)
and the issue only says where; `health.py report` prints it. Every disk issue also gets a `du` and `docker system df` listing.

Config: ~/.config/engineerfamily/health.env (KEY=value lines; variables already set win):
  HEALTH_REPO   owner/name for the issues (default SiddharthEngineer/engineerfamily)
  NTFY_TOPIC    optional ntfy.sh topic: GitHub sends no push for issues your own account opens
  DISK_CLEAN_PCT, DISK_ALERT_PCT, MEM_AVAILABLE_MB, SWAP_USED_MB, LOAD_PER_CPU   threshold overrides
State and log: ~/.local/state/engineerfamily/health.{json,log}. Standard library only. Never touches Docker volumes,
/srv or ~/backups; every file rule deletes only strictly inside its root and never follows a symlink.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Literal

HOME = Path.home()
CONFIG = HOME / ".config/engineerfamily/health.env"
STATE_DIR = Path(os.environ.get("HEALTH_STATE_DIR") or HOME / ".local/state/engineerfamily")
DEFAULTS = {"DISK_CLEAN_PCT": 80.0, "DISK_ALERT_PCT": 90.0, "MEM_AVAILABLE_MB": 400.0, "SWAP_USED_MB": 2048.0,
            "LOAD_PER_CPU": 2.0}
UNITS = {"B": 1, "KB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12, "KIB": 2**10, "MIB": 2**20, "GIB": 2**30}
LABEL = "vps-health"
MARKER = "<!-- engineerfamily-health -->"
ROUTINE_EVERY = timedelta(hours=23)
LOAD_CONFIRM = timedelta(minutes=15)  # load counts only when it was also high on a tick at least this much earlier
RENOTIFY = timedelta(hours=24)
DAY = 86400.0
DIAGNOSE_EVERY = timedelta(hours=6)
KEEP_DIAGNOSES = 20
PROMPT = Path(__file__).resolve().parent / "health-diagnose.md"
DIAGNOSES = STATE_DIR / "diagnoses"  # Codex reports, mode 0600: private, never posted


class HealthError(Exception):
    pass


def now() -> datetime:
    return datetime.now(timezone.utc)


def load_env(path: Path = CONFIG) -> None:
    if path.is_file():
        for line in path.read_text().splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and key and not key.startswith("#"):
                os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def thresholds() -> dict[str, float]:
    out = {}
    for key, default in DEFAULTS.items():
        try:
            out[key] = float(os.environ.get(key) or default)
        except ValueError as exc:
            raise HealthError(f"{key} must be a number") from exc
    return out


def log(entry: dict) -> None:
    """Best effort: a full disk must not stop the tick that reports it."""
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with (STATE_DIR / "health.log").open("a") as f:
            f.write(json.dumps({"time": now().strftime("%Y-%m-%dT%H:%M:%SZ"), **entry}) + "\n")
    except OSError:
        pass


def load_state() -> dict:
    try:
        return json.loads((STATE_DIR / "health.json").read_text())
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_DIR / "health.json.tmp"
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(STATE_DIR / "health.json")


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if abs(n) < 1000 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return str(n)


# --- Metrics

@dataclass
class Metrics:
    disk_pct: float
    disk_free_gb: float
    mem_available_mb: int
    swap_used_mb: int
    load15_per_cpu: float
    build_cache_gb: float | None


@dataclass
class Problem:
    key: str  # disk, disk-critical, memory, swap, load
    summary: str
    cleanable: bool


def parse_size(text: str) -> float:
    """Bytes from Docker's sizes ("4.6GB", "86.02kB", "0B")."""
    m = re.match(r"\s*([\d.]+)\s*([A-Za-z]*)", text)
    return float(m.group(1)) * UNITS.get(m.group(2).upper() or "B", 1) if m else 0.0


def docker_df() -> list[dict] | None:
    try:
        out = subprocess.run(["docker", "system", "df", "--format", "{{json .}}"], capture_output=True, text=True,
                             timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    return [json.loads(line) for line in out.stdout.splitlines() if line.strip()]


def build_cache_bytes() -> float | None:
    rows = docker_df()
    return None if rows is None else sum(parse_size(r.get("Size", "0B")) for r in rows if r.get("Type") == "Build Cache")


def measure() -> Metrics:
    usage = shutil.disk_usage("/")
    mem = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        key, _, rest = line.partition(":")
        if rest.split():
            mem[key] = int(rest.split()[0])
    cache = build_cache_bytes()
    return Metrics(
        disk_pct=round(100 * usage.used / usage.total, 1),
        disk_free_gb=round(usage.free / 1e9, 2),
        mem_available_mb=mem.get("MemAvailable", 0) // 1024,
        swap_used_mb=(mem.get("SwapTotal", 0) - mem.get("SwapFree", 0)) // 1024,
        load15_per_cpu=round(os.getloadavg()[2] / (os.cpu_count() or 1), 2),
        build_cache_gb=None if cache is None else round(cache / 1e9, 2),
    )


def problems(m: Metrics, th: dict) -> list[Problem]:
    found = []
    if m.disk_pct >= th["DISK_CLEAN_PCT"]:
        found.append(Problem("disk", f"disk {m.disk_pct}% used (cleanup at {th['DISK_CLEAN_PCT']:g}%)", True))
    if m.disk_pct >= th["DISK_ALERT_PCT"]:
        found.append(Problem("disk-critical", f"disk {m.disk_pct}% used (alert at {th['DISK_ALERT_PCT']:g}%)", True))
    if m.mem_available_mb < th["MEM_AVAILABLE_MB"]:
        found.append(Problem("memory", f"{m.mem_available_mb} MB available (under {th['MEM_AVAILABLE_MB']:g} MB)", False))
    if m.swap_used_mb > th["SWAP_USED_MB"]:
        found.append(Problem("swap", f"{m.swap_used_mb} MB swap used (over {th['SWAP_USED_MB']:g} MB)", False))
    if m.load15_per_cpu > th["LOAD_PER_CPU"]:
        found.append(Problem("load", f"15-min load {m.load15_per_cpu} per CPU (over {th['LOAD_PER_CPU']:g})", False))
    return found


# --- Cleanup rules. Docker: never volumes, never `system prune` (volumes hold the databases).

@dataclass
class Rule:
    name: str
    tier: Literal["routine", "pressure"]
    estimate: Callable[[], int]  # bytes it would free
    apply: Callable[[], int]  # bytes freed


def docker(*args: str) -> int:
    """Run `docker <args>`; the bytes it reports reclaimed. Raises on failure."""
    out = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=600)
    if out.returncode != 0:
        raise HealthError(f"docker {' '.join(args)}: {(out.stderr or out.stdout).strip()[-200:]}")
    m = re.search(r"Total(?: reclaimed space)?:\s*(\S+)", out.stdout)
    return int(parse_size(m.group(1))) if m else 0


def docker_reclaimable(kind: str) -> int:
    return int(sum(parse_size(r.get("Reclaimable", "0B")) for r in docker_df() or [] if r.get("Type") == kind))


def cache_over(keep: float) -> int:
    return int(max(0.0, (build_cache_bytes() or 0) - keep))


def newest_mtime(path: Path) -> float:
    newest = path.lstat().st_mtime
    if path.is_dir() and not path.is_symlink():
        for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
            for name in dirnames + filenames:
                try:
                    newest = max(newest, os.lstat(os.path.join(dirpath, name)).st_mtime)
                except OSError:
                    pass
    return newest


def size_of(path: Path) -> int:
    if path.is_symlink() or not path.is_dir():
        return path.lstat().st_size
    total = 0
    for dirpath, _, filenames in os.walk(path, followlinks=False):
        for name in filenames:
            try:
                total += os.lstat(os.path.join(dirpath, name)).st_size
            except OSError:
                pass
    return total


def inside(root: Path, path: Path) -> bool:
    real_root, real = os.path.realpath(root), os.path.realpath(path)
    return real != real_root and real.startswith(real_root.rstrip(os.sep) + os.sep)


def delete_under(root: Path, paths: list[Path], dry_run: bool) -> int:
    freed = 0
    for path in paths:
        if path.is_symlink() or not inside(root, path):
            log({"rule": "refused", "path": str(path), "root": str(root), "dry_run": dry_run})
            continue
        try:
            size = size_of(path)
            if not dry_run:
                shutil.rmtree(path) if path.is_dir() else path.unlink()
        except OSError as exc:
            log({"rule": "error", "path": str(path), "error": str(exc), "dry_run": dry_run})
            continue
        freed += size
    return freed


def tmp_targets(tmp: Path = Path("/tmp"), days: float = 3) -> list[Path]:
    """Top-level /tmp entries this user owns that nobody touched for `days`. `claude-*` holds live sessions' scratch."""
    uid, cutoff, paths = os.getuid(), time.time() - days * DAY, []
    for entry in sorted(tmp.iterdir()) if tmp.is_dir() else []:
        try:
            if entry.name.startswith("claude-") or entry.is_symlink() or entry.lstat().st_uid != uid:
                continue
            if newest_mtime(entry) < cutoff:
                paths.append(entry)
        except OSError:
            continue
    return paths


def playwright_old_builds(cache: Path = HOME / ".cache/ms-playwright") -> list[Path]:
    """All but the highest-numbered `<browser>-<build>` dir of each browser."""
    newest: dict[str, tuple[int, Path]] = {}
    old = []
    for d in sorted(cache.iterdir()) if cache.is_dir() else []:
        m = re.fullmatch(r"(.+)-(\d+)", d.name)
        if not m or not d.is_dir() or d.is_symlink():
            continue
        prefix, build = m.group(1), int(m.group(2))
        if prefix not in newest:
            newest[prefix] = (build, d)
        elif build > newest[prefix][0]:
            old.append(newest[prefix][1])
            newest[prefix] = (build, d)
        else:
            old.append(d)
    return old


def files_rule(name: str, tier: str, root: Path, targets: Callable[[], list[Path]]) -> Rule:
    return Rule(name, tier, lambda: delete_under(root, targets(), True), lambda: delete_under(root, targets(), False))


def tool_rule(name: str, argv: list[str], cache: Path) -> Rule:
    """A tool's own cache cleanup; freed bytes are the cache dir's shrinkage. The estimate is the whole cache."""

    def apply() -> int:
        if shutil.which(argv[0]) is None:
            return 0
        before = size_of(cache) if cache.is_dir() else 0
        out = subprocess.run(argv, capture_output=True, text=True, timeout=600)
        if out.returncode != 0:
            raise HealthError(f"{' '.join(argv)}: {(out.stderr or out.stdout).strip()[-200:]}")
        return max(0, before - (size_of(cache) if cache.is_dir() else 0))

    return Rule(name, "pressure", lambda: size_of(cache) if cache.is_dir() else 0, apply)


def all_rules() -> list[Rule]:
    """Routine rules, then pressure rules cheapest-to-lose first."""
    return [
        Rule("docker build cache over 3GB", "routine", lambda: cache_over(3e9),
             lambda: docker("builder", "prune", "-f", "--keep-storage", "3GB")),
        Rule("docker containers exited over 24h", "routine", lambda: docker_reclaimable("Containers"),
             lambda: docker("container", "prune", "-f", "--filter", "until=24h")),
        files_rule("/tmp entries untouched 3d", "routine", Path("/tmp"), tmp_targets),
        Rule("docker build cache (all)", "pressure", lambda: cache_over(0), lambda: docker("builder", "prune", "-af")),
        Rule("docker images unused 7d", "pressure", lambda: docker_reclaimable("Images"),
             lambda: docker("image", "prune", "-af", "--filter", "until=168h")),
        tool_rule("uv cache prune", ["uv", "cache", "prune"], HOME / ".cache/uv"),
        tool_rule("pip cache purge", ["pip", "cache", "purge"], HOME / ".cache/pip"),
        files_rule("old Playwright builds", "pressure", HOME / ".cache/ms-playwright", playwright_old_builds),
    ]


def run_rule(rule: Rule, dry_run: bool) -> dict:
    result = {"rule": rule.name, "tier": rule.tier, "dry_run": dry_run}
    try:
        result["freed_bytes"] = rule.estimate() if dry_run else rule.apply()
    except (HealthError, OSError, subprocess.SubprocessError) as exc:
        result["freed_bytes"] = 0
        result["error"] = str(exc)
    log(result)
    return result


def clean(dry_run: bool = False, force_pressure: bool = False) -> list[dict]:
    rules, th, state, results = all_rules(), thresholds(), load_state(), []
    last = state.get("routine_at")
    if dry_run or last is None or now() - datetime.fromisoformat(last) > ROUTINE_EVERY:
        results += [run_rule(r, dry_run) for r in rules if r.tier == "routine"]
        if not dry_run:
            state["routine_at"] = now().isoformat()
            save_state(state)
    for rule in (r for r in rules if r.tier == "pressure"):
        if not force_pressure and measure().disk_pct < th["DISK_CLEAN_PCT"]:
            break
        results.append(run_rule(rule, dry_run))
    return results


# --- Claude desktop sessions: each open one keeps a ccd-cli process (~200-300 MB) until it is archived in the app.
# Only the app can archive, so this only reports; it never signals a process.

ACTIVE_CPU = 0.02  # CPU-seconds per second between ticks; idle is about 0.007


@dataclass
class Session:
    pid: int
    rss_mb: int
    cpu_s: float
    session_id: str | None


def claude_sessions() -> list[Session]:
    prefix = str(HOME / ".claude/remote/ccd-cli") + "/"
    hz = os.sysconf("SC_CLK_TCK")
    found = []
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            argv = (d / "cmdline").read_bytes().split(b"\0")
            if not argv[0].decode(errors="replace").startswith(prefix):
                continue
            fields = (d / "stat").read_text().rsplit(")", 1)[1].split()
            rss_kb = next((int(line.split()[1]) for line in (d / "status").read_text().splitlines()
                           if line.startswith("VmRSS:")), 0)
        except (OSError, IndexError, ValueError):
            continue
        resume = next((a.decode()[len("--resume="):] for a in argv if a.startswith(b"--resume=")), None)
        found.append(Session(int(d.name), rss_kb // 1024, (int(fields[11]) + int(fields[12])) / hz, resume))
    return found


def track_sessions(sessions: list[Session], state: dict, at: datetime) -> None:
    old, new = state.get("sessions", {}), {}
    for s in sessions:
        prev, active_at = old.get(str(s.pid)), at.isoformat()
        if prev and s.cpu_s >= prev["cpu"]:
            elapsed = (at - datetime.fromisoformat(prev["at"])).total_seconds()
            if elapsed > 0 and (s.cpu_s - prev["cpu"]) / elapsed < ACTIVE_CPU:
                active_at = prev["active_at"]
        new[str(s.pid)] = {"cpu": s.cpu_s, "at": at.isoformat(), "active_at": active_at}
    state["sessions"] = new


def sessions_report(sessions: list[Session], state: dict, at: datetime) -> str:
    if not sessions:
        return ""
    tracked = state.get("sessions", {})

    def idle(s: Session) -> timedelta:
        entry = tracked.get(str(s.pid))
        return at - datetime.fromisoformat(entry["active_at"]) if entry else timedelta(0)

    def label(d: timedelta) -> str:
        h = d.total_seconds() / 3600
        return "active" if h < 0.25 else f"idle {h:.0f} h" if h >= 1 else f"idle {h * 60:.0f} min"

    rows = sorted(sessions, key=idle, reverse=True)
    lines = [f"**Claude sessions** ({len(rows)} open, {sum(s.rss_mb for s in rows)} MB). Each keeps its memory until you "
             "archive it in the desktop app."]
    lines += [f"- pid {s.pid}: {s.rss_mb} MB, {label(idle(s))}"
              + (f", session `{s.session_id[:8]}`" if s.session_id else ", new session") for s in rows]
    return "\n".join(lines)


# --- Notices

def biggest() -> str:
    """The largest directories under $HOME and Docker's usage: what the old Claude diagnosis looked at, without Claude."""
    parts = []
    try:
        du = subprocess.run(["du", "-xh", "--max-depth=2", str(HOME)], capture_output=True, text=True, timeout=120)
        rows = sorted((r.split("\t", 1) for r in du.stdout.splitlines() if "\t" in r),
                      key=lambda r: parse_size(r[0] + "B" if r[0][-1:].isalpha() else r[0]), reverse=True)[:10]
        parts += ["**Largest under ~** (`du -xh --max-depth=2`)", "```"] + [f"{s}\t{p}" for s, p in rows] + ["```"]
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        df = subprocess.run(["docker", "system", "df"], capture_output=True, text=True, timeout=30)
        if df.returncode == 0:
            parts += ["**Docker**", "```", df.stdout.strip(), "```"]
    except (OSError, subprocess.SubprocessError):
        pass
    return "\n".join(parts)


def diagnosis_skip(state: dict, force: bool = False) -> str | None:
    """Why the Codex diagnosis can't run now, or None if it can."""
    if shutil.which("codex") is None:
        return "codex is not installed"
    last = state.get("last_diagnosis")
    if not force and last and now() - datetime.fromisoformat(last) < DIAGNOSE_EVERY:
        return "last diagnosis under 6 h ago"
    return None


def diagnose(found: list[Problem], m: Metrics, cleaned: list[dict], state: dict, force: bool = False) -> Path | None:
    """Codex with full access: what uses the space or memory, and any safe cleanup it ran. Its reply is saved privately
    under DIAGNOSES (it can name processes, their arguments and paths, and the issues are public); returns that file,
    or None when skipped or failed."""
    why = diagnosis_skip(state, force)
    if why:
        log({"rule": "diagnosis-skipped", "why": why})
        return None
    state["last_diagnosis"] = now().isoformat()
    try:
        # Saved before Codex starts (callers hold health.lock): if systemd kills the tick mid-diagnosis, the 6 h
        # spacing still holds, so a new problem can't start another full-access run straight away.
        save_state(state)
    except OSError as exc:
        log({"rule": "diagnosis-skipped", "why": f"could not save its spacing ({type(exc).__name__})"})
        return None
    prompt = PROMPT.read_text().format(
        problems="\n".join(f"- {p.key}: {p.summary}" for p in found) or "- none",
        metrics=json.dumps(asdict(m)),
        cleaned="\n".join(f"- {r['rule']}: freed {human(r['freed_bytes'])}" for r in cleaned) or "- none",
    )
    DIAGNOSES.mkdir(mode=0o700, parents=True, exist_ok=True)
    for stale in DIAGNOSES.glob("*.md.partial"):  # left by a run that was killed mid-diagnosis
        stale.unlink(missing_ok=True)
    answer = DIAGNOSES / f"{now().strftime('%Y%m%dT%H%M%SZ')}.md"
    # Codex writes a .partial that `report` never reads; only a good, nonempty reply is renamed to .md, so a killed
    # or failed run never hides the last good report.
    partial = answer.with_name(answer.name + ".partial")
    partial.touch(mode=0o600)
    argv = ["timeout", "15m", "codex", "exec", "--sandbox", "danger-full-access", "--skip-git-repo-check",
            "--ephemeral", "--cd", str(HOME), "--output-last-message", str(partial), "-"]
    try:
        out = subprocess.run(argv, input=prompt, capture_output=True, text=True, timeout=960)
        ok = out.returncode == 0 and partial.read_text().strip() != ""
        # Never Codex's own output: it can hold process arguments and command output, and health.log isn't private.
        error = "" if ok else f"codex exit {out.returncode}" + (", empty reply" if out.returncode == 0 else "")
    except (OSError, subprocess.SubprocessError) as exc:
        ok, error = False, type(exc).__name__
    if not ok:
        partial.unlink(missing_ok=True)
        log({"rule": "diagnosis-failed", "error": error})
        return None
    os.chmod(partial, 0o600)
    os.replace(partial, answer)
    for old in sorted(DIAGNOSES.glob("*.md"))[:-KEEP_DIAGNOSES]:
        old.unlink(missing_ok=True)
    log({"rule": "diagnosis", "file": str(answer)})
    return answer


def diagnosis_note(found: list[Problem], m: Metrics, cleaned: list[dict], state: dict) -> str:
    """A comment saying where Codex's private report is, or "". Best effort: it runs only after the issues are open
    and saved (a 15-minute Codex run must never cost the alert), and on a full disk it can't even save its report."""
    try:
        saved = diagnose(found, m, cleaned, state)
    except Exception as exc:  # noqa: BLE001 - never let the diagnosis stop the alert
        log({"rule": "diagnosis-failed", "error": f"{type(exc).__name__}: {exc}"[:300]})
        saved = None
    if not saved:
        return ""
    return (f"**Codex looked into it** (full access: it may have run safe cleanup). Its report stays on the VPS, since "
            f"it can name processes and paths: `python3 {Path(__file__).resolve()} report` (`{saved.name}`).\n\n"
            f"{MARKER}")


def locked():
    """health.lock held exclusively, or None when a tick or diagnosis already holds it. Close the file to release."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    lock = open(STATE_DIR / "health.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        return None
    return lock


def report(m: Metrics, cleaned: list[dict], extra: str = "") -> str:
    lines = ["**Metrics**", "```", json.dumps(asdict(m), indent=2), "```"]
    if cleaned:
        lines += ["", "**Cleanup this tick**"]
        lines += [f"- {r['rule']}: freed {human(r['freed_bytes'])}" + (f" (error: {r['error']})" if "error" in r else "")
                  for r in cleaned]
    if extra:
        lines += ["", extra]
    return "\n".join(lines) + f"\n\n{MARKER}"


def gh(*args: str) -> str | None:
    repo = os.environ.get("HEALTH_REPO") or "SiddharthEngineer/engineerfamily"
    try:
        out = subprocess.run(["gh", *args, "--repo", repo], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        log({"rule": "notice-failed", "args": args[:2], "error": str(exc)[:300]})
        return None
    if out.returncode != 0:
        log({"rule": "notice-failed", "args": args[:2], "error": (out.stderr or out.stdout).strip()[-300:]})
        return None
    return out.stdout.strip()


def push(title: str, url: str) -> None:
    topic = os.environ.get("NTFY_TOPIC")
    if topic:
        req = urllib.request.Request(f"https://ntfy.sh/{topic}", data=title.encode(),
                                     headers={"Click": url, "Title": "engineerfamily VPS"})
        try:
            urllib.request.urlopen(req, timeout=15)
        except OSError as exc:  # a missed push never fails the tick
            log({"rule": "push-failed", "error": str(exc)[:200]})


def notify_new(p: Problem, m: Metrics, cleaned: list[dict], extra: str) -> int | None:
    title = f"[vps] {p.summary}" + (" after cleanup" if p.cleanable else "")
    gh("label", "create", LABEL, "--color", "B60205", "--description", "VPS health notice (scripts/vps/health.py)",
       "--force")
    url = gh("issue", "create", "--title", title, "--body", report(m, cleaned, extra), "--label", LABEL)
    if not url:
        return None
    push(title, url)
    try:
        return int(url.rstrip("/").rsplit("/", 1)[1])
    except ValueError:
        return None


def tick() -> int:
    lock = locked()
    if lock is None:
        return 0  # the previous tick, or a diagnosis, is still running
    try:
        th = thresholds()
        cleaned = clean()
        m, state, at = measure(), load_state(), now()  # state after clean(), which records routine_at
        found = problems(m, th)
        if any(p.key == "load" for p in found):
            since = state.setdefault("load_since", at.isoformat())
            if at - datetime.fromisoformat(since) < LOAD_CONFIRM:
                found = [p for p in found if p.key != "load"]
        else:
            state.pop("load_since", None)
        sessions = claude_sessions()
        track_sessions(sessions, state, at)
        listing = sessions_report(sessions, state, at)
        open_ = state.setdefault("open", {})
        new = [p for p in found if p.key not in open_]
        disk = biggest() if any(p.cleanable for p in new) else ""
        opened: list[int] = []
        for p in found:
            entry = open_.get(p.key)
            extra = listing if p.key in ("memory", "swap") else disk if p.cleanable else ""
            if entry is None:
                issue = notify_new(p, m, cleaned, extra)
                if issue is not None:
                    open_[p.key] = {"since": at.isoformat(), "issue": issue, "last_notified": at.isoformat()}
                    opened.append(issue)
            elif at - datetime.fromisoformat(entry["last_notified"]) >= RENOTIFY:
                body = f"Still open: {p.summary} (since {entry['since']}).\n\n{report(m, cleaned, extra)}"
                if gh("issue", "comment", str(entry["issue"]), "--body", body) is not None:
                    entry["last_notified"] = at.isoformat()
        for key in [k for k in open_ if k not in {p.key for p in found}]:
            body = f"Recovered: `{key}` is back under its threshold.\n\n{report(m, [])}"
            if gh("issue", "close", str(open_[key]["issue"]), "--comment", body) is not None:
                del open_[key]
        save_state(state)
        # Only now the slow part: every alert is already open and saved, whatever happens to the diagnosis.
        note = diagnosis_note(new, m, cleaned, state) if new else ""
        for issue in opened if note else []:
            gh("issue", "comment", str(issue), "--body", note)
        if new:
            save_state(state)  # its 6 h spacing
        return 0
    finally:
        lock.close()


def main(argv: list[str]) -> int:
    load_env()
    try:
        if argv == ["check"]:
            m = measure()
            found = problems(m, thresholds())
            print(json.dumps({"metrics": asdict(m), "problems": [asdict(p) for p in found]}, indent=2))
            return 1 if found else 0
        if argv[:1] == ["clean"] and set(argv[1:]) <= {"--dry-run", "--pressure"}:
            dry = "--dry-run" in argv
            results = clean(dry_run=dry, force_pressure="--pressure" in argv)
            if not results:
                print("nothing due (routine ran in the last 23 h; disk under the cleanup threshold)")
            for r in results:
                print(f"{r['tier']:8}  {r['rule']}: {'would free' if dry else 'freed'} {human(r['freed_bytes'])}"
                      + (f"  (error: {r['error']})" if "error" in r else ""))
            return 1 if any("error" in r for r in results) else 0
        if argv == ["tick"]:
            return tick()
        if argv[:1] == ["diagnose"] and set(argv[1:]) <= {"--force"}:
            lock = locked()
            if lock is None:
                print("a tick or diagnosis is running; try again shortly", file=sys.stderr)
                return 1
            try:
                m, state = measure(), load_state()
                saved = diagnose(problems(m, thresholds()), m, [], state, force="--force" in argv)
                save_state(state)
            finally:
                lock.close()
            print(saved.read_text() if saved else "skipped or failed (see health.log)")
            return 0 if saved else 1
        if argv == ["report"]:
            found = sorted(DIAGNOSES.glob("*.md"))
            print(f"{found[-1]}\n\n{found[-1].read_text()}" if found else "no Codex diagnosis saved yet")
            return 0
        if argv == ["sessions"]:
            print(sessions_report(claude_sessions(), load_state(), now()) or "no Claude sessions open")
            return 0
    except HealthError as exc:
        print(exc, file=sys.stderr)
        return 2
    print("usage: health.py check | clean [--dry-run] [--pressure] | tick | diagnose [--force] | report | sessions",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
