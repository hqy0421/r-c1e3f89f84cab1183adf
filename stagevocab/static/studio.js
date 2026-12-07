import { showClassroom } from "./classroom.js";

const byId = (id) => document.getElementById(id);
const put = (id, content) => { byId(id).textContent = content; };
const state = { current: null, exercise: null, pending: false };
const correctionState = { groups: [] };

const METRIC_LABELS = {
  right_height: "右腕高度", left_height: "左腕高度",
  right_travel: "右腕横向位移", left_travel: "左腕横向位移",
  spread: "双腕平均间距", right_path: "右腕运动长度", left_path: "左腕运动长度",
};

async function api(path, data) {
  const options = data === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data),
  };
  const response = await fetch("/api" + path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}

function status(message, error = false) {
  put("status", message);
  byId("status").classList.toggle("error", error);
}

async function run(action) {
  if (state.pending) return;
  state.pending = true;
  try {
    await action();
  } catch (error) {
    status(error.message, true);
  } finally {
    state.pending = false;
  }
}

function node(tag, text) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  return el;
}

function button(text, action) {
  const el = node("button", text);
  el.type = "button";
  el.addEventListener("click", action);
  return el;
}

function fill(id, values, label, value) {
  byId(id).replaceChildren(...values.map((item) => {
    const option = node("option", label(item));
    option.value = value(item);
    return option;
  }));
}

const LINKS = [
  ["left_shoulder", "right_shoulder"], ["left_shoulder", "left_elbow"],
  ["right_shoulder", "right_elbow"], ["left_elbow", "left_wrist"],
  ["right_elbow", "right_wrist"], ["left_shoulder", "hip"], ["right_shoulder", "hip"],
];

class Player {
  constructor(container, label) {
    this.canvas = node("canvas");
    this.canvas.width = 640;
    this.canvas.height = 360;
    this.canvas.setAttribute("aria-label", label);
    this.play = button("播放", () => this.toggle());
    this.slider = node("input");
    this.slider.type = "range";
    this.slider.min = 0;
    this.slider.setAttribute("aria-label", label + "帧");
    this.slider.addEventListener("input", () => {
      this.pause();
      this.window = [0, this.frames.length];
      this.seek(Number(this.slider.value));
    });
    this.readout = node("output");
    this.controls = node("div");
    this.controls.className = "controls";
    this.controls.append(this.play, this.slider, this.readout);
    this.mount = byId(container);
    this.mount.hidden = true;
    this.mount.append(this.canvas, this.controls);
  }

  load(clip) {
    this.pause();
    this.frames = clip.frames;
    this.slider.max = this.frames.length - 1;
    this.window = [0, this.frames.length];
    const points = this.frames.flatMap((frame) => Object.values(frame.joints));
    const xs = points.map((p) => p[0]);
    const ys = points.map((p) => p[1]);
    const left = Math.min(...xs);
    const right = Math.max(...xs);
    const top = Math.min(...ys);
    const bottom = Math.max(...ys);
    const scale = Math.min(520 / Math.max(1, right - left), 270 / Math.max(1, bottom - top));
    this.project = ([x, y]) => [320 + (x - (left + right) / 2) * scale,
                               180 + (y - (top + bottom) / 2) * scale];
    this.mount.hidden = false;
    this.seek(0);
  }

  segment(start, stop) {
    this.pause();
    this.window = [start, stop];
    this.seek(start);
  }

  seek(index) {
    this.index = index;
    this.slider.value = index;
    const frame = this.frames[index];
    this.readout.textContent = (index + 1) + "/" + this.frames.length + " · " + frame.at + " ms";
    const context = this.canvas.getContext("2d");
    context.fillStyle = "#143239";
    context.fillRect(0, 0, 640, 360);
    context.lineWidth = 1;
    context.strokeStyle = "#2c4b50";
    for (let x = 40; x < 640; x += 40) {
      context.beginPath();
      context.moveTo(x, 0);
      context.lineTo(x, 360);
      context.stroke();
    }
    for (const [a, b] of LINKS) {
      context.beginPath();
      context.moveTo(...this.project(frame.joints[a]));
      context.lineTo(...this.project(frame.joints[b]));
      context.strokeStyle = b === "right_wrist" ? "#fbc994" : "#a0ddcd";
      context.lineWidth = 7;
      context.lineCap = "round";
      context.stroke();
    }
    for (const [name, point] of Object.entries(frame.joints)) {
      context.fillStyle = name === "right_wrist" ? "#fbc994" : "#d3fff0";
      context.beginPath();
      context.arc(...this.project(point), name.endsWith("wrist") ? 9 : 5, 0, Math.PI * 2);
      context.fill();
    }
  }

  pause() {
    clearTimeout(this.timer);
    this.timer = null;
    this.play.textContent = "播放";
  }

  toggle() {
    if (this.timer) return this.pause();
    if (this.index >= this.window[1] - 1) this.seek(this.window[0]);
    this.play.textContent = "暂停";
    this.tick();
  }

  tick() {
    const next = this.index + 1;
    if (next >= this.window[1]) return this.pause();
    const delay = this.frames[next].at - this.frames[this.index].at;
    this.timer = setTimeout(() => {
      this.seek(next);
      this.tick();
    }, delay);
  }
}

const source = new Player("source-player", "源片");
const reference = new Player("reference-player", "参考片");
const student = new Player("student-player", "练习片");

function sections(container, rows, player) {
  byId(container).replaceChildren(...rows.map(({ name, start, stop }) =>
    button(name + " · 帧 " + (start + 1) + "–" + stop, () => player.segment(start, stop))));
}

function displayRanking(current) {
  return current.correction?.hit && current.correction.adjusted_ranking
    ? current.correction.adjusted_ranking : current.ranking;
}

function candidateOptionLabel(row) {
  return row.word.label + " · " + row.distance + (row.corrected ? " · 纠偏调整" : "");
}

function readingRows(readings) {
  const dl = node("dl");
  dl.className = "joint-readings";
  for (const [metric, value] of Object.entries(readings ?? {})) {
    dl.append(node("dt", METRIC_LABELS[metric] ?? metric), node("dd", String(value)));
  }
  return dl;
}

function sourceButton(source) {
  return button(
    "出处 · " + source.role + " 确认 #" + source.review_id + "（" + source.word.label + "）",
    () => run(() => inspect(source.clip_id, "纠偏出处 #" + source.review_id + " · " + source.role)));
}

function renderCorrectionBanner() {
  const host = byId("correction-hit");
  host.replaceChildren();
  const correction = state.current?.correction;
  if (!correction) {
    host.hidden = true;
    return;
  }
  host.hidden = false;
  const reading = correction.reading;
  if (correction.hit) {
    const card = node("div");
    card.className = "corr-hit";
    card.append(node("h3", "纠偏命中：建议调整为「" + correction.promoted.label + "」"));
    card.append(node("p", reading.phase + " · " + reading.label +
      "：本片实际关节读数 " + reading.value + "，区别阈值 " + reading.cutoff +
      "；本片落在" + (correction.side === "miss"
        ? "错例侧（" + correction.policy.sources[0].word.label + "）"
        : "判对参考侧（" + correction.policy.sources[1].word.label + "）") + "。"));
    card.append(node("p", "该阶段实际关节读数（按肩宽归一）："), readingRows(reading.readings));
    const sources = node("div");
    sources.className = "source-links";
    sources.append(...correction.sources.map(sourceButton));
    card.append(sources);
    card.append(node("p", "原规则首选仍是「" +
      (state.current.ranking[0]?.word.label ?? "无建议") +
      "」；只有命中这条区别时才调整候选顺序，上方两个按钮即两条已确认出处。"));
    host.append(card);
  } else {
    const card = node("div");
    card.className = "corr-miss-zone";
    card.append(node("p", "纠偏区别「" + reading.phase + " · " + reading.label +
      "」仍启用，但本片读数 " + reading.value + " 未越过阈值 " + reading.cutoff +
      "（两条锚点读数 " + reading.miss_value + " / " + reading.reference_value +
      "），未命中该区别，按原规则判断。"));
    host.append(card);
  }
}

function reviewOption(review) {
  const option = node("option", "#" + review.id + " · " + review.outcome + " · " +
    review.word.label + (review.proposed ? "（原首选 " + review.proposed.label + "）" : "") +
    " · " + review.clip_id.slice(0, 8));
  option.value = String(review.id);
  return option;
}

function fillReviewSelect(select, reviews, emptyText) {
  select.replaceChildren();
  if (!reviews.length) {
    const empty = node("option", emptyText);
    empty.value = "";
    select.append(empty);
    return;
  }
  select.append(...reviews.map(reviewOption));
}

function syncEnableButton(distinctionSelect, enableButton) {
  const selected = distinctionSelect.selectedOptions[0];
  enableButton.disabled = !selected || selected.dataset.supported !== "true" ||
    !distinctionSelect.value.includes("|");
}

function buildPolicyBox(group) {
  const policy = group.policy;
  const distinction = policy.distinction;
  const box = node("div");
  box.className = "corr-policy";
  box.append(node("p", "当前纠偏区别：" + distinction.phase + " · " + distinction.label +
    " ｜ 阈值 " + distinction.cutoff +
    " ｜ 错例读数 " + distinction.miss_value +
    "（阈值" + (distinction.miss_side === "high" ? "高" : "低") + "侧）· 判对参考读数 " +
    distinction.reference_value + " ｜ 规则 #" + policy.id +
    (policy.enabled ? " · 生效中" : " · 已关闭")));
  const sources = node("div");
  sources.className = "source-links";
  sources.append(...policy.sources.map((source) => button(
    (source.role === "错例" ? "回看错例 #" : "回看判对参考 #") + source.review_id +
      " · " + source.word.label,
    () => run(() => inspect(source.clip_id,
      "纠偏出处 #" + source.review_id + " · " + source.role)))));
  box.append(sources);
  const actions = node("div");
  actions.className = "corr-actions";
  const toggle = button(policy.enabled ? "关闭纠偏" : "重新启用纠偏", () => run(async () => {
    const result = await api("/corrections/set-enabled",
      { group_id: group.id, enabled: !policy.enabled });
    status(result.policy.enabled ? "纠偏已重新启用" : "纠偏已关闭：新片恢复原规则判断");
    await loadCorrections();
    await refreshCurrentCorrection();
  }));
  toggle.className = policy.enabled ? "corr-toggle-off" : "primary";
  actions.append(toggle);
  box.append(actions);
  return box;
}

function buildGroupCard(group) {
  const card = node("article");
  card.className = "correction-card";
  card.dataset.group = group.id;

  const head = node("header");
  head.className = "correction-head";
  head.append(node("h3", group.label + " · " + group.words.map((word) => word.label).join(" ↔ ")));
  const badge = node("span");
  badge.className = "badge " + (group.policy
    ? group.policy.enabled ? "badge-on" : "badge-off" : "badge-none");
  badge.textContent = group.policy
    ? group.policy.enabled ? "纠偏已启用" : "纠偏已关闭" : "未启用";
  head.append(badge);
  card.append(head);
  card.append(node("p", "组内已确认 " + group.reviews.length + " 条：可作错例出处 " +
    group.misses.length + " 条、判对参考 " + group.correct_references.length +
    " 条。启用时两条出处的实际读数必须分开所选区别。"));

  if (group.policy) card.append(buildPolicyBox(group));

  const setup = node("div");
  setup.className = "correction-setup";
  const missLabel = node("label", "错例出处（原规则误判）");
  const missSelect = node("select");
  missSelect.className = "corr-miss";
  fillReviewSelect(missSelect, group.misses, "暂无错例确认：先按试片流程确认一条错例");
  missLabel.append(missSelect);

  const refLabel = node("label", "判对参考（原规则判对）");
  const refSelect = node("select");
  refSelect.className = "corr-ref";
  fillReviewSelect(refSelect, group.correct_references, "暂无判对确认：先确认一条判对的片子");
  refLabel.append(refSelect);

  const distinctionLabel = node("label", "选定动作区别");
  const distinctionSelect = node("select");
  distinctionSelect.className = "corr-distinction";
  const placeholder = node("option", "先分析两条出处的实际读数");
  placeholder.value = "";
  distinctionSelect.append(placeholder);
  distinctionLabel.append(distinctionSelect);

  const message = node("p");
  message.className = "corr-msg";

  const previewButton = button("分析动作区别", () => run(async () => {
    if (!missSelect.value || !refSelect.value) {
      throw new Error("请先各选一条错例和判对参考");
    }
    const preview = await api("/corrections/preview", {
      miss_review_id: Number(missSelect.value),
      reference_review_id: Number(refSelect.value),
    });
    distinctionSelect.replaceChildren();
    const rows = [...preview.distinctions].sort((a, b) =>
      Number(b.supported) - Number(a.supported) || b.gap - a.gap);
    for (const row of rows) {
      const option = node("option",
        row.phase + " · " + row.label + "：错例 " + (row.miss_value > 0 ? "+" : "") +
        row.miss_value + " / 参考 " + (row.reference_value > 0 ? "+" : "") +
        row.reference_value + " · 间隔 " + row.gap +
        (row.supported ? "（支持）" : "（读数未分开）"));
      option.value = row.phase + "|" + row.metric;
      option.disabled = !row.supported;
      option.dataset.supported = String(row.supported);
      distinctionSelect.append(option);
    }
    const best = rows.find((row) => row.supported);
    if (best) distinctionSelect.value = best.phase + "|" + best.metric;
    message.textContent = preview.supported.length
      ? "找到 " + preview.supported.length + " 个能分开两条出处的区别，已默认选中间隔最大的一个。"
      : "两条出处在全部阶段和指标上读数都几乎相同，不支持任何动作区别；请换用真正体现差异的确认片。";
    message.classList.toggle("error", preview.supported.length === 0);
    syncEnableButton(distinctionSelect, enableButton);
  }));

  const enableButton = button("启用纠偏", () => run(async () => {
    if (!distinctionSelect.value.includes("|")) throw new Error("请先分析并选择一个受支持的动作区别");
    const [phase, metric] = distinctionSelect.value.split("|");
    const result = await api("/corrections/enable", {
      miss_review_id: Number(missSelect.value),
      reference_review_id: Number(refSelect.value),
      phase, metric,
    });
    status("纠偏已启用：" + result.policy.group_label + " · " +
      result.policy.distinction.phase + "·" + result.policy.distinction.label);
    await loadCorrections();
    await refreshCurrentCorrection();
  }));
  enableButton.className = "primary corr-enable";
  enableButton.disabled = true;
  distinctionSelect.addEventListener("change", () =>
    syncEnableButton(distinctionSelect, enableButton));

  setup.append(missLabel, refLabel, distinctionLabel, previewButton, enableButton, message);
  card.append(setup);
  return card;
}

function renderCorrections() {
  const root = byId("correction-groups");
  put("correction-summary", correctionState.groups.length
    ? correctionState.groups.length + " 个同形组（按词库同家族的两个词成对）" : "");
  root.replaceChildren(...correctionState.groups.map(buildGroupCard));
}

async function loadCorrections() {
  const data = await api("/corrections");
  correctionState.groups = data.groups;
  renderCorrections();
}

async function refreshCurrentCorrection() {
  if (!state.current) return;
  const fresh = await api("/clips/" + state.current.id);
  state.current.ranking = fresh.ranking;
  state.current.correction = fresh.correction;
  renderCorrectionBanner();
  const ranking = displayRanking(state.current);
  fill("candidate", ranking, candidateOptionLabel, (row) => row.word.id);
  byId("candidate").value = ranking[0].word.id;
  await showCandidate();
}

async function showCandidate() {
  const row = state.current.ranking.find((entry) => entry.word.id === byId("candidate").value);
  if (!row) return;
  const clip = await api("/exemplars/" + row.word.id);
  if (row.word.id !== byId("candidate").value) return showCandidate();
  reference.load(clip);
  put("meaning", row.word.label + " · " + row.word.meaning + "。" + row.word.cue);
  byId("evidence").replaceChildren(...row.evidence.map((detail) =>
    button(detail.phase + " · " + detail.label + " · 源片 " + detail.actual + " / 参考 " +
      detail.expected, () => {
      source.segment(...detail.source);
      reference.segment(...detail.reference);
    })));
}

async function inspect(id, title, note = "") {
  state.current = await api("/clips/" + id);
  source.load(state.current.clip);
  put("source-title", title);
  put("source-note", note);
  put("source-key", id.slice(0, 12));
  byId("source-key").title = id;
  sections("source-phases", state.current.phases, source);
  const ranking = displayRanking(state.current);
  fill("candidate", ranking, candidateOptionLabel, (row) => row.word.id);
  byId("candidate").value = ranking[0].word.id;
  renderCorrectionBanner();
  byId("rationale").value = "";
  byId("confirmed-word").value = "";
  await showCandidate();
  byId("analysis").hidden = false;
}

function view(which) {
  [source, reference, student].forEach((player) => player.pause());
  for (const name of ["teacher", "student"]) {
    byId(name).hidden = name !== which;
    byId(name + "-tab").setAttribute("aria-pressed", String(name === which));
  }
}

async function showReviews() {
  const records = await api("/reviews" + (byId("misses").checked ? "?misses=1" : ""));
  const rows = records.map((record) => {
    const box = node("article");
    box.className = "record";
    box.append(
      node("h3", "#" + record.id + " · " + record.outcome + " · " + record.word.label),
      node("p", "当时首选：" + (record.proposed?.label ?? "无") + " · " +
           record.clip_id.slice(0, 12) + (record.rationale ? " · " + record.rationale : "")),
      button("回看源片", () => run(() => inspect(record.clip_id, "确认 #" + record.id + " 的源片"))),
      button("生成并打开练习", () => run(async () => {
        const exercise = await api("/exercises", { review_id: record.id });
        await listExercises();
        await openExercise(exercise.id);
        view("student");
        status("练习已就绪");
      })),
    );
    if (record.correction?.policy) {
      const distinction = record.correction.policy.distinction;
      const sources = record.correction.policy.sources ?? [];
      box.append(node("p", "当时纠偏区别：" + distinction.phase + " · " + distinction.label +
        "（阈值 " + distinction.cutoff + "；出处 错例 #" + (sources[0]?.review_id ?? "?") +
        " / 参考 #" + (sources[1]?.review_id ?? "?") + "）" +
        (record.correction.hit
          ? " · 本片命中→建议「" + (record.correction.promoted?.label ?? "") + "」"
          : " · 本片未命中，按原规则排序")));
    }
    return box;
  });
  byId("reviews").replaceChildren(...(rows.length ? rows : [node("p", "暂无记录")]));
}

async function listExercises() {
  const rows = await api("/exercises");
  fill("exercise-list", rows, (row) => "练习 #" + row.id + " · " + row.clip_id.slice(0, 8),
       (row) => row.id);
  byId("open-exercise").disabled = rows.length === 0;
}

async function openExercise(id) {
  const exercise = await api("/exercises/" + id);
  student.load(await api("/media/" + exercise.clip_id));
  state.exercise = exercise;
  byId("exercise-list").value = exercise.id;
  sections("segments", exercise.segments, student);
  byId("answers").replaceChildren(...exercise.choices.map((choice) =>
    button(choice.label, () => run(async () => {
      const result = await api("/exercises/" + state.exercise.id + "/answer", { choice: choice.id });
      const { answer, contrast } = result;
      byId("feedback").replaceChildren(
        node("h3", result.correct ? "答对了" : "再观察一次"),
        node("p", "确认词义：" + answer.label + "。 " + answer.meaning),
        node("p", answer.label + "：" + answer.cue),
        node("p", contrast.rival.label + "：" + contrast.rival.cue),
        ...contrast.evidence.map((item) => node("p", item.phase + " · " + item.label +
          " · " + item.actual + " / " + item.expected)),
      );
    }))));
  put("feedback", "");
}

byId("teacher-tab").onclick = () => view("teacher");
byId("student-tab").onclick = () => run(async () => { await listExercises(); view("student"); });
byId("open-demo").onclick = () => run(async () => {
  const demo = await api("/demos/" + byId("demos").value);
  await inspect(demo.id, demo.title, demo.note);
  status("试片已载入");
});
byId("upload").onchange = (event) => run(async () => {
  const file = event.target.files[0];
  if (!file) return;
  try {
    if (file.size > 1_000_000) throw new Error("骨架文件超过 1 MB");
    const item = await api("/clips", JSON.parse(await file.text()));
    await inspect(item.id, file.name);
    status("骨架短片已导入");
  } finally {
    event.target.value = "";
  }
});
byId("candidate").onchange = () => run(showCandidate);
byId("review-form").onsubmit = (event) => {
  event.preventDefault();
  run(async () => {
    const record = await api("/reviews", {
      clip_id: state.current.id, word_id: byId("confirmed-word").value,
      rationale: byId("rationale").value,
    });
    await showReviews();
    await loadCorrections();
    status("已确认 " + record.word.label + " · " + record.outcome);
  });
};
byId("misses").onchange = () => run(showReviews);
byId("open-exercise").onclick = () => run(() => openExercise(byId("exercise-list").value));

run(async () => {
  const catalog = await api("/catalog");
  fill("demos", catalog.demos, (demo) => demo.title, (demo) => demo.id);
  fill("confirmed-word", [{ id: "", label: "选择词义" }, ...catalog.words],
       (word) => word.label, (word) => word.id);
  await showReviews();
  await loadCorrections();
});

byId("classroom-open").addEventListener("click", () => {
  source.pause(); reference.pause(); student.pause();
  showClassroom(byId("classroom-desk"),state.current?.id);
});
