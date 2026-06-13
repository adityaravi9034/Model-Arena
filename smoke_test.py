"""End-to-end smoke test for ModelArena.

Drives the full pipeline against a running docker-compose stack on
http://localhost:8000:

  1. Login as seeded reviewer  + seeded participant
  2. (Re-)create a tiny y = 2x regression challenge (dataset.zip in-memory)
  3. Reviewer approves the challenge -> active
  4. Participant submits solution.py + submission.csv
  5. Reviewer approves the submission -> grading queued on Redis
  6. Poll until the celery-worker grades it -> status accepted
  7. Verify leaderboard has the entry with score 0.0 (perfect RMSE)

The script is idempotent in the sense that a unique challenge title is used
each run (timestamp suffix), so re-running won't trip the "one submission per
user per challenge" guard.

Exit code 0 on success, 1 on any failure.
"""

from __future__ import annotations

import csv
import io
import json
import os
import sys
import time
import uuid
import zipfile
from datetime import datetime, timedelta, timezone

import requests


API = os.environ.get("MODELARENA_API", "http://localhost:8000")
REVIEWER_EMAIL = "reviewer@modelarena.io"
REVIEWER_PW = "reviewer123"
PARTICIPANT_EMAIL = "participant@modelarena.io"
PARTICIPANT_PW = "participant123"

# We need a *second* participant who didn't create the challenge, so the
# reviewer-cannot-review-own rules are exercised cleanly and we test the
# real-world "third party submits" flow.
SUBMITTER_EMAIL = f"submitter+{uuid.uuid4().hex[:8]}@modelarena.io"
SUBMITTER_PW = "submitter123"


# ── pretty printing ───────────────────────────────────────

def step(n: int, title: str) -> None:
    bar = "─" * 60
    print(f"\n{bar}\n  STEP {n}: {title}\n{bar}", flush=True)


def ok(msg: str) -> None:
    print(f"  ✓ {msg}", flush=True)


def fail(msg: str, resp: requests.Response | None = None) -> None:
    print(f"  ✗ {msg}", flush=True)
    if resp is not None:
        print(f"    status={resp.status_code}  body={resp.text[:500]}", flush=True)
    sys.exit(1)


# ── helpers ───────────────────────────────────────────────

def wait_for_api(timeout: int = 120) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = requests.get(f"{API}/", timeout=2)
            if r.status_code == 200:
                return
        except requests.RequestException:
            pass
        time.sleep(2)
    fail(f"Backend at {API} never came up within {timeout}s")


def login(email: str, password: str) -> str:
    r = requests.post(
        f"{API}/auth/login",
        json={"email": email, "password": password},
        timeout=10,
    )
    if r.status_code != 200:
        fail(f"login failed for {email}", r)
    return r.json()["access_token"]


def register(email: str, password: str, role: str = "participant") -> None:
    r = requests.post(
        f"{API}/auth/register",
        json={"email": email, "password": password, "role": role},
        timeout=10,
    )
    if r.status_code not in (200, 201):
        fail(f"register failed for {email}", r)


def auth(tok: str) -> dict:
    return {"Authorization": f"Bearer {tok}"}


def build_dataset_zip() -> bytes:
    """Return an in-memory ZIP containing test.csv and ground_truth.csv for y=2x."""
    test_rows = [("id", "x")]
    truth_rows = [("id", "prediction")]
    for i in range(1, 21):
        x = i * 0.5
        test_rows.append((str(i), str(x)))
        truth_rows.append((str(i), str(2 * x)))

    def to_csv(rows: list[tuple[str, ...]]) -> bytes:
        buf = io.StringIO()
        w = csv.writer(buf)
        for r in rows:
            w.writerow(r)
        return buf.getvalue().encode()

    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("test.csv", to_csv(test_rows))
        zf.writestr("ground_truth.csv", to_csv(truth_rows))
    return zbuf.getvalue()


def build_submission_csv() -> bytes:
    """submission.csv mirrors what solution.py should produce — used as a cross-check."""
    rows = [("id", "prediction")]
    for i in range(1, 21):
        x = i * 0.5
        rows.append((str(i), str(2 * x)))
    buf = io.StringIO()
    w = csv.writer(buf)
    for r in rows:
        w.writerow(r)
    return buf.getvalue().encode()


SOLUTION_PY = b"""\
import csv
with open('/data/test.csv') as f:
    rows = list(csv.DictReader(f))
with open('/workspace/output.csv', 'w', newline='') as f:
    w = csv.writer(f)
    w.writerow(['id', 'prediction'])
    for r in rows:
        w.writerow([r['id'], float(r['x']) * 2.0])
print(f'wrote {len(rows)} predictions', flush=True)
"""


# ── main flow ─────────────────────────────────────────────

def main() -> None:
    step(0, "Wait for backend")
    wait_for_api()
    ok(f"backend reachable at {API}")

    step(1, "Login as seeded reviewer + participant; register a fresh submitter")
    rev_tok = login(REVIEWER_EMAIL, REVIEWER_PW)
    ok(f"reviewer token: {rev_tok[:20]}…")
    creator_tok = login(PARTICIPANT_EMAIL, PARTICIPANT_PW)
    ok(f"creator token: {creator_tok[:20]}…")
    register(SUBMITTER_EMAIL, SUBMITTER_PW, role="participant")
    sub_tok = login(SUBMITTER_EMAIL, SUBMITTER_PW)
    ok(f"submitter ({SUBMITTER_EMAIL}) registered + logged in")

    step(2, "Create challenge with dataset.zip (regression y=2x, metric=rmse)")
    title = f"Smoke-test y=2x ({datetime.utcnow().strftime('%Y%m%d-%H%M%S')})"
    deadline = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    zip_bytes = build_dataset_zip()
    r = requests.post(
        f"{API}/challenges/",
        headers=auth(creator_tok),
        data={
            "title": title,
            "description": "Smoke test: predict 2x exactly. Perfect RMSE expected.",
            "domain": "tabular",
            "evaluation_metric": "rmse",
            "baseline_score": "1.0",
            "deadline": deadline,
        },
        files={"dataset": ("dataset.zip", zip_bytes, "application/zip")},
        timeout=30,
    )
    if r.status_code != 201:
        fail("create challenge", r)
    ch = r.json()
    ch_id = ch["id"]
    ok(f"challenge id={ch_id} status={ch['status']} title={ch['title']!r}")
    assert ch["status"] == "pending_review", "expected pending_review on create"

    step(3, "Reviewer approves the challenge -> active")
    r = requests.patch(
        f"{API}/reviewer/challenges/{ch_id}",
        headers=auth(rev_tok),
        json={"action": "approve", "reviewer_note": "LGTM"},
        timeout=10,
    )
    if r.status_code != 200:
        fail("approve challenge", r)
    ok(f"challenge status -> {r.json()['status']}")
    assert r.json()["status"] == "active"

    step(4, "Participant submits solution.py + submission.csv")
    sub_csv = build_submission_csv()
    r = requests.post(
        f"{API}/submissions/",
        headers=auth(sub_tok),
        data={"challenge_id": str(ch_id)},
        files={
            "solution": ("solution.py", SOLUTION_PY, "text/x-python"),
            "submission_csv": ("submission.csv", sub_csv, "text/csv"),
        },
        timeout=30,
    )
    if r.status_code != 201:
        fail("submit solution", r)
    sub = r.json()
    sub_id = sub["id"]
    ok(f"submission id={sub_id} status={sub['status']}")
    assert sub["status"] == "pending_review"

    step(5, "Reviewer approves the submission -> status=grading (Celery enqueued)")
    r = requests.patch(
        f"{API}/reviewer/submissions/{sub_id}",
        headers=auth(rev_tok),
        json={"action": "approve", "reviewer_note": "ok"},
        timeout=10,
    )
    if r.status_code != 200:
        fail("approve submission", r)
    ok(f"submission status -> {r.json()['status']}")
    assert r.json()["status"] == "grading"

    step(6, "Poll for grading completion (timeout 180s)")
    deadline_t = time.time() + 180
    last_status = None
    while time.time() < deadline_t:
        r = requests.get(f"{API}/submissions/{sub_id}", headers=auth(sub_tok), timeout=10)
        if r.status_code != 200:
            fail("poll submission", r)
        body = r.json()
        if body["status"] != last_status:
            print(f"    [{int(time.time() - (deadline_t - 180))}s] status={body['status']} "
                  f"score={body.get('score')!r} note={(body.get('reviewer_note') or '')[:80]!r}",
                  flush=True)
            last_status = body["status"]
        if body["status"] in ("accepted", "rejected"):
            break
        time.sleep(3)
    else:
        fail("grading did not finish within 180s (still 'grading')")

    if body["status"] == "rejected":
        fail(f"grading rejected — reviewer_note={body.get('reviewer_note')}")
    ok(f"submission accepted with score={body['score']}")

    step(7, "Verify leaderboard")
    r = requests.get(f"{API}/leaderboard/{ch_id}", timeout=10)
    if r.status_code != 200:
        fail("get leaderboard", r)
    entries = r.json()
    ok(f"leaderboard has {len(entries)} entry/entries")
    print(json.dumps(entries, indent=2), flush=True)
    assert len(entries) == 1
    assert entries[0]["user_email"] == SUBMITTER_EMAIL
    assert entries[0]["rank"] == 1
    # y=2x exact predictions → RMSE should be 0.0
    assert entries[0]["score"] == 0.0, f"expected RMSE=0.0, got {entries[0]['score']}"
    ok("leaderboard entry verified (rank=1, score=0.0)")

    print("\n🎉 SMOKE TEST PASSED — full pipeline works end-to-end.\n", flush=True)


if __name__ == "__main__":
    try:
        main()
    except AssertionError as e:
        fail(f"assertion failed: {e}")
