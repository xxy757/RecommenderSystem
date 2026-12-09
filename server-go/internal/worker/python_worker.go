package worker

import (
	"bytes"
	"context"
	"errors"
	"log/slog"
	"os/exec"
	"path/filepath"
	"sync"
	"time"

	"github.com/stockadvisor/server-go/internal/model"
)

// ErrWorkerAlreadyRunning is returned when a second run is requested while one is active.
var ErrWorkerAlreadyRunning = errors.New("python worker is already running")

// PythonWorker invokes the existing Python ML/LLM post-market pipeline as a one-shot subprocess.
// Once finished, the Python process exits completely, freeing 100% of its memory on 2C2G hosts.
type PythonWorker struct {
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

	args := []string{w.pipelineScript}
	if tradeDate != "" {
		args = append(args, "--date", tradeDate)
	}

	cmd := exec.CommandContext(ctx, w.pythonBin, args...)
	if dir := filepath.Dir(w.pipelineScript); dir != "" && dir != "." {
		cmd.Dir = dir
	}

	var buf boundedBuffer
	buf.limit = 16 * 1024
	cmd.Stdout = &buf
	cmd.Stderr = &buf

	slog.Info("starting one-shot python worker", "bin", w.pythonBin, "script", w.pipelineScript, "date", tradeDate)
	err := cmd.Run()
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
