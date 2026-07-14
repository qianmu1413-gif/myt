import React, { useState, useRef, useEffect, useCallback, memo } from 'react';
import { PersonaAnalysis, FidelityMode, ChatMessage, Project, NoteDraft, User, BulkNote, AttachedFile, SocialNote, PublishedRecord, PreviewState } from '../types';
import { streamExpertGeneration, streamPersonaAnalysis, analyzeMaterials } from '../services/geminiService';
import { fetchXhsNote, extractXhsUrls, XhsNoteData } from '../services/xhsService';
import { projectRepo, fileRepo, linkRepo, userRepo, getErrorMessage } from '../services/repository';
import { uploadToCOS, deleteFromCOS } from '../services/cosService';
import { publishToXHS } from '../services/publishService';
import { DEFAULT_MANUAL_PERSONA, DEFAULT_CONTENT_PLACEHOLDER } from '../constants';
import MobilePreview from './MobilePreview';
import PersonaTrainer from './PersonaTrainer';
import Toast, { ToastState } from './Toast';
import { Send, FileText, Sparkles, Loader2, Plus, ChevronDown, ArrowLeft, Wand2, Archive, X, Paperclip, File as FileIcon, Trash2, User as UserIcon, Bot, LogOut, Flame, LayoutGrid, MessageSquareText, Zap, Command, SlidersHorizontal, PanelRightClose, PanelRightOpen, ArrowUpRight, BrainCircuit, ChevronLeft, ChevronRight, Cloud, UploadCloud, CheckCircle2, AlertCircle, Copy, Check, Library, Image as ImageIcon, QrCode, Search, Link as LinkIcon, Edit2, Layers, History, Settings2, Link, Download, Share2, MoreHorizontal, CheckSquare, Square, Terminal, Clock, Hash, Tag, Folder, MonitorPlay, Pencil, Heart, Info, FileQuestion, AlignLeft, DownloadCloud, Save, WifiOff, Type, ArrowRight, Smartphone, Menu } from 'lucide-react';
import { Z_INDEX, COMMON_STYLES, cn } from '../design-system';
import useDebouncedValue from '../hooks/useDebouncedValue';
import pLimit from 'p-limit';

if (typeof window !== 'undefined' && (window as any).pdfjsLib) {
  (window as any).pdfjsLib.GlobalWorkerOptions.workerSrc = 'https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js';
}

const RANDOM_COVERS = [
  "https://images.unsplash.com/photo-1600093463592-8e36ae95ef56?q=80&w=1000&auto=format&fit=max",
  "https://images.unsplash.com/photo-1554118811-1e0d58224f24?q=80&w=1000&auto=format&fit=max",
  "https://images.unsplash.com/photo-1497935586351-b67a49e012bf?q=80&w=1000&auto=format&fit=max",
  "https://images.unsplash.com/photo-1509042239860-f550ce710b93?q=80&w=1000&auto=format&fit=max",
  "https://images.unsplash.com/photo-1517248135467-4c7edcad34c4?q=80&w=1000&auto=format&fit=max",
  "https://images.unsplash.com/photo-1507652313519-d4e9174996dd?q=80&w=1000&auto=format&fit=max",
  "https://images.unsplash.com/photo-1511920170033-f8396924c348?q=80&w=1000&auto=format&fit=max",
  "https://images.unsplash.com/photo-1463797221720-6b07e6426c24?q=80&w=1000&auto=format&fit=max"
];

const getRandomCover = () => RANDOM_COVERS[Math.floor(Math.random() * RANDOM_COVERS.length)];
const BATCH_XHS_EXTRACT_CONCURRENCY = 3;

const getTagColor = (tag: string) => {
  const colors = [
    'bg-red-50 text-red-600 border-red-100',
    'bg-orange-50 text-orange-600 border-orange-100',
    'bg-amber-50 text-amber-600 border-amber-100',
    'bg-green-50 text-green-600 border-green-100',
    'bg-emerald-50 text-emerald-600 border-emerald-100',
    'bg-teal-50 text-teal-600 border-teal-100',
    'bg-cyan-50 text-cyan-600 border-cyan-100',
    'bg-blue-50 text-blue-600 border-blue-100',
    'bg-indigo-50 text-indigo-600 border-indigo-100',
    'bg-violet-50 text-violet-600 border-violet-100',
    'bg-purple-50 text-purple-600 border-purple-100',
    'bg-fuchsia-50 text-fuchsia-600 border-fuchsia-100',
    'bg-pink-50 text-pink-600 border-pink-100',
    'bg-rose-50 text-rose-600 border-rose-100',
  ];
  let hash = 0;
  for (let i = 0; i < tag.length; i++) {
    hash = tag.charCodeAt(i) + ((hash << 5) - hash);
  }
  return colors[Math.abs(hash) % colors.length];
};

interface WorkstationProps {
  user: User;
  onUserUpdate: (updatedUser: User) => void;
  onLogout: () => void;
}

const cleanMarkdown = (text: string) => {
  if (!text) return "";
  return text
    .replace(/\*\*/g, "")
    .replace(/__/g, "")
    .replace(/^#+\s/gm, "")
    .replace(/###/g, "")
    .replace(/`/g, "")
    .trim();
};

const renderFormattedText = (text: string) => {
  if (!text) return null;
  const cleanText = text.replace(/\[话题\]/g, '').replace(/#话题/g, ''); 
  
  const parts = cleanText.split(/(\*\*|#[^\s#]+)/g);
  return (
    <div className="whitespace-pre-wrap leading-relaxed text-justify">
      {parts.map((part, index) => {
        if (part.startsWith('**') && part.endsWith('**')) {
          return <strong key={index} className="font-bold text-slate-900 mx-0.5">{part.slice(2, -2)}</strong>;
        }
        if (part.startsWith('#')) {
            return <span key={index} className="text-blue-600 font-medium mr-1 cursor-pointer hover:underline">{part}</span>;
        }
        return <span key={index}>{part}</span>;
      })}
    </div>
  );
};

const renderCardContent = (text: string) => {
    if (!text) return null;
    const clean = cleanMarkdown(text);
    const parts = clean.split(/(#[\p{L}\p{N}_]+)/u);
    return (
        <span className="whitespace-pre-wrap">
            {parts.map((part, index) => {
                if (part.startsWith('#')) {
                    return <span key={index} className="text-blue-600 font-medium">{part}</span>;
                }
                return <span key={index}>{part}</span>;
            })}
        </span>
    );
};

const SyncStatus: React.FC<{ status: 'saved' | 'saving' | 'error', hasUnsavedChanges: boolean }> = ({ status, hasUnsavedChanges }) => {
    if (status === 'saving') return <div className="flex items-center gap-1.5 text-[10px] font-bold text-slate-400 bg-slate-100 px-2 py-1 rounded-full"><Loader2 size={10} className="animate-spin" /> 云同步中...</div>;
    if (status === 'error') return <div className="flex items-center gap-1.5 text-[10px] font-bold text-rose-600 bg-rose-50 px-2 py-1 rounded-full"><AlertCircle size={10} /> 同步失败</div>;
    if (hasUnsavedChanges) return <div className="flex items-center gap-1.5 text-[10px] font-bold text-amber-600 bg-amber-50 px-2 py-1 rounded-full animate-pulse"><Edit2 size={10} /> 未保存</div>;
    return <div className="flex items-center gap-1.5 text-[10px] font-bold text-emerald-600 bg-emerald-50 px-2 py-1 rounded-full"><CheckCircle2 size={10} /> 已保存</div>;
};

const CopyButton: React.FC<{ text: string }> = ({ text }) => {
    const [copied, setCopied] = useState(false);
    const handleCopy = () => {
        navigator.clipboard.writeText(cleanMarkdown(text));
        setCopied(true);
        setTimeout(() => setCopied(false), 2000);
    };
    return (
        <button onClick={handleCopy} className="p-1.5 text-slate-400 hover:text-rose-500 hover:bg-rose-50 rounded-lg transition-all active:scale-90" title="复制内容">
            {copied ? <Check size={14} className="text-emerald-500" /> : <Copy size={14} />}
        </button>
    );
};

const getLength = (str: string) => {
  if (!str) return 0;
  const cleanStr = cleanMarkdown(str);
  let len = 0;
  for (let i = 0; i < cleanStr.length; i++) {
    const code = cleanStr.charCodeAt(i);
    if (code >= 0 && code <= 127) {
      len += 0.5;
    } else {
      len += 1;
    }
  }
  return Math.ceil(len);
};

const ThinkingIndicator = () => {
    const [step, setStep] = useState(0);
    const steps = [
        "正在建立神经连接 (Neural Handshake)...",
        "正在解构上下文语境 (Context Analysis)...",
        "正在检索风格记忆库 (Style Retrieval)...",
        "正在构建思维链 (Chain of Thought)...",
        "正在拟定创意切入点 (Creative Spark)...",
        "正在优化表达措辞 (Polishing)..."
    ];

    useEffect(() => {
        const interval = setInterval(() => {
            setStep((prev) => (prev + 1) % steps.length);
        }, 800);
        return () => clearInterval(interval);
    }, []);

    return (
        <div className="flex items-center gap-3 bg-gradient-to-r from-violet-50 to-fuchsia-50 border border-violet-100 px-4 py-3 rounded-xl w-fit animate-fade-in select-none shadow-sm shadow-violet-100/50">
            <div className="relative flex items-center justify-center w-5 h-5">
                <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-violet-400 opacity-20"></span>
                <BrainCircuit size={16} className="text-violet-600 relative z-10 animate-pulse" />
            </div>
            <div className="flex flex-col">
                <span className="text-[10px] font-bold text-violet-400 uppercase tracking-wider mb-0.5 leading-none">AI Neural Process</span>
                <span className="text-xs font-medium text-slate-700 min-w-[280px] inline-block transition-all duration-300">
                    {steps[step]}
                </span>
            </div>
        </div>
    );
};

const ErrorDisplay = ({ error }: { error: string }) => {
    let friendlyError = error;
    if (error.includes('Failed to fetch')) {
        friendlyError = "无法连接到 AI 服务器。请检查您的网络设置，或联系管理员在后台配置正确的代理地址 (Base URL)。";
    }

    return (
        <div className="bg-red-50 border border-red-100 text-red-600 px-4 py-3 rounded-xl text-xs font-medium flex items-start gap-3 shadow-sm animate-fade-in max-w-lg">
            <WifiOff size={16} className="shrink-0 mt-0.5" />
            <div className="flex-1">
                <div className="font-bold mb-1">连接中断</div>
                <div className="opacity-90 leading-relaxed">{friendlyError}</div>
            </div>
        </div>
    );
};

const ChatMessageItem = memo(({ msg, onAdopt }: { msg: ChatMessage, onAdopt: (n: BulkNote) => void }) => {
    return (
        <div className={`flex w-full animate-fade-in group ${msg.role === 'user' ? 'justify-end' : 'justify-start'}`}>
            {msg.role === 'user' ? (
            <div className="flex flex-row-reverse items-start gap-3 max-w-[80%]">
                <div className="w-8 h-8 rounded-full bg-slate-200 border border-white shadow-sm flex items-center justify-center shrink-0"><UserIcon size={14} className="text-slate-500" /></div>
                <div className="flex flex-col items-end">
                    <div className="bg-slate-900 text-white px-5 py-3.5 rounded-2xl rounded-tr-sm shadow-md text-sm leading-relaxed selection:bg-rose-500 selection:text-white">{msg.text}</div>
                    <span className="text-[10px] text-slate-300 mt-1 mr-1 opacity-0 group-hover:opacity-100 transition-opacity">{new Date(msg.timestamp).toLocaleTimeString([], {hour: '2-digit', minute:'2-digit'})}</span>
                </div>
            </div>
            ) : (
            <div className="flex items-start gap-4 max-w-full lg:max-w-[90%]">
                <div className={`w-8 h-8 rounded-full flex items-center justify-center shadow-lg shrink-0 mt-1 ${msg.isError ? 'bg-red-100 text-red-500 shadow-red-100' : 'bg-gradient-to-br from-rose-500 to-orange-500 shadow-rose-200'}`}>
                    {msg.isError ? <AlertCircle size={16}/> : <Sparkles size={14} className="text-white" />}
                </div>
                <div className="flex-1 flex flex-col gap-3 min-w-0">
                    {msg.isStreaming && !msg.text && !msg.isError && (
                        <ThinkingIndicator />
                    )}
                    
                    {msg.isError ? (
                        <ErrorDisplay error={msg.text} />
                    ) : (
                        <>
                            {msg.text && (
                                <div className="bg-white border border-slate-200 shadow-sm rounded-2xl p-6 hover:shadow-md transition-shadow relative group/card">
                                    <div className="prose prose-sm prose-slate max-w-none text-slate-700 leading-7">
                                        {renderFormattedText(msg.text)}
                                    </div>
                                    <div className="mt-4 pt-3 border-t border-slate-50 flex justify-end items-center gap-3">
                                        <div className="text-[10px] text-slate-400 font-mono flex items-center gap-1">
                                            <span>标题:</span> 
                                            <span className={`font-bold ${getLength(msg.text.split('\n')[0]) > 20 ? 'text-red-500' : 'text-slate-700'}`}>{getLength(msg.text.split('\n')[0])}</span>
                                        </div>
                                        <div className="text-[10px] text-slate-400 font-mono flex items-center gap-1">
                                            <span>总字数:</span> 
                                            <span className="font-bold text-slate-700">{getLength(msg.text)}</span>
                                        </div>
                                    </div>
                                    <div className="absolute top-4 right-4 opacity-0 group-hover/card:opacity-100 transition-opacity"><CopyButton text={msg.text} /></div>
                                </div>
                            )}

                            {msg.bulkNotes && msg.bulkNotes.length > 0 && (
                                <div className="mt-2">
                                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3 animate-fade-in">
                                        {msg.bulkNotes.map((note, idx) => {
                                            const titleLen = getLength(note.title);
                                            const contentLen = getLength(note.content);
                                            return (
                                            <div key={idx} className="bg-white rounded-xl border border-slate-200 hover:border-rose-300 hover:shadow-lg transition-all flex flex-col overflow-hidden group/option relative ring-1 ring-transparent hover:ring-rose-100">
                                                <div className="flex items-center justify-between px-4 py-3 border-b border-slate-50 bg-slate-50/50">
                                                    <div className="flex items-center gap-2">
                                                        <span className="text-[10px] font-bold text-white bg-slate-400 px-1.5 py-0.5 rounded shadow-sm">方案 {idx+1}</span>
                                                    </div>
                                                    <div className="flex items-center gap-2">
                                                        <div className={`flex items-center gap-1.5 px-2 py-0.5 rounded border text-[9px] font-mono font-bold ${titleLen > 20 ? 'bg-red-50 text-red-600 border-red-200' : 'bg-white text-black border-slate-100'}`} title="标题字数 (建议<20)">
                                                            <span className="text-[8px] text-slate-400 scale-90 opacity-70">T</span> {titleLen}
                                                        </div>
                                                        <div className="flex items-center gap-1.5 px-2 py-0.5 rounded border bg-white border-slate-100 text-[9px] font-mono font-bold text-black" title="正文字数">
                                                            <span className="text-[8px] text-slate-400 scale-90 opacity-70">C</span> {contentLen}
                                                        </div>
                                                    </div>
                                                </div>
                                                
                                                <div className="p-4 flex-1 flex flex-col gap-2">
                                                    <h4 className="font-bold text-sm text-slate-900 leading-snug line-clamp-2" title={cleanMarkdown(note.title)}>{cleanMarkdown(note.title)}</h4>
                                                    <div className="text-xs text-slate-500 leading-relaxed line-clamp-4 min-h-[4.5em]">{renderCardContent(note.content)}</div>
                                                </div>

                                                <div className="p-3 pt-0 mt-auto">
                                                    <button onClick={() => onAdopt(note)} className="w-full py-2 bg-slate-50 hover:bg-rose-500 hover:text-white text-slate-600 rounded-lg text-xs font-bold transition-all flex items-center justify-center gap-1.5 active:scale-95 group/btn border border-slate-100 hover:border-rose-500 hover:shadow-md">
                                                        <ArrowUpRight size={14} className="text-slate-400 group-hover/btn:text-white transition-colors"/> 
                                                        使用此方案
                                                    </button>
                                                </div>
                                            </div>
                                        )})}
                                    </div>
                                </div>
                            )}
                        </>
                    )}
                </div>
            </div>
            )}
        </div>
    );
}, (prev, next) => {
    return prev.msg.text === next.msg.text && prev.msg.thought === next.msg.thought && prev.msg.id === next.msg.id && prev.msg.isError === next.msg.isError && prev.msg.isStreaming === next.msg.isStreaming;
});

const Workstation: React.FC<WorkstationProps> = ({ user, onUserUpdate, onLogout }) => {
  const [projects, setProjects] = useState<Project[]>([]);
  const [currentProjectId, setCurrentProjectId] = useState<string | null>(null);
  const [isCreatingProject, setIsCreatingProject] = useState(false);
  const [viewMode, setViewMode] = useState<'dashboard' | 'workspace'>('dashboard'); 
  const [showNameModal, setShowNameModal] = useState(false);
  const [tempProjectName, setTempProjectName] = useState('');
  const [globalPersonas, setGlobalPersonas] = useState<PersonaAnalysis[]>([]);
  
  const [showTrainer, setShowTrainer] = useState(false); 
  const [trainerInitialSamples, setTrainerInitialSamples] = useState<string[]>([]); 

  const [toast, setToast] = useState<ToastState>({ show: false, message: '', type: 'success' });
  const showToast = (message: string, type: 'success' | 'error' | 'info' = 'success') => {
      setToast({ show: true, message, type });
  };

  const [confirmModal, setConfirmModal] = useState<{show: boolean, msg: string, action: () => void} | null>(null);
  const showConfirm = (msg: string, action: () => void) => {
      setConfirmModal({ show: true, msg, action });
  };

  const [analysisResult, setAnalysisResult] = useState<{show: boolean, content: string, title: string} | null>(null);
  const [isAnalysingFile, setIsAnalysingFile] = useState(false);
  const [editingPersona, setEditingPersona] = useState<PersonaAnalysis | null>(null);
  const [activeTab, setActiveTab] = useState<'libraries' | 'chat' | 'preview'>('chat');
  const [activeLeftTab, setActiveLeftTab] = useState<'design' | 'assets' | 'history'>('design');
  const [isPreviewCollapsed, setIsPreviewCollapsed] = useState(false);
  const [rightPanelWidth, setRightPanelWidth] = useState(360);
  
  const [qrModalRecord, setQrModalRecord] = useState<PublishedRecord | null>(null);

  const [hasUnsavedChanges, setHasUnsavedChanges] = useState(false);
  const hasUnsavedChangesRef = useRef(hasUnsavedChanges);
  const [unsavedNavModal, setUnsavedNavModal] = useState<{show: boolean, action: () => void} | null>(null);
  
  // 用于管理自动保存定时器，防止冲突
  const autoSaveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const isResizingRef = useRef(false);

  const [batchLinkInput, setBatchLinkInput] = useState('');
  const debouncedBatchLinkInput = useDebouncedValue(batchLinkInput, 800);
  const [isBatchExtracting, setIsBatchExtracting] = useState(false);
  const [isMaterialSelectionMode, setIsMaterialSelectionMode] = useState(false);
  const [selectedMaterialIds, setSelectedMaterialIds] = useState<Set<string>>(new Set());
  const [isBatchAnalyzing, setIsBatchAnalyzing] = useState(false);
  const [analyzingNoteId, setAnalyzingNoteId] = useState<string | null>(null); 
  const [libraryData, setLibraryData] = useState<{ personas: any[], assets: any[], finished: any[] }>({ personas: [], assets: [], finished: [] });
  const [contextText, setContextText] = useState('');
  const [materialAnalysis, setMaterialAnalysis] = useState('');
  const [attachedFiles, setAttachedFiles] = useState<AttachedFile[]>([]); 
  const [socialNotes, setSocialNotes] = useState<SocialNote[]>([]);
  const [chatHistory, setChatHistory] = useState<ChatMessage[]>([]);
  const [fidelity, setFidelity] = useState<FidelityMode>(FidelityMode.STRICT);
  const [wordCountLimit, setWordCountLimit] = useState<number>(300); 
  const [generatedContent, setGeneratedContent] = useState('');
  const [previewState, setPreviewState] = useState<PreviewState>({ title: '', images: [getRandomCover()] }); 
  const [drafts, setDrafts] = useState<NoteDraft[]>([]);
  const [publishedHistory, setPublishedHistory] = useState<PublishedRecord[]>([]);
  const [isUploadingFile, setIsUploadingFile] = useState(false); 
  const [syncStatus, setSyncStatus] = useState<'saved' | 'saving' | 'error'>('saved');
  const [currentInput, setCurrentInput] = useState('');
  const [isGenerating, setIsGenerating] = useState(false);
  const [showPersonaSelector, setShowPersonaSelector] = useState(false);
  const [bulkCount, setBulkCount] = useState<number>(1); 
  const [isCapturing, setIsCapturing] = useState(false);
  const [selectedSocialNote, setSelectedSocialNote] = useState<SocialNote | null>(null);
  const [currentModalImgIdx, setCurrentModalImgIdx] = useState(0);
  const [showAnalysisArea, setShowAnalysisArea] = useState(false);
  const [activeItemId, setActiveItemId] = useState<string | null>(null);

  const chatEndRef = useRef<HTMLDivElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => { hasUnsavedChangesRef.current = hasUnsavedChanges; }, [hasUnsavedChanges]);

  useEffect(() => {
    const handleBeforeUnload = (e: BeforeUnloadEvent) => {
      if (hasUnsavedChanges || syncStatus === 'saving' || isUploadingFile) {
        e.preventDefault();
        e.returnValue = '';
        return '';
      }
    };
    window.addEventListener('beforeunload', handleBeforeUnload);
    return () => window.removeEventListener('beforeunload', handleBeforeUnload);
  }, [hasUnsavedChanges, syncStatus, isUploadingFile]);

  const handleInputResize = () => {
    if (textareaRef.current) {
        textareaRef.current.style.height = 'auto';
        textareaRef.current.style.height = `${textareaRef.current.scrollHeight}px`;
    }
  };

  useEffect(() => { handleInputResize(); }, [currentInput]);

  useEffect(() => {
    const handleMouseMove = (e: MouseEvent) => {
        if (!isResizingRef.current) return;
        const newWidth = window.innerWidth - e.clientX;
        if (newWidth > 320 && newWidth < 600) {
            setRightPanelWidth(newWidth);
        }
    };
    const handleMouseUp = () => {
        isResizingRef.current = false;
        document.body.style.cursor = '';
        document.body.style.userSelect = '';
    };
    document.addEventListener('mousemove', handleMouseMove);
    document.addEventListener('mouseup', handleMouseUp);
    return () => {
        document.removeEventListener('mousemove', handleMouseMove);
        document.removeEventListener('mouseup', handleMouseUp);
    };
  }, []);

  // 优先使用 overrideProject 中的数据（如最新的草稿列表），防止被旧的组件状态覆盖
  const saveProjectImmediate = async (overrideProject?: Partial<Project>) => {
      if (!currentProjectId) return;
      
      // 手动保存时，必须清除所有待执行的自动保存，防止覆盖
      if (autoSaveTimerRef.current) {
          clearTimeout(autoSaveTimerRef.current);
          autoSaveTimerRef.current = null;
      }

      const existingProject = projects.find(p => p.id === currentProjectId);
      if (!existingProject) return;

      // 1. 获取当前组件内的最新状态快照
      const currentStateProject: Project = {
          ...existingProject,
          contextText,
          attachedFiles: attachedFiles.map(f => ({ ...f, projectId: currentProjectId })), // 标记文件所属项目
          socialNotes,
          chatHistory,
          fidelity,
          generatedContent,
          previewState,
          drafts,
          publishedHistory,
          wordCountLimit,
          materialAnalysis,
          updatedAt: Date.now()
      };

      // 2. 关键：将 overrideProject 合并到最后
      // 这样如果外部调用者（如保存草稿的函数）传入了最新的 draft 列表，它会覆盖掉组件 state 中可能还没更新的旧 draft 列表
      const finalProject = overrideProject ? { ...currentStateProject, ...overrideProject } : currentStateProject;

      try {
          setSyncStatus('saving');
          await projectRepo.saveProject(user.id, finalProject);
          setProjects(prev => prev.map(p => p.id === currentProjectId ? finalProject : p));
          setSyncStatus('saved');
          setHasUnsavedChanges(false);
      } catch (e: any) {
          setSyncStatus('error');
          // 错误必须对用户可见，否则用户以为保存成功了
          showToast(`保存失败: ${e.message}`, 'error');
          console.error("Force Save Failed", e);
      }
  };

  const handleNavigationAttempt = (callback: () => void) => {
      if (hasUnsavedChanges) {
          setUnsavedNavModal({ show: true, action: callback });
      } else {
          callback();
      }
  };

  const handleBack = async () => {
       if (isUploadingFile) {
           showToast("文件正在上传，请稍候...", "error");
           return;
       }
       if (window.innerWidth < 1024 && activeTab === 'libraries') {
           setActiveTab('chat');
       } else {
           await saveProjectImmediate();
           handleNavigationAttempt(() => setCurrentProjectId(null));
       }
  };

  const handleDeleteProject = (e: React.MouseEvent, pid: string) => {
      e.stopPropagation();
      showConfirm('确定要删除这个项目吗？所有数据将无法恢复。', async () => {
          try {
              await projectRepo.deleteProject(user.id, pid);
              setProjects(prev => prev.filter(p => p.id !== pid));
              if (currentProjectId === pid) setCurrentProjectId(null);
              setConfirmModal(null);
              showToast("项目已删除");
          } catch (err: any) {
              showToast(err.message, 'error');
          }
      });
  };

  const createNewProject = async (name: string) => {
      if (projects.some(p => p.name.trim() === name.trim())) {
          showToast("该项目名称已存在，请使用其他名称", "error");
          return;
      }

      setIsCreatingProject(true);
      try {
          const newProject: Project = {
              id: `temp-${Date.now()}`, 
              name: name,
              updatedAt: Date.now(),
              contextText: '',
              persona: DEFAULT_MANUAL_PERSONA,
              fidelity: FidelityMode.STRICT,
              chatHistory: [],
              attachedFiles: [],
              socialNotes: [],
              generatedContent: '',
              previewState: { title: '', images: [getRandomCover()] },
              drafts: [],
              publishedHistory: [],
              wordCountLimit: 300,
              isDeleted: false
          };
          const pid = await projectRepo.saveProject(user.id, newProject);
          if (pid) {
              const finalProject = { ...newProject, id: pid };
              setProjects(prev => [finalProject, ...prev]);
              setCurrentProjectId(pid);
              setShowNameModal(false);
              setTempProjectName('');
              setContextText('');
              setAttachedFiles([]);
              setSocialNotes([]);
              setChatHistory([]);
              setGeneratedContent('');
              setPreviewState({ title: '', images: [getRandomCover()] });
              setDrafts([]);
              setPublishedHistory([]);
          }
      } catch (e: any) {
          showToast(`创建失败: ${getErrorMessage(e)}`, 'error');
      } finally {
          setIsCreatingProject(false);
      }
  };

  const handleApplyPersona = async (persona: PersonaAnalysis) => {
      if (!currentProjectId) return;
      const current = projects.find(p => p.id === currentProjectId);
      if (current) {
          const updated = { ...current, persona, updatedAt: Date.now() };
          setProjects(prev => prev.map(p => p.id === currentProjectId ? updated : p));
          try {
              await projectRepo.saveProject(user.id, updated);
              showToast(`已应用风格：${persona.tone}`);
          } catch (e) {
              showToast("应用风格失败", "error");
          }
      }
      setShowPersonaSelector(false);
  };

  const removeFile = async (e: React.MouseEvent, id: string) => {
      e.stopPropagation();
      const fileToRemove = attachedFiles.find(f => f.id === id);
      if (fileToRemove && fileToRemove.data.startsWith('http')) {
          try {
              await deleteFromCOS(fileToRemove.data);
          } catch (err) {
              console.warn("Failed to delete from COS", err);
          }
      }
      setAttachedFiles(prev => prev.filter(f => f.id !== id));
  };

  const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
      if (!e.target.files?.length) return;
      setIsUploadingFile(true);
      showToast("文件正在上传至 COS...", "info");
      const files = Array.from(e.target.files);
      const newFiles: AttachedFile[] = new Array(files.length);
      let successCount = 0;
      let failCount = 0;
      let cursor = 0;
      const concurrency = 3;

      const worker = async () => {
          while (cursor < files.length) {
              const index = cursor++;
              const file = files[index];
              try {
                  const url = await uploadToCOS(file);
                  const isImage = file.type.startsWith('image/');
                  newFiles[index] = {
                      id: `${Date.now()}_${index}_${Math.random().toString(36).slice(2, 7)}`,
                      name: file.name,
                      type: isImage ? 'image' : 'file',
                      mimeType: file.type,
                      data: url,
                      isUrl: true,
                      file
                  };
                  successCount++;
              } catch (err: any) {
                  failCount++;
                  showToast(err.message || `上传失败: ${file.name}`, 'error');
              }
          }
      };

      try {
          await Promise.all(Array.from({ length: Math.min(concurrency, files.length) }, worker));
          const uploadedFiles = newFiles.filter(Boolean);
          if (uploadedFiles.length > 0) {
              setAttachedFiles(prev => [...prev, ...uploadedFiles]);
              setHasUnsavedChanges(true);
              showToast(`成功上传 ${successCount} 个文件`);
          }
          if (failCount > 0 && successCount === 0) {
              showToast(`上传失败 ${failCount} 个文件`, 'error');
          }
      } finally {
          setIsUploadingFile(false);
          if (fileInputRef.current) fileInputRef.current.value = '';
      }
  };

  const handleMobileFileUpload = async (files: File[]): Promise<string[]> => {
        const urls: string[] = [];
        for (const file of files) {
            try { 
                const url = await uploadToCOS(file); 
                urls.push(url); 
            } catch (e: any) { 
                console.error("COS Upload Failed in Preview", e);
                showToast(e.message || "上传失败", 'error');
                throw e;
            }
        }
        return urls;
  };

  const handleAnalyzeMaterials = async () => {
      if (attachedFiles.length === 0) return;
      if (isAnalysingFile) return;
      setIsAnalysingFile(true);
      showToast(`正在综合分析 ${attachedFiles.length} 份资料...`, "info");
      try {
          const result = await analyzeMaterials(attachedFiles);
          setMaterialAnalysis(result);
          setShowAnalysisArea(true);
          showToast("资料分析已完成，结果已保存");
      } catch (e: any) { showToast(`分析失败: ${getErrorMessage(e)}`, 'error'); } 
      finally { setIsAnalysingFile(false); }
  };
  
  const toggleMaterialSelection = (e: React.MouseEvent, noteId: string) => {
      e.stopPropagation();
      const next = new Set(selectedMaterialIds);
      if (next.has(noteId)) next.delete(noteId);
      else next.add(noteId);
      setSelectedMaterialIds(next);
  };

  const removeSocialNote = (e: React.MouseEvent, noteId: string) => {
      e.stopPropagation();
      setSocialNotes(prev => prev.filter(n => n.noteId !== noteId));
  };

  const handleBatchDeleteMaterials = () => {
      setSocialNotes(prev => prev.filter(n => !selectedMaterialIds.has(n.noteId)));
      setSelectedMaterialIds(new Set());
      setIsMaterialSelectionMode(false);
      showToast("已删除选中素材");
  };

  const handleBatchPersonaAnalysis = async () => {
      const selected = socialNotes.filter(n => selectedMaterialIds.has(n.noteId));
      if (selected.length === 0) return;
      
      setIsBatchAnalyzing(true);
      showToast("正在提取选中笔记的风格...", "info");
      
      try {
          const combinedText = selected.map(n => n.desc).join('\n\n');
          setTrainerInitialSamples([combinedText]);
          setShowTrainer(true);
          showToast("请在风格实验室中确认分析结果");
      } catch (e: any) {
          showToast("分析失败: " + e.message, "error");
      } finally {
          setIsBatchAnalyzing(false);
          setIsMaterialSelectionMode(false);
          setSelectedMaterialIds(new Set());
      }
  };

  const getPersonaUsageCount = (tone: string) => {
      return projects.filter(p => p.persona?.tone === tone).length;
  };

  const handleMobileItemSelect = (id: string | null) => {
      if (!id) {
          setActiveItemId(null);
          return;
      }
      handleNavigationAttempt(() => {
          setActiveItemId(id);
          const draft = drafts.find(d => String(d.id) === String(id));
          if (draft) {
              setGeneratedContent(draft.content || '');
              setPreviewState({ 
                  title: draft.title || '', 
                  images: (draft.images && draft.images.length > 0) ? draft.images : [getRandomCover()] 
              });
              setHasUnsavedChanges(false); // 加载已保存的草稿
              return;
          }
          const pub = publishedHistory.find(p => String(p.id) === String(id));
          if (pub) {
              setGeneratedContent(pub.content || '');
              setPreviewState({ 
                  title: pub.title || '', 
                  images: (pub.imageUrls && pub.imageUrls.length > 0) ? pub.imageUrls : [pub.coverImage || getRandomCover()] 
              });
              setHasUnsavedChanges(false); // 加载已发布的内容
          }
      });
  };

  const deleteDraft = (id: string) => {
      setDrafts(prev => prev.filter(d => String(d.id) !== String(id)));
      if (String(activeItemId) === String(id)) {
          setActiveItemId(null);
          setGeneratedContent('');
          setPreviewState({ title: '', images: [getRandomCover()] });
      }
  };

  const adoptNote = (note: BulkNote) => {
      handleNavigationAttempt(() => {
          const newContent = `${note.title}\n${note.content}`;
          setGeneratedContent(newContent);
          setPreviewState(prev => ({ ...prev, title: note.title }));
          setActiveItemId(null); 
          setHasUnsavedChanges(true);
          if (window.innerWidth < 1024) setActiveTab('preview'); // 移动端切换到预览区
      });
  };

  const handleGenerateClick = async () => {
      if (!currentInput.trim() && attachedFiles.length === 0) return;
      if (!currentProjectId) { showToast("请先选择或创建一个项目", "error"); return; }
      
      const userMsg: ChatMessage = { id: Date.now().toString(), role: 'user', text: currentInput, timestamp: Date.now() };
      const botMsgId = (Date.now() + 1).toString();
      const botMsgPlaceholder: ChatMessage = { id: botMsgId, role: 'model', text: '', timestamp: Date.now(), isStreaming: true };
      
      setChatHistory(prev => [...prev, userMsg, botMsgPlaceholder]);
      setCurrentInput('');
      setIsGenerating(true);
      
      try {
          const projectContext = projects.find(p => p.id === currentProjectId);
          let fullContext = `Context:\n${contextText}\n\n`;
          if (materialAnalysis) fullContext += `Material Analysis:\n${materialAnalysis}\n\n`;
          if (socialNotes.length > 0) {
              fullContext += `Reference Notes:\n${socialNotes.map(n => `Title: ${n.title}\nDesc: ${n.desc}`).join('\n---\n')}\n\n`;
          }
          fullContext += `User Instruction: ${userMsg.text}`;
          
          const result = await streamExpertGeneration(
              fullContext,
              attachedFiles,
              projectContext?.persona?.writerPersonaPrompt,
              fidelity,
              bulkCount,
              wordCountLimit,
              (token, thought) => {
                  setChatHistory(prev => prev.map(m => m.id === botMsgId ? { ...m, text: token, thought: thought } : m));
              }
          );
          
          setChatHistory(prev => prev.map(m => m.id === botMsgId ? { 
              ...m, 
              text: result.dialogueText, 
              thought: result.thought, 
              bulkNotes: result.notes, 
              isStreaming: false 
          } : m));
          
          if (result.notes && result.notes.length > 0) {
              const bestNote = result.notes[0];
              const fullContent = `${bestNote.title}\n${bestNote.content}`;
              setGeneratedContent(fullContent);
              setPreviewState(prev => ({ ...prev, title: bestNote.title }));
              setHasUnsavedChanges(false); // 新生成的内容不需要保存提示
              showToast("已自动应用生成内容", "success");
          }
          
      } catch (e: any) {
          setChatHistory(prev => prev.map(m => m.id === botMsgId ? { ...m, text: `Error: ${e.message}`, isError: true, isStreaming: false } : m));
      } finally {
          setIsGenerating(false);
      }
  };

  const handleBatchDeleteDrafts = (ids: string[]) => {
      setDrafts(prev => prev.filter(d => !ids.includes(String(d.id))));
      if (activeItemId && ids.includes(String(activeItemId))) {
          setActiveItemId(null);
          setGeneratedContent('');
      }
  };

  const handlePublishSuccess = (record: PublishedRecord) => {
      // 1. Update UI immediately
      setPublishedHistory(prev => {
          const exists = prev.some(p => p.id === record.id);
          return exists 
              ? prev.map(p => p.id === record.id ? record : p) 
              : [record, ...prev];
      });
      // 2. Reset unsaved flag
      setHasUnsavedChanges(false); 
  };

  const batchDeletePublishedRecords = (ids: string[]) => {
      setPublishedHistory(prev => prev.filter(p => !ids.includes(String(p.id))));
  };

  const handleDirectAnalysis = async (note: SocialNote) => {
      setAnalyzingNoteId(note.noteId);
      try {
          const result = await streamPersonaAnalysis(note.desc, () => {});
          setEditingPersona({
               ...result,
               category: '单篇提取',
               tags: ['小红书', note.user?.nickname || '博主'],
               sourceNoteId: note.noteId,
               description: `提取自: ${note.title}`,
               avatar: note.user?.avatar || undefined
          });
      } catch (e: any) {
          showToast(`分析失败: ${e.message}`, 'error');
      } finally {
          setAnalyzingNoteId(null);
          setSelectedSocialNote(null);
      }
  };

  const handleSaveEditedPersona = async () => {
      if (!editingPersona || !currentProjectId) return;
      await handleApplyPersona(editingPersona);
      setEditingPersona(null);
  };

  useEffect(() => {
    const loadProjects = async () => {
        try {
            const list = await projectRepo.listProjects(user.id);
            const activeProjects = list.filter(p => !p.isDeleted);
            setProjects(activeProjects);
        } catch (e) { console.warn("Failed to fetch fresh projects", e); }
    };
    loadProjects();
    try {
        const savedPersonas = localStorage.getItem(`rednote_personas_${user.id}`);
        if (savedPersonas) setGlobalPersonas(JSON.parse(savedPersonas)); 
    } catch (e) { console.error(e); }
  }, [user.id]);

  useEffect(() => { projectRepo.aggregateUserAssets(user.id).then(setLibraryData); }, [projects, user.id]);

  useEffect(() => { chatEndRef.current?.scrollIntoView({ behavior: 'smooth' }); }, [chatHistory.length, isGenerating]);

  // 数据加载只在 currentProjectId 变化时执行，不再监听 projects 变化。
  // 这防止了当我们更新 projects 状态时，反向重置本地编辑器状态的 Race Condition。
  useEffect(() => {
      if (!currentProjectId) {
          setViewMode('dashboard');
          return;
      }
      setViewMode('workspace');
      const proj = projects.find(p => p.id === currentProjectId);
      // 只在项目切换时加载数据
      if (proj) {
          console.log(`[项目切换] 加载项目: ${proj.name}, 文件数: ${proj.attachedFiles?.length || 0}`);
          setContextText(proj.contextText || '');
          setAttachedFiles(proj.attachedFiles || []);
          setSocialNotes(proj.socialNotes || []);
          setChatHistory(proj.chatHistory || []);
          setFidelity(proj.fidelity || FidelityMode.STRICT);
          setGeneratedContent(proj.generatedContent || '');
          setPreviewState(proj.previewState || { title: '', images: [getRandomCover()] });
          setDrafts(proj.drafts || []);
          setPublishedHistory(proj.publishedHistory || []);
          setWordCountLimit(proj.wordCountLimit || 300);
          setMaterialAnalysis(proj.materialAnalysis || '');
      } else {
          // 如果找不到项目，清空所有状态
          console.warn(`[项目切换] 未找到项目 ID: ${currentProjectId}`);
          setContextText('');
          setAttachedFiles([]);
          setSocialNotes([]);
          setChatHistory([]);
          setGeneratedContent('');
          setPreviewState({ title: '', images: [getRandomCover()] });
          setDrafts([]);
          setPublishedHistory([]);
          setMaterialAnalysis('');
      }
  }, [currentProjectId]); // 

  useEffect(() => {
      if (!currentProjectId || !projects.find(p => p.id === currentProjectId)) return;
      if (!hasUnsavedChanges || isUploadingFile || isGenerating || isAnalysingFile) return;
      
      setSyncStatus('saving');
      
      // 自动保存时，清除之前的定时器，防止多重触发
      if (autoSaveTimerRef.current) clearTimeout(autoSaveTimerRef.current);
      
      autoSaveTimerRef.current = setTimeout(() => {
          saveProjectImmediate();
      }, 2500); 
      
      return () => {
          if (autoSaveTimerRef.current) clearTimeout(autoSaveTimerRef.current);
      };
  }, [contextText, attachedFiles, socialNotes, chatHistory, fidelity, generatedContent, previewState, drafts, publishedHistory, wordCountLimit, materialAnalysis, hasUnsavedChanges, isUploadingFile, isGenerating, isAnalysingFile]);

  useEffect(() => {
    const processBatchLinks = async () => {
        const rawInput = debouncedBatchLinkInput.trim();
        if (!rawInput) return;
        setIsBatchExtracting(true);
        const urls = extractXhsUrls(rawInput);
        if (urls.length === 0) { setIsBatchExtracting(false); return; }

        const pendingUrls = urls.filter(url => !socialNotes.some(note => note.noteId === url || note.noteId.includes(url.slice(-10))));
        const skippedCount = urls.length - pendingUrls.length;

        if (pendingUrls.length === 0) {
            showToast(skippedCount > 0 ? `已跳过 ${skippedCount} 个重复链接` : '没有可提取的新链接', 'info');
            setIsBatchExtracting(false);
            return;
        }

        const limit = pLimit(BATCH_XHS_EXTRACT_CONCURRENCY);
        const results = await Promise.all(
            pendingUrls.map(url =>
                limit(async () => {
                    try {
                        const data = await fetchXhsNote(url);
                        return { ok: true as const, url, data };
                    } catch (error) {
                        console.error(error);
                        return { ok: false as const, url, error };
                    }
                })
            )
        );

        const newNotes: SocialNote[] = results
            .filter((item): item is { ok: true; url: string; data: XhsNoteData } => item.ok)
            .map(item => ({ ...item.data, addedAt: Date.now() }));
        const failedCount = results.length - newNotes.length;

        if (newNotes.length > 0) {
            setSocialNotes(prev => [...newNotes, ...prev]);
            setBatchLinkInput('');
        }

        if (newNotes.length > 0 || skippedCount > 0 || failedCount > 0) {
            const summary = [
                newNotes.length > 0 ? `成功 ${newNotes.length} 个` : '',
                skippedCount > 0 ? `跳过重复 ${skippedCount} 个` : '',
                failedCount > 0 ? `失败 ${failedCount} 个` : ''
            ].filter(Boolean).join('，');

            showToast(`批量提取完成：${summary}`, failedCount > 0 && newNotes.length === 0 ? 'error' : 'success');
        }

        setIsBatchExtracting(false);
    };
    processBatchLinks();
  }, [debouncedBatchLinkInput]);

  const handleCreateNewDraft = () => {
      handleNavigationAttempt(() => {
          setGeneratedContent('');
          setPreviewState({ title: '', images: [getRandomCover()] });
          setActiveItemId(null);
          setHasUnsavedChanges(false);
          if (window.innerWidth < 1024) setActiveTab('preview');
          showToast("已新建空白笔记 (随机配图)");
      });
  };

  const internalSaveToLibrary = async (t: string, c: string, type: 'prompt' | 'note', existingId?: string, folder?: string) => {
      if (!c.trim() && !t.trim()) {
          showToast("内容为空，无法保存", "error");
          return;
      }

      const pName = projects.find(p => p.id === currentProjectId)?.persona?.tone || '默认风格';
      let isDraftUpdated = false;
      let isPublishedUpdated = false;
      
      let newDrafts = [...drafts];
      let newPublishedHistory = [...publishedHistory];
      let finalItemId = existingId;

      if (existingId) {
          const draftIndex = newDrafts.findIndex(d => String(d.id) === String(existingId));
          if (draftIndex !== -1) {
              newDrafts[draftIndex] = { 
                  ...newDrafts[draftIndex], 
                  title: t, 
                  content: c, 
                  images: previewState.images, 
                  createdAt: Date.now(), 
                  folder: folder || newDrafts[draftIndex].folder 
              };
              isDraftUpdated = true;
              showToast("草稿已更新");
          } else {
              const pubIndex = newPublishedHistory.findIndex(p => String(p.id) === String(existingId));
              if (pubIndex !== -1) {
                  newPublishedHistory[pubIndex] = {
                      ...newPublishedHistory[pubIndex],
                      title: t,
                      content: c,
                      imageUrls: previewState.images,
                      coverImage: previewState.images[0] || newPublishedHistory[pubIndex].coverImage,
                      folder: folder || newPublishedHistory[pubIndex].folder
                  };
                  isPublishedUpdated = true;
                  showToast("笔记内容已更新");
              }
          }
      } 
      
      if (!isDraftUpdated && !isPublishedUpdated) {
          const newId = `draft-${Date.now()}`;
          finalItemId = newId;
          const newDraft = { id: newId, title: t, content: c, personaName: pName, images: previewState.images, createdAt: Date.now(), folder: folder };
          newDrafts = [newDraft, ...newDrafts];
          showToast("已保存到草稿箱");
      }

      // Force fresh state updates
      setDrafts([...newDrafts]);
      setPublishedHistory([...newPublishedHistory]);
      
      if (finalItemId && finalItemId !== activeItemId) {
          setActiveItemId(finalItemId);
      }
      setHasUnsavedChanges(false);

      const currentP = projects.find(p => p.id === currentProjectId);
      if (currentP) {
          const updatedProject = { 
              ...currentP, 
              drafts: newDrafts, 
              publishedHistory: newPublishedHistory,
              updatedAt: Date.now() 
          };
          // 手动保存时，必须 await 确保写入完成，防止页面关闭或刷新导致数据丢失
          await saveProjectImmediate(updatedProject);
      }
  };

  const saveAndNavigate = () => {
      const title = generatedContent.split('\n')[0] || '未命名';
      internalSaveToLibrary(title, generatedContent, 'note', activeItemId || undefined);
      if (unsavedNavModal) {
          unsavedNavModal.action();
          setUnsavedNavModal(null);
      }
  };

  const discardAndNavigate = () => {
      setHasUnsavedChanges(false);
      if (unsavedNavModal) {
          unsavedNavModal.action();
          setUnsavedNavModal(null);
      }
  };

  const savePublishedRecord = (record: PublishedRecord) => {
      setPublishedHistory(prev => {
          const exists = prev.some(p => p.id === record.id);
          const newHistory = exists 
              ? prev.map(p => p.id === record.id ? record : p) 
              : [record, ...prev];
          
          const currentP = projects.find(p => p.id === currentProjectId);
          if (currentP) {
             const updatedProject = { ...currentP, publishedHistory: newHistory, updatedAt: Date.now() };
             saveProjectImmediate(updatedProject);
          }
          return newHistory;
      });
  };

  const deletePublishedRecord = (id: string) => {
      const sid = String(id);
      showConfirm("确定要删除这条发布记录吗？", () => {
          setPublishedHistory(prev => {
              const newHistory = prev.filter(r => String(r.id) !== sid);
              const currentP = projects.find(p => p.id === currentProjectId);
              if (currentP) {
                 const updatedProject = { ...currentP, publishedHistory: newHistory, updatedAt: Date.now() };
                 saveProjectImmediate(updatedProject);
              }
              return newHistory;
          });
          setConfirmModal(null);
          showToast("成品笔记已删除");
      });
  };

  if (viewMode === 'dashboard') {
     return (
        <div className="h-screen bg-white flex flex-col relative font-sans text-zinc-900 overflow-hidden">
             {toast.show && <Toast message={toast.message} type={toast.type} onClose={() => setToast({...toast, show: false})} />}
             {confirmModal && (
                 <div className="fixed inset-0 bg-zinc-900/40 backdrop-blur-sm z-[9999] flex items-center justify-center p-4">
                     <div className="bg-white p-8 rounded-[32px] shadow-2xl max-w-sm w-full text-center border border-zinc-100">
                         <h3 className="font-bold text-xl mb-3">确认操作</h3>
                         <p className="text-zinc-500 mb-8 text-sm leading-relaxed">{confirmModal.msg}</p>
                         <div className="flex gap-3">
                             <button onClick={() => setConfirmModal(null)} className="flex-1 py-3 bg-zinc-100 rounded-2xl text-sm font-bold text-zinc-600 active:scale-95 transition-all">取消</button>
                             <button onClick={confirmModal.action} className="flex-1 py-3 bg-zinc-900 text-white rounded-2xl text-sm font-bold shadow-lg active:scale-95 transition-all">确认</button>
                         </div>
                     </div>
                 </div>
             )}
             <div className="h-20 px-12 flex items-center justify-between bg-white/80 backdrop-blur-md z-50">
                 <div className="flex items-center gap-3">
                     <div className="w-10 h-10 bg-zinc-900 rounded-2xl flex items-center justify-center text-white shadow-xl shadow-zinc-200">
                         <Command size={20} strokeWidth={2} />
                     </div>
                     <h1 className="text-xl font-bold text-zinc-900 tracking-tight">工作台</h1>
                 </div>
                 <div className="flex items-center gap-6">
                     <div className="text-right">
                         <div className="text-xs font-bold text-zinc-900">{user.username}</div>
                         <div className="text-[10px] font-medium text-zinc-400 uppercase tracking-wider">Rednote Creator</div>
                     </div>
                     <div className="w-px h-8 bg-zinc-100" />
                     <button onClick={onLogout} className="p-2.5 bg-zinc-50 hover:bg-zinc-100 rounded-full text-zinc-400 hover:text-zinc-900 transition-all active:scale-90">
                         <LogOut size={18} />
                     </button>
                 </div>
            </div>
            <div className="flex-1 overflow-y-auto no-scrollbar p-12">
                <div className="max-w-7xl mx-auto">
                    <div className="mb-12 animate-fade-in">
                        <h2 className="text-4xl font-bold text-zinc-900 mb-3 tracking-tight">项目中心</h2>
                        <p className="text-zinc-400 font-medium text-lg">在这里管理您的内容矩阵与创作项目。</p>
                    </div>
                    <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-8 animate-fade-in delay-75">
                        <div onClick={() => setShowNameModal(true)} className="aspect-[4/3] rounded-[40px] border-2 border-dashed border-zinc-200 hover:border-zinc-900 bg-white hover:bg-zinc-50 hover:shadow-2xl hover:shadow-zinc-100 transition-all cursor-pointer flex flex-col items-center justify-center group relative overflow-hidden active:scale-[0.98]">
                             <div className="w-16 h-16 bg-zinc-50 rounded-full flex items-center justify-center mb-4 group-hover:scale-110 transition-transform group-hover:bg-zinc-900 group-hover:text-white text-zinc-400">
                                 {isCreatingProject ? <Loader2 size={32} className="animate-spin"/> : <Plus size={32} />}
                             </div>
                             <span className="font-bold text-zinc-400 group-hover:text-zinc-900 transition-colors uppercase tracking-widest text-[11px]">Create Project</span>
                        </div>
                        {projects.map(p => (
                            <div key={p.id} onClick={() => setCurrentProjectId(p.id)} className="aspect-[4/3] bg-white rounded-[40px] p-8 border border-zinc-100 shadow-[0_4px_24px_rgba(0,0,0,0.02)] hover:shadow-[0_20px_60px_rgba(0,0,0,0.08)] transition-all cursor-pointer flex flex-col justify-between group relative active:scale-[0.98]">
                                <button onClick={(e) => handleDeleteProject(e, p.id)} className="absolute top-6 right-6 p-2.5 bg-zinc-50 hover:bg-red-50 text-zinc-300 hover:text-red-500 rounded-full opacity-0 group-hover:opacity-100 transition-all z-20 active:scale-90"><Trash2 size={16} /></button>
                                <div>
                                    <div className="w-12 h-12 bg-zinc-50 rounded-2xl flex items-center justify-center text-zinc-400 mb-6 group-hover:bg-zinc-900 group-hover:text-white transition-all">
                                        <Folder size={22} />
                                    </div>
                                    <h3 className="font-bold text-xl text-zinc-900 line-clamp-1 mb-2">{p.name}</h3>
                                    <p className="text-[11px] text-zinc-400 font-bold uppercase tracking-wider">{new Date(p.updatedAt).toLocaleDateString()}</p>
                                </div>
                                <div className="flex items-center gap-3">
                                    <div className="px-3 py-1.5 bg-zinc-50 rounded-xl text-[10px] font-bold text-zinc-500 flex items-center gap-2 border border-zinc-100"><FileText size={12} /> {p.drafts?.length || 0}</div>
                                    <div className="px-3 py-1.5 bg-zinc-50 rounded-xl text-[10px] font-bold text-zinc-500 flex items-center gap-2 border border-zinc-100"><Hash size={12} /> {p.socialNotes?.length || 0}</div>
                                </div>
                            </div>
                        ))}
                    </div>
                </div>
            </div>
            {showNameModal && (
                <div className="fixed inset-0 bg-slate-900/20 backdrop-blur-sm z-[100] flex items-center justify-center animate-fade-in p-4">
                    <div className="bg-white rounded-3xl w-full max-w-sm p-8 shadow-2xl ring-1 ring-white/50">
                        <h2 className="text-xl font-bold text-slate-900 mb-6 text-center">给新项目起个名字</h2>
                        <input type="text" value={tempProjectName} onChange={e => setTempProjectName(e.target.value)} placeholder="例如：8月防晒霜种草..." className="w-full px-5 py-4 rounded-2xl bg-slate-50 border border-slate-200 mb-6 font-bold text-center text-lg outline-none focus:ring-2 focus:ring-rose-500/20 focus:border-rose-500 transition-all placeholder:text-slate-300" autoFocus />
                        <div className="flex gap-3"><button onClick={() => setShowNameModal(false)} className="flex-1 py-3 bg-white border border-slate-200 text-slate-500 rounded-xl font-bold text-sm hover:bg-slate-50 transition-colors active:scale-95">取消</button><button onClick={() => { if(!tempProjectName) return; createNewProject(tempProjectName); }} disabled={isCreatingProject} className="flex-[2] py-3 bg-slate-900 text-white rounded-xl font-bold text-sm hover:bg-black transition-colors shadow-lg shadow-slate-200 active:scale-95 flex justify-center items-center gap-2">{isCreatingProject && <Loader2 size={16} className="animate-spin"/>} 开始创作</button></div>
                    </div>
                </div>
            )}
        </div>
     );
  }

  return (
    <div className="flex h-screen w-screen bg-gradient-to-br from-slate-50 to-slate-100 overflow-hidden font-sans text-slate-900">
      {toast.show && <Toast message={toast.message} type={toast.type} onClose={() => setToast({...toast, show: false})} />}

      {confirmModal && (
         <div className="fixed inset-0 bg-black/50 backdrop-blur-sm flex items-center justify-center p-4 animate-fade-in" style={{ zIndex: Z_INDEX.MODAL_BACKDROP }}>
             <div className="bg-white p-6 rounded-2xl shadow-xl max-w-xs w-full text-center" style={{ zIndex: Z_INDEX.MODAL }}>
                 <h3 className="font-bold text-lg mb-2">确认操作</h3>
                 <p className="text-slate-500 mb-6 text-sm leading-relaxed">{confirmModal.msg}</p>
                 <div className="flex gap-3">
                     <button onClick={() => setConfirmModal(null)} className={cn(COMMON_STYLES.button.base, COMMON_STYLES.button.secondary, COMMON_STYLES.button.sizes.md, 'flex-1')}>取消</button>
                     <button onClick={confirmModal.action} className={cn(COMMON_STYLES.button.base, COMMON_STYLES.button.primary, COMMON_STYLES.button.sizes.md, 'flex-1 shadow-lg')}>确认</button>
                 </div>
             </div>
         </div>
      )}

      {unsavedNavModal && (
          <div className="fixed inset-0 bg-black/60 backdrop-blur-sm flex items-center justify-center p-4 animate-fade-in" style={{ zIndex: Z_INDEX.MODAL_BACKDROP }}>
              <div className="bg-white p-6 rounded-2xl shadow-xl max-w-xs w-full text-center" style={{ zIndex: Z_INDEX.MODAL }}>
                  <div className="w-12 h-12 bg-amber-50 rounded-full flex items-center justify-center mx-auto mb-4 text-amber-500">
                      <AlertCircle size={24} />
                  </div>
                  <h3 className="font-bold text-lg mb-2 text-slate-900">编辑器内容未保存</h3>
                  <p className="text-slate-500 mb-6 text-sm leading-relaxed">生成新内容或切换笔记将会覆盖当前编辑器的内容，是否保存？</p>
                  <div className="flex flex-col gap-2.5">
                      <button onClick={saveAndNavigate} className={cn(COMMON_STYLES.button.base, COMMON_STYLES.button.primary, 'w-full py-3 shadow-lg')}>保存并继续</button>
                      <div className="flex gap-2">
                          <button onClick={() => setUnsavedNavModal(null)} className={cn(COMMON_STYLES.button.base, COMMON_STYLES.button.secondary, COMMON_STYLES.button.sizes.md, 'flex-1')}>取消</button>
                          <button onClick={discardAndNavigate} className={cn(COMMON_STYLES.button.base, COMMON_STYLES.button.danger, COMMON_STYLES.button.sizes.md, 'flex-1')}>不保存</button>
                      </div>
                  </div>
              </div>
          </div>
      )}

      <div className={`flex flex-col bg-white border-r border-slate-200 transition-all duration-300 ${activeTab === 'libraries' ? 'flex w-full absolute inset-0 z-30' : 'hidden'} lg:flex lg:w-[320px] lg:static lg:shrink-0 lg:z-auto`}>
         <div className="h-14 sm:h-16 flex items-center px-4 sm:px-5 border-b border-slate-200 shrink-0 bg-white">
             <button onClick={handleBack} className="flex items-center gap-2 text-slate-500 hover:text-slate-900 transition-colors mr-3 active:scale-90 p-1 hover:bg-slate-100 rounded-lg">
                 <ArrowLeft size={18} className="sm:w-4 sm:h-4" />
             </button>
             <span className="font-bold text-sm sm:text-base truncate flex-1 text-slate-800">{projects.find(p => p.id === currentProjectId)?.name}</span>
             <SyncStatus status={syncStatus} hasUnsavedChanges={hasUnsavedChanges} />
         </div>
         <div className="flex bg-white border-b border-slate-200 px-2 pt-2 shrink-0">
             {['design', 'assets', 'history'].map(t => (
                 <button key={t} onClick={() => setActiveLeftTab(t as any)} className={`flex-1 pb-2.5 text-xs sm:text-[11px] font-bold border-b-2 transition-all active:opacity-70 ${activeLeftTab === t ? 'border-rose-500 text-rose-600' : 'border-transparent text-slate-400 hover:text-slate-600'}`}>
                     {t === 'design' ? '设定' : t === 'assets' ? '库' : '成品'}
                 </button>
             ))}
         </div>
         <div className="flex-1 overflow-y-auto overflow-x-hidden custom-scrollbar p-3 sm:p-4 space-y-4 sm:space-y-6 min-h-0">
            {activeLeftTab === 'design' && (
                <>
                   <section className="space-y-3 relative z-50">
                         <div className="flex justify-between items-center">
                            <h3 className="text-[11px] font-bold text-slate-400 uppercase tracking-wider flex items-center gap-1.5"><UserIcon size={12}/> 当前人设</h3>
                            <button onClick={() => { setTrainerInitialSamples([]); setShowTrainer(true); }} className="text-[10px] text-rose-500 hover:text-rose-600 font-bold flex items-center gap-1 active:scale-95"><BrainCircuit size={10}/> 训练新风格</button>
                         </div>
                         <div className="flex gap-2 items-start relative">
                             <div
                                 className="flex-1 bg-white rounded-xl border border-slate-200 p-3 group cursor-pointer hover:border-slate-300 hover:shadow-sm transition-all"
                                 onClick={() => { const curr = projects.find(p => p.id === currentProjectId)?.persona; if(curr) setEditingPersona(curr); }}
                             >
                                 <div className="flex items-start gap-3">
                                     <div className="w-10 h-10 rounded-full bg-slate-100 flex items-center justify-center shrink-0 overflow-hidden">
                                         {projects.find(p => p.id === currentProjectId)?.persona?.avatar ? (
                                             <img src={projects.find(p => p.id === currentProjectId)?.persona?.avatar} className="w-full h-full object-cover" alt="头像" />
                                         ) : (
                                             <UserIcon size={18} className="text-slate-400" />
                                         )}
                                     </div>
                                     <div className="flex-1 min-w-0">
                                         <div className="text-sm font-bold text-slate-900 line-clamp-2 leading-snug mb-1">
                                             {projects.find(p => p.id === currentProjectId)?.persona?.tone || '默认风格'}
                                         </div>
                                         <div className="text-[10px] text-slate-400 line-clamp-1">
                                             {projects.find(p => p.id === currentProjectId)?.persona?.description || '点击编辑人设'}
                                         </div>
                                     </div>
                                     <Edit2 size={14} className="shrink-0 text-slate-300 group-hover:text-slate-600 transition-colors mt-0.5" />
                                 </div>
                             </div>
                             <button
                                 onClick={() => setShowPersonaSelector(!showPersonaSelector)}
                                 className="p-3 bg-white border border-slate-200 rounded-xl hover:bg-slate-50 text-slate-400 hover:text-slate-700 transition-all active:scale-95"
                                 title="切换人设"
                             >
                                 <ChevronDown size={16} />
                             </button>
                         </div>

                         {showPersonaSelector && (
                             <>
                                <div className="fixed inset-0 cursor-default" style={{ zIndex: Z_INDEX.OVERLAY }} onClick={(e) => { e.stopPropagation(); setShowPersonaSelector(false); }} />
                                <div className="absolute left-3 right-3 sm:left-4 sm:right-4 mt-2 bg-white rounded-xl shadow-xl border border-slate-200 overflow-hidden animate-fade-in" style={{ zIndex: Z_INDEX.DROPDOWN }} onClick={e => e.stopPropagation()}>
                                    <div className="max-h-[320px] overflow-y-auto custom-scrollbar">
                                        {(libraryData.personas.length > 0 ? libraryData.personas : globalPersonas).map((p, i) => {
                                            const usageCount = getPersonaUsageCount(p.tone);
                                            return (
                                                <div
                                                    key={i}
                                                    className="p-3 hover:bg-slate-50 cursor-pointer flex items-start gap-3 group/item transition-colors border-b border-slate-50 last:border-0"
                                                    onClick={() => { handleApplyPersona(p); }}
                                                >
                                                    <div className="w-10 h-10 rounded-full bg-slate-100 flex items-center justify-center shrink-0 overflow-hidden">
                                                        {p.avatar ? (
                                                            <img src={p.avatar} className="w-full h-full object-cover" alt={p.tone} />
                                                        ) : (
                                                            <UserIcon size={18} className="text-slate-400" />
                                                        )}
                                                    </div>
                                                    <div className="flex-1 min-w-0">
                                                        <div className="text-sm font-bold text-slate-900 line-clamp-2 leading-snug mb-1">{p.tone}</div>
                                                        <div className="flex items-center gap-2 text-[10px] text-slate-400">
                                                            {p.sourceNoteId && <span className="truncate">来源: {p.description?.replace('提取自: ', '') || '笔记分析'}</span>}
                                                            {usageCount > 0 && <span className="shrink-0">• {usageCount}次</span>}
                                                        </div>
                                                    </div>
                                                    <button
                                                        onClick={(e) => { e.stopPropagation(); setEditingPersona(p); setShowPersonaSelector(false); }}
                                                        className="p-1.5 text-slate-300 hover:text-slate-600 hover:bg-slate-100 rounded-lg transition-colors opacity-0 group-hover/item:opacity-100 shrink-0"
                                                        title="编辑"
                                                    >
                                                        <Edit2 size={14}/>
                                                    </button>
                                                </div>
                                            );
                                        })}
                                    </div>
                                </div>
                             </>
                         )}
                     </section>
                     <section className="space-y-3 z-10 relative">
                         <div className="flex justify-between items-center">
                            <h3 className="text-[11px] font-bold text-slate-400 uppercase tracking-wider flex items-center gap-1.5"><FileText size={12}/> 核心背景</h3>
                            <div className="flex gap-1">
                                <button onClick={handleAnalyzeMaterials} disabled={attachedFiles.length === 0 || isAnalysingFile} className="text-[10px] bg-rose-50 hover:bg-rose-100 text-rose-600 px-2 py-1 rounded-md transition-colors flex items-center gap-1 active:scale-95 disabled:opacity-50">
                                    {isAnalysingFile ? <Loader2 size={10} className="animate-spin"/> : <Wand2 size={10}/>} 深度分析
                                </button>
                            </div>
                         </div>
                         <div className="bg-white rounded-xl shadow-sm border border-slate-200 p-3 transition-shadow hover:shadow-md focus-within:shadow-md focus-within:border-rose-200 relative">
                            <textarea
                                value={contextText}
                                onChange={e => setContextText(e.target.value)}
                                placeholder="在此输入产品卖点、活动信息或任何背景资料..."
                                className="w-full min-h-[96px] max-h-[300px] text-xs bg-transparent border-none outline-none resize-y placeholder:text-slate-300 leading-relaxed custom-scrollbar"
                            />
                            <div className="mt-3 pt-3 border-t border-slate-50 grid grid-cols-3 gap-2">
                                {attachedFiles.map(f => (
                                    <div key={f.id} className="relative group aspect-square rounded-lg border border-slate-100 bg-slate-50 overflow-hidden cursor-pointer active:scale-95 transition-transform" title={f.name}>
                                        {f.type === 'image' ? (
                                            <div className="w-full h-full relative">
                                                <img src={f.preview || f.data} className="w-full h-full object-cover"/>
                                                <div className="absolute inset-0 bg-gradient-to-t from-black/50 to-transparent opacity-0 group-hover:opacity-100 transition-opacity flex flex-col justify-end p-1">
                                                    <span className="text-[8px] text-white truncate w-full block">{f.name}</span>
                                                </div>
                                            </div>
                                        ) : (
                                            <div className="w-full h-full flex flex-col items-center justify-center p-2 relative">
                                                <div className="w-8 h-8 bg-blue-50 text-blue-500 rounded-lg flex items-center justify-center mb-1">
                                                    <FileIcon size={16}/>
                                                </div>
                                                <span className="text-[8px] text-slate-500 text-center w-full truncate leading-tight px-1">{f.name}</span>
                                            </div>
                                        )}
                                        <div onClick={(e) => removeFile(e, f.id)} className="absolute inset-0 bg-black/40 opacity-0 group-hover:opacity-100 transition-all flex items-center justify-center backdrop-blur-[1px] z-10">
                                            <Trash2 size={16} className="text-white drop-shadow-sm hover:scale-110 transition-transform"/>
                                        </div>
                                    </div>
                                ))}
                                <div onClick={() => fileInputRef.current?.click()} className="aspect-square rounded-lg border-2 border-dashed border-slate-200 hover:border-rose-300 hover:bg-rose-50/50 flex flex-col items-center justify-center cursor-pointer transition-all active:scale-95 group text-slate-300 hover:text-rose-500">
                                    <Plus size={20} />
                                    <span className="text-[9px] font-bold mt-1">添加</span>
                                </div>
                            </div>
                            <input type="file" multiple ref={fileInputRef} className="hidden" onChange={handleFileUpload} accept="image/*,.pdf,.docx,.ppt,.pptx,.txt,.md" />
                         </div>
                         {materialAnalysis && (
                             <div className="mt-2">
                                <button onClick={() => setShowAnalysisArea(!showAnalysisArea)} className="flex items-center gap-1.5 text-[10px] font-bold text-slate-500 hover:text-indigo-600 transition-colors w-full active:scale-95">
                                    {showAnalysisArea ? <ChevronDown size={12}/> : <ChevronRight size={12}/>}
                                    已生成的资料分析 {showAnalysisArea ? '(可编辑)' : '(点击展开)'}
                                </button>
                                {showAnalysisArea && (
                                    <div className="mt-2 bg-indigo-50/50 rounded-xl border border-indigo-100 p-3 animate-fade-in relative group/analysis">
                                        <textarea
                                            value={materialAnalysis}
                                            onChange={e => setMaterialAnalysis(e.target.value)}
                                            className="w-full min-h-[160px] max-h-[400px] text-xs bg-transparent border-none outline-none resize-y text-slate-700 leading-relaxed custom-scrollbar placeholder:text-indigo-300"
                                            placeholder="分析结果..."
                                        />
                                        <div className="absolute top-2 right-2 opacity-0 group-hover/analysis:opacity-100 transition-opacity flex gap-1">
                                            <button onClick={() => { setMaterialAnalysis(''); setShowAnalysisArea(false); }} className="p-1 bg-white hover:bg-red-50 text-slate-400 hover:text-red-500 rounded shadow-sm border border-slate-100 active:scale-90" title="清除分析"><Trash2 size={12}/></button>
                                        </div>
                                    </div>
                                )}
                             </div>
                         )}
                     </section>
                     <section className="space-y-3 pt-2 border-t border-slate-100">
                         <div className="flex justify-between items-center">
                            <h3 className="text-[11px] font-bold text-slate-400 uppercase tracking-wider flex items-center gap-1.5"><LinkIcon size={12}/> 素材库 ({socialNotes.length})</h3>
                            <div className="flex gap-1">
                                {isMaterialSelectionMode && (
                                    <>
                                        <button onClick={() => setSelectedMaterialIds(selectedMaterialIds.size === socialNotes.length ? new Set() : new Set(socialNotes.map(n => n.noteId)))} className="text-[10px] text-blue-600 font-bold px-1.5 active:scale-95">{selectedMaterialIds.size === socialNotes.length ? '全不选' : '全选'}</button>
                                        <button onClick={() => { setIsMaterialSelectionMode(false); setSelectedMaterialIds(new Set()); }} className="text-[10px] text-slate-400 px-1.5 active:scale-95">取消</button>
                                    </>
                                )}
                                {!isMaterialSelectionMode && <button onClick={() => setIsMaterialSelectionMode(true)} className="text-[10px] bg-slate-100 hover:bg-slate-200 text-slate-600 px-2 py-1 rounded-md transition-colors active:scale-95">批量管理</button>}
                            </div>
                         </div>
                         <div className="bg-white rounded-xl shadow-sm border border-slate-200 p-3 relative">
                             <textarea value={batchLinkInput} onChange={e => setBatchLinkInput(e.target.value)} placeholder="支持一次粘贴多个链接，一行一个或混合文本..." className="w-full h-16 text-xs bg-transparent border-none outline-none resize-none placeholder:text-slate-300 leading-relaxed custom-scrollbar" />
                             <div className="absolute bottom-2 right-2 text-[10px] text-slate-400">
                                {isBatchExtracting ? <span className="flex items-center gap-1 text-blue-500"><Loader2 size={10} className="animate-spin"/> 解析中...</span> : '自动检测'}
                             </div>
                         </div>
                         <div className="grid grid-cols-2 gap-1.5 mt-2">
                            {socialNotes.map(note => (
                                <div key={note.noteId} className="relative aspect-[3/4] rounded-lg overflow-hidden bg-white shadow-sm cursor-pointer group active:scale-[0.98] transition-transform" onClick={(e) => isMaterialSelectionMode ? toggleMaterialSelection(e, note.noteId) : setSelectedSocialNote(note)}>
                                    <img src={note.images[0]?.url} className="w-full h-full object-cover transition-transform duration-500 group-hover:scale-105" referrerPolicy="no-referrer" />
                                    <div className="absolute bottom-0 left-0 right-0 p-2 bg-gradient-to-t from-black/60 to-transparent">
                                        <div className="text-white text-[10px] font-bold line-clamp-2 leading-tight">{note.title}</div>
                                    </div>
                                    {isMaterialSelectionMode && (
                                        <div className="absolute top-1.5 right-1.5">
                                            {selectedMaterialIds.has(note.noteId) ? (
                                                <div className="w-5 h-5 rounded-full bg-[#FF2442] border border-white flex items-center justify-center shadow-sm"><Check size={12} className="text-white" strokeWidth={3}/></div>
                                            ) : ( <div className="w-5 h-5 rounded-full border-[1.5px] border-white/90 bg-black/10 shadow-sm backdrop-blur-sm"></div> )}
                                        </div>
                                    )}
                                    {!isMaterialSelectionMode && ( <button onClick={(e) => removeSocialNote(e, note.noteId)} className="absolute top-1.5 right-1.5 bg-black/40 hover:bg-red-500/80 text-white/80 hover:text-white rounded-full p-1 opacity-0 group-hover:opacity-100 transition-all backdrop-blur-sm active:scale-90"><Trash2 size={12}/></button> )}
                                </div>
                            ))}
                         </div>
                         {isMaterialSelectionMode && (
                             <div className="sticky bottom-0 bg-white border-t border-slate-100 p-2 flex gap-2 animate-fade-in shadow-lg z-20">
                                 <button onClick={handleBatchDeleteMaterials} disabled={selectedMaterialIds.size === 0} className="flex-1 py-2 bg-slate-100 hover:bg-red-50 text-slate-600 hover:text-red-500 rounded-lg text-xs font-bold transition-colors active:scale-95">删除 ({selectedMaterialIds.size})</button>
                                 <button onClick={handleBatchPersonaAnalysis} disabled={selectedMaterialIds.size === 0 || isBatchAnalyzing} className="flex-[2] py-2 bg-slate-900 hover:bg-black text-white rounded-lg text-xs font-bold transition-colors flex items-center justify-center gap-1.5 shadow-lg shadow-slate-200 active:scale-95">{isBatchAnalyzing ? <Loader2 size={12} className="animate-spin"/> : <Sparkles size={12}/>} 提取人设</button>
                             </div>
                         )}
                     </section>
                </>
            )}
            {activeLeftTab === 'assets' && (
                 <section className="space-y-6">
                     <div>
                         <h3 className="text-[11px] font-bold text-slate-400 uppercase tracking-wider mb-3 flex items-center gap-1.5"><UserIcon size={12}/> 所有人设 ({libraryData.personas.length})</h3>
                         <div className="grid grid-cols-2 gap-2.5">
                             {libraryData.personas.map((p, i) => (
                                 <div
                                     key={i}
                                     className="bg-white p-3 rounded-xl border border-slate-100 shadow-sm hover:shadow-md hover:border-rose-200 transition-all group relative active:scale-[0.98] flex flex-col h-full cursor-pointer"
                                     onClick={() => setEditingPersona(p)}
                                 >
                                     <div className="flex justify-between items-start mb-2">
                                         <div className="w-8 h-8 rounded-full bg-slate-100 flex items-center justify-center text-slate-500 overflow-hidden shrink-0">
                                             {p.avatar ? <img src={p.avatar} className="w-full h-full object-cover"/> : <UserIcon size={16}/>}
                                         </div>
                                         <div className="flex gap-1 opacity-0 group-hover:opacity-100 transition-opacity">
                                             <button
                                                 onClick={(e) => { e.stopPropagation(); setEditingPersona(p); }}
                                                 className="p-1.5 bg-slate-50 text-slate-400 hover:text-indigo-600 hover:bg-indigo-50 rounded-lg transition-colors active:scale-90"
                                                 title="编辑"
                                             >
                                                 <Edit2 size={12}/>
                                             </button>
                                             <button
                                                 onClick={(e) => { e.stopPropagation(); handleApplyPersona(p); }}
                                                 className="p-1.5 bg-rose-50 text-rose-500 hover:bg-rose-100 rounded-lg transition-colors active:scale-90"
                                                 title="应用"
                                             >
                                                 <Plus size={12}/>
                                             </button>
                                         </div>
                                     </div>
                                     <div className="font-bold text-xs text-slate-800 line-clamp-1 mb-1">{p.tone}</div>
                                     {p.description && <div className="text-[10px] text-slate-500 line-clamp-2 mb-2">{p.description}</div>}
                                     <div className="mt-auto flex items-center justify-between border-t border-slate-50 pt-2">
                                         <span className="text-[9px] text-slate-400 bg-slate-50 px-1.5 py-0.5 rounded">创作了 {getPersonaUsageCount(p.tone)} 篇</span>
                                         {p.tags && p.tags.length > 0 && (
                                             <span className="text-[8px] text-slate-500 bg-slate-100 px-1.5 py-0.5 rounded truncate max-w-[60px]">{p.tags[0]}</span>
                                         )}
                                     </div>
                                 </div>
                             ))}
                         </div>
                     </div>
                 </section>
             )}
             {activeLeftTab === 'history' && (
                 <section className="space-y-6">
                      <button onClick={handleCreateNewDraft} className="w-full py-2 bg-emerald-50 hover:bg-emerald-100 text-emerald-600 rounded-lg border border-emerald-100 flex items-center justify-center gap-1.5 text-xs font-bold transition-all active:scale-95 mb-2 shadow-sm">
                          <Plus size={14}/> 新建空白草稿
                      </button>
                      <div>
                          <h3 className="text-[11px] font-bold text-slate-400 uppercase tracking-wider mb-2 flex items-center gap-1.5"><Archive size={12}/> 草稿箱 ({drafts.length})</h3>
                          <div className="space-y-2">
                              {drafts.map(d => {
                                  const didStr = String(d.id);
                                  return (
                                    <div key={didStr} className={`bg-white p-2.5 rounded-lg border transition-colors shadow-sm group relative active:scale-[0.98] cursor-pointer ${String(activeItemId) === didStr ? 'border-emerald-500' : 'border-slate-100 hover:border-emerald-300'}`} onClick={() => handleMobileItemSelect(didStr)}>
                                        <div className="font-medium text-xs text-slate-700 truncate pr-4">{d.title || '未命名草稿'}</div>
                                        <div className="text-[9px] text-slate-400 mt-0.5 flex justify-between"><span>{new Date(d.createdAt).toLocaleDateString()}</span><span>{d.personaName}</span></div>
                                        <button onClick={(e) => { e.stopPropagation(); deleteDraft(d.id); }} className="absolute top-2 right-2 text-slate-300 hover:text-red-500 opacity-0 group-hover:opacity-100 active:scale-90"><Trash2 size={12} /></button>
                                    </div>
                                  );
                              })}
                          </div>
                      </div>
                      <div>
                          <h3 className="text-[11px] font-bold text-slate-400 uppercase tracking-wider mb-2 flex items-center gap-1.5"><Send size={12}/> 已发布 ({publishedHistory.length})</h3>
                          <div className="space-y-2">
                              {publishedHistory.map(p => (
                                <div key={p.id} onClick={() => handleMobileItemSelect(p.id)} className="group relative bg-white p-2 rounded-xl border border-slate-100 hover:border-rose-200 hover:shadow-md transition-all cursor-pointer flex gap-3 items-center active:scale-[0.98]">
                                    <div className="w-12 h-16 shrink-0 bg-slate-100 rounded-lg overflow-hidden border border-slate-50 relative group/cover cursor-pointer">
                                        <img src={p.coverImage || p.imageUrls?.[0]} className="w-full h-full object-cover" />
                                        <div 
                                            className="absolute bottom-0 right-0 p-1 bg-black/40 backdrop-blur-sm rounded-tl-lg cursor-pointer hover:bg-rose-500 transition-colors"
                                            onClick={(e) => { e.stopPropagation(); setQrModalRecord(p); }}
                                            title="获取发布码"
                                        >
                                            <QrCode size={10} className="text-white"/>
                                        </div>
                                    </div>
                                    <div className="flex-1 min-w-0 py-1">
                                        <div className="font-bold text-xs text-slate-800 line-clamp-1 mb-1">{p.title || '未命名'}</div>
                                        <div className="text-[10px] text-slate-400">{new Date(p.publishedAt).toLocaleDateString()}</div>
                                    </div>
                                    <div className="flex items-center gap-1 pr-1">
                                        <button 
                                            onClick={(e) => { e.stopPropagation(); deletePublishedRecord(p.id); }} 
                                            className="p-2 text-slate-400 hover:text-slate-600 hover:bg-slate-100 rounded-full transition-colors opacity-0 group-hover:opacity-100"
                                            title="删除"
                                        >
                                            <Trash2 size={14} />
                                        </button>
                                    </div>
                                </div>
                              ))}
                          </div>
                      </div>
                 </section>
             )}
         </div>
      </div>
      
      <div className={`flex-1 flex flex-col bg-white relative min-w-0 z-20 ${activeTab === 'chat' ? 'flex' : 'hidden'} lg:flex`}>
          <div className="h-14 border-b border-slate-100 flex items-center justify-between px-6 bg-white sticky top-0 z-10">
              <div className="flex items-center gap-2">
                  <button 
                      onClick={() => setActiveTab('libraries')} 
                      className="lg:hidden p-1 -ml-2 mr-2 text-slate-400 hover:text-slate-700"
                  >
                      <Menu size={20} />
                  </button>
                  <div className="w-2 h-2 rounded-full bg-rose-500 animate-pulse"></div>
                  <span className="text-sm font-bold text-slate-900">AI 创作助手</span>
              </div>
              <div className="flex items-center gap-4">
                 <SyncStatus status={syncStatus} hasUnsavedChanges={hasUnsavedChanges} />
                 <div className="h-4 w-[1px] bg-slate-200 mx-2"></div>
                 <div className="flex items-center gap-1.5 bg-slate-50 px-2 py-1 rounded text-[10px] font-bold text-slate-500"><Zap size={10} fill="currentColor" className="text-yellow-500" />{user.quotaRemaining}</div>
                 <button onClick={() => setIsPreviewCollapsed(!isPreviewCollapsed)} className="hidden lg:block text-slate-400 hover:text-slate-800 active:scale-95 transition-transform">{isPreviewCollapsed ? <PanelRightOpen size={18} /> : <PanelRightClose size={18} />}</button>
              </div>
          </div>
          <div className="flex-1 overflow-y-auto custom-scrollbar p-6 lg:px-16 space-y-10 scroll-smooth pb-40">
              {chatHistory.length === 0 && <div className="h-full flex flex-col items-center justify-center pb-20 opacity-50"><div className="w-16 h-16 bg-slate-50 rounded-3xl flex items-center justify-center mb-6"><Sparkles size={32} className="text-slate-300" /></div><h3 className="text-sm font-medium text-slate-400">准备好创作爆款了吗？</h3></div>}
              {chatHistory.map((msg) => ( <ChatMessageItem key={msg.id} msg={msg} onAdopt={adoptNote} /> ))}
              <div ref={chatEndRef} />
          </div>
          <div className="absolute bottom-6 left-0 right-0 flex justify-center px-4">
              <div className="w-full max-w-2xl bg-white rounded-2xl shadow-[0_8px_30px_rgb(0,0,0,0.08)] border border-slate-200 p-2 flex flex-col gap-2 transition-all ring-1 ring-slate-100 focus-within:ring-2 focus-within:ring-rose-500/20 focus-within:border-rose-400">
                  <textarea 
                    ref={textareaRef} 
                    value={currentInput} 
                    onChange={(e) => setCurrentInput(e.target.value)} 
                    onKeyDown={e => {
                        if (e.key === 'Enter' && !e.shiftKey) {
                            e.preventDefault();
                            if (currentInput.trim()) {
                                handleGenerateClick();
                            }
                        }
                    }} 
                    placeholder="输入创作指令..." 
                    className="w-full max-h-32 bg-transparent border-none outline-none text-sm font-medium px-3 py-2 resize-none placeholder:text-slate-400 text-slate-900" 
                    rows={1} 
                  />
                  <div className="flex justify-between items-center px-2 pb-1">
                      <div className="flex items-center gap-2">
                          <div className="flex items-center gap-1 bg-slate-50 rounded-lg p-0.5 border border-slate-100">
                              <button onClick={() => setFidelity(FidelityMode.CREATIVE)} className={`px-2 py-1 rounded-md text-[10px] font-bold transition-all active:scale-95 ${fidelity === FidelityMode.CREATIVE ? 'bg-white shadow-sm text-slate-900' : 'text-slate-400'}`}>创意</button>
                              <button onClick={() => setFidelity(FidelityMode.STRICT)} className={`px-2 py-1 rounded-md text-[10px] font-bold transition-all active:scale-95 ${fidelity === FidelityMode.STRICT ? 'bg-white shadow-sm text-slate-900' : 'text-slate-400'}`}>严谨</button>
                          </div>
                          <div className="flex items-center gap-2 bg-slate-50 rounded-lg px-2 py-1 border border-slate-100 ml-2">
                             <span className="text-[10px] font-bold text-slate-400 w-12 text-center">{wordCountLimit}字</span>
                             <input type="range" min="100" max="2000" step="50" value={wordCountLimit} onChange={(e) => setWordCountLimit(Number(e.target.value))} className="w-24 h-1.5 bg-slate-200 rounded-lg appearance-none cursor-pointer accent-slate-900"/>
                          </div>
                          <div className="flex gap-1 ml-2">
                             {[1,3,5].map(n => <button key={n} onClick={() => setBulkCount(n)} className={`w-5 h-5 rounded flex items-center justify-center text-[10px] font-bold transition-colors active:scale-90 ${bulkCount === n ? 'bg-slate-900 text-white' : 'text-slate-400 hover:bg-slate-100'}`}>{n}</button>)}
                          </div>
                      </div>
                      <button onClick={handleGenerateClick} disabled={isGenerating || (!currentInput && attachedFiles.length === 0)} className={`w-8 h-8 rounded-lg flex items-center justify-center transition-all active:scale-90 ${isGenerating ? 'bg-slate-100 text-slate-300' : 'bg-slate-900 text-white hover:bg-black hover:scale-105 shadow-md'}`}>
                          {isGenerating ? <Loader2 size={16} className="animate-spin" /> : <Send size={16} />}
                      </button>
                  </div>
              </div>
          </div>
      </div>

      <div style={{ width: window.innerWidth >= 1024 ? rightPanelWidth : '100%' }} className={`flex-col bg-[#F8FAFC] z-20 transition-all border-l border-slate-200 relative ${activeTab === 'preview' ? 'flex w-full absolute inset-0' : 'hidden'} lg:flex lg:shrink-0 lg:static ${isPreviewCollapsed ? 'hidden' : ''}`}>
          <div className="hidden lg:block absolute left-0 top-0 bottom-0 w-1 cursor-col-resize hover:bg-rose-500/50 z-50 transition-colors" onMouseDown={() => { isResizingRef.current = true; document.body.style.cursor = 'col-resize'; document.body.style.userSelect = 'none'; }}></div>
          <div className="h-14 flex items-center justify-between px-6 border-b border-slate-200 shrink-0 bg-[#F8FAFC]">
                <span className="text-xs font-bold text-slate-500 uppercase tracking-widest flex items-center gap-2"><Smartphone size={14}/> 效果预览</span>
                <button onClick={() => setActiveTab('chat')} className="lg:hidden p-2 text-slate-400 active:scale-90"><X size={18} /></button>
          </div>
          <div className="flex-1 overflow-y-auto custom-scrollbar p-8 flex justify-center items-start">
              <MobilePreview 
                content={generatedContent} 
                onContentChange={(c) => { setGeneratedContent(c); setHasUnsavedChanges(true); }}
                onCopy={() => { navigator.clipboard.writeText(generatedContent); showToast("已复制"); }} 
                drafts={drafts} 
                onDeleteDraft={deleteDraft} 
                onDeleteDraftBatch={handleBatchDeleteDrafts}
                images={previewState.images}
                onImagesChange={(imgs) => { setPreviewState(prev => ({ ...prev, images: imgs })); setHasUnsavedChanges(true); }}
                onSaveToLibrary={internalSaveToLibrary} 
                publishedHistory={publishedHistory} 
                onSavePublished={handlePublishSuccess} 
                onDeletePublished={deletePublishedRecord} 
                onDeletePublishedBatch={batchDeletePublishedRecords} 
                onFileUpload={handleMobileFileUpload} 
                user={user} 
                activeItemId={activeItemId}
                setActiveItemId={handleMobileItemSelect}
                onNewNote={handleCreateNewDraft}
              />
          </div>
      </div>

      {selectedSocialNote && (
          <div className="fixed inset-0 bg-slate-900/40 backdrop-blur-sm z-[100] flex items-center justify-center p-6 animate-fade-in" onClick={() => setSelectedSocialNote(null)}>
               <div className="w-full max-w-5xl h-[85vh] bg-white rounded-2xl shadow-2xl border border-slate-200 flex overflow-hidden" onClick={e => 
