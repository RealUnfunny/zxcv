from pathlib import Path

import pytest

from zxcv.parts import PartResolutionError, resolve_part_name


def test_resolve_explicit_alias_wins():
    # alias should win over exact/prefix
    existing = ["landing", "backend", "frontend"]
    aliases = {"l": "landing"}
    assert resolve_part_name("l", existing=existing, part_aliases=aliases) == "landing"


def test_resolve_exact_name():
    existing = ["landing", "backend", "frontend"]
    assert resolve_part_name("backend", existing=existing, part_aliases={}) == "backend"


def test_resolve_unique_prefix():
    existing = ["landing", "backend", "frontend"]
    # 'fro' uniquely matches 'frontend'
    assert resolve_part_name("fro", existing=existing, part_aliases={}) == "frontend"


def test_resolve_ambiguous_prefix_errors():
    existing = ["frontend", "frontdesk"]
    with pytest.raises(PartResolutionError) as e:
        resolve_part_name("front", existing=existing, part_aliases={})
    msg = str(e.value)
    assert "Ambiguous" in msg
    assert "frontend" in msg
    assert "frontdesk" in msg


def test_resolve_unknown_errors():
    existing = ["landing", "backend"]
    with pytest.raises(PartResolutionError) as e:
        resolve_part_name("nope", existing=existing, part_aliases={})
    assert "Unknown part" in str(e.value)
