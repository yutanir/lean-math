"""Prepare the writable Lean project and the isolated verifier."""
import argparse
import shutil
import subprocess
from pathlib import Path

from LibraryCheck import DATA

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DATA,
                        help="client's PLUGIN_DATA directory")
    args = parser.parse_args()
    project = args.data_dir.resolve() / "project"
    shutil.copytree(ROOT / "project", project, dirs_exist_ok=True)
    subprocess.run(["lake", "exe", "cache", "get"], cwd=project, check=True)
    subprocess.run(
        ["docker", "build", "--platform", "linux/amd64", "-t",
         "lean-math-verifier:4.36.0", "-f", str(ROOT / "Verifier.Dockerfile"), str(ROOT)],
        check=True,
    )


if __name__ == "__main__":
    main()
