"use strict";

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];
const numberFormatter = new Intl.NumberFormat("zh-CN");
const COMMENT_RENDER_LIMIT = 1500;

const state = {
  runtime: null,
  jobs: [],
  selectedJobId: null,
  selectedJob: null,
  threads: [],
  selectedThreadId: null,
  comments: [],
  commentTotal: 0,
  authors: [],
  authorTotal: 0,
  analysis: null,
  analysisStatus: null,
  analysisError: null,
  analysisVersion: null,
  authorFilter: null,
  activeTab: "overview",
  pollTimer: null,
  selectionVersion: 0,
  threadVersion: 0,
  queryWasEdited: false,
};

const statusLabels = {
  PENDING: { label: "等待中", className: "" },
  RUNNING: { label: "采集中", className: "" },
  ANALYZING: { label: "分析中", className: "" },
  SUCCEEDED: { label: "已完成", className: "is-success" },
  PARTIAL: { label: "部分完成", className: "is-partial" },
  FAILED: { label: "失败", className: "is-failed" },
};

function makeElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined && text !== null) element.textContent = String(text);
  return element;
}

function appendText(parent, tag, className, text) {
  const element = makeElement(tag, className, text);
  parent.append(element);
  return element;
}

function formatNumber(value) {
  return numberFormatter.format(Number(value || 0));
}

function formatDate(value, { short = false, dateOnly = false } = {}) {
  if (value === null || value === undefined || value === "") return "时间未知";
  const date = typeof value === "number" ? new Date(value * 1000) : new Date(value);
  if (Number.isNaN(date.getTime())) return "时间未知";
  return new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    ...(short ? {} : { year: "numeric" }),
    ...(dateOnly ? {} : { hour: "2-digit", minute: "2-digit" }),
  }).format(date);
}

function truncate(value, length = 120) {
  const text = String(value || "").trim();
  return text.length > length ? `${text.slice(0, length)}…` : text;
}

function displayAuthor(item) {
  if (item.author_key) return `匿名 ${item.author_key.slice(0, 10)}`;
  return "作者未知";
}

function jobTitle(job) {
  const spec = job?.spec || {};
  if (spec.source === "synthetic_demo") return "虚构示例 · RAV4、Model Y 与车顶行李架";
  return (
    spec.research_keyword ||
    spec.query ||
    (spec.urls && spec.urls[0]) ||
    "直接 URL 采集"
  );
}

function isThreadPartial(thread) {
  return Boolean(
    thread?.truncated ||
      Number(thread?.unresolved_more_count || 0) > 0 ||
      (thread?.warnings || []).length
  );
}

function expandVehicleQuery(rawValue) {
  const raw = String(rawValue || "").trim().replace(/\s+/g, " ");
  if (!/[\u3400-\u9fff]/.test(raw)) return raw;

  const hasEurope = /欧洲|europe/i.test(raw);
  const hasWagon = /wagon|旅行车|瓦罐|estate\s*car/i.test(raw);
  const phrases = [];
  let remainder = raw;

  if (hasEurope && hasWagon) {
    phrases.push('(European OR Europe) AND (wagon OR "estate car" OR sportwagon) AND (car OR vehicle OR automotive)');
    remainder = remainder
      .replace(/欧洲|europe(?:an)?/gi, " ")
      .replace(/wagon|旅行车|瓦罐|estate\s*car/gi, " ");
  } else if (hasEurope) {
    phrases.push("(European OR Europe)");
    remainder = remainder.replace(/欧洲|europe(?:an)?/gi, " ");
  } else if (hasWagon) {
    phrases.push('(wagon OR "estate car" OR sportwagon) AND (car OR vehicle OR automotive)');
    remainder = remainder.replace(/wagon|旅行车|瓦罐|estate\s*car/gi, " ");
  }

  const replacements = [
    [/冬季|冬天/g, "(winter OR snow)"],
    [/电动车|纯电|新能源/g, '("electric vehicle" OR EV)'],
    [/续航/g, "range"],
    [/家庭/g, "family"],
    [/第三排/g, '"third row"'],
    [/越野/g, "off-road"],
    [/二手车/g, '"used car"'],
    [/可靠性/g, "reliability"],
    [/保养|维护/g, "maintenance"],
    [/油耗/g, '("fuel economy" OR MPG)'],
    [/通勤/g, '(commute OR "daily driver")'],
    [/车顶行李架/g, '("roof rack" OR "roof crossbars")'],
    [/行车记录仪/g, '("dash cam" OR dashcam)'],
    [/雪地胎|冬季轮胎/g, '("winter tires" OR "snow tires")'],
    [/充电转接头/g, '"charging adapter"'],
    [/特斯拉/g, "Tesla"],
    [/丰田/g, "Toyota"],
    [/本田/g, "Honda"],
    [/比亚迪/g, "BYD"],
    [/宝马/g, "BMW"],
    [/奔驰/g, '"Mercedes-Benz"'],
    [/沃尔沃/g, "Volvo"],
    [/奥迪/g, "Audi"],
    [/荣放/g, "RAV4"],
    [/旅行车|瓦罐/g, '(wagon OR "estate car")'],
    [/欧洲/g, "European"],
  ];
  for (const [pattern, replacement] of replacements) {
    remainder = remainder.replace(pattern, ` ${replacement} `);
  }
  remainder = remainder.trim().replace(/\s+/g, " ");
  if (remainder) phrases.push(remainder);
  return phrases.join(" AND ") || raw;
}

function parseKeywords(value) {
  return [
    ...new Set(
      String(value || "")
        .split(/[,，;；\n]+/)
        .map((item) => item.trim())
        .filter(Boolean)
    ),
  ];
}

function buildRedditQuery(value, operator = "AND") {
  const clauses = parseKeywords(value).map(expandVehicleQuery);
  if (clauses.length < 2) return clauses[0] || "";
  const connector = operator === "OR" ? "OR" : "AND";
  return clauses
    .map((clause) => /\b(?:AND|OR|NOT)\b/.test(clause) ? `(${clause})` : clause)
    .join(` ${connector} `);
}

function formatPercent(value, digits = 1) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  return `${(Number(value) * 100).toFixed(digits)}%`;
}

function formatSentiment(value) {
  return value == null ? "—" : Number(value).toFixed(3);
}

function languageName(code) {
  if (!code || code === "und") return "未识别";
  return new Intl.DisplayNames(["zh-CN"], { type: "language" }).of(code);
}

function redditLink(value, label, className = "") {
  if (!value) return null;
  try {
    const url = new URL(value, "https://www.reddit.com");
    if (url.protocol !== "https:" || !["www.reddit.com", "reddit.com", "old.reddit.com", "redd.it"].includes(url.hostname)) return null;
    const link = makeElement("a", className, label);
    link.href = url.href;
    link.target = "_blank";
    link.rel = "noreferrer";
    return link;
  } catch {
    return null;
  }
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const contentType = response.headers.get("content-type") || "";
  const payload = contentType.includes("application/json")
    ? await response.json()
    : await response.text();
  if (!response.ok) {
    const message =
      typeof payload === "object" && payload?.detail
        ? Array.isArray(payload.detail)
          ? payload.detail.map((item) => item.msg).join("；")
          : payload.detail
        : `请求失败（HTTP ${response.status}）`;
    throw new Error(message);
  }
  return payload;
}

let toastTimer = null;
function showToast(message, isError = false) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.classList.toggle("is-error", isError);
  toast.hidden = false;
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => {
    toast.hidden = true;
  }, 4800);
}

function renderRuntime() {
  const badge = $("#runtimeBadge");
  const safari = $("#collectionSource").value === "reddit_safari";
  const available = safari ? state.runtime?.safari_available : state.runtime?.collection_available;
  badge.classList.remove("is-loading", "is-ready", "is-warning");
  badge.classList.add(available ? "is-ready" : "is-warning");
  badge.lastChild.textContent = safari
    ? (available ? " Safari 本机采集" : " Safari 采集需要 Mac")
    : (available ? " Reddit OAuth 已配置" : " 等待 Reddit OAuth 配置");
  $("#safariScope").hidden = !safari;
  $("#safariNotice").hidden = !safari;
  $("#oauthNotice").hidden = safari || available;
  $("#configurationNotice").hidden = !safari && available;
  $("#submitJob").disabled = !available;
  if (state.runtime?.safari_start_url) $("#safariStartLink").href = state.runtime.safari_start_url;
  $("#privacyLabel").textContent = "使用匿名作者标识";
}

async function loadRuntime() {
  try {
    state.runtime = await api("/runtime");
    if (!state.runtime.safari_available) $("#collectionSource").value = "reddit_oauth_praw";
    renderRuntime();
  } catch (error) {
    const badge = $("#runtimeBadge");
    badge.classList.remove("is-loading");
    badge.classList.add("is-warning");
    badge.lastChild.textContent = " 服务状态不可用";
    showToast(error.message, true);
  }
}

function renderJobList() {
  const list = $("#jobList");
  list.replaceChildren();
  if (!state.jobs.length) {
    const empty = makeElement("div", "empty-state compact-empty");
    appendText(empty, "span", "empty-icon", "＋");
    appendText(empty, "h3", "", "还没有采集任务");
    appendText(empty, "p", "", "在上方输入关键词，第一条任务会出现在这里。");
    list.append(empty);
    return;
  }

  for (const job of state.jobs) {
    const meta = statusLabels[job.status] || {
      label: job.status,
      className: "",
    };
    const button = makeElement(
      "button",
      `job-item${job.id === state.selectedJobId ? " is-active" : ""}`
    );
    button.type = "button";
    button.dataset.jobId = job.id;
    const top = makeElement("div", "job-item-top");
    appendText(top, "span", "job-query", truncate(jobTitle(job), 29));
    appendText(top, "span", `mini-status ${meta.className}`, meta.label);
    button.append(top);
    appendText(button, "span", "job-time", formatDate(job.created_at, { short: true }));
    appendText(
      button,
      "span",
      "job-summary",
      `${formatNumber(job.discovered_threads)} 帖 · ${formatNumber(job.collected_comments)} 评论`
    );
    button.addEventListener("click", () => selectJob(job.id));
    list.append(button);
  }
}

async function refreshJobs({ selectFirst = false } = {}) {
  const payload = await api("/jobs?limit=50");
  state.jobs = payload.items || [];
  renderJobList();
  if (selectFirst && !state.selectedJobId && state.jobs.length) {
    await selectJob(state.jobs[0].id);
  }
}

function renderMetrics() {
  const job = state.selectedJob;
  if (!job) {
    $("#metricStatus").textContent = "尚未选择";
    $("#metricStatusNote").textContent = "创建任务后自动刷新";
    $("#metricThreads").textContent = "0";
    $("#metricThreadsNote").textContent = "已处理 0";
    $("#metricComments").textContent = "0";
    $("#metricProducts").textContent = "—";
    $("#metricProductsNote").textContent = "等待分析结果";
    return;
  }
  const status = statusLabels[job.status] || { label: job.status };
  $("#metricStatus").textContent = status.label;
  $("#metricStatusNote").textContent = job.error
    ? truncate(job.error, 52)
    : `创建于 ${formatDate(job.created_at)}`;
  $("#metricThreads").textContent = formatNumber(state.threads.length);
  $("#metricThreadsNote").textContent = `已处理 ${formatNumber(job.processed_threads)}`;
  $("#metricComments").textContent = formatNumber(job.collected_comments);

  const productCount = Number(state.analysis?.summary?.product_count || 0);
  $("#metricProducts").textContent = state.analysis ? formatNumber(productCount) : "—";
  $("#metricProductsNote").textContent = state.analysis
    ? `${formatNumber(state.analysis?.summary?.high_severity_case_count)} 个高严重度案例`
    : job.status === "ANALYZING"
      ? "正在识别和聚合"
      : "等待分析结果";
}

function renderJobBanner() {
  const banner = $("#jobBanner");
  const job = state.selectedJob;
  if (!job) {
    banner.hidden = true;
    return;
  }
  banner.hidden = false;
  banner.classList.remove("is-success", "is-failed");
  const status = statusLabels[job.status] || { label: job.status, className: "" };
  if (job.status === "SUCCEEDED") banner.classList.add("is-success");
  if (job.status === "FAILED") banner.classList.add("is-failed");
  $("#jobStatusTitle").textContent = `${status.label} · ${jobTitle(job)}`;
  let message = `${formatNumber(job.processed_threads)} / ${formatNumber(job.discovered_threads)} 篇帖子，已保存 ${formatNumber(job.collected_comments)} 条评论`;
  if (job.status === "PENDING") message = "任务已进入队列，正在等待采集 Worker。";
  if (job.status === "RUNNING") {
    message = `正在搜索帖子并采集评论 · 已处理 ${formatNumber(job.processed_threads)} / ${formatNumber(job.discovered_threads)} 篇`;
  }
  if (job.status === "ANALYZING") {
    message = `评论采集完成，正在执行车型、情感、严重度、TF-IDF 与 KMeans 分析。`;
  }
  if (job.status === "FAILED") message = job.error || "任务执行失败，请检查 Reddit OAuth 和网络连接。";
  if (job.status === "PARTIAL") message += ` · ${job.warnings?.length || 0} 条完整性警告`;
  $("#jobStatusText").textContent = message;

  const discovered = Number(job.discovered_threads || 0);
  const processed = Number(job.processed_threads || 0);
  let percent = discovered ? Math.round((processed / discovered) * 100) : 0;
  if (job.status === "PENDING") percent = 5;
  if (job.status === "RUNNING" && percent === 0) percent = 12;
  if (job.status === "ANALYZING") percent = 92;
  if (["SUCCEEDED", "PARTIAL"].includes(job.status)) percent = 100;
  if (job.status === "FAILED") percent = Math.max(8, Math.min(95, percent));
  $("#progressBar").style.width = `${Math.min(100, percent)}%`;
}

function renderResultsHeader() {
  const job = state.selectedJob;
  if (!job) {
    $("#resultsEyebrow").textContent = "RESULTS";
    $("#resultsTitle").textContent = "选择一个采集任务";
    $("#resultsDescription").textContent =
      "任务完成后，可在这里检查帖子、评论层级和同一用户的跨层发言。";
    return;
  }
  $("#resultsEyebrow").textContent = `RUN ${job.id.slice(0, 8).toUpperCase()}`;
  $("#resultsTitle").textContent = jobTitle(job);
  const communities = job.spec?.subreddits?.map((name) => `r/${name}`).join(" · ") || "直接 URL";
  $("#resultsDescription").textContent = job.spec?.source === "synthetic_demo"
    ? `本地示例数据 · 示例搜索式 ${job.spec.query}`
    : `${communities} · 实际搜索式 ${job.spec?.query || "—"}`;
}

function makeLoadingRows(count = 3) {
  const fragment = document.createDocumentFragment();
  for (let index = 0; index < count; index += 1) {
    const item = makeElement("div", "thread-card");
    item.append(makeElement("div", "skeleton-line short"));
    item.append(makeElement("div", "skeleton-line"));
    item.append(makeElement("div", "skeleton-line short"));
    fragment.append(item);
  }
  return fragment;
}

function renderThreadList() {
  const list = $("#threadList");
  const filter = $("#threadFilter").value;
  let threads = state.threads;
  if (filter === "complete") threads = threads.filter((thread) => !isThreadPartial(thread));
  if (filter === "partial") threads = threads.filter(isThreadPartial);
  $("#threadListLabel").textContent = state.threads.length
    ? `显示 ${threads.length} / ${state.threads.length} 篇帖子`
    : "尚无帖子";
  $("#postTabCount").textContent = formatNumber(state.threads.length);
  list.replaceChildren();

  if (!threads.length) {
    const empty = makeElement("div", "empty-state compact-empty");
    appendText(empty, "span", "empty-icon", state.threads.length ? "◌" : "⌕");
    appendText(empty, "h3", "", state.threads.length ? "没有符合筛选的帖子" : "尚无帖子结果");
    appendText(
      empty,
      "p",
      "",
      state.selectedJob?.status === "RUNNING"
        ? "采集正在进行，发现帖子后会自动出现。"
        : "该任务没有找到帖子，尝试扩大时间范围、社区或搜索式。"
    );
    list.append(empty);
    return;
  }

  for (const thread of threads) {
    const partial = isThreadPartial(thread);
    const button = makeElement(
      "button",
      `thread-card${thread.id === state.selectedThreadId ? " is-active" : ""}`
    );
    button.type = "button";
    const top = makeElement("div", "thread-card-top");
    appendText(top, "span", "subreddit-label", `r/${thread.subreddit || "unknown"}`);
    appendText(
      top,
      "span",
      `completeness-label${partial ? " is-partial" : ""}`,
      partial ? "△ 结果不完整" : "● 无截断警告"
    );
    button.append(top);
    appendText(button, "h3", "", thread.title || "无标题帖子");
    const meta = makeElement("div", "thread-meta");
    appendText(meta, "span", "", `↑ ${formatNumber(thread.score)}`);
    appendText(meta, "span", "", `${formatNumber(thread.collected_comment_count)} 条已收集`);
    appendText(meta, "span", "", formatDate(thread.created_utc));
    button.append(meta);
    button.addEventListener("click", () => selectThread(thread.id));
    list.append(button);
  }
}

function renderThreadInspector() {
  const inspector = $("#threadInspector");
  inspector.replaceChildren();
  const thread = state.threads.find((item) => item.id === state.selectedThreadId);
  if (!thread) {
    const empty = makeElement("div", "empty-state compact-empty");
    appendText(empty, "span", "empty-icon", "⌕");
    appendText(empty, "h3", "", "选择一篇帖子");
    appendText(empty, "p", "", "查看正文、采集覆盖率与完整性警告。");
    inspector.append(empty);
    return;
  }

  appendText(inspector, "span", "inspector-label", "THREAD INSPECTOR");
  appendText(inspector, "h3", "", thread.title || "无标题帖子");
  const meta = makeElement("div", "detail-meta");
  appendText(meta, "span", "subreddit-label", `r/${thread.subreddit || "unknown"}`);
  appendText(meta, "span", "", `帖子分数 ${formatNumber(thread.score)}`);
  if (thread.upvote_ratio != null) appendText(meta, "span", "", `赞成比例 ${formatPercent(thread.upvote_ratio)}`);
  appendText(meta, "span", "", displayAuthor(thread));
  appendText(meta, "span", "", formatDate(thread.created_utc));
  const language = state.analysis?.annotations?.threads?.[thread.id];
  if (language) appendText(meta, "span", "", languageName(language));
  inspector.append(meta);

  const body = appendText(
    inspector,
    "p",
    "thread-body",
    thread.body?.trim() || "该帖子没有正文，讨论主题主要由标题和评论构成。"
  );
  if (!thread.body?.trim()) body.classList.add("is-empty");

  const coverage = makeElement("div", "coverage-grid");
  const coverageItems = [
    ["Reddit 报告", formatNumber(thread.reported_comment_count)],
    ["本次保存", formatNumber(thread.collected_comment_count)],
    ["未展开节点", formatNumber(thread.unresolved_more_count)],
  ];
  for (const [label, value] of coverageItems) {
    const item = makeElement("div", "coverage-item");
    appendText(item, "span", "", label);
    appendText(item, "strong", "", value);
    coverage.append(item);
  }
  inspector.append(coverage);

  if (thread.warnings?.length) {
    const warnings = makeElement("ul", "warning-list");
    for (const warning of thread.warnings) appendText(warnings, "li", "", warning);
    inspector.append(warnings);
  }

  const actions = makeElement("div", "inspector-actions");
  const commentsButton = makeElement("button", "primary-button", "查看评论树");
  commentsButton.type = "button";
  commentsButton.addEventListener("click", () => activateTab("comments"));
  actions.append(commentsButton);
  const source = redditLink(thread.url, "打开 Reddit", "secondary-button");
  if (source) actions.append(source);
  inspector.append(actions);
}

function renderExports() {
  const actions = $("#exportActions");
  if (!state.selectedJobId) {
    actions.hidden = true;
    return;
  }
  actions.hidden = false;
  $("#analysisCsvExport").href = `/export/jobs/${encodeURIComponent(state.selectedJobId)}/products.csv`;
  $("#jobJsonExport").href = `/export/jobs/${encodeURIComponent(state.selectedJobId)}.json`;
}

function renderPosts() {
  renderThreadList();
  renderThreadInspector();
  renderExports();
}

function buildVisibleCommentSet(comments, searchValue, authorKey) {
  const query = searchValue.trim().toLocaleLowerCase();
  if (!query && !authorKey) return new Set(comments.map((comment) => comment.id));
  const byId = new Map(comments.map((comment) => [comment.id, comment]));
  const visible = new Set();
  for (const comment of comments) {
    const author = `${comment.author_name || ""} ${comment.author_key || ""}`.toLocaleLowerCase();
    const matchesText = !query || String(comment.body || "").toLocaleLowerCase().includes(query) || author.includes(query);
    const matchesAuthor = !authorKey || comment.author_key === authorKey;
    if (!matchesText || !matchesAuthor) continue;
    visible.add(comment.id);
    let parentId = comment.parent_id;
    const visited = new Set();
    while (parentId && byId.has(parentId) && !visited.has(parentId)) {
      visible.add(parentId);
      visited.add(parentId);
      parentId = byId.get(parentId).parent_id;
    }
  }
  return visible;
}

function createCommentNode(comment, isDirectMatch) {
  const article = makeElement(
    "article",
    `comment-node${comment.is_deleted ? " deleted-comment" : ""}${isDirectMatch ? " is-filter-match" : ""}`
  );
  article.id = `snapshot-${comment.id}`;
  article.tabIndex = -1;
  const header = makeElement("div", "comment-header");
  appendText(header, "span", "comment-author", displayAuthor(comment));
  const metadata = makeElement("div", "comment-metadata");
  appendText(metadata, "span", "", `层级 ${Number(comment.depth || 0) + 1}`);
  appendText(metadata, "span", "", `↑ ${formatNumber(comment.score)}`);
  appendText(metadata, "span", "", formatDate(comment.created_utc));
  const language = state.analysis?.annotations?.comments?.[comment.id];
  if (language) appendText(metadata, "span", "", languageName(language));
  const source = redditLink(comment.permalink, "Reddit 原评论", "comment-permalink");
  if (source) metadata.append(source);
  header.append(metadata);
  article.append(header);
  appendText(article, "p", "comment-body", comment.body || "[空评论]");
  return article;
}

function renderCommentTree() {
  const container = $("#commentTree");
  const notice = $("#treeNotice");
  container.replaceChildren();
  notice.hidden = true;
  const thread = state.threads.find((item) => item.id === state.selectedThreadId);
  $("#commentTabCount").textContent = formatNumber(state.commentTotal);

  if (!thread) {
    const empty = makeElement("div", "empty-state");
    appendText(empty, "span", "empty-icon", "↳");
    appendText(empty, "h3", "", "先选择一篇帖子");
    appendText(empty, "p", "", "评论树需要依赖帖子 ID 来还原父子关系。");
    container.append(empty);
    return;
  }
  $("#commentPanelTitle").textContent = thread.title || "评论树";

  if (!state.comments.length) {
    const empty = makeElement("div", "empty-state");
    appendText(empty, "span", "empty-icon", "◌");
    appendText(empty, "h3", "", "这篇帖子没有已保存评论");
    appendText(empty, "p", "", "可能确实无人回复，也可能采集在读取评论前失败。");
    container.append(empty);
    return;
  }

  const searchValue = $("#commentSearch").value || "";
  const visible = buildVisibleCommentSet(state.comments, searchValue, state.authorFilter);
  const directMatch = (comment) => {
    const query = searchValue.trim().toLocaleLowerCase();
    const textMatch =
      !query ||
      `${comment.body || ""} ${comment.author_name || ""} ${comment.author_key || ""}`
        .toLocaleLowerCase()
        .includes(query);
    return textMatch && (!state.authorFilter || comment.author_key === state.authorFilter);
  };
  const allById = new Map(state.comments.map((comment) => [comment.id, comment]));
  const children = new Map();
  const roots = [];
  let orphanCount = 0;

  for (const comment of state.comments) {
    if (!visible.has(comment.id)) continue;
    const parentId = comment.parent_id;
    if (parentId === thread.id || !parentId || !visible.has(parentId)) {
      roots.push(comment);
      if (parentId && parentId !== thread.id && !allById.has(parentId)) orphanCount += 1;
    } else {
      if (!children.has(parentId)) children.set(parentId, []);
      children.get(parentId).push(comment);
    }
  }

  const sortByTime = (left, right) =>
    Number(left.created_utc || 0) - Number(right.created_utc || 0) ||
    String(left.id).localeCompare(String(right.id));
  roots.sort(sortByTime);
  for (const items of children.values()) items.sort(sortByTime);

  if (!roots.length && visible.size) {
    for (const comment of state.comments) {
      if (visible.has(comment.id)) roots.push(comment);
    }
  }

  let rendered = 0;
  const visited = new Set();
  function appendBranch(comment, parent) {
    if (rendered >= COMMENT_RENDER_LIMIT || visited.has(comment.id)) return;
    rendered += 1;
    visited.add(comment.id);
    const wrapper = makeElement("div", "comment-branch");
    wrapper.append(createCommentNode(comment, directMatch(comment)));
    const replies = children.get(comment.id) || [];
    if (replies.length && rendered < COMMENT_RENDER_LIMIT) {
      const childContainer = makeElement("div", "comment-children");
      for (const reply of replies) appendBranch(reply, childContainer);
      wrapper.append(childContainer);
    }
    parent.append(wrapper);
  }
  for (const root of roots) appendBranch(root, container);

  const warnings = [];
  if (orphanCount) warnings.push(`${orphanCount} 条评论的父节点未被采集，已作为独立根节点显示。`);
  if (visible.size > COMMENT_RENDER_LIMIT) {
    warnings.push(`为避免浏览器卡顿，当前只渲染前 ${formatNumber(COMMENT_RENDER_LIMIT)} 条；导出文件仍包含全部评论。`);
  }
  if (thread.truncated || Number(thread.unresolved_more_count || 0) > 0) {
    warnings.push("这棵树来自不完整采集结果，请勿把当前占比解释为全部评论。 ");
  }
  if ((searchValue || state.authorFilter) && !visible.size) {
    const empty = makeElement("div", "empty-state compact-empty");
    appendText(empty, "span", "empty-icon", "⌕");
    appendText(empty, "h3", "", "没有匹配评论");
    appendText(empty, "p", "", "清除筛选条件后可恢复完整评论树视图。");
    container.append(empty);
  }
  if (warnings.length) {
    notice.textContent = warnings.join(" ");
    notice.hidden = false;
  }
  $("#commentTreeNote").textContent = state.authorFilter
    ? `正在查看 ${displayAuthor({ author_key: state.authorFilter })} 的发言及其上文`
    : `${formatNumber(state.commentTotal)} 条评论 · 保留父子层级`;
  $("#clearAuthorFilter").hidden = !state.authorFilter;
}

function renderAuthors() {
  const rows = $("#authorRows");
  rows.replaceChildren();
  $("#authorTabCount").textContent = formatNumber(state.authorTotal);
  const hasAuthors = state.authors.length > 0;
  $("#authorEmpty").hidden = hasAuthors;
  $("#authorsPanel .table-scroll").hidden = !hasAuthors;
  if (!hasAuthors) return;

  for (const author of state.authors) {
    const row = document.createElement("tr");
    appendText(row, "td", "author-key", displayAuthor(author));
    appendText(row, "td", "", formatNumber(author.comment_count));
    appendText(row, "td", "", formatNumber(author.thread_count));
    appendText(row, "td", "", author.average_score == null ? "—" : Number(author.average_score).toFixed(2));
    const actionCell = document.createElement("td");
    const action = makeElement("button", "author-action", "查看其评论");
    action.type = "button";
    action.addEventListener("click", () => {
      state.authorFilter = author.author_key;
      $("#commentSearch").value = "";
      activateTab("comments");
      renderCommentTree();
    });
    actionCell.append(action);
    row.append(actionCell);
    rows.append(row);
  }
}

function renderAnalysisState() {
  const loading = $("#analysisLoading");
  const content = $("#analysisContent");
  const title = loading.querySelector("strong");
  const description = loading.querySelector("p");
  loading.classList.remove("is-running");

  if (state.analysis) {
    loading.hidden = true;
    content.hidden = false;
    return true;
  }

  loading.hidden = false;
  content.hidden = true;
  if (!state.selectedJob) {
    title.textContent = "等待分析任务";
    description.textContent = "输入关键词后，系统会自动完成采集、分析和可视化。";
    return false;
  }
  if (["PENDING", "RUNNING"].includes(state.selectedJob.status)) {
    loading.classList.add("is-running");
    title.textContent = "正在收集分析样本";
    description.textContent = `已处理 ${formatNumber(state.selectedJob.processed_threads)} / ${formatNumber(state.selectedJob.discovered_threads)} 篇帖子；完成后自动进入分析阶段。`;
    return false;
  }
  if (state.selectedJob.status === "ANALYZING" || state.analysisStatus === "RUNNING") {
    loading.classList.add("is-running");
    title.textContent = "正在生成车型洞察";
    description.textContent = "正在运行车型别名归一、VADER 情感、严重度规则、TF-IDF 与 KMeans 聚类。";
    return false;
  }
  if (state.analysisStatus === "FAILED") {
    title.textContent = "分析失败";
    description.textContent = state.analysisError || "请检查服务日志后重新创建任务。";
    return false;
  }
  title.textContent = "该任务没有分析结果";
  description.textContent = "这是升级前创建的历史任务，或采集在分析阶段之前终止；请重新提交关键词。";
  return false;
}

function renderCoverage(coverage) {
  const container = $("#coverageSummary");
  container.replaceChildren();
  const requestedPosts = Number(coverage.requested_post_limit || 25);
  const theoretical = Number(
    coverage.theoretical_comment_limit || requestedPosts * Number(coverage.requested_comment_limit_per_post || 200)
  );
  const complete = Number(coverage.complete_thread_count || 0);
  const threadCount = Number(coverage.thread_count || 0);
  const demo = state.selectedJob?.spec?.source === "synthetic_demo";
  const dateRange = coverage.date_range || {};
  const dateText = dateRange.start || dateRange.end
    ? `${formatDate(dateRange.start || dateRange.end, { dateOnly: true })} 至 ${formatDate(dateRange.end || dateRange.start, { dateOnly: true })}`
    : "时间未知";
  const stats = [
    ["帖子覆盖", `${threadCount} / ${requestedPosts}`, demo ? "虚构样本" : `搜索返回 ${formatNumber(coverage.discovered_thread_count ?? threadCount)} 篇`],
    ["分析评论", formatNumber(coverage.analyzed_comment_count), `保存 ${formatNumber(coverage.comment_count_received)} 条 · 理论上限 ${formatNumber(theoretical)}`],
    ["报告评论量", coverage.reported_comment_count == null ? "—" : formatNumber(coverage.reported_comment_count), demo ? "样本设定总量" : "Reddit 帖子声明总量"],
    [coverage.reported_thread_count == null ? "历史覆盖率" : "估算采集覆盖率",
      formatPercent(coverage.estimated_comment_coverage_ratio),
      coverage.reported_thread_count == null ? "历史统计口径" : "已保存 / 帖子报告量"],
    ["采集完整性", `${complete} / ${threadCount}`, `无已知缺失 · ${formatNumber(coverage.truncated_thread_count)} 篇触发上限`],
    ["样本时间", dateText, `${formatNumber(coverage.unresolved_more_count)} 个 MoreComments 未展开`],
  ];
  for (const [label, value, note] of stats) {
    const item = makeElement("div", "coverage-stat");
    appendText(item, "span", "", label);
    appendText(item, "strong", "", value);
    appendText(item, "small", "", note);
    container.append(item);
  }
  renderBarRows($("#communityChart"), (coverage.subreddits || []).map((item) => ({
    ...item, label: demo ? "虚构示例社区" : `r/${item.name}`,
  })), "thread_count", "label", (count) => `${formatNumber(count)} 帖`);
  renderBarRows($("#languageChart"), (coverage.languages || []).map((item) => ({
    ...item, label: languageName(item.name),
  })), "comment_count", "label", (count) => `${formatNumber(count)} 条`, 15);
  const sourceNames = { reddit_oauth_praw: "Reddit OAuth", reddit_safari: "Safari 已加载页面", reddit_rss: "历史 RSS", synthetic_demo: "虚构示例" };
  const sources = [...new Set((coverage.sources || []).map((item) => sourceNames[item.name] || item.name))];
  const exclusions = formatNumber(coverage.skipped_comment_count || 0);
  const duplicates = formatNumber(coverage.duplicate_comment_count || 0);
  $("#coverageCaveat").textContent = [
    demo ? "示例内容与分数均为虚构。" : coverage.coverage_note,
    sources.length ? `数据源 ${sources.join("、")}。` : "",
    `分析时排除 ${exclusions} 条空白或已删除内容，合并 ${duplicates} 条重复评论。`,
    ...(coverage.collection_warnings || []),
  ].filter(Boolean).join(" ");
}

function renderConclusions(items) {
  const list = $("#conclusionList");
  list.replaceChildren();
  const conclusions = items || [];
  if (!conclusions.length) {
    appendText(list, "li", "", "样本不足，当前无法形成稳定的自动结论。");
    return;
  }
  for (const item of conclusions) {
    const row = document.createElement("li");
    const strong = appendText(row, "strong", "", item.title || "分析发现");
    strong.style.display = "block";
    appendText(row, "span", "", item.text || "");
    list.append(row);
  }
}

function renderSentiment(sentiment) {
  const data = sentiment || {};
  $("#sentimentAverage").textContent = formatSentiment(data.average_sentiment);
  const bar = $("#sentimentBar");
  const legend = $("#sentimentLegend");
  bar.replaceChildren();
  legend.replaceChildren();
  if (!data.analyzed_count) {
    appendText(legend, "span", "", "样本中没有可评分的中英文评论。");
    return;
  }
  const definitions = [
    ["positive", "正面", "#4c9277"],
    ["neutral", "中性", "#9ca8a3"],
    ["negative", "负面", "#c65c4f"],
  ];
  for (const [key, label, color] of definitions) {
    const ratio = Number(data.ratios?.[key] || 0);
    const segment = makeElement("span", `sentiment-segment ${key}`);
    segment.style.width = `${ratio * 100}%`;
    segment.title = `${label} ${formatPercent(ratio)}（${formatNumber(data.distribution?.[key])} 条）`;
    bar.append(segment);
    const item = makeElement("span", "legend-item");
    const dot = makeElement("span", "legend-dot");
    dot.style.background = color;
    item.append(dot, document.createTextNode(`${label} ${formatPercent(ratio)} · ${formatNumber(data.distribution?.[key])} 条`));
    legend.append(item);
  }
  appendText(legend, "span", "", `${formatNumber(data.analyzed_count)} 条已评分 · ${formatNumber(data.unscored_count)} 条未评分`);
}

function renderBarRows(container, rows, valueKey, labelKey, valueFormatter, limit = 10) {
  container.replaceChildren();
  const visible = (rows || []).slice(0, limit);
  if (!visible.length) {
    const empty = makeElement("div", "empty-state compact-empty");
    appendText(empty, "span", "empty-icon", "—");
    appendText(empty, "p", "", "当前样本没有足够数据生成图表。");
    container.append(empty);
    return;
  }
  const maximum = Math.max(...visible.map((item) => Number(item[valueKey] || 0)), 1);
  for (const item of visible) {
    const value = Number(item[valueKey] || 0);
    const row = makeElement("div", "bar-row");
    appendText(row, "span", "bar-label", item[labelKey]);
    const track = makeElement("span", "bar-track");
    const fill = makeElement("span", "bar-fill");
    fill.style.width = `${(value / maximum) * 100}%`;
    track.append(fill);
    row.append(track);
    appendText(row, "span", "bar-value", valueFormatter(value, item));
    container.append(row);
  }
}

function evidenceButton(item, label) {
  const button = makeElement("button", "quote-link", label);
  button.type = "button";
  button.addEventListener("click", async () => {
    const jobId = state.selectedJobId;
    await selectThread(item.thread_id);
    if (state.selectedJobId !== jobId || state.selectedThreadId !== item.thread_id) return;
    activateTab(item.comment_id ? "comments" : "posts");
    const target = item.comment_id
      ? document.getElementById(`snapshot-${item.comment_id}`)
      : $("#threadInspector");
    target?.classList.add("is-evidence");
    target?.scrollIntoView({ block: "center" });
    target?.focus({ preventScroll: true });
  });
  return button;
}

function renderProducts(analysis) {
  const rows = $("#productRows");
  const table = $(".product-table-scroll");
  const empty = $("#productEmpty");
  rows.replaceChildren();
  const filter = $("#entityFilter").value;
  const products = analysis.products || [];
  const items = filter === "all" ? products
    : ["brands", "targets"].includes(filter) ? analysis[filter] || []
    : products.filter((item) => (item.entity_type || "model") === filter);
  $("#productTabCount").textContent = formatNumber(products.length);
  table.hidden = !items.length;
  empty.hidden = Boolean(items.length);
  renderBarRows($("#productChart"), items, "mention_count", "product", (value) => formatNumber(value));
  for (const product of items) {
    const row = document.createElement("tr");
    const productCell = makeElement("td", "product-name", `${product.product} · ${formatNumber(product.mention_count)}`);
    appendText(
      productCell,
      "small",
      "",
      `${formatNumber(product.comment_mention_count)} 评论提及 + ${formatNumber(product.post_mention_count)} 帖子提及`
    );
    row.append(productCell);
    appendText(row, "td", "", formatNumber(product.thread_count));
    const average = Number(product.average_sentiment || 0);
    appendText(
      row,
      "td",
      `sentiment-value${average > 0.05 ? " is-positive" : average < -0.05 ? " is-negative" : ""}`,
      product.average_sentiment === null ? "—" : average.toFixed(3)
    );
    const negative = appendText(row, "td", "", formatPercent(product.negative_ratio));
    if (product.sentiment_comment_count != null) negative.title = `${product.negative_comment_count} / ${product.sentiment_comment_count} 条已评分评论`;
    const severity = appendText(row, "td", "severity-number");
    if (product.severity_cases?.length) {
      const filterButton = appendText(severity, "button", "inline-button", formatNumber(product.high_severity_count));
      filterButton.type = "button";
      filterButton.setAttribute("aria-label", `查看 ${product.product} 的高严重度案例`);
      filterButton.addEventListener("click", () => {
        renderSeverityCases(product.severity_cases, product.product);
        $("#severityTitle").scrollIntoView({ block: "start" });
      });
    } else {
      severity.textContent = formatNumber(product.high_severity_count);
    }
    const quoteCell = document.createElement("td");
    const quotes = makeElement("div", "quote-list");
    for (const quote of product.representative_quotes || []) {
      quotes.append(evidenceButton(quote, `“${truncate(quote.text, 140)}”`));
    }
    if (!quotes.childElementCount) quotes.textContent = "—";
    quoteCell.append(quotes);
    row.append(quoteCell);
    const coverage = product.coverage || {};
    appendText(
      row,
      "td",
      "coverage-cell",
      `${formatNumber(coverage.comment_count)} 条相关评论 / ${formatNumber(coverage.thread_count)} 个帖子 · 评论样本占 ${formatPercent(coverage.comment_share)}`
    );
    rows.append(row);
  }
}

function renderSeverityCases(cases, product = null) {
  const container = $("#severityCases");
  const items = cases || [];
  container.replaceChildren();
  $("#clearSeverityFilter").hidden = !product;
  $("#severityCount").textContent = `${product ? product + " · " : ""}${formatNumber(items.length)} 个规则命中案例`;
  if (!items.length) {
    const empty = makeElement("div", "empty-state compact-empty");
    appendText(empty, "span", "empty-icon", "✓");
    appendText(empty, "h3", "", "未发现高严重度规则命中");
    appendText(empty, "p", "", "当前分析样本未命中安全事件筛查规则。");
    container.append(empty);
    return;
  }
  for (const item of items) {
    const card = makeElement("article", "severity-case");
    const top = makeElement("div", "severity-case-top");
    appendText(top, "span", "severity-tag", (item.severity_categories || []).join(" · ") || "高严重度");
    appendText(top, "span", "sentiment-value", `情感 ${formatSentiment(item.sentiment)}`);
    card.append(top);
    appendText(card, "p", "", item.products?.join(" · ") || item.thread_title);
    card.append(evidenceButton(item, `“${truncate(item.text, 260)}”`));
    container.append(card);
  }
}

function renderThemes(keywords, clusters) {
  renderBarRows(
    $("#keywordChart"),
    keywords || [],
    "score",
    "term",
    (value, item) => `${value.toFixed(2)} · ${formatNumber(item.document_count)}篇`,
    20
  );
  const clusterItems = clusters?.items || [];
  $("#clusterTabCount").textContent = formatNumber(clusterItems.length);
  const grid = $("#clusterGrid");
  grid.replaceChildren();
  if (!clusterItems.length) {
    const empty = makeElement("div", "empty-state compact-empty");
    appendText(empty, "span", "empty-icon", "◌");
    appendText(empty, "h3", "", "样本不足，未执行聚类");
    appendText(empty, "p", "", "至少需要可向量化的非空评论，系统不会为了填满版面强行生成主题。");
    grid.append(empty);
    return;
  }
  for (const cluster of clusterItems) {
    const card = makeElement("article", "cluster-card");
    const top = makeElement("div", "cluster-card-top");
    const heading = makeElement("div");
    appendText(heading, "h3", "", cluster.label || `主题 ${Number(cluster.cluster_id) + 1}`);
    appendText(heading, "span", "", `平均情感 ${formatSentiment(cluster.average_sentiment)}`);
    top.append(heading);
    appendText(top, "span", "cluster-count", `${formatNumber(cluster.size)} 条`);
    card.append(top);
    const terms = makeElement("div", "term-list");
    for (const term of (cluster.top_terms || []).slice(0, 8)) {
      appendText(terms, "span", "term-chip", term.term);
    }
    card.append(terms);
    const representative = (cluster.representative_comments || [])[0];
    if (representative) card.append(evidenceButton(representative, `“${truncate(representative.text, 240)}”`));
    card.title = "主题由 TF-IDF 向量和 KMeans 自动聚类生成，需要结合原文解释。";
    grid.append(card);
  }
}

function renderAnalysis() {
  if (!renderAnalysisState()) {
    $("#productTabCount").textContent = "0";
    $("#clusterTabCount").textContent = "0";
    return;
  }
  const analysis = state.analysis;
  $("#analysisMethodBadge").textContent = `${state.analysisVersion} · ${analysis.sentiment?.engine || "sentiment"}`;
  renderCoverage(analysis.coverage || {});
  renderConclusions(analysis.conclusions || []);
  renderSentiment(analysis.sentiment || {});
  renderProducts(analysis);
  renderSeverityCases(analysis.severity_cases || []);
  renderThemes(analysis.keywords || [], analysis.clusters || {});
}

function renderAll() {
  renderJobList();
  renderMetrics();
  renderJobBanner();
  renderResultsHeader();
  renderAnalysis();
  renderPosts();
  renderCommentTree();
  renderAuthors();
}

function activateTab(name) {
  state.activeTab = name;
  for (const tab of $$(".tab")) {
    const active = tab.dataset.tab === name;
    tab.classList.toggle("is-active", active);
    tab.setAttribute("aria-selected", String(active));
  }
  $("#overviewPanel").hidden = name !== "overview";
  $("#themesPanel").hidden = name !== "themes";
  $("#postsPanel").hidden = name !== "posts";
  $("#commentsPanel").hidden = name !== "comments";
  $("#authorsPanel").hidden = name !== "authors";
  if (name === "overview" || name === "themes") renderAnalysis();
  if (name === "comments") renderCommentTree();
  if (name === "authors") renderAuthors();
}

async function loadThreadData(threadId, version) {
  try {
    const jobId = state.selectedJobId;
    const encoded = encodeURIComponent(threadId);
    const snapshot = await api(`/jobs/${encodeURIComponent(jobId)}/threads/${encoded}`);
    if (version !== state.threadVersion || threadId !== state.selectedThreadId || jobId !== state.selectedJobId) return;
    state.comments = snapshot.comments || [];
    state.commentTotal = state.comments.length;
    state.authors = snapshot.authors || [];
    state.authorTotal = state.authors.length;
    renderCommentTree();
    renderAuthors();
  } catch (error) {
    if (version === state.threadVersion) showToast(error.message, true);
  }
}

async function selectThread(threadId) {
  state.selectedThreadId = threadId;
  state.comments = [];
  state.commentTotal = 0;
  state.authors = [];
  state.authorTotal = 0;
  state.authorFilter = null;
  $("#commentSearch").value = "";
  state.threadVersion += 1;
  const version = state.threadVersion;
  renderPosts();
  renderCommentTree();
  renderAuthors();
  await loadThreadData(threadId, version);
}

async function loadThreadsForJob(jobId, { selectFirst = false } = {}) {
  const payload = await api(`/threads?job_id=${encodeURIComponent(jobId)}&limit=500`);
  if (jobId !== state.selectedJobId) return;
  state.threads = payload.items || [];
  const selectedStillExists = state.threads.some((item) => item.id === state.selectedThreadId);
  if (!selectedStillExists) {
    state.selectedThreadId = null;
    state.comments = [];
    state.commentTotal = 0;
    state.authors = [];
    state.authorTotal = 0;
  }
  renderAll();
  if ((selectFirst || !selectedStillExists) && state.threads.length && !state.selectedThreadId) {
    await selectThread(state.threads[0].id);
  }
}

function applyAnalysisPayload(payload) {
  state.analysisStatus = payload?.status || null;
  state.analysis = payload?.result || null;
  state.analysisError = payload?.error || null;
  state.analysisVersion = payload?.analysis_version || "历史分析";
}

function startPolling(jobId) {
  window.clearTimeout(state.pollTimer);
  const tick = async () => {
    if (state.selectedJobId !== jobId) return;
    try {
      const [job, analysisPayload] = await Promise.all([
        api(`/jobs/${encodeURIComponent(jobId)}`),
        api(`/jobs/${encodeURIComponent(jobId)}/analysis`),
      ]);
      if (state.selectedJobId !== jobId) return;
      state.selectedJob = job;
      applyAnalysisPayload(analysisPayload);
      const jobIndex = state.jobs.findIndex((item) => item.id === jobId);
      if (jobIndex >= 0) state.jobs[jobIndex] = job;
      else state.jobs.unshift(job);
      await loadThreadsForJob(jobId);
      if (state.selectedJobId !== jobId) return;
      renderAll();
      if (["PENDING", "RUNNING", "ANALYZING"].includes(job.status)) {
        state.pollTimer = window.setTimeout(tick, 1800);
      } else {
        await refreshJobs();
        if (state.selectedJobId !== jobId) return;
        renderAll();
        showToast(job.status === "FAILED" ? "采集失败，请查看错误信息。" : "采集任务已结束。", job.status === "FAILED");
      }
    } catch (error) {
      showToast(error.message, true);
      state.pollTimer = window.setTimeout(tick, 3500);
    }
  };
  state.pollTimer = window.setTimeout(tick, 900);
}

async function selectJob(jobId) {
  window.clearTimeout(state.pollTimer);
  state.selectedJobId = jobId;
  state.selectedJob = null;
  state.threads = [];
  state.selectedThreadId = null;
  state.comments = [];
  state.commentTotal = 0;
  state.authors = [];
  state.authorTotal = 0;
  state.analysis = null;
  state.analysisStatus = null;
  state.analysisError = null;
  state.authorFilter = null;
  state.threadVersion += 1;
  $("#entityFilter").value = "all";
  state.selectionVersion += 1;
  const version = state.selectionVersion;
  renderAll();
  $("#threadList").replaceChildren(makeLoadingRows());
  try {
    const [job, threadPayload, analysisPayload] = await Promise.all([
      api(`/jobs/${encodeURIComponent(jobId)}`),
      api(`/threads?job_id=${encodeURIComponent(jobId)}&limit=500`),
      api(`/jobs/${encodeURIComponent(jobId)}/analysis`),
    ]);
    if (version !== state.selectionVersion || state.selectedJobId !== jobId) return;
    state.selectedJob = job;
    state.threads = threadPayload.items || [];
    applyAnalysisPayload(analysisPayload);
    activateTab("overview");
    renderAll();
    if (state.threads.length) await selectThread(state.threads[0].id);
    if (["PENDING", "RUNNING", "ANALYZING"].includes(job.status)) startPolling(jobId);
  } catch (error) {
    if (version === state.selectionVersion) showToast(error.message, true);
  }
}

function collectionPayload(keywords, query, keywordOperator) {
  return {
    keywords,
    keyword_operator: keywordOperator,
    query,
  };
}

async function createAndSelectJob(payload, path = "/jobs") {
  const result = await api(path, {
    method: "POST",
    body: JSON.stringify(payload),
  });
  await refreshJobs();
  await selectJob(result.job_id);
  return result;
}

async function submitCollection(event) {
  event.preventDefault();
  const keyword = $("#keyword").value.trim();
  const keywords = parseKeywords(keyword);
  const query = $("#actualQuery").value.trim();
  if (!keywords.length || !query) {
    showToast("请先输入研究关键词和实际 Reddit 搜索式。", true);
    return;
  }
  if (keywords.length > 3) {
    showToast("每个任务最多允许 3 个关键词或关键词短语，请用逗号分隔。", true);
    return;
  }

  const payload = collectionPayload(keywords, query, $("#keywordOperator").value);
  payload.source = $("#collectionSource").value;
  if (payload.source === "reddit_safari") {
    const community = $("#safariCommunity").value.trim().replace(/^r\//i, "");
    if (community && !/^[a-z0-9_]{2,21}$/i.test(community)) {
      showToast("请输入一个 Reddit 社区名，例如 r/Toyota。", true);
      return;
    }
    if (community) payload.subreddits = [community];
  }

  const button = $("#submitJob");
  const original = button.textContent;
  button.disabled = true;
  button.textContent = "正在创建…";
  try {
    await createAndSelectJob(payload);
    showToast("采集任务已创建，结果会自动刷新。 ");
  } catch (error) {
    showToast(error.message, true);
  } finally {
    button.textContent = original;
    renderRuntime();
  }
}

function registerWebMCP() {
  const context = document.modelContext;
  if (!context?.registerTool) return;
  const lifecycle = new AbortController();
  try {
    void Promise.resolve(
      context.registerTool(
        {
          name: "create_reddit_vehicle_analysis",
          title: "创建 Reddit 车型分析",
          description: "使用 1 到 3 个汽车研究关键词创建采集与分析任务，并在当前页面显示任务进度和结果。",
          inputSchema: {
            type: "object",
            properties: {
              keywords: {
                type: "array",
                minItems: 1,
                maxItems: 3,
                uniqueItems: true,
                items: { type: "string", minLength: 1, maxLength: 100 },
              },
              operator: { type: "string", enum: ["AND", "OR"], default: "AND" },
            },
            required: ["keywords"],
            additionalProperties: false,
          },
          annotations: { readOnlyHint: false, untrustedContentHint: true },
          async execute(input) {
            const keywords = Array.isArray(input?.keywords)
              ? [...new Set(input.keywords.map((item) => String(item).trim()).filter(Boolean))]
              : [];
            if (!keywords.length || keywords.length > 3) {
              throw new Error("keywords 必须包含 1 到 3 个非空关键词。 ");
            }
            const operator = input?.operator === "OR" ? "OR" : "AND";
            const value = keywords.join("，");
            const query = buildRedditQuery(value, operator);
            $("#keyword").value = value;
            $("#keywordOperator").value = operator;
            $("#actualQuery").value = query;
            state.queryWasEdited = false;
            const result = await createAndSelectJob(
              collectionPayload(keywords, query, operator)
            );
            return { job_id: result.job_id, status: result.status, query };
          },
        },
        { signal: lifecycle.signal }
      )
    ).catch(() => undefined);
  } catch (_error) {
    // WebMCP is optional and feature-detected; the visible UI remains primary.
  }
}

function bindEvents() {
  $("#collectionForm").addEventListener("submit", submitCollection);
  $("#collectionSource").addEventListener("change", renderRuntime);
  $("#demoJob").addEventListener("click", async () => {
    const button = $("#demoJob");
    button.disabled = true;
    try {
      await createAndSelectJob({}, "/jobs/demo");
    } catch (error) {
      showToast(error.message, true);
    } finally {
      button.disabled = false;
    }
  });
  $("#entityFilter").addEventListener("change", () => {
    if (state.analysis) renderProducts(state.analysis);
  });
  $("#clearSeverityFilter").addEventListener("click", () => {
    renderSeverityCases(state.analysis?.severity_cases);
  });
  $("#keyword").addEventListener("input", (event) => {
    if (!state.queryWasEdited) {
      $("#actualQuery").value = buildRedditQuery(event.target.value, $("#keywordOperator").value);
    }
  });
  $("#keywordOperator").addEventListener("change", () => {
    if (!state.queryWasEdited) {
      $("#actualQuery").value = buildRedditQuery($("#keyword").value, $("#keywordOperator").value);
    }
  });
  $("#actualQuery").addEventListener("input", () => {
    state.queryWasEdited = true;
  });
  $("#resetQuery").addEventListener("click", () => {
    state.queryWasEdited = false;
    $("#actualQuery").value = buildRedditQuery($("#keyword").value, $("#keywordOperator").value);
  });
  for (const chip of $$(".example-chip")) {
    chip.addEventListener("click", () => {
      $("#keyword").value = chip.dataset.keyword;
      state.queryWasEdited = false;
      $("#actualQuery").value = buildRedditQuery(chip.dataset.keyword, $("#keywordOperator").value);
      $("#keyword").focus();
    });
  }
  $("#refreshJobs").addEventListener("click", async () => {
    try {
      await refreshJobs({ selectFirst: !state.selectedJobId });
      showToast("任务列表已刷新。 ");
    } catch (error) {
      showToast(error.message, true);
    }
  });
  $("#threadFilter").addEventListener("change", renderThreadList);
  for (const tab of $$(".tab")) {
    tab.addEventListener("click", () => activateTab(tab.dataset.tab));
  }
  let searchTimer = null;
  $("#commentSearch").addEventListener("input", () => {
    window.clearTimeout(searchTimer);
    searchTimer = window.setTimeout(renderCommentTree, 180);
  });
  $("#clearAuthorFilter").addEventListener("click", () => {
    state.authorFilter = null;
    renderCommentTree();
  });
}

async function initialize() {
  bindEvents();
  registerWebMCP();
  $("#actualQuery").value = buildRedditQuery($("#keyword").value, $("#keywordOperator").value);
  await loadRuntime();
  try {
    await refreshJobs({ selectFirst: true });
  } catch (error) {
    showToast(error.message, true);
  }
}

initialize();
