package main

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestRequireToken(t *testing.T) {
	a := &agent{token: strings.Repeat("a", 32)}
	handler := a.requireToken(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusNoContent)
	}))

	unauthorized := httptest.NewRecorder()
	handler.ServeHTTP(unauthorized, httptest.NewRequest(http.MethodGet, "/health", nil))
	if unauthorized.Code != http.StatusUnauthorized {
		t.Fatalf("unauthorized status=%d, want %d", unauthorized.Code, http.StatusUnauthorized)
	}

	authorizedRequest := httptest.NewRequest(http.MethodGet, "/health", nil)
	authorizedRequest.Header.Set("Authorization", "Bearer "+strings.Repeat("a", 32))
	authorized := httptest.NewRecorder()
	handler.ServeHTTP(authorized, authorizedRequest)
	if authorized.Code != http.StatusNoContent {
		t.Fatalf("authorized status=%d, want %d", authorized.Code, http.StatusNoContent)
	}
}

func TestAllowedPath(t *testing.T) {
	tests := []struct {
		path string
		ok   bool
	}{
		{"/sdcard/Download/a.txt", false},
		{"/storage/emulated/0/DCIM/a.jpg", false},
		{"/data/local/tmp/probe.txt", true},
		{"/sdcard/../data/system/users/0/settings_global.xml", false},
		{"/data/local/tmp/../../system/build.prop", false},
		{"relative.txt", false},
	}
	for _, test := range tests {
		_, err := allowedPath(test.path)
		if (err == nil) != test.ok {
			t.Fatalf("allowedPath(%q) err=%v, want ok=%v", test.path, err, test.ok)
		}
	}
}

func TestUnsupportedIsTruthfulV3Response(t *testing.T) {
	recorder := httptest.NewRecorder()
	writeUnsupported(recorder, "sms is not supported")
	if recorder.Code != 200 {
		t.Fatalf("HTTP status=%d, want 200 for V3 JSON compatibility", recorder.Code)
	}
	body := recorder.Body.String()
	if !strings.Contains(body, `"code":202`) || !strings.Contains(body, "not supported") {
		t.Fatalf("unexpected body: %s", body)
	}
}

func TestPackageNameValidation(t *testing.T) {
	if !packageNamePattern.MatchString("com.android.settings") {
		t.Fatal("valid package rejected")
	}
	for _, value := range []string{"", "settings", "com.android.settings;id", "../settings"} {
		if packageNamePattern.MatchString(value) {
			t.Fatalf("invalid package accepted: %q", value)
		}
	}
}
