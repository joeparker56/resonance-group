"""Run with python3 option2_open_shifts/demo/server.py."""
import json
import re
import sys
from datetime import date, timedelta
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

DEMO = Path(__file__).resolve().parent
DATA = DEMO.parent
sys.path.insert(0, str(DATA))
from rule_engine import Context, build, parse_date, read_csv


context = Context(DATA)
rankings = read_csv(DATA / "ranked_candidates.csv")
patients = {
    row["patient_id"]: {key: row[key] for key in
                        ("agency_id", "language", "care_needs", "required_certifications")}
    for row in read_csv(DATA / "patients.csv")
}
caregivers = {row["caregiver_id"]: row["name"] for row in read_csv(DATA / "caregivers.csv")}
first_day = min(parse_date(row["date"]) for row in read_csv(DATA / "schedule_week.csv"))
last_day = first_day + timedelta(days=6)


def search(query):
    values = parse_qs(query)
    patient, day, start, end = (values.get(key, [""])[0].strip()
                                for key in ("patient_id", "date", "start", "end"))
    patient = patient.upper()
    if patient not in patients:
        raise ValueError("Enter a patient ID from the sample data.")
    visit_day = date.fromisoformat(day)
    if not first_day <= visit_day <= last_day:
        raise ValueError(f"Choose a date from {first_day} through {last_day}.")
    if not all(re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value)
               for value in (start, end)) or start >= end:
        raise ValueError("Enter a start and a later end time on the same day.")
    for shift in context.shifts:
        if (shift["patient_id"], parse_date(shift["date"]), shift["start"], shift["end"]) == (
            patient, visit_day, start, end
        ):
            return {"shift": shift, "candidates": [
                row for row in rankings if row["shift_id"] == shift["shift_id"]
            ]}
    shift = dict(shift_id=f"{patient}/{day}/{start}/{end}", patient_id=patient,
                 date=day, start=start, end=end, original_caregiver_id="")
    request_context = SimpleNamespace(**vars(context))
    request_context.shifts = [shift]
    _, candidates, _, _ = build(request_context)
    return {"shift": shift, "candidates": candidates}


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(DEMO), **kwargs)

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path in ("/", "/app.js", "/style.css"):
            return super().do_GET()
        if url.path == "/api/demo":
            return self.send_json(dict(shifts=context.shifts, candidates=rankings,
                                       patients=patients, caregivers=caregivers,
                                       first_day=str(first_day), last_day=str(last_day)))
        if url.path == "/api/search":
            try:
                result = search(url.query)
            except ValueError as error:
                return self.send_json({"error": str(error)}, 400)
            return self.send_json(result)
        self.send_error(404)

    def send_json(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        print(f"Open http://127.0.0.1:{port}", flush=True)
        server.serve_forever()
