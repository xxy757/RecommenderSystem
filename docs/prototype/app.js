/* ==========================================================================
   StockAdvisor macOS Interactive Prototype Controller
   ========================================================================== */

(function () {
  const DB = window.MOCK_DB;

  const state = {
    view: "market",
    theme: "dark",
    date: "2026-12-09",
    alertsOpen: true,
    alertFilter: "all",
    poolTab: "limit_up",
    poolSort: { key: "board_height", dir: -1 },
    historyDays: 40,
    sectorKind: "concept",
    sectorSearch: "",
    sectorSort: { key: "main_net_inflow", dir: -1 },
    selectedSectorCode: "BK1042",
    focusFilter: "all",
    selectedFocusCode: "002948",
    largeOnly: false,
    recDate: "2026-12-08",
    alphaRightTab: "top20",
    liveSimTimer: null,
    cmdkIndex: 0
  };

  const charts = {};

  /* ---------- Utilities ---------- */
  function cssVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }
  function fmtYi(yuan) {
    if (!yuan) return "—";
    const abs = Math.abs(yuan);
    const sign = yuan < 0 ? "-" : "";
    if (abs >= 1e8) return sign + (abs / 1e8).toFixed(2) + "亿";
    if (abs >= 1e4) return sign + (abs / 1e4).toFixed(0) + "万";
    return sign + abs.toFixed(0);
  }
  function fmtPct(v) {
    const sign = v > 0 ? "+" : "";
    return sign + v.toFixed(2) + "%";
  }
  function pctClass(v) {
    return v > 0 ? "up" : v < 0 ? "down" : "muted";
  }
  let toastTimer = null;
  function showToast(msg) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), 2200);
  }

  function ensureChart(id) {
    if (typeof window.echarts === "undefined") {
      const dom = document.getElementById(id);
      if (dom && !dom.dataset.fallback) {
        dom.dataset.fallback = "1";
        dom.innerHTML = '<div style="height:100%;display:grid;place-items:center;color:var(--sa-text-muted);font-size:11.5px;">ECharts CDN 离线未加载，请联网打开以查看交互曲线</div>';
      }
      return null;
    }
    const dom = document.getElementById(id);
    if (!dom) return null;
    if (!charts[id]) {
      charts[id] = window.echarts.init(dom);
    }
    return charts[id];
  }

  function resizeActiveCharts() {
    requestAnimationFrame(() => {
      Object.values(charts).forEach((ch) => {
        if (ch) ch.resize();
      });
    });
  }

  /* ---------- Topbar & Health ---------- */
  function renderTopTickers() {
    const ov = DB.overviews[state.date];
    const html = ov.indices.map((idx) => (
      `<div class="ticker-item">
        <span class="t-name">${idx.name.replace("指数", "").replace("成指", "")}</span>
        <span class="t-val mono">${idx.price.toLocaleString("en-US", { minimumFractionDigits: 2 })}</span>
        <span class="mono ${pctClass(idx.pct_change)}">${fmtPct(idx.pct_change)}</span>
      </div>`
    )).join("") +
      `<div class="ticker-item">
        <span class="t-name">两市成交</span>
        <span class="t-val mono">${(ov.total_amount_yi / 10000).toFixed(2)}万亿</span>
        <span class="mono up">+${ov.amount_delta_pct.toFixed(1)}%</span>
      </div>`;
    document.getElementById("topTickers").innerHTML = html;

    const isReplay = state.date !== "2026-12-09";
    document.getElementById("topbar").classList.toggle("is-replay", isReplay);
    document.getElementById("dateSwitcher").classList.toggle("is-replay", isReplay);
  }

  function renderHealthPopover() {
    const h = DB.health;
    const provRows = h.providers.map((p) => (
      `<div class="health-row">
        <span style="display:inline-flex;align-items:center;gap:6px;">
          <span class="status-pip pip-ok"></span>${p.name}
        </span>
        <span class="mono secondary">${p.last_latency_ms}ms</span>
      </div>`
    )).join("");
    document.getElementById("healthContent").innerHTML = `
      <div class="health-row"><span class="secondary">交易时段 / 日期</span><span class="mono">${h.phase} · ${h.trade_date}</span></div>
      <div class="health-row"><span class="secondary">Go RSS / 协程</span><span class="mono">${h.mem_alloc_mb} MB · ${h.goroutines} goroutines</span></div>
      <div class="health-row"><span class="secondary">热快照 / L3 焦点池</span><span class="mono">${h.hot_quotes_count} 股 · ${h.focus_pool_count} 焦点</span></div>
      ${provRows}
    `;
  }

  /* ---------- Right Alert Radar ---------- */
  function renderAlerts() {
    const list = state.alertFilter === "focus"
      ? DB.alerts.filter((a) => a.focus)
      : DB.alerts;

    const pipMap = { seal: "pip-gold", broken: "pip-warn", rocket: "pip-up", delta: "pip-tech" };
    const textMap = { seal: "gold", broken: "warn", rocket: "up", delta: "tech" };

    document.getElementById("alertsList").innerHTML = list.map((a) => `
      <div class="alert-row" data-jump-code="${a.code}">
        <div class="alert-top">
          <span class="alert-type ${textMap[a.type] || ""}">
            <span class="status-pip ${pipMap[a.type] || "pip-tech"}"></span>${a.label}
          </span>
          <span class="mono muted" style="font-size:10px;">${a.time}</span>
        </div>
        <div class="alert-mid">
          <span style="font-weight:600;">${a.name} <span class="mono muted" style="font-weight:400;font-size:10.5px;">${a.code}</span></span>
          <span class="mono ${pctClass(a.pct)}">${fmtPct(a.pct)}</span>
        </div>
        <div class="alert-detail">${a.detail}</div>
      </div>
    `).join("");
  }

  /* ---------- Workbench 1: Market Overview ---------- */
  function renderMarket() {
    const ov = DB.overviews[state.date];
    const upPct = ((ov.up_count / ov.total_stocks) * 100).toFixed(1);
    const flatPct = ((ov.flat_count / ov.total_stocks) * 100).toFixed(1);
    const downPct = (100 - parseFloat(upPct) - parseFloat(flatPct)).toFixed(1);

    document.getElementById("marketKpis").innerHTML = `
      <div class="kpi-box gold-accent">
        <div class="kpi-top"><span>综合情绪指数</span><span class="badge gold">${ov.cycle_label}</span></div>
        <div class="kpi-main mono gold">${ov.sentiment_score.toFixed(1)}</div>
        <div class="kpi-meta"><span>较前日收盘</span><span class="mono up">+${ov.sentiment_delta.toFixed(1)}</span></div>
      </div>
      <div class="kpi-box">
        <div class="kpi-top"><span>全市场涨跌分布</span><span class="mono muted">${ov.total_stocks} 只</span></div>
        <div class="kpi-main mono"><span class="up">${ov.up_count}</span> <span class="muted" style="font-size:13px">/</span> <span class="down">${ov.down_count}</span></div>
        <div class="breadth-bar">
          <div style="width:${upPct}%;background:var(--sa-up)"></div>
          <div style="width:${flatPct}%;background:var(--sa-text-muted)"></div>
          <div style="width:${downPct}%;background:var(--sa-down)"></div>
        </div>
      </div>
      <div class="kpi-box">
        <div class="kpi-top"><span>真实涨停 / 炸板</span><span class="warn mono">炸板率 ${ov.blink_rate.toFixed(1)}%</span></div>
        <div class="kpi-main mono"><span class="up">${ov.limit_up_count}</span> <span class="muted" style="font-size:13px">/</span> <span class="warn">${ov.broken_count}</span></div>
        <div class="kpi-meta"><span>真实跌停 ${ov.limit_down_count} 家</span><span class="mono muted">L2 权威池</span></div>
      </div>
      <div class="kpi-box">
        <div class="kpi-top"><span>连板高度 · 昨涨停溢价</span><span class="badge gold mono">${ov.max_board_height} 板龙头</span></div>
        <div class="kpi-main mono ${pctClass(ov.prev_zt_avg_pct)}">${fmtPct(ov.prev_zt_avg_pct)}</div>
        <div class="kpi-meta"><span>两市成交额</span><span class="mono">${(ov.total_amount_yi / 10000).toFixed(2)} 万亿</span></div>
      </div>
    `;

    // Distribution Histogram Chart
    const ch = ensureChart("chartDistribution");
    if (ch) {
      const cUp = cssVar("--sa-up");
      const cDown = cssVar("--sa-down");
      const cGold = cssVar("--sa-gold");
      const cMuted = cssVar("--sa-text-muted");
      const cBorder = cssVar("--sa-border");
      ch.setOption({
        animationDuration: 240,
        grid: { left: 32, right: 12, top: 22, bottom: 26 },
        tooltip: {
          trigger: "axis",
          axisPointer: { type: "shadow" },
          backgroundColor: cssVar("--sa-bg-panel"),
          borderColor: cssVar("--sa-border-strong"),
          textStyle: { color: cssVar("--sa-text-primary"), fontSize: 11.5 }
        },
        xAxis: {
          type: "category",
          data: ov.distribution.map((d) => d.label),
          axisLine: { lineStyle: { color: cBorder } },
          axisTick: { show: false },
          axisLabel: { color: cMuted, fontSize: 10.5, fontFamily: "JetBrains Mono" }
        },
        yAxis: {
          type: "value",
          splitLine: { lineStyle: { color: cBorder, type: "dashed" } },
          axisLabel: { color: cMuted, fontSize: 10, fontFamily: "JetBrains Mono" }
        },
        series: [{
          type: "bar",
          barMaxWidth: 26,
          data: ov.distribution.map((d) => ({
            value: d.count,
            itemStyle: {
              borderRadius: [2, 2, 0, 0],
              color: d.type === "gold" ? cGold : d.type === "up" ? cUp : d.type === "down" ? cDown : cMuted
            }
          })),
          label: { show: true, position: "top", color: cMuted, fontSize: 10, fontFamily: "JetBrains Mono" }
        }]
      }, true);
    }

    // Board Height Ladder
    const tiers = new Map();
    DB.pools.limit_up.forEach((item) => {
      const h = item.board_height;
      if (!tiers.has(h)) tiers.set(h, []);
      tiers.get(h).push(item);
    });
    const sortedHeights = Array.from(tiers.keys()).sort((a, b) => b - a);
    document.getElementById("boardLadder").innerHTML = `<div class="ladder-list">` +
      sortedHeights.map((h) => `
        <div class="ladder-row">
          <span class="ladder-tier mono ${h >= 4 ? "high" : ""}">${h === 1 ? "首板" : h + " 板"}</span>
          <div class="ladder-chips">
            ${tiers.get(h).map((s) => `
              <button class="stock-chip" type="button" data-jump-code="${s.code}">
                <strong>${s.name}</strong>
                <small class="mono">${s.first_board_time.slice(0, 5)} · ${fmtYi(s.seal_amount_yuan)}</small>
              </button>
            `).join("")}
          </div>
        </div>
      `).join("") + `</div>`;

    renderPoolTable();
  }

  function renderPoolTable() {
    const raw = [...(DB.pools[state.poolTab] || [])];
    const { key, dir } = state.poolSort;
    raw.sort((a, b) => ((a[key] || 0) - (b[key] || 0)) * dir);
    document.getElementById("poolCountLabel").textContent = `共 ${raw.length} 只（演示样本）`;
    document.getElementById("poolTableBody").innerHTML = raw.map((r) => `
      <tr data-jump-code="${r.code}">
        <td><strong>${r.name}</strong> <span class="mono muted">${r.code}</span></td>
        <td class="num mono">${r.price.toFixed(2)}</td>
        <td class="num mono ${pctClass(r.pct_change)}">${fmtPct(r.pct_change)}</td>
        <td class="num mono ${r.board_height >= 4 ? "gold" : ""}">${r.board_height ? r.board_height + "板" : "—"}</td>
        <td class="num mono ${r.seal_amount_yuan > 0 ? "gold" : "muted"}">${fmtYi(r.seal_amount_yuan)}</td>
        <td class="num mono secondary">${r.first_board_time}</td>
        <td class="num mono ${r.open_count > 0 ? "warn" : "muted"}">${r.open_count}</td>
        <td class="num mono secondary">${r.turnover_rate.toFixed(1)}%</td>
        <td><span class="badge">${r.industry}</span></td>
      </tr>
    `).join("");
  }

  /* ---------- Workbench 2: Market Sentiment ---------- */
  function renderSentiment() {
    const cGold = cssVar("--sa-gold");
    const cUp = cssVar("--sa-up");
    const cWarn = cssVar("--sa-warn");
    const cTech = cssVar("--sa-tech");
    const cMuted = cssVar("--sa-text-muted");
    const cBorder = cssVar("--sa-border");
    const cPanel = cssVar("--sa-bg-panel");
    const cText = cssVar("--sa-text-primary");

    const ch1 = ensureChart("chartIntradaySentiment");
    if (ch1) {
      const pts = DB.intradaySentiment;
      ch1.setOption({
        animationDuration: 260,
        tooltip: {
          trigger: "axis",
          backgroundColor: cPanel,
          borderColor: cssVar("--sa-border-strong"),
          textStyle: { color: cText, fontSize: 11.5, fontFamily: "JetBrains Mono" }
        },
        legend: {
          top: 0,
          right: 6,
          textStyle: { color: cssVar("--sa-text-secondary"), fontSize: 11 }
        },
        grid: { left: 42, right: 48, top: 30, bottom: 26 },
        xAxis: {
          type: "category",
          data: pts.map((p) => p.t),
          axisLine: { lineStyle: { color: cBorder } },
          axisLabel: { color: cMuted, fontSize: 10.5, fontFamily: "JetBrains Mono" }
        },
        yAxis: [
          {
            type: "value",
            name: "分值 / 家数",
            nameTextStyle: { color: cMuted, fontSize: 10 },
            splitLine: { lineStyle: { color: cBorder, type: "dashed" } },
            axisLabel: { color: cMuted, fontSize: 10, fontFamily: "JetBrains Mono" }
          },
          {
            type: "value",
            name: "上涨家数",
            min: 1500,
            max: 4500,
            nameTextStyle: { color: cMuted, fontSize: 10 },
            splitLine: { show: false },
            axisLabel: { color: cMuted, fontSize: 10, fontFamily: "JetBrains Mono" }
          }
        ],
        series: [
          { name: "情绪指数", type: "line", smooth: true, symbol: "circle", symbolSize: 5, data: pts.map((p) => p.score), lineStyle: { color: cGold, width: 2.2 }, itemStyle: { color: cGold } },
          { name: "涨停家数", type: "line", smooth: true, symbol: "none", data: pts.map((p) => p.zt), lineStyle: { color: cUp, width: 1.8 }, itemStyle: { color: cUp } },
          { name: "炸板率%", type: "line", smooth: true, symbol: "none", data: pts.map((p) => p.blink), lineStyle: { color: cWarn, width: 1.5, type: "dashed" }, itemStyle: { color: cWarn } },
          { name: "上涨家数", type: "line", yAxisIndex: 1, smooth: true, symbol: "none", data: pts.map((p) => p.up), lineStyle: { color: cTech, width: 1.2 }, areaStyle: { color: cTech, opacity: 0.08 }, itemStyle: { color: cTech } }
        ]
      }, true);
    }

    const ch2 = ensureChart("chartHistorySentiment");
    if (ch2) {
      const slice = DB.sentimentHistory.slice(-state.historyDays);
      ch2.setOption({
        animationDuration: 260,
        tooltip: {
          trigger: "axis",
          backgroundColor: cPanel,
          borderColor: cssVar("--sa-border-strong"),
          textStyle: { color: cText, fontSize: 11.5, fontFamily: "JetBrains Mono" }
        },
        legend: { top: 0, right: 6, textStyle: { color: cssVar("--sa-text-secondary"), fontSize: 11 } },
        grid: { left: 42, right: 48, top: 30, bottom: 44 },
        dataZoom: [
          { type: "inside", start: 0, end: 100 },
          { type: "slider", height: 14, bottom: 6, borderColor: cBorder, fillerColor: cssVar("--sa-gold-dim"), handleStyle: { color: cGold } }
        ],
        xAxis: {
          type: "category",
          data: slice.map((d) => d.date),
          axisLine: { lineStyle: { color: cBorder } },
          axisLabel: { color: cMuted, fontSize: 10, fontFamily: "JetBrains Mono" }
        },
        yAxis: [
          { type: "value", name: "最高连板", max: 10, splitLine: { lineStyle: { color: cBorder, type: "dashed" } }, axisLabel: { color: cMuted, fontSize: 10, fontFamily: "JetBrains Mono" }, nameTextStyle: { color: cMuted, fontSize: 10 } },
          { type: "value", name: "昨板溢价%", splitLine: { show: false }, axisLabel: { color: cMuted, fontSize: 10, fontFamily: "JetBrains Mono" }, nameTextStyle: { color: cMuted, fontSize: 10 } }
        ],
        series: [
          {
            name: "最高连板",
            type: "bar",
            barMaxWidth: 14,
            data: slice.map((d) => ({
              value: d.height,
              itemStyle: { color: d.height >= 6 ? cGold : cssVar("--sa-tech"), opacity: 0.8, borderRadius: [2, 2, 0, 0] }
            }))
          },
          {
            name: "昨涨停溢价%",
            type: "line",
            yAxisIndex: 1,
            smooth: true,
            symbol: "none",
            data: slice.map((d) => d.prev_zt_avg_pct),
            lineStyle: { color: cUp, width: 2 },
            itemStyle: { color: cUp }
          }
        ]
      }, true);
    }
  }

  /* ---------- Workbench 3: Sectors & Themes ---------- */
  function renderSectors() {
    const list = [...DB.sectors[state.sectorKind]];
    const filtered = state.sectorSearch
      ? list.filter((s) => s.name.includes(state.sectorSearch))
      : list;
    const { key, dir } = state.sectorSort;
    filtered.sort((a, b) => ((a[key] || 0) - (b[key] || 0)) * dir);

    if (!filtered.find((s) => s.code === state.selectedSectorCode) && filtered.length) {
      state.selectedSectorCode = filtered[0].code;
    }
    const maxFlow = Math.max(...list.map((s) => Math.abs(s.main_net_inflow)), 1);

    document.getElementById("sectorTableBody").innerHTML = filtered.map((s) => {
      const w = Math.min(100, (Math.abs(s.main_net_inflow) / maxFlow) * 100);
      const isPos = s.main_net_inflow >= 0;
      return `
        <tr class="${s.code === state.selectedSectorCode ? "selected" : ""}" data-select-sector="${s.code}">
          <td><strong>${s.name}</strong></td>
          <td class="num mono ${pctClass(s.pct_change)}">${fmtPct(s.pct_change)}</td>
          <td class="num mono">
            <div class="flow-cell">
              <div class="flow-track"><div class="flow-fill" style="width:${w}%;background:${isPos ? "var(--sa-up)" : "var(--sa-down)"}"></div></div>
              <span class="${isPos ? "up" : "down"}">${isPos ? "+" : ""}${s.main_net_inflow.toFixed(1)}亿</span>
            </div>
          </td>
          <td class="num mono ${pctClass(s.super_large)}">${s.super_large > 0 ? "+" : ""}${s.super_large.toFixed(1)}亿</td>
          <td class="num mono ${s.limit_up_count >= 5 ? "gold" : ""}">${s.limit_up_count}</td>
          <td>${s.leader_name} <span class="mono ${pctClass(s.leader_pct)}">${fmtPct(s.leader_pct)}</span></td>
        </tr>
      `;
    }).join("");

    // 5-day Rotation Heatmap
    const days = ["12-03", "12-04", "12-05", "12-08", "12-09"];
    document.getElementById("rotationHeatmap").innerHTML = `
      <table class="heatmap-table">
        <thead><tr><th>主线板块</th>${days.map((d) => `<th class="mono">${d}</th>`).join("")}</tr></thead>
        <tbody>
          ${list.slice(0, 5).map((s) => `
            <tr>
              <td class="hm-name">${s.name}</td>
              ${s.rot.map((v) => {
                const alpha = Math.min(0.42, 0.08 + Math.abs(v) * 0.075).toFixed(2);
                const bg = v >= 0 ? `rgba(229, 72, 77, ${alpha})` : `rgba(46, 184, 138, ${alpha})`;
                const cls = v >= 3 ? "up" : v <= -1 ? "down" : "";
                return `<td><div class="hm-cell ${cls}" style="background:${bg}">${v > 0 ? "+" : ""}${v.toFixed(1)}</div></td>`;
              }).join("")}
            </tr>
          `).join("")}
        </tbody>
      </table>
    `;

    // Selected sector constituents
    const cur = list.find((s) => s.code === state.selectedSectorCode) || list[0];
    if (!cur) return;
    document.getElementById("sectorConstTitle").textContent = `${cur.name} · 成分股与涨停前排`;
    document.getElementById("sectorStocksBody").innerHTML = cur.stocks.map((st) => {
      const fItem = DB.focusStocks.find((x) => x.code === st.code);
      const isStarred = fItem && fItem.tags.includes("watchlist");
      return `
        <tr data-jump-code="${st.code}">
          <td><strong>${st.name}</strong> <span class="mono muted">${st.code}</span></td>
          <td class="num mono">${st.price.toFixed(2)}</td>
          <td class="num mono ${pctClass(st.pct)}">${fmtPct(st.pct)}</td>
          <td class="num mono ${pctClass(st.main)}">${st.main > 0 ? "+" : ""}${st.main.toFixed(2)}亿</td>
          <td><span class="badge ${st.tag.includes("板") ? "gold" : st.tag === "炸板" ? "warn" : ""}">${st.tag}</span></td>
          <td class="num">
            <button class="star-btn ${isStarred ? "starred" : ""}" type="button" data-toggle-star="${st.code}" title="加入/移出 L3 自选池">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="${isStarred ? "currentColor" : "none"}" stroke="currentColor" stroke-width="1.8"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>
            </button>
          </td>
        </tr>
      `;
    }).join("");
  }

  /* ---------- Workbench 4: L3 Focus Monitor ---------- */
  function getFilteredFocusList() {
    if (state.focusFilter === "all") return DB.focusStocks;
    return DB.focusStocks.filter((s) => s.tags.includes(state.focusFilter));
  }

  function renderFocus(flashCode) {
    const list = getFilteredFocusList();
    if (!list.find((s) => s.code === state.selectedFocusCode) && list.length) {
      state.selectedFocusCode = list[0].code;
    }

    document.getElementById("focusList").innerHTML = list.length ? list.map((s) => {
      const isSel = s.code === state.selectedFocusCode;
      const isBroken = s.tags.includes("broken");
      const flashCls = flashCode === s.code ? (s.net_large_yuan >= 0 ? "flash-up" : "flash-down") : "";
      return `
        <div class="focus-row ${isSel ? "active" : ""} ${flashCls}" data-focus-code="${s.code}">
          <div class="focus-row-top">
            <span class="focus-row-name">
              ${s.name}
              <span class="badge ${isBroken ? "warn" : s.board_height >= 4 ? "gold" : ""}" style="padding:1px 5px;font-size:10px;">
                ${isBroken ? "炸板" : s.board_height + "板"}
              </span>
            </span>
            <span class="mono ${pctClass(s.pct_change)}" style="font-weight:600;">${fmtPct(s.pct_change)}</span>
          </div>
          <div class="focus-row-bot mono" style="font-size:10.5px;">
            <span class="secondary">${s.bid1_seal_yuan > 0 ? "封 " + fmtYi(s.bid1_seal_yuan) : "开板 " + s.open_count + "次"}</span>
            <span class="${pctClass(s.net_large_yuan)}">大单 ${s.net_large_yuan > 0 ? "+" : ""}${fmtYi(s.net_large_yuan)}</span>
          </div>
        </div>
      `;
    }).join("") : `<div style="padding:20px 12px;text-align:center;" class="muted">当前筛选下暂无焦点股</div>`;

    const cur = DB.focusStocks.find((s) => s.code === state.selectedFocusCode) || DB.focusStocks[0];
    if (!cur) return;
    const isStarred = cur.tags.includes("watchlist");
    const isSealed = cur.bid1_seal_yuan > 0;

    // Header strip
    document.getElementById("focusDetailHeader").innerHTML = `
      <div>
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          <strong style="font-size:16px;">${cur.name}</strong>
          <span class="mono muted">${cur.code} · ${cur.market}</span>
          <span class="badge ${isSealed ? "gold" : "warn"}">${isSealed ? cur.board_height + "连板封死" : "炸板博弈"}</span>
          <span class="badge">${cur.industry}</span>
          <button class="star-btn ${isStarred ? "starred" : ""}" type="button" data-toggle-star="${cur.code}" title="切换自选关注">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="${isStarred ? "currentColor" : "none"}" stroke="currentColor" stroke-width="1.8"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>
          </button>
        </div>
        <div class="secondary" style="margin-top:5px;font-size:11px;">
          流通市值 <span class="mono">${cur.float_cap_yi}亿</span> · 换手 <span class="mono">${cur.turnover_rate}%</span> · 封成比 <span class="mono gold">${cur.seal_amount_ratio ? cur.seal_amount_ratio + "%" : "—"}</span> · 炸板 <span class="mono ${cur.open_count ? "warn" : ""}">${cur.open_count}次</span>
        </div>
      </div>
      <div style="text-align:right;">
        <div class="focus-price-big mono ${pctClass(cur.pct_change)}">${cur.price.toFixed(2)}</div>
        <div class="mono ${pctClass(cur.pct_change)}" style="font-size:11.5px;margin-top:2px;">${fmtPct(cur.pct_change)}</div>
      </div>
    `;

    document.getElementById("focusSealNow").textContent = isSealed ? `买一封单 ${fmtYi(cur.bid1_seal_yuan)}` : "当前未封板";

    // Seal Curve ECharts
    const ch = ensureChart("chartSealCurve");
    if (ch) {
      const cGold = cssVar("--sa-gold");
      const cUp = cssVar("--sa-up");
      const cMuted = cssVar("--sa-text-muted");
      const cBorder = cssVar("--sa-border");
      ch.setOption({
        animationDuration: 200,
        tooltip: {
          trigger: "axis",
          backgroundColor: cssVar("--sa-bg-panel"),
          borderColor: cssVar("--sa-border-strong"),
          textStyle: { color: cssVar("--sa-text-primary"), fontSize: 11.5, fontFamily: "JetBrains Mono" }
        },
        grid: { left: 42, right: 42, top: 20, bottom: 24 },
        xAxis: {
          type: "category",
          data: cur.seal_history.map((p) => p.t),
          axisLine: { lineStyle: { color: cBorder } },
          axisLabel: { color: cMuted, fontSize: 10.5, fontFamily: "JetBrains Mono" }
        },
        yAxis: [
          { type: "value", name: "封单(亿)", nameTextStyle: { color: cMuted, fontSize: 10 }, splitLine: { lineStyle: { color: cBorder, type: "dashed" } }, axisLabel: { color: cMuted, fontSize: 10, fontFamily: "JetBrains Mono" } },
          { type: "value", name: "涨幅%", nameTextStyle: { color: cMuted, fontSize: 10 }, splitLine: { show: false }, axisLabel: { color: cMuted, fontSize: 10, fontFamily: "JetBrains Mono" } }
        ],
        series: [
          {
            name: "买一封单(亿)",
            type: "line",
            smooth: 0.2,
            symbol: "circle",
            symbolSize: 4,
            data: cur.seal_history.map((p) => p.seal),
            lineStyle: { color: cGold, width: 2.2 },
            itemStyle: { color: cGold },
            areaStyle: { color: cGold, opacity: 0.14 }
          },
          {
            name: "分时涨幅%",
            type: "line",
            yAxisIndex: 1,
            symbol: "none",
            data: cur.seal_history.map((p) => p.pct),
            lineStyle: { color: cUp, width: 1.5, type: "dashed" },
            itemStyle: { color: cUp }
          }
        ]
      }, true);
    }

    // Large order metrics strip
    document.getElementById("focusMetricsBar").innerHTML = `
      <div class="focus-metric-cell"><div class="m-label">大单主动买</div><div class="m-val mono up">+${fmtYi(cur.large_buy_yuan)}</div></div>
      <div class="focus-metric-cell"><div class="m-label">大单主动卖</div><div class="m-val mono down">-${fmtYi(cur.large_sell_yuan)}</div></div>
      <div class="focus-metric-cell"><div class="m-label">大单净额</div><div class="m-val mono ${pctClass(cur.net_large_yuan)}">${cur.net_large_yuan > 0 ? "+" : ""}${fmtYi(cur.net_large_yuan)}</div></div>
      <div class="focus-metric-cell"><div class="m-label">大单笔数 (≥50万)</div><div class="m-val mono gold">${cur.large_order_count} 笔</div></div>
    `;

    // 5-Level Order Book
    const maxVol = Math.max(
      ...cur.asks.map((a) => a[1]),
      ...cur.bids.map((b) => b[1]),
      1
    );
    const askNames = ["卖五", "卖四", "卖三", "卖二", "卖一"];
    const bidNames = ["买一", "买二", "买三", "买四", "买五"];
    const bookBadge = document.getElementById("bookSealBadge");
    bookBadge.textContent = isSealed ? "涨停封死" : "盘口撮合中";
    bookBadge.className = "badge " + (isSealed ? "up" : "warn");

    document.getElementById("orderBookBox").innerHTML =
      cur.asks.map((a, i) => {
        const w = a[1] ? Math.max(6, (a[1] / maxVol) * 100) : 0;
        return `<div class="book-row">
          <div class="book-depth" style="width:${w}%;background:var(--sa-down-bg)"></div>
          <span class="muted">${askNames[i]}</span>
          <span class="${a[0] ? "down" : "muted"}">${a[0] ? a[0].toFixed(2) : "—"}</span>
          <span class="num ${a[1] ? "" : "muted"}">${a[1] ? a[1].toLocaleString() : "0"}</span>
        </div>`;
      }).join("") +
      `<div class="book-mid-line"></div>` +
      cur.bids.map((b, i) => {
        const w = b[1] ? Math.max(6, (b[1] / maxVol) * 100) : 0;
        const isBid1Seal = i === 0 && isSealed;
        return `<div class="book-row ${isBid1Seal ? "bid1-sealed" : ""}">
          <div class="book-depth" style="width:${w}%;background:${isBid1Seal ? "var(--sa-gold-dim)" : "var(--sa-up-bg)"}"></div>
          <span class="${isBid1Seal ? "gold" : "muted"}">${bidNames[i]}</span>
          <span class="up">${b[0].toFixed(2)}</span>
          <span class="num ${isBid1Seal ? "gold" : ""}" style="${isBid1Seal ? "font-weight:600" : ""}">${b[1].toLocaleString()}</span>
        </div>`;
      }).join("");

    // Tick Stream
    const btnLarge = document.getElementById("btnLargeOnly");
    btnLarge.classList.toggle("active", state.largeOnly);
    const ticks = state.largeOnly ? cur.ticks.filter((t) => t.large) : cur.ticks;
    document.getElementById("tickStreamBox").innerHTML = ticks.map((tk) => `
      <div class="tick-row ${tk.large ? "is-large" : ""}">
        <span class="muted">${tk.t}</span>
        <span class="${tk.side === "B" ? "up" : "down"}">${tk.p.toFixed(2)}</span>
        <span class="num">${tk.vol.toLocaleString()}手</span>
        <span class="num ${tk.side === "B" ? "up" : "down"}" style="font-weight:600;">${tk.side}</span>
      </div>
    `).join("");
  }

  /* ---------- Workbench 5: AI Recommender ---------- */
  function renderAlpha() {
    const recs = DB.recommendations[state.recDate] || [];
    document.getElementById("recListBox").innerHTML = recs.map((r) => `
      <div class="rec-item" data-jump-code="${r.code}">
        <div class="rec-head">
          <div style="display:flex;align-items:center;gap:8px;">
            <span class="badge gold mono">#${r.rank}</span>
            <strong style="font-size:13px;">${r.name}</strong>
            <span class="mono muted">${r.code}</span>
            <span class="badge">${r.liquidity}</span>
          </div>
          <span class="badge tech mono">ML 排序分 ${r.prob.toFixed(2)}</span>
        </div>
        <p class="rec-reason">${r.reason}</p>
        <div class="rec-risk"><span>风险提示：</span><span>${r.risk}</span></div>
      </div>
    `).join("");

    // Right Top Tabbed Table
    const wrap = document.getElementById("alphaRightTableWrap");
    if (state.alphaRightTab === "top20") {
      wrap.innerHTML = `
        <table class="data-table">
          <thead><tr><th>#</th><th>股票</th><th class="num">ML 排序分</th><th>梯队</th><th>主线</th><th>可成交</th></tr></thead>
          <tbody>
            ${DB.predictionsTop.map((p) => `
              <tr data-jump-code="${p.code}">
                <td class="mono muted">${p.rank}</td>
                <td><strong>${p.name}</strong> <span class="mono muted">${p.code}</span></td>
                <td class="num mono gold">${p.prob.toFixed(3)}</td>
                <td class="mono">${p.board}</td>
                <td>${p.industry}</td>
                <td><span class="badge down">${p.buyable}</span></td>
              </tr>
            `).join("")}
          </tbody>
        </table>`;
    } else {
      wrap.innerHTML = `
        <table class="data-table">
          <thead><tr><th>推荐日</th><th>股票</th><th class="num">T+1 最高</th><th class="num">T+1 收盘</th><th class="num">连板命中</th></tr></thead>
          <tbody>
            ${DB.tracking.details.map((d) => `
              <tr data-jump-code="${d.code}">
                <td class="mono muted">${d.rec_date}</td>
                <td><strong>${d.name}</strong> <span class="mono muted">${d.code}</span></td>
                <td class="num mono ${pctClass(d.max_ret)}">${fmtPct(d.max_ret)}</td>
                <td class="num mono ${pctClass(d.close_ret)}">${fmtPct(d.close_ret)}</td>
                <td class="num"><span class="badge ${d.hit ? "gold" : ""}">${d.hit ? "命中" : "未封"}</span></td>
              </tr>
            `).join("")}
          </tbody>
        </table>`;
    }

    // Net Value Chart (F-6 / F-7)
    const ch = ensureChart("chartNavCurve");
    if (ch) {
      const cGold = cssVar("--sa-gold");
      const cTech = cssVar("--sa-tech");
      const cMuted = cssVar("--sa-text-muted");
      const cBorder = cssVar("--sa-border");
      ch.setOption({
        animationDuration: 240,
        tooltip: {
          trigger: "axis",
          backgroundColor: cssVar("--sa-bg-panel"),
          borderColor: cssVar("--sa-border-strong"),
          textStyle: { color: cssVar("--sa-text-primary"), fontSize: 11, fontFamily: "JetBrains Mono" }
        },
        legend: { top: 0, right: 4, textStyle: { color: cssVar("--sa-text-secondary"), fontSize: 10.5 } },
        grid: { left: 38, right: 12, top: 26, bottom: 22 },
        xAxis: { type: "category", data: DB.tracking.navDates, axisLine: { lineStyle: { color: cBorder } }, axisLabel: { color: cMuted, fontSize: 10, fontFamily: "JetBrains Mono" } },
        yAxis: { type: "value", min: 0.96, splitLine: { lineStyle: { color: cBorder, type: "dashed" } }, axisLabel: { color: cMuted, fontSize: 10, fontFamily: "JetBrains Mono" } },
        series: [
          { name: "LLM 精选", type: "line", smooth: true, symbol: "circle", symbolSize: 4, data: DB.tracking.navLLM, lineStyle: { color: cGold, width: 2.2 }, itemStyle: { color: cGold } },
          { name: "纯模型 Top3", type: "line", smooth: true, symbol: "none", data: DB.tracking.navML, lineStyle: { color: cTech, width: 1.7 }, itemStyle: { color: cTech } },
          { name: "涨停池等权", type: "line", smooth: true, symbol: "none", data: DB.tracking.navBench, lineStyle: { color: cMuted, width: 1.3, type: "dashed" }, itemStyle: { color: cMuted } }
        ]
      }, true);
    }
  }

  /* ---------- Navigation & Cross-View Stock Drilldown ---------- */
  function setView(viewName) {
    state.view = viewName;
    document.querySelectorAll(".view-page").forEach((el) => {
      el.classList.toggle("active", el.id === "view-" + viewName);
    });
    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.view === viewName);
    });
    if (viewName === "market") renderMarket();
    if (viewName === "sentiment") renderSentiment();
    if (viewName === "sectors") renderSectors();
    if (viewName === "focus") renderFocus();
    if (viewName === "alpha") renderAlpha();
    resizeActiveCharts();
  }

  function synthesizeFocusStock(code) {
    const fromPool = [...DB.pools.limit_up, ...DB.pools.broken, ...DB.pools.limit_down, ...DB.pools.prev_limit_up].find((x) => x.code === code);
    const fromSector = [...DB.sectors.concept, ...DB.sectors.industry].flatMap((s) => s.stocks).find((x) => x.code === code);
    const base = fromPool || fromSector;
    if (!base) return null;
    const price = base.price;
    const pct = base.pct_change !== undefined ? base.pct_change : base.pct;
    const seal = fromPool ? Math.max(0, fromPool.seal_amount_yuan) : 0;
    const isSealed = seal > 0;
    const target = {
      code: base.code,
      market: base.code.startsWith("6") ? "SH" : "SZ",
      name: base.name,
      industry: (fromPool && fromPool.industry) || "主线成分",
      tags: isSealed ? ["limit_up"] : pct < 0 ? ["watchlist"] : ["broken"],
      board_height: (fromPool && fromPool.board_height) || 1,
      open_count: (fromPool && fromPool.open_count) || 0,
      price,
      pre_close: price,
      pct_change: pct,
      turnover_rate: (fromPool && fromPool.turnover_rate) || 9.4,
      float_cap_yi: 65.0,
      bid1_seal_yuan: seal,
      seal_float_ratio: isSealed ? 1.8 : 0,
      seal_amount_ratio: isSealed ? 14.2 : 0,
      large_buy_yuan: 62000000,
      large_sell_yuan: 34000000,
      net_large_yuan: 28000000,
      large_order_count: 19,
      asks: isSealed
        ? [[0,0],[0,0],[0,0],[0,0],[0,0]]
        : [[price + 0.05, 1820],[price + 0.04, 2410],[price + 0.03, 1960],[price + 0.02, 3120],[price + 0.01, 4280]],
      bids: [[price, isSealed ? 28400 : 3420],[price - 0.01, 6100],[price - 0.02, 4200],[price - 0.03, 2100],[price - 0.04, 1500]],
      seal_history: [
        { t: "09:30", seal: 0, pct: Number((pct * 0.35).toFixed(2)) },
        { t: "10:00", seal: isSealed ? Number((seal * 0.65 / 1e8).toFixed(2)) : 0, pct: Number((pct * 0.85).toFixed(2)) },
        { t: "10:34", seal: Number((seal / 1e8).toFixed(2)), pct }
      ],
      ticks: [
        { t: "10:34:01", p: price, vol: 1950, side: pct >= 0 ? "B" : "S", large: true },
        { t: "10:33:22", p: price, vol: 420, side: "S", large: false }
      ]
    };
    DB.focusStocks.push(target);
    return target;
  }

  function jumpToStock(code) {
    let target = DB.focusStocks.find((s) => s.code === code) || synthesizeFocusStock(code);
    if (target) {
      state.focusFilter = "all";
      document.querySelectorAll("#focusFilterTabs .seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.ff === "all"));
      state.selectedFocusCode = target.code;
      setView("focus");
      showToast(`已切换 L3 实时订阅：focus:${target.code}（${target.name}）`);
    }
  }

  /* ---------- Command Palette (⌘K) ---------- */
  function getCmdkItems(query) {
    const q = query.trim().toLowerCase();
    const pages = [
      { kind: "工作台", title: "全市场行情总览", sub: "⌘1", action: () => setView("market") },
      { kind: "工作台", title: "市场情绪监控", sub: "⌘2", action: () => setView("sentiment") },
      { kind: "工作台", title: "题材板块监控", sub: "⌘3", action: () => setView("sectors") },
      { kind: "工作台", title: "涨停焦点全量盘口 (L3)", sub: "⌘4", action: () => setView("focus") },
      { kind: "工作台", title: "AI 选股推荐子模块", sub: "⌘5", action: () => setView("alpha") },
      { kind: "系统", title: "远程连接与 Keychain 设置", sub: "⌘,", action: () => setView("settings") }
    ];
    const stocks = DB.focusStocks.map((s) => ({
      kind: "L3 焦点股",
      title: `${s.name}  ${s.code}`,
      sub: `${s.industry} · ${fmtPct(s.pct_change)}`,
      action: () => jumpToStock(s.code)
    }));
    const all = [...stocks, ...pages];
    return q ? all.filter((item) => (item.title + item.sub).toLowerCase().includes(q)) : all;
  }

  function openCmdK() {
    const bd = document.getElementById("cmdkBackdrop");
    const inp = document.getElementById("cmdkInput");
    bd.classList.add("open");
    inp.value = "";
    state.cmdkIndex = 0;
    renderCmdK("");
    setTimeout(() => inp.focus(), 10);
  }
  function closeCmdK() {
    document.getElementById("cmdkBackdrop").classList.remove("open");
  }
  function renderCmdK(q) {
    const items = getCmdkItems(q);
    state.cmdkIndex = Math.min(state.cmdkIndex, Math.max(0, items.length - 1));
    const box = document.getElementById("cmdkResults");
    box.innerHTML = items.length ? items.map((it, idx) => `
      <div class="cmdk-item ${idx === state.cmdkIndex ? "active" : ""}" data-cmdk-idx="${idx}">
        <div style="display:flex;align-items:center;gap:8px;">
          <span class="badge ${it.kind.includes("L3") ? "gold" : ""}">${it.kind}</span>
          <span>${it.title}</span>
        </div>
        <span class="mono muted" style="font-size:11px;">${it.sub}</span>
      </div>
    `).join("") : `<div style="padding:18px;text-align:center;" class="muted">无匹配股票或工作台</div>`;
    box._items = items;
  }

  /* ---------- Live Tick Simulator ---------- */
  function toggleLiveSim() {
    const btn = document.getElementById("btnLiveSim");
    const label = document.getElementById("simLabel");
    if (state.liveSimTimer) {
      clearInterval(state.liveSimTimer);
      state.liveSimTimer = null;
      btn.classList.remove("active");
      label.textContent = "盘中模拟";
      showToast("已停止盘中实时跳动模拟");
      return;
    }
    btn.classList.add("active");
    label.textContent = "模拟推送中";
    showToast("已开启盘中 WS 模拟推送（每 1.8s 刷新封单与分笔）");
    state.liveSimTimer = setInterval(() => {
      const cur = DB.focusStocks.find((s) => s.code === state.selectedFocusCode) || DB.focusStocks[0];
      const deltaYuan = (Math.random() > 0.35 ? 1 : -1) * Math.round((2 + Math.random() * 14) * 1e6);
      const side = deltaYuan >= 0 ? "B" : "S";
      if (cur.bid1_seal_yuan > 0) {
        cur.bid1_seal_yuan = Math.max(1e7, cur.bid1_seal_yuan + deltaYuan);
        cur.bids[0][1] = Math.round(cur.bid1_seal_yuan / (cur.price * 100));
        const lastSeal = cur.seal_history[cur.seal_history.length - 1];
        lastSeal.seal = Number((cur.bid1_seal_yuan / 1e8).toFixed(2));
      }
      if (side === "B") cur.large_buy_yuan += Math.abs(deltaYuan);
      else cur.large_sell_yuan += Math.abs(deltaYuan);
      cur.net_large_yuan = cur.large_buy_yuan - cur.large_sell_yuan;
      cur.large_order_count += 1;

      const now = new Date();
      const ts = now.toTimeString().slice(0, 8);
      const vol = Math.max(300, Math.round(Math.abs(deltaYuan) / (cur.price * 100)));
      cur.ticks.unshift({ t: ts, p: cur.price, vol, side, large: vol * cur.price * 100 >= 500000 });
      if (cur.ticks.length > 24) cur.ticks.pop();

      if (state.view === "focus") renderFocus(cur.code);
    }, 1800);
  }

  /* ---------- Event Wiring ---------- */
  function bindEvents() {
    // Left Nav
    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.addEventListener("click", () => setView(btn.dataset.view));
    });

    // Theme Switch
    document.getElementById("btnTheme").addEventListener("click", () => {
      state.theme = state.theme === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", state.theme);
      setView(state.view);
      showToast(state.theme === "dark" ? "已切换：黑曜石终端 (Dark)" : "已切换：研报日间版 (Light)");
    });

    // Date / Replay Mode
    document.getElementById("dateSwitcher").addEventListener("change", (e) => {
      state.date = e.target.value;
      if (state.date !== "2026-12-09" && state.liveSimTimer) {
        toggleLiveSim();
      }
      renderTopTickers();
      setView(state.view);
      showToast(state.date === "2026-12-09" ? "已切回当日盘中实时视图" : `进入历史复盘模式 · ${state.date}`);
    });

    // Live Tick Sim
    document.getElementById("btnLiveSim").addEventListener("click", toggleLiveSim);

    // Health Popover
    const pop = document.getElementById("healthPopover");
    document.getElementById("btnHealth").addEventListener("click", (e) => {
      e.stopPropagation();
      pop.classList.toggle("open");
    });
    document.addEventListener("click", (e) => {
      if (!pop.contains(e.target)) pop.classList.remove("open");
    });
    document.getElementById("btnManualRefresh").addEventListener("click", () => {
      pop.classList.remove("open");
      showToast("POST /api/v1/collector/refresh 已完成（L1/L2/L3 同步刷新）");
    });

    // Right Alert Rail Toggle & Filter
    document.getElementById("btnToggleAlerts").addEventListener("click", () => {
      state.alertsOpen = !state.alertsOpen;
      document.getElementById("workspaceBody").classList.toggle("alerts-collapsed", !state.alertsOpen);
      document.getElementById("btnToggleAlerts").classList.toggle("active", state.alertsOpen);
      setTimeout(resizeActiveCharts, 180);
    });
    document.querySelectorAll("#alertFilterTabs .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.alertFilter = btn.dataset.af;
        document.querySelectorAll("#alertFilterTabs .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
        renderAlerts();
      });
    });

    // Market Pool Tabs & Sort
    document.querySelectorAll("#poolTabs .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.poolTab = btn.dataset.pool;
        document.querySelectorAll("#poolTabs .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
        renderPoolTable();
      });
    });
    document.querySelectorAll("[data-pool-sort]").forEach((th) => {
      th.addEventListener("click", () => {
        const k = th.dataset.poolSort;
        state.poolSort.dir = state.poolSort.key === k ? -state.poolSort.dir : -1;
        state.poolSort.key = k;
        renderPoolTable();
      });
    });

    // Sentiment History Range
    document.querySelectorAll("#historyRangeTabs .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.historyDays = Number(btn.dataset.days);
        document.querySelectorAll("#historyRangeTabs .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
        renderSentiment();
      });
    });

    // Sectors Kind / Search / Sort / Selection
    document.querySelectorAll("#sectorKindTabs .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.sectorKind = btn.dataset.kind;
        document.querySelectorAll("#sectorKindTabs .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
        renderSectors();
      });
    });
    document.getElementById("sectorSearch").addEventListener("input", (e) => {
      state.sectorSearch = e.target.value.trim();
      renderSectors();
    });
    document.querySelectorAll("[data-sec-sort]").forEach((th) => {
      th.addEventListener("click", () => {
        const k = th.dataset.secSort;
        state.sectorSort.dir = state.sectorSort.key === k ? -state.sectorSort.dir : -1;
        state.sectorSort.key = k;
        renderSectors();
      });
    });
    document.getElementById("sectorTableBody").addEventListener("click", (e) => {
      const tr = e.target.closest("[data-select-sector]");
      if (tr) {
        state.selectedSectorCode = tr.dataset.selectSector;
        renderSectors();
      }
    });

    // Focus Filter & Large Only
    document.querySelectorAll("#focusFilterTabs .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.focusFilter = btn.dataset.ff;
        document.querySelectorAll("#focusFilterTabs .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
        renderFocus();
      });
    });
    document.getElementById("focusList").addEventListener("click", (e) => {
      const row = e.target.closest("[data-focus-code]");
      if (row) {
        state.selectedFocusCode = row.dataset.focusCode;
        renderFocus();
      }
    });
    document.getElementById("btnLargeOnly").addEventListener("click", () => {
      state.largeOnly = !state.largeOnly;
      renderFocus();
    });

    // Alpha Rec Date, Tabs & Worker Trigger
    document.getElementById("recDateSelect").addEventListener("change", (e) => {
      state.recDate = e.target.value;
      renderAlpha();
    });
    document.querySelectorAll("#alphaRightTabs .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.alphaRightTab = btn.dataset.atab;
        document.querySelectorAll("#alphaRightTabs .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
        renderAlpha();
      });
    });
    document.getElementById("btnToggleWorkerLog").addEventListener("click", () => {
      document.getElementById("workerLogBox").classList.toggle("open");
      resizeActiveCharts();
    });
    document.getElementById("btnRunWorker").addEventListener("click", (e) => {
      const btn = e.currentTarget;
      const badge = document.getElementById("workerStateBadge");
      const logBox = document.getElementById("workerLogBox");
      btn.disabled = true;
      badge.className = "badge gold";
      badge.textContent = "Python Worker · 运行中 (Step 5/8)";
      logBox.classList.add("open");
      showToast("POST /api/v1/worker/run 已拉起盘后子进程");
      setTimeout(() => {
        btn.disabled = false;
        badge.className = "badge tech";
        badge.textContent = "Python Worker · 空闲 (0 MB)";
        showToast("盘后流水线执行完成，Python 进程已退出释放内存");
      }, 2200);
    });

    // Settings Profile & Connection Test & Switches
    document.querySelectorAll("#envProfileTabs .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("#envProfileTabs .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
        document.getElementById("inputServerUrl").value = btn.dataset.env === "local"
          ? "http://127.0.0.1:8080"
          : "https://hub.stockadvisor.ts.net:8443";
      });
    });
    document.getElementById("btnTestConn").addEventListener("click", () => {
      const res = document.getElementById("connTestResult");
      res.textContent = "正在验证 /health 与 Bearer Token...";
      setTimeout(() => {
        res.textContent = "连接正常 · 18ms · 鉴权通过 (200 OK)";
        res.className = "mono down";
        showToast("远程 Go 网关连通性及 Keychain Token 验证通过");
      }, 500);
    });
    document.querySelectorAll(".switch").forEach((sw) => {
      sw.addEventListener("click", () => {
        const on = sw.classList.toggle("on");
        sw.setAttribute("aria-pressed", String(on));
      });
    });

    // Delegated Stock Drilldown & Star Toggle
    document.addEventListener("click", (e) => {
      const starBtn = e.target.closest("[data-toggle-star]");
      if (starBtn) {
        e.stopPropagation();
        const code = starBtn.dataset.toggleStar;
        const f = DB.focusStocks.find((s) => s.code === code) || synthesizeFocusStock(code);
        if (f) {
          const idx = f.tags.indexOf("watchlist");
          if (idx >= 0) {
            f.tags.splice(idx, 1);
            showToast(`已移出自选关注池：${f.name} (${code})`);
          } else {
            f.tags.push("watchlist");
            showToast(`已加入 L3 自选关注池：${f.name} (${code})`);
          }
          if (state.view === "sectors") renderSectors();
          if (state.view === "focus") renderFocus();
        }
        return;
      }
      const jumpEl = e.target.closest("[data-jump-code]");
      if (jumpEl) {
        jumpToStock(jumpEl.dataset.jumpCode);
      }
    });

    // Command Palette
    document.getElementById("btnCmdK").addEventListener("click", openCmdK);
    document.getElementById("cmdkBackdrop").addEventListener("click", (e) => {
      if (e.target.id === "cmdkBackdrop") closeCmdK();
    });
    document.getElementById("cmdkInput").addEventListener("input", (e) => {
      state.cmdkIndex = 0;
      renderCmdK(e.target.value);
    });
    document.getElementById("cmdkResults").addEventListener("click", (e) => {
      const row = e.target.closest("[data-cmdk-idx]");
      const items = document.getElementById("cmdkResults")._items || [];
      if (row && items[Number(row.dataset.cmdkIdx)]) {
        items[Number(row.dataset.cmdkIdx)].action();
        closeCmdK();
      }
    });

    // Global Keyboard Shortcuts
    document.addEventListener("keydown", (e) => {
      const cmdkOpen = document.getElementById("cmdkBackdrop").classList.contains("open");
      const inInput = ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName);

      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        cmdkOpen ? closeCmdK() : openCmdK();
        return;
      }
      if (cmdkOpen) {
        const items = document.getElementById("cmdkResults")._items || [];
        if (e.key === "Escape") { closeCmdK(); return; }
        if (e.key === "ArrowDown" && items.length) {
          e.preventDefault();
          state.cmdkIndex = (state.cmdkIndex + 1) % items.length;
          renderCmdK(document.getElementById("cmdkInput").value);
        } else if (e.key === "ArrowUp" && items.length) {
          e.preventDefault();
          state.cmdkIndex = (state.cmdkIndex - 1 + items.length) % items.length;
          renderCmdK(document.getElementById("cmdkInput").value);
        } else if (e.key === "Enter" && items[state.cmdkIndex]) {
          e.preventDefault();
          items[state.cmdkIndex].action();
          closeCmdK();
        }
        return;
      }

      if ((e.metaKey || e.ctrlKey) && e.key === "\\") {
        e.preventDefault();
        document.getElementById("btnToggleAlerts").click();
        return;
      }
      if ((e.metaKey || e.ctrlKey) && e.key === ",") {
        e.preventDefault();
        setView("settings");
        return;
      }

      const viewMap = { "1": "market", "2": "sentiment", "3": "sectors", "4": "focus", "5": "alpha" };
      if ((e.metaKey || e.ctrlKey) && viewMap[e.key]) {
        e.preventDefault();
        setView(viewMap[e.key]);
        return;
      }
      if (!inInput && !e.metaKey && !e.ctrlKey && !e.altKey && viewMap[e.key]) {
        setView(viewMap[e.key]);
        return;
      }

      // Focus view ↑ / ↓ fast stock navigation & Space large-order filter
      if (state.view === "focus" && !inInput) {
        if (e.key === "ArrowDown" || e.key === "ArrowUp") {
          e.preventDefault();
          const list = getFilteredFocusList();
          if (!list.length) return;
          const idx = list.findIndex((s) => s.code === state.selectedFocusCode);
          const next = e.key === "ArrowDown" ? (idx + 1) % list.length : (idx - 1 + list.length) % list.length;
          state.selectedFocusCode = list[next].code;
          renderFocus();
        } else if (e.code === "Space") {
          e.preventDefault();
          state.largeOnly = !state.largeOnly;
          renderFocus();
        }
      }
    });

    window.addEventListener("resize", resizeActiveCharts);
  }

  /* ---------- Bootstrap ---------- */
  renderTopTickers();
  renderHealthPopover();
  renderAlerts();
  bindEvents();
  setView("market");
})();
