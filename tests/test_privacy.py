from tools.privacy import findings


def test_plant_secrets_without_printing_values():
    samples = (
        ("profile.txt", "someone" + "@actual-mail.org"),
        ("app.py", "sk-" + "x" * 32),
        ("demo.md", "C:/Users/" + "Private/abc"),
        ("sample.txt", "access_token=" + "abcdef123"),
        ("src/demo.ts", "ghp_" + "j" * 36),
        ("web/demo.tsx", "(2" + "02) 555-0147"),
        ("demo.sqlite3", "innocent"),
        ("resume.pdf", "innocent"),
        (".env.production", "innocent"),
        ("private/cv.md", "innocent"),
        ("src/fixture.ts", "Bearer " + "x" * 28),
    )
    for name, sample in samples:
        assert list(findings(name, sample.encode())), name


def test_synthetic_and_example_are_allowed():
    assert not list(findings("tests/demo.py", b"demo@example.org user@corp.test demo@a.example"))
    assert not list(findings(".env.example", b"# JOB_BOT_HOME="))
