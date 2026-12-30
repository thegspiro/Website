// The guides' search index is many megabytes, and the help pages' theme asks
// for it on every page, long before anyone searches. This holds that one
// request until the search opens; the theme then builds its index and answers
// with whatever has been typed by that time. It has to run before the theme's
// own script (app/help_theme/overrides/main.html).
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
