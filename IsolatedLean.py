"""Run generated Lean source in a network-disabled Linux container."""
import os
from pathlib import Path
import shutil
import subprocess
import uuid
import time

IMAGE = "lean-math-verifier:4.36.0"


def docker_cli():
    installed = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Docker/Docker/resources/bin/docker.exe"
    return str(installed) if installed.is_file() else shutil.which("docker")


def probe():
    docker = docker_cli()
    if not docker:
        return 3
    try:
        result = subprocess.run([docker, "version", "--format", "{{.Server.Os}}"],
                                capture_output=True, text=True, timeout=5)
        if result.returncode or result.stdout.strip() != "linux":
            return 1
        image = subprocess.run([docker, "image", "inspect", IMAGE],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        return 2 if image.returncode else 0
    except (OSError, subprocess.TimeoutExpired):
        return 1


def run(source, root, paths, *, timeout=600, cancel=None):
    docker = docker_cli()
    if not docker:
        raise RuntimeError("Isolated verification unavailable: Docker CLI not found")
    name = "lean-math-" + uuid.uuid4().hex
    args = [
        docker, "run", "--rm", "-i", "--platform=linux/amd64",
        "--name", name, "--pull=never", "--log-driver=none", "--network=none", "--read-only",
        "--cap-drop=ALL", "--security-opt=no-new-privileges", "--user=65534:65534",
        "--pids-limit=32", "--memory=5g", "--memory-swap=5g", "--cpus=4",
        "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=64m",
    ]
    mount_paths = []
    for relative in paths.split(os.pathsep) if paths else []:
        directory = root / relative
        if directory.is_dir():
            target = f"/lib/lean-input-{len(mount_paths)}"
            args.extend(["--mount", f"type=bind,source={directory},target={target},readonly"])
            mount_paths.append(target)
    args.extend([
        "-e", "HOME=/tmp", "-e", "XDG_CACHE_HOME=/tmp/cache",
        "-e", "LEAN_PATH=" + ":".join(mount_paths), IMAGE,
        "--stdin", "-j4", "-M4096", "-DwarningAsError=true", "-DmaxHeartbeats=500000",
    ])
    try:
        deadline = None if timeout is None else time.monotonic() + timeout
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, encoding="utf-8", errors="replace") as proc:
            try:
                while True:
                    if cancel is not None and cancel.is_set():
                        raise RuntimeError("Verification cancelled")
                    remaining = 0.5 if deadline is None else deadline - time.monotonic()
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired(args, timeout)
                    try:
                        stdout, stderr = proc.communicate(source, timeout=min(0.5, remaining))
                        return subprocess.CompletedProcess(args, proc.returncode, stdout, stderr)
                    except subprocess.TimeoutExpired:
                        source = None
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()
    except subprocess.TimeoutExpired as err:
        raise RuntimeError("Isolated Lean verification timed out") from err
    finally:
        # --rm covers normal exits; this also covers interrupted CLI calls.
        try:
            subprocess.run([docker, "rm", "-f", name],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8)
        except (OSError, subprocess.TimeoutExpired):
            pass


if __name__ == "__main__":
    raise SystemExit(probe())
