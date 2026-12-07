"""What code can say about the documents without a model: expiry and contradiction checks, the
specification-against-offers table, lead time, vendors, sources, and removal of time periods that
no document states."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from amber.core.coordinator.facts import DocumentFacts, Fact, Offer
from amber.core.coordinator.leads import Leads

__all__ = ["Flag", "drop_unsupported_durations", "find_flags", "report"]

_QUOTE_TYPES = ("quote", "bid")
_KINDS = {
    "quote": "quote",
    "bid": "bid",
    "nameplate": "nameplate",
    "vendor_sheet": "datasheet",
    "datasheet": "datasheet",
    "submittal": "submittal",
    "web": "web page",
}
_FORBIDDEN = re.compile(
    r"\b(approved|rejected|acceptable|equivalent|qualified|guaranteed|awarded|accepted)\b",
    re.IGNORECASE,
)
_MAX_ROWS = 30
_MAX_COLUMNS = 4


@dataclass(frozen=True)
class Flag:
    text: str
    sources: tuple[Fact, ...] = ()


def _clean(text: str) -> str:
    """Document words, safe inside an Amber statement and a Markdown table cell."""
    return _FORBIDDEN.sub("[…]", " ".join(text.split())).replace("|", "/")


def _label(offer: Offer) -> str:
    who = offer.company.value if offer.company else offer.title
    return _clean(f"{who} {_KINDS.get(offer.doc_type, 'document')}")


def _names(plural: str, goods: str) -> bool:
    word = plural.casefold().split()[-1].rstrip("s")
    return word in goods.casefold() or word in ("unit", "set", "item")


def _differences(facts: DocumentFacts) -> dict[str, tuple[Fact, list[tuple[Offer, Fact]]]]:
    out: dict[str, tuple[Fact, list[tuple[Offer, Fact]]]] = {}
    for spec in facts.specs:
        for name, required in spec.requirements.items():
            offered = [
                (o, o.values[name][0])
                for o in facts.offers
                if name in o.values and o.values[name][1] == "no"
            ]
            if offered:
                out[name] = (required, offered)
    return out


def find_flags(facts: DocumentFacts, texts: Mapping[str, str], today: date) -> list[Flag]:
    flags: list[Flag] = []
    transformer = any(
        s.equipment and "transformer" in s.equipment.value.casefold() for s in facts.specs
    )
    for offer in facts.offers:
        if offer.doc_type not in _QUOTE_TYPES:
            continue
        name = _label(offer)
        expired = offer.expired(today)
        if expired and offer.quote_date:
            periods = "; ".join(f"the {n}-day period ended {last}" for n, last, _ in expired)
            flags.append(
                Flag(
                    f"The {name} has expired. It is dated {offer.quote_date.value} and "
                    f"{periods} (today is {today}). Ask for a current quote.",
                    (offer.quote_date, *(f for _, _, f in expired)),
                )
            )
        elif offer.validity and offer.quote_date is None:
            flags.append(
                Flag(
                    f"The {name} states a validity period but no date that could be read, so "
                    "expiry cannot be checked.",
                    tuple(f for _, f in offer.validity),
                )
            )
        if len(offer.validity) > 1:
            periods = " and ".join(f"{n} days (p.{f.page})" for n, f in offer.validity)
            flags.append(
                Flag(
                    f"The {name} gives two different validity periods: {periods}.",
                    tuple(f for _, f in offer.validity),
                )
            )
        count = re.search(r"\d+", offer.quantity.value) if offer.quantity else None
        goods = " ".join(
            [offer.quantity.quote if offer.quantity else ""]
            + [s.equipment.value for s in facts.specs if s.equipment]
        )
        # Only a plural naming the goods counts ("Transformers"), not any plural ("windings").
        plural = next((p for p in offer.plural_references if _names(p.value, goods)), None)
        if offer.quantity and count and int(count.group()) == 1 and plural:
            flags.append(
                Flag(
                    f"The {name} quotes quantity 1 but refers to “{_clean(plural.value)}” in the "
                    "plural. Confirm how many units are quoted.",
                    (offer.quantity, plural),
                )
            )
        exempt = [f for m, f in offer.tax if m == "exempt"]
        added = [f for m, f in offer.tax if m == "may_be_added"]
        if exempt and added:
            flags.append(
                Flag(
                    f"The {name} contradicts itself on tax: “{_clean(exempt[0].quote)}” and "
                    f"“{_clean(added[0].quote)}”.",
                    (exempt[0], added[0]),
                )
            )
        text = texts.get(offer.document_id, "")
        if transformer and not re.search(r"\bDOE\b|10\s*CFR|efficien", text, re.IGNORECASE):
            flags.append(
                Flag(
                    f"The {name} does not address DOE efficiency compliance: nothing in "
                    f"{_clean(offer.title)} mentions DOE, 10 CFR or efficiency."
                )
            )

    for spec in facts.specs:
        text = texts.get(spec.document_id, "")
        for units, label in ((("kVA", "MVA"), "kVA"), (("kW", "MW"), "kW")):
            if re.search(rf"\d\s*(?:{'|'.join(units)})\b", text, re.IGNORECASE):
                continue
            offered = [
                (o, o.rating)
                for o in facts.offers
                if o.rating and re.search(rf"(?:{'|'.join(units)})\b", o.rating.value, re.I)
            ]
            if offered:
                shown = ", ".join(f"{_clean(r.value)} ({_label(o)})" for o, r in offered)
                flags.append(
                    Flag(
                        f"The specification does not state the {label} rating, so the offered "
                        f"size cannot be checked against it: {shown}. Add the {label} to the "
                        "specification.",
                        tuple(r for _, r in offered),
                    )
                )

    if changes := _differences(facts):
        listed = "; ".join(
            f"{name} (required {_clean(required.value)}, offered "
            f"{_clean(' / '.join(dict.fromkeys(f.value for _, f in offered)))})"
            for name, (required, offered) in changes.items()
        )
        flags.append(
            Flag(
                "No document gives the cost or lead-time effect of building to the specification "
                f"instead of what is offered: {listed}. Both are undeterminable until a vendor "
                "quotes the specified build.",
                tuple(required for required, _ in changes.values()),
            )
        )
    return flags


def _table(facts: DocumentFacts) -> str:
    if not facts.specs or not facts.offers:
        return ""
    offers = facts.offers[:_MAX_COLUMNS]
    head = ["Item", "Specification requires", *(_label(o) for o in offers)]
    lines = ["| " + " | ".join(head) + " |", "|" + " --- |" * len(head)]
    spec = facts.specs[0]
    rows: list[list[str]] = []
    stated = any(re.search(r"rating|kva|\bkw\b", n) for n in spec.requirements)
    if not stated and any(o.rating for o in offers):
        cells = [
            f"{_clean(o.rating.value)} (p.{o.rating.page})" if o.rating else "not stated"
            for o in offers
        ]
        rows.append(["rating", "not stated in the specification", *cells])
    marks = {"yes": "meets", "no": "**differs**", "unclear": "unclear"}
    for name, required in spec.requirements.items():
        cells = [name, f"{_clean(required.value)} (p.{required.page})"]
        for offer in offers:
            if name in offer.values:
                fact, match = offer.values[name]
                where = f"p.{fact.page}" if fact.checked else "from the photo"
                cells.append(f"{_clean(fact.value)}: {marks[match]} ({where})")
            else:
                cells.append("not stated")
        rows.append(cells)
    lines += ["| " + " | ".join(r) + " |" for r in rows[:_MAX_ROWS]]
    if len(rows) > _MAX_ROWS:
        lines.append(f"\n{len(rows) - _MAX_ROWS} more requirements are not shown.")
    return "\n".join(lines)


def _lead_time(facts: DocumentFacts, today: date) -> list[str]:
    stated = [(o, f) for o in facts.offers for f in o.lead_times]
    lines: list[str] = []
    firm = [
        (o, f)
        for o, f in stated
        if not o.expired(today) and o.values and all(m == "yes" for _, m in o.values.values())
    ]
    if firm:
        lines += [
            f"- The {_label(o)} states {_clean(f.value)} (p.{f.page}). This is the vendor's own "
            "statement."
            for o, f in firm
        ]
        return lines
    lines.append(
        "**Cannot be determined from the documents** for a unit that meets the specification."
    )
    if not stated:
        lines.append("- No document states a delivery or lead time.")
        return lines
    for offer, fact in stated:
        why: list[str] = []
        if differing := [n for n, (_, m) in offer.values.items() if m == "no"]:
            why.append(
                "it is for a unit that differs from the specification on "
                + ", ".join(differing[:4])
                + (" and more" if len(differing) > 4 else "")
            )
        if offer.expired(today):
            why.append("the offer has expired")
        if not why:
            why.append("the documents do not show that this unit meets the specification")
        lines.append(
            f"- The {_label(offer)} says “{_clean(fact.quote)}” (p.{fact.page}), but "
            f"{'; also '.join(why)}."
        )
    return lines


def _link(title: str, url: str) -> str:
    words = " ".join(re.sub(r"[\[\]|]", " ", title).split())
    return f"[{_clean(words[:90]) or url}]({url.replace(' ', '%20').replace(')', '%29')})"


def _web(leads: Leads | None) -> list[str]:
    if leads is None:
        return ["- Amber did not look for further vendors: no web search is set up."]
    if not leads.queries:
        return [
            "- Amber did not search the web: the specification names no equipment it can search "
            "for."
        ]
    searched = "; ".join(f"“{q}”" for q in leads.queries)
    lines: list[str] = []
    if leads.vendors:
        lines.append(
            "- Found by web search and not checked. Confirm that each offers the specified build "
            "before use:"
        )
        lines += [f"  - {_clean(v.name)}: {_link(v.title, v.url)}" for v in leads.vendors]
    elif leads.pages:
        lines.append("- The web search returned these pages; no further company name was read:")
        lines += [f"  - {_link(title, url)}" for title, url in leads.pages]
    else:
        lines.append(f"- The web search did not work: {leads.error}.")
    lines.append(f"- Searched for: {searched}. Nothing else from your documents was sent.")
    return lines


def _vendors(facts: DocumentFacts, leads: Leads | None) -> list[str]:
    listed = [f for s in facts.specs for f in s.manufacturers]
    names = [_clean(f.value) for f in listed]
    lines: list[str] = []
    if names:
        lines.append(f"- Listed in the specification (p.{listed[0].page}): {', '.join(names)}.")
    known = " ".join(names).casefold()
    others: dict[str, str] = {}
    for offer in facts.offers:
        if offer.company and offer.company.value.casefold() not in known:
            name = _clean(offer.company.value)
            kind = _KINDS.get(offer.doc_type, "document")
            same = next((n for n in others if n.casefold() == name.casefold()), name)
            others[same] = f"{others[same]}, {kind}" if same in others else kind
    if others:
        head = (
            "Named in your documents but not on that list"
            if names
            else ("The specification lists no makers; your documents name")
        )
        lines.append(f"- {head}: " + "; ".join(f"{n} ({k})" for n, k in others.items()) + ".")
    return lines + (_web(leads) if facts.specs else [])


def _sources(facts: DocumentFacts, titles: Mapping[str, str]) -> list[str]:
    lines: list[str] = []
    for spec in facts.specs:
        lines.append(
            f"- {_clean(spec.title)}: requirements read: {len(spec.requirements)}; "
            f"makers listed: {len(spec.manufacturers)}."
        )
    for offer in facts.offers:
        used = [f"specification items compared: {len(offer.values)}"] if offer.values else []
        if offer.quote_date or offer.validity or offer.tax:
            used.append("commercial terms checked")
        if offer.lead_times:
            used.append("lead-time statement")
        if offer.rating:
            used.append(f"size {_clean(offer.rating.value)}")
        lines.append(
            f"- {_clean(offer.title)}: "
            + (", ".join(used) or "nothing in it answers a specification requirement")
            + "."
        )
    lines += [
        f"- {_clean(titles.get(did, did))}: not used, {why}." for did, why in facts.unread.items()
    ]
    return lines


def report(
    facts: DocumentFacts,
    flags: Sequence[Flag],
    titles: Mapping[str, str],
    today: date,
    *,
    leads: Leads | None,
    cite: Callable[[Fact], str],
    documents_only: bool = False,
) -> str:
    """The part of the answer written by code. Empty when there was nothing to read.
    `documents_only` leaves out what needs the later work (vendors) and the source list."""
    if not (facts.specs or facts.offers):
        if documents_only or not facts.unread:
            return ""
        return "### Sources used\n" + "\n".join(_sources(facts, titles))
    parts: list[str] = []
    if table := _table(facts):
        parts.append("### Specification against what is offered\n" + table)
    if flags:
        rows: list[str] = []
        for flag in flags:
            pages = list(dict.fromkeys((f.document_id, f.page) for f in flag.sources))
            where = ", ".join(f"{_clean(titles.get(d, d))} p.{p}" for d, p in pages[:3])
            marks = " ".join(dict.fromkeys(m for f in flag.sources[:3] if (m := cite(f))))
            rows.append(f"- {flag.text}" + (f" ({where})" if where else "") + f" {marks}".rstrip())
        parts.append("### Checks on the documents\n" + "\n".join(rows))
    parts.append("### Lead time\n" + "\n".join(_lead_time(facts, today)))
    if documents_only:
        return "\n\n".join(parts)
    if vendors := _vendors(facts, leads):
        parts.append("### Vendors\n" + "\n".join(vendors))
    parts.append("### Sources used\n" + "\n".join(_sources(facts, titles)))
    return "\n\n".join(parts)


_DURATION = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)?)(?:\s*(?:-|\u2013|\u2014|to|or)\s*(\d+(?:\.\d+)?))?\s*\)?\s*\+?[\s-]*"
    r"(?:business[\s-]+|working[\s-]+|calendar[\s-]+)?(day|week|month)s?\b",
    re.IGNORECASE,
)


_HEDGE = r"(?:(?:by|roughly|about|approximately|around|over|nearly|almost|more than|some)\s+)*"
_ELAPSED = re.compile(
    rf"(?:{_HEDGE}{_DURATION.pattern}\s+(?=(?:expired|out of date|past)\b))"
    rf"|(?:(?<=expired)\s+{_HEDGE}{_DURATION.pattern}(?:\s+ago)?)",
    re.IGNORECASE,
)


def _periods(match: re.Match[str]) -> set[tuple[str, str]]:
    unit = match.group(3).lower()
    return {(n, unit) for n in match.group(1, 2) if n}


def drop_unsupported_durations(answer: str, evidence: Sequence[str]) -> str:
    """Replace every time period that none of `evidence` states."""
    known = {p for text in evidence for m in _DURATION.finditer(text) for p in _periods(m)}

    def keep(found: re.Match[str]) -> str:
        period = _DURATION.search(found.group(0))
        return found.group(0) if period and _periods(period) <= known else ""

    # How long ago something expired is arithmetic nobody asked for: drop the words, keep the
    # sentence ("roughly 9 months expired" reads "expired").
    answer = _ELAPSED.sub(keep, answer)
    return _DURATION.sub(
        lambda m: m.group(0) if _periods(m) <= known else "[time not stated in any document]",
        answer,
    )
