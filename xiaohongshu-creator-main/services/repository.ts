
import { supabase } from './supabase';
import { Project, User, UserRole, FidelityMode, SystemConfig, UserUpload, SavedLink } from '../types';

// 数据库表名映射配置
const TABLE_PROFILES = 'profiles_rows';       // 用户表
const TABLE_CONFIG = 'app_config_rows';       // 配置表
const TABLE_PROJECTS = 'projects';            // 项目表

// Helper: Safe UUID Generator
const safeUUID = () => {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
        return crypto.randomUUID();
    }
    return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, function(c) {
        const r = Math.random() * 16 | 0, v = c == 'x' ? r : (r & 0x3 | 0x8);
        return v.toString(16);
    });
};

// Helper: Robust JSON Parser
const parseData = (input: any): any => {
    if (!input) return {};
    if (typeof input === 'object') return input;
    if (typeof input === 'string') {
        try {
            if (input.startsWith('"') && input.endsWith('"')) {
                return JSON.parse(JSON.parse(input));
            }
            return JSON.parse(input);
        } catch (e) {
            console.warn("Failed to parse JSON data:", input);
            return {};
        }
    }
    return {};
};

export const getErrorMessage = (error: any): string => {
    if (!error) return 'Unknown error';
    if (typeof error === 'string') return error;
    if (error.message) return error.message;
    if (error.error_description) return error.error_description;
    try { return JSON.stringify(error, null, 2); } catch (e) { return "Internal Error"; }
};

/**
 * Runtime env reader (Vite first).
 *
 * - In Vite, only `VITE_*` variables are exposed to `import.meta.env`.
 * - We keep a small legacy fallback for `process.env.GEMINI_API_KEY` because `vite.config.ts`
 *   defines it at build time for some older codepaths.
 */
const getEnv = (key: string): string => {
    // Vite: import.meta.env
    try {
        // @ts-ignore
        const env = (typeof import.meta !== 'undefined' && (import.meta as any).env) ? (import.meta as any).env : null;
        const v = env?.[key];
        if (typeof v === 'string') return v;
    } catch (e) {}

    // Legacy: process.env (only works for keys explicitly defined/replaced by Vite define)
    try {
        // @ts-ignore
        const v = (typeof process !== 'undefined' && process.env) ? (process.env as any)[key] : "";
        if (typeof v === 'string') return v;
    } catch (e) {}

    return "";
};

// ✅ 默认配置只保留“非敏感”默认值；所有 Key/Secret 默认空字符串
const DEFAULT_CONFIG: SystemConfig = {
    gemini: {
        apiKey: "",
        baseUrl: "https://api.vectorengine.ai/v1",
        model: "gemini-3.1-pro-preview"
    },
    xhs: {
        apiKey: "",
        apiUrl: "http://127.0.0.1:5088",
        cookie: "",
        localPath: "",
        serviceMode: "spider_xhs"
    },
    cos: {
        secretId: "",
        secretKey: "",
        bucket: "",
        region: ""
    },
    publish: {
        apiKey: "",
        targetUrl: "https://www.myaibot.vip/api/rednote/publish",
        proxyUrl: "https://corsproxy.io/?"
    }
};

const LOCAL_STORAGE_CONFIG_KEY = 'rednote_system_config_local_v2';
const LOCAL_STORAGE_USERS_KEY = 'rednote_local_users_v1';
const LOCAL_STORAGE_PROJECTS_KEY = 'rednote_local_projects_v1';

type LocalUserRecord = {
    id: string;
    username: string;
    password: string;
    role: 'admin' | 'user';
    quota_remaining: number;
    created_at: string;
    data?: Record<string, any>;
};

type LocalProjectRecord = {
    id: string;
    user_id: string;
    name: string;
    updated_at: string;
    data: Record<string, any>;
};

const isLocalOnlyMode = () => !supabase;

const readLocalJson = <T>(key: string, fallback: T): T => {
    try {
        if (typeof window === 'undefined') return fallback;
        const raw = localStorage.getItem(key);
        return raw ? JSON.parse(raw) : fallback;
    } catch (error) {
        return fallback;
    }
};

const writeLocalJson = (key: string, value: any) => {
    try {
        if (typeof window === 'undefined') return;
        localStorage.setItem(key, JSON.stringify(value));
    } catch (error) {
        console.warn(`Failed to write local storage for ${key}`, error);
    }
};

const DEFAULT_LOCAL_ADMIN: LocalUserRecord = {
    id: 'local_admin_001',
    username: 'admin',
    password: 'admin123',
    role: 'admin',
    quota_remaining: 999,
    created_at: new Date('2026-04-13T00:00:00+08:00').toISOString(),
    data: {
        isDeleted: false,
        isSuspended: false,
        interactionCount: 0,
        totalOnlineSeconds: 0
    }
};

const ensureLocalUsers = (): LocalUserRecord[] => {
    const users = readLocalJson<LocalUserRecord[]>(LOCAL_STORAGE_USERS_KEY, []);
    const hasAdmin = users.some(user => user.username === DEFAULT_LOCAL_ADMIN.username && user.role === 'admin');
    if (hasAdmin) return users;
    const nextUsers = [DEFAULT_LOCAL_ADMIN, ...users];
    writeLocalJson(LOCAL_STORAGE_USERS_KEY, nextUsers);
    return nextUsers;
};

const saveLocalUsers = (users: LocalUserRecord[]) => {
    writeLocalJson(LOCAL_STORAGE_USERS_KEY, users);
};

const ensureLocalProjects = (): LocalProjectRecord[] => readLocalJson<LocalProjectRecord[]>(LOCAL_STORAGE_PROJECTS_KEY, []);

const saveLocalProjects = (projects: LocalProjectRecord[]) => {
    writeLocalJson(LOCAL_STORAGE_PROJECTS_KEY, projects);
};

const mapUserRecordToUser = (row: LocalUserRecord): User => {
    const extra = parseData(row.data);
    return {
        id: row.id,
        username: row.username,
        role: row.role === 'admin' ? UserRole.ADMIN : UserRole.USER,
        inviteCode: row.password,
        totalQuota: 100,
        quotaRemaining: row.quota_remaining || 0,
        expiryDate: '2099-12-31',
        createdAt: new Date(row.created_at).getTime(),
        isSuspended: extra.isSuspended || false,
        isDeleted: extra.isDeleted || false,
        lastIp: extra.lastIp || '-',
        totalOnlineSeconds: extra.totalOnlineSeconds || 0,
        interactionCount: extra.interactionCount || 0,
        lastLoginAt: extra.lastLoginAt,
        location: extra.location,
        avatar: extra.avatar
    };
};

const mapProjectRecordToProject = (row: LocalProjectRecord): Project => {
    const p = parseData(row.data);
    return {
        id: row.id,
        name: row.name,
        updatedAt: new Date(row.updated_at).getTime(),
        contextText: p.contextText || '',
        persona: p.persona,
        fidelity: p.fidelity || FidelityMode.STRICT,
        chatHistory: p.chatHistory || [],
        attachedFiles: p.attachedFiles || [],
        socialNotes: p.socialNotes || [],
        generatedContent: p.generatedContent || '',
        previewState: p.previewState || { title: '', images: [] },
        drafts: p.drafts || [],
        publishedHistory: p.publishedHistory || [],
        wordCountLimit: p.wordCountLimit || 400,
        isDeleted: p.isDeleted || false,
        materialAnalysis: p.materialAnalysis
    };
};

const normalizeXhsConfig = (input: any = {}) => {
    const apiKey = String(input?.apiKey || "").trim();
    const cookie = String(input?.cookie || "").trim();
    const apiUrl = String(input?.apiUrl || "").trim();
    const localPath = String(input?.localPath || input?.spiderRoot || "").trim();
    const looksLikeDefaultSpiderUrl = !apiUrl || apiUrl === "http://127.0.0.1:5088" || apiUrl === "http://localhost:5088";
    const serviceMode = input?.serviceMode === 'legacy_api'
        ? 'legacy_api'
        : input?.serviceMode === 'spider_xhs'
            ? 'spider_xhs'
            : (apiUrl.includes('xiaohongshu.day') || (!!apiKey && !cookie && looksLikeDefaultSpiderUrl) ? 'legacy_api' : 'spider_xhs');

    return {
        apiKey,
        apiUrl: apiUrl || (serviceMode === 'legacy_api' ? "https://xiaohongshu.day/api/v1/note" : "http://127.0.0.1:5088"),
        cookie,
        localPath,
        serviceMode
    } as SystemConfig['xhs'];
};

let _memoryConfigCache: SystemConfig | null = null;
let _memoryConfigTime = 0;
const CACHE_TTL = 1000 * 60 * 5; 

// --- CONFIG REPOSITORY ---
export const configRepo = {
    getSystemConfig: async (): Promise<SystemConfig> => {
        if (_memoryConfigCache && (Date.now() - _memoryConfigTime < CACHE_TTL)) {
            return _memoryConfigCache;
        }

        let dbConfig: any = null;
        let localConfig: any = null;
        let envConfig: Partial<SystemConfig> = {};

        try {
            const localStr = localStorage.getItem(LOCAL_STORAGE_CONFIG_KEY);
            if (localStr) localConfig = JSON.parse(localStr);
        } catch (e) {}

        // Vite env injection (optional)
        try {
            const envGeminiApiKey = (getEnv('VITE_GEMINI_API_KEY') || "").trim() || (getEnv('GEMINI_API_KEY') || "").trim();
            envConfig = {
                gemini: {
                    apiKey: envGeminiApiKey,
                    baseUrl: (getEnv('VITE_GEMINI_BASE_URL') || "").trim(),
                    model: (getEnv('VITE_GEMINI_MODEL') || "").trim()
                },
                xhs: {
                    apiKey: (getEnv('VITE_XHS_API_KEY') || "").trim(),
                    apiUrl: (getEnv('VITE_XHS_API_URL') || "").trim(),
                    cookie: (getEnv('VITE_XHS_COOKIE') || "").trim(),
                    localPath: (getEnv('VITE_SPIDER_XHS_ROOT') || "").trim(),
                    serviceMode: (getEnv('VITE_XHS_SERVICE_MODE') || "").trim() as any
                },
                cos: {
                    // ⚠️ 安全提醒：前端长期 SecretKey 极不安全，强烈建议改成后端签名/临时密钥
                    secretId: (getEnv('VITE_COS_SECRET_ID') || "").trim(),
                    secretKey: (getEnv('VITE_COS_SECRET_KEY') || "").trim(),
                    bucket: (getEnv('VITE_COS_BUCKET') || "").trim(),
                    region: (getEnv('VITE_COS_REGION') || "").trim()
                },
                publish: {
                    apiKey: (getEnv('VITE_PUBLISH_API_KEY') || "").trim(),
                    targetUrl: (getEnv('VITE_PUBLISH_TARGET_URL') || "").trim(),
                    proxyUrl: (getEnv('VITE_PUBLISH_PROXY_URL') || "").trim()
                }
            };
        } catch (e) { }

        if (supabase) {
            try {
                const { data } = await supabase.from(TABLE_CONFIG).select('value').eq('key', 'global_config').maybeSingle();
                if (data && data.value) dbConfig = parseData(data.value);
            } catch (e) { }
        }

        const baseGemini = dbConfig?.gemini || {};
        const localGemini = localConfig?.gemini || {};
        const envGemini = (envConfig as any)?.gemini || {};
        const preferEnvConfig = isLocalOnlyMode();

        let apiKey = (
            preferEnvConfig
                ? (envGemini.apiKey || localGemini.apiKey || baseGemini.apiKey || DEFAULT_CONFIG.gemini.apiKey || "")
                : (localGemini.apiKey || baseGemini.apiKey || envGemini.apiKey || DEFAULT_CONFIG.gemini.apiKey || "")
        ).trim();
        let baseUrl = (
            preferEnvConfig
                ? (envGemini.baseUrl || localGemini.baseUrl || baseGemini.baseUrl || DEFAULT_CONFIG.gemini.baseUrl || "")
                : (localGemini.baseUrl || baseGemini.baseUrl || envGemini.baseUrl || DEFAULT_CONFIG.gemini.baseUrl || "")
        ).trim();
        let model = (
            preferEnvConfig
                ? (envGemini.model || localGemini.model || baseGemini.model || DEFAULT_CONFIG.gemini.model || "")
                : (localGemini.model || baseGemini.model || envGemini.model || DEFAULT_CONFIG.gemini.model || "")
        ).trim();

        if (apiKey.startsWith('sk-') && (!baseUrl || baseUrl.includes('googleapis.com'))) {
             baseUrl = "https://api.vectorengine.ai/v1";
        }

        const mergedGemini = { apiKey, baseUrl, model };
        const mergedXhs = normalizeXhsConfig(
            preferEnvConfig
                ? {
                    ...DEFAULT_CONFIG.xhs,
                    ...(dbConfig?.xhs || {}),
                    ...(localConfig?.xhs || {}),
                    ...(envConfig as any)?.xhs
                }
                : {
                    ...DEFAULT_CONFIG.xhs,
                    ...(envConfig as any)?.xhs,
                    ...(dbConfig?.xhs || {}),
                    ...(localConfig?.xhs || {})
                }
        );
        const mergedPublish = preferEnvConfig
            ? { ...DEFAULT_CONFIG.publish, ...(dbConfig?.publish || {}), ...(localConfig?.publish || {}), ...(envConfig as any)?.publish }
            : { ...DEFAULT_CONFIG.publish, ...(envConfig as any)?.publish, ...(dbConfig?.publish || {}), ...(localConfig?.publish || {}) };

        const dbCos = dbConfig?.cos || {};
        const localCos = localConfig?.cos || {};
        const envCos = (envConfig as any)?.cos || {};
        const mergedCos = {
            secretId: (preferEnvConfig ? (envCos.secretId || localCos.secretId || dbCos.secretId || "") : (localCos.secretId || dbCos.secretId || envCos.secretId || "")).trim(),
            secretKey: (preferEnvConfig ? (envCos.secretKey || localCos.secretKey || dbCos.secretKey || "") : (localCos.secretKey || dbCos.secretKey || envCos.secretKey || "")).trim(),
            bucket: (preferEnvConfig ? (envCos.bucket || localCos.bucket || dbCos.bucket || "") : (localCos.bucket || dbCos.bucket || envCos.bucket || "")).trim(),
            region: (preferEnvConfig ? (envCos.region || localCos.region || dbCos.region || "") : (localCos.region || dbCos.region || envCos.region || "")).trim()
        };

        const finalConfig = { gemini: mergedGemini, xhs: mergedXhs, publish: mergedPublish, cos: mergedCos };

        _memoryConfigCache = finalConfig;
        _memoryConfigTime = Date.now();

        return finalConfig;
    },

    saveSystemConfig: async (config: SystemConfig) => {
        _memoryConfigCache = config;
        _memoryConfigTime = Date.now();
        try { localStorage.setItem(LOCAL_STORAGE_CONFIG_KEY, JSON.stringify(config)); } catch (e) {}
        if (!supabase) return; 
        await supabase.from(TABLE_CONFIG).upsert({ key: 'global_config', value: config });
    }
};

// --- USER REPOSITORY ---
export const userRepo = {
  recordLogin: async (userId: string, ip: string, location: string) => {
      if (isLocalOnlyMode()) {
          const users = ensureLocalUsers();
          const nextUsers = users.map(user => user.id !== userId
              ? user
              : {
                    ...user,
                    data: {
                        ...(parseData(user.data)),
                        lastIp: ip,
                        location,
                        lastLoginAt: Date.now()
                    }
                }
          );
          saveLocalUsers(nextUsers);
          return;
      }
      if (!supabase) return;
      try {
          const { data } = await supabase.from(TABLE_PROFILES).select('data').eq('id', userId).single();
          const currentData = parseData(data?.data);
          const newData = { ...currentData, lastIp: ip, location: location, lastLoginAt: Date.now() };
          await supabase.from(TABLE_PROFILES).update({ data: newData }).eq('id', userId);
      } catch (e) {}
  },
  updateHeartbeat: async (userId: string, secondsToAdd: number) => {
      if (isLocalOnlyMode()) {
          const users = ensureLocalUsers();
          const nextUsers = users.map(user => {
              if (user.id !== userId) return user;
              const currentData = parseData(user.data);
              return {
                  ...user,
                  data: {
                      ...currentData,
                      totalOnlineSeconds: (currentData.totalOnlineSeconds || 0) + secondsToAdd,
                      lastActiveAt: Date.now()
                  }
              };
          });
          saveLocalUsers(nextUsers);
          return;
      }
      if (!supabase) return;
      try {
          const { data } = await supabase.from(TABLE_PROFILES).select('data').eq('id', userId).single();
          const currentData = parseData(data?.data);
          const newData = { ...currentData, totalOnlineSeconds: (currentData.totalOnlineSeconds || 0) + secondsToAdd, lastActiveAt: Date.now() };
          await supabase.from(TABLE_PROFILES).update({ data: newData }).eq('id', userId);
      } catch (e) {}
  },
  incrementInteraction: async (userId: string) => {
      if (isLocalOnlyMode()) {
          const users = ensureLocalUsers();
          const nextUsers = users.map(user => {
              if (user.id !== userId) return user;
              const currentData = parseData(user.data);
              return {
                  ...user,
                  data: {
                      ...currentData,
                      interactionCount: (currentData.interactionCount || 0) + 1
                  }
              };
          });
          saveLocalUsers(nextUsers);
          return;
      }
      if (!supabase) return;
      try {
          const { data } = await supabase.from(TABLE_PROFILES).select('data').eq('id', userId).single();
          const currentData = parseData(data?.data);
          const newData = { ...currentData, interactionCount: (currentData.interactionCount || 0) + 1 };
          await supabase.from(TABLE_PROFILES).update({ data: newData }).eq('id', userId);
      } catch (e) {}
  },
  login: async (username: string, code: string): Promise<{ user: User | null; error: string | null }> => {
    const cleanUsername = username.trim();
    const cleanCode = code.trim();

    if (isLocalOnlyMode()) {
        const rawData = ensureLocalUsers().find(user => user.username === cleanUsername && user.password === cleanCode);
        if (!rawData) {
            return { user: null, error: '账号或密码错误' };
        }

        const extraData = parseData(rawData.data);
        if (extraData.isDeleted) return { user: null, error: 'Account Deleted' };
        if (extraData.isSuspended) return { user: null, error: 'Account Suspended' };

        return {
            user: mapUserRecordToUser(rawData),
            error: null
        };
    }

    if (!supabase) return { user: null, error: 'DB Connection Failed' };
    try {
        const { data: rawData, error } = await supabase.from(TABLE_PROFILES).select('*').eq('username', cleanUsername).eq('password', cleanCode).maybeSingle();

        if (error) {
            console.error("DB Login Error:", JSON.stringify(error));
            if (error.code === '42P01') return { user: null, error: `Table Missing` };
            return { user: null, error: `Login Failed: ${getErrorMessage(error)}` };
        }
        
        if (!rawData) {
            return { user: null, error: '账号或密码错误' };
        }
        
        const extraData = parseData(rawData.data);
        if (extraData.isDeleted) return { user: null, error: 'Account Deleted' };
        if (extraData.isSuspended) return { user: null, error: 'Account Suspended' };
        
        return { 
            user: {
                id: rawData.id, username: rawData.username, role: rawData.role === 'admin' ? UserRole.ADMIN : UserRole.USER,
                inviteCode: cleanCode, totalQuota: 100, quotaRemaining: rawData.quota_remaining || 0, expiryDate: '2099-12-31',
                createdAt: new Date(rawData.created_at).getTime(), isSuspended: false, lastIp: extraData.lastIp,
                totalOnlineSeconds: extraData.totalOnlineSeconds || 0, interactionCount: extraData.interactionCount || 0,
                lastLoginAt: extraData.lastLoginAt, location: extraData.location, avatar: extraData.avatar
            }, error: null 
        };
    } catch (e: any) { 
        return { user: null, error: `Exception: ${getErrorMessage(e)}` }; 
    }
  },
  listUsers: async (includeDeleted: boolean = false): Promise<User[]> => {
      if (isLocalOnlyMode()) {
          return ensureLocalUsers()
              .map(mapUserRecordToUser)
              .filter((u: User) => includeDeleted ? true : !u.isDeleted);
      }
      if (!supabase) return [];
      const { data, error } = await supabase.from(TABLE_PROFILES).select('*').order('created_at', { ascending: false });
      if (error) return []; 
      return (data || []).map((row: any) => {
          const extra = parseData(row.data);
          return {
            id: row.id, username: row.username, role: row.role === 'admin' ? UserRole.ADMIN : UserRole.USER,
            inviteCode: row.password, totalQuota: 100, quotaRemaining: row.quota_remaining, expiryDate: '2099-12-31',
            createdAt: new Date(row.created_at).getTime(), isSuspended: extra.isSuspended || false,
            isDeleted: extra.isDeleted || false, lastIp: extra.lastIp || '-',
            totalOnlineSeconds: extra.totalOnlineSeconds || 0, interactionCount: extra.interactionCount || 0,
            lastLoginAt: extra.lastLoginAt, location: extra.location, avatar: extra.avatar
          };
      }).filter((u: User) => includeDeleted ? true : !u.isDeleted);
  },
  createUser: async (username: string, code: string): Promise<{ success: boolean; error?: string }> => {
      if (isLocalOnlyMode()) {
          const users = ensureLocalUsers();
          const existing = users.find(user => user.username === username.trim());
          if (existing) {
              const extra = parseData(existing.data);
              if (extra.isDeleted) {
                  const nextUsers = users.map(user => user.id !== existing.id ? user : {
                      ...user,
                      password: code.trim(),
                      data: { ...extra, isDeleted: false, isSuspended: false }
                  });
                  saveLocalUsers(nextUsers);
                  return { success: true };
              }
              return { success: false, error: 'User already exists' };
          }

          saveLocalUsers([
              {
                  id: safeUUID(),
                  username: username.trim(),
                  password: code.trim(),
                  role: 'user',
                  quota_remaining: 100,
                  created_at: new Date().toISOString(),
                  data: { isDeleted: false, isSuspended: false, interactionCount: 0, totalOnlineSeconds: 0 }
              },
              ...users
          ]);
          return { success: true };
      }
      if (!supabase) return { success: false, error: "DB Disconnected" };
      const { data: existing } = await supabase.from(TABLE_PROFILES).select('id, data').eq('username', username.trim()).maybeSingle();
      if (existing) {
          const extra = parseData(existing.data);
          if (extra.isDeleted) {
               await supabase.from(TABLE_PROFILES).update({ password: code.trim(), data: { ...extra, isDeleted: false, isSuspended: false } }).eq('id', existing.id);
               return { success: true };
          }
          return { success: false, error: 'User already exists' };
      }
      const { error } = await supabase.from(TABLE_PROFILES).insert({ 
          id: safeUUID(), username: username.trim(), password: code.trim(), role: 'user', quota_remaining: 100,
          data: { isDeleted: false, isSuspended: false, interactionCount: 0, totalOnlineSeconds: 0 }
      });
      return { success: !error, error: error ? getErrorMessage(error) : undefined };
  },
  updateUserCredentials: async (userId: string, newUsername: string, newPassword: string) => {
      if (isLocalOnlyMode()) {
          const users = ensureLocalUsers().map(user => user.id !== userId ? user : {
              ...user,
              username: newUsername.trim(),
              password: newPassword.trim()
          });
          saveLocalUsers(users);
          return;
      }
      if (!supabase) return;
      await supabase.from(TABLE_PROFILES).update({ username: newUsername.trim(), password: newPassword.trim() }).eq('id', userId);
  },
  toggleUserSuspension: async (userId: string, suspend: boolean) => {
      if (isLocalOnlyMode()) {
          const users = ensureLocalUsers().map(user => {
              if (user.id !== userId) return user;
              const current = parseData(user.data);
              return {
                  ...user,
                  data: { ...current, isSuspended: suspend }
              };
          });
          saveLocalUsers(users);
          return;
      }
      if (!supabase) return;
      const { data } = await supabase.from(TABLE_PROFILES).select('data').eq('id', userId).single();
      const current = parseData(data?.data);
      await supabase.from(TABLE_PROFILES).update({ data: { ...current, isSuspended: suspend } }).eq('id', userId);
  },
  deleteUser: async (userId: string): Promise<{success: boolean, message?: string}> => {
      if (isLocalOnlyMode()) {
          if (userId === DEFAULT_LOCAL_ADMIN.id) return { success: false, message: "Cannot delete super admin" };
          try {
              const users = ensureLocalUsers().map(user => {
                  if (user.id !== userId) return user;
                  const extra = parseData(user.data);
                  return {
                      ...user,
                      data: { ...extra, isDeleted: true, deletedAt: Date.now() }
                  };
              });
              saveLocalUsers(users);
              return { success: true, message: "User deleted" };
          } catch (e) {
              return { success: false, message: getErrorMessage(e) };
          }
      }
      if (!supabase) return { success: false, message: "DB Error" };
      if (userId === 'admin_user_001') return { success: false, message: "Cannot delete super admin" };
      try {
          const { data: current } = await supabase.from(TABLE_PROFILES).select('data').eq('id', userId).single();
          const extra = parseData(current?.data);
          await supabase.from(TABLE_PROFILES).update({ data: { ...extra, isDeleted: true, deletedAt: Date.now() } }).eq('id', userId);
          return { success: true, message: "User deleted" };
      } catch (e) { return { success: false, message: getErrorMessage(e) }; }
  },
  restoreUser: async (userId: string): Promise<{success: boolean, message?: string}> => {
      if (isLocalOnlyMode()) {
          try {
              const users = ensureLocalUsers().map(user => {
                  if (user.id !== userId) return user;
                  const extra = parseData(user.data);
                  return {
                      ...user,
                      data: { ...extra, isDeleted: false }
                  };
              });
              saveLocalUsers(users);
              return { success: true, message: "User restored" };
          } catch (e) {
              return { success: false, message: getErrorMessage(e) };
          }
      }
      if (!supabase) return { success: false, message: "DB Error" };
      try {
          const { data: current } = await supabase.from(TABLE_PROFILES).select('data').eq('id', userId).single();
          const extra = parseData(current?.data);
          await supabase.from(TABLE_PROFILES).update({ data: { ...extra, isDeleted: false } }).eq('id', userId);
          return { success: true, message: "User restored" };
      } catch (e) { return { success: false, message: getErrorMessage(e) }; }
  },
  updateQuota: async (userId: string, newQuota: number) => {
      if (isLocalOnlyMode()) {
          const users = ensureLocalUsers().map(user => user.id !== userId ? user : {
              ...user,
              quota_remaining: newQuota
          });
          saveLocalUsers(users);
          return;
      }
      if (!supabase) return;
      await supabase.from(TABLE_PROFILES).update({ quota_remaining: newQuota }).eq('id', userId);
  },
};

export const fileRepo = {
    saveUpload: async (userId: string, fileRecord: Partial<UserUpload>) => { }
};

export const linkRepo = {
    saveLink: async (userId: string, linkRecord: Partial<SavedLink>) => { }
};

export const projectRepo = {
  listProjects: async (userId: string, includeDeleted: boolean = false): Promise<Project[]> => {
    if (isLocalOnlyMode()) {
      return ensureLocalProjects()
        .filter(project => project.user_id === userId)
        .sort((a, b) => new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime())
        .map(mapProjectRecordToProject)
        .filter(project => includeDeleted ? true : !project.isDeleted);
    }
    if (!supabase) return [];
    const { data: cloudData, error } = await supabase.from(TABLE_PROJECTS).select('*').eq('user_id', userId).order('updated_at', { ascending: false });
    if (error || !cloudData) return [];
    
    return cloudData.map((row: any) => {
        const p = parseData(row.data);
        if (!includeDeleted && p.isDeleted === true) return null;
        return {
            id: row.id, name: row.name, updatedAt: new Date(row.updated_at).getTime(),
            contextText: p.contextText || '', persona: p.persona, fidelity: p.fidelity || FidelityMode.STRICT, 
            chatHistory: p.chatHistory || [], attachedFiles: p.attachedFiles || [], socialNotes: p.socialNotes || [],
            generatedContent: p.generatedContent || '', previewState: p.previewState || { title: '', images: [] }, 
            drafts: p.drafts || [], publishedHistory: p.publishedHistory || [], wordCountLimit: p.wordCountLimit || 400,
            isDeleted: p.isDeleted || false, materialAnalysis: p.materialAnalysis 
        };
    }).filter(p => p !== null) as Project[];
  },

  saveProject: async (userId: string, project: Project): Promise<string | null> => {
    const isNew = project.id.startsWith('temp-');
    const finalId = isNew ? safeUUID() : project.id;

    const checkForLargeBase64 = (obj: any, path: string = ''): void => {
        if (!obj) return;
        if (typeof obj === 'string') {
            if (obj.startsWith('data:image') && obj.length > 50000) {
                throw new Error(`发现未上传的大型图片数据，路径: ${path}`);
            }
        } else if (Array.isArray(obj)) {
            obj.forEach((item, i) => checkForLargeBase64(item, `${path}[${i}]`));
        } else if (typeof obj === 'object') {
            for (const key in obj) {
                if (key === 'file') continue;
                checkForLargeBase64(obj[key], `${path}.${key}`);
            }
        }
    };

    try {
        checkForLargeBase64(project.attachedFiles, 'attachedFiles');
        checkForLargeBase64(project.previewState?.images, 'previewState.images');
        checkForLargeBase64(project.socialNotes, 'socialNotes');
        checkForLargeBase64(project.drafts, 'drafts');
    } catch (e: any) {
        console.error("Save prevented:", e.message);
        throw new Error("保存被拦截：检测到大型本地图片未上传至云端");
    }

    const dbPayload = {
        id: finalId, user_id: userId, name: project.name, updated_at: new Date(project.updatedAt).toISOString(),
        data: {
            contextText: project.contextText, persona: project.persona, fidelity: project.fidelity, 
            chatHistory: project.chatHistory, attachedFiles: project.attachedFiles, socialNotes: project.socialNotes,
            generatedContent: project.generatedContent, previewState: project.previewState, drafts: project.drafts,
            publishedHistory: project.publishedHistory, wordCountLimit: project.wordCountLimit, 
            isDeleted: project.isDeleted || false, materialAnalysis: project.materialAnalysis 
        }
    };

    if (isLocalOnlyMode()) {
        const projects = ensureLocalProjects();
        const existingIndex = projects.findIndex(item => item.id === finalId);
        if (existingIndex >= 0) {
            projects[existingIndex] = dbPayload;
        } else {
            projects.unshift(dbPayload);
        }
        saveLocalProjects(projects);
        return finalId;
    }

    if (!supabase) return null;
    
    const { data, error } = await supabase.from(TABLE_PROJECTS).upsert(dbPayload).select('id').single();
    if (error) {
        console.error("SaveProject DB Error:", JSON.stringify(error));
        if (error.message?.includes('413')) {
             throw new Error("保存失败：数据量过大");
        }
        throw new Error(getErrorMessage(error));
    }
    return data.id;
  },

  deleteProject: async (userId: string, projectId: string) => {
      if (isLocalOnlyMode()) {
          const projects = ensureLocalProjects().map(project => {
              if (project.id !== projectId || project.user_id !== userId) return project;
              const p = parseData(project.data);
              return {
                  ...project,
                  updated_at: new Date().toISOString(),
                  data: { ...p, isDeleted: true }
              };
          });
          saveLocalProjects(projects);
          return;
      }
      if (!supabase) throw new Error("数据库未连接");
      const { data: current } = await supabase.from(TABLE_PROJECTS).select('data').eq('id', projectId).single();
      if (!current) return; 
      const p = parseData(current.data);
      await supabase.from(TABLE_PROJECTS).update({ data: { ...p, isDeleted: true } }).eq('id', projectId);
  },

  aggregateUserAssets: async (userId: string, includeDeleted: boolean = false): Promise<{ personas: any[]; assets: any[]; finished: any[]; }> => {
      const projects = await projectRepo.listProjects(userId, includeDeleted);
      const personas = projects.filter(p => p.persona?.tone).map(p => ({ ...p.persona, sourceProject: p.name, projectId: p.id }));
      const assets = projects.flatMap(p => {
             const notes = (p.socialNotes || []).filter(n => includeDeleted || !n.isDeleted).map(note => ({ ...note, type: 'note', sourceProject: p.name, projectId: p.id } as any));
             const files = (p.attachedFiles || []).filter(f => f.type === 'image' && (includeDeleted || !f.isDeleted)).map(img => ({ ...img, type: 'image', sourceProject: p.name, projectId: p.id } as any));
             return [...notes, ...files];
      });
      const finished = projects.flatMap(p => {
              const drafts = (p.drafts || []).filter(d => includeDeleted || !d.isDeleted).map(d => ({ ...d, type: 'draft', sourceProject: p.name, projectId: p.id }));
              const pubs = (p.publishedHistory || []).filter(pub => includeDeleted || !pub.isDeleted).map(pub => ({ ...pub, type: 'published', sourceProject: p.name, projectId: p.id }));
              return [...drafts, ...pubs];
      });
      return { personas, assets, finished };
  },

  copyProjectToUser: async (projectId: string, targetUserId: string, newName?: string): Promise<{ success: boolean; newProjectId?: string; error?: string }> => {
      if (isLocalOnlyMode()) {
          try {
              const projects = ensureLocalProjects();
              const sourceData = projects.find(project => project.id === projectId);
              if (!sourceData) return { success: false, error: "源项目不存在" };

              const sourceProject = parseData(sourceData.data);
              const newProjectId = safeUUID();
              const timestamp = Date.now();

              projects.unshift({
                  id: newProjectId,
                  user_id: targetUserId,
                  name: newName || `${sourceData.name} (副本)`,
                  updated_at: new Date(timestamp).toISOString(),
                  data: {
                      ...sourceProject,
                      isDeleted: false,
                      publishedHistory: [],
                      drafts: []
                  }
              });

              saveLocalProjects(projects);
              return { success: true, newProjectId };
          } catch (e: any) {
              return { success: false, error: getErrorMessage(e) };
          }
      }
      if (!supabase) return { success: false, error: "数据库未连接" };
      try {
          // 读取源项目
          const { data: sourceData, error: fetchError } = await supabase.from(TABLE_PROJECTS).select('*').eq('id', projectId).single();
          if (fetchError || !sourceData) return { success: false, error: "源项目不存在" };

          const sourceProject = parseData(sourceData.data);
          const newProjectId = safeUUID();
          const timestamp = Date.now();

          // 创建新项目
          const newProject = {
              id: newProjectId,
              user_id: targetUserId,
              name: newName || `${sourceData.name} (副本)`,
              updated_at: new Date(timestamp).toISOString(),
              data: {
                  ...sourceProject,
                  isDeleted: false,
                  publishedHistory: [],
                  drafts: []
              }
          };

          const { error: insertError } = await supabase.from(TABLE_PROJECTS).insert(newProject);
          if (insertError) return { success: false, error: getErrorMessage(insertError) };

          return { success: true, newProjectId };
      } catch (e: any) {
          return { success: false, error: getErrorMessage(e) };
      }
  },

  copyPersonaToProject: async (sourceProjectId: string, targetProjectId: string): Promise<{ success: boolean; error?: string }> => {
      if (isLocalOnlyMode()) {
          try {
              const projects = ensureLocalProjects();
              const sourceData = projects.find(project => project.id === sourceProjectId);
              if (!sourceData) return { success: false, error: "源项目不存在" };

              const sourceProject = parseData(sourceData.data);
              if (!sourceProject.persona) return { success: false, error: "源项目没有人设" };

              const targetIndex = projects.findIndex(project => project.id === targetProjectId);
              if (targetIndex < 0) return { success: false, error: "目标项目不存在" };

              const targetProject = parseData(projects[targetIndex].data);
              projects[targetIndex] = {
                  ...projects[targetIndex],
                  updated_at: new Date().toISOString(),
                  data: { ...targetProject, persona: sourceProject.persona }
              };

              saveLocalProjects(projects);
              return { success: true };
          } catch (e: any) {
              return { success: false, error: getErrorMessage(e) };
          }
      }
      if (!supabase) return { success: false, error: "数据库未连接" };
      try {
          // 读取源项目的人设
          const { data: sourceData, error: fetchError } = await supabase.from(TABLE_PROJECTS).select('data').eq('id', sourceProjectId).single();
          if (fetchError || !sourceData) return { success: false, error: "源项目不存在" };

          const sourceProject = parseData(sourceData.data);
          if (!sourceProject.persona) return { success: false, error: "源项目没有人设" };

          const { data: targetData, error: targetFetchError } = await supabase.from(TABLE_PROJECTS).select('data').eq('id', targetProjectId).single();
          if (targetFetchError || !targetData) return { success: false, error: "目标项目不存在" };

          const targetProject = parseData(targetData.data);
          const updatedData = { ...targetProject, persona: sourceProject.persona };

          const { error: updateError } = await supabase.from(TABLE_PROJECTS).update({
              data: updatedData,
              updated_at: new Date().toISOString()
          }).eq('id', targetProjectId);

          if (updateError) return { success: false, error: getErrorMessage(updateError) };

          return { success: true };
      } catch (e: any) {
          return { success: false, error: getErrorMessage(e) };
      }
  },

  batchCopyProjects: async (projectIds: string[], targetUserId: string): Promise<{ success: boolean; copiedCount: number; errors: string[] }> => {
      let copiedCount = 0;
      const errors: string[] = [];

      for (const projectId of projectIds) {
          const result = await projectRepo.copyProjectToUser(projectId, targetUserId);
          if (result.success) {
              copiedCount++;
          } else {
              errors.push(`项目 ${projectId}: ${result.error}`);
          }
      }

      return { success: copiedCount > 0, copiedCount, errors };
  },

  listAllProjects: async (): Promise<Array<Project & { userId: string; username: string }>> => {
      if (isLocalOnlyMode()) {
          try {
              const projectsData = ensureLocalProjects();
              const userMap = new Map(ensureLocalUsers().map(user => [user.id, user.username]));
              return projectsData
                  .map((row: LocalProjectRecord) => {
                      const project = mapProjectRecordToProject(row);
                      return {
                          ...project,
                          userId: row.user_id,
                          username: userMap.get(row.user_id) || '未知用户'
                      };
                  })
                  .filter(project => !project.isDeleted)
                  .sort((a, b) => b.updatedAt - a.updatedAt);
          } catch (e) {
              console.error("listAllProjects error:", e);
              return [];
          }
      }
      if (!supabase) return [];
      try {
          const { data: projectsData, error: projectsError } = await supabase.from(TABLE_PROJECTS).select('*').order('updated_at', { ascending: false });
          if (projectsError || !projectsData) return [];

          const { data: usersData } = await supabase.from(TABLE_PROFILES).select('id, username');
          const userMap = new Map((usersData || []).map((u: any) => [u.id, u.username]));

          return projectsData.map((row: any) => {
              const p = parseData(row.data);
              return {
                  id: row.id,
                  name: row.name,
                  updatedAt: new Date(row.updated_at).getTime(),
                  contextText: p.contextText || '',
                  persona: p.persona,
                  fidelity: p.fidelity || FidelityMode.STRICT,
                  chatHistory: p.chatHistory || [],
                  attachedFiles: p.attachedFiles || [],
                  socialNotes: p.socialNotes || [],
                  generatedContent: p.generatedContent || '',
                  previewState: p.previewState || { title: '', images: [] },
                  drafts: p.drafts || [],
                  publishedHistory: p.publishedHistory || [],
                  wordCountLimit: p.wordCountLimit || 400,
                  isDeleted: p.isDeleted || false,
                  materialAnalysis: p.materialAnalysis,
                  userId: row.user_id,
                  username: userMap.get(row.user_id) || '未知用户'
              };
          }).filter(p => !p.isDeleted);
      } catch (e) {
          console.error("listAllProjects error:", e);
          return [];
      }
  }
};
