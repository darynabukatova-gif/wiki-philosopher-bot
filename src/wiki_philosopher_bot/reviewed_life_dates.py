"""Canonical scalar decisions and independently retained Wikidata evidence."""

from copy import deepcopy
from datetime import date, datetime
from urllib.parse import urlsplit


KEY = "reviewed_life_dates"
DISPLAY_KEY = "reviewed_life_date_display"
ACTIVITY_KEY = "reviewed_life_date_activity"
FIELDS = tuple(side + suffix for side in ("birth", "death") for suffix in ("_year", "_date"))


def _day(value):
    try:
        parsed = date.fromisoformat(value)
        return parsed if parsed.isoformat() == value else None
    except (ValueError, TypeError):
        return None


def validate_reviews(wd):
    if KEY not in wd:
        return []
    reviews = wd[KEY]
    if not isinstance(reviews, dict) or not reviews:
        return ["wikidata.reviewed_life_dates must be a nonempty field mapping"]
    errors = []
    qid = wd.get("qid")
    if not isinstance(qid, str) or not qid.startswith("Q") or not qid[1:].isdigit():
        errors.append("Reviewed life dates require a Wikidata identity")
    for field, decision in reviews.items():
        label = "wikidata.reviewed_life_dates." + str(field)
        required = {
            "value", "previous_value", "reason", "source_urls", "reviewed_at", "observed_evidence"
        }
        if field not in FIELDS or not isinstance(decision, dict) or set(decision) not in (
            required, required | {"verification"}, required | {"source_observation"}
        ):
            errors.append(label + ": invalid field or decision keys")
            continue
        valid = (lambda v: type(v) is int and v != 0) if field.endswith("_year") else _day
        if any(v is not None and not valid(v) for v in (decision["value"], decision["previous_value"])):
            errors.append(label + ": invalid reviewed or previous value")
        if field not in wd or wd[field] != decision["value"]:
            errors.append(label + ": canonical value must match reviewed value")
        reason = decision["reason"]
        if not isinstance(reason, str) or not reason.strip():
            errors.append(label + ": reason is required")
        urls = decision["source_urls"]
        def good_url(url):
            try:
                parts = urlsplit(url)
                return (parts.scheme in ("https", "http") and bool(parts.hostname)
                        and not parts.username and not any(c.isspace() for c in url))
            except (ValueError, TypeError, AttributeError):
                return False
        if not isinstance(urls, list) or not urls or not all(isinstance(u, str) and good_url(u) for u in urls):
            errors.append(label + ": source URLs must be HTTP(S) links")
        verification = decision.get("verification")
        if verification is not None and (
            not isinstance(verification, dict) or set(verification) != {"basis", "verified_at", "original_evidence"}
            or verification.get("basis") != "current_canonical_snapshot"
            or verification.get("original_evidence") is not None
        ):
            errors.append(label + ": invalid verification provenance")
            continue
        try:
            time_value = (verification["verified_at"] if verification and decision["reviewed_at"] is None
                          else decision["reviewed_at"])
            stamp = datetime.fromisoformat(time_value.replace("Z", "+00:00"))
            if stamp.utcoffset() is None:
                raise ValueError
        except (ValueError, TypeError, AttributeError, OverflowError):
            errors.append(label + ": reviewed_at must include a timezone")
        if "source_observation" in decision:
            observation = decision["source_observation"]
            try:
                from wiki_philosopher_bot.wikipedia_api import wikidata_time_claim_evidence
                stamp = datetime.fromisoformat(observation["retrieved_at"])
                statement = observation["statement"]
                evidence = wikidata_time_claim_evidence("P570", statement)
                if (field != "death_date" or set(observation) != {"retrieved_at", "statement"}
                        or stamp.utcoffset() is None or not statement["id"].startswith(qid + "$")
                        or evidence != decision["observed_evidence"] or evidence != wd.get("death_time")
                        or evidence["raw_time"] != "+" + decision["value"] + "T00:00:00Z"
                        or evidence["precision"] != 11 or evidence["rank"] == "deprecated"
                        or evidence["calendar_model"] != "http://www.wikidata.org/entity/Q1985727"):
                    raise ValueError
            except (ValueError, TypeError, AttributeError, KeyError):
                errors.append(label + ": invalid retained Wikidata statement provenance")
    for side in ("birth", "death"):
        year, exact = side + "_year", side + "_date"
        day = _day(wd.get(exact))
        if (year in reviews or exact in reviews) and day and wd.get(year) not in (None, day.year):
            errors.append("Reviewed {} year and exact date are inconsistent".format(side))
    return errors


def validate_display_overrides(wd):
    """Validate optional, display-only reviewed decisions.

    This is deliberately separate from scalar date corrections: a suppression
    never changes canonical years/dates or retained Wikidata evidence.
    """
    if DISPLAY_KEY not in wd:
        return []
    overrides = wd[DISPLAY_KEY]
    if not isinstance(overrides, dict) or not overrides:
        return ["wikidata.{} must be a nonempty side mapping".format(DISPLAY_KEY)]
    errors = []
    qid = wd.get("qid")
    base = {"action", "qid", "reason", "source_urls", "reviewed_at"}
    actions = {"suppress", "unknown", "point", "approximate_point",
               "bounded_range", "alternative_years", "century_label"}
    for side, decision in overrides.items():
        label = "wikidata.{}.{}".format(DISPLAY_KEY, side)
        if side not in ("birth", "death") or not isinstance(decision, dict):
            errors.append(label + ": invalid side or decision")
            continue
        if not base.issubset(decision):
            errors.append(label + ": invalid decision keys")
            continue
        action = decision.get("action")
        if action not in actions:
            errors.append(label + ": unsupported action")
            continue
        expected_extra = {
            "suppress": set(), "unknown": set(),
            "point": {"value"}, "approximate_point": {"value"},
            "bounded_range": {"bounds"}, "alternative_years": {"values"},
            "century_label": {"value", "label"},
        }[action]
        allowed_keys = [base | expected_extra]
        if action == "alternative_years":
            # Older records omit this flag and retain the original
            # approximate-alternatives behavior.
            allowed_keys.append(base | expected_extra | {"approximate"})
        if set(decision) not in allowed_keys:
            errors.append(label + ": invalid action-specific keys")
            continue
        if decision["qid"] != qid or not isinstance(qid, str) or not qid.startswith("Q") or not qid[1:].isdigit():
            errors.append(label + ": QID does not match canonical identity")
        if not isinstance(decision["reason"], str) or not decision["reason"].strip():
            errors.append(label + ": reason is required")
        urls = decision["source_urls"]
        if (not isinstance(urls, list) or not urls or
                not all(isinstance(url, str) and url.startswith(("http://", "https://")) and
                        not any(char.isspace() for char in url) for url in urls)):
            errors.append(label + ": source URLs must be HTTP(S) links")
        try:
            stamp = datetime.fromisoformat(decision["reviewed_at"].replace("Z", "+00:00"))
            if stamp.utcoffset() is None:
                raise ValueError
        except (ValueError, TypeError, AttributeError, OverflowError):
            errors.append(label + ": reviewed_at must include a timezone")
        is_int = lambda value: type(value) is int
        if action in ("point", "approximate_point", "century_label") and not is_int(decision.get("value")):
            errors.append(label + ": value must be a signed integer year")
        if action == "century_label" and (
                not isinstance(decision.get("label"), str) or not decision["label"].strip()):
            errors.append(label + ": label is required")
        if action == "bounded_range":
            bounds = decision.get("bounds")
            if (not isinstance(bounds, dict) or set(bounds) != {"earliest", "latest"}
                    or not is_int(bounds.get("earliest")) or not is_int(bounds.get("latest"))
                    or bounds["earliest"] > bounds["latest"]):
                errors.append(label + ": bounds must contain ordered signed integer years")
        if action == "alternative_years":
            values = decision.get("values")
            if (not isinstance(values, list) or len(values) < 2
                    or not all(is_int(value) for value in values)
                    or len(set(values)) != len(values)):
                errors.append(label + ": values must contain at least two distinct signed integer years")
            if "approximate" in decision and type(decision["approximate"]) is not bool:
                errors.append(label + ": approximate must be a boolean")
    return errors


def validate_activity_override(wd):
    """Validate a separate, non-lifespan floruit/activity decision."""
    if ACTIVITY_KEY not in wd:
        return []
    value = wd[ACTIVITY_KEY]
    errors = []
    label = "wikidata." + ACTIVITY_KEY
    if not isinstance(value, dict):
        return [label + " must be an object"]
    required = {"action", "qid", "reason", "source_urls", "reviewed_at", "period"}
    if set(value) != required or value.get("action") != "floruit":
        return [label + ": invalid floruit decision keys or action"]
    if value.get("qid") != wd.get("qid"):
        errors.append(label + ": QID does not match canonical identity")
    period = value.get("period")
    if (not isinstance(period, dict) or set(period) != {"earliest", "latest"}
            or type(period.get("earliest")) is not int or type(period.get("latest")) is not int
            or period["earliest"] > period["latest"]):
        errors.append(label + ": period must contain ordered signed integer years")
    if not isinstance(value.get("reason"), str) or not value["reason"].strip():
        errors.append(label + ": reason is required")
    urls = value.get("source_urls")
    if not isinstance(urls, list) or not urls or not all(isinstance(u, str) and u.startswith(("http://", "https://")) and not any(c.isspace() for c in u) for u in urls):
        errors.append(label + ": source URLs must be HTTP(S) links")
    try:
        stamp = datetime.fromisoformat(value["reviewed_at"].replace("Z", "+00:00"))
        if stamp.utcoffset() is None:
            raise ValueError
    except (ValueError, TypeError, AttributeError, OverflowError, KeyError):
        errors.append(label + ": reviewed_at must include a timezone")
    return errors


def preserve_reviews(old, candidate):
    """Keep immutable decisions and apply them before validation/persistence."""
    reviews = old.get(KEY)
    if not reviews:
        if DISPLAY_KEY in old:
            if candidate.get("qid") != old.get("qid"):
                raise ValueError("Cannot transfer reviewed life-date display decisions to a different Wikidata identity")
            candidate[DISPLAY_KEY] = deepcopy(old[DISPLAY_KEY])
        if ACTIVITY_KEY in old:
            if candidate.get("qid") != old.get("qid"):
                raise ValueError("Cannot transfer reviewed life-date activity to a different Wikidata identity")
            candidate[ACTIVITY_KEY] = deepcopy(old[ACTIVITY_KEY])
        return candidate
    if candidate.get("qid") != old.get("qid"):
        raise ValueError("Cannot transfer reviewed life dates to a different Wikidata identity")
    candidate[KEY] = deepcopy(reviews)
    if DISPLAY_KEY in old:
        candidate[DISPLAY_KEY] = deepcopy(old[DISPLAY_KEY])
    if ACTIVITY_KEY in old:
        candidate[ACTIVITY_KEY] = deepcopy(old[ACTIVITY_KEY])
    for field in ("birth_time", "death_time"):
        if candidate.get(field) is None and old.get(field) is not None:
            candidate[field] = deepcopy(old[field])
    for field, decision in reviews.items():
        candidate[field] = decision["value"]
        if field == "death_date" and "source_observation" in decision:
            candidate["death_time"] = deepcopy(decision["observed_evidence"])
    for side in ("birth", "death"):
        year, exact = side + "_year", side + "_date"
        day = _day(candidate.get(exact))
        if year in reviews and exact not in reviews and day and candidate[year] is not None and day.year != candidate[year]:
            candidate[exact] = old.get(exact)
        if exact in reviews and year not in reviews and day and candidate.get(year) not in (None, day.year):
            candidate[year] = old.get(year)
    return candidate


def merge_observation(old, observed, fields):
    """Apply selected scalar fields, retaining new evidence on reviewed records."""
    candidate = {**old, **{field: observed[field] for field in fields}}
    if old.get(KEY):
        for field in ("birth_time", "death_time"):
            if observed.get(field) is not None:
                candidate[field] = observed[field]
    return preserve_reviews(old, candidate)


def reviewed_disagreements(wd):
    """Differentiate the reviewed source disagreement from later source drift."""
    rows = []
    for field, decision in sorted(wd.get(KEY, {}).items()):
        evidence = wd.get(field.split("_")[0] + "_time")
        if not evidence or evidence.get("status") != "available":
            continue
        if field.endswith("_year"):
            observed = evidence.get("year")
        else:
            raw = evidence.get("raw_time", "")
            observed = (raw[1:11] if evidence.get("precision") == 11
                        and evidence.get("calendar_model") == "http://www.wikidata.org/entity/Q1985727"
                        and raw.startswith("+") and _day(raw[1:11]) else None)
        if observed is not None and observed != decision["value"]:
            rows.append({"field": field, "reviewed": decision["value"], "source": observed,
                         "classification": "reviewed_source_disagreement" if
                         evidence == decision["observed_evidence"] else "new_source_disagreement",
                         "source_evidence": evidence})
    return rows
