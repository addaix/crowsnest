"""Every module's dataclasses can be made on Python 3.11, which CI (3.10 and 3.12) does not run."""

import dataclasses
import importlib
import pkgutil
from types import MappingProxyType

import pytest

import crowsnest

MODULES = [
    m.name
    for m in pkgutil.iter_modules(crowsnest.__path__, "crowsnest.")
    if not m.name.endswith("__main__")
]


@pytest.mark.parametrize("name", MODULES)
def test_no_dataclass_field_defaults_to_a_mapping_proxy(name):
    """On 3.11 dataclasses refuses a default without a hash, and a mapping proxy has one from 3.12 only: the module does not import."""
    try:
        module = importlib.import_module(name)
    except ImportError:
        pytest.skip("needs an extra")
    classes = [
        c
        for c in vars(module).values()
        if isinstance(c, type) and dataclasses.is_dataclass(c)
    ]
    bad = [
        f"{c.__name__}.{f.name}"
        for c in classes
        for f in dataclasses.fields(c)
        if isinstance(f.default, MappingProxyType)
    ]
    assert not bad, f"use field(default_factory=...): {bad}"
