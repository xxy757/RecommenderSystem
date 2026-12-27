package provider

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"

	"golang.org/x/text/encoding/simplifiedchinese"

	"github.com/stockadvisor/server-go/internal/model"
)

const (
	defaultTencentBaseURL     = "https://qt.gtimg.cn"
	defaultTencentIFZQBaseURL = "https://web.ifzq.gtimg.cn"
	tencentBatchSize          = 60
	tencentMaxWorkers         = 6
)

// DefaultIndices lists the core A-share benchmark indices tracked by the hub.
var DefaultIndices = []string{
	"sh000001", // 上证指数
	"sz399001", // 深证成指
	"sz399006", // 创业板指
	"sh000688", // 科创50
	"sh000300", // 沪深300
	"bj899050", // 北证50
}

var _ ChartDataProvider = (*TencentProvider)(nil)

// TencentProvider fetches real-time L1 + 5-level quotes via Tencent's high-throughput batch endpoint.
type TencentProvider struct {
	baseURL      string
	ifzqBaseURL  string
	client       *http.Client
	breaker      *CircuitBreaker
	chartBreaker *CircuitBreaker
}

// NewTencentProvider constructs a Tencent batch quote provider.
func NewTencentProvider(baseURL string) *TencentProvider {
	if baseURL == "" {
		baseURL = defaultTencentBaseURL
	}
	return &TencentProvider{
		baseURL:     strings.TrimRight(baseURL, "/"),
		ifzqBaseURL: defaultTencentIFZQBaseURL,
		client: &http.Client{
			Timeout: 8 * time.Second,
			Transport: &http.Transport{
				MaxIdleConns:        20,
				MaxIdleConnsPerHost: 12,
				IdleConnTimeout:     60 * time.Second,
			},
		},
		breaker:      NewCircuitBreaker("tencent_quote", 4, 30*time.Second),
		chartBreaker: NewCircuitBreaker("tencent_chart", 4, 30*time.Second),
	}
}

// SetIFZQBaseURL overrides the Tencent IFZQ (minute / fqkline) endpoint base URL.
// Primarily used by tests with httptest servers.
func (p *TencentProvider) SetIFZQBaseURL(baseURL string) {
	baseURL = strings.TrimSpace(baseURL)
	if baseURL == "" {
		baseURL = defaultTencentIFZQBaseURL
	}
	p.ifzqBaseURL = strings.TrimRight(baseURL, "/")
}

func (p *TencentProvider) Name() string                 { return "tencent_quote" }
func (p *TencentProvider) Health() model.ProviderHealth { return p.breaker.Health() }

// FetchIndices retrieves snapshots for major A-share indices.
func (p *TencentProvider) FetchIndices(ctx context.Context) ([]model.IndexQuote, error) {
	if err := p.breaker.Allow(); err != nil {
		return nil, err
	}
	start := time.Now()
	body, err := p.fetchBatchRaw(ctx, DefaultIndices)
	if err != nil {
		p.breaker.RecordFailure(err, time.Since(start))
		return nil, err
	}
	quotes := parseTencentBody(body)
	p.breaker.RecordSuccess(time.Since(start))

	indices := make([]model.IndexQuote, 0, len(quotes))
	for _, q := range quotes {
		indices = append(indices, model.IndexQuote{
			Symbol:     q.Market + q.Code,
			Code:       q.Code,
			Name:       q.Name,
			Price:      q.Price,
			PreClose:   q.PreClose,
			Open:       q.Open,
			High:       q.High,
			Low:        q.Low,
			Change:     q.Change,
			PctChange:  q.PctChange,
			AmountYuan: q.AmountYuan,
			QuoteTime:  q.QuoteTime,
		})
	}
	return indices, nil
}

// FetchQuotes concurrently fetches L1 + 5-level quotes for the provided 6-digit stock codes.
func (p *TencentProvider) FetchQuotes(ctx context.Context, codes []string) ([]model.StockQuote, error) {
	if len(codes) == 0 {
		return nil, nil
	}
	if err := p.breaker.Allow(); err != nil {
		return nil, err
	}

	symbols := make([]string, 0, len(codes))
	for _, c := range codes {
		c = strings.TrimSpace(c)
		if c == "" {
			continue
		}
		if strings.HasPrefix(c, "sh") || strings.HasPrefix(c, "sz") || strings.HasPrefix(c, "bj") {
			symbols = append(symbols, c)
		} else {
			symbols = append(symbols, MarketPrefix(c)+c)
		}
	}

	var batches [][]string
	for i := 0; i < len(symbols); i += tencentBatchSize {
		end := i + tencentBatchSize
		if end > len(symbols) {
			end = len(symbols)
		}
		batches = append(batches, symbols[i:end])
	}

	start := time.Now()
	jobs := make(chan []string, len(batches))
	for _, b := range batches {
		jobs <- b
	}
	close(jobs)

	var (
		mu       sync.Mutex
		all      = make([]model.StockQuote, 0, len(symbols))
		firstErr error
		okCount  int
		wg       sync.WaitGroup
	)

	workers := tencentMaxWorkers
	if len(batches) < workers {
		workers = len(batches)
	}
	for w := 0; w < workers; w++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for batch := range jobs {
				body, err := p.fetchBatchRaw(ctx, batch)
				if err != nil {
					mu.Lock()
					if firstErr == nil {
						firstErr = err
					}
					mu.Unlock()
					continue
				}
				parsed := parseTencentBody(body)
				mu.Lock()
				all = append(all, parsed...)
				okCount++
				mu.Unlock()
			}
		}()
	}
	wg.Wait()

	if okCount == 0 && firstErr != nil {
		p.breaker.RecordFailure(firstErr, time.Since(start))
		return nil, firstErr
	}
	p.breaker.RecordSuccess(time.Since(start))
	return all, nil
}

func (p *TencentProvider) fetchBatchRaw(ctx context.Context, symbols []string) (string, error) {
	url := fmt.Sprintf("%s/q=%s", p.baseURL, strings.Join(symbols, ","))
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return "", err
	}
	req.Header.Set("User-Agent", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)")
	req.Header.Set("Referer", "https://gu.qq.com/")

	resp, err := p.client.Do(req)
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()

	if resp.StatusCode != http.StatusOK {
		return "", fmt.Errorf("tencent http %d", resp.StatusCode)
	}

	rawBytes, err := io.ReadAll(io.LimitReader(resp.Body, 4<<20))
	if err != nil {
		return "", err
	}
	utf8Bytes, err := simplifiedchinese.GBK.NewDecoder().Bytes(rawBytes)
	if err != nil {
		return string(rawBytes), nil
	}
	return string(utf8Bytes), nil
}

// parseTencentBody parses Tencent's `v_sz000001="51~平安银行~000001~..."` response lines.
func parseTencentBody(body string) []model.StockQuote {
	now := time.Now()
	lines := strings.Split(body, "\n")
	out := make([]model.StockQuote, 0, len(lines))

	for _, line := range lines {
		line = strings.TrimSpace(line)
		if !strings.HasPrefix(line, "v_") {
			continue
		}
		eqIdx := strings.IndexByte(line, '=')
		if eqIdx < 4 {
			continue
		}
		sym := strings.TrimPrefix(line[:eqIdx], "v_")
		market := ""
		if len(sym) >= 2 {
			market = sym[:2]
		}

		payload := strings.TrimSpace(line[eqIdx+1:])
		payload = strings.TrimSuffix(payload, ";")
		payload = strings.Trim(payload, `"`)
		if payload == "" {
			continue
		}

		parts := strings.Split(payload, "~")
		if len(parts) < 39 {
			continue
		}

		code := strings.TrimSpace(parts[2])
		if code == "" {
			continue
		}
		if market == "" {
			market = MarketPrefix(code)
		}

		q := model.StockQuote{
			Code:               code,
			Market:             market,
			Name:               strings.TrimSpace(parts[1]),
			Price:              parseFloat(parts[3]),
			PreClose:           parseFloat(parts[4]),
			Open:               parseFloat(parts[5]),
			VolumeLots:         parseInt64(parts[6]),
			OuterVolLots:       parseInt64(parts[7]),
			InnerVolLots:       parseInt64(parts[8]),
			QuoteTime:          safePart(parts, 30),
			Change:             parseFloat(safePart(parts, 31)),
			PctChange:          parseFloat(safePart(parts, 32)),
			High:               parseFloat(safePart(parts, 33)),
			Low:                parseFloat(safePart(parts, 34)),
			AmountYuan:         parseFloat(safePart(parts, 37)) * 10000.0, // 万元 -> 元
			TurnoverRate:       parseFloat(safePart(parts, 38)),
			FloatMarketCapYuan: parseFloat(safePart(parts, 44)) * 1e8, // 亿元 -> 元
			TotalMarketCapYuan: parseFloat(safePart(parts, 45)) * 1e8,
			LimitUpPrice:       parseFloat(safePart(parts, 47)),
			LimitDownPrice:     parseFloat(safePart(parts, 48)),
			VolumeRatio:        parseFloat(safePart(parts, 49)),
			UpdatedAt:          now,
		}
		if q.LimitUpPrice < 0 {
			q.LimitUpPrice = 0
		}
		if q.LimitDownPrice < 0 {
			q.LimitDownPrice = 0
		}

		// Tencent returns STAR board (688/689) total/outer/inner volumes in shares (股),
		// while orderbook bid/ask levels remain in lots (手). Normalize volume fields to lots.
		if isShareVolume(code, q.Price, q.VolumeLots, q.AmountYuan) {
			q.VolumeLots = sharesToLots(q.VolumeLots)
			q.OuterVolLots = sharesToLots(q.OuterVolLots)
			q.InnerVolLots = sharesToLots(q.InnerVolLots)
		}

		// Bids 1..5: indices (9,10), (11,12), (13,14), (15,16), (17,18)
		for i := 0; i < 5; i++ {
			q.Bids[i] = model.OrderLevel{
				Price:      parseFloat(safePart(parts, 9+i*2)),
				VolumeLots: parseInt64(safePart(parts, 10+i*2)),
			}
		}
		// Asks 1..5: indices (19,20), (21,22), (23,24), (25,26), (27,28)
		for i := 0; i < 5; i++ {
			q.Asks[i] = model.OrderLevel{
				Price:      parseFloat(safePart(parts, 19+i*2)),
				VolumeLots: parseInt64(safePart(parts, 20+i*2)),
			}
		}

		out = append(out, q)
	}
	return out
}

func safePart(parts []string, idx int) string {
	if idx < 0 || idx >= len(parts) {
		return ""
	}
	return strings.TrimSpace(parts[idx])
}

func parseFloat(s string) float64 {
	s = strings.TrimSpace(s)
	if s == "" || s == "-" {
		return 0
	}
	v, err := strconv.ParseFloat(s, 64)
	if err != nil {
		return 0
	}
	return v
}

func parseInt64(s string) int64 {
	s = strings.TrimSpace(s)
	if s == "" || s == "-" {
		return 0
	}
	v, err := strconv.ParseInt(s, 10, 64)
	if err != nil {
		f, err2 := strconv.ParseFloat(s, 64)
		if err2 != nil {
			return 0
		}
		return int64(f)
	}
	return v
}

// isShareVolume reports whether a Tencent volume field is denominated in shares (股)
// instead of lots (手=100 shares). Confirmed on STAR board (688/689) where amt/(vol*price) ≈ 1.
func isShareVolume(code string, price float64, vol int64, amountYuan float64) bool {
	if vol > 0 && price > 0 && amountYuan > 0 {
		ratio := amountYuan / (float64(vol) * price)
		if ratio > 0 && ratio < 10.0 {
			return true
		}
		if ratio >= 10.0 {
			return false
		}
	}
	return strings.HasPrefix(code, "688") || strings.HasPrefix(code, "689")
}

func sharesToLots(shares int64) int64 {
	if shares <= 0 {
		return 0
	}
	return (shares + 50) / 100
}

// FetchMinute fetches the current trading day's intraday minute chart from Tencent IFZQ.
func (p *TencentProvider) FetchMinute(ctx context.Context, code string) ([]model.MinutePoint, float64, string, string, error) {
	code = strings.TrimSpace(code)
	if !isValidNumericCode(code) {
		return nil, 0, "", "", fmt.Errorf("tencent minute: invalid stock code %q", code)
	}
	if err := p.chartBreaker.Allow(); err != nil {
		return nil, 0, "", "", err
	}
	start := time.Now()
	sym := MarketPrefix(code) + code
	endpoint := fmt.Sprintf("%s/appstock/app/minute/query?code=%s", p.ifzqBaseURL, sym)
	raw, err := p.fetchIFZQRaw(ctx, endpoint)
	if err != nil {
		p.chartBreaker.RecordFailure(err, time.Since(start))
		return nil, 0, "", "", err
	}
	points, preClose, tradeDate, err := parseTencentMinuteJSON(raw, sym, code)
	if err != nil {
		p.chartBreaker.RecordFailure(err, time.Since(start))
		return nil, 0, "", "", err
	}
	p.chartBreaker.RecordSuccess(time.Since(start))
	return points, preClose, tradeDate, "tencent", nil
}

// FetchDailyKline fetches daily K-lines (forward-adjusted by default) from Tencent IFZQ.
func (p *TencentProvider) FetchDailyKline(ctx context.Context, code string, days int, adjust string) ([]model.KlineBar, string, error) {
	code = strings.TrimSpace(code)
	if !isValidNumericCode(code) {
		return nil, "", fmt.Errorf("tencent kline: invalid stock code %q", code)
	}
	if days <= 0 {
		days = 320
	}
	if days > 640 {
		days = 640
	}
	adjust = strings.ToLower(strings.TrimSpace(adjust))
	if adjust == "" {
		adjust = "qfq"
	}
	if err := p.chartBreaker.Allow(); err != nil {
		return nil, "", err
	}
	start := time.Now()
	sym := MarketPrefix(code) + code
	endpoint := fmt.Sprintf("%s/appstock/app/fqkline/get?param=%s,day,,,%d,%s", p.ifzqBaseURL, sym, days, adjust)
	raw, err := p.fetchIFZQRaw(ctx, endpoint)
	if err != nil {
		p.chartBreaker.RecordFailure(err, time.Since(start))
		return nil, "", err
	}
	bars, err := parseTencentKlineJSON(raw, sym, code)
	if err != nil {
		p.chartBreaker.RecordFailure(err, time.Since(start))
		return nil, "", err
	}
	if len(bars) > days {
		bars = bars[len(bars)-days:]
	}
	p.chartBreaker.RecordSuccess(time.Since(start))
	return bars, "tencent", nil
}

func (p *TencentProvider) fetchIFZQRaw(ctx context.Context, rawURL string) (string, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, rawURL, nil)
	if err != nil {
		return "", err
	}
	req.Header.Set("User-Agent", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)")
	req.Header.Set("Referer", "https://gu.qq.com/")
	resp, err := p.client.Do(req)
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return "", fmt.Errorf("tencent ifzq http %d", resp.StatusCode)
	}
	rawBytes, err := io.ReadAll(io.LimitReader(resp.Body, 8<<20))
	if err != nil {
		return "", err
	}
	return string(rawBytes), nil
}

func parseTencentMinuteJSON(raw, sym, code string) ([]model.MinutePoint, float64, string, error) {
	var resp struct {
		Data map[string]struct {
			Data struct {
				Date string   `json:"date"`
				Data []string `json:"data"`
			} `json:"data"`
			Qt map[string][]any `json:"qt"`
		} `json:"data"`
	}
	if err := json.Unmarshal([]byte(raw), &resp); err != nil {
		return nil, 0, "", fmt.Errorf("tencent minute: decode json: %w", err)
	}
	entry, ok := resp.Data[sym]
	if !ok {
		for key, candidate := range resp.Data {
			if strings.HasSuffix(key, code) {
				entry = candidate
				sym = key
				ok = true
				break
			}
		}
	}
	if !ok || len(entry.Data.Data) == 0 {
		return nil, 0, "", fmt.Errorf("tencent minute: empty data for %s", sym)
	}
	preClose := 0.0
	if arr, exists := entry.Qt[sym]; exists && len(arr) > 4 {
		preClose = asFloat(arr[4])
	}
	if preClose <= 0 {
		for _, arr := range entry.Qt {
			if len(arr) > 4 {
				if v := asFloat(arr[4]); v > 0 {
					preClose = v
					break
				}
			}
		}
	}
	tradeDate := formatTencentDate(entry.Data.Date)
	points := make([]model.MinutePoint, 0, len(entry.Data.Data))
	shareUnit := strings.HasPrefix(code, "688") || strings.HasPrefix(code, "689")
	for _, line := range entry.Data.Data {
		fields := strings.Fields(line)
		if len(fields) < 4 {
			continue
		}
		p := parseFloat(fields[1])
		v := parseInt64(fields[2])
		a := parseFloat(fields[3])
		if p > 0 && v > 0 && a > 0 {
			shareUnit = isShareVolume(code, p, v, a)
			break
		}
	}
	var prevCumLots int64
	var prevCumAmount float64
	for _, line := range entry.Data.Data {
		fields := strings.Fields(line)
		if len(fields) < 3 {
			continue
		}
		rawTime := fields[0]
		if len(rawTime) < 4 {
			continue
		}
		timeLabel := rawTime[:2] + ":" + rawTime[2:4]
		if timeLabel < "09:15" || timeLabel > "15:00" {
			continue
		}
		price := parseFloat(fields[1])
		cumVol := parseInt64(fields[2])
		cumAmount := 0.0
		if len(fields) >= 4 {
			cumAmount = parseFloat(fields[3])
		}
		cumLots := cumVol
		if shareUnit {
			cumLots = sharesToLots(cumVol)
		}
		volDelta := cumLots - prevCumLots
		if volDelta < 0 {
			volDelta = 0
		}
		amtDelta := cumAmount - prevCumAmount
		if amtDelta < 0 {
			amtDelta = 0
		}
		prevCumLots = cumLots
		prevCumAmount = cumAmount
		avgPrice := price
		if cumVol > 0 && cumAmount > 0 {
			denom := float64(cumVol) * 100.0
			if shareUnit {
				denom = float64(cumVol)
			}
			avgPrice = Round2(cumAmount / denom)
		}
		points = append(points, model.MinutePoint{
			Time:       timeLabel,
			Price:      price,
			AvgPrice:   avgPrice,
			VolumeLots: volDelta,
			AmountYuan: Round2(amtDelta),
			Phase:      model.MinutePhase(timeLabel),
		})
	}
	if len(points) == 0 {
		return nil, 0, "", fmt.Errorf("tencent minute: no valid points for %s", sym)
	}
	return points, preClose, tradeDate, nil
}

func parseTencentKlineJSON(raw, sym, code string) ([]model.KlineBar, error) {
	var resp struct {
		Data map[string]struct {
			QfqDay [][]any `json:"qfqday"`
			Day    [][]any `json:"day"`
		} `json:"data"`
	}
	if err := json.Unmarshal([]byte(raw), &resp); err != nil {
		return nil, fmt.Errorf("tencent kline: decode json: %w", err)
	}
	entry, ok := resp.Data[sym]
	if !ok {
		for key, candidate := range resp.Data {
			if strings.HasSuffix(key, code) {
				entry = candidate
				sym = key
				ok = true
				break
			}
		}
	}
	if !ok {
		return nil, fmt.Errorf("tencent kline: empty data for %s", sym)
	}
	rows := entry.QfqDay
	if len(rows) == 0 {
		rows = entry.Day
	}
	if len(rows) == 0 {
		return nil, fmt.Errorf("tencent kline: no bars for %s", sym)
	}
	bars := make([]model.KlineBar, 0, len(rows))
	for _, row := range rows {
		if len(row) < 6 {
			continue
		}
		tradeDate := formatTencentDate(asString(row[0]))
		if tradeDate == "" {
			continue
		}
		open := asFloat(row[1])
		closePrice := asFloat(row[2])
		high := asFloat(row[3])
		low := asFloat(row[4])
		volLots := int64(asFloat(row[5]))
		amountYuan := 0.0
		if len(row) >= 7 {
			if v := asFloat(row[6]); v > 0 {
				amountYuan = v
			}
		}
		bars = append(bars, model.KlineBar{
			TradeDate:  tradeDate,
			Open:       open,
			High:       high,
			Low:        low,
			Close:      closePrice,
			VolumeLots: volLots,
			AmountYuan: amountYuan,
		})
	}
	if len(bars) == 0 {
		return nil, fmt.Errorf("tencent kline: no valid bars for %s", sym)
	}
	sort.Slice(bars, func(i, j int) bool { return bars[i].TradeDate < bars[j].TradeDate })
	fillKlinePctChange(bars)
	return bars, nil
}

func formatTencentDate(raw string) string {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return ""
	}
	if strings.Contains(raw, "-") {
		if len(raw) >= 10 {
			return raw[:10]
		}
		return raw
	}
	if len(raw) == 8 {
		return raw[0:4] + "-" + raw[4:6] + "-" + raw[6:8]
	}
	return raw
}

// fillKlinePctChange computes pct_change vs the previous bar's close for ascending bars.
func fillKlinePctChange(bars []model.KlineBar) {
	prevClose := 0.0
	for i := range bars {
		if i > 0 && prevClose > 0 {
			bars[i].PctChange = Round2((bars[i].Close - prevClose) / prevClose * 100.0)
		} else {
			bars[i].PctChange = 0
		}
		prevClose = bars[i].Close
	}
}
