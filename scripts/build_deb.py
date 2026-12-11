#!/usr/bin/env python3
"""Build a Debian package of amd-debug-tools from the current checkout.

Used by CI and runnable on demand on a Debian/Ubuntu system:
    scripts/build_deb.py [-o OUTDIR] [-s] [-b BRANCH]

The build happens in a temporary copy of the tree, so the working
directory is left untouched.
"""

import argparse
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGING_URL = os.environ.get(
    "PACKAGING_URL", "https://salsa.debian.org/debian/amd-debug-tools.git"
)
BUILD_TOOLS = [
    "git",
    "ca-certificates",
    "build-essential",
    "devscripts",
    "equivs",
    "fakeroot",
]
APT_OPTS = "apt-get -y --no-install-recommends"


def run(cmd, capture=False, **kwargs):
    """Run a command, echoing it"""
    print("+ " + " ".join(cmd), flush=True)
    ret = subprocess.run(
        cmd,
        check=True,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        **kwargs,
    )
    return ret.stdout.strip() if capture else None


def missing_packages(packages):
    """Return packages from the list that are not currently installed."""
    ret = subprocess.run(
        ["dpkg-query", "-W", "-f=${Package}\t${Status}\n"] + list(packages),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    installed = set()
    for line in ret.stdout.splitlines():
        pkg, _, status = line.partition("\t")
        if status == "install ok installed":
            installed.add(pkg)
    return [pkg for pkg in packages if pkg not in installed]


def build_deps_satisfied(build_dir):
    """Return True if all Build-Depends in debian/control are installed."""
    try:
        ret = subprocess.run(
            ["dpkg-checkbuilddeps"],
            cwd=build_dir,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except FileNotFoundError:
        return False
    return ret.returncode == 0


def pep440_version(desc):
    """Convert 0.2.22-35-gd87a729 to 0.2.22.post35+gd87a729"""
    m = re.fullmatch(r"([0-9.]+)-([0-9]+)-g([0-9a-f]+)", desc)
    return f"{m.group(1)}.post{m.group(2)}+g{m.group(3)}" if m else desc


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "-o",
        "--output",
        default=os.path.join(SRC, "deb-out"),
        help="directory for the resulting .deb files (default: ./deb-out)",
    )
    parser.add_argument(
        "-s",
        "--skip-deps",
        action="store_true",
        help="don't install build dependencies",
    )
    parser.add_argument(
        "-b",
        "--branch",
        default="debian",
        help="branch of the Debian packaging repo (default: debian)",
    )
    args = parser.parse_args()

    out = os.path.abspath(args.output)
    sudo = [] if os.geteuid() == 0 else ["sudo"]

    apt_updated = False
    if not args.skip_deps:
        missing = missing_packages(BUILD_TOOLS)
        if missing:
            run(sudo + ["apt-get", "update"])
            apt_updated = True
            run(
                sudo + ["apt-get", "install", "-y", "--no-install-recommends"] + missing
            )

    with tempfile.TemporaryDirectory() as work:
        build = os.path.join(work, "amd-debug-tools")
        shutil.copytree(SRC, build, symlinks=True)
        run(["git", "config", "--global", "--add", "safe.directory", build])

        # Fetch Debian packaging
        packaging = os.path.join(work, "packaging")
        run(
            [
                "git",
                "clone",
                "--depth",
                "1",
                "--branch",
                args.branch,
                PACKAGING_URL,
                packaging,
            ]
        )
        debian = os.path.join(build, "debian")
        shutil.rmtree(debian, ignore_errors=True)
        shutil.copytree(os.path.join(packaging, "debian"), debian)

        if not args.skip_deps and not build_deps_satisfied(build):
            if not apt_updated:
                run(sudo + ["apt-get", "update"])
                apt_updated = True
            cmd = ["mk-build-deps", "-i", "-r"]
            if sudo:
                cmd += ["-s", "sudo"]
            run(cmd + ["-t", APT_OPTS, "debian/control"], cwd=build)

        # Set version from git describe, e.g. 0.2.22-35-gd87a729-0
        try:
            desc = run(["git", "describe", "--tags"], capture=True, cwd=build)
        except subprocess.CalledProcessError:
            ver = run(["dpkg-parsechangelog", "-S", "Version"], capture=True, cwd=build)
            desc = re.sub(r"-[^-]*$", "", ver)
        env = dict(os.environ)
        env.setdefault("DEBFULLNAME", "CI")
        env.setdefault("DEBEMAIL", "ci@localhost")
        run(
            [
                "dch",
                "--force-bad-version",
                "--newversion",
                f"{desc}-0",
                "--distribution",
                "unstable",
                f"Automated build of {desc}",
            ],
            cwd=build,
            env=env,
        )
        # setuptools-scm needs a PEP 440 version
        env["SETUPTOOLS_SCM_PRETEND_VERSION"] = pep440_version(desc)

        run(["dpkg-buildpackage", "-us", "-uc", "-b"], cwd=build, env=env)

        os.makedirs(out, exist_ok=True)
        debs = glob.glob(os.path.join(work, "*.deb"))
        if not debs:
            print("No .deb files produced", file=sys.stderr)
            return 1
        for deb in debs:
            shutil.move(deb, out)

    print(f"Packages written to {out}:")
    for deb in sorted(glob.glob(os.path.join(out, "*.deb"))):
        print(f"  {deb}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
