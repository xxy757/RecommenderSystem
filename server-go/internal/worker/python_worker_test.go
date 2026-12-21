package worker

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/stockadvisor/server-go/internal/store"
)

type fakeGate struct {
	mu       sync.Mutex
	snapshot string
	ready    bool
	stale    bool
	runs     map[string]string
	results  map[string]string
}

func (g *fakeGate) ReadyDailyBars(context.Context, string) (string, bool, bool, error) {
	return g.snapshot, g.ready, g.stale, nil
}
func (g *fakeGate) GetRunResult(_ context.Context, task, date, snap string) (string, string, bool, error) {
	g.mu.Lock()
	defer g.mu.Unlock()
	key := task + "|" + date + "|" + snap
	if status, ok := g.runs[key]; ok {
		return status, g.results[key], true, nil
	}
	return "", "", false, nil
}
func (g *fakeGate) SaveRunResult(_ context.Context, task, date, snap, status, result string) error {
	g.mu.Lock()
	defer g.mu.Unlock()
	key := task + "|" + date + "|" + snap
	if g.runs == nil {
		g.runs = map[string]string{}
		g.results = map[string]string{}
	}
	g.runs[key] = status
	g.results[key] = result
	return nil
}

func writeWorkerScripts(t *testing.T, pipelineBody, archiveBody string) string {
	t.Helper()
	dir := t.TempDir()
	if pipelineBody == "" {
		pipelineBody = `import sys, os, json
args = sys.argv[1:]
date = args[args.index("--date")+1] if "--date" in args else ""
snap = os.environ.get("HUB_SNAPSHOT_ID", "")
print(json.dumps({"trade_date": date, "snapshot_id": snap, "overall_status": "success", "steps": [{"step": "x", "status": "success", "message": "ok"}]}))
`
	}
	if archiveBody == "" {
		archiveBody = "pass\n"
	}
	if err := os.WriteFile(filepath.Join(dir, "run_pipeline.py"), []byte(pipelineBody), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "focus_archive.py"), []byte(archiveBody), 0600); err != nil {
		t.Fatal(err)
	}
	return dir
}

func waitWorker(t *testing.T, w *PythonWorker) {
	t.Helper()
	deadline := time.Now().Add(8 * time.Second)
	for time.Now().Before(deadline) {
		if !w.Status().Running && w.Status().LastStatus != "running" {
			return
		}
		time.Sleep(20 * time.Millisecond)
	}
	t.Fatal("worker did not finish")
}

func TestWorkerReadinessIdempotencyAndPartialPropagation(t *testing.T) {
	python, err := filepath.Abs("../../../.venv/bin/python")
	if err != nil || !strings.HasSuffix(python, "python") {
		python = "python3"
	}
	if _, err := os.Stat(python); err != nil {
		python = "python3"
	}
	day := "2026-12-08"

	// Not ready snapshot blocks before any script execution.
	dir := writeWorkerScripts(t, "", "")
	counter := filepath.Join(t.TempDir(), "count")
	t.Setenv("COUNTER_FILE", counter)
	gate := &fakeGate{snapshot: "s1", ready: false, stale: true}
	w := NewPythonWorker(python, filepath.Join(dir, "run_pipeline.py"), 5*time.Second)
	w.Gate = gate
	if err := w.TriggerAsync(day); err != nil {
		t.Fatal(err)
	}
	waitWorker(t, w)
	if st := w.Status(); st.LastStatus != "blocked" {
		t.Fatalf("expected blocked, got %+v", st)
	}

	// Ready snapshot runs once; restart with same snapshot reuses stored result.
	gate.ready, gate.stale = true, false
	script := `import sys, os, json
args = sys.argv[1:]
date = args[args.index("--date")+1] if "--date" in args else ""
snap = os.environ.get("HUB_SNAPSHOT_ID", "")
with open(os.environ["COUNTER_FILE"], "a") as f: f.write("x")
print(json.dumps({"trade_date": date, "snapshot_id": snap, "overall_status": "success", "steps": [{"step": "x", "status": "success", "message": "ok"}]}))
`
	dir = writeWorkerScripts(t, script, "")
	w = NewPythonWorker(python, filepath.Join(dir, "run_pipeline.py"), 5*time.Second)
	w.Gate = gate
	if err := w.TriggerAsync(day); err != nil {
		t.Fatal(err)
	}
	waitWorker(t, w)
	if st := w.Status(); st.LastStatus != "success" || st.LastSnapshotID != "s1" {
		t.Fatalf("expected success, got %+v", st)
	}
	w2 := NewPythonWorker(python, filepath.Join(dir, "run_pipeline.py"), 5*time.Second)
	w2.Gate = gate
	if err := w2.TriggerAsync(day); err != nil {
		t.Fatal(err)
	}
	waitWorker(t, w2)
	if st := w2.Status(); st.LastStatus != "success" {
		t.Fatalf("stored result not reused: %+v", st)
	}
	if data, _ := os.ReadFile(counter); string(data) != "x" {
		t.Fatalf("completed batch reran: %q", string(data))
	}

	// Exit 0 with business partial must not be marked success.
	partialScript := `import json, sys, os
args = sys.argv[1:]
date = args[args.index("--date")+1]
print(json.dumps({"trade_date": date, "snapshot_id": os.environ.get("HUB_SNAPSHOT_ID", ""), "overall_status": "partial", "steps": [{"step": "x", "status": "partial", "message": "partial"}]}))
`
	dir = writeWorkerScripts(t, partialScript, "")
	gate2 := &fakeGate{snapshot: "s2", ready: true}
	w = NewPythonWorker(python, filepath.Join(dir, "run_pipeline.py"), 5*time.Second)
	w.Gate = gate2
	_ = w.TriggerAsync(day)
	waitWorker(t, w)
	if st := w.Status(); st.LastStatus != "partial" {
		t.Fatalf("business partial marked %q", st.LastStatus)
	}

	// Export failure does not block daily pipeline but prevents success.
	gate3 := &fakeGate{snapshot: "s3", ready: true}
	counter3 := filepath.Join(t.TempDir(), "count3")
	t.Setenv("COUNTER_FILE", counter3)
	dir = writeWorkerScripts(t, script, "import sys\nsys.exit(3)\n")
	w = NewPythonWorker(python, filepath.Join(dir, "run_pipeline.py"), 5*time.Second)
	w.DBPath = "test.db"
	w.Gate = gate3
	_ = w.TriggerAsync(day)
	waitWorker(t, w)
	if st := w.Status(); st.LastStatus != "partial" {
		t.Fatalf("export failure marked %q", st.LastStatus)
	}
	var exportStored map[string]any
	if err := json.Unmarshal([]byte(w.Status().LastResult), &exportStored); err != nil || exportStored["overall_status"] != "partial" {
		t.Fatalf("export failure stored mismatch: %s %v", w.Status().LastResult, err)
	}
	if data, _ := os.ReadFile(counter3); string(data) != "x" {
		t.Fatal("export failure blocked daily pipeline")
	}

	// Wrong date, missing date, wrong snapshot, missing snapshot are rejected even on exit 0.
	for name, body := range map[string]string{
		"wrong date": `import json
print(json.dumps({"trade_date": "2026-12-09", "snapshot_id": "s4", "overall_status": "success"}))
`,
		"missing date": `import json
print(json.dumps({"snapshot_id": "s4", "overall_status": "success"}))
`,
		"wrong snapshot": `import json
print(json.dumps({"trade_date": "2026-12-08", "snapshot_id": "other", "overall_status": "success"}))
`,
		"missing snapshot": `import json
print(json.dumps({"trade_date": "2026-12-08", "overall_status": "success"}))
`,
	} {
		dir = writeWorkerScripts(t, body, "")
		gate4 := &fakeGate{snapshot: "s4", ready: true}
		w = NewPythonWorker(python, filepath.Join(dir, "run_pipeline.py"), 5*time.Second)
		w.Gate = gate4
		_ = w.TriggerAsync(day)
		waitWorker(t, w)
		if st := w.Status(); st.LastStatus != "error" {
			t.Fatalf("%s result marked %q", name, st.LastStatus)
		}
		var stored map[string]any
		if err := json.Unmarshal([]byte(w.Status().LastResult), &stored); err != nil || stored["overall_status"] != "error" {
			t.Fatalf("%s stored result mismatch: %s %v", name, w.Status().LastResult, err)
		}
	}

	// Missing machine-readable result on exit 0 is not success.
	dir = writeWorkerScripts(t, "print('done')\n", "")
	gate5 := &fakeGate{snapshot: "s5", ready: true}
	w = NewPythonWorker(python, filepath.Join(dir, "run_pipeline.py"), 5*time.Second)
	w.Gate = gate5
	_ = w.TriggerAsync(day)
	waitWorker(t, w)
	if st := w.Status(); st.LastStatus != "error" {
		t.Fatalf("missing result marked %q", st.LastStatus)
	}
}

func TestWorkerPassesFromHubFlagWhenDBPathConfigured(t *testing.T) {
	python, err := filepath.Abs("../../../.venv/bin/python")
	if err != nil || !strings.HasSuffix(python, "python") {
		python = "python3"
	}
	if _, err := os.Stat(python); err != nil {
		python = "python3"
	}
	script := `import json, os, sys
args = sys.argv[1:]
date = args[args.index("--date")+1]
with open(os.environ["ARGS_FILE"], "w") as f:
    f.write("|".join(args))
print(json.dumps({"trade_date": date, "snapshot_id": os.environ.get("HUB_SNAPSHOT_ID", ""), "overall_status": "success", "steps": [{"step": "x", "status": "success", "message": "ok"}]}))
`
	dir := writeWorkerScripts(t, script, "")
	day := "2026-12-18"

	argsFile := filepath.Join(t.TempDir(), "args")
	t.Setenv("ARGS_FILE", argsFile)
	w := NewPythonWorker(python, filepath.Join(dir, "run_pipeline.py"), 5*time.Second)
	if !w.FromHub {
		t.Fatal("NewPythonWorker must default FromHub to true")
	}
	w.DBPath = "test.db"
	w.Gate = &fakeGate{snapshot: "s1", ready: true}
	if err := w.TriggerAsync(day); err != nil {
		t.Fatal(err)
	}
	waitWorker(t, w)
	if st := w.Status(); st.LastStatus != "success" {
		t.Fatalf("expected success, got %+v", st)
	}
	raw, err := os.ReadFile(argsFile)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains("|"+string(raw)+"|", "|--from-hub|") {
		t.Fatalf("expected --from-hub in args, got %q", string(raw))
	}

	// Explicitly disabling FromHub must omit the flag even when DBPath is set.
	argsFile2 := filepath.Join(t.TempDir(), "args2")
	t.Setenv("ARGS_FILE", argsFile2)
	w2 := NewPythonWorker(python, filepath.Join(dir, "run_pipeline.py"), 5*time.Second)
	w2.DBPath = "test.db"
	w2.FromHub = false
	w2.Gate = &fakeGate{snapshot: "s2", ready: true}
	if err := w2.TriggerAsync(day); err != nil {
		t.Fatal(err)
	}
	waitWorker(t, w2)
	raw2, err := os.ReadFile(argsFile2)
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains("|"+string(raw2)+"|", "|--from-hub|") {
		t.Fatalf("did not expect --from-hub when FromHub=false, got %q", string(raw2))
	}
}

func TestWorkerRealStoreGate(t *testing.T) {
	python, err := filepath.Abs("../../../.venv/bin/python")
	if err != nil || !strings.HasSuffix(python, "python") {
		python = "python3"
	}
	if _, err := os.Stat(python); err != nil {
		python = "python3"
	}
	day := "2026-12-08"
	cold, err := store.OpenSQLite(filepath.Join(t.TempDir(), "worker.db"))
	if err != nil {
		t.Fatal(err)
	}
	defer cold.Close()
	ctx := context.Background()
	dir := writeWorkerScripts(t, "", "")
	script := filepath.Join(dir, "run_pipeline.py")
	w := NewPythonWorker(python, script, 5*time.Second)
	w.DBPath = "test.db"
	w.Gate = cold
	if err := w.TriggerAsync(day); err != nil {
		t.Fatal(err)
	}
	waitWorker(t, w)
	if st := w.Status(); st.LastStatus != "blocked" {
		t.Fatalf("unpublished daily bars allowed run: %+v", st)
	}
	// Publish complete daily bars, then run and persist result across a new worker instance.
	if err := cold.PublishSnapshot(ctx, store.Snapshot{
		Dataset: "daily_bars", TradeDate: day, SnapshotID: "db1", Source: "test",
		AvailableAt: time.Now().Format(time.RFC3339Nano), Quality: "complete",
		PayloadJSON: `{"bars":[["000001",10,11,9,10.5,1000,10500]]}`,
	}); err != nil {
		t.Fatal(err)
	}
	counter := filepath.Join(t.TempDir(), "count")
	t.Setenv("COUNTER_FILE", counter)
	runScript := `import os, sys, json
args = sys.argv[1:]
date = args[args.index("--date")+1]
with open(os.environ["COUNTER_FILE"], "a") as f: f.write("x")
print(json.dumps({"trade_date": date, "snapshot_id": os.environ.get("HUB_SNAPSHOT_ID",""), "overall_status": "success", "steps": [{"step": "x", "status": "success", "message": "ok"}]}))
`
	dir = writeWorkerScripts(t, runScript, "")
	w = NewPythonWorker(python, filepath.Join(dir, "run_pipeline.py"), 5*time.Second)
	w.DBPath = "test.db"
	w.Gate = cold
	_ = w.TriggerAsync(day)
	waitWorker(t, w)
	if st := w.Status(); st.LastStatus != "success" || st.LastSnapshotID != "db1" {
		t.Fatalf("expected success on db1, got %+v", st)
	}
	w2 := NewPythonWorker(python, filepath.Join(dir, "run_pipeline.py"), 5*time.Second)
	w2.DBPath = "test.db"
	w2.Gate = cold
	_ = w2.TriggerAsync(day)
	waitWorker(t, w2)
	if st := w2.Status(); st.LastStatus != "success" {
		t.Fatalf("restart did not reuse result: %+v", st)
	}
	if data, _ := os.ReadFile(counter); string(data) != "x" {
		t.Fatal("real store idempotency failed")
	}
}
