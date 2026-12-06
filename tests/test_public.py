"""Public smoke tests for the CMAF segment conformance exercise."""

from __future__ import annotations

import pytest

from cmafcheck import (
    STAGES,
    check_segment,
    fragment_end,
    parse_segment,
    profile,
    sample_table,
    timeline,
)


def fragment(seq=1, tfdt=0, default=3000, durations=(3000,), syncs=(True,)):
    return {
        "seq": seq,
        "tfdt": tfdt,
        "default_duration": default,
        "samples": [
            {"duration": duration, "size": 100, "sync": sync}
            for duration, sync in zip(durations, syncs)
        ],
    }


def segment(brands=("cmfc",), track=None, fragments=None):
    return {
        "brands": list(brands),
        "track": track or {"id": 1, "timescale": 90000, "codec": "hvc1"},
        "fragments": list(fragments or [fragment()]),
    }


def test_brand_gate_and_profile():
    prof = profile()
    assert prof["stages"] == list(STAGES)
    assert prof["brands"] == ["cmfc", "cmfs", "cmff"]
    assert prof["max_timescale"] == 90000 and prof["max_gap"] == 1000
    assert parse_segment(segment(brands=["iso6", "cmfc"]))["brands"] == ("iso6", "cmfc")
    with pytest.raises(ValueError):
        parse_segment(segment(brands=["iso6"]))
    with pytest.raises(ValueError):
        profile("loose")


def test_sample_table_default_duration_fallback():
    frag = fragment(default=1500, durations=(3000, 0, 2000), syncs=(True, False, False))
    table = sample_table(frag)
    assert [row["dts"] for row in table] == [0, 3000, 4500]
    assert [row["duration"] for row in table] == [3000, 1500, 2000]
    assert table[0]["sync"] is True and table[1]["sync"] is False


def test_fragment_end_matches_resolved_table():
    frag = fragment(tfdt=9000, default=1500, durations=(3000, 0, 2000),
                    syncs=(True, False, False))
    assert fragment_end(frag) == 15500
    assert fragment_end(frag) - frag["tfdt"] == 6500


def test_sequence_and_sample_bounds():
    pair = segment(fragments=[fragment(seq=1), fragment(seq=2, tfdt=3000)])
    assert [item["seq"] for item in parse_segment(pair)["fragments"]] == [1, 2]
    with pytest.raises(ValueError):
        parse_segment(segment(fragments=[fragment(seq=3), fragment(seq=4, tfdt=3000)]))
    with pytest.raises(ValueError):
        parse_segment(segment(fragments=[fragment(seq=1), fragment(seq=3, tfdt=3000)]))
    with pytest.raises(ValueError):
        parse_segment(
            segment(
                fragments=[
                    fragment(durations=(100,) * 9, syncs=(True,) * 9),
                ]
            )
        )


def test_policy_gap_handling():
    gapped = segment(fragments=[fragment(seq=1, tfdt=0), fragment(seq=2, tfdt=3500)])
    out = check_segment(gapped, "strict")
    assert out["state"] == "rejected" and out["stage"] == "policy"
    assert out["stages"] == list(STAGES)
    relaxed = check_segment(gapped, "relaxed")
    assert relaxed["state"] == "gapped" and relaxed["gaps"] == 1
    assert relaxed["fragments"][1]["gap"] == 500
    assert timeline(parse_segment(gapped))[1]["start"] == 3500