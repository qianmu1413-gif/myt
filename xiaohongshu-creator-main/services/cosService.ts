import { configRepo } from './repository';

type BrowserCosConstructor = new (options: Record<string, any>) => {
  uploadFile: (options: Record<string, any>, callback: (err: any, data: any) => void) => void;
  deleteObject?: (options: Record<string, any>, callback: (err: any, data: any) => void) => void;
};

let CosCtorPromise: Promise<BrowserCosConstructor> | null = null;
let cosInstance: InstanceType<BrowserCosConstructor> | null = null;
let runtimeConfigCache: {
  bucket: string;
  region: string;
  publicBaseUrl: string;
  uploadPrefix: string;
  useServerAuth: boolean;
  secretId?: string;
  secretKey?: string;
} | null = null;

const DEFAULT_UPLOAD_PREFIX = 'rednote_v2/';

const loadCosConstructor = async (): Promise<BrowserCosConstructor> => {
  if (!CosCtorPromise) {
    CosCtorPromise = import('cos-js-sdk-v5').then((mod: any) => mod.default || mod);
  }
  return CosCtorPromise;
};

const fetchRuntimeConfig = async () => {
  if (runtimeConfigCache) return runtimeConfigCache;

  let bucket = '';
  let region = '';

  try {
    const config = await configRepo.getSystemConfig();
    bucket = (config.cos?.bucket || '').trim();
    region = (config.cos?.region || '').trim();
    const secretId = (config.cos?.secretId || '').trim();
    const secretKey = (config.cos?.secretKey || '').trim();

    const response = await fetch('/api/cos-config', {
      method: 'GET',
      headers: {
        'Content-Type': 'application/json'
      }
    });

    if (response.ok) {
      const serverConfig = await response.json();
      runtimeConfigCache = {
        bucket: bucket || serverConfig.bucket || '',
        region: region || serverConfig.region || '',
        publicBaseUrl: (serverConfig.publicBaseUrl || '').replace(/\/+$/, ''),
        uploadPrefix: (serverConfig.uploadPrefix || DEFAULT_UPLOAD_PREFIX).replace(/^\/+/, ''),
        useServerAuth: true
      };
    } else if (secretId && secretKey && bucket && region) {
      runtimeConfigCache = {
        bucket,
        region,
        publicBaseUrl: `https://${bucket}.cos.${region}.myqcloud.com`,
        uploadPrefix: DEFAULT_UPLOAD_PREFIX,
        useServerAuth: false,
        secretId,
        secretKey
      };
    } else {
      throw new Error(`无法读取 COS 服务端配置 (${response.status})`);
    }
  } catch (error) {
    console.warn('[COS] 读取服务端配置失败，尝试兼容旧版前端直传', error);
    const config = await configRepo.getSystemConfig();
    const secretId = (config.cos?.secretId || '').trim();
    const secretKey = (config.cos?.secretKey || '').trim();
    bucket = (config.cos?.bucket || '').trim();
    region = (config.cos?.region || '').trim();

    if (!secretId || !secretKey || !bucket || !region) {
      throw new Error('未配置腾讯云 COS。请在【系统配置】中填写完整 COS 信息。');
    }

    runtimeConfigCache = {
      bucket,
      region,
      publicBaseUrl: `https://${bucket}.cos.${region}.myqcloud.com`,
      uploadPrefix: DEFAULT_UPLOAD_PREFIX,
      useServerAuth: false,
      secretId,
      secretKey
    };
  }

  if (!runtimeConfigCache.bucket || !runtimeConfigCache.region) {
    throw new Error('COS 存储桶配置缺失，请检查服务端配置');
  }

  return runtimeConfigCache;
};

const getPublicUrl = (publicBaseUrl: string, key: string) => `${publicBaseUrl}/${key}`;

const buildProxyHeaders = (
  config: Awaited<ReturnType<typeof fetchRuntimeConfig>>,
  fileName?: string,
  contentType?: string
) => {
  const headers: Record<string, string> = {};

  if (contentType) {
    headers['Content-Type'] = contentType;
  }

  if (fileName) {
    headers['X-File-Name'] = encodeURIComponent(fileName);
  }

  headers['X-Cos-Bucket'] = config.bucket;
  headers['X-Cos-Region'] = config.region;
  headers['X-Cos-Upload-Prefix'] = config.uploadPrefix;
  headers['X-Cos-Public-Base-Url'] = config.publicBaseUrl;

  if (!config.useServerAuth && config.secretId && config.secretKey) {
    headers['X-Cos-Secret-Id'] = config.secretId;
    headers['X-Cos-Secret-Key'] = config.secretKey;
  }

  return headers;
};

const requestAuthorization = async (options: Record<string, any>) => {
  const response = await fetch('/api/cos-auth', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      method: options.Method || options.method,
      key: options.Key || options.key,
      pathname: options.Pathname || options.pathname,
      query: options.Query || options.query,
      headers: options.Headers || options.headers
    })
  });

  const payload = await response.json().catch(() => ({}));
  if (!response.ok || payload?.success === false || !payload?.authorization) {
    throw new Error(payload?.message || `COS 签名失败 (${response.status})`);
  }

  return {
    Authorization: payload.authorization,
    ExpiredTime: payload.expiredTime
  };
};

const createCosInstance = async () => {
  if (cosInstance) return cosInstance;

  const [runtimeConfig, CosCtor] = await Promise.all([fetchRuntimeConfig(), loadCosConstructor()]);
  const { bucket, region } = runtimeConfig;

  if (runtimeConfig.useServerAuth) {
    cosInstance = new CosCtor({
      Protocol: 'https:',
      FileParallelLimit: 4,
      ChunkParallelLimit: 4,
      SliceSize: 5 * 1024 * 1024,
      getAuthorization: async (options: Record<string, any>, callback: (data: any) => void) => {
        try {
          const authData = await requestAuthorization({
            ...options,
            Bucket: bucket,
            Region: region
          });
          callback(authData);
        } catch (error: any) {
          console.error('[COS] 获取签名失败', error);
          callback({
            Authorization: '',
            ExpiredTime: Math.floor(Date.now() / 1000) + 1
          });
        }
      }
    });
  } else {
    cosInstance = new CosCtor({
      SecretId: runtimeConfig.secretId,
      SecretKey: runtimeConfig.secretKey,
      Protocol: 'https:',
      FileParallelLimit: 4,
      ChunkParallelLimit: 4,
      SliceSize: 5 * 1024 * 1024
    });
  }

  return cosInstance;
};

const generateSafeFilename = async (originalName: string): Promise<string> => {
  const config = await fetchRuntimeConfig();
  const ext = originalName.split('.').pop() || 'jpg';
  const timestamp = Date.now();
  const random = typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID().replace(/-/g, '').slice(0, 12)
    : Math.random().toString(36).slice(2, 14);
  return `${config.uploadPrefix}${timestamp}_${random}.${ext}`;
};

const getKeyFromUrl = (url: string) => {
  if (!url) return '';
  try {
    const parsed = new URL(url);
    return decodeURIComponent(parsed.pathname.replace(/^\/+/, ''));
  } catch (error) {
    return decodeURIComponent(url.replace(/^\/+/, ''));
  }
};

const uploadViaServerProxy = async (
  file: File | Blob,
  config: Awaited<ReturnType<typeof fetchRuntimeConfig>>
): Promise<string> => {
  const fileName = (file as File).name || `processed_${Date.now()}.png`;
  const response = await fetch('/api/cos-upload', {
    method: 'POST',
    headers: buildProxyHeaders(config, fileName, (file as File).type || 'application/octet-stream'),
    body: file
  });

  const payload = await response.json().catch(() => ({}));
  if (!response.ok || payload?.success === false || !payload?.url) {
    throw new Error(payload?.message || `COS 服务端上传失败 (${response.status})`);
  }

  return payload.url;
};

export const uploadToCOS = async (file: File | Blob): Promise<string> => {
  const config = await fetchRuntimeConfig();
  const fileName = (file as File).name || `processed_${Date.now()}.png`;

  try {
    return await uploadViaServerProxy(file, config);
  } catch (proxyError) {
    console.warn('[COS] 服务端上传失败，回退浏览器直传', proxyError);
  }

  const cos = await createCosInstance();
  const key = await generateSafeFilename(fileName);

  return new Promise((resolve, reject) => {
    cos.uploadFile(
      {
        Bucket: config.bucket,
        Region: config.region,
        Key: key,
        Body: file,
        ACL: 'public-read',
        ContentType: (file as File).type || 'application/octet-stream'
      },
      (err: any) => {
        if (err) {
          console.error('[COS] Upload Error:', err);
          const errMsg = err?.error?.Message || err?.message || JSON.stringify(err);
          reject(new Error(`文件上传失败: ${errMsg}`));
          return;
        }

        resolve(getPublicUrl(config.publicBaseUrl, key));
      }
    );
  });
};

export const deleteFromCOS = async (fileUrl: string): Promise<void> => {
  if (!fileUrl || !fileUrl.startsWith('http')) return;

  const key = getKeyFromUrl(fileUrl);
  if (!key) return;

  const config = await fetchRuntimeConfig();

  const response = await fetch('/api/cos-delete', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      key,
      ...(config.useServerAuth
        ? {}
        : {
            secretId: config.secretId,
            secretKey: config.secretKey,
            bucket: config.bucket,
            region: config.region,
            uploadPrefix: config.uploadPrefix,
            publicBaseUrl: config.publicBaseUrl
          })
    })
  });

  if (response.ok) {
    return;
  }

  const payload = await response.json().catch(() => ({}));
  console.warn('[COS] 服务端删除失败，尝试兼容浏览器直删', payload);

  const cos = await createCosInstance();
  if (cos.deleteObject) {
    await new Promise<void>((resolve, reject) => {
      cos.deleteObject?.(
        {
          Bucket: config.bucket,
          Region: config.region,
          Key: key
        },
        (err: any) => {
          if (err) return reject(err);
          resolve();
        }
      );
    });
    return;
  }

  if (!response.ok) {
    throw new Error(payload?.message || `删除 COS 文件失败 (${response.status})`);
  }
};
