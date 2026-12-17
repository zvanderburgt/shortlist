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


HIMALAYAS_NS = "https://himalayas.app/ns/jobs"
CONTENT_NS = "http://purl.org/rss/1.0/modules/content/"

FEEDS = (
    Feed("We Work Remotely", "https://weworkremotely.com/remote-jobs.rss"),
    Feed("Remotive", "https://remotive.com/remote-jobs/feed"),
    Feed("Himalayas", "https://himalayas.app/jobs/rss"),
)


def _valid_feed_link(feed: Feed, path: str) -> bool:
    if feed.name == "Himalayas":
        return path.startswith("/companies/") and "/jobs/" in path
    return path.startswith("/remote-jobs/")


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
            description = item.findtext("description")
            if feed.name == "Remotive":
                company = item.findtext("company")
                location = item.findtext("location")
            elif feed.name == "Himalayas":
                company = item.findtext(f"{{{HIMALAYAS_NS}}}companyName")
                locations = [
                    el.text.strip()
                    for el in item.findall(f"{{{HIMALAYAS_NS}}}locationRestriction")
                    if el.text and el.text.strip()
                ]
                location = ", ".join(locations) or "Worldwide"
                description = item.findtext(f"{{{CONTENT_NS}}}encoded") or description
            else:
                company, title = title.split(":", 1)
                location = item.findtext("region") or item.findtext("country")
            job = ManualJob(
                title=title,
                company=company,
                location=location or None,
                description=description,
                work_mode="remote",
                url=item.findtext("link"),
            )
            if (
                not job.url
                or job.url.scheme != "https"
                or job.url.host != urlsplit(feed.url).hostname
                or job.url.port != 443
                or not _valid_feed_link(feed, job.url.path)
            ):
                raise ValueError("invalid link")
            jobs[job.identity()] = job
        except ValueError:
            skipped += 1
    if not jobs and skipped:
        raise ValueError("invalid items")
    return jobs, skipped
