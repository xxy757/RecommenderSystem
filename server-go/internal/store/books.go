package store

import (
	"compress/gzip"
	"encoding/json"
	"os"
	"path/filepath"

	"github.com/stockadvisor/server-go/internal/model"
)

// Each batch is a self-contained gzip member so an ordinary shutdown needs no final flush.
func (s *ColdStore) AppendBooks(day string, quotes []model.StockQuote) error {
	if len(quotes) == 0 || s.archiveDir == "" {
		return nil
	}
	s.bookMu.Lock()
	defer s.bookMu.Unlock()
	dir := filepath.Join(s.archiveDir, day)
	if err := os.MkdirAll(dir, 0755); err != nil {
		return err
	}
	f, err := os.OpenFile(filepath.Join(dir, "books.jsonl.gz"), os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0644)
	if err != nil {
		return err
	}
	defer f.Close()
	w, _ := gzip.NewWriterLevel(f, gzip.BestSpeed)
	enc := json.NewEncoder(w)
	for _, q := range quotes {
		if err := enc.Encode(q); err != nil {
			w.Close()
			return err
		}
	}
	return w.Close()
}
