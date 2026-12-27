package provider

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"golang.org/x/text/encoding/simplifiedchinese"

	"github.com/stockadvisor/server-go/internal/model"
)

func TestTencentProviderParseAndFetch(t *testing.T) {
	sampleUTF8 := `v_sz000001="51~平安银行~000001~12.19~12.18~12.16~1408085~705748~702337~12.19~587~12.18~1200~12.17~300~12.16~400~12.15~500~12.20~4656~12.21~800~12.22~900~12.23~100~12.24~200~~20261208161500~0.01~0.08~12.35~12.08~12.19/1408085/1720920000~1408085~172092~0.73~5.1~0~12.35~12.08~2.22~2365.55~2365.58~0.55~13.40~10.96~1.15";` + "\n"
	gbkBytes, err := simplifiedchinese.GBK.NewEncoder().Bytes([]byte(sampleUTF8))
	if err != nil {
		t.Fatalf("encode gbk: %v", err)
	}

	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write(gbkBytes)
	}))
	defer srv.Close()

	tp := NewTencentProvider(srv.URL)
	quotes, err := tp.FetchQuotes(context.Background(), []string{"000001"})
	if err != nil {
		t.Fatalf("FetchQuotes: %v", err)
	}
	if len(quotes) != 1 {
		t.Fatalf("got %d quotes, want 1", len(quotes))
	}
	q := quotes[0]
	if q.Code != "000001" || q.Name != "平安银行" || q.PreClose != 12.18 {
		t.Errorf("unexpected basic fields: %+v", q)
	}
	if q.LimitUpPrice != 13.40 || q.LimitDownPrice != 10.96 || q.VolumeRatio != 1.15 {
		t.Errorf("unexpected limit/vr fields: up=%v down=%v vr=%v", q.LimitUpPrice, q.LimitDownPrice, q.VolumeRatio)
	}
	if q.Bids[0].Price != 12.19 || q.Bids[0].VolumeLots != 587 || q.Asks[0].Price != 12.20 || q.Asks[0].VolumeLots != 4656 {
		t.Errorf("unexpected 5-level order book: bids=%+v asks=%+v", q.Bids[0], q.Asks[0])
	}
	if q.AmountYuan != 1720920000 {
		t.Errorf("AmountYuan = %v, want 1720920000", q.AmountYuan)
	}
}

func TestEastMoneyProviderPoolsSectorsTicksAndBreaker(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/getTopicZTPool", func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(`{"data":{"tc":1,"pool":[{"c":"000721","m":0,"n":"西安饮食","p":6860,"zdp":9.94,"amount":59687687,"ltsz":3514791712.88,"hs":1.7,"lbc":2,"fbt":92500,"lbt":92500,"fund":120874572,"zbc":0,"hybk":"酒店餐饮","zttj":{"days":5,"ct":3}}]}}`))
	})
	mux.HandleFunc("/getTopicZBPool", func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(`{"data":{"tc":1,"pool":[{"c":"603838","m":1,"n":"四通股份","p":14210,"ztp":15570,"zdp":0.42,"amount":387061136,"ltsz":4547427360.0,"hs":8.19,"fbt":92500,"zbc":2,"hybk":"家居用品","zttj":{"days":3,"ct":2}}]}}`))
	})
	mux.HandleFunc("/api/qt/clist/get", func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(`{"data":{"total":1,"diff":[{"f2":811.69,"f3":6.32,"f4":48.27,"f8":2.66,"f12":"BK1074","f14":"托育服务","f62":49728058.0,"f66":38812114.0,"f69":5.69,"f104":6,"f105":0,"f128":"鸿合科技","f140":"002955","f136":10.01}]}}`))
	})
	mux.HandleFunc("/api/qt/stock/details/get", func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(`{"data":{"code":"000721","details":["14:56:48,6.86,5,1,1","15:00:00,6.86,899,59,1","15:00:03,6.85,1000,10,2","15:00:04,6.85,1,1,4","15:00:05,6.85,1,1,99"]}}`))
	})
	mux.HandleFunc("/getAllStockChanges", func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(`{"data":{"allstock":[{"tm":150000,"c":"002164","m":0,"n":"宁波东力","t":4,"i":"25.080000,516800,25.08000,0.100000"}]}}`))
	})

	srv := httptest.NewServer(mux)
	defer srv.Close()

	em := NewEastMoneyProvider(srv.URL, srv.URL, 1*time.Millisecond)
	ctx := context.Background()

	zt, err := em.FetchLimitPool(ctx, "2026-12-08", model.PoolLimitUp)
	if err != nil || len(zt) != 1 || zt[0].Price != 6.86 || zt[0].FirstBoardTime != "09:25:00" || zt[0].BoardHeight != 2 {
		t.Fatalf("unexpected ZT pool: err=%v items=%+v", err, zt)
	}

	zb, err := em.FetchLimitPool(ctx, "2026-12-08", model.PoolBroken)
	if err != nil || len(zb) != 1 || zb[0].LimitPrice != 15.57 || zb[0].OpenCount != 2 {
		t.Fatalf("unexpected ZB pool: err=%v items=%+v", err, zb)
	}

	sectors, err := em.FetchSectors(ctx, model.SectorConcept)
	if err != nil || len(sectors) != 1 || sectors[0].Code != "BK1074" || sectors[0].MainNetInflow != 49728058.0 {
		t.Fatalf("unexpected concept sectors: err=%v items=%+v", err, sectors)
	}

	ticks, err := em.FetchStockTicks(ctx, "000721", "2026-12-08", 50, 500000)
	if err != nil || len(ticks) != 5 {
		t.Fatalf("unexpected ticks: err=%v ticks=%+v", err, ticks)
	}
	if ticks[0].IsLargeOrder || !ticks[1].IsLargeOrder || ticks[1].Side != "S" || ticks[2].Side != "B" ||
		ticks[3].Side != "N" || ticks[4].Side != "N" {
		t.Errorf("large order / side tagging wrong: %+v", ticks)
	}

	alerts, err := em.FetchIntradayAlerts(ctx, 10)
	if err != nil || len(alerts) != 1 || alerts[0].EventName != "封涨停板" || alerts[0].EventTime != "15:00:00" {
		t.Fatalf("unexpected alerts: err=%v alerts=%+v", err, alerts)
	}

	// Verify circuit breaker trips on repeated upstream failures.
	failSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusTooManyRequests)
	}))
	defer failSrv.Close()
	failEM := NewEastMoneyProvider(failSrv.URL, srv.URL, 1*time.Millisecond)
	for i := 0; i < 3; i++ {
		_, _ = failEM.FetchSectors(ctx, model.SectorIndustry)
	}
	if _, err := failEM.FetchSectors(ctx, model.SectorIndustry); err != ErrCircuitOpen {
		t.Errorf("expected ErrCircuitOpen after 3 consecutive failures, got %v", err)
	}
	if rows, err := failEM.FetchLimitPool(ctx, "2026-12-08", model.PoolBroken); err != nil || len(rows) != 1 {
		t.Fatalf("roster failure blocked pools: %v", err)
	}
	if _, err := failEM.FetchStockTicks(ctx, "000721", "2026-12-08", 20, 500000); err == ErrCircuitOpen {
		t.Fatal("roster failure blocked ticks")
	}
	if h := failEM.Health(); h.Status != "circuit_open" {
		t.Errorf("expected health status circuit_open, got %s", h.Status)
	}
}

func TestUniverseAtomic(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/api/meta/tickers/list" {
			if r.Header.Get("X-api-key") != "test" || r.URL.Query().Get("asset_type") != "a-share" {
				t.Error("missing credentials or filter")
			}
			w.Write([]byte(`{"code":0,"data":{"item":[{"ticker":"000001","exchange":"SZ","name":"sample"}]}}`))
			return
		}
		if r.URL.Query().Get("pn") == "1" {
			w.Write([]byte(`{"data":{"total":2,"diff":[{"f12":"000777"}]}}`))
			return
		}
		http.Error(w, "interrupted", 500)
	}))
	defer srv.Close()
	stocks, err := NewEastMoneyProvider(srv.URL, srv.URL, time.Millisecond).FetchUniverse(context.Background())
	if err == nil || len(stocks) > 0 {
		t.Fatal(stocks, err)
	}
	stocks, err = (HiThink{Key: "test", BaseURL: srv.URL}).FetchUniverse(context.Background())
	if err != nil || len(stocks) != 1 || stocks[0].Code != "000001" {
		t.Fatal(stocks, err)
	}
}

func TestEastMoneyPoolRejectsMalformedAndAcceptsExplicitEmpty(t *testing.T) {
	cases := []struct {
		name    string
		body    string
		wantErr bool
	}{
		{"data null", `{"data":null}`, true},
		{"missing pool", `{"data":{"tc":0}}`, true},
		{"pool null", `{"data":{"tc":0,"pool":null}}`, true},
		{"partial tc mismatch", `{"data":{"tc":2,"pool":[{"c":"000001","n":"A"}]}}`, true},
		{"missing code", `{"data":{"tc":1,"pool":[{"n":"A"}]}}`, true},
		{"explicit empty", `{"data":{"tc":0,"pool":[]}}`, false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				_, _ = w.Write([]byte(tc.body))
			}))
			defer srv.Close()
			em := NewEastMoneyProvider(srv.URL, srv.URL, time.Millisecond)
			items, err := em.FetchLimitPool(context.Background(), "2026-12-08", model.PoolLimitUp)
			if tc.wantErr {
				if err == nil {
					t.Fatalf("expected error, got items=%+v", items)
				}
				return
			}
			if err != nil || len(items) != 0 {
				t.Fatalf("expected explicit empty success, got items=%+v err=%v", items, err)
			}
		})
	}
}

func TestEastMoneyIntradayAlertsThreeAndFourFieldFormatting(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/getAllStockChanges", func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(`{"data":{"allstock":[
			{"tm":93501,"c":"300750","m":0,"n":"宁德时代","t":8201,"i":"0.099682,10.37000,0.099682"},
			{"tm":93502,"c":"000001","m":0,"n":"平安银行","t":8202,"i":"0.051234,12.34000,0.061234"},
			{"tm":93503,"c":"600519","m":1,"n":"贵州茅台","t":8193,"i":"1500.00,20000,1500.00,0.020000"},
			{"tm":93504,"c":"002164","m":0,"n":"宁波东力","t":64,"i":"516800,25.08,0.100000,12961344"}
		]}}`))
	})
	srv := httptest.NewServer(mux)
	defer srv.Close()

	em := NewEastMoneyProvider(srv.URL, srv.URL, 1*time.Millisecond)
	alerts, err := em.FetchIntradayAlerts(context.Background(), 10)
	if err != nil {
		t.Fatalf("FetchIntradayAlerts: %v", err)
	}
	if len(alerts) != 4 {
		t.Fatalf("alerts len = %d, want 4", len(alerts))
	}

	rocket := alerts[0]
	if rocket.EventName != "火箭发射" || rocket.PctChange != 9.97 {
		t.Fatalf("8201 parse mismatch: %+v", rocket)
	}
	if rocket.Detail != "现价 10.37 · 涨幅 +9.97%" {
		t.Fatalf("8201 detail = %q", rocket.Detail)
	}
	if strings.Contains(rocket.Detail, ",") || strings.Contains(rocket.Detail, "0.099") {
		t.Fatalf("8201 detail leaked raw csv: %q", rocket.Detail)
	}

	rebound := alerts[1]
	if rebound.EventName != "快速反弹" || rebound.PctChange != 5.12 {
		t.Fatalf("8202 parse mismatch: %+v", rebound)
	}
	if !strings.Contains(rebound.Detail, "现价 12.34") || !strings.Contains(rebound.Detail, "涨幅 +5.12%") ||
		!strings.Contains(rebound.Detail, "短时 +6.12%") {
		t.Fatalf("8202 detail = %q", rebound.Detail)
	}

	bigBuy := alerts[2]
	if bigBuy.PctChange != 2.0 || bigBuy.AmountYuan != 30000000 {
		t.Fatalf("8193 parse mismatch: %+v", bigBuy)
	}
	if !strings.Contains(bigBuy.Detail, "现价 1500.00") || !strings.Contains(bigBuy.Detail, "涨幅 +2.00%") {
		t.Fatalf("8193 detail = %q", bigBuy.Detail)
	}

	seal := alerts[3]
	if seal.PctChange != 10.0 || seal.AmountYuan != 12961344 {
		t.Fatalf("64 parse mismatch: %+v", seal)
	}
	if !strings.Contains(seal.Detail, "现价 25.08") || !strings.Contains(seal.Detail, "涨幅 +10.00%") {
		t.Fatalf("64 detail = %q", seal.Detail)
	}
	for _, a := range alerts {
		if strings.Contains(a.Detail, ",") {
			t.Fatalf("detail still contains raw csv for %s: %q", a.EventName, a.Detail)
		}
	}
}

func TestChartOutageDoesNotBlockTencentBooks(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(http.StatusNotImplemented) }))
	defer srv.Close()
	q := NewTencentProvider(srv.URL)
	q.SetIFZQBaseURL(srv.URL)
	for range 4 {
		_, _, _ = q.FetchDailyKline(context.Background(), "000001", 320, "qfq")
	}
	if q.chartBreaker.Allow() != ErrCircuitOpen {
		t.Fatal("expected chart breaker")
	}
	if _, err := q.FetchQuotes(context.Background(), []string{"000001"}); err == ErrCircuitOpen {
		t.Fatal("chart errors blocked snapshots")
	}
}
