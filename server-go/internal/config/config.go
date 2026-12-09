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
	ListenAddr            string
	APIToken              string
	AllowedOrigins        []string
	DBPath                string
	HolidayFile           string
	PythonBin             string
	PipelineScript        string
	EnableScheduler       bool
	L1IntervalSec         int
	L2IntervalSec         int
	L3IntervalSec         int
	LargeOrderThreshold   float64 // Yuan threshold for tagging large orders (default 500,000)
	MaxFocusStocks        int     // Cap for L3 focus pool (default 150)
	WorkerTimeoutMin      int
	EastMoneyMinIntervalMs int
}

// Load reads optional .env files (project root or CWD) and environment variables.
func Load() Config {
	loadDotEnv(".env")
	loadDotEnv(filepath.Join("..", ".env"))

	dbPath := firstNonEmpty(
		os.Getenv("HUB_DB_PATH"),
		os.Getenv("SQLITE_PATH"),
		defaultDBPath(),
	)

	originsRaw := getEnv("HUB_ALLOWED_ORIGINS", "tauri://localhost,http://localhost:1420,http://127.0.0.1:1420")
	var origins []string
	for _, o := range strings.Split(originsRaw, ",") {
		if trimmed := strings.TrimSpace(o); trimmed != "" {
			origins = append(origins, trimmed)
		}
	}

	return Config{
		ListenAddr:             getEnv("HUB_LISTEN_ADDR", "127.0.0.1:8080"),
		APIToken:               os.Getenv("HUB_API_TOKEN"),
		AllowedOrigins:         origins,
		DBPath:                 dbPath,
		HolidayFile:            os.Getenv("HUB_HOLIDAY_FILE"),
		PythonBin:              firstNonEmpty(os.Getenv("HUB_PYTHON_BIN"), defaultPythonBin()),
		PipelineScript:         firstNonEmpty(os.Getenv("HUB_PIPELINE_SCRIPT"), defaultPipelineScript()),
		EnableScheduler:        getEnvBool("HUB_ENABLE_SCHEDULER", true),
		L1IntervalSec:          getEnvInt("HUB_L1_INTERVAL_SEC", 10),
		L2IntervalSec:          getEnvInt("HUB_L2_INTERVAL_SEC", 30),
		L3IntervalSec:          getEnvInt("HUB_L3_INTERVAL_SEC", 5),
		LargeOrderThreshold:    getEnvFloat("HUB_LARGE_ORDER_YUAN", 500000),
		MaxFocusStocks:         getEnvInt("HUB_MAX_FOCUS_STOCKS", 150),
		WorkerTimeoutMin:       getEnvInt("HUB_WORKER_TIMEOUT_MIN", 20),
		EastMoneyMinIntervalMs: getEnvInt("HUB_EM_MIN_INTERVAL_MS", 800),
	}
}

func defaultDBPath() string {
	if _, err := os.Stat(filepath.Join("..", "data", "stock_advisor.db")); err == nil {
		return filepath.Join("..", "data", "stock_advisor.db")
	}
	return filepath.Join("data", "stock_advisor.db")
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
