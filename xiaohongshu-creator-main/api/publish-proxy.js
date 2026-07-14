// Vercel Serverless Function - 发布代理
// 用于解决 CORS 跨域问题

const PUBLISH_TARGET_TIMEOUT_MS = 90000;

export const config = {
  maxDuration: Math.ceil(PUBLISH_TARGET_TIMEOUT_MS / 1000)
};

export default async function handler(req, res) {
  // 只允许 POST 请求
  if (req.method !== 'POST') {
    return res.status(405).json({ error: 'Method not allowed' });
  }

  // 设置 CORS 头
  res.setHeader('Access-Control-Allow-Origin', '*');
  res.setHeader('Access-Control-Allow-Methods', 'POST, OPTIONS');
  res.setHeader('Access-Control-Allow-Headers', 'Content-Type');

  // 处理 OPTIONS 预检请求
  if (req.method === 'OPTIONS') {
    return res.status(200).end();
  }

  try {
    const { api_key, type, title, content, images, video, cover } = req.body;

    // 验证必填参数
    if (!api_key) {
      return res.status(400).json({
        success: false,
        error: { message: 'API Key 未提供' }
      });
    }

    // 构建请求体
    const requestBody = {
      api_key,
      type: type || 'normal',
      title: title || '',
      content: content || '',
    };

    // 根据类型添加对应字段
    if (type === 'video') {
      if (video) requestBody.video = video;
      if (cover) requestBody.cover = cover;
    } else {
      if (images && images.length > 0) {
        requestBody.images = images;
      }
    }

    console.log('📤 代理转发请求:', {
      url: 'https://www.myaibot.vip/api/rednote/publish',
      type: requestBody.type,
      hasApiKey: !!api_key,
      imageCount: requestBody.images?.length || 0
    });

    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), PUBLISH_TARGET_TIMEOUT_MS);
    let response;
    try {
      // 转发请求到目标 API
      response = await fetch('https://www.myaibot.vip/api/rednote/publish', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(requestBody),
        signal: controller.signal
      });
    } catch (error) {
      if (error?.name === 'AbortError') {
        return res.status(504).json({
          success: false,
          error: {
            message: `发布服务 ${Math.round(PUBLISH_TARGET_TIMEOUT_MS / 1000)} 秒未返回，请稍后再点一次发布；如果连续出现，说明第三方发布服务正在卡住`
          }
        });
      }
      throw error;
    } finally {
      clearTimeout(timer);
    }

    const responseText = await response.text();
    console.log('📥 目标 API 响应:', response.status, responseText.substring(0, 200));

    // 尝试解析 JSON
    let result;
    try {
      result = JSON.parse(responseText);
    } catch (e) {
      return res.status(500).json({
        success: false,
        error: { message: '无法解析 API 响应', details: responseText.substring(0, 200) }
      });
    }

    // 返回结果
    return res.status(response.status).json(result);

  } catch (error) {
    console.error('❌ 代理错误:', error);
    return res.status(500).json({
      success: false,
      error: {
        message: error.message || '代理服务器错误',
        details: error.toString()
      }
    });
  }
}
