import base64
import io

from pypdf import PdfWriter

from jobbot import config, jobs
from jobbot.db import save_setting, setting


def pdf():
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    stream = io.BytesIO()
    writer.write(stream)
    return base64.b64encode(stream.getvalue()).decode()


def enable(store, **extra):
    with store.tx() as db:
        permissions = setting(db, "permissions", {})
        save_setting(
            db,
            "permissions",
            {**permissions, "applications": True, "policy": config.policy(db), **extra},
        )


def configured(store, *, route="dot", active=True, **preferences):
    config.save_profile(
        store, config.Profile(name="Test Candidate", skills=["Python"], years_professional=3)
    )
    config.save_preferences(
        store,
        config.Preferences(
            **{
                "approved_hosts": ["boards.example"],
                "browser_hosts": ["boards.example"] if route == "browser" else [],
                "roles": ["Systems Engineer"],
                "min_score": 50,
                **preferences,
            }
        ),
    )
    doc = config.add_document(store, "Resume.pdf", pdf())
    config.approve_document(store, doc["id"], True)
    if active:
        enable(store)
    return doc["id"]


def posting(number=347, **extra):
    return {
        "company": "Example Works",
        "title": "Systems Engineer",
        "url": f"https://boards.example/jobs/{number}",
        "requisition": str(number),
        "description": "Build tools for scientific simulations.",
        **extra,
    }


def queued(store, number=347, **extra):
    with store.tx() as db:
        job_id, _ = jobs.record_job(db, posting(number, **extra), trusted=True)
        jobs.queue_application(db, job_id)
        return job_id
