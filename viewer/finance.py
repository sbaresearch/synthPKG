"""Money of one persona (GET /finance): spending per category and month, income, merchants, salary and job changes."""
from __future__ import annotations

from collections import Counter

from rdflib import RDF, Graph, Literal

from privpkg.namespaces import PRIVPKG, SCHEMA
from viewer.graph import GraphStore, _local, iso_day

TOP_MERCHANTS = 20


def month_range(first: str, last: str) -> list[str]:
    """Every YYYY-MM from ``first`` to ``last`` inclusive, gaps included."""
    y, m = int(first[:4]), int(first[5:7])
    out = []
    while f"{y:04d}-{m:02d}" <= last:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _transactions(g: Graph) -> list[dict]:
    out = []
    for t in sorted(g.subjects(RDF.type, PRIVPKG.Transaction), key=str):
        day, price = iso_day(g.value(t, SCHEMA.orderDate)), g.value(t, SCHEMA.price)
        try:
            amount = float(price) if price is not None else None
        except (TypeError, ValueError):
            amount = None
        if day is None or amount is None:
            continue
        merchants = sorted((m for m in g.objects(t, PRIVPKG.involvesEntity) if (m, RDF.type, PRIVPKG.Merchant) in g), key=str)
        out.append({"id": str(t), "day": day, "amount": amount,
                    "category": str(g.value(t, PRIVPKG.transactionCategory) or "uncategorised"),
                    "income": g.value(t, PRIVPKG.incomeTransaction) == Literal(True),
                    "merchant": merchants[0] if merchants else None})
    return out


def _merchants(store: GraphStore, txs: list[dict]) -> list[dict]:
    by: dict = {}
    for t in txs:
        if t["merchant"] is not None:
            by.setdefault(t["merchant"], []).append(t)
    rows = []
    for m, items in by.items():
        category = min(Counter(i["category"] for i in items).items(), key=lambda kv: (-kv[1], kv[0]))[0]
        rows.append({"id": str(m), "name": store._label(m) or _local(str(m)), "count": len(items),
                     "sum": round(sum(i["amount"] for i in items), 2), "category": category})
    rows.sort(key=lambda r: (-r["count"], -r["sum"], r["name"]))
    return rows[:TOP_MERCHANTS]


def _job_changes(g: Graph) -> list[dict]:
    out = []
    for e in g.subjects(RDF.type, PRIVPKG.LifeEvent):
        day = iso_day(g.value(e, PRIVPKG.lifeEventDate))
        if day and str(g.value(e, PRIVPKG.lifeEventType) or "") == "job_change":
            out.append({"id": str(e), "date": day})
    return sorted(out, key=lambda x: (x["date"], x["id"]))


def _compute(store: GraphStore, pid: str, sources: list[str]) -> dict:
    g = store.persona_graph(pid, sources)
    txs = _transactions(g)
    months = month_range(min(t["day"] for t in txs)[:7], max(t["day"] for t in txs)[:7]) if txs else []
    index = {m: i for i, m in enumerate(months)}
    income, spending = [0.0] * len(months), [0.0] * len(months)
    by_category: dict[str, list[float]] = {}
    for t in txs:
        i = index[t["day"][:7]]
        if t["income"]:
            income[i] += t["amount"]
            continue
        spending[i] += t["amount"]
        by_category.setdefault(t["category"], [0.0] * len(months))[i] += t["amount"]
    r2 = lambda xs: [round(x, 2) for x in xs]
    return {
        "months": months,
        "by_category": [{"category": c, "values": r2(v)} for c, v in sorted(by_category.items())],
        "income": r2(income), "spending": r2(spending),
        "merchants": _merchants(store, txs),
        "salary": [{"id": t["id"], "date": t["day"], "amount": t["amount"]} for t in sorted(txs, key=lambda t: (t["day"], t["id"])) if t["income"]],
        "job_changes": _job_changes(g),
    }


def finance(store: GraphStore, pid: str, sources: list[str]) -> dict:
    """Cached per (persona, sources) until store.load()."""
    key = ("finance", pid, tuple(sources))
    if key not in store.cache:
        store.cache[key] = _compute(store, pid, sources)
    return store.cache[key]
