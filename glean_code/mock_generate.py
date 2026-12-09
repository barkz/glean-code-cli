"""Generate a fictional mock corpus for chosen source types.

`/generate-mock-data --type slack,jira` writes a JSON corpus in the format
mock_corpus._load_file reads (docs/MOCK_CORPUS.md#file-format), so pointing
`mock_corpus_path` at it swaps the built-in Acme corpus for one shaped like the
sources a particular audience uses — Outlook and SharePoint for one demo,
GitHub and Jira for another.

Everything is fictional and deterministic: the same types, count, company and
seed always produce the same file, so a demo can be rebuilt exactly. Email
addresses use the reserved `.example` top-level domain, so a generated address
can never belong to anyone.
"""
from __future__ import annotations

import json
import random
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import CONFIG_DIR

DATA_DIR = CONFIG_DIR / "mock-data"
DEFAULT_COUNT = 12
MAX_COUNT = 200
DEFAULT_SEED = 1
DEFAULT_COMPANY = "Northwind"


# -------------------- fictional people --------------------

_FIRST = ["Ada", "Bram", "Chioma", "Diego", "Elif", "Farah", "Goran", "Hana",
          "Ines", "Jonas", "Kenji", "Leila", "Mateo", "Noor", "Oskar", "Priya"]
_LAST = ["Abara", "Brandt", "Castillo", "Dimitrov", "Eriksen", "Fujita", "Gallo",
         "Haddad", "Ivanova", "Jansen", "Kowal", "Laine", "Moreau", "Nakamura"]
_ROLES = [
    ("Director of Engineering", "Engineering"), ("Staff Engineer", "Platform"),
    ("Product Manager", "Product"), ("SRE Lead", "Infrastructure"),
    ("Security Engineer", "Security"), ("Account Executive", "Sales"),
    ("Customer Success Manager", "Customer Success"), ("Finance Partner", "Finance"),
    ("People Ops Partner", "People"), ("Designer", "Design"),
]


# -------------------- topics --------------------
# Each topic is a small story told consistently across sources: the same
# project shows up as a Jira epic, a Slack thread and a planning doc, which is
# what makes cross-source search in a demo feel like a real index.

_TOPICS: List[Dict[str, Any]] = [
    {"title": "{project} launch plan", "tags": ["launch", "planning", "roadmap"],
     "sentences": [
         "The {project} launch ships in three phases, starting with design partners in {Q+1}.",
         "{person} owns the go/no-go review and needs sign-off from Security and Support.",
         "Beta feedback is tracked in the launch tracker and triaged twice a week.",
         "General availability depends on the pricing page and the migration guide being final."]},
    {"title": "{project} incident review", "tags": ["incident", "postmortem", "reliability"],
     "sentences": [
         "Checkout latency rose for 42 minutes after a configuration push to {project}.",
         "The on-call engineer rolled back the change and error rates recovered within five minutes.",
         "Root cause was a missing index on the orders table, introduced by the {Q} schema migration.",
         "Action items: add a latency alert per region and require a canary for config pushes."]},
    {"title": "{Q+1} hiring plan for {team}", "tags": ["hiring", "headcount", "recruiting"],
     "sentences": [
         "{team} has approval for four roles in {Q+1}: two backend, one SRE and one designer.",
         "{person} is the hiring manager; interview loops follow the standard five-stage rubric.",
         "Referrals get a first call within three business days.",
         "Offers above band need a note to the People partner before they go out."]},
    {"title": "FY{FY} budget review — {team}", "tags": ["budget", "finance", "forecast"],
     "sentences": [
         "{team} is tracking two percent under its FY{FY} operating budget.",
         "Cloud spend is the largest variance, driven by the {project} load tests.",
         "Reserved-instance renewals are due before the end of {Q}.",
         "Travel is frozen for non-customer trips until the forecast is re-run."]},
    {"title": "Security review: {project}", "tags": ["security", "review", "compliance"],
     "sentences": [
         "The security review for {project} covers authentication, data retention and audit logging.",
         "{person} flagged that service tokens must rotate every 90 days.",
         "Customer data stays in-region; backups are encrypted with per-tenant keys.",
         "The review closes once the penetration test findings are remediated."]},
    {"title": "{team} onboarding guide", "tags": ["onboarding", "handbook", "new-hire"],
     "sentences": [
         "New engineers on {team} ship a small change in their first week.",
         "Your onboarding buddy is listed in the welcome email from {person}.",
         "Request access to the staging environment and the on-call rota on day one.",
         "The architecture overview and the {project} runbook are required reading."]},
    {"title": "{project} migration to the new platform", "tags": ["migration", "platform", "infrastructure"],
     "sentences": [
         "{project} moves to the shared platform in two waves during {Q+1}.",
         "Wave one covers stateless services; databases follow once replication is verified.",
         "{person} runs the weekly migration sync and owns the rollback plan.",
         "Teams must remove direct host access before their wave starts."]},
    {"title": "Customer escalation: {customer}", "tags": ["customer", "escalation", "support"],
     "sentences": [
         "{customer} reported slow exports after upgrading to the latest release.",
         "Support reproduced the issue on accounts with more than ten thousand records.",
         "{person} is the executive sponsor and joins the next status call.",
         "A fix is scheduled for the next patch release; a workaround is in the ticket."]},
    {"title": "{Q+1} OKRs — {team}", "tags": ["okr", "goals", "quarterly"],
     "sentences": [
         "Objective one for {team}: make {project} the default for new customers.",
         "Key result: reduce p95 page load below 800 ms across all regions.",
         "Key result: cut onboarding time for new accounts from two weeks to three days.",
         "{person} reviews progress at the mid-quarter checkpoint."]},
    {"title": "Pricing update for {project}", "tags": ["pricing", "packaging", "revenue"],
     "sentences": [
         "{project} moves from per-seat to usage-based pricing for new contracts in {Q+1}.",
         "Existing customers keep current pricing until renewal.",
         "{person} is preparing the sales enablement deck and the FAQ.",
         "Discount approvals above 20 percent route to the deal desk."]},
]

_PROJECTS = ["Atlas", "Beacon", "Cobalt", "Driftwood", "Ember", "Fjord", "Granite", "Harbor"]
_TEAMS = ["Platform", "Payments", "Growth", "Data", "Mobile", "Identity", "Search"]
_CUSTOMERS = ["Bluefin Logistics", "Cedar Health", "Orbit Retail", "Quill Media", "Tidewater Bank"]


# -------------------- source types --------------------

def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")


def _hexid(rng: random.Random, n: int = 16) -> str:
    return "".join(rng.choice("0123456789abcdef") for _ in range(n))


def _source(doc_types, container, url, title=None, intro=None, count=1000):
    return {"doc_types": doc_types, "container": container, "url": url,
            "title": title or (lambda base, ctx: base),
            "intro": intro or (lambda ctx: ""), "count": count}


_SPACES = ["ENG", "PLAT", "SEC", "PEOPLE", "SALES", "SUP"]
_REPOS = ["platform", "payments", "web", "infra", "mobile"]
_CHANNELS = ["eng-general", "launches", "incidents", "sales", "security", "random-ideas"]

SOURCES: Dict[str, Dict[str, Any]] = {
    "gdrive": _source(
        ["Document", "Spreadsheet", "Presentation"],
        lambda ctx: f"{ctx['team']} / {ctx['rng'].choice(['Planning', 'Docs', 'Reviews'])}",
        lambda ctx: {
            "Document": f"https://docs.google.com/document/d/{_hexid(ctx['rng'], 24)}/edit",
            "Spreadsheet": f"https://docs.google.com/spreadsheets/d/{_hexid(ctx['rng'], 24)}/edit#gid=0",
            "Presentation": f"https://docs.google.com/presentation/d/{_hexid(ctx['rng'], 24)}/edit",
        }[ctx["doc_type"]],
        count=1840),
    "confluence": _source(
        ["Page"],
        lambda ctx: ctx["space"],
        lambda ctx: (f"https://{ctx['slug']}.atlassian.net/wiki/spaces/{ctx['space']}/pages/"
                     f"{ctx['rng'].randint(100000, 999999)}/{_slug(ctx['title'])}"),
        count=920),
    "jira": _source(
        ["Epic", "Story", "Bug", "Task"],
        lambda ctx: f"{ctx['key']} board",
        lambda ctx: f"https://{ctx['slug']}.atlassian.net/browse/{ctx['key']}-{ctx['num']}",
        title=lambda base, ctx: f"{ctx['key']}-{ctx['num']}: {base}",
        count=430),
    "github": _source(
        ["Pull Request", "Issue"],
        lambda ctx: f"{ctx['slug']}/{ctx['repo']}",
        lambda ctx: (f"https://github.com/{ctx['slug']}/{ctx['repo']}/"
                     f"{'pull' if ctx['doc_type'] == 'Pull Request' else 'issues'}/{ctx['num']}"),
        title=lambda base, ctx: f"{base} (#{ctx['num']})",
        count=268),
    "slack": _source(
        ["Message"],
        lambda ctx: f"#{ctx['channel']}",
        lambda ctx: (f"https://{ctx['slug']}.slack.com/archives/C{_hexid(ctx['rng'], 8).upper()}"
                     f"/p{ctx['rng'].randint(10**15, 10**16 - 1)}"),
        title=lambda base, ctx: f"#{ctx['channel']}: {base}",
        intro=lambda ctx: f"{ctx['author_name']}: ",
        count=611),
    "outlook": _source(
        ["Email"],
        lambda ctx: "Inbox",
        lambda ctx: f"https://outlook.office.com/mail/id/{_hexid(ctx['rng'], 32)}",
        title=lambda base, ctx: f"RE: {base}",
        intro=lambda ctx: "Hi all, ",
        count=2210),
    "gmail": _source(
        ["Email"],
        lambda ctx: "Inbox",
        lambda ctx: f"https://mail.google.com/mail/u/0/#inbox/{_hexid(ctx['rng'], 16)}",
        title=lambda base, ctx: f"Fwd: {base}",
        intro=lambda ctx: "Hi team, ",
        count=1975),
    "sharepoint": _source(
        ["Document", "Page"],
        lambda ctx: f"{ctx['team']} site",
        lambda ctx: (f"https://{ctx['slug']}.sharepoint.com/sites/{ctx['team']}/Shared%20Documents/"
                     f"{_slug(ctx['title'])}.docx"),
        count=1320),
    "notion": _source(
        ["Page"],
        lambda ctx: f"{ctx['team']} wiki",
        lambda ctx: f"https://www.notion.so/{ctx['slug']}/{_slug(ctx['title'])}-{_hexid(ctx['rng'], 32)}",
        count=540),
    "salesforce": _source(
        ["Opportunity", "Account", "Case"],
        lambda ctx: "Sales Cloud",
        lambda ctx: (f"https://{ctx['slug']}.lightning.force.com/lightning/r/"
                     f"{ctx['doc_type']}/006{_hexid(ctx['rng'], 12)}/view"),
        title=lambda base, ctx: f"{ctx['customer']} — {base}",
        count=760),
}

SOURCE_TYPES = tuple(SOURCES)


def parse_types(value: str) -> List[str]:
    """`"slack,jira"` -> ["slack", "jira"]; `"all"` -> every type."""
    names = [v.strip().lower() for v in value.split(",") if v.strip()]
    if not names:
        raise ValueError("Give at least one source type.")
    if "all" in names:
        return list(SOURCE_TYPES)
    unknown = [n for n in names if n not in SOURCES]
    if unknown:
        raise ValueError(f"Unknown source type(s): {', '.join(unknown)}. "
                         f"Choose from {', '.join(SOURCE_TYPES)}, or all.")
    return list(dict.fromkeys(names))  # de-duplicated, order kept


def default_path(types: List[str]) -> Path:
    name = "all" if set(types) == set(SOURCE_TYPES) else "-".join(types)
    return DATA_DIR / f"{name}.json"


# -------------------- generation --------------------

def _people(rng: random.Random, domain: str) -> Dict[str, Dict[str, str]]:
    firsts, lasts = rng.sample(_FIRST, 8), rng.sample(_LAST, 8)
    people = {}
    for (first, last), (title, dept) in zip(zip(firsts, lasts), rng.sample(_ROLES, 8)):
        people[f"{first.lower()}.{last.lower()}@{domain}"] = {
            "name": f"{first} {last}", "title": title, "department": dept}
    return people


def _fill(template: str, ctx: Dict[str, Any]) -> str:
    # {Q}, {Q+1}, {FY} stay as placeholders: mock_corpus.expand resolves them
    # at read time, so a corpus generated today still reads current next year.
    out = template
    for key in ("project", "team", "person", "customer"):
        out = out.replace("{" + key + "}", str(ctx[key]))
    return out


def generate(types: List[str], count: int = DEFAULT_COUNT, company: Optional[str] = None,
             seed: Optional[int] = None) -> Dict[str, Any]:
    """Build a corpus dict with `count` documents for each source in `types`."""
    company = (company or DEFAULT_COMPANY).strip() or DEFAULT_COMPANY
    seed = DEFAULT_SEED if seed is None else seed
    rng = random.Random(f"{seed}:{company}:{','.join(types)}:{count}")
    slug = _slug(company).lower() or "company"
    people = _people(rng, f"{slug}.example")
    emails = list(people)

    documents: List[Dict[str, Any]] = []
    for source_name in types:
        spec = SOURCES[source_name]
        for i in range(count):
            topic = _TOPICS[(i + rng.randrange(len(_TOPICS))) % len(_TOPICS)]
            author = rng.choice(emails)
            ctx: Dict[str, Any] = {
                "rng": rng, "slug": slug,
                "project": rng.choice(_PROJECTS), "team": rng.choice(_TEAMS),
                "customer": rng.choice(_CUSTOMERS),
                "person": people[rng.choice(emails)]["name"],
                "author_name": people[author]["name"].split(" ")[0],
                "doc_type": rng.choice(spec["doc_types"]),
                "space": rng.choice(_SPACES), "key": rng.choice(_SPACES),
                "repo": rng.choice(_REPOS), "channel": rng.choice(_CHANNELS),
                "num": rng.randint(100, 4999),
            }
            base = _fill(topic["title"], ctx)
            base = base[0].upper() + base[1:]
            title = spec["title"](base, ctx)
            ctx["title"] = title
            k = rng.randint(3, len(topic["sentences"]))
            body = " ".join(_fill(s, ctx) for s in rng.sample(topic["sentences"], k))
            documents.append({
                "id": f"{source_name}_{i + 1:03d}",
                "datasource": source_name,
                "doc_type": ctx["doc_type"],
                "container": spec["container"](ctx),
                "title": title,
                "url": spec["url"](ctx),
                "author": author,
                "updated_days_ago": rng.randint(0, 120),
                "tags": topic["tags"] + [ctx["project"].lower(), ctx["team"].lower()],
                "body": spec["intro"](ctx) + body,
            })

    return {
        "_comment": (f"Fictional mock corpus for {company}, generated by "
                     "/generate-mock-data. Not real data."),
        "generator": {"types": types, "count": count, "company": company, "seed": seed},
        "people": people,
        "datasourceCounts": {t: SOURCES[t]["count"] for t in types},
        "documents": documents,
    }


def mock_corpus_reset() -> None:
    """Drop mock_corpus's cached corpus so a rewritten file is read afresh."""
    from . import mock_corpus
    mock_corpus.reset()


def write(corpus: Dict[str, Any], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(corpus, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
