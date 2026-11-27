---
noteId: "58967d21ea4011f195749b50d2c5de28"
tags: []

---

# Option 2: open shifts for the week of 30 November 2026

45 caregivers have called out of visits on Monday 30 November and Tuesday 1 December. Each needs cover from the same agency.

| File | What it is |
|---|---|
| `open_shifts.csv` | The shifts that need cover, who called out, when and why. |
| `schedule_week.csv` | Every visit already scheduled this week. |
| `caregivers.csv` | Caregivers: status, gender, languages, skills, certifications and expiry dates, home location, car, maximum weekly hours, whether they'll accept overtime, and free-text availability notes for some. |
| `availability.csv` | Declared weekly availability for caregivers who've filled in the form. The rest only have notes in `caregivers.csv`. |
| `patients.csv` | Patients: language, care needs, required certifications, caregiver gender preference or requirement, and caregivers they've asked not to see again. |
| `caregiver_history.csv` | Shift offers, acceptances, no-shows and response times over the last 90 days. |
| `patient_caregiver_history.csv` | How often each caregiver has visited each patient. |

Agency policy:
- Cover must come from the same agency, from an active caregiver who isn't the one who called out.
- HHA needs an HHA or CNA caregiver. Required certifications must be valid on the day of the shift.
- The caregiver must speak the patient's language. "Requires" a gender is a hard rule; "prefers" is not.
- Allow travel between visits at 30 km/h plus 10 minutes. Don't offer shifts more than 25 km from the caregiver's home.
- Going over a caregiver's maximum weekly hours needs a coordinator's approval, and only for caregivers who accept overtime.
- Some shifts may have no one suitable.

---

## Sketch: deterministic eligibility architecture

Goal: for each open shift, produce the list of caregivers who may be offered it, and for every excluded caregiver the first rule that excluded them. No model calls and no randomness: the same inputs always give the same output.

### Principles
- **Eligibility is a pure function** `eligible(shift, caregiver, context) -> (ok, reason_code)`. Hard rules only; no scoring.
- **Rules are a fixed, ordered list of small predicates.** The first failure wins and is recorded, so output is reproducible and auditable.
- **Ranking is separate from eligibility** (see the last section) and also deterministic, with a final tie-break on `caregiver_id`.
- **Unknown is not "yes".** Ambiguous data (e.g. free-text availability notes) goes to a `needs_review` bucket instead of being guessed.

### Pipeline

```
 CSVs ──► 1. Load & normalise ──► 2. Build context ──► 3. Rule engine ──► 4. Output
                                                          (per shift ×
                                                           caregiver)
```

**1. Load & normalise** (`normalise.py`)
- Parse dates and times into `datetime`; shifts that cross midnight handled explicitly.
- Canonicalise skills: `pca`, `PCA`, `H.H.A.`, `Home health aide` -> `{PCA, HHA, CNA}`. Split list columns on `;` and `,`.
- Parse certifications into `{name: expiry_date}` from `Hoyer lift (exp 2026-12-19)`.
- Canonicalise languages and call-out reasons (`sick kid` / `Sick` etc. are informational only, not used in eligibility).
- Validate: unknown IDs, missing coordinates, duplicates. Fail loudly rather than skip rows.

**2. Build context** (`context.py`), computed once
- `patients[id]`, `caregivers[id]`, `blocked[patient] -> set(caregiver)`.
- `declared_availability[caregiver][weekday] -> [(start, end)]` from `availability.csv`.
- `visits[caregiver][date] -> sorted list of scheduled visits` from `schedule_week.csv`, with each caregiver's weekly hours so far.
- Open shifts that are themselves removed from the caregiver's original schedule (the person who called out no longer holds that visit).
- Distance function: haversine in km; travel minutes = `km / 30 * 60 + 10`.

**3. Rule engine** (`rules.py`), applied in this order (cheap checks first)

| # | Rule | Source | Reason code |
|---|---|---|---|
| 1 | Same agency as the patient | `agency_id` | `WRONG_AGENCY` |
| 2 | `status == active` | `caregivers.status` | `NOT_ACTIVE` |
| 3 | Not the caregiver who called out | `original_caregiver_id` | `CALLED_OUT` |
| 4 | Not in patient's `blocked_caregivers` | `patients` | `BLOCKED_BY_PATIENT` |
| 5 | Skill matches care need (HHA needs HHA or CNA) | `skills`, `care_needs` | `SKILL_MISMATCH` |
| 6 | Every required certification exists and expiry >= shift date | `certifications` | `CERT_MISSING` / `CERT_EXPIRED` |
| 7 | Speaks patient's language | `languages` | `LANGUAGE` |
| 8 | Gender rule: only if patient *requires*; "prefers" is not a filter | `caregiver_gender` | `GENDER_REQUIRED` |
| 9 | Home to patient <= 25 km | coordinates | `TOO_FAR` |
| 10 | Within declared availability for that weekday | `availability.csv` | `UNAVAILABLE` |
| 11 | No overlap with existing visits | `schedule_week` | `DOUBLE_BOOKED` |
| 12 | Travel feasible from previous visit and to next visit (30 km/h + 10 min) | schedule, coordinates | `TRAVEL_INFEASIBLE` |
| 13 | Weekly hours + shift <= `max_weekly_hours`; otherwise eligible only as `overtime_ok == Y`, flagged `NEEDS_APPROVAL` | `max_weekly_hours`, `overtime_ok` | `OVER_HOURS` |

Rule 10 has three outcomes: `available` (declared window covers the shift), `unavailable` (declared and does not cover), or `unknown` (no form, only free-text `availability_notes`). Unknown goes to `needs_review` and is not silently passed or failed. Notes could be parsed by simple keyword rules later, but any rule that can't be proven stays in review.

Rule 13 is the only one that returns a conditional pass: the result carries `requires_coordinator_approval = true`.

**4. Output** (`report.py`)
- `eligibility.csv`: one row per `(shift_id, caregiver_id)` with `status` in `eligible | eligible_needs_approval | needs_review | excluded`, and `reason_code` for exclusions.
- `shift_summary.csv`: per shift, counts of each status, and a flag `NO_COVER` where none are eligible.
- Funnel counts per rule (how many caregivers each rule removes) to sanity-check the data and spot a rule that is too aggressive.

### Determinism and testing
- No clock, network or randomness. "Today" is the shift date; sorting is always by `(shift_id, caregiver_id)`.
- Unit test each rule with a hand-built shift/caregiver pair, covering boundaries: cert expiring on the shift date, travel exactly at the limit, shift ending exactly when the next starts, 25.0 km vs 25.1 km.
- Golden-file test: run on this dataset and diff `eligibility.csv`.
- Property test: reordering input rows never changes output.

### Ranking (separate step, only on the eligible set)
Sort by a fixed tuple, no weights to tune at first:
1. Prior visits to this patient (`patient_caregiver_history`), descending.
2. Acceptance rate (`caregiver_history`), descending.
3. No-shows in 90 days, ascending.
4. Median response minutes, ascending.
5. Distance to patient, ascending.
6. `caregiver_id`, ascending (final tie-break).

Eligible-without-approval caregivers rank above those needing overtime approval.

### Open questions
- Should one caregiver be offered two simultaneous open shifts? The sketch checks each shift independently; a later assignment step would need to resolve conflicts.
- Is "weekly hours" the calendar week (Mon-Sun) from `schedule_week.csv`?
- How to treat `on leave` caregivers whose leave may end before the shift (currently excluded).
