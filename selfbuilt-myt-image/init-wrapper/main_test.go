package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
)

func TestResolveAndroidInitPathUsesOrdinaryInitByDefault(t *testing.T) {
	if got := resolveAndroidInitPath("/init.timens", false); got != defaultAndroidInit {
		t.Fatalf("timens init was selected by default: %q", got)
	}
	if got := resolveAndroidInitPath("", false); got != defaultAndroidInit {
		t.Fatalf("empty init path did not use ordinary init: %q", got)
	}
}

func TestResolveAndroidInitPathAllowsExplicitTimensOptIn(t *testing.T) {
	if got := resolveAndroidInitPath("/init.timens", true); got != "/init.timens" {
		t.Fatalf("explicit timens opt-in was ignored: %q", got)
	}
	if got := resolveAndroidInitPath("/system/bin/init", false); got != "/system/bin/init" {
		t.Fatalf("ordinary explicit init path changed: %q", got)
	}
}

func TestPatchCfgOAIDKeepsValidValueWithoutGenerating(t *testing.T) {
	path := filepath.Join(t.TempDir(), "cfg.json")
	original := `{"overlay":{"oaid":"0123456789abcdef","other":"kept"},"model":"V2324HA"}`
	if err := os.WriteFile(path, []byte(original), 0o640); err != nil {
		t.Fatal(err)
	}
	changed, err := patchCfgOAID(path, "0123456789abcdef")
	if err != nil {
		t.Fatal(err)
	}
	if changed {
		t.Fatal("valid canonical oaid was rewritten")
	}
	got, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if string(got) != original {
		t.Fatalf("valid cfg was rewritten: %s", got)
	}
}

func TestPatchCfgOAIDReplacesInvalidValueAndPreservesOverlay(t *testing.T) {
	path := filepath.Join(t.TempDir(), "cfg.json")
	if err := os.WriteFile(path, []byte(`{
  "overlay": {"oaid": "invalid-long-value", "serial": "kept"},
  "model": "V2324HA"
}`), 0o640); err != nil {
		t.Fatal(err)
	}
	changed, err := patchCfgOAID(path, "fedcba9876543210")
	if err != nil {
		t.Fatal(err)
	}
	if !changed {
		t.Fatal("invalid oaid was not replaced")
	}
	assertCfgOAID(t, path, "fedcba9876543210", "kept")
	if info, err := os.Stat(path); err != nil || info.Mode().Perm() != 0o640 {
		t.Fatalf("cfg mode changed: info=%v err=%v", info, err)
	}
}

func TestPatchCfgOAIDAddsMissingOverlayAndIsIdempotent(t *testing.T) {
	path := filepath.Join(t.TempDir(), "cfg.json")
	if err := os.WriteFile(path, []byte(`{"model":"V2324HA"}`), 0o644); err != nil {
		t.Fatal(err)
	}
	changed, err := patchCfgOAID(path, "0011223344556677")
	if err != nil || !changed {
		t.Fatalf("first patch changed=%v err=%v", changed, err)
	}
	changed, err = patchCfgOAID(path, "0011223344556677")
	if err != nil || changed {
		t.Fatalf("second patch changed=%v err=%v", changed, err)
	}
	assertCfgOAID(t, path, "0011223344556677", "")
}

func TestPatchCfgOAIDReplacesNullOverlay(t *testing.T) {
	path := filepath.Join(t.TempDir(), "cfg.json")
	if err := os.WriteFile(path, []byte(`{"overlay": null, "model":"V2324HA"}`), 0o644); err != nil {
		t.Fatal(err)
	}
	changed, err := patchCfgOAID(path, "8899aabbccddeeff")
	if err != nil || !changed {
		t.Fatalf("null overlay patch changed=%v err=%v", changed, err)
	}
	assertCfgOAID(t, path, "8899aabbccddeeff", "")
}

func TestCanonicalModelDataOAIDUnifiesAllCfgFiles(t *testing.T) {
	root := t.TempDir()
	dirA := filepath.Join(root, "a")
	dirB := filepath.Join(root, "b")
	for _, dir := range []string{dirA, dirB} {
		if err := os.MkdirAll(dir, 0o755); err != nil {
			t.Fatal(err)
		}
	}
	if err := os.WriteFile(filepath.Join(dirA, "cfg.json"), []byte(`{"overlay":{"oaid":"0123456789abcdef"}}`), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dirB, "cfg.json"), []byte(`{"overlay":{"oaid":"fedcba9876543210"}}`), 0o644); err != nil {
		t.Fatal(err)
	}
	calls := 0
	canonical, err := canonicalModelDataOAID([]string{dirA, dirB}, func() (string, error) {
		calls++
		return "0011223344556677", nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if canonical != "0123456789abcdef" || calls != 0 {
		t.Fatalf("canonical=%q generator_calls=%d", canonical, calls)
	}
	for _, dir := range []string{dirA, dirB} {
		if _, err := patchCfgOAID(filepath.Join(dir, "cfg.json"), canonical); err != nil {
			t.Fatal(err)
		}
		assertCfgOAID(t, filepath.Join(dir, "cfg.json"), canonical, "")
	}
}

func TestCanonicalModelDataOAIDGeneratesOnceWhenAllInvalid(t *testing.T) {
	root := t.TempDir()
	dirs := []string{filepath.Join(root, "a"), filepath.Join(root, "b")}
	for _, dir := range dirs {
		if err := os.MkdirAll(dir, 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(dir, "cfg.json"), []byte(`{"overlay":{"oaid":"invalid"}}`), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	calls := 0
	canonical, err := canonicalModelDataOAID(dirs, func() (string, error) {
		calls++
		return "0011223344556677", nil
	})
	if err != nil || canonical != "0011223344556677" || calls != 1 {
		t.Fatalf("canonical=%q calls=%d err=%v", canonical, calls, err)
	}
}

func TestGenerateOAIDUsesLowercaseHex(t *testing.T) {
	first, err := generateOAID()
	if err != nil {
		t.Fatal(err)
	}
	second, err := generateOAID()
	if err != nil {
		t.Fatal(err)
	}
	if !validOAID(first) || !validOAID(second) {
		t.Fatalf("generated invalid oaids: first_len=%d second_len=%d", len(first), len(second))
	}
	if first == second {
		t.Fatal("two independently generated oaids unexpectedly matched")
	}
}

func assertCfgOAID(t *testing.T, path, wantOAID, wantOther string) {
	t.Helper()
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var cfg struct {
		Overlay map[string]string `json:"overlay"`
	}
	if err := json.Unmarshal(data, &cfg); err != nil {
		t.Fatal(err)
	}
	if cfg.Overlay["oaid"] != wantOAID {
		t.Fatalf("oaid=%q, want %q", cfg.Overlay["oaid"], wantOAID)
	}
	if wantOther != "" && cfg.Overlay["serial"] != wantOther {
		t.Fatalf("overlay serial=%q, want %q", cfg.Overlay["serial"], wantOther)
	}
}

func TestRemoveSimulatedSystemPackageCatalog(t *testing.T) {
	path := filepath.Join(t.TempDir(), "device_info.json")
	original := `{
  "base": {"deviceName": "V2324HA"},
  "pm": {
    "features": ["android.hardware.camera"],
    "featureCount": 1,
    "systemApps": [{"packageInfo": {"packageName": "com.vivo.gallery"}}],
    "installedAppCount": 392
  }
}`
	if err := os.WriteFile(path, []byte(original), 0o644); err != nil {
		t.Fatal(err)
	}
	changed, err := removeSimulatedSystemPackageCatalog(path)
	if err != nil {
		t.Fatal(err)
	}
	if !changed {
		t.Fatal("expected simulated package catalog to be removed")
	}
	got, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	text := string(got)
	if containsAny(text, "systemApps", "installedAppCount", "com.vivo.gallery") {
		t.Fatalf("simulated package catalog still present: %s", text)
	}
	if !containsAny(text, "android.hardware.camera") {
		t.Fatalf("unrelated device profile data was removed: %s", text)
	}

	changed, err = removeSimulatedSystemPackageCatalog(path)
	if err != nil {
		t.Fatal(err)
	}
	if changed {
		t.Fatal("second sanitization should be idempotent")
	}
}

func containsAny(text string, values ...string) bool {
	for _, value := range values {
		if strings.Contains(text, value) {
			return true
		}
	}
	return false
}

func TestAlignedFirstbootMillis(t *testing.T) {
	nowMillis := int64(1_783_914_518_426)
	got := alignedFirstbootMillis(nowMillis, 1_751_372.08)
	want := int64(1_782_163_146_346)
	if got != want {
		t.Fatalf("alignedFirstbootMillis() = %d, want %d", got, want)
	}
}

func TestBootTimelineFirstbootAligned(t *testing.T) {
	nowMillis := int64(1_783_914_518_426)
	firstbootMillis := int64(1_782_163_146_346)
	if !bootTimelineFirstbootAligned(nowMillis, firstbootMillis, 1_751_372.08, 5.0) {
		t.Fatal("expected aligned boot timeline")
	}
	if bootTimelineFirstbootAligned(nowMillis, nowMillis-120_000, 1_751_372.08, 5.0) {
		t.Fatal("expected inconsistent boot timeline to fail")
	}
}

func TestFilterInitArgsDropsAppReadableDoboxSurface(t *testing.T) {
	args := []string{
		"androidboot.ro.kernel.syfToken=token",
		"androidboot.dobox_tag=cloud-name",
		"androidboot.dobox_width=1080",
		"androidboot.dobox_height=2340",
		"androidboot.dobox_dpi=480",
		"androidboot.dobox_fps=24",
		"androidboot.dobox_net_dns1=223.5.5.5",
		"androidboot.dobox_net_dns2=119.29.29.29",
		"androidboot.dobox_net_ndns=2",
		"androidboot.offset=",
	}

	got := filterInitArgs(args)
	want := []string{
		"androidboot.ro.kernel.syfToken=token",
		"androidboot.dobox_tag=cloud-name",
		"androidboot.offset=",
	}

	if !reflect.DeepEqual(got, want) {
		t.Fatalf("filterInitArgs() = %#v, want %#v", got, want)
	}
}

func TestFilterInitArgsKeepsUnknownDoboxControlArgs(t *testing.T) {
	args := []string{
		"androidboot.dobox_tag=cloud-name",
		"androidboot.dobox_custom_control=1",
		"androidboot.hardware=redroid",
	}

	got := filterInitArgs(args)

	if !reflect.DeepEqual(got, args) {
		t.Fatalf("filterInitArgs() = %#v, want %#v", got, args)
	}
}
