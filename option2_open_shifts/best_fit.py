#!/usr/bin/env python3
"""Best-fit fallback for open shifts that have no eligible caregiver.

Usage:  python rule_engine.py [data_dir] [out_dir]   (best_fit.py is used automatically)

For each shift marked NO_COVER by rule_engine.py, ranks caregivers by how little
they miss, using a strict importance order (most -> least important):

  1. Same agency and active          ABSOLUTE: never suggested if failed
     (also: not the caller-out, not blocked by the patient)
  2. Skill (HHA visit needs HHA/CNA)           SKILL_MISMATCH
  3. Certifications                            CERT_MISSING, then CERT_EXPIRED
                                               (expired is the lesser miss; fewer
                                               days expired is better)
  4. Gender (only when the patient requires)   GENDER_REQUIRED
  5. Language                                  LANGUAGE
  6. Travel / schedule                         TOO_FAR, TRAVEL_INFEASIBLE,
                                               UNAVAILABLE, DOUBLE_BOOKED
  7. Scheduled hours                           OVER_HOURS (least important; some
                                               overtime is acceptable, less is better)

Ranking is lexicographic: a caregiver who only misses a lower tier always beats one
who misses a higher tier, whatever the sizes. Order of comparison:
  (a) violation flags in importance order (0 = met, 1 = missed),
  (b) magnitudes in importance order: days expired, missing-cert count, travel/
      schedule shortfall minutes, overtime hours,
  (c) prior visits to the patient (desc), acceptance rate (desc), no-shows,
      response minutes, distance, caregiver_id.
Deterministic; ties are impossible because caregiver_id ends the key.

Output: rows with status best_fit_fallback inside ranked_candidates.csv (written by
rule_engine.py, which calls merge_fallback). These caregivers are NOT eligible; `action_needed`
says what a coordinator must resolve.
"""
import sys
from pathlib import Path

import rule_engine as re_
from rule_engine import (MAX_KM, SPEED_KMH, WEEKDAYS, Context, haversine_km, hhmm,
                         parse_date, travel_minutes)

TOP_N = 5

# (flag name, rule codes in the tier). Order = importance, most important first.
FLAGS = ["SKILL", "CERT_MISSING", "CERT_EXPIRED", "GENDER", "LANGUAGE", "LOGISTICS", "HOURS"]

ACTIONS = {
    "SKILL_MISMATCH": "Caregiver lacks required skill (HHA/CNA): coordinator exception",
    "CERT_MISSING": "Required certification missing: needs certification or exception",
    "CERT_EXPIRED": "Certification expired: renew or coordinator exception",
    "GENDER_REQUIRED": "Patient requires a different gender: needs patient consent",
    "LANGUAGE": "Language mismatch: interpreter or patient consent",
    "UNAVAILABLE": "Ask caregiver to extend availability",
    "DOUBLE_BOOKED": "Move or reassign the conflicting visit",
    "TRAVEL_INFEASIBLE": "Ask caregiver to accept tight travel or shifted start",
    "TOO_FAR": "Coordinator exception to 25 km limit; confirm caregiver agrees",
    "OVER_HOURS": "Overtime beyond weekly maximum: coordinator approval",
}

def absolute_ok(ctx, shift, cid):
    """Never-relaxed rules: same agency, active, not the caller-out, not blocked."""
    pt = ctx.patients[shift["patient_id"]]
    cg = ctx.caregivers[cid]
    return (cg["agency"] == pt["agency"] and cg["status"] == "active"
            and cid != shift["original_caregiver_id"] and cid not in pt["blocked"])


def assess(ctx, shift, cid):
    """Return dict: codes, details, flags {name: 0/1}, mags {name: number}, km."""
    pt = ctx.patients[shift["patient_id"]]
    cg = ctx.caregivers[cid]
    day = parse_date(shift["date"])
    start, end = hhmm(shift["start"]), hhmm(shift["end"])
    codes, details = [], []
    flags = {f: 0 for f in FLAGS}
    mags = {"days_expired": 0, "certs_missing": 0, "logistics_min": 0.0, "ot_hours": 0.0}

    ok_skills = {"HHA", "CNA"} if pt["needs"] == "HHA" else {"PCA", "HHA", "CNA"}
    if not (cg["skills"] & ok_skills):
        flags["SKILL"] = 1
        codes.append("SKILL_MISMATCH")
        details.append("lacks " + "/".join(sorted(ok_skills)))

    for cert in pt["req_certs"]:
        if cert not in cg["certs"]:
            flags["CERT_MISSING"] = 1
            mags["certs_missing"] += 1
            codes.append("CERT_MISSING")
            details.append(f"missing {cert}")
        elif cg["certs"][cert] < day:
            days = (day - cg["certs"][cert]).days
            flags["CERT_EXPIRED"] = 1
            mags["days_expired"] += days
            codes.append("CERT_EXPIRED")
            details.append(f"{cert} expired {days} day(s) before shift")

    g = pt["gender"]
    if g.startswith("requires") and cg["gender"] != g.split()[1][0].upper():
        flags["GENDER"] = 1
        codes.append("GENDER_REQUIRED")
        details.append(f"patient {g}")

    if pt["language"] not in cg["languages"]:
        flags["LANGUAGE"] = 1
        codes.append("LANGUAGE")
        details.append(f"does not speak {pt['language']}")

    # --- logistics (tier 6), each shortfall in minutes
    km = haversine_km(cg["lat"], cg["lon"], pt["lat"], pt["lon"])
    if km > MAX_KM:
        m = (km - MAX_KM) / SPEED_KMH * 60.0
        flags["LOGISTICS"] = 1
        mags["logistics_min"] += m
        codes.append("TOO_FAR")
        details.append(f"{km - MAX_KM:.1f} km over the {MAX_KM:g} km limit")

    avail = ctx.availability[cid]
    if avail is not None:
        w = avail.get(WEEKDAYS[day.weekday()])
        if w is None:
            short = end - start
            txt = "not available that day"
        else:
            short = max(0, w[0] - start) + max(0, end - w[1])
            txt = f"{short} min of shift outside declared hours"
        if short:
            flags["LOGISTICS"] = 1
            mags["logistics_min"] += short
            codes.append("UNAVAILABLE")
            details.append(txt)

    others = [v for v in ctx.visits.get(cid, []) if v[0] == day]
    overlap = [v for v in others if v[1] < end and v[2] > start]
    if overlap:
        displaced = sum(v[2] - v[1] for v in overlap)
        flags["LOGISTICS"] = 1
        mags["logistics_min"] += displaced
        codes.append("DOUBLE_BOOKED")
        details.append(f"overlaps {len(overlap)} visit(s) totalling {displaced} min")
    overlap_keys = {(v[1], v[2], v[3]) for v in overlap}
    short_travel = 0.0
    for _, s2, e2, p2 in others:
        if (s2, e2, p2) in overlap_keys:
            continue
        p = ctx.patients[p2]
        t = travel_minutes(haversine_km(p["lat"], p["lon"], pt["lat"], pt["lon"]))
        gap = (start - e2) if e2 <= start else (s2 - end)
        short_travel += max(0.0, t - gap)
    if short_travel > 0:
        flags["LOGISTICS"] = 1
        mags["logistics_min"] += short_travel
        codes.append("TRAVEL_INFEASIBLE")
        details.append(f"{short_travel:.0f} min short on travel")

    # --- hours (tier 7). Overtime-OK caregivers going over are already eligible with
    # approval, so any caregiver reaching here and over the cap is a violation only
    # if they do not accept overtime; OT-ok overage is shown but not penalised.
    after = ctx.hours.get(cid, 0.0) + (end - start) / 60.0
    if after > cg["max_hours"] + 1e-9:
        over = after - cg["max_hours"]
        if cg["overtime_ok"]:
            details.append(f"{over:.2f} h over max (overtime OK, needs approval)")
        else:
            flags["HOURS"] = 1
            mags["ot_hours"] += over
            codes.append("OVER_HOURS")
            details.append(f"{over:.2f} h over max {cg['max_hours']:g} h (no overtime)")
    return {"codes": codes, "details": details, "flags": flags, "mags": mags, "km": km}


def best_fit_for_shift(ctx, shift):
    cands = []
    for cid in sorted(ctx.caregivers):
        if not absolute_ok(ctx, shift, cid):
            continue
        a = assess(ctx, shift, cid)
        if not a["codes"]:  # would have been eligible
            continue
        h = ctx.history.get(cid, {"rate": 0.0, "no_shows": 0, "resp": 10 ** 6})
        flag_t = tuple(a["flags"][f] for f in FLAGS)
        m = a["mags"]
        mag_t = (m["certs_missing"], m["days_expired"], round(m["logistics_min"], 1),
                 round(m["ot_hours"], 2))
        cands.append({
            "cid": cid, "a": a, "flag_t": flag_t, "mag_t": mag_t,
            "prior": ctx.prior.get((cid, shift["patient_id"]), 0),
            "rate": round(h["rate"], 4), "ns": h["no_shows"], "resp": h["resp"],
            "km": round(a["km"], 2),
        })
    cands.sort(key=lambda c: (c["flag_t"], c["mag_t"], -c["prior"], -c["rate"],
                              c["ns"], c["resp"], c["km"], c["cid"]))
    return cands[:TOP_N]


def fmt(x):
    return f"{round(x, 2):g}"


def merge_fallback(ctx, ranked_rows):
    """Replace each NO_COVER placeholder row with ranked best-fit rows (status
    best_fit_fallback). Shifts with no near miss keep their NO_COVER row."""
    by_id = {s["shift_id"]: s for s in ctx.shifts}
    out = []
    for row in ranked_rows:
        if row["status"] != "NO_COVER":
            out.append(row)
            continue
        shift = by_id[row["shift_id"]]
        cands = best_fit_for_shift(ctx, shift)
        if not cands:
            out.append(row)
            continue
        dur = (hhmm(shift["end"]) - hhmm(shift["start"])) / 60.0
        for i, c in enumerate(cands, 1):
            a = c["a"]
            codes = a["codes"]
            before = ctx.hours.get(c["cid"], 0.0)
            out.append({
                "shift_id": shift["shift_id"], "rank": i, "caregiver_id": c["cid"],
                "status": "best_fit_fallback",
                "requires_coordinator_approval": "Y",
                "review_reason": "",
                "prior_visits_patient": c["prior"],
                "acceptance_rate_90d": f"{c['rate']:.4f}",
                "no_shows_90d": c["ns"], "median_response_minutes": c["resp"],
                "distance_km": f"{c['km']:.2f}",
                "weekly_hours_before": fmt(before),
                "weekly_hours_after": fmt(before + dur),
                "max_weekly_hours": fmt(ctx.caregivers[c["cid"]]["max_hours"]),
                "rank_basis": ("F" + "".join(map(str, c["flag_t"])) +
                               f"|X{c['mag_t'][0]}|E{c['mag_t'][1]}|L{c['mag_t'][2]:g}|"
                               f"O{c['mag_t'][3]:g}|P{c['prior']}|R{c['rate']:.4f}|"
                               f"N{c['ns']}|M{c['resp']}|D{c['km']:.2f}|{c['cid']}"),
                "violation_codes": ";".join(codes),
                "detail": "; ".join(a["details"]),
                "action_needed": "; ".join(dict.fromkeys(ACTIONS[k] for k in codes)),
            })
    return out


if __name__ == "__main__":
    re_.main()  # rule_engine.main merges the fallback into ranked_candidates.csv
