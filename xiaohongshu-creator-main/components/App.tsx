
import React, { useState, useEffect, useRef } from 'react';
import { User, UserRole } from '../types';
import AdminPanel from './AdminPanel';
import Workstation from './Workstation';
import { ShieldAlert, Command, ArrowRight, Sparkles, Database, Lock, Eye, EyeOff, CheckSquare, Square, Activity, Wifi, Settings, X, Save, RotateCcw } from 'lucide-react';
import { APP_NAME, DB_INIT_SQL } from '../constants';
import { userRepo } from '../services/repository';
import { isCloudMode, supabase, saveCustomDB, resetDefaultDB } from '../services/supabase';
import { Z_INDEX, COMMON_STYLES, cn } from '../design-system';

const STORAGE_KEY_SESSION = 'rednote_user_session';
const STORAGE_KEY_REMEMBER_ME = 'rednote_remember_auth';

const App: React.FC = () => {
  const [user, setUser] = useState<User | null>(null);
  
  // Admin States
  const [isAdminWorking, setIsAdminWorking] = useState(false); 
  const [impersonatedUser, setImpersonatedUser] = useState<User | null>(null);

  const [authInput, setAuthInput] = useState({ username: '', code: '' });
  const [error, setError] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [rememberMe, setRememberMe] = useState(true);
  const [showPassword, setShowPassword] = useState(false);
  
  // Diagnosis & Config State
  const [isDiagnosing, setIsDiagnosing] = useState(false);
  const [showDbConfig, setShowDbConfig] = useState(false);
  const [customDb, setCustomDb] = useState({ url: '', key: '' });
  
  // Heartbeat Ref
  const heartbeatRef = useRef<any>(null);

  // Analytics: Record IP and start Heartbeat
  useEffect(() => {
      if (user && user.role !== UserRole.ADMIN) {
          // 1. Record Login info (Once per session load)
          fetch('https://api.ipify.org?format=json')
              .then(res => {
                  if (!res.ok) throw new Error(`HTTP ${res.status}`);
                  return res.json();
              })
              .then(data => {
                  if (data?.ip) {
                      userRepo.recordLogin(user.id, data.ip, 'Unknown');
                  }
              })
              .catch((err) => {
                  console.warn('Failed to record IP address:', err.message);
                  // 即使IP记录失败，也不影响用户使用
              });

          // 2. Start Heartbeat (Every 60s)
          heartbeatRef.current = setInterval(() => {
              userRepo.updateHeartbeat(user.id, 60);
          }, 60000);
      } else {
          if (heartbeatRef.current) clearInterval(heartbeatRef.current);
      }

      return () => {
          if (heartbeatRef.current) clearInterval(heartbeatRef.current);
      };
  }, [user?.id]);

  useEffect(() => {
    const savedSession = localStorage.getItem(STORAGE_KEY_SESSION);
    if (savedSession) {
        const parsedUser = JSON.parse(savedSession);
        if (!parsedUser.isSuspended) {
            setUser(parsedUser);
        } else {
            localStorage.removeItem(STORAGE_KEY_SESSION);
        }
    } else {
        const savedAuth = localStorage.getItem(STORAGE_KEY_REMEMBER_ME);
        if (savedAuth) {
            setAuthInput(JSON.parse(savedAuth));
        }
    }
  }, []);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    setIsLoading(true);

    try {
        const { user: foundUser, error: loginError } = await userRepo.login(authInput.username, authInput.code);
        
        if (foundUser) {
            setUser(foundUser);
            localStorage.setItem(STORAGE_KEY_SESSION, JSON.stringify(foundUser));
            
            if (rememberMe) {
                localStorage.setItem(STORAGE_KEY_REMEMBER_ME, JSON.stringify(authInput));
            } else {
                localStorage.removeItem(STORAGE_KEY_REMEMBER_ME);
            }
        } else {
            if (loginError && loginError.includes('Missing DB Key')) {
                 setError('系统配置错误：未填写 API Key');
            } else if (loginError && (loginError.includes('FetchError') || loginError.includes('Load failed'))) {
                 setError('无法连接数据库 (可能原因: 项目已暂停 / 流量耗尽 / 网络中断)。请尝试右上角设置图标切换数据库。');
            } else {
                 setError(loginError || '账号或密码错误');
            }
        }
    } catch (e: any) {
        setError(`系统异常: ${e.message || '未知错误'}`);
    } finally {
        setIsLoading(false);
    }
  };

  const handleDiagnose = async () => {
      setIsDiagnosing(true);
      setError('');
      try {
          if (!supabase) throw new Error("Supabase 客户端未初始化 (Init Failed)");
          
          const start = Date.now();
          // 使用 head: true 只请求头信息，不拉取数据，速度最快
          const { count, error } = await supabase.from('profiles_rows').select('*', { count: 'exact', head: true });
          
          const duration = Date.now() - start;

          if (error) {
              console.error("Diagnosis Error:", error);
              if (error.code === 'PGRST301') throw new Error(`鉴权失败 (JWT Expired/Invalid) - 请检查 Key`);
              if (error.code === '42P01') throw new Error(`表不存在 (profiles_rows) - 请运行修复脚本`);
              if (error.message.includes('FetchError') || error.message.includes('Load failed') || error.message.includes('Failed to fetch')) {
                  throw new Error(`连接被阻断 - 可能是流量耗尽 (Quota Exceeded) 或网络问题`);
              }
              throw new Error(`DB 错误 [${error.code}]: ${error.message}`);
          }

          alert(`连接成功！\n耗时: ${duration}ms\n当前用户总数: ${count || 0}\n\n数据库连接正常。`);

      } catch (e: any) {
          console.error("Diagnosis Exception:", e);
          let msg = e.message;
          alert(`❌ 连接失败\n原因: ${msg}\n\n解决方案：\n1. 请检查表名是否正确 (profiles_rows)\n2. 检查 Supabase 是否暂停\n3. 点击登录框下方的“复制一键修复脚本”重建数据库`);
      } finally {
          setIsDiagnosing(false);
      }
  };

  const handleSaveDbConfig = () => {
      if (!customDb.url || !customDb.key) {
          alert("请填写完整的 URL 和 Anon Key");
          return;
      }
      saveCustomDB(customDb.url, customDb.key);
      alert("配置已保存，系统将刷新以应用新数据库。");
      window.location.reload();
  };

  const handleResetDbConfig = () => {
      if (confirm("确定恢复默认数据库吗？")) {
          resetDefaultDB();
          window.location.reload();
      }
  };

  const handleLogout = () => {
    setUser(null);
    setIsAdminWorking(false);
    setImpersonatedUser(null);
    localStorage.removeItem(STORAGE_KEY_SESSION);
  };

  const exitImpersonation = () => {
      setImpersonatedUser(null);
  };

  if (!user) {
    return (
      <div className="min-h-screen flex flex-col items-center justify-center bg-white text-zinc-900 font-sans selection:bg-zinc-100 selection:text-zinc-900 relative px-4 sm:px-6">
        {/* Minimalist Background Decoration */}
        <div className="fixed inset-0 overflow-hidden pointer-events-none">
          <div className="absolute -top-[10%] -left-[10%] w-[40%] h-[40%] bg-zinc-50 rounded-full blur-[120px] opacity-50" />
          <div className="absolute -bottom-[10%] -right-[10%] w-[40%] h-[40%] bg-zinc-50 rounded-full blur-[120px] opacity-50" />
        </div>

        {/* Top Right Config Button */}
        <button
            onClick={() => setShowDbConfig(true)}
            className="fixed top-8 right-8 p-2 text-zinc-400 hover:text-zinc-900 bg-white/50 backdrop-blur-sm hover:bg-white border border-zinc-100 rounded-full shadow-sm transition-all active:scale-95"
            style={{ zIndex: Z_INDEX.STICKY }}
            title="系统设置"
        >
            <Settings size={20} />
        </button>

        {/* Database Config Modal */}
        {showDbConfig && (
            <div
                className="fixed inset-0 bg-black/60 backdrop-blur-sm flex items-center justify-center p-4 sm:p-6 animate-fade-in"
                style={{ zIndex: Z_INDEX.MODAL_BACKDROP }}
            >
                <div
                    className="bg-white rounded-2xl w-full max-w-md p-5 sm:p-6 shadow-2xl relative"
                    style={{ zIndex: Z_INDEX.MODAL }}
                >
                    <button
                        onClick={() => setShowDbConfig(false)}
                        className="absolute top-3 right-3 sm:top-4 sm:right-4 text-slate-400 hover:text-slate-800 p-1 hover:bg-slate-100 rounded-lg transition-colors"
                    >
                        <X size={20}/>
                    </button>
                    <h3 className="text-lg font-bold text-slate-900 mb-1 flex items-center gap-2">
                        <Database size={18} className="text-indigo-600"/> 切换数据库
                    </h3>
                    <p className="text-xs text-slate-500 mb-6">如果当前数据库流量耗尽 (Egress Limit)，请在此填入新项目的连接信息以恢复使用。</p>

                    <div className="space-y-4">
                        <div>
                            <label className="text-xs font-bold text-slate-500 uppercase tracking-wider block mb-1.5">Project URL</label>
                            <input
                                value={customDb.url}
                                onChange={e => setCustomDb({...customDb, url: e.target.value})}
                                placeholder="https://xyz.supabase.co"
                                className={cn(COMMON_STYLES.input.base, COMMON_STYLES.input.default, 'font-mono text-sm')}
                            />
                        </div>
                        <div>
                            <label className="text-xs font-bold text-slate-500 uppercase tracking-wider block mb-1.5">Anon Key (Public)</label>
                            <input
                                value={customDb.key}
                                onChange={e => setCustomDb({...customDb, key: e.target.value})}
                                placeholder="eyJhbGciOiJIUzI1NiIsInR..."
                                className={cn(COMMON_STYLES.input.base, COMMON_STYLES.input.default, 'font-mono text-sm')}
                            />
                        </div>
                    </div>

                    <div className="flex gap-3 mt-8">
                        <button
                            onClick={handleResetDbConfig}
                            className={cn(COMMON_STYLES.button.base, COMMON_STYLES.button.secondary, COMMON_STYLES.button.sizes.md, 'gap-2')}
                        >
                            <RotateCcw size={14}/> 恢复默认
                        </button>
                        <button
                            onClick={handleSaveDbConfig}
                            className={cn(COMMON_STYLES.button.base, COMMON_STYLES.button.primary, COMMON_STYLES.button.sizes.md, 'flex-1 gap-2 shadow-lg shadow-indigo-200')}
                        >
                            <Save size={14}/> 保存并重启
                        </button>
                    </div>
                </div>
            </div>
        )}

        <div className="w-full max-w-[400px] animate-fade-in z-10">
          <div className="flex flex-col items-center mb-12">
            <div className="w-16 h-16 bg-zinc-900 rounded-[22px] shadow-2xl shadow-zinc-200 flex items-center justify-center mb-6 text-white">
               <Command size={32} strokeWidth={1.5} />
            </div>
            <h1 className="text-2xl font-bold tracking-tight text-zinc-900">{APP_NAME}</h1>
            <p className="text-sm text-zinc-400 mt-2 font-medium">极致体验的内容创作工作站</p>
          </div>

          <div className="bg-white rounded-[32px] p-8 sm:p-10 border border-zinc-100 shadow-[0_8px_40px_rgba(0,0,0,0.04)]">
            <form onSubmit={handleLogin} className="space-y-6">
              <div className="space-y-2">
                <label className="text-[11px] font-bold text-zinc-400 uppercase tracking-[0.1em] ml-1">账户标识</label>
                <input
                  type="text"
                  value={authInput.username}
                  onChange={e => setAuthInput({...authInput, username: e.target.value})}
                  className={cn(COMMON_STYLES.input.base, COMMON_STYLES.input.default, 'placeholder:text-zinc-300')}
                  placeholder="请输入您的账号"
                  required
                />
              </div>
              <div className="space-y-2">
                <label className="text-[11px] font-bold text-zinc-400 uppercase tracking-[0.1em] ml-1">身份凭证</label>
                <div className="relative">
                  <input
                    type={showPassword ? "text" : "password"}
                    value={authInput.code}
                    onChange={e => setAuthInput({...authInput, code: e.target.value})}
                    className={cn(COMMON_STYLES.input.base, COMMON_STYLES.input.default, 'pr-12 tracking-widest placeholder:text-zinc-300')}
                    placeholder="••••••••"
                    required
                  />
                  <button
                      type="button"
                      onClick={() => setShowPassword(!showPassword)}
                      className="absolute right-4 top-1/2 -translate-y-1/2 text-zinc-400 hover:text-zinc-900 p-1 transition-colors"
                  >
                      {showPassword ? <EyeOff size={18} /> : <Eye size={18} />}
                  </button>
                </div>
              </div>

              <div className="flex items-center justify-between px-1">
                <div className="flex items-center gap-2 cursor-pointer group" onClick={() => setRememberMe(!rememberMe)}>
                    <div className={cn("w-4 h-4 rounded border flex items-center justify-center transition-all", rememberMe ? "bg-zinc-900 border-zinc-900" : "border-zinc-200 group-hover:border-zinc-300")}>
                        {rememberMe && <CheckSquare size={10} className="text-white" />}
                    </div>
                    <span className="text-xs text-zinc-500 font-medium select-none">自动登录</span>
                </div>

                <button
                    type="button"
                    onClick={handleDiagnose}
                    disabled={isDiagnosing}
                    className="text-[11px] font-bold text-zinc-400 hover:text-zinc-900 transition-colors disabled:opacity-50 flex items-center gap-1.5"
                >
                    {isDiagnosing ? <Activity size={12} className="animate-spin" /> : <Wifi size={12} />}
                    诊断连接
                </button>
              </div>

              {error && (
                  <div className="animate-fade-in">
                    <div className="text-[12px] text-zinc-600 font-medium bg-zinc-50 border border-zinc-100 rounded-xl px-4 py-3 text-center leading-relaxed">
                      {error}
                    </div>
                  </div>
              )}

              <button
                disabled={isLoading}
                className={cn(COMMON_STYLES.button.base, COMMON_STYLES.button.primary, 'w-full py-4 text-[15px] font-bold mt-2')}
              >
                 {isLoading ? <Loader2 className="animate-spin" size={20} /> : '进入系统'}
              </button>
            </form>
          </div>

          <div className="mt-6 sm:mt-8 text-center flex flex-col gap-4 items-center">
             <div className="flex gap-2">
                 <div className="inline-flex items-center gap-1.5 text-[10px] font-medium text-emerald-600 bg-emerald-50 px-3 py-1.5 rounded-full border border-emerald-100">
                    <Database size={10} /> 安全连接模式
                 </div>
             </div>

             <div className="text-[10px] text-slate-300 leading-relaxed max-w-[280px]">
                 <p className="font-bold text-slate-400 mb-1 flex items-center justify-center gap-1"><Lock size={10}/> 系统已锁定至指定数据库</p>
             </div>
          </div>
        </div>
      </div>
    );
  }

  // ... (Admin Logic Remains Unchanged) ...
  if (user.role === UserRole.ADMIN) {
    if (impersonatedUser) {
        return (
            <>
                <div
                    className="fixed top-0 left-0 right-0 h-10 bg-amber-400 text-amber-900 flex items-center justify-center text-xs font-bold shadow-md"
                    style={{ zIndex: Z_INDEX.ADMIN_WARNING }}
                >
                    <ShieldAlert size={14} className="mr-2"/>
                    您正在以管理员身份操作【{impersonatedUser.username}】的账号
                    <button
                        onClick={exitImpersonation}
                        className="ml-4 bg-white/20 hover:bg-white/40 px-3 py-1 rounded transition-colors border border-amber-600/20"
                    >
                        退出控制
                    </button>
                </div>
                <div className="pt-10 h-screen">
                    <Workstation user={impersonatedUser} onUserUpdate={() => {}} onLogout={exitImpersonation} />
                </div>
            </>
        );
    }

    if (isAdminWorking) {
      return (
        <>
           <Workstation user={user} onUserUpdate={setUser} onLogout={handleLogout} />
           <div className="fixed bottom-4 left-4 sm:bottom-6 sm:left-6" style={{ zIndex: Z_INDEX.STICKY }}>
             <button
               onClick={() => setIsAdminWorking(false)}
               className="bg-slate-900 text-white px-4 py-2.5 rounded-full font-bold text-xs shadow-lg flex items-center gap-2 hover:bg-black transition-all"
             >
               <ArrowRight size={14} className="rotate-180" />
               返回管理后台
             </button>
           </div>
        </>
      );
    }
    return <AdminPanel onLogout={handleLogout} onEnterWorkstation={() => setIsAdminWorking(true)} onImpersonate={(u) => setImpersonatedUser(u)} />;
  }

  if (user.isSuspended) {
      handleLogout();
      return null;
  }

  return <Workstation user={user} onUserUpdate={u => { setUser(u); localStorage.setItem(STORAGE_KEY_SESSION, JSON.stringify(u)); }} onLogout={handleLogout} />;
};

export default App;
