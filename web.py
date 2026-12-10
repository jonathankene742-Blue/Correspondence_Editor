#!/usr/bin/env python3
"""
Web front-end for the MP Response Drafter.

Runs the same drafting pipeline as the CLI (mp_response_drafter.py), so the
letter can be pasted and the draft read in the browser:

    python web.py            # http://0.0.0.0:3000

Each run works in its own temporary folder; the draft is shown in the page and
can be downloaded as a .md file. Running the CLI directly still writes files
into ./drafts. Output is always a DRAFT for staff review - nothing is sent.
"""

import contextlib
import io
import os
import tempfile
import threading
import uuid
from pathlib import Path

from flask import Flask, Response, jsonify, render_template, request

import mp_response_drafter as drafter

app = Flask(__name__)
app.config["TEMPLATES_AUTO_RELOAD"] = True

JOBS = {}


@app.get("/")
def index():
    sample = Path("sample-letter.txt")
    return render_template(
        "index.html",
        sample=sample.read_text(encoding="utf-8") if sample.exists() else "",
        model=drafter.MODEL,
    )


def _run(job_id, letter, notes):
    job = JOBS[job_id]
    with tempfile.TemporaryDirectory(prefix="drafter-") as tmp:
        src = Path(tmp) / "letter.txt"
        src.write_text(letter, encoding="utf-8")
        outdir = Path(tmp) / "out"
        outdir.mkdir(parents=True, exist_ok=True)
        try:
            with contextlib.redirect_stdout(job["log"]):
                out = drafter.process(src, notes, outdir)
            job["draft"] = out.read_text(encoding="utf-8")
            job["status"] = "done"
        except Exception as exc:
            job["error"] = str(exc)
            job["status"] = "error"


@app.post("/api/draft")
def start():
    payload = request.get_json(silent=True) or {}
    letter = (payload.get("letter") or "").strip()
    if not letter:
        return jsonify(error="Paste a constituent letter first."), 400
    job_id = uuid.uuid4().hex[:12]
    JOBS[job_id] = {
        "status": "running",
        "error": None,
        "draft": None,
        "log": io.StringIO(),
    }
    threading.Thread(
        target=_run,
        args=(job_id, letter, payload.get("notes") or ""),
        daemon=True,
    ).start()
    return jsonify(id=job_id)


@app.get("/api/job/<job_id>")
def job_status(job_id):
    job = JOBS.get(job_id)
    if not job:
        return jsonify(error="Unknown job."), 404
    return jsonify(
        status=job["status"],
        error=job["error"],
        draft=job["draft"],
        log=job["log"].getvalue().splitlines(),
    )


@app.get("/api/job/<job_id>/download")
def download(job_id):
    job = JOBS.get(job_id) or {}
    if not job.get("draft"):
        return jsonify(error="Draft is not ready."), 404
    return Response(
        job["draft"],
        mimetype="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="draft-{job_id}.md"'},
    )


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "3000")),
        use_reloader=True,
    )
