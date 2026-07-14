
import React, { useState, useEffect } from 'react';
import { User, UserRole, SystemConfig, Project } from '../types';
import { Trash2, ShieldCheck, Layout, Save, Settings, User as UserIcon, RefreshCcw, X, Loader2, Copy, Dice5, PauseCircle, PlayCircle, Sparkles, AlertTriangle, Activity, Clock, MapPin, Skull, Ghost, Search, Users, CloudLightning, LogOut, RotateCcw, Folder, Link } from 'lucide-react';
import { testConnection } from '../services/geminiService';
import { userRepo, configRepo, projectRepo, getErrorMessage } from '../services/repository';
import Toast, { ToastState } from './Toast';
import ApiMonitor from './ApiMonitor';
import { apiMonitor } from '../services/apiMonitor';

interface AdminPanelProps {
  onLogout: () => void;
  onEnterWorkstation: () => void;
  onImpersonate: (user: User) => void;
}

interface XhsAuthState {
  loading: boolean;
  running: boolean;
  status: 'idle' | 'starting' | 'awaiting_scan' | 'success' | 'error' | 'cancelled' | 'stopped';
  message: string;
  cookie: string;
  cookiePreview: string;
  startedAt?: number;
  updatedAt?: number;
  currentUrl?: string;
  appliedCookie?: string;
}

// Premium Design Card with refined colors
const StatCard = ({ title, value, subValue, icon: Icon, color = "text-gray-900 dark:text-white", gradient = "from-blue-500 to-indigo-600" }: { title: string, value: string | number, subValue?: string, icon: any, color?: string, gradient?: string }) => (
    <div className="relative bg-white dark:bg-zinc-900 backdrop-blur-2xl border border-gray-200/80 dark:border-zinc-800/80 rounded-[24px] p-8 flex flex-col group hover:border-gray-300 dark:hover:border-zinc-700 transition-all duration-500 shadow-sm hover:shadow-xl hover:shadow-gray-200/50 dark:hover:shadow-black/20">
        <div className="flex items-start justify-between mb-6">
            <div className={`w-12 h-12 rounded-[16px] bg-gradient-to-br ${gradient} flex items-center justify-center text-white shadow-lg shadow-blue-500/20 dark:shadow-blue-500/10`}>
                <Icon size={22} strokeWidth={2.5} />
            </div>
        </div>
        <div className="text-[11px] text-gray-400 dark:text-gray-500 font-semibold uppercase tracking-[0.1em] mb-3">{title}</div>
        <div className={`text-[40px] font-semibold ${color} mb-2 tracking-tight leading-none`}>{value}</div>
        {subValue && <div className="text-[15px] text-gray-500 dark:text-gray-400">{subValue}</div>}
    </div>
);

const AdminPanel: React.FC<AdminPanelProps> = ({ onLogout, onEnterWorkstation, onImpersonate }) => {
  const [users, setUsers] = useState<User[]>([]);
  const [loadingUsers, setLoadingUsers] = useState(false);
  const [newUser, setNewUser] = useState({ username: '', password: '' });
  const [isCreating, setIsCreating] = useState(false);
  const [viewMode, setViewMode] = useState<'active' | 'graveyard' | 'api' | 'projects'>('active');

  // 项目管理状态
  const [allProjects, setAllProjects] = useState<Array<Project & { userId: string; username: string }>>([]);
  const [loadingProjects, setLoadingProjects] = useState(false);
  const [selectedProjects, setSelectedProjects] = useState<Set<string>>(new Set());
  const [showCopyModal, setShowCopyModal] = useState(false);
  const [copyTargetUserId, setCopyTargetUserId] = useState('');
  const [searchQuery, setSearchQuery] = useState('');
  
  // Dashboard Metrics
  const [totalOnlineTime, setTotalOnlineTime] = useState(0);
  const [totalInteractions, setTotalInteractions] = useState(0);
  const [activeUsersToday, setActiveUsersToday] = useState(0);

  // System Config State
  const [sysConfig, setSysConfig] = useState<SystemConfig>({
      gemini: { apiKey: "", baseUrl: "", model: "gemini-3.1-pro-preview" },
      claude: { apiKey: "", baseUrl: "", model: "claude-3-5-sonnet-20241022" },
      models: [],
      activeModel: 'gemini',
      xhs: { apiKey: "", apiUrl: "http://127.0.0.1:5088", cookie: "", localPath: "", serviceMode: 'spider_xhs' },
      cos: { secretId: "", secretKey: "", bucket: "", region: "" },
      publish: { apiKey: "" }
  });
  const [isSavingConfig, setIsSavingConfig] = useState(false);
  const [sysStatus, setSysStatus] = useState<{ loading: boolean; message: string; success?: boolean }>({ loading: false, message: '等待连接...', success: undefined });
  const [xhsAuth, setXhsAuth] = useState<XhsAuthState>({
      loading: false,
      running: false,
      status: 'idle',
      message: '点击按钮后会优先直接解密当前常规 Google Chrome 的真实登录 Cookie，并立即验证能否抓取笔记；只有自动校验失败时，才会再打开 rednote.com/explore 继续登录。',
      cookie: '',
      cookiePreview: ''
  });
  
  // Modal States
  const [showConfigModal, setShowConfigModal] = useState(false);
  const [showConfirmModal, setShowConfirmModal] = useState<{show: boolean, message: string, action: () => void} | null>(null);

  const [deletingIds, setDeletingIds] = useState<Set<string>>(new Set());
  
  const [toast, setToast] = useState<ToastState>({ show: false, message: '', type: 'success' });
  const showToast = (message: string, type: 'success' | 'error' | 'info' = 'success') => {
      setToast({ show: true, message, type });
  };

  useEffect(() => {
    // ⚡️ 性能优化：并行加载配置和用户列表，不再串行等待
    const initData = async () => {
        setLoadingUsers(true);
        // Load Config and Users in parallel
        await Promise.all([
            loadConfig(),
            refreshUserList()
        ]);
        setLoadingUsers(false);
    };

    initData();
    const interval = setInterval(refreshUserList, 120000);
    return () => clearInterval(interval);
  }, []);

  useEffect(() => {
    if (viewMode === 'projects') {
      loadAllProjects();
    }
  }, [viewMode]);

  useEffect(() => {
    if (!showConfigModal || (sysConfig.xhs.serviceMode || 'spider_xhs') !== 'spider_xhs') return;

    fetchXhsAuthStatus(true);
  }, [showConfigModal, sysConfig.xhs.serviceMode]);

  useEffect(() => {
    if (!showConfigModal) return;
    if (!xhsAuth.running && !['starting', 'awaiting_scan'].includes(xhsAuth.status)) return;

    const timer = setInterval(() => {
      fetchXhsAuthStatus(true);
    }, 2000);

    return () => clearInterval(timer);
  }, [showConfigModal, xhsAuth.running, xhsAuth.status, sysConfig.xhs.cookie]);

  const loadConfig = async () => {
      try {
        const cfg = await configRepo.getSystemConfig();
        setSysConfig(cfg);
      } catch (e) { console.warn("Failed to load config", e); }
  };

  const refreshUserList = async () => {
      const list = await userRepo.listUsers(true);
      setUsers(list);

      let totalTime = 0;
      let interactions = 0;
      let activeToday = 0;
      const now = Date.now();
      const oneDay = 24 * 60 * 60 * 1000;

      list.forEach(u => {
          totalTime += u.totalOnlineSeconds || 0;
          interactions += u.interactionCount || 0;
          if (u.lastLoginAt && (now - u.lastLoginAt < oneDay)) activeToday++;
      });

      // 获取 API 调用统计
      const apiStats = apiMonitor.getStats();
      const totalApiCalls = Object.values(apiStats).reduce((sum, stat) => sum + stat.total, 0);

      setTotalOnlineTime(totalTime);
      setTotalInteractions(totalApiCalls); // 使用 API 调用总数
      setActiveUsersToday(activeToday);
  };

  const checkAI = async () => {
    setSysStatus({ loading: true, message: "正在握手...", success: undefined });
    // IMPORTANT: Pass current UI state (sysConfig), not database state, to test what the user just typed.
    const res = await testConnection(sysConfig);
    setSysStatus({ loading: false, message: res.message, success: res.success });
  };

  const saveConfig = async () => {
      setIsSavingConfig(true);
      try {
          await configRepo.saveSystemConfig(sysConfig);
          showToast("系统配置已更新");
      } catch (e: any) {
          const msg = getErrorMessage(e);
          showToast(`配置保存异常: ${msg}`, 'error');
      } finally {
          setIsSavingConfig(false);
          setShowConfigModal(false);
      }
  };

  const saveXhsConfigDirectly = async (nextXhsConfig: any, successMessage?: string) => {
      const nextConfig = { ...sysConfig, xhs: nextXhsConfig };
      setSysConfig(nextConfig);
      try {
          await configRepo.saveSystemConfig(nextConfig);
          if (successMessage) showToast(successMessage);
      } catch (e: any) {
          showToast(`配置保存异常: ${getErrorMessage(e)}`, 'error');
      }
  };

  const generateRandomPassword = () => {
    const chars = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789!@#$%^&*';
    let pass = '';
    for(let i=0; i<10; i++) pass += chars.charAt(Math.floor(Math.random() * chars.length));
    setNewUser(prev => ({ ...prev, password: pass }));
  };

  const generateAccount = async () => {
    if (!newUser.username.trim() || !newUser.password.trim()) return;
    setIsCreating(true);
    try {
        const res = await userRepo.createUser(newUser.username, newUser.password);
        if (res.success) {
            await refreshUserList(); 
            showToast(`账号创建成功: ${newUser.username}`);
            navigator.clipboard.writeText(`账号:${newUser.username}\n密码:${newUser.password}`);
            showToast(`账号已创建，密码已复制到剪贴板`);
            setNewUser({ username: '', password: '' });
        } else {
            showToast(`创建失败: ${res.error}`, 'error');
        }
    } catch (e: any) { showToast(getErrorMessage(e), 'error'); } 
    finally { setIsCreating(false); }
  };

  const formatDuration = (seconds: number) => {
      if (seconds < 60) return `${seconds}秒`;
      const hours = Math.floor(seconds / 3600);
      const mins = Math.floor((seconds % 3600) / 60);
      return hours > 0 ? `${hours}小时 ${mins}分` : `${mins}分钟`;
  };

  const updateConfig = (section: keyof SystemConfig, field: string, value: string) => {
      setSysConfig(prev => {
          if (section === 'claude' && !prev.claude) {
              return { ...prev, claude: { apiKey: '', baseUrl: '', model: '', [field]: value } };
          }
          return { ...prev, [section]: { ...prev[section], [field]: value } };
      });
  };

  const applyScannedCookie = async (cookie: string, cookiePreview?: string) => {
      if (!cookie || cookie === xhsAuth.appliedCookie) return;

      const nextXhsConfig = {
          ...sysConfig.xhs,
          serviceMode: 'spider_xhs',
          cookie
      };

      await saveXhsConfigDirectly(nextXhsConfig, '扫码登录成功，Cookie 已自动保存');
      setXhsAuth(prev => ({
          ...prev,
          cookie,
          cookiePreview: cookiePreview || prev.cookiePreview,
          appliedCookie: cookie
      }));
  };

  const fetchXhsAuthStatus = async (silent = false) => {
      try {
          const response = await fetch('/api/xhs-auth', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ action: 'status' })
          });
          const result = await response.json();
          if (!response.ok || result?.success === false) {
              if (!silent) showToast(result?.message || '获取扫码状态失败', 'error');
              return;
          }

          const session = result.session || {};
          setXhsAuth(prev => ({
              ...prev,
              loading: false,
              running: !!session.running,
              status: session.status || 'idle',
              message: session.message || prev.message,
              cookie: session.cookie || prev.cookie,
              cookiePreview: session.cookiePreview || prev.cookiePreview,
              startedAt: session.startedAt || prev.startedAt,
              updatedAt: session.updatedAt || prev.updatedAt,
              currentUrl: session.currentUrl || prev.currentUrl
          }));

          if (session.status === 'success' && session.cookie) {
              await applyScannedCookie(session.cookie, session.cookiePreview);
          }
      } catch (e: any) {
          if (!silent) showToast(`获取扫码状态失败: ${getErrorMessage(e)}`, 'error');
      }
  };

  const startXhsQrLogin = async () => {
      setXhsAuth(prev => ({
          ...prev,
          loading: true,
          status: 'starting',
          message: '正在启动扫码登录，请稍候...'
      }));

      try {
          const response = await fetch('/api/xhs-auth', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({
                  action: 'start',
                  spiderBaseUrl: sysConfig.xhs.apiUrl,
                  spiderRoot: sysConfig.xhs.localPath || '',
                  profileStrategy: 'persistent',
                  targetUrl: 'https://www.rednote.com/explore',
                  useSystemChromeProfile: true,
                  proxyUrl: 'socks5://sk5:Sk5A8Hn4zKp2Tq7v@43.155.218.15:443'
              })
          });
          const result = await response.json();
          if (!response.ok || result?.success === false) {
              throw new Error(result?.message || '启动扫码登录失败');
          }

          const session = result.session || {};
          setXhsAuth(prev => ({
              ...prev,
              loading: false,
              running: !!session.running,
              status: session.status || 'starting',
              message: session.message || 'rednote.com 登录窗口已打开，正在复用当前 Chrome 登录态。',
              cookie: session.cookie || prev.cookie,
              cookiePreview: session.cookiePreview || prev.cookiePreview,
              startedAt: session.startedAt || prev.startedAt,
              updatedAt: session.updatedAt || prev.updatedAt,
              currentUrl: session.currentUrl || prev.currentUrl
          }));

          await saveXhsConfigDirectly({
              ...sysConfig.xhs,
              serviceMode: 'spider_xhs'
          });
          if (session.status === 'success' && session.cookie) {
              await applyScannedCookie(session.cookie, session.cookiePreview);
              showToast('已直接从当前 Chrome 导入可用 Cookie');
          } else {
              showToast('已打开 rednote.com，正在复用当前 Chrome 登录态');
          }
      } catch (e: any) {
          const message = getErrorMessage(e);
          setXhsAuth(prev => ({
              ...prev,
              loading: false,
              running: false,
              status: 'error',
              message
          }));
          showToast(message, 'error');
      }
  };

  const cancelXhsQrLogin = async () => {
      try {
          const response = await fetch('/api/xhs-auth', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ action: 'cancel' })
          });
          const result = await response.json();
          const session = result.session || {};
          setXhsAuth(prev => ({
              ...prev,
              loading: false,
              running: false,
              status: session.status || 'cancelled',
              message: session.message || '已取消扫码登录。'
          }));
      } catch (e: any) {
          showToast(`取消失败: ${getErrorMessage(e)}`, 'error');
      }
  };

  const executeDeleteUser = async (id: string, username: string) => { 
      setDeletingIds(prev => new Set(prev).add(id));
      showToast("正在执行销毁程序...", 'info');
      try {
          const result = await userRepo.deleteUser(id);
          if (result.success) {
              await refreshUserList();
              showToast("用户已移至数据墓地");
          } else {
              showToast(`错误: ${result.message}`, 'error');
          }
      } catch (e: any) {
          showToast(`致命错误: ${getErrorMessage(e)}`, 'error');
      } finally {
          setDeletingIds(prev => { const next = new Set(prev); next.delete(id); return next; });
          setShowConfirmModal(null);
      }
  };

  const executeRestoreUser = async (id: string, username: string) => {
      showToast("正在执行复活程序...", 'info');
      try {
          const result = await userRepo.restoreUser(id);
          if (result.success) {
              await refreshUserList();
              showToast(`用户 [${username}] 已恢复访问权限`);
          } else {
              showToast(`错误: ${result.message}`, 'error');
          }
      } catch (e: any) {
           showToast(`错误: ${getErrorMessage(e)}`, 'error');
      }
  };

  const confirmAction = (message: string, action: () => void) => {
      setShowConfirmModal({ show: true, message, action });
  };

  const toggleSuspend = async (u: User) => { await userRepo.toggleUserSuspension(u.id, !u.isSuspended); refreshUserList(); };

  // 加载所有项目
  const loadAllProjects = async () => {
      setLoadingProjects(true);
      try {
          const projects = await projectRepo.listAllProjects();
          setAllProjects(projects);
      } catch (e) {
          showToast("加载项目失败", 'error');
      } finally {
          setLoadingProjects(false);
      }
  };

  // 复制项目到用户
  const executeCopyProjects = async () => {
      if (!copyTargetUserId || selectedProjects.size === 0) {
          showToast("请选择目标用户和项目", 'error');
          return;
      }

      showToast(`正在复制 ${selectedProjects.size} 个项目...`, 'info');
      try {
          const result = await projectRepo.batchCopyProjects(Array.from(selectedProjects), copyTargetUserId);
          if (result.success) {
              showToast(`成功复制 ${result.copiedCount} 个项目`);
              setSelectedProjects(new Set());
              setShowCopyModal(false);
              loadAllProjects();
          } else {
              showToast(`复制失败: ${result.errors.join(', ')}`, 'error');
          }
      } catch (e: any) {
          showToast(`复制失败: ${getErrorMessage(e)}`, 'error');
      }
  };

  // 切换项目选择
  const toggleProjectSelection = (projectId: string) => {
      const newSelection = new Set(selectedProjects);
      if (newSelection.has(projectId)) {
          newSelection.delete(projectId);
      } else {
          newSelection.add(projectId);
      }
      setSelectedProjects(newSelection);
  };

  // 全选/取消全选
  const toggleSelectAll = () => {
      if (selectedProjects.size === filteredProjects.length) {
          setSelectedProjects(new Set());
      } else {
          setSelectedProjects(new Set(filteredProjects.map(p => p.id)));
      }
  };

  // Filtered Users
  const displayUsers = users.filter(u => viewMode === 'active' ? !u.isDeleted : u.isDeleted);

  // Filtered Projects
  const filteredProjects = allProjects.filter(p =>
      p.name.toLowerCase().includes(searchQuery.toLowerCase()) ||
      p.username.toLowerCase().includes(searchQuery.toLowerCase())
  );

  return (
    <div className="min-h-screen h-screen bg-gradient-to-br from-gray-50 via-gray-50 to-blue-50/30 dark:from-black dark:via-zinc-950 dark:to-blue-950/10 text-gray-900 dark:text-white font-sans overflow-hidden flex flex-col relative">
      {/* Refined background with subtle patterns */}
      <div className="absolute inset-0 bg-[radial-gradient(circle_at_30%_20%,rgba(59,130,246,0.03),transparent_50%)] dark:bg-[radial-gradient(circle_at_30%_20%,rgba(59,130,246,0.05),transparent_50%)] pointer-events-none"></div>
      <div className="absolute inset-0 bg-[radial-gradient(circle_at_70%_80%,rgba(99,102,241,0.02),transparent_50%)] dark:bg-[radial-gradient(circle_at_70%_80%,rgba(99,102,241,0.04),transparent_50%)] pointer-events-none"></div>

      {toast.show && <Toast message={toast.message} type={toast.type} onClose={() => setToast({...toast, show: false})} />}

      {/* Confirm Modal */}
      {showConfirmModal && (
          <div className="fixed inset-0 bg-black/40 dark:bg-black/70 z-[9999] flex items-center justify-center p-4 backdrop-blur-xl animate-fade-in">
              <div className="bg-white dark:bg-zinc-900 backdrop-blur-3xl border border-gray-200 dark:border-zinc-800 p-8 max-w-md w-full rounded-[24px] relative shadow-2xl">
                  <div className="flex items-center gap-4 mb-6">
                      <div className="w-14 h-14 rounded-[18px] bg-gradient-to-br from-amber-500 to-orange-600 flex items-center justify-center shadow-lg shadow-amber-500/20 dark:shadow-amber-500/10">
                          <AlertTriangle size={26} className="text-white" strokeWidth={2.5} />
                      </div>
                      <h3 className="font-semibold text-xl text-gray-900 dark:text-white">确认操作</h3>
                  </div>
                  <p className="text-gray-600 dark:text-gray-400 text-[15px] mb-8 leading-relaxed">{showConfirmModal.message}</p>
                  <div className="flex gap-3">
                      <button onClick={() => setShowConfirmModal(null)} className="flex-1 py-3.5 rounded-[16px] bg-gray-100 dark:bg-zinc-800 text-gray-700 dark:text-gray-300 hover:bg-gray-200 dark:hover:bg-zinc-700 transition-all text-[15px] font-semibold border border-gray-200 dark:border-zinc-700">取消</button>
                      <button onClick={showConfirmModal.action} className="flex-1 py-3.5 rounded-[16px] bg-gradient-to-r from-blue-500 to-indigo-600 hover:from-blue-600 hover:to-indigo-700 text-white transition-all text-[15px] font-semibold shadow-lg shadow-blue-500/20 dark:shadow-blue-500/10">确认</button>
                  </div>
              </div>
          </div>
      )}

      {/* Main Content Container */}
      <div className="flex-1 flex flex-col px-8 py-6 relative z-10 overflow-hidden max-w-[1400px] mx-auto w-full">
        {/* Header */}
        <div className="flex justify-between items-center mb-8">
            <div>
                <h1 className="text-5xl font-semibold text-gray-900 dark:text-white tracking-tight mb-2">控制台</h1>
                <div className="flex items-center gap-3">
                    <p className="text-[17px] text-gray-500 dark:text-gray-400">系统监控与管理</p>
                    <div className={`px-3 py-1 rounded-[10px] text-xs font-semibold border ${
                        sysConfig.activeModel === 'claude'
                            ? 'bg-purple-50 dark:bg-purple-500/10 text-purple-600 dark:text-purple-400 border-purple-200 dark:border-purple-500/20'
                            : 'bg-blue-50 dark:bg-blue-500/10 text-blue-600 dark:text-blue-400 border-blue-200 dark:border-blue-500/20'
                    }`}>
                        {sysConfig.activeModel === 'claude' ? '🤖 Claude' : '✨ Gemini'}
                    </div>
                </div>
            </div>
            <div className="flex gap-3">
                <button onClick={() => setShowConfigModal(true)} className="px-5 py-2.5 bg-white dark:bg-zinc-900 hover:bg-gray-50 dark:hover:bg-zinc-800 border border-gray-200 dark:border-zinc-800 text-gray-700 dark:text-gray-300 hover:text-gray-900 dark:hover:text-white rounded-[14px] text-[15px] font-semibold flex items-center gap-2 transition-all shadow-sm">
                    <Settings size={18} strokeWidth={2.5} /> 配置
                </button>
                <button onClick={onEnterWorkstation} className="px-5 py-2.5 bg-gradient-to-r from-blue-500 to-indigo-600 hover:from-blue-600 hover:to-indigo-700 text-white rounded-[14px] text-[15px] font-semibold flex items-center gap-2 transition-all shadow-lg shadow-blue-500/20 dark:shadow-blue-500/10">
                    <Layout size={18} strokeWidth={2.5} /> 工作台
                </button>
                <button onClick={onLogout} className="px-5 py-2.5 bg-white dark:bg-zinc-900 hover:bg-gray-50 dark:hover:bg-zinc-800 border border-gray-200 dark:border-zinc-800 text-gray-500 dark:text-gray-400 hover:text-gray-700 dark:hover:text-gray-300 rounded-[14px] text-[15px] font-semibold transition-all flex items-center gap-2 shadow-sm">
                    <LogOut size={18} strokeWidth={2.5} /> 退出
                </button>
            </div>
        </div>

        {/* Metrics Grid */}
        <div className="grid grid-cols-1 md:grid-cols-4 gap-5 mb-8">
            <StatCard title="总用户数" value={users.length} subValue={`今日活跃 ${activeUsersToday} 人`} icon={Users} color="text-gray-900 dark:text-white" gradient="from-blue-500 to-indigo-600" />
            <StatCard title="运行时长" value={formatDuration(totalOnlineTime)} subValue="系统累计在线" icon={Clock} color="text-gray-900 dark:text-white" gradient="from-violet-500 to-purple-600" />
            <StatCard title="交互次数" value={totalInteractions.toLocaleString()} subValue="AI 调用统计" icon={CloudLightning} color="text-gray-900 dark:text-white" gradient="from-amber-500 to-orange-600" />

            {/* Quick Create Card */}
            <div className="bg-white dark:bg-zinc-900 backdrop-blur-2xl border border-gray-200/80 dark:border-zinc-800/80 rounded-[24px] p-8 flex flex-col justify-between group hover:border-gray-300 dark:hover:border-zinc-700 transition-all duration-500 shadow-sm hover:shadow-xl hover:shadow-gray-200/50 dark:hover:shadow-black/20">
                 <div className="text-gray-400 dark:text-gray-500 text-[11px] font-semibold uppercase tracking-[0.1em] mb-5">快速创建</div>
                 <div className="flex gap-2 mb-3">
                     <input value={newUser.username} onChange={e => setNewUser({...newUser, username: e.target.value})} placeholder="用户名" className="w-1/2 bg-gray-50 dark:bg-zinc-800 border border-gray-200 dark:border-zinc-700 rounded-[14px] px-4 py-3 text-[15px] text-gray-900 dark:text-white outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20 transition-all placeholder:text-gray-400 dark:placeholder:text-gray-500" />
                     <input value={newUser.password} onChange={e => setNewUser({...newUser, password: e.target.value})} placeholder="密码" className="w-1/2 bg-gray-50 dark:bg-zinc-800 border border-gray-200 dark:border-zinc-700 rounded-[14px] px-4 py-3 text-[15px] text-gray-900 dark:text-white outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20 transition-all placeholder:text-gray-400 dark:placeholder:text-gray-500" />
                 </div>
                 <div className="flex gap-2">
                     <button onClick={generateRandomPassword} className="p-3 bg-gray-50 dark:bg-zinc-800 hover:bg-gray-100 dark:hover:bg-zinc-700 border border-gray-200 dark:border-zinc-700 text-gray-600 dark:text-gray-400 hover:text-gray-900 dark:hover:text-white rounded-[14px] transition-all" title="生成随机密码"><Dice5 size={18} strokeWidth={2.5} /></button>
                     <button onClick={generateAccount} disabled={isCreating} className="flex-1 bg-gradient-to-r from-blue-500 to-indigo-600 hover:from-blue-600 hover:to-indigo-700 text-white rounded-[14px] text-[15px] font-semibold flex items-center justify-center gap-2 transition-all disabled:opacity-50 shadow-lg shadow-blue-500/20 dark:shadow-blue-500/10">
                         {isCreating ? <Loader2 size={16} className="animate-spin" strokeWidth={2.5} /> : '创建'}
                     </button>
                 </div>
            </div>
        </div>

        {/* User Management Section */}
        <div className="flex-1 flex flex-col min-h-0 overflow-hidden">
            <div className="flex justify-between items-center mb-6">
                <div className="flex gap-8">
                    <button onClick={() => setViewMode('active')} className={`text-[15px] font-semibold flex items-center gap-2 pb-3 border-b-2 transition-all ${viewMode === 'active' ? 'text-blue-600 dark:text-blue-400 border-blue-600 dark:border-blue-400' : 'text-gray-400 dark:text-gray-500 border-transparent hover:text-gray-600 dark:hover:text-gray-400'}`}>
                        <Activity size={18} strokeWidth={2.5} /> 活跃用户
                    </button>
                    <button onClick={() => setViewMode('projects')} className={`text-[15px] font-semibold flex items-center gap-2 pb-3 border-b-2 transition-all ${viewMode === 'projects' ? 'text-blue-600 dark:text-blue-400 border-blue-600 dark:border-blue-400' : 'text-gray-400 dark:text-gray-500 border-transparent hover:text-gray-600 dark:hover:text-gray-400'}`}>
                        <Folder size={18} strokeWidth={2.5} /> 项目管理
                    </button>
                    <button onClick={() => setViewMode('graveyard')} className={`text-[15px] font-semibold flex items-center gap-2 pb-3 border-b-2 transition-all ${viewMode === 'graveyard' ? 'text-blue-600 dark:text-blue-400 border-blue-600 dark:border-blue-400' : 'text-gray-400 dark:text-gray-500 border-transparent hover:text-gray-600 dark:hover:text-gray-400'}`}>
                        <Skull size={18} strokeWidth={2.5} /> 数据墓地
                    </button>
                    <button onClick={() => setViewMode('api')} className={`text-[15px] font-semibold flex items-center gap-2 pb-3 border-b-2 transition-all ${viewMode === 'api' ? 'text-blue-600 dark:text-blue-400 border-blue-600 dark:border-blue-400' : 'text-gray-400 dark:text-gray-500 border-transparent hover:text-gray-600 dark:hover:text-gray-400'}`}>
                        <ShieldCheck size={18} strokeWidth={2.5} /> API 监控
                    </button>
                </div>
            </div>

            {viewMode === 'api' ? (
                <div className="bg-white dark:bg-zinc-900 backdrop-blur-2xl border border-gray-200/80 dark:border-zinc-800/80 rounded-[24px] flex-1 overflow-hidden shadow-sm">
                    <div className="h-full overflow-y-auto p-8">
                        <ApiMonitor />
                    </div>
                </div>
            ) : viewMode === 'projects' ? (
                <div className="bg-white dark:bg-zinc-900 backdrop-blur-2xl border border-gray-200/80 dark:border-zinc-800/80 rounded-[24px] flex-1 flex flex-col shadow-sm overflow-hidden">
                    {/* 工具栏 */}
                    <div className="px-8 py-5 border-b border-gray-200 dark:border-zinc-800 flex items-center justify-between flex-shrink-0">
                        <div className="flex items-center gap-4">
                            <div className="relative">
                                <Search size={18} className="absolute left-4 top-1/2 -translate-y-1/2 text-gray-400" strokeWidth={2.5} />
                                <input
                                    type="text"
                                    value={searchQuery}
                                    onChange={e => setSearchQuery(e.target.value)}
                                    placeholder="搜索项目或用户..."
                                    className="pl-11 pr-4 py-2.5 bg-gray-50 dark:bg-zinc-800 border border-gray-200 dark:border-zinc-700 rounded-[14px] text-[15px] text-gray-900 dark:text-white outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20 transition-all placeholder:text-gray-400 dark:placeholder:text-gray-500 w-80"
                                />
                            </div>
                            {selectedProjects.size > 0 && (
                                <div className="flex items-center gap-2">
                                    <span className="text-sm text-gray-500 dark:text-gray-400">已选择 {selectedProjects.size} 个项目</span>
                                    <button
                                        onClick={() => setShowCopyModal(true)}
                                        className="px-4 py-2 bg-gradient-to-r from-blue-500 to-indigo-600 hover:from-blue-600 hover:to-indigo-700 text-white rounded-[12px] text-sm font-semibold flex items-center gap-2 transition-all shadow-lg shadow-blue-500/20"
                                    >
                                        <Copy size={16} strokeWidth={2.5} /> 复制到用户
                                    </button>
                                </div>
                            )}
                        </div>
                        <button
                            onClick={loadAllProjects}
                            className="p-2.5 hover:bg-gray-100 dark:hover:bg-zinc-800 text-gray-500 dark:text-gray-400 hover:text-gray-900 dark:hover:text-white rounded-[12px] transition-all"
                        >
                            <RefreshCcw size={18} strokeWidth={2.5} />
                        </button>
                    </div>

                    {/* 项目列表 - 使用独立滚动容器，移除 min-h-0 让它自动填充剩余空间 */}
                    <div className="flex-1 overflow-y-auto">
                        <div className="min-w-full inline-block align-middle">
                            <table className="w-full text-left">
                                <thead className="bg-gray-50/80 dark:bg-zinc-800/50 text-gray-500 dark:text-gray-400 text-xs sticky top-0 backdrop-blur-xl z-10 border-b border-gray-200 dark:border-zinc-800">
                                    <tr>
                                        <th className="px-8 py-4 font-semibold uppercase tracking-wider">
                                            <input
                                                type="checkbox"
                                                checked={selectedProjects.size === filteredProjects.length && filteredProjects.length > 0}
                                                onChange={toggleSelectAll}
                                                className="w-4 h-4 rounded border-gray-300 dark:border-zinc-600 text-blue-600 focus:ring-2 focus:ring-blue-500/20"
                                            />
                                        </th>
                                        <th className="px-8 py-4 font-semibold uppercase tracking-wider">项目名称</th>
                                        <th className="px-8 py-4 font-semibold uppercase tracking-wider">所属用户</th>
                                        <th className="px-8 py-4 font-semibold uppercase tracking-wider">人设</th>
                                        <th className="px-8 py-4 font-semibold uppercase tracking-wider">更新时间</th>
                                        <th className="px-8 py-4 text-right font-semibold uppercase tracking-wider">操作</th>
                                    </tr>
                                </thead>
                                <tbody className="divide-y divide-gray-100 dark:divide-zinc-800/50">
                                    {loadingProjects ? (
                                        <tr><td colSpan={6} className="text-center py-20 text-gray-500 dark:text-gray-400"><Loader2 size={28} className="animate-spin mx-auto mb-3" strokeWidth={2.5} />加载中...</td></tr>
                                    ) : filteredProjects.length === 0 ? (
                                        <tr><td colSpan={6} className="text-center py-20 text-gray-400 dark:text-gray-500">暂无项目</td></tr>
                                    ) : (
                                        filteredProjects.map(project => (
                                            <tr key={project.id} className="hover:bg-gray-50/50 dark:hover:bg-zinc-800/30 transition-colors group">
                                                <td className="px-8 py-5">
                                                    <input
                                                        type="checkbox"
                                                        checked={selectedProjects.has(project.id)}
                                                        onChange={() => toggleProjectSelection(project.id)}
                                                        className="w-4 h-4 rounded border-gray-300 dark:border-zinc-600 text-blue-600 focus:ring-2 focus:ring-blue-500/20"
                                                    />
                                                </td>
                                                <td className="px-8 py-5">
                                                    <div className="font-semibold text-[15px] text-gray-900 dark:text-white">{project.name}</div>
                                                    <div className="text-xs text-gray-400 dark:text-gray-500 font-mono mt-0.5">{project.id.substring(0, 8)}...</div>
                                                </td>
                                                <td className="px-8 py-5">
                                                    <div className="flex items-center gap-2">
                                                        <div className="w-8 h-8 rounded-[10px] bg-gray-100 dark:bg-zinc-800 flex items-center justify-center text-gray-600 dark:text-gray-400 border border-gray-200 dark:border-zinc-700">
                                                            <UserIcon size={14} strokeWidth={2.5} />
                                                        </div>
                                                        <span className="text-[15px] text-gray-700 dark:text-gray-300">{project.username}</span>
                                                    </div>
                                                </td>
                                                <td className="px-8 py-5">
                                                    {project.persona ? (
                                                        <span className="inline-flex items-center gap-2 px-3 py-1.5 rounded-[12px] text-xs font-semibold bg-purple-50 dark:bg-purple-500/10 text-purple-600 dark:text-purple-400 border border-purple-200 dark:border-purple-500/20">
                                                            <Sparkles size={14} strokeWidth={2.5} /> 已配置
                                                        </span>
                                                    ) : (
                                                        <span className="text-xs text-gray-400 dark:text-gray-500">未配置</span>
                                                    )}
                                                </td>
                                                <td className="px-8 py-5">
                                                    <div className="text-[15px] text-gray-600 dark:text-gray-400">
                                                        {new Date(project.updatedAt).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric' })}
                                                    </div>
                                                </td>
                                                <td className="px-8 py-5 text-right">
                                                    <div className="flex justify-end gap-2 opacity-60 group-hover:opacity-100 transition-opacity">
                                                        <button
                                                            onClick={() => {
                                                                setSelectedProjects(new Set([project.id]));
                                                                setShowCopyModal(true);
                                                            }}
                                                            className="p-2.5 hover:bg-blue-50 dark:hover:bg-blue-500/10 text-gray-500 dark:text-gray-400 hover:text-blue-600 dark:hover:text-blue-400 rounded-[12px] transition-all border border-transparent hover:border-blue-200 dark:hover:border-blue-500/20"
                                                            title="复制项目"
                                                        >
                                                            <Copy size={18} strokeWidth={2.5} />
                                                        </button>
                                                    </div>
                                                </td>
                                            </tr>
                                        ))
                                    )}
                                </tbody>
                            </table>
                        </div>
                    </div>
                </div>
            ) : (
                <div className="bg-white dark:bg-zinc-900 backdrop-blur-2xl border border-gray-200/80 dark:border-zinc-800/80 rounded-[24px] flex-1 flex flex-col overflow-hidden shadow-sm">
                    <div className="flex-1 overflow-y-auto">
                        <table className="w-full text-left">
                            <thead className="bg-gray-50/80 dark:bg-zinc-800/50 text-gray-500 dark:text-gray-400 text-xs sticky top-0 backdrop-blur-xl z-10 border-b border-gray-200 dark:border-zinc-800">
                                <tr>
                                    <th className="px-8 py-4 font-semibold uppercase tracking-wider">用户</th>
                                    <th className="px-8 py-4 font-semibold uppercase tracking-wider">密钥</th>
                                    <th className="px-8 py-4 font-semibold uppercase tracking-wider">状态</th>
                                    <th className="px-8 py-4 font-semibold uppercase tracking-wider">最后活动</th>
                                    <th className="px-8 py-4 text-right font-semibold uppercase tracking-wider">操作</th>
                                </tr>
                            </thead>
                            <tbody className="divide-y divide-gray-100 dark:divide-zinc-800/50">
                                {loadingUsers ? (
                                    <tr><td colSpan={5} className="text-center py-20 text-gray-500 dark:text-gray-400"><Loader2 size={28} className="animate-spin mx-auto mb-3" strokeWidth={2.5} />加载中...</td></tr>
                                ) : displayUsers.length === 0 ? (
                                    <tr><td colSpan={5} className="text-center py-20 text-gray-400 dark:text-gray-500">暂无数据</td></tr>
                                ) : (
                                    displayUsers.map(u => (
                                        <tr key={u.id} className="hover:bg-gray-50/50 dark:hover:bg-zinc-800/30 transition-colors group">
                                            <td className="px-8 py-5">
                                                <div className="flex items-center gap-4">
                                                    <div className={`w-10 h-10 rounded-[14px] flex items-center justify-center ${u.role === UserRole.ADMIN ? 'bg-gradient-to-br from-amber-500 to-orange-600 text-white shadow-lg shadow-amber-500/20 dark:shadow-amber-500/10' : 'bg-gray-100 dark:bg-zinc-800 text-gray-600 dark:text-gray-400 border border-gray-200 dark:border-zinc-700'}`}>
                                                        {u.role === UserRole.ADMIN ? <ShieldCheck size={18} strokeWidth={2.5} /> : <UserIcon size={18} strokeWidth={2.5} />}
                                                    </div>
                                                    <div>
                                                        <div className="font-semibold text-[15px] text-gray-900 dark:text-white">{u.username}</div>
                                                        <div className="text-xs text-gray-400 dark:text-gray-500 font-mono mt-0.5">{u.id.substring(0,8)}...</div>
                                                    </div>
                                                </div>
                                            </td>
                                            <td className="px-8 py-5">
                                                <div className="flex items-center gap-2 group/key">
                                                    <code className="bg-gray-50 dark:bg-zinc-800 px-3 py-2 rounded-[12px] text-xs font-mono text-gray-600 dark:text-gray-400 group-hover:text-gray-900 dark:group-hover:text-white transition-colors border border-gray-200 dark:border-zinc-700">{u.inviteCode}</code>
                                                    <button onClick={() => { navigator.clipboard.writeText(`账号:${u.username}\n密码:${u.inviteCode}`); showToast("已复制"); }} className="opacity-0 group-hover/key:opacity-100 text-gray-400 hover:text-gray-900 dark:hover:text-white transition-opacity"><Copy size={16} strokeWidth={2.5} /></button>
                                                </div>
                                            </td>
                                            <td className="px-8 py-5">
                                                <div className="flex items-center gap-2">
                                                    {u.isSuspended ? (
                                                        <span className="inline-flex items-center gap-2 px-3 py-1.5 rounded-[12px] text-xs font-semibold bg-amber-50 dark:bg-amber-500/10 text-amber-600 dark:text-amber-500 border border-amber-200 dark:border-amber-500/20"><PauseCircle size={14} strokeWidth={2.5} /> 已停用</span>
                                                    ) : (
                                                        <span className="inline-flex items-center gap-2 px-3 py-1.5 rounded-[12px] text-xs font-semibold bg-emerald-50 dark:bg-emerald-500/10 text-emerald-600 dark:text-emerald-500 border border-emerald-200 dark:border-emerald-500/20"><Activity size={14} strokeWidth={2.5} /> 运行中</span>
                                                    )}
                                                    {u.totalOnlineSeconds > 3600 && <span className="text-xs text-gray-500 dark:text-gray-400">{formatDuration(u.totalOnlineSeconds)}</span>}
                                                </div>
                                            </td>
                                            <td className="px-8 py-5">
                                                <div className="text-[15px] text-gray-600 dark:text-gray-400">
                                                    {u.lastLoginAt ? new Date(u.lastLoginAt).toLocaleString('zh-CN', {month:'numeric', day:'numeric', hour:'numeric', minute:'numeric'}) : '从未登录'}
                                                </div>
                                                {u.location && <div className="text-xs text-gray-400 dark:text-gray-500 flex items-center gap-1 mt-1"><MapPin size={12} strokeWidth={2.5} /> {u.location}</div>}
                                            </td>
                                            <td className="px-8 py-5 text-right">
                                                <div className="flex justify-end gap-2 opacity-60 group-hover:opacity-100 transition-opacity">
                                                    {u.role !== UserRole.ADMIN && !u.isDeleted && (
                                                        <>
                                                            <button onClick={() => onImpersonate(u)} className="p-2.5 hover:bg-gray-100 dark:hover:bg-zinc-800 text-gray-500 dark:text-gray-400 hover:text-gray-900 dark:hover:text-white rounded-[12px] transition-all border border-transparent hover:border-gray-200 dark:hover:border-zinc-700" title="接管"><Ghost size={18} strokeWidth={2.5} /></button>
                                                            <button onClick={() => toggleSuspend(u)} className={`p-2.5 rounded-[12px] transition-all border border-transparent ${u.isSuspended ? 'hover:bg-emerald-50 dark:hover:bg-emerald-500/10 text-gray-500 dark:text-gray-400 hover:text-emerald-600 dark:hover:text-emerald-500 hover:border-emerald-200 dark:hover:border-emerald-500/20' : 'hover:bg-amber-50 dark:hover:bg-amber-500/10 text-gray-500 dark:text-gray-400 hover:text-amber-600 dark:hover:text-amber-500 hover:border-amber-200 dark:hover:border-amber-500/20'}`} title={u.isSuspended ? "启用" : "停用"}>
                                                                {u.isSuspended ? <PlayCircle size={18} strokeWidth={2.5} /> : <PauseCircle size={18} strokeWidth={2.5} />}
                                                            </button>
                                                            <button onClick={() => confirmAction(`确定要删除用户 [${u.username}] 吗？`, () => executeDeleteUser(u.id, u.username))} disabled={deletingIds.has(u.id)} className="p-2.5 hover:bg-red-50 dark:hover:bg-red-500/10 text-gray-500 dark:text-gray-400 hover:text-red-600 dark:hover:text-red-500 rounded-[12px] transition-all border border-transparent hover:border-red-200 dark:hover:border-red-500/20" title="删除">
                                                                {deletingIds.has(u.id) ? <Loader2 size={18} className="animate-spin" strokeWidth={2.5} /> : <Trash2 size={18} strokeWidth={2.5} />}
                                                            </button>
                                                        </>
                                                    )}
                                                    {u.isDeleted && (
                                                        <button onClick={() => executeRestoreUser(u.id, u.username)} className="px-4 py-2 bg-emerald-50 dark:bg-emerald-500/10 text-emerald-600 dark:text-emerald-500 hover:bg-emerald-100 dark:hover:bg-emerald-500/20 rounded-[12px] text-xs font-semibold flex items-center gap-2 transition-all border border-emerald-200 dark:border-emerald-500/20" title="还原">
                                                            <RotateCcw size={14} strokeWidth={2.5} /> 还原
                                                        </button>
                                                    )}
                                                </div>
                                            </td>
                                        </tr>
                                    ))
                                )}
                            </tbody>
                        </table>
                    </div>
                </div>
            )}
        </div>
      </div>

      {/* Config Modal */}
      {showConfigModal && (
          <div className="fixed inset-0 bg-black/40 dark:bg-black/70 backdrop-blur-xl z-[100] flex items-center justify-center p-6 animate-fade-in">
              <div className="bg-white dark:bg-zinc-900 backdrop-blur-3xl border border-gray-200 dark:border-zinc-800 w-full max-w-3xl rounded-[24px] overflow-hidden relative shadow-2xl">
                  <div className="flex justify-between items-center px-8 py-6 border-b border-gray-200 dark:border-zinc-800">
                      <h2 className="text-2xl font-semibold text-gray-900 dark:text-white flex items-center gap-3">
                          <Settings size={26} strokeWidth={2.5} /> 系统配置
                      </h2>
                      <button onClick={() => setShowConfigModal(false)} className="text-gray-400 hover:text-gray-900 dark:hover:text-white transition-colors"><X size={26} strokeWidth={2.5} /></button>
                  </div>

                  <div className="p-8 space-y-8 overflow-y-auto max-h-[70vh] custom-scrollbar">
                      {/* AI Model Selection */}
                      <div className="space-y-5">
                          <h3 className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-[0.1em] mb-4 flex items-center gap-2">
                              <Sparkles size={16} strokeWidth={2.5} /> AI 模型选择
                          </h3>
                          <div className="bg-gray-50 dark:bg-zinc-800/50 p-6 rounded-[18px] border border-gray-200 dark:border-zinc-700">
                              <label className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider block mb-3">当前使用模型</label>
                              <div className="grid grid-cols-2 gap-3">
                                  <button
                                      onClick={() => setSysConfig(prev => ({ ...prev, activeModel: 'gemini' }))}
                                      className={`px-4 py-3 rounded-[14px] text-[15px] font-semibold transition-all border-2 ${
                                          sysConfig.activeModel === 'gemini'
                                              ? 'bg-blue-500 text-white border-blue-500 shadow-lg shadow-blue-500/20'
                                              : 'bg-white dark:bg-zinc-900 text-gray-700 dark:text-gray-300 border-gray-200 dark:border-zinc-700 hover:border-blue-300 dark:hover:border-blue-700'
                                      }`}
                                  >
                                      Gemini
                                  </button>
                                  <button
                                      onClick={() => setSysConfig(prev => ({ ...prev, activeModel: 'claude' }))}
                                      className={`px-4 py-3 rounded-[14px] text-[15px] font-semibold transition-all border-2 ${
                                          sysConfig.activeModel === 'claude'
                                              ? 'bg-purple-500 text-white border-purple-500 shadow-lg shadow-purple-500/20'
                                              : 'bg-white dark:bg-zinc-900 text-gray-700 dark:text-gray-300 border-gray-200 dark:border-zinc-700 hover:border-purple-300 dark:hover:border-purple-700'
                                      }`}
                                  >
                                      Claude
                                  </button>
                              </div>
                          </div>
                      </div>

                      {/* Gemini Section */}
                      {sysConfig.activeModel === 'gemini' && (
                          <div className="space-y-5">
                              <h3 className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-[0.1em] mb-4 flex items-center gap-2">
                                  <Sparkles size={16} strokeWidth={2.5} /> Gemini 配置
                              </h3>
                              <div className="bg-gray-50 dark:bg-zinc-800/50 p-6 rounded-[18px] border border-gray-200 dark:border-zinc-700 space-y-5">
                                  <div>
                                      <div className="flex justify-between items-center mb-3">
                                          <label className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider">连接状态</label>
                                          {sysStatus.success === true && <span className="text-xs px-3 py-1.5 rounded-[10px] bg-emerald-50 dark:bg-emerald-500/10 text-emerald-600 dark:text-emerald-500 font-semibold border border-emerald-200 dark:border-emerald-500/20">已连接</span>}
                                          {sysStatus.success === false && <span className="text-xs px-3 py-1.5 rounded-[10px] bg-red-50 dark:bg-red-500/10 text-red-600 dark:text-red-500 font-semibold border border-red-200 dark:border-red-500/20">连接失败</span>}
                                      </div>
                                      {sysStatus.message && (
                                        <div className={`text-xs px-4 py-3 rounded-[14px] leading-relaxed font-mono ${sysStatus.success === false ? 'bg-red-50 dark:bg-red-500/5 text-red-600 dark:text-red-400 border border-red-200 dark:border-red-500/10' : 'bg-gray-100 dark:bg-zinc-800 text-gray-600 dark:text-gray-400 border border-gray-200 dark:border-zinc-700'}`}>
                                            {sysStatus.message}
                                        </div>
                                      )}
                                  </div>

                                  <div className="space-y-5">
                                      <div>
                                          <label className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider block mb-2">API Key</label>
                                          <input type="password" value={sysConfig.gemini.apiKey} onChange={e => updateConfig('gemini', 'apiKey', e.target.value)} className="w-full bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-700 rounded-[14px] px-4 py-3 text-[15px] text-gray-900 dark:text-white outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20 font-mono transition-all placeholder:text-gray-400 dark:placeholder:text-gray-500" placeholder="sk-..." />
                                      </div>
                                      <div className="grid grid-cols-2 gap-5">
                                          <div>
                                              <label className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider block mb-2">Base URL</label>
                                              <input type="text" value={sysConfig.gemini.baseUrl} onChange={e => updateConfig('gemini', 'baseUrl', e.target.value)} className="w-full bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-700 rounded-[14px] px-4 py-3 text-[15px] text-gray-900 dark:text-white outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20 font-mono transition-all placeholder:text-gray-400 dark:placeholder:text-gray-500" placeholder="https://..." />
                                          </div>
                                          <div>
                                              <label className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider block mb-2">Model</label>
                                              <select value={sysConfig.gemini.model} onChange={e => updateConfig('gemini', 'model', e.target.value)} className="w-full bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-700 rounded-[14px] px-4 py-3 text-[15px] text-gray-900 dark:text-white outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20 transition-all cursor-pointer">
                                                  <option value="gemini-3.1-pro">Gemini 3.1 Pro</option>
                                                  <option value="gemini-3-pro-preview">Gemini 3 Pro Preview</option>
                                                  <option value="gemini-2.0-flash-exp">Gemini 2.0 Flash (实验版)</option>
                                                  <option value="gemini-2.0-flash">Gemini 2.0 Flash</option>
                                                  <option value="gemini-1.5-pro">Gemini 1.5 Pro</option>
                                                  <option value="gemini-1.5-flash">Gemini 1.5 Flash</option>
                                                  <option value="gemini-3-flash-preview">Gemini 3 Flash Preview</option>
                                              </select>
                                          </div>
                                      </div>
                                  </div>

                                  <div className="flex justify-end pt-2">
                                      <button onClick={checkAI} className="text-[15px] flex items-center gap-2 px-5 py-2.5 bg-gray-100 dark:bg-zinc-800 hover:bg-gray-200 dark:hover:bg-zinc-700 rounded-[14px] text-gray-900 dark:text-white transition-all font-semibold border border-gray-200 dark:border-zinc-700">
                                          {sysStatus.loading ? <Loader2 size={16} className="animate-spin" strokeWidth={2.5} /> : <RefreshCcw size={16} strokeWidth={2.5} />} 测试连接
                                      </button>
                                  </div>
                              </div>
                          </div>
                      )}

                      {/* Claude Section */}
                      {sysConfig.activeModel === 'claude' && (
                          <div className="space-y-5">
                              <h3 className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-[0.1em] mb-4 flex items-center gap-2">
                                  <Sparkles size={16} strokeWidth={2.5} /> Claude 配置
                              </h3>
                              <div className="bg-gray-50 dark:bg-zinc-800/50 p-6 rounded-[18px] border border-gray-200 dark:border-zinc-700 space-y-5">
                                  <div>
                                      <div className="flex justify-between items-center mb-3">
                                          <label className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider">连接状态</label>
                                          {sysStatus.success === true && <span className="text-xs px-3 py-1.5 rounded-[10px] bg-emerald-50 dark:bg-emerald-500/10 text-emerald-600 dark:text-emerald-500 font-semibold border border-emerald-200 dark:border-emerald-500/20">已连接</span>}
                                          {sysStatus.success === false && <span className="text-xs px-3 py-1.5 rounded-[10px] bg-red-50 dark:bg-red-500/10 text-red-600 dark:text-red-500 font-semibold border border-red-200 dark:border-red-500/20">连接失败</span>}
                                      </div>
                                      {sysStatus.message && (
                                        <div className={`text-xs px-4 py-3 rounded-[14px] leading-relaxed font-mono ${sysStatus.success === false ? 'bg-red-50 dark:bg-red-500/5 text-red-600 dark:text-red-400 border border-red-200 dark:border-red-500/10' : 'bg-gray-100 dark:bg-zinc-800 text-gray-600 dark:text-gray-400 border border-gray-200 dark:border-zinc-700'}`}>
                                            {sysStatus.message}
                                        </div>
                                      )}
                                  </div>

                                  <div className="space-y-5">
                                      <div>
                                          <label className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider block mb-2">API Key</label>
                                          <input type="password" value={sysConfig.claude?.apiKey || ''} onChange={e => updateConfig('claude', 'apiKey', e.target.value)} className="w-full bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-700 rounded-[14px] px-4 py-3 text-[15px] text-gray-900 dark:text-white outline-none focus:border-purple-500 focus:ring-2 focus:ring-purple-500/20 font-mono transition-all placeholder:text-gray-400 dark:placeholder:text-gray-500" placeholder="sk-ant-..." />
                                      </div>
                                      <div className="grid grid-cols-2 gap-5">
                                          <div>
                                              <label className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider block mb-2">Base URL</label>
                                          <div>
                                              <label className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider block mb-2">Model</label>
                                              <select value={sysConfig.claude?.model || ''} onChange={e => updateConfig('claude', 'model', e.target.value)} className="w-full bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-700 rounded-[14px] px-4 py-3 text-[15px] text-gray-900 dark:text-white outline-none focus:border-purple-500 focus:ring-2 focus:ring-purple-500/20 transition-all cursor-pointer">
                                                  <option value="claude-sonnet-4-6">Claude Sonnet 4.6 (推荐)</option>
                                                  <option value="claude-opus-4-6">Claude Opus 4.6 (最强)</option>
                                                  <option value="claude-sonnet-4-20250514">Claude Sonnet 4</option>
                                                  <option value="claude-opus-4-20250514">Claude Opus 4</option>
                                                  <option value="claude-3-5-sonnet-20250219">Claude 3.5 Sonnet (最新)</option>
                                                  <option value="claude-3-5-sonnet-20241022">Claude 3.5 Sonnet</option>
                                                  <option value="claude-3-opus-20240229">Claude 3 Opus</option>
                                                  <option value="claude-3-sonnet-20240229">Claude 3 Sonnet</option>
                                                  <option value="claude-3-haiku-20240307">Claude 3 Haiku (最快)</option>
                                              </select>
                                          </div>
                                          </div>
                                          <div>
                                              <label className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider block mb-2">Model</label>
                                              <input type="text" value={sysConfig.claude?.model || ''} onChange={e => updateConfig('claude', 'model', e.target.value)} className="w-full bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-700 rounded-[14px] px-4 py-3 text-[15px] text-gray-900 dark:text-white outline-none focus:border-purple-500 focus:ring-2 focus:ring-purple-500/20 font-mono transition-all" placeholder="claude-3-5-sonnet-20241022" />
                                          </div>
                                      </div>
                                  </div>

                                  <div className="flex justify-end pt-2">
                                      <button onClick={checkAI} className="text-[15px] flex items-center gap-2 px-5 py-2.5 bg-gray-100 dark:bg-zinc-800 hover:bg-gray-200 dark:hover:bg-zinc-700 rounded-[14px] text-gray-900 dark:text-white transition-all font-semibold border border-gray-200 dark:border-zinc-700">
                                          {sysStatus.loading ? <Loader2 size={16} className="animate-spin" strokeWidth={2.5} /> : <RefreshCcw size={16} strokeWidth={2.5} />} 测试连接
                                      </button>
                                  </div>
                              </div>
                          </div>
                      )}

                      {/* XHS Section */}
                      <div className="space-y-5 pt-6 border-t border-gray-200 dark:border-zinc-800">
                          <h3 className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-[0.1em] mb-4 flex items-center gap-2">
                              <Link size={16} strokeWidth={2.5} /> 内容解析配置
                          </h3>
                          <div className="bg-gray-50 dark:bg-zinc-800/50 p-6 rounded-[18px] border border-gray-200 dark:border-zinc-700 space-y-5">
                              <div>
                                  <label className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider block mb-2">服务模式</label>
                                  <select value={sysConfig.xhs.serviceMode || 'spider_xhs'} onChange={e => updateConfig('xhs', 'serviceMode', e.target.value)} className="w-full bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-700 rounded-[14px] px-4 py-3 text-[15px] text-gray-900 dark:text-white outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20 transition-all cursor-pointer">
                                      <option value="spider_xhs">Spider_XHS（推荐）</option>
                                      <option value="legacy_api">旧版第三方 API</option>
                                  </select>
                              </div>
                              {(sysConfig.xhs.serviceMode || 'spider_xhs') === 'spider_xhs' ? (
                                  <>
                                      <div>
                                          <label className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider block mb-2">Spider 服务地址</label>
                                          <input type="text" value={sysConfig.xhs.apiUrl} onChange={e => updateConfig('xhs', 'apiUrl', e.target.value)} className="w-full bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-700 rounded-[14px] px-4 py-3 text-[15px] text-gray-900 dark:text-white outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20 transition-all placeholder:text-gray-400 dark:placeholder:text-gray-500" placeholder="http://127.0.0.1:5088" />
                                          <p className="text-xs text-gray-500 dark:text-gray-400 mt-2 leading-relaxed">请先启动 Spider_XHS 网页控制台，默认地址是 <span className="font-mono">http://127.0.0.1:5088</span>。</p>
                                      </div>
                                      <div>
                                          <label className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider block mb-2">Spider 本地目录（可选）</label>
                                          <input type="text" value={sysConfig.xhs.localPath || ''} onChange={e => updateConfig('xhs', 'localPath', e.target.value)} className="w-full bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-700 rounded-[14px] px-4 py-3 text-[15px] text-gray-900 dark:text-white outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20 transition-all placeholder:text-gray-400 dark:placeholder:text-gray-500" placeholder="/Users/qian/Downloads/Spider_XHS" />
                                          <p className="text-xs text-gray-500 dark:text-gray-400 mt-2 leading-relaxed">如果自动检测不到 Spider_XHS，就把本机仓库目录填在这里。扫码登录时会优先使用这个路径。</p>
                                      </div>
                                      <div>
                                          <label className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider block mb-2">小红书 Cookie</label>
                                          <textarea value={sysConfig.xhs.cookie || ''} onChange={e => updateConfig('xhs', 'cookie', e.target.value)} rows={4} className="w-full bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-700 rounded-[14px] px-4 py-3 text-[15px] text-gray-900 dark:text-white outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20 transition-all placeholder:text-gray-400 dark:placeholder:text-gray-500 resize-y" placeholder="可留空：若 Spider_XHS 本地已保存 Cookie，会直接复用；否则请粘贴完整登录 Cookie" />
                                          <p className="text-xs text-gray-500 dark:text-gray-400 mt-2 leading-relaxed">Spider_XHS 需要带 <span className="font-mono">xsec_token</span> 的完整笔记链接；短链会先尝试自动展开。</p>
                                      </div>
                                      <div className="bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-700 rounded-[16px] p-4 space-y-3">
                                          <div className="flex items-start justify-between gap-4">
                                              <div>
                                                  <h4 className="text-[15px] font-semibold text-gray-900 dark:text-white">导入当前 Chrome 登录态 / 扫码获取 Cookie</h4>
                                                  <p className="text-xs text-gray-500 dark:text-gray-400 mt-1 leading-relaxed">会先直接解密你当前常规 Google Chrome 的真实登录 Cookie，并立刻校验“账号信息 + 推荐流笔记详情”是否可用。只有当前 Chrome 里的登录态校验失败时，才会再打开 <span className="font-mono">https://www.rednote.com/explore</span> 让你继续登录。</p>
                                              </div>
                                              <div className="flex items-center gap-2 shrink-0">
                                                  <button onClick={() => fetchXhsAuthStatus()} className="px-3 py-2 text-xs font-semibold rounded-[12px] bg-gray-100 dark:bg-zinc-800 hover:bg-gray-200 dark:hover:bg-zinc-700 text-gray-700 dark:text-gray-200 transition-colors">
                                                      刷新状态
                                                  </button>
                                                  {xhsAuth.running || ['starting', 'awaiting_scan'].includes(xhsAuth.status) ? (
                                                      <button onClick={cancelXhsQrLogin} className="px-3 py-2 text-xs font-semibold rounded-[12px] bg-red-50 hover:bg-red-100 text-red-600 border border-red-200 transition-colors">
                                                          取消扫码
                                                      </button>
                                                  ) : (
                                                      <button onClick={startXhsQrLogin} disabled={xhsAuth.loading} className="px-3 py-2 text-xs font-semibold rounded-[12px] bg-blue-600 hover:bg-blue-700 disabled:bg-blue-300 text-white transition-colors flex items-center gap-1.5">
                                                          {xhsAuth.loading ? <Loader2 size={14} className="animate-spin" strokeWidth={2.5} /> : <Link size={14} strokeWidth={2.5} />}
                                                          开始检测登录
                                                      </button>
                                                  )}
                                              </div>
                                          </div>
                                          <div className="rounded-[12px] bg-gray-50 dark:bg-zinc-800/80 border border-gray-200 dark:border-zinc-700 px-3 py-3 space-y-1.5">
                                              <div className="flex items-center gap-2 text-xs">
                                                  <span className={`inline-flex w-2 h-2 rounded-full ${
                                                      xhsAuth.status === 'success' ? 'bg-emerald-500' :
                                                      xhsAuth.status === 'error' ? 'bg-red-500' :
                                                      ['starting', 'awaiting_scan'].includes(xhsAuth.status) ? 'bg-amber-500 animate-pulse' :
                                                      'bg-gray-400'
                                                  }`} />
                                                  <span className="font-semibold text-gray-700 dark:text-gray-200">当前状态：</span>
                                                  <span className="text-gray-600 dark:text-gray-300">
                                                      {xhsAuth.status === 'success' ? '已登录' :
                                                       xhsAuth.status === 'error' ? '异常' :
                                                       xhsAuth.status === 'awaiting_scan' ? '等待扫码' :
                                                       xhsAuth.status === 'starting' ? '启动中' :
                                                       xhsAuth.status === 'cancelled' ? '已取消' :
                                                       xhsAuth.status === 'stopped' ? '已结束' : '未开始'}
                                                  </span>
                                              </div>
                                              <p className="text-xs text-gray-600 dark:text-gray-300 leading-relaxed">{xhsAuth.message}</p>
                                              {xhsAuth.cookiePreview && (
                                                  <p className="text-xs text-gray-500 dark:text-gray-400 break-all">Cookie 预览：<span className="font-mono">{xhsAuth.cookiePreview}</span></p>
                                              )}
                                              {xhsAuth.currentUrl && ['starting', 'awaiting_scan'].includes(xhsAuth.status) && (
                                                  <p className="text-xs text-gray-400 dark:text-gray-500 break-all">当前页面：{xhsAuth.currentUrl}</p>
                                              )}
                                          </div>
                                      </div>
                                  </>
                              ) : (
                                  <>
                                      <div>
                                          <label className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider block mb-2">API Key</label>
                                          <input type="password" value={sysConfig.xhs.apiKey} onChange={e => updateConfig('xhs', 'apiKey', e.target.value)} className="w-full bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-700 rounded-[14px] px-4 py-3 text-[15px] text-gray-900 dark:text-white outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20 transition-all placeholder:text-gray-400 dark:placeholder:text-gray-500" placeholder="填入你的 Key" />
                                      </div>
                                      <div>
                                          <label className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider block mb-2">API URL</label>
                                          <input type="text" value={sysConfig.xhs.apiUrl} onChange={e => updateConfig('xhs', 'apiUrl', e.target.value)} className="w-full bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-700 rounded-[14px] px-4 py-3 text-[15px] text-gray-900 dark:text-white outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20 transition-all placeholder:text-gray-400 dark:placeholder:text-gray-500" placeholder="https://..." />
                                      </div>
                                  </>
                              )}
                          </div>
                      </div>
                  </div>

                  <div className="bg-gray-50/80 dark:bg-zinc-800/50 px-8 py-6 border-t border-gray-200 dark:border-zinc-800 flex justify-end gap-3">
                      <button onClick={() => setShowConfigModal(false)} className="px-6 py-3 text-gray-600 dark:text-gray-400 hover:text-gray-900 dark:hover:text-white text-[15px] font-semibold transition-colors">取消</button>
                      <button onClick={saveConfig} className="px-8 py-3 bg-gradient-to-r from-blue-500 to-indigo-600 hover:from-blue-600 hover:to-indigo-700 text-white rounded-[14px] text-[15px] font-semibold flex items-center gap-2 transition-all shadow-lg shadow-blue-500/20 dark:shadow-blue-500/10">
                          {isSavingConfig ? <Loader2 size={18} className="animate-spin" strokeWidth={2.5} /> : <Save size={18} strokeWidth={2.5} />} 保存
                      </button>
                  </div>
              </div>
          </div>
      )}

      {/* Copy Projects Modal */}
      {showCopyModal && (
          <div className="fixed inset-0 bg-black/40 dark:bg-black/70 backdrop-blur-xl z-[100] flex items-center justify-center p-6 animate-fade-in">
              <div className="bg-white dark:bg-zinc-900 backdrop-blur-3xl border border-gray-200 dark:border-zinc-800 w-full max-w-2xl rounded-[24px] overflow-hidden relative shadow-2xl">
                  <div className="flex justify-between items-center px-8 py-6 border-b border-gray-200 dark:border-zinc-800">
                      <h2 className="text-2xl font-semibold text-gray-900 dark:text-white flex items-center gap-3">
                          <Copy size={26} strokeWidth={2.5} /> 复制项目到用户
                      </h2>
                      <button onClick={() => setShowCopyModal(false)} className="text-gray-400 hover:text-gray-900 dark:hover:text-white transition-colors"><X size={26} strokeWidth={2.5} /></button>
                  </div>

                  <div className="p-8 space-y-6">
                      <div>
                          <label className="text-sm font-semibold text-gray-700 dark:text-gray-300 block mb-3">
                              已选择 {selectedProjects.size} 个项目
                          </label>
                          <div className="bg-gray-50 dark:bg-zinc-800/50 p-4 rounded-[16px] border border-gray-200 dark:border-zinc-700 max-h-40 overflow-y-auto space-y-2">
                              {Array.from(selectedProjects).map(projectId => {
                                  const project = allProjects.find(p => p.id === projectId);
                                  return project ? (
                                      <div key={projectId} className="flex items-center justify-between text-sm text-gray-700 dark:text-gray-300">
                                          <span>{project.name}</span>
                                          <span className="text-xs text-gray-400 dark:text-gray-500">来自 {project.username}</span>
                                      </div>
                                  ) : null;
                              })}
                          </div>
                      </div>

                      <div>
                          <label className="text-sm font-semibold text-gray-700 dark:text-gray-300 block mb-3">
                              选择目标用户
                          </label>
                          <select
                              value={copyTargetUserId}
                              onChange={e => setCopyTargetUserId(e.target.value)}
                              className="w-full bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-700 rounded-[14px] px-4 py-3 text-[15px] text-gray-900 dark:text-white outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20 transition-all"
                          >
                              <option value="">请选择用户...</option>
                              {users.filter(u => !u.isDeleted && u.role !== UserRole.ADMIN).map(u => (
                                  <option key={u.id} value={u.id}>
                                      {u.username} ({u.id.substring(0, 8)}...)
                                  </option>
                              ))}
                          </select>
                      </div>

                      <div className="bg-blue-50 dark:bg-blue-500/10 border border-blue-200 dark:border-blue-500/20 rounded-[16px] p-4">
                          <p className="text-sm text-blue-700 dark:text-blue-400 leading-relaxed">
                              <strong>提示：</strong>复制后的项目将包含原项目的所有内容（人设、素材、上下文），但不包括发布历史和草稿。
                          </p>
                      </div>
                  </div>

                  <div className="bg-gray-50/80 dark:bg-zinc-800/50 px-8 py-6 border-t border-gray-200 dark:border-zinc-800 flex justify-end gap-3">
                      <button onClick={() => setShowCopyModal(false)} className="px-6 py-3 text-gray-600 dark:text-gray-400 hover:text-gray-900 dark:hover:text-white text-[15px] font-semibold transition-colors">取消</button>
                      <button
                          onClick={executeCopyProjects}
                          disabled={!copyTargetUserId}
                          className="px-8 py-3 bg-gradient-to-r from-blue-500 to-indigo-600 hover:from-blue-600 hover:to-indigo-700 text-white rounded-[14px] text-[15px] font-semibold flex items-center gap-2 transition-all shadow-lg shadow-blue-500/20 dark:shadow-blue-500/10 disabled:opacity-50 disabled:cursor-not-allowed"
                      >
                          <Copy size={18} strokeWidth={2.5} /> 开始复制
                      </button>
                  </div>
              </div>
          </div>
      )}
    </div>
  );
};

export default AdminPanel;
