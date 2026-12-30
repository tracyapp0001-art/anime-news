"""Collects news from the feeds in config.json and writes the website to public/.

    python build.py              fetch every feed, then build the site
    python build.py --no-fetch   rebuild from the stories already saved

Stories are kept in data/news.json, so a feed that is down for a while
does not make its older stories vanish.
"""
import calendar
import html
import json
import re
import shutil
import sys
import time
import unicodedata
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import feedparser

from covers import API, add_covers
from photos import add_photos, from_feed

ROOT = Path(__file__).resolve().parent
STORE = ROOT / "data" / "news.json"
OUT = ROOT / "public"
OLD_HOME = ROOT / "github-pages"
HOUR = 3600
MAX_FEED_BYTES = 5_000_000

TOPICS = {
    "manga": r"manga|mangaka|manhwa|manhua|webtoon|light novels?|one-shot|serializ\w+|shonen jump|kodansha|shueisha|viz media|yen press",
    "anime": r"anime|episodes?|cour|dub(?:s|bed)?|simulcast|seiyuu|voice cast|crunchyroll|hidive|ova|season \d+|\d+(?:st|nd|rd|th) season",
    "film": r"films?|movies?|box office|theatrical|theaters?|live-action",
    "music": r"bands?|songs?|singles?|albums?|concerts?|singers?|soundtracks?|music",
    "games": r"games?|gaming|nintendo|switch 2|playstation|ps5|xbox|steam|gacha",
}
TOPICS = {k: re.compile(rf"\b(?:{v})\b", re.I) for k, v in TOPICS.items()}
TOPIC_LABELS = {"anime": "Anime", "manga": "Manga", "film": "Film", "music": "Music", "games": "Games"}

# Words too common in headlines to show that two headlines are the same story.
COMMON = set("""
a an and are as at be by for from gets get has have in into is it its of on or over the
their this to up with will after before about more than new next first second third final
anime manga film movie series season episode episodes game games project projects novel
light volume volumes chapter cour part tv japan japanese english announce announces
announced announcement reveal reveals revealed unveil unveils unveiled release releases
released launch launches begin begins start starts end ends air airs premiere premieres
trailer teaser video visual visuals pv promo promotional cast casts staff additional main
key theme song songs opening ending date dates debut debuts adaptation green lit greenlit
stream streams streaming broadcast crunchyroll hidive netflix official special event
winter spring summer fall january february march april may june july august september
october november december year years day days week 2025 2026 2027 2028
""".split())


# ---------- collecting ----------

def clean(text):
    text = re.sub(r"<[^>]+>", " ", html.unescape(html.unescape(text or "")))
    return re.sub(r"\s+", " ", text).strip()


def shorten(text, limit):
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(" ,.;:-…") + "…"


def is_web_link(url):
    parts = urlsplit(url or "")
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def user_agent(config):
    contact = config.get("site_url") or config.get("contact_email") or "personal news page"
    return f"{config['site_name']}/1.0 (feed reader; {contact})".encode("ascii", "ignore").decode()


def download(feed, config):
    request = urllib.request.Request(feed["url"], headers={
        "User-Agent": user_agent(config),
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml",
    })
    with urllib.request.urlopen(request, timeout=25) as response:
        return response.read(MAX_FEED_BYTES)


def read_feed(raw, feed, config, now):
    parsed = feedparser.parse(raw)
    if not parsed.entries:
        raise ValueError("no stories in the feed")
    stories = []
    for entry in parsed.entries:
        title, link = clean(entry.get("title")), entry.get("link")
        if not title or not is_web_link(link):
            continue
        if any(s.lower() in title.lower() for s in feed.get("skip_titles", [])):
            continue
        when = entry.get("published_parsed") or entry.get("updated_parsed")
        published = min(calendar.timegm(when), now) if when else now
        summary = clean(entry.get("summary"))
        summary = re.sub(r"\s*The post .{0,300} appeared first on .*$", "", summary)
        tags = " ".join(t.get("term") or "" for t in entry.get("tags", []))
        text = f"{title} {summary} {tags}"
        stories.append({
            "source": feed["name"],
            "title": title,
            "link": link,
            "published": published,
            "excerpt": shorten(summary, config["excerpt_length"]) if feed.get("excerpt", True) else "",
            "topics": [k for k, pattern in TOPICS.items() if pattern.search(text)],
            "image": from_feed(entry) if feed.get("photos", True) else "",
        })
    return stories


def collect(config, saved, now):
    def one(feed):
        try:
            return read_feed(download(feed, config), feed, config, now), None
        except Exception as error:  # one broken feed must never stop the others
            return [], f"{type(error).__name__}: {error}"

    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(one, config["feeds"]))

    by_link = {s["link"]: s for s in saved["stories"]}
    status = saved.get("status", {})
    for feed, (stories, error) in zip(config["feeds"], results):
        entry = status.setdefault(feed["name"], {})
        entry["ok"] = error is None
        if error is None:
            entry["last_ok"] = now
        print(f"{feed['name']}: {error or f'{len(stories)} stories'}")
        for story in stories:
            old = by_link.get(story["link"])
            if old:  # keep the first date seen, so edits don't bounce old news to the top
                story["published"] = min(old["published"], story["published"])
                if old["title"] == story["title"]:
                    story.update({k: old[k] for k in ("cover", "cover_checked", "cover_rules") if k in old})
                if not story["image"]:
                    story.update({k: old[k] for k in ("image", "image_checked") if k in old})
            by_link[story["link"]] = story

    active = {f["name"] for f in config["feeds"]}
    oldest = now - config["keep_days"] * 24 * HOUR
    stories = [s for s in by_link.values() if s["published"] >= oldest and s["source"] in active]
    return {
        "updated": now if any(e is None for _, e in results) else saved.get("updated", now),
        "status": {k: v for k, v in status.items() if k in active},
        "stories": sorted(stories, key=lambda s: -s["published"]),
    }, any(e is None for _, e in results)


# ---------- arranging ----------

def limit_shares(stories, config):
    """Keeps a feed with a max_share below that fraction of the page."""
    for feed in config["feeds"]:
        share = feed.get("max_share")
        if not share:
            continue
        others = sum(s["source"] != feed["name"] for s in stories)
        allowed, kept = int(others * share / (1 - share)), []
        for story in stories:
            if story["source"] == feed["name"]:
                if allowed <= 0:
                    continue
                allowed -= 1
            kept.append(story)
        stories = kept
    return stories


def key_words(title):
    plain = unicodedata.normalize("NFKD", title.lower())
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    return {w for w in re.findall(r"[^\W_]+", plain.replace("'s", "").replace("’s", ""))
            if w not in COMMON and len(w) > 1}


def group(stories):
    """Puts headlines about the same news together: one lead, the rest under it."""
    groups = []
    for story in sorted(stories, key=lambda s: s["published"]):
        words = key_words(story["title"])
        best, best_score = None, 0
        for g in groups:
            if story["published"] - g["published"] > 48 * HOUR:
                continue
            if story["source"] in {s["source"] for s in g["stories"]}:
                continue  # an outlet's second article is its own story
            shared = words & g["words"]
            smaller = min(len(words), len(g["words"])) or 1
            score = len(shared) / smaller
            enough = len(shared) >= 2 and score >= 0.5 or shared and score == 1 and max(map(len, shared)) >= 5
            if enough and score > best_score:
                best, best_score = g, score
        if best:
            best["stories"].append(story)
        else:
            groups.append({"published": story["published"], "words": words, "stories": [story]})
    for g in groups:
        # Lead with a version that has an excerpt; otherwise whoever was first.
        g["stories"].sort(key=lambda s: (not s["excerpt"], s["published"]))
        g["topics"] = sorted({t for s in g["stories"] for t in s["topics"]})
    return sorted(groups, key=lambda g: -g["published"])


def pick_top(groups, count=5):
    if not groups:
        return []
    recent = [g for g in groups if g["published"] > groups[0]["published"] - 48 * HOUR]
    top = sorted(recent, key=lambda g: (
        -len(g["stories"]), not any(s.get("image") or s.get("cover") for s in g["stories"]), -g["published"]))
    seen, varied = set(), []
    for g in top:  # one panel per series, so a single announcement can't fill two
        series = {s["cover"]["title"] for s in g["stories"] if s.get("cover")}
        if not series & seen:
            varied.append(g)
            seen |= series
    top = varied[:count]
    return top if len(top) == count else []


# ---------- writing the page ----------

esc = html.escape


def link(story, text=None):
    return f'<a href="{esc(story["link"])}" rel="noopener">{esc(text or story["title"])}</a>'


def stamp(seconds, zone):
    when = datetime.fromtimestamp(seconds, timezone.utc)
    return f'<time datetime="{when:%Y-%m-%dT%H:%M:%SZ}">{when.astimezone(zone):%H:%M}</time>'


def also(g):
    if len(g["stories"]) == 1:
        return ""
    items = "".join(f"<li>{esc(s['source'])}: {link(s)}</li>" for s in g["stories"][1:])
    return f'<ul class="also">{items}</ul>'


def picture(g, size):
    """The article's own photo, else the series cover, else a plain tile."""
    label = next((TOPIC_LABELS[t] for t in ("music", "games", "film", "manga", "anime") if t in g["topics"]), "News")
    tile = f'<div class="tile" aria-hidden="true"><span>{label}</span></div>'
    attrs = ("" if size == "large" else ' loading="lazy"') + ' decoding="async" referrerpolicy="no-referrer"'
    photo = next((s for s in g["stories"] if s.get("image")), None)
    cover = next((s["cover"] for s in g["stories"] if s.get("cover")), None)
    name = esc(cover["title"]) if cover else ""
    if photo:
        # If the outlet's server refuses the picture, app.js switches to the cover.
        spare = f' data-cover="{esc(cover[size])}" data-title="{name}"' if cover else ""
        return (f'<figure class="art"><img src="{esc(photo["image"])}" alt=""{attrs}{spare}>{tile}'
                f'<figcaption>Image: {esc(photo["source"])}</figcaption></figure>')
    if cover:
        return (f'<figure class="art is-cover"><img src="{esc(cover[size])}" alt="Cover of {name}"{attrs}>{tile}'
                f'<figcaption>{name}</figcaption></figure>')
    return f'<figure class="art no-image">{tile}</figure>'


def panel(g, zone):
    lead = g["stories"][0]
    excerpt = f"<p>{esc(lead['excerpt'])}</p>" if lead["excerpt"] else ""
    return (f'<li class="panel"><div class="paper">{picture(g, "large")}<div class="words"><h3>{link(lead)}</h3>{excerpt}'
            f'{also(g)}<p class="credit">{esc(lead["source"])}, {stamp(g["published"], zone)}</p></div></div></li>')


def row(g, zone, in_top):
    lead = g["stories"][0]
    excerpt = f"<p>{esc(lead['excerpt'])}</p>" if lead["excerpt"] else ""
    search = esc(" ".join(f"{s['title']} {s['source']} {s['excerpt']} {(s.get('cover') or {}).get('title', '')}" for s in g["stories"]).lower())
    return (f'<li class="story{" in-top" if in_top else ""}" data-topics="{" ".join(g["topics"])}" '
            f'data-time="{g["published"]}" data-text="{search}">'
            f'<div class="when">{stamp(g["published"], zone)}</div>'
            f'{picture(g, "small")}'
            f'<div class="what"><h3>{link(lead)}</h3>{excerpt}{also(g)}</div>'
            f'<div class="credit">{esc(lead["source"])}</div></li>')


def render(config, store):
    zone = ZoneInfo(config["timezone"])
    groups = group(limit_shares(store["stories"], config))
    top = pick_top(groups)
    top_ids = {id(g) for g in top}

    days = {}
    for g in groups:
        days.setdefault(datetime.fromtimestamp(g["published"], zone).date(), []).append(g)
    sections = []
    for i, (day, items) in enumerate(days.items()):
        all_top = all(id(g) in top_ids for g in items)
        rows = "".join(row(g, zone, id(g) in top_ids) for g in items)
        sections.append(
            f'<section class="day stock-{i % 4}{" in-top" if all_top else ""}"><div class="wrap">'
            f'<h2>{day:%A} <span>{day.day} {day:%B}</span></h2><ol class="stories">{rows}</ol></div></section>')

    top_html = ""
    if top:
        top_html = ('<section class="top wrap" aria-label="Top stories"><ol class="panels">'
                    + "".join(panel(g, zone) for g in top) + "</ol></section>")
    used = {t for g in groups for t in g["topics"]}
    buttons = '<button type="button" data-topic="" aria-pressed="true">All news</button>' + "".join(
        f'<button type="button" data-topic="{k}" aria-pressed="false">{v}</button>'
        for k, v in TOPIC_LABELS.items() if k in used)
    sources = "".join(
        f'<li><a href="{esc(f["home"])}" rel="noopener">{esc(f["name"])}</a>'
        + ("" if store["status"].get(f["name"], {}).get("ok") else " (not responding at the last check)") + "</li>"
        for f in config["feeds"])
    contact = config.get("contact_email")
    values = {
        "SITE_NAME": esc(config["site_name"]),
        "TAGLINE": esc(config["tagline"]),
        "UPDATED": stamp(store["updated"], zone),
        "UPDATED_SECONDS": str(store["updated"]),
        "TOPICS": buttons,
        "TOP": top_html,
        "DAYS": "".join(sections) or '<p class="wrap empty">No stories yet. They appear after the first update runs.</p>',
        "SOURCES": sources,
        "COVERS": ' Where an article has no photo, the series cover comes from <a href="https://anilist.co" rel="noopener">AniList</a>.' if config.get("covers") else "",
        "CONTACT": f' To have something removed, write to <a href="mailto:{esc(contact)}">{esc(contact)}</a>.' if contact else "",
    }
    template = (ROOT / "template.html").read_text(encoding="utf-8")
    page = re.sub(r"\{\{(\w+)\}\}", lambda m: values[m.group(1)], template)

    shutil.rmtree(OUT, ignore_errors=True)
    shutil.copytree(ROOT / "static", OUT)
    (OUT / "index.html").write_text(page, encoding="utf-8")
    (OUT / "updated.json").write_text(json.dumps({"updated": store["updated"]}))
    print(f"Built public/index.html: {len(store['stories'])} articles, {len(groups)} stories")


def write_old_home(config):
    """What the github.io address shows: the site itself, or a pointer to its new home."""
    shutil.rmtree(OLD_HOME, ignore_errors=True)
    home = (config.get("site_url") or "").strip()
    host = urlsplit(home).hostname or ""
    if not is_web_link(home) or host.endswith("github.io"):
        shutil.copytree(OUT, OLD_HOME)
        return
    OLD_HOME.mkdir()
    url, name = esc(home), esc(config["site_name"])
    (OLD_HOME / "index.html").write_text(
        f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{name} has moved</title>'
        f'<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<link rel="canonical" href="{url}"><meta http-equiv="refresh" content="0; url={url}"></head>'
        f'<body><p>{name} has moved to <a href="{url}">{url}</a>.</p></body></html>', encoding="utf-8")
    print(f"The github.io address now forwards to {home}")


def main():
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    saved = json.loads(STORE.read_text(encoding="utf-8")) if STORE.exists() else {"stories": []}
    saved.setdefault("status", {})
    saved.setdefault("updated", int(time.time()))
    any_ok = True
    if "--no-fetch" not in sys.argv:
        saved, any_ok = collect(config, saved, int(time.time()))
        add_photos(saved["stories"], config["feeds"], int(time.time()), user_agent(config))
        if config.get("covers"):
            add_covers(saved["stories"], int(time.time()), config.get("covers_api", API), config.get("covers_pause", 2.2))
        STORE.parent.mkdir(exist_ok=True)
        STORE.write_text(json.dumps(saved, ensure_ascii=False, indent=1), encoding="utf-8")
    render(config, saved)
    write_old_home(config)
    if not any_ok:
        sys.exit("Every feed failed, so nothing new was added.")


if __name__ == "__main__":
    main()
