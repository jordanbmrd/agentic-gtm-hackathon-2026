"""Parse a clients CSV into Sillage watchlist entities.

Sillage identifies a company by LinkedIn URL/handle (preferred) or `domain`
(company lists only), and a person by LinkedIn URL/handle. This module detects
those columns from common header names and extracts:
  - company entities  -> for a `customer` watchlist (kind=company)
  - contact entities  -> for a `champion` watchlist (kind=profile)

Rows that can't be identified (only a company name, no domain/LinkedIn) are
reported as skipped, since Sillage can't add them reliably.
"""
from __future__ import annotations

import csv
import io
import re
from typing import Any

# Header keywords (lowercased, substring match) for each role.
_COMPANY_LINKEDIN = ("company_linkedin", "account_linkedin", "org_linkedin", "company linkedin")
_CONTACT_LINKEDIN = (
    "contact_linkedin", "champion_linkedin", "person_linkedin", "lead_linkedin",
    "contact linkedin", "champion linkedin",
)
_DOMAIN = ("domain", "website", "web site", "url", "site")
_COMPANY_NAME = ("company", "account", "client", "organization", "organisation")
_CONTACT_NAME = ("contact", "champion", "person", "full_name", "name")


def _norm(h: str) -> str:
    return (h or "").strip().lower()


def _clean_domain(value: str) -> str | None:
    """Reduce a URL/email/website value to a bare domain (e.g. stripe.com)."""
    v = (value or "").strip()
    if not v:
        return None
    if "@" in v and "/" not in v:  # looks like an email
        v = v.split("@", 1)[1]
    v = re.sub(r"^https?://", "", v, flags=re.I)
    v = re.sub(r"^www\.", "", v, flags=re.I)
    v = v.split("/", 1)[0].split("?", 1)[0].strip().rstrip(".")
    # crude validity check: something.tld
    if "." in v and " " not in v and re.match(r"^[a-z0-9.\-]+\.[a-z]{2,}$", v, re.I):
        return v.lower()
    return None


def _is_linkedin(value: str) -> bool:
    return "linkedin.com" in (value or "").lower()


def detect_columns(headers: list[str]) -> dict[str, str | None]:
    """Map roles -> actual header names present in the CSV."""
    norm = {_norm(h): h for h in headers}

    def find(keywords: tuple[str, ...], require_linkedin: bool = False) -> str | None:
        for key, original in norm.items():
            if require_linkedin and "linkedin" not in key:
                continue
            if any(k in key for k in keywords):
                return original
        return None

    company_linkedin = find(_COMPANY_LINKEDIN, require_linkedin=True)
    contact_linkedin = find(_CONTACT_LINKEDIN, require_linkedin=True)
    # Generic single 'linkedin' column: treat as company if no company-linkedin
    # column was found and there's no separate contact-linkedin column either.
    generic_linkedin = None
    for key, original in norm.items():
        if "linkedin" in key and original not in (company_linkedin, contact_linkedin):
            generic_linkedin = original
            break

    return {
        "company_linkedin": company_linkedin or (generic_linkedin if not contact_linkedin else None),
        "contact_linkedin": contact_linkedin,
        "domain": find(_DOMAIN),
        "company_name": find(_COMPANY_NAME),
        "contact_name": find(_CONTACT_NAME),
    }


def parse_clients_csv(data: bytes) -> dict[str, Any]:
    """Parse CSV bytes and return company/contact entities plus a report."""
    text = data.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    headers = reader.fieldnames or []
    cols = detect_columns(headers)

    companies: list[dict[str, Any]] = []
    contacts: list[dict[str, Any]] = []
    seen_company: set[str] = set()
    seen_contact: set[str] = set()
    skipped: list[dict[str, Any]] = []
    total = 0

    for i, row in enumerate(reader, start=2):  # row 1 is the header
        total += 1
        name = (row.get(cols["company_name"] or "", "") or "").strip()

        # --- company entity: LinkedIn preferred, domain fallback ---
        entity: dict[str, str] | None = None
        li = (row.get(cols["company_linkedin"] or "", "") or "").strip()
        if li and _is_linkedin(li):
            entity = {"linkedin_url": li}
        else:
            dom = _clean_domain(row.get(cols["domain"] or "", "") or "")
            if dom:
                entity = {"domain": dom}

        if entity:
            key = next(iter(entity.values())).lower()
            if key not in seen_company:
                seen_company.add(key)
                companies.append({**entity, "_name": name, "_row": i})
        elif any(row.get(h) for h in headers):  # non-empty row we couldn't identify
            skipped.append({"row": i, "name": name, "reason": "no company domain or LinkedIn URL"})

        # --- contact/champion entity (optional) ---
        cli = (row.get(cols["contact_linkedin"] or "", "") or "").strip()
        if cli and _is_linkedin(cli) and cli.lower() not in seen_contact:
            seen_contact.add(cli.lower())
            cname = (row.get(cols["contact_name"] or "", "") or "").strip()
            contacts.append({"linkedin_url": cli, "_name": cname, "_row": i})

    return {
        "headers": headers,
        "columns_used": cols,
        "total_rows": total,
        "companies": companies,
        "contacts": contacts,
        "skipped": skipped,
    }
