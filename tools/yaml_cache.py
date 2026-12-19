"""Content-keyed cache for repeated reads of workflow YAML documents."""

import copy
import hashlib
import threading
from collections import OrderedDict
from typing import Any

import yaml

#: The loader every host read of a YAML document uses: libyaml's parser when PyYAML was built
#: with it, else PyYAML's own. Both feed `SafeConstructor`, but the parsers differ at the edges
#: of YAML, in what they accept and in what they read: for example a tab after a value, a U+FEFF
#: after the first line, a bare `!` tag (`''` here, `None` under PyYAML's), a flow mapping's
#: empty value before its closing brace (`{v:}`), nesting past PyYAML's `RecursionError` depth,
#: and the wording of a syntax error. Equality is measured over the corpus only, on 2026-12-19:
#: every `.yaml` / `.yml` file under this checkout (untracked workspaces included) and the SCALE
#: Project's (scale-spec 6526401), 3921 found by `os.walk` skipping `.git`, loaded with
#: `yaml.load_all` under each parser, gave the same types and values and the same acceptance.
SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def safe_load(text: Any) -> Any:
    """`yaml.safe_load` on `SAFE_LOADER`."""
    return yaml.load(text, Loader=SAFE_LOADER)


def cached_safe_load(text: str) -> Any:
    """Parse with PyYAML and give each caller its own mutable result.

    Cache only successful parses. If copying exceeds the recursion limit,
    use the parser directly so its result and errors reach the caller.
    """
    key = hashlib.sha256(text.encode("utf-8")).hexdigest()
    with _PARSED_YAML_LOCK:
        cached = _PARSED_YAML.get(key, _PARSED_YAML_MISS)
        if cached is not _PARSED_YAML_MISS:
            _PARSED_YAML.move_to_end(key)
    if cached is not _PARSED_YAML_MISS:
        try:
            return copy.deepcopy(cached)
        except RecursionError:
            pass   # too deep to copy here: parse afresh, as an uncached read would
    data = safe_load(text)
    try:
        stored = copy.deepcopy(data)
    except RecursionError:
        return data   # too deep to copy: returned as parsed, not stored
    with _PARSED_YAML_LOCK:
        _PARSED_YAML[key] = stored
        _PARSED_YAML.move_to_end(key)
        while len(_PARSED_YAML) > _PARSED_YAML_ENTRIES:
            _PARSED_YAML.popitem(last=False)
    return data


#: Successful parses, by text digest, least recently read first. A handful of entries: one
#: validation reads one IR and the few documents beside it, and a long-lived conductor process
#: must not hold every IR it ever validated. The lock: the workshop wrapper serves a leaf's
#: operations on threads of the conductor's process, so two reads can meet here.
_PARSED_YAML: OrderedDict[str, Any] = OrderedDict()
_PARSED_YAML_ENTRIES = 8
_PARSED_YAML_LOCK = threading.Lock()
_PARSED_YAML_MISS = object()   # a document may parse to None, which is a hit like any other
