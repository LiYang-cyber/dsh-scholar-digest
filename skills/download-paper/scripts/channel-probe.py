#!/usr/bin/env python3
"""Probe which literature channels this machine can actually reach.

The preset advertises several sources, but their availability depends on the
host profile (modsearch build, API keys, pybliometrics config) and on remote
rate limits. Running this first turns a trial-and-error discovery phase into a
single table the agent can paste into the research plan and the delivery HTML.

    python scripts/channel-probe.py                 # markdown table
    python scripts/channel-probe.py --json          # machine-readable JSON
    python scripts/channel-probe.py --email me@example.org

`--email` defaults to $SCHOLAR_CONTACT_EMAIL, then $PUBMED_EMAIL. Crossref,
OpenAlex and Unpaywall use it for their polite pools; Unpaywall requires it.
Standard library only.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

USER_AGENT = "dsh-scholar-digest-channel-probe/1.0"
SKILL_ROOT = Path(__file__).resolve().parent.parent
PACKAGE_ROOT = SKILL_ROOT.parent

STATUS_LABEL = {
    200: "ok",
    401: "auth required",
    403: "forbidden",
    404: "not found",
    429: "rate limited",
}


def fetch_status(url: str, timeout: float, method: str = "GET") -> str:
    """Return a short status string for one HTTP probe."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return STATUS_LABEL.get(response.status, str(response.status))
    except urllib.error.HTTPError as error:
        return STATUS_LABEL.get(error.code, f"http {error.code}")
    except Exception as error:  # noqa: BLE001 - any transport failure is "unreachable"
        return f"unreachable ({type(error).__name__})"


def with_mailto(url: str, email: str) -> str:
    if not email:
        return url
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}mailto={urllib.parse.quote(email)}"


def locate_modsearch() -> str | None:
    candidates = []
    profile_dir = os.environ.get("DSH_PROFILE_DIR")
    if profile_dir:
        candidates.append(
            os.path.join(profile_dir, "node_modules", "@liustack", "modsearch", "dist", "main.js")
        )
    candidates.extend(
        glob.glob(
            os.path.join(
                os.path.expanduser("~"),
                ".dsh",
                "profiles",
                "*",
                "node_modules",
                "@liustack",
                "modsearch",
                "dist",
                "main.js",
            )
        )
    )
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def locate_cnki_server() -> str | None:
    candidates = [
        PACKAGE_ROOT / "servers" / "cnki-search",
        Path(os.environ.get("DSH_CNKI_DIR", "")) if os.environ.get("DSH_CNKI_DIR") else None,
        Path(os.path.expanduser("~")) / ".dsh" / "cnki-kns",
    ]
    for candidate in candidates:
        if candidate and (candidate / "pyproject.toml").is_file():
            return str(candidate)
    return None


def locate_pybliometrics_config() -> str | None:
    path = Path(os.path.expanduser("~")) / ".config" / "pybliometrics.cfg"
    return str(path) if path.is_file() else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--email",
        default=os.environ.get("SCHOLAR_CONTACT_EMAIL") or os.environ.get("PUBMED_EMAIL") or "",
        help="contact email for OpenAlex/Crossref/Unpaywall polite pools",
    )
    parser.add_argument("--timeout", type=float, default=12.0)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    email = args.email.strip()

    checks = []

    modsearch = locate_modsearch()
    checks.append(
        {
            "channel": "web_search / read_page",
            "scope": "host profile",
            "status": "ok" if modsearch else "unavailable",
            "detail": modsearch or "modsearch dist/main.js missing; install @liustack/modsearch from npm",
        }
    )

    cnki_server = locate_cnki_server()
    uv = shutil.which("uv")
    checks.append(
        {
            "channel": "CNKI",
            "scope": "bundled server",
            "status": "ok" if cnki_server and uv else "unavailable",
            "detail": cnki_server or "cnki-search server not found",
        }
    )

    openalex = with_mailto(
        "https://api.openalex.org/works?search=power%20electronics&per-page=1", email
    )
    checks.append(
        {
            "channel": "OpenAlex",
            "scope": "REST",
            "status": fetch_status(openalex, args.timeout),
            "detail": "polite pool" if email else "no contact email; anonymous pool is rate-limited",
        }
    )

    crossref_query = {"query.bibliographic": "power electronics", "rows": "1"}
    if email:
        crossref_query["mailto"] = email
    checks.append(
        {
            "channel": "Crossref",
            "scope": "REST",
            "status": fetch_status(
                "https://api.crossref.org/works?" + urllib.parse.urlencode(crossref_query), args.timeout
            ),
            "detail": "supports ISSN filters for journal-scoped recall",
        }
    )

    if email:
        unpaywall_url = (
            "https://api.unpaywall.org/v2/10.1038/nature12373?email=" + urllib.parse.quote(email)
        )
        unpaywall = {
            "channel": "Unpaywall",
            "scope": "REST",
            "status": fetch_status(unpaywall_url, args.timeout),
            "detail": "best OA PDF lookup per DOI",
        }
    else:
        unpaywall = {
            "channel": "Unpaywall",
            "scope": "REST",
            "status": "skipped",
            "detail": "requires a contact email",
        }
    checks.append(unpaywall)

    checks.append(
        {
            "channel": "arXiv",
            "scope": "REST / MCP",
            "status": fetch_status(
                "https://export.arxiv.org/api/query?search_query=all:%22DC-DC%22&max_results=1",
                args.timeout,
            ),
            "detail": "open full text",
        }
    )

    checks.append(
        {
            "channel": "Semantic Scholar",
            "scope": "MCP",
            "status": "key" if os.environ.get("SEMANTIC_SCHOLAR_API_KEY") else "anonymous",
            "detail": "anonymous pool is rate-limited; set SEMANTIC_SCHOLAR_API_KEY"
            if not os.environ.get("SEMANTIC_SCHOLAR_API_KEY")
            else "API key configured",
        }
    )

    pybliometrics = locate_pybliometrics_config()
    checks.append(
        {
            "channel": "Scopus / ScienceDirect",
            "scope": "academic-search",
            "status": "ok" if pybliometrics else "unavailable",
            "detail": pybliometrics or "pybliometrics.cfg missing; these sources will error",
        }
    )

    if args.json:
        print(json.dumps({"email_configured": bool(email), "checks": checks}, ensure_ascii=False, indent=2))
    else:
        print("| 通道 | 范围 | 状态 | 说明 |")
        print("|---|---|---|---|")
        for check in checks:
            print(
                "| {channel} | {scope} | {status} | {detail} |".format(
                    channel=check["channel"],
                    scope=check["scope"],
                    status=check["status"],
                    detail=check["detail"].replace("|", "\\|"),
                )
            )
        if not email:
            print("\n> 未配置联系人邮箱：Crossref/OpenAlex 只能走匿名池，Unpaywall 不可用。设置 `SCHOLAR_CONTACT_EMAIL` 后重跑。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
