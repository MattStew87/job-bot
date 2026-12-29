import pytest

from jobbot.commands import dispatch, schemas
from jobbot.contact_options import (
    inspect_contact_options,
    observe_contact_scope,
    verified_email,
    verified_linkedin_connection,
    verified_linkedin_message,
)
from jobbot.db import Problem

NAME = "Example Engineer"
PROFILE = "https://www.linkedin.com/in/example-engineer"
BIO = "https://company.example.test/team/example-engineer"
ADDRESS = "example.engineer@company.example.test"


def item(label, role="button", **fields):
    return {"label": label, "role": role, "enabled": True, **fields}


def inspect(*observations, **fields):
    return inspect_contact_options(
        None,
        **{"name": NAME, "observed_name": NAME, "source_url": PROFILE, **fields},
        observations=list(observations),
    )


def channels(result):
    return [route["channel"] for route in result["routes"]]


def test_public_bio_uses_source_url_without_a_linkedin_profile():
    email = item("Email: " + ADDRESS, "text")
    with pytest.raises(Problem, match="omit profile_url"):
        inspect(email, source_url=BIO, profile_url=BIO, public=True)
    assert channels(inspect(email, source_url=BIO, public=True)) == ["email"]


def test_dot_tool_returns_usable_routes_in_preference_order():
    result = dispatch(
        None,
        "inspect_contact_options",
        {
            "name": NAME,
            "observed_name": NAME,
            "source_url": PROFILE + "/overlay/contact-info/",
            "profile_url": PROFILE,
            "public": True,
            "observations": [
                item("Send a connection request to Example Engineer", "menuitem"),
                item("Message Example Engineer"),
                item("1st-degree connection", "text"),
                item("Email Example Engineer", "link", href=f"mailto:{ADDRESS}?subject=Example"),
                item("Email: " + ADDRESS, "text"),
            ],
        },
    )
    assert "inspect_contact_options" in schemas()
    assert channels(result) == ["email", "linkedin_message", "linkedin_connection"]
    email, message, connection = result["routes"]
    assert email["recipient"] == ADDRESS and ADDRESS in email["observation"]
    assert email["evidence_url"] == PROFILE + "/overlay/contact-info/"
    assert "1st-degree connection" in message["observation"]
    assert message["recipient"] == message["evidence_url"] == PROFILE
    assert "menuitem" in connection["observation"]
    assert all(route["verified"] and route["free"] for route in result["routes"])
    assert not result["diagnostics"]


@pytest.mark.parametrize(
    "label,description,expected",
    [
        ("Message for free", "", "Message for free"),
        ("Send a free message to Example Engineer", "", "Send a free message to Example Engineer"),
        ("Send a message to Example Engineer", "Send a free message", "Send a free message"),
        ("Message", "You can message this member for free", "You can message this member for free"),
        ("Message", "Open Profile", ""),
        ("Message", "Free messaging is not available", ""),
        ("Message for free", "Requires Premium", ""),
        ("Message with Premium", "", ""),
        ("Send InMail", "", ""),
    ],
)
def test_messaging_requires_an_affirmative_free_signal(label, description, expected):
    assert (
        verified_linkedin_message(item(label, description=description), name=NAME, profile_url=PROFILE)
        == expected
    )


def test_premium_control_and_ambiguous_alt_channel_leave_connection_available():
    result = inspect(
        item("More options"),
        item("Send InMail", "menuitem"),
        item("Message", "menuitem"),
        item("1 mutual connection", "text"),
        item("Invite Example Engineer to connect", "menuitem"),
        item("Contact info"),
    )
    assert channels(result) == ["linkedin_connection"]
    assert result["diagnostics"] == [
        {"index": 0, "reason": "additional_contact_options"},
        {"index": 1, "reason": "paid_route"},
        {"index": 2, "reason": "unverified_route"},
        {"index": 5, "reason": "additional_contact_options"},
    ]


@pytest.mark.parametrize(
    "observation",
    [
        item("Connect with Example Other"),
        item("Connect", visible_text="Connect with Example Other"),
        item("Connect", description="Invitation pending"),
        item("Connect", enabled=False),
        item("Connect", "text"),
        item("Connect", "link", href="/in/example-other/overlay/connect"),
        item("Connect", "link", href="https://example.test/connect"),
        item("Follow"),
    ],
)
def test_connection_needs_a_matching_enabled_invite(observation):
    assert not verified_linkedin_connection(observation, name=NAME, profile_url=PROFILE)


def test_scope_and_destinations_must_match():
    message = item("Message for free", "link", href="/messaging/compose")
    assert channels(inspect(message)) == ["linkedin_message"]
    assert not channels(inspect(message, observed_name="Example Other"))
    assert not channels(inspect(message, profile_url="https://www.linkedin.com/in/example-other"))
    assert not channels(inspect(message, source_url=BIO, profile_url=PROFILE))
    redirected = {**message, "href": "/messaging/compose?recipient=example-other"}
    assert not channels(inspect(redirected))


@pytest.mark.parametrize(
    "observation",
    [
        item("Email Example Other", "link", href=f"mailto:{ADDRESS}"),
        item("Email", "link", href="mailto:careers@company.example.test"),
        item("Email", "link", href="mailto:example..engineer@company.example.test"),
        item("Email", "link", href="mailto:example.engineer@-company.example.test"),
        item("Email", "link", href=f"mailto:{ADDRESS}%0d%0a"),
        item("Email", "link", href=f"mailto:{ADDRESS}?%62cc=example.other@company.example.test"),
        item("Email example.other@company.example.test", "link", href=f"mailto:{ADDRESS}"),
        item("Email", "link", href=f"mailto:{ADDRESS}", visible_text="other@company.example.test"),
        item("Email", "link", href=f"mailto:{ADDRESS}", visible_text="Email Example Other"),
        item(
            "Email",
            "link",
            href="mailto:example.one@company.example.test,example.two@company.example.test",
        ),
        item("Contact Example Other at " + ADDRESS, "text"),
        item(ADDRESS, "text", enabled=False),
    ],
)
def test_email_evidence_rejects_shared_unbound_invalid_or_disabled_addresses(observation):
    assert not verified_email(observation, name=NAME, public=True)


def test_public_professional_address_must_be_visible():
    observation = item("Work email: " + ADDRESS, "text")
    assert not channels(inspect(observation, source_url=BIO))
    result = inspect(observation, source_url=BIO, public=True)
    assert channels(result) == ["email"]
    assert result["routes"][0]["evidence_url"] == BIO
    assert not channels(inspect(item("Use the contact form", "link", href="/contact"), public=True))


def test_invalid_browser_tool_payloads_are_rejected():
    with pytest.raises(ValueError, match="web source"):
        inspect(source_url="https://example.test@invalid.example")
    with pytest.raises(ValueError, match="100"):
        inspect(*([item("Message")] * 101))
    with pytest.raises(Problem, match="observations"):
        dispatch(
            None,
            "inspect_contact_options",
            {
                "name": NAME,
                "observed_name": NAME,
                "source_url": PROFILE,
                "observations": [{"label": "Message", "role": "button", "enabled": "yes"}],
            },
        )


@pytest.mark.browser
def test_accessible_names_open_menu_and_public_email_are_read_without_interaction(chromium):
    with chromium.new_context(service_workers="block") as context:
        requests = []
        context.on("request", lambda request: requests.append(request.url))
        context.route("**/*", lambda route: route.abort())
        page = context.new_page()
        page.set_content(
            """
            <section id="profile" onclick="this.dataset.clicked = 'true'">
              <h1>Example Engineer</h1>
              <button aria-label="More actions for Example Engineer">⋯</button>
              <div role="menu">
                <span hidden id="invite">Invite Example Engineer to connect</span>
                <button role="menuitem" aria-labelledby="invite">Connect</button>
                <button role="menuitem" aria-label="Message Example Engineer"
                    aria-describedby="free">Message</button>
                <p id="free">You can message this member for free</p>
                <button hidden>Message for free</button>
                <button aria-disabled="true">Send a free message</button>
                <button aria-hidden="true">Message for free</button>
                <button style="opacity:0">Message for free</button>
              </div>
              <div aria-label="Contact info">
                <a href="mailto:example.engineer@company.example.test" aria-label="Email Example Engineer">
                  example.engineer@company.example.test
                </a>
              </div>
            </section>
            <aside>
              <h2>Example Other</h2>
              <button>Message Example Other</button>
              <a href="mailto:example.other@company.example.test">Email</a>
            </aside>
            """
        )
        profile = page.locator("#profile")
        observations = observe_contact_scope(profile)
        assert all("Example Other" not in observation["label"] for observation in observations)
        assert not any(observation["label"] == "Message for free" for observation in observations)
        assert any(
            observation["label"] == "Send a free message" and not observation["enabled"]
            for observation in observations
        )
        result = inspect(
            *observations, public=True, observed_name=profile.get_by_role("heading").inner_text()
        )
        assert channels(result) == ["email", "linkedin_message", "linkedin_connection"]
        assert "You can message this member for free" in result["routes"][1]["observation"]
        assert "Invite Example Engineer to connect" in result["routes"][2]["observation"]
        assert profile.get_attribute("data-clicked") is None
        assert requests == []


@pytest.mark.browser
def test_closed_menu_and_related_profile_do_not_prove_access(chromium):
    with chromium.new_page() as page:
        page.set_content(
            """
            <section id="subject">
              <button aria-expanded="false">More</button>
              <button>Message</button>
              <span aria-label="2nd-degree connection">2nd</span>
              <ul role="menu" hidden><li role="menuitem">Connect</li></ul>
              <aside><span>1st</span><button>Message for free</button></aside>
            </section>
            <section id="other"><span>1st</span><button>Message for free</button></section>
            """
        )
        observations = observe_contact_scope(page.locator("#subject"))
        assert not channels(inspect(*observations))
        with pytest.raises(ValueError, match="exactly one"):
            observe_contact_scope(page.locator("section"))
