# Anime and manga news site

Collects headlines from several news sites, groups the ones about the same story, and publishes one page. It runs on GitHub's free hosting, so there is no server to look after.

## Put it online

1. Make a free account at github.com, then create a new **public** repository, for example `anime-news`. Keep the branch name `main`.
2. Unzip this folder on your computer. In the repository choose **uploading an existing file**, drag in everything inside the folder, and press **Commit changes**.
3. Check that a `.github` folder arrived. Computers often hide folders that start with a dot. If it is missing, choose **Add file > Create new file**, type `.github/workflows/update.yml` as the name, paste in the contents of `workflow-copy.txt`, and commit.
4. Open **Settings > Pages** and set **Source** to **GitHub Actions**.
5. Open the **Actions** tab, choose **Update the news**, and press **Run workflow**.

After a minute or two the site is at `https://YOUR-NAME.github.io/anime-news/`. A red run from before step 4 is normal.

## Change things

Everything below is in `config.json`. You can edit it on GitHub, and the site rebuilds when you commit.

| Setting | What it does |
| --- | --- |
| `site_name`, `tagline` | The name and the line under it |
| `site_url` | Your site's address. It is sent to the news sites so they can see who is reading their feed |
| `contact_email` | Shown in the footer for removal requests |
| `timezone` | Decides where one day ends and the next begins, for example `Asia/Makassar` |
| `keep_days` | How long stories stay on the page |
| `covers` | `true` shows the series cover when an article has no photo. `false` turns covers off |
| `feeds` | The news sites. Copy a block to add one, delete a block to remove one |

A feed can also have `"photos": false` (never show this outlet's photos), `"excerpt": false` (headline only), `"max_share": 0.4` (at most 40% of the articles) and `"skip_titles": ["…"]` (ignore headlines containing these words).

Colours and fonts are in `static/style.css`.

## How often it updates

The schedule asks for a run twice an hour. GitHub does not promise exact times: runs can be late or skipped, and people report delays of many hours on some new accounts. If that happens, a free cron service can start the workflow through GitHub's API, or you can run it on your own hosting (below).

## Run it somewhere else

Any computer or web host with Python 3.9 or later works:

    pip install -r requirements.txt
    python build.py

The finished site is in `public/`. Put `python build.py` in a cron job and point your domain at that folder.

To look at it on your own computer: `python -m http.server -d public`, then open http://localhost:8000.

## Using other sites' news

The page shows a headline, at most a short excerpt, the outlet's name and a link. It also shows the article's photo, taken from the feed or from the picture the outlet sets for link previews. Photos load from the outlet's own server and are credited, but they still belong to the outlet or the rights holder, and crediting is not the same as permission. If an outlet objects, set `"photos": false` for it. The site does not copy articles. Keep it that way unless an outlet gives you permission, and read each outlet's terms before adding ads or a new feed.

Covers are the fallback. They are loaded from AniList's free API. Its terms allow non-commercial sites, and commercial ones earning under $150 a month; above that you need a licence from contact@anilist.co. The artwork belongs to the publishers, and AniList's terms do not grant rights to it, so remove a cover if an owner asks.

A cover is only shown when the title AniList returns matches the headline. News about a band, a company or a brand-new series often has no match and gets a plain tile. Misses are tried again after a day.

The fonts are Dela Gothic One and Zen Kaku Gothic New, under the SIL Open Font License (see `static/fonts`).
