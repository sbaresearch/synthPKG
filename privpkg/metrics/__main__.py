"""CLI for the metric registry: ``python -m privpkg.metrics list [--form F]``."""
from __future__ import annotations

import argparse

from . import ALL_METRICS


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m privpkg.metrics")
    sub = ap.add_subparsers(dest="command", required=True)
    lp = sub.add_parser("list", help="list every registered metric")
    lp.add_argument("--form", default=None,
                    choices=["requires", "forbids", "intra_domain", "lexical",
                             "referential"],
                    help="only metrics of this constraint form")
    args = ap.parse_args(argv)

    metrics = ALL_METRICS
    if args.form:
        metrics = [m for m in metrics if m.form == args.form]
    for m in metrics:
        print(f"{m.id}  [{m.form}]  {m.name}  (key: {m.key})")
        if m.obligation:
            print(f"    obligation:  {m.obligation}")
        if m.backbone_event_type:
            print(f"    backbone:    {m.backbone_event_type} "
                  f"(projections: {', '.join(m.participating_projections)})")
        print(f"    numerator:   {m.numerator}")
        print(f"    denominator: {m.denominator}")


if __name__ == "__main__":
    main()
