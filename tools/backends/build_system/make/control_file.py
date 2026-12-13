#!/usr/bin/env python3
"""The `make` build system's `control_file` capability (issue #289, R4-b PR-3).

Two halves, both moved out of the neutral core:

* the RENDERER of the host-authored `Makefile` (`render_from_graph`, over a `CodegenBundle`'s
  derived build graph), from `tools/workflow_conductor.py`. The GRAMMAR is this module's; what it says to compile a language
  comes from that language backend's `control_file` rules (`rules`), which the conductor hands in;
* the GATES over a Makefile (`gates.py`, over the `parse.py` reader), from
  `tools/validate_pipeline_semantics.py`, and the classification of a failed build's output
  (`failure.py`), from the conductor.

`CONTROL_FILE_BASENAME` is the file the build system reads; `object_name` is the object a source
compiles to, which the bundle's build graph (`codegen_bundle.derive_build_graph`) keys every object
on and `render_from_graph` renders.

Stdlib only; imports nothing from the neutral core.
"""

from __future__ import annotations

import posixpath
from typing import Any, Iterable, Sequence

from tools.backends.build_system.make.failure import (  # noqa: F401  (re-export)
    classify_build_failure,
)
from tools.backends.build_system.make.gates import (  # noqa: F401  (re-export)
    validate_bin_overridable,
    validate_src_dir,
    validate_test_invokes_cases,
    validate_test_no_relink,
)

#: The control file `make` reads, relative to the source directory it is run in.
CONTROL_FILE_BASENAME = "Makefile"

#: Every control-file name `make` reads when run without `-f`, in its search order. The host
#: authors `CONTROL_FILE_BASENAME` after the bundle files are written, and `make` would read a
#: leaf-authored `GNUmakefile` or `makefile` AHEAD of it, so a bundle may author none of the
#: three (`codegen_bundle.RESERVED_LOGICAL_FILENAMES` is the union of this tuple over every
#: build system that declares `control_file`).
CONTROL_FILE_BASENAMES: tuple[str, ...] = ("GNUmakefile", "makefile", "Makefile")

#: `make` builds in the tree it is run in, so its command logs are placed beside the certified
#: source — the one cross-phase log placement the runtime grants
#: (`orchestration_runtime._builds_in_source`).
BUILDS_IN_SOURCE = True


#: The suffix of an object the control file's rules compile a source to.
OBJECT_SUFFIX = ".o"

#: The target that compiles every compile unit of the graph to its object (and module files)
#: and links nothing (issue #816 W-2c). A `generate.generate` lineage of the default shape
#: builds this one: its bundle has no program to link until Build adds the driver, and the
#: dependency artifacts the host places in the tree (`deps/`) are the closure's objects. Build
#: makes it second where the host adds a driver, after `MODEL_OBJECTS_TARGET`: it compiles the
#: driver alone over the model's objects, before any link (issue #816 W-4a).
OBJECTS_TARGET = "objects"

#: The target that compiles the compile units the host did not add — every unit but the
#: host's driver (a `glue:` source of the graph) — and links nothing (issue #816 W-4a): what a
#: default-shape generator's `OBJECTS_TARGET` compiles. Build makes it first, then
#: `OBJECTS_TARGET`, whose compile failure is the driver's, and then the whole program, whose
#: failure is the link's and the model's.
MODEL_OBJECTS_TARGET = "model_objects"


def object_name(logical_path: str) -> str:
    """The object basename a source compiles to. A flat `<name>.<ext>` yields `<name>.o`; a
    nested path is flattened with `__` so two files with the same basename in different directories cannot collide. Moved unchanged from
    `codegen_bundle._object_name` (issue #424 PR-2)."""
    stem, _ = posixpath.splitext(logical_path)
    return stem.replace("/", "__") + OBJECT_SUFFIX


def _clean_recipe(rules: dict[str, Any]) -> str:
    artifacts = " ".join(f"$(OBJDIR)/{glob}" for glob in ("*.o", *rules["compile_artifact_globs"]))
    return f"\trm -f {artifacts} $(BINDIR)/$(BIN)\n"


def _compile(rules: dict[str, Any]) -> str:
    return f"$({rules['compiler_variable']}) $({rules['flags_variable']})"


#: The variables that carry the external libraries the closure declares (issue #644): the include
#: flags, which the language's flag string references, and the link-line words, at the end of
#: every link recipe. Rendered on EVERY control file; every build passes their values on the
#: command line (`execute.library_overrides`), empty when the closure declares none, so a later
#: declaration changes no control file. Their defaults are empty except where the caller hands
#: the values (`render_from_graph`'s `library_values`: a default-shape generator's control file,
#: whose words that generator builds its own tests with, issue #816 W-2c).
LIBRARY_INCLUDE_VARIABLE = "LIBINC"
LIBRARY_LINK_VARIABLE = "LIBS"


def _library_variables(include: str, link: str) -> str:
    return (
        "# The closure's external libraries: include flags and link words. Build passes both on the\n"
        "# command line, empty when the closure declares none.\n"
        f"{LIBRARY_INCLUDE_VARIABLE:<8}?={' ' + include if include else ''}\n"
        f"{LIBRARY_LINK_VARIABLE:<8}?={' ' + link if link else ''}\n")


def _padded(variable: str) -> str:
    """`FC      ` — the variable name padded to the column the assignments align on."""
    return f"{variable:<8}"


def _capture_dirs(capture_dirs: Iterable[Sequence[str]]) -> str:
    """The directories the `test` recipe pre-creates in the run directory before the runner
    runs, as the `mkdir -p` operands: each of ``capture_dirs`` (path parts below the run
    directory) under `$(RUNDIR)`. Which directories those are is the host's answer
    (`tools/capture_store.run_dirs`: the target's capture store's directories below the
    capture directory, `docs/workflow/RUNNER_OUTPUT_CONTRACT.md` §3), the same one `Validate.execute` creates for
    the run."""
    return " ".join("$(RUNDIR)/" + "/".join(parts) for parts in capture_dirs)


def render_from_graph(
    *,
    rules: dict[str, Any],
    compiler: str,
    bin_name: str,
    cases_default: str,
    graph: dict[str, Any],
    capture_dirs: Iterable[Sequence[str]],
    library_values: tuple[str, str] = ("", ""),
) -> str:
    """The Makefile of a pure `CodegenBundle`: EXACTLY the derived build graph's
    `compile_units` (so a bundle that declares a helper / internal-module file is built too) and
    its link objects. OBJDIR / BINDIR / RUNDIR default to "." and are overridden by Build
    (`compile_project`) and Validate.execute (`run_quality_checks`), which also passes SPEC /
    CASES, so `make test` invokes the runner as `run_program` does. A `staged:` source is
    `$(OBJDIR)/<name>` (staged by the conductor before make), a `bundle:` / `glue:` source a
    filename in the src/ cwd; objects live under `$(OBJDIR)`, in the graph's conservative total
    prerequisite order. `capture_dirs`: see `_capture_dirs`. `library_values` are the `LIBINC` /
    `LIBS` defaults, `(include words, link words)`; empty unless given."""
    cc = _compile(rules)

    def _src_path(source: str) -> str:
        kind, _, name = source.partition(":")
        return f"$(OBJDIR)/{name}" if kind == "staged" else name

    compile_units = graph.get("compile_units") or []
    unit_rules: list[str] = []
    for unit in compile_units:
        src = _src_path(str(unit.get("source", "")))
        obj = f"$(OBJDIR)/{unit.get('object')}"
        prereqs = " ".join(f"$(OBJDIR)/{o}" for o in (unit.get("prerequisite_objects") or []))
        prereqs = (prereqs + " ") if prereqs else ""
        unit_rules.append(
            f"{obj}: {src} {prereqs}| $(OBJDIR)\n"
            f"\t{cc} -c {src} -o {obj}")
    link_objs = " ".join(
        f"$(OBJDIR)/{o}" for o in (graph.get("link") or {}).get("objects") or [])
    unit_objs = " ".join(f"$(OBJDIR)/{unit.get('object')}" for unit in compile_units)
    model_objs = " ".join(f"$(OBJDIR)/{unit.get('object')}" for unit in compile_units
                          if not str(unit.get("source", "")).startswith("glue:"))
    rules_block = "\n\n".join(unit_rules)
    return f"""\
# Deterministic Makefile authored by the conductor from the CodegenBundle build graph
# (Z2 pure producer). Out-of-source capable: OBJDIR/BINDIR/RUNDIR default to "." and are
# overridden by Build (compile_project) and Validate.execute (run_quality_checks).
{_padded(rules['compiler_variable'])}:= {compiler}
OBJDIR  ?= .
BINDIR  ?= .
RUNDIR  ?= .
{_padded(rules['flags_variable'])}?= {rules['flags']}
{_library_variables(*library_values)}
BIN ?= {bin_name}
SPEC ?= spec.ir.yaml
CASES ?= {cases_default}

.PHONY: all {OBJECTS_TARGET} {MODEL_OBJECTS_TARGET} test clean
.DEFAULT_GOAL := all

all: $(BINDIR)/$(BIN)

{OBJECTS_TARGET}: {unit_objs}

{MODEL_OBJECTS_TARGET}: {model_objs}

{rules_block}

$(BINDIR)/$(BIN): {link_objs} | $(BINDIR)
\t{cc} {link_objs} -o $(BINDIR)/$(BIN) $({LIBRARY_LINK_VARIABLE})

# $(sort ...) dedups the target list when OBJDIR==BINDIR (in-source make, both ".").
$(sort $(OBJDIR) $(BINDIR)):
\tmkdir -p $@

test:
\ttest -x $(BINDIR)/$(BIN) || {{ echo "error: $(BINDIR)/$(BIN) not built; run 'make all' first" >&2; exit 1; }}
\tmkdir -p {_capture_dirs(capture_dirs)}
\tcd $(RUNDIR) && $(BINDIR)/$(BIN) --cases $(SPEC) $(CASES)

clean:
{_clean_recipe(rules)}"""

