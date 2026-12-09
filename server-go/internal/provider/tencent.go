package provider

import (
	"context"
	"fmt"
	"io"
	"net/http"
	"strconv"
	"strings"
	"sync"
	"time"

	"golang.org/x/text/encoding/simplifiedchinese"

	"github.com/stockadvisor/server-go/internal/model"
)

const (
	defaultTencentBaseURL = "https://qt.gtimg.cn"
	tencentBatchSize      = 60
	tencentMaxWorkers     = 6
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

// TencentProvider fetches real-time L1 + 5-level quotes via Tencent's high-throughput batch endpoint.
type TencentProvider struct {
	baseURL string
	client  *http.Client
	breaker *CircuitBreaker
}

// NewTencentProvider constructs a Tencent batch quote provider.
func NewTencentProvider(baseURL string) *TencentProvider {
	if baseURL == "" {
		baseURL = defaultTencentBaseURL
	}
	return &TencentProvider{
		baseURL: strings.TrimRight(baseURL, "/"),
		client: &http.Client{
			Timeout: 8 * time.Second,
			Transport: &http.Transport{
				MaxIdleConns:        20,
				MaxIdleConnsPerHost: 12,
				IdleConnTimeout:     60 * time.Second,
			},
		},
		breaker: NewCircuitBreaker("tencent_quote", 4, 30*time.Second),
	}
}

func (p *TencentProvider) Name() string                  { return "tencent_quote" }
func (p *TencentProvider) Health() model.ProviderHealth  { return p.breaker.Health() }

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
