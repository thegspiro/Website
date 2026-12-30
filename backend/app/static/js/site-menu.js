// Closes the site header's menus on Escape and on a click or a move of the
// keyboard focus elsewhere. The menus are <details>, so without this script
// they still open and close by their own button.
"use strict";

(() => {
  const menus = [...document.querySelectorAll(".site-header .nav-group, .site-header .nav-phone")];

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    for (const menu of menus) {
      if (!menu.open) continue;
      // Focus inside a panel that closes would be lost.
      if (menu.contains(document.activeElement)) menu.querySelector("summary").focus();
      menu.open = false;
    }
  });
  const closeOutside = (event) => {
    for (const menu of menus) {
      if (menu.open && !menu.contains(event.target)) menu.open = false;
    }
  };
  document.addEventListener("click", closeOutside);
  document.addEventListener("focusin", closeOutside);
})();
