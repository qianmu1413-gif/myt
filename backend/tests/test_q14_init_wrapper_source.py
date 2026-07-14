import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
INIT_WRAPPER = PROJECT_ROOT / "selfbuilt-myt-image" / "init-wrapper" / "main.go"
Q14_CANDIDATE_DOCKERFILE = (
    PROJECT_ROOT / "selfbuilt-myt-image" / "Dockerfile.q14-pmclean-clean"
)


class Q14InitWrapperSourceTests(unittest.TestCase):
    def test_filters_hypervisor_boot_args(self):
        source = INIT_WRAPPER.read_text(encoding="utf-8")

        self.assertIn('strings.HasPrefix(key, "androidboot.hypervisor")', source)
        self.assertIn('"ro.boot.hypervisor.protected_vm.supported":    "0"', source)

    def test_modeldata_patch_stays_android_14_q14(self):
        source = INIT_WRAPPER.read_text(encoding="utf-8")

        self.assertIn('android14SamsungProp(', source)
        self.assertIn('strings.Contains(lower, "samsung/") && strings.Contains(value, ":14/")', source)
        self.assertIn('for _, part := range []string{"bootimage", "odm", "system_dlkm", "vendor_dlkm"}', source)
        self.assertIn('q14Release := "14"', source)
        self.assertIn('q14Sdk := "34"', source)
        self.assertNotIn('q14Fingerprint := "HONOR/BVL-AN00', source)
        self.assertNotIn('existingProps["ro.odm.build.fingerprint"]', source)
        self.assertNotIn("Xiaomi/xuanyuan/xuanyuan:16", source)

    def test_q14_classpath_fallback_is_in_wrapper(self):
        source = INIT_WRAPPER.read_text(encoding="utf-8")

        self.assertIn("withAndroidClasspathFallback(os.Environ())", source)
        self.assertIn("func q14BootClasspath()", source)
        self.assertIn("/apex/com.android.art/javalib/core-oj.jar", source)
        self.assertIn("/system/framework/services.jar", source)

    def test_preinit_agent_can_be_disabled_to_preserve_native_myt_api(self):
        source = INIT_WRAPPER.read_text(encoding="utf-8")

        self.assertIn('getenv("MYT_PREINIT_AGENT", "1") != "0"', source)
        self.assertIn('agentBin := getenv("MYT_AGENT_BIN", "/usr/local/bin/myt-agent")', source)

    def test_q14_defaults_to_ordinary_android_init(self):
        source = INIT_WRAPPER.read_text(encoding="utf-8")

        self.assertIn('defaultAndroidInit = "/init.redroid"', source)
        self.assertIn('configured == "/init.timens" && !allowTimens', source)
        self.assertIn('getenv("MYT_ALLOW_TIMENS_ANDROID_INIT", "0") == "1"', source)

    def test_oaid_fix_is_independent_from_full_modeldata_fix(self):
        source = INIT_WRAPPER.read_text(encoding="utf-8")

        self.assertIn('getenv("MYT_PREINIT_OAID_FIX", "0") == "1"', source)
        self.assertIn(
            'getenv("MYT_PREINIT_OAID_POLICY", "disabled") == "vivo-16-lower-hex"',
            source,
        )
        self.assertIn(
            "!modelDataFixEnabled && !packageCatalogFixEnabled && !oaidFixEnabled",
            source,
        )
        self.assertIn('canonicalModelDataOAID(dirs, generateOAID)', source)
        self.assertIn('patchCfgOAID(dir+"/cfg.json", canonicalOAID)', source)
        self.assertIn('rand.Read(random)', source)
        self.assertIn('hex.EncodeToString(random)', source)
        self.assertIn('writePatchedTextAtomic(path, string(patched))', source)

    def test_q14_candidate_enables_only_scoped_vivo_oaid_policy(self):
        dockerfile = Q14_CANDIDATE_DOCKERFILE.read_text(encoding="utf-8")

        self.assertIn("MYT_ANDROID_INIT=/init.redroid", dockerfile)
        self.assertIn("MYT_ALLOW_TIMENS_ANDROID_INIT=0", dockerfile)
        self.assertNotIn("COPY init.container /init.timens", dockerfile)
        self.assertIn("MYT_PREINIT_MODEL_DATA_FIX=0", dockerfile)
        self.assertIn("MYT_PREINIT_OAID_FIX=1", dockerfile)
        self.assertIn("MYT_PREINIT_OAID_POLICY=vivo-16-lower-hex", dockerfile)
        self.assertIn("MYT_XHS_BASELINES_DISABLED=1", dockerfile)


if __name__ == "__main__":
    unittest.main()
