package main

import (
	"crypto/subtle"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"mime/multipart"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"
)

const (
	defaultAddr   = "0.0.0.0:9082"
	maxUploadSize = 64 << 20
	getpropPath   = "/system/bin/getprop"
	settingsPath  = "/system/bin/settings"
	cmdPath       = "/system/bin/cmd"
	setpropPath   = "/system/bin/setprop"
	screencapPath = "/system/bin/screencap"
	inputPath     = "/system/bin/input"
	monkeyPath    = "/system/bin/monkey"
	amPath        = "/system/bin/am"
)

var packageNamePattern = regexp.MustCompile(`^[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+$`)

type touchPoint struct {
	x       int
	y       int
	started time.Time
}

type agent struct {
	mu      sync.Mutex
	touches map[int]touchPoint
	token   string
}

func main() {
	token := strings.TrimSpace(os.Getenv("MYT_AGENT_TOKEN"))
	if len(token) < 32 {
		fmt.Fprintln(os.Stderr, "MYT_AGENT_TOKEN must contain at least 32 characters")
		os.Exit(2)
	}
	a := &agent{touches: make(map[int]touchPoint), token: token}
	go configureAfterBoot()
	mux := http.NewServeMux()
	mux.HandleFunc("/", a.handleRoot)
	mux.HandleFunc("/health", a.handleHealth)
	mux.HandleFunc("/capabilities", a.handleCapabilities)
	mux.HandleFunc("/snapshot", a.handleSnapshot)
	mux.HandleFunc("/autoclick", a.handleAutoclick)
	mux.HandleFunc("/clipboard", a.handleUnsupported)
	mux.HandleFunc("/files", a.handleFiles)
	mux.HandleFunc("/upload", a.handleUpload)
	mux.HandleFunc("/download", a.handleDownload)
	mux.HandleFunc("/background", a.handleBackground)
	mux.HandleFunc("/modifydev", a.handleModifyDev)
	for _, path := range []string{"/proxy", "/sms", "/addcontact", "/installapks", "/disablekey"} {
		mux.HandleFunc(path, a.handleUnsupported)
	}

	addr := strings.TrimSpace(os.Getenv("MYT_AGENT_ADDR"))
	if addr == "" {
		addr = defaultAddr
	}
	server := &http.Server{Addr: addr, Handler: a.requireToken(mux), ReadHeaderTimeout: 10 * time.Second}
	fmt.Printf("myt data-only agent listening on %s\n", addr)
	if err := server.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		fmt.Fprintf(os.Stderr, "agent failed: %v\n", err)
		os.Exit(1)
	}
}

func configureAfterBoot() {
	deadline := time.Now().Add(180 * time.Second)
	for time.Now().Before(deadline) {
		if strings.TrimSpace(commandOutput(3*time.Second, getpropPath, "sys.boot_completed")) == "1" {
			break
		}
		time.Sleep(2 * time.Second)
	}
	if strings.TrimSpace(commandOutput(3*time.Second, getpropPath, "sys.boot_completed")) != "1" {
		fmt.Fprintln(os.Stderr, "post-boot configuration skipped: boot timeout")
		return
	}

	// Create only standard user-visible directories. Do not seed media, contacts,
	// calls, SMS, accounts, permissions, or app-use history.
	for _, path := range []string{
		"/sdcard/Alarms", "/sdcard/Android/data", "/sdcard/Android/media",
		"/sdcard/DCIM/Camera", "/sdcard/Documents", "/sdcard/Download",
		"/sdcard/Movies", "/sdcard/Music", "/sdcard/Notifications",
		"/sdcard/Pictures", "/sdcard/Podcasts", "/sdcard/Ringtones",
	} {
		_ = os.MkdirAll(path, 0o775)
	}

	settings := [][]string{
		{"put", "global", "auto_time", "1"},
		{"put", "global", "auto_time_zone", "1"},
		{"put", "global", "ntp_server", "ntp.aliyun.com"},
		{"put", "global", "private_dns_mode", "off"},
		{"put", "global", "captive_portal_mode", "1"},
		{"put", "global", "captive_portal_use_https", "1"},
		{"put", "global", "captive_portal_http_url", "http://connect.rom.miui.com/generate_204"},
		{"put", "global", "captive_portal_https_url", "https://connect.rom.miui.com/generate_204"},
	}
	for _, args := range settings {
		if err := runCommand(5*time.Second, settingsPath, args...); err != nil {
			fmt.Fprintf(os.Stderr, "settings %s failed: %v\n", strings.Join(args, " "), err)
		}
	}
	deviceConfig := [][]string{
		{"put", "connectivity", "captive_portal_http_url", "http://connect.rom.miui.com/generate_204"},
		{"put", "connectivity", "captive_portal_http_urls", "http://connect.rom.miui.com/generate_204"},
		{"put", "connectivity", "captive_portal_https_url", "https://connect.rom.miui.com/generate_204"},
		{"put", "connectivity", "captive_portal_https_urls", "https://connect.rom.miui.com/generate_204"},
		{"put", "connectivity", "default_captive_portal_https_url", "https://connect.rom.miui.com/generate_204"},
		{"put", "connectivity", "default_captive_portal_https_urls", "https://connect.rom.miui.com/generate_204"},
		{"put", "connectivity", "captive_portal_fallback_url", "http://connectivitycheck.platform.hicloud.com/generate_204"},
		{"put", "connectivity", "captive_portal_fallback_urls", "http://connectivitycheck.platform.hicloud.com/generate_204"},
	}
	for _, args := range deviceConfig {
		if err := runCommand(5*time.Second, cmdPath, append([]string{"device_config"}, args...)...); err != nil {
			fmt.Fprintf(os.Stderr, "device_config %s failed: %v\n", strings.Join(args, " "), err)
		}
	}
	if err := runCommand(5*time.Second, setpropPath, "persist.sys.timezone", "Asia/Shanghai"); err != nil {
		fmt.Fprintf(os.Stderr, "timezone configuration failed: %v\n", err)
	}
	fmt.Println("post-boot profile applied: standard storage/time/network validation; Ethernet data-only/no-RIL retained")
}

func (a *agent) requireToken(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		provided := strings.TrimSpace(strings.TrimPrefix(r.Header.Get("Authorization"), "Bearer "))
		if len(provided) != len(a.token) || subtle.ConstantTimeCompare([]byte(provided), []byte(a.token)) != 1 {
			writeJSON(w, http.StatusUnauthorized, map[string]any{
				"code": 401, "msg": "unauthorized", "message": "unauthorized", "data": nil,
			})
			return
		}
		next.ServeHTTP(w, r)
	})
}

func (a *agent) handleRoot(w http.ResponseWriter, r *http.Request) {
	if r.URL.Path != "/" {
		http.NotFound(w, r)
		return
	}
	writeOK(w, map[string]any{
		"service": "moyunteng-a14-dataonly-agent",
		"version": "0.1.0",
		"profile": "compatibility-probe/data-only/no-ril",
	})
}

func (a *agent) handleHealth(w http.ResponseWriter, _ *http.Request) {
	bootCompleted := strings.TrimSpace(commandOutput(3*time.Second, getpropPath, "sys.boot_completed")) == "1"
	writeOK(w, map[string]any{
		"ready":           bootCompleted,
		"boot_completed":  bootCompleted,
		"android":         strings.TrimSpace(commandOutput(3*time.Second, getpropPath, "ro.build.version.release")),
		"sdk":             strings.TrimSpace(commandOutput(3*time.Second, getpropPath, "ro.build.version.sdk")),
		"network_profile": "ethernet-data-only",
		"ril":             false,
		"now":             time.Now().Format(time.RFC3339),
	})
}

func (a *agent) handleCapabilities(w http.ResponseWriter, _ *http.Request) {
	writeOK(w, map[string]any{
		"supported": map[string]bool{
			"health": true, "snapshot": true, "input": true, "clipboard": false,
			"files": true, "upload": true, "download": true, "app_start_stop": true,
			"shell": false,
		},
		"unsupported": []string{
			"ril", "sim", "telephony", "sms", "contacts", "gnss", "location_injection",
			"device_identity_mutation", "fingerprint_mutation", "proxy", "clipboard", "camera_stream", "video_stream",
		},
		"network_transport": "ethernet",
		"build_class":       "compatibility-probe",
	})
}

func (a *agent) handleSnapshot(w http.ResponseWriter, _ *http.Request) {
	path := filepath.Join("/data/local/tmp", fmt.Sprintf("myt-dataonly-snapshot-%d.png", time.Now().UnixNano()))
	defer os.Remove(path)
	if err := runCommand(15*time.Second, screencapPath, "-p", path); err != nil {
		writeFailure(w, http.StatusInternalServerError, "snapshot_failed", err.Error())
		return
	}
	data, err := os.ReadFile(path)
	if err != nil || len(data) < 8 {
		writeFailure(w, http.StatusInternalServerError, "snapshot_read_failed", fmt.Sprint(err))
		return
	}
	w.Header().Set("Content-Type", "image/png")
	w.Header().Set("Content-Length", strconv.Itoa(len(data)))
	_, _ = w.Write(data)
}

func (a *agent) handleAutoclick(w http.ResponseWriter, r *http.Request) {
	q := r.URL.Query()
	action := strings.ToLower(strings.TrimSpace(q.Get("action")))
	x, _ := strconv.Atoi(q.Get("x"))
	y, _ := strconv.Atoi(q.Get("y"))
	id, _ := strconv.Atoi(q.Get("id"))
	code, _ := strconv.Atoi(q.Get("code"))
	duration, _ := strconv.Atoi(q.Get("duration"))
	if duration <= 0 {
		duration = 300
	}

	var err error
	switch action {
	case "tap":
		err = runCommand(5*time.Second, inputPath, "tap", strconv.Itoa(x), strconv.Itoa(y))
	case "keypress":
		err = runCommand(5*time.Second, inputPath, "keyevent", strconv.Itoa(code))
	case "swipe":
		x2, _ := strconv.Atoi(q.Get("x2"))
		y2, _ := strconv.Atoi(q.Get("y2"))
		err = runCommand(8*time.Second, inputPath, "swipe", strconv.Itoa(x), strconv.Itoa(y), strconv.Itoa(x2), strconv.Itoa(y2), strconv.Itoa(duration))
	case "touchdown":
		a.mu.Lock()
		a.touches[id] = touchPoint{x: x, y: y, started: time.Now()}
		a.mu.Unlock()
	case "touchmove":
		// The stock Android input CLI cannot inject an open gesture. Keep the latest
		// point and commit the real swipe on touchup.
		a.mu.Lock()
		if start, ok := a.touches[id]; ok {
			a.touches[id] = start
		}
		a.mu.Unlock()
	case "touchup":
		a.mu.Lock()
		start, ok := a.touches[id]
		delete(a.touches, id)
		a.mu.Unlock()
		if !ok {
			err = errors.New("touchup without touchdown")
			break
		}
		d := int(time.Since(start.started).Milliseconds())
		if d < 16 {
			d = 16
		} else if d > 1500 {
			d = 1500
		}
		err = runCommand(8*time.Second, inputPath, "swipe", strconv.Itoa(start.x), strconv.Itoa(start.y), strconv.Itoa(x), strconv.Itoa(y), strconv.Itoa(d))
	default:
		err = fmt.Errorf("unsupported input action %q", action)
	}
	if err != nil {
		writeFailure(w, http.StatusBadRequest, "input_failed", err.Error())
		return
	}
	writeOK(w, map[string]any{"action": action, "x": x, "y": y, "id": id})
}

func (a *agent) handleFiles(w http.ResponseWriter, r *http.Request) {
	path := firstNonEmpty(r.URL.Query().Get("list"), r.URL.Query().Get("path"), "/data/local/tmp")
	path, err := allowedPath(path)
	if err != nil {
		writeFailure(w, http.StatusForbidden, "path_not_allowed", err.Error())
		return
	}
	entries, err := os.ReadDir(path)
	if err != nil {
		writeFailure(w, http.StatusNotFound, "list_failed", err.Error())
		return
	}
	items := make([]map[string]any, 0, len(entries))
	for _, entry := range entries {
		item := map[string]any{"name": entry.Name(), "path": filepath.Join(path, entry.Name()), "isDir": entry.IsDir()}
		if info, infoErr := entry.Info(); infoErr == nil {
			item["size"] = info.Size()
			item["mtime"] = info.ModTime().Format(time.RFC3339)
		}
		items = append(items, item)
	}
	writeOK(w, map[string]any{"list": items, "items": items, "count": len(items)})
}

func (a *agent) handleUpload(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		writeFailure(w, http.StatusMethodNotAllowed, "method_not_allowed", "POST required")
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxUploadSize)
	if err := r.ParseMultipartForm(maxUploadSize); err != nil {
		writeFailure(w, http.StatusBadRequest, "parse_upload_failed", err.Error())
		return
	}
	remotePath, err := allowedPath(firstNonEmpty(r.FormValue("path"), r.FormValue("remote_path")))
	if err != nil {
		writeFailure(w, http.StatusForbidden, "path_not_allowed", err.Error())
		return
	}
	src, header, err := firstMultipartFile(r.MultipartForm)
	if err != nil {
		writeFailure(w, http.StatusBadRequest, "missing_file", err.Error())
		return
	}
	defer src.Close()
	if err := os.MkdirAll(filepath.Dir(remotePath), 0o755); err != nil {
		writeFailure(w, http.StatusInternalServerError, "mkdir_failed", err.Error())
		return
	}
	dst, err := os.OpenFile(remotePath, os.O_CREATE|os.O_TRUNC|os.O_WRONLY, 0o644)
	if err != nil {
		writeFailure(w, http.StatusInternalServerError, "open_failed", err.Error())
		return
	}
	written, copyErr := io.Copy(dst, src)
	closeErr := dst.Close()
	if copyErr != nil || closeErr != nil {
		writeFailure(w, http.StatusInternalServerError, "copy_failed", firstNonEmpty(errorText(copyErr), errorText(closeErr)))
		return
	}
	writeOK(w, map[string]any{"path": remotePath, "filename": header.Filename, "size": written})
}

func (a *agent) handleDownload(w http.ResponseWriter, r *http.Request) {
	path, err := allowedPath(r.URL.Query().Get("path"))
	if err != nil {
		writeFailure(w, http.StatusForbidden, "path_not_allowed", err.Error())
		return
	}
	file, err := os.Open(path)
	if err != nil {
		writeFailure(w, http.StatusNotFound, "open_failed", err.Error())
		return
	}
	defer file.Close()
	if stat, statErr := file.Stat(); statErr == nil {
		w.Header().Set("Content-Length", strconv.FormatInt(stat.Size(), 10))
	}
	w.Header().Set("Content-Type", "application/octet-stream")
	_, _ = io.Copy(w, file)
}

func (a *agent) handleBackground(w http.ResponseWriter, r *http.Request) {
	pkg := strings.TrimSpace(r.URL.Query().Get("package"))
	if !packageNamePattern.MatchString(pkg) {
		writeFailure(w, http.StatusBadRequest, "invalid_package", "a valid package is required")
		return
	}
	cmd := strings.ToLower(strings.TrimSpace(r.URL.Query().Get("cmd")))
	var err error
	switch cmd {
	case "1", "start":
		err = runCommand(12*time.Second, monkeyPath, "-p", pkg, "1")
	case "2", "3", "stop":
		err = runCommand(8*time.Second, amPath, "force-stop", pkg)
	default:
		err = fmt.Errorf("unsupported background cmd %q", cmd)
	}
	if err != nil {
		writeFailure(w, http.StatusBadRequest, "background_failed", err.Error())
		return
	}
	writeOK(w, map[string]any{"cmd": cmd, "package": pkg})
}

func (a *agent) handleModifyDev(w http.ResponseWriter, r *http.Request) {
	writeUnsupported(w, "shell, device identity, fingerprint, radio and location mutation are not supported by the data-only build")
}

func (a *agent) handleUnsupported(w http.ResponseWriter, r *http.Request) {
	writeUnsupported(w, strings.TrimPrefix(r.URL.Path, "/")+" is not supported by the data-only build")
}

func writeOK(w http.ResponseWriter, data any) {
	writeJSON(w, http.StatusOK, map[string]any{"code": 200, "msg": "ok", "message": "ok", "data": data})
}

func writeUnsupported(w http.ResponseWriter, message string) {
	writeJSON(w, http.StatusOK, map[string]any{
		"code": 202, "msg": "not supported", "message": "not supported",
		"error": message, "reason": message, "data": nil,
	})
}

func writeFailure(w http.ResponseWriter, status int, reason, message string) {
	writeJSON(w, status, map[string]any{"code": 500, "msg": message, "message": message, "error": reason, "data": nil})
}

func writeJSON(w http.ResponseWriter, status int, payload any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}

func allowedPath(value string) (string, error) {
	value = strings.TrimSpace(value)
	if value == "" || !filepath.IsAbs(value) {
		return "", errors.New("an absolute path is required")
	}
	clean := filepath.Clean(value)
	root := "/data/local/tmp"
	if clean != root && !strings.HasPrefix(clean, root+string(os.PathSeparator)) {
		return "", fmt.Errorf("path must be under %s: %s", root, clean)
	}
	current := root
	relative, _ := filepath.Rel(root, clean)
	for _, part := range strings.Split(relative, string(os.PathSeparator)) {
		if part == "." || part == "" {
			continue
		}
		current = filepath.Join(current, part)
		info, err := os.Lstat(current)
		if os.IsNotExist(err) {
			break
		}
		if err != nil {
			return "", err
		}
		if info.Mode()&os.ModeSymlink != 0 {
			return "", fmt.Errorf("symbolic links are not allowed: %s", current)
		}
	}
	return clean, nil
}

func firstMultipartFile(form *multipart.Form) (multipart.File, *multipart.FileHeader, error) {
	for _, headers := range form.File {
		if len(headers) == 0 {
			continue
		}
		file, err := headers[0].Open()
		if err != nil {
			return nil, nil, err
		}
		return file, headers[0], nil
	}
	return nil, nil, errors.New("multipart file is required")
}

func runCommand(timeout time.Duration, name string, args ...string) error {
	cmd := exec.Command(name, args...)
	if err := cmd.Start(); err != nil {
		return err
	}
	done := make(chan error, 1)
	go func() { done <- cmd.Wait() }()
	select {
	case err := <-done:
		return err
	case <-time.After(timeout):
		_ = cmd.Process.Kill()
		return errors.New("command timed out")
	}
}

func commandOutput(timeout time.Duration, name string, args ...string) string {
	cmd := exec.Command(name, args...)
	var output strings.Builder
	cmd.Stdout = &output
	cmd.Stderr = &output
	if err := cmd.Start(); err != nil {
		return ""
	}
	done := make(chan struct{})
	go func() { _ = cmd.Wait(); close(done) }()
	select {
	case <-done:
		return output.String()
	case <-time.After(timeout):
		_ = cmd.Process.Kill()
		return output.String()
	}
}

func firstNonEmpty(values ...string) string {
	for _, value := range values {
		if strings.TrimSpace(value) != "" {
			return value
		}
	}
	return ""
}

func errorText(err error) string {
	if err == nil {
		return ""
	}
	return err.Error()
}
