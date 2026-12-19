"""Read public paper metadata through a dedicated Webcmd browser session."""

import json
import logging
import os
import re
import shutil
import subprocess
from urllib.parse import urlencode


EUROPE_PMC_SEARCH = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
logger = logging.getLogger(__name__)


def webcmd(*args: str, program: str | None = None, timeout: int = 20) -> dict:
    executable = shutil.which("webcmd.cmd" if os.name == "nt" else "webcmd")
    if executable is None:
        raise FileNotFoundError("Webcmd is not on PATH")
    completed = subprocess.run(
        [executable, *args, "-f", "json"], input=program or "", capture_output=True,
        encoding="utf-8", timeout=timeout, check=True,
    )
    result = json.loads(completed.stdout)
    if not isinstance(result, dict) or result.get("ok") is False:
        raise ValueError("Webcmd returned an unsuccessful response")
    return result


def search_papers(query: str, from_year: int | None, sort: str) -> list[dict]:
    terms = f"({query}) AND HAS_DOI:Y"
    if from_year is not None:
        terms += f" AND FIRST_PDATE:[{from_year}-01-01 TO 9999-12-31]"
    params = {"query": terms, "format": "json", "resultType": "core", "pageSize": 12}
    if sort == "newest":
        params["sort"] = "P_PDATE_D desc"
    url = f"{EUROPE_PMC_SEARCH}?{urlencode(params)}"
    profile = ("--profile", "scholarbench")
    session = webcmd(*profile, "session", "create", "scholarbench-search")["id"]
    if not isinstance(session, str) or not re.fullmatch(r"scholarbench-search-[a-z0-9]+", session):
        raise ValueError("Webcmd returned an unexpected session ID")
    try:
        try:
            webcmd("site", "memory", "context", EUROPE_PMC_SEARCH, "--task-id", session, timeout=10)
        except (OSError, subprocess.SubprocessError, ValueError):
            logger.debug("Webcmd site memory was unavailable", exc_info=True)
        # Search terms are URL-encoded and passed only in the program on stdin.
        program = f"const url = {json.dumps(url)};\n" + """
const response = await page.request.get(url, { timeout: 30000, maxRedirects: 0 });
if (!response.ok()) throw new Error(`Europe PMC returned HTTP ${response.status()}`);
const body = await response.json();
if (body.hitCount === 0) return [];
const clip = (value, limit) => typeof value === "string" ? value.slice(0, limit) : "";
return body.resultList.result.slice(0, 12).map(paper => ({
    doi: clip(paper.doi, 250),
    title: clip(paper.title, 1000),
    authors: clip(paper.authorString, 500),
    year: Number(paper.pubYear) || null,
    venue: clip(paper.journalInfo?.journal?.title, 500),
    summary: clip(paper.abstractText, 2000),
}));
"""
        response = webcmd(
            *profile, "--session", session, "browser", "run", "--stdin", "--timeout", "40",
            "--no-snapshot-diff", "--max-output", "80000", program=program, timeout=50,
        )
        papers = response.get("result")
        if not isinstance(papers, list) or response.get("limits", {}).get("outputTruncated"):
            raise ValueError("Webcmd returned an incomplete paper search response")
        return papers
    finally:
        try:
            webcmd(*profile, "session", "close", session, timeout=10)
        except (OSError, subprocess.SubprocessError, ValueError):
            logger.warning("Could not close Webcmd session %s", session, exc_info=True)
