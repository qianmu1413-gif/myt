
import { configRepo } from "./repository";

interface PublishParams {
  title: string;
  content: string;
  imageUrls: string[];
}

const PUBLISH_REQUEST_TIMEOUT_MS = 90000;

const isAbortLikeError = (error: any) => (
  error?.name === 'AbortError'
  || String(error?.message || '').toLowerCase().includes('abort')
);

const fetchWithTimeout = async (url: string, options: RequestInit, timeoutMs = PUBLISH_REQUEST_TIMEOUT_MS) => {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, {
      ...options,
      signal: controller.signal,
    });
  } catch (error: any) {
    if (isAbortLikeError(error)) {
      throw new Error(`发布服务 ${Math.round(timeoutMs / 1000)} 秒未返回，请稍后再点一次发布；如果连续出现，说明第三方发布服务正在卡住`);
    }
    throw error;
  } finally {
    window.clearTimeout(timer);
  }
};

export const publishToXHS = async ({ title, content, imageUrls }: PublishParams): Promise<string> => {
  const config = await configRepo.getSystemConfig();
  const { apiKey } = config.publish;

  if (!apiKey) throw new Error("发布服务 API 未配置，请在设置中配置 API Key");

  const safeTitle = title.length > 20 ? title.substring(0, 20) : title;
  const safeImageUrls = imageUrls;

  const requestBody = {
    api_key: apiKey,
    type: 'normal',
    title: safeTitle,
    content: content,
    images: safeImageUrls
  };

  console.log('📤 发布请求:', {
    title: safeTitle,
    contentLength: content.length,
    imageCount: safeImageUrls.length,
    apiKeyPrefix: apiKey.substring(0, 8) + '...'
  });

  // 使用 Vercel Serverless Function 代理（解决 CORS 问题）
  const proxyUrl = '/api/publish-proxy';

  try {
    console.log('🔄 通过代理发送请求...');

    const response = await fetchWithTimeout(proxyUrl, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(requestBody)
    });

    console.log('📥 代理响应状态:', response.status);

    if (!response.ok) {
      const errorText = await response.text();
      console.error('❌ 代理响应失败:', errorText);

      try {
        const errorJson = JSON.parse(errorText);
        throw new Error(errorJson.error?.message || `请求失败 (${response.status})`);
      } catch (e) {
        throw new Error(`请求失败 (${response.status}): ${errorText.substring(0, 100)}`);
      }
    }

    const result = await response.json();
    console.log('✅ 发布响应:', result);

    if (result.success === true && result.data?.qrcode) {
      return result.data.qrcode;
    }

    if (result.error) {
      throw new Error(result.error.message || "API 返回错误");
    }

    throw new Error("API 返回格式异常");

  } catch (error: any) {
    console.error('❌ 发布错误:', error);

    // 提供更友好的错误信息
    let errorMessage = error.message || '发布请求失败';

    if (errorMessage.includes('401') || errorMessage.includes('INVALID_API_KEY')) {
      errorMessage = 'API Key 无效或已过期，请检查配置';
    } else if (errorMessage.includes('402') || errorMessage.includes('INSUFFICIENT_BALANCE')) {
      errorMessage = '调用次数不足，请充值';
    } else if (errorMessage.includes('429') || errorMessage.includes('RATE_LIMIT')) {
      errorMessage = '请求过于频繁，请稍后再试';
    } else if (errorMessage.includes('Failed to fetch') || errorMessage.includes('NetworkError')) {
      errorMessage = '无法连接发布服务，请检查网络或稍后重试';
    }

    throw new Error(errorMessage);
  }
};
