import COS from 'cos-nodejs-sdk-v5';

const DEFAULT_REGION = 'ap-shanghai';
const DEFAULT_UPLOAD_PREFIX = 'rednote_v2/';
const AUTH_EXPIRES_SECONDS = 600;
// Credentials must be provided through COS_SECRET_ID / COS_SECRET_KEY.
// Never keep a real Tencent Cloud credential in source control.
const FALLBACK_COS_SECRET_ID = '';
const FALLBACK_COS_SECRET_KEY = '';
const FALLBACK_COS_BUCKET = 'xhs1-1301832264';

const readHeaderValue = (headers, key) => {
  if (!headers) return '';
  const direct = headers[key] ?? headers[key.toLowerCase()] ?? headers[key.toUpperCase()];
  const value = Array.isArray(direct) ? direct[0] : direct;
  return typeof value === 'string' ? value.trim() : '';
};

const decodeHeaderValue = (value = '') => {
  if (!value) return '';
  try {
    return decodeURIComponent(value);
  } catch (error) {
    return value;
  }
};

const readEnv = (key, fallback = '') => {
  const direct = process.env[key];
  if (typeof direct === 'string' && direct.trim()) return direct.trim();

  const viteStyle = process.env[`VITE_${key}`];
  if (typeof viteStyle === 'string' && viteStyle.trim()) return viteStyle.trim();

  return fallback;
};

const getClientCosEnv = (headers = {}) => {
  const secretId = readHeaderValue(headers, 'x-cos-secret-id');
  const secretKey = readHeaderValue(headers, 'x-cos-secret-key');
  const bucket = readHeaderValue(headers, 'x-cos-bucket');
  const region = readHeaderValue(headers, 'x-cos-region');
  const uploadPrefix = readHeaderValue(headers, 'x-cos-upload-prefix');
  const publicBaseUrl = readHeaderValue(headers, 'x-cos-public-base-url');

  return {
    secretId,
    secretKey,
    bucket,
    region,
    uploadPrefix,
    publicBaseUrl
  };
};

const getCosEnv = (overrides = {}) => {
  const secretId = overrides.secretId || readEnv('COS_SECRET_ID', FALLBACK_COS_SECRET_ID);
  const secretKey = overrides.secretKey || readEnv('COS_SECRET_KEY', FALLBACK_COS_SECRET_KEY);
  const bucket = overrides.bucket || readEnv('COS_BUCKET', FALLBACK_COS_BUCKET);
  const region = overrides.region || readEnv('COS_REGION', DEFAULT_REGION);
  const uploadPrefix = overrides.uploadPrefix || readEnv('COS_UPLOAD_PREFIX', DEFAULT_UPLOAD_PREFIX);
  const publicBaseUrl =
    overrides.publicBaseUrl ||
    readEnv('COS_PUBLIC_BASE_URL') ||
    (bucket ? `https://${bucket}.cos.${region}.myqcloud.com` : '');

  return {
    secretId,
    secretKey,
    bucket,
    region,
    uploadPrefix: uploadPrefix.replace(/^\/+/, ''),
    publicBaseUrl: publicBaseUrl.replace(/\/+$/, '')
  };
};

const ensureCosEnv = (overrides = {}) => {
  const config = getCosEnv(overrides);
  if (!config.secretId || !config.secretKey || !config.bucket || !config.region) {
    throw new Error('服务端 COS 环境变量未配置完整，请检查 COS_SECRET_ID / COS_SECRET_KEY / COS_BUCKET / COS_REGION');
  }
  return config;
};

const normalizeKey = (input) => {
  const raw = String(input || '').trim();
  if (!raw) return '';

  try {
    if (/^https?:\/\//i.test(raw)) {
      const url = new URL(raw);
      return decodeURIComponent(url.pathname.replace(/^\/+/, ''));
    }
  } catch (error) {
    // ignore
  }

  return decodeURIComponent(raw.replace(/^\/+/, ''));
};

const sanitizeHeaders = (headers) => {
  if (!headers || typeof headers !== 'object') return {};
  const allowed = {};
  for (const [key, value] of Object.entries(headers)) {
    if (value === undefined || value === null || value === '') continue;
    allowed[key] = value;
  }
  return allowed;
};

const isAllowedMethod = (method) => ['get', 'head', 'put', 'post', 'delete'].includes(method);

const ensureUploadKeyAllowed = (key, uploadPrefix) => {
  if (!key) throw new Error('缺少对象 Key');
  if (!key.startsWith(uploadPrefix)) {
    throw new Error(`仅允许上传到 ${uploadPrefix} 目录`);
  }
};

const createCosClient = (overrides = {}) => {
  const { secretId, secretKey } = ensureCosEnv(overrides);
  return new COS({
    SecretId: secretId,
    SecretKey: secretKey,
    Protocol: 'https:'
  });
};

export const readJsonBody = async (stream) => {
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

export const readBinaryBody = async (stream) => {
  if (!stream) return Buffer.alloc(0);

  if (Buffer.isBuffer(stream)) return stream;
  if (stream instanceof Uint8Array) return Buffer.from(stream);
  if (typeof stream === 'string') return Buffer.from(stream);

  if (typeof stream === 'object' && !stream.on && !stream[Symbol.asyncIterator]) {
    if (stream.body && Buffer.isBuffer(stream.body)) return stream.body;
    return Buffer.alloc(0);
  }

  const chunks = [];
  for await (const chunk of stream) {
    chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
  }
  return Buffer.concat(chunks);
};

const sanitizeFilename = (name = '') => {
  const decoded = decodeHeaderValue(name).trim();
  const safe = decoded.replace(/[\\/:*?"<>|]+/g, '_').replace(/\s+/g, '_');
  return safe || 'upload.bin';
};

const getSafeObjectKey = (fileName, uploadPrefix) => {
  const sanitized = sanitizeFilename(fileName);
  const ext = sanitized.includes('.') ? sanitized.split('.').pop() : 'bin';
  const timestamp = Date.now();
  const random = Math.random().toString(36).slice(2, 12);
  return `${uploadPrefix}${timestamp}_${random}.${ext}`;
};

export const getObjectPublicUrl = (key, overrides = {}) => {
  const { publicBaseUrl } = ensureCosEnv(overrides);
  return `${publicBaseUrl}/${key}`;
};

export const handleCosConfig = async () => {
  const { bucket, region, publicBaseUrl, uploadPrefix } = ensureCosEnv();
  return {
    status: 200,
    body: {
      bucket,
      region,
      publicBaseUrl,
      uploadPrefix
    }
  };
};

export const handleCosUpload = async (payload = {}, rawBody = Buffer.alloc(0)) => {
  const clientEnv = getClientCosEnv(payload.headers || payload.Headers || {});
  const { bucket, region, uploadPrefix } = ensureCosEnv(clientEnv);
  const fileName = sanitizeFilename(payload.fileName || payload.filename || payload.name);
  const contentType = String(payload.contentType || payload.mimeType || 'application/octet-stream').trim();
  const body = Buffer.isBuffer(rawBody) ? rawBody : Buffer.from(rawBody || '');

  if (!body.length) {
    return {
      status: 400,
      body: {
        success: false,
        message: '上传内容为空'
      }
    };
  }

  const key = getSafeObjectKey(fileName, uploadPrefix);
  const cos = createCosClient(clientEnv);

  await new Promise((resolve, reject) => {
    cos.putObject(
      {
        Bucket: bucket,
        Region: region,
        Key: key,
        Body: body,
        ACL: 'public-read',
        ContentType: contentType
      },
      (error, data) => {
        if (error) return reject(error);
        resolve(data);
      }
    );
  });

  return {
    status: 200,
    body: {
      success: true,
      key,
      url: getObjectPublicUrl(key, clientEnv)
    }
  };
};

export const handleCosAuth = async (payload = {}) => {
  const clientEnv = getClientCosEnv(payload.headers || payload.Headers || {});
  const { secretId, secretKey, bucket, region, uploadPrefix } = ensureCosEnv(clientEnv);
  const method = String(payload.method || payload.Method || 'put').trim().toLowerCase();
  const key = normalizeKey(payload.key || payload.Key || payload.pathname || payload.Pathname);

  if (!isAllowedMethod(method)) {
    return {
      status: 400,
      body: {
        success: false,
        message: `不支持的签名方法：${method}`
      }
    };
  }

  try {
    ensureUploadKeyAllowed(key, uploadPrefix);
  } catch (error) {
    return {
      status: 403,
      body: {
        success: false,
        message: error instanceof Error ? error.message : String(error)
      }
    };
  }

  const expiresIn = Math.max(60, Math.min(Number(payload.expiresIn) || AUTH_EXPIRES_SECONDS, 900));
  const headers = sanitizeHeaders(payload.headers || payload.Headers);
  if (!headers['x-cos-acl'] && !headers['X-Cos-Acl']) {
    headers['x-cos-acl'] = 'public-read';
  }

  const authorization = COS.getAuthorization({
    SecretId: secretId,
    SecretKey: secretKey,
    Bucket: bucket,
    Region: region,
    Method: method,
    Key: key,
    Query: payload.query || payload.Query || {},
    Headers: headers,
    Expires: expiresIn
  });

  return {
    status: 200,
    body: {
      success: true,
      authorization,
      expiredTime: Math.floor(Date.now() / 1000) + expiresIn
    }
  };
};

export const handleCosDelete = async (payload = {}) => {
  const clientEnv = {
    secretId: payload.secretId,
    secretKey: payload.secretKey,
    bucket: payload.bucket,
    region: payload.region,
    uploadPrefix: payload.uploadPrefix,
    publicBaseUrl: payload.publicBaseUrl
  };
  const { bucket, region } = ensureCosEnv(clientEnv);
  const key = normalizeKey(payload.key || payload.fileKey || payload.fileUrl || payload.url);

  if (!key) {
    return {
      status: 400,
      body: {
        success: false,
        message: '缺少待删除文件 key'
      }
    };
  }

  const cos = createCosClient(clientEnv);

  await new Promise((resolve, reject) => {
    cos.deleteObject(
      {
        Bucket: bucket,
        Region: region,
        Key: key
      },
      (error, data) => {
        if (error) return reject(error);
        resolve(data);
      }
    );
  });

  return {
    status: 200,
    body: {
      success: true,
      key
    }
  };
};
