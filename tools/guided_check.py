"""Opt-in, synthetic signed-in ranking and writing check. Never opens the installed database."""

import base64
import io
from pathlib import Path
from tempfile import TemporaryDirectory

from pypdf import PdfWriter

from jobbot import config, form_decisions, graph, guided, intelligence, jobs, knowledge
from jobbot.db import Problem, Store, require, save_setting, setting
from jobbot.discovery import Listing

CASES = (
    (
        "Software Engineer",
        "Example Systems",
        "Build Python applications integrating LLM tools and retrieval into support workflows. Python required. Rust preferred.",
    ),
    (
        "Data Engineer",
        "AI Example",
        "Build production data pipelines, implement SQL backfills and validate shared datasets with Python. Two years required.",
    ),
    (
        "Research Scientist",
        "Example Science",
        "Train foundational models and develop new GPU training algorithms. A doctorate in machine learning is mandatory.",
    ),
    (
        "Data Engineer",
        "Example Streams",
        "Maintain batch ingestion jobs in Python. Production experience administering Apache Flink is mandatory.",
    ),
)


def document(store, width):
    writer = PdfWriter()
    writer.add_blank_page(width=width, height=100)
    stream = io.BytesIO()
    writer.write(stream)
    doc = config.add_document(
        store, f"Example-{width}.pdf", base64.b64encode(stream.getvalue()).decode()
    )
    config.approve_document(store, doc["id"], True)
    return doc["id"]


def check(store):
    cfg = config.Profile(
        skills=["Python", "SQL"],
        years_professional=3,
        employment=[
            {
                "role": "Data Engineer",
                "work": "Built and maintained production Python and SQL ingestion pipelines, validation checks and historical backfills for shared datasets for three years.",
            }
        ],
        projects=[
            {
                "description": "I built a Python retrieval service that integrated LLM tools into a support workflow."
            }
        ],
    )
    config.save_profile(store, cfg)
    config.save_preferences(
        store,
        config.Preferences(
            roles=["Software Engineer", "Data Engineer"], min_score=60, apply_with_missing_terms=True
        ),
    )
    ai, general = document(store, 100), document(store, 150)
    guided.configure_guided(store, ai, general, [], [], [], [])
    with store.tx() as db:
        require(not setting(db, "permissions", {}).get("applications"), "Use a clean test store.")
        save_setting(db, "career_rules", {"exclusions": "Model training and GPU research."})
        run, _ = graph.start(db, "assessment", "synthetic", {})
        node = graph.add(db, run, "rank_opening", "synthetic")
        lease = graph.claim(db, "check", node_id=node, ttl=900)
        samples = []
        for i, (title, company, description) in enumerate(CASES):
            job = jobs.normalize_job(
                {
                    "title": title,
                    "company": company,
                    "url": f"https://boards.example/jobs/{650 + i}",
                    "description": description,
                }
            )
            samples.append(
                Listing(job, False, aliases=set(jobs.aliases(job)), grade=jobs.evaluate_job(db, job))
            )
    intelligence.rerank(store, lease, samples)
    by_company = {item.job["company"]: item for item in samples}
    for i, (_, company, _) in enumerate(CASES):
        listing = by_company[company]
        rank = listing.rank
        if rank:
            print(
                i,
                listing.grade["decision"],
                rank["score"],
                rank["resume_name"],
                rank["reason"],
                rank["evidence"],
            )
        else:
            print(i, listing.grade["decision"])
        if i < 2:
            require(
                rank
                and rank["resume_id"] == (ai if i == 0 else general)
                and rank["score"] >= 60
                and listing.grade["decision"] == "eligible",
                "Check fit and resume routing.",
            )
        else:
            require(listing.grade["decision"] != "eligible", "Check exclusions and mandatory gaps.")
    first = by_company[CASES[0][1]]
    with store.tx() as db:
        job_id, _ = jobs.record_job(db, first.job)
        save_setting(db, "rank:" + job_id, first.rank)
        prepared = form_decisions.prepare(
            db,
            job_id,
            knowledge.Field(prompt="Describe your retrieval project.", kind="textarea"),
            jobs.employer_id(first.job["company"]),
        )
    answer = form_decisions.compose(store, prepared)
    require(
        form_decisions.valid_result(answer, prepared) and "retrieval" in answer["answer"].lower(),
        "Check answer grounding.",
    )
    print("Supported answer", answer["answer"], answer["citations"])
    with store.tx(write=False) as db:
        require(
            not db.execute("SELECT 1 FROM attempts").fetchone()
            and not db.execute("SELECT 1 FROM outreach_attempts").fetchone(),
            "Unexpected effect.",
        )


def main():
    try:
        with TemporaryDirectory(prefix="jobbot-check-") as root:
            check(Store(Path(root) / "scratch"))
    except intelligence.Deferred as exc:
        print("Paused", str(exc.__cause__), getattr(exc.__cause__, "resets_at", None))
        return 2
    except Problem as exc:
        print("Check failed", str(exc))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
