"""Resolve public PDFs by DOI. Never download a URL supplied by the browser."""
import re
from time import monotonic
from urllib.parse import quote, urljoin, urlsplit

import httpx
from fastapi import HTTPException

OPENALEX = "https://api.openalex.org/works"
SEMANTIC = "https://api.semanticscholar.org/graph/v1/paper/DOI:"
MAX_PDF_BYTES = 20 * 1024 * 1024
DOI_PATTERN = re.compile(r"10\.\d{4,9}/[^\s]{1,230}", re.IGNORECASE)
# Exact HTTPS origins only, including after redirects. No arbitrary URL proxy.
PDF_HOSTS = {
    "arxiv.org", "www.arxiv.org", "export.arxiv.org", "aclanthology.org",
    "openreview.net", "proceedings.mlr.press", "proceedings.neurips.cc",
    "papers.nips.cc", "proceedings.iclr.cc", "openaccess.thecvf.com",
    "ojs.aaai.org", "www.ijcai.org", "jmlr.org", "www.jmlr.org",
    "europepmc.org", "pmc.ncbi.nlm.nih.gov", "www.ebi.ac.uk",
    "journals.plos.org", "www.frontiersin.org", "www.mdpi.com",
    "www.nature.com", "link.springer.com", "academic.oup.com",
    "www.biorxiv.org", "www.medrxiv.org", "www.joss.theoj.org", "joss.theoj.org",
    "zenodo.org", "hal.science", "www.sciencedirect.com", "www.bmj.com",
}


def trusted_pdf(url: str) -> bool:
    try:
        parts = urlsplit(url)
        return (parts.scheme == "https" and parts.netloc.lower() in PDF_HOSTS
                and not re.search(r"[\s\\\x00-\x1f]", url))
    except ValueError:
        return False


def arxiv_pdf(identifier: str) -> str | None:
    if re.fullmatch(r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]+)?/\d{7})(?:v\d+)?", identifier, re.I):
        return f"https://arxiv.org/pdf/{identifier}"
    return None


def pdf_links(work: dict) -> list[str]:
    links = []
    for location in work.get("locations") or []:
        url = location.get("pdf_url") or ""
        if trusted_pdf(url) and url not in links:
            links.append(url)
    return links


def search_open_papers(query: str, from_year: int | None, sort: str) -> list[dict]:
    filters = ["has_doi:true", "has_pdf_url:true"]
    if from_year:
        filters.append(f"from_publication_date:{from_year}-01-01")
    params = {
        "search": query, "filter": ",".join(filters), "per_page": 30,
        "select": "doi,title,publication_year,authorships,primary_location,locations",
    }
    if sort == "newest":
        params["sort"] = "publication_date:desc"
    try:
        response = httpx.get(OPENALEX, params=params, timeout=15)
        response.raise_for_status()
        works = response.json()["results"]
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise HTTPException(502, "OpenAlex is unavailable. Try Crossref or Europe PMC.") from exc
    papers = []
    seen = set()
    for work in works:
        doi = (work.get("doi") or "").lower().removeprefix("https://doi.org/")
        title = (work.get("title") or "").strip()
        links = pdf_links(work)
        if not links or not title or not DOI_PATTERN.fullmatch(doi) or doi in seen:
            continue
        seen.add(doi)
        authors = [(item.get("author") or {}).get("display_name") for item in (work.get("authorships") or [])[:4]]
        venue = ((work.get("primary_location") or {}).get("source") or {}).get("display_name")
        papers.append({
            "doi": doi, "title": title[:500], "authors": ", ".join(filter(None, authors))[:500],
            "year": work.get("publication_year"), "venue": venue or "", "summary": "", "pdf_url": links[0],
        })
        if len(papers) == 12:
            break
    return papers


def download(client: httpx.Client, url: str, deadline: float) -> tuple[bytes, str] | None:
    for _ in range(4):
        if not trusted_pdf(url) or monotonic() >= deadline:
            return None
        with client.stream("GET", url, follow_redirects=False) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers.get("location", ""))
                continue
            response.raise_for_status()
            if int(response.headers.get("content-length", "0")) > MAX_PDF_BYTES:
                raise HTTPException(413, "The online PDF exceeds 20 MB. Attach a smaller copy.")
            data = bytearray()
            for chunk in response.iter_bytes(chunk_size=64 * 1024):
                if monotonic() >= deadline:
                    return None
                if len(data) + len(chunk) > MAX_PDF_BYTES:
                    raise HTTPException(413, "The online PDF exceeds 20 MB. Attach a smaller copy.")
                data.extend(chunk)
                if len(data) >= 5 and not data.startswith(b"%PDF-"):
                    return None
            if data.startswith(b"%PDF-"):
                return bytes(data), url
            return None
    return None


def find_pdf(doi: str) -> tuple[bytes, str]:
    deadline = monotonic() + 40
    encoded = quote(doi, safe="/")
    tried = set()
    lookup_failed = False
    with httpx.Client(timeout=12, follow_redirects=False) as client:
        def candidates():
            nonlocal lookup_failed
            if doi.startswith("10.48550/arxiv."):
                yield arxiv_pdf(doi.removeprefix("10.48550/arxiv."))
            try:
                response = client.get(f"{OPENALEX}/https://doi.org/{encoded}", params={"select": "doi,locations"})
                if response.status_code != 404:
                    work = response.raise_for_status().json()
                    if (work.get("doi") or "").lower() == f"https://doi.org/{doi}":
                        yield from pdf_links(work)[:3]
            except (httpx.HTTPError, ValueError):
                lookup_failed = True
            try:
                response = client.get(SEMANTIC + encoded, params={"fields": "openAccessPdf,externalIds"})
                if response.status_code != 404:
                    work = response.raise_for_status().json()
                    ids = work.get("externalIds") or {}
                    if (ids.get("DOI") or "").lower() == doi:
                        yield arxiv_pdf(ids.get("ArXiv") or "")
                        yield (work.get("openAccessPdf") or {}).get("url")
                        pmc = str(ids.get("PubMedCentral") or "").removeprefix("PMC")
                        if re.fullmatch(r"[0-9]+", pmc):
                            yield f"https://europepmc.org/articles/PMC{pmc}?pdf=render"
            except (httpx.HTTPError, ValueError):
                lookup_failed = True

        for url in candidates():
            if not url or url in tried or not trusted_pdf(url):
                continue
            tried.add(url)
            try:
                result = download(client, url, deadline)
                if result:
                    return result
            except (httpx.HTTPError, ValueError, httpx.InvalidURL):
                pass
            if monotonic() >= deadline:
                break
    if tried:
        raise HTTPException(502, "The source did not return a readable PDF. Open the publication and attach a copy.")
    if lookup_failed:
        raise HTTPException(502, "No open PDF found so far. A paper index was unavailable. Retry or attach a PDF.")
    raise HTTPException(404, "No supported open PDF found. Check the publication page or attach a PDF you have access to.")
