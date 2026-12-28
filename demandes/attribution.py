"""
Normalisation et classification serveur de la provenance marketing (tracking.md + Avenant RC3 V1.0).
Catégories officielles :
- Google Ads
- Meta Ads
- Google naturel
- Direct
- Autre
- Inconnue (ne jamais inventer une source)
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

OWN_HOSTS = {
    "agencemenage.ma",
    "www.agencemenage.ma",
    "testsiteweb.agencemenage.ma",
    "localhost",
    "127.0.0.1",
}

GOOGLE_REF_RE = re.compile(r"^https?://([^/]*\.)?google\.[a-z.]+", re.IGNORECASE)


def _clean_str(val, max_len: int = 255) -> str:
    if val is None:
        return ""
    return str(val).strip()[:max_len]


def _is_own_host(url_str: str) -> bool:
    if not url_str:
        return False
    try:
        host = (urlparse(url_str).hostname or "").lower()
        return host in OWN_HOSTS or host.endswith(".agencemenage.ma")
    except Exception:
        return False


def classify_source_label(data: dict) -> str:
    gclid = _clean_str(data.get("gclid"))
    gbraid = _clean_str(data.get("gbraid"))
    wbraid = _clean_str(data.get("wbraid"))
    fbclid = _clean_str(data.get("fbclid"))
    oppref = _clean_str(data.get("oppref"))
    src = _clean_str(data.get("utm_source")).lower()
    med = _clean_str(data.get("utm_medium")).lower()
    ref = _clean_str(data.get("referrer"), 500)
    landing = _clean_str(data.get("landing_url"), 500)

    if (
        gclid
        or gbraid
        or wbraid
        or (src and "google" in src and med in {"cpc", "ppc", "paid", "paid_search", "ads", "adwords", "pmax", "display"})
        or src in {"google_ads", "googleads", "adwords"}
    ):
        return "Google Ads"

    if (
        fbclid
        or (any(k in src for k in ("facebook", "fb", "instagram", "ig", "meta")) and med in {"cpc", "paid", "paid_social", "paidsocial", "ads", "social_paid", "cpm"})
        or src in {"meta_ads", "fb_ads", "ig_ads"}
    ):
        return "Meta Ads"

    if (
        oppref
        or (any(k in src for k in ("chatgpt", "openai")) and med in {"cpc", "ppc", "paid", "ads", "cpm", "sponsored", "ai_ads", ""})
        or src in {"chatgpt_ads", "openai_ads", "chatgpt", "openai"}
    ):
        return "ChatGPT Ads"

    if (src == "google" and (med == "organic" or not med)) or (not src and not med and bool(GOOGLE_REF_RE.match(ref))):
        return "Google naturel"

    if src or med or (ref and not _is_own_host(ref)):
        return "Autre"

    if landing:
        return "Direct"

    return "Inconnue"


def _normalize_touch(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    touch = {
        "utm_source": _clean_str(raw.get("utm_source"), 150),
        "utm_medium": _clean_str(raw.get("utm_medium"), 150),
        "utm_campaign": _clean_str(raw.get("utm_campaign"), 150),
        "utm_content": _clean_str(raw.get("utm_content"), 150),
        "utm_term": _clean_str(raw.get("utm_term"), 150),
        "gclid": _clean_str(raw.get("gclid"), 255),
        "gbraid": _clean_str(raw.get("gbraid"), 255),
        "wbraid": _clean_str(raw.get("wbraid"), 255),
        "fbclid": _clean_str(raw.get("fbclid"), 255),
        "oppref": _clean_str(raw.get("oppref"), 255),
        "landing_url": _clean_str(raw.get("landing_url"), 500),
        "landing_path": _clean_str(raw.get("landing_path"), 255),
        "referrer": _clean_str(raw.get("referrer"), 500),
        "referrer_host": _clean_str(raw.get("referrer_host"), 150),
        "captured_at": _clean_str(raw.get("captured_at"), 64),
    }
    if not any(v for k, v in touch.items() if k != "captured_at"):
        return None
    touch["source_label"] = classify_source_label(touch)
    return touch


def normalize_marketing_attribution(raw_attr=None, fallback_fields: dict | None = None) -> dict:
    """
    Construit un objet de provenance marketing propre et conforme Loi 09-08 / CNDP.
    - Si consent_granted est explicitement False : aucun identifiant publicitaire n'est stocké,
      et la source est classée "Inconnue" (jamais inventée).
    """
    raw = raw_attr if isinstance(raw_attr, dict) else {}
    fb = fallback_fields if isinstance(fallback_fields, dict) else {}

    consent_ref = _clean_str(raw.get("consent_reference") or fb.get("consent_reference"), 128)
    consent_flag = raw.get("consent_granted")
    if consent_flag is False:
        return {
            "source_label": "Inconnue",
            "campaign": "",
            "medium": "",
            "content": "",
            "term": "",
            "utm_source": "",
            "utm_medium": "",
            "utm_campaign": "",
            "utm_content": "",
            "utm_term": "",
            "landing_url": "",
            "landing_path": "",
            "referrer": "",
            "referrer_host": "",
            "first_source_label": "Inconnue",
            "last_source_label": "Inconnue",
            "first_touch": None,
            "last_touch": None,
            "technical_ids": {
                "gclid": "",
                "gbraid": "",
                "wbraid": "",
                "fbclid": "",
                "fbc": "",
                "fbp": "",
                "oppref": "",
                "obref": "",
            },
            "consent_granted": False,
            "consent_reference": consent_ref,
        }

    merged = {
        "utm_source": _clean_str(raw.get("utm_source") or fb.get("utm_source"), 150),
        "utm_medium": _clean_str(raw.get("utm_medium") or fb.get("utm_medium"), 150),
        "utm_campaign": _clean_str(raw.get("utm_campaign") or fb.get("utm_campaign"), 150),
        "utm_content": _clean_str(raw.get("utm_content") or fb.get("utm_content"), 150),
        "utm_term": _clean_str(raw.get("utm_term") or fb.get("utm_term"), 150),
        "gclid": _clean_str(raw.get("gclid") or fb.get("gclid"), 255),
        "gbraid": _clean_str(raw.get("gbraid") or fb.get("gbraid"), 255),
        "wbraid": _clean_str(raw.get("wbraid") or fb.get("wbraid"), 255),
        "fbclid": _clean_str(raw.get("fbclid") or fb.get("fbclid"), 255),
        "oppref": _clean_str(raw.get("oppref") or fb.get("oppref"), 255),
        "landing_url": _clean_str(raw.get("landing_url") or fb.get("landing_url"), 500),
        "landing_path": _clean_str(raw.get("landing_path") or fb.get("landing_path"), 255),
        "referrer": _clean_str(raw.get("referrer") or fb.get("referrer"), 500),
        "referrer_host": _clean_str(raw.get("referrer_host") or fb.get("referrer_host"), 150),
    }

    first_touch = _normalize_touch(raw.get("first_touch"))
    last_touch = _normalize_touch(raw.get("last_touch"))

    if last_touch is None and any(merged.values()):
        last_touch = dict(merged)
        last_touch["source_label"] = classify_source_label(last_touch)
    if first_touch is None and last_touch is not None:
        first_touch = dict(last_touch)

    active = last_touch or merged
    source_label = classify_source_label(active)
    campaign = (
        active.get("utm_campaign")
        or active.get("gclid")
        or active.get("gbraid")
        or active.get("wbraid")
        or active.get("fbclid")
        or active.get("oppref")
        or ""
    )

    return {
        "source_label": source_label,
        "campaign": _clean_str(campaign, 255),
        "medium": _clean_str(active.get("utm_medium"), 150),
        "content": _clean_str(active.get("utm_content"), 150),
        "term": _clean_str(active.get("utm_term"), 150),
        "utm_source": _clean_str(active.get("utm_source"), 150),
        "utm_medium": _clean_str(active.get("utm_medium"), 150),
        "utm_campaign": _clean_str(active.get("utm_campaign"), 150),
        "utm_content": _clean_str(active.get("utm_content"), 150),
        "utm_term": _clean_str(active.get("utm_term"), 150),
        "landing_url": _clean_str(active.get("landing_url"), 500),
        "landing_path": _clean_str(active.get("landing_path"), 255),
        "referrer": _clean_str(active.get("referrer"), 500),
        "referrer_host": _clean_str(active.get("referrer_host"), 150),
        "first_source_label": first_touch["source_label"] if first_touch else source_label,
        "last_source_label": last_touch["source_label"] if last_touch else source_label,
        "first_touch": first_touch,
        "last_touch": last_touch,
        "technical_ids": {
            "gclid": _clean_str(active.get("gclid"), 255),
            "gbraid": _clean_str(active.get("gbraid"), 255),
            "wbraid": _clean_str(active.get("wbraid"), 255),
            "fbclid": _clean_str(active.get("fbclid"), 255),
            "fbc": _clean_str(raw.get("fbc") or fb.get("fbc"), 255),
            "fbp": _clean_str(raw.get("fbp") or fb.get("fbp"), 255),
            "oppref": _clean_str(active.get("oppref") or raw.get("oppref") or fb.get("oppref"), 255),
            "obref": _clean_str(raw.get("obref") or fb.get("obref"), 255),
        },
        "consent_granted": bool(consent_flag) if consent_flag is not None else True,
        "consent_reference": consent_ref,
    }
