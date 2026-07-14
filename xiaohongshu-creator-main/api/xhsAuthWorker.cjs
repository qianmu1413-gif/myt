const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawnSync } = require('child_process');

const DEFAULT_CHROME_PATH = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const DEFAULT_TARGET_URL = 'https://www.rednote.com/explore';
const PROJECT_ROOT = path.resolve(__dirname, '..');
const COOKIE_HOST_KEYWORDS = ['rednote.com', 'xiaohongshu.com'];
const COOKIE_ORIGINS = ['https://www.rednote.com', 'https://www.xiaohongshu.com'];
const CHROME_PROFILE_SKIP_NAMES = new Set([
  'Cache',
  'Code Cache',
  'GPUCache',
  'DawnCache',
  'GrShaderCache',
  'ShaderCache',
  'Crashpad',
  'Blob Storage',
  'blob_storage',
  'Service Worker',
  'SingletonCookie',
  'SingletonLock',
  'SingletonSocket'
]);

let context = null;
let page = null;
let pollTimer = null;
let closing = false;
let tempProfileDir = '';
let lastReportedCookie = '';
let lastProbeAt = 0;
let selectedChromeProfile = '';

const rawOptions = process.argv[2] || '{}';
const options = JSON.parse(rawOptions);

function parseProxyConfig(proxyUrl) {
  const value = String(proxyUrl || '').trim();
  if (!value) return null;

  const normalized = value.includes('://') ? value : `http://${value}`;
  let parsed;
  try {
    parsed = new URL(normalized);
  } catch (error) {
    throw new Error(`代理地址格式不正确：${value}`);
  }

  const protocol = parsed.protocol.replace(':', '').toLowerCase();
  if (!['http', 'https', 'socks4', 'socks5'].includes(protocol) || !parsed.hostname) {
    throw new Error(`代理地址格式不正确：${value}`);
  }

  const config = {
    server: `${protocol}://${parsed.hostname}${parsed.port ? `:${parsed.port}` : ''}`
  };
  if (parsed.username) config.username = decodeURIComponent(parsed.username);
  if (parsed.password) config.password = decodeURIComponent(parsed.password);
  return config;
}

function send(message) {
  if (typeof process.send === 'function') {
    process.send(message);
  }
}

function maskCookie(cookie) {
  const value = String(cookie || '').trim();
  if (!value) return '';
  if (value.length <= 28) return `${value.slice(0, 4)}...${value.slice(-4)}`;
  return `${value.slice(0, 16)} ... ${value.slice(-10)}`;
}

function loadPlaywright(spiderRoot) {
  const candidateDirs = [];
  if (spiderRoot) {
    candidateDirs.push(path.join(spiderRoot, 'node_modules', 'playwright-core'));
  }
  candidateDirs.push(
    path.join(PROJECT_ROOT, 'node_modules', 'playwright-core'),
    'playwright-core'
  );

  for (const candidate of candidateDirs) {
    try {
      return require(candidate);
    } catch (error) {
      // try next
    }
  }

  throw new Error('未找到 playwright-core，请先在当前项目执行 npm install playwright-core。');
}

function resolveDefaultProfileDir() {
  const home = os.homedir();
  if (process.platform === 'darwin') {
    return path.join(home, 'Library', 'Application Support', 'xiaohongshu-creator-main', 'chrome-auth-profile');
  }
  if (process.platform === 'win32') {
    return path.join(home, 'AppData', 'Local', 'xiaohongshu-creator-main', 'chrome-auth-profile');
  }
  return path.join(home, '.xiaohongshu-creator-main', 'chrome-auth-profile');
}

function resolveSystemChromeUserDataDir() {
  const home = os.homedir();
  if (process.platform === 'darwin') {
    return path.join(home, 'Library', 'Application Support', 'Google', 'Chrome');
  }
  if (process.platform === 'win32') {
    return path.join(home, 'AppData', 'Local', 'Google', 'Chrome', 'User Data');
  }
  return path.join(home, '.config', 'google-chrome');
}

function loadChromeProfiles(userDataDir) {
  const localStatePath = path.join(userDataDir, 'Local State');
  const discovered = [];

  try {
    if (fs.existsSync(localStatePath)) {
      const localState = JSON.parse(fs.readFileSync(localStatePath, 'utf8'));
      const cache = localState?.profile?.info_cache || {};
      for (const [dirName, info] of Object.entries(cache)) {
        discovered.push({
          dirName,
          displayName: info?.name || dirName
        });
      }
    }
  } catch (error) {
    // ignore
  }

  try {
    for (const entry of fs.readdirSync(userDataDir, { withFileTypes: true })) {
      if (!entry.isDirectory()) continue;
      if (entry.name === 'Default' || entry.name.startsWith('Profile ')) {
        if (!discovered.some((item) => item.dirName === entry.name)) {
          discovered.push({ dirName: entry.name, displayName: entry.name });
        }
      }
    }
  } catch (error) {
    // ignore
  }

  return discovered;
}

function queryCookieCount(cookiesDbPath) {
  if (!fs.existsSync(cookiesDbPath)) return -1;

  const tempDbPath = path.join(os.tmpdir(), `xhs-cookie-scan-${Date.now()}-${Math.random().toString(36).slice(2)}.sqlite`);

  try {
    fs.copyFileSync(cookiesDbPath, tempDbPath);
    const query = [
      'select count(*) from cookies',
      "where host_key like '%rednote.com%'",
      "or host_key like '%xiaohongshu.com%';"
    ].join(' ');
    const result = spawnSync('sqlite3', [tempDbPath, query], {
      encoding: 'utf8',
      timeout: 5000
    });
    if (result.status !== 0) return -1;
    return parseInt(String(result.stdout || '0').trim(), 10) || 0;
  } catch (error) {
    return -1;
  } finally {
    try {
      if (fs.existsSync(tempDbPath)) fs.rmSync(tempDbPath, { force: true });
    } catch (error) {
      // ignore
    }
  }
}

function detectBestChromeProfile(userDataDir, preferredProfileName = '') {
  const profiles = loadChromeProfiles(userDataDir);
  if (!profiles.length) return null;

  if (preferredProfileName) {
    const exact = profiles.find((item) => item.dirName === preferredProfileName || item.displayName === preferredProfileName);
    if (exact) {
      return {
        ...exact,
        cookieCount: queryCookieCount(path.join(userDataDir, exact.dirName, 'Cookies'))
      };
    }
  }

  const ranked = profiles
    .map((profile) => ({
      ...profile,
      cookieCount: queryCookieCount(path.join(userDataDir, profile.dirName, 'Cookies'))
    }))
    .sort((a, b) => b.cookieCount - a.cookieCount);

  return ranked[0] || null;
}

function copyChromeProfileIntoTempUserDataDir(sourceUserDataDir, profileName) {
  const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'xhs-system-chrome-'));
  const localStatePath = path.join(sourceUserDataDir, 'Local State');
  const sourceProfileDir = path.join(sourceUserDataDir, profileName);
  const targetProfileDir = path.join(tempRoot, profileName);

  if (!fs.existsSync(sourceProfileDir)) {
    throw new Error(`未找到 Chrome Profile：${profileName}`);
  }

  if (fs.existsSync(localStatePath)) {
    fs.copyFileSync(localStatePath, path.join(tempRoot, 'Local State'));
  }

  fs.cpSync(sourceProfileDir, targetProfileDir, {
    recursive: true,
    force: true,
    filter: (src) => !CHROME_PROFILE_SKIP_NAMES.has(path.basename(src))
  });

  return tempRoot;
}

function serializeCookies(cookies) {
  return cookies
    .filter((cookie) => COOKIE_HOST_KEYWORDS.some((keyword) => String(cookie.domain || '').includes(keyword)))
    .map((cookie) => `${cookie.name}=${cookie.value}`)
    .join('; ');
}

async function dismissDialogs(targetPage) {
  const candidates = [
    'button:has-text("Accept all")',
    'button:has-text("接受")',
    'button:has-text("同意")',
    'button:has-text("我知道了")',
    'button:has-text("稍后")',
    'button:has-text("以后再说")',
    'button:has-text("关闭")'
  ];

  for (const selector of candidates) {
    try {
      const button = targetPage.locator(selector).first();
      if (await button.isVisible({ timeout: 300 })) {
        await button.click({ timeout: 500 });
      }
    } catch (error) {
      // ignore
    }
  }
}

async function tryOpenLogin(targetPage) {
  const candidates = [
    'button:has-text("登录")',
    '[role="button"]:has-text("登录")',
    'a:has-text("登录")',
    'button:has-text("立即登录")',
    '[role="button"]:has-text("立即登录")'
  ];

  for (const selector of candidates) {
    try {
      const button = targetPage.locator(selector).first();
      if (await button.isVisible({ timeout: 400 })) {
        await button.click({ timeout: 800 });
        return true;
      }
    } catch (error) {
      // ignore
    }
  }

  return false;
}

async function inspectPage(targetPage) {
  return targetPage.evaluate(() => {
    const text = (document.body?.innerText || '').slice(0, 4000);
    const lowerText = text.toLowerCase();
    return {
      title: document.title || '',
      href: window.location.href || '',
      text,
      noteAnchorCount: document.querySelectorAll('a[href*="/explore/"], a[href*="/discovery/item/"]').length,
      hasLoginText: text.includes('登录后查看搜索结果')
        || text.includes('手机号登录')
        || text.includes('扫码登录')
        || lowerText.includes('log in')
        || lowerText.includes('sign in')
        || lowerText.includes('scan code')
    };
  });
}

async function inspectLoginCandidate(targetPage) {
  const state = await inspectPage(targetPage);
  const cookies = await context.cookies(...COOKIE_ORIGINS);
  const cookieString = serializeCookies(cookies);
  const names = new Set(cookies.map((item) => item.name));
  const hasA1 = names.has('a1');
  const hasWebSession = names.has('web_session');

  return {
    hasCandidate: Boolean(cookieString) && hasA1 && hasWebSession,
    state,
    cookieString,
    hasA1,
    hasWebSession
  };
}

async function probeLoggedInState(targetPage, targetUrl) {
  try {
    await targetPage.goto(targetUrl, { waitUntil: 'domcontentloaded', timeout: 60000 });
    await targetPage.waitForTimeout(1800);
    await dismissDialogs(targetPage);
  } catch (error) {
    // ignore and use current page state
  }

  const next = await inspectLoginCandidate(targetPage);
  const confirmed = next.hasCandidate && (next.state.noteAnchorCount > 0 || !next.state.hasLoginText);
  return {
    confirmed,
    ...next
  };
}

async function closeEverything(exitCode = 0) {
  if (closing) return;
  closing = true;

  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }

  try {
    if (context) {
      await context.close();
    }
  } catch (error) {
    // ignore
  }

  try {
    if (tempProfileDir && fs.existsSync(tempProfileDir)) {
      fs.rmSync(tempProfileDir, { recursive: true, force: true });
    }
  } catch (error) {
    // ignore
  }

  process.exit(exitCode);
}

async function main() {
  const spiderRoot = options.spiderRoot;
  const chromePath = options.chromePath || DEFAULT_CHROME_PATH;
  const targetUrl = options.targetUrl || DEFAULT_TARGET_URL;
  const proxyUrl = String(options.proxyUrl || '').trim();
  const profileStrategy = options.profileStrategy === 'temporary' ? 'temporary' : 'persistent';
  const useSystemChromeProfile = options.useSystemChromeProfile !== false && profileStrategy === 'persistent';
  const preferredChromeProfile = String(options.chromeProfileName || '').trim();
  let profileDir = profileStrategy === 'temporary'
    ? fs.mkdtempSync(path.join(os.tmpdir(), 'xhs-scan-'))
    : path.resolve(options.profileDir || resolveDefaultProfileDir());
  tempProfileDir = profileStrategy === 'temporary' ? profileDir : '';

  if (spiderRoot && !fs.existsSync(spiderRoot)) {
    throw new Error(`Spider_XHS 根目录不存在：${spiderRoot}`);
  }

  if (!fs.existsSync(chromePath)) {
    throw new Error(`未找到 Chrome：${chromePath}`);
  }

  const launchArgs = [
    '--start-maximized',
    '--disable-background-networking',
    '--disable-component-update',
    '--disable-sync',
    '--disable-features=OptimizationHints,OptimizationGuideModelDownloading,OptimizationGuideOnDeviceModel'
  ];
  const proxyConfig = parseProxyConfig(proxyUrl);
  if (useSystemChromeProfile) {
    const systemChromeUserDataDir = resolveSystemChromeUserDataDir();
    if (!fs.existsSync(systemChromeUserDataDir)) {
      throw new Error(`未找到本机 Google Chrome 资料目录：${systemChromeUserDataDir}`);
    }

    const detectedProfile = detectBestChromeProfile(systemChromeUserDataDir, preferredChromeProfile);
    if (!detectedProfile || !detectedProfile.dirName) {
      throw new Error('未找到可用的 Google Chrome 登录资料，请先在常规 Chrome 中登录 rednote.com。');
    }

    selectedChromeProfile = detectedProfile.displayName || detectedProfile.dirName;
    profileDir = copyChromeProfileIntoTempUserDataDir(systemChromeUserDataDir, detectedProfile.dirName);
    tempProfileDir = profileDir;
    launchArgs.push(`--profile-directory=${detectedProfile.dirName}`);
  }

  fs.mkdirSync(profileDir, { recursive: true });

  const { chromium } = loadPlaywright(spiderRoot);
  context = await chromium.launchPersistentContext(profileDir, {
    executablePath: chromePath,
    headless: false,
    viewport: { width: 1440, height: 960 },
    locale: 'zh-CN',
    userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36',
    proxy: proxyConfig || undefined,
    args: launchArgs
  });

  page = context.pages()[0] || await context.newPage();
  send({
    type: 'status',
    status: 'starting',
    message: useSystemChromeProfile
      ? `正在打开常规 Chrome 登录窗口，并复用你当前的 Google Chrome 资料${selectedChromeProfile ? `（${selectedChromeProfile}）` : ''}...`
      : (profileStrategy === 'temporary' ? '正在打开全新临时扫码登录窗口...' : '正在打开常规扫码登录窗口...')
  });

  await page.goto(targetUrl, { waitUntil: 'domcontentloaded', timeout: 60000 });
  await page.waitForTimeout(2500);
  await dismissDialogs(page);
  await tryOpenLogin(page);
  await page.bringToFront();

  send({
    type: 'status',
    status: 'awaiting_scan',
    message: useSystemChromeProfile
      ? `已打开 rednote.com/explore，并复用你当前 Google Chrome 的登录资料${selectedChromeProfile ? `（${selectedChromeProfile}）` : ''}。如果这个资料里已经登录，通常无需重新扫码。`
      : profileStrategy === 'temporary'
      ? '已打开全新的临时 Chrome 登录窗口（不复用旧 Cookie）。请直接扫码登录，成功后会自动校验并同步 Cookie。'
      : '已打开常规 Chrome 登录窗口（会保留上次登录资料，不再按无痕方式启动）。请直接扫码登录，成功后会自动校验并同步 Cookie。'
  });

  const evaluateLogin = async () => {
    try {
      if (page.isClosed()) {
        send({
          type: 'error',
          status: 'error',
          message: '扫码窗口已被关闭，登录已取消。'
        });
        await closeEverything(1);
        return;
      }

      await dismissDialogs(page);
      const result = await inspectLoginCandidate(page);

      if (result.hasCandidate && result.cookieString && result.cookieString !== lastReportedCookie) {
        lastReportedCookie = result.cookieString;
        send({
          type: 'candidate',
          status: 'awaiting_scan',
          message: '检测到新的登录候选 Cookie，正在等待页面确认最终登录态...',
          cookie: result.cookieString,
          cookiePreview: maskCookie(result.cookieString),
          currentUrl: result.state.href
        });
      }

      if (result.hasCandidate && Date.now() - lastProbeAt > 4000) {
        lastProbeAt = Date.now();
        const probeResult = await probeLoggedInState(page, targetUrl);

        if (probeResult.confirmed) {
          send({
            type: 'success',
            status: 'success',
            message: useSystemChromeProfile
              ? '已成功复用当前 Chrome 登录态，Cookie 已抓取并通过页面校验。'
              : '扫码登录成功，Cookie 已抓取并通过页面校验。',
            cookie: probeResult.cookieString || result.cookieString,
            cookiePreview: maskCookie(probeResult.cookieString || result.cookieString),
            currentUrl: probeResult.state.href
          });
          await closeEverything(0);
          return;
        }
      }

      send({
        type: 'status',
        status: 'awaiting_scan',
        message: result.hasCandidate
          ? '已检测到候选登录会话，正在等待登录态稳定，请不要关闭窗口。'
          : result.hasA1
            ? '已检测到访客基础 Cookie，尚未完成登录，请继续在 rednote.com 页面完成登录。'
          : '请在打开的 Chrome 登录窗口中完成 rednote.com 登录。',
        currentUrl: result.state.href
      });
    } catch (error) {
      send({
        type: 'error',
        status: 'error',
        message: error instanceof Error ? error.message : String(error)
      });
      await closeEverything(1);
    }
  };

  await evaluateLogin();
  pollTimer = setInterval(evaluateLogin, 2000);
}

process.on('message', async (message) => {
  if (message?.action === 'verified') {
    send({
      type: 'success',
      status: 'success',
      message: '扫码登录成功，Cookie 已校验通过。'
    });
    await closeEverything(0);
    return;
  }

  if (message?.action === 'cancel') {
    send({
      type: 'cancelled',
      status: 'cancelled',
      message: '已取消扫码登录。'
    });
    await closeEverything(0);
  }
});

process.on('SIGINT', () => closeEverything(0));
process.on('SIGTERM', () => closeEverything(0));

main().catch(async (error) => {
  send({
    type: 'error',
    status: 'error',
    message: error instanceof Error ? error.message : String(error)
  });
  await closeEverything(1);
});
