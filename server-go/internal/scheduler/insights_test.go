package scheduler

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/config"
	"github.com/stockadvisor/server-go/internal/model"
	"github.com/stockadvisor/server-go/internal/store"
)

func TestInsightSchedule(t *testing.T) {
	dir := t.TempDir()
	inbox := filepath.Join(dir, "inbox")
	if err := os.Mkdir(inbox, 0700); err != nil {
		t.Fatal(err)
	}
	s := Scheduler{cfg: config.Config{InsightsDir: dir}, cal: calendar.New(""), hot: store.NewHotStore("2026-12-25", 0)}
	s.hot.SetWatchlist([]string{"000001", "600519"})
	var prev time.Time
	for _, tc := range []struct {
		at    string
		phase string
	}{
		{"2026-12-25 09:14:59", ""}, {"2026-12-25 09:15:00", "live"}, {"2026-12-25 09:15:01", ""},
		{"2026-12-25 09:15:10", "live"}, {"2026-12-25 09:25:00", ""}, {"2026-12-25 09:25:05", "final"},
		{"2026-12-25 09:27:00", "final"}, {"2026-12-25 09:30:00", "final"}, {"2026-12-25 14:12:00", ""},
		{"2026-12-25 15:30:00", "close"}, {"2026-12-25 16:00:00", "close"}, {"2026-12-25 17:01:00", "close"},
		{"2026-12-25 19:00:00", "close"}, {"2026-12-25 21:30:00", "close"}, {"2026-12-26 09:17:00", ""},
	} {
		now, e := time.ParseInLocation(time.DateTime, tc.at, calendar.ShanghaiLoc)
		if e != nil || !now.After(prev) {
			t.Fatal(tc)
		}
		prev = now
		s.syncInsights(now)
		jobs, _ := os.ReadDir(inbox)
		if tc.phase == "" {
			if len(jobs) != 0 {
				t.Fatal(tc, jobs)
			}
			continue
		}
		if len(jobs) != 1 || jobs[0].Name() != "2026-12-25-"+tc.phase+".job" {
			t.Fatal(tc, jobs)
		}
		if err := os.Remove(filepath.Join(inbox, jobs[0].Name())); err != nil {
			t.Fatal(err)
		}
	}
}

func TestInsightCloseJobIncludesFollowedDeptSeats(t *testing.T) {
	dir := t.TempDir()
	inbox := filepath.Join(dir, "inbox")
	if err := os.Mkdir(inbox, 0700); err != nil {
		t.Fatal(err)
	}
	cold, err := store.OpenSQLite(filepath.Join(t.TempDir(), "state.db"))
	if err != nil {
		t.Fatal(err)
	}
	defer cold.Close()
	_, _ = cold.UpsertFollowedSeat(context.Background(), model.FollowedSeat{SeatID: "T000029774", SeatKind: "dept", SeatName: "测试营业部"})
	_, _ = cold.UpsertFollowedSeat(context.Background(), model.FollowedSeat{SeatID: "hm:宁波桑田路", SeatKind: "hot_money", SeatName: "宁波桑田路"})

	s := Scheduler{cfg: config.Config{InsightsDir: dir}, cal: calendar.New(""), hot: store.NewHotStore("2026-12-25", 0), cold: cold}
	now, _ := time.ParseInLocation(time.DateTime, "2026-12-25 16:00:00", calendar.ShanghaiLoc)
	s.syncInsights(now)
	raw, err := os.ReadFile(filepath.Join(inbox, "2026-12-25-close.job"))
	if err != nil {
		t.Fatal(err)
	}
	var job struct {
		Phase string   `json:"phase"`
		Seats []string `json:"seats"`
	}
	if err := json.Unmarshal(raw, &job); err != nil {
		t.Fatal(err)
	}
	if job.Phase != "close" || len(job.Seats) != 1 || job.Seats[0] != "T000029774" {
		t.Fatalf("unexpected close job payload: %+v", job)
	}
}
