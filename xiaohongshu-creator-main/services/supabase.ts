
import { createClient, SupabaseClient } from '@supabase/supabase-js';

// =================================================================
// 🟢 新架构配置：已更新为新的 Supabase 项目
// =================================================================

// 1. 新 Project URL
const HARDCODED_URL = (import.meta.env.VITE_SUPABASE_URL || '').trim();

// 2. 新 Anon Key
const HARDCODED_KEY: string = (import.meta.env.VITE_SUPABASE_ANON_KEY || '').trim();

// =================================================================

const STORAGE_KEY_DB_CONFIG = 'rednote_custom_db_config_v2';
const FORCE_LOCAL_ONLY_MODE = true;

let supabaseInstance: SupabaseClient | null = null;

export const initSupabase = (): SupabaseClient | null => {
    if (supabaseInstance) return supabaseInstance;

    if (FORCE_LOCAL_ONLY_MODE) {
        console.warn('🟡 当前站点已启用本地隔离模式：Supabase 连接已禁用，不会读写共享数据库。');
        return null;
    }

    let targetUrl = HARDCODED_URL;
    let targetKey = HARDCODED_KEY;

    // 1. 优先尝试从 LocalStorage 读取自定义配置 (保留紧急切换功能)
    try {
        if (typeof window !== 'undefined') {
            const cachedConfig = localStorage.getItem(STORAGE_KEY_DB_CONFIG);
            if (cachedConfig) {
                const parsed = JSON.parse(cachedConfig);
                if (parsed.url && parsed.key) {
                    console.log("Using Custom Database Configuration");
                    targetUrl = parsed.url;
                    targetKey = parsed.key;
                }
            }
        }
    } catch (e) {
        console.warn("Failed to load custom DB config", e);
    }

    // 2. 初始化客户端
    if (targetUrl && targetKey && targetKey.length > 20) {
        try {
            supabaseInstance = createClient(targetUrl, targetKey, {
                auth: {
                    persistSession: true,
                    autoRefreshToken: true,
                    detectSessionInUrl: false
                }
            });
            console.log("✅ Supabase Client Initialized (New Architecture)");
            return supabaseInstance;
        } catch (e) {
            console.error("Supabase Init Failed", e);
            return null;
        }
    } else {
        console.warn("⚠️ 警告: 数据库未配置。");
    }
    return null;
};

// Initialize
export const supabase = initSupabase();

// 辅助函数：保存新配置
export const saveCustomDB = (url: string, key: string) => {
    if (!url || !key) return;
    localStorage.setItem(STORAGE_KEY_DB_CONFIG, JSON.stringify({ url: url.trim(), key: key.trim() }));
};

// 辅助函数：清除自定义配置（恢复默认）
export const resetDefaultDB = () => {
    localStorage.removeItem(STORAGE_KEY_DB_CONFIG);
};

export const isCloudMode = !FORCE_LOCAL_ONLY_MODE && !!supabase;
