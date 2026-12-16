"""Persona portraits: persona-conditioned prompt, illustrated backend, cache and writer.

The photo prompt states structured persona fields literally, as the persona and its
card record them (no visual-cue translation): age, sex, job title, city, country, height,
weight, BMI, health condition labels (the card's labels), religious / political / union affiliation,
income tier, work mode, travel frequency, Big Five trait intensities, entertainment
preferences and diet. Sensitive fields (religion, politics, union, health) are
included by design. No LLM-written free text and no name, contact or address is read.
The illustrated backend still uses identity fields only.
"""
from __future__ import annotations

import base64
import hashlib
import inspect
import json
import os
import random
from pathlib import Path
from typing import Protocol

from privpkg import llm_trace, portrait_rules
from privpkg.llm import reject_placeholder_endpoint
from privpkg.generator.behaviour import ensure_behaviour
from privpkg.portrait_rules import (
    affiliation_phrase, body_phrase, country_name, health_phrase, interests_phrase,
    personality_phrase, socioeconomic_phrase,
)

PORTRAIT_MODES = ("none", "illustrated", "photo")
PORTRAIT_FILES = {"illustrated": "persona_portrait.svg", "photo": "persona_portrait.png"}
PORTRAIT_SIDECAR = "persona_portrait.json"
MIME = {"illustrated": "image/svg+xml", "photo": "image/png"}

_GENDER_WORDS = {"male": "man", "female": "woman"}
_GLASSES_P = {"young": 0.2, "adult": 0.35, "senior": 0.7}


class PortraitConfigError(ValueError):
    """Invalid portrait configuration (mode, missing extra, missing credentials)."""


class PortraitError(RuntimeError):
    """A portrait backend failed to produce an image."""


def age_bracket(age: int) -> str:
    if age < 30:
        return "young"
    if age < 60:
        return "adult"
    return "senior"


def _gender_word(sex: str) -> str:
    try:
        return _GENDER_WORDS[sex]
    except KeyError:
        raise ValueError(f"unknown sex {sex!r} for portrait (expected 'male' or 'female')") from None


def _health_labels(persona) -> list[str]:
    """Condition labels exactly as the card writer emits them (generation config)."""
    conditions = persona.generation_config.health["conditions"]
    try:
        return [conditions[name]["label"] for name in persona.health_profiles]
    except KeyError as exc:
        raise ValueError(f"unknown health condition: {exc.args[0]!r}") from None


def portrait_prompt(persona) -> str:
    """Photo prompt stating the persona's facts literally; empty sections are omitted.

    Values are stated as the persona and its card record them. The city is the home
    city (``home_city or city``), as the card writer uses. Traits come from
    ``ensure_behaviour(persona)``; this sets ``persona.behaviour`` when it is unset.
    """
    gender = _gender_word(persona.sex)
    behaviour = ensure_behaviour(persona)
    city = persona.home_city or persona.city
    sections = [
        f"Head-and-shoulders portrait photo of a {persona.age}-year-old {gender}, "
        f"{persona.job_title}, from {city}, {country_name(persona.country_code)}.",
        body_phrase(persona.height_cm, persona.weight_kg, persona.bmi),
        health_phrase(_health_labels(persona), persona.sex),
        affiliation_phrase(persona.religious_affiliation, persona.political_affiliation,
                           persona.union_affiliation),
        socioeconomic_phrase(persona.income_tier, persona.work_mode, persona.travel_frequency),
        personality_phrase([(t.trait, t.intensity) for t in behaviour.traits]),
        interests_phrase(persona.entertainment_preferences, persona.dietary_preference),
        "Realistic photo, natural light, neutral background, looking at the camera, "
        "no text, no watermark.",
    ]
    return " ".join(s for s in sections if s)


PORTRAIT_PROMPT_VERSION = hashlib.sha256(
    (inspect.getsource(_health_labels) + inspect.getsource(portrait_prompt)
     + inspect.getsource(portrait_rules)).encode()
).hexdigest()[:8]


class PortraitBackend(Protocol):
    mode: str
    model: str

    def render(self, persona) -> bytes: ...


# --- illustrated backend (python-avatars) -------------------------------------------
# Enum member names; resolved lazily against python_avatars. Sets must stay disjoint.
_FEMALE_TOPS = ("BIG_HAIR", "BOB", "BUN", "CURLY", "CURVY", "FRIDA", "LONG_NOT_TOO_LONG",
                "MIA_WALLACE", "STRAIGHT_1", "STRAIGHT_2", "STRAIGHT_STRAND", "BRAIDS",
                "LONG_HAIR_CURLY", "LOOSE_HAIR", "TWIST_LONG_HAIR", "TWIST_LONG_HAIR_2")
_MALE_TOPS = ("NONE", "CAESAR", "CAESAR_SIDE_PART", "SHORT_CURLY", "SHORT_FLAT", "SHORT_ROUND",
              "SHORT_WAVED", "SIDES", "SHAVED_SIDES", "BUZZCUT", "QUIFF", "POMPADOUR")
_MALE_FACIAL_HAIR = ("NONE", "NONE", "BEARD_LIGHT", "BEARD_MEDIUM", "BEARD_MAGESTIC",
                     "MOUSTACHE_FANCY", "MOUSTACHE_MAGNUM")
_GLASSES = ("KURT", "PRESCRIPTION_1", "PRESCRIPTION_2", "ROUND", "SUNGLASSES", "WAYFARERS")
_SENIOR_HAIR = ("SILVER_GRAY", "PLATINUM")
_HAIR_COLORS = ("AUBURN", "BLACK", "BLONDE", "BLONDE_GOLDEN", "BROWN", "BROWN_DARK", "RED")
_SKIN = ("TANNED", "YELLOW", "PALE", "LIGHT", "BROWN", "DARK_BROWN", "BLACK")
_CLOTHING = ("BLAZER_SHIRT", "BLAZER_SWEATER", "COLLAR_SWEATER", "GRAPHIC_SHIRT", "HOODIE",
             "SHIRT_CREW_NECK", "SHIRT_SCOOP_NECK", "SHIRT_V_NECK")
# Neutral expressions only: the full enums include CRY, VOMIT, X_DIZZY, etc.
_EYES = ("DEFAULT", "HAPPY", "SIDE", "SQUINT")
_EYEBROWS = ("DEFAULT", "DEFAULT_NATURAL", "FLAT_NATURAL", "RAISED_EXCITED_NATURAL",
             "UP_DOWN_NATURAL")
_MOUTHS = ("DEFAULT", "SERIOUS", "SMILE", "TWINKLE", "BIG_SMILE")


def ensure_illustrated_available() -> None:
    """Raise PortraitConfigError when the 'portrait' extra is not installed."""
    _import_avatars()


def _import_avatars():
    try:
        import python_avatars as pa
    except ImportError:
        raise PortraitConfigError(
            "install the 'portrait' extra: pip install 'synthpkg[portrait]'") from None
    return pa


class IllustratedBackend:
    mode = "illustrated"
    model = "python_avatars"

    def choose_parts(self, persona) -> dict:
        """Deterministic component choice from sex and age bracket (seeded per persona)."""
        pa = _import_avatars()
        _gender_word(persona.sex)
        bracket = age_bracket(persona.age)
        rng = random.Random(f"portrait:{persona.seed}")

        def pick(enum, names):
            return getattr(enum, rng.choice(names))

        female = persona.sex == "female"
        return {
            "top": pick(pa.HairType, _FEMALE_TOPS if female else _MALE_TOPS),
            "facial_hair": pa.FacialHairType.NONE if female
            else pick(pa.FacialHairType, _MALE_FACIAL_HAIR),
            "accessory": (pick(pa.AccessoryType, _GLASSES)
                          if rng.random() < _GLASSES_P[bracket] else pa.AccessoryType.NONE),
            "skin_color": pick(pa.SkinColor, _SKIN),
            "hair_color": pick(pa.HairColor, _SENIOR_HAIR if bracket == "senior" else _HAIR_COLORS),
            "clothing": pick(pa.ClothingType, _CLOTHING),
            "clothing_color": rng.choice(list(pa.ClothingColor)),
            "eyes": pick(pa.EyeType, _EYES),
            "eyebrows": pick(pa.EyebrowType, _EYEBROWS),
            "mouth": pick(pa.MouthType, _MOUTHS),
            "nose": rng.choice(list(pa.NoseType)),
        }

    def render(self, persona) -> bytes:
        pa = _import_avatars()
        return pa.Avatar(**self.choose_parts(persona)).render().encode("utf-8")


# --- photo backend (OpenAI / Azure OpenAI Images API) --------------------------------
_IMAGE_KEYS = {"provider", "model", "endpoint", "api_key_env", "size"}
_DEFAULT_KEY_ENV = {"openai": "OPENAI_API_KEY", "azure": "AZURE_API_KEY"}
_AZURE_API_VERSION = "2025-04-01-preview"
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PNG_TRAILER = b"IEND\xaeB`\x82"
_IMAGE_BLOCK_HINT = ("--portrait photo needs an 'image' block in --llm-config with keys "
                     "provider, model[, endpoint, api_key_env, size]")


def validate_image_config(block) -> dict:
    """Validate the ``image`` block of --llm-config; returns a normalised copy."""
    if not isinstance(block, dict):
        raise ValueError("llm-config image block must be an object")
    unknown = sorted(set(block) - _IMAGE_KEYS)
    if unknown:
        raise ValueError(f"llm-config image block has unknown keys: {', '.join(unknown)}")
    provider = block.get("provider")
    if provider not in _DEFAULT_KEY_ENV:
        raise ValueError("llm-config image.provider must be 'openai' or 'azure'")
    for key in ("model", "endpoint", "api_key_env", "size"):
        if key in block and (not isinstance(block[key], str) or not block[key].strip()):
            raise ValueError(f"llm-config image.{key} must be a non-empty string")
    if "model" not in block:
        raise ValueError("llm-config image.model is required")
    if provider == "azure" and "endpoint" not in block:
        raise ValueError("llm-config image.endpoint is required when image.provider is 'azure'")
    return {**block, "api_key_env": block.get("api_key_env", _DEFAULT_KEY_ENV[provider]),
            "size": block.get("size", "1024x1024")}


def image_config_from_llm_config(llm_config) -> dict:
    if not isinstance(llm_config, dict) or "image" not in llm_config:
        raise PortraitConfigError(_IMAGE_BLOCK_HINT)
    return validate_image_config(llm_config["image"])


def _import_openai():
    import openai
    return openai


def _is_complete_png(data: bytes) -> bool:
    return data.startswith(_PNG_SIGNATURE) and data.endswith(_PNG_TRAILER)


class PhotoBackend:
    mode = "photo"

    def __init__(self, cfg: dict, client_factory=None):
        self.cfg = validate_image_config(cfg)
        self.model = self.cfg["model"]
        self._factory = client_factory or self._default_client
        self._client = None
        self.last_request_id = None

    def _default_client(self):
        if self.cfg.get("endpoint"):
            reject_placeholder_endpoint(self.cfg["endpoint"])
        key_env = self.cfg["api_key_env"]
        key = os.environ.get(key_env)
        if not key:
            raise PortraitConfigError(f"missing credential: {key_env}")
        openai = _import_openai()
        if self.cfg["provider"] == "azure":
            return openai.AzureOpenAI(api_key=key, azure_endpoint=self.cfg["endpoint"],
                                      api_version=_AZURE_API_VERSION)
        return openai.OpenAI(api_key=key)

    def _generate(self, client, prompt: str) -> bytes:
        resp = client.images.generate(model=self.model, prompt=prompt,
                                      size=self.cfg["size"], n=1)
        b64 = resp.data[0].b64_json
        if not b64:
            raise PortraitError("image backend returned no b64_json payload "
                                "(dall-e models need response_format='b64_json'; use gpt-image-*)")
        data = base64.b64decode(b64)
        if not _is_complete_png(data):
            raise PortraitError("image backend returned a non-PNG or truncated payload")
        self.last_request_id = getattr(resp, "_request_id", None) or getattr(resp, "id", None)
        return data

    def render(self, persona) -> bytes:
        prompt = portrait_prompt(persona)
        if self._client is None:
            self._client = self._factory()
        try:
            return self._generate(self._client, prompt)
        except Exception:
            try:
                return self._generate(self._client, prompt)
            except Exception as exc:
                raise PortraitError(
                    f"image backend failed twice: {type(exc).__name__}: {exc}") from None


def portrait_cache_dir(output_dir: Path) -> Path:
    return Path(output_dir) / ".portrait_cache"


def cache_key(backend: PortraitBackend, persona, prompt: str | None) -> str:
    raw = (f"{backend.mode}|{backend.model}|{persona.id}|{persona.seed}|"
           f"{PORTRAIT_PROMPT_VERSION}|{prompt or ''}")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _write_sidecar(p_dir: Path, record: dict) -> None:
    (Path(p_dir) / PORTRAIT_SIDECAR).write_text(
        json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _log_image_usage(backend) -> None:
    """One usage-ledger line per rendered photo (no-op unless SYNTHPKG_USAGE_LOG is set)."""
    from privpkg.generator.narrative import _log_usage
    _log_usage(backend.cfg["provider"], backend.model, "image", None, None, False,
               images=1, size=backend.cfg["size"])


def write_portrait(p_dir: Path, persona, mode: str, backend: PortraitBackend,
                   cache_dir: Path | None) -> Path | None:
    if mode == "none":
        return None
    if mode not in PORTRAIT_FILES:
        raise PortraitConfigError(f"unknown portrait mode {mode!r}; expected one of {PORTRAIT_MODES}")
    out = Path(p_dir) / PORTRAIT_FILES[mode]
    if mode == "illustrated":
        out.write_bytes(backend.render(persona))
        _write_sidecar(p_dir, {"backend": "illustrated", "model": backend.model,
                               "prompt_version": PORTRAIT_PROMPT_VERSION})
        return out
    prompt = portrait_prompt(persona)
    key = cache_key(backend, persona, prompt)
    cached = Path(cache_dir) / f"{key}.png" if cache_dir is not None else None
    data, from_cache = None, False
    if cached is not None and cached.is_file():
        candidate = cached.read_bytes()
        if _is_complete_png(candidate):
            data, from_cache = candidate, True
    if data is None:
        if os.environ.get("SYNTHPKG_REQUIRE_STORY_CACHE") == "1":  # --strict-offline: replay only
            raise PortraitError(f"strict-offline replay: no cached portrait for persona {persona.name!r} "
                                f"({persona.id}); a replay needs a populated .portrait_cache")
        backend.last_request_id = None
        data = backend.render(persona)
        _log_image_usage(backend)
        if cached is not None:
            cached.parent.mkdir(parents=True, exist_ok=True)
            tmp = cached.with_suffix(".png.tmp")
            tmp.write_bytes(data)
            os.replace(tmp, cached)
    out.write_bytes(data)
    llm_trace.record("portrait", None, prompt, f"[image written to {out.name}]",
                     model_spec={"provider": backend.cfg["provider"], "model": backend.model},
                     model_id=backend.model, cached=from_cache, size=backend.cfg["size"])
    _write_sidecar(p_dir, {
        "backend": "photo", "model": backend.model, "size": backend.cfg["size"],
        "prompt": prompt, "prompt_version": PORTRAIT_PROMPT_VERSION, "cache_key": key,
        "request_id": None if from_cache else getattr(backend, "last_request_id", None),
        "from_cache": from_cache})
    return out
