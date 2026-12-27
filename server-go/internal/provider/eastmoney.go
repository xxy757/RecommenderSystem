package provider

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/stockadvisor/server-go/internal/model"
)

const (
	defaultEMPush2Base   = "https://push2.eastmoney.com"
	defaultEMPush2ExBase = "https://push2ex.eastmoney.com"
	eastMoneyUT          = "7eea3edcaed734bea9cbfc24409ed989"
)

// EastMoneyAlertNames maps push2ex getAllStockChanges event type IDs to readable Chinese labels.
var EastMoneyAlertNames = map[int]string{
	4:    "封涨停板",
	8:    "封跌停板",
	16:   "打开涨停板",
	32:   "打开跌停板",
	64:   "有大买盘",
	128:  "有大卖盘",
	8193: "大笔买入",
	8194: "大笔卖出",
	8201: "火箭发射",
	8202: "快速反弹",
	8203: "高台跳水",
	8204: "加速下跌",
	8207: "竞价上涨",
	8208: "竞价下跌",
	8209: "高开5日线",
	8210: "低开5日线",
	8211: "向上缺口",
	8212: "向下缺口",
	8213: "60日新高",
	8214: "60日新低",
	8215: "60日大幅上涨",
	8216: "60日大幅下跌",
}

// EastMoneyProvider wraps EastMoney Push2/Push2Ex endpoints with pacing and circuit breaking
// to avoid IP bans on domestic cloud VPS hosts.
type EastMoneyProvider struct {
	push2Base                               string
	push2ExBase                             string
	minInterval                             time.Duration
	rateMu                                  sync.Mutex
	lastReqAt                               time.Time
	client                                  *http.Client
	breaker                                 *CircuitBreaker
	poolBreaker, tickBreaker, minuteBreaker *CircuitBreaker
}

// NewEastMoneyProvider creates a rate-limited EastMoney hub data provider.
func NewEastMoneyProvider(push2Base, push2ExBase string, minInterval time.Duration) *EastMoneyProvider {
	if push2Base == "" {
		push2Base = defaultEMPush2Base
	}
	if push2ExBase == "" {
		push2ExBase = defaultEMPush2ExBase
	}
	if minInterval <= 0 {
		minInterval = 800 * time.Millisecond
	}
	return &EastMoneyProvider{
		push2Base:   strings.TrimRight(push2Base, "/"),
		push2ExBase: strings.TrimRight(push2ExBase, "/"),
		minInterval: minInterval,
		client: &http.Client{
			Timeout: 10 * time.Second,
			Transport: &http.Transport{
				MaxIdleConns:        8,
				MaxIdleConnsPerHost: 4,
				IdleConnTimeout:     60 * time.Second,
			},
		},
		breaker:       NewCircuitBreaker("eastmoney_hub", 3, 60*time.Second),
		poolBreaker:   NewCircuitBreaker("eastmoney_pools", 3, time.Minute),
		tickBreaker:   NewCircuitBreaker("eastmoney_ticks", 3, time.Minute),
		minuteBreaker: NewCircuitBreaker("eastmoney_minute", 3, 45*time.Second),
	}
}

func (p *EastMoneyProvider) Name() string                 { return "eastmoney_hub" }
func (p *EastMoneyProvider) Health() model.ProviderHealth { return p.breaker.Health() }

func (p *EastMoneyProvider) doJSON(ctx context.Context, rawURL string, out any, breaker *CircuitBreaker) error {
	if err := breaker.Allow(); err != nil {
		return err
	}

	// Enforce minimum spacing between outbound EastMoney requests.
	p.rateMu.Lock()
	if wait := p.minInterval - time.Since(p.lastReqAt); wait > 0 {
		select {
		case <-time.After(wait):
		case <-ctx.Done():
			p.rateMu.Unlock()
			return ctx.Err()
		}
	}
	p.lastReqAt = time.Now()
	p.rateMu.Unlock()

	start := time.Now()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, rawURL, nil)
	if err != nil {
		return err
	}
	req.Header.Set("User-Agent", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
	req.Header.Set("Referer", "https://quote.eastmoney.com/")
	req.Header.Set("Accept", "application/json, text/plain, */*")

	resp, err := p.client.Do(req)
	if err != nil {
		breaker.RecordFailure(err, time.Since(start))
		return err
	}
	defer resp.Body.Close()

	if resp.StatusCode != http.StatusOK {
		err = fmt.Errorf("eastmoney http %d", resp.StatusCode)
		breaker.RecordFailure(err, time.Since(start))
		return err
	}

	rawBytes, err := io.ReadAll(io.LimitReader(resp.Body, 16<<20))
	if err != nil {
		breaker.RecordFailure(err, time.Since(start))
		return err
	}
	if err := json.Unmarshal(rawBytes, out); err != nil {
		breaker.RecordFailure(err, time.Since(start))
		return err
	}

	breaker.RecordSuccess(time.Since(start))
	return nil
}

// FetchUniverse returns the full list of A-share stocks along with main/super-large money flow.
func (p *EastMoneyProvider) FetchUniverse(ctx context.Context) ([]UniverseStock, error) {
	const pageSize = 100 // EastMoney clist/get caps each page at 100 rows
	var all []UniverseStock
	seen := make(map[string]struct{}, 5600)

	for page := 1; page <= 70; page++ {
		q := url.Values{
			"pn":     {strconv.Itoa(page)},
			"pz":     {strconv.Itoa(pageSize)},
			"po":     {"1"},
			"np":     {"1"},
			"fltt":   {"2"},
			"invt":   {"2"},
			"fid":    {"f12"},
			"fs":     {"m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048"},
			"fields": {"f12,f13,f14,f62,f66"},
		}
		var resp struct {
			Data *struct {
				Total int               `json:"total"`
				Diff  []json.RawMessage `json:"diff"`
			} `json:"data"`
		}
		endpoint := p.push2Base + "/api/qt/clist/get?" + q.Encode()
		if err := p.doJSON(ctx, endpoint, &resp, p.breaker); err != nil {
			return nil, err
		}
		if resp.Data == nil || len(resp.Data.Diff) == 0 {
			break
		}

		addedThisPage := 0
		for _, raw := range resp.Data.Diff {
			var row map[string]any
			if err := json.Unmarshal(raw, &row); err != nil {
				continue
			}
			code := asString(row["f12"])
			if code == "" {
				continue
			}
			if _, dup := seen[code]; dup {
				continue
			}
			seen[code] = struct{}{}
			addedThisPage++
			mainFlow, mainOK := optionalFloat(row["f62"])
			superFlow, superOK := optionalFloat(row["f66"])
			all = append(all, UniverseStock{
				Code:                  code,
				Market:                MarketPrefix(code),
				Name:                  asString(row["f14"]),
				MainNetInflow:         mainFlow,
				SuperLargeInflow:      superFlow,
				MainNetInflowKnown:    mainOK,
				SuperLargeInflowKnown: superOK,
			})
		}
		if resp.Data.Total > 0 && len(all) == resp.Data.Total {
			return all, nil
		}
		if addedThisPage == 0 {
			break
		}
	}
	return nil, fmt.Errorf("incomplete EastMoney roster (%d stocks)", len(all))
}

// FetchSectors retrieves industry (m:90+t:2) or concept/theme (m:90+t:3) boards with capital flows.
func (p *EastMoneyProvider) FetchSectors(ctx context.Context, kind model.SectorKind) ([]model.SectorInfo, error) {
	fs := "m:90+t:2+f:!50"
	if kind == model.SectorConcept {
		fs = "m:90+t:3+f:!50"
	}

	const pageSize = 100 // EastMoney clist/get caps each page at 100 rows
	now := time.Now()
	var out []model.SectorInfo
	seen := make(map[string]struct{}, 512)

	for page := 1; page <= 10; page++ {
		q := url.Values{
			"pn":     {strconv.Itoa(page)},
			"pz":     {strconv.Itoa(pageSize)},
			"po":     {"1"},
			"np":     {"1"},
			"fltt":   {"2"},
			"invt":   {"2"},
			"fid":    {"f3"},
			"fs":     {fs},
			"fields": {"f2,f3,f4,f8,f12,f14,f62,f66,f69,f104,f105,f128,f136,f140"},
		}
		var resp struct {
			Data *struct {
				Total int              `json:"total"`
				Diff  []map[string]any `json:"diff"`
			} `json:"data"`
		}
		endpoint := p.push2Base + "/api/qt/clist/get?" + q.Encode()
		if err := p.doJSON(ctx, endpoint, &resp, p.breaker); err != nil {
			if len(out) > 0 {
				return out, nil
			}
			return nil, err
		}
		if resp.Data == nil || len(resp.Data.Diff) == 0 {
			break
		}
		addedThisPage := 0
		for _, row := range resp.Data.Diff {
			code := asString(row["f12"])
			name := asString(row["f14"])
			if code == "" || name == "" {
				continue
			}
			if _, dup := seen[code]; dup {
				continue
			}
			seen[code] = struct{}{}
			addedThisPage++
			out = append(out, model.SectorInfo{
				Code:             code,
				Name:             name,
				Kind:             kind,
				Price:            asFloat(row["f2"]),
				PctChange:        asFloat(row["f3"]),
				Change:           asFloat(row["f4"]),
				TurnoverRate:     asFloat(row["f8"]),
				MainNetInflow:    asFloat(row["f62"]),
				SuperLargeInflow: asFloat(row["f66"]),
				SuperLargePct:    asFloat(row["f69"]),
				UpCount:          asInt(row["f104"]),
				DownCount:        asInt(row["f105"]),
				LeaderName:       asString(row["f128"]),
				LeaderCode:       asString(row["f140"]),
				LeaderPct:        asFloat(row["f136"]),
				UpdatedAt:        now,
			})
		}
		if addedThisPage == 0 || (resp.Data.Total > 0 && len(out) >= resp.Data.Total) {
			break
		}
	}
	return out, nil
}

// FetchSectorConstituents fetches all stock codes belonging to a specific industry/concept sector (1:N).
func (p *EastMoneyProvider) FetchSectorConstituents(ctx context.Context, sectorCode string) ([]string, error) {
	q := url.Values{
		"pn":     {"1"},
		"pz":     {"500"},
		"po":     {"1"},
		"np":     {"1"},
		"fltt":   {"2"},
		"invt":   {"2"},
		"fid":    {"f3"},
		"fs":     {"b:" + sectorCode + "+f:!50"},
		"fields": {"f12"},
	}
	var resp struct {
		Data *struct {
			Diff []map[string]any `json:"diff"`
		} `json:"data"`
	}
	endpoint := p.push2Base + "/api/qt/clist/get?" + q.Encode()
	if err := p.doJSON(ctx, endpoint, &resp, p.breaker); err != nil {
		return nil, err
	}
	if resp.Data == nil {
		return nil, nil
	}
	codes := make([]string, 0, len(resp.Data.Diff))
	for _, row := range resp.Data.Diff {
		if c := asString(row["f12"]); c != "" {
			codes = append(codes, c)
		}
	}
	return codes, nil
}

// FetchLimitPool retrieves limit-up, broken-limit (true zbgc!), limit-down, or prev-limit-up pools.
func (p *EastMoneyProvider) FetchLimitPool(ctx context.Context, tradeDate string, poolType model.PoolType) ([]model.LimitPoolItem, error) {
	dateCompact := strings.ReplaceAll(tradeDate, "-", "")
	var path, sortField string
	switch poolType {
	case model.PoolLimitUp:
		path = "/getTopicZTPool"
		sortField = "fbt:asc"
	case model.PoolBroken:
		path = "/getTopicZBPool"
		sortField = "fbt:asc"
	case model.PoolLimitDown:
		path = "/getTopicDTPool"
		sortField = "fund:asc"
	case model.PoolPrevLimitUp:
		path = "/getYesterdayZTPool"
		sortField = "zs:desc"
	default:
		return nil, fmt.Errorf("unknown pool type: %s", poolType)
	}

	q := url.Values{
		"ut":        {eastMoneyUT},
		"dpt":       {"wz.ztzt"},
		"Pageindex": {"0"},
		"pagesize":  {"5000"},
		"sort":      {sortField},
		"date":      {dateCompact},
	}

	var resp struct {
		Data *struct {
			TC   int             `json:"tc"`
			Pool json.RawMessage `json:"pool"`
		} `json:"data"`
	}
	endpoint := p.push2ExBase + path + "?" + q.Encode()
	if err := p.doJSON(ctx, endpoint, &resp, p.poolBreaker); err != nil {
		return nil, err
	}
	if resp.Data == nil {
		return nil, fmt.Errorf("eastmoney %s response missing data", poolType)
	}
	poolRaw := strings.TrimSpace(string(resp.Data.Pool))
	if poolRaw == "" || poolRaw == "null" {
		return nil, fmt.Errorf("eastmoney %s response missing pool array", poolType)
	}
	var pool []map[string]any
	if err := json.Unmarshal(resp.Data.Pool, &pool); err != nil {
		return nil, fmt.Errorf("eastmoney %s pool array invalid: %w", poolType, err)
	}
	if resp.Data.TC > 0 && len(pool) != resp.Data.TC {
		return nil, fmt.Errorf("eastmoney %s pool count mismatch: tc=%d rows=%d", poolType, resp.Data.TC, len(pool))
	}
	if len(pool) == 0 {
		if resp.Data.TC != 0 {
			return nil, fmt.Errorf("eastmoney %s empty pool with tc=%d", poolType, resp.Data.TC)
		}
		return nil, nil
	}

	items := make([]model.LimitPoolItem, 0, len(pool))
	for _, row := range pool {
		code := asString(row["c"])
		if code == "" {
			return nil, fmt.Errorf("eastmoney %s row missing stock code", poolType)
		}
		var statDays, statBoards int
		if zttj, ok := row["zttj"].(map[string]any); ok {
			statDays = asInt(zttj["days"])
			statBoards = asInt(zttj["ct"])
		}

		boardHeight := asInt(row["lbc"])
		if boardHeight == 0 {
			boardHeight = asInt(row["ylbc"]) // yesterday board height in prev-ZT pool
		}
		if boardHeight == 0 && poolType == model.PoolLimitDown {
			boardHeight = asInt(row["days"])
		}

		openCount := asInt(row["zbc"])
		if openCount == 0 && poolType == model.PoolLimitDown {
			openCount = asInt(row["oc"])
		}

		items = append(items, model.LimitPoolItem{
			TradeDate:      tradeDate,
			PoolType:       poolType,
			Code:           code,
			Market:         MarketPrefix(code),
			Name:           asString(row["n"]),
			Price:          Round2(asFloat(row["p"]) / 1000.0),
			PctChange:      Round2(asFloat(row["zdp"])),
			LimitPrice:     Round2(asFloat(row["ztp"]) / 1000.0),
			AmountYuan:     asFloat(row["amount"]),
			FloatMarketCap: asFloat(row["ltsz"]),
			TurnoverRate:   Round2(asFloat(row["hs"])),
			BoardHeight:    boardHeight,
			FirstBoardTime: formatHHMMSSInt(asInt(row["fbt"])),
			LastBoardTime:  formatHHMMSSInt(asInt(row["lbt"])),
			SealAmountYuan: asFloat(row["fund"]),
			OpenCount:      openCount,
			Industry:       asString(row["hybk"]),
			StatDays:       statDays,
			StatBoards:     statBoards,
		})
	}
	return items, nil
}

// FetchIntradayAlerts pulls EastMoney's market-wide intraday alert stream (large buys/sells, rockets, seal/unseal).
func (p *EastMoneyProvider) FetchIntradayAlerts(ctx context.Context, limit int) ([]model.AlertEvent, error) {
	if limit <= 0 {
		limit = 60
	}
	q := url.Values{
		"type":      {"8201,8202,8193,4,32,64,8207,8213,8204,8203,8194,8,16,128"},
		"ut":        {eastMoneyUT},
		"pageindex": {"0"},
		"pagesize":  {strconv.Itoa(limit)},
		"dpt":       {"wzchanges"},
	}

	var resp struct {
		Data *struct {
			AllStock []map[string]any `json:"allstock"`
		} `json:"data"`
	}
	endpoint := p.push2ExBase + "/getAllStockChanges?" + q.Encode()
	if err := p.doJSON(ctx, endpoint, &resp, p.poolBreaker); err != nil {
		return nil, err
	}
	if resp.Data == nil {
		return nil, nil
	}

	now := time.Now()
	events := make([]model.AlertEvent, 0, len(resp.Data.AllStock))
	for _, row := range resp.Data.AllStock {
		code := asString(row["c"])
		if code == "" {
			continue
		}
		evType := asInt(row["t"])
		evTime := formatHHMMSSInt(asInt(row["tm"]))
		detail := asString(row["i"])
		name := EastMoneyAlertNames[evType]
		if name == "" {
			name = fmt.Sprintf("异动(%d)", evType)
		}

		// Parse approximate amount / pct from detail payload where available,
		// and render a clean readable Chinese detail instead of raw CSV floats.
		var amountYuan, pct float64
		parts := strings.Split(detail, ",")
		readableDetail := detail
		if len(parts) >= 4 {
			switch evType {
			case 64, 128: // volume, price, pct, amount
				pct = Round2(parseFloat(parts[2]) * 100)
				amountYuan = parseFloat(parts[3])
				price := parseFloat(parts[1])
				volShares := parseFloat(parts[0])
				switch {
				case price > 0 && volShares > 0:
					readableDetail = fmt.Sprintf("%d手 · 现价 %.2f · 涨幅 %+.2f%%", int64(volShares/100), price, pct)
				case price > 0:
					readableDetail = fmt.Sprintf("现价 %.2f · 涨幅 %+.2f%%", price, pct)
				}
			case 8193, 8194, 4, 8, 16, 32: // price, shares, ?, pct
				price := parseFloat(parts[0])
				shares := parseFloat(parts[1])
				amountYuan = Round2(price * shares)
				pct = Round2(parseFloat(parts[3]) * 100)
				switch {
				case price > 0 && shares > 0:
					readableDetail = fmt.Sprintf("%d手 · 现价 %.2f · 涨幅 %+.2f%%", int64(shares/100), price, pct)
				case price > 0:
					readableDetail = fmt.Sprintf("现价 %.2f · 涨幅 %+.2f%%", price, pct)
				}
			}
		} else if len(parts) == 3 {
			// 3-field payloads (e.g. 8201 火箭发射): pct_ratio, price, short_window_pct_ratio
			if p0, ok0 := parseFloatStrict(parts[0]); ok0 {
				if price, ok1 := parseFloatStrict(parts[1]); ok1 {
					pct = Round2(p0 * 100)
					readableDetail = fmt.Sprintf("现价 %.2f · 涨幅 %+.2f%%", price, pct)
					if strings.TrimSpace(parts[2]) != strings.TrimSpace(parts[0]) {
						if p2, ok2 := parseFloatStrict(parts[2]); ok2 {
							readableDetail += fmt.Sprintf(" · 短时 %+.2f%%", Round2(p2*100))
						}
					}
				}
			}
		}

		events = append(events, model.AlertEvent{
			ID:         fmt.Sprintf("em-%s-%s-%d", evTime, code, evType),
			EventTime:  evTime,
			Code:       code,
			Name:       asString(row["n"]),
			EventType:  strconv.Itoa(evType),
			EventName:  name,
			Detail:     readableDetail,
			AmountYuan: amountYuan,
			PctChange:  pct,
			Source:     "eastmoney",
			CreatedAt:  now,
		})
	}
	return events, nil
}

// FetchStockTicks retrieves intraday tick-by-tick trade records for one L3 focus stock.
func (p *EastMoneyProvider) FetchStockTicks(ctx context.Context, code string, tradeDate string, limit int, largeThreshold float64) ([]model.FocusTick, error) {
	if limit <= 0 {
		limit = 500
	}
	if largeThreshold <= 0 {
		largeThreshold = 500000
	}
	q := url.Values{
		"fields1": {"f1,f2,f3,f4"},
		"fields2": {"f51,f52,f53,f54,f55"},
		"pos":     {fmt.Sprintf("-%d", limit)},
		"secid":   {EastMoneySecID(code)},
	}

	var resp struct {
		Data *struct {
			Code    string   `json:"code"`
			Details []string `json:"details"`
		} `json:"data"`
	}
	endpoint := p.push2Base + "/api/qt/stock/details/get?" + q.Encode()
	if err := p.doJSON(ctx, endpoint, &resp, p.tickBreaker); err != nil {
		return nil, err
	}
	if resp.Data == nil || len(resp.Data.Details) == 0 {
		return nil, nil
	}

	ticks := make([]model.FocusTick, 0, len(resp.Data.Details))
	for _, line := range resp.Data.Details {
		parts := strings.Split(line, ",")
		if len(parts) < 5 {
			continue
		}
		price := parseFloat(parts[1])
		volLots := parseInt64(parts[2])
		tradeCnt := int(parseInt64(parts[3]))
		sideCode := strings.TrimSpace(parts[4])

		side := "N"
		switch sideCode {
		case "2":
			side = "B"
		case "1":
			side = "S"
		}
		amount := Round2(price * float64(volLots) * 100.0)
		ticks = append(ticks, model.FocusTick{
			TradeDate:    tradeDate,
			Code:         code,
			TickTime:     strings.TrimSpace(parts[0]),
			Price:        price,
			VolumeLots:   volLots,
			AmountYuan:   amount,
			TradeCount:   tradeCnt,
			Side:         side,
			IsLargeOrder: amount >= largeThreshold,
		})
	}
	return ticks, nil
}

func formatHHMMSSInt(v int) string {
	if v <= 0 {
		return ""
	}
	s := fmt.Sprintf("%06d", v)
	if len(s) != 6 {
		return s
	}
	return s[0:2] + ":" + s[2:4] + ":" + s[4:6]
}

func asString(v any) string {
	if v == nil {
		return ""
	}
	switch x := v.(type) {
	case string:
		if x == "-" {
			return ""
		}
		return strings.TrimSpace(x)
	case float64:
		return strconv.FormatInt(int64(x), 10)
	default:
		return strings.TrimSpace(fmt.Sprint(x))
	}
}

func optionalFloat(v any) (float64, bool) {
	if v == nil {
		return 0, false
	}
	switch x := v.(type) {
	case float64:
		return x, true
	case int:
		return float64(x), true
	case int64:
		return float64(x), true
	case string:
		s := strings.TrimSpace(x)
		if s == "" || s == "-" {
			return 0, false
		}
		f, err := strconv.ParseFloat(s, 64)
		return f, err == nil
	default:
		return 0, false
	}
}

func parseFloatStrict(s string) (float64, bool) {
	s = strings.TrimSpace(s)
	if s == "" || s == "-" {
		return 0, false
	}
	v, err := strconv.ParseFloat(s, 64)
	if err != nil {
		return 0, false
	}
	return v, true
}

func asFloat(v any) float64 {
	if v == nil {
		return 0
	}
	switch x := v.(type) {
	case float64:
		return x
	case int:
		return float64(x)
	case int64:
		return float64(x)
	case string:
		return parseFloat(x)
	default:
		return parseFloat(fmt.Sprint(x))
	}
}

func asInt(v any) int {
	return int(asFloat(v))
}

// FetchMinute pulls intraday minute bars including morning (09:15-09:29) and closing (14:57-15:00)
// call auction trajectories via EastMoney trends2 (iscr=1), isolated on its own circuit breaker.
func (p *EastMoneyProvider) FetchMinute(ctx context.Context, code string) ([]model.MinutePoint, float64, string, string, error) {
	code = strings.TrimSpace(code)
	if len(code) != 6 {
		return nil, 0, "", "", fmt.Errorf("eastmoney minute: invalid stock code %q", code)
	}
	for i := 0; i < 6; i++ {
		if code[i] < '0' || code[i] > '9' {
			return nil, 0, "", "", fmt.Errorf("eastmoney minute: invalid stock code %q", code)
		}
	}
	q := url.Values{
		"fields1": {"f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,f12,f13"},
		"fields2": {"f51,f52,f53,f54,f55,f56,f57,f58"},
		"iscr":    {"1"},
		"ndays":   {"1"},
		"secid":   {EastMoneySecID(code)},
		"ut":      {eastMoneyUT},
	}
	var resp struct {
		Data *struct {
			Code     string   `json:"code"`
			PreClose float64  `json:"preClose"`
			Trends   []string `json:"trends"`
		} `json:"data"`
	}
	endpoint := p.push2Base + "/api/qt/stock/trends2/get?" + q.Encode()
	if err := p.doJSON(ctx, endpoint, &resp, p.minuteBreaker); err != nil {
		return nil, 0, "", "", err
	}
	if resp.Data == nil || len(resp.Data.Trends) == 0 {
		return nil, 0, "", "", fmt.Errorf("eastmoney minute: empty trends for %s", code)
	}
	tradeDate := ""
	points := make([]model.MinutePoint, 0, len(resp.Data.Trends))
	hasMatchedTrade := false
	for _, line := range resp.Data.Trends {
		parts := strings.Split(line, ",")
		if len(parts) < 8 {
			continue
		}
		ts := strings.TrimSpace(parts[0])
		if len(ts) < 16 {
			continue
		}
		if tradeDate == "" {
			tradeDate = ts[:10]
		}
		hhmm := ts[11:16]
		if hhmm < "09:15" || hhmm > "15:00" {
			continue
		}
		price := parseFloat(parts[2]) // close of this minute slot
		if price <= 0 {
			price = parseFloat(parts[1])
		}
		if price <= 0 {
			continue
		}
		volLots := parseInt64(parts[5])
		amountYuan := Round2(parseFloat(parts[6]))
		avgPrice := Round2(parseFloat(parts[7]))
		if volLots > 0 || amountYuan > 0 {
			hasMatchedTrade = true
		}
		// During 09:15-09:25 unmatched virtual auction, EastMoney puts preClose in avgPrice;
		// zero it out so the chart does not plot a misleading VWAP line before any trade executes.
		if hhmm <= "09:25" && !hasMatchedTrade && volLots == 0 && amountYuan == 0 {
			avgPrice = 0
		}
		points = append(points, model.MinutePoint{
			Time:       hhmm,
			Price:      price,
			AvgPrice:   avgPrice,
			VolumeLots: volLots,
			AmountYuan: amountYuan,
			Phase:      model.MinutePhase(hhmm),
		})
	}
	if len(points) == 0 {
		return nil, 0, "", "", fmt.Errorf("eastmoney minute: no valid points for %s", code)
	}
	return points, Round2(resp.Data.PreClose), tradeDate, "eastmoney", nil
}

func (p *EastMoneyProvider) DetailHealths() []model.ProviderHealth {
	return []model.ProviderHealth{p.poolBreaker.Health(), p.tickBreaker.Health(), p.minuteBreaker.Health()}
}
