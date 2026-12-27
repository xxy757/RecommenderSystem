package api

import (
	"compress/gzip"
	"encoding/json"
	"io"
	"net/http"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/stockadvisor/server-go/internal/model"
	"github.com/stockadvisor/server-go/internal/store"
)

func (s *Server) handleInsights(w http.ResponseWriter, r *http.Request) {
	kind := r.PathValue("kind")
	switch kind {
	case "dragon", "auction", "pulse", "sectors", "seats":
	default:
		writeJSONError(w, 404, "unknown view")
		return
	}
	dir := s.cfg.InsightsDir
	day := r.URL.Query().Get("date")
	replay := day != ""
	if !replay {
		day = s.hot.TradeDate()
	}
	if _, err := time.Parse(time.DateOnly, day); err != nil || day > s.hot.TradeDate() {
		writeJSONError(w, 400, "invalid trading day")
		return
	}
	result := map[string]any{"trade_date": day, "kind": kind, "replay": replay}
	dates := []string{}
	if dir != "" {
		limit := day
		if kind == "sectors" && !replay {
			limit = time.Now().In(time.FixedZone("SH", 8*3600)).Format(time.DateOnly)
		}
		dates = store.InsightDays(dir, kind, limit)
	}
	views := []json.RawMessage{}
	for _, date := range dates {
		if date != day && kind != "sectors" && kind != "dragon" && kind != "seats" {
			break
		}
		if (kind == "dragon" || kind == "seats") && replay && len(views) == 0 && date != day {
			break
		}
		v, err := store.InsightView(dir, kind, date)
		if err != nil || !json.Valid(v) {
			writeJSONError(w, 500, "unreadable view")
			return
		}
		views = append(views, v)
		if kind != "dragon" || len(views) == 5 {
			break
		}
	}
	if kind == "pulse" && !replay && (len(views) == 0 || s.cal.IsIntradayActive(time.Now())) {
		type quote struct {
			Code   string  `json:"code"`
			Name   string  `json:"name"`
			Price  float64 `json:"price"`
			Pct    float64 `json:"pct"`
			Amount float64 `json:"amount"`
			Up     bool    `json:"up"`
			Broken bool    `json:"broken"`
		}
		live := []quote{}
		for _, q := range s.hot.SnapshotQuotes() {
			if q.Price > 0 && store.QuoteOn(q, day) {
				live = append(live, quote{q.Code, q.Name, q.Price, q.PctChange, q.AmountYuan, model.IsAtLimitUp(q), model.TouchedLimitUpButBroken(q)})
			}
		}
		if len(live) > 0 {
			b, _ := json.Marshal(map[string]any{"day": day, "items": live, "live": true})
			views = []json.RawMessage{b}
		}
	}
	result["views"] = views
	result["dates"] = dates
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Vary", "Accept-Encoding")
	var dest io.Writer = w
	if strings.Contains(r.Header.Get("Accept-Encoding"), "gzip") {
		w.Header().Set("Content-Encoding", "gzip")
		z, _ := gzip.NewWriterLevel(w, gzip.BestSpeed)
		defer z.Close()
		dest = z
	}
	_ = json.NewEncoder(dest).Encode(result)
}

func (s *Server) handleFollowedSeatsGet(w http.ResponseWriter, r *http.Request) {
	if s.cold == nil {
		writeJSONError(w, http.StatusServiceUnavailable, "storage unavailable")
		return
	}
	items, err := s.cold.GetFollowedSeats(r.Context())
	if err != nil {
		writeJSONError(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"items": nonNilSlice(items)})
}

func (s *Server) handleFollowedSeatUpsert(w http.ResponseWriter, r *http.Request) {
	if s.cold == nil {
		writeJSONError(w, http.StatusServiceUnavailable, "storage unavailable")
		return
	}
	seatID := strings.TrimSpace(r.PathValue("id"))
	if seatID == "" || len(seatID) > 128 {
		writeJSONError(w, http.StatusBadRequest, "invalid seat id")
		return
	}
	var req struct {
		SeatKind string `json:"seat_kind"`
		SeatName string `json:"seat_name"`
		Note     string `json:"note"`
	}
	if r.Body != nil {
		if err := json.NewDecoder(io.LimitReader(r.Body, 8192)).Decode(&req); err != nil && err != io.EOF {
			writeJSONError(w, http.StatusBadRequest, "invalid json body")
			return
		}
	}
	kind := strings.TrimSpace(req.SeatKind)
	if kind == "" {
		if strings.HasPrefix(seatID, "hm:") {
			kind = "hot_money"
		} else {
			kind = "dept"
		}
	}
	if kind != "dept" && kind != "hot_money" {
		writeJSONError(w, http.StatusBadRequest, "seat_kind must be dept or hot_money")
		return
	}
	if utf8.RuneCountInString(req.SeatName) > 200 || utf8.RuneCountInString(req.Note) > 200 {
		writeJSONError(w, http.StatusBadRequest, "seat_name or note too long")
		return
	}
	saved, err := s.cold.UpsertFollowedSeat(r.Context(), model.FollowedSeat{
		SeatID:   seatID,
		SeatKind: kind,
		SeatName: req.SeatName,
		Note:     req.Note,
	})
	if err != nil {
		writeJSONError(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"status": "saved", "item": saved})
}

func (s *Server) handleFollowedSeatDelete(w http.ResponseWriter, r *http.Request) {
	if s.cold == nil {
		writeJSONError(w, http.StatusServiceUnavailable, "storage unavailable")
		return
	}
	seatID := strings.TrimSpace(r.PathValue("id"))
	if seatID == "" || len(seatID) > 128 {
		writeJSONError(w, http.StatusBadRequest, "invalid seat id")
		return
	}
	if err := s.cold.DeleteFollowedSeat(r.Context(), seatID); err != nil {
		writeJSONError(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"status": "removed", "seat_id": seatID})
}
