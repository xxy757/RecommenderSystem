package api

import (
	"bytes"
	"compress/gzip"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"testing"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/config"
	"github.com/stockadvisor/server-go/internal/store"
)

func TestInsightReadIsolated(t *testing.T) {
	dir := t.TempDir()
	for _, kind := range []string{"dragon", "auction", "sectors", "seats"} {
		for _, day := range []string{"2026-12-20", "2026-12-23", "2026-12-25"} {
			f, err := os.Create(filepath.Join(dir, day+"."+kind+".gz"))
			if err != nil {
				t.Fatal(err)
			}
			z := gzip.NewWriter(f)
			json.NewEncoder(z).Encode(map[string]any{"day": day})
			z.Close()
			f.Close()
		}
	}
	hot := store.NewHotStore("2026-12-24", 0)
	cfg := config.Config{InsightsDir: dir, APIToken: "secret"}
	h := NewHandler(cfg, calendar.New(""), hot, nil, nil, nil, nil, nil, NewWSHub(nil))
	for _, tc := range []struct {
		path      string
		auth      bool
		status, n int
	}{
		{"dragon", false, 401, 0}, {"dragon", true, 200, 2}, {"dragon?date=2026-12-22", true, 200, 0}, {"dragon?date=2026-12-20", true, 200, 1},
		{"seats", false, 401, 0}, {"seats", true, 200, 1}, {"seats?date=2026-12-22", true, 200, 0}, {"seats?date=2026-12-23", true, 200, 1}, {"seats?date=2026-12-25", true, 400, 0},
		{"auction", true, 200, 0}, {"auction?date=2026-12-23", true, 200, 1}, {"sectors?date=2026-12-22", true, 200, 1}, {"auction?date=bad", true, 400, 0}, {"auction?date=2026-12-25", true, 400, 0}, {"unknown", true, 404, 0},
	} {
		r := httptest.NewRequest("GET", "/api/v1/insights/"+tc.path, nil)
		if tc.auth {
			r.Header.Set("Authorization", "Bearer secret")
		}
		w := httptest.NewRecorder()
		h.ServeHTTP(w, r)
		if w.Code != tc.status {
			t.Fatalf("%s status %d", tc.path, w.Code)
		}
		if w.Code == 200 {
			var result struct{ Views []struct{ Day string } }
			if err := json.Unmarshal(w.Body.Bytes(), &result); err != nil || len(result.Views) != tc.n {
				t.Fatal(tc, result, err)
			}
			for _, v := range result.Views {
				if v.Day > "2026-12-24" {
					t.Fatal(v)
				}
			}
		}
	}
}

func TestFollowedSeatsCRUD(t *testing.T) {
	cold, err := store.OpenSQLite(filepath.Join(t.TempDir(), "state.db"))
	if err != nil {
		t.Fatal(err)
	}
	defer cold.Close()
	hot := store.NewHotStore("2026-12-25", 0)
	cfg := config.Config{APIToken: "secret", AllowedOrigins: []string{"tauri://localhost", "http://127.0.0.1:1420"}}
	h := NewHandler(cfg, calendar.New(""), hot, cold, nil, nil, nil, nil, NewWSHub(nil))

	// CORS preflight for PUT must be allowed for Tauri/browser seat follow mutations.
	optReq := httptest.NewRequest(http.MethodOptions, "/api/v1/seats/followed/T000029774", nil)
	optReq.Header.Set("Origin", "tauri://localhost")
	optRec := httptest.NewRecorder()
	h.ServeHTTP(optRec, optReq)
	if optRec.Code != http.StatusNoContent || optRec.Header().Get("Access-Control-Allow-Methods") != "GET, POST, PUT, DELETE, OPTIONS" {
		t.Fatalf("unexpected CORS preflight: code=%d methods=%q", optRec.Code, optRec.Header().Get("Access-Control-Allow-Methods"))
	}

	do := func(method, path string, body any, auth bool) *httptest.ResponseRecorder {
		var buf bytes.Buffer
		if body != nil {
			_ = json.NewEncoder(&buf).Encode(body)
		}
		r := httptest.NewRequest(method, path, &buf)
		if auth {
			r.Header.Set("Authorization", "Bearer secret")
		}
		w := httptest.NewRecorder()
		h.ServeHTTP(w, r)
		return w
	}

	if w := do(http.MethodGet, "/api/v1/seats/followed", nil, false); w.Code != 401 {
		t.Fatalf("expected 401 without token, got %d", w.Code)
	}
	if w := do(http.MethodPut, "/api/v1/seats/followed/T000029774", map[string]string{"seat_kind": "invalid"}, true); w.Code != 400 {
		t.Fatalf("expected 400 for invalid seat_kind, got %d", w.Code)
	}
	if w := do(http.MethodPut, "/api/v1/seats/followed/T000029774", map[string]string{
		"seat_kind": "dept", "seat_name": "开源证券西安西大街", "note": "主攻连板",
	}, true); w.Code != 200 {
		t.Fatalf("expected 200 upsert dept, got %d: %s", w.Code, w.Body.String())
	}
	hmPath := "/api/v1/seats/followed/" + url.PathEscape("hm:宁波桑田路")
	if w := do(http.MethodPut, hmPath, map[string]string{
		"seat_kind": "hot_money", "seat_name": "宁波桑田路", "note": "打板游资",
	}, true); w.Code != 200 {
		t.Fatalf("expected 200 upsert hot_money, got %d: %s", w.Code, w.Body.String())
	}
	// Update note only; existing seat_name should remain intact.
	if w := do(http.MethodPut, "/api/v1/seats/followed/T000029774", map[string]string{
		"seat_kind": "dept", "note": "新备注",
	}, true); w.Code != 200 {
		t.Fatalf("expected 200 update note, got %d", w.Code)
	}
	w := do(http.MethodGet, "/api/v1/seats/followed", nil, true)
	if w.Code != 200 {
		t.Fatalf("expected 200 get, got %d", w.Code)
	}
	var list struct {
		Items []struct {
			SeatID   string `json:"seat_id"`
			SeatKind string `json:"seat_kind"`
			SeatName string `json:"seat_name"`
			Note     string `json:"note"`
		} `json:"items"`
	}
	if err := json.Unmarshal(w.Body.Bytes(), &list); err != nil || len(list.Items) != 2 {
		t.Fatalf("unexpected list: %+v err=%v", list, err)
	}
	foundDept := false
	for _, it := range list.Items {
		if it.SeatID == "T000029774" {
			foundDept = true
			if it.SeatName != "开源证券西安西大街" || it.Note != "新备注" {
				t.Fatalf("seat note/name mismatch: %+v", it)
			}
		}
	}
	if !foundDept {
		t.Fatal("missing dept seat")
	}
	if w := do(http.MethodDelete, hmPath, nil, true); w.Code != 200 {
		t.Fatalf("expected 200 delete, got %d", w.Code)
	}
	w = do(http.MethodGet, "/api/v1/seats/followed", nil, true)
	_ = json.Unmarshal(w.Body.Bytes(), &list)
	if len(list.Items) != 1 || list.Items[0].SeatID != "T000029774" {
		t.Fatalf("expected 1 remaining seat, got %+v", list.Items)
	}
}
