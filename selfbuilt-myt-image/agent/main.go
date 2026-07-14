package main

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"mime/multipart"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
	"unsafe"
)

const (
	defaultAddr   = "0.0.0.0:9082"
	defaultState  = "/data/local/tmp/myt-agent-state"
	maxUploadSize = 512 << 20
	proxyPort     = 19082
	xhsPackage    = "com.xingin.xhs"
	solIP         = 0
	soOriginalDst = 80
)

type appState struct {
	mu           sync.Mutex
	clipboard    string
	proxy        proxyState
	proxyRuntime *transparentProxyRuntime
	sms          []smsMessage
	contacts     []contactRecord
	statePath    string
}

type proxyState struct {
	Status     int    `json:"status"`
	IP         string `json:"ip,omitempty"`
	Port       int    `json:"port,omitempty"`
	User       string `json:"usr,omitempty"`
	Password   string `json:"pwd,omitempty"`
	Type       int    `json:"type,omitempty"`
	Updated    string `json:"updated_at,omitempty"`
	Runtime    string `json:"runtime,omitempty"`
	ResolvedIP string `json:"resolved_ip,omitempty"`
	Error      string `json:"error,omitempty"`
}

type transparentProxyRuntime struct {
	cancel context.CancelFunc
	done   chan struct{}
}

type smsMessage struct {
	ID             string `json:"id"`
	Address        string `json:"address"`
	Body           string `json:"body"`
	ScAddress      string `json:"scaddress,omitempty"`
	Date           int64  `json:"date"`
	Type           int    `json:"type"`
	Read           int    `json:"read"`
	Seen           int    `json:"seen"`
	SystemInserted bool   `json:"system_inserted"`
	SystemError    string `json:"system_error,omitempty"`
}

type contactRecord struct {
	ID          string `json:"id"`
	Name        string `json:"name"`
	Phone       string `json:"phone"`
	SystemAdded bool   `json:"system_added"`
	SystemError string `json:"system_error,omitempty"`
}

func main() {
	addr := getenv("MYT_AGENT_ADDR", defaultAddr)
	stateDir := getenv("MYT_AGENT_STATE_DIR", defaultState)
	_ = os.MkdirAll(stateDir, 0o755)

	state := &appState{statePath: filepath.Join(stateDir, "state.json")}
	state.load(state.statePath)
	state.restoreProxyRuntime()

	mux := http.NewServeMux()
	mux.HandleFunc("/", state.handleRoot)
	mux.HandleFunc("/health", state.handleHealth)
	mux.HandleFunc("/clipboard", state.handleClipboard)
	mux.HandleFunc("/proxy", state.handleProxy)
	mux.HandleFunc("/snapshot", state.handleSnapshot)
	mux.HandleFunc("/modifydev", state.handleModifyDev)
	mux.HandleFunc("/background", state.handleBackground)
	mux.HandleFunc("/upload", state.handleUpload)
	mux.HandleFunc("/download", state.handleDownload)
	mux.HandleFunc("/files", state.handleFiles)
	mux.HandleFunc("/autoclick", state.handleAutoclick)
	mux.HandleFunc("/sms", state.handleSMS)
	mux.HandleFunc("/addcontact", state.handleAddContact)

	server := &http.Server{
		Addr:              addr,
		Handler:           logMiddleware(mux),
		ReadHeaderTimeout: 10 * time.Second,
	}

	fmt.Printf("myt selfbuilt agent listening on %s\n", addr)
	if err := server.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		fmt.Fprintf(os.Stderr, "agent failed: %v\n", err)
		os.Exit(1)
	}
}

func getenv(key string, fallback string) string {
	value := strings.TrimSpace(os.Getenv(key))
	if value == "" {
		return fallback
	}
	return value
}

func logMiddleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		start := time.Now()
		next.ServeHTTP(w, r)
		fmt.Printf("%s %s %s %s\n", time.Now().Format(time.RFC3339), r.Method, r.URL.String(), time.Since(start).Round(time.Millisecond))
	})
}

func (s *appState) handleRoot(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, ok(map[string]any{
		"service": "moyunteng-selfbuilt-agent",
		"version": "0.1.0",
	}))
}

func (s *appState) handleHealth(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, ok(map[string]any{
		"ready": true,
		"now":   time.Now().Format(time.RFC3339),
	}))
}

func (s *appState) handleOK(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, ok(map[string]any{}))
}

func (s *appState) handleClipboard(w http.ResponseWriter, r *http.Request) {
	cmd := r.URL.Query().Get("cmd")
	if cmd == "2" || r.Method == http.MethodPost {
		text := r.URL.Query().Get("text")
		if text == "" {
			text = r.URL.Query().Get("content")
		}
		if r.Method == http.MethodPost && text == "" {
			var payload map[string]any
			_ = json.NewDecoder(r.Body).Decode(&payload)
			text = fmt.Sprint(payload["text"])
			if text == "<nil>" {
				text = fmt.Sprint(payload["content"])
			}
			if text == "<nil>" {
				text = ""
			}
		}
		s.mu.Lock()
		s.clipboard = text
		s.saveLocked()
		s.mu.Unlock()
		_ = runShellNoFail("cmd clipboard set " + shellQuote(text))
		writeJSON(w, ok(map[string]any{"text": text, "content": text}))
		return
	}

	text := strings.TrimSpace(runShellOutput("cmd clipboard get"))
	if text == "" {
		s.mu.Lock()
		text = s.clipboard
		s.mu.Unlock()
	}
	writeJSON(w, ok(map[string]any{"text": text, "content": text}))
}

func (s *appState) handleProxy(w http.ResponseWriter, r *http.Request) {
	cmd := r.URL.Query().Get("cmd")
	switch cmd {
	case "2":
		port, _ := strconv.Atoi(r.URL.Query().Get("port"))
		proxyType, _ := strconv.Atoi(r.URL.Query().Get("type"))
		if proxyType == 0 {
			proxyType = 2
		}
		s.mu.Lock()
		s.proxy = proxyState{
			Status:   1,
			IP:       r.URL.Query().Get("ip"),
			Port:     port,
			User:     r.URL.Query().Get("usr"),
			Password: r.URL.Query().Get("pwd"),
			Type:     proxyType,
			Updated:  time.Now().Format(time.RFC3339),
		}
		proxy := s.proxy
		proxy, err := s.startTransparentProxyLocked(proxy)
		if err != nil {
			proxy.Status = 0
			proxy.Runtime = "failed"
			proxy.Error = err.Error()
			s.proxy = proxy
		} else {
			proxy.Runtime = "transparent"
			proxy.Error = ""
			s.proxy = proxy
		}
		s.saveLocked()
		s.mu.Unlock()
		writeJSON(w, ok(proxy))
	case "3":
		s.mu.Lock()
		s.stopTransparentProxyLocked()
		s.proxy = proxyState{Status: 0, Updated: time.Now().Format(time.RFC3339)}
		proxy := s.proxy
		s.saveLocked()
		s.mu.Unlock()
		writeJSON(w, ok(proxy))
	case "4":
		writeJSON(w, ok(map[string]any{"domain_filter": "accepted"}))
	default:
		s.mu.Lock()
		proxy := s.proxy
		if proxy.Status == 1 && s.proxyRuntime != nil {
			proxy.Runtime = "transparent"
		}
		s.mu.Unlock()
		writeJSON(w, ok(proxy))
	}
}

func (s *appState) startTransparentProxyLocked(proxy proxyState) (proxyState, error) {
	if proxy.Type != 2 {
		return proxy, fmt.Errorf("only socks5 proxy type is supported by transparent runtime")
	}
	if strings.TrimSpace(proxy.IP) == "" || proxy.Port <= 0 {
		return proxy, fmt.Errorf("missing socks5 host or port")
	}
	s.stopTransparentProxyLocked()

	resolvedIP, err := resolveProxyHost(context.Background(), proxy.IP)
	if err != nil {
		return proxy, err
	}
	proxy.ResolvedIP = resolvedIP

	uid, err := packageUID(xhsPackage)
	if err != nil {
		return proxy, err
	}
	listener, err := net.Listen("tcp4", fmt.Sprintf("127.0.0.1:%d", proxyPort))
	if err != nil {
		return proxy, err
	}
	if err := addProxyRules(uid); err != nil {
		_ = listener.Close()
		_ = removeProxyRules(uid)
		return proxy, err
	}

	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan struct{})
	s.proxyRuntime = &transparentProxyRuntime{cancel: cancel, done: done}
	go func() {
		defer close(done)
		err := runTransparentProxy(ctx, listener, proxy)
		if err != nil && !errors.Is(err, context.Canceled) {
			fmt.Fprintf(os.Stderr, "transparent proxy stopped: %v\n", err)
		}
	}()
	return proxy, nil
}

func (s *appState) stopTransparentProxyLocked() {
	if s.proxyRuntime != nil {
		s.proxyRuntime.cancel()
		select {
		case <-s.proxyRuntime.done:
		case <-time.After(2 * time.Second):
		}
		s.proxyRuntime = nil
	}
	if uid, err := packageUID(xhsPackage); err == nil {
		_ = removeProxyRules(uid)
	}
}

func packageUID(pkg string) (int, error) {
	out := runShellOutput("cmd package list packages -U " + shellQuote(pkg))
	for _, field := range strings.Fields(out) {
		if strings.HasPrefix(field, "uid:") {
			uid, err := strconv.Atoi(strings.TrimPrefix(field, "uid:"))
			if err == nil {
				return uid, nil
			}
		}
	}
	return 0, fmt.Errorf("package uid not found for %s", pkg)
}

func addProxyRules(uid int) error {
	_ = removeProxyRules(uid)
	rules := [][]string{
		{"-t", "nat", "-A", "OUTPUT", "-p", "tcp", "-m", "owner", "--uid-owner", strconv.Itoa(uid), "-d", "127.0.0.0/8", "-j", "RETURN"},
		{"-t", "nat", "-A", "OUTPUT", "-p", "tcp", "-m", "owner", "--uid-owner", strconv.Itoa(uid), "-j", "REDIRECT", "--to-ports", strconv.Itoa(proxyPort)},
		{"-A", "OUTPUT", "-p", "udp", "-m", "owner", "--uid-owner", strconv.Itoa(uid), "-j", "DROP"},
	}
	for _, args := range rules {
		if err := runCommand(5*time.Second, "iptables", args...); err != nil {
			return fmt.Errorf("add iptables rule %v: %w", args, err)
		}
	}
	return nil
}

func removeProxyRules(uid int) error {
	rules := [][]string{
		{"-t", "nat", "-D", "OUTPUT", "-p", "tcp", "-m", "owner", "--uid-owner", strconv.Itoa(uid), "-d", "127.0.0.0/8", "-j", "RETURN"},
		{"-t", "nat", "-D", "OUTPUT", "-p", "tcp", "-m", "owner", "--uid-owner", strconv.Itoa(uid), "-j", "REDIRECT", "--to-ports", strconv.Itoa(proxyPort)},
		{"-D", "OUTPUT", "-p", "udp", "-m", "owner", "--uid-owner", strconv.Itoa(uid), "-j", "DROP"},
	}
	for _, args := range rules {
		for {
			err := runCommand(5*time.Second, "iptables", args...)
			if err != nil {
				break
			}
		}
	}
	return nil
}

func resolveProxyHost(ctx context.Context, host string) (string, error) {
	host = strings.TrimSpace(host)
	if ip := net.ParseIP(host); ip != nil {
		if v4 := ip.To4(); v4 != nil {
			return v4.String(), nil
		}
		return "", fmt.Errorf("proxy host must resolve to IPv4: %s", host)
	}

	servers := []string{"223.5.5.5:53", "119.29.29.29:53", "8.8.8.8:53"}
	var lastErr error
	for _, server := range servers {
		server := server
		resolver := &net.Resolver{
			PreferGo: true,
			Dial: func(ctx context.Context, network string, address string) (net.Conn, error) {
				dialer := net.Dialer{Timeout: 5 * time.Second}
				return dialer.DialContext(ctx, "udp", server)
			},
		}
		lookupCtx, cancel := context.WithTimeout(ctx, 6*time.Second)
		ips, err := resolver.LookupIPAddr(lookupCtx, host)
		cancel()
		if err != nil {
			lastErr = err
			continue
		}
		for _, candidate := range ips {
			if v4 := candidate.IP.To4(); v4 != nil {
				return v4.String(), nil
			}
		}
	}
	if lastErr != nil {
		return "", fmt.Errorf("resolve proxy host %s failed: %w", host, lastErr)
	}
	return "", fmt.Errorf("resolve proxy host %s returned no IPv4 address", host)
}

func runTransparentProxy(ctx context.Context, listener net.Listener, proxy proxyState) error {
	defer listener.Close()

	go func() {
		<-ctx.Done()
		_ = listener.Close()
	}()

	var tempDelay time.Duration
	for {
		conn, err := listener.Accept()
		if err != nil {
			if ctx.Err() != nil {
				return ctx.Err()
			}
			if ne, ok := err.(net.Error); ok && ne.Temporary() {
				if tempDelay == 0 {
					tempDelay = 5 * time.Millisecond
				} else {
					tempDelay *= 2
				}
				if maxDelay := time.Second; tempDelay > maxDelay {
					tempDelay = maxDelay
				}
				time.Sleep(tempDelay)
				continue
			}
			return err
		}
		tempDelay = 0
		go handleTransparentConn(ctx, conn, proxy)
	}
}

func handleTransparentConn(ctx context.Context, client net.Conn, proxy proxyState) {
	defer client.Close()

	dst, err := originalDestination(client)
	if err != nil {
		fmt.Fprintf(os.Stderr, "original destination failed: %v\n", err)
		return
	}
	upstream, err := connectSOCKS5(ctx, proxy, dst)
	if err != nil {
		fmt.Fprintf(os.Stderr, "socks5 connect %s failed: %v\n", dst, err)
		return
	}
	defer upstream.Close()

	errc := make(chan error, 2)
	go proxyCopy(errc, upstream, client)
	go proxyCopy(errc, client, upstream)
	<-errc
}

func proxyCopy(errc chan<- error, dst net.Conn, src net.Conn) {
	_, err := io.Copy(dst, src)
	if tcp, ok := dst.(*net.TCPConn); ok {
		_ = tcp.CloseWrite()
	}
	errc <- err
}

func originalDestination(conn net.Conn) (string, error) {
	tcpConn, ok := conn.(*net.TCPConn)
	if !ok {
		return "", errors.New("connection is not TCP")
	}
	rawConn, err := tcpConn.SyscallConn()
	if err != nil {
		return "", err
	}

	var raw syscall.RawSockaddrInet4
	var sockErr error
	err = rawConn.Control(func(fd uintptr) {
		size := uint32(unsafe.Sizeof(raw))
		_, _, errno := syscall.Syscall6(
			syscall.SYS_GETSOCKOPT,
			fd,
			uintptr(solIP),
			uintptr(soOriginalDst),
			uintptr(unsafe.Pointer(&raw)),
			uintptr(unsafe.Pointer(&size)),
			0,
		)
		if errno != 0 {
			sockErr = errno
		}
	})
	if err != nil {
		return "", err
	}
	if sockErr != nil {
		return "", sockErr
	}

	port := int(binary.BigEndian.Uint16((*(*[2]byte)(unsafe.Pointer(&raw.Port)))[:]))
	ip := net.IPv4(raw.Addr[0], raw.Addr[1], raw.Addr[2], raw.Addr[3])
	if ip.IsUnspecified() || port == 0 {
		return "", fmt.Errorf("invalid original destination %s:%d", ip.String(), port)
	}
	return net.JoinHostPort(ip.String(), strconv.Itoa(port)), nil
}

func connectSOCKS5(ctx context.Context, proxy proxyState, target string) (net.Conn, error) {
	dialer := net.Dialer{Timeout: 12 * time.Second}
	proxyHost := firstString(proxy.ResolvedIP, proxy.IP)
	conn, err := dialer.DialContext(ctx, "tcp", net.JoinHostPort(proxyHost, strconv.Itoa(proxy.Port)))
	if err != nil {
		return nil, err
	}

	deadline := time.Now().Add(15 * time.Second)
	_ = conn.SetDeadline(deadline)
	if err := socks5Handshake(conn, proxy, target); err != nil {
		_ = conn.Close()
		return nil, err
	}
	_ = conn.SetDeadline(time.Time{})
	return conn, nil
}

func socks5Handshake(conn net.Conn, proxy proxyState, target string) error {
	methods := []byte{0x00}
	if proxy.User != "" || proxy.Password != "" {
		methods = append(methods, 0x02)
	}
	hello := append([]byte{0x05, byte(len(methods))}, methods...)
	if _, err := conn.Write(hello); err != nil {
		return err
	}
	reply := make([]byte, 2)
	if _, err := io.ReadFull(conn, reply); err != nil {
		return err
	}
	if reply[0] != 0x05 {
		return fmt.Errorf("invalid socks version %d", reply[0])
	}
	switch reply[1] {
	case 0x00:
	case 0x02:
		if err := socks5Auth(conn, proxy.User, proxy.Password); err != nil {
			return err
		}
	default:
		return fmt.Errorf("unsupported socks auth method %d", reply[1])
	}

	host, portText, err := net.SplitHostPort(target)
	if err != nil {
		return err
	}
	port, err := strconv.Atoi(portText)
	if err != nil {
		return err
	}
	ip := net.ParseIP(host).To4()
	if ip == nil {
		return fmt.Errorf("only IPv4 original destinations are supported: %s", host)
	}

	req := []byte{0x05, 0x01, 0x00, 0x01, ip[0], ip[1], ip[2], ip[3], byte(port >> 8), byte(port)}
	if _, err := conn.Write(req); err != nil {
		return err
	}
	head := make([]byte, 4)
	if _, err := io.ReadFull(conn, head); err != nil {
		return err
	}
	if head[0] != 0x05 {
		return fmt.Errorf("invalid socks reply version %d", head[0])
	}
	if head[1] != 0x00 {
		return fmt.Errorf("socks connect failed code %d", head[1])
	}
	var skip int
	switch head[3] {
	case 0x01:
		skip = 4
	case 0x03:
		lenBuf := make([]byte, 1)
		if _, err := io.ReadFull(conn, lenBuf); err != nil {
			return err
		}
		skip = int(lenBuf[0])
	case 0x04:
		skip = 16
	default:
		return fmt.Errorf("invalid socks atyp %d", head[3])
	}
	if skip > 0 {
		if _, err := io.CopyN(io.Discard, conn, int64(skip)); err != nil {
			return err
		}
	}
	if _, err := io.CopyN(io.Discard, conn, 2); err != nil {
		return err
	}
	return nil
}

func socks5Auth(conn net.Conn, user string, password string) error {
	if len(user) > 255 || len(password) > 255 {
		return errors.New("socks username/password too long")
	}
	req := []byte{0x01, byte(len(user))}
	req = append(req, []byte(user)...)
	req = append(req, byte(len(password)))
	req = append(req, []byte(password)...)
	if _, err := conn.Write(req); err != nil {
		return err
	}
	reply := make([]byte, 2)
	if _, err := io.ReadFull(conn, reply); err != nil {
		return err
	}
	if reply[1] != 0x00 {
		return fmt.Errorf("socks auth failed code %d", reply[1])
	}
	return nil
}

func (s *appState) handleSnapshot(w http.ResponseWriter, r *http.Request) {
	tmp := filepath.Join(os.TempDir(), fmt.Sprintf("myt-snapshot-%d.png", time.Now().UnixNano()))
	defer os.Remove(tmp)

	if err := runCommand(12*time.Second, "screencap", "-p", tmp); err != nil {
		writeJSONStatus(w, http.StatusInternalServerError, fail("snapshot_failed", err.Error()))
		return
	}
	data, err := os.ReadFile(tmp)
	if err != nil {
		writeJSONStatus(w, http.StatusInternalServerError, fail("snapshot_read_failed", err.Error()))
		return
	}
	w.Header().Set("Content-Type", "image/png")
	w.Header().Set("Content-Length", strconv.Itoa(len(data)))
	_, _ = w.Write(data)
}

func (s *appState) handleModifyDev(w http.ResponseWriter, r *http.Request) {
	cmd := r.URL.Query().Get("cmd")
	switch cmd {
	case "2":
		writeJSON(w, ok(map[string]any{"message": "random device info is not implemented in selfbuilt smoke image"}))
	case "6":
		cmdline := r.URL.Query().Get("cmdline")
		if cmdline == "" {
			cmdline = r.URL.Query().Get("command")
		}
		out, code, err := runShell(60*time.Second, cmdline)
		payload := map[string]any{
			"stdout": out,
			"output": out,
			"code":   code,
		}
		if err != nil {
			payload["stderr"] = err.Error()
		}
		writeJSON(w, ok(payload))
	case "8":
		writeJSON(w, ok(map[string]any{"deviceData": "{}"}))
	case "9", "10", "11", "12", "13", "18", "19", "21", "23":
		if cmd == "23" {
			s.handleAddContact(w, r)
			return
		}
		writeJSON(w, ok(map[string]any{}))
	case "14":
		s.handleClipboard(w, r)
	case "15":
		query := r.URL.Query()
		query.Set("cmd", "2")
		query.Set("text", query.Get("content"))
		r.URL.RawQuery = query.Encode()
		s.handleClipboard(w, r)
	default:
		writeJSON(w, ok(map[string]any{"message": "unsupported modifydev cmd", "cmd": cmd}))
	}
}

func (s *appState) handleSMS(w http.ResponseWriter, r *http.Request) {
	cmd := r.URL.Query().Get("cmd")
	if r.Method == http.MethodPost || cmd == "4" || r.URL.Query().Get("body") != "" || r.URL.Query().Get("content") != "" {
		payload := readJSONMap(r)
		address := firstString(
			r.URL.Query().Get("address"),
			r.URL.Query().Get("phone"),
			stringFromMap(payload, "address"),
			stringFromMap(payload, "phone"),
			stringFromMap(payload, "from"),
		)
		body := firstString(
			r.URL.Query().Get("body"),
			r.URL.Query().Get("content"),
			r.URL.Query().Get("text"),
			stringFromMap(payload, "body"),
			stringFromMap(payload, "content"),
			stringFromMap(payload, "text"),
		)
		scaddress := firstString(r.URL.Query().Get("scaddress"), stringFromMap(payload, "scaddress"))
		if strings.TrimSpace(address) == "" || strings.TrimSpace(body) == "" {
			writeJSONStatus(w, http.StatusBadRequest, fail("missing_sms_fields", "address and body are required"))
			return
		}

		msg := smsMessage{
			ID:        fmt.Sprintf("%d", time.Now().UnixNano()),
			Address:   address,
			Body:      body,
			ScAddress: scaddress,
			Date:      time.Now().UnixMilli(),
			Type:      1,
			Read:      0,
			Seen:      0,
		}
		msg.SystemInserted, msg.SystemError = insertSMSIntoProvider(msg)

		s.mu.Lock()
		s.sms = append([]smsMessage{msg}, s.sms...)
		if len(s.sms) > 200 {
			s.sms = s.sms[:200]
		}
		s.saveLocked()
		s.mu.Unlock()

		writeJSON(w, ok(map[string]any{
			"message":         msg,
			"sms":             msg,
			"system_inserted": msg.SystemInserted,
			"system_error":    msg.SystemError,
		}))
		return
	}

	s.mu.Lock()
	messages := make([]smsMessage, 0, len(s.sms))
	messages = append(messages, s.sms...)
	s.mu.Unlock()
	writeJSON(w, ok(map[string]any{"list": messages, "items": messages, "count": len(messages)}))
}

func (s *appState) handleAddContact(w http.ResponseWriter, r *http.Request) {
	contacts := parseContacts(r)
	if len(contacts) == 0 {
		writeJSONStatus(w, http.StatusBadRequest, fail("missing_contacts", "contact data is required"))
		return
	}
	for i := range contacts {
		contacts[i].ID = fmt.Sprintf("%d-%d", time.Now().UnixNano(), i)
		contacts[i].SystemAdded, contacts[i].SystemError = insertContactIntoProvider(contacts[i])
	}

	s.mu.Lock()
	s.contacts = append(contacts, s.contacts...)
	if len(s.contacts) > 500 {
		s.contacts = s.contacts[:500]
	}
	s.saveLocked()
	s.mu.Unlock()

	writeJSON(w, ok(map[string]any{"list": contacts, "items": contacts, "count": len(contacts)}))
}

func (s *appState) handleBackground(w http.ResponseWriter, r *http.Request) {
	cmd := r.URL.Query().Get("cmd")
	pkg := r.URL.Query().Get("package")
	if pkg != "" {
		switch cmd {
		case "1", "start":
			_, _, _ = runShell(10*time.Second, "monkey -p "+shellQuote(pkg)+" 1")
		case "2", "stop", "3":
			_, _, _ = runShell(10*time.Second, "am force-stop "+shellQuote(pkg))
		}
	}
	writeJSON(w, ok(map[string]any{"cmd": cmd, "package": pkg}))
}

func (s *appState) handleUpload(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		writeJSONStatus(w, http.StatusMethodNotAllowed, fail("method_not_allowed", "POST required"))
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxUploadSize)
	if err := r.ParseMultipartForm(maxUploadSize); err != nil {
		writeJSONStatus(w, http.StatusBadRequest, fail("parse_upload_failed", err.Error()))
		return
	}
	remotePath := r.FormValue("path")
	if remotePath == "" {
		remotePath = r.FormValue("remote_path")
	}
	if remotePath == "" {
		writeJSONStatus(w, http.StatusBadRequest, fail("missing_path", "path is required"))
		return
	}
	src, header, err := firstMultipartFile(r.MultipartForm)
	if err != nil {
		writeJSONStatus(w, http.StatusBadRequest, fail("missing_file", err.Error()))
		return
	}
	defer src.Close()
	if err := os.MkdirAll(filepath.Dir(remotePath), 0o755); err != nil {
		writeJSONStatus(w, http.StatusInternalServerError, fail("mkdir_failed", err.Error()))
		return
	}
	dst, err := os.OpenFile(remotePath, os.O_CREATE|os.O_TRUNC|os.O_WRONLY, 0o644)
	if err != nil {
		writeJSONStatus(w, http.StatusInternalServerError, fail("open_failed", err.Error()))
		return
	}
	defer dst.Close()
	written, err := io.Copy(dst, src)
	if err != nil {
		writeJSONStatus(w, http.StatusInternalServerError, fail("copy_failed", err.Error()))
		return
	}
	writeJSON(w, ok(map[string]any{"path": remotePath, "filename": header.Filename, "size": written}))
}

func (s *appState) handleDownload(w http.ResponseWriter, r *http.Request) {
	pathValue := r.URL.Query().Get("path")
	if pathValue == "" {
		writeJSONStatus(w, http.StatusBadRequest, fail("missing_path", "path is required"))
		return
	}
	file, err := os.Open(pathValue)
	if err != nil {
		writeJSONStatus(w, http.StatusNotFound, fail("open_failed", err.Error()))
		return
	}
	defer file.Close()
	stat, _ := file.Stat()
	w.Header().Set("Content-Type", "application/octet-stream")
	if stat != nil {
		w.Header().Set("Content-Length", strconv.FormatInt(stat.Size(), 10))
	}
	_, _ = io.Copy(w, file)
}

func (s *appState) handleFiles(w http.ResponseWriter, r *http.Request) {
	listPath := r.URL.Query().Get("list")
	if listPath == "" {
		listPath = r.URL.Query().Get("path")
	}
	if listPath == "" {
		listPath = "/sdcard"
	}
	entries, err := os.ReadDir(listPath)
	if err != nil {
		writeJSONStatus(w, http.StatusNotFound, fail("list_failed", err.Error()))
		return
	}
	items := make([]map[string]any, 0, len(entries))
	for _, entry := range entries {
		info, _ := entry.Info()
		item := map[string]any{
			"name":  entry.Name(),
			"path":  filepath.Join(listPath, entry.Name()),
			"isDir": entry.IsDir(),
		}
		if info != nil {
			item["size"] = info.Size()
			item["mtime"] = info.ModTime().Format(time.RFC3339)
		}
		items = append(items, item)
	}
	writeJSON(w, ok(map[string]any{"list": items, "items": items, "count": len(items)}))
}

func (s *appState) handleAutoclick(w http.ResponseWriter, r *http.Request) {
	action := strings.ToLower(r.URL.Query().Get("action"))
	x, _ := strconv.Atoi(r.URL.Query().Get("x"))
	y, _ := strconv.Atoi(r.URL.Query().Get("y"))
	code, _ := strconv.Atoi(r.URL.Query().Get("code"))

	var err error
	switch action {
	case "tap":
		err = runCommand(5*time.Second, "input", "tap", strconv.Itoa(x), strconv.Itoa(y))
	case "keypress":
		err = runCommand(5*time.Second, "input", "keyevent", strconv.Itoa(code))
	case "touchdown", "touchmove", "touchup":
		err = nil
	default:
		err = fmt.Errorf("unsupported action: %s", action)
	}
	if err != nil {
		writeJSONStatus(w, http.StatusBadRequest, fail("autoclick_failed", err.Error()))
		return
	}
	writeJSON(w, ok(map[string]any{"action": action}))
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

func (s *appState) load(path string) {
	data, err := os.ReadFile(path)
	if err != nil {
		return
	}
	var payload struct {
		Clipboard string          `json:"clipboard"`
		Proxy     proxyState      `json:"proxy"`
		SMS       []smsMessage    `json:"sms"`
		Contacts  []contactRecord `json:"contacts"`
	}
	if json.Unmarshal(data, &payload) == nil {
		s.clipboard = payload.Clipboard
		s.proxy = payload.Proxy
		s.sms = payload.SMS
		s.contacts = payload.Contacts
	}
}

func (s *appState) restoreProxyRuntime() {
	s.mu.Lock()
	defer s.mu.Unlock()

	if s.proxy.Status != 1 {
		return
	}
	proxy, err := s.startTransparentProxyLocked(s.proxy)
	if err != nil {
		proxy.Status = 0
		proxy.Runtime = "failed"
		proxy.Error = err.Error()
		s.proxy = proxy
		s.saveLocked()
		return
	}
	proxy.Runtime = "transparent"
	proxy.Error = ""
	s.proxy = proxy
	s.saveLocked()
}

func (s *appState) saveLocked() {
	if s.statePath == "" {
		return
	}
	payload := struct {
		Clipboard string          `json:"clipboard"`
		Proxy     proxyState      `json:"proxy"`
		SMS       []smsMessage    `json:"sms"`
		Contacts  []contactRecord `json:"contacts"`
	}{
		Clipboard: s.clipboard,
		Proxy:     s.proxy,
		SMS:       s.sms,
		Contacts:  s.contacts,
	}
	data, err := json.MarshalIndent(payload, "", "  ")
	if err != nil {
		return
	}
	tmp := s.statePath + ".tmp"
	if err := os.WriteFile(tmp, data, 0o600); err != nil {
		return
	}
	_ = os.Rename(tmp, s.statePath)
}

func readJSONMap(r *http.Request) map[string]any {
	if r.Body == nil {
		return nil
	}
	var payload map[string]any
	if err := json.NewDecoder(r.Body).Decode(&payload); err != nil {
		return nil
	}
	return payload
}

func firstString(values ...string) string {
	for _, value := range values {
		if strings.TrimSpace(value) != "" {
			return value
		}
	}
	return ""
}

func stringFromMap(payload map[string]any, key string) string {
	if payload == nil {
		return ""
	}
	value, ok := payload[key]
	if !ok || value == nil {
		return ""
	}
	switch typed := value.(type) {
	case string:
		return typed
	case json.Number:
		return typed.String()
	default:
		return fmt.Sprint(typed)
	}
}

func parseContacts(r *http.Request) []contactRecord {
	if raw := strings.TrimSpace(r.URL.Query().Get("data")); raw != "" {
		if contacts := contactsFromJSON(raw); len(contacts) > 0 {
			return contacts
		}
		if decoded := decodeBase64URL(raw); decoded != raw {
			if contacts := contactsFromJSON(decoded); len(contacts) > 0 {
				return contacts
			}
		}
	}

	payload := readJSONMap(r)
	if contacts := contactsFromPayload(payload); len(contacts) > 0 {
		return contacts
	}

	name := firstString(
		r.URL.Query().Get("name"),
		r.URL.Query().Get("user"),
		stringFromMap(payload, "name"),
		stringFromMap(payload, "user"),
	)
	phone := firstString(
		r.URL.Query().Get("phone"),
		r.URL.Query().Get("tel"),
		r.URL.Query().Get("number"),
		stringFromMap(payload, "phone"),
		stringFromMap(payload, "tel"),
		stringFromMap(payload, "number"),
	)
	if name == "" && phone == "" {
		return nil
	}
	return []contactRecord{{Name: name, Phone: phone}}
}

func contactsFromJSON(raw string) []contactRecord {
	var list []map[string]any
	if json.Unmarshal([]byte(raw), &list) == nil {
		return contactsFromMaps(list)
	}
	var one map[string]any
	if json.Unmarshal([]byte(raw), &one) == nil {
		return contactsFromPayload(one)
	}
	return nil
}

func contactsFromPayload(payload map[string]any) []contactRecord {
	if payload == nil {
		return nil
	}
	if rawContacts, ok := payload["contacts"]; ok {
		if list, ok := rawContacts.([]any); ok {
			return contactsFromAnyList(list)
		}
	}
	if rawItems, ok := payload["items"]; ok {
		if list, ok := rawItems.([]any); ok {
			return contactsFromAnyList(list)
		}
	}
	name := firstString(stringFromMap(payload, "name"), stringFromMap(payload, "user"))
	phone := firstString(stringFromMap(payload, "phone"), stringFromMap(payload, "tel"), stringFromMap(payload, "number"))
	if name == "" && phone == "" {
		return nil
	}
	return []contactRecord{{Name: name, Phone: phone}}
}

func contactsFromMaps(list []map[string]any) []contactRecord {
	contacts := make([]contactRecord, 0, len(list))
	for _, item := range list {
		name := firstString(stringFromMap(item, "name"), stringFromMap(item, "user"))
		phone := firstString(stringFromMap(item, "phone"), stringFromMap(item, "tel"), stringFromMap(item, "number"))
		if name == "" && phone == "" {
			continue
		}
		contacts = append(contacts, contactRecord{Name: name, Phone: phone})
	}
	return contacts
}

func contactsFromAnyList(list []any) []contactRecord {
	maps := make([]map[string]any, 0, len(list))
	for _, item := range list {
		if entry, ok := item.(map[string]any); ok {
			maps = append(maps, entry)
		}
	}
	return contactsFromMaps(maps)
}

func insertSMSIntoProvider(msg smsMessage) (bool, string) {
	insert := strings.Join([]string{
		"content insert --uri content://sms/inbox",
		"--bind address:s:" + shellQuote(msg.Address),
		"--bind body:s:" + shellQuote(msg.Body),
		"--bind date:l:" + strconv.FormatInt(msg.Date, 10),
		"--bind type:i:1",
		"--bind read:i:0",
		"--bind seen:i:0",
	}, " ")
	query := "content query --uri content://sms --projection _id:address:body:date:type --sort 'date DESC' | /system/bin/head -20"
	out, code, err := runShell(10*time.Second, insert+" && "+query)
	if err != nil || code != 0 {
		return false, strings.TrimSpace(firstString(out, fmt.Sprint(err)))
	}
	if strings.Contains(out, msg.Address) && strings.Contains(out, msg.Body) {
		return true, ""
	}
	return false, "sms provider accepted insert but inserted row was not visible"
}

func insertContactIntoProvider(contact contactRecord) (bool, string) {
	if strings.TrimSpace(contact.Name) == "" {
		contact.Name = contact.Phone
	}
	script := strings.Join([]string{
		"content insert --uri content://com.android.contacts/raw_contacts --bind account_type:n: --bind account_name:n:",
		"raw=$(content query --uri content://com.android.contacts/raw_contacts --projection _id --sort '_id DESC' | /system/bin/head -1 | /system/bin/sed -n 's/.*_id=\\([0-9]*\\).*/\\1/p')",
		"[ -n \"$raw\" ]",
		"content insert --uri content://com.android.contacts/data --bind raw_contact_id:i:$raw --bind mimetype:s:vnd.android.cursor.item/name --bind data1:s:" + shellQuote(contact.Name),
		"content insert --uri content://com.android.contacts/data --bind raw_contact_id:i:$raw --bind mimetype:s:vnd.android.cursor.item/phone_v2 --bind data1:s:" + shellQuote(contact.Phone) + " --bind data2:i:2",
		"content query --uri content://com.android.contacts/data --projection raw_contact_id:mimetype:data1 --where \"raw_contact_id=$raw\" | /system/bin/head -20",
	}, " && ")
	out, code, err := runShell(10*time.Second, script)
	if err != nil || code != 0 {
		return false, strings.TrimSpace(firstString(out, fmt.Sprint(err)))
	}
	if strings.Contains(out, contact.Phone) || strings.Contains(out, contact.Name) {
		return true, ""
	}
	return false, "contacts provider accepted insert but inserted row was not visible"
}

func ok(data any) map[string]any {
	return map[string]any{"code": 200, "msg": "ok", "message": "ok", "data": data}
}

func fail(reason string, message string) map[string]any {
	return map[string]any{"code": 500, "msg": message, "message": message, "error": reason, "data": nil}
}

func writeJSON(w http.ResponseWriter, payload any) {
	writeJSONStatus(w, http.StatusOK, payload)
}

func writeJSONStatus(w http.ResponseWriter, status int, payload any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}

func runShellNoFail(command string) error {
	_, _, err := runShell(5*time.Second, command)
	return err
}

func runShellOutput(command string) string {
	out, _, err := runShell(5*time.Second, command)
	if err != nil {
		return ""
	}
	return out
}

func runShell(timeout time.Duration, command string) (string, int, error) {
	if strings.TrimSpace(command) == "" {
		return "", 0, nil
	}
	shell := resolveShell()
	cmd := exec.Command(shell, "-c", command)
	var buf bytes.Buffer
	cmd.Stdout = &buf
	cmd.Stderr = &buf
	if err := cmd.Start(); err != nil {
		return "", 127, err
	}

	done := make(chan error, 1)
	go func() { done <- cmd.Wait() }()

	select {
	case err := <-done:
		code := 0
		if cmd.ProcessState != nil {
			code = cmd.ProcessState.ExitCode()
		}
		return buf.String(), code, err
	case <-time.After(timeout):
		_ = cmd.Process.Kill()
		return buf.String(), 124, errors.New("command timed out")
	}
}

func resolveShell() string {
	for _, candidate := range []string{"/system/bin/sh", "/bin/sh", "sh"} {
		if candidate == "sh" {
			if path, err := exec.LookPath(candidate); err == nil {
				return path
			}
			continue
		}
		if info, err := os.Stat(candidate); err == nil && !info.IsDir() {
			return candidate
		}
	}
	return "sh"
}

func runCommand(timeout time.Duration, name string, args ...string) error {
	cmdline := append([]string{name}, args...)
	quoted := make([]string, 0, len(cmdline))
	for _, part := range cmdline {
		quoted = append(quoted, shellQuote(part))
	}
	_, _, err := runShell(timeout, strings.Join(quoted, " "))
	return err
}

func shellQuote(value string) string {
	if value == "" {
		return "''"
	}
	return "'" + strings.ReplaceAll(value, "'", "'\\''") + "'"
}

func decodeBase64URL(value string) string {
	decoded, err := base64.URLEncoding.DecodeString(value)
	if err != nil {
		return value
	}
	return string(decoded)
}

func parseQuery(raw string) url.Values {
	values, _ := url.ParseQuery(raw)
	return values
}

var _ = decodeBase64URL
var _ = parseQuery
