"""Works out which series a headline is about and finds its cover on AniList.

A wrong cover is worse than none, so a result only counts when the title
AniList returns really is in the headline.
"""
import json
import re
import time
import unicodedata
import urllib.error
import urllib.request

API = "https://graphql.anilist.co"
PAUSE = 2.2          # seconds between requests: AniList allows about 30 a minute
MAX_REQUESTS = 90    # per run; anything left over is picked up by the next run
RETRY_AFTER = 24 * 3600  # new series are often added a day or so after the news

QUERY = """query ($search: String) {
  Page(perPage: 10) {
    media(search: $search, isAdult: false, sort: SEARCH_MATCH) {
      type siteUrl synonyms
      title { romaji english native }
      coverImage { large extraLarge color }
    }
  }
}"""

# Where the series name usually stops: "Dan Da Dan | Anime Gets 3rd Season".
STOP = re.compile(r"""\s+(?:(?:tv|original|spinoff|spin-off|live-action|stage|web|short|new|final|latest)\s+)*
    (?:anime|manga|manhwa|webtoon|light\ novels?|novels?|films?|movies?|ova|game|franchise|creator|author|
    season|cour|part|episodes?|chapter|volumes?|vol\.|gets?|to|is|are|will|returns?|announces?|announced|
    reveals?|revealed|unveils?|unveiled|releases?|launches|adds?|casts?|ends?|begins?|starts?|enters?|
    premieres?|debuts?|airs?|streams?|stays?|tops?|sells|surpasses|has|goes|wins?|resumes?|confirms?|confirmed|
    celebrates?|teases?|shares?|drops?|receives?|earns?|opens?|collaborat\w+|on|in|at|with|for|from|by|
    \d+(?:st|nd|rd|th))(?=\s|$|[,:.!?])""", re.I | re.X)
QUOTED = re.compile(r"""(?:(?<=^)|(?<=[\s(]))['"‘“](.+?)['"’”](?=$|[\s,.:;!?)]|['’]s\b)""")
LEAD_IN = re.compile(r"^(?:.*\b(?:version|adaptation|cover|trailer|cast|creator|author|review|sequel) (?:of|for)|"
                     r"japan box office:|review:|interview:|new|the)\s+", re.I)
SUFFIX = re.compile(r"\s+(?:(?:the )?(?:final|first|second|third|\d+(?:st|nd|rd|th)) season|season \d+|"
                    r"part \d+|cour \d+|series|tv|movie|\d|ii|iii|iv)$")
WEAK_STOPS = {"to", "is", "are", "on", "in", "at", "with", "for", "from", "by", "creator", "author"}
OF_SERIES = re.compile(r"\b(?:version|adaptation) of ", re.I)
RULES = 2  # raise this after changing the matching, so saved covers are checked again
NOT_SERIES = {"horror", "romance", "fantasy", "comedy", "action", "bl", "sports", "official",
              "anime", "manga", "crunchyroll", "hidive", "netflix", "japan", "japanese", "kodansha", "shueisha",
              "news", "review", "interview", "feature", "video", "studio", "voice actor", "funimation", "viz media",
              "anime herald", "anime corner", "myanimelist", "the anime", "the manga"}


def plain(text):
    text = unicodedata.normalize("NFKD", (text or "").lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"(?<=\w)['’](?=\w)", "", text)
    return " ".join(re.findall(r"[^\W_]+", text))


def names_in(headline):
    """Possible series names in a headline, best guess first, as (name, was_quoted)."""
    found = [(m.group(1), True) for m in QUOTED.finditer(headline)]
    quotes = bool(found)
    first_only = [QUOTED.sub(" ", headline)] if quotes else [headline]
    later = [] if quotes else re.split(r"[:,]\s+|\s+//\s+", headline)
    for i, piece in enumerate(first_only + later):
        for text in (LEAD_IN.sub("", piece), piece):
            stop = STOP.search(" " + text)
            name = ((" " + text)[:stop.start()] if stop else text).strip(" ,:-–—")
            # One word is too little to go on unless the headline clearly names it:
            # "Kagurabachi Manga Tops" is fine, "Kimi to Hanabi" or "Horror Creator" is not.
            if len(plain(name).split()) < 2:
                clear = stop and stop.group(0).split()[-1].lower() not in WEAK_STOPS
                named = piece.startswith(name) or OF_SERIES.search(piece)
                if quotes or i or not clear or not named:
                    continue
            found.append((name, False))
    unique, seen = [], set()
    for name, quoted in found:
        key = plain(name)
        if len(key) < 3 or key in seen or key in NOT_SERIES or key.isdigit() or len(key.split()) > 14:
            continue
        seen.add(key)
        unique.append((name, quoted))
    return unique[:4]


def fits(title, name, quoted, headline):
    """How surely this AniList title is the one in the headline. 0 means it is not."""
    t, n, h = plain(title), plain(name), f" {plain(headline)} "
    if not t or not n or t in NOT_SERIES:
        return 0
    if t == n:
        return 5
    bases = {plain(re.split(r":|\s[-–—~]\s", title)[0]), t}
    bases |= {SUFFIX.sub("", b) for b in bases}
    if n in bases:
        return 4
    if len(t.split()) >= 2 and len(t) >= 7 and f" {t} " in h:
        return 3
    if len(t.split()) >= 4 and set(t.split()) <= set(h.split()):
        return 2.5
    if quoted and len(n) >= 6 and " " not in n and f" {t} ".endswith(f" {n} "):
        return 2
    return 0


def search(name, url):
    body = json.dumps({"query": QUERY, "variables": {"search": name}}).encode()
    request = urllib.request.Request(url, data=body, headers={
        "Content-Type": "application/json", "Accept": "application/json", "User-Agent": "anime-news-page/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            answer = json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 404:  # AniList's way of saying nothing was found
            return []
        raise
    if answer.get("errors"):
        raise ValueError(answer["errors"][0].get("message", "AniList error"))
    return answer["data"]["Page"]["media"] or []


def choose(results, name, quoted, story):
    wanted = "MANGA" if "manga" in story["topics"] and "anime" not in story["topics"] else "ANIME"
    best, best_score = None, 0
    for media in results:
        titles = [media["title"].get(k) for k in ("english", "romaji", "native")] + (media.get("synonyms") or [])
        score = max((fits(t, name, quoted, story["title"]) for t in titles if t), default=0)
        if score:
            score += 0.5 * (media.get("type") == wanted)
        cover = media.get("coverImage") or {}
        if score > best_score and str(cover.get("large")).startswith("https://"):
            color = cover.get("color") or ""
            best, best_score = {
                "title": media["title"].get("english") or media["title"].get("romaji"),
                "small": cover["large"],
                "large": cover["extraLarge"] if str(cover.get("extraLarge")).startswith("https://") else cover["large"],
                "color": color if re.fullmatch(r"#[0-9a-fA-F]{6}", color) else "",
                "link": media["siteUrl"] if str(media.get("siteUrl")).startswith("https://anilist.co/") else "",
            }, score
    return best, best_score


def add_covers(stories, now, url=API, pause=PAUSE):
    """Fills in story["cover"] for stories that have not been looked up yet."""
    cache, requests, matched, looked = {}, 0, 0, 0
    for story in stories:
        if story.get("cover_rules") != RULES:
            story["cover"], story["cover_checked"], story["cover_rules"] = None, 0, RULES
        if story.get("cover") or now - story.get("cover_checked", 0) < RETRY_AFTER:
            continue
        best, best_score = None, 0
        for name, quoted in names_in(story["title"]):
            key = plain(name)
            if key not in cache:
                if requests >= MAX_REQUESTS:
                    print(f"Covers: {matched} of {looked} matched; the rest wait for the next run")
                    return
                if requests:
                    time.sleep(pause)
                requests += 1
                try:
                    cache[key] = search(name, url)
                except Exception as error:  # covers are a bonus: never stop the news for them
                    print(f"Covers: stopped early, {type(error).__name__}: {error}")
                    return
            found, score = choose(cache[key], name, quoted, story)
            if score > best_score:
                best, best_score = found, score
            if best_score >= 4:
                break
        looked += 1
        story["cover"], story["cover_checked"] = best, now
        matched += best is not None
    print(f"Covers: {matched} of {looked} matched")
