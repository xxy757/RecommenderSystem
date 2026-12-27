package api

import (
	"slices"
	"testing"
)

func TestSelectedStocks(t *testing.T) {
	h := NewWSHub(nil)
	c := &wsClient{subs: map[string]struct{}{}}
	h.clients[c] = struct{}{}
	c.updateSubs("subscribe", []string{"focus:600519", "focus:002005", "focus_updates", "*"})
	if !slices.Equal(h.Selected(), []string{"002005", "600519"}) {
		t.Fatal(h.Selected())
	}
	c.updateSubs("unsubscribe", []string{"focus:002005"})
	if !slices.Equal(h.Selected(), []string{"600519"}) {
		t.Fatal(h.Selected())
	}
}
