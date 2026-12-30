// The guides' search index is many megabytes, and the help pages' theme asks
// for it on every page, long before anyone searches. This holds that one
// request until the search opens; the theme then builds its index and answers
// with whatever has been typed by that time. It has to run before the theme's
// own script (app/help_theme/overrides/main.html).
//
// Above the theme's own results it also lists the best matches help-find.js
// has: the theme looks for the words as typed, and this copes with error
// codes, pasted messages, everyday words and misspellings.
"use strict";

(() => {
  const toggle = document.getElementById("__search");
  if (!toggle) return;
  const INDEX = /\/search\/search_index\.json(?:[?#]|$)/;
  const { open, send } = XMLHttpRequest.prototype;
  const isIndex = new WeakSet();
  const held = new Map();
  let wanted = false;

  const release = () => {
    if (wanted || !toggle.checked) return;
    wanted = true;
    for (const [request, body] of held) send.call(request, body);
    held.clear();
  };
  // The theme opens search by clicking the toggle, from the search button, the
  // box itself, the keyboard or a "?q=" address, and each of those fires this.
  toggle.addEventListener("change", release);

  XMLHttpRequest.prototype.open = function (method, url, ...rest) {
    if (INDEX.test(String(url))) isIndex.add(this);
    return open.call(this, method, url, ...rest);
  };
  XMLHttpRequest.prototype.send = function (body) {
    release();
    if (wanted || !isIndex.has(this)) return send.call(this, body);
    held.set(this, body);
    return undefined;
  };
})();

(() => {
  const bar = document.querySelector("[data-lb-bar]");
  const query = document.querySelector(".md-search__input");
  const results = document.querySelector(".md-search-result");
  const { LbFind } = window;
  if (!bar || !query || !results || !LbFind) return;
  const best = LbFind.element("div", "lb-best");
  best.hidden = true;
  const title = LbFind.element("p", "lb-best__title", "Best matches");
  title.id = "lb-best-title";
  const list = LbFind.element("ul", "lb-find__results");
  list.setAttribute("aria-labelledby", title.id);
  best.append(title, list);
  results.before(best);

  const update = async () => {
    const text = query.value.trim();
    if (!/[a-z0-9]/i.test(text)) {
      best.hidden = true;
      return;
    }
    const index = await LbFind.load(bar.dataset.lbIndex);
    if (query.value.trim() !== text) return;
    const result = LbFind.search(index, text, 5);
    best.hidden = !result.found.length;
    list.replaceChildren(...LbFind.items(result, bar.dataset.lbBase));
  };
  // help-tasks.js and the theme's "?q=" fill the box themselves, and say so
  // with "keyup" and "focus"; typing and the clear button send the others.
  for (const name of ["input", "keyup", "focus"]) query.addEventListener(name, update);
  query.form?.addEventListener("reset", () => setTimeout(update));
})();
