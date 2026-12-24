"use strict";

// Bind only interface strings. Never walk or replace user text or form values.
const ui = (() => {
  const key = "video-edit-desk.language";
  let language = "ja";
  const bindings = new WeakMap();

  function pick(ja, en) {
    return language === "en" ? en : ja;
  }

  function apply(node) {
    const {ja, en, attr} = bindings.get(node);
    if (attr) node.setAttribute(attr, pick(ja, en));
    else node.textContent = pick(ja, en);
  }

  function bind(node, ja, en, attr = "") {
    bindings.set(node, {ja, en, attr});
    if (node.dataset) node.dataset.ui = "";
    apply(node);
    return node;
  }

  function span(ja, en) {
    return bind(document.createElement("span"), ja, en);
  }

  function select(value) {
    language = value === "en" ? "en" : "ja";
    document.documentElement.lang = language;
    document.getElementById("language").value = language;
    document.querySelectorAll("[data-ui]").forEach(apply);
  }

  function init() {
    for (const node of document.querySelectorAll("[data-en]")) {
      const attr = node.dataset.attr || "";
      bind(node, attr ? node.getAttribute(attr) : node.textContent, node.dataset.en, attr);
    }
    const menu = document.getElementById("language");
    let saved;
    try { saved = window.localStorage.getItem(key); } catch { /* storage disabled */ }
    select(saved);
    menu.onchange = () => {
      select(menu.value);
      try { window.localStorage.setItem(key, language); } catch { /* keep session choice */ }
    };
  }

  return {init, bind, span, pick};
})();
