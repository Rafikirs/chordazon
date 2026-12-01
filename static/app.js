// Chordazón page: song search, audio upload, job tracking, result display.
"use strict";

const $ = (id) => document.getElementById(id);

const views = {
  form: $("view-form"),
  waiting: $("view-waiting"),
  result: $("view-result"),
  error: $("view-error"),
};

const state = {
  track: null,        // chosen song: { id, title, artist, album, duration }
  file: null,         // chosen audio file
  youtubeUrl: "",     // pasted YouTube link (used instead of a file)
  suggestions: [],
  active: -1,         // suggestion row highlighted with the keyboard
  timer: null,        // pause before querying the server
  requestId: 0,       // number of the latest search (to ignore late answers)
  polling: null,
  result: null,       // last displayed result: { id, data }
};

const PAGE_TITLES = {
  form: "Chordazón · find the chords of your favorite songs",
  waiting: "Analyzing… · Chordazón",
  result: "Chordazón · your chords",
  error: "Chordazón · error",
};

function showView(name) {
  for (const [key, element] of Object.entries(views)) element.hidden = key !== name;
  document.title = PAGE_TITLES[name];
  window.scrollTo({ top: 0 });
  const heading = views[name].querySelector("h1");    // for screen readers: put the focus on the heading
  if (heading) { heading.tabIndex = -1; heading.focus({ preventScroll: true }); }
}

// ------------------------------------------------------------------
// Navigation: each screen has its own address, so the browser's back / forward work
//   #/                 the form
//   #/analyzing/<id>   the running job
//   #/result/<id>      the chord sheet (kept 1 hour on the server)
// ------------------------------------------------------------------
function navigate(address, { replace = false } = {}) {
  if (replace) {
    history.replaceState(null, "", address);
    showRoute();
  } else if (location.hash === address) {
    showRoute();
  } else {
    location.hash = address;                          // creates a history entry, then "hashchange" calls showRoute
  }
}

async function showRoute() {
  clearInterval(state.polling);                       // stop tracking a job if we left its screen
  const [, screen, id] = location.hash.match(/^#\/(analyzing|result)\/([0-9a-f]+)$/) || [];
  if (!screen) {
    showView("form");
    updateButton();
    return;
  }
  if (screen === "result" && state.result && state.result.id === id) {
    drawResult(id, state.result.data);                // already in memory: show immediately
    return;
  }
  // Ask the server: the result or the job may have changed in the meantime
  showView("waiting");
  setText($("waiting-message"), "Loading…");
  setText($("waiting-time"), "");
  try {
    const response = await fetch(`/api/jobs/${id}`);
    if (location.hash !== `#/${screen}/${id}`) return;            // the user has already gone elsewhere
    if (!response.ok) throw new Error("This chord sheet is no longer available (they are kept for 1 hour). Please generate it again.");
    const job = await response.json();
    if (job.state === "done") {
      state.result = { id, data: job.result };
      if (screen === "analyzing") navigate(`#/result/${id}`, { replace: true });
      else drawResult(id, job.result);
    } else if (job.state === "error") {
      showError(job.error);
    } else {
      if (screen === "result") history.replaceState(null, "", `#/analyzing/${id}`);
      track(id);
    }
  } catch (error) {
    if (location.hash === `#/${screen}/${id}`) showError(error.message);
  }
}

window.addEventListener("hashchange", showRoute);

function formatDuration(seconds) {
  const m = Math.floor(seconds / 60), s = Math.floor(seconds % 60);
  return `${m}:${String(s).padStart(2, "0")}`;
}

function setText(element, text) { element.textContent = text; }

// ------------------------------------------------------------------
// Search with suggestions
// ------------------------------------------------------------------
const searchInput = $("q"), suggestionList = $("suggestions");

function closeSuggestions() {
  suggestionList.hidden = true;
  suggestionList.replaceChildren();
  searchInput.setAttribute("aria-expanded", "false");
  searchInput.removeAttribute("aria-activedescendant");
  state.suggestions = [];
  state.active = -1;
}

function showSuggestions() {
  suggestionList.replaceChildren();
  state.suggestions.forEach((s, i) => {
    const li = document.createElement("li");
    li.id = `sug-${i}`;
    li.setAttribute("role", "option");
    li.setAttribute("aria-selected", "false");
    const title = document.createElement("span"); title.className = "title"; title.textContent = s.title;
    const artist = document.createElement("span"); artist.className = "artist"; artist.textContent = s.artist;
    const duration = document.createElement("span"); duration.className = "duration"; duration.textContent = s.duration ? formatDuration(s.duration) : "";
    li.append(title, artist, duration);
    li.addEventListener("mousedown", (e) => { e.preventDefault(); choose(i); });   // before the focus is lost
    suggestionList.append(li);
  });
  suggestionList.hidden = state.suggestions.length === 0;
  searchInput.setAttribute("aria-expanded", String(!suggestionList.hidden));
  state.active = -1;
}

function highlight(i) {
  const rows = suggestionList.children;
  for (const li of rows) li.setAttribute("aria-selected", "false");
  state.active = i;
  if (i >= 0 && rows[i]) {
    rows[i].setAttribute("aria-selected", "true");
    rows[i].scrollIntoView({ block: "nearest" });
    searchInput.setAttribute("aria-activedescendant", rows[i].id);
  } else {
    searchInput.removeAttribute("aria-activedescendant");
  }
}

async function search(text) {
  const requestId = ++state.requestId;
  $("spinner").hidden = false;
  setText($("search-message"), "");
  $("search-message").hidden = true;
  try {
    const response = await fetch(`/api/search?q=${encodeURIComponent(text)}`);
    if (requestId !== state.requestId) return;                 // a more recent search was started
    if (!response.ok) {
      const detail = (await response.json().catch(() => ({}))).detail;
      throw new Error(detail || "Search is not available right now.");
    }
    state.suggestions = await response.json();
    showSuggestions();
    if (state.suggestions.length === 0) {
      setText($("search-message"), "No song found with synced lyrics. Try another title or add the artist.");
      $("search-message").hidden = false;
    }
  } catch (error) {
    if (requestId !== state.requestId) return;
    closeSuggestions();
    setText($("search-message"), error.message);
    $("search-message").hidden = false;
  } finally {
    if (requestId === state.requestId) $("spinner").hidden = true;
  }
}

searchInput.addEventListener("input", () => {
  clearTimeout(state.timer);
  const text = searchInput.value.trim();
  if (text.length < 2) {
    state.requestId++;
    $("spinner").hidden = true;
    $("search-message").hidden = true;
    closeSuggestions();
    return;
  }
  state.timer = setTimeout(() => search(text), 350);            // wait for a short pause in typing
});

searchInput.addEventListener("keydown", (e) => {
  const n = state.suggestions.length;
  if (e.key === "ArrowDown" && n) { e.preventDefault(); highlight((state.active + 1) % n); }
  else if (e.key === "ArrowUp" && n) { e.preventDefault(); highlight((state.active - 1 + n) % n); }
  else if (e.key === "Enter" && state.active >= 0) { e.preventDefault(); choose(state.active); }
  else if (e.key === "Escape") { closeSuggestions(); }
});

searchInput.addEventListener("blur", () => setTimeout(closeSuggestions, 120));
searchInput.addEventListener("focus", () => { if (state.suggestions.length) showSuggestions(); });

function choose(i) {
  state.track = state.suggestions[i];
  clearTimeout(state.timer);
  state.requestId++;
  closeSuggestions();
  setText($("chosen-title"), state.track.title);
  const details = [state.track.artist, state.track.album, state.track.duration ? formatDuration(state.track.duration) : ""].filter(Boolean);
  setText($("chosen-detail"), details.join(" · "));
  $("search").hidden = true;
  $("chosen").hidden = false;
  updateButton();
}

$("change").addEventListener("click", () => {
  state.track = null;
  $("chosen").hidden = true;
  $("search").hidden = false;
  searchInput.value = "";
  searchInput.focus();
  updateButton();
});

// ------------------------------------------------------------------
// Audio file drop zone
// ------------------------------------------------------------------
const dropzone = $("dropzone"), fileInput = $("file");
const EXTENSIONS = [".mp3", ".wav", ".m4a", ".ogg", ".flac"];
const MAX_SIZE = 30 * 1024 * 1024;

function showFormError(text) {
  setText($("form-error"), text || "");
  $("form-error").hidden = !text;
}

function takeFile(file) {
  showFormError("");
  if (!file) return;
  const name = file.name.toLowerCase();
  if (!EXTENSIONS.some((x) => name.endsWith(x))) {
    showFormError("Unsupported format: please use an mp3, wav, m4a, ogg or flac file.");
    return;
  }
  if (file.size > MAX_SIZE) {
    showFormError("File too large (30 MB maximum).");
    return;
  }
  state.file = file;
  clearYoutubeLink();
  dropzone.classList.add("filled");
  setText($("dropzone-text"), `${file.name} (${(file.size / 1048576).toFixed(1)} MB) · click to change`);
  updateButton();
}

fileInput.addEventListener("change", () => takeFile(fileInput.files[0]));
for (const eventName of ["dragenter", "dragover"]) {
  dropzone.addEventListener(eventName, (e) => { e.preventDefault(); dropzone.classList.add("hover"); });
}
for (const eventName of ["dragleave", "drop"]) {
  dropzone.addEventListener(eventName, (e) => { e.preventDefault(); dropzone.classList.remove("hover"); });
}
dropzone.addEventListener("drop", (e) => takeFile(e.dataTransfer.files[0]));

// ------------------------------------------------------------------
// YouTube link (used instead of an audio file)
// ------------------------------------------------------------------
const youtubeInput = $("youtube-url");
const YOUTUBE_PATTERN = /^https?:\/\/(www\.|m\.|music\.)?(youtube\.com|youtu\.be)\//i;

function clearYoutubeLink() {
  state.youtubeUrl = "";
  youtubeInput.value = "";
  youtubeInput.parentElement.classList.remove("filled");
}

function clearFile() {
  state.file = null;
  fileInput.value = "";
  dropzone.classList.remove("filled");
  resetDropzoneText();
}

youtubeInput.addEventListener("input", () => {
  showFormError("");
  const text = youtubeInput.value.trim();
  youtubeInput.parentElement.classList.toggle("filled", text !== "");
  if (text && state.file) clearFile();                 // a link replaces the file
  state.youtubeUrl = YOUTUBE_PATTERN.test(text) ? text : "";
  if (text && !state.youtubeUrl) showFormError("This does not look like a YouTube link.");
  updateButton();
});

function updateButton() {
  $("generate").disabled = !(state.track && (state.file || state.youtubeUrl));
}

// ------------------------------------------------------------------
// Starting the job and tracking it
// ------------------------------------------------------------------
const MESSAGES = {
  queued: "Your request is in the queue…",
  downloading: "Downloading the audio from YouTube…",
  analyzing: "Listening to the song and detecting the chords…",
  lyrics: "Fetching the lyrics…",
  pdf: "Laying out the PDF…",
};

$("generate").addEventListener("click", async () => {
  showFormError("");
  $("generate").disabled = true;
  const formData = new FormData();
  formData.append("track_id", state.track.id);
  if (state.file) formData.append("file", state.file);
  else formData.append("youtube_url", state.youtubeUrl);
  try {
    const response = await fetch("/api/jobs", { method: "POST", body: formData });
    if (!response.ok) {
      const detail = (await response.json().catch(() => ({}))).detail;
      throw new Error(detail || "Could not send your request.");
    }
    const { id } = await response.json();
    navigate(`#/analyzing/${id}`);
  } catch (error) {
    showFormError(error.message);
    updateButton();
  }
});

function track(id) {
  showView("waiting");
  setText($("waiting-message"), MESSAGES.queued);
  clearInterval(state.polling);
  const startTime = Date.now();
  const check = async () => {
    const seconds = Math.round((Date.now() - startTime) / 1000);
    setText($("waiting-time"), `${seconds} s elapsed · this usually takes less than a minute`);
    try {
      const response = await fetch(`/api/jobs/${id}`);
      if (!response.ok) throw new Error("The request has expired. Please try again.");
      const job = await response.json();
      if (location.hash !== `#/analyzing/${id}`) { clearInterval(state.polling); return; }   // we left this screen
      if (job.state === "done") {
        clearInterval(state.polling);
        state.result = { id, data: job.result };
        navigate(`#/result/${id}`, { replace: true });      // the analysis screen is replaced: "back" returns to the form
      }
      else if (job.state === "error") { clearInterval(state.polling); showError(job.error); }
      else {
        let message = MESSAGES[job.state] || "Processing…";
        if (job.state === "queued" && job.position > 1) message = `Queue: ${job.position - 1} request(s) ahead of yours…`;
        setText($("waiting-message"), message);
      }
    } catch (error) {
      clearInterval(state.polling);
      showError(error.message);
    }
  };
  state.polling = setInterval(check, 1500);
  check();
}

// ------------------------------------------------------------------
// Result and errors
// ------------------------------------------------------------------
function drawResult(id, r) {
  setText($("result-title"), r.title);
  setText($("result-artist"), r.artist);
  const pill = $("result-key");
  pill.hidden = !r.key;
  setText(pill, r.key || "");

  const warningZone = $("result-warnings");
  warningZone.replaceChildren();
  for (const text of r.warnings) {
    const p = document.createElement("p");
    p.className = "warning";
    p.textContent = text;
    warningZone.append(p);
  }

  const sheet = $("sheet");
  sheet.replaceChildren();
  for (const block of r.blocks) {
    if (block.chords) {
      const c = document.createElement("span"); c.className = "chord"; c.textContent = block.chords; sheet.append(c);
    }
    if (block.text || !block.chords) {
      const l = document.createElement("span"); l.className = "line"; l.textContent = block.text || " "; sheet.append(l);
    } else {
      sheet.lastChild.style.marginBottom = ".7em";
    }
  }
  $("download-pdf").href = `/api/jobs/${id}/pdf`;
  showView("result");
}

function showError(message) {
  setText($("error-message"), message || "Something went wrong.");
  showView("error");
}

function resetDropzoneText() {
  const dropzoneText = $("dropzone-text");
  dropzoneText.replaceChildren();
  const bold = document.createElement("b");
  bold.textContent = "Drop the audio file";
  dropzoneText.append(bold, " of the song (mp3) or click to choose it");
}

function startOver() {
  state.track = null;
  clearFile();
  clearYoutubeLink();
  $("chosen").hidden = true;
  $("search").hidden = false;
  searchInput.value = "";
  showFormError("");
  updateButton();
  navigate("#/");
  searchInput.focus();
}

$("new-song").addEventListener("click", startOver);
$("retry").addEventListener("click", () => navigate("#/"));

showRoute();      // on load (or refresh): show the screen matching the address
