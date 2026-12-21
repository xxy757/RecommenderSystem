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

func TestLoadFileRequiredAndCollectorOnlyFlags(t *testing.T) {
	if err := LoadFileRequired(filepath.Join(t.TempDir(), "missing.cfg")); err == nil {
		t.Fatal("expected error for missing required config file")
	}
	cfgPath := filepath.Join(t.TempDir(), "runtime.cfg")
	body := "HUB_ENABLE_WORKER=false\nHUB_LOG_FILE=/data/logs/hub.log\nHUB_LOG_QUIET_STDOUT=true\nHUB_BACKUP_DIR=/data/backups\nHUB_BACKUP_KEEP_DAYS=7\n"
	if err := os.WriteFile(cfgPath, []byte(body), 0o600); err != nil {
		t.Fatal(err)
	}
	for _, k := range []string{"HUB_ENABLE_WORKER", "HUB_LOG_FILE", "HUB_LOG_QUIET_STDOUT", "HUB_BACKUP_DIR", "HUB_BACKUP_KEEP_DAYS"} {
		t.Setenv(k, "")
	}
	if err := LoadFileRequired(cfgPath); err != nil {
		t.Fatalf("LoadFileRequired failed: %v", err)
	}
	cfg := Load()
	if cfg.EnableWorker {
		t.Fatalf("expected EnableWorker=false, got true")
	}
	if cfg.LogFile != "/data/logs/hub.log" || !cfg.LogQuietStdout {
		t.Fatalf("unexpected log config: %+v", cfg)
	}
	if cfg.BackupDir != "/data/backups" || cfg.BackupKeepDays != 7 {
		t.Fatalf("unexpected backup config: %+v", cfg)
	}
}

func TestTDXConfigDefaultsAndOverrides(t *testing.T) {
	t.Setenv("HUB_TDX_MODE", "")
	t.Setenv("HUB_TDX_HOSTS", "")
	t.Setenv("HUB_TDX_TIMEOUT_MS", "")
	cfg := Load()
	if cfg.TDXMode != "auto" || len(cfg.TDXHosts) != 0 || cfg.TDXTimeoutMs != 3000 {
		t.Fatalf("tdx defaults wrong: mode=%q hosts=%v timeout=%d", cfg.TDXMode, cfg.TDXHosts, cfg.TDXTimeoutMs)
	}

	t.Setenv("HUB_TDX_MODE", "tdx_only")
	t.Setenv("HUB_TDX_HOSTS", " 127.0.0.1:7709 , 127.0.0.1:7708 ,, ")
	t.Setenv("HUB_TDX_TIMEOUT_MS", "1500")
	cfg = Load()
	if cfg.TDXMode != "tdx_only" || cfg.TDXTimeoutMs != 1500 || len(cfg.TDXHosts) != 2 ||
		cfg.TDXHosts[0] != "127.0.0.1:7709" || cfg.TDXHosts[1] != "127.0.0.1:7708" {
		t.Fatalf("tdx overrides wrong: mode=%q hosts=%v timeout=%d", cfg.TDXMode, cfg.TDXHosts, cfg.TDXTimeoutMs)
	}

	t.Setenv("HUB_TDX_MODE", "bogus")
	t.Setenv("HUB_TDX_TIMEOUT_MS", "not-a-number")
	cfg = Load()
	if cfg.TDXMode != "auto" || cfg.TDXTimeoutMs != 3000 {
		t.Fatalf("invalid tdx env must fall back: mode=%q timeout=%d", cfg.TDXMode, cfg.TDXTimeoutMs)
	}
}
