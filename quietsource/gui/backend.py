"""Python side of the desktop app, exposed to the window's JavaScript.

The window never talks to the network. Research runs in a separate process
(the same command-line program, so the same sandbox and checks apply), and
the vault key reaches it through a private pipe, never a file or variable.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

from .. import privacy, resources, searxng
from ..presets import DEPTHS
from ..search_options import SYNTAX_HELP
from ..vault import DEFAULT_DIR, Vault, VaultError
from .render import render_report

ROOT = Path(__file__).resolve().parents[2]
from ..paths import amnesic_warning, data_root, is_tails

# On Tails, ~/.config is wiped at shutdown, so keep preferences with the data.
PREFS = (data_root() / "ui.json" if is_tails() else
         Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "quietsource" / "ui.json")
DEFAULT_PREFS = {"theme": "dark", "text_size": 17, "autolock_minutes": 15}
AUTOLOCK_CHOICES = (0, 5, 10, 15, 30, 60, 120)  # minutes; 0 = never

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
INFO = re.compile(r"^INFO:\s+\[\d\d:\d\d:\d\d\]\s*")
SAVED = re.compile(r"Saved \(encrypted\) as run ([0-9a-f]+)")
SHOW_PREFIXES = ("Starting network sandbox", "PDF files from the web", "Recovered ", "Saved (encrypted)", "Stopped:",
                 "WARNING", "Privacy level:", "Model:", "Creating an encrypted vault",
                 "Checking ", "Checked ", "Claim check:", "Looking for leads", "Leads:",
                 "Trimmed research material", "Note: ", "  read:", "  still blocked",
                 "Re-checking", "Done:", "None of the blocked", "Nothing to retry",
                 "Started private SearXNG", "Retrying WITHOUT Tor")


def _friendly(line: str) -> str | None:
    """Turn engine output into progress lines worth showing; drop the rest."""
    line = ANSI.sub("", line).rstrip()
    if not line.strip():
        return None
    if INFO.match(line):
        return INFO.sub("", line)
    if line.startswith(SHOW_PREFIXES) or re.match(r"^\S+ search failed after", line):
        return line
    if line.startswith("🔍 Running research for"):
        return line
    return None


class Job:
    def __init__(self, proc: subprocess.Popen, run_id: str | None = None):
        self.proc = proc
        self.lines: list[str] = []
        self.run_id: str | None = run_id
        self.started = time.time()
        self.cancelled = False
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for raw in self.proc.stdout:
            text = _friendly(raw)
            if text:
                self.lines.append(text)
                if m := SAVED.search(text):
                    self.run_id = m.group(1)
        self.proc.wait()

    @property
    def state(self) -> str:
        if self.proc.poll() is None:
            return "running"
        if self.cancelled:
            return "cancelled"
        return "done" if self.proc.returncode == 0 and self.run_id else "failed"


class Api:
    def __init__(self, vault_dir: Path = DEFAULT_DIR):
        self._vault = Vault(vault_dir)
        self._jobs: dict[str, Job] = {}
        self._window = None
        self._last_active = time.time()
        self.locked_reason: str | None = None
        threading.Thread(target=self._idle_watch, daemon=True, name="autolock").start()

    # --------------------------------------------------------- auto-lock
    def _idle_watch(self):
        while True:
            time.sleep(10)
            self._check_idle(time.time())

    def _check_idle(self, now: float) -> bool:
        """Lock if the vault is unlocked and nobody has used the app for the
        chosen time. Returns True if it locked."""
        minutes = self.get_prefs().get("autolock_minutes", 15)
        if self._vault._key is None or not minutes or now - self._last_active < minutes * 60:
            return False
        self._vault._key = None
        self.locked_reason = f"Locked after {minutes} minutes without activity."
        return True

    def touch(self) -> dict:
        """The window reports real use (keys, mouse) at most every few seconds."""
        self._last_active = time.time()
        return {"ok": True}

    def lock_state(self) -> dict:
        return {"unlocked": self._vault._key is not None, "reason": self.locked_reason}

    def _bind(self, window):
        self._window = window

    # ------------------------------------------------------------ prefs
    def get_prefs(self) -> dict:
        try:
            return {**DEFAULT_PREFS, **json.loads(PREFS.read_text())}
        except (OSError, ValueError):
            return dict(DEFAULT_PREFS)

    def set_prefs(self, prefs: dict) -> dict:
        merged = {**self.get_prefs(), **{k: prefs[k] for k in DEFAULT_PREFS if k in prefs}}
        try:
            if int(merged["autolock_minutes"]) not in AUTOLOCK_CHOICES:
                raise ValueError
            merged["autolock_minutes"] = int(merged["autolock_minutes"])
        except (TypeError, ValueError):
            merged["autolock_minutes"] = DEFAULT_PREFS["autolock_minutes"]
        PREFS.parent.mkdir(parents=True, exist_ok=True)
        PREFS.write_text(json.dumps(merged))
        return merged

    # ------------------------------------------------------------ speed
    def _note_speed(self) -> str | None:
        """Remember whether the model runs on a graphics card or the CPU.

        Ollama only reports this while a model is loaded, so the last answer
        is kept for the time estimates on the form."""
        speed = resources.ai_speed("http://127.0.0.1:11434", tails=is_tails())
        prefs = self.get_prefs()
        if speed and prefs.get("ai_speed") != speed:
            prefs["ai_speed"] = speed
            try:
                PREFS.parent.mkdir(parents=True, exist_ok=True)
                PREFS.write_text(json.dumps(prefs))
            except OSError:
                pass
        return speed or prefs.get("ai_speed")

    # ----------------------------------------------------------- status
    def status(self) -> dict:
        def port_open(port):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    return True
            except OSError:
                return False

        models = []
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                    "http://127.0.0.1:11434/api/tags", timeout=2) as r:
                # Cloud models would send research to ollama.com: never offered.
                models = sorted(m["name"] for m in json.load(r).get("models", [])
                                if not privacy.is_cloud_model(m))
        except OSError:
            pass
        return {
            "tor": port_open(9050),
            "ollama": bool(models),
            "models": [m for m in models if "embed" not in m],
            "tails": privacy.is_tails(),
            "private_search": searxng.installed(),
            "amnesic_warning": amnesic_warning(),
            "vault_exists": self._vault.exists(),
            "unlocked": self._vault._key is not None,
            "depths": {k: d.description for k, d in DEPTHS.items()},
            "syntax_help": SYNTAX_HELP.strip("\n"),
            "ai_speed": self._note_speed(),
        }

    # ------------------------------------------------------------ vault
    def create_vault(self, passphrase: str) -> dict:
        try:
            self._vault.create(passphrase)
            self._last_active, self.locked_reason = time.time(), None
            return {"ok": True}
        except VaultError as exc:
            return {"ok": False, "error": str(exc)}

    def unlock(self, passphrase: str) -> dict:
        try:
            self._vault.unlock(passphrase)
            self._last_active, self.locked_reason = time.time(), None
            return {"ok": True}
        except VaultError as exc:
            return {"ok": False, "error": str(exc)}

    def lock(self) -> dict:
        self._vault._key = None
        self.locked_reason = None
        return {"ok": True}

    def list_runs(self) -> list[dict]:
        out = []
        for run_id, m in self._vault.list():
            out.append({"id": run_id, "question": m.get("question", ""),
                        "started": m.get("started", ""), "depth": m.get("depth", "")})
        return list(reversed(out))

    def get_run(self, run_id: str) -> dict:
        try:
            rec = self._vault.load(run_id)
        except VaultError as exc:
            return {"ok": False, "error": str(exc)}
        from ..evidence.export import source_types
        from ..evidence.quality import FLAG_LABELS, LABELS

        claims = rec.get("claims") or []
        statuses = {c["cid"]: ("filler" if c.get("filler") else c["status"]) for c in claims}
        return {"ok": True, "id": run_id, "manifest": rec.get("manifest", {}),
                "report_html": render_report(rec.get("report", ""), statuses),
                "access": rec.get("access", []),
                "search_failures": rec.get("search_failures", []),
                "sources": (source_types(rec["sources"]) if rec.get("sources")  # flags for old runs too
                            else rec.get("source_types") or []),
                "type_labels": LABELS,
                "flag_labels": FLAG_LABELS,
                "claims": claims,
                "claims_summary": rec.get("manifest", {}).get("claims_summary"),
                "leads": (rec.get("leads") or {}).get("leads", []),
                "leads_posts": (rec.get("leads") or {}).get("posts_read", 0),
                "has_leads": rec.get("leads") is not None,
                "trail": rec.get("trail", [])}

    def delete_run(self, run_id: str) -> dict:
        try:
            self._vault.delete(run_id)
            return {"ok": True}
        except VaultError as exc:
            return {"ok": False, "error": str(exc)}

    def export_run(self, run_id: str) -> dict:
        import webview
        folders = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        if not folders:
            return {"ok": False, "error": "cancelled"}
        from ..cli import write_export

        rec = self._vault.load(run_id)
        folder = Path(folders[0]) / f"research-{run_id}"
        folder.mkdir(exist_ok=True, mode=0o700)
        write_export(rec, folder)
        for f in folder.iterdir():
            os.chmod(f, 0o600)
        return {"ok": True, "folder": str(folder)}

    def pick_docs_folder(self) -> str | None:
        import webview
        folders = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        return folders[0] if folders else None

    # --------------------------------------------------------- research
    def start_research(self, p: dict) -> dict:
        if self._vault._key is None:
            return {"ok": False, "error": "Unlock your vault first."}
        question = (p.get("question") or "").strip()
        if not question:
            return {"ok": False, "error": "Type a question to research."}
        argv = [sys.executable, "-m", "quietsource", "research", question,
                "--depth", p.get("depth", "standard"),
                "--level", p.get("level", "maximum")]
        if p.get("search") and p["search"] != "web":
            argv += ["--search", p["search"]]
        if p.get("model"):
            argv += ["--model", f"ollama:{p['model']}"]
        for t in p.get("terms") or []:
            argv += ["--terms", t]
        if p.get("since"):
            argv += ["--since", p["since"]]
        if p.get("date_from"):
            argv += ["--from", p["date_from"]]
        if p.get("date_to"):
            argv += ["--to", p["date_to"]]
        if p.get("docs"):
            argv += ["--docs", p["docs"]]
        if p.get("check") is False:
            argv += ["--no-check"]
        elif p.get("corroborate"):
            argv += ["--corroborate"]
        if p.get("read_pdfs") is True:
            argv += ["--read-pdfs"]
        for n in p.get("notes") or []:
            if str(n).strip():
                argv += ["--note", str(n).strip()]
        if p.get("leads") is True:
            argv += ["--leads"]
        elif p.get("leads") is False:
            argv += ["--no-leads"]
        if self._vault.root != DEFAULT_DIR:
            argv[3:3] = ["--vault", str(self._vault.root)]
        if not p.get("ignore_memory"):
            from ..resources import memory_warning
            warn = memory_warning(f"ollama:{p.get('model') or 'qwen3:8b'}", "http://127.0.0.1:11434")
            if warn:
                return {"ok": False, "memory_warning": warn}

        return self._spawn(argv)

    def clarify(self, p: dict) -> dict:
        """Suggestions for a sharper question, from the local model only."""
        question = (p.get("question") or "").strip()
        if not question:
            return {"ok": False, "error": "Type a question first."}
        from .. import clarify
        from ..evidence.checker import Judge
        model = f"ollama:{p.get('model') or 'qwen3:8b'}"
        try:
            local, cloud = privacy.ollama_models("http://127.0.0.1:11434")
            privacy.require_local_model(model, local, cloud)
        except (OSError, privacy.PrivacyError) as exc:
            return {"ok": False, "error": str(exc)}
        try:
            s = clarify.suggest(question, Judge(model, "http://127.0.0.1:11434", 8192))
        except Exception as exc:  # noqa: BLE001 - shown to the user
            return {"ok": False, "error": f"The local model couldn't make suggestions: {exc}"[:300]}
        return {"ok": True, **s}

    def retry_blocked(self, run_id: str) -> dict:
        """Fetch a run's Tor-blocked sources without Tor. The window asks the
        user to confirm first; this only runs after that."""
        if self._vault._key is None:
            return {"ok": False, "error": "Unlock your vault first."}
        argv = [sys.executable, "-m", "quietsource"]
        if self._vault.root != DEFAULT_DIR:
            argv += ["--vault", str(self._vault.root)]
        argv += ["retry-blocked", run_id, "--yes"]
        return self._spawn(argv, run_id)

    def _spawn(self, argv: list[str], run_id: str | None = None) -> dict:
        r, w = os.pipe()
        os.write(w, self._vault.key)
        os.close(w)
        env = os.environ.copy()
        env["QS_KEY_FD"] = str(r)
        env["PYTHONUNBUFFERED"] = "1"
        env.pop("QS_VAULT_PASSPHRASE", None)
        proc = subprocess.Popen(argv, cwd=ROOT, env=env, pass_fds=(r,), text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, start_new_session=True)
        os.close(r)
        job_id = secrets.token_hex(4)
        self._jobs[job_id] = Job(proc, run_id)
        return {"ok": True, "job": job_id}

    def poll(self, job_id: str, since: int = 0) -> dict:
        job = self._jobs.get(job_id)
        if not job:
            return {"ok": False, "error": "No such job"}
        if time.time() - getattr(job, "speed_checked", 0) > 30:
            job.speed_checked = time.time()  # model is loaded mid-run: learn the speed
            self._note_speed()
        return {"ok": True, "state": job.state, "lines": job.lines[since:],
                "next": len(job.lines), "run_id": job.run_id,
                "elapsed": int(time.time() - job.started)}

    def cancel(self, job_id: str) -> dict:
        job = self._jobs.get(job_id)
        if job and job.proc.poll() is None:
            job.cancelled = True
            os.killpg(job.proc.pid, 15)
        return {"ok": True}

    def shutdown(self):
        for job in self._jobs.values():
            if job.proc.poll() is None:
                os.killpg(job.proc.pid, 15)
        self._vault._key = None
