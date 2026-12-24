// Exercise the real shortcut handler without sending keystrokes to the OS.
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const vm = require("node:vm");
const { test } = require("node:test");

function editor() {
  const nodes = {};
  const events = {};
  const context = vm.createContext({
    document: {
      getElementById(id) { return nodes[id] ??= {}; },
      addEventListener(name, fn) { events[name] = fn; }
    },
    window: {addEventListener() {}, setTimeout, clearTimeout},
    ResizeObserver: class { observe() {} },
    structuredClone
  });
  const src = readFileSync(require.resolve("../web/desk.js"), "utf8");
  vm.runInContext(src.replace(/run\(load\);\s*$/, ""), context);
  const run = expr => vm.runInContext(expr, context);
  run(`
    active = {name:"clip", dur:5};
    plan = {clips:{clip:{ranges:[{in:0,out:4}],marks:[]}}};
    renderEntries = drawPending = timeline = updateOrder = () => {};
    originalOrder = clips = [active, {name:"other", dur:2}];
    drawClips = () => { clips = orderedClipsFor(plan, originalOrder); };
    controls();
  `);
  function press(key, type, extra = {}) {
    let consumed = false;
    const target = {closest(selector) {
      if (type === "radio") return !selector.includes("input:not([type=radio])");
      return selector.includes(type);
    }};
    events.keydown({key, target, preventDefault(){ consumed = true; }, ...extra});
    return consumed;
  }
  return {nodes, run, press};
}

test("stop while preparing never starts a render", async () => {
  const {nodes, run} = editor();
  run(`let requests = [];
       api = async path => {
         requests.push(path);
         return path === "render/prepare" ? {job:"first"} : {status:"cancelled"};
       }`);
  const preview = run("build(false)");
  nodes.stopRender.onclick();
  assert.match(nodes.result.textContent, /通し再生：停止処理中/);
  await preview;
  assert.equal(run("requests.join()"), "render/prepare,render/cancel");
  assert.match(nodes.result.textContent, /停止完了/);
  assert.equal(nodes.stopRender.hidden, true);
});

test("late cancellation cannot erase a confirmed save or affect the next run", async () => {
  const {nodes, run} = editor();
  run(`let saved, late, started;
       const rendering = new Promise(resolve => { started = resolve; });
       api = path => {
         if (path === "render/prepare") return {job:"a"};
         if (path === "render/cancel") return new Promise((_, reject) => { late = reject; });
         started();
         return new Promise(resolve => { saved = resolve; });
       }`);
  const first = run("build(true)");
  await run("rendering");
  const stop = nodes.stopRender.onclick();
  run("saved({file:'exports/rev-2.mp4'})");
  await first;
  assert.match(nodes.result.textContent, /保存済み.*rev-2.mp4/);
  run("api = async path => path === 'render/prepare' ? {job:'b'} : {status:'cancelled'}");
  const next = run("build(false)");
  run("late(Error('delayed failure'))");
  await stop;
  await next;
  assert.match(nodes.result.textContent, /通し再生：停止完了/);
  assert.equal(nodes.stopRender.hidden, true);
});

test("output budget excludes skipped clips and blocks either excess", () => {
  const {nodes, run} = editor();
  run(`limits = {540:{cuts:32,seconds:180},1080:{cuts:32,seconds:180}};
       el("height").value = "540"; plan.rev = 1;
       plan.clips.other = {skip:true, ranges:[{in:0,out:180}]}; controls()`);
  assert.match(nodes.budget.textContent, /1 \/ 32 範囲 · 4.00 \/ 180/);
  assert.equal(nodes.export.disabled, false);
  run("plan.clips.other.skip = false; controls()");
  assert.equal(nodes.preview.disabled, true);
  assert.match(nodes.budget.textContent, /上限超過/);
  run("plan.clips.other.ranges = Array(32).fill({in:0,out:0.1})");
  nodes.height.value = "1080";
  nodes.height.onchange();
  assert.equal(nodes.export.disabled, true);
  run("plan.clips.other.ranges.pop(); controls()");
  assert.equal(nodes.preview.disabled, false);
  assert.equal(run("dirty"), false);
  run("plan.clips.other.skip = true; entries().ranges = [{in:2.05,out:182.05}]; controls()");
  assert.equal(nodes.export.disabled, false);
  assert.match(nodes.budget.textContent, /180.00 \/ 180/);
  run("entries().ranges[0].out += 1 / 30; controls()");
  assert.equal(nodes.export.disabled, true);
  assert.match(nodes.budget.textContent, /1コマ/);
});

test("show long render progress without changing revision or unlocking controls", () => {
  const {run, nodes} = editor();
  run(`plan.rev = 5; busy = true; el("height").value = "540";
       limits = {540:{cuts:64, seconds:600}};
       entries().ranges = Array.from({length:64}, (_,i)=>({in:0,out:(i%4===3?282:281)/30}));
       controls()`);
  assert.equal(run('progressText({stage:"encode",completed:1125,total:18000})'), "描画 37.5/600.0 秒");
  assert.equal(nodes.export.disabled, true);
  assert.equal(run("plan.rev"), 5);
  run("busy = false; controls()");
  assert.equal(nodes.export.disabled, false);
  run("entries().ranges.push({in:0,out:1}); controls()");
  assert.match(nodes.budget.textContent, /1範囲/);
});

test("unsupported directions remain intact and visibly block rendering", () => {
  const {nodes, run} = editor();
  run(`plan.rev = 1; el("height").value = "540"; limits = {540:{cuts:64, seconds:600}};
       entries().marks = [{kind:"字", t:1, by:"ai", text:"Hi"}]; controls()`);
  assert.equal(nodes.unsupported.hidden, true);
  assert.equal(nodes.preview.disabled, false);
  run('entries().marks.push({kind:"注釈", t:0, by:"legacy"}); controls()');
  assert.equal(nodes.unsupported.hidden, false);
  assert.equal(nodes.preview.disabled, true);
  assert.equal(nodes.export.disabled, true);
  assert.equal(run('entries().marks[1].kind'), "注釈");
  assert.equal(run('entries().marks[1].by'), "legacy");
});

test("selected radio permits trimming and undo", () => {
  const {nodes, run, press} = editor();
  nodes.player.currentTime = 0.5;
  assert.ok(press("i", "radio"));
  nodes.player.currentTime = 2;
  assert.ok(press("O", "radio"));
  assert.equal(run("entries().ranges[0].in"), 0.5);
  assert.equal(run("entries().ranges[0].out"), 2);
  assert.ok(press("z", "radio", {metaKey:true}));
  assert.equal(run("entries().ranges[0].out"), 4);
  assert.ok(press("z", "radio", {ctrlKey:true}));
  assert.equal(run("dirty"), false);
});

test("do not intercept text, number input, IME or preview", () => {
  const {nodes, press} = editor();
  for (const type of ["input","textarea","select","contenteditable"]) {
    assert.equal(press("i", type), false);
    assert.equal(press("z", type, {metaKey:true}), false);
  }
  assert.equal(press("o", "radio", {isComposing:true}), false);
  nodes.screen.open = true;
  assert.equal(press("i", "radio"), false);
});

test("reject dangling subtitles and references, undo ordinary deletion", () => {
  const {run} = editor();
  run("entries().marks = [{kind:'字',t:1,text:'test'}]; removeRange()");
  assert.equal(run("entries().ranges.length"), 1);
  run("entries().marks = []; plan.music = [{from:{rid:'r'}}]; removeRange()");
  assert.equal(run("entries().ranges.length"), 1);
  run("delete plan.music; removeRange()");
  assert.equal(run("entries().ranges.length"), 0);
  run("undoEdit()");
  assert.equal(run("entries().ranges.length"), 1);
});

test("reorder and skip are reversible without dropping ranges", () => {
  const {nodes, run} = editor();
  run("move(1)");
  assert.equal(run("plan.order.join()"), "other,clip");
  nodes.skip.onclick();
  assert.equal(run("entries().skip"), true);
  run("undoEdit()");
  assert.equal(run("entries().skip"), undefined);
  assert.equal(run("plan.order.join()"), "other,clip");
  run("undoEdit()");
  assert.equal(run("plan.order"), undefined);
  assert.equal(run("entries().ranges.length"), 1);
  assert.equal(run("dirty"), false);
  run("plan.extra = {}; move(1)");
  nodes.skip.onclick();
  assert.equal(run("plan.order"), undefined);
  assert.equal(run("entries().skip"), undefined);
});
