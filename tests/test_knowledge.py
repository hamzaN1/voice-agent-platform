"""Knowledge pipeline units: SSRF guard, crawler, parsing, chunking, profile extraction."""

import httpx
import pytest

from knowledge_fakes import PUBLIC_IP, FakeStructuredLLM, fake_fetcher, fake_resolver, site_handler
from vap.employees.profile import BusinessProfile
from vap.knowledge.chunk import TARGET_TOKENS, chunk_text, tokens
from vap.knowledge.crawl import crawl
from vap.knowledge.net import BlockedURL, SafeFetcher, is_public, normalize_url
from vap.knowledge.parse import parse_file, parse_html
from vap.knowledge.profile_extract import build_prompt, extract_profile, merge_sections


# ---- SSRF guard -------------------------------------------------------------------------
@pytest.mark.parametrize(
    "ip,public",
    [
        ("93.184.216.34", True),
        ("2606:4700::1111", True),
        ("10.1.2.3", False),
        ("172.16.0.1", False),
        ("192.168.1.10", False),
        ("127.0.0.1", False),
        ("169.254.169.254", False),  # cloud metadata
        ("100.64.0.1", False),  # carrier-grade NAT
        ("0.0.0.0", False),
        ("::1", False),
        ("fe80::1", False),
        ("fc00::1", False),
        ("::ffff:10.0.0.1", False),  # IPv4-mapped private
        ("224.0.0.1", False),
    ],
)
def test_is_public(ip, public):
    assert is_public(ip) is public


def test_normalize_url():
    assert normalize_url("Example.COM") == "https://example.com/"
    assert normalize_url("http://example.com:8080/a?b=1#frag") == "http://example.com:8080/a?b=1"
    for bad in [
        "ftp://example.com",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "https://user:pw@example.com",
        "https://",
    ]:
        with pytest.raises(BlockedURL):
            normalize_url(bad)


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/",
        "http://127.0.0.1:8700/api/health",
        "http://2130706433/",  # 127.0.0.1 as a decimal integer
        "http://0x7f000001/",
        "http://[::1]/",
        "http://internal.example/",
        "http://metadata.example/latest/meta-data/",
        "http://v6local.example/",
        "http://mapped.example/",
        "http://rebind.example/",  # one private answer is enough to refuse
    ],
)
async def test_private_targets_are_blocked(url):
    f = SafeFetcher(resolver=fake_resolver, transport=httpx.MockTransport(site_handler))
    with pytest.raises(BlockedURL):
        await f.get(url)


async def test_redirect_to_private_is_blocked_and_requests_are_pinned():
    seen = []

    def handler(request):
        seen.append(
            (str(request.url), request.headers["host"], request.extensions.get("sni_hostname"))
        )
        return site_handler(request)

    f = SafeFetcher(resolver=fake_resolver, transport=httpx.MockTransport(handler))
    with pytest.raises(BlockedURL, match="private"):
        await f.get("https://evil.example/")
    # The first hop went to the checked IP with the original Host and SNI.
    assert seen[0] == (f"https://{PUBLIC_IP}/", "evil.example", "evil.example")
    assert len(seen) == 1  # the internal target was never contacted


async def test_ip_literal_urls_resolve_without_dns():
    # Real resolver: numeric hosts never hit DNS, private ones are refused.
    with pytest.raises(BlockedURL):
        await SafeFetcher().check("http://10.0.0.1/")


# ---- crawl --------------------------------------------------------------------------------
async def test_crawl_fixture_site():
    f = fake_fetcher()
    res = await crawl("www.harborplumbing.example", f, max_pages=30, max_depth=3)
    urls = sorted(p.url for p in res.pages)
    assert urls == [
        "https://harborplumbing.example/",
        "https://harborplumbing.example/about",
        "https://harborplumbing.example/contact",
        "https://harborplumbing.example/faq",
        "https://harborplumbing.example/services",
        "https://harborplumbing.example/services/water-heaters",
    ]
    assert res.skipped["https://harborplumbing.example/admin/"] == "robots.txt"
    # ?ref=home duplicates /services (dropped by content hash); PDF and Facebook never fetched
    assert "https://harborplumbing.example/services?ref=home" in res.skipped
    assert not any("facebook" in u or u.endswith(".pdf") for u in [*urls, *res.skipped])
    home = next(p for p in res.pages if p.url.endswith(".example/"))
    assert home.title.startswith("Harbor Plumbing & Heating")
    assert "family-run plumbing company" in home.text
    assert "Facebook" not in home.text  # navigation stripped


async def test_crawl_limits():
    res = await crawl("harborplumbing.example", fake_fetcher(), max_pages=2, max_depth=3)
    assert len(res.pages) == 2
    res = await crawl("harborplumbing.example", fake_fetcher(), max_pages=30, max_depth=0)
    assert [p.url for p in res.pages] == ["https://harborplumbing.example/"]


async def test_crawl_refuses_private_start():
    with pytest.raises(BlockedURL):
        await crawl("http://internal.example/", fake_fetcher())


# ---- parsing and chunking -----------------------------------------------------------------
def test_parse_html_and_files():
    html = (
        "<html><head><title>T</title></head><body><script>x=1</script>"
        "<p>Hello there, this is the body of the page.</p></body></html>"
    )
    page = parse_html(html, "https://a.example/")
    assert page.title == "T" and "Hello there" in page.text and "x=1" not in page.text
    txt = parse_file(b"# Price list\n\nCleaning: $90", "prices.md")
    assert txt.title == "Price list" and "$90" in txt.text


def test_chunks_follow_headings_and_size():
    long = " ".join(
        f"Sentence number {i} about whitening trays and sensitivity." for i in range(300)
    )
    text = f"# Insurance\nWe take Cigna.\n\n# Parking\nFree lot behind.\n\n# Whitening\n{long}"
    chunks = chunk_text(text, "FAQ")
    assert (
        chunks[0].text.startswith("Insurance") and "Parking" in chunks[0].text
    )  # small sections merged
    whitening = [c for c in chunks if c.heading == "Whitening"]
    assert len(whitening) >= 3
    assert all(tokens(c.text) <= TARGET_TOKENS + 40 for c in chunks)
    # consecutive pieces overlap
    a, b = whitening[0].text, whitening[1].text
    assert a.split("\n\n")[-1] in b


# ---- profile extraction ---------------------------------------------------------------------
ANSWER = {
    "business_name": "Harbor Plumbing & Heating",
    "description": "A family-run plumbing company in Portland, Maine.",
    "description_pages": [1],
    "address": "41 Wharf Street, Portland, ME 04101",
    "phone": "(207) 555-0143",
    "email": "office@harborplumbing.example",
    "contact_pages": [5, 99],  # 99 doesn't exist: dropped
    "hours": {
        "mon": [{"opens": "07:30", "closes": "17:00"}],
        "tue": [{"opens": "07:30", "closes": "17:00"}],
        "wed": [{"opens": "07:30", "closes": "17:00"}],
        "thu": [{"opens": "07:30", "closes": "17:00"}],
        "fri": [{"opens": "07:30", "closes": "25:00"}],  # invalid: dropped
        "sat": [
            {"opens": "08:00", "closes": "12:00"},
            {"opens": "11:00", "closes": "13:00"},
        ],  # overlap: day dropped
        "sun": [],
    },
    "hours_pages": [3],
    "services": [
        {
            "name": "Drain cleaning",
            "duration_min": 60,
            "price": "$189",
            "description": "Camera inspection included",
        },
        {
            "name": "drain cleaning",
            "duration_min": None,
            "price": None,
            "description": None,
        },  # duplicate
        {
            "name": "Water heater installation",
            "duration_min": 9000,
            "price": None,
            "description": None,
        },
        {"name": "", "duration_min": None, "price": None, "description": None},  # invalid
    ],
    "services_pages": [2, 6],
    "policies": [{"title": "Cancellation", "text": "Give 24 hours notice."}],
    "policies_pages": [4],
    "faqs": [
        {"question": "Do you charge for estimates?", "answer": "Water heater estimates are free."}
    ],
    "faqs_pages": [4],
}


async def test_extract_profile_validates_and_cites():
    res = await crawl("harborplumbing.example", fake_fetcher())
    llm = FakeStructuredLLM(ANSWER)
    profile, citations, name = await extract_profile(
        llm, res.pages, "https://harborplumbing.example/"
    )
    assert name == "Harbor Plumbing & Heating"
    assert set(profile.hours) == {"mon", "tue", "wed", "thu"}
    assert [s.name for s in profile.services] == ["Drain cleaning", "Water heater installation"]
    assert profile.services[1].duration_min == 30  # out-of-range duration replaced
    assert profile.website == "https://harborplumbing.example/"
    urls = [p.url for p in res.pages]
    assert citations["contact"] == [urls[4]]
    assert citations["services"] == sorted({urls[1], urls[5]})
    # the prompt numbers pages and carries their text
    assert '<page number=1 url="https://harborplumbing.example/"' in llm.prompts[0].replace(
        "'", '"'
    )
    assert "family-run" in llm.prompts[0]


def test_prompt_is_bounded():
    from vap.knowledge.parse import ParsedPage

    pages = [
        ParsedPage(url=f"https://x.example/{i}", title=str(i), text="word " * 5000)
        for i in range(60)
    ]
    assert len(build_prompt(pages, "https://x.example/")) < 130_000


def test_merge_sections_only_touches_chosen_sections():
    current = BusinessProfile(description="Old", phone="111", services=[{"name": "Old service"}])
    draft = BusinessProfile(
        description="New", phone="222", email="a@b.example", services=[{"name": "New service"}]
    )
    merged = merge_sections(current, draft, ["contact"])
    assert merged.description == "Old" and merged.phone == "222" and merged.email == "a@b.example"
    assert [s.name for s in merged.services] == ["Old service"]
    merged = merge_sections(current, draft, ["about", "services"])
    assert merged.description == "New" and merged.phone == "111"
