"""Finds the picture that belongs to each news article.

Many feeds include it. When one does not, the article page is opened once to
read the picture the outlet chose for link previews (its og:image tag).
Pictures are linked, not copied.
"""
import re
import time
import urllib.error
import urllib.request
import urllib.robotparser
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

PAUSE = 1.5        # seconds between article pages
MAX_PAGES = 60     # per run; anything left over is picked up by the next run
RETRY_AFTER = 6 * 3600
MAX_PAGE_BYTES = 600_000
NOT_A_PHOTO = re.compile(r"logo|placeholder|favicon|avatar|gravatar|default[-_]image|/emoji/|pixel\.|1x1|\.svg(?:$|\?)", re.I)


def usable(url, base=""):
    url = urljoin(base, unescape(str(url or "")).strip())
    if url.startswith("http://"):
        url = "https://" + url[7:]
    ok = url.startswith("https://") and urlsplit(url).netloc and not NOT_A_PHOTO.search(url)
    return url if ok else ""


class Images(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta, self.first = {}, ""

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta":
            name = (attrs.get("property") or attrs.get("name") or "").lower()
            self.meta.setdefault(name, attrs.get("content"))
        elif tag == "img" and not self.first and attrs.get("width") not in ("0", "1"):
            self.first = usable(attrs.get("data-src") or attrs.get("src"))


def from_feed(entry):
    """The picture a feed supplies with a story, or an empty string."""
    listed = [m.get("url") for m in entry.get("media_content", [])
              if m.get("medium", "image") == "image" and not str(m.get("type", "image")).startswith(("video", "audio"))]
    listed += [m.get("url") for m in entry.get("media_thumbnail", [])]
    listed += [e.get("href") for e in entry.get("enclosures", []) if str(e.get("type")).startswith("image")]
    for url in listed:
        if usable(url):
            return usable(url)
    for text in [c.get("value") for c in entry.get("content", [])] + [entry.get("summary")]:
        parser = Images()
        parser.feed(text or "")
        if parser.first:
            return parser.first
    return ""


def from_page(html, link):
    parser = Images()
    parser.feed(html)
    for name in ("og:image:secure_url", "og:image", "twitter:image", "twitter:image:src"):
        url = usable(parser.meta.get(name), link) if parser.meta.get(name) else ""
        if url:
            return url
    return ""


def open_page(url, agent, limit=MAX_PAGE_BYTES):
    request = urllib.request.Request(url, headers={"User-Agent": agent, "Accept": "text/html"})
    with urllib.request.urlopen(request, timeout=20) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read(limit).decode(charset, "replace")


def allowed(link, agent, rules):
    parts = urlsplit(link)
    site = f"{parts.scheme}://{parts.netloc}"
    if site not in rules:
        rules[site] = parser = urllib.robotparser.RobotFileParser()
        try:
            parser.parse(open_page(site + "/robots.txt", agent).splitlines())
        except urllib.error.HTTPError as error:
            parser.parse([] if error.code in (404, 410) else ["User-agent: *", "Disallow: /"])
    return rules[site].can_fetch(agent, link)


def add_photos(stories, feeds, now, agent, pause=PAUSE):
    """Fills in story["image"] for stories whose feed did not include one."""
    wanted = {f["name"] for f in feeds if f.get("photos", True)}
    rules, refused, pages, found = {}, set(), 0, 0
    for story in stories:
        if story["source"] not in wanted:
            story["image"] = ""
            continue
        host = urlsplit(story["link"]).netloc
        if story.get("image") or host in refused or now - story.get("image_checked", 0) < RETRY_AFTER:
            continue
        if pages >= MAX_PAGES:
            break
        try:
            if not allowed(story["link"], agent, rules):
                refused.add(host)
                print(f"Photos: {host} does not allow its pages to be read")
                continue
            if pages:
                time.sleep(pause)
            pages += 1
            story["image"] = from_page(open_page(story["link"], agent), story["link"])
            found += bool(story["image"])
        except Exception as error:  # a missing photo must never stop the news
            print(f"Photos: {host}: {type(error).__name__}: {error}")
            if getattr(error, "code", None) != 404:
                refused.add(host)  # leave this outlet alone until the next run
                continue
        story["image_checked"] = now
    have = sum(bool(s.get("image")) for s in stories)
    print(f"Photos: {have} of {len(stories)} articles have one ({pages} pages opened, {found} found)")
