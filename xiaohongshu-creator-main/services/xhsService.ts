import { monitoredApiCall } from "./apiMonitor";
import { configRepo } from "./repository";

export interface XhsNoteData {
  noteId: string;
  title: string;
  desc: string;
  images: { url: string; height?: number; width?: number }[];
  user: { nickname: string; avatar: string; userId: string };
  interactInfo?: {
    likedCount: string;
    collectedCount?: string;
    commentCount?: string;
  };
}

type XhsServiceMode = 'spider_xhs' | 'legacy_api';

const DEFAULT_LEGACY_API_URL = "https://xiaohongshu.day/api/v1/note";
const DEFAULT_SPIDER_BASE_URL = "http://127.0.0.1:5088";
const XHS_URL_REGEX = /(?:https?:\/\/)?(?:www\.)?(?:xiaohongshu\.com|xhslink\.com|xiaohongshu\.cn|xhslink\.cn|rednote\.com)\/[a-zA-Z0-9\/_\-\.\?\=\&\%\#]+/g;

/**
 * 从文本中精准提取所有小红书链接
 * 支持无协议头链接、/o/ 短链、rednote 域名、特殊字符
 */
export const extractXhsUrls = (text: string): string[] => {
  if (!text) return [];

  const matches = text.match(XHS_URL_REGEX);
  if (!matches) return [];

  const cleanUrls = matches.map(url => {
    let clean = url.trim();
    clean = clean.replace(/[\uFF00-\uFFEF\s\,\;\!\?。，；！？]+$/, "");
    if (clean.endsWith('.')) clean = clean.slice(0, -1);
    if (!clean.startsWith('http')) clean = `https://${clean}`;
    return clean;
  });

  return Array.from(new Set(cleanUrls));
};

/**
 * 带超时的 Fetch 辅助函数
 */
const fetchWithTimeout = async (resource: string, options: RequestInit = {}, timeout = 8000) => {
  const controller = new AbortController();
  const id = setTimeout(() => controller.abort(), timeout);
  try {
    const response = await fetch(resource, {
      ...options,
      signal: controller.signal
    });
    clearTimeout(id);
    return response;
  } catch (error) {
    clearTimeout(id);
    throw error;
  }
};

/**
 * 尝试在客户端解析短链接
 * 支持 JS 跳转和 NoteID 搜索
 */
const resolveShortLink = async (shortUrl: string): Promise<string> => {
  if (!shortUrl.includes('xhslink.com') && !shortUrl.includes('/o/') && !shortUrl.includes('xiaohongshu.cn')) {
    return shortUrl;
  }

  console.log(`[XHS] 尝试解析短链: ${shortUrl}`);
  const secureUrl = shortUrl.replace(/^http:\/\//, 'https://');

  const timestamp = Date.now();
  const proxies = [
    (u: string) => `https://corsproxy.io/?${encodeURIComponent(u)}&_t=${timestamp}`,
    (u: string) => `https://api.allorigins.win/raw?url=${encodeURIComponent(u)}&timestamp=${timestamp}`,
    (u: string) => `https://api.codetabs.com/v1/proxy?quest=${encodeURIComponent(u)}&_t=${timestamp}`
  ];

  for (const makeProxyUrl of proxies) {
    try {
      const proxyUrl = makeProxyUrl(secureUrl);
      const response = await fetchWithTimeout(proxyUrl, {
        method: 'GET',
        cache: 'no-store',
        referrerPolicy: 'no-referrer',
        headers: {
          'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36'
        }
      }, 8000);

      const rawHtml = await response.text();
      const html = rawHtml
        .replace(/\\u002F/gi, "/")
        .replace(/\\\//g, "/")
        .replace(/&quot;/g, '"')
        .replace(/\\u0026/gi, "&");

      const normalize = (u: string) => {
        if (u.startsWith('/')) return `https://www.xiaohongshu.com${u}`;
        if (u.startsWith('http://')) return u.replace(/^http:/, 'https:');
        return u;
      };

      const canonicalMatch = html.match(/<link\s+rel=["']canonical["']\s+href=["']([^"']+)["']/i);
      if (canonicalMatch?.[1]) {
        console.log("[XHS] 解析成功 (Canonical)");
        return normalize(canonicalMatch[1]);
      }

      const jsMatch = html.match(/window\.location\.replace\s*\(\s*['"]([^'"]+)['"]\s*\)/) ||
        html.match(/window\.location\.href\s*=\s*['"]([^'"]+)['"]/) ||
        html.match(/window\.location\s*=\s*['"]([^'"]+)['"]/) ||
        html.match(/['"](https?:\/\/(?:www\.)?xiaohongshu\.com\/discovery\/item\/[^'"]+)['"]/);

      if (jsMatch?.[1]) {
        console.log("[XHS] 解析成功 (JS Redirect)");
        return normalize(jsMatch[1]);
      }

      const metaMatch = html.match(/property="og:url"\s+content="([^"]+)"/i);
      if (metaMatch?.[1]) {
        console.log("[XHS] 解析成功 (Meta OG)");
        return normalize(metaMatch[1]);
      }

      const schemeMatch = html.match(/xhsdiscover:\/\/item\/([a-zA-Z0-9]+)/i);
      if (schemeMatch?.[1]) {
        console.log(`[XHS] 解析成功 (Scheme): ${schemeMatch[1]}`);
        return `https://www.xiaohongshu.com/discovery/item/${schemeMatch[1]}`;
      }

      const idMatch = html.match(/["']?noteId["']?\s*[:=]\s*["']([a-f0-9]{24})["']/i) ||
        html.match(/\/discovery\/item\/([a-f0-9]{24})/) ||
        html.match(/\/explore\/([a-f0-9]{24})/);

      if (idMatch?.[1]) {
        console.log(`[XHS] 暴力匹配到 NoteID: ${idMatch[1]}`);
        return `https://www.xiaohongshu.com/discovery/item/${idMatch[1]}`;
      }

      const linkMatch = html.match(/(?:https?:\/\/)(?:www\.|xingin\.)?xiaohongshu\.com\/(?:discovery\/item|explore)\/[a-zA-Z0-9]+(?:\?[^"'\s]*)?/);
      if (linkMatch?.[0]) {
        console.log("[XHS] 解析成功 (Deep Regex)");
        return normalize(linkMatch[0]);
      }
    } catch (e) {
      console.warn(`[XHS] Proxy failed:`, e);
    }
  }

  console.warn("[XHS] 短链解析在前端失败，将使用原始链接继续处理");
  return shortUrl;
};

const normalizeMode = (config: any): XhsServiceMode => {
  if (config?.serviceMode === 'legacy_api') return 'legacy_api';
  if (config?.serviceMode === 'spider_xhs') return 'spider_xhs';
  return String(config?.apiUrl || '').includes('xiaohongshu.day') ? 'legacy_api' : 'spider_xhs';
};

const hasXsecToken = (url: string): boolean => {
  try {
    return !!new URL(url).searchParams.get('xsec_token');
  } catch (error) {
    return false;
  }
};

const toSafeString = (value: any, fallback = ''): string => {
  if (value === null || value === undefined) return fallback;
  return String(value);
};

const pickBestImage = (image: any): { url: string; width?: number; height?: number } | null => {
  const infoList = Array.isArray(image?.info_list) ? image.info_list.filter((item: any) => item?.url) : [];
  const ranked = [...infoList].sort((a: any, b: any) => {
    const aScore = (a?.width || 0) * (a?.height || 0);
    const bScore = (b?.width || 0) * (b?.height || 0);
    return bScore - aScore;
  });

  const best = ranked[0] || image;
  if (!best?.url) return null;

  return {
    url: best.url,
    width: best.width,
    height: best.height
  };
};

const normalizeSpiderNote = (spiderResponse: any, noteUrl: string): XhsNoteData => {
  const result = spiderResponse?.result || {};
  const raw = result?.raw || {};
  const item = raw?.data?.items?.[0];
  const noteCard = item?.note_card || {};
  const parsed = result?.parsed || {};

  const rawImages = Array.isArray(noteCard?.image_list) ? noteCard.image_list : [];
  const images = rawImages
    .map(pickBestImage)
    .filter((item: { url: string } | null): item is { url: string; width?: number; height?: number } => !!item && !!item.url);

  const noteId = toSafeString(item?.id || parsed?.note_id);
  const title = toSafeString(noteCard?.title || parsed?.title || '无标题').trim() || '无标题';
  const desc = toSafeString(noteCard?.desc);
  const user = noteCard?.user || {};
  const interact = noteCard?.interact_info || {};

  if (!noteId && !title && !desc) {
    throw new Error(spiderResponse?.message || 'Spider_XHS 返回数据为空');
  }

  return {
    noteId: noteId || noteUrl,
    title,
    desc,
    images,
    user: {
      nickname: toSafeString(user?.nickname || parsed?.nickname || '未知博主'),
      avatar: toSafeString(user?.avatar),
      userId: toSafeString(user?.user_id)
    },
    interactInfo: {
      likedCount: toSafeString(interact?.liked_count || parsed?.liked_count || '0'),
      collectedCount: toSafeString(interact?.collected_count || ''),
      commentCount: toSafeString(interact?.comment_count || parsed?.comment_count || '0')
    }
  };
};

const normalizeSpiderError = (rawMessage: string): string => {
  if (!rawMessage) return 'Spider_XHS 提取失败';
  if (rawMessage.includes('当前操作需要 COOKIES')) {
    return 'Spider_XHS 未配置登录 Cookie。请先在系统配置里填写小红书 Cookie，或先在 Spider_XHS 网页控制台保存 Cookie。';
  }
  if (rawMessage.includes('Connection refused') || rawMessage.includes('Failed to fetch') || rawMessage.includes('无法连接 Spider_XHS 服务')) {
    return '无法连接 Spider_XHS 服务。请先启动 Spider_XHS 网页控制台（默认地址 http://127.0.0.1:5088）。';
  }
  if (rawMessage.includes('xsec_token')) {
    return 'Spider_XHS 需要带 xsec_token 的完整笔记链接。请在浏览器打开笔记后，复制地址栏完整链接再重试。';
  }
  return rawMessage;
};

const fetchViaSpiderXhs = async (noteUrl: string, spiderBaseUrl: string, cookies: string): Promise<XhsNoteData> => {
  if (!hasXsecToken(noteUrl)) {
    throw new Error('Spider_XHS 需要带 xsec_token 的完整笔记链接。请在浏览器打开笔记后，复制地址栏完整链接再重试。');
  }

  const response = await fetch('/api/xhs-proxy', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      spiderBaseUrl,
      noteUrl,
      cookies
    })
  });

  let payload: any = null;
  try {
    payload = await response.json();
  } catch (error) {
    throw new Error('Spider_XHS 代理返回了无法解析的响应');
  }

  if (!response.ok || payload?.success === false) {
    throw new Error(normalizeSpiderError(payload?.message || `请求失败 (${response.status})`));
  }

  return normalizeSpiderNote(payload, noteUrl);
};

const fetchViaLegacyApi = async (noteUrl: string, apiKey: string, apiUrl: string): Promise<XhsNoteData> => {
  if (!apiKey) throw new Error("❌ 系统未配置小红书 API Key");

  const response = await fetch(apiUrl || DEFAULT_LEGACY_API_URL, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Authorization': `Bearer ${apiKey}`
    },
    body: JSON.stringify({ url: noteUrl }),
    referrerPolicy: 'no-referrer'
  });

  if (!response.ok) {
    const errText = await response.text().catch(() => '');

    if (response.status === 401) throw new Error("API Key 无效");
    if (response.status === 402) throw new Error("API 余额不足");
    if (response.status === 500) {
      if (noteUrl.includes('xhslink.com') || noteUrl.includes('/o/')) {
        throw new Error("短链接自动解析失败。请尝试在浏览器中打开链接，复制地址栏中的长链接 (xiaohongshu.com/...) 后重试。");
      }
      throw new Error("解析服务返回 500 错误。可能是笔记内容受限(私密/审核中)或链接参数已失效。");
    }

    throw new Error(`请求失败 (${response.status}): ${errText.substring(0, 100)}`);
  }

  const result = await response.json();
  if (result.code !== 0 && result.code !== 200) {
    throw new Error(result.msg || result.message || '解析异常');
  }

  const data = result.data || result;
  if (!data) throw new Error("返回数据为空");
  return data as XhsNoteData;
};

/**
 * 解析单个小红书链接获取内容
 */
export const fetchXhsNote = async (url: string): Promise<XhsNoteData> => {
  return monitoredApiCall('xhs', async () => {
    const cleanUrl = url.trim();
    if (!cleanUrl) throw new Error("URL 不能为空");

    let finalUrl = cleanUrl;
    try {
      finalUrl = await resolveShortLink(cleanUrl);
    } catch (e) {
      console.warn("Short link resolution skipped", e);
    }

    try {
      if (finalUrl.includes('xiaohongshu.com') || finalUrl.includes('rednote.com')) {
        finalUrl = finalUrl.replace(/^http:\/\//, 'https://');
      }
    } catch (e) {}

    const config = await configRepo.getSystemConfig();
    const mode = normalizeMode(config.xhs);

    try {
      if (mode === 'spider_xhs') {
        const spiderBaseUrl = (config.xhs.apiUrl || DEFAULT_SPIDER_BASE_URL).trim() || DEFAULT_SPIDER_BASE_URL;
        const cookies = (config.xhs.cookie || "").trim();
        return await fetchViaSpiderXhs(finalUrl, spiderBaseUrl, cookies);
      }

      const apiKey = (config.xhs.apiKey || "").trim();
      const targetApi = (config.xhs.apiUrl || DEFAULT_LEGACY_API_URL).trim() || DEFAULT_LEGACY_API_URL;
      return await fetchViaLegacyApi(finalUrl, apiKey, targetApi);
    } catch (err: any) {
      console.error("XHS Fetch Error:", err);
      let msg = err?.message || "请求失败";
      if (msg.includes('Failed to fetch')) msg = "无法连接解析服务器 (跨域或网络错误)";
      throw new Error(msg);
    }
  });
};
