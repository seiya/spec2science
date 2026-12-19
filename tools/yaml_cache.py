"""Content-keyed cache for repeated reads of workflow YAML documents."""

import copy
import hashlib
import threading
from collections import OrderedDict
from typing import Any

import yaml

#: The loader every host read of a YAML document uses: libyaml's parser when PyYAML was built
#: with it, else PyYAML's own. Both feed `SafeConstructor`. The parsers themselves differ at the
#: edges: libyaml accepts a tab where PyYAML's refuses one (`a:\tb`), parses nesting far past
#: the depth at which PyYAML's raises `RecursionError` (about 490 levels), refuses a U+FEFF after
#: the first line, a `%YAML 1.3` directive and an escaped lone surrogate, and words a syntax
#: error without the offending character. Every YAML file of this repository and the SCALE
#: Project (3921 at 57d86e80) holds none of these and parses to equal values under both.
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
