"""List prices (USD per million tokens) and nominal cost of a call."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

DEFAULT_PRICES_PATH = Path(__file__).parent / "prices.yaml"


@dataclass(frozen=True)
class Price:
    input_per_m: float
    output_per_m: float
    verified: bool = False


def load_prices(path: Path | None = None) -> dict[str, Price]:
    path = Path(path) if path else DEFAULT_PRICES_PATH
    with path.open() as fh:
        raw = (yaml.safe_load(fh) or {}).get("prices")
    if not raw:
        raise ValueError(f"prices {path}: no 'prices' mapping")
    try:
        return {m: Price(float(p["input_per_m"]), float(p["output_per_m"]), bool(p.get("verified", False)))
                for m, p in raw.items()}
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"prices {path}: bad entry ({exc})") from exc


def usd(tokens_in: int | None, tokens_out: int | None, model: str, prices: dict) -> float | None:
    """Nominal cost (tokens x list price); None when the model has no verified price."""
    price = prices.get(model)
    if price is None or not price.verified:
        return None
    return ((tokens_in or 0) * price.input_per_m + (tokens_out or 0) * price.output_per_m) / 1e6
