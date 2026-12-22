package api

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/gorilla/websocket"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/config"
	"github.com/stockadvisor/server-go/internal/model"
	"github.com/stockadvisor/server-go/internal/store"
)

func newTestServer(t *testing.T, token string) (*httptest.Server, *store.HotStore, *store.ColdStore, *WSHub) {
	t.Helper()
	dbPath := filepath.Join(t.TempDir(), "api_test.db")
	cold, err := store.OpenSQLite(dbPath)
	if err != nil {
		t.Fatalf("OpenSQLite: %v", err)
	}
	t.Cleanup(func() { _ = cold.Close() })

	cal := calendar.New("")
	hot := store.NewHotStore("2026-12-08", 50)
	hot.SetPhase("2026-12-08", "afternoon")
	hot.UpdateQuotes([]model.StockQuote{{
		Code: "000721", Name: "西安饮食", Price: 6.86, PreClose: 6.24, High: 6.86,
		PctChange: 9.94, AmountYuan: 59_000_000, LimitUpPrice: 6.86, LimitDownPrice: 5.62,
	}}, 5_000_000)

	cfg := config.Config{
		APIToken:       token,
		AllowedOrigins: []string{"tauri://localhost"},
	}
	wsHub := NewWSHub(cfg.AllowedOrigins)
	handler := NewHandler(cfg, cal, hot, cold, nil, nil, nil, nil, wsHub)
	srv := httptest.NewServer(handler)
	t.Cleanup(srv.Close)
	return srv, hot, cold, wsHub
}

func TestAuthAndCORS(t *testing.T) {
	srv, _, _, _ := newTestServer(t, "secret-token-123")

	// 1. /health must work without auth
	resp, err := http.Get(srv.URL + "/health")
	if err != nil || resp.StatusCode != http.StatusOK {
		t.Fatalf("GET /health failed: err=%v status=%v", err, resp.StatusCode)
	}
	resp.Body.Close()

	// 2. Protected route without token -> 401
	resp, err = http.Get(srv.URL + "/api/v1/market/overview")
	if err != nil || resp.StatusCode != http.StatusUnauthorized {
		t.Fatalf("expected 401 without token, got err=%v status=%d", err, resp.StatusCode)
	}
	resp.Body.Close()

	// 3. Protected route with valid token + allowed Origin -> 200 & reflected CORS
	req, _ := http.NewRequest(http.MethodGet, srv.URL+"/api/v1/market/overview", nil)
	req.Header.Set("Authorization", "Bearer secret-token-123")
	req.Header.Set("Origin", "tauri://localhost")
	resp, err = http.DefaultClient.Do(req)
	if err != nil || resp.StatusCode != http.StatusOK {
		t.Fatalf("expected 200 with valid token, got err=%v status=%d", err, resp.StatusCode)
	}
	if got := resp.Header.Get("Access-Control-Allow-Origin"); got != "tauri://localhost" {
		t.Errorf("CORS header = %q, want tauri://localhost", got)
	}
	var ov model.MarketOverview
	if err := json.NewDecoder(resp.Body).Decode(&ov); err != nil {
		t.Fatalf("decode overview: %v", err)
	}
	resp.Body.Close()
	if ov.LimitUpCount != 1 {
		t.Errorf("overview LimitUpCount = %d, want 1", ov.LimitUpCount)
	}

	// 4. Disallowed Origin must NOT receive ACAO header
	req2, _ := http.NewRequest(http.MethodGet, srv.URL+"/api/v1/market/overview", nil)
	req2.Header.Set("Authorization", "Bearer secret-token-123")
	req2.Header.Set("Origin", "https://evil.example.com")
	resp2, err := http.DefaultClient.Do(req2)
	if err != nil {
		t.Fatalf("req2 failed: %v", err)
	}
	if got := resp2.Header.Get("Access-Control-Allow-Origin"); got != "" {
		t.Errorf("disallowed origin received ACAO=%q", got)
	}
	resp2.Body.Close()
}

func TestWatchlistAndFocusEndpoints(t *testing.T) {
	srv, _, _, _ := newTestServer(t, "tok")

	doReq := func(method, path string) *http.Response {
		req, _ := http.NewRequest(method, srv.URL+path, nil)
		req.Header.Set("Authorization", "Bearer tok")
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatalf("%s %s: %v", method, path, err)
		}
		return resp
	}

	resp := doReq(http.MethodPost, "/api/v1/watchlist/600519?note=test")
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("add watchlist status=%d", resp.StatusCode)
	}
	resp.Body.Close()

	resp = doReq(http.MethodGet, "/api/v1/focus")
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("get focus status=%d", resp.StatusCode)
	}
	var body struct {
		Count int                     `json:"count"`
		Items []model.FocusStockState `json:"items"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&body); err != nil {
		t.Fatalf("decode focus: %v", err)
	}
	resp.Body.Close()
	if body.Count != 2 {
		t.Errorf("expected 2 focus stocks (000721 limit_up + 600519 watchlist), got %d", body.Count)
	}
}

func TestWebSocketAuthAndBroadcast(t *testing.T) {
	srv, _, _, wsHub := newTestServer(t, "ws-secret")
	wsBase := "ws" + strings.TrimPrefix(srv.URL, "http")

	// Reject without token
	if _, resp, err := websocket.DefaultDialer.Dial(wsBase+"/ws/v1/stream", nil); err == nil {
		t.Fatalf("expected ws dial without token to fail")
	} else if resp != nil && resp.StatusCode != http.StatusUnauthorized {
		t.Fatalf("expected 401 on unauth ws, got %d", resp.StatusCode)
	}

	// Connect with query token
	conn, _, err := websocket.DefaultDialer.Dial(wsBase+"/ws/v1/stream?token=ws-secret", nil)
	if err != nil {
		t.Fatalf("ws dial with token failed: %v", err)
	}
	defer conn.Close()

	// Subscribe to focus:000721
	if err := conn.WriteJSON(map[string]any{
		"action":   "subscribe",
		"channels": []string{"focus:000721"},
	}); err != nil {
		t.Fatalf("ws subscribe: %v", err)
	}
	time.Sleep(30 * time.Millisecond)

	wsHub.Broadcast("focus:000721", map[string]any{"code": "000721", "bid1_seal_yuan": 120000000})

	_ = conn.SetReadDeadline(time.Now().Add(2 * time.Second))
	_, msg, err := conn.ReadMessage()
	if err != nil {
		t.Fatalf("ws read broadcast: %v", err)
	}
	var env wsEnvelope
	if err := json.Unmarshal(msg, &env); err != nil || env.Channel != "focus:000721" {
		t.Fatalf("unexpected ws envelope: err=%v env=%+v", err, env)
	}
}

func TestWSHubConcurrentBroadcastAndDisconnect(t *testing.T) {
	srv, _, _, wsHub := newTestServer(t, "ws-race-secret")
	wsBase := "ws" + strings.TrimPrefix(srv.URL, "http")

	stop := make(chan struct{})
	var broadcasters sync.WaitGroup
	payload := &model.FocusStockState{
		Code:        "000721",
		Name:        "西安饮食",
		Tags:        []string{"limit_up"},
		RecentTicks: make([]model.FocusTick, 200),
		SealHistory: make([]model.SealPoint, 50),
	}
	for i := 0; i < 6; i++ {
		broadcasters.Add(1)
		go func() {
			defer broadcasters.Done()
			for {
				select {
				case <-stop:
					return
				default:
					wsHub.Broadcast("market_overview", payload)
					wsHub.Broadcast("focus:000721", payload)
				}
			}
		}()
	}

	var clients sync.WaitGroup
	for i := 0; i < 4; i++ {
		clients.Add(1)
		go func() {
			defer clients.Done()
			for iter := 0; iter < 25; iter++ {
				conn, _, err := websocket.DefaultDialer.Dial(wsBase+"/ws/v1/stream?token=ws-race-secret", nil)
				if err != nil {
					continue
				}
				_ = conn.WriteJSON(map[string]any{
					"action":   "subscribe",
					"channels": []string{"focus:000721", "market_overview"},
				})
				time.Sleep(time.Millisecond)
				_ = conn.Close()
			}
		}()
	}

	clients.Wait()
	close(stop)
	broadcasters.Wait()
}
