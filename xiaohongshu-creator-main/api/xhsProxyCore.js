import vm from 'node:vm';

const DEFAULT_SPIDER_BASE_URL = 'http://127.0.0.1:5088';
const INITIAL_STATE_MARKER = 'window.__INITIAL_STATE__=';
const DEFAULT_HTML_HEADERS = {
  'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36',
  Accept: 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8'
};

export const normalizeSpiderBaseUrl = (rawUrl) => {
  let url = String(rawUrl || DEFAULT_SPIDER_BASE_URL).trim();
  if (!url) url = DEFAULT_SPIDER_BASE_URL;
  if (!/^https?:\/\//i.test(url)) {
    url = `http://${url}`;
  }
  return url.replace(/\/+$/, '');
};

export const readJsonBody = async (stream) => {
  const chunks = [];
  for await (const chunk of stream) {
    chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
  }

  const raw = Buffer.concat(chunks).toString('utf8').trim();
  if (!raw) return {};
  return JSON.parse(raw);
};

const parseJsonResponse = async (response) => {
  const text = await response.text();
  if (!text) return {};

  try {
    return JSON.parse(text);
  } catch (error) {
    return {
      success: false,
      message: 'Spider_XHS 返回了无法解析的响应',
      rawText: text.slice(0, 500)
    };
  }
};

const normalizeAssetUrl = (url) => {
  const value = String(url || '').trim();
  if (!value) return '';
  if (value.startsWith('//')) return `https:${value}`;
  if (value.startsWith('http://')) return value.replace(/^http:\/\//i, 'https://');
  return value;
};

const extractNoteIdFromUrl = (noteUrl) => {
  try {
    const parsed = new URL(noteUrl);
    const parts = parsed.pathname.split('/').filter(Boolean);
    return parts[parts.length - 1] || '';
  } catch (error) {
    return '';
  }
};

const hasSpiderItems = (payload) => {
  if (!payload || typeof payload !== 'object') return false;
  const rawItems = payload?.result?.raw?.data?.items;
  if (Array.isArray(rawItems) && rawItems.length > 0) return true;
  const directItems = payload?.data?.items;
  return Array.isArray(directItems) && directItems.length > 0;
};

const extractInitialState = (html) => {
  const start = html.indexOf(INITIAL_STATE_MARKER);
  if (start < 0) {
    throw new Error('页面里未找到 __INITIAL_STATE__');
  }

  const scriptStart = start + INITIAL_STATE_MARKER.length;
  const scriptEnd = html.indexOf('</script>', scriptStart);
  if (scriptEnd < 0) {
    throw new Error('页面状态脚本不完整');
  }

  const scriptBody = html.slice(scriptStart, scriptEnd).trim();
  if (!scriptBody) {
    throw new Error('页面状态脚本为空');
  }

  return vm.runInNewContext(`(${scriptBody})`, {}, { timeout: 1000 });
};

const buildFallbackSpiderPayload = (noteUrl, noteState) => {
  const imageList = Array.isArray(noteState?.imageList) ? noteState.imageList : [];
  const images = imageList
    .map((image) => {
      const infoList = Array.isArray(image?.infoList)
        ? image.infoList
            .map((item) => ({
              url: normalizeAssetUrl(item?.url)
            }))
            .filter((item) => item.url)
        : [];

      const bestUrl =
        normalizeAssetUrl(image?.url) ||
        normalizeAssetUrl(image?.urlDefault) ||
        normalizeAssetUrl(image?.urlPre) ||
        infoList[0]?.url ||
        '';

      if (!bestUrl) return null;

      return {
        url: bestUrl,
        width: image?.width,
        height: image?.height,
        info_list: infoList.length > 0 ? infoList : [{ url: bestUrl, width: image?.width, height: image?.height }]
      };
    })
    .filter(Boolean);

  const item = {
    id: String(noteState?.noteId || extractNoteIdFromUrl(noteUrl) || ''),
    note_card: {
      title: String(noteState?.title || '').trim(),
      desc: String(noteState?.desc || ''),
      image_list: images,
      user: {
        user_id: String(noteState?.user?.userId || ''),
        nickname: String(noteState?.user?.nickname || ''),
        avatar: normalizeAssetUrl(noteState?.user?.avatar)
      },
      interact_info: {
        liked_count: String(noteState?.interactInfo?.likedCount || '0'),
        collected_count: String(noteState?.interactInfo?.collectedCount || ''),
        comment_count: String(noteState?.interactInfo?.commentCount || '0')
      }
    }
  };

  return {
    success: true,
    message: '已通过页面 HTML 回退提取笔记内容',
    result: {
      raw: {
        code: 0,
        success: true,
        msg: '成功',
        data: {
          items: [item]
        }
      },
      parsed: {
        note_id: item.id,
        title: item.note_card.title,
        desc: item.note_card.desc,
        nickname: item.note_card.user.nickname,
        liked_count: item.note_card.interact_info.liked_count,
        comment_count: item.note_card.interact_info.comment_count
      }
    }
  };
};

const fetchNoteViaHtmlFallback = async (noteUrl, cookies, fetchImpl = fetch) => {
  if (!cookies) {
    throw new Error('HTML 回退提取需要有效的登录 Cookie');
  }

  const response = await fetchImpl(noteUrl, {
    method: 'GET',
    headers: {
      ...DEFAULT_HTML_HEADERS,
      Cookie: cookies
    }
  });

  if (!response.ok) {
    throw new Error(`HTML 回退请求失败 (${response.status})`);
  }

  const html = await response.text();
  if (!html) {
    throw new Error('HTML 回退拿到空页面');
  }

  const initialState = extractInitialState(html);
  const noteDetailMap = initialState?.note?.noteDetailMap;
  if (!noteDetailMap || typeof noteDetailMap !== 'object') {
    throw new Error('页面状态里没有 noteDetailMap');
  }

  const noteId = extractNoteIdFromUrl(noteUrl);
  const targetEntry =
    (noteId && noteDetailMap[noteId]) ||
    Object.values(noteDetailMap).find((entry) => entry?.note?.noteId) ||
    null;

  const noteState = targetEntry?.note;
  if (!noteState?.noteId) {
    throw new Error('页面状态里没有可用的笔记详情');
  }

  return buildFallbackSpiderPayload(noteUrl, noteState);
};

const callSpiderHttpApi = async (spiderBaseUrl, cookies, noteUrl, fetchImpl = fetch) => {
  if (cookies) {
    const configResponse = await fetchImpl(`${spiderBaseUrl}/api/config`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json'
      },
      body: JSON.stringify({
        action: 'save',
        cookies
      })
    });

    const configResult = await parseJsonResponse(configResponse);
    if (!configResponse.ok || configResult?.success === false) {
      throw new Error(configResult?.message || 'Spider_XHS Cookie 保存失败');
    }
  }

  const runResponse = await fetchImpl(`${spiderBaseUrl}/api/run`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      operation_id: 'pc_note_info',
      values: {
        note_url: noteUrl
      }
    })
  });

  return {
    status: runResponse.status || 200,
    body: await parseJsonResponse(runResponse)
  };
};

export const proxySpiderXhs = async (payload, fetchImpl = fetch) => {
  const spiderBaseUrl = normalizeSpiderBaseUrl(payload?.spiderBaseUrl);
  const cookies = String(payload?.cookies || '').trim();
  const noteUrl = String(payload?.noteUrl || '').trim();

  if (!noteUrl) {
    return {
      status: 400,
      body: {
        success: false,
        message: 'noteUrl 不能为空'
      }
    };
  }

  let spiderError = '';

  try {
    const spiderResult = await callSpiderHttpApi(spiderBaseUrl, cookies, noteUrl, fetchImpl);
    if (spiderResult.status < 400 && spiderResult.body?.success !== false && hasSpiderItems(spiderResult.body)) {
      return spiderResult;
    }

    spiderError = spiderResult.body?.message || `Spider_XHS 返回空数据 (${spiderResult.status})`;
  } catch (error) {
    spiderError = error instanceof Error ? error.message : String(error);
  }

  try {
    const fallbackBody = await fetchNoteViaHtmlFallback(noteUrl, cookies, fetchImpl);
    return {
      status: 200,
      body: {
        ...fallbackBody,
        fallbackReason: spiderError || 'Spider_XHS 未返回有效数据',
        spiderBaseUrl
      }
    };
  } catch (fallbackError) {
    return {
      status: 502,
      body: {
        success: false,
        message: `Spider_XHS 与 HTML 回退都失败：${fallbackError instanceof Error ? fallbackError.message : String(fallbackError)}`,
        fallbackReason: spiderError,
        spiderBaseUrl
      }
    };
  }
};
