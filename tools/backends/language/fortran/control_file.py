#!/usr/bin/env python3
"""What a build control file has to say about compiling Fortran (issue #289, R4-b PR-3).

The LANGUAGE half of the `control_file` capability. The control file's grammar is the build
system's (`tools/backends/build_system/<id>/control_file.py`); what it must say to compile and
link this language — the compiler variable, the flags, the artifacts a compile leaves beside its
object — is this module's, and the build system's renderer takes it as `rules()`.

Stdlib only.
"""

from __future__ import annotations

from typing import Any


def flags(standard: str, parallel_backend: str) -> str:
    """The compile / link flags for a target's `toolchain.standard` and parallel backend.

    `-J`/`-I` put the compiled `.mod` files beside the objects, under the out-of-source object
    directory the build system passes as `object_dir`. `-fopenmp` is the OpenMP backend's switch
    as this language's default compiler spells it; it enables the directives a source carries and
    adds none (every node of a target takes it, the harness included, since their objects link
    into one executable). `$(LIBINC)` is the include flags of the external libraries the
    closure declares (issue #644), which every build passes on the command line, empty when it
    declares none, so a later declaration changes no control file."""
    from tools.backends import registry

    value = f"-std={standard} -O2"
    # A member of the target's value, so a combination that includes OpenMP takes it too
    # (issue #700).
    if "openmp" in registry.members("parallel", parallel_backend):
        value += " -fopenmp"
    return value + " -J$(OBJDIR) -I$(OBJDIR) $(LIBINC)"


#: Whether the rules READ the target's `hardware.architecture`: they do not (it is accepted by
#: `rules` and ignored), so it stays out of the build derivation key, which is byte-identical to
#: the key before the argument existed.
READS_ARCHITECTURE = False


def rules(*, standard: str, parallel_backend: str,
          architecture: str | None = None) -> dict[str, Any]:
    """The language facts a build system's control-file renderer composes with its grammar.
    `architecture` (the target profile's `hardware.architecture`) is ACCEPTED AND NOT READ: a CPU
    Fortran compile takes no device architecture, and the argument exists for the languages whose
    compiler does."""
    del architecture  # accepted, not read (see the docstring)
    return {
        # The variable the compiler is bound to, and the one its flags are. The renderer pins the
        # compiler with `:=`: make ships a built-in `FC=f77`, which `?=` does not override.
        "compiler_variable": "FC",
        "flags_variable": "FFLAGS",
        "flags": flags(standard, parallel_backend),
        # What a compile leaves beside its object, for the clean target (the object itself is the
        # build system's).
        "compile_artifact_globs": ("*.mod",),
    }
