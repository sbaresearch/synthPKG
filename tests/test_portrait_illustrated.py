import dataclasses

import pytest

pytest.importorskip("python_avatars")

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.personas import PersonaFactory
from privpkg import portrait as P


_BASE = PersonaFactory(seed=7, locale_config=get_locale("AT"),
                       generation_config=DEFAULT_GEN_CONFIG).generate_batch(1)[0]


def _persona(**over):
    return dataclasses.replace(_BASE, **over)


def test_illustrated_is_deterministic():
    b = P.IllustratedBackend()
    p = _persona()
    assert b.render(p) == b.render(p)
    others = {b.render(dataclasses.replace(p, seed=s)) for s in range(1, 6)}
    assert len(others | {b.render(p)}) > 1


def test_illustrated_conditioning():
    b = P.IllustratedBackend()
    f_tops, m_tops = set(), set()
    for s in range(200):
        for sex, tops in (("female", f_tops), ("male", m_tops)):
            parts = b.choose_parts(_persona(sex=sex, age=45, seed=s))
            tops.add(parts["top"])
            if sex == "female":
                assert parts["facial_hair"].name == "NONE"
    assert f_tops and m_tops and not (f_tops & m_tops)
    assert any(b.choose_parts(_persona(sex="male", age=45, seed=s))["facial_hair"].name != "NONE"
               for s in range(200))
    for s in range(50):
        c = b.choose_parts(_persona(sex="male", age=70, seed=s))["hair_color"].name
        assert c in {"SILVER_GRAY", "PLATINUM"}


def test_illustrated_parts_are_complete():
    parts = P.IllustratedBackend().choose_parts(_persona())
    assert {"top", "facial_hair", "accessory", "skin_color", "hair_color", "clothing",
            "clothing_color", "eyes", "eyebrows", "mouth", "nose"} <= set(parts)


def test_unknown_sex_raises():
    with pytest.raises(ValueError, match="X"):
        P.IllustratedBackend().render(_persona(sex="X"))


def test_write_portrait_illustrated_writes_svg(tmp_path):
    path = P.write_portrait(tmp_path, _persona(), "illustrated", P.IllustratedBackend(), None)
    assert path == tmp_path / "persona_portrait.svg"
    assert path.read_text(encoding="utf-8").lstrip().startswith(("<svg", "<?xml"))
