from datetime import UTC, date, datetime

from app.db.models import CandidateProfile, User
from app.jobs import dayforce, discovery
from app.jobs.boards import parse
from app.jobs.feeds import FEEDS, parse_feed
from app.jobs.sources import Board, Preferences


async def test_latest_profile_limits_only_remote_feeds(test_env):
    factory, owner, other, _ = test_env
    followed = Board(name="North", url="https://jobs.lever.co/north")
    async with factory.begin() as db:
        user = await db.get(User, owner.id)
        user.discovery_preferences = Preferences(followed=[followed]).model_dump(mode="json")
        for version, modes in enumerate([["remote"], ["onsite"]], start=1):
            db.add(
                CandidateProfile(
                    user_id=user.id, version=version, preferences_json={"work_modes": modes}
                )
            )
        await db.flush()
        run = await discovery.queue_run(db, user, "manual", datetime.now(UTC))
        assert followed.url in run.report["targets"]
        assert not {f.url for f in FEEDS}.intersection(run.report["targets"])
        assert FEEDS[0] in await discovery.profile_selection(db, other.id, Preferences())
        assert FEEDS[0] not in discovery.selected(Preferences(), {"canada_remote_ok": False})


def test_lever_remote_locations_and_hourly_pay():
    board = Board(name="North", url="https://jobs.lever.co/north")
    row = dict(
        id="1",
        text="Sales",
        descriptionPlain="Sales role",
        workplaceType="remote",
        createdAt=1735689600000,
        categories=dict(location="Canada", allLocations=["Canada", "USA"]),
        salaryRange=dict(min=30, max=40, currency="cad", interval="per hour"),
    )
    jobs, skipped = parse(board, [row, row])
    assert not skipped and len(jobs) == 1
    job = jobs["1"]
    assert job.posted_at == date(2025, 1, 1)
    assert job.locations == ["Canada", "USA"] and job.work_mode == "remote"
    assert (job.salary_min, job.salary_max, job.salary_currency, job.salary_period) == (
        30,
        40,
        "CAD",
        "hour",
    )


def test_ashby_base_pay_only_and_secondary_location():
    board = Board(name="North", url="https://jobs.ashbyhq.com/north")
    row = dict(
        id="2",
        isListed=True,
        title="Sales",
        descriptionPlain="Sales role",
        isRemote=True,
        publishedAt="2025-01-01T12:00:00Z",
        location="USA",
        secondaryLocations=[dict(location="Canada")],
        compensation=dict(
            summaryComponents=[
                dict(compensationType="Equity", minValue=5),
                dict(
                    compensationType="Salary", minValue=80000, currencyCode="USD", interval="1 YEAR"
                ),
            ]
        ),
    )
    jobs, _ = parse(board, {"jobs": [row]})
    job = jobs["2"]
    assert job.locations == ["USA", "Canada"] and job.work_mode == "remote"
    assert job.salary_min == 80000 and job.salary_period == "year" and job.salary_currency == "USD"
    assert job.posted_at == date(2025, 1, 1)


def test_greenhouse_update_not_publication_and_no_assumed_period():
    board = Board(name="North", url="https://job-boards.greenhouse.io/north")
    row = dict(
        id=3,
        title="Sales",
        content="Sales role",
        updated_at="2025-01-01",
        pay_input_ranges=[dict(min_cents=8500000, currency_type="CAD")],
    )
    jobs, _ = parse(board, {"jobs": [row]})
    job = jobs["3"]
    assert job.posted_at is None and job.salary_period is None
    assert job.salary_min == 85000 and job.salary_currency == "CAD"


def test_workable_retains_all_sites_with_invalid_optional_metadata():
    board = Board(name="North", url="https://apply.workable.com/north")
    row = dict(
        shortcode="S1",
        title="Sales",
        description="Sales role",
        published_on="unknown",
        locations=[dict(city="Ottawa", country="Canada"), dict(city="Montreal", country="Canada")],
        salary_min=90000,
        salary_max=50000,
    )
    jobs, _ = parse(board, {"jobs": [row]})
    job = jobs["S1"]
    assert job.location == "Ottawa, Canada" and job.locations == [job.location, "Montreal, Canada"]
    assert job.posted_at is None and job.salary_min is None and job.salary_max is None


def test_feed_retains_restrictions_and_date():
    jobs, _ = parse_feed(
        FEEDS[2],
        b"""<rss xmlns:h="https://himalayas.app/ns/jobs">
        <channel><title>Jobs</title><item><title>Sales</title><description>Sales role</description>
        <h:companyName>North</h:companyName><h:locationRestriction>UK</h:locationRestriction>
        <h:locationRestriction>France</h:locationRestriction><h:minSalary>50000</h:minSalary>
        <h:currency>EUR</h:currency><pubDate>Wed, 01 Jan 2025 12:00:00 GMT</pubDate>
        <link>https://himalayas.app/companies/north/jobs/sales</link></item></channel></rss>""",
    )
    job = next(iter(jobs.values()))
    assert job.locations == ["UK", "France"] and job.posted_at == date(2025, 1, 1)
    assert job.salary_min == 50000 and job.salary_currency == "EUR"


def test_dayforce_checkpoint_retains_alternate_cities():
    board = Board(name="North", url="https://jobs.dayforcehcm.com/en-US/north/CANDIDATEPORTAL")
    key, job = dayforce.normalize(
        board,
        dict(
            jobPostingId=4,
            jobTitle="Sales",
            jobDescription="Sales role",
            postingLocations=[dict(city="Toronto"), dict(city="Ottawa")],
        ),
    )
    snapshot = dayforce.Progress(jobs={key: job}).snapshot(board)
    assert dayforce.Progress.restore(board, snapshot).jobs[key].locations == ["Toronto", "Ottawa"]
