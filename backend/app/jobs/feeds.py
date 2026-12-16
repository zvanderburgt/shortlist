"""Read only provider-published RSS items. Never dereference item links or media."""

from dataclasses import dataclass
from urllib.parse import urlsplit
from xml.etree.ElementTree import ParseError

from defusedxml.ElementTree import fromstring

from app.jobs.schemas import ManualJob


@dataclass(frozen=True)
class Feed:
    name: str
    url: str


FEEDS = (
    Feed("We Work Remotely", "https://weworkremotely.com/remote-jobs.rss"),
    Feed("Remotive", "https://remotive.com/remote-jobs/feed"),
)


def parse_feed(feed: Feed, body: bytes):
    try:
        root = fromstring(body, forbid_dtd=True)
    except (ParseError, LookupError) as exc:
        raise ValueError("invalid feed") from exc
    if root.tag != "rss" or root.find("channel/title") is None:
        raise ValueError("invalid feed")
    jobs = {}
    skipped = 0
    for item in root.findall("channel/item"):
        try:
            title = item.findtext("title", "")
            if feed.name == "Remotive":
                company = item.findtext("company")
                location = item.findtext("location")
            else:
                company, title = title.split(":", 1)
                location = item.findtext("region") or item.findtext("country")
            job = ManualJob(
                title=title,
                company=company,
                location=location or None,
                description=item.findtext("description"),
                work_mode="remote",
                url=item.findtext("link"),
            )
            if (
                not job.url
                or job.url.scheme != "https"
                or job.url.host != urlsplit(feed.url).hostname
                or job.url.port != 443
                or not job.url.path.startswith("/remote-jobs/")
            ):
                raise ValueError("invalid link")
            jobs[job.identity()] = job
        except ValueError:
            skipped += 1
    if not jobs and skipped:
        raise ValueError("invalid items")
    return jobs, skipped
