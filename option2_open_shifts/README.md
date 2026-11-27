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
