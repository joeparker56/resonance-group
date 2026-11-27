---
noteId: "58967d20ea4011f195749b50d2c5de28"
tags: []

---

# Option 3: caregiver notes, visit times and voice pilot

Eight weeks of visits (5 October to 29 November 2026) for 70 patients.

| File | What it is |
|---|---|
| `post_visit_notes.csv` | The caregiver's free-text note after each visit, plus three checkboxes (ate a meal, bathed, took meds). Notes are in English or Spanish. |
| `visit_times.csv` | EVV clock-in and clock-out, the times the caregiver reported in the post-visit form, and the scheduled end. |
| `patients.csv` | Patients, with language, authorised hours and known conditions. |
| `caregiver_survey.csv` | A survey of 412 caregivers on how they'd like to log visits and whether they'd use a voice agent. |
| `voice_pilot_calls.csv` | 640 calls from a small voice agent pilot: caregiver language, call type, duration and outcome. |

Things to know:
- Assume a voice agent costs $0.15 per minute of call time (an assumption for this exercise).
- Exchange4Health confirms about 485 million visits a year.
