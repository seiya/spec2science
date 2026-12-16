"""Reuse native outputs for identical builds of the scripted CPU component within a test run."""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from pathlib import Path


def reuse_builds(compile_project, root: Path):
    """Seed a clean build dir, then let the fixture's real Makefile run as usual.

    The generated Makefile uses the sources in its own directory and the
    closure staged in OBJDIR. Flag changes, including the checked build, and
    edits or removals of sources thus select separate entries.
    """
    root.mkdir(parents=True, exist_ok=True)

    def compile_fixture(args):
        extra = args.get("extra_args", [])
        if args.get("build_system") != "make" or not all("=" in arg for arg in extra):
            return compile_project(args)
        options = dict(arg.split("=", 1) for arg in extra)
        if (options.get("BIN") != "dynamics_shallow_water_source_2d_coriolis_runner"
                or options.get("LIBINC") or options.get("LIBS")
                or "OBJDIR" not in options or "BINDIR" not in options):
            return compile_project(args)
        src = Path(args["project_dir"])
        obj = Path(options.pop("OBJDIR"))
        bin_dir = Path(options.pop("BINDIR"))
        if not obj.is_dir() or not bin_dir.is_dir():
            return compile_project(args)
        original = {p.name for p in obj.iterdir()}
        if any(bin_dir.iterdir()) or any(p.suffix in (".o", ".mod") for p in obj.iterdir()):
            return compile_project(args)
        inputs = []
        for directory in (src, obj):
            inputs.append([(p.name, hashlib.sha256(p.read_bytes()).hexdigest())
                           for p in sorted(directory.iterdir()) if p.is_file()])
        key = json.dumps([inputs, options, args.get("target")], sort_keys=True)
        entry = root / hashlib.sha256(key.encode()).hexdigest()
        if entry.is_dir():
            for name, destination in (("obj", obj), ("bin", bin_dir)):
                for output in sorted((entry / name).iterdir(), key=lambda p: p.stat().st_mtime_ns):
                    shutil.copy(output, destination)
            return compile_project(args)
        result = compile_project(args)
        if result.get("ok"):
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                stage = Path(tmp) / "build"
                for name, directory, exclude in (("obj", obj, original), ("bin", bin_dir, set())):
                    target = stage / name
                    target.mkdir(parents=True)
                    for p in directory.iterdir():
                        if p.is_file() and p.name not in exclude:
                            shutil.copy2(p, target)
                try:
                    stage.rename(entry)
                except OSError:
                    if not entry.is_dir():
                        raise
        return result
    return compile_fixture
