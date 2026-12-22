"""Read only explicitly selected scalar facts from trusted, scoped JSON sources."""
from calendar import monthrange
from datetime import date
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re


class JsonFraction(str):
    """Keep the JSON numeric token exact and distinct from quoted text."""


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def reject_constant(token):
    raise ValueError("non-finite JSON number")


def select(data, path):
    predicate = None
    if isinstance(path, dict) and "span" in path:
        span = path["span"]
        if (set(path) != {"span", "path"} or not isinstance(path["path"], list)
                or not isinstance(span, list) or len(span) != 2
                or any(type(pos) is not int for pos in span)
                or not 0 <= span[0] < span[1]):
            raise ValueError("invalid text span")
        value = select(data, path["path"])
        if type(value) is not str or span[1] > len(value):
            return None
        return value[span[0]:span[1]]
    if isinstance(path, dict) and "predicate" in path:
        predicate = path["predicate"]
        if set(path) != {"predicate", "path"} or predicate not in ("is_null", "empty_list"):
            raise ValueError("invalid field predicate")
        path = path["path"]
    elif isinstance(path, dict):
        parts = path["parts"]
        if not isinstance(parts, list) or not parts or type(path["join"]) is not str:
            raise ValueError("invalid composite field")
        values = [select(data, part) for part in parts]
        if any(type(v) is not str or not v.strip() for v in values):
            return None
        return path["join"].join(values)
    if not isinstance(path, list) or not path:
        raise ValueError("expected a non-empty field path")
    for part in path:
        if isinstance(data, dict) and type(part) is str and part in data:
            data = data[part]
        elif isinstance(data, list) and type(part) is int and -len(data) <= part < len(data):
            data = data[part]
        else:
            return None
    if predicate == "empty_list":
        return not data if isinstance(data, list) else None
    if predicate == "is_null":
        if isinstance(data, (dict, list)) or isinstance(data, str) and not data.strip():
            return None
        return data is None
    if isinstance(data, (list, dict)):
        raise ValueError("only scalar label fields are permitted")
    return data


def calendar_window(value):
    """Normalize one explicit Gregorian period, never search the whole answer."""
    if type(value) is not str:
        raise ValueError("expected period text")
    text = value.strip()
    bounds = re.fullmatch(r"([0-9]{4}-[0-9]{2}-[0-9]{2})\s*[~～至]\s*([0-9]{4}-[0-9]{2}-[0-9]{2})", text)
    same_year = re.fullmatch(
        r"([0-9]{4})年([0-9]{1,2})月([0-9]{1,2})日至([0-9]{1,2})月([0-9]{1,2})日", text)
    if bounds or same_year:
        if bounds:
            start, end = map(date.fromisoformat, bounds.groups())
        else:
            year, m1, d1, m2, d2 = map(int, same_year.groups())
            start, end = date(year, m1, d1), date(year, m2, d2)
        if start > end:
            raise ValueError("reversed period")
        return start, end
    match = re.fullmatch(
        r"([0-9]{4})\s*(?:年?\s*全年|年\s*([0-9]{1,2})\s*月|年\s*第\s*([一二三四1-4])\s*季度)", text)
    if not match:
        raise ValueError("ambiguous or unsupported period")
    year, month, quarter = match.groups()
    year = int(year)
    first, last = 1, 12
    if month:
        first = last = int(month)
    if quarter:
        last = 3 * ("一二三四1234".index(quarter) % 4 + 1)
        first = last - 2
    return date(year, first, 1), date(year, last, monthrange(year, last)[1])


def compare(a, b, kind):
    if any(x is None or not str(x).strip() for x in (a, b)):
        return "missing"
    if kind == "decimal":
        try:
            left, right = Decimal(str(a)), Decimal(str(b))
        except InvalidOperation:
            return "invalid"
        if not left.is_finite() or not right.is_finite():
            return "invalid"
        equal = left == right
    elif kind == "calendar":
        try:
            equal = calendar_window(a) == calendar_window(b)
        except ValueError:
            return "invalid"
    elif kind == "exact":
        equal = type(a) is type(b) and a == b
    else:
        raise ValueError("unknown comparison")
    return "match" if equal else "conflict"


def candidate(root, recipe, revision, policy, policy_digest):
    def read(name):
        path = (root / name).resolve(strict=True)
        if not path.is_relative_to(root):
            raise ValueError("source outside project")
        raw = path.read_bytes()
        data = json.loads(raw, parse_float=JsonFraction, object_pairs_hook=unique_object,
                          parse_constant=reject_constant)
        return data, sha256(raw).hexdigest()

    frozen, frozen_hash = read(policy)
    if frozen_hash != policy_digest:
        raise ValueError("policy digest mismatch")
    required = frozen["required"]
    if (not isinstance(required, list) or not required
            or not all(type(k) is str and k.strip() for k in required)):
        raise ValueError("invalid required fields")
    config, config_hash = read(recipe)
    if type(config["case"]) is not str or not config["case"].strip():
        raise ValueError("missing case id")
    sources, digests = {}, {}
    for key in ("document", "trace"):
        source = config[key]
        sources[key], digests[key] = read(source["file"])
        case_id = select(sources[key], source["case"])
        if type(case_id) is not str or case_id != config["case"]:
            raise ValueError("case mismatch")
    if digests["document"] == digests["trace"] or not config["fields"]:
        raise ValueError("distinct inputs and fields required")
    fields = {}
    for name, mapping in config["fields"].items():
        a = select(sources["document"], mapping["document"])
        b = select(sources["trace"], mapping["trace"])
        fields[name] = dict(document=a, trace=b, paths=mapping,
                            state=compare(a, b, mapping.get("kind", "exact")))
        if isinstance(a, JsonFraction) or isinstance(b, JsonFraction):
            fields[name]["numeric_tokens"] = [k for k, v in (("document", a), ("trace", b))
                                               if isinstance(v, JsonFraction)]
    scores, score_hash = read(config["scores"])
    if type(scores["case"]) is not str or scores["case"] != config["case"]:
        raise ValueError("score case mismatch")
    evidence = frozen["evidence"]
    if not isinstance(evidence, dict) or not evidence:
        raise ValueError("missing scoring evidence")
    changed = []
    for name, expected in evidence.items():
        path = (root / name).resolve()
        if not path.is_relative_to(root):
            raise ValueError("evidence outside project")
        if not path.is_file() or sha256(path.read_bytes()).hexdigest() != expected:
            changed.append(name)
    if config_hash != frozen["recipe"]:
        changed.append("recipe")
    if score_hash != frozen["scores"]:
        changed.append("scores")
    if not isinstance(scores["inputs"], dict):
        raise ValueError("invalid scoring inputs")
    changed.extend(sorted(key for key in scores["inputs"].keys() | digests.keys()
                          if key not in digests or scores["inputs"].get(key) != digests[key]))
    history = scores["history"]
    if not isinstance(history, list):
        raise ValueError("invalid scoring history")
    versions = set()
    for record in history:
        version = record["revision"]
        failures = record["failed"]
        if (type(version) is not str or not version.strip() or version in versions
                or not isinstance(failures, list) or not all(type(f) is str and f for f in failures)):
            raise ValueError("invalid scoring history")
        versions.add(version)
    reference = None
    required_true = frozen.get("required_true", [])
    if not isinstance(required_true, list) or any(k not in required for k in required_true):
        raise ValueError("required_true must name required fields")
    for key in required_true:
        field = fields.get(key)
        if field and field["state"] == "match" and field["document"] is not True:
            field["state"] = "conflict"
    states = {f["state"] for f in fields.values()}
    missing = {k for k in required if k not in fields or fields[k]["state"] in ("invalid", "missing")}
    if "reference" in frozen:
        ref = frozen["reference"]
        data, checksum = read(ref["file"])
        if checksum in digests.values():
            raise ValueError("reference must be a distinct input")
        case_id = select(data, ref["case"])
        if type(case_id) is not str or case_id != config["case"]:
            raise ValueError("reference case mismatch")
        if checksum != ref["sha256"]:
            changed.append("reference")
        if not isinstance(ref["fields"], dict) or not ref["fields"]:
            raise ValueError("missing reference fields")
        comparisons = {}
        for key, path in ref["fields"].items():
            value = select(data, path)
            field = fields.get(key, {})
            kind = field.get("paths", {}).get("kind", "exact")
            checks = {k: compare(field.get(k), value, kind) for k in sources}
            states.update(checks.values())
            if {"invalid", "missing"}.intersection(checks.values()):
                missing.add(key)
            comparisons[key] = dict(checks, value=value, path=path)
            if isinstance(value, JsonFraction):
                comparisons[key]["numeric_token"] = True
        reference = dict(file=ref["file"], sha256=checksum, case=ref["case"], fields=comparisons)
    active = frozen.get("active_revision")
    reasons = ["inputs_changed"] if changed else []
    if type(active) is not str or not active.strip():
        reasons.append("active_revision_missing")
    elif active != revision:
        reasons.append("revision_mismatch")
    if revision not in versions:
        reasons.append("unscored_revision")
    state = "candidate"
    if "conflict" in states:
        state = "conflict"
    elif missing or states != {"match"}:
        state = "incomplete"
    elif reasons:
        state = "stale"
    elif any(record["revision"] == revision and record["failed"] for record in history):
        state = "rejected"
    return dict(case=config["case"], state=state, truth="unverified", fields=fields,
                sources={k: config[k] for k in sources}, inputs=digests,
                recipe_digest=config_hash, score_digest=score_hash, scored_inputs=scores["inputs"],
                revision=revision, active_revision=active, history=history,
                current=not reasons, stale_reasons=reasons,
                policy_digest=frozen_hash, changed=changed, missing_fields=sorted(missing), reference=reference,
                required_true=required_true, missing=["independent oracle", "independent review"])
