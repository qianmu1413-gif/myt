/**
 * API 监控服务 - 全局 API 调用统计和安全审计
 *
 * 功能：
 * 1. 记录所有 API 调用次数和状态
 * 2. 安全审计日志
 * 3. 异常检测和告警
 */

const STATS_STORAGE_KEY = 'api_call_stats_v1';
const AUDIT_LOG_KEY = 'api_audit_log_v1';
const MAX_AUDIT_LOGS = 100;

export interface ApiCallStats {
  gemini: { total: number; errors: number; lastCall?: number; totalTokens?: number; inputTokens?: number; outputTokens?: number };
  xhs: { total: number; errors: number; lastCall?: number };
  publish: { total: number; errors: number; lastCall?: number };
  cos: { total: number; errors: number; lastCall?: number };
}

export interface AuditLog {
  api: string;
  event: string;
  timestamp: number;
  userAgent: string;
  success?: boolean;
  errorMessage?: string;
}

class ApiMonitorService {
  private stats: ApiCallStats;

  constructor() {
    this.stats = this.loadStats();
  }

  private loadStats(): ApiCallStats {
    try {
      const saved = localStorage.getItem(STATS_STORAGE_KEY);
      if (saved) {
        return JSON.parse(saved);
      }
    } catch (e) {
      console.error('Failed to load API stats', e);
    }
    return {
      gemini: { total: 0, errors: 0, totalTokens: 0, inputTokens: 0, outputTokens: 0 },
      xhs: { total: 0, errors: 0 },
      publish: { total: 0, errors: 0 },
      cos: { total: 0, errors: 0 }
    };
  }

  private saveStats() {
    try {
      localStorage.setItem(STATS_STORAGE_KEY, JSON.stringify(this.stats));
    } catch (e) {
      console.error('Failed to save API stats', e);
    }
  }

  /**
   * 记录 API 调用
   */
  recordApiCall(api: keyof ApiCallStats, success: boolean, errorMessage?: string, tokens?: { input?: number; output?: number; total?: number }) {
    if (!this.stats[api]) {
      this.stats[api] = { total: 0, errors: 0 };
    }

    this.stats[api].total += 1;
    if (!success) {
      this.stats[api].errors += 1;
    }
    this.stats[api].lastCall = Date.now();

    // 记录 token 使用量（仅 Gemini API）
    if (api === 'gemini' && tokens) {
      if (!this.stats[api].totalTokens) this.stats[api].totalTokens = 0;
      if (!this.stats[api].inputTokens) this.stats[api].inputTokens = 0;
      if (!this.stats[api].outputTokens) this.stats[api].outputTokens = 0;

      if (tokens.total) this.stats[api].totalTokens! += tokens.total;
      if (tokens.input) this.stats[api].inputTokens! += tokens.input;
      if (tokens.output) this.stats[api].outputTokens! += tokens.output;
    }

    this.saveStats();
    this.logAuditEvent(api, success ? 'api_call_success' : 'api_call_error', success, errorMessage);
  }

  /**
   * 记录审计日志
   */
  private logAuditEvent(api: string, event: string, success?: boolean, errorMessage?: string) {
    try {
      const logs: AuditLog[] = JSON.parse(localStorage.getItem(AUDIT_LOG_KEY) || '[]');

      logs.push({
        api,
        event,
        timestamp: Date.now(),
        userAgent: navigator.userAgent.substring(0, 50),
        success,
        errorMessage
      });

      // 只保留最近的日志
      if (logs.length > MAX_AUDIT_LOGS) {
        logs.splice(0, logs.length - MAX_AUDIT_LOGS);
      }

      localStorage.setItem(AUDIT_LOG_KEY, JSON.stringify(logs));
    } catch (e) {
      console.error('Failed to log audit event', e);
    }
  }

  /**
   * 获取统计数据
   */
  getStats(): ApiCallStats {
    return { ...this.stats };
  }

  /**
   * 获取审计日志
   */
  getAuditLogs(): AuditLog[] {
    try {
      return JSON.parse(localStorage.getItem(AUDIT_LOG_KEY) || '[]');
    } catch (e) {
      return [];
    }
  }

  /**
   * 清除统计数据
   */
  clearStats() {
    this.stats = {
      gemini: { total: 0, errors: 0, totalTokens: 0, inputTokens: 0, outputTokens: 0 },
      xhs: { total: 0, errors: 0 },
      publish: { total: 0, errors: 0 },
      cos: { total: 0, errors: 0 }
    };
    this.saveStats();
  }

  /**
   * 清除审计日志
   */
  clearAuditLogs() {
    localStorage.removeItem(AUDIT_LOG_KEY);
  }

  /**
   * 检测异常调用模式
   */
  detectAnomalies(): { hasAnomaly: boolean; message?: string } {
    const totalCalls = Object.values(this.stats).reduce((sum, stat) => sum + stat.total, 0);
    const totalErrors = Object.values(this.stats).reduce((sum, stat) => sum + stat.errors, 0);

    // 错误率超过 30% 视为异常
    if (totalCalls > 10 && totalErrors / totalCalls > 0.3) {
      return {
        hasAnomaly: true,
        message: `API 错误率过高: ${Math.round((totalErrors / totalCalls) * 100)}%`
      };
    }

    return { hasAnomaly: false };
  }
}

// 单例模式
export const apiMonitor = new ApiMonitorService();

/**
 * 包装 API 调用，自动记录统计
 */
export async function monitoredApiCall<T>(
  apiName: keyof ApiCallStats,
  apiCall: () => Promise<T>
): Promise<T> {
  try {
    const result = await apiCall();
    apiMonitor.recordApiCall(apiName, true);
    return result;
  } catch (error: any) {
    apiMonitor.recordApiCall(apiName, false, error.message || 'Unknown error');
    throw error;
  }
}
