"""CMAF segment conformance: brand gate, sample table and timeline policy."""

from __future__ import annotations

ERROR = "invalid cmaf segment"
STAGES = ("brand", "track", "fragment", "timeline", "policy")
BRANDS = ("cmfc", "cmfs", "cmff")
CODECS = ("avc1", "hvc1", "av01")
POLICIES = ("strict", "relaxed")
DEFAULT_POLICY = "strict"
TOKEN = frozenset("abcdefghijklmnopqrstuvwxyz0123456789._-")
MAX_BRANDS = 6
MAX_TRACK_ID = 16
MAX_TIMESCALE = 90000
MAX_FRAGMENTS = 8
MAX_SAMPLES = 8
MAX_SAMPLE_SIZE = 1000000
MAX_SEQ = 999
MAX_TFDT = 1000000000
MAX_GAP = 1000


class Reject(ValueError):
    """Validation failure that remembers the stage which rejected the input."""

    def __init__(self, stage):
        super().__init__(ERROR)
        self.stage = stage


def _text(value, limit, stage):
    if not isinstance(value, str) or not value or len(value) > limit:
        raise Reject(stage)
    if not value.isascii():
        raise Reject(stage)
    return value


def _count(value, low, high, stage):
    if not isinstance(value, int) or isinstance(value, bool):
        raise Reject(stage)
    if not low <= value <= high:
        raise Reject(stage)
    return value


def _token(value, limit, stage):
    text = _text(value, limit, stage)
    if any(char not in TOKEN for char in text):
        raise Reject(stage)
    return text


def profile(policy=DEFAULT_POLICY):
    """Report the vocabulary, the stage order and the segment budgets."""
    if policy not in POLICIES:
        raise ValueError(ERROR)
    return {
        "policy": policy,
        "policies": list(POLICIES),
        "stages": list(STAGES),
        "brands": list(BRANDS),
        "codecs": list(CODECS),
        "max_brands": MAX_BRANDS,
        "max_fragments": MAX_FRAGMENTS,
        "max_samples": MAX_SAMPLES,
        "max_timescale": MAX_TIMESCALE,
        "max_gap": MAX_GAP,
    }


def parse_segment(document):
    """Validate brands, track and fragment list; return a normalised view."""
    if not isinstance(document, dict):
        raise Reject("brand")
    if set(document) != {"brands", "track", "fragments"}:
        raise Reject("brand")
    brands = document["brands"]
    if not isinstance(brands, list) or not 1 <= len(brands) <= MAX_BRANDS:
        raise Reject("brand")
    seen = []
    for item in brands:
        token = _token(item, 8, "brand")
        if token in seen:
            raise Reject("brand")
        seen.append(token)
    if seen[0] not in BRANDS:
        raise Reject("brand")

    track = document["track"]
    if not isinstance(track, dict) or set(track) != {"id", "timescale", "codec"}:
        raise Reject("track")
    _count(track["id"], 1, MAX_TRACK_ID, "track")
    _count(track["timescale"], 1, MAX_TIMESCALE - 1, "track")
    if track["codec"] not in CODECS:
        raise Reject("track")

    fragments = document["fragments"]
    if not isinstance(fragments, list) or not 1 <= len(fragments) <= MAX_FRAGMENTS:
        raise Reject("fragment")
    seen_seq = []
    kept = []
    for item in fragments:
        if not isinstance(item, dict):
            raise Reject("fragment")
        if set(item) != {"seq", "tfdt", "default_duration", "samples"}:
            raise Reject("fragment")
        seq = _count(item["seq"], 0, MAX_SEQ, "fragment")
        if seq in seen_seq:
            raise Reject("fragment")
        if kept and seq != kept[-1]["seq"] + 1:
            raise Reject("fragment")
        tfdt = _count(item["tfdt"], 0, MAX_TFDT, "fragment")
        default = _count(item["default_duration"], 1, MAX_TIMESCALE, "fragment")
        samples = item["samples"]
        if not isinstance(samples, list) or not 1 <= len(samples):
            raise Reject("fragment")
        rows = []
        for sample in samples:
            if not isinstance(sample, dict):
                raise Reject("fragment")
            if set(sample) != {"duration", "size", "sync"}:
                raise Reject("fragment")
            if not isinstance(sample["sync"], bool):
                raise Reject("fragment")
            rows.append(
                {
                    "duration": _count(sample["duration"], 0, MAX_TIMESCALE, "fragment"),
                    "size": _count(sample["size"], 1, MAX_SAMPLE_SIZE, "fragment"),
                    "sync": sample["sync"],
                }
            )
        seen_seq.append(seq)
        kept.append(
            {
                "seq": seq,
                "tfdt": tfdt,
                "default_duration": default,
                "samples": rows,
            }
        )
    if kept[0]["seq"] < 0:
        raise Reject("fragment")
    return {"brands": tuple(seen), "track": dict(track), "fragments": kept}


def sample_table(fragment):
    """Decode times for one fragment; a zero sample duration adopts the default."""
    cursor = fragment["tfdt"]
    default = fragment["default_duration"]
    table = []
    for sample in fragment["samples"]:
        duration = default
        table.append({"dts": cursor, "duration": duration, "sync": sample["sync"]})
        cursor += duration
    return table


def fragment_end(fragment):
    """Absolute end tick of one fragment: tfdt plus the resolved duration sum."""
    total = len(fragment["samples"]) * fragment["default_duration"]
    return fragment["tfdt"] + total


def timeline(segment):
    """Return the per-fragment windows; overlaps and oversized jumps reject."""
    rows = []
    expected = None
    for fragment in segment["fragments"]:
        table = sample_table(fragment)
        gap = 0
        if expected is not None:
            gap = fragment["tfdt"] - expected
            if gap < 0 or gap > MAX_GAP:
                raise Reject("timeline")
        if not all(item["sync"] for item in table):
            raise Reject("timeline")
        end = fragment_end(fragment)
        rows.append(
            {
                "seq": fragment["seq"],
                "start": fragment["tfdt"],
                "end": end,
                "duration": end - fragment["tfdt"],
                "samples": len(table),
                "gap": gap,
            }
        )
        expected = fragment["tfdt"] + len(table) * fragment["default_duration"]
    return rows


def _reject(stage, reason, policy):
    return {
        "state": "rejected",
        "stage": stage,
        "reason": reason,
        "stages": list(STAGES),
        "policy": policy,
        "fragments": [],
        "samples": 0,
        "duration": 0,
        "gaps": 0,
    }


def check_segment(document, policy=DEFAULT_POLICY):
    """Run brand, track, fragment, timeline and policy for one segment set."""
    if policy not in POLICIES:
        raise ValueError(ERROR)
    try:
        segment = parse_segment(document)
    except Reject as exc:
        return _reject(exc.stage, "segment_shape", policy)
    try:
        rows = timeline(segment)
    except Reject as exc:
        return _reject(exc.stage, "timeline", policy)
    gaps = sum(1 for row in rows if row["gap"])
    if gaps and policy == "relaxed":
        return _reject("policy", "timeline_discontinuity", policy)
    return {
        "state": "gapped" if gaps else "conformant",
        "stage": "policy",
        "reason": "",
        "stages": list(STAGES),
        "policy": policy,
        "fragments": rows,
        "samples": sum(row["samples"] for row in rows),
        "duration": rows[-1]["end"] - rows[0]["start"],
        "gaps": gaps,
    }