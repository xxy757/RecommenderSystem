package config

import (
	"bufio"
	"os"
	"path/filepath"
	"strconv"
	"strings"
)

// Config holds all runtime settings for the Go StockAdvisor Data Hub server.
type Config struct {
	InsightsDir                    string
	ListenAddr                     string
	APIToken                       string
	AllowedOrigins                 []string
	DBPath                         string
	HolidayFile                    string
	PythonBin                      string
	PipelineScript                 string
	EnableScheduler                bool
	L1IntervalSec                  int
	L2IntervalSec                  int
	L3IntervalSec                  int
	LargeOrderThreshold            float64 // Yuan threshold for tagging large orders (default 500,000)
	FocusHold, ShortDays, LongDays int
	ShortGain, LongGain            float64
	HiThinkKey                     string
	WorkerTimeoutMin               int
	EastMoneyMinIntervalMs         int
	SentimentVersion               string
	SentimentSTScope               string
	EnableWorker                   bool
	LogFile                        string
	LogQuietStdout                 bool
	BackupDir                      string
	BackupKeepDays                 int
	TDXMode                        string
	TDXHosts                       []string
	TDXTimeoutMs                   int
}

// LoadFileRequired loads KEY=VALUE pairs from an explicit config file (e.g. inside an encrypted vault).
// Returns an error if the file does not exist or cannot be read so callers can fail closed.
func LoadFileRequired(path string) error {
	f, err := os.Open(path)
	if err != nil {
		return err
	}
	defer f.Close()

	sc := bufio.NewScanner(f)
	for sc.Scan() {
		line := strings.TrimSpace(sc.Text())
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		k, v, ok := strings.Cut(line, "=")
		if !ok {
			continue
		}
		k = strings.TrimSpace(k)
		v = strings.Trim(strings.TrimSpace(v), `"'`)
		if k != "" && os.Getenv(k) == "" {
			_ = os.Setenv(k, v)
		}
	}
	return sc.Err()
}

// Load reads optional .env files (project root or CWD) and environment variables.
func Load() Config {
	loadDotEnv(".env")
	loadDotEnv(filepath.Join("..", ".env"))

	dbPath := os.Getenv("HUB_DB_PATH")
	if dbPath == "" {
		dbPath = getEnv("SQLITE_PATH", "data/stock_advisor.db")
		if _, err := os.Stat("../run_pipeline.py"); err == nil && !filepath.IsAbs(dbPath) {
			dbPath = filepath.Join("..", dbPath)
		}
	}
	if !strings.HasPrefix(dbPath, "file:") && dbPath != ":memory:" {
		dbPath, _ = filepath.Abs(dbPath)
	}
	originsRaw := getEnv("HUB_ALLOWED_ORIGINS", "tauri://localhost,http://localhost:1420,http://127.0.0.1:1420")
	var origins []string
	for _, o := range strings.Split(originsRaw, ",") {
		if trimmed := strings.TrimSpace(o); trimmed != "" {
			origins = append(origins, trimmed)
		}
	}

	return Config{
		InsightsDir:            os.Getenv("HUB_INSIGHTS_DIR"),
		ListenAddr:             getEnv("HUB_LISTEN_ADDR", "127.0.0.1:8080"),
		APIToken:               os.Getenv("HUB_API_TOKEN"),
		AllowedOrigins:         origins,
		DBPath:                 dbPath,
		HolidayFile:            os.Getenv("HUB_HOLIDAY_FILE"),
		PythonBin:              firstNonEmpty(os.Getenv("HUB_PYTHON_BIN"), defaultPythonBin()),
		PipelineScript:         firstNonEmpty(os.Getenv("HUB_PIPELINE_SCRIPT"), defaultPipelineScript()),
		EnableScheduler:        getEnvBool("HUB_ENABLE_SCHEDULER", true),
		L1IntervalSec:          getEnvInt("HUB_L1_INTERVAL_SEC", 6),
		L2IntervalSec:          getEnvInt("HUB_L2_INTERVAL_SEC", 30),
		L3IntervalSec:          getEnvInt("HUB_L3_INTERVAL_SEC", 2),
		LargeOrderThreshold:    getEnvFloat("HUB_LARGE_ORDER_YUAN", 500000),
		FocusHold:              getEnvInt("HUB_FOCUS_DAYS", 10),
		ShortDays:              getEnvInt("HUB_SHORT_DAYS", 5),
		ShortGain:              getEnvFloat("HUB_SHORT_GAIN_PCT", 20),
		LongDays:               getEnvInt("HUB_LONG_DAYS", 10),
		LongGain:               getEnvFloat("HUB_LONG_GAIN_PCT", 30),
		HiThinkKey:             os.Getenv("HITHINK_API_KEY"),
		WorkerTimeoutMin:       getEnvInt("HUB_WORKER_TIMEOUT_MIN", 20),
		EastMoneyMinIntervalMs: getEnvInt("HUB_EM_MIN_INTERVAL_MS", 800),
		SentimentVersion:       sentimentVersion(),
		SentimentSTScope:       sentimentSTScope(),
		EnableWorker:           getEnvBool("HUB_ENABLE_WORKER", true),
		LogFile:                strings.TrimSpace(os.Getenv("HUB_LOG_FILE")),
		LogQuietStdout:         getEnvBool("HUB_LOG_QUIET_STDOUT", false),
		BackupDir:              strings.TrimSpace(os.Getenv("HUB_BACKUP_DIR")),
		BackupKeepDays:         getEnvInt("HUB_BACKUP_KEEP_DAYS", 14),
		TDXMode:                tdxMode(),
		TDXHosts:               tdxHosts(),
		TDXTimeoutMs:           getEnvInt("HUB_TDX_TIMEOUT_MS", 3000),
	}
}

func tdxMode() string {
	switch strings.ToLower(strings.TrimSpace(os.Getenv("HUB_TDX_MODE"))) {
	case "off":
		return "off"
	case "tdx_only":
		return "tdx_only"
	case "auto":
		return "auto"
	default:
		return "auto"
	}
}

func tdxHosts() []string {
	raw := strings.TrimSpace(os.Getenv("HUB_TDX_HOSTS"))
	if raw == "" {
		return nil
	}
	var hosts []string
	for _, h := range strings.Split(raw, ",") {
		if trimmed := strings.TrimSpace(h); trimmed != "" {
			hosts = append(hosts, trimmed)
		}
	}
	return hosts
}

func sentimentVersion() string {
	v := getEnv("HUB_SENTIMENT_VERSION", "market.sentiment.v2")
	switch v {
	case "market.sentiment.v1", "market.sentiment.v2":
		return v
	default:
		return "market.sentiment.v2"
	}
}

func sentimentSTScope() string {
	switch getEnv("HUB_SENTIMENT_ST_SCOPE", "include_st") {
	case "exclude_st":
		return "exclude_st"
	default:
		return "include_st"
	}
}

func defaultPythonBin() string {
	candidates := []string{
		filepath.Join("..", ".venv", "bin", "python"),
		filepath.Join(".venv", "bin", "python"),
		"python3",
	}
	for _, c := range candidates {
		if c == "python3" {
			return c
		}
		if _, err := os.Stat(c); err == nil {
			return c
		}
	}
	return "python3"
}

func defaultPipelineScript() string {
	if _, err := os.Stat(filepath.Join("..", "run_pipeline.py")); err == nil {
		return filepath.Join("..", "run_pipeline.py")
	}
	return "run_pipeline.py"
}

func loadDotEnv(path string) {
	f, err := os.Open(path)
	if err != nil {
		return
	}
	defer f.Close()

	sc := bufio.NewScanner(f)
	for sc.Scan() {
		line := strings.TrimSpace(sc.Text())
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		k, v, ok := strings.Cut(line, "=")
		if !ok {
			continue
		}
		k = strings.TrimSpace(k)
		v = strings.Trim(strings.TrimSpace(v), `"'`)
		if k != "" && os.Getenv(k) == "" {
			_ = os.Setenv(k, v)
		}
	}
}

func firstNonEmpty(vals ...string) string {
	for _, v := range vals {
		if strings.TrimSpace(v) != "" {
			return strings.TrimSpace(v)
		}
	}
	return ""
}

func getEnv(key, def string) string {
	if v := strings.TrimSpace(os.Getenv(key)); v != "" {
		return v
	}
	return def
}

func getEnvInt(key string, def int) int {
	v := strings.TrimSpace(os.Getenv(key))
	if v == "" {
		return def
	}
	n, err := strconv.Atoi(v)
	if err != nil || n <= 0 {
		return def
	}
	return n
}

func getEnvFloat(key string, def float64) float64 {
	v := strings.TrimSpace(os.Getenv(key))
	if v == "" {
		return def
	}
	f, err := strconv.ParseFloat(v, 64)
	if err != nil || f <= 0 {
		return def
	}
	return f
}

func getEnvBool(key string, def bool) bool {
	v := strings.ToLower(strings.TrimSpace(os.Getenv(key)))
	if v == "" {
		return def
	}
	switch v {
	case "1", "true", "yes", "on":
		return true
	case "0", "false", "no", "off":
		return false
	default:
		return def
	}
}
