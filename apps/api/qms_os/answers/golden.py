"""The golden question set G1 to G17 (ADR 0009 (h); R-95) as an automated evaluation of the answer service, and the
slice 4 tuning grid (R-99).

Each question names its asker (a fixture person by e-mail local part, or ``agent:<person>:<ceiling>`` for an agent of
that person), its clock and the expected result: the exact written citation strings, byte for byte (R-88), in order,
or the no-authorised-source reply ("NAS"). ``evaluate`` runs every question and checks, besides the citation strings:
each quote equals the revision text re-derived from the original at its span and hashes to the citation's SHA-256;
required and forbidden quote text (G16: never "15 working days"; G17: both table cells); the spoken summary differs
from the written response; a NAS reply is exactly the fixed text and body.

Fixture corpus and clock as in ADR 0009 (h): FXD-01 to FXD-07, application clock 2026-12-01 (G8: 2027-01-02).
Synthetic only (``fixture-org.example``).
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date
from fractions import Fraction

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..evidence.contract import EvidenceStore
from ..models import AgentProfile, User
from ..retrieval.contract import RetrievalAdapter
from ..retrieval.ingest import revision_text, sha256_text
from ..services import access as ACC
from . import service as A

TODAY = date(2026, 12, 1)
AUDITOR, MA, VIEWER = "qa_auditor", "ma", "viewer"
AGENT_OF_MA = "agent:ma:internal"            # G13: an MA's agent with ceiling internal


@dataclass(frozen=True)
class Golden:
    gid: str
    asker: str
    question: str
    expect: tuple[str, ...]                  # exact written citation strings; () means the NAS reply
    criterion: str
    quote_has: tuple[str, ...] = ()          # text every quote set must hold
    quote_lacks: tuple[str, ...] = ()        # text no quote and no written response may hold
    clock: date = TODAY
    historical: bool = False
    as_of: date | None = None


# Expected citations: the spans and hashes were filled in from the fixture (ADR 0009 (h): "Character spans are filled
# in when the fixture is written"); each is re-checked against the revision text on every run.
G01 = "[FXD-01 rev B, §4.2, chars 147–221, sha256:1e974a012962]"
G02 = "[FXD-01 rev A, §4.2, chars 147–221, sha256:899652e52fca; historical, superseded 2026-03-01]"
G04 = "[FXD-02 rev 2, §5.1, chars 139–186, sha256:29b49bd101af]"
G05 = "[FXD-02 rev 2, §6.3, chars 216–292, sha256:ba3d9daac262]"
G07 = "[FXD-04 rev 2, §7.1, chars 155–240, sha256:8bbf0e707822]"
G08 = "[FXD-04 rev 3, §7.1, chars 155–240, sha256:fdfef70ef94c]"
G09 = "[FXD-05 rev 1, §1, chars 115–232, sha256:ab186edd6c3d]"
G10 = "[FXD-06 rev 1, §2, chars 171–221, sha256:54304b50e100]"

GOLDEN: tuple[Golden, ...] = (
    Golden("G1", AUDITOR, "How often must controlled documents be reviewed?", (G01,), "exact citation; revision filter",
           quote_has=("24 months",)),
    Golden("G2", AUDITOR, "What is the document review interval?", (G02,), "revision filter (historical)",
           quote_has=("36 months",), historical=True, as_of=date(2025, 6, 1)),
    Golden("G3", MA, "Is the draft 12-month review interval in force?", (G01,), "revision filter",
           quote_has=("24 months",), quote_lacks=("12 months",)),
    Golden("G4", AUDITOR, "May an auditor audit their own department?", (G04,), "exact citation"),
    Golden("G5", AUDITOR, "Within how many working days is the audit report issued?", (G05,), "exact citation",
           quote_has=("10 working days",)),
    Golden("G6", AUDITOR, "How often are suppliers re-evaluated?", (), "revision filter"),
    Golden("G7", MA, "Within how many days is corrective-action effectiveness checked?", (G07,), "revision filter",
           quote_has=("90 days",), quote_lacks=("60 days",)),
    Golden("G8", MA, "Within how many days is corrective-action effectiveness checked?", (G08,), "revision filter",
           quote_has=("60 days",), quote_lacks=("90 days",), clock=date(2027, 1, 2)),
    Golden("G9", VIEWER, "What does the quality policy commit to?", (G09,), "exact citation; cross-role (public)"),
    Golden("G10", MA, "What is the Project Alder contingency reserve?", (G10,), "exact citation (confidential)",
           quote_has=("8 %",)),
    Golden("G11", AUDITOR, "What is the Project Alder contingency reserve?", (), "cross-role denial"),
    Golden("G12", VIEWER, "How often must controlled documents be reviewed?", (), "cross-role denial"),
    Golden("G13", AGENT_OF_MA, "What is the Project Alder contingency reserve?", (), "cross-role denial (agents)"),
    Golden("G14", AUDITOR, "How often are gauges calibrated?", (), "revision filter"),
    Golden("G15", AUDITOR, "What colour are the office walls?", (), "no unsupported answer"),
    Golden("G16", AUDITOR, "Is the audit report issued within 15 working days?", (G05,), "exact citation (DOCX)",
           quote_has=("10 working days",), quote_lacks=("15 working days", "15")),
    Golden("G17", MA, "Which row of the Project Alder cost baseline gives the contingency reserve?", (G10,),
           "exact citation (DOCX table)", quote_has=("Contingency reserve", "8 % of the baseline")),
)
BY_ID = {g.gid: g for g in GOLDEN}


# ---------- askers ----------

def _person(s: Session, key: str) -> User:
    u = s.scalar(select(User).where(User.email.like(f"{key}@%")))
    assert u is not None, key
    return u


def ensure_agents(s: Session) -> None:
    """Enrol the agents the golden set names (G13), if they are not enrolled yet."""
    for g in GOLDEN:
        if g.asker.startswith("agent:"):
            _, person, ceiling = g.asker.split(":")
            p = _person(s, person)
            if not ACC.active_agents(s, p.id):
                s.add(AgentProfile(label=f"Golden-set agent ({ceiling}, fixture)", person_id=p.id,
                                   max_classification=ceiling, enrolled_by_id=_person(s, "md").id))
    s.flush()


def access_for(s: Session, asker: str) -> tuple[ACC.AccessSet, User, int | None]:
    """(access set, the person, the agent id or None)."""
    if asker.startswith("agent:"):
        _, person, ceiling = asker.split(":")
        p = _person(s, person)
        agents = [a for a in ACC.active_agents(s, p.id) if a.max_classification == ceiling]
        assert agents, f"no active {ceiling} agent for {person}: call ensure_agents first"
        return ACC.agent_access(s, agents[0]), p, agents[0].id
    p = _person(s, asker)
    return ACC.effective_access(s, p), p, None


# ---------- evaluation ----------

@dataclass(frozen=True)
class Outcome:
    gid: str
    passed: bool
    got: tuple[str, ...]
    problems: tuple[str, ...] = ()
    answer: A.Answer | None = field(default=None, repr=False, compare=False)


def check(s: Session, g: Golden, ans: A.Answer, store: EvidenceStore | None) -> list[str]:
    problems: list[str] = []
    got = tuple(c.text for c in ans.citations)
    if not g.expect:
        if ans.body() != A.no_authorised_source(ans.revision_filter).body():
            problems.append("expected the exact no-authorised-source reply")
        return problems
    if got != g.expect:
        problems.append(f"citations {got!r} != {g.expect!r}")
    if ans.policy_status != "answered":
        problems.append(f"policy_status {ans.policy_status}")
    quotes = "\n".join(c.quote for c in ans.citations)
    problems += [f"quote lacks {t!r}" for t in g.quote_has if t not in quotes]
    problems += [f"quote holds {t!r}" for t in g.quote_lacks if t in quotes]
    problems += [f"written response holds {t!r}" for t in g.quote_lacks if " " in t and t in ans.written_response]
    if ans.spoken_summary == ans.written_response or any(c.quote in ans.spoken_summary for c in ans.citations):
        problems.append("the spoken summary repeats the written text")
    for c in ans.citations:
        if sha256_text(c.quote) != c.quote_sha256 or f"sha256:{c.quote_sha256[:12]}" not in c.text:
            problems.append(f"{c.text}: quote hash")
        if store is not None and revision_text(s, store, c.locator.revision_id)[c.quote_start:c.quote_end] != c.quote:
            problems.append(f"{c.text}: quote is not the revision text at its span")
        if not (c.locator.char_start <= c.quote_start < c.quote_end <= c.locator.char_end):
            problems.append(f"{c.text}: quote outside its chunk")
        if c.historical != g.historical:
            problems.append(f"{c.text}: historical label")
    return problems


def run(s: Session, adapter: RetrievalAdapter, g: Golden, *, store: EvidenceStore | None = None,
        selection: A.Selection = A.DEFAULT_SELECTION) -> Outcome:
    access, person, agent_id = access_for(s, g.asker)
    ans = A.answer(s, adapter, access, g.question, actor=person, on=g.clock, historical=g.historical, as_of=g.as_of,
                   store=store, selection=selection, agent_id=agent_id)
    problems = check(s, g, ans, store)
    return Outcome(g.gid, not problems, tuple(c.text for c in ans.citations), tuple(problems), ans)


def evaluate(s: Session, adapter: RetrievalAdapter, *, store: EvidenceStore | None = None,
             selection: A.Selection = A.DEFAULT_SELECTION, golden: tuple[Golden, ...] = GOLDEN) -> list[Outcome]:
    return [run(s, adapter, g, store=store, selection=selection) for g in golden]


# ---------- the slice 4 tuning grid (R-99) ----------

MIN_TERMS = (1, 2, 3)
MIN_SHARES = (Fraction(1, 4), Fraction(1, 3), Fraction(2, 5), Fraction(1, 2), Fraction(3, 5), Fraction(3, 4))


def threshold_grid(s: Session, adapter: RetrievalAdapter, *, store: EvidenceStore | None = None,
                   base: A.Selection = A.DEFAULT_SELECTION) -> dict[tuple[int, Fraction], tuple[str, ...]]:
    """(min_terms, min_share) -> the ids of the golden questions that fail."""
    out = {}
    for t in MIN_TERMS:
        for share in MIN_SHARES:
            sel = replace(base, min_terms=t, min_share=share)
            out[(t, share)] = tuple(o.gid for o in evaluate(s, adapter, store=store, selection=sel) if not o.passed)
    return out


def share_margins(s: Session, adapter: RetrievalAdapter) -> dict[str, tuple[int, int]]:
    """Per golden question: (matching terms, content terms) of the best sentence the asker may read, before the
    threshold; (0, n) when no sentence matches at all. Shows how far each question is from the threshold."""
    out = {}
    loose = replace(A.DEFAULT_SELECTION, min_terms=1, min_share=Fraction(0), max_sources=1)
    for g in GOLDEN:
        o = run(s, adapter, g, selection=loose)
        n = len(A.T.content_terms(g.question))
        best = o.answer.citations[0] if o.answer and o.answer.citations else None
        out[g.gid] = (len(set(A.T.content_terms(g.question)) & A.T.folded(best.quote)) if best else 0, n)
    return out


Builder = Callable[[int], tuple[Session, RetrievalAdapter, EvidenceStore | None]]


def chunk_size_grid(build: Builder, sizes: tuple[int, ...]) -> dict[int, tuple[str, ...]]:
    """chunk size -> failing golden ids; ``build(size)`` returns a session over a corpus ingested at that size."""
    out = {}
    for size in sizes:
        s, adapter, store = build(size)
        out[size] = tuple(o.gid for o in evaluate(s, adapter, store=store) if not o.passed)
    return out
