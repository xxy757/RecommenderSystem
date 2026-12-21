package config

import (
	"os"
	"path/filepath"
	"testing"
)

func TestSharedPath(t *testing.T) {
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "run_pipeline.py"), nil, 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Mkdir(filepath.Join(dir, "server-go"), 0755); err != nil {
		t.Fatal(err)
	}
	t.Setenv("SQLITE_PATH", "data/sample.db")
	t.Setenv("HUB_DB_PATH", "")
	t.Chdir(dir)
	first := Load().DBPath
	t.Chdir(filepath.Join(dir, "server-go"))
	if got := Load().DBPath; got != first {
		t.Fatal(first, got)
	}
}

func TestSentimentConfigDefaultsAndOverrides(t *testing.T) {
	t.Setenv("HUB_SENTIMENT_VERSION", "")
	t.Setenv("HUB_SENTIMENT_ST_SCOPE", "")
	cfg := Load()
	if cfg.SentimentVersion != "market.sentiment.v2" || cfg.SentimentSTScope != "include_st" {
		t.Fatalf("defaults wrong: %+v", cfg)
	}
	t.Setenv("HUB_SENTIMENT_VERSION", "market.sentiment.v1")
	t.Setenv("HUB_SENTIMENT_ST_SCOPE", "exclude_st")
	cfg = Load()
	if cfg.SentimentVersion != "market.sentiment.v1" || cfg.SentimentSTScope != "exclude_st" {
		t.Fatalf("overrides wrong: %+v", cfg)
	}
	t.Setenv("HUB_SENTIMENT_VERSION", "unknown")
	t.Setenv("HUB_SENTIMENT_ST_SCOPE", "unknown")
	cfg = Load()
	if cfg.SentimentVersion != "market.sentiment.v2" || cfg.SentimentSTScope != "include_st" {
		t.Fatalf("invalid values must fall back: %+v", cfg)
	}
}
