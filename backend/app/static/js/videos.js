// The home page's videos: the row of short ones and the overview. Pressing a
// cover puts YouTube's player in its place; until then nothing is asked of
// YouTube. One video plays at a time, and moving along the row stops it.
// Without this script the covers are plain links to YouTube and the row still
// scrolls.
"use strict";

(() => {
  let playing = null; // { button, frame }

  function stop() {
    if (!playing) return;
    const { button, frame } = playing;
    playing = null;
    const hadFocus = document.activeElement === frame;
    frame.remove();
    button.hidden = false;
    if (hadFocus) button.focus({ preventScroll: true });
  }

  function play(button) {
    stop();
    const frame = document.createElement("iframe");
    frame.title = `Video: ${button.dataset.title}`;
    frame.allow = "autoplay; fullscreen; encrypted-media; picture-in-picture";
    frame.referrerPolicy = "strict-origin-when-cross-origin"; // YouTube needs one
    frame.src = `https://www.youtube-nocookie.com/embed/${button.dataset.video}?autoplay=1&playsinline=1&rel=0`;
    button.after(frame);
    button.hidden = true;
    frame.focus({ preventScroll: true });
    playing = { button, frame };
  }

  // The links become buttons, since they no longer lead anywhere.
  for (const link of document.querySelectorAll(".video-play")) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = link.className;
    Object.assign(button.dataset, link.dataset);
    button.append(...link.childNodes);
    button.addEventListener("click", () => play(button));
    link.replaceWith(button);
  }

  const list = document.querySelector(".shorts-list");
  if (!list) return;
  const calm = window.matchMedia("(prefers-reduced-motion: reduce)");

  // A swipe that takes the playing video more than half out of the row stops
  // it. Scrolling down the page doesn't.
  const watcher = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        const left = entry.intersectionRatio < 0.5 && !document.fullscreenElement;
        if (left && playing && entry.target.contains(playing.frame)) stop();
      }
    },
    { root: list, threshold: 0.5 },
  );
  for (const item of list.children) watcher.observe(item.querySelector(".short-frame"));

  const arrows = document.querySelector(".shorts-arrows");
  const back = arrows.querySelector(".shorts-back");
  const next = arrows.querySelector(".shorts-next");

  function update() {
    const end = list.scrollWidth - list.clientWidth;
    arrows.hidden = end < 2;
    // Not `disabled`: that would drop the keyboard focus at the last video.
    back.setAttribute("aria-disabled", String(list.scrollLeft < 2));
    next.setAttribute("aria-disabled", String(list.scrollLeft > end - 2));
  }

  function move(direction) {
    if ((direction < 0 ? back : next).getAttribute("aria-disabled") === "true") return;
    stop();
    // As many whole cards as fit. The row's padding is not room for a card.
    const [first, second] = list.children;
    const step = second.offsetLeft - first.offsetLeft;
    const gap = step - first.offsetWidth;
    const style = getComputedStyle(list);
    const room = list.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    const count = Math.max(1, Math.floor((room + gap + 2) / step));
    list.scrollBy({ left: direction * count * step, behavior: calm.matches ? "auto" : "smooth" });
  }

  back.addEventListener("click", () => move(-1));
  next.addEventListener("click", () => move(1));
  list.addEventListener("scroll", update, { passive: true });
  new ResizeObserver(update).observe(list);
  update();
})();
