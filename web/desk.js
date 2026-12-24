"use strict";
const el = id => document.getElementById(id);
const player = el("player");
let plan, clips = [], active, dirty = false, busy = false, conflict = false;
let selected = 0;
let style, limits;
let originalOrder = [];
const undo = [];

async function api(path, body) {
  const res = await fetch("/api/" + path, body ? {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)
  } : {});
  // Do not round large integer identifiers in opaque v1 extensions on save.
  const data = JSON.parse(await res.text(), (key, value) => {
    if (Number.isInteger(value) && !Number.isSafeInteger(value)) {
      throw Error("正確に扱えない数値があるため、編集を中止しました。");
    }
    return value;
  });
  if (res.status === 409) {
    conflict = true;
    throw Error("版 " + data.rev + " が保存されています。入力を控えてから再読込してください。");
  }
  if (data.error === "missing_plan") throw Error("履歴に対応する編集データがありません。作業フォルダーを確認してください。");
  if (data.error === "unsupported") throw Error(data.message);
  if (data.error === "workspace_unavailable") {
    throw Error("作業フォルダーにアクセスできません。ドライブを再接続し、空き容量と保存先を確認して再試行してください。");
  }
  if (!res.ok) throw Error("処理できませんでした。作業フォルダーと入力内容を確認してください。");
  return data;
}

function report(message) {
  el("error").textContent = message;
  el("error").hidden = !message;
}

// Decimal half-frames such as 2.05 * 30 can land just below .5 in JS.
const frame = t => Math.round(t * 30 * (1 + Number.EPSILON));

function withinBudget() {
  const limit = limits?.[el("height").value];
  if (!plan || !limit) return false;
  let count = 0, frames = 0;
  for (const clip of Object.values(plan.clips)) {
    if (clip.skip) continue;
    for (const range of clip.ranges || []) {
      count++;
      frames += Math.max(0, frame(range.out) - frame(range.in));
    }
  }
  const over = count > limit.cuts || frames > limit.seconds * 30;
  el("budget").className = over ? "over" : "";
  const excess = [];
  if (count > limit.cuts) excess.push((count - limit.cuts) + "範囲");
  if (frames > limit.seconds * 30) excess.push((frames - limit.seconds * 30) + "コマ");
  el("budget").textContent = (over ? "上限超過 " + excess.join("・") + " · " : "") +
    `${count} / ${limit.cuts} 範囲 · ${(frames / 30).toFixed(2)} / ${limit.seconds} 秒 · 30 fps`;
  return !over && count > 0;
}

function controls() {
  el("state").textContent = plan ? "版 " + plan.rev + (dirty ? " ・ 未保存" : "") : "未読込";
  el("reload").disabled = busy;
  const position = clips.indexOf(active);
  el("earlier").disabled = busy || position <= 0;
  el("later").disabled = busy || !active || position === clips.length - 1;
  el("skip").disabled = busy || !active;
  el("skip").textContent = active && entries().skip ? "使用に戻す" : "除外";
  el("save").disabled = busy || !dirty || conflict;
  el("undo").disabled = busy || !undo.length;
  for (const id of ["setIn", "setOut", "removeRange"]) {
    el(id).disabled = busy || !active || !entries().ranges?.[selected];
  }
  el("height").disabled = busy || !plan;
  const unsupported = !!plan && !plainEdits();
  el("unsupported").hidden = !unsupported;
  el("preview").disabled = el("export").disabled =
    !withinBudget() || unsupported || busy || dirty || conflict || !plan?.rev;
  el("history").disabled = busy || dirty || !plan;
  el("restore").disabled = el("history").disabled || !el("history").value;
  el("addRange").disabled = el("addMark").disabled = busy || !active || !active.dur;
  el("editor").inert = el("clips").inert = el("pending").inert = busy;
}

async function run(task) {
  if (busy) return;
  busy = true;
  player.pause();
  el("result").textContent = "";
  report("");
  controls();
  try { await task(); }
  catch (err) { report(err.message); }
  finally { busy = false; controls(); }
}

function changed() {
  dirty = true;
  if (!conflict) report("");
  el("result").textContent = "";
  updateOrder();
  drawPending();
  controls();
  timeline();
}

function entries() {
  return plan.clips[active.name] || {};
}

function media(path) {
  return "/media/" + path.split("/").map(encodeURIComponent).join("/");
}

function selectClip(clip) {
  if (active !== clip) selected = 0;
  active = clip;
  player.pause();
  if (clip) {
    player.poster = media(clip.poster);
    player.src = media(clip.proxy);
  } else {
    player.removeAttribute("src");
    player.removeAttribute("poster");
    player.load();
  }
  el("name").textContent = clip ? clip.name : "素材なし";
  el("duration").textContent = clip ? clip.dur.toFixed(3) + " 秒" : "";
  Array.from(el("clips").children).forEach((button, i) =>
    button.setAttribute("aria-current", String(clip === clips[i])));
  renderEntries();
  controls();
}

function orderedClipsFor(plan, originalOrder) {
  const names = new Map(originalOrder.map(c => [c.name, c]));
  const ordered = [];
  if (!Array.isArray(plan.order ?? [])) throw Error("素材順が不正です。");
  for (const name of plan.order ?? []) {
    if (!names.has(name)) throw Error("素材順に重複または見つからない素材があります。");
    ordered.push(names.get(name));
    names.delete(name);
  }
  return ordered.concat([...names.values()]);
}

function updateOrder() {
  let n = 0;
  Array.from(el("clips").children).forEach((button, i) => {
    const clip = plan.clips[clips[i].name] || {};
    const tag = button.querySelector("small");
    tag.className = clip.skip || !clip.ranges?.length ? "unused" : "";
    tag.textContent = clip.skip ? "除外中" : !clip.ranges?.length ? "範囲なし" : "出力 " + (++n);
    button.setAttribute("aria-current", String(clips[i] === active));
  });
}

function drawClips() {
  clips = orderedClipsFor(plan, originalOrder);
  el("count").textContent = clips.length;
  el("clips").replaceChildren();
  for (const clip of clips) {
    const button = document.createElement("button");
    const img = document.createElement("img");
    img.alt = "";
    img.loading = "lazy";
    img.src = media(clip.poster);
    const name = document.createElement("span");
    name.append(document.createElement("small"), clip.name);
    button.append(img, name);
    button.onclick = () => selectClip(clip);
    el("clips").append(button);
  }
  if (!clips.includes(active)) selectClip(clips[0]);
  updateOrder();
  drawPending();
}

const fields = new WeakMap();
function drawPending() {
  const list = el("pending");
  list.replaceChildren();
  let count = 0;
  const names = new Set([...clips.map(c => c.name), ...Object.keys(plan.clips)]);
  for (const name of names) {
    const clip = plan.clips[name] || {};
    const source = clips.find(c => c.name === name);
    for (const mark of clip.marks || []) {
      if (mark.kind !== "字" || !mark.by) continue;
      count++;
      const button = document.createElement("button");
      const meta = document.createElement("small");
      meta.textContent = name + " ・ " + mark.t.toFixed(3) + " 秒" +
        (!source ? " ・ 素材なし" : clip.skip ? " ・ 除外中" : "");
      button.append(meta, mark.text);
      button.disabled = !source;
      button.onclick = () => {
        if (active !== source) selectClip(source);
        player.pause();
        player.currentTime = mark.t;
        fields.get(mark).focus();
      };
      list.append(button);
    }
  }
  el("pendingCount").textContent = count;
}

async function historyOptions() {
  el("history").replaceChildren(new Option("履歴", ""));
  const {revisions} = await api("history");
  revisions.forEach(n => el("history").add(new Option(n === 0 ? "初期状態" : "版 " + n, n)));
}

async function load() {
  const index = await api("index");
  const next = await api("plan");
  const items = orderedClipsFor(next, index.clips);
  plan = next;
  style = index.style;
  limits = index.limits;
  captionStyle();
  newItems.clear();
  undo.length = 0;
  selected = 0;
  originalOrder = index.clips;
  clips = items;
  dirty = conflict = false;
  drawClips();
  await historyOptions();
}

function captionStyle() {
  if (!style) return;
  const scale = player.clientHeight / 540;
  el("caption").style.fontSize = style.size * scale + "px";
  el("caption").style.bottom = style.bottom * scale + "px";
}
new ResizeObserver(captionStyle).observe(player);

function updateTime() {
  const t = player.currentTime;
  el("time").textContent = t.toFixed(3) + " 秒";
  const cursor = el("timeline").querySelector(".cursor");
  if (cursor) cursor.style.left = percent(t);
  const marks = active ? entries().marks || [] : [];
  const visible = marks.filter(m => m.kind === "字" && m.t <= t && t < m.t + 2)
    .sort((a, b) => a.t - b.t);
  el("caption").textContent = visible.length ? visible[visible.length - 1].text : "";
}

function percent(t) {
  return Math.min(100, 100 * t / (active.dur || 1)) + "%";
}

function timeline() {
  const track = el("timeline");
  track.replaceChildren();
  function line(cls, t, width) {
    const node = document.createElement("i");
    node.className = cls;
    node.style.left = percent(t);
    node.style.width = percent(Math.max(0, Math.min(width, active.dur - t)));
    track.append(node);
  }
  if (active) {
    for (const r of entries().ranges || []) line("range", r.in, r.out - r.in);
    for (const m of entries().marks || []) if (m.kind === "字") line("cue", m.t, 0);
    line("cursor", player.currentTime, 0);
  }
  updateTime();
}

function entry(item, subtitle, index) {
  const box = document.createElement("div");
  box.className = "entry";
  if (!subtitle) {
    const radio = document.createElement("input");
    radio.type = "radio";
    radio.name = "range";
    radio.checked = selected === index;
    radio.onchange = () => { selected = index; };
    const label = document.createElement("label");
    label.className = "pick";
    label.append(radio, "範囲 " + (index + 1));
    box.append(label);
    box.onfocusin = () => { selected = index; radio.checked = true; };
  }
  const row = document.createElement("div");
  row.className = "row";
  const badge = document.createElement("span");
  badge.className = "draft";
  if (item.by) badge.textContent = "確認待ち";
  if (subtitle && item.by) {
    badge.className = "draft review";
    const approve = document.createElement("button");
    approve.textContent = "承認";
    approve.onclick = () => {
      remember();
      delete item.by;
      badge.remove();
      changed();
    };
    badge.append(approve);
  }
  box.append(badge, row);
  function edit(key, value) {
    remember();
    item[key] = value;
    delete item.by;
    badge.remove();
    changed();
  }
  function number(key, title) {
    const label = document.createElement("label");
    const input = document.createElement("input");
    input.type = "number";
    input.step = "any";
    input.min = 0;
    input.max = active.dur;
    input.required = true;
    input.value = item[key] ?? "";
    input.oninput = () => edit(key, input.value === "" ? null : input.valueAsNumber);
    label.append(title, input);
    row.append(label);
  }
  if (subtitle) {
    number("t", "表示位置（秒）");
    const area = document.createElement("textarea");
    fields.set(item, area);
    area.setAttribute("aria-label", "字幕本文");
    area.value = item.text;
    area.oninput = () => edit("text", area.value);
    box.append(area);
  } else {
    number("in", "開始（秒）");
    number("out", "終了（秒）");
    const mute = document.createElement("input");
    mute.type = "checkbox";
    mute.checked = item.mute === true;
    mute.onchange = () => edit("mute", mute.checked);
    const label = document.createElement("label");
    label.className = "mute";
    label.append(mute, "消音");
    box.append(label);
  }
  const jump = document.createElement("button");
  jump.textContent = "頭出し";
  jump.onclick = () => { player.currentTime = (subtitle ? item.t : item.in) ?? 0; };
  row.append(jump);
  if (subtitle && !item.by) {
    const remove = document.createElement("button");
    remove.textContent = newItems.has(item.id) ? "取消" : "字幕を削除";
    const discard = () => {
      remember();
      const list = entries().marks;
      list.splice(list.indexOf(item), 1);
      changed();
      renderEntries();
    };
    remove.onclick = () => {
      if (newItems.has(item.id)) return discard();
      if (!plainEdits()) return report("他の編集指示からの参照を除外できないため削除できません。");
      ask(active.name + " ・ " + item.t + "秒「" + item.text + "」を削除しますか？", "削除する", discard);
    };
    row.append(remove);
  }
  return box;
}

const newItems = new Set();
function renderEntries() {
  const clip = active ? entries() : {};
  for (const key of ["ranges", "marks"]) {
    const panel = el(key);
    panel.replaceChildren();
    for (const [index, item] of (clip[key] || []).entries()) {
      if (key === "ranges" || item.kind === "字") panel.append(entry(item, key === "marks", index));
    }
    if (!panel.childElementCount) {
      const empty = document.createElement("p");
      empty.className = "empty";
      empty.textContent = key === "ranges" ? "範囲なし" : "字幕なし";
      panel.append(empty);
    }
  }
  timeline();
}

function add(subtitle) {
  remember();
  const clip = plan.clips[active.name] ??= {ranges: [], marks: [], skip: false};
  const t = Math.min(active.dur, Number(player.currentTime.toFixed(3)));
  const item = {id: crypto.randomUUID()};
  if (subtitle) {
    Object.assign(item, {t, kind: "字", text: ""});
    (clip.marks ??= []).push(item);
  } else {
    Object.assign(item, {in: t < active.dur ? t : 0, out: active.dur});
    (clip.ranges ??= []).push(item);
    selected = clip.ranges.length - 1;
  }
  newItems.add(item.id);
  changed();
  renderEntries();
  el(subtitle ? "marks" : "ranges").lastElementChild.querySelector(subtitle ? "textarea" : "input[type=radio]").focus();
}

async function save() {
  for (const clip of clips) {
    const {ranges = [], marks = []} = plan.clips[clip.name] || {};
    const valid = t => Number.isFinite(t) && t >= 0 && t <= clip.dur;
    if (ranges.some(r => !valid(r.in) || !valid(r.out) || r.in >= r.out)
        || marks.some(m => m.kind === "字" && (!valid(m.t) || !m.text.trim()))) {
      if (active !== clip) selectClip(clip);
      throw Error("素材の長さに合わせて開始・終了と字幕の位置、本文を確認してください。");
    }
  }
  const result = await api("plan", plan);
  plan.rev = result.rev;
  plan.saved_at = result.saved_at;
  dirty = false;
  undo.length = 0;
  newItems.clear();
  renderEntries();
  await historyOptions();
}

function remember() {
  undo.push({name: active.name, clip: structuredClone(plan.clips[active.name]),
             order: plan.order?.slice(), selected, dirty});
  if (undo.length > 50) undo.shift();
}

function undoEdit() {
  if (busy || !undo.length) return;
  const prev = undo.pop();
  if (prev.clip) plan.clips[prev.name] = prev.clip;
  else delete plan.clips[prev.name];
  if (prev.order) plan.order = prev.order;
  else delete plan.order;
  drawClips();
  if (active.name !== prev.name) selectClip(clips.find(c => c.name === prev.name));
  selected = prev.selected;
  dirty = prev.dirty;
  report("");
  renderEntries();
  drawPending();
  controls();
}

function adjust(key) {
  const r = entries().ranges[selected];
  const t = Math.min(active.dur, Number(player.currentTime.toFixed(3)));
  if (key === "in" ? t >= r.out : t <= r.in) {
    report("開始は終了より前に設定してください。");
    return;
  }
  remember();
  r[key] = t;
  delete r.by;
  report("");
  changed();
  renderEntries();
}

function plainEdits() {
  // Unknown extensions can also reference ranges; do not rewrite them.
  const allowed = (obj, keys) => Object.keys(obj).every(k => keys.includes(k));
  return allowed(plan, ["version","rev","saved_at","source_dir","note","order","clips","music","opts","hook"])
    && ["music", "hook"].every(k => !(k in plan) || (Array.isArray(plan[k]) && !plan[k].length))
    && (!("opts" in plan) || (plan.opts && plan.opts.constructor === Object && !Object.keys(plan.opts).length))
    && Object.values(plan.clips).every(c => allowed(c, ["note","skip","ranges","marks"])
      && (c.ranges || []).every(v => allowed(v, ["id","in","out","note","by","mute"]))
      && (c.marks || []).every(m => m.kind === "字" && allowed(m, ["id","kind","text","t","by"])));
}

function move(delta) {
  if (!plainEdits()) return report("参照を保護するため並べ替えできません。");
  const i = clips.indexOf(active);
  const order = clips.map(c => c.name);
  remember();
  [order[i], order[i+delta]] = [order[i+delta], order[i]];
  plan.order = order;
  drawClips();
  changed();
}

el("earlier").onclick = () => move(-1);
el("later").onclick = () => move(1);
el("skip").onclick = () => {
  if (!plainEdits()) return report("参照を保護するため使用状態を変更できません。");
  remember();
  const clip = plan.clips[active.name] ??= {ranges: [], marks: []};
  clip.skip = !clip.skip;
  changed();
};

function removeRange() {
  const {ranges, marks = []} = entries();
  const r = ranges[selected];
  if (!plainEdits()) return report("他の編集指示からの参照を除外できないため削除できません。");
  if (marks.some(m => r.in <= m.t && m.t < r.out &&
      !ranges.some(other => other !== r && other.in <= m.t && m.t < other.out))) {
    return report("字幕が範囲外になります。先に表示位置を変更してください。");
  }
  remember();
  ranges.splice(selected, 1);
  selected = Math.max(0, selected - 1);
  report("");
  changed();
  renderEntries();
}

el("setIn").onclick = () => adjust("in");
el("setOut").onclick = () => adjust("out");
el("removeRange").onclick = removeRange;
el("undo").onclick = undoEdit;
document.addEventListener("keydown", e => {
  if (busy || e.isComposing || e.repeat || el("screen").open || el("confirmAction").open || e.altKey ||
      e.target.closest("input:not([type=radio]),textarea,select,[contenteditable]")) return;
  const key = e.key.toLowerCase();
  if (e.metaKey || e.ctrlKey) {
    if (key === "z" && !e.shiftKey && undo.length) {
      e.preventDefault();
      undoEdit();
    }
  } else if ((key === "i" || key === "o") && !el("setIn").disabled) {
    e.preventDefault();
    adjust(key === "i" ? "in" : "out");
  }
});

let previewURL = "";
let leaving = false;
function releasePreview() {
  if (!previewURL) return;
  const url = previewURL;
  previewURL = "";
  const movie = el("movie");
  movie.pause();
  movie.removeAttribute("src");
  movie.load();
  // The server also expires previews after disconnects or failed delivery.
  fetch("/api/preview/close", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({url}), keepalive: true
  }).catch(() => {});
}

function jumpOptions() {
  const jump = el("jump");
  jump.replaceChildren(new Option("カットから再生", ""));
  let start = 0;
  for (const {name} of clips) {
    const clip = plan.clips[name];
    if (!clip || clip.skip) continue;
    for (const range of clip.ranges || []) {
      jump.add(new Option(`カット ${jump.length} · ${(start / 30).toFixed(2)} 秒`, start));
      start += frame(range.out) - frame(range.in);
    }
  }
}

let generation = null;
function progressText({stage, completed, total}) {
  if (stage === "sources") return `素材確認 ${completed}/${total}`;
  if (stage === "encode") return `描画 ${(completed / 30).toFixed(1)}/${(total / 30).toFixed(1)} 秒`;
  if (stage === "join") return "連結中";
  if (stage === "verify") return "最終確認中";
  return "準備中";
}

function watchProgress(task) {
  task.timer = window.setTimeout(async () => {
    if (generation !== task) return;
    try {
      const state = await api("render/progress", {job: task.job});
      if (generation === task && !task.stopping && state.status === "running") {
        el("result").textContent = task.label + "：生成中 · " + progressText(state);
      }
    } catch {
      // A missed update must not interrupt the render or override its final response.
    }
    if (generation === task) watchProgress(task);
  }, 1000);
}

el("stopRender").onclick = async () => {
  const task = generation;
  if (!task || task.stopping) return;
  task.stopping = true;
  el("stopRender").disabled = true;
  el("result").textContent = task.label + "：停止処理中…";
  if (!task.job) return;
  try {
    // Only the original request can confirm cleanup or a completed save.
    await api("render/cancel", {job: task.job});
  } catch {
    if (generation !== task) return;
    task.stopping = false;
    el("stopRender").disabled = false;
    el("result").textContent = task.label + "：停止を確認できません。生成結果を待っています。";
  }
};

async function build(final) {
  const operation = final ? "export" : "preview/open";
  const label = final ? "MP4出力" : "通し再生";
  const task = {label, stopping: false};
  generation = task;
  el("stopRender").hidden = false;
  el("stopRender").disabled = false;
  el("result").textContent = label + "：生成中…";
  let result;
  try {
    const {job} = await api("render/prepare", {operation});
    if (!job) throw Error("生成の準備に失敗しました。");
    task.job = job;
    if (!task.stopping) watchProgress(task);
    result = task.stopping
      ? await api("render/cancel", {job})
      : await api(operation, {rev: plan.rev, height: Number(el("height").value), job});
  } finally {
    generation = null;
    if (task.timer !== undefined) window.clearTimeout(task.timer);
    el("stopRender").hidden = true;
    el("result").textContent = "";
  }
  if (result.status === "cancelled") {
    el("result").textContent = label + "：停止完了。同じ版で再試行できます。";
    return;
  }
  if (final) {
    el("result").textContent = "MP4出力：保存済み ・ 保存先: " + result.file;
    return;
  }
  if (result.rev !== plan.rev || result.height !== Number(el("height").value) ||
      !/^\/preview\/[0-9a-f]{32}\/\d+\/(540|1080)\.mp4$/.test(result.url)) {
    throw Error("通し再生の版・解像度を確認できませんでした。");
  }
  previewURL = result.url;
  if (leaving) return releasePreview();
  try {
    jumpOptions();
    const movie = el("movie");
    movie.src = previewURL;
    el("screen").showModal();
    el("result").textContent = "通し再生：生成完了";
    movie.play().catch(() => {});
  } catch (err) {
    releasePreview();
    throw err;
  }
}
el("jump").onchange = e => {
  if (!previewURL || e.target.value === "") return;
  const movie = el("movie");
  movie.currentTime = Number(e.target.value) / 30;
  movie.play().catch(() => {});
  e.target.selectedIndex = 0;
};
el("movie").onerror = () => {
  if (!previewURL) return;
  el("screen").close();
  report("通し再生が中断されました。もう一度生成してください。");
};
el("screen").onclose = releasePreview;
window.addEventListener("pagehide", () => {
  leaving = true;
  if (el("screen").open) el("screen").close();
  releasePreview();
});
window.addEventListener("pageshow", () => { leaving = false; });
el("close").onclick = () => el("screen").close();
el("height").onchange = () => {
  el("result").textContent = "";
  if (!conflict) report("");
  controls();
};
el("preview").onclick = () => run(() => build(false));
el("export").onclick = () => run(() => build(true));
el("addRange").onclick = () => add(false);
el("addMark").onclick = () => add(true);
el("save").onclick = () => run(save);
el("reload").onclick = () => {
  if (!dirty || confirm("未保存の編集を破棄して再読込しますか？")) run(load);
};
el("history").onchange = controls;
function ask(question, label, accept) {
  const dialog = el("confirmAction");
  el("question").textContent = question;
  el("cancel").onclick = () => dialog.close();
  el("accept").textContent = label;
  el("accept").onclick = () => { dialog.close(); accept(); };
  dialog.showModal();
}
el("restore").onclick = () => {
  const label = el("history").selectedOptions[0].textContent;
  ask(label + " を新しい版として復元しますか？", "復元する", () => run(async () => {
    await api("restore", {rev: plan.rev, target: Number(el("history").value)});
    await load();
  }));
};
player.ontimeupdate = updateTime;
player.onerror = () => { if (active) report("プレビューを読み込めませんでした。"); };
window.addEventListener("beforeunload", e => {
  if (dirty) { e.preventDefault(); e.returnValue = ""; }
});
run(load);
