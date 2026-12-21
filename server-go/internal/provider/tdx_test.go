package provider

import (
	"bytes"
	"context"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"math"
	"net"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"golang.org/x/text/encoding/simplifiedchinese"

	"github.com/stockadvisor/server-go/internal/model"
)

type mockQuoteKey struct {
	Market int
	Code   string
}

type mockTick struct {
	Time       string // "HH:MM"
	Price      float64
	VolumeLots int64
	TradeCount int
	BuyOrSell  int // 0 buy, 1 sell, 2 neutral
}

type mockTickRequest struct {
	Market int
	Code   string
	Start  uint16
	Count  uint16
}

type mockTDXConfig struct {
	compress                 bool
	setupDelay               time.Duration
	quoteDelay               time.Duration
	closeAfterQuoteResponses int
	quotes                   map[mockQuoteKey]model.StockQuote
	ticks                    map[string][]mockTick
}

type mockTDXServer struct {
	ln     net.Listener
	addr   string
	config mockTDXConfig

	mu            sync.Mutex
	conns         map[net.Conn]struct{}
	closed        bool
	quoteRequests int
	tickRequests  int
	setupRequests int
	connCount     int
}

func startMockTDXServer(t *testing.T, cfg mockTDXConfig) *mockTDXServer {
	t.Helper()
	if cfg.quotes == nil {
		cfg.quotes = defaultMockQuotes()
	}
	if cfg.ticks == nil {
		cfg.ticks = defaultMockTicks()
	}
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatalf("listen mock tdx: %v", err)
	}
	s := &mockTDXServer{
		ln:     ln,
		addr:   ln.Addr().String(),
		config: cfg,
		conns:  make(map[net.Conn]struct{}),
	}
	go s.acceptLoop()
	t.Cleanup(s.Close)
	return s
}

func (s *mockTDXServer) Close() {
	s.mu.Lock()
	if s.closed {
		s.mu.Unlock()
		return
	}
	s.closed = true
	_ = s.ln.Close()
	for c := range s.conns {
		_ = c.Close()
	}
	s.mu.Unlock()
}

func (s *mockTDXServer) acceptLoop() {
	for {
		conn, err := s.ln.Accept()
		if err != nil {
			return
		}
		s.mu.Lock()
		if s.closed {
			s.mu.Unlock()
			_ = conn.Close()
			return
		}
		s.conns[conn] = struct{}{}
		s.connCount++
		s.mu.Unlock()
		go s.handleConn(conn)
	}
}

func (s *mockTDXServer) handleConn(conn net.Conn) {
	defer func() {
		_ = conn.Close()
		s.mu.Lock()
		delete(s.conns, conn)
		s.mu.Unlock()
	}()
	quoteResponses := 0
	delayed := false
	for {
		kind, payload, err := s.readRequest(conn)
		if err != nil {
			return
		}
		switch kind {
		case "setup":
			s.mu.Lock()
			s.setupRequests++
			s.mu.Unlock()
			if s.config.setupDelay > 0 && !delayed {
				delayed = true
				time.Sleep(s.config.setupDelay)
			}
			resp, err := EncodeResponseFrame([]byte{0x00, 0x00, 0x00, 0x00}, s.config.compress)
			if err != nil || writeAll(conn, resp) != nil {
				return
			}
		case "quotes":
			s.mu.Lock()
			s.quoteRequests++
			s.mu.Unlock()
			if s.config.quoteDelay > 0 {
				time.Sleep(s.config.quoteDelay)
			}
			body := s.buildQuoteResponse(payload.([]TDXSecurity))
			resp, err := EncodeResponseFrame(body, s.config.compress)
			if err != nil || writeAll(conn, resp) != nil {
				return
			}
			quoteResponses++
			if s.config.closeAfterQuoteResponses > 0 && quoteResponses >= s.config.closeAfterQuoteResponses {
				return
			}
		case "ticks":
			s.mu.Lock()
			s.tickRequests++
			s.mu.Unlock()
			if s.config.quoteDelay > 0 {
				time.Sleep(s.config.quoteDelay)
			}
			body := s.buildTickResponse(payload.(mockTickRequest))
			resp, err := EncodeResponseFrame(body, s.config.compress)
			if err != nil || writeAll(conn, resp) != nil {
				return
			}
		default:
			return
		}
	}
}

func (s *mockTDXServer) readRequest(conn net.Conn) (string, any, error) {
	head := make([]byte, 12)
	if _, err := io.ReadFull(conn, head); err != nil {
		return "", nil, err
	}
	if head[0] != 0x0c {
		return "", nil, fmt.Errorf("unexpected tdx packet start %#x", head[0])
	}
	cmd := binary.LittleEndian.Uint16(head[10:12])
	switch cmd {
	case 0x000d, 0x0fdb:
		bodyLen := int(binary.LittleEndian.Uint16(head[6:8])) - 2
		if bodyLen > 0 {
			rest := make([]byte, bodyLen)
			if _, err := io.ReadFull(conn, rest); err != nil {
				return "", nil, err
			}
		}
		return "setup", nil, nil
	case 0x053e:
		rest := make([]byte, 10)
		if _, err := io.ReadFull(conn, rest); err != nil {
			return "", nil, err
		}
		header := append(head, rest...)
		count := int(binary.LittleEndian.Uint16(header[20:22]))
		body := make([]byte, count*7)
		if _, err := io.ReadFull(conn, body); err != nil {
			return "", nil, err
		}
		secs := make([]TDXSecurity, 0, count)
		for i := 0; i < count; i++ {
			off := i * 7
			secs = append(secs, TDXSecurity{
				Market: int(body[off]),
				Code:   string(body[off+1 : off+7]),
			})
		}
		return "quotes", secs, nil
	case 0x0fc5:
		rest := make([]byte, 12)
		if _, err := io.ReadFull(conn, rest); err != nil {
			return "", nil, err
		}
		req := append(head, rest...)
		return "ticks", mockTickRequest{
			Market: int(binary.LittleEndian.Uint16(req[12:14])),
			Code:   string(req[14:20]),
			Start:  binary.LittleEndian.Uint16(req[20:22]),
			Count:  binary.LittleEndian.Uint16(req[22:24]),
		}, nil
	default:
		return "", nil, fmt.Errorf("unknown tdx request cmd %#04x header=%x", cmd, head)
	}
}

func (s *mockTDXServer) buildQuoteResponse(secs []TDXSecurity) []byte {
	var buf bytes.Buffer
	buf.Write([]byte{0x01, 0x02})
	writeU16(&buf, uint16(len(secs)))
	for _, sec := range secs {
		q, ok := s.config.quotes[mockQuoteKey{Market: sec.Market, Code: sec.Code}]
		if !ok {
			q = fallbackMockQuote(sec)
		}
		encodeMockQuote(&buf, sec.Market, sec.Code, q)
	}
	return buf.Bytes()
}

func fallbackMockQuote(sec TDXSecurity) model.StockQuote {
	market := "sz"
	if sec.Market == TDXMarketSH {
		market = "sh"
	}
	return model.StockQuote{
		Code:         sec.Code,
		Market:       market,
		Price:        10.00,
		PreClose:     9.90,
		Open:         9.95,
		High:         10.10,
		Low:          9.85,
		VolumeLots:   10000,
		AmountYuan:   10000000,
		OuterVolLots: 6000,
		InnerVolLots: 4000,
		QuoteTime:    "20261208150000",
	}
}

func encodeMockQuote(buf *bytes.Buffer, market int, code string, q model.StockQuote) {
	buf.WriteByte(byte(market))
	code6 := code
	for len(code6) < 6 {
		code6 += "0"
	}
	buf.WriteString(code6[:6])
	writeU16(buf, 0) // active1

	priceRaw := int64(math.Round(q.Price * 100))
	preCloseRaw := int64(math.Round(q.PreClose * 100))
	openRaw := int64(math.Round(q.Open * 100))
	highRaw := int64(math.Round(q.High * 100))
	lowRaw := int64(math.Round(q.Low * 100))

	var timeRaw int64
	if q.QuoteTime != "" {
		if v, err := strconv.ParseInt(q.QuoteTime, 10, 64); err == nil {
			timeRaw = v
		}
	}

	writeVar(buf, priceRaw)
	writeVar(buf, preCloseRaw-priceRaw)
	writeVar(buf, openRaw-priceRaw)
	writeVar(buf, highRaw-priceRaw)
	writeVar(buf, lowRaw-priceRaw)
	writeVar(buf, timeRaw)
	writeVar(buf, -priceRaw)
	writeVar(buf, q.VolumeLots)
	writeVar(buf, 0) // cur_vol
	writeU32(buf, EncodeVolume(q.AmountYuan))
	writeVar(buf, q.InnerVolLots) // s_vol
	writeVar(buf, q.OuterVolLots) // b_vol
	writeVar(buf, 0)              // reversed_bytes2
	writeVar(buf, 0)              // reversed_bytes3

	for i := 0; i < 5; i++ {
		bidRaw := int64(math.Round(q.Bids[i].Price * 100))
		askRaw := int64(math.Round(q.Asks[i].Price * 100))
		writeVar(buf, bidRaw-priceRaw)
		writeVar(buf, askRaw-priceRaw)
		writeVar(buf, q.Bids[i].VolumeLots)
		writeVar(buf, q.Asks[i].VolumeLots)
	}
	writeU16(buf, 0) // reversed_bytes4
	writeVar(buf, 0)
	writeVar(buf, 0)
	writeVar(buf, 0)
	writeVar(buf, 0)
	writeU32(buf, 0) // reversed_bytes9 + active2
}

func (s *mockTDXServer) buildTickResponse(req mockTickRequest) []byte {
	ticks := s.config.ticks[req.Code]
	total := len(ticks)
	end := total - int(req.Start)
	if end < 0 {
		end = 0
	}
	begin := end - int(req.Count)
	if begin < 0 {
		begin = 0
	}
	page := ticks[begin:end]
	var buf bytes.Buffer
	writeU16(&buf, uint16(len(page)))
	prevPriceRaw := int64(0)
	for _, tk := range page {
		hh, mm := parseHHMM(tk.Time)
		writeU16(&buf, uint16(hh*60+mm))
		priceRaw := int64(math.Round(tk.Price * 100))
		writeVar(&buf, priceRaw-prevPriceRaw)
		prevPriceRaw = priceRaw
		writeVar(&buf, tk.VolumeLots)
		writeVar(&buf, int64(tk.TradeCount))
		writeVar(&buf, int64(tk.BuyOrSell))
		writeVar(&buf, 0)
	}
	return buf.Bytes()
}

func parseHHMM(s string) (int, int) {
	parts := strings.Split(s, ":")
	if len(parts) < 2 {
		return 0, 0
	}
	hh, _ := strconv.Atoi(parts[0])
	mm, _ := strconv.Atoi(parts[1])
	return hh, mm
}

func writeU16(buf *bytes.Buffer, v uint16) {
	var b [2]byte
	binary.LittleEndian.PutUint16(b[:], v)
	buf.Write(b[:])
}

func writeU32(buf *bytes.Buffer, v uint32) {
	var b [4]byte
	binary.LittleEndian.PutUint32(b[:], v)
	buf.Write(b[:])
}

func writeVar(buf *bytes.Buffer, v int64) {
	buf.Write(AppendVarInt(nil, v))
}

func writeAll(conn net.Conn, data []byte) error {
	for len(data) > 0 {
		n, err := conn.Write(data)
		if err != nil {
			return err
		}
		if n <= 0 {
			return io.ErrShortWrite
		}
		data = data[n:]
	}
	return nil
}

func (s *mockTDXServer) QuoteRequests() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.quoteRequests
}

func (s *mockTDXServer) TickRequests() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.tickRequests
}

func (s *mockTDXServer) SetupRequests() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.setupRequests
}

func (s *mockTDXServer) ConnCount() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.connCount
}

func defaultMockQuotes() map[mockQuoteKey]model.StockQuote {
	quoteTime := "20261208161500"
	return map[mockQuoteKey]model.StockQuote{
		{Market: TDXMarketSZ, Code: "000001"}: {
			Code:         "000001",
			Market:       "sz",
			Name:         "平安银行",
			Price:        12.19,
			PreClose:     12.18,
			Open:         12.16,
			High:         12.35,
			Low:          12.08,
			VolumeLots:   1408085,
			AmountYuan:   1720920000,
			OuterVolLots: 705748,
			InnerVolLots: 702337,
			Bids: [5]model.OrderLevel{
				{Price: 12.19, VolumeLots: 587},
				{Price: 12.18, VolumeLots: 1200},
				{Price: 12.17, VolumeLots: 300},
				{Price: 12.16, VolumeLots: 400},
				{Price: 12.15, VolumeLots: 500},
			},
			Asks: [5]model.OrderLevel{
				{Price: 12.20, VolumeLots: 4656},
				{Price: 12.21, VolumeLots: 800},
				{Price: 12.22, VolumeLots: 900},
				{Price: 12.23, VolumeLots: 100},
				{Price: 12.24, VolumeLots: 200},
			},
			QuoteTime: quoteTime,
		},
		{Market: TDXMarketSH, Code: "600519"}: {
			Code:         "600519",
			Market:       "sh",
			Name:         "贵州茅台",
			Price:        1500.00,
			PreClose:     1490.00,
			Open:         1495.00,
			High:         1510.00,
			Low:          1488.00,
			VolumeLots:   25000,
			AmountYuan:   3750000000,
			OuterVolLots: 14000,
			InnerVolLots: 11000,
			Bids: [5]model.OrderLevel{
				{Price: 1500.00, VolumeLots: 10},
				{Price: 1499.90, VolumeLots: 20},
				{Price: 1499.80, VolumeLots: 30},
				{Price: 1499.70, VolumeLots: 40},
				{Price: 1499.60, VolumeLots: 50},
			},
			Asks: [5]model.OrderLevel{
				{Price: 1500.10, VolumeLots: 11},
				{Price: 1500.20, VolumeLots: 21},
				{Price: 1500.30, VolumeLots: 31},
				{Price: 1500.40, VolumeLots: 41},
				{Price: 1500.50, VolumeLots: 51},
			},
			QuoteTime: quoteTime,
		},
		{Market: TDXMarketSH, Code: "000001"}: {
			Code: "000001", Market: "sh", Price: 3300.00, PreClose: 3280.00,
			Open: 3285.00, High: 3310.00, Low: 3275.00, VolumeLots: 4000000,
			AmountYuan: 420000000000, QuoteTime: quoteTime,
		},
		{Market: TDXMarketSZ, Code: "399001"}: {
			Code: "399001", Market: "sz", Price: 10500.00, PreClose: 10400.00,
			Open: 10420.00, High: 10520.00, Low: 10380.00, VolumeLots: 5000000,
			AmountYuan: 560000000000, QuoteTime: quoteTime,
		},
		{Market: TDXMarketSZ, Code: "399006"}: {
			Code: "399006", Market: "sz", Price: 2100.00, PreClose: 2080.00,
			Open: 2085.00, High: 2110.00, Low: 2075.00, VolumeLots: 2000000,
			AmountYuan: 120000000000, QuoteTime: quoteTime,
		},
		{Market: TDXMarketSH, Code: "000688"}: {
			Code: "000688", Market: "sh", Price: 900.00, PreClose: 890.00,
			Open: 892.00, High: 905.00, Low: 888.00, VolumeLots: 800000,
			AmountYuan: 30000000000, QuoteTime: quoteTime,
		},
		{Market: TDXMarketSH, Code: "000300"}: {
			Code: "000300", Market: "sh", Price: 3900.00, PreClose: 3880.00,
			Open: 3885.00, High: 3910.00, Low: 3875.00, VolumeLots: 1500000,
			AmountYuan: 180000000000, QuoteTime: quoteTime,
		},
	}
}

func defaultMockTicks() map[string][]mockTick {
	return map[string][]mockTick{
		"000001": {
			{Time: "09:30", Price: 12.16, VolumeLots: 100, TradeCount: 10, BuyOrSell: 0},
			{Time: "09:31", Price: 12.18, VolumeLots: 20, TradeCount: 2, BuyOrSell: 1},
			{Time: "14:56", Price: 12.19, VolumeLots: 1000, TradeCount: 50, BuyOrSell: 0},
			{Time: "14:57", Price: 12.19, VolumeLots: 5, TradeCount: 1, BuyOrSell: 2},
		},
	}
}

func almostEqual(a, b, tol float64) bool {
	return math.Abs(a-b) <= tol
}

func TestTDXCodecAndMockServerT1(t *testing.T) {
	// Setup frames sanity.
	setups := TDXSetupPackets()
	if len(setups) != 1 || len(setups[0]) != 13 || setups[0][5] != 0x01 {
		t.Fatalf("unexpected setup packets: %x", setups)
	}

	// Signed varint roundtrip.
	for _, v := range []int64{-123456, -64, -1, 0, 1, 63, 64, 127, 128, 1000000, 20261208161500} {
		enc := EncodeVarInt(v)
		got, next, err := ReadVarInt(enc, 0)
		if err != nil || next != len(enc) || got != v {
			t.Fatalf("varint roundtrip %d: got=%d next=%d len=%d err=%v", v, got, next, len(enc), err)
		}
	}

	// Float-like volume decoding/encoding.
	if got := DecodeVolume(0x4e6e6b28); !almostEqual(got, 1e9, 1e-3) {
		t.Fatalf("DecodeVolume exact fixture = %v, want 1e9", got)
	}
	encVol := EncodeVolume(1720920000)
	if got := DecodeVolume(encVol); !almostEqual(got, 1720920000, 1000) {
		t.Fatalf("volume roundtrip = %v (err %v)", got, got-1720920000)
	}

	// Request builders.
	req, err := BuildGetSecurityQuotesRequest([]TDXSecurity{{Market: TDXMarketSZ, Code: "000001"}, {Market: TDXMarketSH, Code: "600519"}})
	if err != nil || len(req) != 22+2*7 {
		t.Fatalf("quote request build: len=%d err=%v", len(req), err)
	}
	if req[0] != 0x0c || req[5] != 0x01 || binary.LittleEndian.Uint32(req[10:14]) != 0x0005053e {
		t.Fatalf("unexpected quote request header: %x", req[:22])
	}
	tickReq, err := BuildGetTransactionDataRequest(TDXMarketSZ, "000001", 0, 200)
	if err != nil || len(tickReq) != 24 || binary.LittleEndian.Uint16(tickReq[10:12]) != 0x0fc5 {
		t.Fatalf("tick request build: len=%d err=%v hex=%x", len(tickReq), err, tickReq)
	}

	// GBK name decoding through the security list parser.
	gbkName, err := simplifiedchinese.GBK.NewEncoder().Bytes([]byte("平安银行"))
	if err != nil {
		t.Fatalf("encode gbk: %v", err)
	}
	secBody := make([]byte, 2+29)
	binary.LittleEndian.PutUint16(secBody[0:2], 1)
	copy(secBody[2:8], "000001")
	binary.LittleEndian.PutUint16(secBody[8:10], 100)
	copy(secBody[10:18], gbkName)
	secBody[22] = 2
	binary.LittleEndian.PutUint32(secBody[23:27], EncodeVolume(12.18))
	list, err := ParseGetSecurityList(secBody)
	if err != nil || len(list) != 1 {
		t.Fatalf("ParseGetSecurityList: len=%d err=%v", len(list), err)
	}
	if list[0].Code != "000001" || list[0].Name != "平安银行" || list[0].VolUnit != 100 {
		t.Fatalf("unexpected security list item: %+v", list[0])
	}
	if got := DecodeGBK(gbkName); got != "平安银行" {
		t.Fatalf("DecodeGBK = %q", got)
	}

	ctx := context.Background()

	// Compressed mock server: quotes + indices + ticks.
	srv := startMockTDXServer(t, mockTDXConfig{compress: true})
	tdx := NewTDXProvider([]string{srv.addr}, 2*time.Second)

	quotes, err := tdx.FetchQuotes(ctx, []string{"000001", "600519", "830799", "430047", "920001"})
	if err != nil {
		t.Fatalf("FetchQuotes compressed: %v", err)
	}
	if len(quotes) != 2 {
		t.Fatalf("expected 2 supported quotes (BJ skipped), got %d: %+v", len(quotes), quotes)
	}
	q := quotes[0]
	if q.Code != "000001" || q.Market != "sz" || q.Price != 12.19 || q.PreClose != 12.18 ||
		q.Open != 12.16 || q.High != 12.35 || q.Low != 12.08 || q.VolumeLots != 1408085 ||
		q.OuterVolLots != 705748 || q.InnerVolLots != 702337 ||
		!almostEqual(q.AmountYuan, 1720920000, 1000) ||
		q.QuoteTime != "20261208161500" || q.UpdatedAt.IsZero() {
		t.Fatalf("unexpected parsed quote: %+v", q)
	}
	if q.Bids[0].Price != 12.19 || q.Bids[0].VolumeLots != 587 ||
		q.Bids[4].Price != 12.15 || q.Bids[4].VolumeLots != 500 ||
		q.Asks[0].Price != 12.20 || q.Asks[0].VolumeLots != 4656 ||
		q.Asks[4].Price != 12.24 || q.Asks[4].VolumeLots != 200 {
		t.Fatalf("unexpected 5-level book: bids=%+v asks=%+v", q.Bids, q.Asks)
	}
	if !almostEqual(q.Change, 0.01, 1e-9) || !almostEqual(q.PctChange, 0.08, 0.01) {
		t.Fatalf("unexpected change/pct: %v %v", q.Change, q.PctChange)
	}
	if quotes[1].Code != "600519" || quotes[1].Market != "sh" || quotes[1].Price != 1500.00 {
		t.Fatalf("unexpected second quote: %+v", quotes[1])
	}

	indices, err := tdx.FetchIndices(ctx)
	if err != nil {
		t.Fatalf("FetchIndices compressed: %v", err)
	}
	if len(indices) != 5 {
		t.Fatalf("expected 5 indices (BJ skipped), got %d: %+v", len(indices), indices)
	}
	foundSH := false
	for _, idx := range indices {
		if idx.Symbol == "sh000001" {
			foundSH = true
			if idx.Name != "上证指数" || idx.Code != "000001" || idx.Price != 3300.00 ||
				idx.PreClose != 3280.00 || idx.QuoteTime != "20261208161500" {
				t.Fatalf("unexpected sh000001 index: %+v", idx)
			}
		}
	}
	if !foundSH {
		t.Fatalf("sh000001 index missing: %+v", indices)
	}

	ticks, err := tdx.FetchStockTicks(ctx, "000001", "2026-12-21", 10, 500000)
	if err != nil {
		t.Fatalf("FetchStockTicks compressed: %v", err)
	}
	if len(ticks) != 4 {
		t.Fatalf("expected 4 ticks, got %d: %+v", len(ticks), ticks)
	}
	wantTimes := []string{"09:30:00", "09:31:00", "14:56:00", "14:57:00"}
	wantSides := []string{"B", "S", "B", "N"}
	wantPrices := []float64{12.16, 12.18, 12.19, 12.19}
	wantLarge := []bool{false, false, true, false}
	for i, tk := range ticks {
		if tk.TradeDate != "2026-12-21" || tk.Code != "000001" || tk.TickTime != wantTimes[i] ||
			tk.Side != wantSides[i] || tk.Price != wantPrices[i] || tk.IsLargeOrder != wantLarge[i] {
			t.Fatalf("tick[%d] mismatch: %+v", i, tk)
		}
	}
	if ticks[2].VolumeLots != 1000 || ticks[2].TradeCount != 50 || !almostEqual(ticks[2].AmountYuan, 1219000, 0.01) {
		t.Fatalf("unexpected large tick: %+v", ticks[2])
	}

	// Uncompressed mock server path.
	srvPlain := startMockTDXServer(t, mockTDXConfig{compress: false})
	tdxPlain := NewTDXProvider([]string{srvPlain.addr}, 2*time.Second)
	plainQuotes, err := tdxPlain.FetchQuotes(ctx, []string{"000001"})
	if err != nil || len(plainQuotes) != 1 || plainQuotes[0].Price != 12.19 {
		t.Fatalf("uncompressed FetchQuotes: err=%v quotes=%+v", err, plainQuotes)
	}

	// Batching > 80 codes splits into multiple requests.
	codes := make([]string, 0, 85)
	for i := 1; i <= 85; i++ {
		codes = append(codes, fmt.Sprintf("%06d", i))
	}
	batched, err := tdxPlain.FetchQuotes(ctx, codes)
	if err != nil {
		t.Fatalf("batched FetchQuotes: %v", err)
	}
	if len(batched) != 85 {
		t.Fatalf("expected 85 batched quotes, got %d", len(batched))
	}
	if got := srvPlain.QuoteRequests(); got != 3 { // 1 from plain test + 2 batch requests
		t.Fatalf("expected 3 quote requests (1 + 2 batches), got %d", got)
	}
}

func TestTDXFastestHostAndEOFHostRotationT2(t *testing.T) {
	ctx := context.Background()

	// Lazy construction: dead hosts must not be dialed during NewTDXProvider.
	deadLn, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatalf("reserve dead port: %v", err)
	}
	deadAddr := deadLn.Addr().String()
	_ = deadLn.Close()

	lazyStart := time.Now()
	_ = NewTDXProvider([]string{deadAddr}, 200*time.Millisecond)
	if elapsed := time.Since(lazyStart); elapsed > 50*time.Millisecond {
		t.Fatalf("NewTDXProvider blocked for %v", elapsed)
	}

	slow := startMockTDXServer(t, mockTDXConfig{setupDelay: 200 * time.Millisecond})
	fast := startMockTDXServer(t, mockTDXConfig{})

	tdx := NewTDXProvider([]string{deadAddr, slow.addr, fast.addr}, 2*time.Second)
	host, rtt, err := tdx.SelectFastestHost(ctx)
	if err != nil {
		t.Fatalf("SelectFastestHost: %v", err)
	}
	if host != fast.addr {
		t.Fatalf("selected %s, want fast host %s", host, fast.addr)
	}
	if rtt >= 150*time.Millisecond {
		t.Fatalf("fast host rtt too high: %v", rtt)
	}

	// All hosts unreachable returns an error.
	deadTdx := NewTDXProvider([]string{deadAddr}, 200*time.Millisecond)
	if _, _, err := deadTdx.SelectFastestHost(ctx); err == nil {
		t.Fatal("expected error when no host reachable")
	}

	// Mid-session EOF triggers host rotation to the backup host.
	q1 := defaultMockQuotes()
	q2 := defaultMockQuotes()
	host2Quote := q2[mockQuoteKey{Market: TDXMarketSZ, Code: "000001"}]
	host2Quote.Price = 12.25
	q2[mockQuoteKey{Market: TDXMarketSZ, Code: "000001"}] = host2Quote

	srv1 := startMockTDXServer(t, mockTDXConfig{quotes: q1, closeAfterQuoteResponses: 1})
	srv2 := startMockTDXServer(t, mockTDXConfig{quotes: q2})
	tdxRotate := NewTDXProvider([]string{srv1.addr, srv2.addr}, 2*time.Second)
	tdxRotate.mu.Lock()
	tdxRotate.preferredHost = srv1.addr
	tdxRotate.mu.Unlock()

	first, err := tdxRotate.FetchQuotes(ctx, []string{"000001"})
	if err != nil || len(first) != 1 || first[0].Price != 12.19 {
		t.Fatalf("first FetchQuotes on host1: err=%v quotes=%+v", err, first)
	}
	if srv1.QuoteRequests() != 1 || srv2.QuoteRequests() != 0 {
		t.Fatalf("unexpected request counts after first call: h1=%d h2=%d", srv1.QuoteRequests(), srv2.QuoteRequests())
	}

	second, err := tdxRotate.FetchQuotes(ctx, []string{"000001"})
	if err != nil || len(second) != 1 || second[0].Price != 12.25 {
		t.Fatalf("second FetchQuotes after EOF: err=%v quotes=%+v", err, second)
	}
	if srv1.QuoteRequests() != 1 || srv2.QuoteRequests() != 1 {
		t.Fatalf("expected rotation request counts h1=1 h2=1, got h1=%d h2=%d", srv1.QuoteRequests(), srv2.QuoteRequests())
	}
	if h := tdxRotate.Health(); h.Name != "tdx_tcp" || h.Status != "ok" {
		t.Fatalf("unexpected health after rotation: %+v", h)
	}

	// Single-host mid-session EOF reconnects automatically.
	srvSingle := startMockTDXServer(t, mockTDXConfig{closeAfterQuoteResponses: 1})
	tdxSingle := NewTDXProvider([]string{srvSingle.addr}, 2*time.Second)
	for i := 0; i < 2; i++ {
		qs, err := tdxSingle.FetchQuotes(ctx, []string{"000001"})
		if err != nil || len(qs) != 1 || qs[0].Price != 12.19 {
			t.Fatalf("single-host call %d: err=%v quotes=%+v", i, err, qs)
		}
	}
	if srvSingle.QuoteRequests() != 2 || srvSingle.ConnCount() < 2 {
		t.Fatalf("expected reconnect: quotes=%d conns=%d", srvSingle.QuoteRequests(), srvSingle.ConnCount())
	}
}

func TestTDXCircuitBreakerOpens(t *testing.T) {
	deadLn, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	deadAddr := deadLn.Addr().String()
	_ = deadLn.Close()

	tdx := NewTDXProvider([]string{deadAddr}, 100*time.Millisecond)
	ctx := context.Background()
	for i := 0; i < 3; i++ {
		if _, err := tdx.FetchQuotes(ctx, []string{"000001"}); err == nil {
			t.Fatalf("call %d: expected failure", i)
		} else if errors.Is(err, ErrCircuitOpen) {
			t.Fatalf("call %d: breaker opened too early", i)
		}
	}
	if _, err := tdx.FetchQuotes(ctx, []string{"000001"}); !errors.Is(err, ErrCircuitOpen) {
		t.Fatalf("expected ErrCircuitOpen after 3 failures, got %v", err)
	}
	if h := tdx.Health(); h.Status != "circuit_open" {
		t.Fatalf("expected circuit_open health, got %+v", h)
	}
}
