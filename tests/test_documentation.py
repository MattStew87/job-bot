"""Keep the local dashboard, connected-task guide and checklist navigable after changes."""

import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

from jobbot.commands import schemas

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / ".agents/skills/job-bot/SKILL.md"
WORKFLOWS = sorted((ROOT / "workflows").rglob("*.md"))


def test_documentation_links_and_sections_exist():
    files = [ROOT / "README.md", ROOT / "AGENTS.md", SKILL, *WORKFLOWS, *(ROOT / "docs").glob("*.md")]
    errors = []
    for source in files:
        for target in re.findall(r"\[[^\]]+\]\(([^)]+)\)", source.read_text(encoding="utf-8")):
            link = urlsplit(target)
            if link.scheme:
                continue
            path = (source.parent / unquote(link.path)).resolve() if link.path else source
            if path.is_dir():
                path = path / "README.md"
            if not path.is_relative_to(ROOT) or not path.is_file():
                errors.append((str(source.relative_to(ROOT)), target))
            elif link.fragment and path.suffix == ".md":
                headings = re.findall(r"^#+\s+(.+)$", path.read_text(encoding="utf-8"), re.M)
                anchors = {re.sub(r"[^\w\s-]", "", h.lower()).replace(" ", "-") for h in headings}
                if unquote(link.fragment) not in anchors:
                    errors.append((str(source.relative_to(ROOT)), target))
    assert not errors


def test_playbooks_cover_the_connected_interface_without_owner_commands():
    published = schemas()
    notes = [p.read_text(encoding="utf-8") for p in [*WORKFLOWS, SKILL]]
    names = set(re.findall(r"`([a-z][a-z0-9_]+)`", "\n".join(notes)))
    outcomes = published["record_application_progress"]["properties"]["outcome"]["enum"]
    assert set(published["import_job"]["properties"]) == {"job"}
    assert names - set(outcomes) - {"truncated", "tools", "job"} == set(published)
    assert all("```mermaid" in workflow for workflow in notes[:-1])


def test_first_connected_check_reads_status_and_totals_only():
    for path in (SKILL, ROOT / "docs/dot.md"):
        first_example = path.read_text(encoding="utf-8").split("```powershell", 1)[1].split("```", 1)[0]
        assert re.findall(r"-m jobbot tool (\w+)", first_example) == [
            "system_status",
            "get_daily_summary",
        ]
