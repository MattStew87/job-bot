from tools import privacy
from tools.privacy import findings

PRIVATE_PATHS = (
    ".local/state.txt",
    "settings.local",
    "private/.env.example",
    "sub/.env.example",
    ".env.example.old",
    "prod.env",
    "tmp/.aws/config",
    ".azure/accessTokens.txt",
    ".ssh/config",
    "project/.codex/config.toml",
    "inbox-data/item.txt",
    "user-data/Default/History",
    "vault.kdbx",
    "client_secret_desktop.txt",
    "gmail-token.json",
    "browser-cookies.txt",
    "saved-session.json",
    "config.json",
    "draft/answers.json",
    "id_ed25519",
    "credentials.json.txt",
    "cache.sqlite3.old",
    "resume.docx.txt",
    "records.xlsx",
    "letter.rtf",
    "backup.tar.gz",
)


def test_private_paths_are_rejected_even_if_force_added():
    missed = sum("private path" not in findings(path, b"") for path in PRIVATE_PATHS)
    assert missed == 0


def test_git_ignores_private_paths_before_staging():
    names = [path.encode() for path in PRIVATE_PATHS]
    data = b"\0".join([*names, b".env.example", b""])
    ignored = privacy.git("check-ignore", "--no-index", "--stdin", "-z", data=data)
    assert set(ignored.split(b"\0")[:-1]) == set(names)


def test_private_windows_and_filename_aliases():
    for name in (r"tmp\.ssh\settings", "CONFIG.JSON. ", "Answers.JSON.old", "vault.DB.txt"):
        assert "private path" in findings(name, b"")


def test_credentials_in_common_service_formats():
    fake = "x" * 32
    samples = (
        "OPENAI_API_KEY=" + fake,
        "AWS_SECRET_ACCESS_KEY=" + fake,
        "GITHUB_TOKEN=" + fake,
        "DB_PASSWORD=!" + fake + "%",
        "glpat-" + fake,
        "eyJ" + fake + ".eyJ" + fake + "." + fake,
        'clientSecret: "' + fake + '!"',
        'password = "' + fake + '!@#";',
        "Authorization: Basic " + fake,
        "postgresql://local:" + fake + "@db.test",
        "GOCSPX-" + fake,
        "1//" + fake,
        "ASIA" + "X" * 16,
    )
    missed = sum(not list(findings(".env.example", sample.encode())) for sample in samples)
    assert missed == 0


def test_contact_formats():
    number = "202" + "555" + "0147"
    for sample in ("+1" + number, number, '{"phone":"' + number + '"}', "+44" + "7700" + "900123"):
        assert "1: phone number" in findings("demo.txt", sample.encode())
    for host in ("example.com", "example.org", "demo.test", "demo.invalid", "a.example", "example.net"):
        for suffix in (".unrelated", "-unrelated.org"):
            address = "person@" + host + suffix
            assert "1: personal email" in findings("demo.txt", address.encode())


def test_scan_redacts_filenames_and_file_contents(monkeypatch, capsys):
    secret = b"sk-" + b"x" * 32
    blob = b"oid blob " + str(len(secret)).encode() + b"\n" + secret + b"\n"

    def fake_git(*args, data=None):
        if args[0] == "ls-files":
            return b"100644 oid 0\t" + secret + b".txt\0"
        return blob

    monkeypatch.setattr(privacy, "git", fake_git)
    assert privacy.scan(None)
    report = capsys.readouterr().out
    assert "API token" in report
    assert secret.decode() not in report


def test_plant_secrets_without_printing_values():
    samples = (
        ("profile.txt", "someone" + "@example.org" + ".unrelated"),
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
    assert not list(findings("jobbot/config.py", b"at = 2000000000\npassword = get_password()"))
    assert not list(findings("docs/profile.md", b"Contact sample@sub.example.com."))
    assert not list(findings("tests/fixtures/example-profile.json", b"{}"))
