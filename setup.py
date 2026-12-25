"""Build the wheel's offline installer from source, never from a live project."""

import runpy
import tempfile
from pathlib import Path
from shutil import copytree, ignore_patterns

from setuptools import setup
from setuptools.command.build_py import build_py


class BuildPy(build_py):
    def run(self):
        super().run()
        build = runpy.run_path(str(Path(__file__).resolve().parent / "scripts/build.py"))["build"]
        # A stray settings.local.json or previous report in a development
        # checkout must never become a default for people installing a wheel.
        with tempfile.TemporaryDirectory(prefix="dw-package-") as tmp:
            build(Path(tmp))
            copytree(
                Path(tmp) / "template",
                Path(self.build_lib) / "dw_core" / "data" / "template",
                dirs_exist_ok=True,
                ignore=ignore_patterns("__pycache__", "*.pyc", "*.bak-*", "dw_core"),
            )


setup(cmdclass={"build_py": BuildPy})
