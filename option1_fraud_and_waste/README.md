---
noteId: "5846fd90ea4011f195749b50d2c5de28"
tags: []

---

# Option 1: visit data for a payer's programme integrity team

Four weeks of visits (2 to 29 November 2026) across three agencies.

| File | What it is |
|---|---|
| `evv_visits.csv` | One row per EVV visit: scheduled and actual clock times, GPS at clock-in and clock-out, method (GPS, Telephony or Manual), the phone number used for telephony, and any manual edit with who made it and why. |
| `claims.csv` | The claim billed for each visit. |
| `caregivers.csv` | Caregivers, with home location and mobile number. |
| `patients.csv` | Patients (members), with home location, landline, whether their home has poor mobile signal, whether they need two caregivers for transfers, and date of death where relevant. |
| `hospital_stays.csv` | Hospital and rehab admissions reported by the payer. |

Things to know:
- Telephony visits should be called in from the patient's landline. Patients with poor mobile signal are expected to use telephony.
- Some patients need two caregivers at once for transfers.
- Most visits are legitimate. Not everything that looks odd is fraud.
