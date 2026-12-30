// The large search box on Help home and on Fix a problem
// (app/help_theme/overrides/partials/lb-find.html). Results come up as the
// visitor types, from help-find.js. Enter opens the first of them if it is
// surely the right one, and the last result opens the theme's own search of
// every guide with the same words.
"use strict";

(() => {
  const form = document.querySelector("[data-lb-find]");
  const { LbFind } = window;
  if (!form || !LbFind) return;
  const input = form.querySelector("input");
  const list = form.querySelector(".lb-find__results");
  const status = form.querySelector(".lb-find__status");
  let shown;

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

  const show = (result, query) => {
    list.replaceChildren(...LbFind.items(result, form.dataset.lbBase));
    const words = query.length > 40 ? `${query.slice(0, 40).trim()}…` : query;
    const all = LbFind.element("button", "", `Search every guide for “${words}”`);
    all.type = "button";
    all.addEventListener("click", searchGuides);
    const last = LbFind.element("li");
    last.append(all);
    list.append(last);
    list.hidden = false;
    const { length } = result.found;
    status.textContent = [LbFind.note(result), length ? `${length} ${length === 1 ? "result" : "results"}` : ""]
      .filter(Boolean)
      .join(" ");
  };

  const update = async () => {
    const query = input.value.trim();
    shown = undefined;
    if (!/[a-z0-9]/i.test(query)) {
      list.hidden = true;
      status.textContent = "";
      return;
    }
    const index = await LbFind.load(form.dataset.lbIndex);
    // A slow first load must not show results for words since changed.
    if (input.value.trim() !== query) return;
    shown = LbFind.search(index, query);
    show(shown, query);
  };

  input.addEventListener("focus", () => LbFind.load(form.dataset.lbIndex), { once: true });
  input.addEventListener("input", update);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!input.value.trim()) return;
    const [first] = shown?.found ?? [];
    // An error code has one page.
    if (first?.y === "code" && !shown.unknownCode && list.querySelector("a")) list.querySelector("a").click();
    else searchGuides();
  });
  // Text the browser kept from an earlier visit.
  if (input.value) update();
})();
