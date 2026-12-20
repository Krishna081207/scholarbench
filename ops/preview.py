"""Keep the existing Windows ScholarBench preview running in a signed-in session."""

import json
import logging
import os
import re
import socket
import subprocess
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
TARGET = ROOT / "rust-api/target"
PREVIEW = TARGET / "scholarbench-preview"
DATA = Path(os.environ.get("LOCALAPPDATA", ".")) / "ScholarBench"
PYTHON = ROOT / ".venv/Scripts/python.exe"
SITE = "scholarbench-iota.vercel.app"
GATEWAY = "http://127.0.0.1:8091"
USAGE = "/python/research/usage"
TUNNEL = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def services(config, secret):
    rust = "http://127.0.0.1:8081"
    qdrant = "http://127.0.0.1:6333"
    ollama = "http://127.0.0.1:11434"
    models = dict(OLLAMA_URL=ollama, CHAT_MODEL="qwen2.5:0.5b", EMBED_MODEL="nomic-embed-text")
    yield "qdrant", [TARGET / "scholarbench-qdrant/qdrant.exe", "--disable-telemetry"], DATA, dict(
        QDRANT__SERVICE__HOST="127.0.0.1", QDRANT__SERVICE__HTTP_PORT="6333",
        QDRANT__SERVICE__GRPC_PORT="6334", QDRANT__TELEMETRY_DISABLED="true",
        QDRANT__STORAGE__STORAGE_PATH=str(DATA / "qdrant"),
        QDRANT__STORAGE__SNAPSHOTS_PATH=str(DATA / "snapshots"),
    ), qdrant + "/healthz", 200
    yield "ollama", [config["ollama"], "serve"], ROOT, dict(
        OLLAMA_HOST="127.0.0.1:11434", OLLAMA_NO_CLOUD="1",
    ), ollama + "/api/tags", 200
    yield "rust", [TARGET / "release/rag-ingest-api.exe"], ROOT, dict(
        **models, BIND_ADDR="127.0.0.1:8081", SCHOLARBENCH_WARMUP="1",
        QDRANT_URL=qdrant, QDRANT_COLLECTION="scholarbench_preview",
    ), rust + "/health", 200
    uvicorn = [PYTHON, "-m", "uvicorn", "--no-access-log", "--host", "127.0.0.1", "--port"]
    yield "python", [*uvicorn, "8001", "rag_eval.api:app"], ROOT, dict(
        **models, RUST_API_URL=rust, SCHOLARBENCH_DB=str(PREVIEW / "library.sqlite3"),
    ), "http://127.0.0.1:8001/health", 200
    yield "gateway", [*uvicorn, "8091", "gateway:app"], ROOT / "ops", dict(
        SCHOLARBENCH_PREVIEW_SECRET=secret,
    ), GATEWAY + USAGE, 401


def start(name, command, cwd, env, log):
    with log.open("ab") as output:
        child = subprocess.Popen(command, cwd=cwd, env={**os.environ, **env},
                                 stdin=subprocess.DEVNULL, stdout=output,
                                 stderr=subprocess.STDOUT, creationflags=HIDDEN)
    logging.info("Started %s (PID %d)", name, child.pid)
    return child


def ready(client, url, expected):
    try:
        return client.get(url, timeout=4).status_code == expected
    except httpx.HTTPError:
        return False


def ensure_service(client, run, name, command, cwd, env, url, expected):
    if ready(client, url, expected):
        return
    # Leave occupied ports alone, including an existing service still starting up.
    with socket.socket() as sock:
        sock.settimeout(2)
        if sock.connect_ex(("127.0.0.1", httpx.URL(url).port)) == 0:
            raise RuntimeError(f"{name} port busy or service unhealthy")
    child = start(name, command, cwd, env, run / f"{name}.log")
    for _ in range(90):
        if child.poll() is not None:
            break
        if ready(client, url, expected):
            logging.info("Ready %s", name)
            return
        time.sleep(1)
    raise RuntimeError(f"{name} failed startup")


def confirm_tunnel(client, url, secret):
    if not TUNNEL.fullmatch(url) or client.get(url + USAGE).status_code != 401:
        raise RuntimeError("Tunnel did not reject anonymous access")
    response = client.get(url + USAGE, headers={"CF-Access-Client-Secret": secret})
    if response.status_code != 200 or "scholar_session" not in response.cookies:
        raise RuntimeError("Guest session check failed")


def vercel(config, *args):
    # Read-only requests can be retried without repeating a deployment.
    read = args[0] == "api"
    for _ in range(3 if read else 1):
        try:
            result = subprocess.run(
                [config["vercel"], *args, "--scope", config["team"]],
                cwd=FRONTEND, capture_output=True, stdin=subprocess.DEVNULL,
                timeout=20 if read else 420, creationflags=HIDDEN,
                env={**os.environ, "VERCEL_TELEMETRY_DISABLED": "1", "CI": "1"},
            )
        except subprocess.TimeoutExpired:
            continue
        if result.returncode == 0:
            return result.stdout
    raise RuntimeError(f"Vercel {args[0]} failed. Check network and CLI login")


def production_source(project, deployment, project_id):
    current = project["targets"]["production"]
    if not (project_id and project["id"] == deployment["projectId"] == project_id
            and project["name"] == "scholarbench"
            and project["ssoProtection"]["deploymentType"] == "all"
            and deployment["target"] == "production" and deployment["readyState"] == "READY"
            and current["id"] == deployment["id"]):
        raise RuntimeError("Check project, live domain and deployment protection")
    variables = [v for v in project["env"] if v["key"] == "PYTHON_API_URL"
                 and "production" in v["target"]]
    if len(variables) != 1 or variables[0]["target"] != ["production"]:
        raise RuntimeError("Expected a production-only backend variable")
    return current["id"]


def publish(config, url):
    if not TUNNEL.fullmatch(url):
        raise RuntimeError("Invalid Cloudflare tunnel URL")
    linked = json.loads((FRONTEND / ".vercel/project.json").read_bytes())
    if linked["projectId"] != config["projectId"]:
        raise RuntimeError("Frontend project link changed")
    project = json.loads(vercel(config, "api", "/v9/projects/scholarbench"))
    live = json.loads(vercel(config, "api", "/v13/deployments/" + SITE))
    source = production_source(project, live, linked["projectId"])
    pending = PREVIEW / "pending.json"
    previous = json.loads(pending.read_bytes()) if pending.exists() else {}
    if previous.get("url") == url:
        source = previous["source"]
    else:
        vercel(config, "env", "update", "PYTHON_API_URL", "--environment", "production",
               "--sensitive", "--value", url + "/python", "--yes")
        # Rebuild the live version only. Never upload working tree changes on login.
        vercel(config, "redeploy", source, "--environment", "production")
        pending.write_text(json.dumps({"url": url, "source": source}))
    updated = json.loads(vercel(config, "api", "/v13/deployments/" + SITE))
    if (updated["id"] == source or updated["projectId"] != linked["projectId"]
            or updated["target"] != "production" or updated["readyState"] != "READY"):
        raise RuntimeError("Vercel domain does not yet point to the new deployment")
    (PREVIEW / "tunnel.url").write_text(url, encoding="ascii")
    pending.unlink(missing_ok=True)
    logging.info("Vercel production redeployed")


def active_tunnel(pid):
    # The monitor may be restarted while the previous cloudflared is still alive.
    result = subprocess.run(["tasklist.exe", "/FI", f"PID eq {int(pid)}", "/FO", "CSV", "/NH"],
                            capture_output=True, timeout=15, creationflags=HIDDEN, check=True)
    return result.stdout.lower().startswith(b'"cloudflared.exe",')


class Tunnel:
    def __init__(self, config, run):
        self.config = config
        self.run = run
        self.process = None
        self.pid = None
        self.log = None
        self.state = PREVIEW / "tunnel-process.json"
        if self.state.exists():
            state = json.loads(self.state.read_bytes())
            self.pid = int(state["pid"])
            self.log = PREVIEW / state["log"]
        self.retry_at = 0
        self.delay = 30
        self.verified = False

    def ensure(self, client, secret):
        if time.monotonic() < self.retry_at:
            return
        try:
            self.connect(client, secret)
        except Exception:
            self.retry_at = time.monotonic() + self.delay
            self.delay = min(self.delay * 2, 900)
            raise

    def connect(self, client, secret):
        running = self.process.poll() is None if self.process else self.pid and active_tunnel(self.pid)
        if not running:
            self.verified = False
            # Check the local gateway before making its port reachable.
            with httpx.Client(timeout=10, trust_env=False) as local:
                probe = local.get(GATEWAY + USAGE, headers={"CF-Access-Client-Secret": secret})
                if probe.status_code != 200 or "scholar_session" not in probe.cookies:
                    raise RuntimeError("Local gateway session check failed")
            self.log = self.run / f"cloudflared-{time.time_ns()}.log"
            self.process = start("cloudflared", [
                self.config["cloudflared"], "tunnel", "--no-autoupdate", "--url", GATEWAY,
            ], PREVIEW, {}, self.log)
            self.pid = self.process.pid
            self.state.write_text(json.dumps(dict(pid=self.pid, log=str(self.log.relative_to(PREVIEW)))))
        if self.verified:
            return
        log = self.log.read_text(errors="replace")
        match = TUNNEL.search(log)
        if not match or "Registered tunnel connection" not in log:
            if self.process and self.process.poll() is not None:
                raise RuntimeError("Tunnel exited during startup")
            logging.info("Waiting for Cloudflare connection")
            return
        url = match.group()
        # Never send the credential to a URL recovered from a prior monitor run.
        saved = PREVIEW / "tunnel.url"
        if saved.exists() and saved.read_text().strip() == url:
            if not ready(client, url + USAGE, 401):
                raise RuntimeError("Waiting for the existing tunnel to reconnect")
        elif self.process is None:
            raise RuntimeError("Unpublished tunnel from previous run. Verify before adopting")
        else:
            with httpx.Client(timeout=20, trust_env=False) as probe:
                confirm_tunnel(probe, url, secret)
            publish(self.config, url)
        self.verified = True
        self.delay = 30
        logging.info("Tunnel connected to the configured site")


def monitor():
    import msvcrt

    with (PREVIEW / "monitor.lock").open("a+b") as lock:
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return
        config = json.loads((PREVIEW / "monitor.json").read_bytes())
        secret = (PREVIEW / "gateway.secret").read_text().strip()
        if len(secret) != 64:
            raise RuntimeError("Missing gateway credential")
        run = PREVIEW / time.strftime("run-%Y%m%d%H%M%S")
        run.mkdir(exist_ok=True)
        tunnel = Tunnel(config, run)
        logging.info("Monitor running (PID %s)", os.getpid())
        healthy = False
        with httpx.Client(trust_env=False) as client:
            while True:
                try:
                    if not (PREVIEW / "library.sqlite3").is_file() or not (DATA / "qdrant").is_dir():
                        raise RuntimeError("Missing preview database or index")
                    for service in services(config, secret):
                        ensure_service(client, run, *service)
                    if not healthy:
                        logging.info("Local services ready")
                    healthy = True
                    tunnel.ensure(client, secret)
                except Exception as exc:
                    healthy = False
                    # Avoid logging CLI arguments, cookies, tunnel addresses or secrets.
                    logging.warning("%s", exc if isinstance(exc, RuntimeError) else type(exc).__name__)
                time.sleep(30)


if __name__ == "__main__":
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", handlers=[
        RotatingFileHandler(PREVIEW / "monitor.log", maxBytes=512_000, backupCount=2),
    ])
    try:
        monitor()
    except Exception as error:
        logging.error("Monitor stopped (%s)", type(error).__name__)
        raise
