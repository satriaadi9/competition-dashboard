// Draws every [data-chart] from the JSON next to it. One accent colour; last year is grey.
(function () {
  "use strict";
  const INK = "#191919", INK2 = "#5d6269", GRID = "#e7e7e7", AXIS = "#c2c2c2";
  const MARK = "#257de0", MUTED = "#868d95", SECOND = "#f47230", SURFACE = "#ffffff";
  const RAMP = ["#e6f1fe", "#b6d5f8", "#84b9f3", "#519ced", "#257de0", "#1b64be", "#0f4a96"];
  const SOLID = "path://M0 0h26v3h-26z", DASHED = "path://M0 0h7v3h-7z M9.500 0h7v3h-7z M19 0h7v3h-7z";
  const FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif';

  const escape = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const swatch = (c) => `<span style="display:inline-block;width:9px;height:9px;border-radius:2px;background:${c};margin-right:6px"></span>`;
  const base = {
    animation: false,
    textStyle: { fontFamily: FONT, color: INK },
    tooltip: { backgroundColor: "#fff", borderColor: AXIS, borderWidth: 1, padding: [6, 10], textStyle: { color: INK, fontSize: 13 }, extraCssText: "box-shadow:none;border-radius:4px" },
  };
  const plainAxis = { axisLabel: { show: false }, splitLine: { show: false } }; // when every mark carries its own number
  const reference = (line) => line && { silent: true, symbol: "none", animation: false, lineStyle: { color: INK2, type: [6, 4], width: 1.5 }, label: { formatter: line.name, position: "start", color: INK2, fontSize: 12 }, data: [{ xAxis: line.value }] };
  const row = (color, value, name) => `<br>${swatch(color)}<b>${value}</b> ${escape(name)}`;
  const valueAxis = (extra) => ({ type: "value", minInterval: 1, splitLine: { lineStyle: { color: GRID } }, axisLine: { show: false }, axisTick: { show: false }, axisLabel: { color: INK2 }, ...extra });
  const nameAxis = (data, extra) => ({ type: "category", data, axisLine: { lineStyle: { color: AXIS } }, axisTick: { show: false }, axisLabel: { color: INK, interval: 0 }, ...extra });
  const clip = (t, n) => (t.length > n ? t.slice(0, n - 1) + "…" : t);

  const builders = {
    columns(s) {
      const two = s.series.length > 1;
      return {
        height: 260,
        option: {
          ...base,
          tooltip: {
            ...base.tooltip, trigger: "axis", axisPointer: { type: "shadow", shadowStyle: { color: "rgba(0,0,0,.04)" } },
            formatter: (items) => escape(items[0].name.split("\n")[0]) + items.map((i) => row(i.color, i.value === undefined || i.value === null ? "no data" : i.value, i.seriesName)).join(""),
          },
          legend: two ? { left: 0, top: 0, itemWidth: 10, itemHeight: 10, textStyle: { color: INK2 } } : undefined,
          grid: { left: 4, right: 8, top: two ? 38 : 20, bottom: 4, containLabel: true },
          xAxis: nameAxis(s.categories.map((c, i) => (s.series.every((x) => x.data[i] === null) ? c + "\nno data" : c)), { axisLabel: { color: INK2, hideOverlap: true } }),
          yAxis: valueAxis(s.labels ? plainAxis : {}),
          series: s.series.map((x, i) => ({
            name: x.name, type: "bar", data: x.data, barMaxWidth: 22, barGap: "12%",
            itemStyle: { color: x.muted ? MUTED : x.second ? SECOND : MARK, borderRadius: [4, 4, 0, 0] },
            label: { show: !!s.labels || i === s.series.length - 1, position: "top", color: INK, fontSize: 12, formatter: (p) => (p.value === null || p.value === undefined ? "" : p.value) },
          })),
        },
      };
    },
    bars(s) {
      const end = s.percent ? "%" : "", text = (v) => v.toFixed(s.decimals || 0) + end;
      return {
        height: (s.line ? 30 : 10) + s.categories.length * 28,
        option: {
          ...base,
          tooltip: { ...base.tooltip, trigger: "item", formatter: (p) => `${escape(p.name)}<br><b>${text(p.value)}</b> ${escape(s.name.toLowerCase())}<br>${escape((s.notes || [])[p.dataIndex] || "")}` },
          grid: { left: 16, right: 44, top: s.line ? 24 : 4, bottom: 4, containLabel: true },
          xAxis: valueAxis({ ...plainAxis, max: s.percent ? 100 : undefined }),
          yAxis: nameAxis(s.categories, { inverse: true, axisLabel: { color: INK, interval: 0, formatter: (t) => clip(t, 38) } }),
          series: [{ type: "bar", data: s.data.map((v, i) => (s.faded && s.faded[i] ? { value: v, itemStyle: { color: MUTED } } : v)), markLine: reference(s.line), barMaxWidth: 16, itemStyle: { color: MARK, borderRadius: [0, 4, 4, 0] }, label: { show: true, position: "right", color: INK, formatter: (p) => text(p.value) } }],
        },
      };
    },
    dumbbell(s) {
      return {
        height: 60 + s.categories.length * 26,
        option: {
          ...base,
          tooltip: { ...base.tooltip, trigger: "axis", axisPointer: { type: "shadow", shadowStyle: { color: "rgba(0,0,0,.04)" } },
            formatter: (items) => { const i = items[0].dataIndex; return escape(s.categories[i]) + row(MUTED, s.before[i], s.before_name) + row(MARK, s.data[i], s.name) + `<br>${escape(s.notes[i])}`; } },
          legend: { left: 0, top: 0, itemWidth: 10, itemHeight: 10, textStyle: { color: INK2 }, data: [s.before_name, s.name] },
          grid: { left: 10, right: 24, top: 34, bottom: 4, containLabel: true },
          xAxis: valueAxis(),
          yAxis: nameAxis(s.categories, { inverse: true }),
          series: [
            { type: "custom", silent: true, z: 1, data: s.categories.map((_, i) => [s.before[i], i, s.data[i]]), encode: { x: [0, 2], y: 1 },
              renderItem: (_, api) => { const a = api.coord([api.value(0), api.value(1)]), b = api.coord([api.value(2), api.value(1)]); return { type: "line", shape: { x1: a[0], y1: a[1], x2: b[0], y2: b[1] }, style: { stroke: AXIS, lineWidth: 2 } }; } },
            { name: s.before_name, type: "scatter", data: s.before, symbolSize: 11, z: 2, itemStyle: { color: MUTED, borderColor: SURFACE, borderWidth: 2, opacity: 1 } },
            { name: s.name, type: "scatter", data: s.data, symbolSize: 13, z: 3, itemStyle: { color: MARK, borderColor: SURFACE, borderWidth: 2, opacity: 1 } },
          ],
        },
      };
    },
    lines(s) {
      const line = (name, data, color, extra) => ({ name, type: "line", data, symbol: "circle", symbolSize: 8, lineStyle: { color, width: 2 }, itemStyle: { color, borderColor: SURFACE, borderWidth: 2 }, ...extra });
      const last = s.categories.length - 1;
      const end = { endLabel: { show: true, color: INK, formatter: (p) => p.value }, labelLayout: { moveOverlap: "shiftY" } };
      const band = { type: "line", stack: "range", symbol: "none", silent: true, lineStyle: { opacity: 0 }, z: 1 };
      return {
        height: 340,
        option: {
          ...base,
          tooltip: { ...base.tooltip, trigger: "axis", axisPointer: { type: "line", lineStyle: { color: AXIS } },
            formatter: (items) => { const i = items[0].dataIndex; return escape(s.categories[i]) + (s.reported[i] === null ? "" : row(MARK, s.reported[i], s.names.reported)) + row(MARK, `${s.expected[i]} (${s.low[i]} to ${s.high[i]})`, s.names.expected) + row(MUTED, s.last[i], s.names.last); } },
          legend: { left: 0, top: 0, itemWidth: 26, itemHeight: 3, itemGap: 18, itemStyle: { borderWidth: 0 }, textStyle: { color: INK2 }, data: [{ name: s.names.last, icon: SOLID }, { name: s.names.reported, icon: SOLID }, { name: s.names.expected, icon: DASHED }] },
          grid: { left: 4, right: 40, top: 40, bottom: 4, containLabel: true },
          xAxis: nameAxis(s.categories, { boundaryGap: false, axisLabel: { color: INK2 } }),
          yAxis: valueAxis(),
          series: [
            { ...band, data: s.low }, { ...band, data: s.high.map((h, i) => h - s.low[i]), areaStyle: { color: MARK, opacity: 0.1 } },
            line(s.names.last, s.last, MUTED, { z: 2, ...end }),
            line(s.names.expected, s.expected, MARK, { z: 3, lineStyle: { color: MARK, width: 2, type: [6, 4] }, ...end }),
            line(s.names.reported, s.reported, MARK, { z: 4, label: { show: true, position: "bottom", color: INK, formatter: (p) => (p.value !== null && (p.dataIndex === last || s.reported[p.dataIndex + 1] === null) ? p.value : "") } }),
          ],
        },
      };
    },
    heatmap(s) {
      const max = Math.max(1, ...s.cells.map((c) => c[2]));
      return {
        height: 124 + s.rows.length * 27,
        option: {
          ...base,
          tooltip: { ...base.tooltip, trigger: "item", formatter: (p) => `<b>${escape(s.rows[p.value[1]])}, ${escape(s.columns[p.value[0]])}</b><br>${escape(p.value[3])}` },
          grid: { left: 10, right: 4, top: 48, bottom: 4, containLabel: true },
          xAxis: nameAxis(s.columns, { position: "top", axisLine: { show: false }, axisLabel: { color: INK2, interval: 0, width: 96, overflow: "break", lineHeight: 14, fontSize: 12 } }),
          yAxis: nameAxis(s.rows, { inverse: true, axisLine: { show: false } }),
          visualMap: { show: true, type: "continuous", calculable: false, orient: "horizontal", right: 4, top: 0, itemWidth: 10, itemHeight: 120, text: [max + (s.percent ? "%" : ""), `${s.unit}: 0${s.percent ? "%" : ""}`], textStyle: { color: INK2, fontSize: 12 }, hoverLink: false, min: 0, max, dimension: 2, inRange: { color: RAMP } },
          series: [{ type: "heatmap", data: s.cells.map((c) => ({ value: c, label: { color: c[2] / max > 0.66 ? "#fff" : INK } })), label: { show: true, fontSize: 12, formatter: (p) => p.value[2] + (s.percent ? "%" : "") }, itemStyle: { borderColor: SURFACE, borderWidth: 2, borderRadius: 3 } }],
        },
      };
    },
  };

  function draw(root) {
    root.querySelectorAll("[data-chart]").forEach((el) => {
      if (el.dataset.drawn) return;
      const spec = JSON.parse(document.getElementById(el.dataset.chart).textContent);
      const { height, option } = builders[spec.type](spec);
      el.style.height = height + "px";
      el.dataset.drawn = "1";
      const chart = echarts.init(el, null, { renderer: "svg" });
      chart.setOption(option);
      new ResizeObserver(() => el.isConnected ? chart.resize() : chart.dispose()).observe(el);
    });
  }

  document.addEventListener("DOMContentLoaded", () => draw(document));
  document.addEventListener("htmx:afterSettle", () => draw(document));
  document.addEventListener("submit", (event) => {
    const question = event.target.dataset.confirm;
    if (question && !window.confirm(question)) event.preventDefault();
  });
  document.addEventListener("click", (event) => {
    if (event.target.closest("[data-print]")) window.print();
    const opener = event.target.closest("[data-open]");
    if (opener && !event.metaKey && !event.ctrlKey) { event.preventDefault(); document.getElementById(opener.dataset.open).showModal(); }
    if (event.target.closest("[data-close]")) event.target.closest("dialog").close();
    const copy = event.target.closest("[data-copy]");
    if (copy) {
      const box = document.getElementById(copy.dataset.copy), done = () => { copy.textContent = "Copied"; setTimeout(() => { copy.textContent = "Copy"; }, 2000); };
      box.select();
      if (navigator.clipboard) navigator.clipboard.writeText(box.value).then(done, () => {});
    }
    if (event.target.closest("[data-stay]")) fetch(document.body.dataset.keep).then((r) => { if (r.status === 204) { seen(); idle.close(); } else location.reload(); }, () => {});
  });

  // The server ends the session after some time without a request. Warn 2 minutes before, in every open tab.
  const limit = Number(document.body.dataset.idle) * 1000, idle = document.getElementById("idle");
  const seen = () => localStorage.setItem("seen", Date.now());
  if (limit && idle) {
    seen();
    document.addEventListener("htmx:afterRequest", seen);
    setInterval(() => {
      const left = limit - (Date.now() - Number(localStorage.getItem("seen")));
      if (left <= -2000) location.reload();
      else if (left < 120000 && !idle.open) idle.showModal();
      else if (left >= 120000 && idle.open) idle.close();
    }, 5000);
  }

  // Charts are drawn for the screen width, so redraw them for paper.
  const fit = () => document.querySelectorAll("[data-chart]").forEach((el) => { const c = echarts.getInstanceByDom(el); if (c) c.resize(); });
  window.addEventListener("beforeprint", () => { document.querySelectorAll("[data-chart]").forEach((el) => { el.style.maxWidth = "680px"; }); fit(); });
  window.addEventListener("afterprint", () => { document.querySelectorAll("[data-chart]").forEach((el) => { el.style.maxWidth = ""; }); fit(); });
})();
