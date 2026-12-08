"""What code can say about the documents without a model: expiry and contradiction checks, the
specification-against-offers table, lead time, vendors, sources, and removal of time periods that
no document states."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from amber.core.coordinator.facts import DocumentFacts, Fact, Offer, is_size_of_goods
from amber.core.coordinator.leads import Leads
from amber.core.coordinator.measure import judge

__all__ = ["Flag", "comparison_table", "drop_unsupported_durations", "find_flags", "report"]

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


def _is_listed(name: str, listed: Sequence[Fact]) -> bool:
    """Whether `name` mentions a maker the specification lists (by its first long word)."""
    text = name.casefold()
    return any(
        (words := re.findall(r"[\w-]{3,}", m.value.casefold())) and words[0] in text for m in listed
    )


def _no_listed_maker(facts: DocumentFacts, texts: Mapping[str, str]) -> Flag | None:
    """Offers exist and none of them mentions a maker the specification lists."""
    listed = [f for s in facts.specs for f in s.manufacturers]
    if not listed or not facts.offers:
        return None
    offered = " ".join(
        f"{texts.get(o.document_id, '')} {o.company.value if o.company else ''}"
        for o in facts.offers
    ).casefold()
    if _is_listed(offered, listed):
        return None
    names = "; ".join(dict.fromkeys(_clean(f.value) for f in listed))
    return Flag(
        "No offer in your documents is from a maker the specification lists. Ask "
        f"{names} for quotes, or confirm in writing that another make is allowed.",
        (listed[0],),
    )


# Units a size is quoted in, whatever the equipment; one family per line.
_SIZE_FAMILIES = (
    ("kVA", "MVA"),
    ("kW", "MW"),
    ("MBH", "MMBH", "MMBtu", "Btu/h", "BTUH"),
    ("hp",),
    ("gpm",),
    ("cfm",),
    ("tons?",),
)
_OFFER_PAPERS = frozenset({"quote", "bid", "submittal", "vendor_sheet", "datasheet"})


def _squash(text: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", text.casefold())


def _unmentioned_standards(facts: DocumentFacts, texts: Mapping[str, str]) -> Flag | None:
    """Standards the specification requires that no offer document names."""
    offered = _squash(
        " ".join(texts.get(o.document_id, "") for o in facts.offers if o.doc_type in _OFFER_PAPERS)
    )
    if not offered:
        return None
    missing = [
        f for s in facts.specs for f in s.standards if (w := _squash(f.value)) and w not in offered
    ]
    if not missing:
        return None
    names = list(dict.fromkeys(_clean(f.value) for f in missing))
    more = f" and {len(names) - 8} more" if len(names) > 8 else ""
    return Flag(
        "No offer document mentions these standards or codes the specification requires: "
        f"{'; '.join(names[:8])}{more}. Ask each bidder to confirm them in writing.",
        tuple(missing[:8]),
    )


def _against_question(facts: DocumentFacts) -> list[Flag]:
    """Where a quote is for something other than what the buyer typed."""
    asked, out = facts.asked, list[Flag]()
    for offer in facts.offers:
        if offer.doc_type not in _QUOTE_TYPES:
            continue
        name = _label(offer)
        pairs = (
            (asked.quantity, offer.quantity, r"\d+", "{asked} units; the {name} quotes {got}"),
            (asked.ship_to, offer.ship_to, r".+", "delivery to {asked}; the {name} says {got}"),
        )
        for wanted, stated, number, words in pairs:
            if not (wanted and stated):
                continue
            a, b = re.search(number, wanted.value), re.search(number, stated.value)
            if a and b and a.group() != b.group():
                said = words.format(asked=a.group(), got=b.group(), name=name)
                out.append(Flag(f"Your question says {said}. The checks used yours.", (stated,)))
        if asked.rating and offer.rating:
            if judge("rating", asked.rating.value, offer.rating.value, "unclear") == "unclear":
                continue
            if judge("rating", asked.rating.value, offer.rating.value, "no") == "no":
                out.append(
                    Flag(
                        f"Your question asks for {_clean(asked.rating.value)}; the {name} offers "
                        f"{_clean(offer.rating.value)}.",
                        (offer.rating,),
                    )
                )
    return out


def find_flags(facts: DocumentFacts, texts: Mapping[str, str], today: date) -> list[Flag]:
    flags: list[Flag] = []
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

    flags += _against_question(facts)

    for spec in facts.specs:
        text = texts.get(spec.document_id, "")
        for units in _SIZE_FAMILIES:
            any_of = rf"(?:{'|'.join(units)})(?![A-Za-z])"
            if re.search(rf"\d\s*{any_of}", text, re.IGNORECASE):
                continue
            label = units[0].removesuffix("s?")
            offered = [
                (o, o.rating)
                for o in facts.offers
                if o.rating and re.search(rf"\d\s*{any_of}", o.rating.value, re.IGNORECASE)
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

    if unlisted := _no_listed_maker(facts, texts):
        flags.append(unlisted)
    if silent := _unmentioned_standards(facts, texts):
        flags.append(silent)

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


def comparison_table(facts: DocumentFacts) -> str:
    if not facts.specs or not facts.offers:
        return ""
    offers = facts.offers[:_MAX_COLUMNS]
    head = ["Item", "Specification requires", *(_label(o) for o in offers)]
    lines = ["| " + " | ".join(head) + " |", "|" + " --- |" * len(head)]
    spec = facts.specs[0]
    rows: list[list[str]] = []
    equipment = spec.equipment.value if spec.equipment else ""
    marks = {"yes": "meets", "no": "**differs**", "unclear": "unclear"}

    def cell(fact: Fact, match: str) -> str:
        where = f"p.{fact.page}" if fact.checked else "from the photo"
        return f"{_clean(fact.value)}: {marks[match]} ({where})"

    sized = any(is_size_of_goods(n, equipment) for n in spec.requirements)
    if not sized and any(o.rating for o in offers):
        cells = [
            f"{_clean(o.rating.value)} (p.{o.rating.page})" if o.rating else "not found"
            for o in offers
        ]
        rows.append(["rating", "not stated in the specification", *cells])
    for name, required in spec.requirements.items():
        cells = [name, f"{_clean(required.value)} (p.{required.page})"]
        for offer in offers:
            if name in offer.values:
                cells.append(cell(*offer.values[name]))
            elif offer.rating and is_size_of_goods(name, equipment):
                match = judge(name, required.value, offer.rating.value, "unclear", required.quote)
                cells.append(cell(offer.rating, match))
            else:
                # nothing was read for it; the document may still say it
                cells.append("not found")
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


def _published_lead_times(leads: Leads | None) -> list[str]:
    if leads is None or not leads.lead_query:
        return []
    if not leads.lead_times:
        return [f"- A web search for “{leads.lead_query}” found no page stating a time."]
    return [
        "- Published on the web, not checked and not a quote for your order:",
        *(f"  - “{_clean(t.name)}” {_link(t.title, t.url)}" for t in leads.lead_times),
    ]


def _web(leads: Leads | None) -> list[str]:
    if leads is None:
        return ["- Amber did not look for further vendors: no web search is set up."]
    if not leads.queries:
        return [
            "- Amber ran no vendor search: no specification gave plain product words that could "
            "be sent to one."
        ]
    searched = "; ".join(f"“{q}”" for q in leads.queries)
    lines: list[str] = []
    if leads.vendors:
        lines.append(
            "- Public documents support the listed requirements for a named configuration:"
            if leads.document_checked
            else "- Found by web search and not checked. Confirm the specified build before use:"
        )
        lines += [f"  - {_clean(v.name)}: {_link(v.title, v.url)}" for v in leads.vendors]
    elif leads.pages:
        lines.append("- The web search returned these pages; no further company name was read:")
        lines += [f"  - {_link(title, url)}" for title, url in leads.pages]
    elif leads.error:
        lines.append(f"- The web search did not work: {leads.error}.")
    else:
        lines.append("- The search found no result that supported every stated requirement.")
    if leads.unverified:
        lines.append("- Unverified leads with insufficient document evidence:")
        lines.extend(f"  - {_link(title, url)}" for title, url in leads.unverified)
    lines.append(f"- Searched for: {searched}. Nothing else from your documents was sent.")
    return lines


def _vendors(facts: DocumentFacts, leads: Leads | None) -> list[str]:
    listed = [f for s in facts.specs for f in s.manufacturers]
    names = [_clean(f.value) for f in listed]
    lines: list[str] = []
    if names:
        lines.append(f"- Listed in the specification (p.{listed[0].page}): {', '.join(names)}.")
    others: dict[str, str] = {}
    sellers: dict[str, str] = {}
    for offer in facts.offers:
        maker = offer.maker if offer.maker and _is_listed(offer.maker.value, listed) else None
        if maker:
            if offer.company and not _is_listed(offer.company.value, listed):
                sellers[_clean(offer.company.value)] = _clean(maker.value)
        elif offer.company and not _is_listed(offer.company.value, listed):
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
    lines += [
        f"- {seller} offers {maker}, which the specification lists."
        for seller, maker in sellers.items()
    ]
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
        if offer.document_id in facts.visual_only:
            used.insert(0, "read from the image; no searchable text for text-based checks")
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
    if table := comparison_table(facts):
        parts.append("### Specification against what is offered\n" + table)
    if flags:
        rows: list[str] = []
        for flag in flags:
            pages = list(dict.fromkeys((f.document_id, f.page) for f in flag.sources))
            where = ", ".join(f"{_clean(titles.get(d, d))} p.{p}" for d, p in pages[:3])
            marks = " ".join(dict.fromkeys(m for f in flag.sources[:3] if (m := cite(f))))
            rows.append(f"- {flag.text}" + (f" ({where})" if where else "") + f" {marks}".rstrip())
        parts.append("### Checks on the documents\n" + "\n".join(rows))
    published = [] if documents_only else _published_lead_times(leads)
    parts.append("### Lead time\n" + "\n".join([*_lead_time(facts, today), *published]))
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


# a sentence ends here; "approx. 6" and "p. 2" are not ends
_SENTENCE_END = re.compile(r"(?<=;)\s+|(?<=[.!?])\s+(?=[A-Z(\[*\u201c\"])")
_MARKER = re.compile(r"^\s*(?:(?:[-*+]|\d+\.|#{1,6}|>)\s+)?")


_ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_HEADING = re.compile(r"^\s*#{1,6}\s")
_RULE = re.compile(r"^\s*(?:-{3,}|\*{3,})?\s*$")  # a blank line or a horizontal rule


def time_until(texts: Sequence[str], today: date) -> list[str]:
    """How far off each later date in `texts` is, counted here so an answer may say it."""
    found: set[date] = set()
    for text in texts:
        for match in _ISO_DATE.findall(text):
            try:
                found.add(date.fromisoformat(match))
            except ValueError:
                continue
    ahead = sorted(d for d in found if d > today)[:4]
    return [
        f"{d} is {(d - today).days} days (about {(d - today).days // 7} weeks) from today."
        for d in ahead
    ]


def drop_unsupported_durations(answer: str, evidence: Sequence[str]) -> str:
    """Take out every statement of a time period that none of `evidence` states. A whole sentence
    goes (a table cell reads "not stated"), so no placeholder or broken phrase is left. Only where
    that would leave a section with nothing in it are its lines kept, with the period blanked."""
    known = {p for text in evidence for m in _DURATION.finditer(text) for p in _periods(m)}

    def supported(text: str) -> bool:
        return all(_periods(m) <= known for m in _DURATION.finditer(text))

    def keep(found: re.Match[str]) -> str:
        return found.group(0) if supported(found.group(0)) else ""

    # How long ago something expired is arithmetic nobody asked for: drop the words, keep the
    # sentence ("roughly 9 months expired" reads "expired").
    answer = _ELAPSED.sub(keep, answer)

    def trimmed(line: str) -> str | None:
        if supported(line):
            return line
        if line.lstrip().startswith("|"):
            cells = line.split("|")
            return "|".join(c if supported(c) else " not stated " for c in cells)
        marker = _MARKER.match(line)
        head = marker.group(0) if marker else ""
        pieces = _SENTENCE_END.split(line[len(head) :])
        rest = " ".join(p for p in pieces if supported(p)).rstrip("; ")
        # a cut through bold text would leave its stars behind
        return head + rest if rest and rest.count("**") % 2 == 0 else None

    def blank(found: re.Match[str]) -> str:
        return found.group(0) if supported(found.group(0)) else "[period not in the documents]"

    sections: list[list[str]] = [[]]
    for line in answer.split("\n"):
        if _HEADING.match(line):
            sections.append([])
        sections[-1].append(line)
    lines: list[str] = []
    for section in sections:
        kept = [(line, trimmed(line)) for line in section]
        said = [new for old, new in kept if not (_HEADING.match(old) or _RULE.match(old))]
        emptied = bool(said) and all(new is None for new in said)
        for old, new in kept:
            if new is not None:
                lines.append(new)
            elif emptied:
                lines.append(_DURATION.sub(blank, old))
    return "\n".join(lines)
