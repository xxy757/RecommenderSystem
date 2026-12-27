package api

import (
	"encoding/json"
	"log/slog"
	"net/http"
	"sort"
	"strings"
	"sync"
	"time"

	"github.com/gorilla/websocket"
)

type wsEnvelope struct {
	Channel string `json:"channel"`
	Time    string `json:"time"`
	Data    any    `json:"data"`
}

type wsClientCommand struct {
	Action   string   `json:"action"` // "subscribe" | "unsubscribe"
	Channels []string `json:"channels"`
}

type wsClient struct {
	conn *websocket.Conn
	send chan []byte
	mu   sync.RWMutex
	subs map[string]struct{}
}

func (c *wsClient) isSubscribed(channel string) bool {
	c.mu.RLock()
	defer c.mu.RUnlock()
	if _, ok := c.subs["*"]; ok {
		return true
	}
	_, ok := c.subs[channel]
	return ok
}

func (c *wsClient) updateSubs(action string, channels []string) {
	c.mu.Lock()
	defer c.mu.Unlock()
	for _, ch := range channels {
		if ch == "" {
			continue
		}
		switch action {
		case "subscribe":
			c.subs[ch] = struct{}{}
		case "unsubscribe":
			delete(c.subs, ch)
		}
	}
}

// WSHub manages WebSocket connections with bounded per-client send queues for 2C2G safety.
type WSHub struct {
	mu       sync.RWMutex
	clients  map[*wsClient]struct{}
	upgrader websocket.Upgrader
}

// NewWSHub creates a WebSocket broadcast hub restricted to allowed origins.
func NewWSHub(allowedOrigins []string) *WSHub {
	allowSet := make(map[string]struct{}, len(allowedOrigins))
	for _, o := range allowedOrigins {
		if o != "" && o != "*" {
			allowSet[o] = struct{}{}
		}
	}
	return &WSHub{
		clients: make(map[*wsClient]struct{}),
		upgrader: websocket.Upgrader{
			ReadBufferSize:  4096,
			WriteBufferSize: 16384,
			CheckOrigin: func(r *http.Request) bool {
				origin := r.Header.Get("Origin")
				if origin == "" {
					// Native desktop / CLI WS clients may omit Origin header; auth middleware already verified token.
					return true
				}
				_, ok := allowSet[origin]
				return ok
			},
		},
	}
}

// ClientCount reports the number of active desktop WebSocket connections.
func (h *WSHub) ClientCount() int {
	h.mu.RLock()
	defer h.mu.RUnlock()
	return len(h.clients)
}

// Broadcast serializes payload once and fans it out to subscribed clients without blocking.
func (h *WSHub) Broadcast(channel string, payload any) {
	h.mu.RLock()
	if len(h.clients) == 0 {
		h.mu.RUnlock()
		return
	}
	h.mu.RUnlock()

	msg, err := json.Marshal(wsEnvelope{
		Channel: channel,
		Time:    time.Now().Format(time.RFC3339),
		Data:    payload,
	})
	if err != nil {
		return
	}

	// Hold RLock across the non-blocking channel sends so removeClient (which acquires
	// Lock before closing c.send) can never close a client's channel mid-send.
	h.mu.RLock()
	defer h.mu.RUnlock()
	for c := range h.clients {
		if !c.isSubscribed(channel) {
			continue
		}
		select {
		case c.send <- msg:
		default:
			// Slow consumer: drop frame rather than leaking memory on 2C2G host.
		}
	}
}

// ServeWS upgrades an authenticated HTTP request to a WebSocket stream.
func (h *WSHub) ServeWS(w http.ResponseWriter, r *http.Request) {
	conn, err := h.upgrader.Upgrade(w, r, nil)
	if err != nil {
		slog.Warn("ws upgrade failed", "err", err)
		return
	}

	client := &wsClient{
		conn: conn,
		send: make(chan []byte, 64),
		subs: map[string]struct{}{
			"market_overview": {},
			"sentiment":       {},
			"alerts":          {},
		},
	}

	h.mu.Lock()
	h.clients[client] = struct{}{}
	h.mu.Unlock()

	go h.writePump(client)
	h.readPump(client)
}

func (h *WSHub) removeClient(c *wsClient) {
	h.mu.Lock()
	if _, ok := h.clients[c]; ok {
		delete(h.clients, c)
		close(c.send)
	}
	h.mu.Unlock()
	_ = c.conn.Close()
}

func (h *WSHub) readPump(c *wsClient) {
	defer h.removeClient(c)
	c.conn.SetReadLimit(16 * 1024)
	_ = c.conn.SetReadDeadline(time.Now().Add(90 * time.Second))
	c.conn.SetPongHandler(func(string) error {
		return c.conn.SetReadDeadline(time.Now().Add(90 * time.Second))
	})

	for {
		_, data, err := c.conn.ReadMessage()
		if err != nil {
			return
		}
		var cmd wsClientCommand
		if json.Unmarshal(data, &cmd) == nil && len(cmd.Channels) > 0 {
			c.updateSubs(cmd.Action, cmd.Channels)
		}
	}
}

func (h *WSHub) writePump(c *wsClient) {
	pingTicker := time.NewTicker(30 * time.Second)
	defer func() {
		pingTicker.Stop()
		_ = c.conn.Close()
	}()

	for {
		select {
		case msg, ok := <-c.send:
			_ = c.conn.SetWriteDeadline(time.Now().Add(10 * time.Second))
			if !ok {
				_ = c.conn.WriteMessage(websocket.CloseMessage, nil)
				return
			}
			if err := c.conn.WriteMessage(websocket.TextMessage, msg); err != nil {
				return
			}
		case <-pingTicker.C:
			_ = c.conn.SetWriteDeadline(time.Now().Add(10 * time.Second))
			if err := c.conn.WriteMessage(websocket.PingMessage, nil); err != nil {
				return
			}
		}
	}
}

// Selected returns explicit stock subscriptions only. Wildcards don't schedule work.
func (h *WSHub) Selected() []string {
	h.mu.RLock()
	defer h.mu.RUnlock()
	seen := map[string]bool{}
	var out []string
	for c := range h.clients {
		c.mu.RLock()
		for ch := range c.subs {
			code, ok := strings.CutPrefix(ch, "focus:")
			if ok && len(code) == 6 && !seen[code] {
				seen[code] = true
				out = append(out, code)
			}
		}
		c.mu.RUnlock()
	}
	sort.Strings(out)
	return out
}
