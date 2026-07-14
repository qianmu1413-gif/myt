package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestAgentEnvironmentUsesHostLifecycleToken(t *testing.T) {
	token := strings.Repeat("a", 32)
	result := agentEnvironment(
		[]string{"PATH=/system/bin", "MYT_AGENT_TOKEN="},
		[]string{"qemu=1", "androidboot.ro.kernel.syfToken=" + token},
	)
	if !contains(result, "MYT_AGENT_TOKEN="+token) {
		t.Fatalf("host lifecycle token was not passed to the agent: %v", result)
	}
	if contains(result, "MYT_AGENT_TOKEN=") {
		t.Fatalf("empty token entry was retained: %v", result)
	}
}

func TestAgentEnvironmentKeepsExplicitToken(t *testing.T) {
	explicit := strings.Repeat("b", 48)
	host := strings.Repeat("c", 32)
	result := agentEnvironment(
		[]string{"MYT_AGENT_TOKEN=" + explicit},
		[]string{"androidboot.ro.kernel.syfToken=" + host},
	)
	if !contains(result, "MYT_AGENT_TOKEN="+explicit) || contains(result, "MYT_AGENT_TOKEN="+host) {
		t.Fatalf("explicit token precedence changed: %v", result)
	}
}

func TestAgentEnvironmentRejectsShortHostToken(t *testing.T) {
	result := agentEnvironment(
		[]string{"PATH=/system/bin"},
		[]string{"androidboot.ro.kernel.syfToken=short"},
	)
	if len(result) != 1 || result[0] != "PATH=/system/bin" {
		t.Fatalf("short host token should be ignored: %v", result)
	}
}

func TestAndroidInitPathAndFixedArguments(t *testing.T) {
	environment := []string{
		"MYT_ANDROID_INIT=/init.redroid",
		"MYT_ANDROID_INIT_FIXED_ARGS=qemu=1 androidboot.hardware=redroid",
	}
	if got := androidInitPath(environment); got != "/init.redroid" {
		t.Fatalf("android init path=%q", got)
	}
	got := androidInitArguments(environment, []string{"androidboot.ro.kernel.syfToken=redacted"})
	want := []string{"/init", "qemu=1", "androidboot.hardware=redroid", "androidboot.ro.kernel.syfToken=redacted"}
	if strings.Join(got, "\n") != strings.Join(want, "\n") {
		t.Fatalf("android init arguments=%v, want %v", got, want)
	}
}

func TestAndroidInitPathRejectsRelativeOverride(t *testing.T) {
	if got := androidInitPath([]string{"MYT_ANDROID_INIT=init.redroid"}); got != defaultInitPath {
		t.Fatalf("relative init override was accepted: %q", got)
	}
}

func TestAndroidInitArgumentsPreservesSecondStagePosition(t *testing.T) {
	environment := []string{"MYT_ANDROID_INIT_FIXED_ARGS=qemu=1 androidboot.hardware=redroid"}
	runtime := []string{"second_stage", "qemu=1", "androidboot.hardware=redroid"}

	got := androidInitArguments(environment, runtime)
	want := []string{"/init", "second_stage", "qemu=1", "androidboot.hardware=redroid"}
	if strings.Join(got, "\n") != strings.Join(want, "\n") {
		t.Fatalf("android init arguments=%v, want %v", got, want)
	}
}

func TestIsAndroidInternalStage(t *testing.T) {
	for _, stage := range []string{"selinux_setup", "second_stage"} {
		if !isAndroidInternalStage([]string{stage, "qemu=1"}) {
			t.Fatalf("expected %s to be detected", stage)
		}
	}
	if isAndroidInternalStage([]string{"qemu=1", "second_stage"}) {
		t.Fatal("internal stage must be the first runtime argument")
	}
}

func TestInstallInitWrapperReplacesLinkWithoutChangingTarget(t *testing.T) {
	directory := t.TempDir()
	target := filepath.Join(directory, "system-init")
	destination := filepath.Join(directory, "init")
	source := filepath.Join(directory, "wrapper")
	if err := os.WriteFile(target, []byte("original-android-init"), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(target, destination); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(source, []byte("data-only-wrapper"), 0o755); err != nil {
		t.Fatal(err)
	}

	if err := installInitWrapper(source, destination); err != nil {
		t.Fatal(err)
	}
	if info, err := os.Lstat(destination); err != nil || info.Mode()&os.ModeSymlink != 0 {
		t.Fatalf("destination is still a symlink: info=%v err=%v", info, err)
	}
	if data, _ := os.ReadFile(destination); string(data) != "data-only-wrapper" {
		t.Fatalf("installed wrapper=%q", data)
	}
	if data, _ := os.ReadFile(target); string(data) != "original-android-init" {
		t.Fatalf("Android init target changed=%q", data)
	}
}

func contains(values []string, expected string) bool {
	for _, value := range values {
		if value == expected {
			return true
		}
	}
	return false
}
