import fs from 'node:fs';
import path from 'node:path';
import COS from 'cos-nodejs-sdk-v5';
import pLimit from 'p-limit';

const SUPABASE_URL = process.env.SUPABASE_URL || '';
const SUPABASE_ANON_KEY = process.env.SUPABASE_ANON_KEY || '';

const OLD_BUCKET = process.env.OLD_COS_BUCKET || 'xhs1-1301832264';
const OLD_REGION = process.env.OLD_COS_REGION || 'ap-shanghai';
const OLD_SECRET_ID = process.env.OLD_COS_SECRET_ID;
const OLD_SECRET_KEY = process.env.OLD_COS_SECRET_KEY;

const NEW_BUCKET = process.env.NEW_COS_BUCKET || process.env.COS_BUCKET || 'xhs-1415309183';
const NEW_REGION = process.env.NEW_COS_REGION || process.env.COS_REGION || 'ap-shanghai';
const NEW_SECRET_ID = process.env.NEW_COS_SECRET_ID || process.env.COS_SECRET_ID;
const NEW_SECRET_KEY = process.env.NEW_COS_SECRET_KEY || process.env.COS_SECRET_KEY;

const CONCURRENCY = Math.max(1, Number(process.env.MIGRATION_CONCURRENCY) || 4);
const STATE_FILE = path.resolve(process.cwd(), 'migration-state.cos.json');
const PROJECT_CACHE_FILE = path.resolve(process.cwd(), 'migration-projects.json');
const OLD_HOST = `${OLD_BUCKET}.cos.${OLD_REGION}.myqcloud.com`;
const NEW_HOST = `${NEW_BUCKET}.cos.${NEW_REGION}.myqcloud.com`;

if (!OLD_SECRET_ID || !OLD_SECRET_KEY || !NEW_SECRET_ID || !NEW_SECRET_KEY) {
  throw new Error('请先提供旧/新 COS 的 SecretId 和 SecretKey 环境变量');
}

const oldCos = new COS({
  SecretId: OLD_SECRET_ID,
  SecretKey: OLD_SECRET_KEY,
  Protocol: 'https:'
});

const newCos = new COS({
  SecretId: NEW_SECRET_ID,
  SecretKey: NEW_SECRET_KEY,
  Protocol: 'https:'
});

const supabaseHeaders = {
  apikey: SUPABASE_ANON_KEY,
  Authorization: `Bearer ${SUPABASE_ANON_KEY}`,
  'Content-Type': 'application/json'
};

const readState = () => {
  if (!fs.existsSync(STATE_FILE)) {
    return { copied: {}, missing: {}, projectUpdates: {}, startedAt: Date.now() };
  }
  return JSON.parse(fs.readFileSync(STATE_FILE, 'utf8'));
};

const saveState = (state) => {
  fs.writeFileSync(STATE_FILE, JSON.stringify({ ...state, updatedAt: Date.now() }, null, 2));
};

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const fetchWithTimeout = async (url, options = {}, timeoutMs = 30000) => {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { ...options, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
};

const fetchJsonWithRetry = async (url, options, label, attempts = 3) => {
  let lastError;
  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    try {
      const response = await fetchWithTimeout(url, options, 30000);
      if (!response.ok) {
        throw new Error(`${label}失败：${response.status} ${await response.text()}`);
      }
      return response;
    } catch (error) {
      lastError = error;
      console.warn(`${label} 第 ${attempt} 次失败：${error instanceof Error ? error.message : String(error)}`);
      if (attempt < attempts) {
        await sleep(1500 * attempt);
      }
    }
  }
  throw lastError;
};

const fetchAllProjects = async () => {
  if (fs.existsSync(PROJECT_CACHE_FILE)) {
    return JSON.parse(fs.readFileSync(PROJECT_CACHE_FILE, 'utf8'));
  }

  const url = `${SUPABASE_URL}/rest/v1/projects?select=id,name,data`;
  const response = await fetchJsonWithRetry(url, {
    headers: {
      ...supabaseHeaders,
      Range: '0-999',
      'Range-Unit': 'items',
      Prefer: 'count=exact'
    }
  }, '读取 projects');

  const rows = await response.json();
  fs.writeFileSync(PROJECT_CACHE_FILE, JSON.stringify(rows, null, 2));
  return rows;
};

const collectProjectKeys = (projects) => {
  const keyToProjects = new Map();

  const walk = (projectId, value) => {
    if (!value) return;

    if (typeof value === 'string') {
      if (value.includes(OLD_HOST)) {
        const url = new URL(value);
        const key = decodeURIComponent(url.pathname.replace(/^\/+/, ''));
        const current = keyToProjects.get(key) || [];
        current.push(projectId);
        keyToProjects.set(key, current);
      }
      return;
    }

    if (Array.isArray(value)) {
      value.forEach((item) => walk(projectId, item));
      return;
    }

    if (typeof value === 'object') {
      Object.values(value).forEach((item) => walk(projectId, item));
    }
  };

  projects.forEach((project) => walk(project.id, project.data));
  return keyToProjects;
};

const getObjectBuffer = async (key) => {
  return new Promise((resolve, reject) => {
    oldCos.getObject(
      {
        Bucket: OLD_BUCKET,
        Region: OLD_REGION,
        Key: key
      },
      (error, data) => {
        if (error) return reject(error);
        const body = Buffer.isBuffer(data.Body) ? data.Body : Buffer.from(data.Body || '');
        resolve({
          body,
          contentType: data.headers?.['content-type'] || 'application/octet-stream',
          contentLength: Number(data.headers?.['content-length']) || body.length
        });
      }
    );
  });
};

const putObject = async (key, objectData) => {
  return new Promise((resolve, reject) => {
    newCos.putObject(
      {
        Bucket: NEW_BUCKET,
        Region: NEW_REGION,
        Key: key,
        Body: objectData.body,
        ContentLength: objectData.contentLength,
        ContentType: objectData.contentType,
        ACL: 'public-read'
      },
      (error, data) => {
        if (error) return reject(error);
        resolve(data);
      }
    );
  });
};

const copySourceForKey = (key) =>
  `${OLD_BUCKET}.cos.${OLD_REGION}.myqcloud.com/${encodeURIComponent(key).replace(/%2F/g, '/')}`;

const copyObjectDirect = async (key) => {
  return new Promise((resolve, reject) => {
    newCos.putObjectCopy(
      {
        Bucket: NEW_BUCKET,
        Region: NEW_REGION,
        Key: key,
        CopySource: copySourceForKey(key),
        ACL: 'public-read'
      },
      (error, data) => {
        if (error) return reject(error);
        resolve(data);
      }
    );
  });
};

const replaceHostDeep = (value) => {
  if (!value) return value;

  if (typeof value === 'string') {
    return value.includes(OLD_HOST) ? value.replaceAll(OLD_HOST, NEW_HOST) : value;
  }

  if (Array.isArray(value)) {
    return value.map(replaceHostDeep);
  }

  if (typeof value === 'object') {
    return Object.fromEntries(Object.entries(value).map(([key, entry]) => [key, replaceHostDeep(entry)]));
  }

  return value;
};

const updateProjectUrls = async (project, state) => {
  const nextData = replaceHostDeep(project.data);
  if (JSON.stringify(nextData) === JSON.stringify(project.data)) {
    return false;
  }

  const response = await fetchJsonWithRetry(`${SUPABASE_URL}/rest/v1/projects?id=eq.${encodeURIComponent(project.id)}`, {
    method: 'PATCH',
    headers: {
      ...supabaseHeaders,
      Prefer: 'return=representation'
    },
    body: JSON.stringify({
      data: nextData
    })
  }, `更新项目 ${project.name}`);

  state.projectUpdates[project.id] = Date.now();
  saveState(state);
  return true;
};

const updateGlobalConfig = async () => {
  const response = await fetchJsonWithRetry(`${SUPABASE_URL}/rest/v1/app_config_rows?key=eq.global_config`, {
    headers: supabaseHeaders
  }, '读取 global_config');

  const rows = await response.json();
  const current = rows[0]?.value || {};
  const next = {
    ...current,
    cos: {
      ...(current.cos || {}),
      secretId: '',
      secretKey: '',
      bucket: NEW_BUCKET,
      region: NEW_REGION
    }
  };

  await fetchJsonWithRetry(`${SUPABASE_URL}/rest/v1/app_config_rows`, {
    method: 'POST',
    headers: {
      ...supabaseHeaders,
      Prefer: 'resolution=merge-duplicates'
    },
    body: JSON.stringify([
      {
        key: 'global_config',
        value: next
      }
    ])
  }, '更新 global_config');
};

const main = async () => {
  const state = readState();
  if (!state.missing) state.missing = {};
  saveState(state);
  const projects = await fetchAllProjects();
  const keyToProjects = collectProjectKeys(projects);
  const keys = [...keyToProjects.keys()];

  console.log(`发现 ${projects.length} 个项目，引用了 ${keys.length} 个 COS 文件`);

  const limit = pLimit(CONCURRENCY);
  let copiedCount = Object.keys(state.copied || {}).length;

  await Promise.all(
    keys.map((key, index) =>
      limit(async () => {
        if (state.copied[key] || state.missing[key]) return;

        console.log(`开始迁移: ${key}`);
        try {
          try {
            await copyObjectDirect(key);
          } catch (directCopyError) {
            const objectData = await getObjectBuffer(key);
            await putObject(key, objectData);
          }

          copiedCount += 1;
          state.copied[key] = {
            copiedAt: Date.now(),
            mode: 'copied'
          };
          saveState(state);

          if (copiedCount % 25 === 0 || copiedCount === keys.length) {
            console.log(`已迁移 ${copiedCount}/${keys.length}`);
          } else {
            console.log(`[${index + 1}/${keys.length}] ${key}`);
          }
        } catch (error) {
          if (error?.code === 'NoSuchKey' || error?.statusCode === 404) {
            state.missing[key] = {
              skippedAt: Date.now(),
              reason: 'NoSuchKey'
            };
            saveState(state);
            console.warn(`源文件不存在，已跳过: ${key}`);
            return;
          }
          throw error;
        }
      })
    )
  );

  let updatedProjects = 0;
  for (const project of projects) {
    const changed = await updateProjectUrls(project, state);
    if (changed) {
      updatedProjects += 1;
      console.log(`已更新项目 URL：${project.name}`);
    }
  }

  await updateGlobalConfig();

  console.log(
    JSON.stringify(
      {
        success: true,
        copiedFiles: keys.length,
        updatedProjects,
        newBucket: NEW_BUCKET,
        newRegion: NEW_REGION,
        stateFile: STATE_FILE
      },
      null,
      2
    )
  );
};

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
