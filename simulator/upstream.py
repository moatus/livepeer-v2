"""The upstream parts a live run uses, each at one commit, fetched and built
into the run cache and never changed: Builder Core, the gateway SDK it
embeds, the runner examples (the hello-world runner app) and the on-chain
directory, which lists the nodes whose address is published on the
Registry; and, for a scenario with a gateway app, the inference gateway. The node's orchestrator and signer are the demo's (deployments/,
demo/common.py fetch_node).

The Python environment is made here with python3 -m venv and pip, from
requirements.txt, every file pinned by its sha256. Builder Core and the
SDK run from their fetched sources on PYTHONPATH, so nothing upstream is
built or installed by its own tooling. The one exception is the inference
gateway, which runs as its own process in its own environment, made by uv
from the gateway's own uv.lock (gateway_environment), so the Builder Core it
embeds is the one its lock names and the simulator's does not move.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import signal
import subprocess
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CACHE = ROOT / ".cache" / "simulator"

# Every upstream commit a live run takes, in one place.
PINS = {
    # The embedded apps follow releases/m4. The inference gateway uses its own locked Builder Core.
    "builder_core": ("https://github.com/NE-Build-Track/livepeer-builder-core",
                     "ec6df6077d3786975b14cf52c574225b62b53262"),
    "gateway_sdk": ("https://github.com/livepeer/livepeer-python-gateway",
                    "7fce97b9cd0387a05771467d0fbfa86fdd1a1807"),
    "runner_examples": ("https://github.com/livepeer/runner-app-examples",
                        "a526b4332ab6e89e9c60f95e20045130a7f301ba"),
    "onchain_discovery": ("https://github.com/NE-Build-Track/livepeer-onchain-discovery",
                          "75a71b51cace81d614cca15c9d2b199b4065245c"),
    "inference_gateway": ("https://github.com/NE-Build-Track/inference-gateway",
                          "09f93c2de3b3930606d213529e1602be4a6baeeb"),
}
GATEWAY_PARTS = ("inference_gateway",)  # fetched only for a scenario with a gateway app
REQUIREMENTS = HERE / "requirements.txt"


class NotReady(Exception):
    """An upstream part could not be fetched or built: the run cannot start."""


def printed(line: str) -> None:
    print(line, flush=True)


def sh(argv: list[str], cwd: Path | None = None, env: dict | None = None) -> str:
    """argv's output. A step stopped while it runs (the run's SIGTERM, a
    Ctrl-C) ends it and every process it started: git, pip, go and uv each
    start helpers of their own, so the step has a process group of its own,
    which is sent SIGKILL whole. A SIGTERM or SIGINT that comes while the
    step is being started is held until its group is known, then acted on."""
    held: dict[int, object] = {}
    caught: list[int] = []
    if threading.current_thread() is threading.main_thread():  # only the main thread may set a handler
        for signum in (signal.SIGTERM, signal.SIGINT):
            if signal.getsignal(signum) is not None:
                held[signum] = signal.signal(signum, lambda n, _frame: caught.append(n))

    def release() -> None:
        while held:
            signum, handler = held.popitem()
            signal.signal(signum, handler)
    step = None
    try:
        step = subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                start_new_session=True)
        release()
        if caught:
            signal.raise_signal(caught[0])  # under the run's own handler, with the group known
        stdout, stderr = step.communicate()
    except BaseException:
        release()
        if step is not None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(step.pid, signal.SIGKILL)
            step.wait()
        raise
    if step.returncode != 0:
        raise NotReady(f"{' '.join(argv[:3])} ... failed: {(stderr or stdout).strip()[-600:]}")
    return stdout.strip()


def source(part: str, say=printed) -> Path:
    """The part's source at its pinned commit, fetched once into the cache.
    Here and below, `say` takes each line that begins a step."""
    url, commit = PINS[part]
    src = CACHE / "src" / f"{part}-{commit[:12]}"
    if (src / ".fetched").is_file():
        return src
    shutil.rmtree(src, ignore_errors=True)
    src.mkdir(parents=True)
    say(f"  fetching {part} at {commit[:12]} from {url}")
    sh(["git", "init", "-q"], cwd=src)
    sh(["git", "fetch", "-q", "--depth", "1", url, commit], cwd=src)
    sh(["git", "checkout", "-q", "FETCH_HEAD"], cwd=src)
    (src / ".fetched").write_text(commit + "\n")
    return src


def directory(say=printed) -> Path:
    """The on-chain directory, built from its pinned commit: it walks the
    Registry's listing, reads each node's published address and serves what
    each node's own discovery answers, in the node's discovery format."""
    commit = PINS["onchain_discovery"][1]
    binary = CACHE / "bin" / f"livepeer-onchain-discovery-{commit[:12]}"
    if not binary.is_file():
        src = source("onchain_discovery", say)
        say("  building livepeer-onchain-discovery")
        env = {**{k: v for k, v in os.environ.items() if k != "GOFLAGS"}, "GOENV": "off", "GOWORK": "off"}
        sh(["go", "build", "-o", str(binary), "./cmd/livepeer-onchain-discovery"], cwd=src, env=env)
    return binary


def venv() -> Path:
    return CACHE / f"venv-{hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()[:12]}"


def made() -> bool:
    """This checkout has made the run's Python environment, so a live run's
    fetching and building is done or nearly."""
    return (venv() / ".installed").is_file()


def environment(say=printed) -> tuple[Path, dict]:
    """The run's Python, and the environment it runs with: a venv holding
    exactly requirements.txt, and Builder Core and the SDK on PYTHONPATH."""
    env_dir = venv()
    python = env_dir / "bin" / "python"
    if not made():
        shutil.rmtree(env_dir, ignore_errors=True)
        say("  making the Python environment from simulator/requirements.txt: once, about 30 pinned packages"
            " downloaded from the Python package index")
        sh(["python3", "-m", "venv", str(env_dir)])
        sh([str(python), "-m", "pip", "install", "-q", "--disable-pip-version-check", "--require-hashes",
            "--only-binary", ":all:", "--no-deps", "-r", str(REQUIREMENTS)])
        (env_dir / ".installed").write_text(env_dir.name.removeprefix("venv-") + "\n")
    paths = [source("builder_core", say) / "src", source("gateway_sdk", say) / "src", HERE]
    return python, {**os.environ, "PYTHONPATH": os.pathsep.join(map(str, paths)), "PYTHONNOUSERSITE": "1"}


def prepare(say=printed) -> tuple[Path, dict]:
    """Everything a live run fetches and builds; the run's Python and its environment."""
    CACHE.mkdir(parents=True, exist_ok=True)
    python, env = environment(say)
    source("runner_examples", say)
    directory(say)
    return python, env


def gateway_environment() -> Path:
    """The inference gateway's Python: its source at its pin, and an
    environment beside it that uv makes from the gateway's own uv.lock
    (--locked: the lock is used as it is, never updated), without its
    development tools."""
    src = source("inference_gateway")
    venv = CACHE / f"gateway-venv-{PINS['inference_gateway'][1][:12]}"
    python = venv / "bin" / "python"
    if not (venv / ".installed").is_file():
        uv = shutil.which("uv")
        if uv is None:
            raise NotReady("uv is not on the path: the inference gateway's environment is made from its uv.lock by uv")
        shutil.rmtree(venv, ignore_errors=True)
        print("  making the inference gateway's environment from its uv.lock", flush=True)
        env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(venv)}
        env.pop("VIRTUAL_ENV", None)
        sh([uv, "sync", "--locked", "--no-dev", "--quiet"], cwd=src, env=env)
        (venv / ".installed").write_text(sh([uv, "--version"]) + "\n")
    return python
