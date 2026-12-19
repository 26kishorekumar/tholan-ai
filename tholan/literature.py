"""Literature search (PubMed E-utilities) and reference verification (Crossref + PubMed).
THOLAN never invents identifiers: anything not confirmed by an official source is reported as unverified."""
import os
import re
import xml.etree.ElementTree as ET

import requests

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
CROSSREF = "https://api.crossref.org/works/"
TIMEOUT = 20
DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"<>]+", re.I)
PMID_RE = re.compile(r"(?:pmid|pubmed)[:\s#]*([0-9]{4,9})", re.I)


def _headers():
    mail = os.environ.get("THOLAN_CONTACT_EMAIL", "")
    return {"User-Agent": f"THOLAN-AI/1.0 (mailto:{mail})" if mail else "THOLAN-AI/1.0"}


def _params(extra):
    p = {"tool": "tholan-ai", **extra}
    if os.environ.get("NCBI_API_KEY"):
        p["api_key"] = os.environ["NCBI_API_KEY"]
    if os.environ.get("THOLAN_CONTACT_EMAIL"):
        p["email"] = os.environ["THOLAN_CONTACT_EMAIL"]
    return p


def _get(url, **kw):
    r = requests.get(url, headers=_headers(), timeout=TIMEOUT, **kw)
    return r


def clean_doi(s):
    return s.rstrip(".,;)]}>").lower()


def extract_ids(text):
    doi = DOI_RE.search(text or "")
    pm = PMID_RE.search(text or "")
    return (clean_doi(doi.group(0)) if doi else None, pm.group(1) if pm else None)


def parse_pubmed_xml(xml_text):
    """Parse efetch XML into article dicts."""
    out = []
    root = ET.fromstring(xml_text)
    for art in root.findall(".//PubmedArticle"):
        cit = art.find("MedlineCitation")
        a = cit.find("Article")
        pmid = (cit.findtext("PMID") or "").strip()
        title = "".join(a.find("ArticleTitle").itertext()).strip() if a.find("ArticleTitle") is not None else ""
        abs_parts = []
        for t in a.findall(".//Abstract/AbstractText"):
            lab = t.get("Label")
            txt = "".join(t.itertext()).strip()
            abs_parts.append(f"{lab}: {txt}" if lab else txt)
        authors = []
        for au in a.findall(".//AuthorList/Author"):
            ln, ini = au.findtext("LastName"), au.findtext("Initials")
            if ln:
                authors.append(f"{ln} {ini or ''}".strip())
            elif au.findtext("CollectiveName"):
                authors.append(au.findtext("CollectiveName"))
        year = (a.findtext(".//Journal/JournalIssue/PubDate/Year")
                or (a.findtext(".//Journal/JournalIssue/PubDate/MedlineDate") or "")[:4])
        doi = None
        for aid in art.findall(".//PubmedData/ArticleIdList/ArticleId"):
            if aid.get("IdType") == "doi":
                doi = (aid.text or "").strip().lower()
        pubtypes = [p.text for p in a.findall(".//PublicationTypeList/PublicationType") if p.text]
        out.append({"pmid": pmid, "doi": doi, "title": title, "authors": ", ".join(authors[:6]) + (" et al." if len(authors) > 6 else ""),
                    "journal": a.findtext(".//Journal/ISOAbbreviation") or a.findtext(".//Journal/Title") or "",
                    "year": year, "abstract": "\n".join(abs_parts), "pub_types": pubtypes,
                    "retracted": any("retract" in (p or "").lower() for p in pubtypes),
                    "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", "source": "PubMed"})
    return out


def search_pubmed(query, retmax=20, article_type=None, year_from=None, year_to=None):
    term = query.strip()
    if not term:
        raise ValueError("Empty query")
    filt = {"review": "review[pt]", "systematic_review": "systematic[sb]", "rct": "randomized controlled trial[pt]",
            "guideline": "guideline[pt]", "clinical_trial": "clinical trial[pt]"}
    if article_type in filt:
        term += f" AND {filt[article_type]}"
    if year_from or year_to:
        term += f" AND ({year_from or 1900}:{year_to or 3000}[dp])"
    r = _get(f"{EUTILS}/esearch.fcgi", params=_params({"db": "pubmed", "term": term, "retmax": min(int(retmax), 100),
                                                         "retmode": "json", "sort": "relevance"}))
    r.raise_for_status()
    data = r.json()["esearchresult"]
    ids = data.get("idlist", [])
    if not ids:
        return {"count": int(data.get("count", 0)), "results": [], "query_translation": data.get("querytranslation", "")}
    f = _get(f"{EUTILS}/efetch.fcgi", params=_params({"db": "pubmed", "id": ",".join(ids), "retmode": "xml"}))
    f.raise_for_status()
    arts = parse_pubmed_xml(f.text)
    order = {i: n for n, i in enumerate(ids)}
    arts.sort(key=lambda x: order.get(x["pmid"], 999))
    return {"count": int(data.get("count", 0)), "results": arts, "query_translation": data.get("querytranslation", "")}


def fetch_pmid(pmid):
    f = _get(f"{EUTILS}/efetch.fcgi", params=_params({"db": "pubmed", "id": pmid, "retmode": "xml"}))
    f.raise_for_status()
    arts = parse_pubmed_xml(f.text) if "<PubmedArticle" in f.text else []
    return arts[0] if arts else None


def fetch_crossref(doi):
    r = _get(CROSSREF + requests.utils.quote(doi, safe="/"))
    if r.status_code == 404:
        return None
    r.raise_for_status()
    m = r.json()["message"]
    year = None
    for k in ("published-print", "published-online", "issued", "created"):
        dp = (m.get(k) or {}).get("date-parts")
        if dp and dp[0] and dp[0][0]:
            year = str(dp[0][0])
            break
    authors = ", ".join(f"{a.get('family', '')} {''.join(w[0] for w in a.get('given', '').split())}".strip()
                        for a in m.get("author", [])[:6])
    retracted = any((u.get("type") or "").lower() in ("retraction", "withdrawal", "removal")
                    for u in m.get("updated-by", []) or [])
    return {"doi": doi, "title": (m.get("title") or [""])[0], "authors": authors,
            "journal": (m.get("container-title") or [""])[0], "year": year, "type": m.get("type"),
            "retracted": retracted, "source": "Crossref", "url": f"https://doi.org/{doi}"}


def _words(s):
    return set(re.findall(r"[a-z0-9]{3,}", (s or "").lower()))


def title_overlap(found_title, text):
    a = _words(found_title)
    return len(a & _words(text)) / len(a) if a else 0.0


def verify_reference(text, fetch_doi=fetch_crossref, fetch_pm=fetch_pmid, search=None):
    """Verify one reference string. Returns a status dict; never fabricates identifiers."""
    text = text.strip()
    doi, pmid = extract_ids(text)
    res = {"input": text, "doi": doi, "pmid": pmid, "status": "unverified", "checks": [], "record": None}
    try:
        rec = None
        if doi:
            rec = fetch_doi(doi)
            if rec is None:
                res["checks"].append("DOI not found in Crossref.")
        if rec is None and pmid:
            rec = fetch_pm(pmid)
            if rec is None:
                res["checks"].append("PMID not found in PubMed.")
        if rec is not None:
            ov = title_overlap(rec["title"], text)
            res["record"] = rec
            res["title_overlap"] = round(ov, 2)
            remainder = re.sub(DOI_RE, "", text)
            remainder = re.sub(PMID_RE, "", remainder).strip(" .,;")
            if len(_words(remainder)) < 4:
                res["status"] = "identifier_exists"
                res["checks"].append("Identifier resolves to the record shown; no title text supplied to compare.")
            elif ov >= 0.6:
                res["status"] = "verified"
                res["checks"].append(f"Title matches the official record ({ov:.0%} word overlap).")
            else:
                res["status"] = "mismatch"
                res["checks"].append(f"Identifier exists but the title only matches {ov:.0%}: it may belong to a different article.")
            if rec.get("retracted"):
                res["status"] = "retracted"
                res["checks"].append("WARNING: the record is flagged as retracted/withdrawn.")
            yr = re.search(r"\b(19|20)\d{2}\b", remainder)
            if yr and rec.get("year") and yr.group(0) != str(rec["year"]):
                res["checks"].append(f"Year differs (citation {yr.group(0)}, record {rec['year']}).")
        elif not doi and not pmid:
            words = text.split()
            if len(words) >= 5 and search:
                hits = search(" ".join(words[:25]))
                best = max(hits, key=lambda h: title_overlap(h["title"], text), default=None)
                if best and title_overlap(best["title"], text) >= 0.8:
                    res.update(status="matched_by_title", record=best)
                    res["checks"].append("No identifier given; best PubMed title match found. Confirm it is the intended article.")
                else:
                    res["status"] = "not_found"
                    res["checks"].append("No DOI/PMID given and no confident PubMed title match. Treat as unverified.")
            else:
                res["checks"].append("No DOI or PMID found in the text.")
        elif doi or pmid:
            res["status"] = "not_found"
    except requests.RequestException as e:
        res["status"] = "error"
        res["checks"].append(f"Could not reach the verification service ({type(e).__name__}). Check your internet connection.")
    return res
