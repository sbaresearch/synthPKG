"""_match_total fails fast when it cannot restore the drawn visit total."""
from __future__ import annotations

import datetime

import pytest

from privpkg.generator.lifestyle import _match_total
from tests.grounding_helpers import persona_with


def test_unfillable_deficit_raises():
    p = persona_with(1)
    d = datetime.date(2025, 1, 1)
    with pytest.raises(ValueError, match="deficit"):
        _match_total([[]], [0], 2, [None], p, p.country_code, d, d,
                     None, None, [], None, [0], "visits")
