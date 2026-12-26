// The search box on the help home page (app/help_theme/overrides/home.html).
// It looks through the short list of tasks the help build writes
// (app/help_theme/tasks.py), so results come up as the visitor types without
// loading the full guides' search index, which is many megabytes. Enter, or
// the last result, opens the theme's own search with the same words.
"use strict";

(() => {
  const form = document.querySelector("[data-lb-find]");
  if (!form) return;
  const input = form.querySelector("input");
  const list = form.querySelector(".lb-find__results");
  const status = form.querySelector(".lb-find__status");
  const MAX_RESULTS = 6;
  const SMALL_WORDS = new Set(
    "a an and at can do does for from how i in is it my of on or the to up we what with you your".split(" "),
  );

  // "swapping", "swaps" and "swap" all find each other.
  const stem = (word) => {
    if (word.length < 4) return word;
    const cut = word.replace(/(ings?|ed|es|s|e)$/, "");
    const base = cut.length > 2 ? cut : word;
    return base.length > 3 ? base.replace(/([bdgmnprt])\1$/, "$1") : base;
  };
  const wordsOf = (text) => text.toLowerCase().replace(/['’]/g, "").match(/[a-z0-9]+/g) || [];

  let tasks;
  const load = () => {
    tasks ??= fetch(form.dataset.lbIndex)
      .then((response) => (response.ok ? response.json() : Promise.reject(new Error(response.status))))
      .then((found) =>
        found.map((task) => ({
          ...task,
          title: wordsOf(task.t).map(stem),
          other: wordsOf(`${task.a} ${task.k}`).map(stem),
        })),
      )
      .catch(() => []); // The full search below still works.
    return tasks;
  };

  const points = (task, term) => {
    if (task.title.includes(term)) return 10;
    if (task.title.some((word) => word.startsWith(term))) return 7;
    if (task.other.includes(term)) return 2;
    return term.length > 2 && task.other.some((word) => word.startsWith(term)) ? 1 : 0;
  };

  // Tasks that match every word, best first, or if there are none, those that
  // match any. Words in a title, common tasks and short titles come first.
  const search = (known, terms) => {
    const scored = known.map((task) => {
      const each = terms.map((term) => points(task, term));
      const total = each.reduce((sum, value) => sum + value, 0);
      return { task, all: each.every(Boolean), total, rank: total + (task.c ? 3 : 0) - task.title.length / 10 };
    });
    const every = scored.filter((entry) => entry.all);
    return (every.length ? every : scored.filter((entry) => entry.total >= 7))
      .sort((a, b) => b.rank - a.rank)
      .slice(0, MAX_RESULTS)
      .map((entry) => entry.task);
  };

  const element = (name, className, text) => {
    const node = document.createElement(name);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  };

  const searchGuides = () => {
    const toggle = document.getElementById("__search");
    const query = document.querySelector(".md-search__input");
    if (!toggle || !query) return;
    toggle.checked = true;
    toggle.dispatchEvent(new Event("change"));
    query.focus();
    query.value = input.value;
    query.dispatchEvent(new Event("keyup", { bubbles: true }));
  };

  const show = (found, query) => {
    list.replaceChildren(
      ...found.map((task) => {
        const link = element("a");
        link.href = `${form.dataset.lbBase.replace(/\/?$/, "/")}${task.u}`;
        link.append(element("strong", "", task.t));
        const steps = task.s ? `, ${task.s} steps` : "";
        link.append(element("small", "", `${task.a}${steps}`));
        if (task.v) link.append(element("span", "lb-find__video", "Video"));
        const item = element("li");
        item.append(link);
        return item;
      }),
    );
    const all = element("button", "", `Search every guide for “${query}”`);
    all.type = "button";
    all.addEventListener("click", searchGuides);
    const last = element("li");
    last.append(all);
    list.append(last);
    list.hidden = false;
    status.textContent = found.length
      ? `${found.length} ${found.length === 1 ? "task" : "tasks"} found`
      : "No task matches. Try fewer words, or search every guide.";
  };

  const update = async () => {
    const query = input.value.trim();
    const words = wordsOf(query);
    const useful = words.filter((word) => !SMALL_WORDS.has(word));
    const terms = (useful.length ? useful : words).map(stem);
    if (!terms.length) {
      list.hidden = true;
      status.textContent = "";
      return;
    }
    const known = await load();
    // A slow first load must not show results for words since changed.
    if (input.value.trim() !== query) return;
    show(search(known, terms), query);
  };

  input.addEventListener("focus", load, { once: true });
  input.addEventListener("input", update);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (input.value.trim()) searchGuides();
  });
  // Text the browser kept from an earlier visit.
  if (input.value) update();
})();
