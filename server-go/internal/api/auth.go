package api

import (
	"crypto/subtle"
	"net"
	"net/http"
	"strings"
)

// AuthMiddleware enforces Bearer Token auth on all routes except GET /health.
// Supports `Authorization: Bearer <token>` or `?token=<token>` (for WebSocket clients).
// If expectedToken is empty, only loopback requests are allowed (fail-closed for remote VPS).
func AuthMiddleware(expectedToken string, next http.Handler) http.Handler {
	expectedToken = strings.TrimSpace(expectedToken)
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/health" && r.Method == http.MethodGet {
			next.ServeHTTP(w, r)
			return
		}
		if r.Method == http.MethodOptions {
			next.ServeHTTP(w, r)
			return
		}

		if expectedToken == "" {
			if !isLoopback(r.RemoteAddr) {
				writeJSONError(w, http.StatusForbidden, "HUB_API_TOKEN must be configured for non-loopback access")
				return
			}
			next.ServeHTTP(w, r)
			return
		}

		provided := extractToken(r)
		if len(provided) == 0 || subtle.ConstantTimeCompare([]byte(provided), []byte(expectedToken)) != 1 {
			w.Header().Set("WWW-Authenticate", `Bearer realm="StockAdvisorHub"`)
			writeJSONError(w, http.StatusUnauthorized, "unauthorized: missing or invalid bearer token")
			return
		}
		next.ServeHTTP(w, r)
	})
}

// CORSMiddleware applies a strict allowlist (never wildcard "*") per SEC-6.
func CORSMiddleware(allowedOrigins []string, next http.Handler) http.Handler {
	allowSet := make(map[string]struct{}, len(allowedOrigins))
	for _, o := range allowedOrigins {
		if o != "" && o != "*" {
			allowSet[o] = struct{}{}
		}
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		origin := r.Header.Get("Origin")
		if origin != "" {
			if _, ok := allowSet[origin]; ok {
				w.Header().Set("Access-Control-Allow-Origin", origin)
				w.Header().Set("Vary", "Origin")
				w.Header().Set("Access-Control-Allow-Headers", "Authorization, Content-Type")
				w.Header().Set("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
			}
		}
		if r.Method == http.MethodOptions {
			w.WriteHeader(http.StatusNoContent)
			return
		}
		next.ServeHTTP(w, r)
	})
}

func extractToken(r *http.Request) string {
	auth := strings.TrimSpace(r.Header.Get("Authorization"))
	if strings.HasPrefix(strings.ToLower(auth), "bearer ") {
		return strings.TrimSpace(auth[7:])
	}
	if q := strings.TrimSpace(r.URL.Query().Get("token")); q != "" {
		return q
	}
	return ""
}

func isLoopback(remoteAddr string) bool {
	host, _, err := net.SplitHostPort(remoteAddr)
	if err != nil {
		host = remoteAddr
	}
	ip := net.ParseIP(strings.Trim(host, "[]"))
	if ip == nil {
		return host == "localhost"
	}
	return ip.IsLoopback()
}
