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

---

## Output schema: `ranked_candidates.csv`

One row per `(shift, candidate)` for every caregiver who is `eligible`, `eligible_needs_approval` or `needs_review` for that shift. Excluded caregivers stay in `eligibility.csv`, not here. Shifts with no candidates get a single placeholder row (`caregiver_id` empty, `status = NO_COVER`) so every open shift appears in the file.

Sorted by `shift_id`, then `rank`. Rank is 1..n within each shift, with no ties (`caregiver_id` is the final tie-break).

| Column | Type | Description |
|---|---|---|
| `shift_id` | string | From `open_shifts.csv`. |
| `rank` | int | 1 = first to contact. Dense, unique within a shift. Empty for `NO_COVER`. |
| `caregiver_id` | string | From `caregivers.csv`. Empty for `NO_COVER`. |
| `status` | enum | `eligible`, `eligible_needs_approval`, `needs_review`, `NO_COVER`. |
| `requires_coordinator_approval` | Y/N | `Y` when the shift pushes the caregiver over `max_weekly_hours` (overtime caregivers only). |
| `review_reason` | string | Why a human must check, e.g. `AVAILABILITY_NOTES_ONLY`. Empty unless `status = needs_review`. |
| `prior_visits_patient` | int | Visits to this patient in the last 12 months (ranking key 1). 0 if no history. |
| `acceptance_rate_90d` | float 0-1 | `offers_accepted_90d / shift_offers_90d`, 4 decimals (key 2). |
| `no_shows_90d` | int | From `caregiver_history.csv` (key 3). |
| `median_response_minutes` | int | From `caregiver_history.csv` (key 4). |
| `distance_km` | float | Home to patient, haversine, 2 decimals (key 5). |
| `weekly_hours_before` | float | Hours already scheduled that week. |
| `weekly_hours_after` | float | `weekly_hours_before` plus this shift. |
| `max_weekly_hours` | int | From `caregivers.csv`. |
| `rank_basis` | string | Fixed-format trace of the sort tuple, e.g. `A0|P39|R0.7931|N0|M5|D3.42|C0082`, so a rank can be reproduced or disputed. |

### Notes
- Status order comes before the ranking keys: `eligible` first, then `eligible_needs_approval`, then `needs_review`. Ranking keys 1-6 (from the Ranking section above) are applied within each status group.
- Key columns are repeated in the file so a coordinator can see why one caregiver outranks another without joining other files.
- `rank_basis` prefixes: `A` approval flag (0/1), `P` prior visits, `R` acceptance rate, `N` no-shows, `M` response minutes, `D` distance, `C` caregiver id. Ranking sorts `A` ascending, `P` descending, `R` descending, then `N`, `M`, `D`, `C` ascending.
- Same caregiver may appear under several shifts. The file does not resolve conflicts between shifts; that is a later assignment step.

### Example

```csv
shift_id,rank,caregiver_id,status,requires_coordinator_approval,review_reason,prior_visits_patient,acceptance_rate_90d,no_shows_90d,median_response_minutes,distance_km,weekly_hours_before,weekly_hours_after,max_weekly_hours,rank_basis
S00106,1,C0082,eligible,N,,39,0.7931,0,5,3.42,22.5,26.0,30,A0|P39|R0.7931|N0|M5|D3.42|C0082
S00106,2,C0020,eligible,N,,5,0.8500,1,15,6.10,18.0,21.5,40,A0|P5|R0.8500|N1|M15|D6.10|C0020
S00106,3,C0044,eligible_needs_approval,Y,,0,0.9100,0,5,8.75,38.0,41.5,40,A1|P0|R0.9100|N0|M5|D8.75|C0044
S00106,4,C0101,needs_review,N,AVAILABILITY_NOTES_ONLY,0,0.6000,2,35,11.20,12.0,15.5,30,A0|P0|R0.6000|N2|M35|D11.20|C0101
S00511,,,NO_COVER,,,,,,,,,,,
```

The example values are illustrative, not computed from the data.

---

## Implementation: `rule_engine.py`

Run `python rule_engine.py [data_dir] [out_dir]` (standard library only). It writes `ranked_candidates.csv` and `eligibility.csv` and prints a per-rule exclusion funnel. Two runs produce byte-identical files.

Assumptions made where the policy is silent:
- A PCA visit accepts any aide skill (PCA, HHA or CNA); an HHA visit needs HHA or CNA.
- Free-text `availability_notes` are parsed with fixed regexes (time window plus off days). "text me first" is ignored. Notes that can't be parsed become `needs_review` with `review_reason = AVAILABILITY_UNPARSEABLE` (none do on this dataset, so `AVAILABILITY_NOTES_ONLY` in the example above is not produced).
- The caregiver who called out is removed from their own visit when computing hours, overlaps and travel.
- Travel is checked against every other visit that day, using straight-line distance.
- Acceptance rate and distance are rounded (4 and 2 decimals) before sorting, so `rank_basis` reproduces the rank exactly. `rank_basis` ends with the caregiver ID itself (e.g. `|C0082`).

---

## Fallback: `best_fit.py` (merged into `ranked_candidates.csv`)

`rule_engine.py` calls `best_fit.py` for every shift with no eligible caregiver and writes the top 5 near misses into `ranked_candidates.csv` with `status = best_fit_fallback` (rank 1 = best). `requires_coordinator_approval` is always `Y` for them. Three extra columns, empty for normal rows: `violation_codes`, `detail`, `action_needed`. A shift with no near miss at all would keep a `NO_COVER` row (none currently).

Importance order, most to least important. Ranking is lexicographic: missing only a lower tier always beats missing a higher one.
1. Same agency and active (absolute; also not the caller-out and not blocked by the patient).
2. Skill: HHA visit needs HHA or CNA.
3. Certifications: missing ranks worse than expired; fewer days expired is better.
4. Gender (only if the patient requires one).
5. Language.
6. Travel and schedule: distance over 25 km, travel time, availability, double-booking (shortfall in minutes).
7. Scheduled hours: overtime for caregivers who don't accept it; smaller overage is better. Overage by overtime-OK caregivers is shown in `detail` but not penalised.

Ties within the same pattern break on magnitude, then prior visits, acceptance rate, no-shows, response time, distance, `caregiver_id`. `rank_basis` for these rows is `F<7 flags in importance order>|X missing certs|E days expired|L logistics minutes|O overtime hours|P|R|N|M|D|id`.

Assumptions: I put availability and double-booking in the travel tier, and kept patient blocks absolute. Caregivers in fallback rows are not eligible; `action_needed` says what must be resolved.
