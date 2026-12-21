package worker

import (
	"bytes"
	"context"
	"errors"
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

// PythonWorker invokes the existing Python ML/LLM post-market pipeline as a one-shot subprocess.
// Once finished, the Python process exits completely, freeing 100% of its memory on 2C2G hosts.
type PythonWorker struct {
	DBPath         string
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
	w.mu.Unlock()

	go w.run(tradeDate)
	return nil
}

func (w *PythonWorker) run(tradeDate string) {
	ctx, cancel := context.WithTimeout(context.Background(), w.timeout)
	defer cancel()

	script, _ := filepath.Abs(w.pipelineScript)
	python := w.pythonBin
	if strings.ContainsRune(python, filepath.Separator) {
		python, _ = filepath.Abs(python)
	}
	args := []string{script}
	if tradeDate != "" {
		args = append(args, "--date", tradeDate)
	}

	cmd := exec.CommandContext(ctx, python, args...)
	cmd.Dir = filepath.Dir(script)
	var buf boundedBuffer
	buf.limit = 16 * 1024
	cmd.Stdout = &buf
	cmd.Stderr = &buf

	slog.Info("starting one-shot python worker", "bin", w.pythonBin, "script", w.pipelineScript, "date", tradeDate)
	var archiveErr error
	if w.DBPath != "" {
		cmd.Env = append(os.Environ(), "SQLITE_PATH="+w.DBPath)
		if tradeDate != "" {
			archive := exec.CommandContext(ctx, python, "focus_archive.py", "--date", tradeDate, "--db", w.DBPath)
			archive.Dir = cmd.Dir
			archive.Stdout = &buf
			archive.Stderr = &buf
			archiveErr = archive.Run()
			if archiveErr != nil {
				slog.Error("focus export failed", "err", archiveErr)
			}
		}
	}
	err := errors.Join(archiveErr, cmd.Run())
	output := buf.String()

	w.mu.Lock()
	defer w.mu.Unlock()
	w.status.Running = false
	w.status.FinishedAt = time.Now()
	w.status.LastOutput = output
	if err != nil {
		w.status.LastStatus = "error"
		w.status.LastError = err.Error()
		slog.Error("python worker failed", "date", tradeDate, "err", err)
	} else {
		w.status.LastStatus = "success"
		slog.Info("python worker completed and exited cleanly", "date", tradeDate)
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
