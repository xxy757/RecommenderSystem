package api

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"testing"
	"time"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/config"
	"github.com/stockadvisor/server-go/internal/model"
	"github.com/stockadvisor/server-go/internal/store"
)

func TestAuthoritativeEmptyPoolDoesNotFallbackToOldColdValue(t *testing.T) {
	cal := calendar.New("")
	day := cal.EffectiveTradeDate(time.Now())
	cold, err := store.OpenSQLite(filepath.Join(t.TempDir(), "api_pool.db"))
	if err != nil {
		t.Fatal(err)
	}
	defer cold.Close()
	if err := cold.ReplaceLimitPool(context.Background(), day, model.PoolLimitUp, []model.LimitPoolItem{{Code: "000001"}}); err != nil {
		t.Fatal(err)
	}
	hot := store.NewHotStore(day, 10)
	hot.SetPool(model.PoolLimitUp, []model.LimitPoolItem{})
	cfg := config.Config{AllowedOrigins: []string{"tauri://localhost"}}
	handler := NewHandler(cfg, cal, hot, cold, nil, nil, nil, nil, NewWSHub(cfg.AllowedOrigins))
	srv := httptest.NewServer(handler)
	defer srv.Close()
	resp, err := http.Get(srv.URL + "/api/v1/pools/limit_up")
	if err != nil || resp.StatusCode != 200 {
		t.Fatal(err, resp)
	}
	defer resp.Body.Close()
	var body struct {
		Count int                   `json:"count"`
		Items []model.LimitPoolItem `json:"items"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&body); err != nil {
		t.Fatal(err)
	}
	if body.Count != 0 || len(body.Items) != 0 {
		t.Fatalf("authoritative empty pool fell back to old cold rows: %+v", body)
	}
}
