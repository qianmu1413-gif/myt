package main

import (
	"crypto/rand"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"syscall"
	"time"
	"unsafe"
)

const (
	loopSetFd       = 0x4C00
	loopClrFd       = 0x4C01
	loopSetStatus64 = 0x4C04
	loopCtlGetFree  = 0x4C82

	loFlagsAutoClear = 4

	cloneFs = 0x00000200

	androidReadprocGid = 3009

	defaultAndroidInit = "/init.redroid"
)

type loopInfo64 struct {
	Device         uint64
	Inode          uint64
	Rdevice        uint64
	Offset         uint64
	Sizelimit      uint64
	Number         uint32
	EncryptType    uint32
	EncryptKeySize uint32
	Flags          uint32
	FileName       [64]byte
	CryptName      [64]byte
	EncryptKey     [32]byte
	Init           [2]uint64
}

type runtimeFixTarget struct {
	pid    string
	comm   string
	root   string
	nsDir  string
	source string
}

type xhsPreloadTarget struct {
	runtimeFixTarget
}

func main() {
	if os.Getenv("MYT_STORAGE_KEEPER_CHILD") == "1" {
		runStorageKeeper()
		return
	}
	if os.Getenv("MYT_RUNTIME_FIX_EXEC_CHILD") == "1" {
		runRuntimeFixExecChild()
		return
	}
	if os.Getenv("MYT_RUNTIME_FIX_CHILD") == "1" {
		runRuntimeFixKeeper()
		return
	}
	if os.Getenv("MYT_XHS_PRELOAD_EXEC_CHILD") == "1" {
		runXHSPreloadExecChild()
		return
	}
	if os.Getenv("MYT_XHS_PRELOAD_CHILD") == "1" {
		runXHSPreloadKeeper()
		return
	}
	if os.Getenv("MYT_BOOT_TIMELINE_FIX_CHILD") == "1" {
		runBootTimelineFixChild()
		return
	}

	agentBin := getenv("MYT_AGENT_BIN", "/usr/local/bin/myt-agent")
	androidInit := resolveAndroidInitPath(
		getenv("MYT_ANDROID_INIT", defaultAndroidInit),
		getenv("MYT_ALLOW_TIMENS_ANDROID_INIT", "0") == "1",
	)
	androidArgv0 := getenv("MYT_ANDROID_ARGV0", "/init")
	stateDir := getenv("MYT_AGENT_STATE_DIR", "/data/local/tmp/myt-agent-state")
	runtimeArgs := os.Args[1:]
	internalStage := isAndroidInternalStage(runtimeArgs)

	if internalStage && getenv("MYT_ANDROID_STAGE_RUNTIME_FIX_KEEPER", "1") != "0" {
		prepareRuntimeFixArtifacts()
		installAndroidInitRuntimeFix()
		startRuntimeFixKeeper()
	}

	if !internalStage {
		if getenv("MYT_BOOT_TIMELINE_FIX", "0") == "1" {
			startBootTimelineFixer()
		}
		repairModelDataSurface()
		prepareDataMount()
		maskCpuFreqStatsIfRequested()
		if getenv("MYT_PREINIT_PREPARE_STORAGE", "1") != "0" {
			prepareStorageDirs()
		}
		if getenv("MYT_PREINIT_STATE_DIR", "1") != "0" {
			_ = os.MkdirAll(stateDir, 0o755)
			_ = os.MkdirAll("/data/local/tmp", 0o755)
		}
		if getenv("MYT_PREINIT_STORAGE_KEEPER", "1") != "0" {
			startStorageKeeper()
		}
		if getenv("MYT_PREINIT_RUNTIME_FIX", "1") != "0" {
			prepareRuntimeFixArtifacts()
			if getenv("MYT_PREINIT_RUNTIME_FIX_KEEPER", "1") != "0" {
				startRuntimeFixKeeper()
			}
		}
		if getenv("MYT_PREINIT_XHS_PRELOAD", "1") != "0" {
			startXHSPreloadKeeper()
		}

		if getenv("MYT_PREINIT_AGENT", "1") != "0" {
			if _, err := os.Stat(agentBin); err == nil && !processRunning("myt-agent") {
				cmd := exec.Command(agentBin)
				cmd.Stdout = openLog("/data/local/tmp/myt-agent.log")
				cmd.Stderr = cmd.Stdout
				_ = cmd.Start()
			}
		}
	}

	if getenv("MYT_FILTER_INIT_ARGS", "1") != "0" {
		runtimeArgs = filterInitArgs(runtimeArgs)
	}
	args := runtimeArgs
	if !internalStage {
		defaultInitArgs := "qemu=1 androidboot.hardware=redroid"
		if getenv("MYT_DISABLE_DEFAULT_INIT_ARGS", "0") == "1" {
			defaultInitArgs = ""
		}
		defaultArgs := strings.Fields(getenv("MYT_ANDROID_INIT_ARGS", defaultInitArgs))
		args = mergeInitArgs(defaultArgs, runtimeArgs)
	}
	argv := append([]string{androidArgv0}, args...)
	env := withAndroidClasspathFallback(os.Environ())
	if err := syscall.Exec(androidInit, argv, env); err != nil {
		fmt.Fprintf(os.Stderr, "exec %s failed: %v\n", androidInit, err)
		select {}
	}
}

func resolveAndroidInitPath(configured string, allowTimens bool) string {
	configured = strings.TrimSpace(configured)
	if configured == "" {
		return defaultAndroidInit
	}
	if configured == "/init.timens" && !allowTimens {
		return defaultAndroidInit
	}
	return configured
}

func startBootTimelineFixer() {
	stageDir := getenv("MYT_RUNTIME_FIX_STAGE_DIR", "/dev/myt-v3-runtime")
	_ = os.MkdirAll(stageDir, 0o755)
	marker := stageDir + "/boot-timeline-fix.started"
	markerFile, err := os.OpenFile(marker, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o644)
	if err != nil {
		return
	}
	_ = markerFile.Close()

	self, err := os.Executable()
	if err != nil || self == "" {
		self = "/init"
	}
	log := openLog(stageDir + "/boot-timeline-fix.log")
	cmd := exec.Command(self)
	cmd.Env = append(os.Environ(), "MYT_BOOT_TIMELINE_FIX_CHILD=1")
	cmd.Stdout = log
	cmd.Stderr = log
	if err := cmd.Start(); err != nil {
		fmt.Fprintf(log, "start boot timeline fixer failed: %v\n", err)
		return
	}
	fmt.Fprintf(log, "boot timeline fixer pid=%d\n", cmd.Process.Pid)
}

func alignedFirstbootMillis(nowMillis int64, boottimeSeconds float64) int64 {
	return nowMillis - int64(math.Round(boottimeSeconds*1000.0))
}

func bootTimelineFirstbootAligned(nowMillis int64, firstbootMillis int64, boottimeSeconds float64, toleranceSeconds float64) bool {
	if nowMillis <= 0 || firstbootMillis <= 0 || boottimeSeconds < 0 || toleranceSeconds < 0 {
		return false
	}
	wallAgeSeconds := float64(nowMillis-firstbootMillis) / 1000.0
	return math.Abs(wallAgeSeconds-boottimeSeconds) <= toleranceSeconds
}

func readBootTimeSeconds() (float64, error) {
	data, err := os.ReadFile("/proc/uptime")
	if err != nil {
		return 0, err
	}
	fields := strings.Fields(string(data))
	if len(fields) == 0 {
		return 0, fmt.Errorf("empty /proc/uptime")
	}
	value, err := strconv.ParseFloat(fields[0], 64)
	if err != nil || value < 0 {
		return 0, fmt.Errorf("invalid /proc/uptime %q", fields[0])
	}
	return value, nil
}

func runAndroidPropertyTool(name string, args ...string) ([]byte, error) {
	// Q14's toolbox is dynamically linked through /system/bin/linker64, whose
	// APEX target is not guaranteed to be mounted when this early fixer runs.
	// The bootstrap linker is static and is available from first-stage init.
	if pathExists("/system/bin/bootstrap/linker64") && pathExists("/system/bin/toolbox") {
		linkerArgs := append([]string{"/system/bin/toolbox", name}, args...)
		return exec.Command("/system/bin/bootstrap/linker64", linkerArgs...).CombinedOutput()
	}
	return exec.Command("/system/bin/"+name, args...).CombinedOutput()
}

func runBootTimelineFixChild() {
	stageDir := getenv("MYT_RUNTIME_FIX_STAGE_DIR", "/dev/myt-v3-runtime")
	_ = os.MkdirAll(stageDir, 0o755)
	log := openLog(stageDir + "/boot-timeline-fix.log")
	deadline := time.Now().Add(time.Duration(parseInt(getenv("MYT_BOOT_TIMELINE_FIX_TIMEOUT_SECONDS", "60"), 60)) * time.Second)
	enteredAndroidRuntime := pathExists("/system/bin/getprop") && pathExists("/system/bin/setprop")
	for time.Now().Before(deadline) {
		if !enteredAndroidRuntime {
			target, probe, ok := findRuntimeFixTarget()
			if !ok {
				time.Sleep(50 * time.Millisecond)
				continue
			}
			_ = ensureSupplementaryGroup(androidReadprocGid)
			if err := enterProcessRuntime(target.root, target.nsDir); err != nil {
				fmt.Fprintf(log, "enter android runtime failed pid=%s probe=%s err=%v\n", target.pid, probe, err)
				time.Sleep(100 * time.Millisecond)
				continue
			}
			enteredAndroidRuntime = true
			fmt.Fprintf(log, "entered android runtime pid=%s comm=%s source=%s\n", target.pid, target.comm, target.source)
		}
		if !pathExists("/system/bin/getprop") || !pathExists("/system/bin/setprop") {
			time.Sleep(50 * time.Millisecond)
			continue
		}
		nowMillis := time.Now().UnixMilli()
		if nowMillis < 1_600_000_000_000 {
			time.Sleep(100 * time.Millisecond)
			continue
		}
		boottimeSeconds, err := readBootTimeSeconds()
		if err != nil {
			fmt.Fprintf(log, "read boottime failed: %v\n", err)
			time.Sleep(100 * time.Millisecond)
			continue
		}
		currentText, _ := runAndroidPropertyTool("getprop", "ro.runtime.firstboot")
		currentText = []byte(strings.TrimSpace(string(currentText)))
		if currentMillis, err := strconv.ParseInt(string(currentText), 10, 64); err == nil && currentMillis > 0 {
			if bootTimelineFirstbootAligned(nowMillis, currentMillis, boottimeSeconds, 5.0) {
				fmt.Fprintf(log, "boot timeline already aligned firstboot_ms=%d boottime_seconds=%.3f\n", currentMillis, boottimeSeconds)
				return
			}
			fmt.Fprintf(log, "boot timeline already set but inconsistent firstboot_ms=%d boottime_seconds=%.3f\n", currentMillis, boottimeSeconds)
			return
		}

		targetMillis := alignedFirstbootMillis(nowMillis, boottimeSeconds)
		output, err := runAndroidPropertyTool("setprop", "ro.runtime.firstboot", strconv.FormatInt(targetMillis, 10))
		if err != nil {
			fmt.Fprintf(log, "set firstboot failed target_ms=%d err=%v output=%s\n", targetMillis, err, strings.TrimSpace(string(output)))
			time.Sleep(100 * time.Millisecond)
			continue
		}
		time.Sleep(50 * time.Millisecond)
		verifyText, _ := runAndroidPropertyTool("getprop", "ro.runtime.firstboot")
		verifyMillis, verifyErr := strconv.ParseInt(strings.TrimSpace(string(verifyText)), 10, 64)
		if verifyErr == nil && bootTimelineFirstbootAligned(time.Now().UnixMilli(), verifyMillis, boottimeSeconds, 5.0) {
			fmt.Fprintf(log, "boot timeline aligned firstboot_ms=%d boottime_seconds=%.3f\n", verifyMillis, boottimeSeconds)
			return
		}
		fmt.Fprintf(log, "firstboot verification pending target_ms=%d observed=%s\n", targetMillis, strings.TrimSpace(string(verifyText)))
		time.Sleep(100 * time.Millisecond)
	}
	fmt.Fprintf(log, "boot timeline fixer timed out\n")
}

func prepareDataMount() {
	switch getenv("MYT_DATA_MODE", "image") {
	case "tmpfs":
		mountTmpfsData()
	case "image":
		maybeMountUserdataImage()
	case "none":
		return
	default:
		maybeMountUserdataImage()
	}
}

func maskCpuFreqStatsIfRequested() {
	if getenv("MYT_MASK_CPUFREQ", "0") != "1" {
		return
	}
	emptyDir := getenv("MYT_EMPTY_CPUFREQ_DIR", "/data/local/tmp/empty-cpufreq")
	if err := os.MkdirAll(emptyDir, 0o755); err != nil {
		fmt.Fprintf(os.Stderr, "create empty cpufreq dir failed: %v\n", err)
		return
	}
	maskMount("/sys/devices/system/cpu/cpufreq", emptyDir)
	maskCpuFreqSymlinkTargets(emptyDir)
}

func maskMount(target string, source string) {
	if _, err := os.Stat(target); err != nil {
		return
	}
	if err := syscall.Mount(source, target, "", uintptr(syscall.MS_BIND), ""); err != nil {
		fmt.Fprintf(os.Stderr, "mask %s with %s failed: %v\n", target, source, err)
	}
}

func maskCpuFreqSymlinkTargets(emptyDir string) {
	entries, err := os.ReadDir("/sys/devices/system/cpu")
	if err != nil {
		return
	}
	for _, entry := range entries {
		name := entry.Name()
		if !strings.HasPrefix(name, "cpu") || len(name) <= len("cpu") || !isDigits(name[len("cpu"):]) {
			continue
		}
		maskMount("/sys/devices/system/cpu/"+name+"/cpufreq", emptyDir)
	}
}

func mountTmpfsData() {
	if isMountPoint("/data") {
		return
	}
	_ = os.MkdirAll("/data", 0o771)
	data := getenv("MYT_DATA_TMPFS_OPTIONS", "mode=0771,uid=1000,gid=1000")
	if err := syscall.Mount("tmpfs", "/data", "tmpfs", uintptr(syscall.MS_NOSUID|syscall.MS_NODEV), data); err != nil {
		fmt.Fprintf(os.Stderr, "mount tmpfs /data failed: %v\n", err)
		return
	}
	_ = os.Chmod("/data", 0o771)
	_ = os.Chown("/data", 1000, 1000)
}

func isAndroidInternalStage(args []string) bool {
	for _, arg := range args {
		if arg == "second_stage" || arg == "selinux_setup" {
			return true
		}
	}
	return false
}

func maybeMountUserdataImage() {
	if getenv("MYT_MOUNT_USERDATA_IMG", "1") == "0" || isMountPoint("/data") {
		return
	}
	if _, err := os.Stat("/userdata.img"); err != nil {
		return
	}
	_ = os.MkdirAll("/data", 0o771)

	loopPath, cleanup, err := attachLoopDevice("/userdata.img")
	if err != nil {
		fmt.Fprintf(os.Stderr, "attach loop for userdata failed: %v\n", err)
		return
	}

	mounted := false
	defer func() {
		if !mounted {
			cleanup()
		}
	}()

	flags := uintptr(syscall.MS_NOSUID | syscall.MS_NODEV | syscall.MS_NOATIME)
	if err := syscall.Mount(loopPath, "/data", "ext4", flags, "rw"); err != nil {
		fmt.Fprintf(os.Stderr, "mount userdata %s on /data failed: %v\n", loopPath, err)
		return
	}
	mounted = true
	_ = setLoopAutoClearForPath(loopPath, "/userdata.img")
	_ = os.Chmod("/data", 0o771)
	_ = os.Chown("/data", 1000, 1000)
	fmt.Fprintf(os.Stderr, "mounted /userdata.img via %s on /data\n", loopPath)
}

func attachLoopDevice(imagePath string) (string, func(), error) {
	imageFile, err := os.OpenFile(imagePath, os.O_RDWR, 0)
	if err != nil {
		return "", func() {}, err
	}

	start, err := nextFreeLoopIndex()
	if err != nil {
		start = 0
	}

	if start < 0 {
		start = 0
	}
	scanCount := parseInt(getenv("MYT_LOOP_SCAN_COUNT", "512"), 512)
	if scanCount < 64 {
		scanCount = 64
	}

	var lastErr error
	for offset := 0; offset < scanCount; offset++ {
		index := start + offset
		loopPath := fmt.Sprintf("/dev/loop%d", index)
		if err := ensureBlockDevice(loopPath, 7, uint32(index)); err != nil {
			lastErr = fmt.Errorf("%s: %w", loopPath, err)
			continue
		}
		loopFile, err := os.OpenFile(loopPath, os.O_RDWR, 0)
		if err != nil {
			lastErr = fmt.Errorf("%s: %w", loopPath, err)
			continue
		}

		if err := ioctl(loopFile.Fd(), loopSetFd, imageFile.Fd()); err != nil {
			_ = loopFile.Close()
			if errors.Is(err, syscall.EBUSY) {
				lastErr = err
				continue
			}
			lastErr = fmt.Errorf("%s LOOP_SET_FD: %w", loopPath, err)
			continue
		}

		_ = loopFile.Close()
		_ = imageFile.Close()
		return loopPath, func() {
			clearLoopDevice(loopPath)
		}, nil
	}

	_ = imageFile.Close()
	if lastErr == nil {
		lastErr = errors.New("no free loop device found")
	}
	return "", func() {}, lastErr
}

func nextFreeLoopIndex() (int, error) {
	if err := ensureCharDevice("/dev/loop-control", 10, 237); err != nil {
		return -1, err
	}
	file, err := os.OpenFile("/dev/loop-control", os.O_RDWR, 0)
	if err != nil {
		return -1, err
	}
	defer file.Close()

	value, _, errno := syscall.Syscall(syscall.SYS_IOCTL, file.Fd(), loopCtlGetFree, 0)
	if errno != 0 {
		return -1, errno
	}
	return int(value), nil
}

func setLoopAutoClear(fd uintptr, imagePath string) error {
	info := loopInfo64{Flags: loFlagsAutoClear}
	copy(info.FileName[:], imagePath)
	return ioctl(fd, loopSetStatus64, uintptr(unsafe.Pointer(&info)))
}

func setLoopAutoClearForPath(loopPath string, imagePath string) error {
	file, err := os.OpenFile(loopPath, os.O_RDWR, 0)
	if err != nil {
		return err
	}
	defer file.Close()
	return setLoopAutoClear(file.Fd(), imagePath)
}

func clearLoopDevice(loopPath string) {
	file, err := os.OpenFile(loopPath, os.O_RDWR, 0)
	if err != nil {
		return
	}
	defer file.Close()
	_ = ioctl(file.Fd(), loopClrFd, 0)
}

func ensureBlockDevice(path string, major uint32, minor uint32) error {
	return ensureDevice(path, syscall.S_IFBLK|0o600, major, minor)
}

func ensureCharDevice(path string, major uint32, minor uint32) error {
	return ensureDevice(path, syscall.S_IFCHR|0o600, major, minor)
}

func ensureDevice(path string, mode uint32, major uint32, minor uint32) error {
	if _, err := os.Stat(path); err == nil {
		return nil
	}
	if err := os.MkdirAll("/dev", 0o755); err != nil {
		return err
	}
	if err := syscall.Mknod(path, mode, int(mkdev(major, minor))); err != nil && !errors.Is(err, syscall.EEXIST) {
		return err
	}
	return nil
}

func mkdev(major uint32, minor uint32) uint64 {
	return (uint64(major&0xfff) << 8) | uint64(minor&0xff) | (uint64(minor&0xfff00) << 12)
}

func ioctl(fd uintptr, request uintptr, arg uintptr) error {
	_, _, errno := syscall.Syscall(syscall.SYS_IOCTL, fd, request, arg)
	if errno != 0 {
		return errno
	}
	return nil
}

func isMountPoint(path string) bool {
	data, err := os.ReadFile("/proc/mounts")
	if err != nil {
		return false
	}
	for _, line := range strings.Split(string(data), "\n") {
		fields := strings.Fields(line)
		if len(fields) >= 2 && fields[1] == path {
			return true
		}
	}
	return false
}

func startStorageKeeper() {
	self, err := os.Executable()
	if err != nil || self == "" {
		self = "/init"
	}
	cmd := exec.Command(self)
	cmd.Env = append(os.Environ(), "MYT_STORAGE_KEEPER_CHILD=1")
	cmd.Stdout = openLog("/data/local/tmp/myt-storage-keeper.log")
	cmd.Stderr = cmd.Stdout
	_ = cmd.Start()
}

func startRuntimeFixKeeper() {
	self, err := os.Executable()
	if err != nil || self == "" {
		self = "/init"
	}
	stageDir := getenv("MYT_RUNTIME_FIX_STAGE_DIR", "/dev/myt-v3-runtime")
	stagePath := getenv("MYT_RUNTIME_FIX_PATH", stageDir+"/myt-v3-runtime-fix.sh")
	phoneBaselinePath := phoneBaselineStagePath(stageDir)
	_ = os.MkdirAll(stageDir, 0o755)
	log := openLog(stageDir + "/runtime-fix-keeper.log")
	fmt.Fprintf(log, "starting runtime fix keeper self=%s stage=%s phone_baseline=%s\n", self, stagePath, phoneBaselinePath)
	scriptData := readRuntimeFixScript()
	phoneBaselineData := readPhoneBaselineScript()
	stageRuntimeFixScriptData(stagePath, scriptData)
	stagePhoneBaselineScriptData(phoneBaselinePath, phoneBaselineData)
	ensureRuntimeFixProcMount(stageDir, log)
	installRuntimeFixBootHooks(stagePath, log)

	cmd := exec.Command(self)
	childEnv := append(os.Environ(),
		"MYT_RUNTIME_FIX_CHILD=1",
		"MYT_RUNTIME_FIX_PATH="+stagePath,
		"MYT_RUNTIME_FIX_STAGE_DIR="+stageDir,
		"MYT_PHONE_BASELINE_PATH="+phoneBaselinePath,
	)
	if len(scriptData) > 0 {
		childEnv = append(childEnv, "MYT_RUNTIME_FIX_CONTENT_B64="+base64.StdEncoding.EncodeToString(scriptData))
	}
	if len(phoneBaselineData) > 0 {
		childEnv = append(childEnv, "MYT_PHONE_BASELINE_CONTENT_B64="+base64.StdEncoding.EncodeToString(phoneBaselineData))
	}
	cmd.Env = childEnv
	cmd.Stdout = log
	cmd.Stderr = cmd.Stdout
	if err := cmd.Start(); err != nil {
		fmt.Fprintf(log, "start runtime fix keeper failed: %v\n", err)
		return
	}
	fmt.Fprintf(log, "runtime fix keeper pid=%d\n", cmd.Process.Pid)
}

func startXHSPreloadKeeper() {
	apk := getenv("MYT_XHS_PRELOAD_APK", "/usr/local/share/myt-preload/Xiaohongshu.apk")
	if _, err := os.Stat(apk); err != nil {
		return
	}
	self, err := os.Executable()
	if err != nil || self == "" {
		self = "/init"
	}
	stageDir := getenv("MYT_RUNTIME_FIX_STAGE_DIR", "/dev/myt-v3-runtime")
	_ = os.MkdirAll(stageDir, 0o755)
	log := openLog(stageDir + "/xhs-preload-keeper.log")
	stagedApk := getenv("MYT_XHS_PRELOAD_STAGE_APK", stageDir+"/Xiaohongshu.apk")
	if err := copyFile(apk, stagedApk, 0o644); err != nil {
		fmt.Fprintf(log, "stage xhs preload apk failed src=%s dst=%s err=%v\n", apk, stagedApk, err)
		return
	}
	cmd := exec.Command(self)
	cmd.Env = append(os.Environ(),
		"MYT_XHS_PRELOAD_CHILD=1",
		"MYT_XHS_PRELOAD_STAGE_APK="+stagedApk,
		"MYT_RUNTIME_FIX_STAGE_DIR="+stageDir,
	)
	cmd.Stdout = log
	cmd.Stderr = cmd.Stdout
	if err := cmd.Start(); err != nil {
		fmt.Fprintf(log, "start xhs preload keeper failed: %v\n", err)
		return
	}
	fmt.Fprintf(log, "xhs preload keeper pid=%d apk=%s\n", cmd.Process.Pid, stagedApk)
}

func runXHSPreloadKeeper() {
	stageDir := getenv("MYT_RUNTIME_FIX_STAGE_DIR", "/dev/myt-v3-runtime")
	apkPath := getenv("MYT_XHS_PRELOAD_STAGE_APK", stageDir+"/Xiaohongshu.apk")
	packageName := getenv("MYT_XHS_PRELOAD_PACKAGE", "com.xingin.xhs")
	log := openLog(stageDir + "/xhs-preload-keeper.log")
	deadline := time.Now().Add(time.Duration(parseInt(getenv("MYT_XHS_PRELOAD_KEEPER_SECONDS", "900"), 900)) * time.Second)
	loop := 0
	for time.Now().Before(deadline) {
		loop++
		if !pathExists(apkPath) {
			fmt.Fprintf(log, "xhs preload apk missing path=%s\n", apkPath)
			return
		}
		ensureRuntimeFixProcMount(stageDir, log)
		target, probe, ok := findRuntimeFixTarget()
		if !ok {
			if loop == 1 || loop%10 == 0 {
				fmt.Fprintf(log, "waiting for android runtime loop=%d probe=%s\n", loop, probe)
			}
			time.Sleep(2 * time.Second)
			continue
		}
		if err := stageXHSPreloadApkForTarget(target, apkPath); err != nil {
			fmt.Fprintf(log, "stage xhs apk for target failed pid=%s root=%s err=%v\n", target.pid, target.root, err)
			time.Sleep(2 * time.Second)
			continue
		}
		cmd := xhsPreloadTargetCommand(target, apkPath, packageName)
		cmd.Stdout = openLog(stageDir + "/xhs-preload-install.log")
		cmd.Stderr = cmd.Stdout
		fmt.Fprintf(log, "running xhs preload target_pid=%s target_comm=%s root=%s apk=%s\n", target.pid, target.comm, target.root, apkPath)
		if err := cmd.Run(); err != nil {
			fmt.Fprintf(log, "xhs preload install failed pid=%s err=%v\n", target.pid, err)
			time.Sleep(5 * time.Second)
			continue
		}
		fmt.Fprintf(log, "xhs preload install finished package=%s\n", packageName)
		return
	}
	fmt.Fprintf(log, "xhs preload keeper deadline reached\n")
}

func prepareRuntimeFixArtifacts() {
	stageDir := getenv("MYT_RUNTIME_FIX_STAGE_DIR", "/dev/myt-v3-runtime")
	stagePath := getenv("MYT_RUNTIME_FIX_PATH", stageDir+"/myt-v3-runtime-fix.sh")
	phoneBaselinePath := phoneBaselineStagePath(stageDir)
	_ = os.MkdirAll(stageDir, 0o755)
	log := openLog(stageDir + "/runtime-fix-bootstrap.log")
	scriptData := readRuntimeFixScript()
	phoneBaselineData := readPhoneBaselineScript()
	stageRuntimeFixScriptData(stagePath, scriptData)
	stagePhoneBaselineScriptData(phoneBaselinePath, phoneBaselineData)
	installDataLocalRuntimeFixHooks(scriptData, phoneBaselineData, log)
	installRuntimeFixBootHooks(stagePath, log)
}

func installDataLocalRuntimeFixHooks(scriptData []byte, phoneBaselineData []byte, log *os.File) {
	if getenv("MYT_DATA_LOCAL_RUNTIME_FIX_HOOK", "1") == "0" {
		return
	}
	if _, err := os.Stat("/data"); err != nil {
		fmt.Fprintf(log, "skip data-local runtime hook: /data unavailable err=%v\n", err)
		return
	}
	if len(scriptData) > 0 {
		writeDataLocalRuntimeFile("/data/local/myt-v3-runtime-fix.sh", scriptData, 0o755, log)
	}
	if len(phoneBaselineData) > 0 {
		writeDataLocalRuntimeFile("/data/local/myt-phone-baseline.sh", phoneBaselineData, 0o755, log)
	}
	if runnerData := readOptionalFile(getenv("MYT_DATA_LOCAL_RUNTIME_RUNNER_SRC", "/usr/local/bin/myt-v3-runtime-runner.sh")); len(runnerData) > 0 {
		writeDataLocalRuntimeFile("/data/local/myt-v3-runtime-runner.sh", runnerData, 0o755, log)
	} else {
		writeDataLocalRuntimeFile("/data/local/myt-v3-runtime-runner.sh", []byte(dataLocalRuntimeRunnerScript), 0o755, log)
	}
	if bootHookData := readOptionalFile(getenv("MYT_DATA_LOCAL_BOOT_HOOK_SRC", "/usr/local/bin/myt-v3-runtime-boot.sh")); len(bootHookData) > 0 {
		writeDataLocalRuntimeFile("/data/local/boot.sh", bootHookData, 0o755, log)
	} else {
		writeDataLocalRuntimeFile("/data/local/boot.sh", []byte(dataLocalRuntimeBootHookScript), 0o755, log)
	}
}

func writeDataLocalRuntimeFile(path string, data []byte, mode os.FileMode, log *os.File) {
	if len(data) == 0 {
		return
	}
	existing, err := os.ReadFile(path)
	if err == nil && string(existing) == string(data) {
		_ = os.Chmod(path, mode)
		return
	}
	if err := ensureDir(dirName(path), 0o755); err != nil {
		fmt.Fprintf(log, "create data-local runtime hook dir failed path=%s err=%v\n", path, err)
		return
	}
	if err := os.WriteFile(path, data, mode); err != nil {
		fmt.Fprintf(log, "write data-local runtime hook failed path=%s err=%v\n", path, err)
		return
	}
	_ = os.Chmod(path, mode)
	fmt.Fprintf(log, "installed data-local runtime hook path=%s\n", path)
}

func installAndroidInitRuntimeFix() {
	if getenv("MYT_ANDROID_INIT_RUNTIME_FIX", "1") == "0" {
		return
	}
	stageDir := getenv("MYT_RUNTIME_FIX_STAGE_DIR", "/dev/myt-v3-runtime")
	stagePath := getenv("MYT_RUNTIME_FIX_PATH", stageDir+"/myt-v3-runtime-fix.sh")
	rcPath := stageDir + "/myt-v3-runtime.rc"
	systemRcPath := getenv("MYT_ANDROID_INIT_SYSTEM_RC_PATH", "/system/etc/init/myt-v3-runtime-fix.rc")
	initEnvPath := getenv("MYT_ANDROID_INIT_RC_PATH", "/init.rc")
	stagedInitEnvPath := stageDir + "/init.rc"
	log := openLog(stageDir + "/runtime-fix-bootstrap.log")

	_ = os.MkdirAll(stageDir, 0o755)
	rc := androidInitRuntimeFixRc(stagePath)
	if err := os.WriteFile(rcPath, []byte(rc), 0o644); err != nil {
		fmt.Fprintf(log, "write android init runtime rc failed path=%s err=%v\n", rcPath, err)
		return
	}
	installAndroidInitSystemRc(systemRcPath, rc, stageDir, log)

	existing, err := os.ReadFile(initEnvPath)
	if err != nil {
		fmt.Fprintf(log, "read %s for android init runtime fix failed: %v\n", initEnvPath, err)
		return
	}
	if strings.Contains(string(existing), "MYT_V3_RUNTIME_ANDROID_INIT") {
		fmt.Fprintf(log, "android init runtime fix already present in %s\n", initEnvPath)
		return
	}
	merged := strings.TrimRight(string(existing), "\n") + "\n\n" + rc
	if err := os.WriteFile(stagedInitEnvPath, []byte(merged), 0o644); err != nil {
		fmt.Fprintf(log, "write staged android init rc failed path=%s err=%v\n", stagedInitEnvPath, err)
		return
	}
	if err := syscall.Mount(stagedInitEnvPath, initEnvPath, "", uintptr(syscall.MS_BIND), ""); err != nil {
		fmt.Fprintf(log, "bind staged android init rc failed source=%s target=%s err=%v\n", stagedInitEnvPath, initEnvPath, err)
		return
	}
	fmt.Fprintf(log, "installed android init runtime fix source=%s target=%s rc=%s script=%s\n", stagedInitEnvPath, initEnvPath, rcPath, stagePath)
}

func installAndroidInitSystemRc(systemRcPath string, rc string, stageDir string, log *os.File) {
	if strings.TrimSpace(systemRcPath) == "" || !strings.HasPrefix(systemRcPath, "/") {
		return
	}
	if !pathExists("/system/bin/sh") {
		fmt.Fprintf(log, "skip android init system rc path=%s: /system/bin/sh not ready\n", systemRcPath)
		return
	}
	if err := ensureDir(dirName(systemRcPath), 0o755); err != nil {
		fmt.Fprintf(log, "create android init system rc dir failed path=%s err=%v\n", systemRcPath, err)
		return
	}
	if existing, err := os.ReadFile(systemRcPath); err == nil && strings.Contains(string(existing), "MYT_V3_RUNTIME_ANDROID_INIT") {
		fmt.Fprintf(log, "android init system rc already present path=%s\n", systemRcPath)
		return
	}
	stagedSystemRcPath := stageDir + "/myt-v3-runtime-fix.rc"
	if err := os.WriteFile(stagedSystemRcPath, []byte(rc), 0o644); err != nil {
		fmt.Fprintf(log, "write staged android init system rc failed path=%s err=%v\n", stagedSystemRcPath, err)
		return
	}
	if err := os.WriteFile(systemRcPath, []byte(rc), 0o644); err == nil {
		fmt.Fprintf(log, "installed android init system rc path=%s script=%s\n", systemRcPath, getenv("MYT_RUNTIME_FIX_PATH", stageDir+"/myt-v3-runtime-fix.sh"))
		return
	}
	if err := syscall.Mount(stagedSystemRcPath, systemRcPath, "", uintptr(syscall.MS_BIND), ""); err != nil {
		fmt.Fprintf(log, "bind android init system rc failed source=%s target=%s err=%v\n", stagedSystemRcPath, systemRcPath, err)
		return
	}
	fmt.Fprintf(log, "bound android init system rc source=%s target=%s\n", stagedSystemRcPath, systemRcPath)
}

func androidInitRuntimeFixRc(scriptPath string) string {
	phoneBaseline := "1"
	if getenv("MYT_PREINIT_PHONE_BASELINE", "1") == "0" {
		phoneBaseline = "0"
	}
	xhsPushPortGuard := "1"
	if getenv("MYT_PREINIT_XHS_PUSH_PORT_GUARD", "1") == "0" {
		xhsPushPortGuard = "0"
	}
	xhsComponentBaseline := "1"
	if getenv("MYT_PREINIT_XHS_COMPONENT_BASELINE", "1") == "0" {
		xhsComponentBaseline = "0"
	}
	xhsMediaAccessBaseline := "1"
	if getenv("MYT_PREINIT_XHS_MEDIA_ACCESS_BASELINE", "1") == "0" {
		xhsMediaAccessBaseline = "0"
	}
	xhsContextAccessBaseline := "1"
	if getenv("MYT_PREINIT_XHS_CONTEXT_ACCESS_BASELINE", "1") == "0" {
		xhsContextAccessBaseline = "0"
	}
	xhsResidueCleanup := "1"
	if getenv("MYT_PREINIT_XHS_MEDIA_RESIDUE_CLEANUP", "1") == "0" {
		xhsResidueCleanup = "0"
	}
	return fmt.Sprintf(`# MYT_V3_RUNTIME_ANDROID_INIT

on early-init
    mkdir /dev/myt-v3-runtime 0755 root root
    setprop persist.myt.cpufreq_whole_tree 0
    setprop persist.myt.phone_baseline %s
    setprop persist.myt.mobile_data_baseline 1
    setprop persist.myt.device_name_baseline 1
    setprop persist.myt.ntp_direct_route 1
    setprop persist.myt.runtime_identity_watch 1
    setprop persist.myt.runtime_fix_supervise_passes 21600
    setprop persist.myt.runtime_fix_supervise_interval 4
    setprop persist.myt.xhs_push_port_guard %s
    setprop persist.myt.xhs_component_baseline %s
    setprop persist.myt.xhs_media_access_baseline %s
    setprop persist.myt.xhs_context_access_baseline %s
    setprop persist.myt.xhs_media_residue_cleanup %s

on property:init.svc.zygote=running
    setprop persist.myt.cpufreq_whole_tree 0
    setprop persist.myt.mobile_data_baseline 1

on property:init.svc.adbd=running
    setprop persist.myt.cpufreq_whole_tree 0
    setprop persist.myt.mobile_data_baseline 1

on property:sys.boot_completed=1
    setprop persist.myt.phone_baseline %s
    setprop persist.myt.mobile_data_baseline 1
    setprop persist.myt.device_name_baseline 1
    setprop persist.myt.ntp_direct_route 1
    setprop persist.myt.runtime_identity_watch 1
    setprop persist.myt.xhs_push_port_guard %s
    setprop persist.myt.xhs_component_baseline %s
    setprop persist.myt.xhs_media_access_baseline %s
    setprop persist.myt.xhs_context_access_baseline %s
    setprop persist.myt.xhs_media_residue_cleanup %s
`, phoneBaseline, xhsPushPortGuard, xhsComponentBaseline, xhsMediaAccessBaseline, xhsContextAccessBaseline, xhsResidueCleanup,
		phoneBaseline, xhsPushPortGuard, xhsComponentBaseline, xhsMediaAccessBaseline, xhsContextAccessBaseline, xhsResidueCleanup)
}

func readRuntimeFixScript() []byte {
	source := getenv("MYT_RUNTIME_FIX_SRC", "/usr/local/bin/myt-v3-runtime-fix.sh")
	data, err := os.ReadFile(source)
	if err != nil {
		fmt.Fprintf(os.Stderr, "read runtime fix %s failed: %v\n", source, err)
		return nil
	}
	return data
}

func readPhoneBaselineScript() []byte {
	source := getenv("MYT_PHONE_BASELINE_SRC", "/system/bin/myt-phone-baseline.sh")
	data, err := os.ReadFile(source)
	if err != nil {
		fmt.Fprintf(os.Stderr, "read phone baseline %s failed: %v\n", source, err)
		return nil
	}
	return data
}

func phoneBaselineStagePath(stageDir string) string {
	return getenv("MYT_PHONE_BASELINE_PATH", stageDir+"/myt-phone-baseline.sh")
}

func stageRuntimeFixScript(stagePath string) {
	if encoded := os.Getenv("MYT_RUNTIME_FIX_CONTENT_B64"); encoded != "" {
		if data, err := base64.StdEncoding.DecodeString(encoded); err == nil {
			stageRuntimeFixScriptData(stagePath, data)
			return
		}
	}
	stageRuntimeFixScriptData(stagePath, readRuntimeFixScript())
}

func stagePhoneBaselineScript(stagePath string) {
	if encoded := os.Getenv("MYT_PHONE_BASELINE_CONTENT_B64"); encoded != "" {
		if data, err := base64.StdEncoding.DecodeString(encoded); err == nil {
			stagePhoneBaselineScriptData(stagePath, data)
			return
		}
	}
	stagePhoneBaselineScriptData(stagePath, readPhoneBaselineScript())
}

func stageRuntimeFixScriptData(stagePath string, data []byte) {
	if len(data) == 0 {
		return
	}
	_ = os.MkdirAll(dirName(stagePath), 0o755)
	if err := os.WriteFile(stagePath, data, 0o755); err != nil {
		fmt.Fprintf(os.Stderr, "stage runtime fix %s failed: %v\n", stagePath, err)
	}
}

func stagePhoneBaselineScriptData(stagePath string, data []byte) {
	if len(data) == 0 {
		return
	}
	_ = os.MkdirAll(dirName(stagePath), 0o755)
	if err := os.WriteFile(stagePath, data, 0o755); err != nil {
		fmt.Fprintf(os.Stderr, "stage phone baseline %s failed: %v\n", stagePath, err)
	}
}

func installRuntimeFixBootHooks(scriptPath string, log *os.File) {
	hook := runtimeFixBootHook(scriptPath)
	for _, path := range runtimeFixBootHookPaths() {
		changed, err := installRuntimeFixBootHook(path, hook)
		if err != nil {
			target, probe, ok := findRuntimeFixTarget()
			if !ok {
				fmt.Fprintf(log, "install runtime fix boot hook failed path=%s err=%v probe=%s\n", path, err, probe)
				continue
			}
			targetPath := target.root + path
			targetChanged, targetErr := installRuntimeFixBootHook(targetPath, hook)
			if targetErr != nil {
				fmt.Fprintf(log, "install runtime fix boot hook failed path=%s err=%v target_path=%s target_err=%v probe=%s\n", path, err, targetPath, targetErr, probe)
				continue
			}
			changed = targetChanged
			fmt.Fprintf(log, "installed runtime fix boot hook via target path=%s target_pid=%s target_path=%s script=%s\n", path, target.pid, targetPath, scriptPath)
		}
		if changed {
			fmt.Fprintf(log, "installed runtime fix boot hook path=%s script=%s\n", path, scriptPath)
		}
	}
}

func runtimeFixBootHookPaths() []string {
	value := strings.TrimSpace(getenv("MYT_RUNTIME_FIX_BOOT_HOOKS", ""))
	if value == "" || value == "0" {
		return nil
	}
	return strings.FieldsFunc(value, func(r rune) bool {
		return r == ',' || r == ':' || r == ';' || r == ' ' || r == '\t' || r == '\n'
	})
}

func installRuntimeFixBootHook(path string, hook string) (bool, error) {
	if strings.TrimSpace(path) == "" {
		return false, nil
	}
	if err := ensureDir(dirName(path), 0o755); err != nil {
		return false, err
	}
	if existing, err := os.ReadFile(path); err == nil {
		if string(existing) == hook {
			_ = os.Chmod(path, 0o755)
			return false, nil
		}
		if !strings.Contains(string(existing), "MYT_V3_RUNTIME_FIX_BOOT_HOOK") {
			backupPath := path + ".myt-original"
			if !pathExists(backupPath) {
				if err := os.Rename(path, backupPath); err != nil {
					return false, err
				}
			}
		}
	}
	if err := os.WriteFile(path, []byte(hook), 0o755); err != nil {
		return false, err
	}
	_ = os.Chmod(path, 0o755)
	return true, nil
}

func runtimeFixBootHook(scriptPath string) string {
	return fmt.Sprintf(`#!/system/bin/sh
# MYT_V3_RUNTIME_FIX_BOOT_HOOK
RUNTIME_DIR="/dev/myt-v3-runtime"
SCRIPT=%q
LOG="$RUNTIME_DIR/runtime-fix-boot-hook.log"
SUPERVISE_LOG="$RUNTIME_DIR/runtime-fix-supervise.log"
LOCK="$RUNTIME_DIR/boot-hook.lock"
SELF="$0"
ORIGINAL="${SELF}.myt-original"

/system/bin/mkdir -p "$RUNTIME_DIR" /data/local/tmp/myt-agent-state 2>/dev/null || true
echo "$(/system/bin/date '+%%Y-%%m-%%d %%H:%%M:%%S' 2>/dev/null) boot hook invoked args=$*" >> "$LOG" 2>/dev/null || true

if [ -f "$ORIGINAL" ]; then
  /system/bin/sh "$ORIGINAL" "$@" >> "$LOG" 2>&1 &
fi

if /system/bin/mkdir "$LOCK" 2>/dev/null; then
  (
    i=0
    while [ "$i" -lt 120 ]; do
      [ -x "$SCRIPT" ] && break
      /system/bin/sleep 1
      i=$((i + 1))
    done
    if [ ! -x "$SCRIPT" ]; then
      echo "$(/system/bin/date '+%%Y-%%m-%%d %%H:%%M:%%S' 2>/dev/null) runtime fix script missing: $SCRIPT" >> "$LOG" 2>/dev/null || true
      exit 0
    fi
    echo "$(/system/bin/date '+%%Y-%%m-%%d %%H:%%M:%%S' 2>/dev/null) starting runtime fix supervise" >> "$LOG" 2>/dev/null || true
    /system/bin/sh "$SCRIPT" supervise >> "$SUPERVISE_LOG" 2>&1
    rc=$?
    echo "$(/system/bin/date '+%%Y-%%m-%%d %%H:%%M:%%S' 2>/dev/null) runtime fix supervise exited rc=$rc" >> "$LOG" 2>/dev/null || true
  ) &
else
  echo "$(/system/bin/date '+%%Y-%%m-%%d %%H:%%M:%%S' 2>/dev/null) runtime fix supervise already locked" >> "$LOG" 2>/dev/null || true
fi
exit 0
`, scriptPath)
}

const dataLocalRuntimeBootHookScript = `#!/system/bin/sh
# MYT_V3_RUNTIME_FIX_DATA_BOOT_HOOK
LOG=/data/local/tmp/myt-v3-runtime-fix-boot-hook.log
SCRIPT=/data/local/myt-v3-runtime-fix.sh
RUNNER=/data/local/myt-v3-runtime-runner.sh

/system/bin/mkdir -p /data/local/tmp /data/local/tmp/myt-agent-state 2>/dev/null || true
echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) data-local boot hook invoked args=$*" >> "$LOG" 2>/dev/null || true

i=0
while [ "$i" -lt 120 ]; do
  if [ "$(/system/bin/getprop sys.boot_completed 2>/dev/null)" = "1" ] && { [ -x "$SCRIPT" ] || [ -x "$RUNNER" ]; }; then
    break
  fi
  /system/bin/sleep 1
  i=$((i + 1))
done

  if [ -x "$RUNNER" ]; then
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) data-local boot hook starting runner=$RUNNER" >> "$LOG" 2>/dev/null || true
  before_size=0
  if [ -e /data/local/tmp/myt-v3-runtime-fix-runner.log ]; then
    before_size="$(/system/bin/wc -c /data/local/tmp/myt-v3-runtime-fix-runner.log 2>/dev/null | /system/bin/awk '{print $1}')"
  fi
  attempt=1
  while [ "$attempt" -le 12 ]; do
    if [ -x /system/bin/sdsh ]; then
      echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) data-local boot hook dispatching runner via sdsh attempt=$attempt" >> "$LOG" 2>/dev/null || true
      /system/bin/sdsh -c "/system/bin/sh $RUNNER >> /data/local/tmp/myt-v3-runtime-fix-runner-boot.log 2>&1 &" >> /data/local/tmp/myt-v3-runtime-fix-runner-boot.log 2>&1
    else
      echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) data-local boot hook dispatching runner directly attempt=$attempt" >> "$LOG" 2>/dev/null || true
      /system/bin/sh "$RUNNER" >> /data/local/tmp/myt-v3-runtime-fix-runner-boot.log 2>&1 &
    fi
    /system/bin/sleep 8
    after_size=0
    if [ -e /data/local/tmp/myt-v3-runtime-fix-runner.log ]; then
      after_size="$(/system/bin/wc -c /data/local/tmp/myt-v3-runtime-fix-runner.log 2>/dev/null | /system/bin/awk '{print $1}')"
    fi
    if [ "${after_size:-0}" -gt "${before_size:-0}" ] || [ -d /data/local/tmp/myt-v3-runtime-fix-runner.lock ]; then
      echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) data-local boot hook runner confirmed attempt=$attempt" >> "$LOG" 2>/dev/null || true
      exit 0
    fi
    attempt=$((attempt + 1))
  done
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) data-local boot hook runner dispatch attempts exhausted" >> "$LOG" 2>/dev/null || true
  exit 0
fi

if [ ! -x "$SCRIPT" ]; then
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) data-local boot hook missing script=$SCRIPT" >> "$LOG" 2>/dev/null || true
  exit 0
fi

pass=1
while [ "$pass" -le 3 ]; do
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) data-local boot hook running once pass=$pass script=$SCRIPT" >> "$LOG" 2>/dev/null || true
  /system/bin/sh "$SCRIPT" once >> /data/local/tmp/myt-v3-runtime-fix-boot-once.log 2>&1
  rc=$?
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) data-local boot hook once pass=$pass rc=$rc" >> "$LOG" 2>/dev/null || true
  /system/bin/sleep 4
  pass=$((pass + 1))
done

exit 0
`

const dataLocalRuntimeRunnerScript = `#!/system/bin/sh
# MYT_V3_RUNTIME_FIX_DATA_RUNNER
RUNTIME_DIR=/data/local/tmp/myt-agent-state
LOG=/data/local/tmp/myt-v3-runtime-fix-runner.log
SUPERVISE_LOG=/data/local/tmp/myt-v3-runtime-fix-supervise.log
SCRIPT=/data/local/myt-v3-runtime-fix.sh
LOCK=/data/local/tmp/myt-v3-runtime-fix-runner.lock

/system/bin/mkdir -p "$RUNTIME_DIR" /data/local/tmp 2>/dev/null || true
echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) runner invoked pid=$$" >> "$LOG" 2>/dev/null || true

run_once_repair() {
  reason="$1"
  if [ ! -x "$SCRIPT" ]; then
    echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) runner once skipped missing script reason=$reason script=$SCRIPT" >> "$LOG" 2>/dev/null || true
    return 0
  fi
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) runner running once repair reason=$reason script=$SCRIPT" >> "$LOG" 2>/dev/null || true
  MYT_AGENT_STATE_DIR="$RUNTIME_DIR" \
  MYT_DISABLE_CPUFREQ_WHOLE_TREE=1 \
  MYT_PHONE_BASELINE_DISABLED=1 \
  MYT_XHS_BASELINES_DISABLED=1 \
  MYT_PHONE_BASELINE_SCRIPT=/data/local/myt-phone-baseline.sh \
  MYT_PHONE_BASELINE_SCRIPT_CANDIDATES="/data/local/myt-phone-baseline.sh /dev/myt-v3-runtime/myt-phone-baseline.sh /system/bin/myt-phone-baseline.sh /data/local/tmp/myt-phone-baseline.sh" \
  /system/bin/sh "$SCRIPT" once >> "$SUPERVISE_LOG" 2>&1
  rc=$?
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) runner once repair reason=$reason rc=$rc" >> "$LOG" 2>/dev/null || true
}

if ! /system/bin/mkdir "$LOCK" 2>/dev/null; then
  lock_pid=""
  [ -r "$LOCK/pid" ] && lock_pid="$(/system/bin/cat "$LOCK/pid" 2>/dev/null)"
  if [ -n "$lock_pid" ] && /system/bin/kill -0 "$lock_pid" 2>/dev/null; then
    echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) runner already locked active_pid=$lock_pid" >> "$LOG" 2>/dev/null || true
    run_once_repair "active-lock"
    exit 0
  fi
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) runner removing stale lock pid=$lock_pid" >> "$LOG" 2>/dev/null || true
  /system/bin/rm -rf "$LOCK" 2>/dev/null || true
  if ! /system/bin/mkdir "$LOCK" 2>/dev/null; then
    echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) runner lock reacquire failed" >> "$LOG" 2>/dev/null || true
    run_once_repair "reacquire-failed"
    exit 0
  fi
fi
echo "$$" > "$LOCK/pid" 2>/dev/null || true

i=0
while [ "$i" -lt 120 ]; do
  if [ "$(/system/bin/getprop sys.boot_completed 2>/dev/null)" = "1" ] && [ -x "$SCRIPT" ]; then
    break
  fi
  /system/bin/sleep 1
  i=$((i + 1))
done

if [ ! -x "$SCRIPT" ]; then
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) runtime fix script missing: $SCRIPT" >> "$LOG" 2>/dev/null || true
  /system/bin/rmdir "$LOCK" 2>/dev/null || true
  exit 0
fi

echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) starting runtime fix supervise script=$SCRIPT" >> "$LOG" 2>/dev/null || true
  MYT_AGENT_STATE_DIR="$RUNTIME_DIR" \
  MYT_DISABLE_CPUFREQ_WHOLE_TREE=1 \
  MYT_PHONE_BASELINE_DISABLED=1 \
  MYT_XHS_BASELINES_DISABLED=1 \
  MYT_PHONE_BASELINE_SCRIPT=/data/local/myt-phone-baseline.sh \
MYT_PHONE_BASELINE_SCRIPT_CANDIDATES="/data/local/myt-phone-baseline.sh /dev/myt-v3-runtime/myt-phone-baseline.sh /system/bin/myt-phone-baseline.sh /data/local/tmp/myt-phone-baseline.sh" \
/system/bin/sh "$SCRIPT" supervise >> "$SUPERVISE_LOG" 2>&1
rc=$?
echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) runtime fix supervise exited rc=$rc" >> "$LOG" 2>/dev/null || true
/system/bin/rm -rf "$LOCK" 2>/dev/null || true
exit "$rc"
`

func runRuntimeFixKeeper() {
	stageDir := getenv("MYT_RUNTIME_FIX_STAGE_DIR", "/dev/myt-v3-runtime")
	scriptPath := getenv("MYT_RUNTIME_FIX_PATH", stageDir+"/myt-v3-runtime-fix.sh")
	phoneBaselinePath := phoneBaselineStagePath(stageDir)
	keeperLog := openLog(stageDir + "/runtime-fix-keeper.log")
	fmt.Fprintf(keeperLog, "runtime fix keeper child started stage=%s script=%s phone_baseline=%s\n", stageDir, scriptPath, phoneBaselinePath)
	ensureRuntimeFixProcMount(stageDir, keeperLog)
	if err := ensureSupplementaryGroup(androidReadprocGid); err != nil {
		fmt.Fprintf(keeperLog, "runtime fix keeper add readproc group failed gid=%d groups=%s err=%v\n", androidReadprocGid, groupsText(), err)
	} else {
		fmt.Fprintf(keeperLog, "runtime fix keeper groups=%s\n", groupsText())
	}
	deadline := time.Now().Add(time.Duration(parseInt(getenv("MYT_RUNTIME_FIX_KEEPER_SECONDS", "1800"), 1800)) * time.Second)
	loop := 0
	for time.Now().Before(deadline) {
		loop++
		if loop == 1 || loop%5 == 0 {
			ensureRuntimeFixProcMount(stageDir, keeperLog)
		}
		target, probe, ok := findRuntimeFixTarget()
		if !ok {
			if loop == 1 || loop%10 == 0 {
				fmt.Fprintf(keeperLog, "waiting for android runtime shell loop=%d probe=%s\n", loop, probe)
			}
			if pathExists("/system/bin/sh") && pathExists(scriptPath) {
				fmt.Fprintf(keeperLog, "running runtime fix in current namespace script=%s loop=%d probe=%s\n", scriptPath, loop, probe)
				cmd := runtimeFixCurrentNamespaceCommand(scriptPath, phoneBaselinePath)
				cmd.Stdout = openLog(stageDir + "/runtime-fix-supervise.log")
				cmd.Stderr = cmd.Stdout
				if err := cmd.Run(); err != nil {
					fmt.Fprintf(keeperLog, "runtime fix current namespace exited: %v\n", err)
				} else {
					fmt.Fprintf(keeperLog, "runtime fix current namespace supervise finished cleanly\n")
				}
				time.Sleep(5 * time.Second)
				continue
			}
			time.Sleep(1 * time.Second)
			continue
		}
		if _, err := os.Stat(scriptPath); err != nil {
			fmt.Fprintf(keeperLog, "script missing loop=%d path=%s err=%v\n", loop, scriptPath, err)
			stageRuntimeFixScript(scriptPath)
			time.Sleep(1 * time.Second)
			continue
		}
		if _, err := os.Stat(phoneBaselinePath); err != nil {
			fmt.Fprintf(keeperLog, "phone baseline missing loop=%d path=%s err=%v\n", loop, phoneBaselinePath, err)
			stagePhoneBaselineScript(phoneBaselinePath)
		}
		if err := stageRuntimeFixScriptForTarget(target, scriptPath); err != nil {
			fmt.Fprintf(keeperLog, "stage target script failed pid=%s root=%s err=%v\n", target.pid, target.root, err)
			time.Sleep(1 * time.Second)
			continue
		}
		if err := stagePhoneBaselineScriptForTarget(target, phoneBaselinePath); err != nil {
			fmt.Fprintf(keeperLog, "stage target phone baseline failed pid=%s root=%s err=%v\n", target.pid, target.root, err)
			time.Sleep(1 * time.Second)
			continue
		}
		fmt.Fprintf(keeperLog, "running runtime fix target_pid=%s target_comm=%s source=%s root=%s ns=%s script=%s loop=%d\n", target.pid, target.comm, target.source, target.root, target.nsDir, scriptPath, loop)
		cmd := runtimeFixTargetCommand(target, scriptPath, phoneBaselinePath)
		cmd.Stdout = openLog(stageDir + "/runtime-fix-supervise.log")
		cmd.Stderr = cmd.Stdout
		if err := cmd.Run(); err != nil {
			fmt.Fprintf(keeperLog, "runtime fix exited: %v\n", err)
		} else {
			fmt.Fprintf(keeperLog, "runtime fix supervise finished cleanly\n")
		}
		time.Sleep(5 * time.Second)
	}
	fmt.Fprintf(keeperLog, "runtime fix keeper deadline reached\n")
}

func runtimeFixCurrentNamespaceCommand(scriptPath string, phoneBaselinePath string) *exec.Cmd {
	cmd := exec.Command("/system/bin/sh", scriptPath, "supervise")
	cmd.Env = append(filteredEnv(os.Environ(), "MYT_RUNTIME_FIX_CHILD"),
		"MYT_RUNTIME_FIX_PATH="+scriptPath,
		"MYT_PHONE_BASELINE_SCRIPT="+phoneBaselinePath,
	)
	return cmd
}

func runtimeFixTargetCommand(target runtimeFixTarget, scriptPath string, phoneBaselinePath string) *exec.Cmd {
	self, err := os.Executable()
	if err != nil || self == "" {
		self = "/init"
	}
	cmd := exec.Command(self)
	cmd.Env = append(filteredEnv(os.Environ(), "MYT_RUNTIME_FIX_CHILD"),
		"MYT_RUNTIME_FIX_EXEC_CHILD=1",
		"MYT_RUNTIME_FIX_TARGET_PID="+target.pid,
		"MYT_RUNTIME_FIX_TARGET_ROOT="+target.root,
		"MYT_RUNTIME_FIX_TARGET_NS_DIR="+target.nsDir,
		"MYT_RUNTIME_FIX_PATH="+scriptPath,
		"MYT_PHONE_BASELINE_SCRIPT="+phoneBaselinePath,
	)
	return cmd
}

func xhsPreloadTargetCommand(target runtimeFixTarget, apkPath string, packageName string) *exec.Cmd {
	self, err := os.Executable()
	if err != nil || self == "" {
		self = "/init"
	}
	cmd := exec.Command(self)
	cmd.Env = append(filteredEnv(os.Environ(), "MYT_XHS_PRELOAD_CHILD"),
		"MYT_XHS_PRELOAD_EXEC_CHILD=1",
		"MYT_XHS_PRELOAD_TARGET_PID="+target.pid,
		"MYT_XHS_PRELOAD_TARGET_ROOT="+target.root,
		"MYT_XHS_PRELOAD_TARGET_NS_DIR="+target.nsDir,
		"MYT_XHS_PRELOAD_STAGE_APK="+apkPath,
		"MYT_XHS_PRELOAD_PACKAGE="+packageName,
	)
	return cmd
}

func applyRuntimeFixAndroidProperties() {
	if os.Getenv("MYT_DISABLE_CPUFREQ_WHOLE_TREE") == "1" {
		_ = exec.Command("/system/bin/setprop", "persist.myt.cpufreq_whole_tree", "0").Run()
	}
}

func runRuntimeFixExecChild() {
	pid := os.Getenv("MYT_RUNTIME_FIX_TARGET_PID")
	scriptPath := getenv("MYT_RUNTIME_FIX_PATH", "/dev/myt-v3-runtime/myt-v3-runtime-fix.sh")
	if pid == "" || !isDigits(pid) {
		fmt.Fprintf(os.Stderr, "missing runtime fix target pid\n")
		os.Exit(2)
	}
	rootPath := getenv("MYT_RUNTIME_FIX_TARGET_ROOT", "/proc/"+pid+"/root")
	nsDir := getenv("MYT_RUNTIME_FIX_TARGET_NS_DIR", "/proc/"+pid+"/ns")
	_ = ensureSupplementaryGroup(androidReadprocGid)
	if err := enterProcessRuntime(rootPath, nsDir); err != nil {
		fmt.Fprintf(os.Stderr, "enter android runtime pid=%s root=%s ns=%s failed: %v\n", pid, rootPath, nsDir, err)
		os.Exit(3)
	}
	if _, err := os.Stat("/system/bin/sh"); err != nil {
		fmt.Fprintf(os.Stderr, "android shell still missing after setns/chroot: %v\n", err)
		os.Exit(4)
	}
	if _, err := os.Stat(scriptPath); err != nil {
		fmt.Fprintf(os.Stderr, "runtime fix script missing after setns/chroot path=%s err=%v\n", scriptPath, err)
		os.Exit(5)
	}
	applyRuntimeFixAndroidProperties()
	env := filteredEnv(os.Environ(),
		"MYT_RUNTIME_FIX_CHILD",
		"MYT_RUNTIME_FIX_EXEC_CHILD",
		"MYT_RUNTIME_FIX_CONTENT_B64",
		"MYT_RUNTIME_FIX_TARGET_PID",
	)
	if err := syscall.Exec("/system/bin/sh", []string{"/system/bin/sh", scriptPath, "supervise"}, env); err != nil {
		fmt.Fprintf(os.Stderr, "exec runtime fix shell failed: %v\n", err)
		os.Exit(6)
	}
}

func runXHSPreloadExecChild() {
	pid := os.Getenv("MYT_XHS_PRELOAD_TARGET_PID")
	apkPath := getenv("MYT_XHS_PRELOAD_STAGE_APK", "/dev/myt-v3-runtime/Xiaohongshu.apk")
	packageName := getenv("MYT_XHS_PRELOAD_PACKAGE", "com.xingin.xhs")
	if pid == "" || !isDigits(pid) {
		fmt.Fprintf(os.Stderr, "missing xhs preload target pid\n")
		os.Exit(2)
	}
	rootPath := getenv("MYT_XHS_PRELOAD_TARGET_ROOT", "/proc/"+pid+"/root")
	nsDir := getenv("MYT_XHS_PRELOAD_TARGET_NS_DIR", "/proc/"+pid+"/ns")
	_ = ensureSupplementaryGroup(androidReadprocGid)
	if err := enterProcessRuntime(rootPath, nsDir); err != nil {
		fmt.Fprintf(os.Stderr, "enter android runtime for xhs preload pid=%s root=%s ns=%s failed: %v\n", pid, rootPath, nsDir, err)
		os.Exit(3)
	}
	if !waitForAndroidPackageManager(180) {
		fmt.Fprintf(os.Stderr, "android package manager not ready for xhs preload\n")
		os.Exit(4)
	}
	if packageInstalled(packageName) {
		fmt.Printf("xhs preload package already installed: %s\n", packageName)
		return
	}
	if _, err := os.Stat(apkPath); err != nil {
		fmt.Fprintf(os.Stderr, "xhs preload apk missing after chroot path=%s err=%v\n", apkPath, err)
		os.Exit(5)
	}
	out, err := exec.Command("/system/bin/pm", "install", "--user", "0", "-r", apkPath).CombinedOutput()
	fmt.Printf("%s", string(out))
	if err != nil {
		fmt.Fprintf(os.Stderr, "xhs preload pm install failed: %v\n", err)
		os.Exit(6)
	}
	if !packageInstalled(packageName) {
		fmt.Fprintf(os.Stderr, "xhs preload package not installed after pm install: %s\n", packageName)
		os.Exit(7)
	}
	fmt.Printf("xhs preload installed: %s\n", packageName)
}

func findRuntimeFixTarget() (runtimeFixTarget, string, bool) {
	seen := map[string]bool{}
	for _, procBase := range runtimeFixProcBases() {
		for _, pid := range preferredRuntimeFixPids(procBase) {
			key := procBase + "/" + pid
			if seen[key] {
				continue
			}
			seen[key] = true
			if target, ok := runtimeFixTargetForPid(procBase, pid); ok {
				return target, runtimeFixProbeSummary(), true
			}
		}
	}
	return runtimeFixTarget{}, runtimeFixProbeSummary(), false
}

func runtimeFixProcBases() []string {
	procDir := runtimeFixProcDir()
	stageProc := strings.TrimRight(getenv("MYT_RUNTIME_FIX_STAGE_DIR", "/dev/myt-v3-runtime"), "/") + "/proc"
	candidates := []string{
		procDir,
		stageProc,
		"/proc",
		"/proc/1/root/proc",
		"/proc/self/root/proc",
	}
	if extra := strings.TrimSpace(os.Getenv("MYT_RUNTIME_FIX_PROC_BASES")); extra != "" {
		candidates = append(strings.FieldsFunc(extra, func(r rune) bool {
			return r == ',' || r == ':' || r == ';' || r == ' ' || r == '\t' || r == '\n'
		}), candidates...)
	}
	out := []string{}
	seen := map[string]bool{}
	for _, candidate := range candidates {
		if seen[candidate] || !pathExists(candidate) {
			continue
		}
		seen[candidate] = true
		out = append(out, candidate)
	}
	return out
}

func preferredRuntimeFixPids(procBase string) []string {
	pids := []string{"1"}
	entries, err := os.ReadDir(procBase)
	if err != nil {
		return pids
	}
	preferred := []string{}
	other := []string{}
	for _, entry := range entries {
		if !entry.IsDir() || !isDigits(entry.Name()) {
			continue
		}
		pid := entry.Name()
		if pid == "1" {
			continue
		}
		comm := readProcTextAt(procBase, pid, "comm")
		cmdline := strings.ReplaceAll(readProcTextAt(procBase, pid, "cmdline"), "\x00", " ")
		if isPreferredAndroidProcess(comm, cmdline) {
			preferred = append(preferred, pid)
		} else {
			other = append(other, pid)
		}
	}
	pids = append(pids, preferred...)
	pids = append(pids, other...)
	return pids
}

func runtimeFixTargetForPid(procBase string, pid string) (runtimeFixTarget, bool) {
	root := procBase + "/" + pid + "/root"
	nsDir := procBase + "/" + pid + "/ns"
	if !pathExists(root + "/system/bin/sh") {
		return runtimeFixTarget{}, false
	}
	return runtimeFixTarget{
		pid:    pid,
		comm:   strings.TrimSpace(readProcTextAt(procBase, pid, "comm")),
		root:   root,
		nsDir:  nsDir,
		source: procBase,
	}, true
}

func isPreferredAndroidProcess(comm string, cmdline string) bool {
	comm = strings.TrimSpace(comm)
	switch comm {
	case "init", "system_server", "zygote64", "zygote", "adbd":
		return true
	}
	return strings.Contains(cmdline, "/system/bin/app_process") ||
		strings.Contains(cmdline, "system_server") ||
		strings.Contains(cmdline, "/system/bin/adbd")
}

func stageRuntimeFixScriptForTarget(target runtimeFixTarget, scriptPath string) error {
	if target.root == "" {
		return errors.New("missing target root")
	}
	data := readRuntimeFixScriptForStaging()
	if len(data) == 0 {
		return errors.New("missing runtime fix script data")
	}
	targetPath := target.root + scriptPath
	if err := ensureDir(dirName(targetPath), 0o755); err != nil {
		return err
	}
	return os.WriteFile(targetPath, data, 0o755)
}

func stagePhoneBaselineScriptForTarget(target runtimeFixTarget, scriptPath string) error {
	if target.root == "" {
		return errors.New("missing target root")
	}
	data := readPhoneBaselineScriptForStaging()
	if len(data) == 0 {
		return errors.New("missing phone baseline script data")
	}
	targetPath := target.root + scriptPath
	if err := ensureDir(dirName(targetPath), 0o755); err != nil {
		return err
	}
	return os.WriteFile(targetPath, data, 0o755)
}

func stageXHSPreloadApkForTarget(target runtimeFixTarget, apkPath string) error {
	if target.root == "" {
		return errors.New("missing target root")
	}
	data, err := os.ReadFile(apkPath)
	if err != nil {
		return err
	}
	targetPath := target.root + apkPath
	if err := ensureDir(dirName(targetPath), 0o755); err != nil {
		return err
	}
	return os.WriteFile(targetPath, data, 0o644)
}

func readRuntimeFixScriptForStaging() []byte {
	if encoded := os.Getenv("MYT_RUNTIME_FIX_CONTENT_B64"); encoded != "" {
		if data, err := base64.StdEncoding.DecodeString(encoded); err == nil {
			return data
		}
	}
	return readRuntimeFixScript()
}

func readPhoneBaselineScriptForStaging() []byte {
	if encoded := os.Getenv("MYT_PHONE_BASELINE_CONTENT_B64"); encoded != "" {
		if data, err := base64.StdEncoding.DecodeString(encoded); err == nil {
			return data
		}
	}
	return readPhoneBaselineScript()
}

func enterProcessRuntime(rootPath string, nsDir string) error {
	root, err := os.Open(rootPath)
	if err != nil {
		return fmt.Errorf("open target root: %w", err)
	}
	defer root.Close()

	namespaceFiles := []struct {
		name     string
		required bool
	}{
		{name: "mnt", required: true},
		{name: "net", required: false},
	}
	type namespaceHandle struct {
		name     string
		required bool
		file     *os.File
	}
	handles := []namespaceHandle{}
	for _, namespaceFile := range namespaceFiles {
		file, err := os.Open(nsDir + "/" + namespaceFile.name)
		if err != nil {
			if namespaceFile.required {
				return fmt.Errorf("open %s namespace: %w", namespaceFile.name, err)
			}
			fmt.Fprintf(os.Stderr, "open optional %s namespace failed: %v\n", namespaceFile.name, err)
			continue
		}
		defer file.Close()
		handles = append(handles, namespaceHandle{name: namespaceFile.name, required: namespaceFile.required, file: file})
	}

	runtime.LockOSThread()
	if err := unshare(cloneFs); err != nil {
		return fmt.Errorf("unshare CLONE_FS: %w", err)
	}
	for _, handle := range handles {
		if err := setns(handle.file.Fd(), 0); err != nil {
			if handle.required {
				return fmt.Errorf("setns %s: %w", handle.name, err)
			}
			fmt.Fprintf(os.Stderr, "setns optional %s failed: %v\n", handle.name, err)
		}
	}
	if err := root.Chdir(); err != nil {
		return fmt.Errorf("chdir target root: %w", err)
	}
	if err := syscall.Chroot("."); err != nil {
		return fmt.Errorf("chroot target root: %w", err)
	}
	if err := os.Chdir("/"); err != nil {
		return fmt.Errorf("chdir / after chroot: %w", err)
	}
	return nil
}

func runtimeFixProbeSummary() string {
	procDir := runtimeFixProcDir()
	stageProc := strings.TrimRight(getenv("MYT_RUNTIME_FIX_STAGE_DIR", "/dev/myt-v3-runtime"), "/") + "/proc"
	parts := []string{
		"self_mnt=" + readLinkValue("/proc/self/ns/mnt"),
		"pid1_mnt=" + readLinkValue("/proc/1/ns/mnt"),
		"runtime_pid1_mnt=" + readLinkValue(procDir+"/1/ns/mnt"),
		"nested_pid1_mnt=" + readLinkValue("/proc/1/root/proc/1/ns/mnt"),
		"stage_pid1_mnt=" + readLinkValue(stageProc+"/1/ns/mnt"),
		"direct_sh=" + boolText(pathExists("/proc/1/root/system/bin/sh")),
		"runtime_sh=" + boolText(pathExists(procDir+"/1/root/system/bin/sh")),
		"nested_sh=" + boolText(pathExists("/proc/1/root/proc/1/root/system/bin/sh")),
		"stage_sh=" + boolText(pathExists(stageProc+"/1/root/system/bin/sh")),
		"direct_root=" + boolText(pathExists("/proc/1/root")),
		"runtime_root=" + boolText(pathExists(procDir+"/1/root")),
		"nested_root=" + boolText(pathExists("/proc/1/root/proc/1/root")),
		"stage_root=" + boolText(pathExists(stageProc+"/1/root")),
	}
	return strings.Join(parts, " ")
}

func setns(fd uintptr, nstype int) error {
	_, _, errno := syscall.Syscall(syscall.SYS_SETNS, fd, uintptr(nstype), 0)
	if errno != 0 {
		return errno
	}
	return nil
}

func unshare(flags uintptr) error {
	_, _, errno := syscall.Syscall(syscall.SYS_UNSHARE, flags, 0, 0)
	if errno != 0 {
		return errno
	}
	return nil
}

func filteredEnv(env []string, dropKeys ...string) []string {
	drop := map[string]bool{}
	for _, key := range dropKeys {
		drop[key] = true
	}
	out := make([]string, 0, len(env))
	for _, item := range env {
		key, _, _ := strings.Cut(item, "=")
		if drop[key] {
			continue
		}
		out = append(out, item)
	}
	return out
}

func ensureSupplementaryGroup(gid int) error {
	groups, err := syscall.Getgroups()
	if err != nil {
		return err
	}
	if hasSupplementaryGroup(groups, gid) {
		return nil
	}
	groups = append(groups, gid)
	return syscall.Setgroups(groups)
}

func hasSupplementaryGroup(groups []int, gid int) bool {
	for _, group := range groups {
		if group == gid {
			return true
		}
	}
	return false
}

func groupsText() string {
	groups, err := syscall.Getgroups()
	if err != nil {
		return "unknown"
	}
	parts := make([]string, 0, len(groups))
	for _, group := range groups {
		parts = append(parts, fmt.Sprintf("%d", group))
	}
	return strings.Join(parts, ",")
}

func runStorageKeeper() {
	deadline := time.Now().Add(time.Duration(parseInt(getenv("MYT_STORAGE_KEEPER_SECONDS", "300"), 300)) * time.Second)
	nextNetworkRepair := time.Time{}
	nextRuntimeFixHook := time.Time{}
	stageDir := getenv("MYT_RUNTIME_FIX_STAGE_DIR", "/dev/myt-v3-runtime")
	stagePath := getenv("MYT_RUNTIME_FIX_PATH", stageDir+"/myt-v3-runtime-fix.sh")
	phoneBaselinePath := phoneBaselineStagePath(stageDir)
	runtimeFixLog := openLog(stageDir + "/runtime-fix-bootstrap.log")
	scriptData := readRuntimeFixScript()
	phoneBaselineData := readPhoneBaselineScript()
	supervisorStarted := false
	ensureRuntimeFixProcMount(stageDir, runtimeFixLog)
	for time.Now().Before(deadline) {
		prepareStorageDirs()
		if getenv("MYT_PREINIT_RUNTIME_FIX", "1") != "0" && time.Now().After(nextRuntimeFixHook) {
			stageRuntimeFixScriptData(stagePath, scriptData)
			stagePhoneBaselineScriptData(phoneBaselinePath, phoneBaselineData)
			installRuntimeFixBootHooks(stagePath, runtimeFixLog)
			ensureRuntimeFixProcMount(stageDir, runtimeFixLog)
			if !supervisorStarted {
				started, probe := startRuntimeFixSupervisorIfReady(stagePath, phoneBaselinePath, runtimeFixLog)
				supervisorStarted = started
				if !started {
					fmt.Fprintf(runtimeFixLog, "runtime fix supervisor not ready probe=%s\n", probe)
				}
			}
			nextRuntimeFixHook = time.Now().Add(1 * time.Second)
		}
		if time.Now().After(nextNetworkRepair) {
			repairDockerNetworkRoute()
			nextNetworkRepair = time.Now().Add(1 * time.Second)
		}
		time.Sleep(100 * time.Millisecond)
	}
}

func ensureRuntimeFixProcMount(stageDir string, log *os.File) {
	procDir := runtimeFixProcDir()
	if pathExists(procDir + "/1/ns/mnt") {
		return
	}
	if err := os.MkdirAll(procDir, 0o555); err != nil {
		fmt.Fprintf(log, "create runtime proc mount dir failed path=%s err=%v\n", procDir, err)
		return
	}
	if err := syscall.Mount("proc", procDir, "proc", uintptr(syscall.MS_NOSUID|syscall.MS_NODEV|syscall.MS_NOEXEC), ""); err != nil && !errors.Is(err, syscall.EBUSY) {
		fmt.Fprintf(log, "mount runtime proc failed path=%s err=%v\n", procDir, err)
		return
	}
	if pathExists(procDir + "/1/ns/mnt") {
		fmt.Fprintf(log, "runtime proc mounted path=%s pid1_mnt=%s\n", procDir, readLinkValue(procDir+"/1/ns/mnt"))
		return
	}
	fmt.Fprintf(log, "runtime proc mount unavailable path=%s\n", procDir)
}

func runtimeFixProcDir() string {
	return strings.TrimRight(getenv("MYT_RUNTIME_FIX_PROC_DIR", "/myt-v3-proc"), "/")
}

func startRuntimeFixSupervisorIfReady(scriptPath string, phoneBaselinePath string, log *os.File) (bool, string) {
	target, probe, ok := findRuntimeFixTarget()
	if !ok {
		if pathExists("/system/bin/sh") && pathExists(scriptPath) {
			cmd := runtimeFixCurrentNamespaceCommand(scriptPath, phoneBaselinePath)
			cmd.Stdout = openLog("/dev/myt-v3-runtime/runtime-fix-supervise.log")
			cmd.Stderr = cmd.Stdout
			if err := cmd.Start(); err != nil {
				fmt.Fprintf(log, "start runtime fix current namespace supervisor failed err=%v probe=%s\n", err, probe)
				return false, probe
			}
			fmt.Fprintf(log, "started runtime fix current namespace supervisor pid=%d script=%s probe=%s\n", cmd.Process.Pid, scriptPath, probe)
			return true, probe
		}
		return false, probe
	}
	if err := stageRuntimeFixScriptForTarget(target, scriptPath); err != nil {
		fmt.Fprintf(log, "stage runtime fix for supervisor failed pid=%s root=%s err=%v probe=%s\n", target.pid, target.root, err, probe)
		return false, probe
	}
	if err := stagePhoneBaselineScriptForTarget(target, phoneBaselinePath); err != nil {
		fmt.Fprintf(log, "stage phone baseline for supervisor failed pid=%s root=%s err=%v probe=%s\n", target.pid, target.root, err, probe)
		return false, probe
	}
	cmd := runtimeFixTargetCommand(target, scriptPath, phoneBaselinePath)
	cmd.Stdout = openLog("/dev/myt-v3-runtime/runtime-fix-supervise.log")
	cmd.Stderr = cmd.Stdout
	if err := cmd.Start(); err != nil {
		fmt.Fprintf(log, "start runtime fix supervisor failed pid=%s root=%s err=%v probe=%s\n", target.pid, target.root, err, probe)
		return false, probe
	}
	fmt.Fprintf(log, "started runtime fix supervisor pid=%d target_pid=%s target_comm=%s root=%s probe=%s\n", cmd.Process.Pid, target.pid, target.comm, target.root, probe)
	return true, probe
}

func prepareStorageDirs() {
	mkdirChown("/data/media", 0o770, 1023, 1023)
	mkdirChown("/data/media/0", 0o770, 1023, 1023)
	mkdirChown("/mnt", 0o755, 0, 1000)
	mkdirChown("/mnt/user", 0o755, 0, 1000)
	mkdirChown("/mnt/user/0", 0o755, 0, 1000)
	mkdirChown("/mnt/runtime", 0o755, 0, 1000)
	mkdirChown("/mnt/runtime/default", 0o755, 0, 1000)
	mkdirChown("/mnt/runtime/read", 0o755, 0, 1000)
	mkdirChown("/mnt/runtime/write", 0o755, 0, 1000)
	mkdirChown("/mnt/pass_through", 0o755, 0, 1000)
	mkdirChown("/mnt/pass_through/0", 0o755, 0, 1000)
	mkdirChown("/mnt/pass_through/0/emulated", 0o755, 0, 1000)
}

func repairDockerNetworkRoute() {
	gateway, ok := dockerGateway("eth0")
	if !ok {
		return
	}
	runIP("route", "replace", "default", "via", gateway, "dev", "eth0", "onlink")
	ensureMainLookupRule()
}

func dockerGateway(ifaceName string) (string, bool) {
	iface, err := net.InterfaceByName(ifaceName)
	if err != nil {
		return "", false
	}
	addrs, err := iface.Addrs()
	if err != nil {
		return "", false
	}
	for _, addr := range addrs {
		ipNet, ok := addr.(*net.IPNet)
		if !ok {
			continue
		}
		ip := ipNet.IP.To4()
		if ip == nil || len(ipNet.Mask) != net.IPv4len {
			continue
		}
		gateway := make(net.IP, net.IPv4len)
		for i := range gateway {
			gateway[i] = ip[i] & ipNet.Mask[i]
		}
		gateway[3]++
		return gateway.String(), true
	}
	return "", false
}

func runIP(args ...string) {
	for _, bin := range []string{"/system/bin/ip", "/bin/ip", "ip"} {
		if strings.Contains(bin, "/") {
			if _, err := os.Stat(bin); err != nil {
				continue
			}
		}
		cmd := exec.Command(bin, args...)
		cmd.Stdout = openLog("/data/local/tmp/myt-network-keeper.log")
		cmd.Stderr = cmd.Stdout
		if err := cmd.Run(); err == nil {
			return
		}
	}
}

func ensureMainLookupRule() {
	out, ok := runIPOutput("rule")
	if ok && strings.Contains(out, "lookup main") {
		return
	}
	runIP("rule", "add", "pref", "30000", "from", "all", "lookup", "main")
}

func runIPOutput(args ...string) (string, bool) {
	for _, bin := range []string{"/system/bin/ip", "/bin/ip", "ip"} {
		if strings.Contains(bin, "/") {
			if _, err := os.Stat(bin); err != nil {
				continue
			}
		}
		out, err := exec.Command(bin, args...).CombinedOutput()
		if err == nil {
			return string(out), true
		}
	}
	return "", false
}

func mkdirChown(path string, mode os.FileMode, uid int, gid int) {
	_ = os.MkdirAll(path, mode)
	_ = os.Chmod(path, mode)
	_ = os.Chown(path, uid, gid)
}

func repairModelDataSurface() {
	modelDataFixEnabled := getenv("MYT_PREINIT_MODEL_DATA_FIX", "1") != "0"
	packageCatalogFixEnabled := getenv("MYT_PREINIT_PACKAGE_CATALOG_FIX", "0") != "0"
	// A 16-character hexadecimal OAID is scoped to the Q14/vivo candidate.
	// Keep the policy opt-in because other Android vendors use different formats.
	oaidFixEnabled := getenv("MYT_PREINIT_OAID_FIX", "0") == "1" &&
		getenv("MYT_PREINIT_OAID_POLICY", "disabled") == "vivo-16-lower-hex"
	if !modelDataFixEnabled && !packageCatalogFixEnabled && !oaidFixEnabled {
		return
	}
	log := openLog("/dev/myt-v3-runtime/modeldata-preinit-fix.log")
	dirs := modelDataDirs()
	if len(dirs) == 0 {
		fmt.Fprintf(log, "no modelData directories found under /dev/.cfg-*\n")
		return
	}
	canonicalOAID := ""
	if oaidFixEnabled {
		var err error
		canonicalOAID, err = canonicalModelDataOAID(dirs, generateOAID)
		if err != nil {
			fmt.Fprintf(log, "resolve canonical cfg.json oaid failed err=%v\n", err)
			oaidFixEnabled = false
		}
	}
	for _, dir := range dirs {
		if oaidFixEnabled {
			changedOAID, err := patchCfgOAID(dir+"/cfg.json", canonicalOAID)
			if err != nil {
				fmt.Fprintf(log, "patch cfg.json oaid failed dir=%s err=%v\n", dir, err)
			} else if changedOAID {
				fmt.Fprintf(log, "patched cfg.json oaid dir=%s\n", dir)
			}
		}
		if packageCatalogFixEnabled {
			changedPackages, err := removeSimulatedSystemPackageCatalog(dir + "/device_info.json")
			if err != nil {
				fmt.Fprintf(log, "remove simulated package catalog failed dir=%s err=%v\n", dir, err)
			} else if changedPackages {
				fmt.Fprintf(log, "removed simulated package catalog dir=%s\n", dir)
			}
		}
		if !modelDataFixEnabled {
			continue
		}
		changedProps, err := patchAdbDebugProps(dir + "/adb_debug.prop")
		if err != nil {
			fmt.Fprintf(log, "patch adb_debug.prop failed dir=%s err=%v\n", dir, err)
		} else if changedProps {
			fmt.Fprintf(log, "patched adb_debug.prop dir=%s\n", dir)
		}
		changedLocation, err := patchLocationSurface(dir + "/location.json")
		if err != nil {
			fmt.Fprintf(log, "patch location.json failed dir=%s err=%v\n", dir, err)
		} else if changedLocation {
			fmt.Fprintf(log, "patched location.json dir=%s\n", dir)
		}
	}
}

func validOAID(value string) bool {
	if len(value) != 16 {
		return false
	}
	for _, r := range value {
		if (r < '0' || r > '9') && (r < 'a' || r > 'f') {
			return false
		}
	}
	return true
}

func generateOAID() (string, error) {
	random := make([]byte, 8)
	if _, err := rand.Read(random); err != nil {
		return "", fmt.Errorf("read cryptographic randomness: %w", err)
	}
	return hex.EncodeToString(random), nil
}

func readCfgOAID(path string) (string, bool, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return "", false, err
	}
	var cfg struct {
		Overlay struct {
			OAID string `json:"oaid"`
		} `json:"overlay"`
	}
	if err := json.Unmarshal(data, &cfg); err != nil {
		return "", false, err
	}
	return cfg.Overlay.OAID, validOAID(cfg.Overlay.OAID), nil
}

func canonicalModelDataOAID(dirs []string, generator func() (string, error)) (string, error) {
	for _, dir := range dirs {
		value, valid, err := readCfgOAID(dir + "/cfg.json")
		if err == nil && valid {
			return value, nil
		}
	}
	if generator == nil {
		return "", errors.New("oaid generator is nil")
	}
	value, err := generator()
	if err != nil {
		return "", err
	}
	if !validOAID(value) {
		return "", errors.New("oaid generator returned invalid value")
	}
	return value, nil
}

func patchCfgOAID(path string, canonical string) (bool, error) {
	if !validOAID(canonical) {
		return false, errors.New("canonical oaid is invalid")
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return false, err
	}
	var root map[string]json.RawMessage
	if err := json.Unmarshal(data, &root); err != nil {
		return false, err
	}
	if root == nil {
		return false, errors.New("cfg root is not an object")
	}

	overlay := map[string]json.RawMessage{}
	if raw, ok := root["overlay"]; ok && strings.TrimSpace(string(raw)) != "null" {
		if err := json.Unmarshal(raw, &overlay); err != nil {
			return false, fmt.Errorf("decode overlay: %w", err)
		}
		if overlay == nil {
			overlay = map[string]json.RawMessage{}
		}
	}
	if raw, ok := overlay["oaid"]; ok {
		var current string
		if json.Unmarshal(raw, &current) == nil && current == canonical {
			return false, nil
		}
	}
	rawValue, err := json.Marshal(canonical)
	if err != nil {
		return false, err
	}
	overlay["oaid"] = rawValue
	rawOverlay, err := json.Marshal(overlay)
	if err != nil {
		return false, err
	}
	root["overlay"] = rawOverlay
	patched, err := json.MarshalIndent(root, "", "  ")
	if err != nil {
		return false, err
	}
	patched = append(patched, '\n')
	return true, writePatchedTextAtomic(path, string(patched))
}

func removeSimulatedSystemPackageCatalog(path string) (bool, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return false, err
	}
	var root map[string]json.RawMessage
	if err := json.Unmarshal(data, &root); err != nil {
		return false, err
	}
	pmRaw, ok := root["pm"]
	if !ok {
		return false, nil
	}
	var pm map[string]json.RawMessage
	if err := json.Unmarshal(pmRaw, &pm); err != nil {
		return false, err
	}
	changed := false
	for _, key := range []string{"systemApps", "installedAppCount"} {
		if _, exists := pm[key]; exists {
			delete(pm, key)
			changed = true
		}
	}
	if !changed {
		return false, nil
	}
	patchedPM, err := json.Marshal(pm)
	if err != nil {
		return false, err
	}
	root["pm"] = patchedPM
	patched, err := json.MarshalIndent(root, "", "  ")
	if err != nil {
		return false, err
	}
	patched = append(patched, '\n')
	return true, writePatchedText(path, string(patched))
}

func modelDataDirs() []string {
	seen := map[string]bool{}
	var dirs []string
	addDir := func(path string) {
		path = strings.TrimSpace(path)
		if path == "" || seen[path] {
			return
		}
		if info, err := os.Stat(path); err == nil && info.IsDir() {
			seen[path] = true
			dirs = append(dirs, path)
		}
	}
	for _, item := range strings.FieldsFunc(getenv("MYT_MODEL_DATA_DIRS", ""), func(r rune) bool {
		return r == ',' || r == ':' || r == ';' || r == ' ' || r == '\t' || r == '\n'
	}) {
		addDir(item)
	}
	entries, err := os.ReadDir("/dev")
	if err != nil {
		return dirs
	}
	for _, entry := range entries {
		if entry.IsDir() && strings.HasPrefix(entry.Name(), ".cfg-") {
			addDir("/dev/" + entry.Name())
		}
	}
	return dirs
}

func patchAdbDebugProps(path string) (bool, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return false, err
	}
	existingProps := parsePropText(string(data))
	q14Fingerprint := android14SamsungProp(
		existingProps["ro.build.fingerprint"],
		existingProps["ro.vendor.build.fingerprint"],
		existingProps["ro.product.build.fingerprint"],
	)
	q14Incremental := firstNonEmpty(
		existingProps["ro.build.version.incremental"],
		incrementalFromFingerprint(q14Fingerprint),
		existingProps["ro.vendor.build.version.incremental"],
		existingProps["ro.product.build.version.incremental"],
	)
	q14BuildID := firstNonEmpty(
		android14BuildID(existingProps["ro.build.id"]),
		buildIDFromFingerprint(q14Fingerprint),
		android14BuildID(existingProps["ro.vendor.build.id"]),
		android14BuildID(existingProps["ro.product.build.id"]),
		"UP1A.231005.007",
	)
	q14Tags := firstNonEmpty(existingProps["ro.build.tags"], "release-keys")
	q14Type := firstNonEmpty(existingProps["ro.build.type"], "user")
	q14Release := "14"
	q14Sdk := "34"
	q14SdkFull := q14Sdk + ".0"
	updates := map[string]string{
		"ro.boot.hypervisor.protected_vm.supported":    "0",
		"ro.boot.hypervisor.protected_vm.supported_ro": "0",
		"ro.boot.hypervisor.vm.supported":              "0",
		"ro.boot.hypervisor.version":                   "",
	}
	if q14Fingerprint != "" && q14Incremental != "" && q14BuildID != "" {
		for _, part := range []string{"bootimage", "odm", "system_dlkm", "vendor_dlkm"} {
			prefix := "ro." + part + ".build"
			updates[prefix+".fingerprint"] = q14Fingerprint
			updates[prefix+".id"] = q14BuildID
			updates[prefix+".tags"] = q14Tags
			updates[prefix+".type"] = q14Type
			updates[prefix+".version.incremental"] = q14Incremental
			updates[prefix+".version.release"] = q14Release
			updates[prefix+".version.release_or_codename"] = q14Release
			updates[prefix+".version.sdk"] = q14Sdk
			updates[prefix+".version.sdk_full"] = q14SdkFull
		}
	}
	text := string(data)
	lines := strings.Split(text, "\n")
	seen := map[string]bool{}
	changed := false
	for i, line := range lines {
		key, _, ok := strings.Cut(line, "=")
		if !ok {
			continue
		}
		key = strings.TrimSpace(key)
		value, wanted := updates[key]
		if !wanted {
			continue
		}
		seen[key] = true
		next := key + "=" + value
		if line != next {
			lines[i] = next
			changed = true
		}
	}
	for key, value := range updates {
		if seen[key] {
			continue
		}
		lines = append(lines, key+"="+value)
		changed = true
	}
	if !changed {
		return false, nil
	}
	return true, writePatchedText(path, strings.Join(lines, "\n"))
}

func parsePropText(text string) map[string]string {
	props := map[string]string{}
	for _, line := range strings.Split(text, "\n") {
		key, value, ok := strings.Cut(line, "=")
		if !ok {
			continue
		}
		key = strings.TrimSpace(key)
		if key == "" {
			continue
		}
		props[key] = strings.TrimSpace(value)
	}
	return props
}

func android14SamsungProp(values ...string) string {
	for _, value := range values {
		value = strings.TrimSpace(value)
		if value == "" {
			continue
		}
		lower := strings.ToLower(value)
		if strings.Contains(lower, "samsung/") && strings.Contains(value, ":14/") {
			return value
		}
	}
	return ""
}

func android14BuildID(value string) string {
	value = strings.TrimSpace(value)
	if strings.HasPrefix(value, "U") {
		return value
	}
	return ""
}

func buildIDFromFingerprint(fingerprint string) string {
	parts := strings.Split(fingerprint, "/")
	if len(parts) < 5 {
		return ""
	}
	versionParts := strings.Split(parts[3], ":")
	if len(versionParts) < 2 || versionParts[0] != "14" {
		return ""
	}
	return versionParts[1]
}

func incrementalFromFingerprint(fingerprint string) string {
	parts := strings.Split(fingerprint, "/")
	if len(parts) < 5 {
		return ""
	}
	incremental := strings.Split(parts[4], ":")[0]
	return strings.TrimSpace(incremental)
}

func firstNonEmpty(values ...string) string {
	for _, value := range values {
		value = strings.TrimSpace(value)
		if value != "" {
			return value
		}
	}
	return ""
}

func patchLocationSurface(path string) (bool, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return false, err
	}
	replacements := map[string]string{
		`"telephony_cid": "0"`: `"telephony_cid": "35892171"`,
		`"telephony_lac": "0"`: `"telephony_lac": "42811"`,
		`"gsm.cid1": "0"`:      `"gsm.cid1": "35892171"`,
		`"gsm.lac1": "0"`:      `"gsm.lac1": "42811"`,
	}
	text := string(data)
	changed := false
	for old, next := range replacements {
		if strings.Contains(text, old) {
			text = strings.ReplaceAll(text, old, next)
			changed = true
		}
	}
	if !changed {
		return false, nil
	}
	return true, writePatchedText(path, text)
}

func writePatchedText(path string, text string) error {
	mode := os.FileMode(0o644)
	if info, err := os.Stat(path); err == nil {
		mode = info.Mode().Perm()
	}
	backup := path + ".myt-preinit-original"
	if !pathExists(backup) {
		if data, err := os.ReadFile(path); err == nil {
			_ = os.WriteFile(backup, data, mode)
		}
	}
	if err := os.WriteFile(path, []byte(text), mode); err != nil {
		return err
	}
	return os.Chmod(path, mode)
}

func writePatchedTextAtomic(path string, text string) error {
	info, err := os.Stat(path)
	if err != nil {
		return err
	}
	mode := info.Mode().Perm()
	backup := path + ".myt-preinit-original"
	if !pathExists(backup) {
		if data, readErr := os.ReadFile(path); readErr == nil {
			_ = os.WriteFile(backup, data, mode)
		}
	}

	tmp, err := os.CreateTemp(filepath.Dir(path), "."+filepath.Base(path)+".myt-preinit-*")
	if err != nil {
		return err
	}
	tmpPath := tmp.Name()
	defer os.Remove(tmpPath)
	closeWithError := func(cause error) error {
		if closeErr := tmp.Close(); cause == nil {
			return closeErr
		}
		return cause
	}
	if err := tmp.Chmod(mode); err != nil {
		return closeWithError(err)
	}
	if stat, ok := info.Sys().(*syscall.Stat_t); ok {
		if err := tmp.Chown(int(stat.Uid), int(stat.Gid)); err != nil {
			return closeWithError(err)
		}
	}
	if _, err := tmp.WriteString(text); err != nil {
		return closeWithError(err)
	}
	if err := tmp.Sync(); err != nil {
		return closeWithError(err)
	}
	if err := tmp.Close(); err != nil {
		return err
	}
	if err := os.Rename(tmpPath, path); err != nil {
		return err
	}
	if dir, err := os.Open(filepath.Dir(path)); err == nil {
		_ = dir.Sync()
		_ = dir.Close()
	}
	return nil
}

func processRunning(name string) bool {
	entries, err := os.ReadDir("/proc")
	if err != nil {
		return false
	}
	for _, entry := range entries {
		if !entry.IsDir() || !isDigits(entry.Name()) {
			continue
		}
		data, err := os.ReadFile("/proc/" + entry.Name() + "/comm")
		if err == nil && strings.TrimSpace(string(data)) == name {
			return true
		}
	}
	return false
}

func isDigits(value string) bool {
	for _, r := range value {
		if r < '0' || r > '9' {
			return false
		}
	}
	return value != ""
}

func parseInt(value string, fallback int) int {
	n := 0
	for _, r := range value {
		if r < '0' || r > '9' {
			return fallback
		}
		n = n*10 + int(r-'0')
	}
	if n <= 0 {
		return fallback
	}
	return n
}

func getenv(key string, fallback string) string {
	value := os.Getenv(key)
	if value == "" {
		return fallback
	}
	return value
}

func copyFile(src string, dst string, mode os.FileMode) error {
	data, err := os.ReadFile(src)
	if err != nil {
		return err
	}
	if err := ensureDir(dirName(dst), 0o755); err != nil {
		return err
	}
	if err := os.WriteFile(dst, data, mode); err != nil {
		return err
	}
	return os.Chmod(dst, mode)
}

func readOptionalFile(path string) []byte {
	if strings.TrimSpace(path) == "" {
		return nil
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return nil
	}
	return data
}

func waitForAndroidPackageManager(timeoutSeconds int) bool {
	deadline := time.Now().Add(time.Duration(timeoutSeconds) * time.Second)
	for time.Now().Before(deadline) {
		if strings.TrimSpace(commandOutput("/system/bin/getprop", "sys.boot_completed")) == "1" &&
			commandOK("/system/bin/pm", "path", "android") &&
			commandOK("/system/bin/cmd", "package", "list", "packages", "--user", "0") {
			return true
		}
		time.Sleep(2 * time.Second)
	}
	return false
}

func packageInstalled(packageName string) bool {
	return commandOK("/system/bin/pm", "path", packageName)
}

func commandOK(name string, args ...string) bool {
	cmd := exec.Command(name, args...)
	return cmd.Run() == nil
}

func commandOutput(name string, args ...string) string {
	out, err := exec.Command(name, args...).Output()
	if err != nil {
		return ""
	}
	return string(out)
}

func openLog(path string) *os.File {
	_ = ensureDir(dirName(path), 0o755)
	file, err := os.OpenFile(path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o644)
	if err != nil {
		return os.Stdout
	}
	return file
}

func firstExistingPath(paths ...string) string {
	for _, path := range paths {
		if _, err := os.Stat(path); err == nil {
			return path
		}
	}
	return ""
}

func pathExists(path string) bool {
	_, err := os.Stat(path)
	return err == nil
}

func ensureDir(path string, mode os.FileMode) error {
	if path == "" || path == "." {
		return nil
	}
	if info, err := os.Stat(path); err == nil {
		if info.IsDir() {
			return nil
		}
		return fmt.Errorf("%s exists but is not a directory", path)
	}
	if err := os.MkdirAll(path, mode); err != nil {
		if info, statErr := os.Stat(path); statErr == nil && info.IsDir() {
			return nil
		}
		return err
	}
	return nil
}

func readProcText(pid string, name string) string {
	return readProcTextAt("/proc", pid, name)
}

func readProcTextAt(procBase string, pid string, name string) string {
	data, err := os.ReadFile(procBase + "/" + pid + "/" + name)
	if err != nil {
		return ""
	}
	return string(data)
}

func readLinkValue(path string) string {
	value, err := os.Readlink(path)
	if err != nil {
		return "missing"
	}
	return value
}

func boolText(value bool) string {
	if value {
		return "1"
	}
	return "0"
}

func dirName(path string) string {
	index := strings.LastIndex(path, "/")
	if index <= 0 {
		return "."
	}
	return path[:index]
}

func mergeInitArgs(defaultArgs []string, runtimeArgs []string) []string {
	seen := map[string]bool{}
	for _, arg := range runtimeArgs {
		seen[initArgKey(arg)] = true
	}

	args := make([]string, 0, len(defaultArgs)+len(runtimeArgs))
	for _, arg := range defaultArgs {
		if !seen[initArgKey(arg)] {
			args = append(args, arg)
		}
	}
	return append(args, runtimeArgs...)
}

func filterInitArgs(args []string) []string {
	filtered := make([]string, 0, len(args))
	for _, arg := range args {
		if shouldDropInitArg(arg) {
			continue
		}
		filtered = append(filtered, arg)
	}
	return filtered
}

func shouldDropInitArg(arg string) bool {
	key := initArgKey(arg)
	if strings.HasPrefix(key, "androidboot.hypervisor") {
		return true
	}
	if strings.HasPrefix(key, "androidboot.dobox_") {
		switch key {
		case "androidboot.dobox_width",
			"androidboot.dobox_height",
			"androidboot.dobox_dpi",
			"androidboot.dobox_fps",
			"androidboot.dobox_net_dns1",
			"androidboot.dobox_net_dns2",
			"androidboot.dobox_net_ndns":
			return true
		}
	}
	return false
}

func initArgKey(arg string) string {
	if key, _, ok := strings.Cut(arg, "="); ok {
		return key
	}
	return arg
}

func withAndroidClasspathFallback(env []string) []string {
	updates := map[string]string{}
	if !envHasNonEmpty(env, "BOOTCLASSPATH") {
		updates["BOOTCLASSPATH"] = q14BootClasspath()
	}
	if !envHasNonEmpty(env, "DEX2OATBOOTCLASSPATH") {
		updates["DEX2OATBOOTCLASSPATH"] = q14Dex2oatBootClasspath()
	}
	if !envHasNonEmpty(env, "SYSTEMSERVERCLASSPATH") {
		updates["SYSTEMSERVERCLASSPATH"] = q14SystemServerClasspath()
	}
	if len(updates) == 0 {
		return env
	}
	return mergeEnv(env, updates)
}

func envHasNonEmpty(env []string, key string) bool {
	prefix := key + "="
	for _, item := range env {
		if strings.HasPrefix(item, prefix) {
			return strings.TrimSpace(strings.TrimPrefix(item, prefix)) != ""
		}
	}
	return false
}

func mergeEnv(env []string, updates map[string]string) []string {
	out := make([]string, 0, len(env)+len(updates))
	seen := map[string]bool{}
	for _, item := range env {
		key, _, ok := strings.Cut(item, "=")
		if !ok {
			out = append(out, item)
			continue
		}
		if value, exists := updates[key]; exists {
			out = append(out, key+"="+value)
			seen[key] = true
			continue
		}
		out = append(out, item)
	}
	for key, value := range updates {
		if !seen[key] {
			out = append(out, key+"="+value)
		}
	}
	return out
}

func q14Dex2oatBootClasspath() string {
	return strings.Join([]string{
		"/apex/com.android.art/javalib/core-oj.jar",
		"/apex/com.android.art/javalib/core-libart.jar",
		"/apex/com.android.art/javalib/okhttp.jar",
		"/apex/com.android.art/javalib/bouncycastle.jar",
		"/apex/com.android.art/javalib/apache-xml.jar",
		"/system/framework/framework.jar",
		"/system/framework/framework-graphics.jar",
		"/system/framework/ext.jar",
		"/system/framework/telephony-common.jar",
		"/system/framework/voip-common.jar",
		"/system/framework/ims-common.jar",
		"/system/framework/org.ifaa.android.manager.jar",
		"/apex/com.android.i18n/javalib/core-icu4j.jar",
	}, ":")
}

func q14BootClasspath() string {
	extra := []string{
		"/apex/com.android.adservices/javalib/framework-adservices.jar",
		"/apex/com.android.adservices/javalib/framework-sdksandbox.jar",
		"/apex/com.android.appsearch/javalib/framework-appsearch.jar",
		"/apex/com.android.btservices/javalib/framework-bluetooth.jar",
		"/apex/com.android.configinfrastructure/javalib/framework-configinfrastructure.jar",
		"/apex/com.android.conscrypt/javalib/conscrypt.jar",
		"/apex/com.android.devicelock/javalib/framework-devicelock.jar",
		"/apex/com.android.healthfitness/javalib/framework-healthfitness.jar",
		"/apex/com.android.ipsec/javalib/android.net.ipsec.ike.jar",
		"/apex/com.android.media/javalib/updatable-media.jar",
		"/apex/com.android.mediaprovider/javalib/framework-mediaprovider.jar",
		"/apex/com.android.ondevicepersonalization/javalib/framework-ondevicepersonalization.jar",
		"/apex/com.android.os.statsd/javalib/framework-statsd.jar",
		"/apex/com.android.permission/javalib/framework-permission.jar",
		"/apex/com.android.permission/javalib/framework-permission-s.jar",
		"/apex/com.android.scheduling/javalib/framework-scheduling.jar",
		"/apex/com.android.sdkext/javalib/framework-sdkextensions.jar",
		"/apex/com.android.tethering/javalib/framework-connectivity.jar",
		"/apex/com.android.tethering/javalib/framework-connectivity-t.jar",
		"/apex/com.android.tethering/javalib/framework-tethering.jar",
		"/apex/com.android.uwb/javalib/framework-uwb.jar",
		"/apex/com.android.virt/javalib/framework-virtualization.jar",
		"/apex/com.android.wifi/javalib/framework-wifi.jar",
	}
	return q14Dex2oatBootClasspath() + ":" + strings.Join(extra, ":")
}

func q14SystemServerClasspath() string {
	return strings.Join([]string{
		"/system/framework/com.android.location.provider.jar",
		"/system/framework/services.jar",
		"/apex/com.android.adservices/javalib/service-adservices.jar",
		"/apex/com.android.adservices/javalib/service-sdksandbox.jar",
		"/apex/com.android.appsearch/javalib/service-appsearch.jar",
		"/apex/com.android.art/javalib/service-art.jar",
		"/apex/com.android.btservices/javalib/service-bluetooth.jar",
		"/apex/com.android.configinfrastructure/javalib/service-configinfrastructure.jar",
		"/apex/com.android.devicelock/javalib/service-devicelock.jar",
		"/apex/com.android.healthfitness/javalib/service-healthfitness.jar",
		"/apex/com.android.media/javalib/service-media-s.jar",
		"/apex/com.android.ondevicepersonalization/javalib/service-ondevicepersonalization.jar",
		"/apex/com.android.os.statsd/javalib/service-statsd.jar",
		"/apex/com.android.permission/javalib/service-permission.jar",
		"/apex/com.android.rkpd/javalib/service-rkp.jar",
		"/apex/com.android.scheduling/javalib/service-scheduling.jar",
		"/apex/com.android.tethering/javalib/service-connectivity.jar",
		"/apex/com.android.uwb/javalib/service-uwb.jar",
		"/apex/com.android.wifi/javalib/service-wifi.jar",
	}, ":")
}
