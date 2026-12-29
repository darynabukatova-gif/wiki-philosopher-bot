"""Schema checks for an explicitly reviewed canonical biography."""
from datetime import datetime
import re
from urllib.parse import urlsplit


def validate_reviewed_biography(summary, wikidata):
    review = summary.get("review")
    if (not isinstance(review, dict)
            or set(review) != {"qid", "previous_value", "reason", "source_urls", "reviewed_at"}):
        return ["summary.review must contain the reviewed biography provenance"]
    try:
        urls = review["source_urls"]
        qid = review["qid"]
        if (not isinstance(summary["text"], str) or not summary["text"].strip()
                or summary["fetched_at"] is not None
                or not re.fullmatch(r"Q[1-9][0-9]*", qid) or qid != wikidata.get("qid")
                or not isinstance(review["previous_value"], str)
                or not isinstance(review["reason"], str) or not review["reason"].strip()
                or datetime.fromisoformat(review["reviewed_at"]).utcoffset() is None
                or not isinstance(urls, list) or not urls):
            raise ValueError
        for url in urls:
            parts = urlsplit(url)
            if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                    or any(char.isspace() for char in url)):
                raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        return ["summary.review has invalid identity, text or source provenance"]
    return []
