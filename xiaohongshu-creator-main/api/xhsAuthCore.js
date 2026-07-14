import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fork, spawn, spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import net from 'node:net';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const DEFAULT_SPIDER_BASE_URL = 'http://127.0.0.1:5088';
const DEFAULT_REDNOTE_PROXY_URL = 'socks5://sk5:Sk5A8Hn4zKp2Tq7v@43.155.218.15:443';

let activeSession = null;

const isFinalStatus = (status) => ['success', 'error', 'cancelled', 'stopped'].includes(status);

const createSessionSummary = () => {
  if (!activeSession) {
    return {
      running: false,
      status: 'idle',
      message: '尚未开始扫码登录。'
    };
  }

  return {
    running: !!activeSession.running,
    sessionId: activeSession.sessionId,
    status: activeSession.status,
    message: activeSession.message,
    startedAt: activeSession.startedAt,
    updatedAt: activeSession.updatedAt,
    cookie: activeSession.cookie || '',
    cookiePreview: activeSession.cookiePreview || '',
    spiderRoot: activeSession.spiderRoot,
    spiderBaseUrl: activeSession.spiderBaseUrl,
    currentUrl: activeSession.currentUrl || '',
    profileStrategy: activeSession.profileStrategy || 'persistent',
    targetUrl: activeSession.targetUrl || '',
    proxyUrl: activeSession.proxyUrl || ''
  };
};

const readJsonBody = async (stream) => {
  if (!stream) return {};

  if (typeof stream === 'object' && !stream.on && !stream[Symbol.asyncIterator]) {
    return stream;
  }

  const chunks = [];
  for await (const chunk of stream) {
    chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
  }
  const raw = Buffer.concat(chunks).toString('utf8').trim();
  if (!raw) return {};
  return JSON.parse(raw);
};

const normalizeSpiderBaseUrl = (rawUrl) => {
  let url = String(rawUrl || DEFAULT_SPIDER_BASE_URL).trim();
  if (!url) url = DEFAULT_SPIDER_BASE_URL;
  if (!/^https?:\/\//i.test(url)) {
    url = `http://${url}`;
  }
  return url.replace(/\/+$/, '');
};

const normalizeProxyUrl = (rawUrl) => {
  const url = String(rawUrl || '').trim();
  if (!url) return '';
  if (/^https?:\/\//i.test(url)) return url;
  if (/^socks(?:4|5|5h)?:\/\//i.test(url)) return url.replace(/^socks5h:\/\//i, 'socks5://');
  return `http://${url}`;
};

const parseProxyUrl = (rawUrl) => {
  const value = normalizeProxyUrl(rawUrl);
  if (!value) return null;
  try {
    return new URL(value);
  } catch {
    return null;
  }
};

const waitForPort = (port, host = '127.0.0.1', timeoutMs = 6000) => new Promise((resolve, reject) => {
  const startedAt = Date.now();
  const tick = () => {
    const socket = net.createConnection({ host, port });
    socket.once('connect', () => {
      socket.destroy();
      resolve(true);
    });
    socket.once('error', () => {
      socket.destroy();
      if (Date.now() - startedAt > timeoutMs) {
        reject(new Error(`本地代理桥启动超时：${host}:${port}`));
      } else {
        setTimeout(tick, 150);
      }
    });
  };
  tick();
});

const allocateLocalPort = () => new Promise((resolve, reject) => {
  const server = net.createServer();
  server.once('error', reject);
  server.listen(0, '127.0.0.1', () => {
    const address = server.address();
    const port = typeof address === 'object' && address ? address.port : 0;
    server.close(() => {
      if (port) resolve(port);
      else reject(new Error('未能分配本地代理端口'));
    });
  });
});

const startBrowserProxyBridge = async (upstreamProxyUrl) => {
  const bridgePath = path.resolve(__dirname, '..', '..', 'rednote_proxy_bridge.py');
  if (!fs.existsSync(bridgePath)) {
    throw new Error(`未找到浏览器代理桥：${bridgePath}`);
  }
  const port = await allocateLocalPort();

  const child = spawn('python3', [bridgePath], {
    cwd: path.dirname(bridgePath),
    env: {
      ...process.env,
      LOCAL_PORT: String(port),
      UPSTREAM_URI: upstreamProxyUrl,
      UPSTREAM_CONNECT_CONCURRENCY: process.env.UPSTREAM_CONNECT_CONCURRENCY || '1'
    },
    stdio: ['ignore', 'ignore', 'ignore']
  });

  child.unref();
  await waitForPort(port);
  return {
    child,
    browserProxyUrl: `http://127.0.0.1:${port}`
  };
};

const resolveBrowserProxy = async (proxyUrl) => {
  const parsed = parseProxyUrl(proxyUrl);
  const scheme = parsed?.protocol?.replace(':', '').toLowerCase() || '';
  const hasAuth = !!(parsed?.username || parsed?.password);
  if (scheme.startsWith('socks') && hasAuth) {
    return startBrowserProxyBridge(proxyUrl);
  }
  return {
    child: null,
    browserProxyUrl: proxyUrl
  };
};

const stopProxyBridge = (session) => {
  try {
    session?.proxyBridge?.kill?.();
  } catch {
    // ignore
  }
};

const resolveDefaultProfileDir = () => {
  const home = os.homedir();
  if (process.platform === 'darwin') {
    return path.join(home, 'Library', 'Application Support', 'xiaohongshu-creator-main', 'chrome-auth-profile');
  }
  if (process.platform === 'win32') {
    return path.join(home, 'AppData', 'Local', 'xiaohongshu-creator-main', 'chrome-auth-profile');
  }
  return path.join(home, '.xiaohongshu-creator-main', 'chrome-auth-profile');
};

const detectSpiderRoot = (providedPath) => {
  const candidates = [];

  if (providedPath) candidates.push(path.resolve(providedPath));
  if (process.env.SPIDER_XHS_ROOT) candidates.push(path.resolve(process.env.SPIDER_XHS_ROOT));

  const home = os.homedir();
  candidates.push(
    path.join(home, 'Downloads', 'Spider_XHS'),
    path.join(home, 'Downloads', '小红书数据', 'Spider_XHS'),
    path.resolve(process.cwd(), '../Spider_XHS'),
    path.resolve(process.cwd(), '../../Spider_XHS')
  );

  try {
    const downloadsDir = path.join(home, 'Downloads');
    if (fs.existsSync(downloadsDir)) {
      for (const entry of fs.readdirSync(downloadsDir, { withFileTypes: true })) {
        if (!entry.isDirectory()) continue;
        candidates.push(path.join(downloadsDir, entry.name, 'Spider_XHS'));
      }
    }
  } catch (error) {
    // ignore
  }

  for (const candidate of candidates) {
    if (!candidate) continue;
    const webappFile = path.join(candidate, 'webapp.py');
    const packageFile = path.join(candidate, 'package.json');
    if (fs.existsSync(webappFile) && fs.existsSync(packageFile)) {
      return candidate;
    }
  }

  return '';
};

const syncCookieToSpider = async (spiderBaseUrl, cookie) => {
  if (!cookie) {
    return { success: false, message: 'Cookie 为空' };
  }

  try {
    const response = await fetch(`${normalizeSpiderBaseUrl(spiderBaseUrl)}/api/config`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json'
      },
      body: JSON.stringify({
        action: 'save',
        cookies: cookie
      })
    });

    const data = await response.json().catch(() => ({}));
    return {
      success: response.ok && data?.success !== false,
      message: data?.message || (response.ok ? 'Cookie 已同步到 Spider_XHS' : 'Cookie 同步失败')
    };
  } catch (error) {
    return {
      success: false,
      message: `Cookie 已获取，但同步到 Spider_XHS 失败：${error instanceof Error ? error.message : String(error)}`
    };
  }
};

const clearSpiderCookie = async (spiderBaseUrl) => {
  try {
    await fetch(`${normalizeSpiderBaseUrl(spiderBaseUrl)}/api/config`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json'
      },
      body: JSON.stringify({
        action: 'clear'
      })
    });
  } catch (error) {
    // ignore
  }
};

const verifyCookieWithSpider = async (spiderBaseUrl) => {
  try {
    const response = await fetch(`${normalizeSpiderBaseUrl(spiderBaseUrl)}/api/run`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json'
      },
      body: JSON.stringify({
        operation_id: 'pc_self_info_v2',
        values: {}
      })
    });

    const data = await response.json().catch(() => ({}));
    return {
      success: response.ok && data?.success !== false,
      message: data?.message || (response.ok ? 'Cookie 校验通过' : 'Cookie 校验失败')
    };
  } catch (error) {
    return {
      success: false,
      message: `Cookie 校验失败：${error instanceof Error ? error.message : String(error)}`
    };
  }
};

const probeChromeCookieDirectly = ({ chromeProfileName = '', spiderRoot = '', proxyUrl = '' }) => {
  const scriptPath = path.join(__dirname, 'xhsCookieProbe.py');
  if (!fs.existsSync(scriptPath)) {
    return {
      success: false,
      message: `未找到 Cookie 探测脚本：${scriptPath}`
    };
  }

  try {
    const result = spawnSync('python3', [scriptPath, JSON.stringify({ chromeProfileName, spiderRoot, proxyUrl })], {
      encoding: 'utf8',
      timeout: 120000
    });

    const stdout = String(result.stdout || '').trim();
    const stderr = String(result.stderr || '').trim();
    const parsed = stdout ? JSON.parse(stdout.split(/\n/).filter(Boolean).pop() || '{}') : {};

    if (result.status !== 0) {
      return {
        success: false,
        message: parsed?.message || stderr || '当前 Chrome Cookie 提取失败'
      };
    }

    return {
      success: !!parsed?.success,
      ...parsed,
      message: parsed?.message || '当前 Chrome Cookie 提取完成'
    };
  } catch (error) {
    return {
      success: false,
      message: `当前 Chrome Cookie 提取失败：${error instanceof Error ? error.message : String(error)}`
    };
  }
};

const attachWorkerListeners = (session) => {
  session.worker.on('message', async (message) => {
    session.updatedAt = Date.now();
    session.status = message?.status || session.status;
    session.message = message?.message || session.message;
    session.currentUrl = message?.currentUrl || session.currentUrl || '';

    if (message?.type === 'candidate') {
      session.cookie = message.cookie || '';
      session.cookiePreview = message.cookiePreview || '';
      session.status = 'awaiting_scan';
      session.message = '已检测到候选 Cookie，正在等待页面确认最终登录态...';
      return;
    }

    if (message?.type === 'success') {
      session.cookie = message.cookie || session.cookie || '';
      session.cookiePreview = message.cookiePreview || session.cookiePreview || '';
      session.status = 'success';
      session.message = message?.message || session.message;
      if (session.cookie) {
        const syncResult = await syncCookieToSpider(session.spiderBaseUrl, session.cookie);
        if (syncResult.success) {
          const verifyResult = await verifyCookieWithSpider(session.spiderBaseUrl);
          session.message = verifyResult.success
            ? '扫码登录成功，Cookie 已保存并同步到 Spider_XHS。'
            : `扫码登录成功，Cookie 已保存；Spider_XHS 已收到 Cookie，但校验暂未通过：${verifyResult.message}`;
          if (!verifyResult.success) {
            await clearSpiderCookie(session.spiderBaseUrl);
          }
        } else {
          session.message = `扫码登录成功，Cookie 已保存到当前系统；Spider_XHS 暂未同步：${syncResult.message}`;
        }
      }
      session.running = false;
      stopProxyBridge(session);
      return;
    }

    if (message?.type === 'error' || message?.type === 'cancelled') {
      session.running = false;
      stopProxyBridge(session);
    }
  });

  session.worker.on('exit', (code) => {
    session.updatedAt = Date.now();
    if (!isFinalStatus(session.status)) {
      session.status = code === 0 ? 'stopped' : 'error';
      session.message = code === 0 ? '扫码进程已结束。' : '扫码进程异常退出。';
    }
    session.running = false;
    stopProxyBridge(session);
  });
};

const startSession = async (payload) => {
  if (activeSession && activeSession.running) {
    return {
      status: 200,
      body: {
        success: true,
        session: createSessionSummary()
      }
    };
  }

  const providedSpiderRoot = String(payload?.spiderRoot || '').trim();
  const spiderRoot = detectSpiderRoot(providedSpiderRoot);

  const workerPath = path.join(__dirname, 'xhsAuthWorker.cjs');
  const chromePath = String(payload?.chromePath || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome').trim();
  const spiderBaseUrl = normalizeSpiderBaseUrl(payload?.spiderBaseUrl);
  const targetUrl = String(payload?.targetUrl || 'https://www.rednote.com/explore').trim();
  const profileStrategy = payload?.profileStrategy === 'temporary' ? 'temporary' : 'persistent';
  const profileDir = path.resolve(String(payload?.profileDir || resolveDefaultProfileDir()).trim());
  const useSystemChromeProfile = payload?.useSystemChromeProfile !== false;
  const chromeProfileName = String(payload?.chromeProfileName || '').trim();
  const proxyUrl = normalizeProxyUrl(payload?.proxyUrl || process.env.XHS_LOGIN_PROXY_URL || process.env.XHS_BROWSER_PROXY_URL || DEFAULT_REDNOTE_PROXY_URL);
  const browserProxy = await resolveBrowserProxy(proxyUrl);

  if (useSystemChromeProfile) {
    const directResult = probeChromeCookieDirectly({ chromeProfileName, spiderRoot, proxyUrl });
    if (directResult.success && directResult.cookie) {
      activeSession = {
        sessionId: `${Date.now()}`,
        status: 'success',
        message: directResult.message || '已从当前 Google Chrome 成功导入 Cookie。',
        startedAt: Date.now(),
        updatedAt: Date.now(),
        running: false,
        cookie: directResult.cookie,
        cookiePreview: directResult.cookiePreview || '',
        currentUrl: targetUrl,
        spiderRoot,
        spiderBaseUrl,
        profileStrategy,
        targetUrl,
        proxyUrl
      };

      return {
        status: 200,
        body: {
          success: true,
          session: createSessionSummary(),
          validation: directResult.validation || null,
          profileDisplayName: directResult.profileDisplayName || '',
          profileDirName: directResult.profileDirName || ''
        }
      };
    }
  }

  activeSession = {
    sessionId: `${Date.now()}`,
    status: 'starting',
    message: useSystemChromeProfile
      ? '正在打开 rednote.com，并复用你当前的 Google Chrome 登录资料...'
      : (profileStrategy === 'temporary' ? '正在打开全新临时 Chrome 扫码窗口...' : '正在打开常规 Chrome 扫码窗口...'),
    startedAt: Date.now(),
    updatedAt: Date.now(),
    running: true,
    cookie: '',
    cookiePreview: '',
    currentUrl: '',
    spiderRoot,
    spiderBaseUrl,
    profileStrategy,
    targetUrl,
    proxyUrl,
    proxyBridge: browserProxy.child,
    worker: fork(workerPath, [JSON.stringify({ spiderRoot, chromePath, targetUrl, profileStrategy, profileDir, useSystemChromeProfile, chromeProfileName, proxyUrl: browserProxy.browserProxyUrl })], {
      stdio: ['ignore', 'ignore', 'ignore', 'ipc']
    })
  };

  attachWorkerListeners(activeSession);

  return {
    status: 200,
    body: {
      success: true,
      session: createSessionSummary()
    }
  };
};

const cancelSession = async () => {
  if (!activeSession?.running || !activeSession.worker) {
    return {
      status: 200,
      body: {
        success: true,
        session: createSessionSummary()
      }
    };
  }

  activeSession.worker.send({ action: 'cancel' });
  activeSession.updatedAt = Date.now();
  activeSession.status = 'cancelled';
  activeSession.message = '正在取消扫码登录...';
  activeSession.running = false;

  return {
    status: 200,
    body: {
      success: true,
      session: createSessionSummary()
    }
  };
};

export const handleXhsAuth = async (payload) => {
  const action = String(payload?.action || 'status');

  if (action === 'start') return startSession(payload);
  if (action === 'cancel') return cancelSession();

  return {
    status: 200,
    body: {
      success: true,
      session: createSessionSummary()
    }
  };
};

export const handleXhsAuthHttp = async (req, res) => {
  const payload = req?.body && typeof req.body === 'object'
    ? req.body
    : await readJsonBody(req);

  const result = await handleXhsAuth(payload);

  if (res) {
    res.setHeader('Access-Control-Allow-Origin', '*');
    res.setHeader('Access-Control-Allow-Methods', 'POST, OPTIONS');
    res.setHeader('Access-Control-Allow-Headers', 'Content-Type');
  }

  return result;
};
