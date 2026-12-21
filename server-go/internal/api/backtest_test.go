package api

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"testing"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/config"
	"github.com/stockadvisor/server-go/internal/model"
	"github.com/stockadvisor/server-go/internal/store"
)

func TestBacktestSummaryEndpointAuthAndReadOnly(t *testing.T) {
	dbPath := filepath.Join(t.TempDir(), "bt_api.db")
	cold, err := store.OpenSQLite(dbPath)
	if err != nil {
		t.Fatalf("OpenSQLite failed: %v", err)
	}
	defer cold.Close()

	cfg := config.Config{
		APIToken:       "secret-token",
		AllowedOrigins: []string{"http://localhost:1420"},
	}
	cal := calendar.New("")
	hot := store.NewHotStore("2026-12-21", 500000)
	srv := NewHandler(cfg, cal, hot, cold, nil, nil, nil, nil, NewWSHub(cfg.AllowedOrigins))

	// Unauthenticated must be rejected
	reqNoAuth := httptest.NewRequest(http.MethodGet, "/api/v1/backtest/summary", nil)
	recNoAuth := httptest.NewRecorder()
	srv.ServeHTTP(recNoAuth, reqNoAuth)
	if recNoAuth.Code != http.StatusUnauthorized {
		t.Fatalf("expected 401 without token, got %d", recNoAuth.Code)
	}

	// Authenticated on empty DB returns clean 200 JSON
	req := httptest.NewRequest(http.MethodGet, "/api/v1/backtest/summary?cost_bps=15", nil)
	req.Header.Set("Authorization", "Bearer secret-token")
	rec := httptest.NewRecorder()
	srv.ServeHTTP(rec, req)
	if rec.Code != http.StatusOK {
		t.Fatalf("expected 200, got %d: %s", rec.Code, rec.Body.String())
	}
	var out model.BacktestSummary
	if err := json.Unmarshal(rec.Body.Bytes(), &out); err != nil {
		t.Fatalf("invalid json: %v", err)
	}
	if out.TotalDays != 0 || out.CostBps != 15 || out.Strategies == nil || out.Points == nil {
		t.Fatalf("unexpected empty payload: %+v", out)
	}

	// Invalid cost_bps returns 400
	reqBad := httptest.NewRequest(http.MethodGet, "/api/v1/backtest/summary?cost_bps=-5", nil)
	reqBad.Header.Set("Authorization", "Bearer secret-token")
	recBad := httptest.NewRecorder()
	srv.ServeHTTP(recBad, reqBad)
	if recBad.Code != http.StatusBadRequest {
		t.Fatalf("expected 400 for negative cost_bps, got %d", recBad.Code)
	}
}
