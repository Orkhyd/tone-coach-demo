"use strict";

const packsCopy = {
  empty: "Phrase packs arrive with the Tower curriculum update.",
};

function packsInit() {
  els.packChips.addEventListener("click", packsOnChipClick);
  els.packChips.addEventListener("keydown", packsOnChipKeydown);
  els.listPacks.addEventListener("click", packsOnRowClick, true);
  onHook("curriculum", packsRender);
}

function packsSelected() {
  const packs = state.packs || [];
  if (!packs.length) return null;
  return packs.find((pack) => pack.id === state.prefs.packId) || packs[0];
}

function packsItems(pack) {
  if (!pack) return [];
  return (pack.item_ids || []).map((id) => state.byId.get(id)).filter(Boolean);
}

function packsTried(items) {
  return items.filter((item) => masteryEntry(item.id)).length;
}

function packsChipMarkup(pack, selected) {
  const items = packsItems(pack);
  const tried = packsTried(items);
  const label = `${pack.title}, ${tried} of ${items.length} tried`;
  return `<button class="chip pack-chip" type="button" role="radio" aria-checked="${selected}" tabindex="${selected ? 0 : -1}" data-pack-id="${escapeHtml(pack.id)}" aria-label="${escapeHtml(label)}">
    <span class="pack-chip-title">${escapeHtml(pack.title)}</span>
    <span class="pack-chip-count" aria-hidden="true">${tried}/${items.length}</span>
  </button>`;
}

function packsRowMarkup(item) {
  const entry = masteryEntry(item.id);
  const level = entry ? statusForScore(entry.ema) : "untried";
  const status = entry ? `running score ${entry.ema}, best ${entry.best}, ${entry.attempts} ${entry.attempts === 1 ? "take" : "takes"}` : "not tried yet";
  const written = hasSandhi(item) ? `<s>${escapeHtml(lexicalPinyin(item))}</s> → ` : "";
  const current = state.current === item && state.custom?.item !== item;
  const label = `${item.hanzi} ${spokenPinyin(item)}, ${item.english}. ${status}`;
  return `<li><button class="drill-row" type="button" data-item-id="${escapeHtml(item.id)}" data-current="${current}" aria-label="${escapeHtml(label)}">
    <span class="drill-row-han" lang="zh-Hans">${escapeHtml(item.hanzi)}</span>
    <span class="drill-row-text"><span class="drill-row-pinyin">${written}${escapeHtml(spokenPinyin(item))}</span><span class="drill-row-gloss">${escapeHtml(item.english)}</span></span>
    <span class="mastery-pill" data-mastery="${level}">${entry ? entry.ema : "—"}</span>
  </button></li>`;
}

function packsRender() {
  const packs = state.packs || [];
  if (!packs.length) {
    els.packChips.hidden = true;
    els.packChips.innerHTML = "";
    els.packDescription.hidden = false;
    els.packDescription.textContent = packsCopy.empty;
    els.listPacks.innerHTML = "";
    return;
  }
  const selected = packsSelected();
  const items = packsItems(selected);
  els.packChips.hidden = false;
  els.packChips.innerHTML = packs.map((pack) => packsChipMarkup(pack, pack === selected)).join("");
  els.packDescription.textContent = selected.description || "";
  els.packDescription.hidden = !selected.description;
  els.listPacks.setAttribute("aria-label", selected.title);
  els.listPacks.innerHTML = items.map(packsRowMarkup).join("");
}

function packsChoose(packId, { focus = false } = {}) {
  if (!packId || state.prefs.packId === packId) {
    if (focus) packsFocusSelected();
    return;
  }
  state.prefs.packId = packId;
  savePrefs();
  packsRender();
  if (focus) packsFocusSelected();
}

function packsFocusSelected() {
  const chip = els.packChips.querySelector("[aria-checked=\"true\"]");
  if (chip) chip.focus();
}

function packsOnChipClick(event) {
  const chip = event.target.closest("[data-pack-id]");
  if (!chip) return;
  packsChoose(chip.dataset.packId, { focus: true });
}

function packsOnChipKeydown(event) {
  const chips = Array.from(els.packChips.querySelectorAll("[data-pack-id]"));
  const index = chips.indexOf(event.target.closest("[data-pack-id]"));
  if (index < 0) return;
  const moves = { ArrowRight: index + 1, ArrowDown: index + 1, ArrowLeft: index - 1, ArrowUp: index - 1, Home: 0, End: chips.length - 1 };
  if (!(event.key in moves)) return;
  event.preventDefault();
  event.stopPropagation();
  const next = chips[(moves[event.key] + chips.length) % chips.length];
  packsChoose(next.dataset.packId, { focus: true });
}

function packsOnRowClick(event) {
  const button = event.target.closest("[data-item-id]");
  if (!button) return;
  const pack = packsSelected();
  const items = packsItems(pack);
  const item = state.byId.get(button.dataset.itemId);
  if (pack && item && items.includes(item)) setQueue(items, pack.title);
}
