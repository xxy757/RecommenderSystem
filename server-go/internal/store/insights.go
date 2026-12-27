package store

import (
	"compress/gzip"
	"encoding/json"
	"io"
	"os"
	"path/filepath"
	"sort"
	"strings"
)

// RequestInsights publishes a complete job to the host worker by atomic rename.
func RequestInsights(dir, day, phase string, codes []string, seats ...string) error {
	payload := map[string]any{"day": day, "phase": phase, "codes": codes}
	if len(seats) > 0 {
		payload["seats"] = seats
	}
	data, err := json.Marshal(payload)
	if err != nil {
		return err
	}
	path := filepath.Join(dir, "inbox", day+"-"+phase)
	if err = os.WriteFile(path+".tmp", data, 0600); err != nil {
		return err
	}
	return os.Rename(path+".tmp", path+".job")
}

func InsightVersion(dir string) string {
	b, _ := os.ReadFile(filepath.Join(dir, "version"))
	return string(b)
}

// InsightDays only returns versions on or before the requested trading date.
func InsightDays(dir, kind, day string) []string {
	files, _ := os.ReadDir(dir)
	suffix := "." + kind + ".gz"
	var dates []string
	for _, f := range files {
		n := f.Name()
		if len(n) == 10+len(suffix) && strings.HasSuffix(n, suffix) && n[:10] <= day {
			dates = append(dates, n[:10])
		}
	}
	sort.Sort(sort.Reverse(sort.StringSlice(dates)))
	return dates
}

func InsightView(dir, kind, day string) (json.RawMessage, error) {
	file, err := os.Open(filepath.Join(dir, day+"."+kind+".gz"))
	if err != nil {
		return nil, err
	}
	defer file.Close()
	gz, err := gzip.NewReader(file)
	if err != nil {
		return nil, err
	}
	defer gz.Close()
	b, err := io.ReadAll(gz)
	return b, err
}
