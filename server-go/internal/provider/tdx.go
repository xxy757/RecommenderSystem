package provider

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net"
	"strings"
	"sync"
	"time"

	"github.com/stockadvisor/server-go/internal/model"
)

const (
	tdxProviderName        = "tdx_tcp"
	tdxQuoteBatchSize      = 80
	tdxMaxTransactionCount = 2000
	defaultTDXTimeout      = 3 * time.Second
)

// DefaultTDXHosts is the built-in public Tongdaxin HQ server pool.
// Override with HUB_TDX_HOSTS (comma-separated host:port list).
var DefaultTDXHosts = []string{
	"124.71.187.122:7709",
	"122.51.120.217:7709",
	"111.229.247.189:7709",
	"122.51.232.182:7709",
	"118.25.98.114:7709",
	"124.70.199.56:7709",
	"110.41.147.114:7709",
	"62.234.50.143:7709",
	"81.70.151.186:7709",
	"180.153.18.170:7709",
}

var defaultIndexNames = map[string]string{
	"sh000001": "上证指数",
	"sz399001": "深证成指",
	"sz399006": "创业板指",
	"sh000688": "科创50",
	"sh000300": "沪深300",
	"bj899050": "北证50",
}

var _ QuoteProvider = (*TDXProvider)(nil)

// TDXProvider is a pure-Go Tongdaxin (TDX) binary TCP backup provider.
// Connections are established lazily on the first request or SelectFastestHost call.
type TDXProvider struct {
	hosts   []string
	timeout time.Duration
	breaker *CircuitBreaker

	mu            sync.Mutex
	conn          net.Conn
	connHost      string
	preferredHost string
}

// NewTDXProvider constructs a lazy TDX provider. It never dials during construction.
func NewTDXProvider(hosts []string, timeout time.Duration) *TDXProvider {
	cleaned := make([]string, 0, len(hosts))
	for _, raw := range hosts {
		h := strings.TrimSpace(raw)
		if h == "" {
			continue
		}
		if !strings.Contains(h, ":") {
			h = net.JoinHostPort(h, "7709")
		}
		cleaned = append(cleaned, h)
	}
	if len(cleaned) == 0 {
		cleaned = append(cleaned, DefaultTDXHosts...)
	}
	if timeout <= 0 {
		timeout = defaultTDXTimeout
	}
	return &TDXProvider{
		hosts:   cleaned,
		timeout: timeout,
		breaker: NewCircuitBreaker(tdxProviderName, 3, 30*time.Second),
	}
}

// Name implements QuoteProvider.
func (p *TDXProvider) Name() string { return tdxProviderName }

// Health returns TDX provider health.
func (p *TDXProvider) Health() model.ProviderHealth { return p.breaker.Health() }

// Hosts returns a copy of the configured TDX host list.
func (p *TDXProvider) Hosts() []string {
	return append([]string(nil), p.hosts...)
}

// SelectFastestHost probes configured TDX hosts in parallel and returns the
// fastest host that completes the TDX setup handshake. It does not leave an
// open connection; subsequent requests reuse or lazily connect to this host.
func (p *TDXProvider) SelectFastestHost(ctx context.Context) (string, time.Duration, error) {
	host, rtt, err := p.probeFastestHost(ctx)
	if err != nil {
		return "", 0, err
	}
	p.mu.Lock()
	p.preferredHost = host
	p.mu.Unlock()
	return host, rtt, nil
}

func (p *TDXProvider) probeFastestHost(ctx context.Context) (string, time.Duration, error) {
	type probeResult struct {
		host string
		rtt  time.Duration
		err  error
	}
	results := make(chan probeResult, len(p.hosts))
	var wg sync.WaitGroup
	for _, host := range p.hosts {
		wg.Add(1)
		go func(host string) {
			defer wg.Done()
			start := time.Now()
			conn, err := p.dialAndHandshake(ctx, host)
			elapsed := time.Since(start)
			if err != nil {
				results <- probeResult{host: host, err: err}
				return
			}
			_ = conn.Close()
			results <- probeResult{host: host, rtt: elapsed}
		}(host)
	}
	go func() {
		wg.Wait()
		close(results)
	}()

	var (
		bestHost string
		bestRTT  time.Duration
		firstErr error
	)
	for res := range results {
		if res.err != nil {
			if firstErr == nil {
				firstErr = res.err
			}
			continue
		}
		if bestHost == "" || res.rtt < bestRTT {
			bestHost = res.host
			bestRTT = res.rtt
		}
	}
	if bestHost == "" {
		if firstErr == nil {
			firstErr = errors.New("no hosts configured")
		}
		return "", 0, fmt.Errorf("tdx: no reachable host: %w", firstErr)
	}
	return bestHost, bestRTT, nil
}

func (p *TDXProvider) deadline(ctx context.Context) time.Time {
	dl := time.Now().Add(p.timeout)
	if d, ok := ctx.Deadline(); ok && d.Before(dl) {
		return d
	}
	return dl
}

func (p *TDXProvider) dialAndHandshake(ctx context.Context, host string) (net.Conn, error) {
	var d net.Dialer
	conn, err := d.DialContext(ctx, "tcp", host)
	if err != nil {
		return nil, fmt.Errorf("tdx: dial %s: %w", host, err)
	}
	for _, setup := range tdxSetupPackets {
		if _, err := p.roundTrip(ctx, conn, setup); err != nil {
			_ = conn.Close()
			return nil, fmt.Errorf("tdx: handshake %s: %w", host, err)
		}
	}
	return conn, nil
}

func (p *TDXProvider) roundTrip(ctx context.Context, conn net.Conn, req []byte) ([]byte, error) {
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	if err := conn.SetDeadline(p.deadline(ctx)); err != nil {
		return nil, err
	}
	written := 0
	for written < len(req) {
		n, err := conn.Write(req[written:])
		if err != nil {
			return nil, err
		}
		if n <= 0 {
			return nil, io.ErrShortWrite
		}
		written += n
	}
	header := make([]byte, TDXResponseHeaderLen)
	if _, err := io.ReadFull(conn, header); err != nil {
		return nil, err
	}
	zipSize, unzipSize, err := ParseResponseHeader(header)
	if err != nil {
		return nil, err
	}
	if zipSize == 0 && unzipSize == 0 {
		return []byte{}, nil
	}
	body := make([]byte, zipSize)
	if _, err := io.ReadFull(conn, body); err != nil {
		return nil, err
	}
	return DecodeResponseBody(body, zipSize, unzipSize)
}

func (p *TDXProvider) closeConnLocked() {
	if p.conn != nil {
		_ = p.conn.Close()
		p.conn = nil
	}
	p.connHost = ""
}

// rotationOrderLocked returns preferred host first followed by the configured order.
func (p *TDXProvider) rotationOrderLocked() []string {
	order := make([]string, 0, len(p.hosts))
	preferred := p.preferredHost
	if preferred == "" {
		preferred = p.hosts[0]
		p.preferredHost = preferred
	}
	order = append(order, preferred)
	for _, h := range p.hosts {
		if h != preferred {
			order = append(order, h)
		}
	}
	return order
}

// doRequest sends one TDX frame and reads its response while reusing a single
// TCP connection. EOF/reset/timeout triggers reconnect and host rotation.
func (p *TDXProvider) doRequest(ctx context.Context, req []byte) ([]byte, error) {
	p.mu.Lock()
	defer p.mu.Unlock()

	if err := ctx.Err(); err != nil {
		return nil, err
	}
	if p.preferredHost == "" && p.conn == nil {
		host, _, err := p.probeFastestHost(ctx)
		if err != nil {
			// Fall back to configured host order; the interaction below will
			// surface a precise error if every host is still unreachable.
			p.preferredHost = p.hosts[0]
		} else {
			p.preferredHost = host
		}
	}

	order := p.rotationOrderLocked()
	attempts := len(order)
	if attempts == 1 {
		attempts = 2 // allow one reconnect when a single host closed mid-session
	}
	var lastErr error
	for i := 0; i < attempts; i++ {
		if err := ctx.Err(); err != nil {
			return nil, err
		}
		host := order[i%len(order)]
		if p.conn != nil && p.connHost != host {
			p.closeConnLocked()
		}
		if p.conn == nil {
			conn, err := p.dialAndHandshake(ctx, host)
			if err != nil {
				lastErr = err
				p.preferredHost = order[(i+1)%len(order)]
				continue
			}
			p.conn = conn
			p.connHost = host
			p.preferredHost = host
		}
		body, err := p.roundTrip(ctx, p.conn, req)
		if err == nil {
			return body, nil
		}
		lastErr = fmt.Errorf("tdx: %s request: %w", host, err)
		p.closeConnLocked()
		if len(order) > 1 {
			p.preferredHost = order[(i+1)%len(order)]
		}
	}
	if lastErr == nil {
		lastErr = errors.New("tdx: no host available")
	}
	return nil, lastErr
}

// FetchQuotes implements QuoteProvider, batching requests (max 80 stocks each).
func (p *TDXProvider) FetchQuotes(ctx context.Context, codes []string) ([]model.StockQuote, error) {
	if len(codes) == 0 {
		return nil, nil
	}
	securities := make([]TDXSecurity, 0, len(codes))
	for _, code := range codes {
		sec, ok := tdxSecurityFromCode(code)
		if !ok {
			continue
		}
		securities = append(securities, sec)
	}
	if len(securities) == 0 {
		return nil, nil
	}
	if err := p.breaker.Allow(); err != nil {
		return nil, err
	}
	start := time.Now()
	all := make([]model.StockQuote, 0, len(securities))
	var firstErr error
	okBatches := 0
	for i := 0; i < len(securities); i += tdxQuoteBatchSize {
		end := i + tdxQuoteBatchSize
		if end > len(securities) {
			end = len(securities)
		}
		req, err := BuildGetSecurityQuotesRequest(securities[i:end])
		if err != nil {
			if firstErr == nil {
				firstErr = err
			}
			continue
		}
		body, err := p.doRequest(ctx, req)
		if err != nil {
			if firstErr == nil {
				firstErr = err
			}
			continue
		}
		quotes, err := ParseGetSecurityQuotes(body)
		if err != nil {
			if firstErr == nil {
				firstErr = err
			}
			continue
		}
		all = append(all, quotes...)
		okBatches++
	}
	if okBatches == 0 && firstErr != nil {
		p.breaker.RecordFailure(firstErr, time.Since(start))
		return nil, firstErr
	}
	p.breaker.RecordSuccess(time.Since(start))
	return all, nil
}

// FetchIndices implements QuoteProvider for major A-share benchmark indices.
func (p *TDXProvider) FetchIndices(ctx context.Context) ([]model.IndexQuote, error) {
	securities := make([]TDXSecurity, 0, len(DefaultIndices))
	for _, sym := range DefaultIndices {
		sec, ok := tdxSecurityFromCode(sym)
		if !ok {
			continue
		}
		securities = append(securities, sec)
	}
	if len(securities) == 0 {
		return nil, nil
	}
	if err := p.breaker.Allow(); err != nil {
		return nil, err
	}
	start := time.Now()
	quotes := make([]model.StockQuote, 0, len(securities))
	for i := 0; i < len(securities); i += tdxQuoteBatchSize {
		end := i + tdxQuoteBatchSize
		if end > len(securities) {
			end = len(securities)
		}
		req, err := BuildGetSecurityQuotesRequest(securities[i:end])
		if err != nil {
			p.breaker.RecordFailure(err, time.Since(start))
			return nil, err
		}
		body, err := p.doRequest(ctx, req)
		if err != nil {
			p.breaker.RecordFailure(err, time.Since(start))
			return nil, err
		}
		parsed, err := ParseGetSecurityQuotes(body)
		if err != nil {
			p.breaker.RecordFailure(err, time.Since(start))
			return nil, err
		}
		quotes = append(quotes, parsed...)
	}
	out := make([]model.IndexQuote, 0, len(quotes))
	for _, q := range quotes {
		symbol := q.Market + q.Code
		name := q.Name
		if name == "" {
			name = defaultIndexNames[symbol]
		}
		out = append(out, model.IndexQuote{
			Symbol:     symbol,
			Code:       q.Code,
			Name:       name,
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
	p.breaker.RecordSuccess(time.Since(start))
	return out, nil
}

// FetchStockTicks fetches intraday transaction records, paginating up to limit.
func (p *TDXProvider) FetchStockTicks(ctx context.Context, code string, tradeDate string, limit int, largeThreshold float64) ([]model.FocusTick, error) {
	sec, ok := tdxSecurityFromCode(code)
	if !ok {
		return nil, fmt.Errorf("tdx: unsupported security code %q", code)
	}
	if limit <= 0 {
		limit = 500
	}
	if largeThreshold <= 0 {
		largeThreshold = 500000
	}
	if err := p.breaker.Allow(); err != nil {
		return nil, err
	}
	start := time.Now()
	var pages [][]model.FocusTick
	got := 0
	startOffset := 0
	for got < limit {
		remaining := limit - got
		count := remaining
		if count > tdxMaxTransactionCount {
			count = tdxMaxTransactionCount
		}
		if startOffset > 0xffff {
			break
		}
		req, err := BuildGetTransactionDataRequest(sec.Market, sec.Code, uint16(startOffset), uint16(count))
		if err != nil {
			p.breaker.RecordFailure(err, time.Since(start))
			return nil, err
		}
		body, err := p.doRequest(ctx, req)
		if err != nil {
			p.breaker.RecordFailure(err, time.Since(start))
			return nil, err
		}
		page, err := ParseGetTransactionData(body, sec.Code, tradeDate, largeThreshold)
		if err != nil {
			p.breaker.RecordFailure(err, time.Since(start))
			return nil, err
		}
		if len(page) == 0 {
			break
		}
		pages = append(pages, page)
		got += len(page)
		if len(page) < count {
			break
		}
		startOffset += count
	}
	// Pages are fetched newest-first from TDX; flatten oldest page first so
	// ticks are chronological for archival and hot-store consumers.
	all := make([]model.FocusTick, 0, got)
	for i := len(pages) - 1; i >= 0; i-- {
		all = append(all, pages[i]...)
	}
	if len(all) > limit {
		all = all[len(all)-limit:]
	}
	p.breaker.RecordSuccess(time.Since(start))
	return all, nil
}

var _ ChartDataProvider = (*TDXProvider)(nil)

// FetchMinute fetches the current trading day's intraday minute chart via TDX 0x051d.
func (p *TDXProvider) FetchMinute(ctx context.Context, code string) ([]model.MinutePoint, float64, string, string, error) {
	sec, ok := tdxSecurityFromCode(code)
	if !ok {
		return nil, 0, "", "", fmt.Errorf("tdx: unsupported security code %q", code)
	}
	if err := p.breaker.Allow(); err != nil {
		return nil, 0, "", "", err
	}
	start := time.Now()

	preClose := 0.0
	tradeDate := time.Now().In(time.FixedZone("CST", 8*3600)).Format("2006-01-02")
	if qs, qerr := p.FetchQuotes(ctx, []string{code}); qerr == nil && len(qs) > 0 {
		preClose = qs[0].PreClose
		if len(qs[0].QuoteTime) >= 8 {
			qt := qs[0].QuoteTime
			tradeDate = qt[0:4] + "-" + qt[4:6] + "-" + qt[6:8]
		}
	}

	req, err := BuildGetMinuteTimeDataRequest(sec.Market, sec.Code)
	if err != nil {
		p.breaker.RecordFailure(err, time.Since(start))
		return nil, 0, "", "", err
	}
	body, err := p.doRequest(ctx, req)
	if err != nil {
		p.breaker.RecordFailure(err, time.Since(start))
		return nil, 0, "", "", err
	}
	points, err := ParseGetMinuteTimeData(body)
	if err != nil {
		p.breaker.RecordFailure(err, time.Since(start))
		return nil, 0, "", "", err
	}
	if len(points) == 0 {
		err = errors.New("tdx: empty minute data")
		p.breaker.RecordFailure(err, time.Since(start))
		return nil, 0, "", "", err
	}
	p.breaker.RecordSuccess(time.Since(start))
	return points, preClose, tradeDate, "tdx", nil
}

// FetchDailyKline fetches daily K-lines via TDX 0x052d (category=9).
func (p *TDXProvider) FetchDailyKline(ctx context.Context, code string, days int, adjust string) ([]model.KlineBar, string, error) {
	sec, ok := tdxSecurityFromCode(code)
	if !ok {
		return nil, "", fmt.Errorf("tdx: unsupported security code %q", code)
	}
	if days <= 0 {
		days = 320
	}
	if days > 640 {
		days = 640
	}
	if err := p.breaker.Allow(); err != nil {
		return nil, "", err
	}
	start := time.Now()
	req, err := BuildGetSecurityBarsRequest(sec.Market, sec.Code, 9, 0, uint16(days))
	if err != nil {
		p.breaker.RecordFailure(err, time.Since(start))
		return nil, "", err
	}
	body, err := p.doRequest(ctx, req)
	if err != nil {
		p.breaker.RecordFailure(err, time.Since(start))
		return nil, "", err
	}
	bars, err := ParseGetSecurityBars(body, 9)
	if err != nil {
		p.breaker.RecordFailure(err, time.Since(start))
		return nil, "", err
	}
	if len(bars) == 0 {
		err = errors.New("tdx: empty daily kline data")
		p.breaker.RecordFailure(err, time.Since(start))
		return nil, "", err
	}
	if len(bars) > days {
		bars = bars[len(bars)-days:]
	}
	p.breaker.RecordSuccess(time.Since(start))
	return bars, "tdx", nil
}
