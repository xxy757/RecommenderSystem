/* ==========================================================================
   Mock Market Dataset aligned 1:1 with server-go/internal/model/types.go
   ========================================================================== */

window.MOCK_DB = {
  dates: ["2026-12-09", "2026-12-08"],

  health: {
    service: "StockAdvisor Data Hub (Go)",
    version: "0.2.0",
    status: "ok",
    trade_date: "2026-12-09",
    phase: "盘中交易",
    uptime_sec: 14280,
    mem_alloc_mb: 34.6,
    mem_sys_mb: 68.2,
    goroutines: 42,
    ws_clients: 1,
    hot_quotes_count: 5382,
    focus_pool_count: 94,
    providers: [
      { name: "腾讯批量快照 (L1/五档)", status: "ok", last_latency_ms: 42, consecutive_errors: 0 },
      { name: "通达信 TCP (TDX 备源)", status: "ok", last_latency_ms: 19, consecutive_errors: 0 },
      { name: "东方财富 Push2 (L2/情绪)", status: "ok", last_latency_ms: 118, consecutive_errors: 0 }
    ]
  },

  overviews: {
    "2026-12-09": {
      trade_date: "2026-12-09",
      phase: "盘中 10:34",
      indices: [
        { code: "000001", name: "上证指数", price: 3428.62, pct_change: 0.86 },
        { code: "399001", name: "深证成指", price: 11084.35, pct_change: 1.24 },
        { code: "399006", name: "创业板指", price: 2194.15, pct_change: 1.74 }
      ],
      total_stocks: 5382,
      up_count: 3421,
      down_count: 1748,
      flat_count: 213,
      limit_up_count: 79,
      limit_down_count: 4,
      broken_count: 19,
      blink_rate: 19.4,
      max_board_height: 6,
      prev_zt_avg_pct: 3.84,
      total_amount_yi: 13842,
      amount_delta_pct: 14.2,
      sentiment_score: 74.2,
      sentiment_delta: 9.6,
      cycle_label: "发酵期",
      distribution: [
        { label: "跌停", count: 4, type: "down" },
        { label: "-7%", count: 38, type: "down" },
        { label: "-5%", count: 116, type: "down" },
        { label: "-3%", count: 318, type: "down" },
        { label: "-1%", count: 1272, type: "down" },
        { label: "平盘", count: 213, type: "flat" },
        { label: "+1%", count: 1945, type: "up" },
        { label: "+3%", count: 842, type: "up" },
        { label: "+5%", count: 374, type: "up" },
        { label: "+7%", count: 181, type: "up" },
        { label: "涨停", count: 79, type: "gold" }
      ]
    },
    "2026-12-08": {
      trade_date: "2026-12-08",
      phase: "历史复盘",
      indices: [
        { code: "000001", name: "上证指数", price: 3399.40, pct_change: 0.42 },
        { code: "399001", name: "深证成指", price: 10948.60, pct_change: 0.68 },
        { code: "399006", name: "创业板指", price: 2156.62, pct_change: 0.91 }
      ],
      total_stocks: 5380,
      up_count: 2984,
      down_count: 2190,
      flat_count: 206,
      limit_up_count: 64,
      limit_down_count: 7,
      broken_count: 23,
      blink_rate: 26.4,
      max_board_height: 5,
      prev_zt_avg_pct: 2.15,
      total_amount_yi: 12120,
      amount_delta_pct: 5.1,
      sentiment_score: 64.6,
      sentiment_delta: 4.1,
      cycle_label: "启动转发酵",
      distribution: [
        { label: "跌停", count: 7, type: "down" },
        { label: "-7%", count: 62, type: "down" },
        { label: "-5%", count: 184, type: "down" },
        { label: "-3%", count: 446, type: "down" },
        { label: "-1%", count: 1491, type: "down" },
        { label: "平盘", count: 206, type: "flat" },
        { label: "+1%", count: 1732, type: "up" },
        { label: "+3%", count: 718, type: "up" },
        { label: "+5%", count: 312, type: "up" },
        { label: "+7%", count: 158, type: "up" },
        { label: "涨停", count: 64, type: "gold" }
      ]
    }
  },

  pools: {
    limit_up: [
      { code: "002948", name: "中科光域", price: 32.48, pct_change: 10.02, board_height: 6, first_board_time: "09:31:12", last_board_time: "09:31:12", seal_amount_yuan: 421000000, turnover_rate: 11.2, open_count: 0, industry: "算力液冷" },
      { code: "603825", name: "华创智算", price: 46.20, pct_change: 10.00, board_height: 4, first_board_time: "09:38:05", last_board_time: "09:38:05", seal_amount_yuan: 215000000, turnover_rate: 14.6, open_count: 0, industry: "算力液冷" },
      { code: "300812", name: "天际液冷", price: 28.92, pct_change: 20.00, board_height: 3, first_board_time: "09:45:19", last_board_time: "09:52:40", seal_amount_yuan: 148000000, turnover_rate: 18.4, open_count: 1, industry: "算力液冷" },
      { code: "002418", name: "恒瑞精工", price: 19.86, pct_change: 10.03, board_height: 3, first_board_time: "10:12:04", last_board_time: "10:12:04", seal_amount_yuan: 98000000, turnover_rate: 12.1, open_count: 0, industry: "人形机器人" },
      { code: "300499", name: "高澜股份", price: 24.72, pct_change: 20.00, board_height: 2, first_board_time: "10:02:18", last_board_time: "10:02:18", seal_amount_yuan: 188000000, turnover_rate: 16.5, open_count: 0, industry: "算力液冷" },
      { code: "002085", name: "万丰奥威", price: 21.34, pct_change: 10.00, board_height: 2, first_board_time: "09:54:33", last_board_time: "09:54:33", seal_amount_yuan: 312000000, turnover_rate: 9.8, open_count: 0, industry: "低空经济" },
      { code: "600584", name: "启明芯片", price: 38.50, pct_change: 10.00, board_height: 2, first_board_time: "10:18:45", last_board_time: "10:22:10", seal_amount_yuan: 124000000, turnover_rate: 8.3, open_count: 1, industry: "半导体设备" },
      { code: "300890", name: "翔丰华", price: 41.64, pct_change: 20.00, board_height: 1, first_board_time: "10:28:11", last_board_time: "10:28:11", seal_amount_yuan: 92000000, turnover_rate: 13.7, open_count: 0, industry: "固态电池" }
    ],
    broken: [
      { code: "002866", name: "云翼通航", price: 27.64, pct_change: 7.64, board_height: 4, first_board_time: "09:42:10", last_board_time: "10:33:41", seal_amount_yuan: 0, turnover_rate: 24.8, open_count: 2, industry: "低空经济" },
      { code: "603198", name: "深蓝动力", price: 16.42, pct_change: 6.18, board_height: 3, first_board_time: "09:50:22", last_board_time: "10:19:05", seal_amount_yuan: 0, turnover_rate: 21.3, open_count: 3, industry: "固态电池" },
      { code: "300672", name: "星海传感", price: 54.10, pct_change: 13.45, board_height: 2, first_board_time: "09:36:40", last_board_time: "10:08:52", seal_amount_yuan: 0, turnover_rate: 19.6, open_count: 1, industry: "人形机器人" }
    ],
    limit_down: [
      { code: "002611", name: "东方精矿", price: 8.14, pct_change: -10.06, board_height: 0, first_board_time: "09:35:00", last_board_time: "09:35:00", seal_amount_yuan: -84000000, turnover_rate: 7.4, open_count: 0, industry: "黄金贵金属" },
      { code: "600489", name: "中金瑞矿", price: 11.02, pct_change: -10.04, board_height: 0, first_board_time: "09:48:12", last_board_time: "09:48:12", seal_amount_yuan: -56000000, turnover_rate: 6.1, open_count: 1, industry: "黄金贵金属" }
    ],
    prev_limit_up: [
      { code: "002948", name: "中科光域", price: 32.48, pct_change: 10.02, board_height: 6, first_board_time: "09:31:12", last_board_time: "09:31:12", seal_amount_yuan: 421000000, turnover_rate: 11.2, open_count: 0, industry: "算力液冷" },
      { code: "002866", name: "云翼通航", price: 27.64, pct_change: 7.64, board_height: 4, first_board_time: "09:42:10", last_board_time: "10:33:41", seal_amount_yuan: 0, turnover_rate: 24.8, open_count: 2, industry: "低空经济" },
      { code: "603825", name: "华创智算", price: 46.20, pct_change: 10.00, board_height: 4, first_board_time: "09:38:05", last_board_time: "09:38:05", seal_amount_yuan: 215000000, turnover_rate: 14.6, open_count: 0, industry: "算力液冷" },
      { code: "000977", name: "浪潮信息", price: 49.82, pct_change: 5.18, board_height: 1, first_board_time: "-", last_board_time: "-", seal_amount_yuan: 0, turnover_rate: 6.9, open_count: 0, industry: "算力液冷" },
      { code: "601127", name: "赛力特车", price: 61.15, pct_change: -2.42, board_height: 1, first_board_time: "-", last_board_time: "-", seal_amount_yuan: 0, turnover_rate: 8.2, open_count: 0, industry: "汽车整车" }
    ]
  },

  intradaySentiment: [
    { t: "09:30", score: 56.2, zt: 22, blink: 12.0, up: 2480 },
    { t: "09:35", score: 61.4, zt: 34, blink: 14.5, up: 2810 },
    { t: "09:40", score: 64.8, zt: 43, blink: 16.2, up: 2995 },
    { t: "09:45", score: 66.1, zt: 49, blink: 18.8, up: 3060 },
    { t: "09:50", score: 63.5, zt: 47, blink: 24.2, up: 2910 },
    { t: "09:55", score: 65.9, zt: 53, blink: 22.1, up: 3040 },
    { t: "10:00", score: 68.4, zt: 59, blink: 20.6, up: 3180 },
    { t: "10:05", score: 70.2, zt: 64, blink: 19.5, up: 3260 },
    { t: "10:10", score: 71.8, zt: 68, blink: 18.9, up: 3315 },
    { t: "10:15", score: 70.6, zt: 67, blink: 21.4, up: 3250 },
    { t: "10:20", score: 72.1, zt: 72, blink: 20.2, up: 3340 },
    { t: "10:25", score: 73.4, zt: 76, blink: 19.8, up: 3392 },
    { t: "10:30", score: 73.9, zt: 78, blink: 19.6, up: 3408 },
    { t: "10:34", score: 74.2, zt: 79, blink: 19.4, up: 3421 }
  ],

  sentimentHistory: (function () {
    const dates = [
      "10-15","10-16","10-17","10-20","10-21","10-22","10-23","10-24","10-27","10-28",
      "10-29","10-30","10-31","11-03","11-04","11-05","11-06","11-07","11-10","11-11",
      "11-12","11-13","11-14","11-17","11-18","11-19","11-20","11-21","11-24","11-25",
      "11-26","11-27","11-28","12-01","12-02","12-03","12-04","12-05","12-08","12-09"
    ];
    const heights = [3,4,5,6,7,4,3,3,2,3,4,5,6,7,8,5,4,3,2,3,4,5,4,3,4,5,6,5,4,3,3,4,5,4,3,4,5,5,5,6];
    const scores  = [48,55,64,73,82,54,39,33,24,38,49,61,72,79,86,62,46,35,26,39,51,63,56,42,50,62,71,65,52,37,41,53,66,57,46,52,61,60,65,74];
    const prem    = [0.8,1.9,3.1,4.2,4.8,-1.6,-2.4,-1.9,-3.1,0.6,1.8,2.9,3.7,4.5,5.2,-1.2,-2.1,-1.5,-2.8,0.9,2.1,3.3,1.4,-0.8,1.2,2.7,3.9,2.0,-0.6,-1.9,0.5,1.7,3.2,1.1,-0.4,1.3,2.4,1.9,2.2,3.8];
    return dates.map((d, i) => ({ date: d, height: heights[i], score: scores[i], prev_zt_avg_pct: prem[i] }));
  })(),

  sectors: {
    concept: [
      { code: "BK1042", name: "算力液冷", pct_change: 4.82, main_net_inflow: 28.6, super_large: 19.4, super_pct: 12.8, limit_up_count: 9, leader_name: "高澜股份", leader_pct: 20.0, rot: [1.4, 2.8, 3.6, 3.1, 4.8], stocks: [
        { code: "002948", name: "中科光域", price: 32.48, pct: 10.02, main: 1.48, tag: "6板" },
        { code: "300499", name: "高澜股份", price: 24.72, pct: 20.00, main: 1.12, tag: "2板·20cm" },
        { code: "603825", name: "华创智算", price: 46.20, pct: 10.00, main: 0.89, tag: "4板" },
        { code: "300812", name: "天际液冷", price: 28.92, pct: 20.00, main: 0.56, tag: "3板·20cm" },
        { code: "000977", name: "浪潮信息", price: 49.82, pct: 5.18, main: 1.15, tag: "容量中军" }
      ]},
      { code: "BK1128", name: "低空经济", pct_change: 3.41, main_net_inflow: 19.2, super_large: 12.1, super_pct: 9.4, limit_up_count: 7, leader_name: "万丰奥威", leader_pct: 10.0, rot: [-0.6, 1.2, 2.4, 2.9, 3.4], stocks: [
        { code: "002085", name: "万丰奥威", price: 21.34, pct: 10.00, main: 1.84, tag: "2板" },
        { code: "002866", name: "云翼通航", price: 27.64, pct: 7.64, main: -0.42, tag: "炸板" }
      ]},
      { code: "BK1089", name: "固态电池", pct_change: 2.65, main_net_inflow: 14.8, super_large: 8.6, super_pct: 7.1, limit_up_count: 5, leader_name: "翔丰华", leader_pct: 20.0, rot: [0.9, -0.4, 0.8, 1.5, 2.7], stocks: [
        { code: "300890", name: "翔丰华", price: 41.64, pct: 20.00, main: 0.94, tag: "首板·20cm" },
        { code: "603198", name: "深蓝动力", price: 16.42, pct: 6.18, main: -0.19, tag: "炸板" }
      ]},
      { code: "BK1165", name: "人形机器人", pct_change: 2.18, main_net_inflow: 11.4, super_large: 6.2, super_pct: 5.5, limit_up_count: 4, leader_name: "恒瑞精工", leader_pct: 10.03, rot: [2.9, 1.8, -0.5, 1.1, 2.2], stocks: [
        { code: "002418", name: "恒瑞精工", price: 19.86, pct: 10.03, main: 0.68, tag: "3板" },
        { code: "300672", name: "星海传感", price: 54.10, pct: 13.45, main: 0.31, tag: "炸板" }
      ]},
      { code: "BK1014", name: "半导体设备", pct_change: 1.54, main_net_inflow: 7.3, super_large: 4.1, super_pct: 4.2, limit_up_count: 3, leader_name: "启明芯片", leader_pct: 10.0, rot: [0.4, 0.8, 1.2, 0.6, 1.5], stocks: [
        { code: "600584", name: "启明芯片", price: 38.50, pct: 10.00, main: 0.72, tag: "2板" }
      ]},
      { code: "BK0884", name: "黄金贵金属", pct_change: -1.84, main_net_inflow: -9.8, super_large: -6.4, super_pct: -8.3, limit_up_count: 0, leader_name: "东方精矿", leader_pct: -10.06, rot: [1.6, 0.2, -1.1, -1.5, -1.8], stocks: [
        { code: "002611", name: "东方精矿", price: 8.14, pct: -10.06, main: -0.84, tag: "跌停" },
        { code: "600489", name: "中金瑞矿", price: 11.02, pct: -10.04, main: -0.56, tag: "跌停" }
      ]}
    ],
    industry: [
      { code: "IND01", name: "通信设备", pct_change: 3.92, main_net_inflow: 24.1, super_large: 16.5, super_pct: 11.2, limit_up_count: 8, leader_name: "中科光域", leader_pct: 10.02, rot: [1.1, 2.2, 2.8, 2.4, 3.9], stocks: [
        { code: "002948", name: "中科光域", price: 32.48, pct: 10.02, main: 1.48, tag: "6板" },
        { code: "603825", name: "华创智算", price: 46.20, pct: 10.00, main: 0.89, tag: "4板" }
      ]},
      { code: "IND02", name: "通用设备", pct_change: 2.54, main_net_inflow: 13.5, super_large: 7.4, super_pct: 6.3, limit_up_count: 5, leader_name: "高澜股份", leader_pct: 20.0, rot: [0.6, 1.3, 0.4, 1.7, 2.5], stocks: [
        { code: "300499", name: "高澜股份", price: 24.72, pct: 20.00, main: 1.12, tag: "2板·20cm" },
        { code: "002418", name: "恒瑞精工", price: 19.86, pct: 10.03, main: 0.68, tag: "3板" }
      ]},
      { code: "IND03", name: "航空装备", pct_change: 2.12, main_net_inflow: 9.8, super_large: 5.9, super_pct: 5.1, limit_up_count: 4, leader_name: "万丰奥威", leader_pct: 10.0, rot: [-0.2, 0.9, 1.8, 2.0, 2.1], stocks: [
        { code: "002085", name: "万丰奥威", price: 21.34, pct: 10.00, main: 1.84, tag: "2板" }
      ]},
      { code: "IND04", name: "电池材料", pct_change: 1.86, main_net_inflow: 8.4, super_large: 4.7, super_pct: 4.8, limit_up_count: 3, leader_name: "翔丰华", leader_pct: 20.0, rot: [0.5, -0.3, 0.6, 1.1, 1.9], stocks: [
        { code: "300890", name: "翔丰华", price: 41.64, pct: 20.00, main: 0.94, tag: "首板·20cm" }
      ]},
      { code: "IND05", name: "贵金属", pct_change: -2.05, main_net_inflow: -11.2, super_large: -7.1, super_pct: -9.0, limit_up_count: 0, leader_name: "东方精矿", leader_pct: -10.06, rot: [1.4, -0.1, -1.3, -1.7, -2.1], stocks: [
        { code: "002611", name: "东方精矿", price: 8.14, pct: -10.06, main: -0.84, tag: "跌停" }
      ]}
    ]
  },

  focusStocks: [
    {
      code: "002948", market: "SZ", name: "中科光域", industry: "算力液冷",
      tags: ["limit_up", "streak", "watchlist"], board_height: 6, open_count: 0,
      price: 32.48, pre_close: 29.52, pct_change: 10.02, turnover_rate: 11.2, float_cap_yi: 68.4,
      bid1_seal_yuan: 421000000, seal_float_ratio: 6.15, seal_amount_ratio: 38.4,
      large_buy_yuan: 196000000, large_sell_yuan: 48000000, net_large_yuan: 148000000, large_order_count: 47,
      asks: [[0,0],[0,0],[0,0],[0,0],[0,0]],
      bids: [[32.48,129618],[32.47,18420],[32.46,9105],[32.45,6240],[32.44,4120]],
      seal_history: [
        { t:"09:30", seal:0.25, pct:4.2 }, { t:"09:31", seal:1.68, pct:10.02 }, { t:"09:35", seal:2.34, pct:10.02 },
        { t:"09:42", seal:2.12, pct:10.02 }, { t:"09:50", seal:2.96, pct:10.02 }, { t:"10:00", seal:3.18, pct:10.02 },
        { t:"10:10", seal:3.54, pct:10.02 }, { t:"10:20", seal:3.72, pct:10.02 }, { t:"10:30", seal:4.06, pct:10.02 },
        { t:"10:34", seal:4.21, pct:10.02 }
      ],
      ticks: [
        { t:"10:34:09", p:32.48, vol:2840, side:"B", large:true },
        { t:"10:33:54", p:32.48, vol:610, side:"S", large:false },
        { t:"10:33:42", p:32.48, vol:5120, side:"B", large:true },
        { t:"10:33:27", p:32.48, vol:430, side:"B", large:false },
        { t:"10:33:05", p:32.48, vol:3690, side:"B", large:true },
        { t:"10:32:48", p:32.48, vol:320, side:"S", large:false },
        { t:"10:32:19", p:32.48, vol:4180, side:"B", large:true },
        { t:"10:31:50", p:32.48, vol:215, side:"B", large:false }
      ]
    },
    {
      code: "002866", market: "SZ", name: "云翼通航", industry: "低空经济",
      tags: ["broken", "streak", "watchlist"], board_height: 4, open_count: 2,
      price: 27.64, pre_close: 25.68, pct_change: 7.64, turnover_rate: 24.8, float_cap_yi: 52.1,
      bid1_seal_yuan: 0, seal_float_ratio: 0, seal_amount_ratio: 0,
      large_buy_yuan: 112000000, large_sell_yuan: 154100000, net_large_yuan: -42100000, large_order_count: 63,
      asks: [[27.69,3420],[27.68,5180],[27.67,2940],[27.66,4610],[27.65,7820]],
      bids: [[27.64,3120],[27.63,2450],[27.62,4820],[27.61,1960],[27.60,6410]],
      seal_history: [
        { t:"09:30", seal:0, pct:3.1 }, { t:"09:42", seal:1.95, pct:10.01 }, { t:"09:50", seal:1.42, pct:10.01 },
        { t:"10:00", seal:0.65, pct:10.01 }, { t:"10:06", seal:0, pct:8.42 }, { t:"10:14", seal:0.88, pct:10.01 },
        { t:"10:22", seal:0.41, pct:10.01 }, { t:"10:30", seal:0.14, pct:10.01 }, { t:"10:33", seal:0, pct:8.12 },
        { t:"10:34", seal:0, pct:7.64 }
      ],
      ticks: [
        { t:"10:34:06", p:27.64, vol:4260, side:"S", large:true },
        { t:"10:33:58", p:27.68, vol:1850, side:"S", large:true },
        { t:"10:33:41", p:27.82, vol:8420, side:"S", large:true },
        { t:"10:33:22", p:28.25, vol:620, side:"B", large:false },
        { t:"10:33:04", p:28.25, vol:3910, side:"S", large:true },
        { t:"10:32:45", p:28.25, vol:540, side:"B", large:false }
      ]
    },
    {
      code: "603825", market: "SH", name: "华创智算", industry: "算力液冷",
      tags: ["limit_up", "streak"], board_height: 4, open_count: 0,
      price: 46.20, pre_close: 42.00, pct_change: 10.00, turnover_rate: 14.6, float_cap_yi: 84.0,
      bid1_seal_yuan: 215000000, seal_float_ratio: 2.56, seal_amount_ratio: 21.8,
      large_buy_yuan: 141200000, large_sell_yuan: 51800000, net_large_yuan: 89400000, large_order_count: 34,
      asks: [[0,0],[0,0],[0,0],[0,0],[0,0]],
      bids: [[46.20,46536],[46.19,8210],[46.18,5420],[46.17,3110],[46.16,2890]],
      seal_history: [
        { t:"09:30", seal:0, pct:2.8 }, { t:"09:38", seal:1.12, pct:10.0 }, { t:"09:45", seal:1.45, pct:10.0 },
        { t:"09:55", seal:1.62, pct:10.0 }, { t:"10:05", seal:1.78, pct:10.0 }, { t:"10:15", seal:1.91, pct:10.0 },
        { t:"10:25", seal:2.04, pct:10.0 }, { t:"10:34", seal:2.15, pct:10.0 }
      ],
      ticks: [
        { t:"10:34:02", p:46.20, vol:1940, side:"B", large:true },
        { t:"10:33:39", p:46.20, vol:410, side:"S", large:false },
        { t:"10:33:11", p:46.20, vol:2680, side:"B", large:true },
        { t:"10:32:44", p:46.20, vol:310, side:"B", large:false }
      ]
    },
    {
      code: "300499", market: "SZ", name: "高澜股份", industry: "算力液冷",
      tags: ["limit_up", "streak", "watchlist"], board_height: 2, open_count: 0,
      price: 24.72, pre_close: 20.60, pct_change: 20.00, turnover_rate: 16.5, float_cap_yi: 61.5,
      bid1_seal_yuan: 188000000, seal_float_ratio: 3.06, seal_amount_ratio: 26.4,
      large_buy_yuan: 158000000, large_sell_yuan: 46000000, net_large_yuan: 112000000, large_order_count: 41,
      asks: [[0,0],[0,0],[0,0],[0,0],[0,0]],
      bids: [[24.72,76051],[24.71,11240],[24.70,6830],[24.69,4120],[24.68,3900]],
      seal_history: [
        { t:"09:30", seal:0, pct:5.4 }, { t:"09:40", seal:0, pct:11.2 }, { t:"09:50", seal:0, pct:15.8 },
        { t:"10:02", seal:0.96, pct:20.0 }, { t:"10:10", seal:1.34, pct:20.0 }, { t:"10:20", seal:1.62, pct:20.0 },
        { t:"10:30", seal:1.79, pct:20.0 }, { t:"10:34", seal:1.88, pct:20.0 }
      ],
      ticks: [
        { t:"10:34:08", p:24.72, vol:4820, side:"B", large:true },
        { t:"10:33:47", p:24.72, vol:520, side:"B", large:false },
        { t:"10:33:16", p:24.72, vol:3150, side:"B", large:true },
        { t:"10:32:51", p:24.72, vol:740, side:"S", large:false }
      ]
    },
    {
      code: "300812", market: "SZ", name: "天际液冷", industry: "算力液冷",
      tags: ["limit_up", "streak"], board_height: 3, open_count: 1,
      price: 28.92, pre_close: 24.10, pct_change: 20.00, turnover_rate: 18.4, float_cap_yi: 43.2,
      bid1_seal_yuan: 148000000, seal_float_ratio: 3.43, seal_amount_ratio: 19.2,
      large_buy_yuan: 98400000, large_sell_yuan: 42200000, net_large_yuan: 56200000, large_order_count: 29,
      asks: [[0,0],[0,0],[0,0],[0,0],[0,0]],
      bids: [[28.92,51175],[28.91,6420],[28.90,4890],[28.89,2910],[28.88,2150]],
      seal_history: [
        { t:"09:30", seal:0, pct:4.1 }, { t:"09:45", seal:0.74, pct:20.0 }, { t:"09:50", seal:0, pct:17.9 },
        { t:"09:53", seal:0.92, pct:20.0 }, { t:"10:05", seal:1.18, pct:20.0 }, { t:"10:20", seal:1.36, pct:20.0 },
        { t:"10:34", seal:1.48, pct:20.0 }
      ],
      ticks: [
        { t:"10:33:55", p:28.92, vol:2120, side:"B", large:true },
        { t:"10:33:20", p:28.92, vol:380, side:"S", large:false },
        { t:"10:32:41", p:28.92, vol:1860, side:"B", large:true }
      ]
    },
    {
      code: "002085", market: "SZ", name: "万丰奥威", industry: "低空经济",
      tags: ["limit_up", "streak"], board_height: 2, open_count: 0,
      price: 21.34, pre_close: 19.40, pct_change: 10.00, turnover_rate: 9.8, float_cap_yi: 412.0,
      bid1_seal_yuan: 312000000, seal_float_ratio: 0.76, seal_amount_ratio: 11.4,
      large_buy_yuan: 296000000, large_sell_yuan: 112000000, net_large_yuan: 184000000, large_order_count: 58,
      asks: [[0,0],[0,0],[0,0],[0,0],[0,0]],
      bids: [[21.34,146204],[21.33,22140],[21.32,14820],[21.31,9640],[21.30,11200]],
      seal_history: [
        { t:"09:30", seal:0, pct:1.8 }, { t:"09:42", seal:0, pct:5.6 }, { t:"09:54", seal:1.84, pct:10.0 },
        { t:"10:05", seal:2.35, pct:10.0 }, { t:"10:20", seal:2.82, pct:10.0 }, { t:"10:34", seal:3.12, pct:10.0 }
      ],
      ticks: [
        { t:"10:34:04", p:21.34, vol:6410, side:"B", large:true },
        { t:"10:33:30", p:21.34, vol:890, side:"B", large:false },
        { t:"10:32:58", p:21.34, vol:4920, side:"B", large:true }
      ]
    }
  ],

  alerts: [
    { id:"a1", time:"10:34:08", code:"300499", name:"高澜股份", type:"seal", label:"封涨停 · L3", pct:20.00, detail:"单笔扫板 3,420 万，封单增至 1.88 亿", focus:true },
    { id:"a2", time:"10:33:41", code:"002866", name:"云翼通航", type:"broken", label:"打开涨停 · 炸板", pct:7.64, detail:"买一封单骤降，连续大单主动砸盘", focus:true },
    { id:"a3", time:"10:32:55", code:"300890", name:"翔丰华", type:"rocket", label:"火箭发射", pct:20.00, detail:"2 分钟急拉 +6.4% 封死 20cm", focus:true },
    { id:"a4", time:"10:31:19", code:"000977", name:"浪潮信息", type:"delta", label:"大单异动 · L1 Δ", pct:5.18, detail:"相邻快照大单净流入 +1.15 亿", focus:false },
    { id:"a5", time:"10:28:11", code:"002948", name:"中科光域", type:"seal", label:"封单加厚 · L3", pct:10.02, detail:"买一封单突破 4.0 亿，封成比 38.4%", focus:true },
    { id:"a6", time:"10:22:10", code:"600584", name:"启明芯片", type:"seal", label:"回封涨停", pct:10.00, detail:"开板 3 分钟后大单回封 1.24 亿", focus:true },
    { id:"a7", time:"10:19:05", code:"603198", name:"深蓝动力", type:"broken", label:"打开涨停 · 炸板", pct:6.18, detail:"第 3 次开板，换手率升至 21.3%", focus:true }
  ],

  recommendations: {
    "2026-12-08": [
      { rank: 1, code: "002948", name: "中科光域", prob: 0.84, liquidity: "换手充分 · 可买评级 A",
        reason: "算力液冷绝对高标，昨日早盘充分换手后 09:34 封板且全天零开板，板块当日 7 只涨停共振；L3 封单稳定度达 94%，次日具备连板溢价预期。",
        risk: "已连续 5 板进入情绪加速区，若次日一字高开过一致需防放量分歧。" },
      { rank: 2, code: "300812", name: "天际液冷", prob: 0.78, liquidity: "换手回封 · 可买评级 A",
        reason: "20cm 中位换手龙，盘中经历一次健康分歧后由机构/大单主动扫板回封，封单结构干净且大单净额占成交额 18.6%，弹性高于主板跟风。",
        risk: "创业板波动较大，若核心高标中科光域断板则可能受情绪拖累。" },
      { rank: 3, code: "002085", name: "万丰奥威", prob: 0.72, liquidity: "容量趋势 · 可买评级 A+",
        reason: "低空经济大容量中军首板启动，成交额充沛无买不进风险，主力超大单净流入居板块第一，适合作为轮动承接观察标的。",
        risk: "盘子偏大，连板持续性依赖两市整体量能维持在 1.2 万亿以上。" }
    ],
    "2026-12-05": [
      { rank: 1, code: "603825", name: "华创智算", prob: 0.81, liquidity: "换手板 · 可买评级 A",
        reason: "算力液冷二进三弱转强确认，早盘缩量承接后放量突破前高，板块梯队完整。",
        risk: "关注次日开盘竞价是否维持红盘承接。" },
      { rank: 2, code: "002418", name: "恒瑞精工", prob: 0.74, liquidity: "换手板 · 可买评级 A",
        reason: "人形机器人细分前排，筹码结构轻且首次封板时间早于同类。",
        risk: "板块轮动节奏偏快，谨防冲高回落。" }
    ]
  },

  predictionsTop: [
    { rank: 1, code: "002948", name: "中科光域", prob: 0.842, industry: "算力液冷", board: "5板", buyable: "可成交" },
    { rank: 2, code: "603825", name: "华创智算", prob: 0.806, industry: "算力液冷", board: "3板", buyable: "可成交" },
    { rank: 3, code: "300812", name: "天际液冷", prob: 0.781, industry: "算力液冷", board: "2板", buyable: "可成交" },
    { rank: 4, code: "002866", name: "云翼通航", prob: 0.754, industry: "低空经济", board: "3板", buyable: "可成交" },
    { rank: 5, code: "002085", name: "万丰奥威", prob: 0.722, industry: "低空经济", board: "首板", buyable: "可成交" },
    { rank: 6, code: "002418", name: "恒瑞精工", prob: 0.695, industry: "人形机器人", board: "2板", buyable: "可成交" },
    { rank: 7, code: "300499", name: "高澜股份", prob: 0.668, industry: "算力液冷", board: "首板", buyable: "可成交" },
    { rank: 8, code: "600584", name: "启明芯片", prob: 0.631, industry: "半导体设备", board: "首板", buyable: "可成交" }
  ],

  tracking: {
    hit_rate: 36.8,
    avg_max_return: 4.92,
    avg_close_return: 2.18,
    details: [
      { rec_date:"12-08", code:"002948", name:"中科光域", rank:1, max_ret:10.02, close_ret:10.02, hit:true },
      { rec_date:"12-08", code:"300812", name:"天际液冷", rank:2, max_ret:20.00, close_ret:20.00, hit:true },
      { rec_date:"12-08", code:"002085", name:"万丰奥威", rank:3, max_ret:10.00, close_ret:10.00, hit:true },
      { rec_date:"12-05", code:"603825", name:"华创智算", rank:1, max_ret:10.00, close_ret:10.00, hit:true },
      { rec_date:"12-05", code:"002418", name:"恒瑞精工", rank:2, max_ret:5.40, close_ret:1.85, hit:false },
      { rec_date:"12-04", code:"603198", name:"深蓝动力", rank:1, max_ret:3.12, close_ret:-2.15, hit:false }
    ],
    navDates: ["11-10","11-13","11-18","11-21","11-26","12-01","12-04","12-09"],
    navLLM:   [1.00, 1.03, 1.07, 1.05, 1.11, 1.14, 1.13, 1.21],
    navML:    [1.00, 1.02, 1.04, 1.03, 1.07, 1.09, 1.08, 1.14],
    navBench: [1.00, 0.99, 1.02, 1.00, 1.01, 1.03, 1.02, 1.05]
  }
};
