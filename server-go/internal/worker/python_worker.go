package worker

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"github.com/stockadvisor/server-go/internal/model"
)

// ErrWorkerAlreadyRunning is returned when a second run is requested while one is active.
var ErrWorkerAlreadyRunning = errors.New("python worker is already running")

// Gate provides snapshot readiness and cross-restart run idempotency without worker SQL access.
type Gate interface {
	ReadyDailyBars(ctx context.Context, tradeDate string) (snapshotID string, ready bool, stale bool, err error)
	GetRunResult(ctx context.Context, task, tradeDate, snapshotID string) (status, result string, found bool, err error)
	SaveRunResult(ctx context.Context, task, tradeDate, snapshotID, status, resultJSON string) error
}

// PythonWorker invokes the existing Python ML/LLM post-market pipeline as a one-shot subprocess.
// Once finished, the Python process exits completely, freeing 100% of its memory on 2C2G hosts.
type PythonWorker struct {
	DBPath         string
	FromHub        bool
	Gate           Gate
	pythonBin      string
	pipelineScript string
	timeout        time.Duration

	mu     sync.RWMutex
	status model.WorkerStatus
}

// NewPythonWorker constructs a one-shot Python worker launcher.
func NewPythonWorker(pythonBin, pipelineScript string, timeout time.Duration) *PythonWorker {
	if timeout <= 0 {
		timeout = 20 * time.Minute
	}
	return &PythonWorker{
		FromHub:        true,
		pythonBin:      pythonBin,
		pipelineScript: pipelineScript,
		timeout:        timeout,
		status: model.WorkerStatus{
			LastStatus: "idle",
		},
	}
}

// Status returns a snapshot of the worker's execution state.
func (w *PythonWorker) Status() model.WorkerStatus {
	w.mu.RLock()
	defer w.mu.RUnlock()
	return w.status
}

// TriggerAsync launches the Python pipeline in the background for tradeDate ("YYYY-MM-DD").
func (w *PythonWorker) TriggerAsync(tradeDate string) error {
	w.mu.Lock()
	if w.status.Running {
		w.mu.Unlock()
		return ErrWorkerAlreadyRunning
	}
	w.status.Running = true
	w.status.LastRunDate = tradeDate
	w.status.LastStatus = "running"
	w.status.StartedAt = time.Now()
	w.status.FinishedAt = time.Time{}
	w.status.LastError = ""
	w.status.LastResult = ""
	w.mu.Unlock()

	go w.run(tradeDate)
	return nil
}

func (w *PythonWorker) finish(status, snapshotID, result, output, errMsg string) {
	w.mu.Lock()
	defer w.mu.Unlock()
	w.status.Running = false
	w.status.FinishedAt = time.Now()
	w.status.LastStatus = status
	w.status.LastSnapshotID = snapshotID
	w.status.LastResult = result
	w.status.LastOutput = output
	w.status.LastError = errMsg
}

type pipelineStep struct {
	Step    string `json:"step"`
	Status  string `json:"status"`
	Message string `json:"message"`
}

type pipelineResult struct {
	TradeDate     string         `json:"trade_date"`
	SnapshotID    string         `json:"snapshot_id"`
	OverallStatus string         `json:"overall_status"`
	Steps         []pipelineStep `json:"steps"`
}

func parsePipelineResult(stdout string) (pipelineResult, string, error) {
	var res pipelineResult
	var raw string
	lines := strings.Split(stdout, "\n")
	for i := len(lines) - 1; i >= 0; i-- {
		line := strings.TrimSpace(lines[i])
		if !strings.HasPrefix(line, "{") {
			continue
		}
		var candidate pipelineResult
		if json.Unmarshal([]byte(line), &candidate) == nil && candidate.OverallStatus != "" {
			res, raw = candidate, line
			break
		}
	}
	if raw == "" {
		return res, "", fmt.Errorf("missing machine-readable pipeline result")
	}
	switch res.OverallStatus {
	case "success", "partial", "error":
	default:
		return res, raw, fmt.Errorf("invalid pipeline overall_status %q", res.OverallStatus)
	}
	return res, raw, nil
}

func normalizeBusinessStatus(res pipelineResult) string {
	status := res.OverallStatus
	if status == "error" {
		return status
	}
	for _, step := range res.Steps {
		switch step.Status {
		case "success":
		case "partial", "warning", "skipped", "blocked":
			if status == "success" {
				status = "partial"
			}
		default:
			if status == "success" {
				status = "partial"
			}
		}
	}
	return status
}

func (w *PythonWorker) run(tradeDate string) {
	ctx, cancel := context.WithTimeout(context.Background(), w.timeout)
	defer cancel()

	snapshotID := ""
	if w.Gate != nil && tradeDate != "" {
		readyID, ready, stale, err := w.Gate.ReadyDailyBars(ctx, tradeDate)
		if err != nil {
			w.finish("error", "", "", "", fmt.Sprintf("read daily_bars snapshot: %v", err))
			slog.Error("python worker snapshot gate failed", "date", tradeDate, "err", err)
			return
		}
		if !ready {
			msg := fmt.Sprintf("daily_bars snapshot not ready for %s", tradeDate)
			if stale {
				msg += " (stale)"
			}
			w.finish("blocked", readyID, "", "", msg)
			slog.Warn("python worker blocked by unpublished daily_bars", "date", tradeDate, "snapshot_id", readyID, "stale", stale)
			return
		}
		snapshotID = readyID
		if status, result, found, err := w.Gate.GetRunResult(ctx, "pipeline", tradeDate, snapshotID); err != nil {
			w.finish("error", snapshotID, "", "", fmt.Sprintf("read run result: %v", err))
			return
		} else if found {
			errMsg := ""
			if status != "success" {
				errMsg = fmt.Sprintf("stored run status: %s", status)
			}
			w.finish(status, snapshotID, result, result, errMsg)
			slog.Info("python worker reused stored result", "date", tradeDate, "snapshot_id", snapshotID, "status", status)
			return
		}
	}

	script, _ := filepath.Abs(w.pipelineScript)
	python := w.pythonBin
	if strings.ContainsRune(python, filepath.Separator) {
		python, _ = filepath.Abs(python)
	}
	args := []string{script}
	if tradeDate != "" {
		args = append(args, "--date", tradeDate)
	}
	if w.FromHub && w.DBPath != "" {
		args = append(args, "--from-hub")
	}

	cmd := exec.CommandContext(ctx, python, args...)
	cmd.Dir = filepath.Dir(script)
	env := os.Environ()
	if w.DBPath != "" {
		env = append(env, "SQLITE_PATH="+w.DBPath)
	}
	if snapshotID != "" {
		env = append(env, "HUB_SNAPSHOT_ID="+snapshotID, "HUB_SNAPSHOT_DATE="+tradeDate)
	}
	cmd.Env = env
	var outBuf, errBuf boundedBuffer
	outBuf.limit = 1 << 20
	errBuf.limit = 16 * 1024
	cmd.Stdout = &outBuf
	cmd.Stderr = &errBuf

	slog.Info("starting one-shot python worker", "bin", w.pythonBin, "script", w.pipelineScript, "date", tradeDate, "snapshot_id", snapshotID)

	var archiveErr error
	var archiveOutput boundedBuffer
	archiveOutput.limit = 16 * 1024
	if w.DBPath != "" && tradeDate != "" {
		archive := exec.CommandContext(ctx, python, "focus_archive.py", "--date", tradeDate, "--db", w.DBPath)
		archive.Dir = cmd.Dir
		archive.Env = env
		archive.Stdout = &archiveOutput
		archive.Stderr = &archiveOutput
		archiveErr = archive.Run()
		if archiveErr != nil {
			slog.Error("focus export failed", "err", archiveErr)
		}
	}

	runErr := cmd.Run()
	stdout := outBuf.String()
	output := strings.TrimSpace(errBuf.String() + "\n" + stdout + "\n" + archiveOutput.String())
	result, raw, parseErr := parsePipelineResult(stdout)

	finalStatus := "error"
	var errParts []string
	switch {
	case runErr != nil:
		errParts = append(errParts, runErr.Error())
		finalStatus = "error"
	case parseErr != nil:
		errParts = append(errParts, parseErr.Error())
		finalStatus = "error"
	default:
		finalStatus = "success"
		if result.TradeDate != tradeDate {
			errParts = append(errParts, fmt.Sprintf("result trade_date %q does not match %q", result.TradeDate, tradeDate))
			finalStatus = "error"
		}
		if snapshotID != "" && result.SnapshotID != snapshotID {
			errParts = append(errParts, fmt.Sprintf("result snapshot_id %q does not match %q", result.SnapshotID, snapshotID))
			finalStatus = "error"
		}
		if finalStatus != "error" {
			finalStatus = normalizeBusinessStatus(result)
		}
	}
	if archiveErr != nil {
		errParts = append(errParts, "focus export: "+archiveErr.Error())
		if finalStatus == "success" {
			finalStatus = "partial"
		}
	}
	if finalStatus == "partial" && len(errParts) == 0 {
		errParts = append(errParts, "pipeline business status partial")
	}
	if finalStatus == "error" && len(errParts) == 0 {
		errParts = append(errParts, "pipeline failed")
	}

	storedMap := map[string]any{}
	if raw != "" {
		_ = json.Unmarshal([]byte(raw), &storedMap)
	}
	storedMap["trade_date"] = tradeDate
	storedMap["snapshot_id"] = snapshotID
	storedMap["overall_status"] = finalStatus
	if msg := strings.Join(errParts, "; "); msg != "" {
		storedMap["error"] = msg
	} else {
		delete(storedMap, "error")
	}
	storedBytes, _ := json.Marshal(storedMap)
	storedResult := string(storedBytes)
	if w.Gate != nil && snapshotID != "" {
		if err := w.Gate.SaveRunResult(ctx, "pipeline", tradeDate, snapshotID, finalStatus, storedResult); err != nil {
			slog.Error("save python worker result failed", "err", err)
		}
	}

	errMsg := strings.Join(errParts, "; ")
	w.finish(finalStatus, snapshotID, storedResult, output, errMsg)
	if finalStatus == "success" {
		slog.Info("python worker completed and exited cleanly", "date", tradeDate, "snapshot_id", snapshotID)
	} else {
		slog.Error("python worker finished without full success", "date", tradeDate, "snapshot_id", snapshotID, "status", finalStatus, "err", errMsg)
	}
}

type boundedBuffer struct {
	buf   bytes.Buffer
	limit int
}

func (b *boundedBuffer) Write(p []byte) (int, error) {
	n, err := b.buf.Write(p)
	if b.buf.Len() > b.limit {
		excess := b.buf.Len() - b.limit
		b.buf.Next(excess)
	}
	return n, err
}

func (b *boundedBuffer) String() string {
	return b.buf.String()
}
