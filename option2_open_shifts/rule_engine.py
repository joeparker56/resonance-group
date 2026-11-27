#!/usr/bin/env python3
"""Deterministic eligibility + ranking engine for open shifts.

Usage:  python rule_engine.py [data_dir] [out_dir]

Reads the CSVs described in README.md and writes:
  ranked_candidates.csv  ranked list of candidates per open shift (schema in README)
  eligibility.csv        every (shift, caregiver) pair with status / first failing rule

Standard library only. No clock, no randomness: same inputs -> byte-identical outputs.
"""
import csv
import math
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

# ----------------------------------------------------------------- constants
MAX_KM = 25.0
SPEED_KMH = 30.0
TRAVEL_BUFFER_MIN = 10.0
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
STATUS_ORDER = {"eligible": 0, "eligible_needs_approval": 1, "needs_review": 2}

RULE_ORDER = [
    "WRONG_AGENCY", "NOT_ACTIVE", "CALLED_OUT", "BLOCKED_BY_PATIENT",
    "SKILL_MISMATCH", "CERT_MISSING", "CERT_EXPIRED", "LANGUAGE",
    "GENDER_REQUIRED", "TOO_FAR", "UNAVAILABLE", "DOUBLE_BOOKED",
    "TRAVEL_INFEASIBLE", "OVER_HOURS",
]


# ------------------------------------------------------------ normalisation
def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def hhmm(s):
    h, m = s.strip().split(":")
    return int(h) * 60 + int(m)


def parse_date(s):
    s = s.strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    raise ValueError(f"unrecognised date: {s!r}")


def norm_skills(raw):
    """'P.C.A./hha', 'Personal care aide; Home health aide' -> {'PCA','HHA','CNA'}."""
    out = set()
    for tok in re.split(r"[;,/]", raw):
        t = re.sub(r"[^a-z]", "", tok.lower())
        if t in ("pca", "personalcareaide"):
            out.add("PCA")
        elif t in ("hha", "homehealthaide"):
            out.add("HHA")
        elif t == "cna":
            out.add("CNA")
        elif t:
            raise ValueError(f"unknown skill token: {tok!r}")
    return out


def norm_certs(raw):
    """'Hoyer lift (exp 2026-12-19); Dementia care (exp 07/24/2027)' -> {name: date}."""
    out = {}
    for part in raw.split(";"):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(.+?)\s*\(exp\s+([^)]+)\)", part)
        if not m:
            raise ValueError(f"unparseable certification: {part!r}")
        out[m.group(1).strip().lower()] = parse_date(m.group(2))
    return out


def split_list(raw):
    return [t.strip() for t in raw.split(";") if t.strip()]


def parse_clock(h, mm, ampm):
    h = int(h)
    mm = int(mm or 0)
    if ampm:
        h = h % 12 + (12 if ampm.lower() == "pm" else 0)
    return h * 60 + mm


def parse_notes(note):
    """Parse free-text availability into {weekday: (start, end)} or None if ambiguous.

    Handles: 'Available 08:00-16:00, not Mon, Fri' / 'Can work 6am to 3pm. Off Thu and Fri'
             / 'No Tue/Fri. Hours 06:00 to 22:00, text me first' / '... not any day off'.
    Anything we cannot parse with confidence returns None (-> needs_review).
    """
    m = re.search(r"(\d{1,2}):(\d{2})\s*(?:-|to)\s*(\d{1,2}):(\d{2})", note)
    if m:
        start = parse_clock(m.group(1), m.group(2), None)
        end = parse_clock(m.group(3), m.group(4), None)
    else:
        m = re.search(r"(\d{1,2})\s*(am|pm)\s*to\s*(\d{1,2})\s*(am|pm)", note, re.I)
        if not m:
            return None
        start = parse_clock(m.group(1), 0, m.group(2))
        end = parse_clock(m.group(3), 0, m.group(4))
    if end <= start:
        return None
    off = set(re.findall(r"\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b", note))
    return {d: (start, end) for d in WEEKDAYS if d not in off}


def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def travel_minutes(km):
    return km / SPEED_KMH * 60.0 + TRAVEL_BUFFER_MIN


# ------------------------------------------------------------------ context
class Context:
    def __init__(self, data_dir):
        d = Path(data_dir)
        self.shifts = sorted(read_csv(d / "open_shifts.csv"), key=lambda r: r["shift_id"])
        self.open_ids = {s["shift_id"] for s in self.shifts}

        self.patients = {}
        for r in read_csv(d / "patients.csv"):
            self.patients[r["patient_id"]] = {
                "agency": r["agency_id"],
                "lat": float(r["home_lat"]), "lon": float(r["home_lon"]),
                "language": r["language"].strip().lower(),
                "needs": r["care_needs"].strip().upper(),
                "req_certs": [c.lower() for c in split_list(r["required_certifications"])],
                "gender": r["caregiver_gender"].strip().lower(),
                "blocked": {c.strip() for c in re.split(r"[;,]", r["blocked_caregivers"]) if c.strip()},
            }

        self.caregivers = {}
        notes = {}
        for r in read_csv(d / "caregivers.csv"):
            cid = r["caregiver_id"]
            self.caregivers[cid] = {
                "agency": r["agency_id"], "status": r["status"].strip().lower(),
                "gender": r["gender"].strip().upper(),
                "languages": {l.lower() for l in split_list(r["languages"])},
                "skills": norm_skills(r["skills"]), "certs": norm_certs(r["certifications"]),
                "lat": float(r["home_lat"]), "lon": float(r["home_lon"]),
                "max_hours": float(r["max_weekly_hours"]),
                "overtime_ok": r["overtime_ok"].strip().upper() == "Y",
            }
            notes[cid] = r["availability_notes"].strip()

        # availability: form rows win; otherwise parse notes; otherwise unknown (None)
        form = defaultdict(dict)
        for r in read_csv(d / "availability.csv"):
            form[r["caregiver_id"]][r["weekday"]] = (hhmm(r["start"]), hhmm(r["end"]))
        self.availability = {}
        for cid in sorted(self.caregivers):
            if cid in form:
                self.availability[cid] = dict(form[cid])
            elif notes[cid]:
                self.availability[cid] = parse_notes(notes[cid])  # may be None
            else:
                self.availability[cid] = None

        self.history = {}
        for r in read_csv(d / "caregiver_history.csv"):
            offers = int(r["shift_offers_90d"])
            self.history[r["caregiver_id"]] = {
                "rate": int(r["offers_accepted_90d"]) / offers if offers else 0.0,
                "no_shows": int(r["no_shows_90d"]),
                "resp": int(r["median_response_minutes"]),
            }
        self.prior = {}
        for r in read_csv(d / "patient_caregiver_history.csv"):
            self.prior[(r["caregiver_id"], r["patient_id"])] = int(r["visits_last_12_months"])

        # scheduled visits per caregiver, minus visits that are being called out
        self.visits = defaultdict(list)   # cid -> [(date, start, end, patient_id)]
        self.hours = defaultdict(float)   # cid -> scheduled hours this week
        for r in read_csv(d / "schedule_week.csv"):
            if r["visit_id"] in self.open_ids:
                continue
            s, e = hhmm(r["start"]), hhmm(r["end"])
            self.visits[r["caregiver_id"]].append((parse_date(r["date"]), s, e, r["patient_id"]))
            self.hours[r["caregiver_id"]] += (e - s) / 60.0


# -------------------------------------------------------------------- rules
def evaluate(ctx, shift, cid):
    """Return (status, reason_code, review_reason, approval, metrics).

    status is one of eligible | eligible_needs_approval | needs_review | excluded.
    Rules run in RULE_ORDER; the first hard failure wins.
    """
    pt = ctx.patients[shift["patient_id"]]
    cg = ctx.caregivers[cid]
    day = parse_date(shift["date"])
    start, end = hhmm(shift["start"]), hhmm(shift["end"])
    assert end > start, f"shift {shift['shift_id']} crosses midnight (unsupported)"
    km = haversine_km(cg["lat"], cg["lon"], pt["lat"], pt["lon"])
    duration = (end - start) / 60.0
    before = ctx.hours.get(cid, 0.0)
    metrics = {"km": km, "before": before, "after": before + duration}

    def fail(code):
        return "excluded", code, "", False, metrics

    if cg["agency"] != pt["agency"]:
        return fail("WRONG_AGENCY")
    if cg["status"] != "active":
        return fail("NOT_ACTIVE")
    if cid == shift["original_caregiver_id"]:
        return fail("CALLED_OUT")
    if cid in pt["blocked"]:
        return fail("BLOCKED_BY_PATIENT")

    # PCA visits: any aide skill qualifies. HHA visits: HHA or CNA.
    need = pt["needs"]
    ok_skills = {"HHA", "CNA"} if need == "HHA" else {"PCA", "HHA", "CNA"}
    if not (cg["skills"] & ok_skills):
        return fail("SKILL_MISMATCH")

    for cert in pt["req_certs"]:
        if cert not in cg["certs"]:
            return fail("CERT_MISSING")
        if cg["certs"][cert] < day:
            return fail("CERT_EXPIRED")

    if pt["language"] not in cg["languages"]:
        return fail("LANGUAGE")

    g = pt["gender"]
    if g.startswith("requires") and cg["gender"] != g.split()[1][0].upper():
        return fail("GENDER_REQUIRED")

    if km > MAX_KM:
        return fail("TOO_FAR")

    # availability: True / False / None (unknown)
    avail = ctx.availability[cid]
    review = ""
    if avail is None:
        review = "AVAILABILITY_UNPARSEABLE"
    else:
        window = avail.get(WEEKDAYS[day.weekday()])
        if window is None or not (window[0] <= start and end <= window[1]):
            return fail("UNAVAILABLE")

    others = [v for v in ctx.visits.get(cid, []) if v[0] == day]
    for _, s2, e2, _ in others:
        if s2 < end and e2 > start:
            return fail("DOUBLE_BOOKED")
    for _, s2, e2, p2 in others:
        p = ctx.patients[p2]
        t = travel_minutes(haversine_km(p["lat"], p["lon"], pt["lat"], pt["lon"]))
        gap = (start - e2) if e2 <= start else (s2 - end)
        if gap < t:
            return fail("TRAVEL_INFEASIBLE")

    approval = False
    if metrics["after"] > cg["max_hours"] + 1e-9:
        if not cg["overtime_ok"]:
            return fail("OVER_HOURS")
        approval = True

    if review:
        return "needs_review", "", review, approval, metrics
    return ("eligible_needs_approval" if approval else "eligible"), "", "", approval, metrics


# ------------------------------------------------------------------ ranking
def fmt(x, nd):
    return f"{round(x, nd):g}"


def build(ctx):
    elig_rows, ranked_rows, funnel = [], [], Counter()
    no_cover = []
    for shift in ctx.shifts:
        cands = []
        for cid in sorted(ctx.caregivers):
            status, code, review, approval, m = evaluate(ctx, shift, cid)
            elig_rows.append({
                "shift_id": shift["shift_id"], "caregiver_id": cid,
                "status": status, "reason_code": code, "review_reason": review,
            })
            if status == "excluded":
                funnel[code] += 1
                continue
            h = ctx.history.get(cid, {"rate": 0.0, "no_shows": 0, "resp": 10 ** 6})
            cands.append({
                "cid": cid, "status": status, "approval": approval, "review": review,
                "prior": ctx.prior.get((cid, shift["patient_id"]), 0),
                # round before sorting so rank_basis reproduces the order exactly
                "rate": round(h["rate"], 4), "ns": h["no_shows"], "resp": h["resp"],
                "km": round(m["km"], 2), "before": m["before"], "after": m["after"],
                "max": ctx.caregivers[cid]["max_hours"],
            })
        cands.sort(key=lambda c: (STATUS_ORDER[c["status"]], -c["prior"], -c["rate"],
                                  c["ns"], c["resp"], c["km"], c["cid"]))
        if not cands:
            no_cover.append(shift["shift_id"])
            ranked_rows.append({"shift_id": shift["shift_id"], "status": "NO_COVER"})
            continue
        for i, c in enumerate(cands, 1):
            ranked_rows.append({
                "shift_id": shift["shift_id"], "rank": i, "caregiver_id": c["cid"],
                "status": c["status"],
                "requires_coordinator_approval": "Y" if c["approval"] else "N",
                "review_reason": c["review"],
                "prior_visits_patient": c["prior"],
                "acceptance_rate_90d": f"{c['rate']:.4f}",
                "no_shows_90d": c["ns"],
                "median_response_minutes": c["resp"],
                "distance_km": f"{c['km']:.2f}",
                "weekly_hours_before": fmt(c["before"], 2),
                "weekly_hours_after": fmt(c["after"], 2),
                "max_weekly_hours": fmt(c["max"], 2),
                "rank_basis": (f"A{int(c['approval'])}|P{c['prior']}|R{c['rate']:.4f}|"
                               f"N{c['ns']}|M{c['resp']}|D{c['km']:.2f}|{c['cid']}"),
            })
    return elig_rows, ranked_rows, funnel, no_cover


RANKED_COLS = [
    "shift_id", "rank", "caregiver_id", "status", "requires_coordinator_approval",
    "review_reason", "prior_visits_patient", "acceptance_rate_90d", "no_shows_90d",
    "median_response_minutes", "distance_km", "weekly_hours_before",
    "weekly_hours_after", "max_weekly_hours", "rank_basis",
    "violation_codes", "detail", "action_needed",  # only filled for best_fit_fallback rows
]
ELIG_COLS = ["shift_id", "caregiver_id", "status", "reason_code", "review_reason"]


def write_csv(path, cols, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def main():
    here = Path(__file__).resolve().parent
    data_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else here
    out_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else here
    ctx = Context(data_dir)
    elig, ranked, funnel, no_cover = build(ctx)
    import best_fit  # local import: best_fit imports this module
    ranked = best_fit.merge_fallback(ctx, ranked)
    write_csv(out_dir / "ranked_candidates.csv", RANKED_COLS, ranked)
    write_csv(out_dir / "eligibility.csv", ELIG_COLS, elig)

    counts = Counter(r["status"] for r in elig)
    print(f"{len(ctx.shifts)} shifts x {len(ctx.caregivers)} caregivers = {len(elig)} pairs")
    for k in ("eligible", "eligible_needs_approval", "needs_review", "excluded"):
        print(f"  {k:26s}{counts[k]:6d}")
    print("Exclusions by first failing rule:")
    for code in RULE_ORDER:
        print(f"  {code:20s}{funnel[code]:6d}")
    print(f"Shifts with no eligible cover: {len(no_cover)} {no_cover}")
    fb = {r["shift_id"] for r in ranked if r["status"] == "best_fit_fallback"}
    print(f"  best-fit fallback rows added for {len(fb)}; "
          f"still NO_COVER: {sorted(set(no_cover) - fb)}")


if __name__ == "__main__":
    main()
