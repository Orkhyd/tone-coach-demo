"use strict";

const shellConfig = {
  views: ["today", "drills", "talk", "progress", "practice"],
  labels: { today: "Today", drills: "Drills", talk: "Talk", progress: "Progress" },
  turnMs: 160,
  turnPx: 12,
  titles: { today: "today-title", drills: "drills-title", talk: "talk-title", progress: "progress-view-title" },
};

const shellState = { view: "today", origin: "today", pushed: false, scroll: {} };
const shellEls = { panels: [], links: [] };

function shellView() {
  return shellState.view;
}

function shellPracticeShown() {
  if (!document.body || !document.body.dataset) return true;
  return document.body.dataset.view === "practice";
}

function shellReducedMotion() {
  return Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
}

function shellHash() {
  const hash = window.location && typeof window.location.hash === "string" ? window.location.hash.slice(1) : "";
  return hash;
}

function shellRenderDate() {
  if (!shellEls.date) return;
  const now = new Date();
  const pad = (value) => String(value).padStart(2, "0");
  shellEls.date.textContent = now.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
  shellEls.date.setAttribute("datetime", `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`);
}

function shellLeavePractice() {
  if (typeof blindState === "object" && blindState.phase === "hidden") callModule("blindStop");
  if (callModule("shadowBusy")) callModule("shadowAbort");
  discardTake();
  stopAllAudio();
}

function shellSyncChrome(view) {
  const current = view === "practice" ? shellState.origin : view;
  shellEls.panels.forEach((panel) => {
    panel.hidden = panel.dataset.viewPanel !== view;
  });
  shellEls.links.forEach((link) => {
    if (link.dataset.nav === current) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
  if (shellEls.back) {
    const label = shellConfig.labels[shellState.origin] || "Today";
    shellEls.back.hidden = view !== "practice";
    shellEls.back.setAttribute("aria-label", `Back to ${label}`);
    if (shellEls.backLabel) shellEls.backLabel.textContent = label;
  }
}

function shellTurn(view, direction) {
  if (shellReducedMotion()) return;
  const panel = shellEls.panels.find((candidate) => candidate.dataset.viewPanel === view);
  if (!panel || !panel.children) return;
  Array.from(panel.children).forEach((child) => {
    if (typeof child.animate !== "function" || child.matches(".transport, .thumb-index, .visually-hidden")) return;
    child.animate(
      [{ opacity: 0, transform: `translateX(${direction * shellConfig.turnPx}px)` }, { opacity: 1, transform: "translateX(0)" }],
      { duration: shellConfig.turnMs, easing: "cubic-bezier(0.16, 1, 0.3, 1)" },
    );
  });
}

function shellWriteHistory(view, push) {
  const history = window.history;
  if (!history || typeof history.replaceState !== "function") return;
  const url = view === "today" ? `${window.location.pathname}${window.location.search}` : `#${view}`;
  if (push) {
    history.pushState({ shell: view }, "", url);
    shellState.pushed = true;
    return;
  }
  history.replaceState({ shell: view }, "", url);
}

function shellFocus(view) {
  const node = view === "practice" ? els.stage : document.getElementById(shellConfig.titles[view]);
  if (node && typeof node.focus === "function") node.focus({ preventScroll: true });
}

function shellScroll(top, smooth = false) {
  if (typeof window.scrollTo !== "function") return;
  window.scrollTo({ top, behavior: smooth && !shellReducedMotion() ? "smooth" : "auto" });
}

function shellShow(name, { push = false, fromHistory = false, focus = false, initial = false } = {}) {
  const view = shellConfig.views.includes(name) ? name : "today";
  const previous = shellState.view;
  if (view === previous && !initial) {
    if (view !== "practice" && !fromHistory) shellScroll(0, true);
    return;
  }
  if (previous === "practice" && view !== "practice") shellLeavePractice();
  if (view !== "practice") {
    shellState.origin = view;
    shellState.pushed = false;
  }
  if (typeof window.scrollY === "number") shellState.scroll[previous] = window.scrollY;
  shellState.view = view;
  if (document.body && document.body.dataset) document.body.dataset.view = view;
  shellSyncChrome(view);
  if (!fromHistory) shellWriteHistory(view, push && view === "practice");
  if (!initial) {
    const order = shellConfig.views;
    shellTurn(view, order.indexOf(view) >= order.indexOf(previous) ? 1 : -1);
    shellScroll(view === "practice" ? 0 : shellState.scroll[view] || 0);
  }
  if (focus || (view === "practice" && !initial)) shellFocus(view);
  emitHook("view", { name: view, previous });
}

function shellBack() {
  if (shellState.view !== "practice") return;
  if (shellState.pushed && window.history && typeof window.history.back === "function") {
    window.history.back();
    return;
  }
  shellShow(shellState.origin, { focus: true });
}

function shellOnPopState() {
  const hash = shellHash();
  if (hash && !shellConfig.views.includes(hash)) return;
  shellShow(hash || "today", { fromHistory: true, focus: shellState.view === "practice" });
}

function shellOnNavClick(event) {
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  shellShow(event.currentTarget.dataset.nav, { focus: true });
}

function shellOnBrandClick(event) {
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  shellShow("today", { focus: true });
}

function shellOnKeydown(event) {
  if (event.key !== "Escape" || event.defaultPrevented || shellState.view !== "practice") return;
  if (anyDialogOpen() || isTypingTarget(event.target)) return;
  if (take.session || take.pending) return;
  shellBack();
}

function shellInit() {
  shellEls.panels = Array.from(document.querySelectorAll("[data-view-panel]"));
  shellEls.links = Array.from(document.querySelectorAll("[data-nav]"));
  shellEls.back = document.getElementById("band-back");
  shellEls.backLabel = document.getElementById("band-back-label");
  shellEls.date = document.getElementById("band-date");
  shellEls.brand = document.querySelector(".brand");
  shellEls.links.forEach((link) => link.addEventListener("click", shellOnNavClick));
  if (shellEls.brand) shellEls.brand.addEventListener("click", shellOnBrandClick);
  if (shellEls.back) shellEls.back.addEventListener("click", shellBack);
  window.addEventListener("popstate", shellOnPopState);
  document.addEventListener("visibilitychange", shellRenderDate);
  document.addEventListener("keydown", shellOnKeydown);
  shellRenderDate();
  const hash = shellHash();
  const initial = shellConfig.views.includes(hash) && hash !== "practice" ? hash : "today";
  shellShow(initial, { initial: true });
}
