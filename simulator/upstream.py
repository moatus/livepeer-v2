"""The upstream parts a live run uses, each at one commit, fetched and built
into the run cache and never changed: Builder Core, the gateway SDK it
embeds, the runner examples (the hello-world runner app) and the node's
discovery service. The node's orchestrator and signer are the demo's
(deployments/, demo/common.py fetch_node).

The Python environment is made here with python3 -m venv and pip, from
requirements.txt, every file pinned by its sha256. Builder Core and the
SDK run from their fetched sources on PYTHONPATH, so nothing upstream is
built or installed by its own tooling.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CACHE = ROOT / ".cache" / "simulator"

# Every upstream commit a live run takes, in one place.
PINS = {
    "builder_core": ("https://github.com/NE-Build-Track/livepeer-builder-core",
                     "d67836bacd3b24ee7930a4aa1525220eb3070162"),
    "gateway_sdk": ("https://github.com/livepeer/livepeer-python-gateway",
                    "2017a80c740af5fcb0fef4ee84659af9b07fb90c"),
    "runner_examples": ("https://github.com/livepeer/runner-app-examples",
                        "a526b4332ab6e89e9c60f95e20045130a7f301ba"),
    "discovery": ("https://github.com/livepeer/node", "f45d83fd68f73d195dffe8b45f6cac296d023c49"),
}
REQUIREMENTS = HERE / "requirements.txt"


class NotReady(Exception):
    """An upstream part could not be fetched or built: the run cannot start."""


def sh(argv: list[str], cwd: Path | None = None, env: dict | None = None) -> str:
    done = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, env=env)
    if done.returncode != 0:
        raise NotReady(f"{' '.join(argv[:3])} ... failed: {(done.stderr or done.stdout).strip()[-600:]}")
    return done.stdout.strip()


def source(part: str) -> Path:
    """The part's source at its pinned commit, fetched once into the cache."""
    url, commit = PINS[part]
    src = CACHE / "src" / f"{part}-{commit[:12]}"
    if (src / ".fetched").is_file():
        return src
    shutil.rmtree(src, ignore_errors=True)
    src.mkdir(parents=True)
    print(f"  fetching {part} at {commit[:12]} from {url}", flush=True)
    sh(["git", "init", "-q"], cwd=src)
    sh(["git", "fetch", "-q", "--depth", "1", url, commit], cwd=src)
    sh(["git", "checkout", "-q", "FETCH_HEAD"], cwd=src)
    if sh(["git", "rev-parse", "HEAD"], cwd=src) != commit:
        raise NotReady(f"the fetched {part} is not the pinned commit {commit}")
    (src / ".fetched").write_text(commit + "\n")
    return src


def discovery() -> Path:
    """The node's discovery service, built from its pinned commit."""
    commit = PINS["discovery"][1]
    binary = CACHE / "bin" / f"livepeer-discovery-{commit[:12]}"
    if not binary.is_file():
        src = source("discovery")
        print("  building livepeer-discovery", flush=True)
        env = {**{k: v for k, v in os.environ.items() if k != "GOFLAGS"}, "GOENV": "off", "GOWORK": "off"}
        sh(["go", "build", "-o", str(binary), "./cmd/livepeer-discovery"], cwd=src, env=env)
    return binary


def environment() -> tuple[Path, dict]:
    """The run's Python, and the environment it runs with: a venv holding
    exactly requirements.txt, and Builder Core and the SDK on PYTHONPATH."""
    digest = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()[:12]
    venv = CACHE / f"venv-{digest}"
    python = venv / "bin" / "python"
    if not (venv / ".installed").is_file():
        shutil.rmtree(venv, ignore_errors=True)
        print("  making the Python environment from simulator/requirements.txt", flush=True)
        sh(["python3", "-m", "venv", str(venv)])
        sh([str(python), "-m", "pip", "install", "-q", "--disable-pip-version-check", "--require-hashes",
            "--only-binary", ":all:", "--no-deps", "-r", str(REQUIREMENTS)])
        (venv / ".installed").write_text(digest + "\n")
    paths = [source("builder_core") / "src", source("gateway_sdk") / "src", HERE]
    return python, {**os.environ, "PYTHONPATH": os.pathsep.join(map(str, paths)), "PYTHONNOUSERSITE": "1"}


def prepare() -> tuple[Path, dict]:
    """Everything a live run fetches and builds; the run's Python and its environment."""
    CACHE.mkdir(parents=True, exist_ok=True)
    python, env = environment()
    source("runner_examples")
    discovery()
    return python, env
