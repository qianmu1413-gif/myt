import React, { useState, useEffect } from 'react';
import { CheckCircle, XCircle, Eye, EyeOff, ExternalLink, RefreshCcw, AlertTriangle, Database, Image, Send, Cpu, TrendingUp, Clock, Settings as SettingsIcon, Copy, Check, Activity, Zap } from 'lucide-react';
import { SystemConfig } from '../types';
import { configRepo } from '../services/repository';
import { testConnection } from '../services/geminiService';
import { apiMonitor, ApiCallStats } from '../services/apiMonitor';

interface ServiceStatus {
  id: string;
  name: string;
  description: string;
  status: 'healthy' | 'error' | 'unconfigured' | 'checking';
  icon: any;
  gradient: string;
  isConfigured: boolean;
  configItems: { label: string; value: string; key: string }[];
  stats: { total: number; errors: number; lastCall?: number; totalTokens?: number; inputTokens?: number; outputTokens?: number };
  dashboardUrl?: string;
  canTest: boolean;
}

const ApiMonitor: React.FC = () => {
  const [config, setConfig] = useState<SystemConfig | null>(null);
  const [services, setServices] = useState<ServiceStatus[]>([]);
  const [showKeys, setShowKeys] = useState<{ [key: string]: boolean }>({});
  const [checking, setChecking] = useState<{ [key: string]: boolean }>({});
  const [copied, setCopied] = useState<string | null>(null);
  const [lastRefresh, setLastRefresh] = useState<number>(Date.now());

  useEffect(() => {
    loadConfig();
  }, []);

  const loadConfig = async () => {
    try {
      const cfg = await configRepo.getSystemConfig();
      setConfig(cfg);
      buildServiceStatuses(cfg);
      setLastRefresh(Date.now());
    } catch (e) {
      console.error('Failed to load config', e);
    }
  };

  const buildServiceStatuses = (cfg: SystemConfig) => {
    // 获取 API 调用统计
    const apiStats = apiMonitor.getStats();
    const xhsMode = cfg.xhs.serviceMode === 'legacy_api' ? 'legacy_api' : 'spider_xhs';
    const xhsConfigured = xhsMode === 'spider_xhs' ? !!cfg.xhs.apiUrl : !!cfg.xhs.apiKey;
    const xhsConfigItems = xhsMode === 'spider_xhs'
      ? [
          { label: '模式', value: 'Spider_XHS', key: 'xhs_mode' },
          { label: '服务地址', value: cfg.xhs.apiUrl || '', key: 'xhs_url' },
          { label: 'Cookie', value: cfg.xhs.cookie || '', key: 'xhs_cookie' }
        ]
      : [
          { label: '模式', value: '旧版第三方 API', key: 'xhs_mode' },
          { label: 'API Key', value: cfg.xhs.apiKey, key: 'xhs_key' },
          { label: 'API URL', value: cfg.xhs.apiUrl, key: 'xhs_url' }
        ];

    const statuses: ServiceStatus[] = [
      {
        id: 'gemini',
        name: 'Gemini AI',
        description: 'AI 写作与内容生成',
        status: cfg.gemini.apiKey ? 'healthy' : 'unconfigured',
        icon: Cpu,
        gradient: 'from-blue-500 to-indigo-600',
        isConfigured: !!cfg.gemini.apiKey,
        configItems: [
          { label: 'API Key', value: cfg.gemini.apiKey, key: 'gemini_key' },
          { label: 'Base URL', value: cfg.gemini.baseUrl, key: 'gemini_url' },
          { label: 'Model', value: cfg.gemini.model, key: 'gemini_model' }
        ],
        stats: apiStats.gemini,
        dashboardUrl: 'https://api.vectorengine.ai',
        canTest: true
      },
      {
        id: 'xhs',
        name: xhsMode === 'spider_xhs' ? 'Spider_XHS' : '小红书解析',
        description: xhsMode === 'spider_xhs' ? '通过 Spider_XHS 提取笔记内容与图片' : '旧版第三方解析接口',
        status: xhsConfigured ? 'healthy' : 'unconfigured',
        icon: TrendingUp,
        gradient: 'from-pink-500 to-rose-600',
        isConfigured: xhsConfigured,
        configItems: xhsConfigItems,
        stats: apiStats.xhs,
        dashboardUrl: xhsMode === 'spider_xhs' ? (cfg.xhs.apiUrl || 'http://127.0.0.1:5088') : 'https://xiaohongshu.day',
        canTest: false
      },
      {
        id: 'cos',
        name: '腾讯云 COS',
        description: '图片存储与 CDN 加速',
        status: (cfg.cos.secretId && cfg.cos.secretKey) ? 'healthy' : 'unconfigured',
        icon: Image,
        gradient: 'from-cyan-500 to-blue-600',
        isConfigured: !!(cfg.cos.secretId && cfg.cos.secretKey),
        configItems: [
          { label: 'Secret ID', value: cfg.cos.secretId, key: 'cos_id' },
          { label: 'Secret Key', value: cfg.cos.secretKey, key: 'cos_key' },
          { label: 'Bucket', value: cfg.cos.bucket, key: 'cos_bucket' },
          { label: 'Region', value: cfg.cos.region, key: 'cos_region' }
        ],
        stats: apiStats.cos,
        dashboardUrl: 'https://console.cloud.tencent.com/cos',
        canTest: false
      },
      {
        id: 'publish',
        name: '发布服务',
        description: '自动发布与二维码生成',
        status: cfg.publish.apiKey ? 'healthy' : 'unconfigured',
        icon: Send,
        gradient: 'from-violet-500 to-purple-600',
        isConfigured: !!cfg.publish.apiKey,
        configItems: [
          { label: 'API Key', value: cfg.publish.apiKey, key: 'publish_key' },
          { label: 'Target URL', value: cfg.publish.targetUrl || '', key: 'publish_url' }
        ],
        stats: apiStats.publish,
        dashboardUrl: 'https://www.myaibot.vip',
        canTest: false
      },
      {
        id: 'supabase',
        name: 'Supabase',
        description: '数据库与用户管理',
        status: 'healthy',
        icon: Database,
        gradient: 'from-emerald-500 to-green-600',
        isConfigured: true,
        configItems: [
          { label: 'Status', value: '已连接', key: 'supabase_status' }
        ],
        stats: { total: 0, errors: 0 },
        dashboardUrl: 'https://supabase.com/dashboard',
        canTest: false
      }
    ];
    setServices(statuses);
  };

  const testService = async (serviceId: string) => {
    if (!config) return;

    setChecking(prev => ({ ...prev, [serviceId]: true }));

    try {
      if (serviceId === 'gemini') {
        const result = await testConnection(config);
        setServices(prev => prev.map(s =>
          s.id === serviceId
            ? { ...s, status: result.success ? 'healthy' : 'error' }
            : s
        ));
      }
    } catch (e) {
      setServices(prev => prev.map(s =>
        s.id === serviceId ? { ...s, status: 'error' } : s
      ));
    } finally {
      setChecking(prev => ({ ...prev, [serviceId]: false }));
    }
  };

  const maskValue = (value: string, show: boolean) => {
    if (!value) return '未配置';
    if (show) return value;
    if (value.length <= 8) return '••••••••';
    return value.substring(0, 6) + '••••••••' + value.substring(value.length - 4);
  };

  const toggleShowKey = (key: string) => {
    setShowKeys(prev => ({ ...prev, [key]: !prev[key] }));
  };

  const copyToClipboard = (text: string, key: string) => {
    navigator.clipboard.writeText(text);
    setCopied(key);
    setTimeout(() => setCopied(null), 2000);
  };

  const getStatusBadge = (status: string) => {
    switch (status) {
      case 'healthy':
        return (
          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-emerald-500/10 text-emerald-500 border border-emerald-500/20">
            <CheckCircle size={12} strokeWidth={2.5} />
            正常
          </span>
        );
      case 'error':
        return (
          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-red-500/10 text-red-500 border border-red-500/20">
            <XCircle size={12} strokeWidth={2.5} />
            异常
          </span>
        );
      case 'checking':
        return (
          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-blue-500/10 text-blue-500 border border-blue-500/20">
            <RefreshCcw size={12} className="animate-spin" strokeWidth={2.5} />
            检测中
          </span>
        );
      default:
        return (
          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-gray-500/10 text-gray-500 dark:text-gray-400 border border-gray-500/20">
            <AlertTriangle size={12} strokeWidth={2.5} />
            未配置
          </span>
        );
    }
  };

  const formatTime = (timestamp: number) => {
    const now = Date.now();
    const diff = now - timestamp;
    if (diff < 60000) return '刚刚';
    if (diff < 3600000) return `${Math.floor(diff / 60000)} 分钟前`;
    return new Date(timestamp).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric' });
  };

  if (!config) {
    return (
      <div className="flex items-center justify-center py-20">
        <RefreshCcw size={28} className="animate-spin text-gray-400 dark:text-gray-500" strokeWidth={2.5} />
      </div>
    );
  }

  const configuredCount = services.filter(s => s.isConfigured).length;
  const totalServices = services.length;

  return (
    <div className="space-y-6">
      {/* 概览卡片 */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-800 rounded-[20px] p-6">
          <div className="flex items-center gap-3 mb-3">
            <div className="w-10 h-10 rounded-[14px] bg-gradient-to-br from-blue-500 to-indigo-600 flex items-center justify-center">
              <SettingsIcon size={18} className="text-white" strokeWidth={2.5} />
            </div>
            <div>
              <div className="text-sm text-gray-500 dark:text-gray-400">服务配置</div>
              <div className="text-2xl font-bold text-gray-900 dark:text-white">{configuredCount}/{totalServices}</div>
            </div>
          </div>
          <div className="text-xs text-gray-500 dark:text-gray-400">已配置服务数量</div>
        </div>

        <div className="bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-800 rounded-[20px] p-6">
          <div className="flex items-center gap-3 mb-3">
            <div className="w-10 h-10 rounded-[14px] bg-gradient-to-br from-emerald-500 to-green-600 flex items-center justify-center">
              <CheckCircle size={18} className="text-white" strokeWidth={2.5} />
            </div>
            <div>
              <div className="text-sm text-gray-500 dark:text-gray-400">健康状态</div>
              <div className="text-2xl font-bold text-gray-900 dark:text-white">
                {services.filter(s => s.status === 'healthy').length}
              </div>
            </div>
          </div>
          <div className="text-xs text-gray-500 dark:text-gray-400">服务运行正常</div>
        </div>

        <div className="bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-800 rounded-[20px] p-6">
          <div className="flex items-center gap-3 mb-3">
            <div className="w-10 h-10 rounded-[14px] bg-gradient-to-br from-violet-500 to-purple-600 flex items-center justify-center">
              <Clock size={18} className="text-white" strokeWidth={2.5} />
            </div>
            <div>
              <div className="text-sm text-gray-500 dark:text-gray-400">最后更新</div>
              <div className="text-lg font-bold text-gray-900 dark:text-white">{formatTime(lastRefresh)}</div>
            </div>
          </div>
          <button onClick={loadConfig} className="text-xs text-blue-600 dark:text-blue-400 hover:underline flex items-center gap-1">
            <RefreshCcw size={12} strokeWidth={2.5} />
            刷新
          </button>
        </div>
      </div>

      {/* 安全提示 */}
      <div className="bg-amber-50 dark:bg-amber-500/5 border border-amber-200 dark:border-amber-500/20 rounded-[20px] p-4 flex items-start gap-3">
        <AlertTriangle size={20} className="text-amber-600 dark:text-amber-500 flex-shrink-0 mt-0.5" strokeWidth={2.5} />
        <div>
          <div className="text-sm font-semibold text-amber-900 dark:text-amber-400 mb-1">安全提醒</div>
          <div className="text-xs text-amber-700 dark:text-amber-500/80 leading-relaxed">
            所有 API 密钥已加密存储在 Supabase 数据库中。请勿与他人分享密钥，建议定期更换以确保安全。
          </div>
        </div>
      </div>

      {/* 服务列表 */}
      <div className="space-y-4">
        {services.map((service) => (
          <div key={service.id} className="bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-800 rounded-[20px] p-6 hover:border-gray-300 dark:hover:border-zinc-700 transition-all">
            {/* 服务头部 */}
            <div className="flex items-start justify-between mb-4">
              <div className="flex items-start gap-4">
                <div className={`w-12 h-12 rounded-[16px] bg-gradient-to-br ${service.gradient} flex items-center justify-center shadow-lg`}>
                  <service.icon size={22} className="text-white" strokeWidth={2.5} />
                </div>
                <div>
                  <div className="flex items-center gap-3 mb-1">
                    <h3 className="text-lg font-semibold text-gray-900 dark:text-white">{service.name}</h3>
                    {getStatusBadge(checking[service.id] ? 'checking' : service.status)}
                  </div>
                  <p className="text-sm text-gray-500 dark:text-gray-400">{service.description}</p>
                </div>
              </div>
              <div className="flex items-center gap-2">
                {service.canTest && (
                  <button
                    onClick={() => testService(service.id)}
                    disabled={checking[service.id]}
                    className="px-3 py-2 bg-gray-100 dark:bg-zinc-800 hover:bg-gray-200 dark:hover:bg-zinc-700 text-gray-700 dark:text-gray-300 rounded-[12px] text-xs font-semibold flex items-center gap-2 transition-all disabled:opacity-50"
                  >
                    <RefreshCcw size={14} className={checking[service.id] ? 'animate-spin' : ''} strokeWidth={2.5} />
                    测试连接
                  </button>
                )}
                {service.dashboardUrl && (
                  <a
                    href={service.dashboardUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="p-2 hover:bg-gray-100 dark:hover:bg-zinc-800 rounded-[12px] transition-colors"
                    title="打开控制台"
                  >
                    <ExternalLink size={16} className="text-gray-500 dark:text-gray-400" strokeWidth={2.5} />
                  </a>
                )}
              </div>
            </div>

            {/* 配置详情 */}
            {service.isConfigured && (
              <div className="space-y-3 pt-4 border-t border-gray-200 dark:border-zinc-800">
                {/* API 统计信息 */}
                {service.stats.total > 0 && (
                  <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mb-4">
                    <div className="bg-gray-50 dark:bg-zinc-800 rounded-[12px] p-3">
                      <div className="flex items-center gap-2 mb-1">
                        <Activity size={14} className="text-blue-500" strokeWidth={2.5} />
                        <span className="text-xs font-semibold text-gray-500 dark:text-gray-400">总调用</span>
                      </div>
                      <div className="text-xl font-bold text-gray-900 dark:text-white">{service.stats.total.toLocaleString()}</div>
                    </div>
                    <div className="bg-gray-50 dark:bg-zinc-800 rounded-[12px] p-3">
                      <div className="flex items-center gap-2 mb-1">
                        <XCircle size={14} className="text-red-500" strokeWidth={2.5} />
                        <span className="text-xs font-semibold text-gray-500 dark:text-gray-400">失败次数</span>
                      </div>
                      <div className="text-xl font-bold text-gray-900 dark:text-white">{service.stats.errors.toLocaleString()}</div>
                    </div>
                    <div className="bg-gray-50 dark:bg-zinc-800 rounded-[12px] p-3">
                      <div className="flex items-center gap-2 mb-1">
                        <CheckCircle size={14} className="text-emerald-500" strokeWidth={2.5} />
                        <span className="text-xs font-semibold text-gray-500 dark:text-gray-400">成功率</span>
                      </div>
                      <div className="text-xl font-bold text-gray-900 dark:text-white">
                        {service.stats.total > 0 ? Math.round(((service.stats.total - service.stats.errors) / service.stats.total) * 100) : 0}%
                      </div>
                    </div>
                    {service.stats.lastCall && (
                      <div className="bg-gray-50 dark:bg-zinc-800 rounded-[12px] p-3">
                        <div className="flex items-center gap-2 mb-1">
                          <Clock size={14} className="text-violet-500" strokeWidth={2.5} />
                          <span className="text-xs font-semibold text-gray-500 dark:text-gray-400">最后调用</span>
                        </div>
                        <div className="text-sm font-semibold text-gray-900 dark:text-white">{formatTime(service.stats.lastCall)}</div>
                      </div>
                    )}
                  </div>
                )}

                {/* Gemini Token 统计 */}
                {service.id === 'gemini' && service.stats.totalTokens && service.stats.totalTokens > 0 && (
                  <div className="bg-gradient-to-br from-blue-50 to-indigo-50 dark:from-blue-500/5 dark:to-indigo-500/5 border border-blue-200 dark:border-blue-500/20 rounded-[16px] p-4 mb-4">
                    <div className="flex items-center gap-2 mb-3">
                      <Zap size={16} className="text-blue-600 dark:text-blue-400" strokeWidth={2.5} />
                      <span className="text-sm font-semibold text-blue-900 dark:text-blue-300">Token 使用统计</span>
                    </div>
                    <div className="grid grid-cols-3 gap-3">
                      <div>
                        <div className="text-xs text-blue-700 dark:text-blue-400 mb-1">输入 Token</div>
                        <div className="text-lg font-bold text-blue-900 dark:text-blue-200">
                          {(service.stats.inputTokens || 0).toLocaleString()}
                        </div>
                      </div>
                      <div>
                        <div className="text-xs text-blue-700 dark:text-blue-400 mb-1">输出 Token</div>
                        <div className="text-lg font-bold text-blue-900 dark:text-blue-200">
                          {(service.stats.outputTokens || 0).toLocaleString()}
                        </div>
                      </div>
                      <div>
                        <div className="text-xs text-blue-700 dark:text-blue-400 mb-1">总计</div>
                        <div className="text-lg font-bold text-blue-900 dark:text-blue-200">
                          {(service.stats.totalTokens || 0).toLocaleString()}
                        </div>
                      </div>
                    </div>
                  </div>
                )}

                {service.configItems.map((item) => (
                  item.value && (
                    <div key={item.key} className="flex items-center justify-between gap-4">
                      <div className="flex-1">
                        <div className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider mb-1">
                          {item.label}
                        </div>
                        <code className="text-sm font-mono text-gray-900 dark:text-white bg-gray-50 dark:bg-zinc-800 px-3 py-2 rounded-[10px] block overflow-x-auto">
                          {item.label.toLowerCase().includes('key') || item.label.toLowerCase().includes('secret')
                            ? maskValue(item.value, showKeys[item.key] || false)
                            : item.value}
                        </code>
                      </div>
                      <div className="flex items-center gap-2">
                        {(item.label.toLowerCase().includes('key') || item.label.toLowerCase().includes('secret')) && (
                          <button
                            onClick={() => toggleShowKey(item.key)}
                            className="p-2 hover:bg-gray-100 dark:hover:bg-zinc-800 rounded-[10px] transition-colors"
                            title={showKeys[item.key] ? '隐藏' : '显示'}
                          >
                            {showKeys[item.key] ? (
                              <EyeOff size={16} className="text-gray-500 dark:text-gray-400" strokeWidth={2.5} />
                            ) : (
                              <Eye size={16} className="text-gray-500 dark:text-gray-400" strokeWidth={2.5} />
                            )}
                          </button>
                        )}
                        <button
                          onClick={() => copyToClipboard(item.value, item.key)}
                          className="p-2 hover:bg-gray-100 dark:hover:bg-zinc-800 rounded-[10px] transition-colors"
                          title="复制"
                        >
                          {copied === item.key ? (
                            <Check size={16} className="text-green-500" strokeWidth={2.5} />
                          ) : (
                            <Copy size={16} className="text-gray-500 dark:text-gray-400" strokeWidth={2.5} />
                          )}
                        </button>
                      </div>
                    </div>
                  )
                ))}
              </div>
            )}

            {/* 未配置提示 */}
            {!service.isConfigured && service.id !== 'supabase' && (
              <div className="pt-4 border-t border-gray-200 dark:border-zinc-800">
                <div className="text-sm text-gray-500 dark:text-gray-400">
                  此服务尚未配置，请在系统配置中添加相关密钥。
                </div>
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
};

export default ApiMonitor;
