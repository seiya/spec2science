"""What a build control file has to say about compiling CUDA C++ (issue #289, R4-b PR-4).

The LANGUAGE half of the `control_file` capability, shaped like the Fortran backend's: the build
system's renderer (`tools/backends/build_system/<id>/control_file.py`) takes `rules()` and writes
one compile rule per source and one link rule. A CUDA C++ source is compiled on its own against
the host-rendered headers (BUNDLE_BINDING.md §1), so each `.cu` is one object and the objects meet
at link — the build graph's ordinary shape. The object directory is on the include path for the
dependency headers a physics node's Build stages there beside each dependency's source
(`workflow_conductor._stage_dependency_sources`, issue #289 R4-b PR-6).

Stdlib only; imports nothing from the neutral core.
"""

from __future__ import annotations

from typing import Any

from tools.backends.language.cuda_cpp.bundle import HOST_SOURCE_EXTENSION

#: Whether the rules READ the target's `hardware.architecture` (`-arch=`): they do, so the build
#: derivation key carries it (`orchestration_runtime._target_toolchain_identity`) — a build for
#: another architecture is another build.
READS_ARCHITECTURE = True


def compile_flags(standard: str, architecture: str | None) -> list[str]:
    """The flags that decide what the compiler BUILDS from a source — the ones its preprocessor
    sees: the target's standard, `-O2` (it changes the predefined macros, so a header's macro
    set: issue #782 measured 1,270 more macros, 3 of them dropping an argument, without it),
    relocatable device code (`-rdc=true`: a kernel may call a `__host__ __device__` operation
    another translation unit defines, which the device link resolves — BUNDLE_BINDING.md §4),
    and its GPU architecture when the profile names one (`-arch=`). ONE list, read by the build
    (`flags`) and by the gates' preprocessed view (`preprocessed_view_argv`), so the view is of
    the program the build compiles."""
    value = [f"-std={standard}", "-O2", "-rdc=true"]
    if architecture:
        value.append(f"-arch={architecture}")
    return value


def flags(standard: str, architecture: str | None) -> str:
    """The compile / link flags: `compile_flags`, then the object directory on the include path
    and `$(LIBINC)`, the include flags of the external libraries the closure declares (issue
    #644), passed on every build's command line and empty when it declares none."""
    return " ".join(compile_flags(standard, architecture)) + " -I$(OBJDIR) $(LIBINC)"


def preprocessed_view_argv(*, compiler: str, standard: str, architecture: str | None,
                           source: str, output: str) -> list[str]:
    """The command that writes the compiler's own preprocessed text of `source` to `output`
    (issue #782): the build's compiler and `compile_flags`, with `-E -o`. Run with the source's
    directory as the working directory, so a quoted include resolves as the build resolves it
    (the source's own directory first). The include-path tail of `flags` adds nothing a
    leaf source can reach: `$(LIBINC)` is empty for this language, and the object directory holds
    the same headers the source directory does (`workflow_conductor._stage_dependency_sources`).
    The driver writes only its FIRST device pass under `-E`; every pass expands every name a leaf
    source may spell alike (issue #782 M3), given the lexical rules of `source`."""
    return [compiler, *compile_flags(standard, architecture), "-E", "-o", output, source]


def rules(*, standard: str, parallel_backend: str, architecture: str | None = None,
          compiler_wrapper: str | None = None) -> dict[str, Any]:
    """The language facts a build system's control-file renderer composes with its grammar.
    `parallel_backend` is ACCEPTED AND NOT READ: CUDA's parallelism is in the source (kernels
    and launches), not a compiler switch. `compiler_wrapper` is ACCEPTED AND NOT READ: a
    target whose parallel backend declares a wrapper that runs another compiler than this
    language's is refused at launch (`target_profile.target_profile_violations`), and no
    wrapper runs this language's compiler."""
    del parallel_backend, compiler_wrapper  # accepted, not read (see the docstring)
    return {
        "language": "cuda_cpp",
        "compiler_variable": "NVCC",
        "flags_variable": "NVCCFLAGS",
        "flags": flags(standard, architecture),
        "source_suffix": HOST_SOURCE_EXTENSION,
        # A compile leaves nothing beside its object.
        "compile_artifact_globs": (),
        "compiler_pin_comment": (
            "NVCC is pinned with := so an environment value of the same name cannot redirect the",
            "build. The pinned value is the target profile's toolchain.compiler when it sets one,",
            "else nvcc.",
        ),
    }
