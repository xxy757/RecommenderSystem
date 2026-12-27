package provider

import (
	"bytes"
	"context"
	"encoding/binary"
	"errors"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/stockadvisor/server-go/internal/model"
)

func TestTencentChartMinuteAndKlineParse(t *testing.T) {
	mux := http.NewServeMux()
	var gotMinuteCode, gotKlineParam string
	mux.HandleFunc("/appstock/app/minute/query", func(w http.ResponseWriter, r *http.Request) {
		gotMinuteCode = r.URL.Query().Get("code")
		_, _ = w.Write([]byte(`{"code":0,"data":{"sz000001":{"data":{"date":"20261221","data":["0930 12.16 100 121600","0931 12.18 200 243600"]},"qt":{"sz000001":["51","平安银行","000001","12.16","12.15"]}}}}`))
	})
	mux.HandleFunc("/appstock/app/fqkline/get", func(w http.ResponseWriter, r *http.Request) {
		gotKlineParam = r.URL.Query().Get("param")
		// Intentionally unsorted to verify ascending sort; Tencent order is [date, open, close, high, low, volume].
		_, _ = w.Write([]byte(`{"code":0,"data":{"sz000001":{"qfqday":[["2026-12-09","10.25","10.50","10.60","10.20","2000"],["2026-12-08","10.00","10.20","10.30","9.90","1000"]]}}}`))
	})
	srv := httptest.NewServer(mux)
	defer srv.Close()

	tp := NewTencentProvider("http://unused")
	tp.SetIFZQBaseURL(srv.URL)

	ctx := context.Background()
	points, preClose, tradeDate, source, err := tp.FetchMinute(ctx, "000001")
	if err != nil {
		t.Fatalf("FetchMinute: %v", err)
	}
	if gotMinuteCode != "sz000001" {
		t.Fatalf("minute code param = %q, want sz000001", gotMinuteCode)
	}
	if preClose != 12.15 || tradeDate != "2026-12-21" || source != "tencent" {
		t.Fatalf("minute meta mismatch: preClose=%v tradeDate=%q source=%q", preClose, tradeDate, source)
	}
	if len(points) != 2 {
		t.Fatalf("minute points len=%d, want 2", len(points))
	}
	if points[0].Time != "09:30" || points[0].Price != 12.16 || points[0].AvgPrice != 12.16 ||
		points[0].VolumeLots != 100 || points[0].AmountYuan != 121600 {
		t.Fatalf("point[0] mismatch: %+v", points[0])
	}
	if points[1].Time != "09:31" || points[1].Price != 12.18 || points[1].AvgPrice != 12.18 ||
		points[1].VolumeLots != 100 || points[1].AmountYuan != 122000 {
		t.Fatalf("point[1] mismatch: %+v", points[1])
	}

	bars, ksource, err := tp.FetchDailyKline(ctx, "000001", 320, "qfq")
	if err != nil {
		t.Fatalf("FetchDailyKline: %v", err)
	}
	if gotKlineParam != "sz000001,day,,,320,qfq" {
		t.Fatalf("kline param = %q", gotKlineParam)
	}
	if ksource != "tencent" || len(bars) != 2 {
		t.Fatalf("kline source/len mismatch: source=%q len=%d", ksource, len(bars))
	}
	if bars[0].TradeDate != "2026-12-08" || bars[0].Open != 10.00 || bars[0].Close != 10.20 ||
		bars[0].High != 10.30 || bars[0].Low != 9.90 || bars[0].VolumeLots != 1000 || bars[0].PctChange != 0 {
		t.Fatalf("bar[0] mismatch: %+v", bars[0])
	}
	if bars[1].TradeDate != "2026-12-09" || bars[1].Open != 10.25 || bars[1].Close != 10.50 ||
		bars[1].High != 10.60 || bars[1].Low != 10.20 || bars[1].PctChange != 2.94 {
		t.Fatalf("bar[1] mismatch: %+v", bars[1])
	}
}

func buildTDXMinuteBody() []byte {
	var buf bytes.Buffer
	writeU16(&buf, 3) // 3 minute slots
	writeU16(&buf, 0) // reserved
	// point 1 (base): price 12.16 (raw 1216), avg 12.1550 (raw 121550), vol 100
	writeVar(&buf, 1216)
	writeVar(&buf, 121550)
	writeVar(&buf, 100)
	// point 2: price 12.18 (offset +2 from base 1216), avg 12.1680 (offset +130 from base), vol 100
	writeVar(&buf, 2)
	writeVar(&buf, 130)
	writeVar(&buf, 100)
	// point 3: price 12.17 (offset +1 from base 1216 — guards against cumulative-delta drift), avg 12.1700 (offset +150), vol 50
	writeVar(&buf, 1)
	writeVar(&buf, 150)
	writeVar(&buf, 50)
	return buf.Bytes()
}

func buildTDXDailyBarsBody() []byte {
	var buf bytes.Buffer
	writeU16(&buf, 2)
	// bar 1: 2026-12-08 open 10.00 close 10.20 high 10.30 low 9.90 vol 1000 amount 1020000
	writeU32(&buf, 20261208)
	writeVar(&buf, 10000)
	writeVar(&buf, 200)
	writeVar(&buf, 300)
	writeVar(&buf, -100)
	writeU32(&buf, EncodeVolume(1000))
	writeU32(&buf, EncodeVolume(1020000))
	// bar 2: 2026-12-09 open 10.25 close 10.50 high 10.60 low 10.20 vol 2000 amount 2100000
	writeU32(&buf, 20261209)
	writeVar(&buf, 50)
	writeVar(&buf, 250)
	writeVar(&buf, 350)
	writeVar(&buf, -50)
	writeU32(&buf, EncodeVolume(2000))
	writeU32(&buf, EncodeVolume(2100000))
	return buf.Bytes()
}

type klineMockTDX struct {
	ln   net.Listener
	addr string

	mu           sync.Mutex
	minuteCalls  int
	klineCalls   int
	quoteCalls   int
	minuteBody   []byte
	klineBody    []byte
	failMinute   bool
	failKline    bool
	emptyMinute  bool
	emptyKline   bool
	lastCategory uint16
	lastCount    uint16
}

func startKlineMockTDX(t *testing.T, cfg *klineMockTDX) *klineMockTDX {
	t.Helper()
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatalf("listen kline mock tdx: %v", err)
	}
	if cfg == nil {
		cfg = &klineMockTDX{}
	}
	cfg.ln = ln
	cfg.addr = ln.Addr().String()
	if cfg.minuteBody == nil {
		cfg.minuteBody = buildTDXMinuteBody()
	}
	if cfg.klineBody == nil {
		cfg.klineBody = buildTDXDailyBarsBody()
	}
	go func() {
		for {
			conn, err := ln.Accept()
			if err != nil {
				return
			}
			go cfg.handleConn(conn)
		}
	}()
	t.Cleanup(func() { _ = ln.Close() })
	return cfg
}

func (s *klineMockTDX) handleConn(conn net.Conn) {
	defer conn.Close()
	for {
		head := make([]byte, 12)
		if _, err := io.ReadFull(conn, head); err != nil {
			return
		}
		if head[0] != 0x0c {
			return
		}
		cmd := binary.LittleEndian.Uint16(head[10:12])
		switch cmd {
		case 0x000d, 0x0fdb:
			bodyLen := int(binary.LittleEndian.Uint16(head[6:8])) - 2
			if bodyLen > 0 {
				if _, err := io.ReadFull(conn, make([]byte, bodyLen)); err != nil {
					return
				}
			}
			frame, _ := EncodeResponseFrame([]byte{0x00, 0x00, 0x00, 0x00}, false)
			if writeAll(conn, frame) != nil {
				return
			}
		case 0x053e:
			rest := make([]byte, 10)
			if _, err := io.ReadFull(conn, rest); err != nil {
				return
			}
			req := append(append([]byte(nil), head...), rest...)
			count := int(binary.LittleEndian.Uint16(req[20:22]))
			secBody := make([]byte, count*7)
			if _, err := io.ReadFull(conn, secBody); err != nil {
				return
			}
			s.mu.Lock()
			s.quoteCalls++
			s.mu.Unlock()
			var buf bytes.Buffer
			buf.Write([]byte{0x01, 0x02})
			writeU16(&buf, uint16(count))
			for i := 0; i < count; i++ {
				off := i * 7
				market := int(secBody[off])
				code := string(secBody[off+1 : off+7])
				q, ok := defaultMockQuotes()[mockQuoteKey{Market: market, Code: code}]
				if !ok {
					q = fallbackMockQuote(TDXSecurity{Market: market, Code: code})
				}
				encodeMockQuote(&buf, market, code, q)
			}
			frame, _ := EncodeResponseFrame(buf.Bytes(), false)
			if writeAll(conn, frame) != nil {
				return
			}
		case 0x0537:
			rest := make([]byte, 12)
			if _, err := io.ReadFull(conn, rest); err != nil {
				return
			}
			s.mu.Lock()
			s.minuteCalls++
			body := s.minuteBody
			fail := s.failMinute
			empty := s.emptyMinute
			s.mu.Unlock()
			if fail {
				return
			}
			if empty {
				body = []byte{0x00, 0x00, 0x00, 0x00}
			}
			frame, _ := EncodeResponseFrame(body, false)
			if writeAll(conn, frame) != nil {
				return
			}
		case 0x052d:
			rest := make([]byte, 26)
			if _, err := io.ReadFull(conn, rest); err != nil {
				return
			}
			req := append(append([]byte(nil), head...), rest...)
			s.mu.Lock()
			s.klineCalls++
			s.lastCategory = binary.LittleEndian.Uint16(req[20:22])
			s.lastCount = binary.LittleEndian.Uint16(req[26:28])
			body := s.klineBody
			fail := s.failKline
			empty := s.emptyKline
			s.mu.Unlock()
			if fail {
				return
			}
			if empty {
				body = []byte{0x00, 0x00}
			}
			frame, _ := EncodeResponseFrame(body, false)
			if writeAll(conn, frame) != nil {
				return
			}
		default:
			return
		}
	}
}

func (s *klineMockTDX) counts() (minute, kline, quote int) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.minuteCalls, s.klineCalls, s.quoteCalls
}

func TestTDXCodecMinuteAndDailyBars(t *testing.T) {
	minReq, err := BuildGetMinuteTimeDataRequest(TDXMarketSZ, "000001")
	if err != nil || len(minReq) != 24 {
		t.Fatalf("minute request build: len=%d err=%v", len(minReq), err)
	}
	if minReq[0] != 0x0c || minReq[5] != 0x01 || binary.LittleEndian.Uint16(minReq[10:12]) != 0x0537 ||
		binary.LittleEndian.Uint16(minReq[12:14]) != TDXMarketSZ || string(minReq[14:20]) != "000001" {
		t.Fatalf("unexpected minute request header: %x", minReq)
	}

	barReq, err := BuildGetSecurityBarsRequest(TDXMarketSH, "600519", 9, 0, 320)
	if err != nil || len(barReq) != 38 {
		t.Fatalf("bars request build: len=%d err=%v", len(barReq), err)
	}
	if barReq[0] != 0x0c || barReq[5] != 0x01 || binary.LittleEndian.Uint16(barReq[10:12]) != 0x052d ||
		binary.LittleEndian.Uint16(barReq[12:14]) != TDXMarketSH || string(barReq[14:20]) != "600519" ||
		binary.LittleEndian.Uint16(barReq[20:22]) != 9 || binary.LittleEndian.Uint16(barReq[26:28]) != 320 {
		t.Fatalf("unexpected bars request header: %x", barReq)
	}

	points, err := ParseGetMinuteTimeData(buildTDXMinuteBody())
	if err != nil || len(points) != 3 {
		t.Fatalf("ParseGetMinuteTimeData: len=%d err=%v", len(points), err)
	}
	if points[0].Time != "09:31" || points[0].Price != 12.16 || points[0].AvgPrice != 12.16 ||
		points[0].VolumeLots != 100 || points[0].AmountYuan != 121600 {
		t.Fatalf("tdx point[0] mismatch: %+v", points[0])
	}
	if points[1].Time != "09:32" || points[1].Price != 12.18 || points[1].AvgPrice != 12.17 ||
		points[1].VolumeLots != 100 || points[1].AmountYuan != 121800 {
		t.Fatalf("tdx point[1] mismatch: %+v", points[1])
	}
	if points[2].Time != "09:33" || points[2].Price != 12.17 || points[2].AvgPrice != 12.17 ||
		points[2].VolumeLots != 50 || points[2].AmountYuan != 60850 {
		t.Fatalf("tdx point[2] mismatch: %+v", points[2])
	}

	bars, err := ParseGetSecurityBars(buildTDXDailyBarsBody(), 9)
	if err != nil || len(bars) != 2 {
		t.Fatalf("ParseGetSecurityBars: len=%d err=%v", len(bars), err)
	}
	if bars[0].TradeDate != "2026-12-08" || bars[0].Open != 10.00 || bars[0].Close != 10.20 ||
		bars[0].High != 10.30 || bars[0].Low != 9.90 || bars[0].VolumeLots != 1000 ||
		!almostEqual(bars[0].AmountYuan, 1020000, 100) || bars[0].PctChange != 0 {
		t.Fatalf("tdx bar[0] mismatch: %+v", bars[0])
	}
	if bars[1].TradeDate != "2026-12-09" || bars[1].Open != 10.25 || bars[1].Close != 10.50 ||
		bars[1].High != 10.60 || bars[1].Low != 10.20 || bars[1].VolumeLots != 2000 ||
		!almostEqual(bars[1].AmountYuan, 2100000, 100) || bars[1].PctChange != 2.94 {
		t.Fatalf("tdx bar[1] mismatch: %+v", bars[1])
	}
}

func TestTDXProviderFetchMinuteAndKline(t *testing.T) {
	mock := startKlineMockTDX(t, nil)
	tdx := NewTDXProvider([]string{mock.addr}, 2*time.Second)
	ctx := context.Background()

	points, preClose, tradeDate, source, err := tdx.FetchMinute(ctx, "000001")
	if err != nil {
		t.Fatalf("TDX FetchMinute: %v", err)
	}
	if preClose != 12.18 || tradeDate != "2026-12-08" || source != "tdx" || len(points) != 3 {
		t.Fatalf("TDX minute meta mismatch: preClose=%v date=%q source=%q points=%d", preClose, tradeDate, source, len(points))
	}

	bars, ksource, err := tdx.FetchDailyKline(ctx, "000001", 320, "qfq")
	if err != nil {
		t.Fatalf("TDX FetchDailyKline: %v", err)
	}
	if ksource != "tdx" || len(bars) != 2 {
		t.Fatalf("TDX kline mismatch: source=%q len=%d", ksource, len(bars))
	}
	mock.mu.Lock()
	lastCat, lastCount := mock.lastCategory, mock.lastCount
	mock.mu.Unlock()
	if lastCat != 9 || lastCount != 320 {
		t.Fatalf("TDX bars request category=%d count=%d, want 9/320", lastCat, lastCount)
	}
	mc, kc, qc := mock.counts()
	if mc != 1 || kc != 1 || qc != 1 {
		t.Fatalf("TDX call counts minute=%d kline=%d quote=%d, want 1/1/1", mc, kc, qc)
	}
}

type emptyChartQuoteProvider struct {
	minuteCalls int
	klineCalls  int
}

func (p *emptyChartQuoteProvider) Name() string { return "empty_chart" }
func (p *emptyChartQuoteProvider) Health() model.ProviderHealth {
	return model.ProviderHealth{Name: "empty_chart", Status: "ok"}
}
func (p *emptyChartQuoteProvider) FetchQuotes(context.Context, []string) ([]model.StockQuote, error) {
	return nil, nil
}
func (p *emptyChartQuoteProvider) FetchIndices(context.Context) ([]model.IndexQuote, error) {
	return nil, nil
}
func (p *emptyChartQuoteProvider) FetchMinute(context.Context, string) ([]model.MinutePoint, float64, string, string, error) {
	p.minuteCalls++
	return []model.MinutePoint{}, 0, "", "empty_chart", nil
}
func (p *emptyChartQuoteProvider) FetchDailyKline(context.Context, string, int, string) ([]model.KlineBar, string, error) {
	p.klineCalls++
	return []model.KlineBar{}, "empty_chart", nil
}

func TestFailoverChartDataModes(t *testing.T) {
	ctx := context.Background()

	// Primary Tencent fails with HTTP 500 -> auto falls back to TDX.
	failSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusInternalServerError)
	}))
	defer failSrv.Close()
	primary := NewTencentProvider(failSrv.URL)
	primary.SetIFZQBaseURL(failSrv.URL)

	mockAuto := startKlineMockTDX(t, nil)
	backupAuto := NewTDXProvider([]string{mockAuto.addr}, 2*time.Second)
	foAuto := NewFailoverQuoteProvider(primary, backupAuto, FailoverAuto)

	points, _, _, src, err := foAuto.FetchMinute(ctx, "000001")
	if err != nil || len(points) != 3 || src != "tdx" {
		t.Fatalf("auto minute failover: err=%v len=%d src=%q", err, len(points), src)
	}
	bars, bsrc, err := foAuto.FetchDailyKline(ctx, "000001", 320, "qfq")
	if err != nil || len(bars) != 2 || bsrc != "tdx" {
		t.Fatalf("auto kline failover: err=%v len=%d src=%q", err, len(bars), bsrc)
	}

	// Empty primary response (no error) also falls back to TDX.
	emptyPrimary := &emptyChartQuoteProvider{}
	mockEmpty := startKlineMockTDX(t, nil)
	backupEmpty := NewTDXProvider([]string{mockEmpty.addr}, 2*time.Second)
	foEmpty := NewFailoverQuoteProvider(emptyPrimary, backupEmpty, FailoverAuto)
	pts, _, _, src, err := foEmpty.FetchMinute(ctx, "000001")
	if err != nil || len(pts) != 3 || src != "tdx" {
		t.Fatalf("empty primary minute fallback: err=%v len=%d src=%q", err, len(pts), src)
	}
	kbars, ksrc, err := foEmpty.FetchDailyKline(ctx, "000001", 320, "qfq")
	if err != nil || len(kbars) != 2 || ksrc != "tdx" {
		t.Fatalf("empty primary kline fallback: err=%v len=%d src=%q", err, len(kbars), ksrc)
	}
	if emptyPrimary.minuteCalls != 1 || emptyPrimary.klineCalls != 1 {
		t.Fatalf("empty primary calls minute=%d kline=%d, want 1/1", emptyPrimary.minuteCalls, emptyPrimary.klineCalls)
	}

	// tdx_only never touches primary.
	countingPrimary := &emptyChartQuoteProvider{}
	mockOnly := startKlineMockTDX(t, nil)
	backupOnly := NewTDXProvider([]string{mockOnly.addr}, 2*time.Second)
	foTDX := NewFailoverQuoteProvider(countingPrimary, backupOnly, FailoverTDXOnly)
	if pts, _, _, _, err := foTDX.FetchMinute(ctx, "000001"); err != nil || len(pts) != 3 {
		t.Fatalf("tdx_only minute: err=%v len=%d", err, len(pts))
	}
	if _, _, err := foTDX.FetchDailyKline(ctx, "000001", 320, "qfq"); err != nil {
		t.Fatalf("tdx_only kline: %v", err)
	}
	if countingPrimary.minuteCalls != 0 || countingPrimary.klineCalls != 0 {
		t.Fatalf("tdx_only touched primary: minute=%d kline=%d", countingPrimary.minuteCalls, countingPrimary.klineCalls)
	}

	// off uses primary only and propagates its failure without calling TDX.
	failPrimaryOff := NewTencentProvider(failSrv.URL)
	failPrimaryOff.SetIFZQBaseURL(failSrv.URL)
	mockOff := startKlineMockTDX(t, nil)
	backupOff := NewTDXProvider([]string{mockOff.addr}, 2*time.Second)
	foOff := NewFailoverQuoteProvider(failPrimaryOff, backupOff, FailoverOff)
	if _, _, _, _, err := foOff.FetchMinute(ctx, "000001"); err == nil {
		t.Fatal("off mode minute: expected primary error")
	}
	if _, _, err := foOff.FetchDailyKline(ctx, "000001", 320, "qfq"); err == nil {
		t.Fatal("off mode kline: expected primary error")
	}
	mc, kc, _ := mockOff.counts()
	if mc != 0 || kc != 0 {
		t.Fatalf("off mode called TDX backup: minute=%d kline=%d", mc, kc)
	}

	// Primary success keeps primary source in auto mode.
	mux := http.NewServeMux()
	mux.HandleFunc("/appstock/app/minute/query", func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(`{"data":{"sz000001":{"data":{"date":"20261221","data":["0930 12.16 100 121600"]},"qt":{"sz000001":["51","平安银行","000001","12.16","12.15"]}}}}`))
	})
	mux.HandleFunc("/appstock/app/fqkline/get", func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(`{"data":{"sz000001":{"qfqday":[["2026-12-08","10.00","10.20","10.30","9.90","1000"]]}}}`))
	})
	okSrv := httptest.NewServer(mux)
	defer okSrv.Close()
	okPrimary := NewTencentProvider("http://unused")
	okPrimary.SetIFZQBaseURL(okSrv.URL)
	mockOK := startKlineMockTDX(t, nil)
	backupOK := NewTDXProvider([]string{mockOK.addr}, 2*time.Second)
	foOK := NewFailoverQuoteProvider(okPrimary, backupOK, FailoverAuto)
	pts, _, _, src, err = foOK.FetchMinute(ctx, "000001")
	if err != nil || len(pts) != 1 || src != "tencent" {
		t.Fatalf("auto primary success minute: err=%v len=%d src=%q", err, len(pts), src)
	}
	bars, src, err = foOK.FetchDailyKline(ctx, "000001", 320, "qfq")
	if err != nil || len(bars) != 1 || src != "tencent" {
		t.Fatalf("auto primary success kline: err=%v len=%d src=%q", err, len(bars), src)
	}
	mc, kc, _ = mockOK.counts()
	if mc != 0 || kc != 0 {
		t.Fatalf("auto primary success called TDX backup: minute=%d kline=%d", mc, kc)
	}

	// Both fail surfaces a combined error.
	mockFail := startKlineMockTDX(t, &klineMockTDX{failMinute: true, failKline: true})
	backupFail := NewTDXProvider([]string{mockFail.addr}, 500*time.Millisecond)
	failPrimaryBoth := NewTencentProvider(failSrv.URL)
	failPrimaryBoth.SetIFZQBaseURL(failSrv.URL)
	foBoth := NewFailoverQuoteProvider(failPrimaryBoth, backupFail, FailoverAuto)
	if _, _, _, _, err := foBoth.FetchMinute(ctx, "000001"); err == nil || !strings.Contains(err.Error(), "failover failed") {
		t.Fatalf("both-fail minute error = %v", err)
	}
	if _, _, err := foBoth.FetchDailyKline(ctx, "000001", 320, "qfq"); err == nil || !errors.Is(err, context.Canceled) && !strings.Contains(err.Error(), "failover failed") {
		t.Fatalf("both-fail kline error = %v", err)
	}
}

func TestTencentStarBoardShareToLotNormalization(t *testing.T) {
	// Real STAR board (688835) sample where Tencent returns shares (股) for total/minute volume
	// while orderbook bid/ask levels remain in lots (手).
	mux := http.NewServeMux()
	mux.HandleFunc("/appstock/app/minute/query", func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(`{"code":0,"data":{"sh688835":{"data":{"date":"20261225","data":["0930 265.00 16659 4414635.00","0931 263.90 62614 16477789.00","1500 256.57 1741638 463251729.00","1505 256.57 1741638 463251729.00"]},"qt":{"sh688835":["1","高凯技术","688835","256.57","268.00"]}}}}`))
	})
	srv := httptest.NewServer(mux)
	defer srv.Close()

	tp := NewTencentProvider("http://unused")
	tp.SetIFZQBaseURL(srv.URL)
	pts, preClose, dt, _, err := tp.FetchMinute(context.Background(), "688835")
	if err != nil {
		t.Fatalf("FetchMinute 688835: %v", err)
	}
	if preClose != 268.00 || dt != "2026-12-25" {
		t.Fatalf("meta mismatch: preClose=%v dt=%q", preClose, dt)
	}
	// 15:05 post-close fixed-price row must be filtered out (> 15:00).
	if len(pts) != 3 {
		t.Fatalf("expected 3 minute points (<= 15:00), got %d: %+v", len(pts), pts)
	}
	if pts[0].VolumeLots != 167 || pts[0].AvgPrice != 265.00 {
		t.Fatalf("STAR 09:30 normalization mismatch: %+v (want lots=167 avg=265.00)", pts[0])
	}
	if pts[1].VolumeLots != 459 || pts[1].AvgPrice != 263.16 {
		t.Fatalf("STAR 09:31 normalization mismatch: %+v (want lots=459 avg=263.16)", pts[1])
	}
	if pts[2].Phase != "close_auction" || pts[2].AvgPrice < 260 || pts[2].AvgPrice > 270 {
		t.Fatalf("STAR 15:00 mismatch: %+v", pts[2])
	}

	// Verify parseTencentBody converts STAR total/outer/inner from shares -> lots, leaving bids/asks in lots.
	qtLine := `v_sh688835="1~高凯技术~688835~256.57~268.00~265.00~1741638~871954~869684~256.57~3~256.56~20~256.50~2~256.35~2~256.31~4~256.60~4~256.66~2~256.99~2~257.00~16~257.28~5~~20261225150000~-11.43~-4.26~277.00~256.56~~1741638~46325~9.27~0~0~0~0~0~48.19~90.00~0~321.60~214.40~1.2";`
	qs := parseTencentBody(qtLine)
	if len(qs) != 1 {
		t.Fatalf("parseTencentBody len=%d", len(qs))
	}
	if qs[0].VolumeLots != 17416 || qs[0].OuterVolLots != 8720 || qs[0].InnerVolLots != 8697 {
		t.Fatalf("STAR live quote vol normalization mismatch: vol=%d outer=%d inner=%d", qs[0].VolumeLots, qs[0].OuterVolLots, qs[0].InnerVolLots)
	}
	if qs[0].Bids[0].VolumeLots != 3 || qs[0].Asks[0].VolumeLots != 4 {
		t.Fatalf("STAR live quote orderbook lots must not be scaled: bid1=%d ask1=%d", qs[0].Bids[0].VolumeLots, qs[0].Asks[0].VolumeLots)
	}
}

func TestEastMoneyFetchMinuteWithCallAuctionAndIsolatedBreaker(t *testing.T) {
	var gotIscr, gotSecid string
	mux := http.NewServeMux()
	mux.HandleFunc("/api/qt/stock/trends2/get", func(w http.ResponseWriter, r *http.Request) {
		gotIscr = r.URL.Query().Get("iscr")
		gotSecid = r.URL.Query().Get("secid")
		_, _ = w.Write([]byte(`{"data":{"code":"688835","preClose":268.0,"trends":[
			"2026-12-25 09:15,268.00,268.00,268.00,268.00,0,0.00,268.000",
			"2026-12-25 09:20,272.00,270.00,272.00,269.89,0,0.00,268.000",
			"2026-12-25 09:26,265.00,265.00,265.00,265.00,167,4414635.00,265.000",
			"2026-12-25 09:31,263.96,263.90,264.00,260.01,460,12063154.00,263.165",
			"2026-12-25 14:58,257.32,257.32,257.32,257.32,2,51464.00,266.083",
			"2026-12-25 15:00,257.32,256.57,257.32,256.57,177,4529743.00,265.986"
		]}}`))
	})
	srv := httptest.NewServer(mux)
	defer srv.Close()

	em := NewEastMoneyProvider(srv.URL, srv.URL, time.Millisecond)
	// Trip eastmoney_hub breaker; FetchMinute uses minuteBreaker and MUST still succeed!
	for i := 0; i < 4; i++ {
		em.breaker.RecordFailure(errors.New("hub eof"), time.Millisecond)
	}
	if err := em.breaker.Allow(); !errors.Is(err, ErrCircuitOpen) {
		t.Fatalf("expected hub breaker open, got %v", err)
	}

	pts, preClose, dt, src, err := em.FetchMinute(context.Background(), "688835")
	if err != nil {
		t.Fatalf("EastMoney FetchMinute failed despite isolated breaker: %v", err)
	}
	if gotIscr != "1" || gotSecid != "1.688835" {
		t.Fatalf("query params mismatch: iscr=%q secid=%q", gotIscr, gotSecid)
	}
	if preClose != 268.0 || dt != "2026-12-25" || src != "eastmoney" || len(pts) != 6 {
		t.Fatalf("unexpected response: preClose=%v dt=%q src=%q len=%d", preClose, dt, src, len(pts))
	}
	// Unmatched 09:15 & 09:20 virtual auction must have AvgPrice=0 and phase="open_auction".
	if pts[0].Time != "09:15" || pts[0].Phase != "open_auction" || pts[0].AvgPrice != 0 {
		t.Fatalf("09:15 virtual auction mismatch: %+v", pts[0])
	}
	if pts[2].Time != "09:26" || pts[2].Phase != "open_auction" || pts[2].VolumeLots != 167 || pts[2].AvgPrice != 265.0 {
		t.Fatalf("09:26 open match mismatch: %+v", pts[2])
	}
	if pts[4].Time != "14:58" || pts[4].Phase != "close_auction" || pts[5].Time != "15:00" || pts[5].Phase != "close_auction" {
		t.Fatalf("close auction phase mismatch: %+v %+v", pts[4], pts[5])
	}
}
