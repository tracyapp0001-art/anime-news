(() => {
  const body = document.body;
  const stories = [...document.querySelectorAll(".story")];
  const days = groupByLocalDay();
  const buttons = [...document.querySelectorAll("[data-topic]")];
  const search = document.getElementById("search");
  const updated = Number(body.dataset.updated);

  // The page is built with one time zone's days. Regroup them by the visitor's.
  function groupByLocalDay() {
    const sections = [];
    let current = "";
    const before = document.getElementById("nothing");
    const old = document.querySelectorAll(".day");
    for (const story of stories) {
      const date = new Date(story.dataset.time * 1000);
      if (date.toDateString() !== current) {
        current = date.toDateString();
        const section = document.createElement("section");
        section.className = `day in-top stock-${sections.length % 4}`;
        section.innerHTML = '<div class="wrap"><h2></h2><ol class="stories"></ol></div>';
        section.querySelector("h2").textContent =
          `${date.toLocaleString("en", { weekday: "long" })} ${date.getDate()} ${date.toLocaleString("en", { month: "long" })}`;
        before.before(section);
        sections.push(section);
      }
      const section = sections.at(-1);
      if (!story.classList.contains("in-top")) section.classList.remove("in-top");
      section.querySelector("ol").append(story);
    }
    old.forEach((section) => section.remove());
    return sections;
  }

  // Times: "3 hours ago" for the last day, otherwise the visitor's local time.
  function showTimes() {
    const relative = new Intl.RelativeTimeFormat("en", { numeric: "always" });
    for (const el of document.querySelectorAll("time")) {
      const date = new Date(el.dateTime);
      const minutes = Math.max(0, Math.round((Date.now() - date) / 60000));
      el.title = date.toLocaleString();
      if (minutes < 1) el.textContent = "just now";
      else if (minutes < 60) el.textContent = relative.format(-minutes, "minute");
      else if (minutes < 1440) el.textContent = relative.format(-Math.round(minutes / 60), "hour");
      else if (el.closest(".story")) el.textContent = date.toLocaleTimeString("en", { hour: "numeric", minute: "2-digit" });
      else el.textContent = date.toLocaleString("en", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
    }
  }

  // A photo that will not load gives way to the series cover, then to a plain tile.
  function drop(img) {
    const art = img.closest(".art");
    if (!art) return;
    const { cover, title } = img.dataset;
    if (!cover) return art.classList.add("no-image");
    delete img.dataset.cover;
    art.classList.add("is-cover");
    art.querySelector("figcaption").textContent = title;
    img.alt = `Cover of ${title}`;
    img.src = cover;
  }
  document.addEventListener("error", (e) => { if (e.target.tagName === "IMG") drop(e.target); }, true);
  for (const img of document.querySelectorAll(".art img")) if (img.complete && !img.naturalWidth && img.loading !== "lazy") drop(img);

  // Topic buttons and search. Accents are ignored, so "fhana" finds "fhána".
  const plain = (text) => text.toLowerCase().normalize("NFKD").replace(/\p{M}/gu, "");
  const texts = new Map(stories.map((s) => [s, plain(s.dataset.text)]));
  let topic = "";
  function filter() {
    const words = plain(search.value).split(/\s+/).filter(Boolean);
    const filtering = Boolean(topic || words.length);
    body.classList.toggle("filtering", filtering);
    let found = 0;
    for (const story of stories) {
      const match = (!topic || story.dataset.topics.split(" ").includes(topic)) &&
        words.every((word) => texts.get(story).includes(word));
      story.hidden = !match;
      if (match) found++;
    }
    for (const day of days) day.hidden = !day.querySelector(".story:not([hidden])");
    const line = document.querySelector(".seen");
    if (line) line.hidden = filtering;
    document.getElementById("nothing").hidden = found > 0 || !stories.length;
  }
  for (const button of buttons) {
    button.addEventListener("click", () => {
      topic = button.dataset.topic;
      buttons.forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
      filter();
      if (scrollY > document.getElementById("news").offsetTop) document.getElementById("news").scrollIntoView();
    });
  }
  search.addEventListener("input", filter);

  // A line between what is new and what was there on the last visit.
  try {
    const last = Number(localStorage.getItem("last-visit"));
    const shown = stories.filter((s) => !s.classList.contains("in-top"));
    const firstOld = shown.findIndex((s) => Number(s.dataset.time) <= last);
    if (last && firstOld > 0) {
      const line = document.createElement("li");
      line.className = "seen";
      line.textContent = "You were up to date from here down";
      shown[firstOld].before(line);
    }
    localStorage.setItem("last-visit", String(updated));
  } catch { /* storage is blocked: the page works without the line */ }

  // Offer newer stories to someone who left the page open.
  async function check() {
    if (document.hidden) return;
    try {
      const response = await fetch("updated.json", { cache: "no-store" });
      if ((await response.json()).updated > updated) document.getElementById("fresh").hidden = false;
    } catch { /* offline: try again later */ }
  }
  document.getElementById("fresh").addEventListener("click", () => location.reload());
  document.addEventListener("visibilitychange", check);
  setInterval(() => { showTimes(); check(); }, 5 * 60 * 1000);

  showTimes();
  filter();
})();
